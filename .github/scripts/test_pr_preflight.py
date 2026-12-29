#!/usr/bin/env python3
"""Regression tests for PR metadata, check selection, and single-flight execution."""

from __future__ import annotations

from contextlib import redirect_stderr
import io
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path
from typing import TextIO
from unittest.mock import Mock, patch

import yaml

import preflight_runner
from pr_metadata import (
    TransientPRMetadataError,
    extract_merged_pr_number,
    load_from_api,
    load_from_event_file,
    load_from_gh,
    resolve_main_push_body,
)
from pr_preflight import (
    changed_files,
    current_branch,
    format_failure_class_suggest,
    resolve_pr_metadata,
    run_git,
    run_python_capture,
    run_local_checks,
    select_checks,
)

SCRIPT_DIR = Path(__file__).resolve().parent
RUNNER = SCRIPT_DIR / "preflight_runner.py"
REPO_ROOT = SCRIPT_DIR.parents[1]
PR_METADATA_RECOVERY_DEADLINE_SECONDS = 480


def pr_metadata_checkout_recovery_gaps(text: str) -> list[str]:
    """Reasons the PR Metadata full-history checkout can red a clean commit during an outage."""
    gaps: list[str] = []
    document = yaml.safe_load(text)
    jobs = document.get("jobs", {}) if isinstance(document, dict) else {}
    job = jobs.get("metadata-preflight")
    if not isinstance(job, dict):
        return ["pr-metadata has no metadata-preflight job"]
    ceiling = job.get("timeout-minutes")
    if not isinstance(ceiling, int) or ceiling < 30:
        gaps.append("metadata-preflight job ceiling cannot admit checkout, recovery and work")
    steps = job.get("steps", [])
    checkouts = [
        index
        for index, step in enumerate(steps)
        if str(step.get("uses", "")).startswith("actions/checkout@")
    ]
    if len(checkouts) != 1:
        return gaps + ["metadata-preflight must have exactly one checkout"]
    index = checkouts[0]
    checkout = steps[index]
    options = checkout.get("with", {})
    if str(options.get("fetch-depth")) != "2":
        gaps.append("metadata checkout must fetch the merge commit and parents")
    if checkout.get("id") != "checkout":
        gaps.append("checkout has no id for the recovery to test")
    if checkout.get("continue-on-error") is not True:
        gaps.append("checkout aborts the job before the recovery can run")
    if checkout.get("timeout-minutes") != 10:
        gaps.append("checkout lacks the bounded 10-minute ceiling")
    recovery = steps[index + 1] if index + 1 < len(steps) else {}
    if not isinstance(recovery, dict) or recovery.get("name") != "Recover checkout after a truncated fetch":
        return gaps + ["checkout is not followed by a recovery step"]
    if recovery.get("if") != "steps.checkout.outcome == 'failure'":
        gaps.append("recovery is not gated on the failed checkout")
    if recovery.get("shell") != "bash":
        gaps.append("recovery must run in bash")
    if recovery.get("timeout-minutes") != 10:
        gaps.append("recovery lacks its bounded 10-minute ceiling")
    env = recovery.get("env", {})
    expected_ref = options.get("ref", "${{ github.sha }}")
    if env.get("TARGET_SHA") != expected_ref:
        gaps.append("recovery fetches a different commit than the checkout")
    script = str(recovery.get("run", ""))
    for needed, reason in (
        (
            f"retry_deadline=$(( SECONDS + {PR_METADATA_RECOVERY_DEADLINE_SECONDS} ))",
            "has no wall-clock retry deadline",
        ),
        ("while :; do", "does not loop until the deadline"),
        ("remaining=$(( retry_deadline - SECONDS ))", "never enforces the retry deadline"),
        ("sleep_for=$(( remaining / 2 ))", "can sleep its remaining budget away"),
        (
            "--depth=2 origin",
            "does not restore the shallow merge commit and parents",
        ),
        ('git checkout --progress --force "$TARGET_SHA"', "does not re-checkout the target"),
        ("git diff --quiet HEAD --", "drops the tree-completeness gate"),
    ):
        if needed not in script:
            gaps.append(f"recovery {reason}")
    if "--depth=1" in script:
        gaps.append("full-history recovery re-fetches at depth 1")
    if ("--filter=blob:none" in script) != (options.get("filter") == "blob:none"):
        gaps.append("recovery and checkout disagree on the blobless filter")
    if not script.strip() or script.strip().splitlines()[-1].strip() != "exit 1":
        gaps.append("recovery does not fail the job when exhausted")
    return gaps


class LocalSlotsTests(unittest.TestCase):
    def test_inactive_gate_preserves_child_argv(self) -> None:
        command = [sys.executable, "checks.py"]
        for lane, env in (("local", {}), ("ci", {"OMI_PREFLIGHT_LOCAL_SLOTS": "2"}),
                          ("local", {"OMI_PREFLIGHT_LOCAL_SLOTS": "2", "GITHUB_ACTIONS": "true"})):
            with self.subTest(lane=lane, env=env), patch.dict(os.environ, env, clear=True):
                with patch("pr_preflight.subprocess.run") as run:
                    run_local_checks(command, REPO_ROOT, lane)
                run.assert_called_once_with(command, cwd=REPO_ROOT, check=False)

    @unittest.skipIf(os.name == "nt", "flock admission requires POSIX")
    def test_active_gate_holds_slot_and_wraps_priority(self) -> None:
        import fcntl

        command = [sys.executable, "checks.py"]
        with tempfile.TemporaryDirectory() as tmp:
            env = {"OMI_PREFLIGHT_LOCAL_SLOTS": "1", "OMI_PREFLIGHT_LOCAL_DIR": tmp}
            def child(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
                self.assertEqual(argv, ["/usr/bin/taskpolicy", "-b", *command])
                self.assertEqual(len(kwargs["pass_fds"]), 1)
                with (Path(tmp) / "0").open("r+") as probe:
                    with self.assertRaises(BlockingIOError):
                        fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    self.assertEqual(probe.read(), str(os.getpid()))
                return subprocess.CompletedProcess(argv, 17)
            with patch.dict(os.environ, env, clear=True), patch("pr_preflight.sys.platform", "darwin"):
                with patch("pr_preflight.os.access", return_value=True), patch("pr_preflight.subprocess.run", side_effect=child):
                    self.assertEqual(run_local_checks(command, REPO_ROOT, "local").returncode, 17)
            with (Path(tmp) / "0").open("r+") as probe:
                fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)

    @unittest.skipIf(os.name == "nt", "flock admission requires POSIX")
    def test_priority_controls_and_missing_binary(self) -> None:
        command = [sys.executable, "checks.py"]
        for background, platform, binary, prefix in (
            ("0", "darwin", True, []),
            ("true", "darwin", False, []),
            ("1", "linux", "/usr/bin/nice", ["/usr/bin/nice", "-n", "19"]),
            ("1", "linux", None, []),
        ):
            with self.subTest(background=background, platform=platform, binary=binary), tempfile.TemporaryDirectory() as tmp:
                env = {"OMI_PREFLIGHT_LOCAL_SLOTS": "1", "OMI_PREFLIGHT_LOCAL_DIR": tmp,
                       "OMI_PREFLIGHT_BACKGROUND": background}
                with patch.dict(os.environ, env, clear=True), patch("pr_preflight.sys.platform", platform):
                    with patch("pr_preflight.os.access", return_value=bool(binary)), patch("pr_preflight.shutil.which", return_value=binary):
                        with patch("pr_preflight.subprocess.run") as run:
                            run_local_checks(command, REPO_ROOT, "local")
                self.assertEqual(run.call_args.args[0], prefix + command)
                self.assertIn("pass_fds", run.call_args.kwargs)

    @unittest.skipIf(os.name == "nt", "flock admission requires POSIX")
    def test_exhaustion_fails_without_running_child(self) -> None:
        import fcntl

        with tempfile.TemporaryDirectory() as tmp:
            env = {"OMI_PREFLIGHT_LOCAL_SLOTS": "1", "OMI_PREFLIGHT_LOCAL_WAIT": "0", "OMI_PREFLIGHT_LOCAL_DIR": tmp}
            with (Path(tmp) / "0").open("w") as holder:
                fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
                output = io.StringIO()
                with patch.dict(os.environ, env, clear=True), redirect_stderr(output):
                    with patch("pr_preflight.subprocess.run") as run:
                        result = run_local_checks(["checks"], REPO_ROOT, "local")
                run.assert_not_called()
                self.assertEqual(result.returncode, 75)
                self.assertIn("OMI_PREFLIGHT_LOCAL_SLOTS", output.getvalue())
                self.assertIn("OMI_PREFLIGHT_LOCAL_WAIT", output.getvalue())

    def test_invalid_configuration_fails_closed(self) -> None:
        for slots, wait in (("0", "1"), ("bad", "1"), ("1", "nan"), ("1", "-1")):
            with self.subTest(slots=slots, wait=wait):
                with patch.dict(os.environ, {"OMI_PREFLIGHT_LOCAL_SLOTS": slots, "OMI_PREFLIGHT_LOCAL_WAIT": wait}, clear=True):
                    with patch("pr_preflight.subprocess.run") as run, redirect_stderr(io.StringIO()):
                        self.assertEqual(run_local_checks(["checks"], REPO_ROOT, "local").returncode, 2)
                run.assert_not_called()

