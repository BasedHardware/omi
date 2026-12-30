"""Regression tests for required checks that disappeared behind workflow path filters."""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from check_required_check_triggers import REQUIRED_CONTEXTS, WORKFLOWS, check_workflows

EMULATOR_WORKFLOW = "backend-emulator-proofs.yml"
REQUIRED_WORKFLOWS = (
    EMULATOR_WORKFLOW,
    "backend-go-checks.yml",
    "backend-unit-tests.yml",
    "mobile-app-checks.yml",
    "mobile-pr-checks.yml",
    "release-eligibility.yml",
    "ui-author-approval.yml",
)


class RequiredCheckTriggerTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.workflows = Path(directory.name)
        for filename in REQUIRED_WORKFLOWS:
            shutil.copyfile(WORKFLOWS / filename, self.workflows / filename)

    def add_filter(self, filename, event, path_filter):
        path = self.workflows / filename
        original = path.read_text(encoding="utf-8")
        event_line = f"  {event}:\n"
        self.assertIn(event_line, original)
        candidate = original.replace(event_line, f"{event_line}    {path_filter}: ['backend/**']\n", 1)
        path.write_text(candidate, encoding="utf-8")

    def write_fallback(self, *, event="pull_request", types="opened, synchronize, reopened, ready_for_review",
                       condition="", run="exit 0"):
        (self.workflows / "emulator-fallback.yml").write_text(
            f"""on:
  {event}:
    types: [{types}]
jobs:
  report:
    name: Backend emulator proofs
    runs-on: ubuntu-latest
{condition}    steps:
      - run: {run}
""",
            encoding="utf-8",
        )

    def test_current_workflows_pass_and_report_all_contexts(self):
        script = Path(__file__).with_name("check_required_check_triggers.py")
        result = subprocess.run([sys.executable, str(script)], check=True, capture_output=True, text=True)
        self.assertEqual(result.stdout.splitlines()[1:], [f"  {context}" for context in REQUIRED_CONTEXTS])

    def test_pull_request_paths_fails(self):
        self.add_filter(EMULATOR_WORKFLOW, "pull_request", "paths")
        self.assertRegex(check_workflows(self.workflows)[0], r"on\.pull_request uses paths.*Backend emulator proofs")

    def test_merge_group_paths_ignore_fails(self):
        self.add_filter(EMULATOR_WORKFLOW, "merge_group", "paths-ignore")
        self.assertRegex(check_workflows(self.workflows)[0], r"on\.merge_group uses paths-ignore.*Backend emulator proofs")

    def test_pull_request_target_paths_fails_for_commit_status_producer(self):
        self.add_filter("ui-author-approval.yml", "pull_request_target", "paths")
        self.assertRegex(check_workflows(self.workflows)[0], r"on\.pull_request_target uses paths.*UI author approval")

    def test_push_only_paths_passes(self):
        # The real backend unit workflow already filters push, and has a draft-only job skip.
        self.assertIn("\n    paths:\n", (self.workflows / "backend-unit-tests.yml").read_text(encoding="utf-8"))
        self.assertEqual(check_workflows(self.workflows), [])

    def test_unfiltered_fallback_with_the_same_context_and_event_passes(self):
        self.add_filter(EMULATOR_WORKFLOW, "pull_request", "paths")
        self.write_fallback()
        self.assertEqual(check_workflows(self.workflows), [])

    def test_fallback_must_cover_ready_for_review(self):
        self.add_filter(EMULATOR_WORKFLOW, "pull_request", "paths")
        self.write_fallback(types="opened, synchronize, reopened")
        self.assertEqual(len(check_workflows(self.workflows)), 1)

    def test_fallback_with_a_job_condition_or_failure_does_not_cover_the_filtered_check(self):
        self.add_filter(EMULATOR_WORKFLOW, "pull_request", "paths")
        for fallback in ({"condition": "    if: false\n"}, {"run": "exit 1"}):
            with self.subTest(fallback=fallback):
                self.write_fallback(**fallback)
                self.assertEqual(len(check_workflows(self.workflows)), 1)


if __name__ == "__main__":
    unittest.main()
