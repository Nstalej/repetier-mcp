"""Offline G-code inspection and PrusaSlicer wrapper; no printer connection."""
import argparse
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

PROFILES = Path(__file__).resolve().parents[1] / "references/profiles.json"
META_KEYS = {"layer_height", "first_layer_height", "nozzle_diameter", "filament_type",
             "filament_diameter", "filament_density", "temperature", "first_layer_temperature",
             "bed_temperature", "first_layer_bed_temperature", "extrusion_multiplier",
             "z_offset", "retract_length", "retract_speed", "fill_density", "fill_pattern",
             "perimeters", "support_material", "support_material_style", "external_perimeter_speed",
             "extrusion_width", "first_layer_extrusion_width", "filament_max_volumetric_speed"}
DANGEROUS = {"M302", "M500", "M501", "M502", "M851", "M206", "M303", "M112", "M997",
             "M211", "M42", "M92", "M906", "M280", "M30"}
COMMAND = re.compile(r"^\s*(?:N\d+\s*)?([GM]\d+)(?=\s|[A-Z]|$)", re.I)
NUMBER = r"([+-]?(?:\d+(?:\.\d*)?|\.\d+))"


def values_from_code(line):
    code = line.split(";", 1)[0].strip()
    m = COMMAND.match(code)
    if not m:
        return None, {}
    cmd = m.group(1).upper()
    args = {x.upper(): float(y) for x, y in re.findall(r"([A-Za-z])\s*" + NUMBER, code[m.end():])}
    return cmd, args


def inspect(path):
    path = Path(path)
    meta, commands, warnings = {}, {}, []
    digest = hashlib.sha256()
    layers = lines = 0
    with path.open("rb") as f:
        for raw in f:
            lines += 1
            digest.update(raw)
            if b"\x00" in raw:
                raise ValueError("Binary G-code is unsupported")
            line = raw.decode("utf-8", errors="replace")
            if line.startswith(";LAYER_CHANGE"):
                layers += 1
            if line.lstrip().startswith(";"):
                text = line.lstrip()[1:].strip()
                if "=" in text:
                    key, val = (x.strip() for x in text.split("=", 1))
                    if (key in META_KEYS or key.startswith("estimated printing time")
                            or key.startswith("filament used")):
                        # Limit output to scalar reports, never dump embedded scripts or logs.
                        items = meta.setdefault(key, [])
                        if val not in items and len(items) < 8:
                            items.append(val[:160])
                continue
            cmd, args = values_from_code(line)
            if cmd in DANGEROUS:
                warnings.append({"line": lines, "command": cmd, "reason": "requires independent review; not permitted in generated artifact"})
            if cmd in {"M104", "M109", "M140", "M190", "M220", "M221"}:
                for field in ("S", "R"):
                    if field in args:
                        key = cmd + " " + field
                        row = commands.setdefault(key, {"values": [], "occurrences": 0, "first_line": lines})
                        row["occurrences"] += 1
                        val = args[field]
                        if val not in row["values"]:
                            row["values"].append(val)
                if not ("S" in args or "R" in args):
                    warnings.append({"line": lines, "command": cmd, "reason": "no numeric target parsed"})
    return {"sha256": digest.hexdigest(), "lines": lines, "layer_change_markers": layers,
            "metadata": {k: meta.get(k) for k in sorted(META_KEYS | set(meta))},
            "command_targets": commands, "warnings": warnings,
            "limitations": "metadata and commanded targets only; not a motion/collision, thermal, or print-quality certification"}


def parse_ini_text(text):
    settings = {}
    for n, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith(("#", ";")):
            continue
        if "=" not in stripped or stripped.startswith("["):
            raise ValueError(f"Expected one flat exported INI, line {n}")
        k, v = (x.strip() for x in stripped.split("=", 1))
        if not re.fullmatch(r"[A-Za-z0-9_]+", k) or k in settings:
            raise ValueError(f"Invalid or duplicate INI setting, line {n}")
        settings[k] = v
    return settings


def read_ini(path):
    return parse_ini_text(Path(path).read_text(encoding="utf-8-sig"))


def validate_base(base, preset):
    settings = preset["settings"]
    for k in ("bed_shape", "max_print_height", "nozzle_diameter", "filament_type",
              "gcode_flavor"):
        if base.get(k) != settings[k]:
            raise ValueError(f"Approved profile does not match {k}; check machine/material")
    if base.get("post_process", "").strip():
        raise ValueError("Post-processing hooks are not allowed")
    if not base.get("start_gcode", "").strip() or not base.get("end_gcode", "").strip():
        raise ValueError("Approved local start/end G-code are required")
    if settings["filament_type"] == "PLA" and "z_offset" not in base:
        raise ValueError("PLA requires an explicitly calibrated local z_offset")
    flow = []
    for k, v in base.items():
        if k.endswith("gcode") and k != "binary_gcode":
            for row in v.replace(r"\n", "\n").splitlines():
                cmd, args = values_from_code(row)
                if cmd in DANGEROUS:
                    raise ValueError(f"Disallowed {cmd} in {k}")
                if k == "start_gcode" and cmd == "M221":
                    flow.append(args.get("S"))
    if flow != [float(preset["expected_start_flow"])]:
        raise ValueError("Start macro must contain the one approved M221 flow value; avoid double compensation")


