"""
repetier-mcp: MCP Server for Repetier-Host / Repetier-Server 3D printer control.

Connects Claude (and other MCP clients) to a 3D printer running through
Repetier-Host (USB/serial) or Repetier-Server (network API).

Capabilities:
- Real-time printer status: temperatures, job progress, layer info
- Job control: start, pause, resume, cancel, list queued jobs
- G-code: send raw commands, query EEPROM settings
- Diagnostics: intelligent error analysis with Sidewinder X1 knowledge base
- Temperature history: track hotend/bed readings over time
- File upload: send gcode files to Repetier-Server for printing
"""

import os
import json
import time
import re
import threading
from contextlib import contextmanager
from typing import Optional

from .fleet import FleetClient, RepetierError, parse_state, now_utc

from mcp.server.fastmcp import FastMCP

# ── Server init ────────────────────────────────────────────────────────────────
mcp = FastMCP(
    "repetier-mcp",
    instructions=(
        "In server mode call list_printers(), select the exact printer_slug, and "
        "use printer-specific monitoring and queue tools. Never assume printers share profiles. "
        "Before motion, heating, resume or start, obtain fresh user authorization and confirm "
        "the correct printer, physical readiness, approved profile, and current status. "
        "Queueing is not starting. Discovery and status do not assert physical readiness. "
        "Do not retry writes blindly. In serial mode there is only one USB device."
    ),
)

# ── Configuration ──────────────────────────────────────────────────────────────
# Connection mode: "serial" (Repetier-Host direct USB) or "server" (Repetier-Server API)
CONNECTION_MODE   = os.environ.get("REPETIER_MODE",   "serial")   # serial | server

# Serial (Repetier-Host direct)
SERIAL_PORT       = os.environ.get("REPETIER_PORT",   "")         # e.g. COM3 or /dev/ttyUSB0
SERIAL_BAUD       = int(os.environ.get("REPETIER_BAUD", "115200"))
SERIAL_TIMEOUT    = float(os.environ.get("REPETIER_TIMEOUT", "3.0"))

# Repetier-Server (network)
SERVER_URL        = os.environ.get("REPETIER_SERVER_URL", "http://localhost:3344")
SERVER_API_KEY    = os.environ.get("REPETIER_SERVER_APIKEY",
                   os.environ.get("REPETIER_API_KEY", ""))
PRINTER_SLUG      = os.environ.get("REPETIER_PRINTER_SLUG",
                   os.environ.get("REPETIER_PRINTER", ""))

# Legacy compat: build SERVER_URL from old HOST/PORT vars if new var not set
if "REPETIER_SERVER_URL" not in os.environ:
    _host = os.environ.get("REPETIER_HOST", "localhost")
    _port = os.environ.get("REPETIER_HTTP_PORT", "3344")
    SERVER_URL = f"http://{_host}:{_port}"

# Auto-detect mode: if SERVER_URL is explicitly set, default to server mode
if "REPETIER_SERVER_URL" in os.environ and "REPETIER_MODE" not in os.environ:
    CONNECTION_MODE = "server"

# Printer model for targeted diagnostics
PRINTER_MODEL     = os.environ.get("PRINTER_MODEL", "sidewinder_x1" if CONNECTION_MODE == "serial" else "generic")


# ── Serial connection helpers ──────────────────────────────────────────────────

def _open_serial():
    """Open a serial connection to the printer."""
    import serial
    port = SERIAL_PORT or _auto_detect_port()
    if not port:
        raise ConnectionError(
            "No serial port configured and auto-detection failed. "
            "Set REPETIER_PORT env var (e.g. /dev/ttyUSB0 or COM3)."
        )
    return serial.Serial(port, SERIAL_BAUD, timeout=SERIAL_TIMEOUT)


def _auto_detect_port() -> str:
    """Try to auto-detect a connected 3D printer via USB serial."""
    import serial.tools.list_ports
    known_descriptions = ["USB Serial", "CH340", "CP210", "FTDI", "Arduino"]
    ports = serial.tools.list_ports.comports()
    for p in ports:
        desc = (p.description or "") + (p.manufacturer or "")
        if any(k.lower() in desc.lower() for k in known_descriptions):
            return p.device
    # Fallback: return first available port
    return ports[0].device if ports else ""


def _send_gcode_serial(gcode: str, wait_lines: int = 5) -> list[str]:
    """
    Send a G-code command over serial and collect response lines.
    Returns list of response lines from the printer.
    """
    import serial
    responses = []
    try:
        with _open_serial() as ser:
            cmd = gcode.strip().upper() + "\n"
            ser.write(cmd.encode("ascii"))
            deadline = time.time() + SERIAL_TIMEOUT * 2
            while time.time() < deadline:
                line = ser.readline().decode("ascii", errors="replace").strip()
                if line:
                    responses.append(line)
                if line == "ok" or len(responses) >= wait_lines:
                    break
    except serial.SerialException as e:
        responses.append(f"SERIAL ERROR: {e}")
    return responses


# ── Repetier-Server REST API helpers ─────────────────────────────────────────

def _client():
    return FleetClient(SERVER_URL, SERVER_API_KEY, PRINTER_SLUG)


_WRITE_LOCKS = {}
_WRITE_LOCKS_GUARD = threading.Lock()


@contextmanager
def _selected_write(printer_slug):
    """Serialize local-process writes per printer, without changing selection."""
    client = _client()
    row = client.resolve(printer_slug, write=True)
    with _WRITE_LOCKS_GUARD:
        lock = _WRITE_LOCKS.setdefault((SERVER_URL, row["slug"]), threading.RLock())
    with lock:
        # Identity and reachability may have changed while waiting.
        row = client.resolve(row["slug"], write=True)
        yield client, row


def _parse_state_list(data: dict, printer_slug=None, listed=None) -> dict:
    """Compatibility entry point for earlier callers; do not treat missing as 0."""
    return parse_state(data, printer_slug, listed)


def _json(data):
    return json.dumps(data, indent=2, ensure_ascii=False)


def _failure(exc):
    return _json({"error": str(exc)})


def _serial_target_error(printer_slug):
    if printer_slug is not None:
        return "printer_slug is a Repetier-Server selector, not a serial port. In serial mode omit it."
    return None


def _ack(action, slug, data):
    # Response bodies can contain arbitrary server plugin fields. Retain only
    # explicit protocol acknowledgment markers; never echo credentials/URLs.
    markers = {key: data[key] for key in ("ok", "success", "id", "jobid")
               if isinstance(data, dict) and type(data.get(key)) in (bool, int)}
    return _json({"printer_slug": slug, "request": action, "server_ack": markers,
                  "note": "Server responded to the request. Re-read printer status or queue; "
                          "this is not confirmation of physical motion, heating or completion."})