class FakeResponse(io.BytesIO):
    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


class MetadataTests(unittest.TestCase):
    def test_gh_loader_decodes_current_metadata_as_utf8(self) -> None:
        payload = json.dumps(
            {
                "number": 10823,
                "body": "packaged entry → debug → ms",
                "updatedAt": "2026-08-28T07:45:46Z",
                "labels": [{"name": "workflow-review"}],
            },
            ensure_ascii=False,
        )
        completed = subprocess.CompletedProcess(args=["gh"], returncode=0, stdout=payload, stderr="")

        with patch("pr_metadata.subprocess.run", return_value=completed) as run:
            metadata = load_from_gh(REPO_ROOT)

        self.assertEqual(metadata.body, "packaged entry → debug → ms")
        self.assertEqual(metadata.labels, ("workflow-review",))
        _, kwargs = run.call_args
        self.assertEqual(kwargs.get("encoding"), "utf-8")

    def test_api_loader_uses_current_body_and_records_provenance(self) -> None:
        captured = {}

        def opener(request: object, timeout: int) -> FakeResponse:
            captured["url"] = request.full_url  # type: ignore[attr-defined]
            captured["authorization"] = request.headers["Authorization"]  # type: ignore[attr-defined]
            captured["timeout"] = timeout
            return FakeResponse(
                json.dumps(
                    {
                        "number": 9402,
                        "body": "INV-AUTH-1\nINV-CHAT-1\nINV-AGENT-*",
                        "updated_at": "2026-07-10T21:17:00Z",
                        "labels": [{"name": "no-changelog-needed"}],
                    }
                ).encode()
            )

        metadata = load_from_api("BasedHardware/omi", 9402, "test-token", opener=opener)
        self.assertEqual(metadata.number, 9402)
        self.assertIn("INV-CHAT-1", metadata.body)
        self.assertEqual(metadata.updated_at, "2026-07-10T21:17:00Z")
        self.assertEqual(metadata.labels, ("no-changelog-needed",))
        self.assertEqual(captured["url"], "https://api.github.com/repos/BasedHardware/omi/pulls/9402")
        self.assertEqual(captured["authorization"], "Bearer test-token")
        self.assertEqual(captured["timeout"], 15)

    def test_api_loader_retries_transient_failures_then_succeeds(self) -> None:
        payload = json.dumps({"number": 9847, "body": "ok", "updated_at": "u", "labels": []}).encode()
        outcomes: list[object] = [
            urllib.error.HTTPError("url", 502, "bad gateway", None, io.BytesIO()),  # type: ignore[arg-type]
            TimeoutError("timed out"),
            FakeResponse(payload),
        ]
        sleeps: list[float] = []

        def opener(request: object, timeout: int) -> FakeResponse:
            outcome = outcomes.pop(0)
            if isinstance(outcome, BaseException):
                raise outcome
            return outcome  # type: ignore[return-value]

        metadata = load_from_api("BasedHardware/omi", 9847, "test-token", opener=opener, sleeper=sleeps.append)
        self.assertEqual(metadata.number, 9847)
        self.assertEqual(sleeps, [2.0, 4.0])

    def test_api_loader_does_not_retry_permanent_http_errors(self) -> None:
        calls = {"count": 0}

        def opener(request: object, timeout: int) -> FakeResponse:
            calls["count"] += 1
            raise urllib.error.HTTPError("url", 404, "not found", None, io.BytesIO())  # type: ignore[arg-type]

        with self.assertRaisesRegex(RuntimeError, "HTTP 404") as raised:
            load_from_api("BasedHardware/omi", 9847, "test-token", opener=opener, sleeper=lambda _: None)
        self.assertEqual(calls["count"], 1)
        cause = raised.exception.__cause__
        self.assertIsInstance(cause, urllib.error.HTTPError)
        cause.close()  # type: ignore[union-attr]

    def test_api_loader_raises_after_exhausting_transient_retries(self) -> None:
        calls = {"count": 0}

        def opener(request: object, timeout: int) -> FakeResponse:
            calls["count"] += 1
            raise TimeoutError("timed out")

        with self.assertRaisesRegex(TransientPRMetadataError, "request failed"):
            load_from_api("BasedHardware/omi", 9847, "test-token", opener=opener, sleeper=lambda _: None)
        self.assertEqual(calls["count"], 3)

    def test_extract_merged_pr_number_from_squash_and_merge_subjects(self) -> None:
        self.assertEqual(
            extract_merged_pr_number(
                "Cut the Windows app's idle request volume (#11835)\n\n* Run the retention sweep\n"
            ),
            11835,
        )
        self.assertEqual(extract_merged_pr_number('Merge pull request #10965 from aryanorastar/fix'), 10965)
        self.assertEqual(extract_merged_pr_number('Revert "foo (#12)" (#99)'), 99)
        self.assertIsNone(extract_merged_pr_number("security(backend): gate Anthropic web search"))
        self.assertIsNone(extract_merged_pr_number(""))

    def test_main_push_body_uses_live_pr_body_for_squash_head(self) -> None:
        """#12003: wrapped merge text must not remain beside line-sensitive metadata."""
        commit = (
            "Cut the Windows app's idle and focus-driven backend request volume (#11835)\n\n"
            "Line-Count-Exception: backend/utils/conversations/process_conversation.py | 2403 ->\n"
            "  2424 | extracted helper keeps the production owner readable\n"
        )
        live_body = (
            "## Product invariants affected\n\n"
            "- INV-CHAT-1\n\n"
            "Line-Count-Exception: backend/utils/conversations/process_conversation.py | "
            "2403 -> 2424 | extracted helper keeps the production owner readable\n"
        )
        metadata = type("M", (), {"body": live_body, "number": 11835})()
        resolved = resolve_main_push_body(
            commit,
            repository="BasedHardware/omi",
            token="test-token",
            loader=lambda *args, **kwargs: metadata,
        )
        self.assertEqual(resolved, live_body)
        self.assertNotIn("2403 ->\n", resolved)

    def test_main_push_body_keeps_commit_message_when_live_pr_body_is_empty(self) -> None:
        commit = "Cut the Windows app's idle volume (#11835)\n\nFailure-Class: FC-example\n"
        metadata = type("M", (), {"body": "  \n", "number": 11835})()

        self.assertEqual(
            resolve_main_push_body(
                commit,
                repository="BasedHardware/omi",
                token="test-token",
                loader=lambda *args, **kwargs: metadata,
            ),
            commit,
        )

    def test_main_push_body_keeps_commit_message_without_pr_number_or_token(self) -> None:
        commit = "direct push that forgot INV-CHAT-1\n"
        self.assertEqual(
            resolve_main_push_body(commit, repository="BasedHardware/omi", token=""),
            commit,
        )
        self.assertEqual(
            resolve_main_push_body(commit, repository="BasedHardware/omi", token="tok"),
            commit,
        )

    def test_main_push_body_falls_back_when_api_fails(self) -> None:
        commit = "Cut the Windows app's idle volume (#11835)\n"

        def loader(*args: object, **kwargs: object):
            raise RuntimeError("GitHub API returned HTTP 502 while reading PR #11835")

        self.assertEqual(
            resolve_main_push_body(
                commit,
                repository="BasedHardware/omi",
                token="test-token",
                loader=loader,
            ),
            commit,
        )

    def test_event_payload_loader_uses_top_level_pr_number(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            event_path = Path(tmp) / "event.json"
            event_path.write_text(
                json.dumps(
                    {
                        "number": 9847,
                        "pull_request": {
                            "body": "INV-MEM-1",
                            "updated_at": "2026-07-16T23:30:00Z",
                            "labels": [{"name": "no-changelog-needed"}],
                        },
                    }
                ),
                encoding="utf-8",
            )

            metadata = load_from_event_file(event_path, 9847)

        self.assertEqual(metadata.number, 9847)
        self.assertEqual(metadata.body, "INV-MEM-1")
        self.assertEqual(metadata.labels, ("no-changelog-needed",))

    def test_event_payload_loader_rejects_missing_pull_request(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            event_path = Path(tmp) / "event.json"
            event_path.write_text(json.dumps({"number": 9847}), encoding="utf-8")

            with self.assertRaisesRegex(RuntimeError, "pull_request"):
                load_from_event_file(event_path, 9847)

    def test_pr_metadata_uses_event_payload_only_after_transient_api_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            event_path = Path(tmp) / "event.json"
            event_path.write_text(
                json.dumps({"number": 9847, "pull_request": {"body": "current", "labels": []}}),
                encoding="utf-8",
            )
            warnings = io.StringIO()
            with patch.dict(os.environ, {"OMI_PR_BODY_FILE": ""}), patch(
                "pr_preflight.load_from_api", side_effect=TransientPRMetadataError("GitHub API unavailable")
            ), redirect_stderr(warnings):
                metadata = resolve_pr_metadata(REPO_ROOT, None, "BasedHardware/omi", 9847, event_path)

        self.assertIsNotNone(metadata)
        self.assertEqual(metadata.body, "current")
        self.assertIn("using the PR snapshot", warnings.getvalue())

    def test_pr_metadata_does_not_use_event_payload_after_permanent_api_failure(self) -> None:
        with patch.dict(os.environ, {"OMI_PR_BODY_FILE": ""}), patch(
            "pr_preflight.load_from_api", side_effect=RuntimeError("GitHub API returned HTTP 403")
        ):
            with self.assertRaisesRegex(RuntimeError, "HTTP 403"):
                resolve_pr_metadata(REPO_ROOT, None, "BasedHardware/omi", 9847, Path("event.json"))


class SelectionTests(unittest.TestCase):
    def test_captured_python_output_is_utf8_when_host_utf8_mode_is_disabled(self) -> None:
        env = os.environ.copy()
        env["PYTHONUTF8"] = "0"
        env.pop("PYTHONIOENCODING", None)

        with patch.dict(os.environ, env, clear=True):
            completed = run_python_capture(
                REPO_ROOT,
                "-c",
                "print('\\u8def\\u5f84\\U0001f680')",
            )

        self.assertEqual(completed.returncode, 0, completed.stdout)
        self.assertEqual(completed.stdout, "路径🚀\n")

    def test_current_branch_decodes_utf8_when_host_utf8_mode_is_disabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = os.environ.copy()
            env["PYTHONUTF8"] = "0"
            env.pop("PYTHONIOENCODING", None)
            for key in tuple(env):
                if key.startswith("GIT_"):
                    del env[key]
            subprocess.run(["git", "init", "-q", "-b", "分支-🚀", str(root)], check=True, env=env)

            with patch.dict(os.environ, env, clear=True):
                branch = current_branch(root)

        self.assertEqual(branch, "分支-🚀")

    def test_run_git_decodes_unicode_checkout_path_as_utf8(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "路径 checkout"
            root.mkdir()
            env = os.environ.copy()
            for key in tuple(env):
                if key.startswith("GIT_"):
                    del env[key]
            subprocess.run(["git", "init", "-q", str(root)], check=True, env=env)

            with patch.dict(os.environ, env, clear=True):
                resolved = run_git(root, "rev-parse", "--show-toplevel")

        self.assertEqual(Path(resolved).resolve(), root.resolve())

    def test_changed_files_disables_rename_detection_to_preserve_both_move_paths(self) -> None:
        root = Path("/repo")
        source = "desktop/macos/Desktop/Sources/FloatingControlBar/VoiceTurnStateMachine.swift"
        destination = "desktop/macos/Desktop/Sources/VoiceTurnDomain/VoiceTurnStateMachine.swift"
        with patch("pr_preflight.run_git", return_value=f"{source}\n{destination}\n") as run_git:
            self.assertEqual(changed_files(root, "base", "head"), [source, destination])

        run_git.assert_called_once_with(
            root,
            "diff",
            "--name-only",
            "--no-renames",
            "--diff-filter=ACMRTD",
            "base...head",
        )

    def test_local_diff_includes_staged_unstaged_untracked_and_both_rename_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ):
            for key in list(os.environ):
                if key.startswith("GIT_"):
                    del os.environ[key]
            root = Path(tmp)

            def git(*args: str) -> None:
                subprocess.run(
                    [
                        "git",
                        "-c",
                        "core.hooksPath=/dev/null",
                        "-c",
                        "commit.gpgsign=false",
                        "-c",
                        "user.name=Fixture",
                        "-c",
                        "user.email=fixture@example.com",
                        *args,
                    ],
                    cwd=root,
                    check=True,
                    capture_output=True,
                )

            git("init", "-q")
            for name in ("staged.txt", "unstaged.txt", "before.txt", "deleted.txt"):
                (root / name).write_text("baseline\n", encoding="utf-8")
            (root / ".gitignore").write_text("ignored.txt\n", encoding="utf-8")
            git("add", ".")
            git("commit", "-qm", "baseline")
            (root / "staged.txt").write_text("staged\n", encoding="utf-8")
            git("add", "staged.txt")
            (root / "unstaged.txt").write_text("unstaged\n", encoding="utf-8")
            (root / "new.txt").write_text("new\n", encoding="utf-8")
            (root / "ignored.txt").write_text("ignored\n", encoding="utf-8")
            (root / "deleted.txt").unlink()
            git("mv", "before.txt", "after.txt")
            self.assertEqual(
                changed_files(root, "HEAD", "HEAD", include_worktree=True),
                ["after.txt", "before.txt", "deleted.txt", "new.txt", "staged.txt", "unstaged.txt"],
            )
            self.assertEqual(changed_files(root, "HEAD", "HEAD"), [])
            self.assertEqual(changed_files(root, "HEAD", "HEAD~0", include_worktree=True), [])

    def test_metadata_selection_preserves_every_body_dependent_contract(self) -> None:
        # #12935 reran code tests for a description edit; the body needs four checks.
        names = {
            check.name
            for check in select_checks(
                ["backend/routers/example.py"],
                platform="linux",
                metadata_only=True,
            )
        }
        self.assertEqual(
            names,
            {
                "product-file-line-count-ratchet",
                "product-invariants",
                "failure-class-protocol",
                "failure-class-guard-artifact-ratchet",
                "company-metrics-guard",
                "prose-hold-guard",
            },
        )

    def test_manifest_edit_summary_uses_the_executors_entry_diff_filter(self) -> None:
        with patch("pr_preflight.manifest_changed_check_ids", return_value={"pr-preflight-contract-tests"}):
            names = {
                check.name
                for check in select_checks(
                    [".github/checks-manifest.yaml"],
                    platform="linux",
                    base="base",
                )
            }
        self.assertIn("pr-preflight-contract-tests", names)
        self.assertNotIn("backend-deploy-source-admission", names)

    def test_metadata_cli_forwards_scope_to_executor(self) -> None:
        from pr_preflight import main

        with patch("sys.argv", ["pr-preflight", "--metadata-only", "--root", str(REPO_ROOT)]), patch(
            "pr_preflight.run_git", return_value="base"
        ), patch("pr_preflight.changed_files", return_value=[]), patch(
            "pr_preflight.resolve_pr_metadata", return_value=None
        ), patch(
            "pr_preflight.current_branch", return_value="feature"
        ), patch(
            "pr_preflight.subprocess.run", return_value=Mock(returncode=0)
        ) as run:
            self.assertEqual(main(), 0)
        self.assertIn("--metadata-only", run.call_args.args[0])

    def test_stale_event_payload_base_widens_diff_scope_past_the_live_base(self) -> None:
        """Behavioral regression for FC-stale-event-payload-diff-base (#10758).

        Exercises the real changed_files() git seam end to end: a base SHA
        captured once (standing in for github.event.pull_request.base.sha) and
        never refreshed goes stale as the target branch keeps advancing, so a
        downstream merge-ref diff against it silently picks up unrelated
        commits. A live-resolved base ref does not.
        """
        # Disposable repo must not inherit the caller's git context: under a
        # pre-commit/pre-push hook, GIT_DIR points at the real checkout and its
        # commit-msg hook would reject these throwaway messages.
        git_isolation = ["-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false"]

        def run(*args: str, cwd: Path) -> None:
            subprocess.run(
                ["git", *git_isolation, *args],
                cwd=cwd,
                check=True,
                capture_output=True,
                text=True,
                encoding="utf-8",
            )

        def rev_parse(cwd: Path, ref: str = "HEAD") -> str:
            result = subprocess.run(
                ["git", *git_isolation, "rev-parse", ref],
                cwd=cwd,
                check=True,
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            return result.stdout.strip()

        def commit(cwd: Path, path: str, content: str, message: str) -> str:
            (cwd / path).write_text(content, encoding="utf-8")
            run("add", path, cwd=cwd)
            run("commit", "-q", "-m", message, cwd=cwd)
            return rev_parse(cwd)

        with patch.dict(os.environ):
            for key in list(os.environ):
                if key.startswith("GIT_"):
                    del os.environ[key]

            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                run("init", "-q", "-b", "main", cwd=root)
                run("config", "user.email", "test@example.com", cwd=root)
                run("config", "user.name", "Test", cwd=root)

                # The SHA a PR event payload would have captured at PR-open time.
                stale_base_sha = commit(root, "root.txt", "root", "root commit")

                run("checkout", "-q", "-b", "pr", cwd=root)
                commit(root, "pr_file.txt", "pr change", "touch pr_file.txt")
                run("checkout", "-q", "main", cwd=root)

                # main keeps moving after the PR branched. This is what makes
                # stale_base_sha stale: no event ever refreshes it past here.
                commit(root, "unrelated_file.txt", "v1", "unrelated main commit 1")
                commit(root, "unrelated_file.txt", "v2", "unrelated main commit 2")

                # GitHub's refs/pull/N/merge: the PR branch merged onto main's
                # *current* tip, on its own ref — main itself does not move.
                run("checkout", "-q", "-b", "merge_ref", "main", cwd=root)
                run("merge", "--no-ff", "-q", "-m", "merge pr into main", "pr", cwd=root)
                merge_sha = rev_parse(root)

                stale_diff = changed_files(root, stale_base_sha, merge_sha)
                # "main" stands in for a freshly fetched origin/<base_ref>: a
                # live ref, not a value captured once and carried across events.
                live_diff = changed_files(root, "main", merge_sha)

                self.assertEqual(sorted(live_diff), ["pr_file.txt"])
                self.assertEqual(sorted(stale_diff), ["pr_file.txt", "unrelated_file.txt"])


                if os.name != "nt":
                    workflow = yaml.safe_load((REPO_ROOT / ".github/workflows/pr-metadata.yml").read_text())
                    step = next(s["run"] for s in workflow["jobs"]["metadata-preflight"]["steps"]
                                if s["name"] == "Resolve live base for the metadata diff")
                    for scenario in ("current", "lookup_failed", "advanced"):
                        if scenario == "advanced":
                            run("checkout", "-q", "main", cwd=root)
                            commit(root, "pr_file.txt", "main edit", "main advances after merge ref")
                        tip = rev_parse(root, "main")
                        lookup = "return 1" if scenario == "lookup_failed" else "echo " + tip
                        shallow = "true" if scenario == "current" else "false"
                        with tempfile.TemporaryDirectory() as clone:
                            run("clone", "--no-local", "--depth=2", "--branch=merge_ref", str(root), clone, cwd=root)
                            checkout = Path(clone)
                            subprocess.run(
                                ["bash", "-ec", "gh() { " + lookup + "; }\n" + step],
                                cwd=checkout, check=True, capture_output=True,
                                env=dict(os.environ, BASE_REF="main", GITHUB_SHA=merge_sha, GITHUB_REPOSITORY="owner/repo"),
                            )
                            self.assertEqual(rev_parse(checkout, "origin/main"), tip)
                            self.assertEqual(changed_files(checkout, "origin/main", "HEAD"), live_diff)
                            self.assertEqual(rev_parse(checkout, "--is-shallow-repository"), shallow)

    def test_hygiene_remerges_a_stale_pr_merge_ref_onto_current_main(self) -> None:
        """#29304: GitHub tested the PR on a merge ref built on an hours-old main.

        Main had since gained #29301's stricter flag rule, so Hygiene passed and
        only the merge queue failed. Run the workflow's own re-merge step against
        a fixture: it must test the PR head on current main, keep a fresh merge
        ref, and fall back to the stale ref with a warning on a conflict.
        """
        workflow = (REPO_ROOT / ".github/workflows/repo-checks.yml").read_text(encoding="utf-8")
        hygiene_job = workflow.split("  hygiene:\n", 1)[1].split("\n  formatting:\n", 1)[0]
        step = hygiene_job.split("      - name: Re-merge a stale PR merge ref onto current main\n", 1)[1]
        self.assertLess(hygiene_job.index("Re-merge a stale PR"), hygiene_job.index("Run shared PR contract preflight"))
        script = "\n".join(
            line[10:] for line in step.split("        run: |\n", 1)[1].split("\n      - name:", 1)[0].splitlines()
        )
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1", BASE_REF="origin/main")

        def git(cwd: Path, *args: str) -> str:
            return subprocess.run(
                ["git", "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false",
                 "-c", "user.name=T", "-c", "user.email=t@example.com", *args],
                cwd=cwd, env=env, check=True, capture_output=True, text=True,
            ).stdout.strip()

        def commit(cwd: Path, path: str, content: str) -> str:
            (cwd / path).write_text(content, encoding="utf-8")
            git(cwd, "add", path)
            git(cwd, "commit", "-q", "-m", path)
            return git(cwd, "rev-parse", "HEAD")

        def fixture(root: Path, main_path: str) -> tuple[str, str]:
            git(root, "init", "-q", "-b", "main")
            commit(root, "flags.yaml", "base")
            git(root, "checkout", "-q", "-b", "pr")
            pr_head = commit(root, "flags.yaml", "pr row")
            git(root, "checkout", "-q", "--detach", "main")
            git(root, "merge", "-q", "--no-ff", "--no-edit", pr_head)
            stale = git(root, "rev-parse", "HEAD")
            git(root, "checkout", "-q", "main")
            git(root, "update-ref", "refs/remotes/origin/main", commit(root, main_path, "main moved"))
            git(root, "checkout", "-q", "--detach", stale)
            return pr_head, stale

        def remerge(root: Path, pr_head: str) -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                ["bash", "-euo", "pipefail", "-c", script], cwd=root, env={**env, "PR_HEAD": pr_head},
                check=True, capture_output=True, text=True,
            )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pr_head, stale = fixture(root, "check_rule.py")
            self.assertIn("checks run on a fresh merge", remerge(root, pr_head).stdout)
            self.assertEqual(git(root, "rev-parse", "HEAD^1"), git(root, "rev-parse", "origin/main"))
            self.assertEqual(git(root, "rev-parse", "HEAD^2"), pr_head)
            self.assertEqual((root / "check_rule.py").read_text(encoding="utf-8"), "main moved")
            self.assertEqual((root / "flags.yaml").read_text(encoding="utf-8"), "pr row")
            fresh = git(root, "rev-parse", "HEAD")
            self.assertIn("already contains origin/main", remerge(root, pr_head).stdout)
            self.assertEqual(git(root, "rev-parse", "HEAD"), fresh)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pr_head, stale = fixture(root, "flags.yaml")
            self.assertIn("conflicts with origin/main", remerge(root, pr_head).stdout)
            self.assertEqual(git(root, "rev-parse", "HEAD"), stale)
            self.assertEqual(git(root, "status", "--porcelain"), "")

    def test_changed_files_agrees_on_branch_head_and_both_merge_parent_orders(self) -> None:
        """make preflight / product-invariants consume this list.

        Two-dot `main HEAD` includes files unique to main on the branch head
        and drops them on GitHub's merge ref. Three-dot is parent-order
        invariant.
        """
        git_isolation = ["-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false"]

        def run(*args: str, cwd: Path) -> None:
            subprocess.run(
                ["git", *git_isolation, *args],
                cwd=cwd,
                check=True,
                capture_output=True,
                text=True,
                encoding="utf-8",
            )

        def rev_parse(cwd: Path, ref: str = "HEAD") -> str:
            result = subprocess.run(
                ["git", *git_isolation, "rev-parse", ref],
                cwd=cwd,
                check=True,
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            return result.stdout.strip()

        with patch.dict(os.environ):
            for key in list(os.environ):
                if key.startswith("GIT_"):
                    del os.environ[key]
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                run("init", "-q", "-b", "main", cwd=root)
                run("config", "user.email", "test@example.com", cwd=root)
                run("config", "user.name", "Test", cwd=root)
                (root / "root.txt").write_text("root", encoding="utf-8")
                run("add", "root.txt", cwd=root)
                run("commit", "-q", "-m", "root", cwd=root)

                run("checkout", "-q", "-b", "pr", cwd=root)
                (root / "pr_file.txt").write_text("pr", encoding="utf-8")
                run("add", "pr_file.txt", cwd=root)
                run("commit", "-q", "-m", "pr", cwd=root)
                pr_sha = rev_parse(root)

                run("checkout", "-q", "main", cwd=root)
                (root / "unrelated_file.txt").write_text("main", encoding="utf-8")
                run("add", "unrelated_file.txt", cwd=root)
                run("commit", "-q", "-m", "main advanced", cwd=root)
                main_sha = rev_parse(root)

                run("checkout", "-q", "--detach", pr_sha, cwd=root)
                run("merge", "--no-ff", "-q", "-m", "branch-first", main_sha, cwd=root)
                branch_first = rev_parse(root)
                run("checkout", "-q", "--detach", main_sha, cwd=root)
                run("merge", "--no-ff", "-q", "-m", "base-first", pr_sha, cwd=root)
                base_first = rev_parse(root)

                expected = ["pr_file.txt"]
                self.assertEqual(changed_files(root, "main", pr_sha), expected)
                self.assertEqual(changed_files(root, "main", branch_first), expected)
                self.assertEqual(changed_files(root, "main", base_first), expected)
                # Two-dot against the live main tip is the parent-order defect:
                # on the branch head it includes main's unique file.
                two_dot_branch = subprocess.run(
                    ["git", *git_isolation, "diff", "--name-only", main_sha, pr_sha],
                    cwd=root,
                    check=True,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                ).stdout.splitlines()
                self.assertIn("unrelated_file.txt", two_dot_branch)

    def test_make_preflight_resolves_pr_metadata_before_running_checks(self) -> None:
        result = subprocess.run(
            ["make", "-n", "preflight"],
            cwd=REPO_ROOT,
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("scripts/dev-harness/run-python.sh", result.stdout)
        self.assertIn(".github/scripts/pr_preflight.py --lane local --base origin/main", result.stdout)
        if os.name == "nt":
            self.assertIn("Git/mingw64/libexec/git-core/../../../bin/bash.exe", result.stdout.replace("\\", "/"))

    def test_9402_equivalent_diff_selects_invariants_changelog_and_e2e(self) -> None:
        checks = select_checks(
            [
                "desktop/macos/Desktop/Sources/Providers/ChatProvider.swift",
                "desktop/macos/agent/src/runtime/control-tools.ts",
            ],
            platform="macos",
        )
        names = {check.name for check in checks}
        self.assertIn("product-invariants", names)
        self.assertIn("desktop-changelog-entry", names)
        self.assertIn("desktop-e2e-flow-coverage", names)

    def test_docs_diff_keeps_contract_small(self) -> None:
        names = {check.name for check in select_checks(["docs/doc/developer/Contribution.mdx"])}
        self.assertEqual(
            names,
            {
                "check-manifest-contract",
                "diff-hygiene",
                "git-author-identity",
                "architecture-guardrails",
                "product-invariants",
                "failure-class-protocol",
                "failure-class-guard-artifact-ratchet",
                "company-metrics-guard",
                "prose-hold-guard",
                "pr-head-repo",
                "pr-file-overlap-guard",
                "desktop-changelog-data",
                "mobile-changelog-data",
                "deferred-work-markers",
                "lifecycle-headers",
                "version-prefixed-filenames",
                "docs-site-gate",
                "docs-volatile-facts",
            },
        )

    def test_9402_equivalent_fixture_fails_missing_invariants_and_flow_coverage(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            temp = Path(tmp)
            changed = temp / "changed.txt"
            body = temp / "body.md"
            changed.write_text(
                "desktop/macos/Desktop/Sources/Providers/ChatProvider.swift\n"
                "desktop/macos/Desktop/Sources/Providers/UncoveredRoutingSurface.swift\n"
                "desktop/macos/agent/src/runtime/control-tools.ts\n",
                encoding="utf-8",
            )
            body.write_text("## Product invariants affected\n\nnone\n", encoding="utf-8")
            invariant = subprocess.run(
                [
                    sys.executable,
                    ".github/scripts/check_product_invariants.py",
                    "--changed-files",
                    str(changed),
                    "--pr-body-file",
                    str(body),
                ],
                cwd=REPO_ROOT,
                check=False,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
            )
            coverage = subprocess.run(
                [
                    sys.executable,
                    "desktop/macos/scripts/check-e2e-flow-coverage.py",
                    "--strict",
                    "desktop/macos/Desktop/Sources/Providers/UncoveredRoutingSurface.swift",
                ],
                cwd=REPO_ROOT,
                check=False,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(invariant.returncode, 1, invariant.stdout)
            self.assertIn("INV-AUTH-1", invariant.stdout)
            self.assertIn("INV-CHAT-1", invariant.stdout)
            self.assertIn("INV-AGENT-*", invariant.stdout)
            self.assertEqual(coverage.returncode, 1, coverage.stdout)
            self.assertIn("UNCOVERED", coverage.stdout)

    def test_flow_coverage_discovers_unicode_checkout_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "路径 checkout"
            source = root / "desktop/macos/Desktop/Sources/Fixture.swift"
            source.parent.mkdir(parents=True)
            source.write_text("struct Fixture {}\n", encoding="utf-8")
            env = os.environ.copy()
            for key in tuple(env):
                if key.startswith("GIT_"):
                    del env[key]
            subprocess.run(["git", "init", "-q", str(root)], check=True, env=env)
            subprocess.run(["git", "-C", str(root), "add", "."], check=True, env=env)
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(root),
                    "-c",
                    "user.name=Omi Test",
                    "-c",
                    "user.email=omi-test@example.com",
                    "commit",
                    "-qm",
                    "fixture",
                ],
                check=True,
                env=env,
            )
            source.write_text("struct Fixture { let value = 1 }\n", encoding="utf-8")

            coverage = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "desktop/macos/scripts/check-e2e-flow-coverage.py"),
                    "--formatter-binary",
                    "none",
                    "--base",
                    "HEAD",
                    "--strict",
                ],
                cwd=root,
                env=env,
                check=False,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
            )

        self.assertEqual(coverage.returncode, 1, coverage.stdout)
        self.assertIn("UNCOVERED", coverage.stdout)

    def test_suggest_flag_prints_paste_ready_pr_metadata(self) -> None:
        result = subprocess.run(
            [
                sys.executable,
                ".github/scripts/pr_preflight.py",
                "--base",
                "HEAD",
                "--head",
                "HEAD",
                "--suggest",
            ],
            cwd=REPO_ROOT,
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("## Product invariants affected", result.stdout)
        self.assertIn("## Failure class (fixes)", result.stdout)
        self.assertIn("No `fix:` commits were detected", result.stdout)

    def test_failure_class_suggestion_keeps_classification_manual(self) -> None:
        output = format_failure_class_suggest(
            {
                "requires_declaration": True,
                "pr_body_patch": {"text": "Failure-Class: none\n"},
                "advisory_candidates": [
                    {
                        "id": "FC-malformed-doc-read",
                        "violated_contract": "Stored documents must be validated at the read boundary.",
                    }
                ],
            }
        )
        self.assertIn("Failure-Class: none", output)
        self.assertIn("does not infer a class from paths or diffs", output)
        self.assertIn("scripts/failure-class explain FC-<slug> --format json", output)
        self.assertIn("FC-malformed-doc-read", output)

    def test_failure_class_suggestion_tags_candidates_with_their_family(self) -> None:
        output = format_failure_class_suggest(
            {
                "requires_declaration": True,
                "pr_body_patch": {"text": "Failure-Class: none\n"},
                "advisory_candidates": [
                    {"id": "FC-a", "family": "write-fence", "violated_contract": "Late writers lose."},
                    {"id": "FC-b", "violated_contract": "No family field yet."},
                ],
            }
        )
        self.assertIn("- FC-a [write-fence]: Late writers lose.", output)
        self.assertIn("- FC-b: No family field yet.", output)

    def test_pr_body_file_env_is_honored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            temp = Path(tmp)
            body = temp / "body.md"
            body.write_text("## Product invariants affected\n\nnone\n", encoding="utf-8")
            env = {**os.environ, "OMI_PR_BODY_FILE": str(body)}
            # Empty diff vs itself: product-invariants should pass with any body.
            result = subprocess.run(
                [
                    sys.executable,
                    ".github/scripts/pr_preflight.py",
                    "--base",
                    "HEAD",
                    "--head",
                    "HEAD",
                ],
                cwd=REPO_ROOT,
                env=env,
                check=False,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
            )
            # This test isolates metadata-file selection. Other manifest-selected
            # repository guardrails may legitimately fail as global state evolves;
            # requiring a zero exit here made the metadata contract time-dependent.
            self.assertIn(str(body.resolve()), result.stdout)
            self.assertNotIn("No PR metadata file is available", result.stdout)

    def test_pr_metadata_routes_metadata_events_to_the_narrow_preflight(self) -> None:
        """Body and label edits run metadata checks without restarting Repo Checks."""
        workflow = (REPO_ROOT / ".github/workflows/repo-checks.yml").read_text(encoding="utf-8")
        metadata_workflow = (REPO_ROOT / ".github/workflows/pr-metadata.yml").read_text(encoding="utf-8")
        metadata_job = metadata_workflow.split("  metadata-preflight:\n", 1)[1]
        duplicate_job = metadata_workflow.split("  duplicate-pr:\n", 1)[1].split("\n  metadata-preflight:\n", 1)[0]
        hygiene_job = workflow.split("  hygiene:\n", 1)[1].split("\n  formatting:\n", 1)[0]

        for event in ("edited", "labeled", "unlabeled"):
            self.assertIn(event, metadata_workflow.split("jobs:", 1)[0])
            self.assertNotIn(event, workflow.split("jobs:", 1)[0])
        self.assertIn("scripts/pr-preflight", metadata_job)
        # Static tripwire only: confirms the workflow text wires --base to the
        # live ref rather than the stale event-payload SHA. It does not exercise
        # changed_files() itself — see
        # test_stale_event_payload_base_widens_diff_scope_past_the_live_base for
        # the behavioral regression backing FC-stale-event-payload-diff-base.
        self.assertNotIn("github.event.pull_request.base.sha", metadata_job)
        self.assertIn('--base "origin/${{ github.base_ref }}"', metadata_job)
        self.assertIn("scripts/pr-preflight --metadata-only", metadata_job)
        self.assertIn('git/ref/heads/$BASE_REF" --jq .object.sha', metadata_job)
        self.assertIn('git merge-base --is-ancestor "$base" HEAD', metadata_job)
        self.assertIn("--unshallow", metadata_job)
        self.assertNotIn("--metadata-only", hygiene_job)
        # SCA-8741: the duplicate-PR verdict is a function of the editable PR
        # body, so it belongs to the lane a body edit re-runs. In Repo Checks it
        # could only be cleared by a manual job re-run, which PR #28188 and
        # #28291 both needed after declaring ISSUE_PR_SPLIT. It must also run on
        # every pushed SHA, or a duplicate could clear itself by pushing.
        self.assertIn("check_issue_pr_duplicates.py", duplicate_job)
        self.assertNotIn("check_issue_pr_duplicates.py", hygiene_job)
        self.assertIn("github.event.pull_request.draft == false", duplicate_job)
        for event in ("opened", "synchronize", "reopened", "ready_for_review"):
            self.assertIn(event, metadata_workflow.split("jobs:", 1)[0])
        # The preflight job stays on metadata actions only.
        self.assertIn(
            "contains(fromJSON('[\"edited\", \"labeled\", \"unlabeled\"]'), github.event.action)",
            metadata_workflow.split("  metadata-preflight:\n", 1)[1].split("    steps:", 1)[0],
        )
        # Repo Checks itself excludes metadata actions at the workflow trigger,
        # so its legacy job-level action guard is inert and cannot rerun here.
        self.assertIn("types: [opened, synchronize, reopened, ready_for_review]", workflow.split("jobs:", 1)[0])
        # #12935: metadata checks took 0.70s; code checks consumed the remaining
        # 140s. Only Hygiene needs the code suites' dependency toolchains.
        for tool in ("astral-sh/setup-uv@", "actions/setup-java@", "oven-sh/setup-bun@"):
            self.assertNotIn(tool, metadata_job)
            self.assertIn(tool, hygiene_job)
        self.assertIn("java-version: '21'", hygiene_job)
        self.assertLess(
            hygiene_job.index("Set up Java for manifest-selected Firestore checks"),
            hygiene_job.index("Run shared PR contract preflight"),
        )

    def test_pr_metadata_shallow_checkout_retries_through_a_github_outage(self) -> None:
        """SCA-10312: PR Metadata run 50375820842 attempt 1 died in its full-history checkout.

        The fetch failed with `RPC failed; curl 56 GnuTLS recv error (-110)`
        and `fatal: protocol error: bad pack header`, then two connect
        failures, while attempt 2 of the same commit passed. actions/checkout's
        three built-in attempts span only ~40s, and the fetch-depth 0 checkout
        had no recovery step, so a brief github.com outage redded a clean
        commit. Recovery must restore the same depth as checkout before
        the live merge-base comparison and its full-history fallback.
        """
        text = (REPO_ROOT / ".github/workflows/pr-metadata.yml").read_text(encoding="utf-8")
        self.assertEqual(pr_metadata_checkout_recovery_gaps(text), [])
        for tamper, replacement in (
            ("continue-on-error: true", "continue-on-error: false"),
            ("if: steps.checkout.outcome == 'failure'", "if: success()"),
            ("fetch-depth: 2", "fetch-depth: 1"),
            (" --filter=blob:none", ""),
            ("TARGET_SHA: ${{ github.sha }}", "TARGET_SHA: ${{ github.ref }}"),
            (
                "retry_deadline=$(( SECONDS + 480 ))",
                "retry_deadline=$(( SECONDS + 60 ))",
            ),
            ("while :; do", "for attempt in 1 2 3; do"),
            ("sleep_for=$(( remaining / 2 ))", "sleep_for=$remaining"),
            ("git checkout --progress --force", "git checkout"),
            ("git diff --quiet HEAD --", "true"),
            ("exit 1", "exit 0"),
        ):
            self.assertIn(tamper, text)
            self.assertTrue(
                pr_metadata_checkout_recovery_gaps(text.replace(tamper, replacement)),
                tamper,
            )

    def test_issue_sync_action_is_pinned(self) -> None:
        workflow = (REPO_ROOT / ".github/workflows/main.yml").read_text(encoding="utf-8")

        self.assertIn("paritytech/github-issue-sync@34a24348bf2f2a73924e322f43d6132e0c276b5f", workflow)
        self.assertNotIn("paritytech/github-issue-sync@master", workflow)

    def test_standard_actions_no_longer_use_node_20_majors(self) -> None:
        deprecated_references = (
            "actions/checkout@v3",
            "actions/checkout@v4",
            "actions/setup-python@v5",
            "actions/setup-node@v3",
            "actions/setup-node@v4",
            "actions/cache@v4",
            "actions/cache/restore@v4",
            "actions/cache/save@v4",
            "actions/upload-artifact@v4",
            "actions/download-artifact@v4",
            "actions/github-script@v6",
            "actions/github-script@v7",
            "actions/create-github-app-token@v1",
            "actions/configure-pages@v3",
            "actions/deploy-pages@v4",
            "actions/upload-pages-artifact@v3",
            "actions/setup-dotnet@v4",
            "google-github-actions/auth@v2",
            "google-github-actions/setup-gcloud@v2",
            "google-github-actions/get-gke-credentials@v2",
            "google-github-actions/deploy-cloudrun@v2",
            "docker/build-push-action@v6",
            "docker/setup-buildx-action@v3",
            "azure/setup-helm@v3",
            "gradle/actions/setup-gradle@v4",
            "pnpm/action-setup@v4",
            "opentofu/setup-opentofu@v1",
            "peter-evans/create-pull-request@v5",
            "astral-sh/setup-uv@37802adc94f370d6bfd71619e3f0bf239e1f3b78",
        )
        workflow_files = (*REPO_ROOT.glob(".github/workflows/*.yml"), *REPO_ROOT.glob(".github/actions/*/action.yml"))

        for path in workflow_files:
            text = path.read_text(encoding="utf-8")
            for reference in deprecated_references:
                self.assertNotIn(reference, text, f"{path}: update {reference} to a non-Node-20 action")


    def test_setup_uv_pin_keeps_version_resolution_offline(self) -> None:
        """Every install must resolve the exact version without a network call.

        setup-uv 7.5 replaced its bundled version manifest with the online
        astral-sh/versions manifest ("Use astral-sh/versions as primary version
        provider"), and it fetches that manifest for exact-version pins too,
        with one 5-second attempt and no retry. A single failed fetch hard-failed
        Backend Checks (Static Contracts, run 46847538971) and the OpenAPI
        contract job (run 45882901728). 7.4 is the last release that resolves an
        exact version from the manifest bundled in the action itself, so every
        use stays on that commit, and every step pins the version the backend
        image runs — a step without `version` resolves "latest" over the wire.
        """
        pinned = "astral-sh/setup-uv@6ee6290f1cbc4156c0bdd66691b2c144ef8df19a"
        dockerfile = (REPO_ROOT / "backend/Dockerfile").read_text(encoding="utf-8")
        uv_version = re.search(r"^ARG UV_VERSION=(\S+)$", dockerfile, re.MULTILINE).group(1)
        manifests = (*REPO_ROOT.glob(".github/workflows/*.yml"), *REPO_ROOT.glob(".github/actions/*/action.y*ml"))
        for path in manifests:
            lines = path.read_text(encoding="utf-8").splitlines()
            for index, line in enumerate(lines):
                if "astral-sh/setup-uv@" not in line:
                    continue
                reference = "astral-sh/setup-uv@" + line.split("astral-sh/setup-uv@", 1)[1].split()[0].strip("\"'")
                self.assertEqual(
                    reference,
                    pinned,
                    f"{path}: setup-uv must stay on the v7.4 pin that resolves exact versions offline",
                )
                uses_indent = len(line) - len(line.lstrip())
                step: list[str] = []
                for following in lines[index + 1 :]:
                    stripped = following.lstrip()
                    indent = len(following) - len(stripped)
                    if stripped and (indent < uses_indent or (indent == uses_indent and stripped.startswith("- "))):
                        break
                    step.append(following)
                self.assertIn(
                    f'version: "{uv_version}"',
                    "\n".join(step),
                    f"{path}: the uv step must pin backend/Dockerfile's UV_VERSION ({uv_version})",
                )


class SingleFlightTests(unittest.TestCase):
    def run_runner(
        self,
        state_root: Path,
        command: list[str],
        *,
        extra_env: dict[str, str] | None = None,
        stdout_file: TextIO | None = None,
    ) -> subprocess.Popen[str]:
        env = {**os.environ, "OMI_PREFLIGHT_STATE_DIR": str(state_root)}
        if extra_env:
            env.update(extra_env)
        return subprocess.Popen(
            [sys.executable, str(RUNNER), "--name", "test", "--", *command],
            cwd=REPO_ROOT,
            env=env,
            stdin=subprocess.PIPE,
            stdout=stdout_file if stdout_file is not None else subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
        )

    def wait_for_lock(self, state_root: Path) -> None:
        lock = state_root / "test" / "lock" / "owner.json"
        # The runner fingerprints before acquiring, and the fingerprint runs
        # `git rev-parse HEAD` — seconds, not milliseconds, on a host with a
        # contended object store. Keep the deadline generous so slow hosts are
        # not misread as a missing lock.
        deadline = time.monotonic() + 30
        while not lock.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertTrue(lock.exists(), "runner did not acquire its lock")

    def wait_for_join(self, process: subprocess.Popen[str], log: Path) -> None:
        # The second runner reaches the lock only after its own fingerprint
        # (again `git rev-parse HEAD`). Releasing the hold before the join is
        # observed lets the first child finish and release the lock first, so
        # the second acquires freshly and re-runs the command — the double
        # execution this test exists to catch, but as a host-timing artifact.
        # Wait for the join line instead of sleeping a fixed interval.
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            try:
                output = log.read_text(encoding="utf-8", errors="replace")
            except FileNotFoundError:
                output = ""
            if "Joining identical preflight" in output:
                return
            if process.poll() is not None:
                self.fail(f"second runner exited before joining; output:\n{output}")
            time.sleep(0.05)
        self.fail(f"second runner did not report joining within 30s; output:\n{output}")

    @unittest.skipUnless(os.name == "nt", "Windows-only")
    def test_process_liveness_check_does_not_send_windows_ctrl_c(self) -> None:
        with patch.object(os, "kill", side_effect=AssertionError("must not signal")):
            self.assertTrue(preflight_runner.process_exists(os.getpid()))
            self.assertFalse(preflight_runner.process_exists(0x7FFFFFFF))

    def test_pr_body_content_participates_in_singleflight_fingerprint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            body = Path(tmp) / "body.md"
            body.write_text("first", encoding="utf-8")
            with patch.dict(os.environ, {"OMI_PR_BODY_FILE": str(body)}):
                first = preflight_runner.fingerprint(REPO_ROOT, ["check"], "")
                body.write_text("second", encoding="utf-8")
                second = preflight_runner.fingerprint(REPO_ROOT, ["check"], "")
        self.assertNotEqual(first, second)

    def test_identical_processes_join_and_execute_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            temp = Path(tmp)
            counter = temp / "counter"
            hold = temp / "hold"
            hold.write_text("1", encoding="utf-8")
            script = (
                "from pathlib import Path\n"
                "import time\n"
                f"p = Path({str(counter)!r})\n"
                f"hold = Path({str(hold)!r})\n"
                "p.write_text(p.read_text() + 'x' if p.exists() else 'x')\n"
                "print('==> focused-tests', flush=True)\n"
                "deadline = time.monotonic() + 30\n"
                "while hold.exists() and time.monotonic() < deadline:\n"
                "    time.sleep(0.02)\n"
            )
            command = [sys.executable, "-c", script]
            first = self.run_runner(temp, command)
            assert first.stdin is not None
            first.stdin.write("same\n")
            first.stdin.close()
            self.wait_for_lock(temp)
            second_log = temp / "second.log"
            with second_log.open("w", encoding="utf-8") as second_output_file:
                second = self.run_runner(temp, command, stdout_file=second_output_file)
                assert second.stdin is not None
                second.stdin.write("same\n")
                second.stdin.close()
                self.wait_for_join(second, second_log)
                hold.unlink(missing_ok=True)
                first_output = first.stdout.read() if first.stdout else ""
                self.assertEqual(first.wait(), 0, first_output)
                self.assertEqual(second.wait(), 0)
            if first.stdout:
                first.stdout.close()
            second_output = second_log.read_text(encoding="utf-8")
            self.assertEqual(counter.read_text(), "x")
            self.assertIn("Joining identical preflight", second_output)
            status = json.loads((temp / "test" / "status.json").read_text())
            self.assertEqual(status["phase"], "passed")
            self.assertTrue((temp / "test" / "preflight.log").exists())

    def _hold_command(self, hold: Path) -> list[str]:
        # A short sleep races the second runner on a loaded host: the first
        # child can exit before the overlap is observed, so the second starts
        # cleanly and the test expects 75 but gets 0. Hold a file instead.
        script = (
            "from pathlib import Path\n"
            "import time\n"
            f"hold = Path({str(hold)!r})\n"
            "print('==> slow', flush=True)\n"
            "deadline = time.monotonic() + 10\n"
            "while hold.exists() and time.monotonic() < deadline:\n"
            "    time.sleep(0.02)\n"
        )
        return [sys.executable, "-c", script]

    def test_different_input_is_rejected_while_active(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            temp = Path(tmp)
            hold = temp / "hold"
            hold.write_text("1", encoding="utf-8")
            command = self._hold_command(hold)
            first = self.run_runner(temp, command)
            assert first.stdin is not None
            first.stdin.write("first\n")
            first.stdin.close()
            self.wait_for_lock(temp)
            second = self.run_runner(temp, command)
            assert second.stdin is not None
            second.stdin.write("second\n")
            second.stdin.close()
            second_output = second.stdout.read() if second.stdout else ""
            self.assertEqual(second.wait(), 75, second_output)
            if second.stdout:
                second.stdout.close()
            self.assertIn("already running different input", second_output)
            hold.unlink(missing_ok=True)
            if first.stdout:
                first.stdout.read()
                first.stdout.close()
            self.assertEqual(first.wait(), 0)

    def test_failure_reports_exit_status_and_last_phase(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            temp = Path(tmp)
            command = [sys.executable, "-c", "print('==> deliberate-failure', flush=True); raise SystemExit(17)"]
            process = self.run_runner(temp, command)
            assert process.stdin is not None
            process.stdin.close()
            output = process.stdout.read() if process.stdout else ""
            self.assertEqual(process.wait(), 17, output)
            if process.stdout:
                process.stdout.close()
            self.assertIn("child exited with status 17", output)
            self.assertIn("phase=deliberate-failure", output)
            result = json.loads((temp / "test" / "result.json").read_text())
            self.assertEqual(result["exit_code"], 17)
            self.assertEqual(result["last_phase"], "deliberate-failure")
            self.assertIsNone(result["received_signal"])

    def test_different_pre_push_environment_is_not_joined(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            temp = Path(tmp)
            hold = temp / "hold"
            hold.write_text("1", encoding="utf-8")
            command = self._hold_command(hold)
            first = self.run_runner(temp, command, extra_env={"PRE_PUSH_SKIP_ACTIONLINT": "1"})
            assert first.stdin is not None
            first.stdin.close()
            self.wait_for_lock(temp)
            second = self.run_runner(temp, command, extra_env={"PRE_PUSH_SKIP_ACTIONLINT": "0"})
            assert second.stdin is not None
            second.stdin.close()
            second_output = second.stdout.read() if second.stdout else ""
            self.assertEqual(second.wait(), 75, second_output)
            self.assertIn("already running different input", second_output)
            if second.stdout:
                second.stdout.close()
            hold.unlink(missing_ok=True)
            if first.stdout:
                first.stdout.read()
                first.stdout.close()
            self.assertEqual(first.wait(), 0)


class SignalPortabilityTests(unittest.TestCase):
    """The single-flight wrapper must start on hosts without POSIX signal APIs.

    Windows Python defines neither ``signal.SIGHUP`` nor ``os.killpg``. Building the
    handler map from a hard-coded tuple containing SIGHUP raised AttributeError inside
    ``run_owned()``, so every ``git push`` failed before the pre-push checks began.
    These exercise the selection/forwarding seams directly — no real signal is sent.
    """

    def test_forwardable_signals_omits_signals_absent_on_host(self) -> None:
        had_sighup = hasattr(signal, "SIGHUP")
        original = getattr(signal, "SIGHUP", None)
        try:
            if had_sighup:
                delattr(signal, "SIGHUP")  # simulate Windows
            selected = preflight_runner.forwardable_signals()
        finally:
            if had_sighup:
                signal.SIGHUP = original
        self.assertIn(signal.SIGINT, selected)
        self.assertIn(signal.SIGTERM, selected)
        self.assertTrue(all(signum is not None for signum in selected))

    @unittest.skipUnless(hasattr(signal, "SIGHUP"), "POSIX-only")
    def test_forwardable_signals_includes_sighup_on_posix(self) -> None:
        self.assertIn(signal.SIGHUP, preflight_runner.forwardable_signals())

    @unittest.skipUnless(hasattr(os, "killpg"), "POSIX-only")
    def test_forwards_to_process_group_when_available(self) -> None:
        child = Mock(pid=4321)
        with patch.object(os, "killpg") as killpg:
            preflight_runner.signal_child(child, signal.SIGTERM)
        killpg.assert_called_once_with(4321, signal.SIGTERM)
        child.send_signal.assert_not_called()

    def test_forwards_via_send_signal_when_process_groups_unavailable(self) -> None:
        child = Mock(pid=4321)
        had_killpg = hasattr(os, "killpg")
        original = getattr(os, "killpg", None)
        try:
            if had_killpg:
                delattr(os, "killpg")  # simulate Windows
            preflight_runner.signal_child(child, signal.SIGTERM)
        finally:
            if had_killpg:
                os.killpg = original
        child.send_signal.assert_called_once_with(signal.SIGTERM)

    def test_windows_job_terminates_child_process_tree(self) -> None:
        child = Mock(pid=4321)
        windows_job = Mock()
        windows_job.terminate.return_value = True
        preflight_runner.signal_child(child, signal.SIGINT, windows_job=windows_job)
        windows_job.terminate.assert_called_once_with()
        child.send_signal.assert_not_called()

    def test_windows_unsupported_signal_does_not_abort_runner(self) -> None:
        child = Mock(pid=4321)
        child.send_signal.side_effect = ValueError("unsupported")
        with patch.object(os, "killpg", None, create=True):
            preflight_runner.signal_child(child, signal.SIGINT)

    def test_forwarding_swallows_dead_child(self) -> None:
        child = Mock(pid=4321)
        with patch.object(os, "killpg", side_effect=ProcessLookupError, create=True):
            preflight_runner.signal_child(child, signal.SIGTERM)  # must not raise


if __name__ == "__main__":
    unittest.main()
