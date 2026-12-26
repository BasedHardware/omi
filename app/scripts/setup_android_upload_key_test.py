#!/usr/bin/env python3
"""Tests for the Play upload key step: throwaway keys and the real Java tools."""

from __future__ import annotations

import base64
import os
import re
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

SCRIPT = Path(__file__).resolve().with_name("setup_android_upload_key.sh")
CODEMAGIC = Path(__file__).resolve().parents[2] / "codemagic.yaml"
STEP = "bash scripts/setup_android_upload_key.sh"
STORE_LANES = ("android-internal-auto", "android-prod-internal")
KEY_SETTINGS = ("ANDROID_UPLOAD_KEYSTORE_BASE64", "CM_KEYSTORE_PASSWORD", "CM_KEY_ALIAS", "CM_KEY_PASSWORD")
JAVA = all(
    shutil.which(tool) and subprocess.run([tool, "-help"], capture_output=True).returncode == 0
    for tool in ("keytool", "jarsigner")
)


@unittest.skipUnless(JAVA, "needs keytool and jarsigner")
class ScriptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.root = Path(directory.name)
        cls.play, cls.play_sha1 = cls.make_key("play")
        cls.other, _ = cls.make_key("other")
        source = SCRIPT.read_text(encoding="utf-8")
        cls.pin = re.search(r"^play_upload_cert_sha1='(.*)'$", source, re.MULTILINE).group(1)
        cls.script = cls.root / "setup.sh"
        cls.script.write_text(source.replace(cls.pin, cls.play_sha1), encoding="utf-8")

    @classmethod
    def make_key(cls, name):
        keystore = cls.root / f"{name}.keystore"
        settings = {
            "CM_KEYSTORE_PASSWORD": f"{name} pass$word", "CM_KEY_PASSWORD": f"{name} pass$word",
            "CM_KEY_ALIAS": f"{name}-throwaway-alias",
        }
        env = {**os.environ, **settings, "LC_ALL": "C"}
        store = ["-keystore", str(keystore), "-storepass:env", "CM_KEYSTORE_PASSWORD"]
        subprocess.run(
            ["keytool", "-genkeypair", *store, "-keypass:env", "CM_KEY_PASSWORD", "-alias", settings["CM_KEY_ALIAS"],
             "-dname", "CN=Test", "-keyalg", "RSA", "-validity", "30"],
            env=env, check=True, capture_output=True,
        )
        listing = subprocess.run(["keytool", "-list", "-v", *store], env=env, check=True, capture_output=True, text=True)
        settings["ANDROID_UPLOAD_KEYSTORE_BASE64"] = base64.b64encode(keystore.read_bytes()).decode()
        return settings, re.search(r"SHA1: (\S+)", listing.stdout).group(1)

    def run_script(self, settings):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.tmp = Path(directory.name)
        self.cm_env = self.root / "cm_env"
        self.cm_env.write_text("")
        env = {key: value for key, value in os.environ.items() if key not in KEY_SETTINGS}
        result = subprocess.run(
            ["bash", str(self.script)], capture_output=True, text=True,
            env={**env, "TMPDIR": str(self.tmp), "CM_ENV": str(self.cm_env), **settings},
        )
        for name in KEY_SETTINGS:
            if settings.get(name):
                self.assertNotIn(settings[name], result.stdout + result.stderr, name)
        return result

    def test_the_play_key_reaches_gradle(self):
        result = self.run_script(self.play)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, f"android_upload_key sha1={self.play_sha1}\n")
        name, _, path = self.cm_env.read_text().strip().partition("=")
        self.assertEqual(name, "CM_KEYSTORE_PATH")
        keystore = Path(path)
        self.assertEqual(keystore.read_bytes(), base64.b64decode(self.play["ANDROID_UPLOAD_KEYSTORE_BASE64"]))
        self.assertEqual(stat.S_IMODE(keystore.stat().st_mode), 0o600)
        self.assertEqual([item.name for item in keystore.parent.iterdir()], ["keystore"])

    def test_anything_else_stops_the_build_and_leaves_no_key(self):
        for reason, settings in (
            (f"Google Play expects {self.play_sha1}", self.other),
            ("do not fit together", {**self.play, "CM_KEYSTORE_PASSWORD": "wrong-password"}),
            ("do not fit together", {**self.play, "CM_KEY_ALIAS": "wrong-alias"}),
            ("do not fit together", {**self.play, "ANDROID_UPLOAD_KEYSTORE_BASE64": "bm90LWEta2V5"}),
            *((f"{name} is missing", {**self.play, name: ""}) for name in KEY_SETTINGS),
        ):
            with self.subTest(reason):
                result = self.run_script(settings)
                self.assertEqual(result.returncode, 1)
                self.assertRegex(result.stderr, f"^Android upload key: .*{reason}.* Refusing to build[.]\n$")
                self.assertEqual(self.cm_env.read_text(), "")
                self.assertEqual(list(self.tmp.iterdir()), [])


class CodemagicTests(unittest.TestCase):
    workflows = yaml.safe_load(CODEMAGIC.read_text(encoding="utf-8"))["workflows"]

    def test_store_builds_prove_the_play_key_before_they_build(self):
        for lane in STORE_LANES:
            with self.subTest(lane):
                environment = self.workflows[lane]["environment"]
                self.assertIn("android_upload_key", environment["groups"])
                # Its keystore would set the same variables to another key.
                self.assertNotIn("android_signing", environment)
                scripts = [step["script"].strip() for step in self.workflows[lane]["scripts"]]
                self.assertEqual(scripts.count(STEP), 1)
                build = next(index for index, script in enumerate(scripts) if "shorebird_release.sh" in script)
                self.assertLess(scripts.index(STEP), build)

    def test_no_other_workflow_reads_the_key(self):
        readers = {
            name for name, workflow in self.workflows.items()
            if "android_upload_key" in workflow["environment"].get("groups", []) or STEP in str(workflow)
        }
        self.assertEqual(readers, set(STORE_LANES))

    def test_patches_keep_their_own_keystore(self):
        environment = self.workflows["android-prod-patch"]["environment"]
        self.assertEqual(environment["android_signing"], ["prod_android_upload_keystore"])

    def test_the_expected_certificate_is_a_full_fingerprint(self):
        pins = re.findall(r"^play_upload_cert_sha1='((?:[0-9A-F]{2}:){19}[0-9A-F]{2})'$", SCRIPT.read_text(), re.MULTILINE)
        self.assertEqual(len(pins), 1)


if __name__ == "__main__":
    unittest.main()