def _idle(row):
    return (row.get("online") in (1, True) and row.get("job") == "none"
            and row.get("jobstate") in (None, "", "none", "idle", "stored")
            and row.get("paused") not in (1, True))


def _check_no_duplicate(client, row, filepath):
    from pathlib import Path
    requested = Path(filepath)
    wanted = {requested.name.casefold(), requested.stem.casefold()}
    for job in client.jobs(row)["data"]:
        name = job.get("name")
        if isinstance(name, str) and name.casefold() in wanted:
            raise RepetierError("A job with this name already exists on the selected printer. "
                                "Review the queue rather than uploading a duplicate.")


# ── Sidewinder X1 diagnostic knowledge base ───────────────────────────────────

SIDEWINDER_X1_ERRORS = {
    "thermal_runaway": {
        "symptoms": ["THERMAL RUNAWAY", "Heating failed", "temp sensor"],
        "causes": [
            "Loose thermistor connector on hotend or heated bed",
            "Damaged thermistor wire (common after many print hours)",
            "Faulty MOSFET on the mainboard (especially bed MOSFET)",
            "PID tuning needed — stock firmware PID can drift",
        ],
        "fixes": [
            "1. Check all thermistor connectors at the mainboard (E0 and BED headers)",
            "2. Inspect thermistor wires for cuts or pinches near the hotend",
            "3. Run PID autotune: M303 E0 S200 C8 (hotend) then M303 E-1 S60 C8 (bed)",
            "4. Save new PID with M500",
            "5. If bed MOSFET smells burnt: replace mainboard or add external MOSFET",
        ],
    },
    "layer_shifting": {
        "symptoms": ["layer shift", "shifted", "skipped steps", "position lost"],
        "causes": [
            "X/Y belt tension too loose (very common on Sidewinder X1)",
            "Print speed too high for mass of X-axis gantry (heavy dual-Z)",
            "X-axis motor current too low in firmware",
            "Loose set screws on X/Y motor pulleys",
        ],
        "fixes": [
            "1. Tension X belt: should feel like a guitar string, ~50Hz when plucked",
            "2. Tension Y belt: same target. Use printed tensioners if needed",
            "3. Check all 4 set screws on X motor pulley and Y motor pulley",
            "4. Reduce print speed to 60 mm/s max for first diagnosis",
            "5. In Marlin: increase X_CURRENT and Y_CURRENT by 50-100mA",
        ],
    },
    "z_offset_drift": {
        "symptoms": ["first layer", "nozzle too far", "nozzle too close", "bed leveling"],
        "causes": [
            "BLTouch probe (if installed) needs re-deploy/stow calibration",
            "Z-axis lead screw backlash",
            "Thermal expansion shifting Z-offset between cold and hot",
        ],
        "fixes": [
            "1. Always run bed leveling hot (target print temps)",
            "2. Run G29 after printer reaches temperature",
            "3. Use M851 to adjust Z-offset in 0.05mm steps",
            "4. Save with M500 after each adjustment",
        ],
    },
    "extruder_clicking": {
        "symptoms": ["clicking", "grinding", "extruder skip", "under extrusion"],
        "causes": [
            "Clog or partial clog in hotend (most common cause)",
            "Print temperature too low for filament",
            "Extruder tension arm spring weak or broken",
            "Bowden tube gap at hotend end (PTFE retraction gap)",
        ],
        "fixes": [
            "1. Cold pull: heat to 200C, push filament manually, cool to 90C, pull firmly",
            "2. Increase hotend temp by 5C increments until clicking stops",
            "3. Check/tighten Bowden clip at hotend coupling",
            "4. Inspect extruder arm spring — replace if flattened",
            "5. Consider Micro-Swiss all-metal hotend to eliminate PTFE degradation",
        ],
    },
    "communication_error": {
        "symptoms": ["communication error", "printer offline", "no response", "timeout"],
        "causes": [
            "USB cable quality issue (very common — use a data cable, not charge-only)",
            "Wrong baud rate configured (Sidewinder X1 stock: 250000)",
            "USB port power management putting port to sleep",
            "Receive cache size mismatch",
        ],
        "fixes": [
            "1. Try a different USB cable — specifically a shielded data cable",
            "2. Set baud rate to 250000 in Repetier-Host connection settings",
            "3. Set receive cache to 63 (not 127) if errors persist during printing",
            "4. Windows: disable USB power management for that port in Device Manager",
            "5. Linux: add user to 'dialout' group: sudo usermod -a -G dialout $USER",
        ],
    },
    "bed_adhesion": {
        "symptoms": ["warping", "not sticking", "lifting corners", "first layer peeling"],
        "causes": [
            "Bed surface contamination (fingerprints, oils)",
            "First layer too high",
            "Bed temperature too low for filament",
            "No brim/raft for large prints",
        ],
        "fixes": [
            "1. Clean PEI/glass with IPA 90%+ before every print",
            "2. Lower Z-offset by 0.05mm increments until first layer squishes",
            "3. PLA: 60C bed | PETG: 80C | ABS: 100C + enclosure",
            "4. Add 5-8mm brim for large flat parts",
        ],
    },

    # ── NEW: BLTouch / CR Touch probe errors ─────────────────────────────────
    "bltouch_probe_error": {
        "symptoms": [
            "BLTouch", "probe failed", "deploy failed", "stow failed",
            "probe triggered", "alarm state", "CR Touch", "bed probe",
        ],
        "causes": [
            "BLTouch pin stuck in deployed position (most common — happens after a crash)",
            "Probe wiring reversed or loose at the mainboard connector (5-wire connector)",
            "Probe Z-offset not calibrated after installation or firmware update",
            "BLTouch in alarm state — needs manual reset cycle",
            "Probe mount too high or too low — nozzle hits bed before probe triggers",
            "Stock Artillery mainboard needs firmware compiled with BLTouch support (not stock)",
        ],
        "fixes": [
            "1. Reset BLTouch alarm: send M280 P0 S160 (reset) then M280 P0 S10 (deploy test)",
            "2. If pin stays down: send M280 P0 S90 to force stow, then power-cycle",
            "3. Check 5-pin JST connector polarity: GND-GND-5V-SIG-SIG (Artillery pinout)",
            "4. Run Z-offset wizard after any probe reset: G28 then M851 Z-X.XX",
            "5. Verify probe trigger height: probe should click ~2mm above nozzle tip",
            "6. If using stock firmware: flash Artillery Sidewinder X1 BLTouch build from GitHub",
            "7. Community resource: Artillery Genius / Sidewinder X1 BLTouch guide on Reddit",
        ],
        "gcode_helpers": [
            "M280 P0 S160  ; Reset BLTouch alarm",
            "M280 P0 S10   ; Deploy probe pin (test)",
            "M280 P0 S90   ; Stow probe pin",
            "M851          ; Query current Z-offset",
            "M851 Z-2.35   ; Set Z-offset (adjust value to your printer)",
            "M500          ; Save to EEPROM",
        ],
    },

    # ── NEW: TMC stepper driver noise / configuration issues ──────────────────
    "tmc_driver_noise": {
        "symptoms": [
            "motor noise", "stepper noise", "loud motors", "whining", "screaming motors",
            "TMC", "TMC2208", "TMC2209", "stepper driver", "motor vibration",
            "grinding noise", "high pitched", "motor sound",
        ],
        "causes": [
            "Stock A4988 drivers replaced with TMC2208/2209 but UART mode not configured",
            "TMC drivers in standalone mode with wrong Vref voltage (too high = noise + heat)",
            "Microstepping mismatch between driver jumpers and firmware configuration",
            "TMC SpreadCycle mode active — normal noise; switch to StealthChop for silence",
            "Driver current (RMS) set too high causing resonance at certain speeds",
            "Loose motor cable connector vibrating against frame",
        ],
        "fixes": [
            "1. Measure Vref on TMC2208: target 0.9V for ~0.9A RMS (Sidewinder X1 motors)",
            "2. Formula: Vref = (motor_current_A x 2.5) / 2.0  — for TMC2208 in standalone",
            "3. Enable StealthChop in Marlin: set STEALTHCHOP_XY and STEALTHCHOP_Z to true",
            "4. If UART mode: set driver current via M906 X800 Y800 Z800 E650 (mA values)",
            "5. Check all motor cable connectors — reseat connectors at both motor and board",
            "6. Add thermal pads + heatsinks to TMC drivers — they run hot",
            "7. Reduce acceleration: M201 X500 Y500 Z100 E5000 — saves on noise + layer shift",
        ],
        "gcode_helpers": [
            "M906 X800 Y800 Z800 E650  ; Set motor currents (mA) — requires UART mode",
            "M201 X500 Y500 Z100       ; Set max acceleration (mm/s2)",
            "M203 X200 Y200 Z10        ; Set max feedrate (mm/s)",
            "M500                      ; Save to EEPROM",
        ],
    },

    # ── NEW: Volcano hotend / PTFE degradation issues ─────────────────────────
    "hotend_ptfe_degradation": {
        "symptoms": [
            "PTFE", "burning smell", "white smoke", "clogging repeatedly",
            "filament smells", "toxic fumes", "repeated clogs", "jamming",
            "volcano", "hotend jam", "heat creep", "cold zone",
        ],
        "causes": [
            "Stock Sidewinder X1 Volcano hotend has PTFE tube that reaches the heat break",
            "PTFE liner degrades above 240C releasing fumes — do NOT print ABS with stock hotend",
            "Heat creep: hotend cooling fan too slow or blocked, heat migrates up into cold zone",
            "PTFE tube end cut at angle instead of flat — creates gap where filament curls",
            "Bowden tube inner diameter worn out — 1.75mm filament needs tight ID tolerance",
            "Nozzle partially blocked from printing low-quality or abrasive filaments",
        ],
        "fixes": [
            "1. IMMEDIATE: Do NOT print above 240C with stock PTFE-lined hotend",
            "2. Check hotend cooling fan — must spin at full speed during the entire print",
            "3. Cut Bowden tube end perfectly flat using a tube cutter (not scissors)",
            "4. Upgrade path: Micro-Swiss all-metal hotend eliminates PTFE from heat zone",
            "5. After upgrade to all-metal: increase retraction to 6-7mm and temp by 5-10C",
            "6. Clean nozzle: atomic/cold pull with nylon filament at 250C",
            "7. Replace Bowden tube with Capricorn XS (tighter ID = better filament control)",
        ],
        "gcode_helpers": [
            "M106 S255  ; Fan at 100% — verify hotend fan responds",
            "M104 S200  ; Set hotend to 200C for cold pull",
            "M104 S0    ; Turn off hotend after maintenance",
        ],
    },

    # ── NEW: TFT touchscreen display errors ───────────────────────────────────
    "tft_display_error": {
        "symptoms": [
            "screen frozen", "display blank", "touchscreen not responding",
            "TFT", "screen glitch", "display error", "LCD", "frozen screen",
            "white screen", "black screen", "touch not working", "screen flicker",
        ],
        "causes": [
            "TFT firmware version mismatch with mainboard firmware (very common after updates)",
            "Flat ribbon cable between TFT and mainboard loose or damaged",
            "TFT config file (BIGTREE_TFT35.cfg or similar) has wrong printer settings",
            "Corrupted SD card on TFT side — TFT has its own internal SD storage",
            "Power supply ripple causing display resets during heavy print moves",
            "Stock TFT firmware has known bugs — community firmware (BigTreeTech) is recommended",
        ],
        "fixes": [
            "1. Check and reseat the ribbon cable behind the display panel",
            "2. Reflash TFT firmware: download matching version from Artillery GitHub",
            "3. Update config.ini on TFT SD card — set correct baud rate (250000 for X1)",
            "4. If screen goes blank during print: suspect PSU — measure 24V rail under load",
            "5. Community TFT firmware: github.com/bigtreetech/BIGTREETECH-TouchScreenFirmware",
            "6. Hard reset: hold reset button on back of display for 5 seconds",
        ],
        "gcode_helpers": [
            "; No direct G-code fixes — this is a firmware/hardware issue",
            "; Use M503 to verify mainboard is alive if display is unresponsive",
            "M503  ; Read EEPROM — if this responds, mainboard is OK, issue is TFT only",
        ],
    },

    # ── NEW: Power supply unit failures ──────────────────────────────────────
    "psu_failure": {
        "symptoms": [
            "power supply", "PSU", "printer turns off", "random shutdown",
            "voltage drop", "print stops randomly", "reboots during print",
            "clicking from power supply", "burning smell from back", "24v rail", "power issue",
            "printer dies", "mid-print shutdown", "restarts randomly",
        ],
        "causes": [
            "Stock PSU in some Sidewinder X1 batches (2019-2021) is undersized for bed + hotend load",
            "PSU fan clogged with dust — thermal shutdown during long prints",
            "Loose AC input connector inside PSU causing intermittent power loss",
            "Heated bed draws ~200W peak — combined with hotend hits PSU limit",
            "PSU capacitors degrading after 1-2 years of heavy use",
            "Mains voltage fluctuations in some regions destabilizing PSU output",
        ],
        "fixes": [
            "1. Clean PSU fan vents with compressed air — check monthly",
            "2. Measure 24V rail with multimeter under load: should stay above 23.5V",
            "3. Check all wiring connections inside PSU cover (AC input terminal block)",
            "4. Reduce bed temperature by 5C to lower PSU load during diagnosis",
            "5. Upgrade: replace with Meanwell LRS-350-24 (350W, proven reliable, ~$25)",
            "6. Add external MOSFET for heated bed to reduce load on mainboard/PSU wiring",
            "7. If PSU clicks when bed heats: failing capacitor — replace PSU immediately",
        ],
        "gcode_helpers": [
            "M140 S55    ; Reduce bed to 55C to lower PSU load during diagnosis",
            "M303 E-1 S60 C8  ; Re-tune bed PID after PSU replacement",
            "M500        ; Save PID values",
        ],
    },
}

