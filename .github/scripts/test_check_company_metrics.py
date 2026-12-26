#!/usr/bin/env python3
"""Tests for the company-metrics guard. Every figure here is invented."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_company_metrics as guard  # noqa: E402

SCRIPT = Path(__file__).resolve().parent / "check_company_metrics.py"

LEAKS = (
    "MRR ~$12.3K from the book",
    "snapshot_date 2026-01-01, mrr_usd 12345.67, paying_subs 1234",
    "Last run finds $12K cost / $34K revenue",
    "Monthly-plan churn is 98.7% a month",
    "churn goes 98.70% → 98.60%",
    "Free→paid 87.6% this month",
    "trial to paid 87%",
    "MAU 12345 in the window",
    "about 1,234 DAU",
    "1,234 renewing owner payers",
    "12.3k paying customers",
    "98 of 987 readers shown the page paid",
    "1,234 of 9,876 first onboarding viewers",
    "emailed 98.7% vs control 87.6% returning",
)
CLEAN = (
    "Omi Pro is US$269.91 a year",
    "Read p95 fell from 1,234 ms to 987 ms",
    "Adds MRR to the wall and tests the churn copy",
    "A 5-point difference needs 778 an arm",
    "Queue churn drops, then the cache holds 98%",
    "test_dau.py: 1,234 passed",
    "10 of 13 accounts in the QA set",
    "148 of 150 outcomes agree",
)


class CompanyMetricsGuardTest(unittest.TestCase):
    def test_company_figures_fail(self) -> None:
        for text in LEAKS:
            with self.subTest(text):
                self.assertTrue(guard.find_metrics(text))

    def test_engineering_text_passes(self) -> None:
        for text in CLEAN:
            with self.subTest(text):
                self.assertEqual(guard.find_metrics(text), [])

    def test_added_lines_carry_their_position(self) -> None:
        diff = "diff --git a/a.md b/a.md\n--- a/a.md\n+++ b/a.md\n@@ -3,0 +4,2 @@\n+one\n+++ two\n"
        self.assertEqual(guard.added_lines(diff), [("a.md", 4, "one"), ("a.md", 5, "++ two")])

    def _run(self, repo: Path, body: str, title: str = "") -> subprocess.CompletedProcess[str]:
        body_file = repo.parent / "body.md"
        body_file.write_text(body, encoding="utf-8")
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--base", "HEAD~1", "--head", "HEAD", "--pr-body-file", str(body_file)],
            cwd=repo,
            env={**os.environ, "OMI_PR_TITLE": title, "GITHUB_EVENT_PATH": ""},
            capture_output=True,
            text=True,
            check=False,
        )

    def test_cli_reads_title_body_commits_and_diff_without_printing_the_figure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()

            def git(*args: str) -> None:
                identity = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "core.hooksPath=/dev/null"]
                subprocess.run(["git", *identity, *args], cwd=repo, check=True, capture_output=True)

            def commit(path: str, text: str, message: str) -> None:
                (repo / path).parent.mkdir(parents=True, exist_ok=True)
                (repo / path).write_text(text, encoding="utf-8")
                git("add", "-A")
                git("commit", "-m", message)

            git("init")
            commit("a.md", "start\n", "start")
            commit("tests/data.py", "# MRR $12.3K\n", "clean")
            self.assertEqual(self._run(repo, "Clean body").returncode, 0)

            for result in (self._run(repo, "MRR $12.3K"), self._run(repo, "", title="MRR $12.3K")):
                self.assertEqual(result.returncode, 1)
                self.assertNotIn("12.3", result.stdout + result.stderr)
            self.assertEqual(self._run(repo, "MRR $12.3K\nCompany-Metrics: none -- invented").returncode, 0)
            self.assertEqual(self._run(repo, "MRR $12.3K\nCompany-Metrics: none").returncode, 1)

            commit("a.md", "start\nMRR $12.3K\n", "clean")
            self.assertIn("a.md:2", self._run(repo, "").stderr)
            commit("a.md", "start\n", "drop it\n\nMRR was $12.3K")
            self.assertIn("message line 3", self._run(repo, "").stderr)


if __name__ == "__main__":
    unittest.main()
