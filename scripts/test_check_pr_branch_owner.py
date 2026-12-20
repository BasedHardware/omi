import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_pr_branch_owner as guard

REMOTE = "git@github.com:BasedHardware/omi.git"
SHA = "a" * 40
OWNER = "t3-thread://v2/m5-mbp/859e4dd4-691e-40de-a67a-a4163da0f12e"


def push_line(branch, local=SHA):
    return f"refs/heads/{branch} {local} refs/heads/{branch} {'b' * 40}\n"


def answer(*prs):
    return json.dumps({"data": {"repository": {"pullRequests": {"nodes": list(prs)}}}})


def pr(body="", queued=False, number=29304, cross=False):
    return {
        "number": number,
        "url": f"https://github.com/BasedHardware/omi/pull/{number}",
        "body": body,
        "isCrossRepository": cross,
        "mergeQueueEntry": {"state": "QUEUED"} if queued else None,
    }


class Guard(unittest.TestCase):
    def run_guard(self, gh_out, env=None, stdin=None, remote=REMOTE, log_path=None):
        calls = []

        def gh(args):
            calls.append(args)
            if isinstance(gh_out, Exception):
                raise gh_out
            return gh_out

        err = io.StringIO()
        code = guard.check(
            remote, stdin if stdin is not None else push_line("lane/x"), env or {}, gh=gh, log_path=log_path, err=err
        )
        return code, err.getvalue(), calls

    def test_queued_pr_blocked(self):
        code, err, _ = self.run_guard(answer(pr(queued=True)))
        self.assertEqual(code, 1)
        self.assertIn("#29304", err)
        self.assertIn("merge queue", err)
        self.assertIn(guard.OVERRIDE_ENV, err)

    def test_queued_pr_blocked_even_for_owner(self):
        code, _, _ = self.run_guard(answer(pr(f"OWNER: {OWNER}", queued=True)), env={"OMI_PR_OWNER": OWNER})
        self.assertEqual(code, 1)

    def test_foreign_agent_blocked_on_owned_pr(self):
        env = {"MULTICA_AGENT_ID": "6f1c2d3e-0000-4000-8000-000000000001"}
        code, err, _ = self.run_guard(answer(pr(f"Summary\n\nOWNER: {OWNER}\n")), env=env)
        self.assertEqual(code, 1)
        self.assertIn(OWNER, err)

    def test_human_without_identity_blocked_on_owned_pr(self):
        code, err, _ = self.run_guard(answer(pr(f"- `OWNER: {OWNER}`")))
        self.assertEqual(code, 1)
        self.assertIn("set OMI_PR_OWNER", err)

    def test_frozen_branch_blocked(self):
        code, err, _ = self.run_guard(answer(pr("BRANCH_FROZEN: custody ACK pinned to abc123")), env={"OMI_PR_OWNER": OWNER})
        self.assertEqual(code, 1)
        self.assertIn("custody ACK pinned", err)

    def test_matching_t3_thread_allowed(self):
        env = {"T3CODE_THREAD_ID": "859e4dd4-691e-40de-a67a-a4163da0f12e"}
        code, err, _ = self.run_guard(answer(pr(f"OWNER: {OWNER}")), env=env)
        self.assertEqual((code, err), (0, ""))

    def test_matching_explicit_owner_and_pr_owner_marker_allowed(self):
        code, _, _ = self.run_guard(answer(pr("PR_OWNER: multica-agent://release")), env={"OMI_PR_OWNER": "multica-agent://release"})
        self.assertEqual(code, 0)

    def test_last_owner_line_wins_after_handoff(self):
        body = "OWNER: t3-thread://v2/m5-mbp/old-thread-0001\nOWNER: t3-thread://v2/m5-mbp/new-thread-0002\n"
        self.assertEqual(self.run_guard(answer(pr(body)), env={"T3CODE_THREAD_ID": "new-thread-0002"})[0], 0)
        self.assertEqual(self.run_guard(answer(pr(body)), env={"T3CODE_THREAD_ID": "old-thread-0001"})[0], 1)

    def test_short_identity_does_not_match_by_substring(self):
        code, _, _ = self.run_guard(answer(pr(f"OWNER: {OWNER}")), env={"T3CODE_THREAD_ID": "859"})
        self.assertEqual(code, 1)

    def test_override_with_reason_allowed_and_logged(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "override.log"
            code, err, _ = self.run_guard(
                answer(pr(queued=True)), env={guard.OVERRIDE_ENV: "  owner handed off in SCA-1  "}, log_path=log
            )
            self.assertEqual(code, 0)
            self.assertIn("override", err)
            entry = json.loads(log.read_text())
            self.assertEqual(entry["override_reason"], "owner handed off in SCA-1")
            self.assertEqual(entry["pr"], 29304)

    def test_empty_override_rejected(self):
        code, err, _ = self.run_guard(answer(pr(f"OWNER: {OWNER}")), env={guard.OVERRIDE_ENV: "   "})
        self.assertEqual(code, 1)
        self.assertIn("needs a reason", err)

    def test_unowned_pr_allowed(self):
        self.assertEqual(self.run_guard(answer(pr("Plain body. Owner: nobody in particular")))[0], 0)

    def test_cross_repository_pr_ignored(self):
        self.assertEqual(self.run_guard(answer(pr(queued=True, cross=True)))[0], 0)

    def test_no_open_pr_allowed(self):
        self.assertEqual(self.run_guard(answer())[0], 0)

    def test_gh_failure_and_garbage_fail_open(self):
        for out in (None, "", "not json", json.dumps({"errors": [{"message": "Bad credentials"}]})):
            with self.subTest(out=out):
                code, err, _ = self.run_guard(out)
                self.assertEqual(code, 0)
                self.assertIn("allowing the push", err)

    def test_main_and_non_github_and_tag_pushes_skip_gh(self):
        cases = [
            (REMOTE, push_line("main")),
            (REMOTE, f"refs/tags/v1 {SHA} refs/tags/v1 {'0' * 40}\n"),
            (REMOTE, ""),
            ("https://forgejo.example/omi.git", push_line("lane/x")),
        ]
        for remote, stdin in cases:
            with self.subTest(remote=remote, stdin=stdin):
                code, err, calls = self.run_guard(answer(pr(queued=True)), stdin=stdin, remote=remote)
                self.assertEqual((code, err, calls), (0, "", []))

    def test_one_query_per_distinct_branch(self):
        stdin = push_line("lane/a") + push_line("lane/a") + push_line("lane/b") + push_line("main")
        _, _, calls = self.run_guard(answer(), stdin=stdin)
        self.assertEqual([c[-1] for c in calls], ["branch=lane/a", "branch=lane/b"])
        self.assertIn("owner=BasedHardware", calls[0])
        self.assertIn("name=omi", calls[0])

    def test_parse_repo_variants(self):
        for url in ("https://github.com/BasedHardware/omi", "https://github.com/BasedHardware/omi.git", "ssh://git@github.com/BasedHardware/omi.git"):
            self.assertEqual(guard.parse_repo(url), ("BasedHardware", "omi"))

    def test_run_gh_timeout_and_missing_binary_fail_open(self):
        original = guard.subprocess.run

        def timeout(*args, **kwargs):
            self.assertEqual(kwargs["timeout"], guard.GH_TIMEOUT_S)
            raise subprocess.TimeoutExpired(args[0], kwargs["timeout"])

        def missing(*args, **kwargs):
            raise FileNotFoundError("gh")

        try:
            for fake in (timeout, missing):
                guard.subprocess.run = fake
                self.assertIsNone(guard.run_gh(["api", "graphql"]))
        finally:
            guard.subprocess.run = original

    def test_hook_entry_point_fails_open_without_gh(self):
        with tempfile.TemporaryDirectory() as directory:
            env = {**os.environ, "PATH": directory}
            result = subprocess.run(
                [sys.executable, str(Path(guard.__file__)), "origin", REMOTE],
                input=push_line("lane/x"),
                capture_output=True,
                text=True,
                env=env,
                timeout=20,
            )
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