GENERIC_ERRORS = {
    "mintemp": {
        "symptoms": ["MINTEMP", "thermistor open"],
        "causes": [
            "Thermistor disconnected or broken wire",
            "Thermistor connector not fully seated at mainboard",
        ],
        "fixes": [
            "1. Check thermistor connector at mainboard (E0_TEMP and BED_TEMP headers)",
            "2. Test thermistor resistance: should read ~100k ohm at room temp (NTC 100k)",
            "3. Inspect wire for breaks near the hotend where it flexes most",
            "4. Replace thermistor cartridge if resistance reads open or shorted (0)",
        ],
        "gcode_helpers": [
            "M105  ; Read current temps — if MINTEMP persists, thermistor is open",
        ],
    },
    "maxtemp": {
        "symptoms": ["MAXTEMP", "temperature too high"],
        "causes": [
            "Short circuit in thermistor wires",
            "Thermistor wire touching hot metal (heater block)",
            "Wrong thermistor type selected in firmware",
        ],
        "fixes": [
            "1. Inspect thermistor wires for shorts or contact with heater block",
            "2. Verify firmware thermistor type matches hardware (NTC 100k = type 1 in Marlin)",
            "3. Replace thermistor if wires are damaged",
            "4. Use kapton tape to insulate thermistor wires from heater block",
        ],
        "gcode_helpers": [
            "M105  ; Read temps — MAXTEMP at room temp = thermistor shorted",
        ],
    },
    "filament_runout": {
        "symptoms": ["filament runout", "filament sensor", "out of filament", "runout sensor"],
        "causes": [
            "Filament spool actually empty",
            "Filament runout sensor falsely triggering (dirty sensor or loose wire)",
            "Filament sensor enabled in firmware but no sensor installed",
        ],
        "fixes": [
            "1. Check filament spool — load new spool if empty",
            "2. Clean runout sensor with compressed air",
            "3. Check sensor wiring connector at mainboard",
            "4. To disable sensor temporarily: M412 S0 (then M500 to save)",
        ],
        "gcode_helpers": [
            "M412 S0  ; Disable filament runout sensor",
            "M412 S1  ; Re-enable filament runout sensor",
            "M412     ; Query runout sensor status",
            "M500     ; Save setting to EEPROM",
        ],
    },
    "sd_card_error": {
        "symptoms": ["SD card", "SD init", "card error", "no card", "SD read error"],
        "causes": [
            "SD card not fully seated in slot",
            "SD card formatted incorrectly (must be FAT32, <=32GB)",
            "Corrupted files on SD card",
            "SD card slot pins bent or dirty",
        ],
        "fixes": [
            "1. Remove and reinsert SD card firmly",
            "2. Format SD card as FAT32 with 4096 byte allocation unit",
            "3. Use SD card <=32GB — larger cards may not be recognized",
            "4. Test with a known-good SD card",
            "5. Clean SD card pins with IPA and a soft brush",
        ],
        "gcode_helpers": [
            "M21  ; Initialize SD card",
            "M22  ; Release SD card",
            "M20  ; List files on SD card",
        ],
    },
}


