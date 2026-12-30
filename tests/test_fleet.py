"""Synthetic MCP fleet tests: no network, printer, or real G-code execution."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

import httpx

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from repetier_mcp import server
from repetier_mcp.fleet import FleetClient, RepetierError, parse_state


ORIGINAL_CLIENT = httpx.Client


class FleetTests(unittest.TestCase):
    def setUp(self):
        self.inventory = [
            {"slug": "alpha", "name": "Alpha", "online": 1, "job": "none", "jobid": 0,
             "jobstate": "idle", "done": 0, "printTime": 0, "printedTimeComp": 0},
            {"slug": "beta", "name": "Beta", "online": 1, "job": "beta-job", "jobid": 7,
             "jobstate": "printing", "done": 40.0, "printTime": 10000.0, "printedTimeComp": 4000.0},
        ]
        self.states = {
            "alpha": {"extruder": [{"tempRead": 0, "tempSet": 0, "output": 0}, {"tempRead": 45}],
                      "heatedBeds": [{"tempRead": 18, "tempSet": 0}], "x": 0, "y": 1,
                      "condition": 1, "flowMultiply": 96, "autostartNextPrint": False},
            "beta": {"extruder": [{"tempRead": 210, "tempSet": 215}],
                     "heatedBed": {"tempRead": 58, "tempSet": 60}, "z": 12,
                     "autostartNextPrint": False},
        }
        self.queues = {"alpha": [{"id": 42, "name": "alpha-file", "state": "stored"}],
                       "beta": [{"id": 42, "name": "beta-file", "state": "stored"}]}
        self.calls = []
        self.call_lock = threading.Lock()
        self.state_fail = set()
        self.map_all = True
        self.barrier = None

        def handler(req):
            path = req.url.path
            action = req.url.params.get("a")
            slug = path.split("/")[-1]
            data = req.url.params.get("data", "{}")
            body = req.read() if req.method == "POST" else b""
            if req.method == "POST":
                action = "upload"
            with self.call_lock:
                self.calls.append((req.method, path, action, slug, json.loads(data), body))
            self.assertEqual(req.headers.get("x-api-key"), "synthetic-token")
            self.assertNotIn("synthetic-token", str(req.url))
            if action == "listPrinter":
                self.assertEqual(path, "/printer/api/")
                return httpx.Response(200, json=self.inventory)
            if action == "stateList":
                if slug in self.state_fail:
                    return httpx.Response(503, json={"error": "private details not returned"})
                return httpx.Response(200, json=self.states if self.map_all else {slug: self.states[slug]})
            if action == "listJobs":
                return httpx.Response(200, json={"data": self.queues[slug]})
            if action == "getPrinterConfig":
                return httpx.Response(200, json={
                    "general": {"slug": slug, "firmwareName": "Marlin", "printerVariant": "cartesian"},
                    "movement": {"xMin": 0, "xMax": 220, "yMin": 0, "yMax": 220, "zMin": 0, "zMax": 250},
                    "extruders": [{"maxTemp": 230 if slug == "alpha" else 260, "filamentDiameter": 1.75}],
                    "heatedBeds": [{"installed": True, "maxTemp": 100}],
                    "connection": {"serial": {"device": "private-path"}},
                    "webcam": {"dynamicUrl": "private-url"}
                })
            if action in {"pause","continueJob","stopJob","send","setExtruderTemperature",
                          "setBedTemperature","startJob","upload"}:
                if self.barrier and action == "pause":
                    self.barrier.wait(3)
                return httpx.Response(200, json={"ok": True, "private": "synthetic-token"})
            return httpx.Response(404, json={"error":"unknown"})

        transport = httpx.MockTransport(handler)
        self.patches = [
            patch.object(server,"CONNECTION_MODE","server"),
            patch.object(server,"SERVER_URL","http://example.invalid:3344"),
            patch.object(server,"SERVER_API_KEY","synthetic-token"),
            patch.object(server,"PRINTER_SLUG","alpha"),
            patch("repetier_mcp.fleet.httpx.Client", side_effect=lambda **kw: ORIGINAL_CLIENT(transport=transport,**kw)),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    def writes(self):
        return [(method,path,action,slug,data,body) for method,path,action,slug,data,body in self.calls
                if action not in {"listPrinter","stateList","listJobs","getPrinterConfig"}]

    def test_discovery_no_selection_and_duplicate_inventory(self):
        inventory = json.loads(server.list_printers())
        self.assertEqual([x["slug"] for x in inventory["printers"]], ["alpha","beta"])
        self.assertTrue(inventory["requires_explicit_slug"])
        self.assertIn("error", json.loads(server.printer_status()))
        self.assertIn("error", json.loads(server.pause_print()))
        self.assertEqual(self.writes(), [])
        self.inventory.append(dict(self.inventory[0]))
        self.assertIn("error", json.loads(server.list_printers()))

    def test_configured_single_legacy_calls(self):
        self.inventory = self.inventory[:1]
        self.assertEqual(json.loads(server.printer_status())["printer_slug"], "alpha")
        self.assertEqual(json.loads(server.list_jobs())["printer_slug"], "alpha")
        self.inventory[0].update({"job":"alpha-job","jobid":5,"jobstate":"printing"})
        self.assertEqual(json.loads(server.pause_print())["printer_slug"], "alpha")
        self.assertEqual(self.writes()[-1][3], "alpha")
        with patch.object(server, "PRINTER_SLUG", "not-present"):
            self.assertIn("error", json.loads(server.printer_status()))
            self.assertIn("error", json.loads(server.pause_print()))

    def test_solo_unconfigured_reads_but_no_implicit_write(self):
        self.inventory = self.inventory[:1]
        with patch.object(server, "PRINTER_SLUG", ""):
            self.assertEqual(json.loads(server.printer_status())["printer_slug"], "alpha")
            self.assertIn("error", json.loads(server.pause_print()))
            self.assertEqual(self.writes(), [])

    def test_exact_routes_and_zero_vs_missing(self):
        a = json.loads(server.printer_status("alpha"))
        b = json.loads(server.printer_status("beta"))
        self.assertEqual(a["temperatures"]["hotend"]["actual_C"], 0)
        self.assertEqual(a["temperatures"]["extruders"][1]["actual_C"], 45)
        self.assertIsNone(a["temperatures"]["extruders"][1]["target_C"])
        self.assertEqual(a["position"]["X"], 0)
        self.assertEqual(b["temperatures"]["bed"]["target_C"], 60)
        self.assertEqual(b["job"]["job_id"], 7)
        self.assertEqual(b["job"]["printTime"], 10000)
        self.assertEqual(b["job"]["printedTimeComp"], 4000)
        self.assertNotIn("remaining_min", b["job"])
        self.assertIsNone(b["temperatures"]["hotend"]["output_%"])
        self.assertEqual(json.loads(server.list_jobs("alpha"))["data"][0]["name"], "alpha-file")
        self.assertEqual(json.loads(server.list_jobs("beta"))["data"][0]["name"], "beta-file")
        paths = [x[1] for x in self.calls if x[2] == "stateList"]
        self.assertEqual(paths, ["/printer/api/alpha", "/printer/api/beta"])

    def test_unknown_or_wrong_slug_never_routes(self):
        for slug in ("Alpha", "../beta", "alpha%2Fbeta", "", "unknown"):
            self.assertIn("error", json.loads(server.printer_status(slug)))
            self.assertIn("error", json.loads(server.cancel_print(slug)))
        self.assertFalse(self.writes())
        self.states.pop("alpha")
        self.assertIn("error", json.loads(server.printer_status("alpha")))

    def test_fleet_snapshot_map_and_partial_failure(self):
        r = json.loads(server.fleet_status())
        self.assertEqual([row["printer_slug"] for row in r["printers"]], ["alpha","beta"])
        self.assertFalse(r["partial"])
        self.assertEqual(len([c for c in self.calls if c[2] == "stateList"]), 1)
        self.map_all = False
        self.state_fail.add("beta")
        r = json.loads(server.fleet_status())
        self.assertTrue(r["partial"])
        self.assertEqual(r["printers"][0]["printer_slug"], "alpha")
        self.assertIn("error", r["printers"][1])
        self.assertEqual(r["printers"][1]["printer_slug"], "beta")
        self.assertEqual(json.loads(server.fleet_status(limit=1))["next_offset"],1)
        self.assertEqual(json.loads(server.fleet_status(limit=1,offset=1))["next_offset"],None)
        self.assertIn("error",json.loads(server.fleet_status(limit=51)))

    def test_concurrent_mutations_keep_exact_slug(self):
        self.inventory[0].update({"job":"alpha-job","jobid":5,"jobstate":"printing"})
        self.barrier = threading.Barrier(2)
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda p: server.pause_print(*p),
                                      (("alpha",5,"alpha-job"),("beta",7,"beta-job"))))
        self.assertEqual([json.loads(x)["printer_slug"] for x in responses], ["alpha","beta"])
        self.assertCountEqual([x[1] for x in self.writes()],
                              ["/printer/api/alpha","/printer/api/beta"])
        self.assertNotIn("synthetic-token", "".join(responses))

    def test_mutation_active_job_exact_identity_and_state(self):
        self.assertIn("error", json.loads(server.pause_print("beta")))
        self.assertIn("error", json.loads(server.pause_print("beta", 7, "alpha-job")))
        self.assertIn("error", json.loads(server.cancel_print("beta", 999, "beta-job")))
        self.assertIn("error", json.loads(server.resume_print("beta", True, 7, "beta-job")))
        self.assertEqual(self.writes(), [])
        self.inventory[1].update({"jobstate": "paused", "paused": True})
        self.assertEqual(json.loads(server.resume_print("beta",True,7,"beta-job"))["printer_slug"], "beta")
        self.assertEqual(json.loads(server.cancel_print("beta",7,"beta-job"))["printer_slug"], "beta")
        self.assertEqual([w[2] for w in self.writes()], ["continueJob","stopJob"])

    def test_queue_only_default_and_confirmation(self):
        with tempfile.TemporaryDirectory() as tmp:
            # This text is never sent to a real printer. MockTransport only.
            file = Path(tmp) / "demo.gcode"
            file.write_text("; synthetic fixture only")
            result = json.loads(server.queue_gcode(str(file), "alpha"))
            self.assertEqual(result["request"], "queue_only")
            writes = self.writes()
            self.assertEqual(writes[-1][1], "/printer/job/alpha")
            body = writes[-1][-1]
            self.assertIn(b'name="autostart"', body)
            self.assertIn(b'\r\n0\r\n', body)
            self.assertIn(b'name="filename"; filename="demo.gcode"', body)
            self.assertIn("approval", server.upload_and_print(str(file), autostart=True, printer_slug="alpha"))
            self.assertEqual(len(self.writes()), len(writes))
            self.queues["alpha"].append({"name":"demo","state":"stored","id":99})
            self.assertIn("error", json.loads(server.queue_gcode(str(file), "alpha")))
            self.assertEqual(len(self.writes()), len(writes))
            self.states["beta"]["autostartNextPrint"] = True
            self.assertIn("error", json.loads(server.queue_gcode(str(file), "beta")))
            self.queues["alpha"].pop()
            self.states["alpha"].pop("autostartNextPrint")
            # Even an idle printer cannot queue if auto-start policy is unknown.
            self.assertIn("error", json.loads(server.queue_gcode(str(file), "alpha")))
            self.assertEqual(len(self.writes()), len(writes))

    def test_start_job_confirmation_identity_and_idle(self):
        self.assertIn("approval", server.start_job("alpha",42,"alpha-file"))
        self.assertIn("error", json.loads(server.start_job("alpha",42,"beta-file",True)))
        self.assertIn("error", json.loads(server.start_job("beta",42,"beta-file",True)))
        self.states["alpha"].pop("autostartNextPrint")
        self.assertIn("error", json.loads(server.start_job("alpha",42,"alpha-file",True)))
        self.states["alpha"]["autostartNextPrint"] = False
        self.assertEqual(self.writes(),[])
        response = json.loads(server.start_job("alpha",42,"alpha-file",True))
        self.assertEqual(response["printer_slug"],"alpha")
        self.assertEqual(self.writes()[-1][2:5],("startJob","alpha",{"id":42}))
        self.assertNotIn("started successfully", json.dumps(response))

    def test_capabilities_filter_and_heat_limit(self):
        a = json.loads(server.printer_capabilities("alpha"))
        self.assertEqual(a["extruders"][0]["maxTemp"],230)
        self.assertNotIn("private", json.dumps(a))
        self.assertIn("confirmation", server.set_temperature("hotend",240, "alpha"))
        self.assertIn("error",json.loads(server.set_temperature("hotend",240,"alpha",True)))
        self.assertEqual(self.writes(),[])
        result=json.loads(server.set_temperature("hotend",240,"beta",True))
        self.assertEqual(result["printer_slug"],"beta")
        self.assertEqual(self.writes()[-1][2:5],("setExtruderTemperature","beta",{"temperature":240,"extruder":0}))

    def test_serial_separation_and_generic_diagnosis(self):
        self.assertNotIn("bltouch_probe_error", server.knowledge_base_summary())
        self.assertIn("bltouch_probe_error", server.knowledge_base_summary("Artillery Sidewinder X1"))
        self.assertNotIn("bltouch_probe_error",server.knowledge_base_summary("Artillery Sidewinder X2"))
        self.assertIn("unknown",server.diagnose_error("BLTouch probe error"))
        with patch.object(server,"CONNECTION_MODE","serial"), patch.object(server,"_send_gcode_serial") as sender:
            self.assertIn("serial",server.send_gcode("M105", printer_slug="alpha"))
            self.assertIn("serial",server.printer_status("alpha"))
            self.assertIn("serial",server.emergency_stop("alpha"))
            sender.assert_not_called()

    def test_mcp_schema_and_registered_call(self):
        async def check():
            tools = {tool.name: tool.inputSchema for tool in await server.mcp.list_tools()}
            self.assertEqual(tools["start_job"]["required"], ["printer_slug","job_id","expected_name"])
            self.assertFalse(tools["start_job"]["properties"]["confirmed"]["default"])
            self.assertFalse(tools["upload_and_print"]["properties"]["autostart"]["default"])
            self.assertIn("printer_slug", tools["printer_status"]["properties"])
            answer = await server.mcp.call_tool("printer_status", {"printer_slug":"beta"})
            # FastMCP versions may return content alone or (content, metadata).
            content = answer[0] if isinstance(answer, tuple) else answer
            return json.loads(content[0].text)
        result = asyncio.run(check())
        self.assertEqual(result["printer_slug"],"beta")


class ParserTests(unittest.TestCase):
    def test_legacy_state_and_unknown_fields(self):
        d = parse_state({"state":0,"temp":{"extruder":[{"tempRead":0}],"bed":{"tempSet":0}},
                         "x":0})
        self.assertEqual(d["state"],"idle")
        self.assertEqual(d["temperatures"]["hotend"]["actual_C"],0)
        self.assertIsNone(d["temperatures"]["hotend"]["target_C"])
        self.assertEqual(d["temperatures"]["bed"]["target_C"],0)
        self.assertIsNone(d["temperatures"]["bed"]["actual_C"])

    def test_wrapped_state_never_selects_another_printer(self):
        with self.assertRaises(RepetierError):
            parse_state({"x":{"extruder":[{"tempRead":100}]}}, "not-x")
        with self.assertRaises(RepetierError):
            parse_state({"temp":{"extruder":[{"tempRead":100}]}}, "not-temp")

    def test_bad_url_and_neutral_route_protection(self):
        for base in ("ftp://example.invalid", "http://user:pass@example.invalid", "http://host:bad"):
            with self.assertRaises(RepetierError):
                FleetClient(base)
        client=FleetClient("http://example.invalid")
        for action, slug in [("startJob",""),("listPrinter","alpha"),("bogus","alpha"),("send","../x")]:
            with self.assertRaises(RepetierError):
                client.get(action,printer_slug=slug)


if __name__ == "__main__":
    unittest.main()
