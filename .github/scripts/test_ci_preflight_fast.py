#!/usr/bin/env python3
"""Tests for the Stage 1 CI preflight: sparse-checkout widening and the fast-tier run."""

from __future__ import annotations

import contextlib
import io
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parents[1]
sys.path.insert(0, str(SCRIPT_DIR))

import ci_preflight_fast  # noqa: E402
from ci_preflight_fast import FAST_TIER_SUPPORT_PATTERNS, current_patterns, escape_pattern, widened_patterns  # noqa: E402


def clean_env() -> dict[str, str]:
    local_vars = subprocess.check_output(["git", "rev-parse", "--local-env-vars"], text=True).split()
    env = {key: value for key, value in os.environ.items() if key not in {*local_vars, "GIT_NAMESPACE"}}
    env.pop("OMI_PREPUSH_FULL", None)
    env["OMI_CHECKS_JOBS"] = "1"
    return env


def git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "core.hooksPath=/dev/null",
         "-c", "commit.gpgsign=false", "-c", "init.defaultBranch=main", *args],
        cwd=root, env=clean_env(), check=True, capture_output=True, text=True,
    ).stdout


MANIFEST = """checks:
  - id: reads-diff-and-support
    command: ["python3", ".github/scripts/fixture_check.py"]
    triggers: ["all"]
    lanes: ["local", "ci"]
    local: fast
    ci_p90_s: 0.1
    reason: "fixture: fails unless the changed file and the support file are on disk"
  - id: whole-repo-scan
    command: ["python3", ".github/scripts/fixture_scan.py"]
    triggers: ["all"]
    lanes: ["local", "ci"]
    reason: "fixture: the fast tier must not run this"
"""

FIXTURE_CHECK = """import pathlib, subprocess
changed = subprocess.run(
    ["git", "diff", "--name-only", "--diff-filter=ACMRT", "HEAD~1", "HEAD"],
    capture_output=True, text=True, check=True,
)
missing = [p for p in changed.stdout.split() if not pathlib.Path(p).is_file()]
missing += [p for p in ("config/policy.json", "backend/tests/.import_time_side_effects_legacy") if not pathlib.Path(p).is_file()]
raise SystemExit(f"missing on disk: {missing}" if missing else 0)
"""


class PatternTests(unittest.TestCase):
    def test_escape_pattern_anchors_literal_paths(self) -> None:
        self.assertEqual(escape_pattern("app/lib/main.dart"), "/app/lib/main.dart")
        self.assertEqual(escape_pattern("a/b[1]*?.txt"), "/a/b\\[1]\\*\\?.txt")
        self.assertEqual(escape_pattern("dir/trailing "), "/dir/trailing\\ ")

    def test_widened_patterns_keep_existing_first_and_deduplicate(self) -> None:
        patterns = widened_patterns(["/*", "!/*/", "/.github/"], ["backend/x.py", "backend/x.py"])
        self.assertEqual(patterns[:3], ["/*", "!/*/", "/.github/"])
        self.assertEqual(patterns.count("/.github/"), 1)
        self.assertEqual(patterns.count("/backend/x.py"), 1)
        for support in FAST_TIER_SUPPORT_PATTERNS:
            self.assertIn(support, patterns)

    def test_touched_package_roots_are_materialized_whole(self) -> None:
        roots = ci_preflight_fast.touched_package_roots(
            [
                "backend/utils/screen_frames/new_source.py",
                "backend/utils/screen_frames/sub/deep.py",
                "backend/utils/top_level_module.py",
                "desktop/macos/agent/src/tools/x.ts",
                "app/lib/main.dart",
            ]
        )
        self.assertEqual(roots, ["backend/utils/screen_frames/", "desktop/macos/agent/src/"])
        self.assertIn("/backend/utils/screen_frames/", widened_patterns([], roots))

    def test_literal_support_patterns_exist_in_this_repository(self) -> None:
        tracked = subprocess.run(
            ["git", "ls-tree", "-r", "--name-only", "HEAD"], cwd=REPO_ROOT, env=clean_env(),
            capture_output=True, text=True, check=True,
        ).stdout.splitlines()
        for pattern in FAST_TIER_SUPPORT_PATTERNS:
            if "*" in pattern:
                continue
            path = pattern.strip("/")
            exists = path in tracked if not pattern.endswith("/") else any(p.startswith(path + "/") for p in tracked)
            self.assertTrue(exists, f"{pattern} no longer exists; update FAST_TIER_SUPPORT_PATTERNS")

    def test_fast_check_command_paths_are_widened(self) -> None:
        paths = ci_preflight_fast.fast_tier_command_paths(REPO_ROOT)
        self.assertIn(".github/scripts/deferred-work-marker-count.py", paths)
        self.assertIn("backend/scripts/scan_import_time_side_effects.py", paths)


