#!/usr/bin/env python3
"""Tests for the prod Android Play-floor build-number validation."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("mobile_play_build_number.py")
SPEC = importlib.util.spec_from_file_location("mobile_play_build_number", SCRIPT)
assert SPEC and SPEC.loader
floor_mod = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = floor_mod
SPEC.loader.exec_module(floor_mod)

CLI = [sys.executable, str(SCRIPT)]
validate = floor_mod.validate_build_number
Spent = floor_mod.SpentBuildNumberError


class MobilePlayBuildNumberTests(unittest.TestCase):
    def test_tag_number_above_floor_is_kept(self) -> None:
        self.assertEqual(validate(1242, "1241\n"), 1242)
        self.assertEqual(validate(1242, "1241\n", '[{"versionCode": 1240}]'), 1242)

    def test_spent_tag_fails_closed_naming_the_next_build(self) -> None:
        with self.assertRaisesRegex(Spent, r"already used build 1238.*\+1239-android-cm"):
            validate(1238, "1238\n")
        with self.assertRaisesRegex(Spent, r"\+1242-android-cm"):
            validate(1238, "1241\n")

    def test_orphaned_play_bundles_raise_the_floor(self) -> None:
        bundles = json.dumps([{"versionCode": 1250, "sha1": "a"}, {"versionCode": 1200}])
        with self.assertRaisesRegex(Spent, r"already used build 1250.*\+1251-android-cm"):
            validate(1245, "1241\n", bundles)
        self.assertEqual(validate(1251, "1241\n", bundles), 1251)
        self.assertEqual(validate(9, "\n", "[]"), 9)

    def test_empty_play_history_keeps_tag_number(self) -> None:
        self.assertEqual(validate(7, "\n"), 7)

    def test_malformed_play_output_fails_closed(self) -> None:
        for raw in ("abc", "-1", "0", "12.5", "9" * 100):
            with self.subTest(raw=raw), self.assertRaises(floor_mod.StoreLookupError):
                validate(10, raw)
        for bundles in ("", "null", "{}", '[{"sha1": "a"}]', '[{"versionCode": 0}]'):
            with self.subTest(bundles=bundles), self.assertRaises(floor_mod.StoreLookupError):
                validate(10, "5\n", bundles)

    def test_exhausted_floor_space_fails_closed(self) -> None:
        with self.assertRaisesRegex(floor_mod.StoreLookupError, "no allocatable"):
            validate(10, str(floor_mod.MAX_BUILD_NUMBER))

    def test_shorebird_android_codes_must_be_odd(self) -> None:
        self.assertEqual(validate(1243, "1241\n", shorebird=True), 1243)
        with self.assertRaisesRegex(Spent, r"odd build number.*\+1243-android-cm"):
            validate(1242, "1241\n", shorebird=True)
        with self.assertRaisesRegex(Spent, r"\+9-android-cm"):
            validate(8, "\n", shorebird=True)
        # floor + 1 is even: the next valid code is the next odd one above the floor.
        with self.assertRaisesRegex(Spent, r"already used build 1241.*\+1243-android-cm"):
            validate(1239, "1241\n", shorebird=True)
        with self.assertRaisesRegex(Spent, r"\+1243-android-cm"):
            validate(1239, "1242\n", shorebird=True)
        # Non-Shorebird builds accept either parity.
        self.assertEqual(validate(1242, "1241\n"), 1242)

    def test_shorebird_parity_cannot_overflow(self) -> None:
        maximum = floor_mod.MAX_BUILD_NUMBER
        self.assertEqual(maximum % 2, 0)
        with self.assertRaisesRegex(floor_mod.StoreLookupError, "no allocatable"):
            validate(maximum, "\n", shorebird=True)
        with self.assertRaisesRegex(floor_mod.StoreLookupError, "no allocatable"):
            validate(10, str(maximum - 1), shorebird=True)

    def test_invalid_tag_numbers_are_rejected(self) -> None:
        for raw in ("", "0", "-3", "12x", str(floor_mod.MAX_BUILD_NUMBER + 1)):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                floor_mod._require_tag_number(raw)

    def run_cli(self, tag: str, play: str, bundles: str | None = None, shorebird: str = "false"):
        with tempfile.TemporaryDirectory() as tmp:
            args = ["--tag-number", tag, "--play-output", str(Path(tmp) / "play.txt")]
            (Path(tmp) / "play.txt").write_text(play, encoding="utf-8")
            if bundles is not None:
                (Path(tmp) / "bundles.json").write_text(bundles, encoding="utf-8")
                args += ["--play-bundles-output", str(Path(tmp) / "bundles.json")]
            return subprocess.run(
                CLI + args,
                capture_output=True,
                text=True,
                env={**os.environ, "OMI_SHOREBIRD_ANDROID": shorebird},
            )

    def test_cli_keeps_valid_tags_and_refuses_spent_ones(self) -> None:
        kept = self.run_cli("1242", "1241\n", "[]")
        self.assertEqual(kept.returncode, 0, kept.stderr)
        self.assertEqual(json.loads(kept.stdout), {"build_number": 1242, "source": "tag"})
        spent = self.run_cli("1238", "1241\n", '[{"versionCode": 1244}]')
        self.assertNotEqual(spent.returncode, 0)
        self.assertEqual(spent.stdout, "")
        self.assertIn("+1245-android-cm", spent.stderr)

    def test_cli_reads_the_shorebird_android_switch(self) -> None:
        self.assertEqual(self.run_cli("1242", "1241\n", shorebird="false").returncode, 0)
        refused = self.run_cli("1242", "1241\n", shorebird="true")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("+1243-android-cm", refused.stderr)

    def test_cli_fails_closed_on_malformed_play_output(self) -> None:
        result = self.run_cli("1242", "not-a-number\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("play", result.stderr.lower())


if __name__ == "__main__":
    unittest.main()
