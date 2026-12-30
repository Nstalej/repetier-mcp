"""Offline acceptance tests. Synthetic settings and responses only."""
import argparse
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import urllib.parse

import gcode
import repetier_read as rr


class GcodeTests(unittest.TestCase):
    def setUp(self):
        self.presets = json.loads(gcode.PROFILES.read_text())
        self.preset = self.presets["x1-petg"]
        self.base = dict(self.preset["settings"])
        self.base.update({"start_gcode": r"G21\nG90\nM83\nM221 S96",
                          "end_gcode": r"M104 S0\nM140 S0",
                          "z_offset": "0.1", "post_process": ""})
        self.args = argparse.Namespace(layer_height=None, first_layer_height=None,
                                       perimeters=None, fill_density=None, supports=None)

    def test_metadata_and_commands_are_separate(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "test.gcode"
            path.write_text("; layer_height = 0.16\n; filament used [g] = 1.5\n"
                            ";LAYER_CHANGE\nM109 R230\nM190 S80\nM221 S96\nG1 X1 F3000\nM104 S0\n")
            result = gcode.inspect(path)
            self.assertEqual(result["metadata"]["layer_height"], ["0.16"])
            self.assertIsNone(result["metadata"]["z_offset"])
            self.assertEqual(result["command_targets"]["M109 R"]["values"], [230.0])
            self.assertEqual(result["command_targets"]["M104 S"]["values"], [0.0])
            self.assertEqual(result["layer_change_markers"], 1)
            self.assertEqual(len(result["sha256"]), 64)
            self.assertEqual(result["warnings"], [])

    def test_detect_bypass_and_persistent_change(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "bad.gcode"
            p.write_text("M302 S0\nN5 M500\n; M851 in comment\n")
            self.assertEqual([w["command"] for w in gcode.inspect(p)["warnings"]], ["M302", "M500"])

    def test_merge_and_preserve_approved_macros(self):
        self.args.fill_density = 100
        self.args.first_layer_height = .28
        self.args.perimeters = 3
        merged = gcode.combined_profile(self.base, self.preset, self.args)
        self.assertEqual(float(merged["fill_density"].rstrip("%")), 100)
        self.assertEqual(merged["first_layer_height"], "0.28")
        self.assertEqual(merged["start_gcode"], self.base["start_gcode"])
        self.assertEqual(merged["extrusion_multiplier"], "1")
        self.assertEqual(merged["z_offset"], "0.1")

    def test_reject_wrong_flow_postprocess_machine(self):
        for change in ({"start_gcode": "M221 S100"}, {"post_process": "./some_script"},
                       {"nozzle_diameter": "0.6"}, {"start_gcode": r"M221 S96\nM500"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                gcode.combined_profile({**self.base, **change}, self.preset, self.args)

    def test_reject_incompatible_layer(self):
        self.args.layer_height = .3
        with self.assertRaises(ValueError):
            gcode.combined_profile(self.base, self.preset, self.args)

    def test_slice_wrapper_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            model, ini, out = root / "test.stl", root / "base.ini", root / "out.gcode"
            model.write_text("solid placeholder\nendsolid placeholder\n")  # transport stub only
            ini.write_text("\n".join(f"{k} = {v}" for k,v in self.base.items()))
            self.args.model, self.args.profile, self.args.output = map(str, (model, ini, out))
            self.args.preset = "x1-petg"
            self.args.slicer = os.sys.executable

            def fake_run(argv, **kw):
                self.assertEqual(argv[1], "--load")
                self.assertEqual(argv[3], "--export-gcode")
                self.assertFalse(kw.get("shell", False))
                self.assertEqual(gcode.read_ini(argv[2])["extrusion_multiplier"], "1")
                Path(argv[5]).write_text("M109 S230\nM190 S80\nM221 S96\nM104 S0\nM140 S0\n")
                return argparse.Namespace(returncode=0, stdout="", stderr="")
            with patch("gcode.subprocess.run", side_effect=fake_run):
                report = gcode.slice_model(self.args)
                self.assertTrue(out.is_file())
                self.assertFalse(report["physical_print_started"])
                self.assertEqual(report["sha256"], gcode.inspect(out)["sha256"])
                with self.assertRaises(ValueError):
                    gcode.slice_model(self.args)

    def test_bad_generated_targets_never_write_output(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            model, ini, out = root / "test.stl", root / "base.ini", root / "out.gcode"
            model.write_text("solid test\nendsolid test")
            ini.write_text("\n".join(f"{k} = {v}" for k,v in self.base.items()))
            self.args.model, self.args.profile, self.args.output = map(str, (model, ini, out))
            self.args.preset, self.args.slicer = "x1-petg", os.sys.executable
            def fake_run(argv, **kw):
                Path(argv[5]).write_text("M109 S260\nM190 S80\nM221 S96\n")
                return argparse.Namespace(returncode=0, stdout="", stderr="")
            with patch("gcode.subprocess.run", side_effect=fake_run), self.assertRaises(ValueError):
                gcode.slice_model(self.args)
            self.assertFalse(out.exists())


class RepetierTests(unittest.TestCase):
    def test_missing_zero_distinction(self):
        data = {"temp": {"extruder": [{"tempRead": 0}], "bed": {"tempSet": 0}},
                "activeJob": "synthetic", "done": 0}
        snap = rr.snapshot(data)
        self.assertEqual(snap["hotend"]["actual_C"], 0)
        self.assertIsNone(snap["hotend"]["target_C"])
        self.assertEqual(snap["bed"]["target_C"], 0)
        self.assertIsNone(snap["bed"]["actual_C"])
        self.assertEqual(snap["job"]["progress_as_reported"], 0)
        self.assertIsNone(snap["job"]["printTime_s_as_reported"])

    def test_real_schema_shape_with_synthetic_values(self):
        raw = {"test": {"extruder":[{"tempRead":229.5,"tempSet":230,"output":0}], "heatedBeds":[{"tempRead":80}], "flowMultiply":96, "hasXHome":True}}
        listed = {"slug":"test","online":1,"job":"synthetic","jobid":4,"done":0,"printTime":12,"printedTimeComp":100}
        snap = rr.snapshot(raw, listed)
        self.assertEqual(snap["hotend"]["actual_C"],229.5)
        self.assertEqual(snap["hotend"]["output_percent_as_reported"],0)
        self.assertIsNone(snap["bed"]["target_C"])
        self.assertEqual(snap["job"]["progress_as_reported"],0)
        self.assertEqual(snap["job"]["printTime_s_as_reported"],12)
        self.assertEqual(snap["flow_percent_as_reported"],96)

    def test_allowlisted_actions_no_mutation_or_remote_plaintext(self):
        for action in ("startJob", "send", "upload", "stopJob"):
            with self.subTest(action=action), self.assertRaises(ValueError):
                rr.endpoint("http://localhost:3344", "test", action)
        with self.assertRaises(ValueError):
            rr.endpoint("http://example.test", "test", "stateList", "synthetic")
        q = urllib.parse.urlsplit(rr.endpoint("http://localhost:3344", "test", "stateList"))
        self.assertEqual(urllib.parse.parse_qs(q.query)["a"], ["stateList"])
        self.assertEqual(q.path, "/printer/api/test")

    def test_select_exact_printer_not_first(self):
        self.assertEqual(rr.select_printer([{"slug":"other"}, {"slug":"test"}], "test")["slug"], "test")
        with self.assertRaises(ValueError):
            rr.select_printer([{"slug":"other"}], "test")
        with self.assertRaises(ValueError):
            rr.select_printer([{"slug":"test"}, {"slug":"test"}], "test")


if __name__ == "__main__":
    unittest.main()