def finite_range(x, lo, hi, name):
    x = float(x)
    if not math.isfinite(x) or not lo <= x <= hi:
        raise ValueError(f"{name} must be within {lo} to {hi}")
    return str(x)


def combined_profile(base, preset, args):
    validate_base(base, preset)
    result = {**base, **preset["settings"]}
    if args.layer_height is not None:
        result["layer_height"] = finite_range(args.layer_height, .1, .2, "layer height")
    if args.first_layer_height is not None:
        result["first_layer_height"] = finite_range(args.first_layer_height, .1, .28, "first layer")
    if args.perimeters is not None:
        if not 1 <= args.perimeters <= 12:
            raise ValueError("perimeters must be 1–12")
        result["perimeters"] = str(args.perimeters)
    if args.fill_density is not None:
        result["fill_density"] = finite_range(args.fill_density, 0, 100, "fill density") + "%"
    if args.supports is not None:
        result["support_material"] = "1" if args.supports == "on" else "0"
    return result


def slice_model(args):
    model, out = Path(args.model).resolve(), Path(args.output).resolve()
    if not model.is_file() or model.suffix.lower() != ".stl":
        raise ValueError("Provide an existing trusted geometry-only STL")
    if out.suffix.lower() != ".gcode" or out.exists():
        raise ValueError("Choose a new .gcode output (no overwrite)")
    if not out.parent.is_dir():
        raise ValueError("Output parent directory must exist")
    profile = Path(args.profile).resolve()
    preset = json.loads(PROFILES.read_text(encoding="utf-8"))[args.preset]
    config = combined_profile(read_ini(profile), preset, args)
    exe = shutil.which(args.slicer) or str(Path(args.slicer).resolve())
    if not Path(exe).is_file():
        raise ValueError("Approved slicer executable not found")
    with tempfile.TemporaryDirectory(prefix="repetier-slice-") as tmp:
        ini, artifact = Path(tmp) / "derived.ini", Path(tmp) / "result.gcode"
        ini.write_text("\n".join(f"{k} = {v}" for k, v in config.items()) + "\n", encoding="utf-8")
        # Fixed argv, no shell or post-processing; nothing calls Repetier.
        run = subprocess.run([exe, "--load", str(ini), "--export-gcode",
                              "--output", str(artifact), str(model)],
                             capture_output=True, text=True, errors="replace", timeout=600)
        if run.returncode or not artifact.is_file() or artifact.stat().st_size == 0:
            raise ValueError(f"Slicer failed (exit {run.returncode}); no artifact written")
        report = inspect(artifact)
        if report["warnings"]:
            raise ValueError("Generated commands need independent review; no artifact written")
        flow_targets = report["command_targets"].get("M221 S", {}).get("values", [])
        expected_flow = float(preset["expected_start_flow"])
        if not flow_targets or flow_targets[0] != expected_flow or any(v not in (expected_flow, 100.0) for v in flow_targets):
            raise ValueError("Generated flow commands do not match approved profile; no artifact written")
        thermal_max = {"M104": max(float(config["temperature"]), float(config["first_layer_temperature"])),
                       "M109": max(float(config["temperature"]), float(config["first_layer_temperature"])),
                       "M140": max(float(config["bed_temperature"]), float(config["first_layer_bed_temperature"])),
                       "M190": max(float(config["bed_temperature"]), float(config["first_layer_bed_temperature"]))}
        for key, info in report["command_targets"].items():
            cmd = key.split()[0]
            if cmd in thermal_max and any(not 0 <= v <= thermal_max[cmd] for v in info["values"]):
                raise ValueError("Generated heater target exceeds selected preset; no artifact written")
        if not any(k.startswith(("M104 ", "M109 ")) for k in report["command_targets"]):
            raise ValueError("No hotend target found; no artifact written")
        if not any(k.startswith(("M140 ", "M190 ")) for k in report["command_targets"]):
            raise ValueError("No bed target found; no artifact written")
        with out.open("xb") as f, artifact.open("rb") as source:
            shutil.copyfileobj(source, f)
        report.update({"preset": args.preset, "output": str(out), "slicer_notice": (run.stdout + "\n" + run.stderr)[-4000:],
                       "input_sha256": hashlib.sha256(model.read_bytes()).hexdigest(),
                       "local_profile_sha256": hashlib.sha256(profile.read_bytes()).hexdigest(),
                       "derived_profile_sha256": hashlib.sha256(ini.read_bytes()).hexdigest(),
                       "physical_print_started": False})
        return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    a = sub.add_parser("inspect")
    a.add_argument("file")
    a = sub.add_parser("slice")
    a.add_argument("model")
    a.add_argument("--slicer", required=True)
    a.add_argument("--profile", required=True)
    a.add_argument("--preset", choices=("x1-petg", "x1-pla"), required=True)
    a.add_argument("--output", required=True)
    a.add_argument("--layer-height", type=float)
    a.add_argument("--first-layer-height", type=float)
    a.add_argument("--perimeters", type=int)
    a.add_argument("--fill-density", type=float)
    a.add_argument("--supports", choices=("on", "off"))
    args = p.parse_args()
    try:
        output = inspect(args.file) if args.command == "inspect" else slice_model(args)
        print(json.dumps(output, indent=2, ensure_ascii=False))
    except (ValueError, OSError, subprocess.TimeoutExpired) as error:
        print(f"Stopped: {type(error).__name__}: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
