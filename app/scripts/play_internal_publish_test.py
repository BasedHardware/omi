#!/usr/bin/env python3
"""Tests for the self-healing Play internal publish (no network)."""

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import play_internal_publish as pub  # noqa: E402

HELD_ERROR = (
    "Setting release for Google Play track internal failed.\n"
    "Changes cannot be sent for review automatically. Please set the query parameter "
    "changesNotSentForReview to true. Once committed, the changes in this edit can be sent "
    "for review from the Google Play Console UI.\n"
)
AUTO_ERROR = (
    "Setting release for Google Play track internal failed. Changes are sent for review "
    "automatically. The query parameter changesNotSentForReview must not be set.\n"
)
PENDING = (
    "Setting release for Google Play track internal failed.\n"
    "Some of the Android App Bundle uploads are not completed yet.\n"
)
MASKED_PENDING = PENDING.replace("uploads", "***s")


class FakeRunner:
    def __init__(self, *results):
        self.results = list(results)
        self.calls = []

    def __call__(self, cmd):
        self.calls.append(list(cmd))
        return self.results.pop(0)


class PublishTests(unittest.TestCase):
    command = pub.publish_command(Path("app.aab"), "internal")

    def test_command_matches_the_built_in_block(self):
        self.assertEqual(
            self.command,
            [
                "google-play", "bundles", "publish",
                "--credentials", "@env:GCLOUD_SERVICE_ACCOUNT_CREDENTIALS",
                "--bundle", "app.aab", "--track", "internal",
            ],
        )

    def test_normal_mode_publishes_once_without_the_flag(self):
        runner = FakeRunner((0, "ok"))
        self.assertEqual(pub.publish(self.command, runner), "normal")
        self.assertEqual(runner.calls, [self.command])

    def test_held_instruction_retries_once_with_the_flag(self):
        runner = FakeRunner((1, HELD_ERROR), (0, "ok"))
        with redirect_stdout(io.StringIO()):
            self.assertEqual(pub.publish(self.command, runner), "held")
        self.assertEqual(runner.calls, [self.command, [*self.command, "--changes-not-sent-for-review"]])

    def test_other_failures_do_not_retry(self):
        for output in (AUTO_ERROR, "Version code 1608 has already been used.", ""):
            with self.subTest(output=output):
                runner = FakeRunner((1, output))
                with self.assertRaises(pub.PublishError):
                    pub.publish(self.command, runner)
                self.assertEqual(len(runner.calls), 1)

    def test_failed_held_retry_fails(self):
        runner = FakeRunner((1, HELD_ERROR), (1, "boom"))
        with redirect_stdout(io.StringIO()), self.assertRaises(pub.PublishError):
            pub.publish(self.command, runner)