class WorkflowBootstrapTests(unittest.TestCase):
    def test_every_stage1_workflow_checks_out_the_helper(self) -> None:
        """A sparse first job must materialize the helper before it can widen itself (#27906 mobile run)."""
        workflows = sorted((REPO_ROOT / ".github/workflows").glob("*.y*ml"))
        callers = [path for path in workflows if "ci_preflight_fast.py" in path.read_text(encoding="utf-8")]
        # Not backend-emulator-proofs.yml: it starts no heavy job on a pull request.
        self.assertGreaterEqual(len(callers), 4)
        for path in callers:
            jobs = re.split(r"^  (?=[A-Za-z0-9_-]+:$)", path.read_text(encoding="utf-8").split("\njobs:\n", 1)[1], flags=re.M)
            text = next(job for job in jobs if "ci_preflight_fast.py" in job)
            if "sparse-checkout-cone-mode: false" in text:
                for bootstrap in ci_preflight_fast.BOOTSTRAP_PATHS:
                    self.assertIn(f"/{bootstrap}", text, f"{path.name} must sparse-check-out {bootstrap}")
            elif "sparse-checkout:" in text:
                self.assertRegex(text, r"sparse-checkout: \|\n\s+\.github\n", path.name)

    def test_checkout_fetch_retry_deadline_fits_inside_every_stage1_step_ceiling(self) -> None:
        """The 240 s fetch-retry window must leave 60 s for the fast checks in every caller."""
        self.assertGreaterEqual(ci_preflight_fast.CHECKOUT_FETCH_RETRY_DEADLINE_SECONDS, 240)
        workflows = sorted((REPO_ROOT / ".github/workflows").glob("*.y*ml"))
        callers = [path for path in workflows if "ci_preflight_fast.py" in path.read_text(encoding="utf-8")]
        matched = 0
        for path in callers:
            ceilings = re.findall(
                r"(?ms)^ {6}- name: Stage 1 preflight[^\n]*\n(?:(?!^ {6}- ).)*?^ {8}timeout-minutes:\s*(\d+)\b",
                path.read_text(encoding="utf-8"),
            )
            self.assertTrue(ceilings, f"{path.name} must give its Stage 1 preflight step a timeout")
            for ceiling_minutes in ceilings:
                matched += 1
                self.assertGreaterEqual(
                    int(ceiling_minutes) * 60 - ci_preflight_fast.CHECKOUT_FETCH_RETRY_DEADLINE_SECONDS,
                    60,
                    f"{path.name} Stage 1 step ceiling must leave 60s beyond the fetch-retry deadline",
                )
        self.assertGreaterEqual(matched, 4)