def _is_x1_model(model: str) -> bool:
    normalized = re.sub(r"[^a-z0-9]+", " ", model.lower()).strip()
    return normalized in {"sidewinder x1", "artillery x1", "artillery sidewinder x1", "sidewinderx1"}


def _diagnose(error_text: str, model: str) -> dict:
    """
    Match error text against knowledge base and return the best diagnosis.

    Scoring: counts how many symptom phrases from each error type appear in the
    error_text. Returns the error type with the highest score (most matches).
    Falls back to first single-match if no multi-match found.
    """
    error_lower = error_text.lower()

    # Build combined KB: model-specific first so they take priority over generic
    kb: dict = {}
    if _is_x1_model(model):
        kb.update(SIDEWINDER_X1_ERRORS)
    kb.update(GENERIC_ERRORS)

    scores: dict[str, tuple[int, dict]] = {}
    for error_id, data in kb.items():
        count = sum(1 for sym in data["symptoms"] if sym.lower() in error_lower)
        if count > 0:
            scores[error_id] = (count, data)

    if not scores:
        return {
            "error_type": "unknown",
            "causes": ["Error pattern not found in knowledge base"],
            "fixes": [
                "1. Copy the full error message from Repetier-Host log window",
                "2. Search manufacturer guidance for the verified printer model and error code",
                "3. Ask the manufacturer or the appropriate maker community",
                "4. Run temperature_check() to rule out thermal instability",
                "5. Share full error text with the community or open an issue on this repo",
            ],
            "gcode_helpers": [
                "M503  ; Print all EEPROM settings — useful context for community help",
                "M105  ; Current temperatures",
                "M114  ; Current position",
            ],
        }

    # Return the error type with the most symptom matches
    best_id = max(scores, key=lambda k: scores[k][0])
    return {"error_type": best_id, **scores[best_id][1]}


# ═════════════════════════════════════════════════════════════════════════════
# MCP TOOLS
# ═════════════════════════════════════════════════════════════════════════════

# ── Tool: printer_status ───────────────────────────────────────────────────────

