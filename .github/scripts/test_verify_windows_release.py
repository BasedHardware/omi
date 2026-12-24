"""Exercise the two Windows install paths against one release manifest."""

import base64
import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

from verify_windows_candidate import verify_candidate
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

    def test_candidate_has_no_publisher_and_records_exact_installer(self):
        self.verify()
        config = self.dist / "win-unpacked/resources/app-update.yml"
        config.parent.mkdir(parents=True)
        identity = "updaterCacheDirName: omi-windows-updater\n"
        config.write_text(identity + "publisherName: Example\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "publisher"):
            verify_candidate(self.dist, "a" * 40)
        config.write_text(identity, encoding="utf-8")
        verify_candidate(self.dist, "a" * 40)
        receipt = json.loads((self.dist / "candidate.json").read_text(encoding="utf-8"))
        self.assertEqual(receipt["source"], "a" * 40)
        self.assertEqual(receipt["sha256"]["omi-setup.exe"], hashlib.sha256(self.installer.read_bytes()).hexdigest())
        self.assertEqual(len(receipt["sha256"]), 4)

    def test_candidate_is_manual_and_only_uploads_short_lived_qa_files(self):
        root = Path(__file__).resolve().parents[1] / "workflows"
        path = root / "desktop_windows_stable_candidate.yml"
        candidate = path.read_text(encoding="utf-8")
        workflow = yaml.load(candidate, Loader=yaml.BaseLoader)
        self.assertEqual(list(workflow["on"]), ["workflow_dispatch"])
        self.assertEqual(workflow["permissions"], {"contents": "read"})
        self.assertNotIn("secrets.", candidate)
        self.assertNotIn("gh release", candidate)
        self.assertIn("--publish never", candidate)
        self.assertNotIn(".env.beta", candidate)
        build = workflow["jobs"]["build"]
        self.assertRegex(build["env"]["CANDIDATE_SHA"], r"^[a-f0-9]{40}$")
        steps = build["steps"]
        self.assertEqual(steps[0]["with"]["ref"], "${{ env.CANDIDATE_SHA }}")
        self.assertTrue(all(step.get("with", {}).get("persist-credentials") == "false" for step in steps[:2]))
        self.assertEqual(steps[-1]["uses"].split("@")[0], "actions/upload-artifact")
        self.assertEqual(steps[-1]["with"]["retention-days"], "1")
        for other in root.glob("*.y*ml"):
            text = other.read_text(encoding="utf-8")
            if "workflow_run:" in text:
                triggers = yaml.load(text, Loader=yaml.BaseLoader)["on"]
                if "workflow_run" in triggers:
                    filters = triggers["workflow_run"].get("workflows", [])
                    self.assertTrue(filters)
                    self.assertNotIn(workflow["name"], filters)

    def test_candidate_launches_installed_app_before_upload(self):
        root = Path(__file__).resolve().parents[2]
        workflow = root / ".github/workflows/desktop_windows_stable_candidate.yml"
        build = yaml.load(workflow.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)["jobs"]["build"]
        self.assertEqual(build["runs-on"], "windows-latest")
        check = build["steps"][-2]
        self.assertEqual(check["env"]["OMI_RUNNER_ENVIRONMENT"], "${{ runner.environment }}")
        self.assertEqual(check["run"], "../../validation/desktop/windows/scripts/check-packaged-login.ps1 -StableCandidate")
        self.assertNotIn("continue-on-error", check)
        self.assertNotIn("if", check)
        script = (root / "desktop/windows/scripts/check-packaged-login.ps1").read_text(encoding="utf-8")
        self.assertIn("'/S /currentuser'", script)
        install = script.index("Install-Omi $setup $target")
        probe = script.index("verifyPackagedMainRuntime", install)
        self.assertLess(script.index("github-hosted"), install)
        self.assertLess(script.index("$appDir = $target", install), probe)
        self.assertLess(probe, script.index("Assert-Login $appDir", probe))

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