class FetchRetryTests(unittest.TestCase):
    def test_a_transient_fetch_failure_is_retried(self) -> None:
        calls: list[list[str]] = []
        sleeps: list[float] = []

        def fake_run(command, **kwargs):
            calls.append(list(command))
            if len(calls) == 1:
                return subprocess.CompletedProcess(
                    command, 128, "",
                    "fatal: unable to access 'https://github.com/BasedHardware/omi/': "
                    "Failed to connect to github.com port 443 after 4 ms: Couldn't connect to server\n"
                    "fatal: could not fetch 21c308a from promisor remote\n",
                )
            return subprocess.CompletedProcess(command, 0, "ok\n", "")

        with mock.patch.object(ci_preflight_fast.subprocess, "run", side_effect=fake_run), \
                contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            output = ci_preflight_fast.git_with_fetch_retry(
                Path("/nonexistent"), "sparse-checkout", "set", "--no-cone", "--stdin",
                stdin="/app/file\n", sleep=sleeps.append, monotonic=lambda: 0, deadline_seconds=240,
            )
        self.assertEqual(output, "ok\n")
        self.assertEqual(len(calls), 2)
        self.assertEqual(sleeps, [10])

    def test_a_deterministic_git_failure_is_not_retried(self) -> None:
        calls: list[list[str]] = []
        sleeps: list[float] = []

        def fake_run(command, **kwargs):
            calls.append(list(command))
            return subprocess.CompletedProcess(command, 128, "", "fatal: bad revision 'missing'\n")

        with mock.patch.object(ci_preflight_fast.subprocess, "run", side_effect=fake_run), \
                contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(subprocess.CalledProcessError):
                ci_preflight_fast.git_with_fetch_retry(
                    Path("/nonexistent"), "checkout", "missing", sleep=sleeps.append, monotonic=lambda: 0,
                )
        self.assertEqual(len(calls), 1)
        self.assertEqual(sleeps, [])

    def test_retry_stops_at_the_wall_clock_deadline(self) -> None:
        calls: list[list[str]] = []
        timeouts: list[float] = []
        sleeps: list[float] = []
        now = [0.0]

        def fake_run(command, **kwargs):
            calls.append(list(command))
            timeouts.append(kwargs["timeout"])
            return subprocess.CompletedProcess(
                command, 128, "", "fatal: unable to access 'https://github.com/': Couldn't connect to server\n"
            )

        def fake_sleep(seconds: float) -> None:
            sleeps.append(seconds)
            now[0] += seconds

        with mock.patch.object(ci_preflight_fast.subprocess, "run", side_effect=fake_run), \
                contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(subprocess.CalledProcessError):
                ci_preflight_fast.git_with_fetch_retry(
                    Path("/nonexistent"), "fetch", "origin",
                    sleep=fake_sleep, monotonic=lambda: now[0], deadline_seconds=15,
                )
        self.assertEqual(len(calls), 2)
        self.assertEqual(timeouts, [15, 5])
        self.assertEqual(sleeps, [10, 5])

    def test_a_shared_deadline_cannot_be_restarted_by_a_later_call(self) -> None:
        calls: list[list[str]] = []
        now = [0.0]
        deadline = 15.0

        def fake_run(command, **kwargs):
            calls.append(list(command))
            return subprocess.CompletedProcess(
                command, 128, "", "fatal: unable to access 'https://github.com/': Couldn't connect to server\n"
            )

        def fake_sleep(seconds: float) -> None:
            now[0] += seconds

        with mock.patch.object(ci_preflight_fast.subprocess, "run", side_effect=fake_run), \
                contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(subprocess.CalledProcessError):
                ci_preflight_fast.git_with_fetch_retry(
                    Path("/nonexistent"), "sparse-checkout", "set",
                    deadline=deadline, sleep=fake_sleep, monotonic=lambda: now[0],
                )
            with self.assertRaises(subprocess.TimeoutExpired):
                ci_preflight_fast.git_with_fetch_retry(
                    Path("/nonexistent"), "diff", "--numstat",
                    deadline=deadline, sleep=fake_sleep, monotonic=lambda: now[0],
                )
        self.assertEqual(len(calls), 2)

    def test_a_subprocess_timeout_is_retried_as_transient(self) -> None:
        calls: list[list[str]] = []
        sleeps: list[float] = []

        def fake_run(command, **kwargs):
            calls.append(list(command))
            if len(calls) == 1:
                raise subprocess.TimeoutExpired(command, kwargs["timeout"])
            return subprocess.CompletedProcess(command, 0, "ok\n", "")

        with mock.patch.object(ci_preflight_fast.subprocess, "run", side_effect=fake_run), \
                contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            output = ci_preflight_fast.git_with_fetch_retry(
                Path("/nonexistent"), "fetch", "origin",
                sleep=sleeps.append, monotonic=lambda: 0, deadline_seconds=60,
            )
        self.assertEqual(output, "ok\n")
        self.assertEqual(len(calls), 2)
        self.assertEqual(sleeps, [10])

    def test_main_creates_one_deadline_for_all_preparation_commands(self) -> None:
        seen: list[tuple[str, float | None]] = []

        def fake_ensure(root, base, *, deadline=None):
            seen.append(("ensure_base", deadline))

        def fake_refresh(root, base, head, *, deadline=None):
            seen.append(("refresh_stale_merge_ref", deadline))
            return head, None

        def fake_widen(root, base, head, *, deadline=None):
            seen.append(("widen_sparse_checkout", deadline))
            return 0

        def fake_hydrate(root, base, head, *, deadline=None):
            seen.append(("hydrate_base_blobs", deadline))

        completed = subprocess.CompletedProcess(["run_checks.py"], 0, "", "")
        with mock.patch.object(ci_preflight_fast, "ensure_base", side_effect=fake_ensure), \
                mock.patch.object(ci_preflight_fast, "refresh_stale_merge_ref", side_effect=fake_refresh), \
                mock.patch.object(ci_preflight_fast, "widen_sparse_checkout", side_effect=fake_widen), \
                mock.patch.object(ci_preflight_fast, "hydrate_base_blobs", side_effect=fake_hydrate), \
                mock.patch.object(ci_preflight_fast.subprocess, "run", return_value=completed), \
                mock.patch.object(ci_preflight_fast.time, "monotonic", return_value=1000.0):
            returncode = ci_preflight_fast.main(["--root", "/nonexistent", "--base", "origin/main"])
        self.assertEqual(returncode, 0)
        self.assertEqual(
            [name for name, _ in seen],
            ["ensure_base", "refresh_stale_merge_ref", "widen_sparse_checkout", "hydrate_base_blobs"],
        )
        expected = 1000.0 + ci_preflight_fast.CHECKOUT_FETCH_RETRY_DEADLINE_SECONDS
        self.assertEqual({deadline for _, deadline in seen}, {expected})