@mcp.tool()
def list_printers() -> str:
    """Discover all printers visible through the configured Repetier Server.

    Returns server-reported slugs, online/job fields and selection rules.
    A printer not returned by discovery is not an authorized automatic target.
    """
    if CONNECTION_MODE != "server":
        return _json({"error": "Fleet discovery requires Repetier-Server; USB serial has one device."})
    try:
        client = _client()
        rows = client.discover()
        return _json({"printers": rows, "default_printer_slug": client.default_slug or None,
                      "requires_explicit_slug": len(rows) != 1 or (
                          bool(client.default_slug) and rows[0]["slug"] != client.default_slug),
                      "requires_explicit_slug_for_writes": not (
                          len(rows) == 1 and client.default_slug and rows[0]["slug"] == client.default_slug),
                      "retrieved_at_utc": now_utc()})
    except RepetierError as exc:
        return _failure(exc)


@mcp.tool()
def fleet_status(limit: int = 20, offset: int = 0) -> str:
    """Read bounded independent snapshots of all visible Repetier printers.

    Offset and limit select a page (limit 1–50); partial errors remain attributed
    to exact printer slugs. This tool never controls printers.
    """
    if CONNECTION_MODE != "server":
        return _json({"error": "Fleet status requires Repetier-Server."})
    if type(limit) is not int or not 1 <= limit <= 50 or type(offset) is not int or offset < 0:
        return _json({"error": "Use limit 1–50 and offset >= 0."})
    try:
        client = _client()
        rows = client.discover()
        page = rows[offset:offset + limit]
        statuses = client.statuses(page)
        return _json({"printers": statuses, "total_printers": len(rows), "offset": offset,
                      "limit": limit, "next_offset": offset + len(page) if offset + len(page) < len(rows) else None,
                      "partial": any("error" in row for row in statuses), "retrieved_at_utc": now_utc()})
    except RepetierError as exc:
        return _failure(exc)


@mcp.tool()
def printer_capabilities(printer_slug: Optional[str] = None) -> str:
    """Read selected server configuration fields (firmware, bounds, heater limits).

    Use exact printer_slug in a fleet. These are configured limits, not a slicer
    profile or proof of physical safety; no account, serial path or webcam
    credentials are included.
    """
    if CONNECTION_MODE != "server":
        return _json({"error": "Printer capabilities require Repetier-Server."})
    try:
        client = _client()
        return _json(client.capabilities(client.resolve(printer_slug)))
    except RepetierError as exc:
        return _failure(exc)


@mcp.tool()
def printer_status(printer_slug: Optional[str] = None) -> str:
    """Read printer temperatures, job, current position and server online status.

    Select an exact printer_slug from list_printers() when multiple printers
    exist. A single configured printer can still omit the slug. In direct USB
    mode leave it omitted: this is a distinct single-device interface.
    """
    if CONNECTION_MODE == "server":
        try:
            client = _client()
            return _json(client.status(client.resolve(printer_slug)))
        except RepetierError as exc:
            return _failure(exc)
    if printer_slug is not None:
        return _serial_target_error(printer_slug)

    # Serial mode — query via M105 (temperatures) + M27 (SD progress)
    results = {}

    temp_lines = _send_gcode_serial("M105", wait_lines=3)
    results["raw_temp"] = temp_lines

    progress_lines = _send_gcode_serial("M27", wait_lines=3)
    results["raw_progress"] = progress_lines

    position_lines = _send_gcode_serial("M114", wait_lines=3)
    results["raw_position"] = position_lines

    # Parse temperature from "ok T:205.3 /200.0 B:59.8 /60.0" format
    parsed = {"hotend": {}, "bed": {}, "position": "", "job": {}}
    for line in temp_lines:
        if "T:" in line:
            try:
                parts = line.split()
                for part in parts:
                    if part.startswith("T:"):
                        vals = part[2:].split("/")
                        parsed["hotend"] = {
                            "actual_C": float(vals[0]),
                            "target_C": float(vals[1]) if len(vals) > 1 else 0,
                        }
                    elif part.startswith("B:"):
                        vals = part[2:].split("/")
                        parsed["bed"] = {
                            "actual_C": float(vals[0]),
                            "target_C": float(vals[1]) if len(vals) > 1 else 0,
                        }
            except (ValueError, IndexError):
                pass

    for line in progress_lines:
        if "SD printing byte" in line or "%" in line:
            parsed["job"]["progress_raw"] = line

    for line in position_lines:
        if line.startswith("X:") or "X:" in line:
            parsed["position"] = line
            break

    return json.dumps({"parsed": parsed, "raw": results}, indent=2)


# ── Tool: send_gcode ──────────────────────────────────────────────────────────

@mcp.tool()
def send_gcode(command: str, description: str = "", printer_slug: Optional[str] = None,
               confirmed: bool = False) -> str:
    """Send one reviewed G-code command to an exact printer.

    Query M105/M114/M115/M503 do not require confirmation. In server mode,
    other commands require fresh operator approval (confirmed=True). Never use
    raw commands to bypass thermal/safety limits; use the dedicated emergency
    stop tool for M112. In USB serial mode omit printer_slug.
    """
    cmd = command.strip().upper()
    # The tool accepts exactly one simple line, no line-number or secondary
    # command prefixes, so its confirmation checks cannot be bypassed.
    if not cmd or any(ch in command for ch in ("\n", "\r", "\x00")):
        return "Only a single reviewed G-code command is supported."
    code = cmd.split(";", 1)[0].strip()
    match = re.fullmatch(r"([GM][0-9]+)(?:[ 	][^;]*)?", code)
    if not match or re.search(r"\b[GM]\d+\b", code[len(match.group(1)):]):
        return "Only a single standard G/M-code command is supported."
    number = match.group(1)
    if number in ("M112", "M0"):
        return "This command requires explicit confirmation; use emergency_stop() for M112."
    if number in {"M302", "M211", "M500", "M501", "M502", "M851", "M206", "M303", "M42", "M997"}:
        return "This raw command changes protections or machine configuration. Use a reviewed local procedure."
    if CONNECTION_MODE == "server":
        try:
            if number in {"M105", "M114", "M115", "M503"}:
                # Read-only firmware query still requires an exact reachable
                # route and, in a fleet, an explicit printer slug.
                client = _client()
                row = client.resolve(printer_slug, write=True)
                result = client.get("send", printer_slug=row["slug"], data={"cmd": command})
                return _ack("send", row["slug"], result)
            if not confirmed:
                return "Fresh operator confirmation (confirmed=True) is required for non-query G-code."
            # Use the bounded temperature API rather than raw heating commands.
            if number in {"M104", "M109", "M140", "M190"}:
                return "Use set_temperature with the selected printer and verified configured limit."
            with _selected_write(printer_slug) as (client, row):
                return _ack("send", row["slug"],
                            client.get("send", printer_slug=row["slug"], data={"cmd": command}))
        except RepetierError as exc:
            return _failure(exc)
    if printer_slug is not None:
        return _serial_target_error(printer_slug)
    lines = _send_gcode_serial(cmd, wait_lines=10)
    note = f"[{description}] " if description else ""
    return f"{note}Sent: {cmd}\nResponse:\n" + "\n".join(lines)


