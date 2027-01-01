#!/usr/bin/env python3
"""Run the rendered checkout-recovery script against a local git origin.

The script only runs when github.com is already failing, so CI never exercises it
by accident. Each case leaves the clone the way a failed actions/checkout does: a
repository with an origin and nothing checked out.
"""

from __future__ import annotations

import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sync_checkout_recovery as sync_recovery  # noqa: E402

GIT_ENV = {
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
}
FULL = {"fetch-depth": "0", "filter": "blob:none"}


class RenderedRecoveryTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        # A hook-launched run inherits GIT_DIR, which would redirect every fixture.
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")} | GIT_ENV
        self.origin = self.root / "origin"
        self.git("init", "-q", "-b", "main", str(self.origin), cwd=self.root)
        for key in ("uploadpack.allowAnySHA1InWant", "uploadpack.allowFilter"):
            self.git("config", key, "true", cwd=self.origin)
        self.commit("app/a.txt", "one")
        self.commit("docs/d.txt", "two")
        self.commit("root.txt", "three")
        self.branch_head = self.git("rev-parse", "HEAD", cwd=self.origin)
        # A pull request merge commit: reachable from no branch or tag.
        self.git("checkout", "-q", "--detach", cwd=self.origin)
        self.commit("app/merged.txt", "four")
        self.sha = self.git("rev-parse", "HEAD", cwd=self.origin)
        self.git("update-ref", "refs/pull/1/merge", self.sha, cwd=self.origin)
        self.git("checkout", "-q", "main", cwd=self.origin)
        self.clone = self.root / "clone"
        self.git("init", "-q", "-b", "main", str(self.clone), cwd=self.root)
        self.git("remote", "add", "origin", self.origin.as_uri(), cwd=self.clone)

    def git(self, *args: str, cwd: Path) -> str:
        return subprocess.run(
            ["git", *args], cwd=cwd, env=self.env, check=True, capture_output=True, text=True
        ).stdout.strip()

    def commit(self, name: str, text: str) -> None:
        path = self.origin / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(text)
        self.git("add", name, cwd=self.origin)
        self.git("commit", "-q", "-m", name, cwd=self.origin)

    def recover(
        self,
        checkout: dict[str, str] | None = None,
        *,
        target: str | None = None,
        sleep: str = "exit 0",
        minutes: int = 1,
        **env: str,
    ) -> subprocess.CompletedProcess[str]:
        """Render for one checkout and run it as Actions does, with `sleep` replaced."""
        checkout = {"ref": "${{ github.sha }}", **(checkout or {})}
        declared = {"TARGET_SHA": checkout["ref"], **env}
        if "sparse-checkout" in checkout:
            env["SPARSE_PATTERNS"] = declared["SPARSE_PATTERNS"] = " ".join(checkout["sparse-checkout"].split())
        script = sync_recovery.render(checkout, declared, minutes)
        bin_dir = self.root / "bin"
        bin_dir.mkdir(exist_ok=True)
        stub = bin_dir / "sleep"
        stub.write_text(f"#!/bin/sh\necho \"$1\" >> '{self.root}/sleeps'\n{sleep}\n")
        stub.chmod(0o755)
        path = f"{bin_dir}{os.pathsep}{os.environ['PATH']}"
        return subprocess.run(
            ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", script],
            cwd=self.clone,
            env={**self.env, "PATH": path, **env, "TARGET_SHA": self.sha if target is None else target},
            capture_output=True,
            text=True,
            timeout=60,
        )

    def assert_recovered(self, result: subprocess.CompletedProcess[str], head: str) -> None:
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=self.clone), head)

    def commits(self) -> str:
        return self.git("rev-list", "--count", "HEAD", cwd=self.clone)

    def files(self) -> set[str]:
        return {
            path.relative_to(self.clone).as_posix()
            for path in self.clone.rglob("*")
            if path.is_file() and ".git" not in path.relative_to(self.clone).parts
        }

    def test_shallow_commit_on_no_branch_past_stale_locks(self) -> None:
        for lock in ("index.lock", "shallow.lock", "config.lock", "HEAD.lock"):
            (self.clone / ".git" / lock).write_text("")
        self.assert_recovered(self.recover(), self.sha)
        self.assertEqual(self.commits(), "1")
        self.assertEqual(self.files(), {"app/a.txt", "app/merged.txt", "docs/d.txt", "root.txt"})

    def test_shallow_recovery_keeps_the_checkouts_depth(self) -> None:
        self.assert_recovered(self.recover({"fetch-depth": "2", "filter": "blob:none"}), self.sha)
        self.assertEqual(self.commits(), "2")

    def test_full_history_replaces_a_shallow_fetch(self) -> None:
        self.git("fetch", "-q", "--depth=1", "origin", self.sha, cwd=self.clone)
        self.assert_recovered(self.recover(FULL), self.sha)
        self.assertEqual(self.commits(), "4")
        self.assertEqual(self.git("rev-parse", "origin/main", cwd=self.clone), self.branch_head)

    def test_checkout_failure_after_unshallowing_is_retried(self) -> None:
        """--unshallow is fatal on a complete repository, so it is decided on every attempt."""
        self.git("fetch", "-q", "--depth=1", "origin", self.sha, cwd=self.clone)
        self.assertEqual(self.git("rev-parse", "--is-shallow-repository", cwd=self.clone), "true")
        # A directory where git writes the new HEAD fails the checkout, not the fetch.
        blocker = self.clone / ".git" / "HEAD.lock"
        (blocker / "held").mkdir(parents=True)
        shallow_after_failure = self.root / "shallow-after-failure"
        backoff = f"git rev-parse --is-shallow-repository > '{shallow_after_failure}'\nrm -r '{blocker}'"
        result = self.recover(FULL, sleep=backoff)
        self.assert_recovered(result, self.sha)
        self.assertEqual(shallow_after_failure.read_text().strip(), "false")
        self.assertEqual((self.root / "sleeps").read_text().split(), ["10"])
        self.assertNotIn("--unshallow on a complete repository", result.stderr)
        self.assertEqual(self.commits(), "4")

    def test_a_depth_expression_recovers_full_history_unless_the_job_opts_out(self) -> None:
        options = {**FULL, "fetch-depth": "${{ needs.x.outputs.h == 'true' && '0' || '1' }}"}
        for env, commits in (({"UNIT_HISTORY_REQUIRED": "false"}, "1"), ({"UNIT_HISTORY_REQUIRED": "true"}, "4"), ({}, "4")):
            with self.subTest(env=env):
                self.assert_recovered(self.recover(options, **env), self.sha)
                self.assertEqual(self.commits(), commits)

    def test_branch_names_check_out_the_local_branch(self) -> None:
        for ref, target in (("refs/heads/main", "refs/heads/main"), ("${{ inputs.branch }}", "main")):
            with self.subTest(ref=ref):
                self.assert_recovered(self.recover({**FULL, "ref": ref}, target=target), self.branch_head)
                self.assertEqual(self.git("symbolic-ref", "HEAD", cwd=self.clone), "refs/heads/main")
        self.assert_recovered(self.recover({**FULL, "ref": "${{ inputs.branch }}"}), self.sha)

    def test_unusable_targets_fail_before_any_fetch(self) -> None:
        for ref, target in (("${{ github.sha }}", "main"), ("${{ github.sha }}", ""), ("${{ inputs.branch }}", "a:b")):
            with self.subTest(ref=ref, target=target):
                self.assertNotEqual(self.recover({**FULL, "ref": ref}, target=target).returncode, 0)
        self.assertFalse((self.root / "sleeps").exists())

    def test_sparse_cone_directories(self) -> None:
        self.assert_recovered(self.recover({"sparse-checkout": "app\n"}), self.sha)
        self.assertEqual(self.files(), {"app/a.txt", "app/merged.txt", "root.txt"})

    def test_sparse_patterns_keep_their_negations(self) -> None:
        options = {"sparse-checkout": "/*\n!/docs/\n", "sparse-checkout-cone-mode": "false"}
        self.assert_recovered(self.recover(options), self.sha)
        self.assertEqual(self.files(), {"app/a.txt", "app/merged.txt", "root.txt"})

    def test_retries_until_the_origin_returns(self) -> None:
        away = self.root / "away"
        self.origin.rename(away)
        # The outage ends during the third backoff.
        restore = f"[ $(wc -l < '{self.root}/sleeps') -lt 3 ] || mv '{away}' '{self.origin}'"
        self.assert_recovered(self.recover(sleep=restore, minutes=10), self.sha)
        self.assertEqual((self.root / "sleeps").read_text().split(), ["10", "20", "40"])


