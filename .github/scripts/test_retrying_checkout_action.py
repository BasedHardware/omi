#!/usr/bin/env python3
"""Run the retrying-checkout recovery script against a local git origin.

The script only runs when github.com is already failing, so CI never exercises it
by accident. Each case leaves the clone the way a failed actions/checkout does: a
repository with an origin and nothing checked out.
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ACTION = Path(__file__).resolve().parents[1] / "actions" / "retrying-checkout"
RECOVER = ACTION / "recover.sh"
GIT_ENV = {
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
}


class RetryingCheckoutTests(unittest.TestCase):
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

    def recover(self, *args: str, sleep: str = "exit 0", **env: str) -> subprocess.CompletedProcess[str]:
        """Run the script with `sleep` replaced, so backoff costs no real time."""
        bin_dir = self.root / "bin"
        bin_dir.mkdir(exist_ok=True)
        stub = bin_dir / "sleep"
        stub.write_text(f"#!/bin/sh\necho \"$1\" >> '{self.root}/sleeps'\n{sleep}\n")
        stub.chmod(0o755)
        env = {"CHECKOUT_REF": self.sha, "RECOVERY_SECONDS": "60", **env}
        return subprocess.run(
            ["bash", str(RECOVER), *args],
            cwd=self.clone,
            env={**self.env, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", **env},
            capture_output=True,
            text=True,
            timeout=60,
        )

    def assert_recovered(self, result: subprocess.CompletedProcess[str], head: str) -> None:
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=self.clone), head)

    def files(self) -> set[str]:
        return {
            path.relative_to(self.clone).as_posix()
            for path in self.clone.rglob("*")
            if path.is_file() and ".git" not in path.relative_to(self.clone).parts
        }

    def test_shallow_sha_on_no_branch_past_stale_locks(self) -> None:
        for lock in ("index.lock", "shallow.lock"):
            (self.clone / ".git" / lock).write_text("")
        self.assert_recovered(self.recover(), self.sha)
        self.assertEqual(self.git("rev-list", "--count", "HEAD", cwd=self.clone), "1")
        self.assertEqual(self.files(), {"app/a.txt", "app/merged.txt", "docs/d.txt", "root.txt"})

    def test_full_history_replaces_a_shallow_fetch(self) -> None:
        self.git("fetch", "-q", "--depth=1", "origin", self.sha, cwd=self.clone)
        self.assert_recovered(self.recover(FETCH_DEPTH="0", FETCH_FILTER="blob:none"), self.sha)
        self.assertEqual(self.git("rev-list", "--count", "HEAD", cwd=self.clone), "4")
        self.assertEqual(self.git("rev-parse", "origin/main", cwd=self.clone), self.branch_head)

    def test_checkout_failure_after_unshallowing_is_retried(self) -> None:
        self.git("fetch", "-q", "--depth=1", "origin", self.sha, cwd=self.clone)
        self.assertEqual(self.git("rev-parse", "--is-shallow-repository", cwd=self.clone), "true")
        # A directory where git writes the new HEAD fails the checkout, not the fetch.
        blocker = self.clone / ".git" / "HEAD.lock"
        (blocker / "held").mkdir(parents=True)
        shallow_after_failure = self.root / "shallow-after-failure"
        backoff = f"git rev-parse --is-shallow-repository > '{shallow_after_failure}'\nrm -r '{blocker}'"
        result = self.recover(sleep=backoff, FETCH_DEPTH="0")
        self.assert_recovered(result, self.sha)
        self.assertEqual(shallow_after_failure.read_text().strip(), "false")
        self.assertEqual((self.root / "sleeps").read_text().split(), ["10"])
        self.assertNotIn("--unshallow on a complete repository", result.stderr)
        self.assertEqual(self.git("rev-list", "--count", "HEAD", cwd=self.clone), "4")

    def test_branch_names_check_out_the_local_branch(self) -> None:
        for ref in ("main", "refs/heads/main"):
            for depth in ("0", "1"):
                with self.subTest(ref=ref, depth=depth):
                    self.assert_recovered(self.recover(CHECKOUT_REF=ref, FETCH_DEPTH=depth), self.branch_head)
                    self.assertEqual(self.git("symbolic-ref", "HEAD", cwd=self.clone), "refs/heads/main")

    def test_sparse_cone_directories(self) -> None:
        self.assert_recovered(self.recover(SPARSE_PATTERNS="app\n"), self.sha)
        self.assertEqual(self.files(), {"app/a.txt", "app/merged.txt", "root.txt"})

    def test_sparse_patterns_keep_their_negations(self) -> None:
        self.assert_recovered(self.recover(SPARSE_PATTERNS="/*\n!/docs/\n", SPARSE_CONE_MODE="false"), self.sha)
        self.assertEqual(self.files(), {"app/a.txt", "app/merged.txt", "root.txt"})

    def test_retries_until_the_origin_returns(self) -> None:
        away = self.root / "away"
        self.origin.rename(away)
        # The outage ends during the third backoff.
        restore = f"[ $(wc -l < '{self.root}/sleeps') -lt 3 ] || mv '{away}' '{self.origin}'"
        self.assert_recovered(self.recover(sleep=restore, RECOVERY_SECONDS="480"), self.sha)
        self.assertEqual((self.root / "sleeps").read_text().split(), ["10", "20", "40"])

    def test_exhausted_window_fails(self) -> None:
        self.origin.rename(self.root / "away")
        result = self.recover(sleep="exec /bin/sleep 0.2", RECOVERY_SECONDS="1")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("::error::checkout still fails after", result.stdout)

    def test_validate_rejects_inputs_recovery_cannot_honour(self) -> None:
        for good in ({}, {"CHECKOUT_REF": "release/x"}, {"SUBMODULES": "recursive"}, {"FETCH_DEPTH": "0"}):
            with self.subTest(good=good):
                self.assertEqual(self.recover("--validate", **good).returncode, 0)
        for bad in (
            {"CHECKOUT_REF": ""},
            {"CHECKOUT_REF": "refs/pull/1/merge"},
            {"CHECKOUT_REF": "--upload-pack=x"},
            {"FETCH_DEPTH": "all"},
            {"SPARSE_CONE_MODE": "no"},
            {"SUBMODULES": "yes"},
            {"RECOVERY_SECONDS": "0"},
        ):
            with self.subTest(bad=bad):
                self.assertEqual(self.recover("--validate", **bad).returncode, 2)

    def test_a_directory_without_a_repository_fails_at_once(self) -> None:
        self.clone = self.root / "empty"
        self.clone.mkdir()
        self.assertEqual(self.recover().returncode, 2)
        self.assertFalse((self.root / "sleeps").exists())

    def test_action_passes_every_input_to_checkout_and_to_recovery(self) -> None:
        text = (ACTION / "action.yml").read_text(encoding="utf-8")
        inputs, steps = text.split("\nruns:\n", 1)
        names = set(re.findall(r"^  ([a-z-]+):$", inputs, re.MULTILINE))
        _, checkout, recovery = re.split(r"\n    - name: (?=Checkout\n|Recover )", steps)
        self.assertIn("continue-on-error: true", checkout)
        self.assertIn("if: steps.checkout.outcome == 'failure'", recovery)
        forwarded = set(re.findall(r"^        ([a-z-]+): \$\{\{ inputs\.\1 \}\}$", checkout, re.MULTILINE))
        self.assertEqual(forwarded, names - {"recovery-seconds"})
        # Credentials reach recovery through the config actions/checkout writes.
        recovered = set(re.findall(r"\$\{\{ inputs\.([a-z-]+) \}\}", recovery))
        self.assertEqual(recovered, names - {"token", "persist-credentials"})
        script = RECOVER.read_text(encoding="utf-8")
        for variable in re.findall(r"^        ([A-Z_]+): ", recovery, re.MULTILINE):
            self.assertIn("${" + variable + ":-", script)


if __name__ == "__main__":
    unittest.main()
