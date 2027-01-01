#!/usr/bin/env python3
"""Hermetic tests for check_issue_pr_duplicates.py (no network: open PRs come from a file)."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parent / "check_issue_pr_duplicates.py"
ME = "Git-on-my-level"


def pr(number, title="fix", ref="lane/x", created="2026-12-12T10:00:00Z", login=ME, body=""):
    return {"number": number, "title": title, "head": {"ref": ref}, "created_at": created,
            "user": {"login": login}, "body": body}


class DuplicateIssuePrTest(unittest.TestCase):
    def run_check(self, this, others):
        with tempfile.TemporaryDirectory() as directory:
            event, listing = Path(directory) / "event.json", Path(directory) / "open.json"
            event.write_text(json.dumps({"pull_request": this}))
            listing.write_text(json.dumps(others + [this]))
            return subprocess.run([sys.executable, str(SCRIPT), "--event-file", str(event),
                                   "--open-prs-file", str(listing)], capture_output=True, text=True, check=False)

    def test_second_pr_for_an_issue_fails_and_names_the_first(self):
        # SCA-8351, 2026-12-11: 29 open PRs for one issue, the key in the title or only in the branch.
        first = pr(28091, "fix(backend): handle desktop release edge cases (SCA-8351)", "agent/sol/sca-8351-01",
                   "2026-12-12T06:23:00Z")
        result = self.run_check(pr(28092, "align folder handling", "agent/sol/sca-8351-02"), [first])
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("SCA-8351 already has open PR #28091 (branch agent/sol/sca-8351-01)", result.stderr)

    def test_the_oldest_pr_passes(self):
        newer = pr(28100, "SCA-8351: later", created="2026-12-12T11:00:00Z")
        self.assertEqual(self.run_check(pr(28091, "SCA-8351: first"), [newer]).returncode, 0)

    def test_other_issues_authors_and_unkeyed_prs_pass(self):
        older = [pr(1, "SCA-1: x", created="2026-12-12T01:00:00Z"),
                 pr(2, "SCA-2: y", created="2026-12-12T01:00:00Z", login="community")]
        self.assertEqual(self.run_check(pr(3, "SCA-2: mine"), older).returncode, 0)
        self.assertEqual(self.run_check(pr(4, "no issue key"), older).returncode, 0)

    def test_split_and_grandfathered_prs_pass_and_a_replacement_needs_the_old_pr_closed(self):
        older = [pr(5, "SCA-9: old", created="2026-12-12T01:00:00Z")]
        replacement = self.run_check(pr(6, "SCA-9: new", body="Supersedes #5"), older)
        self.assertEqual(replacement.returncode, 1)
        # Luna F1: closing the older PR sends no event to this one, so the message
        # must require a follow-up push or body edit here instead of implying the close is enough.
        self.assertIn("push to this PR or edit its body", replacement.stderr)
        self.assertIn("closing #N sends no event to this PR", replacement.stderr)
        self.assertEqual(self.run_check(pr(6, "SCA-9: new", body="Supersedes #5"), []).returncode, 0)
        self.assertEqual(self.run_check(pr(7, "SCA-9: new", body="Why\n\nISSUE_PR_SPLIT: D5 workflow half"),
                                        older).returncode, 0)
        self.assertEqual(self.run_check(pr(8, "SCA-9: new", body="ISSUE_PR_SPLIT:"), older).returncode, 1)
        before = [pr(9, "SCA-9: old", created="2026-12-11T01:00:00Z")]
        self.assertEqual(self.run_check(pr(10, "SCA-9: new", created="2026-12-11T02:00:00Z"), before).returncode, 0)


if __name__ == "__main__":
    unittest.main()
