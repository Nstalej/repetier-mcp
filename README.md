# repetier-mcp

**MCP server for Repetier-Host / Repetier-Server -- monitor and coordinate compatible 3D printers with AI.**

Connect an MCP-compatible AI to your Repetier Server and its compatible printers.
Get live temperature readings, job progress, intelligent error diagnosis,
and printer-specific repair guidance -- including a built-in knowledge base
for the **Artillery Sidewinder X1**.

> English README | [Espanol](docs/README_es.md)

---

## Multi-printer maker preview

[English quick guide](docs/MULTI_PRINTER.md) · [Guía paso a paso en español](docs/MULTI_PRINTER_ES.md) · [Reusable Codex skill](skills/repetier-gcode/SKILL.md) · [Beta testing / pruebas beta](docs/BETA_TEST_ES.md)

Discover all configured printers, select an exact printer slug for each request, monitor a fleet and keep independent material and machine profiles. The skill prepares G-code offline using an approved local slicer profile; Repetier handles the real printer connection. Start read-only with `list_printers` and `fleet_status`. For controls, specify the exact target and get fresh operator authorization; uploading to the queue does not imply starting a print.

**Beta goal:** validate a complete supervised agent-to-physical-print workflow. Follow the [beta protocol](docs/BETA_TEST_ES.md), using the [20 mm synthetic cube](examples/beta/cube-20mm.stl), and report queue, confirmed start, monitoring, completion and part quality. Read-only evidence is valuable but is not print validation.

