# Repetier + Codex: multi-printer maker workflow

This pre-release combines a Repetier MCP adapter, a reusable G-code skill and local per-printer profiles. The X1 is one historical example, not a generic firmware profile. Follow the [Spanish step-by-step maker guide](MULTI_PRINTER_ES.md) for Git checkout, Python setup, installing the skill and a read-only MCP configuration.

Repetier Server 2.0 is [free and end-of-development](https://www.repetier-server.com/the-end-of-repetier-server-development/). It supports multiple compatible printers from one server, but hardware, firmware and network support vary. The server is a private local service; do not expose it on the public Internet. Download [official final binaries](https://github.com/repetier/Repetier-Server/releases).

Use one MCP connection per server; discover the exact printer slug, keep a distinct approved slicer profile/material per machine, prepare G-code offline, then review the intended printer and its current queue. The skill can help plan multiple requests, but a plan is not permission to automatically upload, move or start a printer. Read-only first; each physical action requires a fresh explicit request and operator check. Queue/start are blocked if automatic next-job startup is enabled or unknown. A printer's sensor report does not certify physical clearance or part quality.

Try: `$repetier-gcode List my printers and jobs, then propose a compatible assignment for these models without changing anything.`

For an existing installation, review the changes and preserve private profile/registry files. The installer does not overwrite an existing skill or modify Codex MCP configuration. No fleet-wide hardware trials are needed to run the offline tests.

See the [Codex MCP setup guide](https://learn.chatgpt.com/docs/extend/mcp?surface=cli), [skills documentation](https://learn.chatgpt.com/docs/build-skills) and [Repetier API](https://www.repetier-server.com/manuals/programming/API/index.html).

## Beta physical print validation

Follow the [beta protocol and evidence form](BETA_TEST_ES.md). After read-only and local G-code validation, enable only `queue_gcode` and `start_job` in addition to the read tools, retaining tool approval prompts. Queue after explicit authorization, verify job ID/name and no unintended start, then obtain a fresh explicit operator confirmation and start the exact job while the operator is present. Monitor and record completion plus physical quality, elapsed time and optionally a cropped photo/measurements. The common [20 mm synthetic STL](../examples/beta/cube-20mm.stl) must be sliced for the actual machine, not shared as universal G-code. Physical print evidence is required to mark a configuration print-validated; a read-only, simulated, or manual start is not a successful agent-initiated print. Report partial results when blocked.