WORKFLOW = """\
jobs:
  a:
    steps:
      - name: Checkout code
        id: checkout
        uses: actions/checkout@v7
        continue-on-error: true
        with:
          ref: ${{ github.sha }}
          fetch-depth: 0  # merge base
          sparse-checkout: |
            app
            docs

      - name: Recover checkout after a truncated fetch
        if: steps.checkout.outcome == 'failure'
        shell: bash
        timeout-minutes: 5
        env:
          TARGET_SHA: ${{ github.sha }}
          SPARSE_PATTERNS: app docs
        run: |
          exit 1

      - name: Next
        run: make
"""


class DriftTests(unittest.TestCase):
    def main(self, mode: str, text: str) -> tuple[int, str, str]:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".github" / "workflows" / "a.yml"
            path.parent.mkdir(parents=True)
            path.write_text(text)
            output = io.StringIO()
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
                code = sync_recovery.main([mode], root=Path(tmp))
            return code, output.getvalue(), path.read_text()

    def test_drift_fails_with_the_command_that_repairs_it(self) -> None:
        code, output, _ = self.main("--check", WORKFLOW)
        self.assertEqual(code, 1)
        self.assertIn("python3 .github/scripts/sync_checkout_recovery.py --write", output)

        code, _, written = self.main("--write", WORKFLOW)
        self.assertEqual(code, 0)
        self.assertEqual(self.main("--check", written)[0], 0)
        self.assertIn("retry_deadline=$(( SECONDS + 240 ))", written)
        # Only the script body changes.
        before, after = WORKFLOW.split("          exit 1\n")
        self.assertTrue(written.startswith(before))
        self.assertTrue(written.endswith("          exit 1\n" + after))

        edited = written.replace("retry_delay=10", "retry_delay=1")
        self.assertNotEqual(edited, written)
        self.assertEqual(self.main("--check", edited)[0], 1)

    def test_a_recovery_that_disagrees_with_its_checkout_fails(self) -> None:
        for old, new in (
            ("TARGET_SHA: ${{ github.sha }}", "TARGET_SHA: ${{ github.ref }}"),
            ("SPARSE_PATTERNS: app docs", "SPARSE_PATTERNS: app"),
            ("fetch-depth: 0", "fetch-depth: all"),
            ("fetch-depth: 0", "submodules: true"),
            ("- name: Recover checkout after a truncated fetch", "- name: Something else"),
            ("steps.checkout.outcome == 'failure'", "success()"),
        ):
            with self.subTest(new=new):
                self.assertIn(old, WORKFLOW)
                self.assertEqual(self.main("--write", WORKFLOW.replace(old, new))[0], 1)

    def test_an_alias_must_match_its_own_checkout(self) -> None:
        steps = WORKFLOW.split("    steps:\n", 1)[1]
        first = WORKFLOW.replace("run: |\n", "run: &recover |\n")
        second = "  b:\n    steps:\n" + steps.replace("run: |\n          exit 1", "run: *recover")
        self.assertEqual(self.main("--write", first + second)[0], 0)
        self.assertEqual(self.main("--write", first + second.replace("fetch-depth: 0", "fetch-depth: 1"))[0], 1)

    def test_repository_workflows_match_the_template(self) -> None:
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            self.assertEqual(sync_recovery.main(["--check"]), 0, output.getvalue())


if __name__ == "__main__":
    unittest.main()