The X1 knowledge base is an optional model-specific resource, not a universal printer configuration. Repetier Server [2.0 is free and its active development has ended](https://www.repetier-server.com/the-end-of-repetier-server-development/). Use the [official binaries](https://github.com/repetier/Repetier-Server/releases), supported hardware and a private local network. This project is not an autonomous safety or scheduling system.

## What you can do

| Tell Claude...                                   | What happens                                      |
|--------------------------------------------------|---------------------------------------------------|
| "What's the printer temperature?"               | Returns hotend + bed temps in real time           |
| "My printer has layer shifting problems"         | Diagnoses causes, gives step-by-step repair guide |
| "Send M503 to read current settings"             | Sends G-code, returns EEPROM values               |
| "Check if temps are stable"                      | Takes 5 readings over 10s, detects instability    |
| "Prepare benchy.gcode for printer A"             | Queue only after review; starting is separate        |
| "Pause the print"                                | Pauses current job via Repetier-Server            |
| "Set bed temperature to 60"                      | Sets heated bed to 60C                            |
| "What port is my printer on?"                    | Scans serial ports and auto-detects printer       |

---

## Quick start

### Install from GitHub

This draft branch is the **0.3.0a1** maker preview. The normal commands below install the current default branch; to test this preview, use the branch checkout in the [maker guide](docs/MULTI_PRINTER_ES.md).

```bash
pip install git+https://github.com/Nstalej/repetier-mcp.git
```

Or with `uv` (recommended -- faster, no dependency conflicts):

```bash
pip install uv
uv pip install git+https://github.com/Nstalej/repetier-mcp.git
```

For **serial mode** (direct USB), also install pyserial:

```bash
pip install "repetier-mcp[serial] @ git+https://github.com/Nstalej/repetier-mcp.git"
```

For development:

```bash
git clone https://github.com/Nstalej/repetier-mcp.git
cd repetier-mcp
pip install -e ".[dev]"
pytest
```

---

## Connection Modes

repetier-mcp supports two connection modes:

### Mode 1: Repetier-Server (recommended)

Connects via HTTP REST API to Repetier-Server running on your network.
Supports all features including file upload, pause/resume, and job management.

### Mode 2: Direct Serial (USB)

Connects directly to the printer via USB/serial port (pyserial).
Classic mode for Repetier-Host users. Requires the `serial` extra.

---

## Configuration

### Repetier-Server mode

| Variable                 | Default                    | Description                          |
|--------------------------|----------------------------|--------------------------------------|
| `REPETIER_MODE`          | `serial`                   | Set to `server`                      |
| `REPETIER_SERVER_URL`    | `http://localhost:3344`    | Full URL of Repetier-Server          |
| `REPETIER_SERVER_APIKEY`  | *(empty)*                  | API key from Repetier-Server         |
| `REPETIER_PRINTER_SLUG`  | *(empty)*                  | Optional legacy single-printer slug; omit for fleet |
| `PRINTER_MODEL`          | `generic` (server)         | Optional confirmed single-printer diagnostic model |

### Direct USB / serial mode

| Variable          | Default        | Description                                      |
|-------------------|----------------|--------------------------------------------------|
| `REPETIER_MODE`   | `serial`       | Connection mode: `serial` or `server`            |
| `REPETIER_PORT`   | *(auto)*       | Serial port, e.g. `/dev/ttyUSB0` or `COM3`      |
| `REPETIER_BAUD`   | `115200`       | Baud rate -- **use `250000` for Sidewinder X1**  |
| `PRINTER_MODEL`   | `sidewinder_x1`| Printer model for targeted diagnostics           |

> **Auto-detection:** If `REPETIER_SERVER_URL` is set and `REPETIER_MODE` is not,
> the server mode is auto-selected.

---

## Claude Desktop Setup (legacy single-printer examples)

Use the fleet guide above for multiple printers; do not copy X1-specific values to other hardware.

### Windows

#### Step 1 -- Find your printer's COM port (serial mode only)

1. Connect the printer via USB
2. Open **Device Manager** (`Win + X` > Device Manager)
3. Expand **Ports (COM & LPT)**
4. Look for `USB-SERIAL CH340 (COM3)` or similar
5. Note your port number

> **Sidewinder X1:** uses the CH340 chip. If nothing appears, install the driver from
> [wch-ic.com/downloads/CH341SER_EXE.html](http://www.wch-ic.com/downloads/CH341SER_EXE.html)

#### Step 2 -- Configure Claude Desktop

Open (or create) the config file at:
```
C:\Users\YOUR_USERNAME\AppData\Roaming\Claude\claude_desktop_config.json
```

**Server mode (recommended):**

```json
{
  "mcpServers": {
    "repetier": {
      "command": "python",
      "args": ["-m", "repetier_mcp.server"],
      "env": {
        "REPETIER_MODE":          "server",
        "REPETIER_SERVER_URL":    "http://localhost:3344",
        "REPETIER_SERVER_APIKEY": "YOUR_API_KEY_HERE",
        "REPETIER_PRINTER_SLUG":  "SidewinderX1",
        "PRINTER_MODEL":          "sidewinder_x1"
      }
    }
  }
}
```

**Serial mode:**

```json
{
  "mcpServers": {
    "repetier": {
      "command": "python",
      "args": ["-m", "repetier_mcp.server"],
      "env": {
        "REPETIER_MODE":  "serial",
        "REPETIER_PORT":  "COM3",
        "REPETIER_BAUD":  "250000",
        "PRINTER_MODEL":  "sidewinder_x1"
      }
    }
  }
}
```

Restart Claude Desktop.

---

### Linux

```bash
pip install "git+https://github.com/Nstalej/repetier-mcp.git"
# For serial mode:
# pip install "repetier-mcp[serial] @ git+https://github.com/Nstalej/repetier-mcp.git"
# sudo usermod -a -G dialout $USER  # then log out and back in
```

Edit `~/.config/Claude/claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "repetier": {
      "command": "python3",
      "args": ["-m", "repetier_mcp.server"],
      "env": {
        "REPETIER_MODE":          "server",
        "REPETIER_SERVER_URL":    "http://localhost:3344",
        "REPETIER_SERVER_APIKEY": "YOUR_API_KEY_HERE",
        "REPETIER_PRINTER_SLUG":  "SidewinderX1",
        "PRINTER_MODEL":          "sidewinder_x1"
      }
    }
  }
}
```

---

### macOS

```bash
pip install "git+https://github.com/Nstalej/repetier-mcp.git"
```

Edit `~/Library/Application Support/Claude/claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "repetier": {
      "command": "python3",
      "args": ["-m", "repetier_mcp.server"],
      "env": {
        "REPETIER_MODE":          "server",
        "REPETIER_SERVER_URL":    "http://localhost:3344",
        "REPETIER_SERVER_APIKEY": "YOUR_API_KEY_HERE",
        "REPETIER_PRINTER_SLUG":  "SidewinderX1",
        "PRINTER_MODEL":          "sidewinder_x1"
      }
    }
  }
}
```

---

## Troubleshooting (Windows)

| Problem | Solution |
|---|---|
| Printer not in Device Manager | Try a different USB cable -- many cables are charge-only |
| CH340 driver missing | Install from [wch-ic.com](http://www.wch-ic.com/downloads/CH341SER_EXE.html) |
| Port busy / access denied | Close Repetier-Host first -- it and this MCP can't share the port |
| Random disconnects during print | Disable USB power management in Device Manager > USB Hubs |
| Cannot connect to server | Verify Repetier-Server is running and the URL/port are correct |
| API key error | Check REPETIER_SERVER_APIKEY matches the key in Repetier-Server settings |
| Printer slug not found | Check REPETIER_PRINTER_SLUG matches the printer name in Repetier-Server |

---

## Available tools

| Tool                     | Mode   | Description                                             |
|--------------------------|--------|---------------------------------------------------------|
| `list_printers`           | Server | Discover exact printer slugs and online/job state       |
| `fleet_status`            | Server | Get independent status snapshots for multiple printers  |
| `printer_capabilities`    | Server | Read reported machine capabilities for verification     |
| `printer_status`         | Both   | Temperatures, job, position for the selected slug        |
| `send_gcode`             | Both   | Send any G-code / M-code command                        |
| `temperature_check`      | Both   | Multi-sample temperature stability analysis             |
| `set_temperature`        | Both   | Set hotend or bed temperature                           |
| `list_jobs`              | Server | List the selected printer queue                         |
| `queue_gcode`             | Server | Queue a reviewed file, never autostart                   |
| `start_job`               | Server | Explicitly confirmed start for a verified exact job     |
| `upload_and_print`       | Server | Upload only by default; explicit start is separate      |
| `pause_print`            | Server | Pause the current print job                             |
| `resume_print`           | Server | Resume a paused print job                               |
| `cancel_print`           | Server | Cancel/stop the current print                           |
| `diagnose_error`         | Both   | AI-powered error diagnosis with repair steps            |
| `knowledge_base_summary` | Both   | Show all known error types and their symptoms           |
| `list_serial_ports`      | Both   | Scan serial ports or show server connection info        |
| `emergency_stop`         | Both   | Send M112 emergency stop                                |

---

## Repetier-Server REST API Reference

The server mode uses the Repetier-Server REST API:

```text
GET /printer/api/?a=listPrinter&data={...}           # server-wide inventory
GET /printer/api/{slug}?a=stateList&data={...}        # exact printer state
GET /printer/api/{slug}?a=listJobs&data={...}         # exact printer queue
```

Use the local authenticated connection with the API key header, not exposed query strings. See the [official API](https://www.repetier-server.com/manuals/programming/API/index.html) for details. Prefer the MCP's validated queue/start tools for writes; never use raw API examples as automated print authority.

---

## Diagnostic knowledge base

Built-in error database for the Artillery Sidewinder X1 -- **11 error types**:

| Error type                 | Key symptoms                                         |
|----------------------------|------------------------------------------------------|
| `thermal_runaway`          | THERMAL RUNAWAY, Heating failed, temp sensor         |
| `layer_shifting`           | Layer shift, skipped steps, position lost            |
| `z_offset_drift`           | First layer issues, bed leveling problems            |
| `extruder_clicking`        | Clicking, grinding, under extrusion                  |
| `communication_error`      | Printer offline, no response, timeout                |
| `bed_adhesion`             | Warping, not sticking, lifting corners               |
| `bltouch_probe_error`      | BLTouch alarm, probe deploy/stow failed              |
| `tmc_driver_noise`         | Motor noise, TMC2208 whining, stepper vibration      |
| `hotend_ptfe_degradation`  | Burning smell, PTFE fumes, heat creep, repeat clogs  |
| `tft_display_error`        | Screen frozen, white screen, TFT not responding      |
| `psu_failure`              | Random shutdown, printer dies, 24V rail drop         |

Plus **4 generic errors** (mintemp, maxtemp, filament_runout, sd_card_error).

Diagnostic guidance is model-specific; only use X1 advice for a confirmed X1. Verify the current manufacturer guidance. Do not execute historical troubleshooting commands automatically.

---

## Roadmap

- [ ] OctoPrint compatibility layer
- [ ] Klipper / Moonraker support
- [ ] Webcam snapshot integration
- [ ] Print time prediction analysis
- [ ] Filament usage tracking
- [ ] Sidewinder X1 EEPROM tuning wizard

---

## Contributing

Issues and PRs are welcome. Especially:
- Additional printer models for the diagnostic KB
- Klipper / Moonraker adapter

```bash
git clone https://github.com/Nstalej/repetier-mcp
cd repetier-mcp
pip install -e ".[dev]"
pytest
```

---

## License

MIT -- See [LICENSE](LICENSE)
