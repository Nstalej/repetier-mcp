# Maker setup: one server, many printers

The skill uses Repetier Server as the backend and a **private registry** to remember approved machine/material configurations. The MCP can see printers on the configured server. The slicer supports only the compatible and verified FFF profiles described below; monitor-only registration supports other technologies when Repetier itself supports them.

## 1. Discover

Install/configure Repetier Server on an appropriate machine according to its official documentation. Add printers in its UI and confirm the correct model, physical connections, firmware, geometry and thermal limits. Keep the service on an appropriate local/private network; don't create a public exposure for this skill.

Configure the Repetier MCP according to this repository's README. Choose the authorized server, and call `list_printers()`. Names can change or repeat; use exact case-sensitive slugs. For multiple servers select/configure each appropriate MCP connection separately and assign distinct local aliases (e.g. `studio`, `annex`). Do not assume a server alias automatically changes the connected API endpoint. If two servers have a printer with the same slug, the server alias keeps their registry records distinct, but the skill must still verify the actual MCP connection before reading/control. If a slug changes, re-discover and deliberately enroll the new identity.

For the chosen printer call `printer_capabilities(printer_slug=...)` where available. Reported firmware, dimensions and extruder counts help confirm the operator's profile but are not proof of true physical condition. If configuration is unknown or inconsistent, stop at monitoring.

## 2. Enroll private profiles

On the **same authorized computer** with the appropriate slicer executable and approved local profile files, export a **flat INI** in PrusaSlicer from that printer/filament/print setup. Inspect it with the operator. The machine must be a verified single-extruder FFF system, with compatible plain G/M-code start/end macros and approved geometry, nozzle, material, temperatures, flow and firmware flavor. Proprietary, resin, unsupported macro/firmware and multi-extruder slicing modes are intentionally not implemented; enroll monitor-only. Different slicers/versions have different behavior: do not assume their profile formats are interchangeable. 

Example commands, fictional paths and identities. For a printer with no verified profile:

```sh
python scripts/fleet.py enroll --server studio --printer-slug example_b --name "Printer B" --model "Other machine" --firmware "Unknown" --technology other
```

For a verified FFF printer with a heated bed (Windows/Linux/macOS: replace absolute paths and executable name with local approved ones; quote spaces):

```sh
python scripts/fleet.py enroll --server studio --printer-slug example_a --name "Printer A" --model "Verified FFF model" --firmware "Verified firmware" --technology fff --slicer "/absolute/path/prusa-slicer" --heated-bed yes --profile "pla-quality=/absolute/path/a-pla.ini" --profile "petg=/absolute/path/a-petg.ini"
```

Use `--heated-bed no` for machines explicitly without one; the approved bed target must be zero. Profile labels are independent from actual `filament_type` in the INI, so several PLA variants can coexist. Geometry, installed nozzle/filament diameter and G-code flavor must agree across a machine's profiles; re-enroll if the operator deliberately changes the physical setup. Machine geometry is taken from the approved profile, not guessed from a marketing model name.

The CLI stores profile file paths, SHA-256, approved geometry and capabilities, machine metadata and slicer path under the chosen server alias and exact slug in `$CODEX_HOME/repetier-gcode/printers.json` (fallback `~/.codex/repetier-gcode/printers.json`). It does **not** store credentials or server endpoint URLs. Don't share or commit the registry; it contains local profile paths, and those paths may not work on another computer. The optional global `--registry /private/elsewhere/printers.json` goes **before** the subcommand. Do not use a project repository for this file. An explicitly enrolled monitor-only printer can be upgraded after approving compatible profiles.

```sh
python scripts/fleet.py list
python scripts/fleet.py show --server studio --printer-slug example_a
```

No fuzzy/default target selection. `show` displays local paths: keep output private. To reapprove a changed profile or add another variant, repeat the full `enroll` command with all current approved profile options plus `--replace`; never silently reapprove modifications. The CLI serializes registry writes and refuses overwriting an enrolled identity without this flag.

## Monitoring

Use the configured MCP instance:

- `list_printers()` discovers all on that server.
- `printer_status(printer_slug="example_a")` obtains a specific status.
- `list_jobs(printer_slug="example_a")` obtains its job queue.
- `fleet_status()` obtains a bounded set of independent/read-only status snapshots; handle partial errors and omitted records. Do not assume a simultaneous snapshot.
- `printer_capabilities(printer_slug="example_a")` reads available printer configuration where supported.

Always pass the exact target on specific actions, including on a one-printer server. For fallback on the appropriate host set `REPETIER_SERVER_URL` and optional secret `REPETIER_SERVER_APIKEY` privately in its environment; do not put the key in CLI, files or chat. The local helper accepts HTTPS or loopback HTTP; use the configured MCP for a private network HTTP connection. It rejects redirects and permits only listPrinter/stateList/listJobs, no control.

```sh
python scripts/repetier_read.py list-printers
python scripts/repetier_read.py status --printer-slug example_a
python scripts/repetier_read.py jobs --printer-slug example_b
python scripts/repetier_read.py fleet-status
```

