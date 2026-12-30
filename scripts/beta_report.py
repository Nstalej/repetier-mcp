"""Generate an anonymized local compatibility report using read-only Repetier queries.

No upload, job control, file access outside the application package, or network
destination besides the explicitly configured Repetier Server. Output is stdout
only. Review before sharing; manufacturer's model/version can be supplied in the
separate beta template. Never submit raw server responses.
"""
import argparse
import json
import os
import platform
import sys
from repetier_mcp import __version__
from repetier_mcp.fleet import FleetClient, RepetierError

FIELDS = ("actual_C", "target_C", "output_%")


def present(obj, key):
    return isinstance(obj, dict) and obj.get(key) is not None


def shape_check(status):
    temps = status.get("temperatures", {})
    job = status.get("job", {})
    return {
        "hotend_fields_present": {f: present(temps.get("hotend"), f) for f in FIELDS},
        "bed_fields_present": {f: present(temps.get("bed"), f) for f in FIELDS},
        "position_fields_present": {f: present(status.get("position"), f) for f in ("X", "Y", "Z")},
        "progress_field_present": present(job, "progress_%"),
        "native_time_fields_present": {f: present(job, f) for f in ("printTime", "printedTimeComp")},
        "job_state_present": present(job, "jobstate"),
        "auto_start_setting_present": present(status, "autostart_next_print_as_reported"),
    }


def capability_check(caps):
    return {
        "firmware_field_present": present(caps, "firmware"),
        "variant_field_present": present(caps, "printer_variant"),
        "configured_bounds_complete": all(present(caps.get("bounds_as_configured"), k)
                                          for k in ("xMin", "xMax", "yMin", "yMax", "zMin", "zMax")),
        "extruder_count": len(caps.get("extruders", [])),
        "heated_bed_count": len(caps.get("heated_beds", [])),
        "extruder_limits_present": [present(x, "maxTemp") for x in caps.get("extruders", [])],
        "bed_limits_present": [present(x, "maxTemp") for x in caps.get("heated_beds", [])],
    }


def normalized_online(value):
    return True if value in (True, 1) else False if value in (False, 0) else None


def collect(client, slug=None, limit=10):
    # No response bodies, printer names, slugs, coordinates, sensor values,
    # serial paths, capacities, job names/IDs, endpoints or raw errors are exported.
    if not 1 <= limit <= 10:
        raise ValueError("Choose a limit from 1 to 10")
    report = {"report_schema": 1, "repetier_mcp_version": __version__,
              "os_family": platform.system(), "python": f"{sys.version_info.major}.{sys.version_info.minor}",
              "discovery": "not_tested", "discovered_count": None, "tested_count": 0, "printers": [],
              "only_read_operations": True}
    try:
        rows = client.discover()
    except (RepetierError, OSError, ValueError):
        report["discovery"] = "failed"
        return report
    report["discovery"] = "passed"
    report["discovered_count"] = len(rows)
    if slug is not None:
        try:
            rows = [client.resolve(slug, inventory=rows)]
        except (RepetierError, OSError, ValueError):
            report["selection"] = "unknown_or_unavailable"
            return report
    selected = rows[:limit]
    report["tested_count"] = len(selected)
    report["selection"] = "partial_inventory" if len(rows) > limit else "passed"
    for n, row in enumerate(selected, 1):
        current = {"printer": f"printer-{n}", "online_as_reported": normalized_online(row.get("online")),
                   "status": "not_tested", "capabilities": "not_tested", "queue": "not_tested"}
        try:
            current["state_fields"] = shape_check(client.status(row))
            current["status"] = "passed"
        except (RepetierError, OSError, ValueError, TypeError):
            current["status"] = "failed"
        try:
            current["capability_fields"] = capability_check(client.capabilities(row))
            current["capabilities"] = "passed"
        except (RepetierError, OSError, ValueError, TypeError):
            current["capabilities"] = "failed"
        try:
            data = client.jobs(row)
            current["queue"] = "passed" if isinstance(data.get("data"), list) else "failed"
        except (RepetierError, OSError, ValueError, TypeError):
            current["queue"] = "failed"
        report["printers"].append(current)
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--printer-slug", help="Optional exact selected printer slug; never exported")
    p.add_argument("--limit", default=10, type=int, help="Read at most 10 configured printers")
    args = p.parse_args()
    url = os.environ.get("REPETIER_SERVER_URL")
    if not url:
        print(json.dumps({"error": "Set REPETIER_SERVER_URL in your local environment. No connection attempted."}))
        return 2
    if not 1 <= args.limit <= 10:
        print(json.dumps({"error": "Use a limit from 1 to 10. No connection attempted."}))
        return 2
    try:
        client = FleetClient(url, os.environ.get("REPETIER_SERVER_APIKEY",
                                                  os.environ.get("REPETIER_API_KEY", "")))
        report = collect(client, args.printer_slug, args.limit)
    except (RepetierError, ValueError, OSError):
        print(json.dumps({"error": "The local Repetier configuration could not be used."}))
        return 2
    print(json.dumps(report, indent=2, ensure_ascii=True, allow_nan=False))
    return 0 if report["discovery"] == "passed" and report.get("selection") != "unknown_or_unavailable" else 2


if __name__ == "__main__":
    sys.exit(main())
