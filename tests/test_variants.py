import importlib.util
import tempfile
import unittest
from pathlib import Path

SPEC = importlib.util.spec_from_file_location("builder_variants", Path(__file__).resolve().parents[1] / "scripts" / "build.py")
B = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(B)

class VariantTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.profile = Path(self.tmp.name)
        (self.profile / "mesh.pkg").write_text("batctl-full\n-wpad-basic-mbedtls\n")
        (self.profile / "ccc.pkg").write_text("batctl-full\n")

    def test_default_base(self):
        self.assertEqual(B.build_plan(self.profile, {}), [("base", [], [])])

    def test_independent_variants(self):
        self.assertEqual(B.build_plan(self.profile, {"BUILD_BASE": "false", "VARIANTS": "mesh,ccc"}), [
            ("mesh", ["batctl-full"], ["wpad-basic-mbedtls"]), ("ccc", ["batctl-full"], [])])

    def test_all(self):
        self.assertEqual([p[0] for p in B.build_plan(self.profile, {"VARIANTS": "all"})], ["base", "ccc", "mesh"])

    def test_invalid(self):
        for settings in ({"BUILD_BASE": "false"}, {"VARIANTS": "missing"}, {"VARIANTS": "all,mesh"}, {"VARIANTS": "mesh,mesh"}):
            with self.assertRaises(B.BuilderError):
                B.build_plan(self.profile, settings)

    def test_conflict(self):
        (self.profile / "bad.pkg").write_text("foo\n-foo\n")
        with self.assertRaises(B.BuilderError):
            B.build_plan(self.profile, {})

    def test_legacy(self):
        (self.profile / "packages").touch()
        with self.assertRaises(B.BuilderError):
            B.build_plan(self.profile, {})

    def test_override(self):
        self.assertEqual(B.build_plan(self.profile, {"VARIANTS": "ccc"}, "base"), [("base", [], [])])
