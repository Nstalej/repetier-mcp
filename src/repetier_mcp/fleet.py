"""Repetier-Server REST transport, exact printer routing and read-only snapshots.

Every printer-local request receives an explicit validated slug. No active
printer is remembered globally, and failures never trigger a write retry.
The empty slug is used only by the server-wide listPrinter action.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
from urllib.parse import quote, urlsplit

import httpx


class RepetierError(RuntimeError):
    """A sanitized, user-facing error (never include request URLs or keys)."""


_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z")
_READ_ACTIONS = frozenset({"listPrinter", "stateList", "listJobs", "getPrinterConfig"})
_WRITE_ACTIONS = frozenset({"send", "pause", "continueJob", "stopJob", "startJob",
                            "setExtruderTemperature", "setBedTemperature"})
_LIST_FIELDS = ("slug", "name", "online", "active", "job", "jobid", "jobstate",
                "done", "printTime", "printedTimeComp", "paused", "layer", "ofLayer")


def validate_slug(slug: str) -> str:
    if not isinstance(slug, str) or not _SLUG.fullmatch(slug):
        raise RepetierError("Invalid printer slug. Select the exact slug from list_printers().")
    return slug


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def finite_number(value):
    return value if (type(value) in (int, float) and
                     (not isinstance(value, float) or math.isfinite(value))) else None


def scalar(value):
    if isinstance(value, (str, bool)) or value is None:
        return value
    return finite_number(value)


def number_fields(row, names):
    if not isinstance(row, dict):
        row = {}
    return {name: finite_number(row.get(name)) for name in names}


def checked_response(payload):
    if not isinstance(payload, (dict, list)):
        raise RepetierError("Unexpected Repetier-Server response format.")
    if isinstance(payload, dict) and (payload.get("error") or payload.get("ok") is False
                                      or payload.get("success") is False):
        # Response bodies can contain credentials, paths and private details.
        raise RepetierError("Repetier-Server rejected the request; check the selected printer and permissions.")
    return payload


class FleetClient:
    def __init__(self, base: str, api_key: str = "", default_slug: str = ""):
        try:
            u = urlsplit(base)
            _ = u.port
        except ValueError:
            raise RepetierError("Invalid REPETIER_SERVER_URL.") from None
        if (u.scheme not in ("http", "https") or not u.hostname or u.username or
                u.password or u.query or u.fragment):
            raise RepetierError("REPETIER_SERVER_URL must be an HTTP(S) base URL without credentials.")
        self.base = base.rstrip("/")
        self.default_slug = validate_slug(default_slug) if default_slug else ""
        self.headers = {"x-api-key": api_key} if api_key else {}

    def _request(self, method, path, *, params=None, data=None, files=None, timeout=10):
        try:
            # A new client per call: no shared cookies, global active printer,
            # redirects, automatic retries or proxy forwarding of the key.
            with httpx.Client(follow_redirects=False, trust_env=False, timeout=timeout) as client:
                response = client.request(method, self.base + path, params=params, data=data,
                                          files=files, headers=self.headers)
                response.raise_for_status()
                return checked_response(response.json())
        except httpx.HTTPStatusError as exc:
            raise RepetierError(f"Repetier-Server returned HTTP {exc.response.status_code}.") from None
        except httpx.TimeoutException:
            raise RepetierError("Repetier-Server request timed out; outcome unknown. Do not retry a write blindly.") from None
        except (httpx.HTTPError, httpx.InvalidURL):
            raise RepetierError("Repetier-Server connection failed; outcome unknown. Check server access.") from None
        except (ValueError, UnicodeError):
            raise RepetierError("Repetier-Server returned invalid or empty JSON; verify state before any write retry.") from None

    def get(self, action: str, *, printer_slug: str, data=None):
        if action not in _READ_ACTIONS | _WRITE_ACTIONS:
            raise RepetierError("Unsupported server action.")
        if action == "listPrinter":
            if printer_slug != "":
                raise RepetierError("listPrinter must use the server-wide route.")
        else:
            validate_slug(printer_slug)
        return self._request("GET", "/printer/api/" + quote(printer_slug, safe=""),
                             params={"a": action, "data": json.dumps({} if data is None else data)})

    def discover(self):
        raw = self.get("listPrinter", printer_slug="")
        if isinstance(raw, dict):
            raw = raw.get("data", raw.get("printers"))
        if not isinstance(raw, list):
            raise RepetierError("Unexpected printer listing. No printer was selected.")
        result = []
        seen = set()
        for row in raw:
            if not isinstance(row, dict):
                raise RepetierError("Unexpected printer listing entry.")
            slug = validate_slug(row.get("slug"))
            if slug in seen:
                raise RepetierError("Duplicate printer slug in inventory. No printer was selected.")
            seen.add(slug)
            result.append({key: scalar(row.get(key)) for key in _LIST_FIELDS})
        return result

    def resolve(self, requested: str | None, *, write: bool = False, inventory=None):
        rows = self.discover() if inventory is None else inventory
        if requested is not None:
            slug = validate_slug(requested)
        elif len(rows) != 1:
            raise RepetierError("Select an explicit printer_slug from list_printers(); inventory is empty or ambiguous.")
        elif self.default_slug:
            slug = self.default_slug
        elif write:
            raise RepetierError("An explicit printer_slug is required for control of an unconfigured printer.")
        else:
            slug = rows[0]["slug"]
        matches = [row for row in rows if row["slug"] == slug]
        if len(matches) != 1:
            raise RepetierError("Selected printer slug is no longer present. Refresh list_printers().")
        if write and matches[0].get("online") not in (1, True):
            raise RepetierError("Selected printer is offline or its online status is unknown.")
        return matches[0]

    def status(self, row):
        slug = row["slug"]
        payload = self.get("stateList", printer_slug=slug, data={"includeHistory": False})
        return parse_state(payload, slug, row)

    def statuses(self, rows):
        if not rows:
            return []
        # First request can return the entire state map; consume exact keys
        # only. Fetch independent missing entries from their exact routes.
        first_slug = rows[0]["slug"]
        resolved = {}
        try:
            raw = self.get("stateList", printer_slug=first_slug, data={"includeHistory": False})
            wrapped = unwrap_data(raw)
            for row in rows:
                slug = row["slug"]
                if isinstance(wrapped, dict) and isinstance(wrapped.get(slug), dict):
                    try:
                        resolved[slug] = parse_state(raw, slug, row)
                    except RepetierError:
                        pass  # targeted read below may provide a usable snapshot
            if first_slug not in resolved:
                resolved[first_slug] = parse_state(raw, first_slug, rows[0])
        except RepetierError as exc:
            resolved[first_slug] = {"printer_slug": first_slug, "error": str(exc),
                                    "online": rows[0].get("online"), "retrieved_at_utc": now_utc()}

        def capture(row):
            try:
                return self.status(row)
            except RepetierError as exc:
                return {"printer_slug": row["slug"], "error": str(exc),
                        "online": row.get("online"), "retrieved_at_utc": now_utc()}

        remaining = [row for row in rows if row["slug"] not in resolved]
        # Bound both the number of requests (at most the page size) and concurrency.
        if remaining:
            with ThreadPoolExecutor(max_workers=min(4, len(remaining))) as pool:
                for result in pool.map(capture, remaining):
                    resolved[result["printer_slug"]] = result
        return [resolved[row["slug"]] for row in rows]

    def jobs(self, row):
        raw = self.get("listJobs", printer_slug=row["slug"])
        entries = raw.get("data") if isinstance(raw, dict) else raw
        if not isinstance(entries, list) or not all(isinstance(item, dict) for item in entries):
            raise RepetierError("Unexpected queue response; no jobs were selected.")
        # Keep documented job fields and their exact names, not unrelated private
        # fields (paths, URLs, etc.) a server or plugin might add.
        fields = ("id", "name", "state", "length", "printTime", "printedTimeComp",
                  "layer", "filamentTotal", "volumeTotal", "created", "analysed", "lines", "printed")
        cleaned = []
        for item in entries:
            record = {key: scalar(item.get(key)) for key in fields}
            for field in ("extruderUsage", "volumeUsage"):
                vals = item.get(field)
                if isinstance(vals, list):
                    record[field] = [finite_number(v) for v in vals]
            cleaned.append(record)
        return {"printer_slug": row["slug"], "data": cleaned}

    def capabilities(self, row):
        raw = unwrap_data(self.get("getPrinterConfig", printer_slug=row["slug"],
                                   data={"printer": row["slug"]}))
        if not isinstance(raw, dict):
            raise RepetierError("Unexpected printer configuration response.")
        general = raw.get("general")
        if not isinstance(general, dict):
            raise RepetierError("Configuration lacks target identity; cannot trust these limits.")
        if general.get("slug") != row["slug"]:
            raise RepetierError("Configuration returned a different or unknown printer slug.")
        extruders = raw.get("extruders")
        if not isinstance(extruders, list):
            extruders = []
        beds = indexed_rows(raw.get("heatedBeds", raw.get("heatedBed")))
        return {
            "printer_slug": row["slug"],
            "firmware": scalar(general.get("firmwareName")),
            "printer_variant": scalar(general.get("printerVariant")),
            "bounds_as_configured": number_fields(raw.get("movement"),
                                             ("xMin", "xMax", "yMin", "yMax", "zMin", "zMax")),
            "extruders": [number_fields(e, ("maxTemp", "filamentDiameter")) for e in extruders],
            "heated_beds": [number_fields(b, ("maxTemp",)) | {"installed": scalar(b.get("installed"))}
                            if isinstance(b, dict) else {"maxTemp": None, "installed": None}
                            for b in beds],
            "note": "Configured server limits, not a complete slicer profile or safety certification."
        }

    def upload(self, row, filepath: str, *, autostart: bool = False):
        slug = validate_slug(row["slug"])
        path = Path(filepath)
        if path.suffix.lower() != ".gcode":
            raise RepetierError("Only an approved .gcode file is accepted.")
        try:
            if not path.is_file():
                raise RepetierError("G-code file does not exist or is inaccessible.")
            if path.stat().st_size == 0:
                raise RepetierError("G-code file is empty.")
            with path.open("rb") as fp:
                # Repetier expects multipart filename; explicitly pass the
                # queue/start setting. Never retry with a different endpoint.
                return self._request("POST", "/printer/job/" + quote(slug, safe=""),
                                     data={"a": "upload", "name": path.name,
                                           "autostart": "1" if autostart else "0"},
                                     files={"filename": (path.name, fp, "application/octet-stream")},
                                     timeout=120)
        except OSError:
            raise RepetierError("Unable to read the selected G-code file.") from None


def unwrap_data(raw):
    if isinstance(raw, dict) and isinstance(raw.get("data"), dict):
        return raw["data"]
    return raw


def indexed_rows(value):
    if isinstance(value, list):
        return value  # preserve physical extruder/bed index, including missing entries
    if isinstance(value, dict) and value:
        return [value]
    return []


def temp(row):
    row = row if isinstance(row, dict) else {}
    return {"actual_C": finite_number(row.get("tempRead")),
            "target_C": finite_number(row.get("tempSet")),
            "output_%": finite_number(row.get("output")),
            "error_as_reported": scalar(row.get("error"))}


def parse_state(data, printer_slug=None, listed=None):
    """Strictly select the requested slug; tolerate legacy flat state payloads."""
    raw = unwrap_data(data)
    if not isinstance(raw, dict):
        raise RepetierError("Unexpected stateList response.")
    if printer_slug and isinstance(raw.get(printer_slug), dict):
        raw = raw[printer_slug]
    elif printer_slug is not None:
        # Some old endpoints return a flat per-printer state. Accept only a
        # recognizable typed flat state, never another printer's keyed map.
        typed_flat = (any(finite_number(raw.get(key)) is not None for key in
                          ("state", "condition", "x", "y", "z", "flowMultiply", "speedMultiply"))
                      or isinstance(raw.get("activeJob"), str)
                      or isinstance(raw.get("extruder"), list)
                      or isinstance(raw.get("heatedBeds"), list)
                      or (isinstance(raw.get("heatedBed"), dict) and
                          any(k in raw["heatedBed"] for k in ("tempRead", "tempSet", "output"))))
        if not typed_flat:
            raise RepetierError("stateList did not include the selected printer or a recognizable flat state.")
    if isinstance(raw.get("slug"), str) and printer_slug and raw["slug"] != printer_slug:
        raise RepetierError("stateList returned a different printer identity.")
    listed = listed or {}
    def reported(key, from_state_key=None):
        return raw.get(from_state_key or key, listed.get(key))
    # Singular heatedBed (documented older firmware), plural heatedBeds
    # (observed newer server), and legacy temp.bed are all accepted.
    old_temps = raw.get("temp") if isinstance(raw.get("temp"), dict) else {}
    ext = indexed_rows(raw.get("extruder", old_temps.get("extruder")))
    bed = indexed_rows(raw.get("heatedBeds", raw.get("heatedBed", old_temps.get("bed"))))
    temperatures = {}
    if ext:
        temperatures["extruders"] = [temp(row) for row in ext]
        temperatures["hotend"] = temperatures["extruders"][0]
    if bed:
        temperatures["heated_beds"] = [temp(row) for row in bed]
        temperatures["bed"] = temperatures["heated_beds"][0]

    state_map = {0: "idle", 1: "printing", 2: "paused", 3: "waiting"}
    state_code = raw.get("state")
    online = scalar(listed.get("online"))
    job_state = scalar(reported("jobstate"))
    name = scalar(reported("job", "activeJob"))
    mapped = state_map.get(state_code) if type(state_code) is int else None
    # An explicit offline indication takes precedence over potentially stale state.
    state = "offline" if online in (False, 0) else (job_state or mapped or "unknown")
    if (online in (True, 1) and name == "none" and
            job_state in (None, "", "none", "idle", "stored") and mapped not in ("printing", "paused")):
        state = "idle"
    job = {}
    if name is not None or any(key in listed or key in raw for key in
                               ("jobid", "done", "printTime", "printedTimeComp")):
        job = {"filename": name, "job_id": scalar(reported("jobid")),
               "progress_%": finite_number(reported("done")),
               # Keep native time names; do not guess elapsed vs estimate.
               "printTime": finite_number(reported("printTime")),
               "printedTimeComp": finite_number(reported("printedTimeComp")),
               "jobstate": job_state}
    result = {
        "state": state, "state_code_as_reported": scalar(state_code),
        "online": online, "name": scalar(listed.get("name")), "temperatures": temperatures,
        "position": {axis.upper(): finite_number(raw.get(axis)) for axis in ("x", "y", "z")
                     if axis in raw},
        "job": job, "condition_as_reported": scalar(raw.get("condition")),
        "autostart_next_print_as_reported": scalar(raw.get("autostartNextPrint")),
        "flow_percent_as_reported": finite_number(raw.get("flowMultiply")),
        "speed_percent_as_reported": finite_number(raw.get("speedMultiply")),
        "axis_homed_as_reported": {axis: scalar(raw.get("has" + axis.upper() + "Home"))
                                  for axis in ("x", "y", "z")},
        "retrieved_at_utc": now_utc(),
        "note": "Null means unavailable. Retrieval time is not sensor sample time; not physical safety evidence."
    }
    if printer_slug is not None:
        result["printer_slug"] = printer_slug
    return result
