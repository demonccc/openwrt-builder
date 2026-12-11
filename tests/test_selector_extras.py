import importlib.util
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location("builder_selector", Path(__file__).resolve().parents[1] / "scripts" / "build.py")
B = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(B)

CONFIG = 'var config = { // asu_extra_packages: ["ignored"]\n image_url: "https://example.com", asu_extra_packages: ["luci", "luci-app-attendedsysupgrade"], };'

class SelectorTests(unittest.TestCase):
    def test_config(self):
        self.assertEqual(B.parse_selector_config(CONFIG), ["luci", "luci-app-attendedsysupgrade"])
        with self.assertRaises(B.BuilderError):
            B.parse_selector_config("var config = {};")

    def test_invalid_package(self):
        with self.assertRaises(B.BuilderError):
            B.parse_selector_config('asu_extra_packages: ["bad name"]')

    def test_device_mapping(self):
        with patch.object(B, "CACHE_DIR", None), patch.object(B, "selector_read", side_effect=[CONFIG, '{"tplink,archer-a9-v6":["extra"]}']) as fetch:
            extras, device, source, device_source = B.selector_extras("tplink_archer-a9-v6")
            self.assertEqual(extras, ["luci", "luci-app-attendedsysupgrade"])
            self.assertEqual(device, ["extra"])
            self.assertEqual(fetch.call_count, 2)

    def test_optional_map_404_and_fallback(self):
        missing = urllib.error.HTTPError("url", 404, "missing", {}, None)
        with patch.object(B, "CACHE_DIR", None), patch.object(B, "selector_read", side_effect=[OSError("unavailable"), CONFIG, missing]):
            extras, device, source, device_source = B.selector_extras("device")
            self.assertEqual(device, [])
            self.assertTrue(source.startswith(B.SELECTOR_FALLBACK))
            self.assertIn("404", device_source)

    def test_cache_fallback(self):
        missing = urllib.error.HTTPError("url", 404, "missing", {}, None)
        with tempfile.TemporaryDirectory() as tmp, patch.object(B, "CACHE_DIR", Path(tmp)):
            with patch.object(B, "selector_read", side_effect=[CONFIG, missing]):
                B.selector_extras("device")
            with patch.object(B, "selector_read", side_effect=[OSError("offline"), OSError("offline"), missing]):
                self.assertTrue(B.selector_extras("device")[2].startswith("cache:"))

    def test_exclusions_and_duplicates(self):
        plan = [("base", [], []), ("custom", ["luci", "extra"], ["luci-app-attendedsysupgrade"])]
        self.assertEqual(B.apply_selector_extras(plan, ["luci", "luci-app-attendedsysupgrade"]), [
            ("base", ["luci", "luci-app-attendedsysupgrade"], []),
            ("custom", ["luci", "extra"], ["luci-app-attendedsysupgrade"])])