@mcp.tool()
def list_jobs(printer_slug: Optional[str] = None) -> str:
    """Read the print queue for one exact Repetier printer; in a fleet pass printer_slug."""
    if CONNECTION_MODE != "server":
        return "Job listing requires Repetier-Server (CONNECTION_MODE=server)."
    try:
        client = _client()
        return _json(client.jobs(client.resolve(printer_slug)))
    except RepetierError as exc:
        return _failure(exc)


@mcp.tool()
def queue_gcode(filepath: str, printer_slug: str) -> str:
    """Queue an already reviewed .gcode on exactly one printer; explicitly not autostart.

    Confirm model/material compatibility before queueing. Check queue after an
    ambiguous response instead of retrying. The server may have separate
    scheduling rules; if automatic next-job startup is enabled, this tool stops.
    """
    return upload_and_print(filepath, autostart=False, printer_slug=printer_slug)


@mcp.tool()
def upload_and_print(filepath: str, autostart: bool = False, printer_slug: Optional[str] = None,
                     confirmed: bool = False) -> str:
    """Upload an approved local .gcode file to the selected printer.

    Queue only by default. Legacy autostart=True additionally requires fresh
    confirmed=True, exact online idle printer, operator present and material,
    bed and trajectory physically checked. In fleets pass exact printer_slug.
    Prefer queue_gcode() followed by start_job() with the read-back job identity.
    """
    if CONNECTION_MODE != "server":
        return "File upload requires Repetier-Server (CONNECTION_MODE=server)."
    if autostart and not confirmed:
        return "For autostart, obtain fresh operator-readiness approval and pass confirmed=True."
    try:
        with _selected_write(printer_slug) as (client, row):
            if autostart and not _idle(row):
                raise RepetierError("Selected printer is not expressly idle and online.")
            status = client.status(row)
            if status["autostart_next_print_as_reported"] not in (0, False):
                raise RepetierError("Automatic next-job startup is enabled or unavailable. "
                                    "Verify and disable it in Repetier before queue/start tools; "
                                    "use the local UI if this version does not report it.")
            _check_no_duplicate(client, row, filepath)
            result = client.upload(row, filepath, autostart=autostart)
            return _ack("upload_and_start" if autostart else "queue_only", row["slug"], result)
    except RepetierError as exc:
        return _failure(exc)


@mcp.tool()
def start_job(printer_slug: str, job_id: int, expected_name: str, confirmed: bool = False) -> str:
    """Start only the exact queued job ID AND name on an explicitly selected printer.

    confirmed=True means the operator explicitly confirmed this job, compatible
    material, clear bed/trajectory and being present. It is not sensor proof.
    Re-read online/idle state and queue before sending. No automatic retry.
    """
    if CONNECTION_MODE != "server":
        return "Starting a queued job requires Repetier-Server."
    if not confirmed:
        return "Obtain fresh operator-readiness approval and pass confirmed=True."
    if type(job_id) is not int or job_id <= 0 or not isinstance(expected_name, str) or not expected_name:
        return "Provide the exact positive job_id and exact expected_name returned by list_jobs()."
    try:
        with _selected_write(printer_slug) as (client, row):
            if not _idle(row):
                raise RepetierError("Selected printer is not expressly idle and online.")
            status = client.status(row)
            if status["autostart_next_print_as_reported"] not in (0, False):
                raise RepetierError("Automatic next-job startup is enabled or unavailable. "
                                    "Verify and disable it in Repetier before starting; "
                                    "use the local UI if this version does not report it.")
            matches = [job for job in client.jobs(row)["data"]
                       if type(job.get("id")) is int and job["id"] == job_id]
            if len(matches) != 1 or matches[0].get("name") != expected_name:
                raise RepetierError("Queued job identity differs or is missing. Refresh list_jobs().")
            if matches[0].get("state") not in ("stored", "waitstart", "waiting"):
                raise RepetierError("Queued job state does not explicitly permit starting.")
            # Refresh online/idle after matching the queue. A local process
            # lock does not prevent concurrent actions in the Repetier UI.
            row = client.resolve(row["slug"], write=True)
            if not _idle(row):
                raise RepetierError("Printer state changed; no start request sent.")
            return _ack("start_job", row["slug"],
                        client.get("startJob", printer_slug=row["slug"], data={"id": job_id}))
    except RepetierError as exc:
        return _failure(exc)


def _job_control(action, printer_slug, expected_job_id=None, expected_name=None):
    try:
        with _selected_write(printer_slug) as (client, row):
            rows = client.discover()
            row = client.resolve(row["slug"], write=True, inventory=rows)
            legacy_single = len(rows) == 1 and client.default_slug == row["slug"]
            if not legacy_single or expected_job_id is not None or expected_name is not None:
                if (type(expected_job_id) is not int or expected_job_id <= 0 or
                        not isinstance(expected_name, str) or not expected_name):
                    raise RepetierError("Provide the exact active job ID and name from fresh printer_status().")
                if row.get("jobid") != expected_job_id or row.get("job") != expected_name:
                    raise RepetierError("Current job identity has changed. Refresh status; no control request sent.")
            if not isinstance(row.get("job"), str) or row["job"] in ("", "none"):
                raise RepetierError("No identified active job on this printer.")
            state = row.get("jobstate")
            paused = row.get("paused") in (True, 1) or state == "paused"
            if action == "pause" and (paused or state not in (None, "", "printing", "running")):
                raise RepetierError("Current job is not reported running.")
            if action == "continueJob" and not paused:
                raise RepetierError("Current job is not reported paused.")
            return _ack(action, row["slug"], client.get(action, printer_slug=row["slug"]))
    except RepetierError as exc:
        return _failure(exc)


@mcp.tool()
def pause_print(printer_slug: Optional[str] = None, expected_job_id: Optional[int] = None,
                expected_name: Optional[str] = None) -> str:
    """Pause the active job of exactly one printer after explicit user approval.

    In a fleet specify slug and exact active job ID/name from printer_status().
    Only an identified, verified configured single printer can omit job identity.
    """
    if CONNECTION_MODE != "server":
        return "Pause requires Repetier-Server (CONNECTION_MODE=server)."
    return _job_control("pause", printer_slug, expected_job_id, expected_name)


