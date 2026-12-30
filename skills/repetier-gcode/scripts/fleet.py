"""Private fleet registry, approved-profile slicing and dry-run assignment. No printer writes."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

import gcode

# Local-only default outside this skill/repository. No credentials, URLs, or job files in registry.
DEFAULT_REGISTRY = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")) / "repetier-gcode" / "printers.json"
SUPPORTED_FLAVORS = frozenset({"marlin", "marlin2", "repetier", "reprap", "sprinter", "smoothie", "klipper"})
MARKER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


def label(value, kind):
    if not isinstance(value, str) or not MARKER.fullmatch(value):
        raise ValueError(f"Invalid {kind}; use a short local label (letters/digits/._-)")
    return value


def exact_slug(value):
    if not isinstance(value, str) or not value or value != value.strip() or value in (".", "..") or any(c in value for c in ("/", "\\", "%", "?", "#", "\r", "\n", "\x00")):
        raise ValueError("Use the exact discovered printer slug")
    return value


def plain(value, name):
    if not isinstance(value, str) or not value.strip() or len(value) > 150 or any(c in value for c in "\r\n\x00"):
        raise ValueError(f"Missing/invalid {name}")
    return value.strip()


def finite(value, name, minimum=0, positive=False):
    try:
        if isinstance(value, bool):
            raise ValueError
        n = float(value)
    except (ValueError, TypeError) as e:
        raise ValueError(f"{name} must be a finite number") from e
    if not math.isfinite(n) or n < minimum or (positive and n <= minimum):
        raise ValueError(f"Invalid {name}")
    return n


def sha(data):
    return hashlib.sha256(data).hexdigest()


def local_file(value, name):
    p = Path(value).expanduser()
    if not p.is_absolute() or not p.is_file():
        raise ValueError(f"{name} must be an existing absolute local file")
    return p.resolve()


def read_profile(path):
    data = path.read_bytes()
    return gcode.parse_ini_text(data.decode("utf-8-sig")), sha(data)


def polygon(value):
    points = []
    for token in value.split(","):
        m = re.fullmatch(r"\s*([+-]?[\d.]+)x([+-]?[\d.]+)\s*", token)
        if not m:
            raise ValueError("Unsupported bed_shape in approved INI")
        x, y = (float(v) for v in m.groups())
        if not math.isfinite(x) or not math.isfinite(y):
            raise ValueError("Non-finite bed coordinates")
        points.append([x, y])
    if len(points) < 3 or abs(sum(a[0]*b[1]-a[1]*b[0] for a,b in zip(points, points[1:]+points[:1]))) < 1e-9:
        raise ValueError("Invalid bed polygon")
    xs, ys = zip(*points)
    return points, [max(xs)-min(xs), max(ys)-min(ys)]


def geometry(ini):
    if ini.get("printer_technology", "").upper() != "FFF":
        raise ValueError("Only exported PrusaSlicer FFF profiles are supported by this slicer wrapper")
    flavor = ini.get("gcode_flavor", "").lower()
    if flavor not in SUPPORTED_FLAVORS:
        raise ValueError("This G-code flavor is not supported by the wrapper; monitor-only or use a separately verified slicer workflow")
    try:
        points, span = polygon(ini.get("bed_shape", ""))
        nozzle = finite(ini.get("nozzle_diameter"), "single installed nozzle diameter", positive=True)
        height = finite(ini.get("max_print_height"), "maximum print height", positive=True)
        diameter = finite(ini.get("filament_diameter"), "single filament diameter", positive=True)
    except ValueError:
        raise
    return {"bed_polygon_mm": points, "bounding_box_mm": span + [height], "nozzle_mm": nozzle,
            "filament_diameter_mm": diameter, "gcode_flavor": flavor}


def validate_macros(ini):
    if any(v.strip() for k,v in ini.items() if k.startswith("post_process")):
        raise ValueError("Post-processing hooks are not allowed")
    if not ini.get("start_gcode", "").strip() or not ini.get("end_gcode", "").strip():
        raise ValueError("Approved local start/end G-code required")
    flows = []
    for key, val in ini.items():
        if key.endswith("gcode") and key != "binary_gcode":
            for line in val.replace(r"\n", "\n").splitlines():
                stripped = line.split(";", 1)[0].strip()
                if not stripped:
                    continue
                cmd, args = gcode.values_from_code(line)
                if cmd is None:
                    raise ValueError("Unrecognized local macro/conditional command; use a separately reviewed compatible profile")
                if cmd in gcode.DANGEROUS:
                    raise ValueError(f"Disallowed {cmd} in approved profile")
                if cmd == "M221":
                    v = args.get("S")
                    if v is None or not math.isfinite(v) or not 0 < v <= 200 or re.search(r"\bS\s*\d", stripped, re.I) is None:
                        raise ValueError("Unsupported nonliteral/invalid flow command in approved profile")
                    flows.append(v)
    multiplier = finite(ini.get("extrusion_multiplier"), "approved extrusion_multiplier", positive=True)
    if any(v != 100 for v in flows) and multiplier != 1:
        raise ValueError("Avoid duplicate flow compensation in profile and macros")
    return flows


def thermal_limits(ini, heated_bed):
    hot = max(finite(ini.get(k), k, positive=True) for k in ("temperature", "first_layer_temperature"))
    bed = max(finite(ini.get(k), k) for k in ("bed_temperature", "first_layer_bed_temperature"))
    if not heated_bed and bed != 0:
        raise ValueError("Only use zero bed target for a printer enrolled without heated bed")
    return hot, bed


def profile_record(value, heated_bed):
    path = local_file(value, "Approved INI")
    ini, digest = read_profile(path)
    geom = geometry(ini)
    material = plain(ini.get("filament_type"), "filament_type")
    validate_macros(ini)
    thermal_limits(ini, heated_bed)
    return {"path": str(path), "sha256": digest, "material": material}, geom


def make_printer(args):
    model = plain(args.model, "model")
    firmware = plain(args.firmware, "firmware")
    result = {"name": plain(args.name, "display name"), "model": model, "firmware": firmware,
              "technology": args.technology, "slicer": None, "geometry": None,
              "capabilities": {"single_extruder": None, "heated_bed": None, "offline_slice": False}, "profiles": {}}
    if not args.profile:
        if args.slicer or args.heated_bed is not None:
            raise ValueError("For slicer enrollment provide approved material profiles; otherwise omit slicer settings for monitoring")
        return result
    if args.technology != "fff" or not args.slicer or args.heated_bed is None:
        raise ValueError("Slicing enrollment requires FFF, approved PrusaSlicer executable, profiles and explicit heated-bed capability")
    exe = local_file(args.slicer, "Approved PrusaSlicer executable")
    heated = args.heated_bed == "yes"
    result["slicer"] = {"family": "prusa", "executable": str(exe)}
    result["capabilities"] = {"single_extruder": True, "heated_bed": heated, "offline_slice": True}
    for spec in args.profile:
        key, sep, path = spec.partition("=")
        if not sep:
            raise ValueError("Use --profile PROFILE_LABEL=/absolute/path.ini")
        key = label(key, "profile label")
        if key in result["profiles"]:
            raise ValueError("Duplicate profile label")
        rec, geom = profile_record(path, heated)
        if result["geometry"] is not None and geom != result["geometry"]:
            raise ValueError("Profiles disagree on physical machine geometry, nozzle, filament diameter or G-code flavor")
        result["geometry"] = geom
        result["profiles"][key] = rec
    return result


def load_registry(path):
    if not path.exists():
        return {"schema": 1, "servers": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError) as e:
        raise ValueError("Private registry could not be read; refusing to replace it") from e
    if not isinstance(data, dict) or data.get("schema") != 1 or not isinstance(data.get("servers"), dict):
        raise ValueError("Unexpected registry format; refusing to replace it")
    return data


def enroll(path, server, slug, record, replace=False):
    server, slug = label(server, "server alias"), exact_slug(slug)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Serialize local writes; a stale lock is deliberately not automatically removed.
    lock = path.with_name(path.name + ".lock")
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError as e:
        raise ValueError("Registry is locked; verify no writer is active") from e
    os.close(fd)
    temp_name = None
    try:
        data = load_registry(path)
        printers = data["servers"].setdefault(server, {})
        if slug in printers and not replace:
            raise ValueError("Exact printer is already enrolled; explicitly replace to reapprove full entry")
        printers[slug] = record
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as f:
            temp_name = f.name
            json.dump(data, f, indent=2, ensure_ascii=False, allow_nan=False)
            f.write("\n")
        os.chmod(temp_name, 0o600)
        os.replace(temp_name, path)
        temp_name = None
    finally:
        if temp_name:
            Path(temp_name).unlink(missing_ok=True)
        lock.unlink(missing_ok=True)


def printer_at(data, server, slug):
    server, slug = label(server, "server alias"), exact_slug(slug)
    try:
        entry = data["servers"][server][slug]
    except KeyError as e:
        raise ValueError("Exact server/printer is not enrolled") from e
    if not isinstance(entry, dict):
        raise ValueError("Invalid local printer record")
    return entry


def choose_profile(entry, material, profile=None):
    material = plain(material, "material")
    profiles = entry.get("profiles", {})
    if not profiles or not entry.get("capabilities", {}).get("offline_slice"):
        raise ValueError("No approved slicer profile; printer is monitor-only")
    matches = [(k, r) for k, r in profiles.items() if r.get("material", "").casefold() == material.casefold() and (profile is None or k == profile)]
    if len(matches) != 1:
        raise ValueError("Material/profile not enrolled or ambiguous; choose an exact profile label")
    return matches[0]


def verified_config(entry, material, profile=None):
    key, rec = choose_profile(entry, material, profile)
    path = local_file(rec["path"], "Approved INI")
    ini, digest = read_profile(path)
    if digest != rec["sha256"]:
        raise ValueError("Approved profile changed on disk; review and explicitly re-enroll")
    if geometry(ini) != entry.get("geometry"):
        raise ValueError("Approved profile no longer matches enrolled physical printer")
    if ini.get("filament_type", "").casefold() != material.casefold():
        raise ValueError("Approved profile material mismatch")
    flows = validate_macros(ini)
    limits = thermal_limits(ini, entry["capabilities"]["heated_bed"])
    return key, ini, digest, flows, limits


def override_config(ini, args, nozzle):
    config = dict(ini)
    # Plain G-code only. Preserve other approved machine/filament/material settings verbatim.
    config["binary_gcode"] = "0"
    if args.layer_height is not None:
        maximum = nozzle * .8
        minimum = .05
        if ini.get("max_layer_height"):
            n = finite(ini["max_layer_height"], "profile max layer")
            if n:
                maximum = min(maximum, n)
        if ini.get("min_layer_height"):
            n = finite(ini["min_layer_height"], "profile min layer")
            if n:
                minimum = max(minimum, n)
        config["layer_height"] = gcode.finite_range(args.layer_height, minimum, maximum, "layer height")
    if args.first_layer_height is not None:
        config["first_layer_height"] = gcode.finite_range(args.first_layer_height, .05, nozzle*.8, "first layer")
    if args.perimeters is not None:
        if not 1 <= args.perimeters <= 12:
            raise ValueError("perimeters must be 1–12")
        config["perimeters"] = str(args.perimeters)
    if args.fill_density is not None:
        config["fill_density"] = gcode.finite_range(args.fill_density, 0, 100, "fill density") + "%"
    if args.supports is not None:
        config["support_material"] = "1" if args.supports == "on" else "0"
    return config


def validate_artifact(report, flows, limits, heated):
    if report["warnings"]:
        raise ValueError("Generated commands require independent review; no output created")
    targets = report["command_targets"]
    flow_targets = targets.get("M221 S", {}).get("values", [])
    if any(v not in [100.0] + flows for v in flow_targets) or (flows and any(v != 100 for v in flows) and not any(v != 100 for v in flow_targets)):
        raise ValueError("Generated flow does not match approved profile")
    hot, bed = limits
    hot_targets = []
    bed_targets = []
    for name, info in targets.items():
        cmd = name.split()[0]
        if cmd in ("M104", "M109", "M140", "M190"):
            upper = hot if cmd in ("M104", "M109") else bed
            if any(not math.isfinite(v) or not 0 <= v <= upper for v in info["values"]):
                raise ValueError("Generated heater target exceeds approved profile")
            (hot_targets if cmd in ("M104", "M109") else bed_targets).extend(info["values"])
    if not any(v > 0 for v in hot_targets):
        raise ValueError("No positive hotend target found")
    if heated and bed > 0 and not any(v > 0 for v in bed_targets):
        raise ValueError("No positive approved bed target found")


def slice_model(data, args):
    entry = printer_at(data, args.server, args.printer_slug)
    key, ini, digest, flows, limits = verified_config(entry, args.material, args.profile)
    if entry["slicer"].get("family") != "prusa":
        raise ValueError("Unsupported slicer family")
    config = override_config(ini, args, entry["geometry"]["nozzle_mm"])
    exe = local_file(entry["slicer"]["executable"], "Approved slicer executable")
    model = Path(args.model).resolve()
    out = Path(args.output).resolve()
    if not model.is_file() or model.suffix.lower() != ".stl":
        raise ValueError("Provide trusted geometry-only STL")
    if out.exists() or out.suffix.lower() != ".gcode" or not out.parent.is_dir():
        raise ValueError("Output must be a new .gcode file in an existing directory")
    with tempfile.TemporaryDirectory(prefix="repetier-fleet-slice-") as tmp:
        ini_path, artifact = Path(tmp) / "derived.ini", Path(tmp) / "result.gcode"
        ini_path.write_text("\n".join(f"{k} = {v}" for k,v in config.items())+"\n", encoding="utf-8")
        run = subprocess.run([str(exe), "--load", str(ini_path), "--export-gcode", "--output", str(artifact), str(model)],
                             capture_output=True, text=True, errors="replace", timeout=600)
        if run.returncode or not artifact.is_file() or not artifact.stat().st_size:
            raise ValueError(f"Slicing failed (exit {run.returncode}); no output created")
        report = gcode.inspect(artifact)
        validate_artifact(report, flows, limits, entry["capabilities"]["heated_bed"])
        with out.open("xb") as f, artifact.open("rb") as src:
            shutil.copyfileobj(src, f)
        report.update({"server_alias": args.server, "printer_slug": args.printer_slug, "profile_label": key,
                       "material": args.material, "local_profile_sha256": digest, "derived_profile_sha256": sha(ini_path.read_bytes()),
                       "input_sha256": sha(model.read_bytes()), "output": str(out), "physical_print_started": False,
                       "slicer_notice": (run.stdout + "\n" + run.stderr)[-4000:]})
        return report


def parse_time(value):
    # Match only explicit unit-bearing normal-mode slicer estimates.
    if not isinstance(value, str):
        return None
    tokens = re.findall(r"(\d+)\s*([dhms])", value.lower())
    if not tokens or len({unit for _, unit in tokens}) != len(tokens) or re.sub(r"\d+\s*[dhms]", "", value.lower()).strip():
        return None
    return sum(int(n) * {"d":86400, "h":3600, "m":60, "s":1}[u] for n,u in tokens)


def unique_meta(meta, key):
    values = meta.get(key) or []
    return values[0] if len(values) == 1 else None


def cost_estimate(path, price_per_kg, machine_per_hour):
    report = gcode.inspect(path)
    meta = report["metadata"]
    seconds = parse_time(unique_meta(meta, "estimated printing time (normal mode)") or unique_meta(meta, "estimated printing time"))
    raw = unique_meta(meta, "filament used [g]")
    try:
        grams = finite(raw, "estimated filament grams")
    except ValueError:
        grams = None
    material_cost = None if grams is None or price_per_kg is None else grams/1000 * price_per_kg
    machine_cost = None if seconds is None or machine_per_hour is None else seconds/3600 * machine_per_hour
    return {"file": Path(path).name, "sha256": report["sha256"], "estimated_seconds": seconds, "estimated_grams": grams,
            "material_cost": material_cost, "machine_cost": machine_cost,
            "combined_before_other_expenses": None if material_cost is None or machine_cost is None else material_cost + machine_cost,
            "source": "Slicer comments, not measured consumption/time. Costs use caller rates in their currency, before other expenses."}


def plan_requests(data, server, requests, status_rows):
    """Give explicit compatible candidate sets; no inferred schedules or queue writes."""
    server = label(server, "server alias")
    printers = data["servers"].get(server, {})
    if not isinstance(requests, list) or not isinstance(status_rows, list):
        raise ValueError("Requests and snapshots must be lists")
    statuses = {}
    for s in status_rows:
        if not isinstance(s, dict) or not isinstance(s.get("printer_slug"), str):
            raise ValueError("Malformed per-printer snapshot")
        slug = exact_slug(s["printer_slug"])
        if slug in statuses:
            raise ValueError("Duplicate snapshot; cannot infer availability")
        statuses[slug] = s
    plan = []
    for job in requests:
        if not isinstance(job, dict):
            raise ValueError("Malformed request")
        ident = plain(job.get("id"), "request id")
        mat = plain(job.get("material"), "material")
        nozzle = finite(job.get("nozzle_mm"), "required nozzle", positive=True)
        dims = job.get("required_envelope_mm")
        if not isinstance(dims, list) or len(dims) != 3:
            raise ValueError("Specify required envelope [X,Y,Z] (as oriented)")
        dims = [finite(n, "required dimension", positive=True) for n in dims]
        qty = job.get("quantity")
        if not isinstance(qty, int) or isinstance(qty, bool) or qty < 1:
            raise ValueError("Specify positive integer quantity")
        est = job.get("estimated_seconds_per_unit")
        if est is not None:
            est = finite(est, "estimated seconds", positive=True)
        row = {"request": ident, "quantity": qty, "estimated_total_seconds_if_sequential": None if est is None else qty*est,
               "potential_matches": [], "excluded": []}
        for slug, entry in printers.items():
            reasons, unknown = [], []
            g = entry.get("geometry")
            if not entry.get("capabilities", {}).get("offline_slice") or not g:
                reasons.append("no approved slicing profile/geometry")
            else:
                if g["nozzle_mm"] != nozzle:
                    reasons.append("nozzle mismatch")
                if any(needed > size for needed,size in zip(dims,g["bounding_box_mm"])):
                    reasons.append("exceeds bounding envelope")
                profiles = [k for k,v in entry.get("profiles",{}).items() if v.get("material","").casefold() == mat.casefold()]
                if not profiles:
                    reasons.append("material not enrolled")
                else:
                    try:
                        for key in profiles:
                            verified_config(entry, mat, key)
                    except (OSError, ValueError):
                        reasons.append("profile changed/unavailable; reapprove")
            status = statuses.get(slug)
            if not status or status.get("error"):
                unknown.append("no usable status snapshot")
            else:
                try:
                    at = datetime.fromisoformat(status.get("retrieved_at_utc", "").replace("Z", "+00:00"))
                    age = (datetime.now(timezone.utc) - at).total_seconds()
                    if not -5 <= age <= 120:
                        unknown.append("snapshot older than two minutes or future-dated")
                except (TypeError, AttributeError, ValueError):
                    unknown.append("snapshot retrieval time unavailable")
                online = status.get("online_as_reported", status.get("online"))
                if online is False or online == 0:
                    reasons.append("reported offline")
                elif online != 1:
                    unknown.append("online state unavailable")
                jobstate = (status.get("job") or {})
                active = jobstate.get("name", jobstate.get("filename")) if isinstance(jobstate, dict) else jobstate
                state = jobstate.get("state_as_reported", jobstate.get("jobstate")) if isinstance(jobstate, dict) else status.get("jobstate")
                root_state = status.get("state")
                idle_states = (None, "", "none", "idle", "stored")
                norm_state = state.lower() if isinstance(state, str) else state
                norm_root = root_state.lower() if isinstance(root_state, str) else root_state
                if active not in (None, "", "none") or norm_state not in idle_states or norm_root not in idle_states:
                    reasons.append("reported active/busy or unresolved job")
                elif active != "none":
                    unknown.append("idle job identity not established")
            if reasons or unknown:
                row["excluded"].append({"printer_slug":slug,"reasons":reasons,"unknown":unknown})
            else:
                row["potential_matches"].append({"printer_slug":slug,"profile_labels":profiles, "needs_operator_and_fit_review":True})
        plan.append(row)
    return {"server_alias":server,"requests":plan,"physical_actions":0,
            "limitations":"Bounding envelope is necessary, not sufficient: no placement, orientation change, purge/collision, thermal or material availability proof. Snapshot can be stale. Select and review each candidate; no autoqueue, reservation or schedule."}


def selection(p):
    p.add_argument("--server", required=True, help="Exact local server alias")
    p.add_argument("--printer-slug", required=True, help="Exact discovered printer slug")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY, help="Private local registry (never commit)")
    sub = p.add_subparsers(dest="action", required=True)
    e = sub.add_parser("enroll")
    selection(e)
    e.add_argument("--name", required=True); e.add_argument("--model", required=True); e.add_argument("--firmware", required=True)
    e.add_argument("--technology", choices=("fff","resin","other"), required=True)
    e.add_argument("--slicer", help="Exact approved PrusaSlicer executable")
    e.add_argument("--heated-bed", choices=("yes","no"))
    e.add_argument("--profile", action="append", default=[], help="PROFILE_LABEL=/absolute/path.ini; repeat")
    e.add_argument("--replace", action="store_true", help="Explicitly reapprove entire existing record")
    sub.add_parser("list")
    s = sub.add_parser("show"); selection(s)
    a = sub.add_parser("slice"); selection(a)
    a.add_argument("--material", required=True); a.add_argument("--profile", help="Exact enrolled profile label if ambiguous")
    a.add_argument("--output", required=True); a.add_argument("model")
    a.add_argument("--layer-height", type=float); a.add_argument("--first-layer-height", type=float)
    a.add_argument("--perimeters",type=int); a.add_argument("--fill-density",type=float); a.add_argument("--supports",choices=("on","off"))
    c = sub.add_parser("compare")
    c.add_argument("files",nargs="+"); c.add_argument("--price-per-kg",type=float); c.add_argument("--machine-per-hour",type=float)
    d = sub.add_parser("plan")
    d.add_argument("--server",required=True); d.add_argument("--requests",type=Path,required=True); d.add_argument("--snapshots",type=Path,required=True)
    args=p.parse_args(argv)
    try:
        path=args.registry.expanduser().resolve()
        if args.action=="enroll":
            result=make_printer(args)
            enroll(path,args.server,args.printer_slug,result,args.replace)
            output={"server_alias":args.server,"printer_slug":args.printer_slug,"profile_labels":list(result["profiles"]), "enrolled":True,"physical_actions":0}
        elif args.action=="compare":
            kg=None if args.price_per_kg is None else finite(args.price_per_kg,"price per kg")
            hour=None if args.machine_per_hour is None else finite(args.machine_per_hour,"machine rate")
            output=[cost_estimate(f,kg,hour) for f in args.files]
        else:
            data=load_registry(path)
            if args.action=="list":
                output=[{"server_alias":server,"printer_slug":slug, "name":v.get("name"),"technology":v.get("technology"), "profile_labels":list(v.get("profiles",{}))} for server,rows in data["servers"].items() for slug,v in rows.items()]
            elif args.action=="show":
                output=printer_at(data,args.server,args.printer_slug)
            elif args.action=="slice":
                output=slice_model(data,args)
            else:
                req=json.loads(args.requests.read_text(encoding="utf-8"))
                snap=json.loads(args.snapshots.read_text(encoding="utf-8"))
                if isinstance(snap,dict):
                    snap=snap.get("printers")
                output=plan_requests(data,args.server,req,snap)
        print(json.dumps(output,indent=2,ensure_ascii=False,allow_nan=False))
    except (ValueError,OSError,UnicodeError,KeyError,subprocess.TimeoutExpired) as e:
        print(f"Stopped: {type(e).__name__}: {e}",file=sys.stderr)
        return 2
    return 0


if __name__=="__main__":
    sys.exit(main())
