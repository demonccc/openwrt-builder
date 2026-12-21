import hashlib
import importlib.util
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("builder_artifacts", ROOT / "scripts/build.py")
B = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(B)


class VariantArtifactTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.output = Path(self.tmp.name)

    def write_fixture(self, prefix, suffixes, *, metadata=True):
        hashes = {}
        for suffix in suffixes:
            name = prefix + suffix
            content = ("firmware " + suffix).encode()
            (self.output / name).write_bytes(content)
            hashes[name] = hashlib.sha256(content).hexdigest()
        if metadata:
            profiles = {"profiles": {"device": {
                "image_prefix": prefix,
                "images": [{"name": name, "sha256": digest}
                           for name, digest in hashes.items() if not name.endswith(".manifest")],
            }}}
            (self.output / "profiles.json").write_text(json.dumps(profiles))
        bom = prefix + ".bom.cdx.json"
        (self.output / bom).write_text(json.dumps({"name": prefix, "components": [
            {"name": name} for name in hashes
        ]}))
        (self.output / "BUILD_INFO").write_text("PROFILE=test\n")
        (self.output / "sha256sums").write_text("".join(
            f"{hashlib.sha256(path.read_bytes()).hexdigest()} *{path.name}\n"
            for path in sorted(self.output.iterdir()) if path.name != "BUILD_INFO"
        ))
        return hashes

    def verify_checksums(self):
        subprocess.run(["sha256sum", "-c", "sha256sums"], cwd=self.output,
                       check=True, capture_output=True)

    def test_router_names_metadata_and_checksums(self):
        prefix = "openwrt-25.12.6-ath79-generic-tplink_archer-a9-v6"
        hashes = self.write_fixture(prefix, ["-squashfs-factory.bin",
                                              "-squashfs-sysupgrade.bin", ".manifest"])
        B.name_variant_artifacts(self.output, "ccc")
        for old, digest in hashes.items():
            new = old.replace(prefix, prefix + "-ccc", 1)
            self.assertFalse((self.output / old).exists())
            self.assertEqual(hashlib.sha256((self.output / new).read_bytes()).hexdigest(), digest)
        profile = json.loads((self.output / "profiles.json").read_text())["profiles"]["device"]
        self.assertEqual(profile["image_prefix"], prefix + "-ccc")
        for image in profile["images"]:
            old = image["name"].replace(prefix + "-ccc", prefix, 1)
            self.assertEqual(image["sha256"], hashes[old])
            self.assertTrue((self.output / image["name"]).is_file())
        bom = json.loads((self.output / (prefix + "-ccc.bom.cdx.json")).read_text())
        self.assertEqual(bom["name"], prefix + "-ccc")
        self.assertTrue(all((self.output / c["name"]).is_file() for c in bom["components"]))
        self.assertEqual((self.output / "BUILD_INFO").read_text(), "PROFILE=test\n")
        self.verify_checksums()

    def test_x86_compound_extensions_and_fallback(self):
        prefix = "openwrt-25.12.6-x86-64-generic"
        suffixes = ["-ext4-combined-efi.img.gz", "-squashfs-combined.img.gz",
                    "-rootfs.tar.gz", "-kernel.bin", ".manifest"]
        self.write_fixture(prefix, suffixes, metadata=False)
        B.name_variant_artifacts(self.output, "mesh")
        for suffix in suffixes + [".bom.cdx.json"]:
            self.assertTrue((self.output / (prefix + "-mesh" + suffix)).is_file())
        bom = json.loads((self.output / (prefix + "-mesh.bom.cdx.json")).read_text())
        self.assertEqual(bom["name"], prefix + "-mesh")
        self.verify_checksums()

    def test_base_unchanged(self):
        self.write_fixture("openwrt-25.12.6-x86-64-generic", ["-ext4-combined.img.gz"])
        before = {p.name: p.read_bytes() for p in self.output.iterdir()}
        B.name_variant_artifacts(self.output, "base")
        self.assertEqual({p.name: p.read_bytes() for p in self.output.iterdir()}, before)

    def test_collision_and_signed_checksums_fail_without_renaming(self):
        prefix = "openwrt-test"
        self.write_fixture(prefix, ["-squashfs-sysupgrade.bin"])
        existing = self.output / (prefix + "-ccc-squashfs-sysupgrade.bin")
        existing.touch()
        with self.assertRaisesRegex(B.BuilderError, "collision"):
            B.name_variant_artifacts(self.output, "ccc")
        existing.unlink()
        (self.output / "sha256sums.asc").touch()
        with self.assertRaisesRegex(B.BuilderError, "signed"):
            B.name_variant_artifacts(self.output, "ccc")
        self.assertTrue((self.output / (prefix + "-squashfs-sysupgrade.bin")).exists())

    def test_finalization_for_all_build_modes(self):
        profile = self.output / "profile"
        profile.mkdir()
        (profile / "ccc.pkg").write_text("example\n")
        prefix = "openwrt-test-device"
        filename = prefix + "-squashfs-sysupgrade.bin"

        def produce(destination):
            destination.mkdir(parents=True, exist_ok=True)
            (destination / filename).write_bytes(b"firmware")
            (destination / "BUILD_INFO").write_text("PROFILE=test\n")

        def imagebuilder(_id, _dir, _settings, destination, *_):
            produce(destination)

        def source(_id, _dir, _settings, _ref, destination, *_):
            produce(destination)

        def batch(_id, _dir, _settings, _ref, builds, _jobs):
            for _, _, _, destination in builds:
                produce(destination)

        for mode in ("imagebuilder", "release-patched", "selective-source", "full-source"):
            with self.subTest(mode=mode):
                settings = {"METHOD": "imagebuilder" if mode == "imagebuilder" else "source",
                            "BUILD_MODE": mode, "DEVICE": "demo", "VARIANTS": "ccc",
                            "IMAGEBUILDER_URL": "test"}
                output = self.output / mode
                with (
                    patch.object(B, "resolve_profile", return_value=profile),
                    patch.object(B, "validate_profile_dir"),
                    patch.object(B, "parse_settings", return_value=settings),
                    patch.object(B, "selector_extras", return_value=([], [], "test", "test")),
                    patch.object(B, "download_imagebuilder"),
                    patch.object(B, "build_imagebuilder", side_effect=imagebuilder),
                    patch.object(B, "build_source", side_effect=source),
                    patch.object(B, "build_release_patched_variants", side_effect=batch),
                    patch.object(B, "build_release_patched", side_effect=source),
                ):
                    for override in (None, "ccc"):
                        B.build("demo", None, output, 1, override)
                        self.assertTrue((output / "demo-ccc" / (prefix + "-ccc-squashfs-sysupgrade.bin")).is_file())
                        self.assertFalse((output / "demo-ccc" / filename).exists())
                        self.assertEqual((output / "demo" / filename).exists(), override is None)


if __name__ == "__main__":
    unittest.main()
