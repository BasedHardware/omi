#!/usr/bin/env python3
"""Tests for the re-signed Codemagic bundle: no network, throwaway keys, real Java tools."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import resign_codemagic_bundle as resign  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/android_resign_upload.yml"
CLI = ROOT / ".github/scripts/codemagic_cli_requirements.txt"
BUILD_ID = "6b2e5467c3cf29a88302e2ce"
UUIDS = "10cb709c-d9ff-4c7d-9b25-78c5933fcb57/954c69d2-1f55-443c-ba42-7bcacc4cd53c"
JAVA = all(
    shutil.which(tool) and subprocess.run([tool, "-help"], capture_output=True).returncode == 0
    for tool in ("keytool", "jarsigner")
)


def build(**changes):
    artifact = {
        "name": "app-prod-release.aab",
        "url": f"https://api.codemagic.io/artifacts/{UUIDS}/app-prod-release.aab",
        "versionName": "1.0.622",
        "versionCode": "1957",
    }
    record = {
        "_id": BUILD_ID, "appId": resign.CODEMAGIC_APP_ID, "fileWorkflowId": "android-internal-auto",
        "branch": "main", "tag": None, "status": "finished",
        "artefacts": [{"name": "app-prod-release.apk"}, artifact],
    }
    return {"build": {**record, **changes}}


class DownloadTests(unittest.TestCase):
    bundle = b"the bundle"

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.target = Path(directory.name) / "bundle/app.aab"

    def download(self, payload=None, build_id=BUILD_ID, sha256=None, token="token-value"):
        self.requests = []

        def urlopen(request, timeout):
            self.requests.append(request)
            if "/builds/" in request.full_url:
                return io.BytesIO(json.dumps(payload or build()).encode())
            return io.BytesIO(self.bundle)

        with patch.object(resign.urllib.request, "urlopen", urlopen):
            return resign.download(
                build_id, sha256 or hashlib.sha256(self.bundle).hexdigest(), self.target, token
            )

    def test_downloads_the_named_build_and_reports_its_version(self):
        self.assertEqual(self.download(), f"version=1.0.622 build_number=1957 bytes={len(self.bundle)}")
        self.assertEqual(self.target.read_bytes(), self.bundle)
        self.assertEqual(self.requests[0].full_url, f"https://api.codemagic.io/builds/{BUILD_ID}")

    def test_the_token_does_not_follow_a_redirect(self):
        self.download()
        for request in self.requests:
            self.assertEqual(request.headers, {})
            self.assertEqual(request.unredirected_hdrs, {"X-auth-token": "token-value"})

    def test_another_sha256_stops_and_leaves_no_bundle(self):
        with self.assertRaisesRegex(resign.ResignError, "expected " + "0" * 64):
            self.download(sha256="0" * 64)
        self.assertFalse(self.target.exists())

    def test_malformed_input_never_reaches_codemagic(self):
        for bad in (
            {"build_id": "../builds"}, {"build_id": BUILD_ID + "\n"}, {"build_id": BUILD_ID.upper()},
            {"sha256": "47709f5b"}, {"sha256": "A" * 64}, {"token": ""},
        ):
            with self.subTest(bad), self.assertRaises(resign.ResignError):
                self.download(**bad)
            self.assertEqual(self.requests, [])

    def test_only_a_finished_internal_build_of_main_is_accepted(self):
        for change in (
            {"_id": "0" * 24}, {"appId": "0" * 24}, {"fileWorkflowId": "android-prod"}, {"branch": "feature"},
            {"tag": "v1.0.0"}, {"status": "failed"}, {"status": "building"}, {"artefacts": []}, {"artefacts": None},
            {"artefacts": build()["build"]["artefacts"][1:] * 2},
        ):
            with self.subTest(change), self.assertRaises(resign.ResignError):
                self.download(build(**change))
            self.assertEqual(len(self.requests), 1)

    def test_the_bundle_address_must_be_a_codemagic_artifact(self):
        for url in (
            None, f"http://api.codemagic.io/artifacts/{UUIDS}/app.aab", f"https://evil.example/artifacts/{UUIDS}/app.aab",
            f"https://api.codemagic.io/artifacts/{UUIDS}/../app.aab", f"https://api.codemagic.io/artifacts/{UUIDS}/app.aab?x=1",
        ):
            with self.subTest(url), self.assertRaisesRegex(resign.ResignError, "address"):
                self.download(build(artefacts=[{"name": "app.aab", "url": url}]))


# CI must run these. A Mac without Java skips them.
@unittest.skipUnless(JAVA or os.environ.get("CI"), "needs keytool and jarsigner")
class SignTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.keys = Path(directory.name)
        cls.old = cls.make_key("old")
        cls.new = cls.make_key("new")
        cls.unsigned = cls.keys / "unsigned.aab"
        with zipfile.ZipFile(cls.unsigned, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("BundleConfig.pb", b"config")
            archive.writestr("base/lib/arm64-v8a/libapp.so", os.urandom(200_000), zipfile.ZIP_STORED)
            archive.writestr("base/root/META-INF/services/example", b"a service")
            archive.writestr("base/root/META-INF/LIBRARY.SF", b"not a signature of the bundle")
        cls.codemagic = cls.keys / "codemagic.aab"
        shutil.copy(cls.unsigned, cls.codemagic)
        cls.sign_with("old", cls.codemagic)

    @classmethod
    def make_key(cls, name):
        """Return the release settings and the fingerprint of a new throwaway key."""
        store = cls.keys / f"{name}.jks"
        base = ["keytool", "-keystore", str(store), "-storepass", f"{name}-password", "-alias", f"{name}-alias"]
        subprocess.run([*base, "-genkeypair", "-keyalg", "RSA", "-dname", f"CN={name}"], check=True, capture_output=True)
        certificate = subprocess.run([*base, "-exportcert"], check=True, capture_output=True).stdout
        settings = {
            "PATH": os.environ["PATH"],
            "ANDROID_UPLOAD_KEYSTORE_BASE64": base64.b64encode(store.read_bytes()).decode(),
            "CM_KEYSTORE_PASSWORD": f"{name}-password", "CM_KEY_PASSWORD": f"{name}-password",
            "CM_KEY_ALIAS": f"{name}-alias",
        }
        return settings, hashlib.sha1(certificate).digest().hex(":").upper()

    @classmethod
    def sign_with(cls, name, bundle):
        subprocess.run(
            ["jarsigner", "-keystore", str(cls.keys / f"{name}.jks"), "-storepass", f"{name}-password",
             "-sigfile", "UPLOAD", str(bundle), f"{name}-alias"], check=True, capture_output=True,
        )

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.runner_temp = Path(directory.name)
        self.bundle = self.runner_temp / "app.aab"
        shutil.copy(self.codemagic, self.bundle)
        self.settings = {**self.new[0], "RUNNER_TEMP": directory.name}

    def tearDown(self):
        self.assertEqual(list(self.runner_temp.glob("upload-key*")), [], "the key file must never stay behind")

    def test_replaces_the_signature_and_nothing_else(self):
        report = resign.sign(self.bundle, self.new[1], self.settings)
        self.assertIn(f"previous_sha1={self.old[1]} sha1={self.new[1]} ", report)
        self.assertIn(f"signed_sha256={hashlib.sha256(self.bundle.read_bytes()).hexdigest()}", report)
        contents, signature = resign.read_bundle(self.bundle)
        self.assertEqual(contents, resign.read_bundle(self.unsigned)[0])
        self.assertEqual(len(contents), 4)
        self.assertEqual(signature, resign.NEW_SIGNATURE)
        verified = subprocess.run(["jarsigner", "-verify", str(self.bundle)], capture_output=True, text=True)
        self.assertIn("jar verified", verified.stdout)

    def test_an_unsigned_bundle_can_be_signed(self):
        shutil.copy(self.unsigned, self.bundle)
        self.assertIn("previous_sha1=none ", resign.sign(self.bundle, self.new[1], self.settings))

    def test_a_key_that_is_not_the_play_key_stops(self):
        with self.assertRaisesRegex(resign.ResignError, f"sha1={self.old[1]} expected_sha1={self.new[1]}"):
            resign.sign(self.bundle, self.new[1], {**self.old[0], "RUNNER_TEMP": str(self.runner_temp)})

    def test_the_whole_fingerprint_is_compared(self):
        middle = "00" if self.new[1][30:32] != "00" else "11"
        almost = self.new[1][:30] + middle + self.new[1][32:]
        with self.assertRaisesRegex(resign.ResignError, "not from the Play upload key"):
            resign.sign(self.bundle, almost, self.settings)

    def test_a_shortened_fingerprint_is_refused(self):
        for short in ("", self.new[1][:8], self.new[1].lower(), f"{self.new[1]} {self.new[1]}"):
            with self.subTest(short), self.assertRaisesRegex(resign.ResignError, "full SHA1"):
                resign.sign(self.bundle, short, self.settings)

    def test_a_changed_added_or_lost_file_stops(self):
        run = resign._run

        def tampering(edit):
            def wrapped(command, env):
                output = run(command, env)
                if command[0] == "jarsigner":
                    edit()
                return output
            return wrapped

        def add():
            with zipfile.ZipFile(self.bundle, "a") as archive:
                archive.writestr("base/dex/extra.dex", b"extra")

        def lose():
            subprocess.run(["zip", "-q", "-d", str(self.bundle), "BundleConfig.pb"], check=True)

        def change():
            lose()
            with zipfile.ZipFile(self.bundle, "a") as archive:
                archive.writestr("BundleConfig.pb", b"confog")

        for edit in (add, lose, change):
            shutil.copy(self.codemagic, self.bundle)
            with self.subTest(edit.__name__), patch.object(resign, "_run", tampering(edit)):
                with self.assertRaisesRegex(resign.ResignError, "signing changed 1 files"):
                    resign.sign(self.bundle, self.new[1], self.settings)

    def test_a_second_signature_left_behind_stops(self):
        run = resign._run
        with patch.object(resign, "_run", lambda command, env: "" if command[0] == "zip" else run(command, env)):
            with self.assertRaisesRegex(resign.ResignError, "unexpected signature files"):
                resign.sign(self.bundle, self.new[1], self.settings)

    def test_a_file_listed_twice_stops(self):
        with self.assertWarns(UserWarning), zipfile.ZipFile(self.bundle, "a") as archive:
            archive.writestr("BundleConfig.pb", b"other")
        with self.assertRaisesRegex(resign.ResignError, "twice"):
            resign.sign(self.bundle, self.new[1], self.settings)

    def test_errors_never_print_the_key_settings(self):
        for wrong in ("CM_KEYSTORE_PASSWORD", "CM_KEY_ALIAS", "ANDROID_UPLOAD_KEYSTORE_BASE64"):
            shutil.copy(self.codemagic, self.bundle)
            settings = {**self.settings, wrong: "bm90LWEta2V5"}
            output = io.StringIO()
            argv = ["sign", "--expected-sha1", self.new[1], "--bundle", str(self.bundle)]
            with self.subTest(wrong), patch.dict(os.environ, settings):
                with redirect_stdout(output), redirect_stderr(output):
                    self.assertEqual(resign.main(argv), 1)
                self.assertIn("jarsigner failed", output.getvalue())
                for name in resign.KEY_SETTINGS:
                    self.assertNotIn(settings[name], output.getvalue())

    def test_a_missing_or_broken_secret_stops_before_the_bundle_changes(self):
        for name in resign.KEY_SETTINGS:
            with self.subTest(name), self.assertRaisesRegex(resign.ResignError, f"missing release secrets: {name}"):
                resign.sign(self.bundle, self.new[1], {**self.settings, name: ""})
        with self.assertRaisesRegex(resign.ResignError, "not base64"):
            resign.sign(self.bundle, self.new[1], {**self.settings, "ANDROID_UPLOAD_KEYSTORE_BASE64": "abc"})
        self.assertEqual(self.bundle.read_bytes(), self.codemagic.read_bytes())

    def test_the_success_line_goes_to_the_log_and_the_run_summary(self):
        summary = self.runner_temp / "summary"
        output = io.StringIO()
        with patch.dict(os.environ, {**self.settings, "GITHUB_STEP_SUMMARY": str(summary)}), redirect_stdout(output):
            argv = ["sign", "--expected-sha1", self.new[1], "--bundle", str(self.bundle)]
            self.assertEqual(resign.main(argv), 0)
        self.assertRegex(output.getvalue(), rf"^android_bundle_sign .* sha1={self.new[1]} ")
        self.assertEqual(summary.read_text().strip(), output.getvalue().strip())


class WorkflowTests(unittest.TestCase):
    text = WORKFLOW.read_text(encoding="utf-8")
    workflow = yaml.safe_load(text)
    job = workflow["jobs"]["resign"]
    steps = {step.get("name", step.get("uses")): step for step in job["steps"]}

    def test_only_a_person_can_start_it_and_only_from_main(self):
        self.assertEqual(list(self.workflow[True]), ["workflow_dispatch"])
        self.assertEqual(
            self.job["if"], "github.repository == 'BasedHardware/omi' && github.ref == 'refs/heads/main'"
        )
        self.assertEqual(self.job["environment"], "release")
        self.assertEqual(self.workflow["permissions"], {"contents": "read"})
        self.assertEqual(list(self.workflow["jobs"]), ["approve", "resign"])

    def test_every_run_waits_for_a_production_reviewer_first(self):
        approve = self.workflow["jobs"]["approve"]
        self.assertEqual((approve["environment"], approve["if"]), ("prod", self.job["if"]))
        self.assertNotIn("secrets.", str(approve))
        self.assertEqual(self.job["needs"], "approve")

    def test_foreign_code_is_pinned(self):
        for line in re.findall(r"uses: (.+)", self.text):
            self.assertRegex(line, r"^actions/[a-z-]+@[0-9a-f]{40} # v\d+\.\d+\.\d+$")
        install = self.steps["Publish to Google Play internal"]["run"]
        self.assertEqual(install.count("/pip"), 1)
        for option in ("--require-hashes", "--only-binary=:all:", "--no-deps", f"-r {CLI.relative_to(ROOT)}"):
            self.assertIn(option, install)
        packages = re.split(r"\n(?=\S)", re.sub(r"(?m)^#.*\n", "", CLI.read_text(encoding="utf-8")).strip())
        self.assertIn("codemagic-cli-tools==0.57.0", [package.split()[0] for package in packages])
        for package in packages:
            self.assertRegex(package, r"^[a-z0-9-]+==\S+(?: \\\n    --hash=sha256:[0-9a-f]{64})+$")

    def test_upload_is_off_by_default_and_obeys_the_pause(self):
        upload = self.workflow[True]["workflow_dispatch"]["inputs"]["upload"]
        self.assertEqual((upload["type"], upload["default"]), ("boolean", False))
        first = self.job["steps"][0]
        self.assertEqual(first["if"], "${{ inputs.upload && vars.ANDROID_INTERNAL_BUILD_PAUSED == 'true' }}")
        self.assertIn("exit 1", first["run"])
        publish = self.steps["Publish to Google Play internal"]
        self.assertEqual(publish["if"], "${{ inputs.upload }}")
        self.assertIs(publish, self.job["steps"][-1])
        self.assertIn("app/scripts/play_internal_publish.py", publish["run"])
        self.assertEqual(self.text.count("GCLOUD_SERVICE_ACCOUNT_CREDENTIALS }}"), 1)

    def test_the_bundle_is_never_kept_and_the_key_is_always_erased(self):
        self.assertNotRegex(self.text, r"upload-artifact|actions/cache|set -x")
        erase = self.steps["Erase the key file"]
        self.assertEqual(erase["if"], "always()")
        self.assertIn('rm -rf "$RUNNER_TEMP"/upload-key.*', erase["run"])

    def test_probe_is_pinned_and_only_measures_a_copy_after_key_cleanup(self):
        probe = self.steps["Measure ARM64 compatibility on a copy"]
        self.assertEqual(probe["if"], "${{ success() && !inputs.upload }}")
        self.assertIs(probe["continue-on-error"], True)
        self.assertNotIn("env", probe)
        steps = self.job["steps"]
        self.assertLess(steps.index(self.steps["Erase the key file"]), steps.index(probe))
        run = probe["run"]
        self.assertRegex(run, r"(?m)^pin=[0-9a-f]{40}$")
        self.assertEqual(len(re.findall(r"[0-9a-f]{64}  \$work/", run)), 2)
        self.assertLess(run.rindex("sha256sum -c"), run.index("python3 -I"))
        self.assertIn('cp "$bundle" "$work/copy.aab"', run)
        self.assertIn('python3 -I "$work/check_arm64_bundle.py" "$work/copy.aab"', run)

    def test_probe_fetch_failure_warns_and_reports_unchanged_hash(self):
        probe = self.steps["Measure ARM64 compatibility on a copy"]
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp) / "bundle/app-prod-release.aab"
            bundle.parent.mkdir()
            bundle.write_bytes(b"original signed file")
            digest = hashlib.sha256(bundle.read_bytes()).hexdigest()
            summary = Path(tmp) / "summary"
            env = dict(os.environ, RUNNER_TEMP=tmp, GITHUB_STEP_SUMMARY=str(summary), TMPDIR=tmp)
            script = "curl() { return 22; }\n" + probe["run"]
            result = subprocess.run(["bash", "-c", script], env=env, text=True, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("::warning::ARM64 probe inconclusive", result.stdout)
            self.assertIn(f"before={digest} after={digest}", summary.read_text())
            self.assertEqual(bundle.read_bytes(), b"original signed file")
            self.assertEqual(set(Path(tmp).iterdir()), {bundle.parent, summary})

    def test_inputs_reach_the_shell_only_as_variables(self):
        for step in self.job["steps"]:
            self.assertNotIn("${{", step.get("run", ""))

    def test_key_settings_exist_in_the_signing_step_only(self):
        for name, step in self.steps.items():
            found = set(step.get("env", {})) & set(resign.KEY_SETTINGS)
            expected = set(resign.KEY_SETTINGS) if name == "Replace the signature and verify the bundle" else set()
            self.assertEqual(found, expected, name)

    def test_the_expected_certificate_is_a_full_fingerprint(self):
        pin = self.steps["Replace the signature and verify the bundle"]["env"]["PLAY_UPLOAD_CERT_SHA1"]
        self.assertTrue(re.fullmatch(r"(?:[0-9A-F]{2}:){19}[0-9A-F]{2}", pin))


if __name__ == "__main__":
    unittest.main()
