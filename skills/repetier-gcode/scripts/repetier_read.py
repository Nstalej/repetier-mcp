"""Read-only Repetier-Server status and job snapshots. No mutations."""
import argparse
from datetime import datetime, timezone
import json
import math
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

ALLOWED = frozenset(("listPrinter", "stateList", "listJobs"))


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def endpoint(base, slug, action, api_key=""):
    if action not in ALLOWED:
        raise ValueError("Only read-only actions are permitted")
    u = urllib.parse.urlsplit(base)
    if (u.scheme not in ("http", "https") or not u.hostname
            or u.username or u.password or u.query or u.fragment):
        raise ValueError("Provide a valid explicit Repetier base URL without credentials")
    if u.scheme == "http" and u.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise ValueError("Non-loopback requests require HTTPS; use existing MCP for private HTTP")
    if (not slug and action != "listPrinter") or (slug and (any(c in slug for c in ("/", "\\", "?", "#", "%")) or slug in (".", ".."))):
        raise ValueError("Provide the exact printer slug")
    params = {"a": action, "data": "{}"}
    if api_key:
        params["apikey"] = api_key
    return base.rstrip("/") + "/printer/api/" + urllib.parse.quote(slug, safe="") + "?" + urllib.parse.urlencode(params)


def request(base, slug, action, api_key="", opener=None):
    url = endpoint(base, slug, action, api_key)
    opener = opener or urllib.request.build_opener(NoRedirect(), urllib.request.ProxyHandler({}))
    try:
        with opener.open(urllib.request.Request(url, method="GET"), timeout=8) as r:
            payload = json.loads(r.read(4_194_305))
        if isinstance(payload, dict) and payload.get("error"):
            raise ValueError("Repetier returned an error; check local access")
        return payload
    except (urllib.error.URLError, OSError, ValueError) as e:
        # URL can contain a credential; never include URL, response body, or raw exception text.
        raise RuntimeError("Repetier read failed (" + type(e).__name__ + ")") from None


def num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


def temperature(row):
    if not isinstance(row, dict):
        row = {}
    return {y: num(row.get(x)) for x, y in (("tempRead", "actual_C"), ("tempSet", "target_C"), ("output", "output_percent_as_reported"))}


def snapshot(raw, listed=None):
    if not isinstance(raw, dict):
        raise ValueError("Unexpected stateList response shape; do not infer status")
    if "data" in raw and isinstance(raw["data"], dict):
        raw = raw["data"]
    listed = listed if isinstance(listed, dict) else {}
    # Repetier Server also returns {printer_slug: {extruder, heatedBeds, ...}}.
    slug = listed.get("slug")
    if slug and isinstance(raw.get(slug), dict):
        raw = raw[slug]
    elif slug and not any(k in raw for k in ("temp", "extruder", "heatedBeds", "heatedBed", "state", "condition", "activeJob", "x", "y", "z")):
        raise ValueError("stateList did not contain the exact printer or recognized legacy state")
    temps = raw.get("temp")
    temps = temps if isinstance(temps, dict) else {}
    ext = temps.get("extruder", raw.get("extruder"))
    bed = temps.get("bed", raw.get("heatedBeds", raw.get("heatedBed")))
    ext = ext if isinstance(ext, list) else []
    beds = bed if isinstance(bed, list) else [bed] if isinstance(bed, dict) else []
    bed = beds[0] if beds else None
    state = raw.get("state")  # not assumed to be present or proof of connectivity
    active_name = raw.get("activeJob")
    if active_name in (None, "") and listed.get("job") is not None:
        active_name = listed.get("job")
    return {"retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
            "online_as_reported": listed.get("online"),
            "state_code_as_reported": state,
            "condition_code_as_reported": raw.get("condition"),
            "flow_percent_as_reported": num(raw.get("flowMultiply")),
            "speed_percent_as_reported": num(raw.get("speedMultiply")),
            "axis_homed_as_reported": {a: raw.get("has" + a.upper() + "Home") for a in ("x", "y", "z")},
            "printer_slug": slug,
            "hotend": temperature(ext[0] if ext else None),
            "bed": temperature(bed),
            "hotends": [temperature(row) for row in ext],
            "beds": [temperature(row) for row in beds],
            "position_as_reported": {a: num(raw.get(a)) for a in ("x", "y", "z")},
            "job": {"name": active_name, "id": raw.get("jobid", listed.get("jobid")),
                    "state_as_reported": listed.get("jobstate"),
                    "progress_as_reported": num(raw.get("done", listed.get("done"))),
                    "printTime_s_as_reported": num(raw.get("printTime", listed.get("printTime"))),
                    "printedTimeComp_s_as_reported": num(raw.get("printedTimeComp", listed.get("printedTimeComp")))},
            "note": "null means unavailable; retrieval time is not sensor sample time. No physical safety or completion assessment."}