class MainTests(unittest.TestCase):
    def run_main(self, runner, bundles=("app-prod-release.aab",)):
        with tempfile.TemporaryDirectory() as tmp:
            bundle_dir = Path(tmp, "bundle")
            bundle_dir.mkdir()
            for name in bundles:
                (bundle_dir / name).write_bytes(b"aab")
            out_dir = Path(tmp, "out")
            stdout = io.StringIO()
            self.waits = []
            self.stderr = io.StringIO()
            with redirect_stdout(stdout), redirect_stderr(self.stderr), patch("time.sleep", self.waits.append):
                rc = pub.main(["--bundle-dir", str(bundle_dir), "--out-dir", str(out_dir)], runner)
            files = {p.name: json.loads(p.read_text()) for p in out_dir.glob("*.json")}
            names = sorted(p.name for p in out_dir.glob("*.json"))
            return rc, stdout.getvalue(), files, names

    def test_pending_bundle_repeats_the_same_command_until_ready(self):
        for attempts, message in ((2, PENDING), (4, MASKED_PENDING)):
            with self.subTest(attempts=attempts):
                runner = FakeRunner(*([(1, message)] * (attempts - 1)), (0, "ok"))
                rc, _, _, names = self.run_main(runner)
                self.assertEqual((rc, names), (0, ["play-internal-publish-normal.json"]))
                self.assertEqual(runner.calls, [runner.calls[0]] * attempts)
                self.assertEqual(self.waits, [60] * (attempts - 1))

    def test_pending_and_held_in_either_order_keep_the_selected_mode(self):
        for errors, flags in (((HELD_ERROR, PENDING), [False, True, True]),
                              ((PENDING, HELD_ERROR), [False, False, True])):
            with self.subTest(flags=flags):
                runner = FakeRunner((1, errors[0]), (1, errors[1]), (0, "ok"))
                rc, _, _, names = self.run_main(runner)
                self.assertEqual((rc, names), (0, ["play-internal-publish-held.json"]))
                held = [*runner.calls[0], "--changes-not-sent-for-review"]
                self.assertEqual(runner.calls, [held if flag else runner.calls[0] for flag in flags])
                self.assertEqual(self.waits, [60])

    def test_rejected_or_uncertain_publish_stops_without_a_receipt(self):
        for errors, waits in (
            ([PENDING] * 4, 3),
            ([PENDING, HELD_ERROR, PENDING, PENDING], 2),
            ([PENDING, "Version code 2013 has already been used."], 1),
            ([PENDING, "Timed out"], 1),
            ([PENDING, ""], 1),
            ([PENDING + "Connection lost"], 0),
            (["Some of the Android App Bundle checks are not completed yet."], 0),
            (["Permission denied"], 0),
        ):
            with self.subTest(errors=errors):
                runner = FakeRunner(*[(1, error) for error in errors])
                rc, out, _, names = self.run_main(runner)
                self.assertEqual((rc, names), (1, []))
                self.assertNotIn("PLAY_INTERNAL_PUBLISH_MODE=", out)
                self.assertEqual(len(runner.calls), len(errors))
                self.assertEqual(self.waits, [60] * waits)
                self.assertIn(f"attempt {len(errors)}", self.stderr.getvalue())

    def test_build_only_requires_bundle_and_never_publishes_or_records_delivery(self):
        runner = FakeRunner()
        with patch.dict(pub.os.environ, OMI_ANDROID_BUILD_ONLY="true"):
            rc, out, _, names = self.run_main(runner)
            self.assertEqual((rc, names), (0, []))
            self.assertNotIn("PLAY_INTERNAL_PUBLISH_MODE=", out)
            self.assertEqual(self.run_main(runner, bundles=())[0], 1)
        self.assertEqual(runner.calls, [])

    def test_held_publish_writes_only_held_evidence(self):
        rc, out, files, names = self.run_main(FakeRunner((1, HELD_ERROR), (0, "ok")))
        self.assertEqual(rc, 0)
        self.assertEqual(names, ["play-internal-publish-held.json"])
        self.assertEqual(files["play-internal-publish-held.json"]["mode"], "held")
        self.assertIn("PLAY_INTERNAL_PUBLISH_MODE=held", out)
        self.assertIn("Send changes for review", out)

    def test_normal_publish_writes_normal_evidence(self):
        rc, out, files, names = self.run_main(FakeRunner((0, "ok")))
        self.assertEqual((rc, names), (0, ["play-internal-publish-normal.json"]))
        self.assertIn("PLAY_INTERNAL_PUBLISH_MODE=normal", out)

    def test_failure_writes_no_evidence(self):
        rc, _, _, names = self.run_main(FakeRunner((1, "boom")))
        self.assertEqual(rc, 1)
        self.assertEqual(names, [])

    def test_evidence_replaces_a_stale_mode_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "play-internal-publish-normal.json").write_text("{}")
            pub.write_evidence(Path(tmp), "held", "internal")
            self.assertEqual(sorted(p.name for p in Path(tmp).glob("*.json")), ["play-internal-publish-held.json"])

    def test_requires_exactly_one_bundle(self):
        for bundles in ((), ("a.aab", "b.aab")):
            with self.subTest(bundles=bundles):
                runner = FakeRunner()
                rc, _, _, _ = self.run_main(runner, bundles)
                self.assertEqual(rc, 1)
                self.assertEqual(runner.calls, [])


if __name__ == "__main__":
    unittest.main()
