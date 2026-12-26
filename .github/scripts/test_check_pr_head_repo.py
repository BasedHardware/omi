#!/usr/bin/env python3
"""Subprocess tests for check_pr_head_repo.py against real event payloads and a stub gh."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CHECKER = Path(__file__).resolve().parent / "check_pr_head_repo.py"


def pull_request_event(head_full_name: str | None) -> dict:
    repo = None if head_full_name is None else {"full_name": head_full_name}
    return {
        "number": 28091,
        "pull_request": {
            "number": 28091,
            "head": {"ref": "fix/clock-budget", "repo": repo},
            "base": {"ref": "main", "repo": {"full_name": "BasedHardware/omi"}},
        },
    }


class CheckPrHeadRepoTest(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory(prefix="pr-head-repo-test-")
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)

    def run_checker(self, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
        base_env = {"PATH": os.environ.get("PATH", ""), "HOME": str(self.temp)}
        return subprocess.run(
            [sys.executable, str(CHECKER)],
            env={**base_env, **env},
            cwd=self.temp,
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )

    def run_with_event(self, event: dict | str) -> subprocess.CompletedProcess[str]:
        path = self.temp / "event.json"
        path.write_text(event if isinstance(event, str) else json.dumps(event), encoding="utf-8")
        return self.run_checker({"GITHUB_ACTIONS": "true", "GITHUB_EVENT_PATH": str(path)})

    def run_with_stub_gh(self, stdout: str, stderr: str = "", code: int = 0) -> subprocess.CompletedProcess[str]:
        bin_dir = self.temp / "bin"
        bin_dir.mkdir()
        gh = bin_dir / "gh"
        gh.write_text(
            "#!/bin/sh\n"
            f"printf '%s' '{stdout}'\n"
            f"printf '%s' '{stderr}' >&2\n"
            f"exit {code}\n",
            encoding="utf-8",
        )
        gh.chmod(0o755)
        return self.run_checker({"PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"})

    def test_internal_head_passes(self) -> None:
        result = self.run_with_event(pull_request_event("BasedHardware/omi"))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("BasedHardware/omi is allowed", result.stdout)

    def test_personal_fork_head_fails_case_insensitively(self) -> None:
        for name in ("Git-on-my-level/omi", "git-on-my-level/OMI"):
            with self.subTest(name=name):
                result = self.run_with_event(pull_request_event(name))
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("::error::", result.stdout)
                self.assertIn("Push the branch to BasedHardware/omi", result.stdout)
                self.assertIn("omi-ghsa-*", result.stdout)

    def test_other_forks_pass(self) -> None:
        for name in ("contributor/omi", "Git-on-my-level/omi-docs", "someone/Git-on-my-level-omi"):
            with self.subTest(name=name):
                result = self.run_with_event(pull_request_event(name))
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_unreadable_or_headless_event_passes_with_warning(self) -> None:
        for event in ("{not json", pull_request_event(None)):
            with self.subTest(event=event):
                result = self.run_with_event(event)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn("::warning::", result.stdout)

    def test_actions_without_event_path_passes_with_warning(self) -> None:
        result = self.run_checker({"GITHUB_ACTIONS": "true"})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("::warning::", result.stdout)

    def test_non_pull_request_event_passes(self) -> None:
        result = self.run_with_event({"ref": "refs/heads/main", "after": "abc"})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("no pull request", result.stdout)

    def test_local_gh_personal_fork_fails(self) -> None:
        payload = json.dumps({"headRepository": {"name": "omi"}, "headRepositoryOwner": {"login": "Git-on-my-level"}})
        result = self.run_with_stub_gh(payload)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)

    def test_local_gh_internal_head_passes(self) -> None:
        payload = json.dumps({"headRepository": {"name": "omi"}, "headRepositoryOwner": {"login": "BasedHardware"}})
        result = self.run_with_stub_gh(payload)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("BasedHardware/omi is allowed", result.stdout)

    def test_local_gh_without_pr_passes(self) -> None:
        result = self.run_with_stub_gh("", 'no pull requests found for branch "lane/x"', 1)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("no pull request", result.stdout)

    def test_local_gh_error_passes_with_warning(self) -> None:
        result = self.run_with_stub_gh("", "HTTP 502: Bad Gateway", 1)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("::warning::", result.stdout)
        self.assertIn("HTTP 502", result.stdout)


if __name__ == "__main__":
    unittest.main()
