import importlib.util
import json
from pathlib import Path
import unittest
from repetier_mcp.fleet import RepetierError

spec = importlib.util.spec_from_file_location("beta_report", Path(__file__).resolve().parents[1]/"scripts"/"beta_report.py")
beta = importlib.util.module_from_spec(spec)
spec.loader.exec_module(beta)


class FakeFleet:
    def __init__(self):
        self.calls = []
    def discover(self):
        self.calls.append("discover")
        return [{"slug":"private-name-or-ip","name":"Customer A","online":1,"job":"private-model.gcode"},
                {"slug":"private-second","online":0}]
    def resolve(self, slug, inventory):
        self.calls.append("resolve")
        for row in inventory:
            if row["slug"] == slug:
                return row
        raise RepetierError("secret token")
    def status(self, row):
        self.calls.append("status")
        if row["online"] == 0:
            raise RepetierError("raw private error")
        return {"printer_slug":row["slug"],"temperatures":{"hotend":{"actual_C":0,"target_C":0}},
                "position":{"X":0}, "job":{"filename":"private-model.gcode","progress_%":0,
                                           "printTime":0,"printedTimeComp":None}}
    def capabilities(self, row):
        self.calls.append("capabilities")
        return {"firmware":"Private custom build","bounds_as_configured":{"xMin":0,"xMax":500},
                "extruders":[{"maxTemp":300}],"heated_beds":[]}
    def jobs(self,row):
        self.calls.append("jobs")
        return {"data":[{"name":"private-model.gcode","id":123}]}


class BetaTests(unittest.TestCase):
    def test_redaction_and_partial_printer_failure(self):
        f=FakeFleet()
        report=beta.collect(f)
        dump=json.dumps(report)
        for secret in ("private-name-or-ip","Customer A","private-second","private-model.gcode",
                       "raw private error","Private custom build","secret token"):
            self.assertNotIn(secret,dump)
        self.assertEqual(report["discovered_count"],2)
        self.assertEqual(report["printers"][0]["status"],"passed")
        self.assertTrue(report["printers"][0]["state_fields"]["progress_field_present"])
        self.assertFalse(report["printers"][0]["state_fields"]["native_time_fields_present"]["printedTimeComp"])
        self.assertEqual(report["printers"][1]["status"],"failed")
        self.assertEqual(f.calls,["discover","status","capabilities","jobs","status","capabilities","jobs"])

    def test_unknown_exact_target_never_reads_another_machine(self):
        f=FakeFleet()
        result=beta.collect(f,"unknown")
        self.assertEqual(result["selection"],"unknown_or_unavailable")
        self.assertEqual(f.calls,["discover","resolve"])

    def test_selected_target_and_limit(self):
        f=FakeFleet()
        result=beta.collect(f,"private-second")
        self.assertEqual(result["tested_count"],1)
        self.assertEqual(result["printers"][0]["printer"],"printer-1")
        self.assertNotIn("private-second",json.dumps(result))
        self.assertEqual(beta.collect(FakeFleet(),limit=1)["selection"],"partial_inventory")

    def test_discovery_error_omits_details(self):
        class Bad:
            def discover(self):
                raise RepetierError("private address and key")
        report=beta.collect(Bad())
        self.assertEqual(report["discovery"],"failed")
        self.assertNotIn("private address",json.dumps(report))


if __name__=="__main__":
    unittest.main()
