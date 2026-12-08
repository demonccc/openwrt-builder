import importlib.util
import io
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location("builder_archive", Path(__file__).resolve().parents[1] / "scripts" / "build.py")
B = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(B)

class Response(io.BytesIO):
    def __init__(self, data, size):
        super().__init__(data)
        self.headers = {"Content-Length": str(size)}

class ArchiveTests(unittest.TestCase):
    def test_truncated_download_retried(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(B, "CACHE_DIR", root / "cache"), patch.object(B.time, "sleep"), patch.object(B, "run") as extract, patch.object(B.urllib.request, "urlopen", side_effect=[Response(b"x", 3), Response(b"abc", 3)]) as fetch:
                url = "https://example.com/sdk.tar.zst"
                B.download_archive(url, root / "sdk", "sdk.tar.zst", "SDK")
                self.assertEqual(fetch.call_count, 2)
                extract.assert_called_once()
                self.assertEqual(B.cache_archive_path(url).read_bytes(), b"abc")

    def test_corrupt_cache_replaced(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(B, "CACHE_DIR", root / "cache"), patch.object(B.time, "sleep"), patch.object(B, "run", side_effect=[subprocess.CalledProcessError(2, "tar"), None]), patch.object(B.urllib.request, "urlopen", return_value=Response(b"abc", 3)) as fetch:
                url = "https://example.com/sdk.tar.zst"
                cache = B.cache_archive_path(url)
                cache.parent.mkdir(parents=True)
                cache.write_bytes(b"bad")
                B.download_archive(url, root / "sdk", "sdk.tar.zst", "SDK")
                fetch.assert_called_once()
                self.assertEqual(cache.read_bytes(), b"abc")