class SparseCheckoutTests(unittest.TestCase):
    def make_repo(self, root: Path) -> tuple[Path, str]:
        origin = root / "origin"
        origin.mkdir()
        git(origin, "init", "-q")
        files = {
            ".github/checks-manifest.yaml": MANIFEST,
            ".github/scripts/fixture_check.py": FIXTURE_CHECK,
            ".github/scripts/fixture_scan.py": "raise SystemExit('the fast tier ran a ci-tier check')\n",
            "config/policy.json": "{}\n",
            "backend/tests/.import_time_side_effects_legacy": "\n",
            "backend/utils/big/blob.bin": "x" * 1024,
            "backend/utils/pkg/sibling.py": "VALUE = 1\n",
            "backend/utils/pkg/changed.py": "VALUE = 1\n",
            "app/lib/main.dart": "void main() {}\n",
            "docs/removed.md": "old\n",
        }
        for relative, content in files.items():
            (origin / relative).parent.mkdir(parents=True, exist_ok=True)
            (origin / relative).write_text(content, encoding="utf-8")
        for script in ("run_checks.py", "ci_preflight_fast.py", "git_bash.py", "pr_metadata.py"):
            (origin / ".github/scripts" / script).write_text((SCRIPT_DIR / script).read_text(encoding="utf-8"))
        git(origin, "add", "-A")
        git(origin, "commit", "-qm", "base")
        base = git(origin, "rev-parse", "HEAD").strip()
        (origin / "app/lib/main.dart").write_text("void main() { print(1); }\n", encoding="utf-8")
        (origin / "backend/utils/pkg/changed.py").write_text("VALUE = 2\n", encoding="utf-8")
        (origin / "docs/removed.md").unlink()
        git(origin, "commit", "-qam", "change app and a backend package, remove a doc")
        return origin, base

    def test_widens_a_cone_checkout_to_the_diff_and_support_paths_only(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            origin, base = self.make_repo(Path(temp))
            clone = Path(temp) / "clone"
            git(Path(temp), "clone", "-q", "--no-checkout", str(origin), str(clone))
            git(clone, "sparse-checkout", "set", "--cone", ".github")
            git(clone, "checkout", "-q", "main")
            self.assertFalse((clone / "app/lib/main.dart").exists())
            self.assertTrue(current_patterns(clone, cone=True)[:2] == ["/*", "!/*/"])

            result = subprocess.run(
                [sys.executable, str(clone / ".github/scripts/ci_preflight_fast.py"), "--base", base],
                cwd=clone, env=clean_env(), capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("widened the sparse checkout", result.stdout)
            self.assertIn("tier=fast", result.stdout)
            self.assertIn("PASS reads-diff-and-support", result.stdout)
            self.assertNotIn("whole-repo-scan (", result.stdout)
            self.assertTrue((clone / "app/lib/main.dart").is_file())
            self.assertTrue((clone / "config/policy.json").is_file())
            self.assertTrue((clone / "backend/utils/pkg/sibling.py").is_file(), "a touched package is whole")
            self.assertFalse((clone / "backend/utils/big/blob.bin").exists(), "unrelated paths stay sparse")

    def test_widens_and_hydrates_base_blobs_in_a_blobless_clone(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            origin, base = self.make_repo(Path(temp))
            git(origin, "config", "uploadpack.allowFilter", "true")
            clone = Path(temp) / "clone"
            git(Path(temp), "clone", "-q", "--no-checkout", "--filter=blob:none", origin.as_uri(), str(clone))
            git(clone, "sparse-checkout", "set", "--cone", ".github")
            git(clone, "checkout", "-q", "main")
            no_fetch_env = {**clean_env(), "GIT_NO_LAZY_FETCH": "1"}

            def has_local_blob(spec: str) -> bool:
                return (
                    subprocess.run(
                        ["git", "cat-file", "-e", spec], cwd=clone, env=no_fetch_env, check=False
                    ).returncode
                    == 0
                )

            self.assertFalse(has_local_blob(f"{base}:app/lib/main.dart"), "partial clone starts without base blobs")
            result = subprocess.run(
                [sys.executable, str(clone / ".github/scripts/ci_preflight_fast.py"), "--base", base],
                cwd=clone, env=clean_env(), capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue(has_local_blob(f"{base}:app/lib/main.dart"), "changed file's base blob is hydrated")
            self.assertTrue(has_local_blob(f"{base}:backend/utils/pkg/changed.py"), "every changed base blob is hydrated")
            self.assertTrue(has_local_blob(f"{base}:docs/removed.md"), "a deleted file's base blob is hydrated too")
            self.assertFalse(has_local_blob(f"{base}:backend/utils/big/blob.bin"), "unchanged out-of-diff paths stay sparse")

    def test_hydrates_base_blobs_in_a_blobless_checkout_without_sparse_checkout(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            origin, base = self.make_repo(Path(temp))
            git(origin, "config", "uploadpack.allowFilter", "true")
            clone = Path(temp) / "clone"
            git(Path(temp), "clone", "-q", "--no-checkout", "--filter=blob:none", origin.as_uri(), str(clone))
            git(clone, "checkout", "-q", "main")
            no_fetch_env = {**clean_env(), "GIT_NO_LAZY_FETCH": "1"}

            def has_local_blob(spec: str) -> bool:
                return (
                    subprocess.run(
                        ["git", "cat-file", "-e", spec], cwd=clone, env=no_fetch_env, check=False
                    ).returncode
                    == 0
                )

            self.assertFalse(has_local_blob(f"{base}:app/lib/main.dart"))
            result = subprocess.run(
                [sys.executable, str(clone / ".github/scripts/ci_preflight_fast.py"), "--base", base],
                cwd=clone, env=clean_env(), capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue(has_local_blob(f"{base}:app/lib/main.dart"), "changed base blob is hydrated without a sparse tree")
            self.assertTrue(has_local_blob(f"{base}:docs/removed.md"), "deleted base blob is hydrated without a sparse tree")

    def test_transient_promisor_failures_during_checkout_preparation_are_retried(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            origin, base = self.make_repo(Path(temp))
            git(origin, "config", "uploadpack.allowFilter", "true")
            clone = Path(temp) / "clone"
            git(Path(temp), "clone", "-q", "--no-checkout", "--filter=blob:none", origin.as_uri(), str(clone))
            git(clone, "sparse-checkout", "set", "--cone", ".github")
            git(clone, "checkout", "-q", "main")
            real_run = subprocess.run
            pending = {"widen": True, "hydrate": True}
            calls: list[list[str]] = []
            transient = (
                "fatal: unable to access 'https://github.com/BasedHardware/omi/': "
                "Failed to connect to github.com port 443 after 4 ms: Couldn't connect to server\n"
                "fatal: could not fetch 21c308a from promisor remote\n"
            )

            def flaky_run(command, *args, **kwargs):
                calls.append(list(command))
                if pending["widen"] and list(command)[:3] == ["git", "sparse-checkout", "set"]:
                    pending["widen"] = False
                    return subprocess.CompletedProcess(command, 128, "", transient)
                if pending["hydrate"] and list(command)[:3] == ["git", "--literal-pathspecs", "diff"]:
                    pending["hydrate"] = False
                    return subprocess.CompletedProcess(command, 128, "", transient)
                return real_run(command, *args, **kwargs)

            stdout = io.StringIO()
            with mock.patch.object(ci_preflight_fast.subprocess, "run", side_effect=flaky_run), \
                    mock.patch.object(ci_preflight_fast.time, "sleep", return_value=None), \
                    contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(io.StringIO()):
                added = ci_preflight_fast.widen_sparse_checkout(clone, base, "HEAD")
                ci_preflight_fast.hydrate_base_blobs(clone, base, "HEAD")

            self.assertFalse(pending["widen"])
            self.assertFalse(pending["hydrate"])
            self.assertGreater(added, 0)
            self.assertIn("attempt 1 failed during a git fetch", stdout.getvalue())
            self.assertEqual(
                sum(1 for call in calls if call[:3] == ["git", "sparse-checkout", "set"]), 2
            )
            self.assertEqual(
                sum(1 for call in calls if call[:3] == ["git", "--literal-pathspecs", "diff"]), 2
            )
            self.assertTrue((clone / "app/lib/main.dart").is_file())
            no_fetch_env = {**clean_env(), "GIT_NO_LAZY_FETCH": "1"}
            for spec in (f"{base}:app/lib/main.dart", f"{base}:docs/removed.md"):
                local = subprocess.run(
                    ["git", "cat-file", "-e", spec], cwd=clone, env=no_fetch_env, check=False
                )
                self.assertEqual(local.returncode, 0, f"{spec} should be hydrated after retry")

    def test_a_missing_origin_base_is_fetched_once(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            origin, base = self.make_repo(Path(temp))
            git(origin, "branch", "-f", "release", base)
            clone = Path(temp) / "clone"
            git(Path(temp), "clone", "-q", str(origin), str(clone))
            git(clone, "update-ref", "-d", "refs/remotes/origin/release")
            self.assertNotIn("origin/release", git(clone, "branch", "-r"))
            ci_preflight_fast.ensure_base(clone, "origin/release")
            self.assertEqual(git(clone, "rev-parse", "origin/release").strip(), base)

    def test_full_checkout_is_left_alone_and_a_missing_base_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            origin, base = self.make_repo(Path(temp))
            self.assertEqual(ci_preflight_fast.widen_sparse_checkout(origin, base, "HEAD"), 0)
            self.assertEqual(ci_preflight_fast.main(["--root", str(origin), "--base", ""]), 2)
            result = subprocess.run(
                [sys.executable, str(origin / ".github/scripts/ci_preflight_fast.py"), "--base", "0" * 40],
                cwd=origin, env=clean_env(), capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)


POLICY_MANIFEST = """checks:
  - id: policy-gate
    command: ["python3", ".github/scripts/policy_gate.py"]
    triggers: ["all"]
    lanes: ["local", "ci"]
    local: fast
    ci_p90_s: 0.1
    reason: "fixture: main can forbid a path after a PR branched"
"""

POLICY_GATE = """import json, pathlib
forbidden = [p for p in json.loads(pathlib.Path("config/policy.json").read_text()).get("forbid", []) if pathlib.Path(p).exists()]
raise SystemExit(f"forbidden: {forbidden}" if forbidden else 0)
"""


class StaleMergeRefTests(unittest.TestCase):
    """GitHub's refs/pull/N/merge can predate a stricter main (#29304); Stage 1 checks a fresh merge."""

    def make_stale_merge(self, root: Path, conflict: bool) -> tuple[Path, str]:
        origin = root / "origin"
        origin.mkdir()
        git(origin, "init", "-q")
        git(origin, "config", "uploadpack.allowFilter", "true")
        files = {
            ".github/checks-manifest.yaml": POLICY_MANIFEST,
            ".github/scripts/policy_gate.py": POLICY_GATE,
            "config/policy.json": "{}\n",
            "backend/utils/big/blob.bin": "x" * 1024,
        }
        for relative, content in files.items():
            (origin / relative).parent.mkdir(parents=True, exist_ok=True)
            (origin / relative).write_text(content, encoding="utf-8")
        for script in ("run_checks.py", "ci_preflight_fast.py", "git_bash.py", "pr_metadata.py"):
            (origin / ".github/scripts" / script).write_text((SCRIPT_DIR / script).read_text(encoding="utf-8"))
        git(origin, "add", "-A")
        git(origin, "commit", "-qm", "base")
        git(origin, "checkout", "-q", "-b", "pr")
        (origin / "app").mkdir()
        (origin / "app/new.txt").write_text("pr\n", encoding="utf-8")
        git(origin, "add", "-A")
        git(origin, "commit", "-qm", "pr adds app/new.txt")
        # GitHub's merge ref, built before main moved.
        git(origin, "checkout", "-q", "--detach", "main")
        git(origin, "merge", "-q", "--no-ff", "--no-edit", "pr")
        stale = git(origin, "rev-parse", "HEAD").strip()
        git(origin, "update-ref", "refs/pull/1/merge", stale)
        git(origin, "checkout", "-q", "main")
        (origin / "config/policy.json").write_text('{"forbid": ["app/new.txt"]}\n', encoding="utf-8")
        if conflict:
            (origin / "app").mkdir()
            (origin / "app/new.txt").write_text("main\n", encoding="utf-8")
        git(origin, "add", "-A")
        git(origin, "commit", "-qm", "main forbids app/new.txt")
        clone = root / "clone"
        git(root, "clone", "-q", "--no-checkout", "--filter=blob:none", origin.as_uri(), str(clone))
        git(clone, "fetch", "-q", "origin", "refs/pull/1/merge")
        git(clone, "sparse-checkout", "set", "--no-cone", "/.github/")
        git(clone, "checkout", "-q", "--detach", stale)
        self.assertFalse((clone / "config/policy.json").exists(), "non-cone sparse tree starts narrow")
        return clone, stale

    def run_preflight(self, clone: Path, head: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(clone / ".github/scripts/ci_preflight_fast.py"), "--base", "origin/main", "--head", head],
            cwd=clone, env=clean_env(), capture_output=True, text=True, check=False,
        )

    def test_a_stale_merge_ref_is_checked_on_a_fresh_merge_and_restored(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            clone, stale = self.make_stale_merge(Path(temp), conflict=False)
            result = self.run_preflight(clone, stale)
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn(f"::notice::GitHub merge ref {stale} lagged origin/main", result.stdout)
            self.assertIn("forbidden: ['app/new.txt']", result.stdout + result.stderr)
            self.assertEqual(git(clone, "rev-parse", "HEAD").strip(), stale, "later steps see the workflow's commit")
            self.assertEqual(git(clone, "status", "--porcelain", "--untracked-files=no").strip(), "")
            self.assertFalse((clone / "backend/utils/big/blob.bin").exists(), "unrelated paths stay sparse")

    def test_a_conflicting_pr_falls_back_to_the_stale_merge_ref(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            clone, stale = self.make_stale_merge(Path(temp), conflict=True)
            result = self.run_preflight(clone, stale)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn(f"::warning::PR conflicts with origin/main; Stage 1 checks the stale merge ref {stale}", result.stdout)
            self.assertIn("PASS policy-gate", result.stdout)
            self.assertEqual(git(clone, "rev-parse", "HEAD").strip(), stale)
            self.assertEqual(git(clone, "status", "--porcelain", "--untracked-files=no").strip(), "")

    def test_a_current_merge_ref_is_checked_in_place(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            clone, _ = self.make_stale_merge(Path(temp), conflict=False)
            git(clone, "checkout", "-q", "--detach", "origin/main")
            git(clone, "merge", "-q", "--no-ff", "--no-edit", "origin/pr")
            current = git(clone, "rev-parse", "HEAD").strip()
            self.assertEqual(ci_preflight_fast.refresh_stale_merge_ref(clone, "origin/main", current), (current, None))
            self.assertEqual(git(clone, "rev-parse", "HEAD").strip(), current)


if __name__ == "__main__":
    unittest.main()
