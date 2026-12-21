"""Exercise the two Windows install paths against one release manifest."""

import base64
import hashlib
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

from verify_windows_release import verify_release


class WindowsReleaseTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dist = Path(directory.name)
        name = "Omi-for-Windows-Setup-1.0.1.exe"
        self.installer = self.dist / name
        self.alias = self.dist / "omi-setup.exe"
        self.blockmap = self.dist / f"{name}.blockmap"
        self.blockmap.write_bytes(b"map")
        data = b"versioned installer"
        self.installer.write_bytes(data)
        self.alias.write_bytes(data)
        digest = base64.b64encode(hashlib.sha512(data).digest()).decode()
        self.manifest = {
            "version": "1.0.1",
            "files": [{"url": name, "sha512": digest, "size": len(data)}],
            "path": name,
            "sha512": digest,
        }

    def verify(self):
        (self.dist / "latest.yml").write_text(yaml.safe_dump(self.manifest), encoding="utf-8")
        verify_release(self.dist, "1.0.1")

    def test_matching_release(self):
        self.verify()

    def test_manual_alias_replacement(self):
        self.alias.write_bytes(b"previous build")
        with self.assertRaisesRegex(ValueError, "omi-setup.exe"):
            self.verify()

    def test_stale_manifest(self):
        for record, key in [
            (self.manifest, "version"),
            (self.manifest, "path"),
            (self.manifest, "sha512"),
            (self.manifest["files"][0], "url"),
            (self.manifest["files"][0], "sha512"),
        ]:
            with self.subTest(key=key):
                original = record[key]
                record[key] = "stale"
                with self.assertRaises(ValueError):
                    self.verify()
                record[key] = original

    def test_missing_exact_blockmap(self):
        self.blockmap.rename(self.dist / "stale.exe.blockmap")
        with self.assertRaises(FileNotFoundError):
            self.verify()


class WindowsPublishTests(unittest.TestCase):
    def test_publish_stages_only_the_verified_assets_without_overwriting(self):
        workflow = Path(__file__).resolve().parents[1] / "workflows/desktop_windows_release.yml"
        steps = yaml.safe_load(workflow.read_text(encoding="utf-8"))["jobs"]["build-and-publish"]["steps"]
        self.assertIn("verify_windows_release.py", steps[-2]["run"])
        script = steps[-1]["run"]
        result = subprocess.run(
            ["bash", "-c", 'gh() { printf "%s\\n" "$@"; }\n' + script],
            env={"VERSION": "1.0.1", "RELEASE_TAG": "v1.0.1-windows", "SIGNED": "false"},
            capture_output=True,
            text=True,
            check=True,
        )
        args = result.stdout.splitlines()
        self.assertEqual(args[:5], ["release", "create", "v1.0.1-windows", "--verify-tag", "--prerelease"])
        self.assertNotIn("--clobber", args)
        installer = "dist/Omi-for-Windows-Setup-1.0.1.exe"
        self.assertEqual(args[-4:], [installer, installer + ".blockmap", "dist/omi-setup.exe", "dist/latest.yml"])


if __name__ == "__main__":
    unittest.main()