@mcp.tool()
def resume_print(printer_slug: Optional[str] = None, confirmed: bool = False,
                 expected_job_id: Optional[int] = None, expected_name: Optional[str] = None) -> str:
    """Resume one specific paused job after fresh operator readiness confirmation.

    In a fleet specify slug and exact active job ID/name from printer_status().
    """
    if CONNECTION_MODE != "server":
        return "Resume requires Repetier-Server (CONNECTION_MODE=server)."
    if not confirmed:
        return "Fresh operator confirmation (confirmed=True) is required before resuming motion."
    return _job_control("continueJob", printer_slug, expected_job_id, expected_name)


@mcp.tool()
def cancel_print(printer_slug: Optional[str] = None, expected_job_id: Optional[int] = None,
                 expected_name: Optional[str] = None) -> str:
    """Stop one explicitly selected active job after user approval; irreversible.

    In a fleet specify slug and exact active job ID/name from printer_status().
    This is never a fleet-wide stop.
    """
    if CONNECTION_MODE != "server":
        return "Cancel requires Repetier-Server (CONNECTION_MODE=server)."
    return _job_control("stopJob", printer_slug, expected_job_id, expected_name)


@mcp.tool()
def set_temperature(target: str, temperature: int, printer_slug: Optional[str] = None,
                    confirmed: bool = False) -> str:
    """Set first hotend or sole heated-bed target on one selected printer.

    In server mode heating requires confirmed=True and a matching configuration
    with a verified configured maximum. Zero requests cooldown. Multiple beds
    or uncertain heater identity are not supported by this legacy method.
    """
    target_lower = target.lower().strip()
    if target_lower not in ("hotend", "bed"):
        return "Invalid target. Use 'hotend' or 'bed'."
    if type(temperature) is not int or temperature < 0 or temperature > 300:
        return f"Temperature {temperature}C is out of safe range (0-300C)."
    if CONNECTION_MODE == "server":
        if temperature > 0 and not confirmed:
            return "Fresh operator confirmation (confirmed=True) is required before heating."
        try:
            with _selected_write(printer_slug) as (client, row):
                config = client.capabilities(row)
                heaters = config["extruders"] if target_lower == "hotend" else config["heated_beds"]
                if not heaters or (target_lower == "bed" and len(heaters) != 1):
                    raise RepetierError("Heater identity is unavailable or ambiguous; use the local UI.")
                heater = heaters[0]
                if target_lower == "bed" and heater["installed"] not in (True, 1):
                    raise RepetierError("The selected printer's heated bed is not verified installed.")
                limit = heater.get("maxTemp")
                if temperature > 0 and (limit is None or not 0 < temperature <= limit):
                    raise RepetierError("Temperature exceeds or cannot be checked against the printer's configured limit.")
                action = "setExtruderTemperature" if target_lower == "hotend" else "setBedTemperature"
                params = {"temperature": temperature}
                if target_lower == "hotend":
                    params["extruder"] = 0
                return _ack(action, row["slug"], client.get(action, printer_slug=row["slug"], data=params))
        except RepetierError as exc:
            return _failure(exc)
    if printer_slug is not None:
        return _serial_target_error(printer_slug)
    cmd = f"M104 S{temperature}" if target_lower == "hotend" else f"M140 S{temperature}"
    lines = _send_gcode_serial(cmd, wait_lines=3)
    return f"{target_lower.title()} temperature request {temperature}C.\nResponse: {' '.join(lines)}"


# ── Tool: diagnose_error ───────────────────────────────────────────────────────

def _diagnostic_model(printer_model):
    if printer_model:
        return printer_model
    if CONNECTION_MODE != "server":
        return PRINTER_MODEL
    # A global model is only meaningful for a verified single configured
    # server target and only when the operator explicitly provided it.
    if PRINTER_SLUG and os.environ.get("PRINTER_MODEL"):
        try:
            rows = _client().discover()
            if len(rows) == 1 and rows[0]["slug"] == PRINTER_SLUG:
                return PRINTER_MODEL
        except RepetierError:
            pass
    return "generic"


@mcp.tool()
def diagnose_error(error_text: str, printer_model: Optional[str] = None) -> str:
    """
    Diagnose a 3D printer error and provide actionable repair guidance.

    Uses a knowledge base of known issues for the Sidewinder X1 and
    common Repetier/Marlin firmware errors.

    Args:
        error_text:    The error message or description of the problem.
                       Can be copied from Repetier-Host log window.
                       Examples: "THERMAL RUNAWAY", "layer shifting",
                       "extruder clicking", "communication error".
        printer_model: Explicit verified printer model, e.g. sidewinder_x1.
                       Fleet mode defaults to generic guidance; no assumed X1.

    Returns:
        Structured diagnosis with probable causes and step-by-step fixes.
    """
    model = _diagnostic_model(printer_model)
    diagnosis = _diagnose(error_text, model)

    lines = [
        f"Diagnosis for: '{error_text}'",
        f"   Printer: {model}",
        f"   Error type: {diagnosis['error_type']}",
        "",
        "Probable causes:",
    ]
    for i, cause in enumerate(diagnosis.get("causes", []), 1):
        lines.append(f"   {i}. {cause}")

    lines += ["", "Recommended fixes (in order):"]
    for fix in diagnosis.get("fixes", []):
        lines.append(f"   {fix}")

    gcode_helpers = diagnosis.get("gcode_helpers", [])
    if gcode_helpers:
        lines += ["", "Useful G-code commands for this issue:"]
        for gc in gcode_helpers:
            lines.append(f"   {gc}")

    lines += [
        "",
        "Guidance only: verify the actual model/firmware before applying a fix.",
        "Do not blindly run diagnostic commands. Confirm printer identity and physical safety.",
        "Run printer_status(printer_slug=...) before and after separately approved changes.",
    ]
    return "\n".join(lines)


# ── Tool: temperature_check ────────────────────────────────────────────────────

