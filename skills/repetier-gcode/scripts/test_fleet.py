"""Synthetic two-printer registry, generic slicer wrapper, dry-run planning and read-only fallback."""
import argparse
import contextlib
from datetime import datetime, timezone, timedelta
import io
import json
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import urllib.parse

import fleet
import gcode
import repetier_read as rr


def base_config(material, nozzle, temp, bed, dimension):
    return {
        "printer_technology":"FFF", "gcode_flavor":"marlin2", "bed_shape":f"0x0,{dimension}x0,{dimension}x{dimension},0x{dimension}",
        "max_print_height":str(dimension), "nozzle_diameter":str(nozzle), "filament_type":material,
        "filament_diameter":"1.75", "temperature":str(temp), "first_layer_temperature":str(temp),
        "bed_temperature":str(bed), "first_layer_bed_temperature":str(bed),
        "layer_height":"0.2", "first_layer_height":"0.2", "perimeters":"3", "extrusion_multiplier":"1",
        "post_process":"", "start_gcode":r"G21\nG90\nM83", "end_gcode":r"M104 S0\nM140 S0",
        "min_layer_height":"0.10", "max_layer_height":str(nozzle*0.75)
    }


class FleetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.registry = self.root/"private"/"printers.json"
        self.a = self.write_profile("a.ini", base_config("PLA", .4, 205, 60, 180))
        self.a_petg = self.write_profile("a-petg.ini", base_config("PETG", .4, 230, 80, 180))
        self.b = self.write_profile("b.ini", base_config("PETG", .6, 240, 85, 300))
        self.model = self.root/"synthetic.stl"
        self.model.write_text("solid stub\nendsolid stub\n")
        self.enroll_args("studio", "machine-A", ["pla="+str(self.a),"petg="+str(self.a_petg)])
        self.enroll_args("studio", "machine-B", ["petg="+str(self.b)])

    def write_profile(self, name, config):
        p = self.root/name
        p.write_text("\n".join(f"{k} = {v}" for k,v in config.items()),encoding="utf-8")
        return p

    def cli(self, *argv):
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            code = fleet.main(["--registry", str(self.registry), *argv])
        return code, out.getvalue(), err.getvalue()

    def enroll_args(self,server,slug,profiles,replace=False):
        args=["enroll","--server",server,"--printer-slug",slug,"--name",slug,"--model","Synthetic test model","--firmware","test marlin","--technology","fff","--slicer",sys.executable,"--heated-bed","yes"]
        for p in profiles:
            args.extend(["--profile",p])
        if replace:
            args.append("--replace")
        code, out, err=self.cli(*args)
        self.assertEqual(code,0,err)
        self.assertTrue(json.loads(out)["enrolled"])

    def test_registry_exact_server_and_slug_and_private_paths(self):
        self.enroll_args("other", "machine-A", ["petg="+str(self.b)])
        data=fleet.load_registry(self.registry)
        self.assertEqual(fleet.printer_at(data,"studio","machine-A")["geometry"]["nozzle_mm"],0.4)
        self.assertEqual(fleet.printer_at(data,"other","machine-A")["geometry"]["nozzle_mm"],0.6)
        code, raw, _=self.cli("list")
        self.assertEqual(code,0)
        self.assertEqual(len(json.loads(raw)),3)
        self.assertNotIn("a.ini",raw)
        for server, slug in (("STUDIO","machine-A"),("studio","machine-a"),("studio","")):
            with self.subTest(server=server,slug=slug), self.assertRaises(ValueError):
                fleet.printer_at(data,server,slug)
        with self.assertRaises(ValueError):
            fleet.enroll(self.registry,"studio","machine-A",data["servers"]["studio"]["machine-A"])

    def test_material_requires_exact_profile_if_ambiguous_and_changed_hash_rejected(self):
        data=fleet.load_registry(self.registry)
        a=fleet.printer_at(data,"studio","machine-A")
        with self.assertRaises(ValueError):
            fleet.choose_profile(a,"ABS")
        duplicate=self.write_profile("other.ini",base_config("PETG",.4,230,80,180))
        self.enroll_args("studio","machine-A",["petg="+str(self.a_petg),"other="+str(duplicate)],replace=True)
        a=fleet.printer_at(fleet.load_registry(self.registry),"studio","machine-A")
        with self.assertRaises(ValueError):
            fleet.choose_profile(a,"PETG")
        self.assertEqual(fleet.choose_profile(a,"PETG","other")[0],"other")
        with duplicate.open("a",encoding="utf-8") as f:
            f.write("\n# changed")
        with self.assertRaisesRegex(ValueError,"changed"):
            fleet.verified_config(a,"PETG","other")

    def test_generic_two_printer_slices_with_different_settings_and_no_x1_override(self):
        def run(argv,**kwargs):
            cfg=gcode.read_ini(argv[2])
            self.assertEqual(argv[1],"--load")
            self.assertEqual(argv[3],"--export-gcode")
            self.assertFalse(kwargs.get("shell",False))
            Path(argv[5]).write_text(f"M109 S{cfg['temperature']}\nM190 S{cfg['bed_temperature']}\nM104 S0\nM140 S0\n; nozzle_diameter = {cfg['nozzle_diameter']}\n; filament_type = {cfg['filament_type']}\n")
            return argparse.Namespace(returncode=0,stdout="",stderr="")
        with patch("fleet.subprocess.run", side_effect=run) as mocked:
            for slug, mat, noz, hot in (("machine-A","PLA","0.4",205.0),("machine-B","PETG","0.6",240.0)):
                out=self.root/(slug+".gcode")
                code,raw,err=self.cli("slice","--server","studio","--printer-slug",slug,"--material",mat,"--output",str(out),str(self.model))
                self.assertEqual(code,0,err)
                info=json.loads(raw)
                self.assertEqual(info["metadata"]["nozzle_diameter"],[noz])
                self.assertEqual(info["command_targets"]["M109 S"]["values"],[hot])
                self.assertEqual(info["printer_slug"],slug)
                self.assertFalse(info["physical_print_started"])
                self.assertTrue(out.is_file())
            self.assertEqual(mocked.call_count,2)
        self.assertEqual(self.cli("slice","--server","studio","--printer-slug","machine-A","--material","PLA","--output",str(self.root/"machine-A.gcode"),str(self.model))[0],2)

    def test_slicer_blocks_non_fff_hardware_mismatch_and_unsafe_output(self):
        # FFF monitoring enrollment can exist without slicing profiles; so can resin.
        self.assertEqual(self.cli("enroll","--server","studio","--printer-slug","resin","--name","Resin","--model","Synthetic Resin","--firmware","unknown","--technology","resin")[0],0)
        data=fleet.load_registry(self.registry)
        with self.assertRaisesRegex(ValueError,"monitor-only"):
            fleet.choose_profile(fleet.printer_at(data,"studio","resin"),"PLA")
        args=argparse.Namespace(name="x",model="x",firmware="x",technology="fff",slicer=sys.executable,heated_bed="yes",profile=["pla="+str(self.a),"petg="+str(self.b)])
        with self.assertRaisesRegex(ValueError,"disagree"):
            fleet.make_printer(args)
        def bad_run(argv, **kw):
            Path(argv[5]).write_text("M109 S299\nM190 S60\n")
            return argparse.Namespace(returncode=0,stdout="",stderr="")
        out=self.root/"bad.gcode"
        with patch("fleet.subprocess.run", side_effect=bad_run):
            self.assertEqual(self.cli("slice","--server","studio","--printer-slug","machine-A","--material","PLA","--output",str(out),str(self.model))[0],2)
        self.assertFalse(out.exists())

    def test_no_heated_bed_profile_accepted_without_bed_commands(self):
        c=self.write_profile("unheated.ini",base_config("PLA",.4,205,0,140))
        args=argparse.Namespace(name="C",model="C",firmware="Marlin",technology="fff",slicer=sys.executable,heated_bed="no",profile=["pla="+str(c)])
        rec=fleet.make_printer(args)
        self.assertFalse(rec["capabilities"]["heated_bed"])
        fleet.validate_artifact({"warnings":[],"command_targets":{"M109 S":{"values":[205.0]}}},[],(205,0),False)
        with self.assertRaisesRegex(ValueError,"exceeds"):
            fleet.validate_artifact({"warnings":[],"command_targets":{"M109 S":{"values":[205.0]},"M190 S":{"values":[60.0]}}},[],(205,0),False)

    def test_dry_run_plans_by_compatibility_and_snapshot_unknown(self):
        req=[{"id":"request-1","material":"PETG","nozzle_mm":.4,"required_envelope_mm":[150,150,150],"quantity":2,"estimated_seconds_per_unit":1500},
             {"id":"request-2","material":"PETG","nozzle_mm":.6,"required_envelope_mm":[250,250,190],"quantity":1}]
        now=datetime.now(timezone.utc).isoformat()
        statuses=[{"printer_slug":"machine-A","online_as_reported":1,"retrieved_at_utc":now,"job":{"name":"none","state_as_reported":"idle"}},
                  {"printer_slug":"machine-B","error":"server offline"}]
        data=fleet.load_registry(self.registry)
        result=fleet.plan_requests(data,"studio",req,statuses)
        self.assertEqual(result["physical_actions"],0)
        self.assertEqual(result["requests"][0]["potential_matches"][0]["printer_slug"],"machine-A")
        self.assertEqual(result["requests"][0]["estimated_total_seconds_if_sequential"],3000)
        self.assertEqual(result["requests"][1]["potential_matches"],[])
        self.assertIn("no usable status snapshot",result["requests"][1]["excluded"][1]["unknown"])
        statuses[0]["retrieved_at_utc"]=(datetime.now(timezone.utc)-timedelta(minutes=5)).isoformat()
        self.assertEqual(fleet.plan_requests(data,"studio",req,statuses)["requests"][0]["potential_matches"],[])

    def test_plan_backend_snapshot_shape_does_not_infer_missing_job(self):
        requests=[{"id":"one","material":"PLA","nozzle_mm":.4,"required_envelope_mm":[100,100,80],"quantity":1}]
        now=datetime.now(timezone.utc).isoformat()
        good={"printer_slug":"machine-A","online":1,"state":"idle","retrieved_at_utc":now,"job":{"filename":"none","jobstate":None}}
        data=fleet.load_registry(self.registry)
        self.assertEqual(fleet.plan_requests(data,"studio",requests,[good])["requests"][0]["potential_matches"][0]["printer_slug"],"machine-A")
        missing={**good,"job":{"filename":None,"jobstate":None}}
        self.assertEqual(fleet.plan_requests(data,"studio",requests,[missing])["requests"][0]["potential_matches"],[])

    def test_cost_comparison_preserves_unknown(self):
        a=self.root/"estimated.gcode"; b=self.root/"unknown.gcode"
        a.write_text("; estimated printing time (normal mode) = 1h 2m 3s\n; filament used [g] = 50\n")
        b.write_text("; estimated printing time (silent mode) = 2h\n")
        code,raw,err=self.cli("compare",str(a),str(b),"--price-per-kg","100","--machine-per-hour","20")
        self.assertEqual(code,0,err)
        rows=json.loads(raw)
        self.assertEqual(rows[0]["estimated_seconds"],3723)
        self.assertEqual(rows[0]["material_cost"],5)
        self.assertAlmostEqual(rows[0]["machine_cost"],20*3723/3600)
        self.assertIsNone(rows[1]["estimated_seconds"])
        self.assertIsNone(rows[1]["material_cost"])


