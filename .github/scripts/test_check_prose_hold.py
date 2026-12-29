#!/usr/bin/env python3
"""Unit tests for the PR prose-hold guard."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_prose_hold  # noqa: E402


class ProseHoldGuardTest(unittest.TestCase):
    def test_clean_pr_passes(self) -> None:
        self.assertEqual(check_prose_hold.find_prose_holds("fix(backend): tighten cache", "All checks green."), [])

    def test_title_hold_markers_fail(self) -> None:
        self.assertTrue(check_prose_hold.find_prose_holds("DO NOT MERGE: wip experiment", ""))
        self.assertTrue(check_prose_hold.find_prose_holds("HOLD FOR DAVID: billing change", ""))

    def test_body_hold_markers_fail(self) -> None:
        self.assertTrue(check_prose_hold.find_prose_holds("feat: rollout", "Please DO NOT MERGE yet."))
        self.assertTrue(check_prose_hold.find_prose_holds("feat: rollout", "HOLD FOR DAVID approval"))
        self.assertTrue(check_prose_hold.find_prose_holds("feat: rollout", "## Release hold\nWaiting for canary"))

    def test_hold_lifted_trailer_clears_hold(self) -> None:
        body = "## Release hold\nWait for approval\n\nHOLD_LIFTED: event:ev-5d61e0b08ea2369a30ba\n"
        self.assertEqual(check_prose_hold.find_prose_holds("DO NOT MERGE: feature", body), [])

    def test_empty_hold_lifted_does_not_clear(self) -> None:
        body = "DO NOT MERGE\nHOLD_LIFTED:   \n"
        self.assertTrue(check_prose_hold.find_prose_holds("feat: test", body))

    def test_code_spans_and_fences_do_not_false_positive(self) -> None:
        body = (
            "Adds guard for `DO NOT MERGE`, `HOLD FOR DAVID`, and `## Release hold`.\n\n"
            "```markdown\n## Release hold\nDO NOT MERGE\n````\n"
        )
        self.assertEqual(check_prose_hold.find_prose_holds("ci: add prose-hold lint", body), [])

    def test_cli_reads_env_title_and_body_file(self) -> None:
        script = Path(__file__).resolve().parent / "check_prose_hold.py"
        with tempfile.TemporaryDirectory() as tmp:
            body_file = Path(tmp) / "body.md"
            body_file.write_text("Normal description\n", encoding="utf-8")
            failed = subprocess.run(
                [sys.executable, str(script), "--pr-body-file", str(body_file)],
                env={"OMI_PR_TITLE": "HOLD FOR DAVID: billing"},
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(failed.returncode, 1, failed.stdout + failed.stderr)
            body_file.write_text("Normal description\nHOLD_LIFTED: R-20261219-01\n", encoding="utf-8")
            passed = subprocess.run(
                [sys.executable, str(script), "--pr-body-file", str(body_file)],
                env={"OMI_PR_TITLE": "HOLD FOR DAVID: billing"},
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(passed.returncode, 0, passed.stdout + passed.stderr)


if __name__ == "__main__":
    unittest.main()