@mcp.tool()
def temperature_check(samples: int = 5, interval_seconds: float = 2.0, printer_slug: Optional[str] = None) -> str:
    """
    Take multiple temperature readings to check for stability.

    Useful for detecting intermittent thermal issues — a stable temperature
    should vary less than +/-2C between readings.

    Args:
        samples:          Number of temperature readings to take (1-20).
        interval_seconds: Seconds between readings (0.5-10).

    Returns:
        Table of hotend and bed temperatures with stability analysis.
    """
    samples = max(1, min(20, samples))
    interval_seconds = max(0.5, min(10.0, interval_seconds))

    readings = []

    selected = None
    if CONNECTION_MODE == "server":
        try:
            client = _client()
            selected = client.resolve(printer_slug)
        except RepetierError as exc:
            return _failure(exc)
        for i in range(samples):
            timestamp = time.strftime("%H:%M:%S")
            hotend, bed = None, None
            try:
                # Pin the *same* slug on every sample; never reselect a default.
                selected = client.resolve(selected["slug"])
                if selected.get("online") in (True, 1):
                    data = client.status(selected)["temperatures"]
                    hotend = data.get("hotend", {}).get("actual_C")
                    bed = data.get("bed", {}).get("actual_C")
            except RepetierError:
                pass
            readings.append({"t": timestamp, "hotend": hotend, "bed": bed})
            if i < samples - 1:
                time.sleep(interval_seconds)
    else:
        if printer_slug is not None:
            return _serial_target_error(printer_slug)
        for i in range(samples):
            lines = _send_gcode_serial("M105", wait_lines=3)
            timestamp = time.strftime("%H:%M:%S")
            hotend, bed = None, None
            for line in lines:
                if "T:" in line:
                    try:
                        parts = line.split()
                        for part in parts:
                            if part.startswith("T:"):
                                hotend = float(part[2:].split("/")[0])
                            elif part.startswith("B:"):
                                bed = float(part[2:].split("/")[0])
                    except (ValueError, IndexError):
                        pass
            readings.append({"t": timestamp, "hotend": hotend, "bed": bed})
            if i < samples - 1:
                time.sleep(interval_seconds)

    # Analysis
    hotend_vals = [r["hotend"] for r in readings if r["hotend"] is not None]
    bed_vals    = [r["bed"]    for r in readings if r["bed"]    is not None]

    lines = [f"Temperature check — {samples} samples at {interval_seconds}s intervals", ""]
    if selected is not None:
        lines.append(f"Printer slug: {selected['slug']}")
    lines.append(f"{'Time':<10} {'Hotend (C)':>12} {'Bed (C)':>10}")
    lines.append("-" * 36)
    for r in readings:
        h = f"{r['hotend']:.1f}" if r["hotend"] is not None else "err"
        b = f"{r['bed']:.1f}"    if r["bed"]    is not None else "err"
        lines.append(f"{r['t']:<10} {h:>12} {b:>10}")

    lines.append("-" * 36)
    if hotend_vals:
        spread = max(hotend_vals) - min(hotend_vals)
        status = ("INSUFFICIENT VALID SAMPLES" if len(hotend_vals) < 2 else
                  "STABLE ACROSS VALID SAMPLES" if spread < 2 else "UNSTABLE")
        lines.append(f"Hotend spread: {spread:.1f}C  {status}")
    if bed_vals:
        spread = max(bed_vals) - min(bed_vals)
        status = ("INSUFFICIENT VALID SAMPLES" if len(bed_vals) < 2 else
                  "STABLE ACROSS VALID SAMPLES" if spread < 1 else "UNSTABLE")
        lines.append(f"Bed spread   : {spread:.1f}C  {status}")

    if not hotend_vals:
        lines.append("\nCould not read temperatures. Check connection.")
        lines.append("Run diagnose_error('communication error') for troubleshooting.")

    return "\n".join(lines)


# ── Tool: list_serial_ports ────────────────────────────────────────────────────

@mcp.tool()
def list_serial_ports() -> str:
    """
    Scan and list all available serial ports on this computer,
    or show server connection info when in server mode.

    Returns:
        List of ports with device path, description and hardware ID,
        or server connection details.
    """
    if CONNECTION_MODE == "server":
        return "Running in SERVER mode; serial ports are not used.\n" + list_printers()

    import serial.tools.list_ports
    ports = serial.tools.list_ports.comports()
    if not ports:
        return "No serial ports found. Is the printer connected via USB?"

    lines = [f"{'Port':<20} {'Description':<35} {'Hardware ID'}"]
    lines.append("-" * 80)
    for p in sorted(ports, key=lambda x: x.device):
        lines.append(f"{p.device:<20} {(p.description or 'n/a'):<35} {p.hwid or ''}")

    detected = _auto_detect_port()
    if detected:
        lines.append(f"\nAuto-detected printer port: {detected}")
        lines.append(f"   Set: REPETIER_PORT={detected}")
    return "\n".join(lines)


# ── Tool: emergency_stop ───────────────────────────────────────────────────────

@mcp.tool()
def emergency_stop(printer_slug: Optional[str] = None) -> str:
    """Send M112 to exactly one selected printer during a real safety risk.

    In server mode pass the exact printer_slug (old configured single-printer
    builds can omit it). This tool does not stop every printer.
    A request acknowledgment cannot prove physical shutdown: if immediate
    hazard, use the printer's physical emergency stop or safe power cut.
    """
    if CONNECTION_MODE == "server":
        try:
            with _selected_write(printer_slug) as (client, row):
                return _ack("emergency_stop", row["slug"],
                            client.get("send", printer_slug=row["slug"], data={"cmd": "M112"}))
        except RepetierError as exc:
            return _failure(exc)
    if printer_slug is not None:
        return _serial_target_error(printer_slug)

    lines = _send_gcode_serial("M112", wait_lines=2)
    return "EMERGENCY STOP (M112) sent.\nPower-cycle the printer before resuming.\nResponse: " + " | ".join(lines)


# ── Tool: knowledge_base_summary ──────────────────────────────────────────────

@mcp.tool()
def knowledge_base_summary(printer_model: Optional[str] = None) -> str:
    """
    List all known error types in the diagnostic knowledge base.

    Returns the error categories and their symptom keywords,
    so you know what to look for in Repetier-Host log messages.
    """
    model = _diagnostic_model(printer_model)
    lines = [
        "Diagnostic Knowledge Base",
        f"   Printer model: {model}",
        "",
    ]
    specific = SIDEWINDER_X1_ERRORS if _is_x1_model(model) else {}
    all_errors = {**specific, **GENERIC_ERRORS}
    for error_id, data in all_errors.items():
        lines.append(f"  {error_id}")
        lines.append(f"   Symptoms: {', '.join(data['symptoms'])}")
        lines.append(f"   {len(data['causes'])} known cause(s) | {len(data['fixes'])} fix step(s)")
        lines.append("")
    lines.append("Use diagnose_error(error_text) with any symptom phrase.")
    return "\n".join(lines)


# ── Entry point ────────────────────────────────────────────────────────────────

def main():
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