The fallback discovery uses the neutral listPrinter endpoint; individual reads use exact slug. Fleet fallback takes at most 16 entries per call and flags partial failures/truncation. Existing single-printer environment `REPETIER_PRINTER_SLUG` can supply the old exact read-only selection only on a one-printer server; for a fleet explicitly pass `--printer-slug`. No fallback guesses. Null means unavailable, never zero. Native `printTime` and `printedTimeComp` values are not relabeled elapsed/total without version-specific evidence. Retrieval time is not sensor sample time; telemetry does not prove physical clearance, quality, material or completion.

## 3. Prepare, compare and validate

```sh
python scripts/fleet.py slice --server studio --printer-slug example_a --material PLA --profile pla-quality --output result.gcode model.stl
python scripts/gcode.py inspect result.gcode
python scripts/fleet.py compare variant-a.gcode variant-b.gcode --price-per-kg 100 --machine-per-hour 10
```

The registry slicer preserves actual local macros/settings, validates the INI fingerprint/material/geometry and plain G-code output, and invokes only the provided approved PrusaSlicer binary with fixed arguments, no shell/post-processing. It checks generated commands/known heater targets against approved temperatures, verifies literal flow commands and rejects unknown local macros/conditionals or persistent/protection-altering commands. These are limited checks, not machine-safety, collision or quality certification. Inspect actual slicer notices, model placement, geometry, purge/park path, first layer and toolpaths independently. Some legitimate complex slicer profiles are too sophisticated for this helper; do not bypass checks. For a printer verified not to have a heated bed no positive bed target is allowed. Existing X1 overlays remain optional historical workflow; they are not the generic default.

Only approved bounded layer heights, perimeters, fill and supports may be explicitly overridden; thermal targets, extrusion compensation, firmware, geometry and macros are not set arbitrarily. Use separate G-code variants for distinct settings; never overwrite an artifact. Compare identical geometry and orientation with one setting changed. Estimate comparison uses explicit normal-mode slicer comment time/grams when present; otherwise unknown. Rates are caller-supplied, in one currency; cost excludes labor/material waste/other overhead unless separately calculated. Estimates are not observed results.

## 4. Dry-run candidate planning for several orders

Save a private fresh `fleet_status()` or fallback JSON result in a local file (never public). Verify it belongs to the selected server alias. Create a request array with one ID, explicit material, nozzle, required **as-oriented** bounding envelope, quantity, and optional estimated seconds per unit per request. Fictional example:

```json
[
  {"id": "demo-1", "material": "PLA", "nozzle_mm": 0.4,
   "required_envelope_mm": [100, 100, 40], "quantity": 3, "estimated_seconds_per_unit": 2400},
  {"id": "demo-2", "material": "PETG", "nozzle_mm": 0.6,
   "required_envelope_mm": [220, 180, 60], "quantity": 1}
]
```

```sh
python scripts/fleet.py plan --server studio --requests /private/requests.json --snapshots /private/snapshots.json
```

The planner gives potential matches only when the enrolled geometry's bounding box, nozzle, material profile and fresh reported idle/online state agree. Offline/busy, mismatched or unavailable records produce exclusion/unknown reasons. A partial error is not treated as a free machine. Missing or older-than-two-minutes per-printer timestamps are unknown. Bounding box is only a necessary condition (nonrectangular beds, support, skirt, purge and toolpath clearance need review). Quantity and estimate are simple sequential totals, not batching or capacity schedules. No reservations, queue writes, uploads, device changes or autonomous start. If a status format lacks fields needed for the planner, obtain a fresh more complete read-only snapshot or show unknown instead of fabricating values.

A separately authorized queue request may use the installed MCP's `queue_gcode(filepath=...,printer_slug=...)` if available. Queue-only and start are different operations. Verify queue after upload. For a separately authorized start, use the exact confirmed job and the operator present with freshly verified clearance, material and safe maintenance/sensor condition. The `confirmed=True` flag in `start_job(printer_slug,job_id,expected_name,confirmed=False)` is a fresh operator decision, not sensor-based permission. No automatic start or raw HTTP mutation. The skill scripts never perform these writes.

## Tests

From the repository root: `python -m unittest discover -s skills/repetier-gcode/scripts -p 'test_*.py' -v`. All tests are synthetic/offline: multiple registry identities on distinct servers, material/profile distinction, changed-file rejection, real wrapper command formation with mocked slicer, missing-vs-zero data, read-only discovery and partial status, costs and dry-run planning. These tests are not validation of all printers, firmware or real fleet workloads. Before using a newly enrolled actual machine, run a local synthetic slice and a read-only state check. The voluntary beta requires a separately authorized, supervised physical print for each claimed print-compatible configuration; follow the [beta protocol](../../../docs/BETA_TEST_ES.md) and verify actual part quality. Never start a print solely on the basis of telemetry or a simulated passing test.
