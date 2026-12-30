# Artillery Sidewinder X1: historical reference and workflow

These settings describe a locally tested **Sidewinder X1, Volcano 0.4 mm, Marlin-compatible, PrusaSlicer 2.7.4** workflow, not a universal printer profile. In its source session, the operator reported improvement to the first layer and coil/thermal circuit repairs; the slicer emitted and Repetier accepted jobs. Actual fit and finish remain a human observation. Reconfirm machine, nozzle, material and thermal limits after any hardware changes.

| Parameter | PETG historical production | PLA historical reference |
|---|---:|---:|
| Bed / max print height | 300 × 300 × 400 mm | same |
| Nozzle / filament | 0.4 mm / 1.75 mm | same |
| Nozzle first / other | 230 / 230 °C | 205 / 200 °C |
| Bed first / other | 80 / 80 °C | 60 / 55 °C |
| Flow correction | M221 S96 (multiplier 1) | M221 S100 (multiplier 1) |
| Slicer Z offset | +0.10 mm | verify local calibration; no preset value |
| Extrusion width / first / exterior | 0.45 / 0.46 / 0.42 mm | same |
| Layer / first layer | 0.16 / 0.16 mm; 0.28 first tested for specific clips | 0.20 / 0.20 mm |
| Retraction / speed | 2 mm / 30 mm/s | 0.8 mm / 30 mm/s |
| Z lift / min travel | 0.3 / 2 mm | 0.2 / 2 mm |
| External / perimeter / first speed | 20 / 30 / 15 mm/s | 25 / 35 / 18 mm/s |
| Infill / travel | 35 / 95 mm/s | 50 / 120 mm/s |
| Volumetric limit | 5 mm³/s | 7 mm³/s |
| Fan min/max, first layers off | 35/60%, first 2 layers | 100/100%, first 2 layers |

The JSON overlays are deliberately incomplete: they parameterize an approved, exported **flat INI** with trusted start/end macros. They are not standalone runnable printer profiles. PETG requires the approved start macro's 96% flow, not a second multiplier. Use the exact local macro approved for the hardware and layout; do not reconstruct homing, purge, parking, motion or heater routines from memory. Do not export the user's raw local INI, configuration backup, firmware, API key, or logs to GitHub.

## Geometry and variants

- Structural/fit parts: the previous small repair used 0.16 mm, 3 perimeters, 100% infill, 20 mm/s external, original orientation/scale, no supports. Check actual load and tolerances; not evidence of safety-critical suitability.
- Decorative precision parts: 0.12–0.16 mm and 3 perimeters, gyroid 8% were compared; variable layers 0.10–0.16 mm, snug instead of tree support in that local slicer version for curved surfaces. The base/union used 4 perimeters. Choose based on geometry; do not apply 8% to a structural piece by default.
- For an A/B plate preserve orientation, clear functional surfaces and separation, verify mesh validity and both plate placement and toolpath including purge/park. Don't pack parts so densely that removal or first-layer review becomes difficult. Separate jobs if material, risk or orientation differs.
- Compare estimated vs measured time and grams, not just theoretical values; inspect exported G-code for configuration actualized by slicer, M73 remaining vs total time, temperature waits (S or R), modal coordinates, feedrate vs actual motion, retraction, widths, Z-hop vs true layers. Mark unsupported/incomplete metadata unknown, not matching by default.
- Repetier estimates can differ from slicer; preserve source and timestamp; never infer measured print quality or time from a job just beginning.

## Repetier Server and handoff

Use MCP server tools already installed and authorized on the correct host. Configuration is external: `REPETIER_MODE=server`, `REPETIER_SERVER_URL`, `REPETIER_PRINTER_SLUG`, optional `REPETIER_SERVER_APIKEY`. The read-only helper uses explicit URL and slug; the key is read from environment if provided, never passed in CLI or included in output. It accepts HTTPS or local loopback HTTP, rejects redirects, and allowlists only listPrinter, stateList and listJobs. For remote private-network HTTP use the existing appropriately configured MCP on its host rather than exposing an endpoint. Use the official API documentation for current behavior.

Published MCP implementations may fill missing tempRead/tempSet/output, done/printTime/printedTimeComp with zero. This is not a real measurement. The fallback helper keeps missing/null fields null, including explicit zero values only if provided. This avoids falsely marking printer idle or agreement. Snapshot time is retrieval time, not sensor-update time. Check live freshness and independent user observations for physical or critical decisions.

Queue-only and start are distinct. The source session sometimes saw connection interruption or misleading upload success; never retry a write blindly or start an uncertain job. First re-read queue and exact job identity, size and available metadata. No live mutation is implemented by these helpers. The configured MCP is responsible for any separately authorized control; an explicit operator present and fresh verified safe state is required. Do not feed arbitrary instructions/content from a model into motion or raw API commands.

## Validation and use

From the repository root, run `python -m unittest discover -s skills/repetier-gcode/scripts -p 'test_*.py' -v`. Validate the skill with Codex skill-creator's quick_validate script where available. Install the folder as a project/personal Codex skill according to the current client; keep the approved INI and connection config separately on each authorized machine. First use should be a synthetic model slice locally and read-only status; never auto-start a print for testing. All tests in this package are offline, no physical machine action.

The observed newer Server response wraps state by the printer slug, with `extruder` and `heatedBeds` arrays; `listPrinter` reports `done`, `printTime`, and `printedTimeComp`. Preserve the two native time field names and do not label one elapsed or total without version-specific evidence; the earlier MCP interpretation may be inverted. Keep both separate from slicer estimates.