def printer_rows(raw):
    if isinstance(raw, dict):
        raw = raw.get("data")
    if not isinstance(raw, list):
        raise ValueError("Unexpected listPrinter response shape; cannot confirm printer")
    rows = []
    seen = set()
    for row in raw:
        if not isinstance(row, dict) or not isinstance(row.get("slug"), str) or not row["slug"]:
            raise ValueError("listPrinter returned invalid identity")
        if row["slug"] in seen:
            raise ValueError("Duplicate exact printer slug; cannot safely route")
        seen.add(row["slug"])
        rows.append(row)
    return rows


def select_printer(raw, slug):
    matches = [x for x in printer_rows(raw) if x["slug"] == slug]
    if len(matches) != 1:
        raise ValueError("Exact printer not found or ambiguous")
    return matches[0]


def list_printers(base, key=""):
    # Global route, verified on Repetier Server; no guessed/default printer.
    return printer_rows(request(base, "", "listPrinter", key))


def fleet_status(base, rows, key="", limit=16):
    snapshots = []
    for row in rows[:limit]:
        slug = row["slug"]
        if row.get("online") in (False, 0):
            snapshots.append({"printer_slug": slug, "online_as_reported": row.get("online"),
                              "error": "Server reports offline; no current sensor sample"})
            continue
        try:
            snapshots.append(snapshot(request(base, slug, "stateList", key), row))
        except (ValueError, RuntimeError) as e:
            snapshots.append({"printer_slug": slug, "error": str(e)})
    return {"retrieved_at_utc": datetime.now(timezone.utc).isoformat(), "printers": snapshots,
            "partial": len(rows) > limit or any("error" in row for row in snapshots),
            "omitted": len(rows[limit:]), "note": "Independent bounded read-only snapshots, not synchronized; not physical readiness."}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=("list-printers", "fleet-status", "status", "jobs"))
    p.add_argument("--printer-slug", help="Exact discovered printer slug for status/jobs")
    args = p.parse_args()
    base = os.environ.get("REPETIER_SERVER_URL", "")
    slug = args.printer_slug or os.environ.get("REPETIER_PRINTER_SLUG", "")
    key = os.environ.get("REPETIER_SERVER_APIKEY", os.environ.get("REPETIER_API_KEY", ""))
    try:
        rows = list_printers(base, key)
        if args.command == "list-printers":
            result = {"printers": [{k: row.get(k) for k in ("slug", "name", "online", "job", "jobid", "jobstate", "done", "printTime", "printedTimeComp")} for row in rows],
                      "requires_explicit_slug": len(rows) != 1 or not bool(slug)}
        elif args.command == "fleet-status":
            result = fleet_status(base, rows, key)
        else:
            if not slug or (len(rows) > 1 and not args.printer_slug):
                raise ValueError("Select an exact --printer-slug; discover with list-printers (explicit target required for fleets)")
            printer = select_printer(rows, slug)
            if args.command == "status":
                result = snapshot(request(base, slug, "stateList", key), printer)
            else:
                raw = request(base, slug, "listJobs", key)
                rows = raw.get("data") if isinstance(raw, dict) else raw
                if not isinstance(rows, list):
                    raise ValueError("Unexpected listJobs response shape")
                result = {"printer_slug": slug, "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
                          "jobs": [{k: row.get(k) for k in ("id", "name", "state", "length")}
                                   for row in rows if isinstance(row, dict)]}
        print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
    except (ValueError, RuntimeError) as e:
        print("Stopped: " + str(e), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