class ReadOnlyFleet(unittest.TestCase):
    def test_fleet_cli_requires_explicit_target_in_multi_printer_mode(self):
        rows=[{"slug":"a","online":1},{"slug":"b","online":1}]
        with patch("repetier_read.list_printers",return_value=rows), patch("repetier_read.request") as req, patch.dict("os.environ",{"REPETIER_SERVER_URL":"http://localhost:3344","REPETIER_PRINTER_SLUG":"a"}), patch.object(sys,"argv",["repetier_read.py","status"]), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(rr.main(),2)
            req.assert_not_called()

    def test_global_list_and_two_printer_partial_snapshot(self):
        url=urllib.parse.urlsplit(rr.endpoint("http://localhost:3344","","listPrinter"))
        self.assertEqual(url.path,"/printer/api/")
        with self.assertRaises(ValueError):
            rr.endpoint("http://localhost:3344","","stateList")
        calls=[]
        rows=[{"slug":"a","online":1},{"slug":"b","online":1}]
        def fake(base,slug,action,key):
            calls.append((slug,action))
            if action=="listPrinter":
                return rows
            if slug=="a":
                return {"a":{"extruder":[{"tempRead":0,"tempSet":0}],"heatedBed":{"tempRead":50}}}
            raise RuntimeError("synthetic unavailable")
        with patch("repetier_read.request",side_effect=fake):
            result=rr.fleet_status("http://localhost:3344",rr.list_printers("http://localhost:3344"))
        self.assertEqual(calls,[("","listPrinter"),("a","stateList"),("b","stateList")])
        self.assertEqual(result["printers"][0]["printer_slug"],"a")
        self.assertEqual(result["printers"][0]["hotend"]["actual_C"],0)
        self.assertEqual(result["printers"][0]["bed"]["actual_C"],50)
        self.assertEqual(result["printers"][1]["printer_slug"],"b")
        self.assertTrue(result["partial"])
        with self.assertRaises(ValueError):
            rr.snapshot({"b":{"extruder":[{"tempRead":100}]}},{"slug":"a"})


if __name__=="__main__":
    unittest.main()
