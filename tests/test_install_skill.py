import importlib.util
from pathlib import Path
import tempfile
import unittest

p = Path(__file__).resolve().parents[1] / "scripts" / "install_skill.py"
spec = importlib.util.spec_from_file_location("install_skill", p)
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class InstallerTests(unittest.TestCase):
    def test_install_does_not_overwrite_existing(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            source = root / "source"
            source.mkdir()
            (source/"SKILL.md").write_text("skill")
            (source/"scripts").mkdir()
            (source/"scripts"/"entry.py").write_text("pass")
            target = installer.install(source, root/"skills")
            self.assertEqual((target/"scripts"/"entry.py").read_text(),"pass")
            (target/"local-machine.md").write_text("private")
            with self.assertRaises(FileExistsError):
                installer.install(source, root/"skills")
            self.assertEqual((target/"local-machine.md").read_text(),"private")

    def test_private_source_fails_before_creating(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            source = root/"source"
            source.mkdir()
            (source/"SKILL.md").write_text("skill")
            (source/"registry.local.json").write_text("{}")
            with self.assertRaises(ValueError):
                installer.install(source, root/"skills")
            self.assertFalse((root/"skills").exists())


if __name__=="__main__":
    unittest.main()
