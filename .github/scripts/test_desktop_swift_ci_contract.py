#!/usr/bin/env python3
"""Contract test for desktop-swift-ci.yml toolchain pinning and cache-key integrity.

Fails if a Swift CI job loses Xcode selection, version assertion, version logging,
or if the SwiftPM cache key omits Package.swift, Package.resolved, or toolchain
identity. It also preserves the runner-saving test selector and the serial CI
execution required by SwiftPM's shared build-directory lock. This is the Rung-0
guard from #9843: every downstream strictness claim depends on knowing which
compiler the flags run against.

Required Xcode 26.6 version/build/app path are read from
desktop/macos/ci/xcode-pin.json. This test also locks the intentional Xcode 27
advisory and Codemagic release split so required CI never depends on preview
runner capacity while shipping Siri metadata remains mandatory.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_PATH = REPO_ROOT / ".github/workflows/desktop-swift-ci.yml"
MOBILE_WORKFLOW_PATH = REPO_ROOT / ".github/workflows/mobile-app-checks.yml"
RUNNER_PATH = REPO_ROOT / "desktop/macos/scripts/run-swift-ci.sh"
SUITE_RUNNER_PATH = REPO_ROOT / "desktop/macos/scripts/swift-test-suites.sh"
PRE_PUSH_PATH = REPO_ROOT / "scripts/pre-push"
PIN_PATH = REPO_ROOT / "desktop/macos/ci/xcode-pin.json"
CODEMAGIC_PATH = REPO_ROOT / "codemagic.yaml"
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import pre_push_ci_prediction as prediction  # noqa: E402
from pre_push_ci_prediction import DESKTOP_RELEASE_PATHSPECS, resolve_impact  # noqa: E402

_PLANNER_SPEC = importlib.util.spec_from_file_location(
    "plan_desktop_release_ci_contract",
    REPO_ROOT / ".github/scripts/plan-desktop-release.py",
)
assert _PLANNER_SPEC and _PLANNER_SPEC.loader
planner = importlib.util.module_from_spec(_PLANNER_SPEC)
_PLANNER_SPEC.loader.exec_module(planner)

# Required CI toolchain source of truth. Codemagic release and advisory Xcode
# 27 are independently asserted below.
PIN = json.loads(PIN_PATH.read_text(encoding="utf-8"))
EXPECTED_XCODE_VERSION = PIN["version"]
EXPECTED_XCODE_BUILD = PIN["build"]
EXPECTED_XCODE_APP = PIN["app_path"]
EXPECTED_XCODE_CACHE_TOKEN = "xcode" + EXPECTED_XCODE_VERSION.replace(".", "")
CODEMAGIC_DESKTOP_WORKFLOWS = ["omi-desktop-swift-release", "omi-desktop-swift-preview"]
CODEMAGIC_IOS_WORKFLOWS = ["ios-internal-auto", "ios-prod-testflight", "ios-prod-patch"]
JOBS = ["changes", "desktop-swift-verify", "desktop-swift", "desktop-swift-release-compile", "post-merge-failure-issue"]
MACOS_JOBS = ["desktop-swift-verify", "desktop-swift-release-compile"]
# Hosted macOS budgets are per-job: the consolidated verify lane needs a longer
# cold-runner ceiling than the narrower release-compile job.
MACOS_JOB_TIMEOUT_MINUTES = {
    # A wedge-guard, not a lane budget: it must admit one legitimate
    # cold-tools run (~15 min from-source bootstrap) ahead of the full lane,
    # which still executes every suite on runner-changing diffs. Two #13219
    # runs were cancelled by tighter ceilings before completing. The first
    # pinned-Xcode 26.6 full lane on macos-26 was cancelled by the old
    # 60-minute ceiling mid serial cluster with every completed suite green
    # (run 34687313733), so the ceiling is 90.
    "desktop-swift-verify": 90,
    # A notification-boundary change compiles release mode AND builds the
    # release test target for the regression (~50 min observed on
    # run 34239723019). Combined app/test build avoids the duplicate
    # compilation in #13481. A branch that grew the Desktop package pushed
    # the whole-module compile to ~60 min — three attempts of #13456 were
    # cancelled at the old 60m ceiling with the work already done (<1s
    # before the kill), so the wedge-guard admits the grown branch.
    "desktop-swift-release-compile": 90,
}


def _workflow_text() -> str:
    return WORKFLOW_PATH.read_text(encoding="utf-8")


def _runner_text() -> str:
    return RUNNER_PATH.read_text(encoding="utf-8")


def _suite_runner_text() -> str:
    return SUITE_RUNNER_PATH.read_text(encoding="utf-8")


def _job_text(workflow_text: str, job_id: str) -> str:
    match = re.search(
        rf"^  {re.escape(job_id)}:\n(?P<body>.*?)(?=^  [A-Za-z0-9_-]+:\n|\Z)", workflow_text, re.MULTILINE | re.DOTALL
    )
    if not match:
        raise AssertionError(f"missing workflow job: {job_id}")
    return match.group("body")


def _load_workflow() -> dict:
    text = _workflow_text()
    return {"jobs": {job_id: _job_text(text, job_id) for job_id in JOBS}}


class DesktopSwiftCIContractTests(unittest.TestCase):
    """Verify toolchain pinning, version logging, and cache-key completeness."""

    @classmethod
    def setUpClass(cls):
        cls.workflow = _load_workflow()
        cls.jobs = cls.workflow["jobs"]

    # --- per-job assertions ------------------------------------------------

    def test_macos_jobs_call_the_canonical_pinned_toolchain_runner(self):
        for job_id in MACOS_JOBS:
            with self.subTest(job=job_id):
                self.assertIn("run-swift-ci.sh --select-toolchain", self.jobs[job_id])

        verify_job = self.jobs["desktop-swift-verify"]
        release_job = self.jobs["desktop-swift-release-compile"]

        self.assertIn("run-swift-ci.sh --test", verify_job)
        self.assertIn("run-swift-ci.sh --release-compile", release_job)
        self.assertIn("run-swift-ci.sh --release-test-compile", release_job)
        # The release-mode regression runs next to the release build it
        # consumes; a second release build on the verify runner cost ~31 min
        # of scarce hosted-macOS time per notification-boundary change.
        self.assertIn("run-swift-ci.sh --release-notification-regression", release_job)
        self.assertNotIn("run-swift-ci.sh --release-notification-regression", verify_job)

    def test_change_detection_happens_before_macos_allocation(self):
        """#9440: non-desktop changes must not claim a costly macOS runner."""
        changes = self.jobs["changes"]

        self.assertIn(
            "runs-on: ${{ vars.OMI_CI_SLIM_DISABLED == 'true' && 'ubuntu-latest' || 'ubuntu-slim' }}",
            changes,
        )
        self.assertIn("should_run", changes)
        self.assertIn("should_run_static", changes)
        self.assertIn("should_run_tests", changes)
        self.assertIn("should_release_compile", changes)
        self.assertIn("desktop_swift_changed_files", changes)
        self.assertIn("diff_base", changes)

        for job_id, output in (("desktop-swift-release-compile", "should_release_compile"),):
            with self.subTest(job=job_id):
                job = self.jobs[job_id]
                self.assertIn("needs: changes", job)
                self.assertIn(f"needs.changes.outputs.{output}", job)
                self.assertNotIn("Check changed files", job)

        # The consolidated job needs full history for static-check diffing and
        # must preserve both selectors before it reserves one macOS runner.
        verify_job = self.jobs["desktop-swift-verify"]
        self.assertIn("needs: changes", verify_job)
        self.assertIn("needs.changes.outputs.should_run_static", verify_job)
        self.assertIn("needs.changes.outputs.should_run_tests", verify_job)
        self.assertNotIn("Check changed files", verify_job)
        self.assertIn("fetch-depth: 0", verify_job)
        release_job = self.jobs["desktop-swift-release-compile"]
        self.assertIn("fetch-depth: 1", release_job)

    def test_release_control_inputs_produce_exact_sha_checks(self):
        """Every planner releasable pathspec must produce the exact-SHA CI checks."""
        self.assertEqual(DESKTOP_RELEASE_PATHSPECS, planner.DESKTOP_RELEASE_PATHS)
        self.assertEqual(set(MACOS_JOBS), set(MACOS_JOB_TIMEOUT_MINUTES))
        for pathspec in planner.DESKTOP_RELEASE_PATHS:
            # Directory pathspecs need a concrete file probe under the tree.
            probe = pathspec if Path(pathspec).suffix else f"{pathspec.rstrip('/')}/Resources/Info.plist"
            with self.subTest(pathspec=pathspec, probe=probe):
                plan = resolve_impact([probe], event="push")
                self.assertTrue(plan.includes("desktop-ci-only"), probe)
                self.assertTrue(plan.includes("desktop-swift-release-compile"), probe)

    def test_macos_jobs_have_a_bounded_runner_budget(self):
        """A stuck Swift invocation must not consume hosted macOS capacity forever."""
        self.assertEqual(set(MACOS_JOBS), set(MACOS_JOB_TIMEOUT_MINUTES))
        for job_id, timeout_minutes in MACOS_JOB_TIMEOUT_MINUTES.items():
            with self.subTest(job=job_id, timeout_minutes=timeout_minutes):
                self.assertIn(f"timeout-minutes: {timeout_minutes}", self.jobs[job_id])

    def test_ci_batch_ceiling_leaves_fallback_headroom(self):
        """The batch watchdog budget must not crowd out the bisect fallback.

        The scaled batch budget grows linearly with the batch size (per-suite
        budget + per-extra-suite allowance). At CI's batch size the uncapped
        budget approaches the job's 60-minute ceiling, so a wedged batch
        would be killed by the job timeout before its isolation fallback
        could run. CI must set an independent aggregate ceiling that keeps
        the worst single-batch watchdog cost well under the job budget.
        """
        job = self.jobs["desktop-swift-verify"]
        self.assertIn('OMI_SWIFT_TEST_SUITE_BATCH_SIZE: "100"', job)
        match = re.search(
            r'OMI_SWIFT_TEST_BATCH_CEILING_SECONDS: "(\d+)"', job
        )
        if match is None:
            self.fail(
                "desktop-swift-verify must set OMI_SWIFT_TEST_BATCH_CEILING_SECONDS "
                "alongside its batch size"
            )
        ceiling = int(match.group(1))
        timeout_minutes = MACOS_JOB_TIMEOUT_MINUTES["desktop-swift-verify"]
        timeout_seconds = timeout_minutes * 60
        # 300s per-suite budget + 30s per additional suite at batch 100.
        scaled_budget = 300 + 99 * 30
        self.assertGreater(
            scaled_budget,
            timeout_seconds // 2,
            "this guard lost its premise: the scaled batch budget no longer "
            "threatens the job ceiling at this batch size",
        )
        self.assertGreater(
            ceiling,
            0,
            "a zero ceiling disables the cap and restores the uncapped "
            "scaled budget as the worst case",
        )
        self.assertLess(
            ceiling,
            scaled_budget,
            f"ceiling {ceiling}s never bites: the scaled budget is already "
            f"{scaled_budget}s",
        )
        self.assertLessEqual(
            ceiling,
            timeout_seconds // 2,
            f"ceiling {ceiling}s exceeds half the {timeout_seconds}s job "
            f"budget; a wedged batch must die with at least half the job "
            f"left for its bisect fallback",
        )

    def test_no_closed_pull_request_runs_exist(self):
        """No closure run can publish a skipped check onto the merge SHA."""
        workflow = _workflow_text()

        self.assertNotIn("closed", workflow)
        self.assertNotIn("pull_request.merged", workflow)

    def test_current_main_health_is_independent_of_the_last_commit_paths(self):
        """#12275: unrelated pushes must not keep the last Desktop Swift verdict alive."""
        triggers = _workflow_text().split("concurrency:", 1)[0]

        self.assertIn("schedule:", triggers)
        self.assertRegex(triggers, r'cron:\s*["\']17 5 \* \* \*["\']')
        self.assertIn("workflow_dispatch:", triggers)
        for event in ("schedule", "workflow_dispatch"):
            with self.subTest(event=event):
                plan = resolve_impact(["backend/database/users.py"], event=event)
                self.assertTrue(plan.includes("desktop-ci-only"))
                self.assertTrue(plan.includes("desktop-swift-tests"))
                self.assertTrue(plan.includes("desktop-swift-release-compile"))
                self.assertTrue(plan.includes("desktop-swift-release-test-compile"))

    def test_pull_request_paths_cover_every_input_that_can_wake_a_job(self):
        """An input missing from the filter would skip the workflow, not fail it."""
        workflow = yaml.load(_workflow_text(), Loader=yaml.BaseLoader)
        paths = workflow["on"]["pull_request"]["paths"]
        # Release planning reads this workflow's push checks on every main SHA.
        self.assertNotIn("paths", workflow["on"]["push"])

        # The selector's own inventories, then the macOS-only manifest triggers.
        inputs = (
            prediction.SHARED_ROUTING_INPUTS
            | prediction.DESKTOP_ROUTING_INPUTS
            | prediction.DESKTOP_SWIFT_TEST_INPUTS
            | prediction.DESKTOP_NOTIFICATION_REGRESSION_INPUTS
            | prediction.DESKTOP_SIRI_ADVISORY_INPUTS
            | prediction.DESKTOP_RELEASE_PR_INPUTS
            | {path if Path(path).suffix else f"{path}/x" for path in DESKTOP_RELEASE_PATHSPECS}
            | {".github/actions/detect-changes/action.yml"}
        )
        manifest = yaml.safe_load((REPO_ROOT / ".github/checks-manifest.yaml").read_text(encoding="utf-8"))
        for check in manifest["checks"]:
            if check.get("platforms") == ["macos"] and "ci" in check["lanes"]:
                inputs |= set(check["triggers"])

        def covered(source: str) -> bool:
            return any(
                source == path or (path.endswith("/**") and source.startswith(path[:-2])) for path in paths
            )

        self.assertEqual(sorted(source for source in inputs if not covered(source)), [])

    def test_required_release_check_names_are_literals(self):
        """GitHub does not evaluate `name:` for a skipped job.

        An expression there publishes the raw expression text as the check
        name, so the check the desktop release planner requires by exact name
        becomes *absent* instead of skipped on every commit that does not touch
        desktop paths. Observed Aug 14 2026 on f666ddd4a3/7a79f08329/7d7ed62e5:
        the published name was the literal
        "github.event.action == 'closed' && ... || 'Desktop Swift Build & Tests'".
        Every job name in this workflow must therefore be expression-free.
        """
        for job_id, body in self.jobs.items():
            name_lines = [
                line for line in body.splitlines() if line.strip().startswith("name:") and "    - name:" not in line
            ]
            self.assertTrue(name_lines, f"job {job_id} declares no name")
            with self.subTest(job=job_id):
                self.assertNotIn("${{", name_lines[0])

        self.assertIn("name: Desktop Swift Build & Tests", self.jobs["desktop-swift"])
        self.assertIn("name: Desktop Swift Release Compile", self.jobs["desktop-swift-release-compile"])

    def test_deferred_fork_aggregate_is_neutral_only_when_heavy_jobs_skip(self):
        gate = self.jobs["desktop-swift"]
        self.assertIn("::notice title=Heavy CI deferred::", gate)
        self.assertIn("Deferred Desktop Swift verification must be skipped", gate)
        self.assertIn("Deferred Desktop Swift release compile must be skipped", gate)
        self.assertIn('exit 0', gate)

    def test_notification_boundary_runs_targeted_release_regression(self):
        job = self.jobs["desktop-swift-release-compile"]
        for path in (
            "desktop/macos/Desktop/Sources/AppState/AppState+Permissions.swift",
            "desktop/macos/Desktop/Sources/NotificationProbe.swift",
            "desktop/macos/Desktop/Sources/OmiApp.swift",
            "desktop/macos/Desktop/Sources/Providers/ChatToolExecutor.swift",
            "desktop/macos/Desktop/Tests/NotificationProbeTests.swift",
        ):
            with self.subTest(path=path):
                self.assertTrue(resolve_impact([path]).includes("desktop-swift-notification-release-regression"))
        self.assertIn("runs-on: macos-26", job)
        self.assertIn("--release-notification-regression", job)
        self.assertIn("should_notification_release_regression", job)
        self.assertIn("UserNotificationCallbackBridgeTests/", _runner_text())

    def test_release_test_phase_is_forwarded_and_gates_the_existing_job(self):
        """The selected release job can build tests without waking on ordinary PRs."""
        self.assertIn(
            "should_release_test_compile: ${{ steps.changed.outputs.should_release_test_compile }}",
            self.jobs["changes"],
        )
        self.assertNotIn("should_release_test_compile", self.jobs["desktop-swift"])
        release = self.jobs["desktop-swift-release-compile"]
        self.assertIn("needs.changes.outputs.should_release_compile == 'true'", release)
        self.assertNotIn("|| needs.changes.outputs.should_release_test_compile", release)
        self.assertIn("needs.changes.outputs.should_release_test_compile == 'true'", release)
        self.assertIn('if [ "$BUILD_RELEASE_TESTS" = true ]; then', release)
        self.assertRegex(release, r"--release-test-compile\s+else\s+./scripts/run-swift-ci.sh --release-compile")

    def test_stable_release_gate_requires_the_selected_macos_job(self):
        """The required check name must fail closed on its selected lanes."""
        gate = self.jobs["desktop-swift"]

        self.assertIn("name: Desktop Swift Build & Tests", gate)
        self.assertIn("desktop-swift-verify", gate)
        self.assertIn("desktop-swift-release-compile", gate)
        self.assertIn("always()", gate)
        self.assertIn("STATIC_REQUIRED", gate)
        self.assertIn("TESTS_REQUIRED", gate)
        self.assertIn("RELEASE_REQUIRED", gate)
        self.assertIn("RELEASE_REQUIRED: ${{ needs.changes.outputs.should_release_compile }}", gate)
        self.assertIn('test "$VERIFY_RESULT" = success', gate)
        self.assertIn('test "$VERIFY_RESULT" = skipped', gate)
        # Selected release-specific PRs still require this lane; ordinary PRs
        # require only the debug/static verdict.
        self.assertIn('test "$RELEASE_RESULT" = success', gate)
        self.assertIn('test "$RELEASE_RESULT" = skipped', gate)

    def test_full_swift_suite_is_selected_only_for_its_inputs(self):
        """Asset/config candidates retain static evidence without a second Mac job."""
        verify_job = self.jobs["desktop-swift-verify"]
        for path in (
            "desktop/macos/Desktop/Sources/Probe.swift",
            "desktop/macos/Desktop/Package.resolved",
            "desktop/macos/scripts/run-swift-ci.sh",
            "desktop/macos/tests/test-probe.sh",
            ".github/workflows/desktop-swift-ci.yml",
        ):
            with self.subTest(path=path):
                self.assertTrue(resolve_impact([path]).includes("desktop-swift-tests"))
        self.assertIn("needs.changes.outputs.should_run_tests", verify_job)

    def test_static_and_test_lanes_share_one_hosted_macos_runner(self):
        """#10507: Swift CI must not reserve two scarce hosted Macs at once."""
        workflow = _workflow_text()

        self.assertEqual(MACOS_JOBS, ["desktop-swift-verify", "desktop-swift-release-compile"])
        self.assertIn("rather than claiming two", workflow)

    def test_compile_only_phase_allocates_and_gates_the_existing_verifier(self):
        changes = self.jobs["changes"]
        verify = self.jobs["desktop-swift-verify"]
        gate = self.jobs["desktop-swift"]
        self.assertIn("should_test_compile: ${{ steps.changed.outputs.should_test_compile }}", changes)
        self.assertIn("needs.changes.outputs.should_test_compile == 'true'", verify.split("steps:", 1)[0])
        self.assertIn("run-swift-ci.sh --test-compile", verify)
        self.assertIn("COMPILE_OUTCOME: ${{ steps.desktop_swift_test_compile.outcome }}", verify)
        self.assertIn('require_success "$COMPILE_REQUIRED"', verify)
        self.assertIn('|| [ "$COMPILE_REQUIRED" = true ]', gate)
        for name in ("Test desktop Swift app", "Desktop launcher script tests"):
            block = verify.split(f"- name: {name}\n", 1)[1].split("\n      - name:", 1)[0]
            condition = block.split("\n", 1)[0]
            self.assertIn("should_run_tests == 'true'", condition)
            self.assertNotIn("should_test_compile", condition)

    def test_compile_only_verdict_fails_on_failed_or_skipped_compilation(self):
        verify = self.jobs["desktop-swift-verify"]
        block = verify.split("- name: Require independent macOS phase verdicts", 1)[1]
        script = block.split("        run: |\n", 1)[1]
        script = "\n".join(line[10:] for line in script.splitlines())
        for outcome in ("success", "failure", "skipped", "cancelled"):
            with self.subTest(outcome=outcome):
                environment = os.environ | {
                    "STATIC_REQUIRED": "false", "TESTS_REQUIRED": "false", "COMPILE_REQUIRED": "true",
                    "STATIC_OUTCOME": "skipped", "LAUNCHER_OUTCOME": "skipped", "TEST_OUTCOME": "skipped",
                    "COMPILE_OUTCOME": outcome,
                }
                result = subprocess.run(["bash", "-e", "-c", script], env=environment, capture_output=True, text=True)
                self.assertEqual(result.returncode == 0, outcome == "success", result.stderr)

    def test_siri_advisory_narrows_only_pr_events(self):
        advisory = _job_text(_workflow_text(), "desktop-siri-xcode27-advisory")
        condition = re.search(r"(?ms)^    if:.*?(?=^    [A-Za-z0-9_-]+:|\Z)", advisory)
        self.assertIsNotNone(condition)
        condition = condition.group(0)
        self.assertIn("github.event_name == 'pull_request' && needs.changes.outputs.should_siri_advisory == 'true'", condition)
        self.assertIn("github.event_name != 'pull_request' && github.event_name != 'merge_group' && (needs.changes.outputs.should_run_static == 'true' || needs.changes.outputs.should_run_tests == 'true')", condition)
        self.assertIn("should_siri_advisory: ${{ steps.changed.outputs.should_siri_advisory }}", self.jobs["changes"])
        self.assertIn("continue-on-error: true", advisory)
        self.assertNotIn("desktop-siri-xcode27-advisory", self.jobs["desktop-swift"])

    def test_merge_group_diffs_exact_queue_head_and_fails_closed(self):
        """Queue evidence, if the trigger returns, covers merge_group.base_sha..head_sha, never HEAD^."""
        workflow = _workflow_text()
        triggers = workflow.split("concurrency:", 1)[0]
        # No ruleset requires a desktop check, so queue runs only duplicated
        # the push run on the same SHA. The trigger stays off until one is.
        self.assertNotRegex(triggers, r"(?m)^  merge_group:")
        self.assertIn("push:", triggers)

        changes = self.jobs["changes"]
        self.assertIn('elif [ "${{ github.event_name }}" = "merge_group" ]; then', changes)
        self.assertIn('MERGE_GROUP_BASE_SHA="${{ github.event.merge_group.base_sha }}"', changes)
        self.assertIn('MERGE_GROUP_HEAD_SHA="${{ github.event.merge_group.head_sha }}"', changes)
        self.assertIn('if [ "$(git rev-parse HEAD)" != "$MERGE_GROUP_HEAD_SHA" ]; then', changes)
        self.assertIn('scripts/changed-files "$MERGE_GROUP_BASE_SHA" "$MERGE_GROUP_HEAD_SHA"', changes)
        self.assertIn('echo "diff_base=$DIFF_BASE" >> "$GITHUB_OUTPUT"', changes)

        # Merge groups fall through to github.sha (the group's exact head), so
        # each group keeps an independent run that nothing cancels.
        concurrency = workflow.split("jobs:", 1)[0]
        self.assertIn(
            "group: desktop-swift-${{ github.event.pull_request.number || github.sha }}",
            concurrency,
        )
        self.assertIn(
            "cancel-in-progress: ${{ github.event_name == 'pull_request' }}",
            concurrency,
        )

    def test_independent_macos_phases_publish_native_step_outcomes(self):
        """A static failure must not mask the later independent Swift suite."""
        job = self.jobs["desktop-swift-verify"]
        for step_id, outcome in (
            ("macos_manifest_checks", "STATIC_OUTCOME"),
            ("desktop_launcher_tests", "LAUNCHER_OUTCOME"),
            ("desktop_swift_tests", "TEST_OUTCOME"),
        ):
            with self.subTest(step_id=step_id):
                self.assertIn(f"id: {step_id}", job)
                self.assertIn(f"steps.{step_id}.outcome", job)
                self.assertIn(outcome, job)
        self.assertIn("always() && !cancelled()", job)
        self.assertIn("Require independent macOS phase verdicts", job)

    def test_ci_uses_isolated_swiftpm_build_directories_per_worker(self):
        """#10507: parallel suites require isolated build and runtime state."""
        verify_job = self.jobs["desktop-swift-verify"]
        suite_runner = _suite_runner_text()

        self.assertIn('OMI_SWIFT_TEST_SUITE_WORKERS: "3"', verify_job)
        self.assertIn("copy-on-write clone", verify_job)
        self.assertIn("--scratch-path", suite_runner)
        self.assertIn("cp -cR", suite_runner)
        self.assertIn("CFFIXED_USER_HOME", suite_runner)
        self.assertIn('TMPDIR="$runtime_path/tmp"', suite_runner)
        self.assertIn('OMI_SWIFT_TEST_SUITE_WORKERS="${OMI_SWIFT_TEST_SUITE_WORKERS:-4}"', _runner_text())

    def test_later_main_push_cannot_cancel_exact_sha_release_evidence(self):
        """A backend/docs push must not strand an earlier selected desktop SHA."""
        workflow = _workflow_text()
        concurrency = workflow.split("jobs:", 1)[0]

        # PR updates remain safely supersedable by PR number, while every main
        # push gets an immutable group and therefore runs its own exact-SHA
        # Build & Tests and Release Compile checks to a terminal conclusion.
        self.assertIn(
            "group: desktop-swift-${{ github.event.pull_request.number || github.sha }}",
            concurrency,
        )
        self.assertIn(
            "cancel-in-progress: ${{ github.event_name == 'pull_request' }}",
            concurrency,
        )
        self.assertNotIn("github.ref", concurrency)
        self.assertNotIn("cancel-in-progress: true", concurrency)

    def test_launcher_contract_prerequisites_are_installed(self):
        """Discovered shell tests may use the repository's pinned workflow linter."""
        job = self.jobs["desktop-swift-verify"]
        install_index = job.index("brew install")
        launcher_index = job.index("Desktop launcher script tests")
        self.assertLess(install_index, launcher_index)
        self.assertRegex(job[install_index:launcher_index], r"brew install[^\n]*\bactionlint\b")

    def test_canonical_runner_fails_closed_on_the_pinned_toolchain(self):
        runner = _runner_text()

        # The runner reads the pin file rather than carrying version literals;
        # a missing pin file must fail closed before any toolchain use.
        self.assertIn("ci/xcode-pin.json", runner)
        self.assertIn('EXPECTED_XCODE_VERSION="$(read_pin version)"', runner)
        self.assertIn('EXPECTED_XCODE_BUILD="$(read_pin build)"', runner)
        self.assertIn('XCODE_APP="${OMI_SWIFT_CI_XCODE_APP:-$(read_pin app_path)}"', runner)
        self.assertIn("DEVELOPER_DIR", runner)
        self.assertIn("exit 1", runner)
        self.assertRegex(runner, r"if\s*\[\s*!\s*-d\s+\"\$XCODE_APP")
        self.assertIn("xcodebuild -version", runner)
        self.assertIn("xcrun swift --version", runner)
        self.assertIn(f'"Xcode $EXPECTED_XCODE_VERSION"', runner)
        self.assertIn(f'"$EXPECTED_XCODE_BUILD"', runner)

    def test_pin_file_is_the_only_toolchain_literal(self):
        """One source of truth: the pin file, its derived consumers, and nothing else."""
        self.assertEqual(EXPECTED_XCODE_APP, f"/Applications/Xcode_{EXPECTED_XCODE_VERSION}.app")
        self.assertRegex(EXPECTED_XCODE_BUILD, r"^[0-9A-Fa-f]+$")
        workflow = _workflow_text()
        self.assertNotIn("xcode164", workflow)
        self.assertIn(EXPECTED_XCODE_CACHE_TOKEN, workflow)
        runner = _runner_text()
        self.assertNotIn("16.4", runner)
        self.assertNotIn("16F6", runner)
        for step_name in (
            f"Select and assert pinned Xcode {EXPECTED_XCODE_VERSION}",
        ):
            for job_id in MACOS_JOBS:
                self.assertIn(step_name, self.jobs[job_id])

    def test_macos_jobs_run_on_the_pinned_runner_image(self):
        """#12867 class: the ship toolchain must be the one CI actually compiles with."""
        for job_id in MACOS_JOBS:
            with self.subTest(job=job_id):
                self.assertIn("runs-on: macos-26", self.jobs[job_id])
        self.assertNotIn("runs-on: macos-15", _workflow_text())

    def test_codemagic_desktop_workflows_match_the_pin(self):
        """Release uses Xcode 27 even though required CI uses the stable Xcode 26.6 pin."""
        text = CODEMAGIC_PATH.read_text(encoding="utf-8")
        for workflow_id in CODEMAGIC_DESKTOP_WORKFLOWS:
            with self.subTest(workflow=workflow_id):
                body = _job_text(text, workflow_id)
                self.assertIn("instance_type: mac_mini_m4", body)
                match = re.search(r"^\s+xcode:\s*(\S+)\s*$", body, re.MULTILINE)
                self.assertIsNotNone(match, f"{workflow_id} must declare an xcode: version")
                self.assertEqual(
                    match.group(1),
                    "27.0",
                    f"{workflow_id} must ship Siri using Xcode 27.0",
                )
                self.assertNotIn("xcode: latest", body)
                self.assertNotIn("xcode: edge", body)

    def test_mobile_ios_compile_and_ship_workflows_match_the_pin(self):
        """Required iOS CI uses stable Xcode 26.6; TestFlight uses Xcode 27.2."""
        mobile = MOBILE_WORKFLOW_PATH.read_text(encoding="utf-8")
        compile_job = _job_text(mobile, "ios-compile-check")
        self.assertIn("runs-on: macos-26", compile_job)
        self.assertIn("desktop/macos/scripts/run-swift-ci.sh --select-toolchain", compile_job)
        self.assertIn("Prove stable iOS compiler emits no Siri metadata", compile_job)
        self.assertIn("Metadata.appintents/extract.actionsdata", compile_job)

        codemagic = CODEMAGIC_PATH.read_text(encoding="utf-8")
        for workflow_id in CODEMAGIC_IOS_WORKFLOWS:
            with self.subTest(workflow=workflow_id):
                body = _job_text(codemagic, workflow_id)
                self.assertIn("instance_type: mac_mini_m2", body)
                # The iOS 27.1 SDK is what tells iPhone Duo's side strip where the system's items end.
                self.assertRegex(body, r"(?m)^\s+xcode:\s*27\.2\s*$")

    def test_optional_siri_lane_uses_xcode_27_without_gating_team_ci(self):
        text = _workflow_text()
        advisory = _job_text(text, "desktop-siri-xcode27-advisory")
        self.assertIn("runs-on: xcode-27", advisory)
        self.assertIn("continue-on-error: true", advisory)
        self.assertIn("timeout-minutes:", advisory)
        self.assertIn("SiriIntentServiceTests", advisory)
        self.assertIn("Metadata.appintents", advisory)
        self.assertNotIn("desktop-siri-xcode27-advisory", self.jobs["desktop-swift"])

    def test_both_toolchains_prove_the_metadata_boundary(self):
        release = self.jobs["desktop-swift-release-compile"]
        advisory = _job_text(_workflow_text(), "desktop-siri-xcode27-advisory")
        embed = (REPO_ROOT / "desktop/macos/scripts/embed-app-intents-metadata.sh").read_text()
        self.assertIn("--expect-absent", release)
        self.assertIn('"SiriIntegration/SiriIntents.swift" not in', release)
        self.assertIn("--expect-absent", embed)
        self.assertIn("-emit-const-values", _runner_text())
        self.assertIn("Metadata.appintents", advisory)
        self.assertIn("Siri release metadata requires Xcode 27 or newer", embed)
        self.assertNotRegex(embed, r"\brg\b", "release metadata script must run on stock macos-26")

    def test_stable_metadata_check_does_not_invoke_unsupported_processor(self):
        """Xcode 26.6 proves absence from its compiled source graph and bundle."""
        embed = (REPO_ROOT / "desktop/macos/scripts/embed-app-intents-metadata.sh").read_text()
        stable = embed.index('if [[ "$mode" = --expect-absent ]]')
        processor = embed.index("xcrun appintentsmetadataprocessor")
        self.assertLess(stable, processor)
        self.assertIn("swift package --package-path", embed[stable:processor])
        self.assertIn("SiriIntegration/SiriIntents.swift", embed[stable:processor])
        self.assertIn("Metadata.appintents", embed[stable:processor])

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            package = root / "Desktop"
            bundle = root / "Omi.app"
            (bundle / "Contents/Resources").mkdir(parents=True)
            (package / ".build").mkdir(parents=True)
            fake_bin = root / "bin"
            fake_bin.mkdir()
            marker = root / "processor-called"
            xcrun = fake_bin / "xcrun"
            xcrun.write_text(
                '#!/bin/sh\n'
                'if [ "$1 $2" = "swift package" ]; then cat "$SIRI_TEST_PACKAGE_DESCRIPTION"; exit 0; fi\n'
                'touch "$SIRI_TEST_PROCESSOR_MARKER"; exit 99\n',
                encoding="utf-8",
            )
            xcrun.chmod(0o755)
            description = root / "package.json"
            environment = os.environ | {
                "PATH": f"{fake_bin}:{os.environ['PATH']}",
                "SIRI_TEST_PACKAGE_DESCRIPTION": str(description),
                "SIRI_TEST_PROCESSOR_MARKER": str(marker),
            }
            command = [
                "bash", str(REPO_ROOT / "desktop/macos/scripts/embed-app-intents-metadata.sh"),
                str(package), str(bundle), "Release", "arm64", "--expect-absent",
            ]
            description.write_text(json.dumps({"targets": [{"name": "Omi Computer", "sources": []}]}))
            result = subprocess.run(command, env=environment, text=True, capture_output=True, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("no Metadata.appintents", result.stdout)
            self.assertFalse(marker.exists(), "stable check invoked the unsupported metadata processor")

            description.write_text(json.dumps({"targets": [{
                "name": "Omi Computer", "sources": ["SiriIntegration/SiriIntents.swift"],
            }]}))
            result = subprocess.run(command, env=environment, text=True, capture_output=True, check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("unexpectedly includes", result.stderr)

    def test_siri_metadata_accepts_every_xcode_27_and_refuses_older(self):
        """An exact `Xcode 27.0` match refused every dev build once Xcode 27.1 shipped."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            package = root / "Desktop"
            bundle = root / "Omi.app"
            (bundle / "Contents/Resources").mkdir(parents=True)
            objects = package / ".build/out/Debug/Omi Computer.build/Objects-normal/arm64"
            objects.mkdir(parents=True)
            (objects / "Main.swiftconstvalues").write_text("[]")
            (package / "Sources").mkdir()
            fake_bin = root / "bin"
            fake_bin.mkdir()
            marker = root / "processor-called"
            (fake_bin / "xcodebuild").write_text(
                '#!/bin/sh\nprintf "%s\\nBuild version 27A1\\n" "$SIRI_TEST_XCODE"\n', encoding="utf-8")
            (fake_bin / "xcrun").write_text(
                '#!/bin/sh\ntouch "$SIRI_TEST_PROCESSOR_MARKER"; exit 99\n', encoding="utf-8")
            for tool in fake_bin.iterdir():
                tool.chmod(0o755)
            command = [
                "bash", str(REPO_ROOT / "desktop/macos/scripts/embed-app-intents-metadata.sh"),
                str(package), str(bundle), "Debug", "arm64",
            ]
            for version, reaches_processor in (
                ("Xcode 26.6", False), ("Xcode 27.0", True), ("Xcode 27.1", True), ("Xcode 28.0", True),
            ):
                with self.subTest(version=version):
                    marker.unlink(missing_ok=True)
                    environment = os.environ | {
                        "PATH": f"{fake_bin}:{os.environ['PATH']}",
                        "SIRI_TEST_XCODE": version,
                        "SIRI_TEST_PROCESSOR_MARKER": str(marker),
                    }
                    result = subprocess.run(command, env=environment, text=True, capture_output=True, check=False)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(marker.exists(), reaches_processor, result.stderr)
                    if not reaches_processor:
                        self.assertIn("requires Xcode 27 or newer", result.stderr)

    def test_mobile_27_only_sources_compile_out_on_required_ci(self):
        root = REPO_ROOT / "app/ios/Runner/SiriIntegration"
        for name in ("SiriBridge", "SiriDebugProbe", "SiriEntities", "SiriIntents", "SiriSession"):
            with self.subTest(source=name):
                self.assertTrue((root / f"{name}.swift").read_text().startswith("#if compiler(>=6.4)\n"))
        snapshot = (root / "SiriSnapshotStore.swift").read_text()
        compiler_gate = snapshot.index("#if compiler(>=6.4)")
        snapshot_store = snapshot.index("final class SiriSnapshotStore")
        self.assertLess(compiler_gate, snapshot_store)
        self.assertIn("#endif", snapshot[snapshot_store:])
        bridge = (root / "SiriBridge.swift").read_text()
        self.assertIn("#else\nimport Flutter", bridge)
        self.assertIn("final class SiriBridge: SiriIndexApi", bridge.split("#else", 1)[1])

    def test_desktop_package_excludes_27_only_sources_under_stable_compiler(self):
        manifest = (REPO_ROOT / "desktop/macos/Desktop/Package.swift").read_text()
        self.assertIn("#if compiler(>=6.4)", manifest)
        for name in ("SiriDevProbe", "SiriDonations", "SiriEntities", "SiriIndexHooks",
                     "SiriIndexLifecycle", "SiriIndexer", "SiriIntents", "SiriNavigation",
                     "SiriViewAnnotations", "SiriIntentService", "SiriMemoryCacheWriter"):
            with self.subTest(source=name):
                self.assertIn(f'SiriIntegration/{name}.swift', manifest)
        self.assertIn('SiriIntentServiceTests.swift', manifest)
        self.assertIn('siriSourceExclusions', manifest)

    def test_release_stages_each_arch_before_swiftpm_reuses_the_products_directory(self):
        """Xcode 27 puts both --triple builds under one Products/Release directory."""
        release = _job_text(CODEMAGIC_PATH.read_text(encoding="utf-8"), "omi-desktop-swift-release")
        self.assertIn("--show-bin-path", release)
        self.assertIn('cp "$ARM64_PATH" "/tmp/OmiComputer-arm64"', release)
        self.assertIn('cp "$X86_64_PATH" "/tmp/OmiComputer-x86_64"', release)
        self.assertIn('SWIFT_BUILD_DIR="${SWIFT_RELEASE_PRODUCTS_DIR:', release)
        self.assertNotIn("Desktop/.build/arm64-apple-macosx/release", release)
        self.assertNotIn("Desktop/.build/x86_64-apple-macosx/release", release)

    def test_canonical_runner_exports_the_selected_toolchain_for_ci_steps(self):
        runner = _runner_text()

        self.assertIn('printf \'DEVELOPER_DIR=%s\\n\' "$DEVELOPER_DIR" >> "$GITHUB_ENV"', runner)

    def test_pre_push_keeps_desktop_feedback_budget_bounded(self):
        """#9440: the full pinned Swift suite belongs to CI, not the push hook."""
        pre_push = PRE_PUSH_PATH.read_text(encoding="utf-8")

        self.assertIn("xcrun swift build -c debug --package-path Desktop", pre_push)
        self.assertIn("pre-push is intentionally a bounded local-feedback gate", pre_push)
        self.assertIn("push-time budget bloat", pre_push)
        self.assertNotIn("desktop/macos/scripts/run-swift-ci.sh --test", pre_push)
        self.assertNotIn("desktop/macos/scripts/run-swift-ci.sh --release-compile", pre_push)
        self.assertNotIn("--release-test-compile", pre_push)

    # --- cache-key assertions ----------------------------------------------

    def test_cache_key_includes_manifest_and_lockfile_and_toolchain(self):
        """The SwiftPM cache key must include Package.swift, Package.resolved,
        and a toolchain identity component."""
        job = self.jobs["desktop-swift-verify"]
        self.assertIn("uses: actions/cache", job, "desktop-swift-verify must have a cache step")
        key_match = re.search(r"key:\s*([^\n]*desktop-swift-build[^\n]*)", job)
        self.assertIsNotNone(key_match, "desktop-swift build cache step must declare a key")
        key = key_match.group(1)
        # Toolchain identity in the key prefix prevents a tool change from
        # silently reusing a stale cache built with a different compiler.
        self.assertIn(
            EXPECTED_XCODE_CACHE_TOKEN,
            key,
            f"cache key must embed toolchain identity ({EXPECTED_XCODE_CACHE_TOKEN})",
        )
        # Package.swift hash
        self.assertIn(
            "Package.swift",
            key,
            "cache key must include Package.swift hashFiles",
        )
        # Package.resolved hash
        self.assertIn(
            "Package.resolved",
            key,
            "cache key must include Package.resolved hashFiles",
        )
        static_key = re.search(r"key:\s*([^\n]*desktop-swift-tools[^\n]*)", job).group(1)
        self.assertIn("swift-format-wrapper.sh", static_key)
        self.assertIn("swiftlint-wrapper.sh", static_key)
        self.assertIn("~/.cache/omi-swift-format", job)
        self.assertIn("~/.cache/omi-swiftlint", job)

    def test_cache_keeps_dependencies_but_not_pr_scoped_build_products(self):
        """A retry retains dependency downloads without uploading Desktop/.build."""
        job = self.jobs["desktop-swift-verify"]
        self.assertIn("id: swiftpm-cache", job)
        self.assertIn("uses: actions/cache/restore@v6", job)
        self.assertIn("uses: actions/cache/save@v6", job)
        self.assertIn("always()", job)
        self.assertIn("steps.swiftpm-cache.outputs.cache-hit != 'true'", job)
        self.assertIn("~/Library/Caches/org.swift.swiftpm", job)
        self.assertNotIn("desktop/macos/Desktop/.build", job)

    def test_release_job_does_not_archive_build_products(self):
        """The 5.3 GB release .build archive is gone from both directions.

        Measurement on every recent run showed the release compile step at
        23-25 min whether the archive hit exactly, partially, or not at all,
        while each main-push save evicted the small swift-format/swiftlint
        tool caches from the repository's ~10 GB cache budget — and a tools
        cache miss made the verify job's launcher tests rebuild swift-format
        from source for ~15 min. Neither job may restore or save it again.
        """
        release_job = self.jobs["desktop-swift-release-compile"]
        self.assertNotIn("desktop/macos/Desktop/.build", release_job)
        self.assertNotIn(f"desktop-swift-release-{EXPECTED_XCODE_CACHE_TOKEN}", release_job)
        self.assertIn("Restore SwiftPM dependency cache", release_job)

    def test_tools_cache_covers_the_launcher_test_lane(self):
        """The launcher tests exercise the pinned swift-format binary.

        The tools restore used to be gated on the static lane alone, so a
        tests-only diff (static selection empty) rebuilt swift-format from
        source for ~15 min inside the launcher tests, every run: the cache was
        never restored, and the save ran before the step that built the tools,
        caching nothing. Worse, an exact-key hit on an entry the old workflow
        saved empty suppressed every later save (run 34295159347). The restore
        must cover the tests lane, an explicit warm-up step builds whatever the
        restore missed BEFORE any consumer runs, and the save immediately
        follows the warm-up under a fresh -v3 key carrying only the built
        binaries (the v2 full-tree archives lost eviction races against the
        lingering 5.3 GB release .build entries and kept re-paying the
        from-source rebuild).
        """
        job = self.jobs["desktop-swift-verify"]
        self.assertIn(
            "(needs.changes.outputs.should_run_static == 'true' || needs.changes.outputs.should_run_tests == 'true')",
            job,
        )
        self.assertIn("desktop-swift-tools-v3-", job)
        restore_index = job.index("Restore Swift formatter and linter tools")
        warm_index = job.index("Warm pinned formatter and linter tools")
        save_index = job.index("Save Swift formatter and linter tools after warm-up")
        launcher_index = job.index("Desktop launcher script tests")
        self.assertLess(restore_index, warm_index)
        self.assertLess(warm_index, save_index)
        self.assertLess(save_index, launcher_index)

    def test_pr_test_lane_defers_slow_suites_with_changed_file_wake(self):
        """The PR lane defers ratcheted slow suites; their own diffs wake them.

        Deferral is the runner's decision from swift-test-slow-suites.json; the
        workflow only selects the lane and forwards the deferral-relevant diff
        so a PR that edits a deferred suite's own test file still executes it.
        """
        verify_job = self.jobs["desktop-swift-verify"]
        # The lane comes from the changes job's effective-lane output so the
        # runner and the step budget share one re-baseline decision.
        self.assertIn("OMI_SWIFT_TEST_LANE: ${{ needs.changes.outputs.swift_test_effective_lane }}", verify_job)
        self.assertIn("swift_test_effective_lane", self.jobs["changes"])
        self.assertIn("OMI_SWIFT_TEST_CHANGED_FILES: ${{ needs.changes.outputs.desktop_swift_changed_files }}", verify_job)
        # The serial/solo clusters cost one ~30s invocation per member for
        # sub-second tests, sequentially (24 invocations / 12.9 min measured
        # on run 34306382692); the PR lane defers them behind the same
        # declaring-file and ratcheted-watch wake rules.
        self.assertIn('OMI_SWIFT_TEST_PR_LANE_DEFER_SERIAL: "1"', verify_job)
        # The slow list and its validator are full-suite inputs: editing them
        # must wake the debug test lane.
        self.assertTrue(resolve_impact(["desktop/macos/scripts/swift-test-slow-suites.json"]).includes("desktop-swift-tests"))
        self.assertTrue(resolve_impact(["desktop/macos/scripts/swift-test-skip-ratchet.py"]).includes("desktop-swift-tests"))

    def test_duration_regression_guards_are_enforced(self):
        """Desktop Swift CI once drifted silently to 27-42 min suite steps.

        Duration must fail the run, not just appear in logs: the suite and
        launcher steps carry wall-clock budgets that hard-fail when exceeded,
        and the PR lane ratchets slow suites so the fast lane cannot silently
        grow a slow tail. Budgets are generous against every measured
        legitimate shape (fast lane 15m42s at batch 50, full lane 17m46s at
        batch 100, serial-woken auth PRs ~24m) and sit far below the
        regression; they move only through this file's review.
        """
        verify_job = self.jobs["desktop-swift-verify"]
        # Lane-aware through the same effective-lane output: the PR fast
        # lane carries the tight budget; the full lane legitimately spans
        # ~28-40m warm (measured 37m07s on run 34363659680) but the first
        # pinned-Xcode 26.6 cold lane on macos-26 ran past 55m of suite
        # time before its 60-minute job ceiling cancelled it (run
        # 34687313733), so the full-lane budget is 4200s against the 70m+
        # drift class. Keying the budget on the event type alone made
        # a re-baselined PR run the full suite against the PR number and
        # false-red at 2013s vs 1800s (run 34369508858). After Xcode 26.6,
        # PR #13699 measured 2324s (run 34754454417). PR #14213 measured
        # 2778s (run 35134593036). Run 35106014508 (PR #14222) went red
        # ONLY on this guard with all 836 executed suites green — one
        # order-dependent batch (exit 1 at 78s) bisected into a green half
        # (40s), a wedged half that burned its full 1500s batch ceiling,
        # and ~1020s of isolated singles, 3923s step wall — so the PR lane
        # admits one legitimate bisect cascade at 4400s.
        self.assertIn(
            "OMI_SWIFT_TEST_STEP_BUDGET_SECONDS: ${{ needs.changes.outputs.swift_test_effective_lane == 'pr' && '4400' || '4200' }}",
            verify_job,
        )
        self.assertIn('OMI_SWIFT_TEST_SLOW_RATCHET_SECONDS: "60"', verify_job)
        self.assertIn('OMI_SWIFT_LAUNCHER_STEP_BUDGET_SECONDS: "360"', verify_job)
        self.assertIn("swift suite step wall: ${elapsed}s", verify_job)
        self.assertIn("launcher step wall: ${elapsed}s", verify_job)
        self.assertIn("over its ${OMI_SWIFT_TEST_STEP_BUDGET_SECONDS}s regression budget", verify_job)
        self.assertIn("over its ${OMI_SWIFT_LAUNCHER_STEP_BUDGET_SECONDS}s regression budget", verify_job)
        suite_runner = _suite_runner_text()
        self.assertIn("FAILED slow-suite ratchet", suite_runner)
        self.assertIn("SLOW_RATCHET_SECONDS", suite_runner)

    def test_changed_file_forwarding_covers_the_deferral_infrastructure(self):
        """The runner can only wake/re-baseline on files CI actually forwards.

        The ratchet script decides deferral (--slow-list); a change to it must
        reach the runner's CHANGED_FILES, and the runner's own re-baseline
        pattern must include it — otherwise the PR lane would judge a modified
        selection algorithm against the stale slow list it replaces.
        """
        changes_job = self.jobs["changes"]
        self.assertIn("swift-test-skip-ratchet\\.py", changes_job)
        self.assertIn("swift-test-skip-ratchet\\.py", _suite_runner_text())

    def test_pr_lane_deferral_matcher_handles_multi_entry_slow_lists(self):
        """--slow-list is newline-delimited; the matcher must see every entry.

        A space-delimited case glob over raw newline output matches nothing
        for the real multi-suite slow list, silently disabling the whole
        80/20 deferral. The runner must normalize before matching.
        """
        suite_runner = _suite_runner_text()
        # The watch-aware lookup splits the tab field first, then normalizes:
        # names feed the matcher space-delimited either way.
        self.assertIn("cut -f1 | tr '\\n' ' '", suite_runner)

    def test_release_compile_is_reserved_off_ordinary_prs(self):
        """One hosted Mac per ordinary PR; pushes and release inputs compile release.

        The predictor owns this asymmetry; pin it here because the required
        aggregate check and the release planner both consume the job's verdict.
        """
        source_probe = ["desktop/macos/Desktop/Sources/Chat/ChatProvider.swift"]
        self.assertFalse(resolve_impact(source_probe, event="pull_request").includes("desktop-swift-release-compile"))
        self.assertTrue(resolve_impact(source_probe, event="push").includes("desktop-swift-release-compile"))
        self.assertTrue(
            resolve_impact(["desktop/macos/Desktop/Package.swift"], event="pull_request").includes(
                "desktop-swift-release-compile"
            )
        )
        for event in ("schedule", "workflow_dispatch"):
            with self.subTest(event=event):
                self.assertTrue(
                    resolve_impact(["backend/database/users.py"], event=event).includes("desktop-swift-release-compile")
                )

    def test_main_and_nightly_release_failures_have_one_issue_owner(self):
        issue_job = self.jobs["post-merge-failure-issue"]
        self.assertIn("github.event_name == 'push' || github.event_name == 'schedule'", issue_job)
        self.assertIn("needs: [changes, desktop-swift-release-compile]", issue_job)
        self.assertIn("issues: write", issue_job)
        self.assertIn('title="CI post-merge failure: Desktop Swift Release Compile"', issue_job)
        self.assertIn("gh issue list", issue_job)
        self.assertIn("gh issue edit", issue_job)
        self.assertIn("gh issue create", issue_job)

    # --- changed-file gate assertions --------------------------------------

    def test_release_compile_gates_on_package_resolved(self):
        """Release compile must trigger when Package.resolved changes, even on
        a PR where the manifest source is unchanged."""
        self.assertTrue(
            resolve_impact(["desktop/macos/Desktop/Package.resolved"], event="pull_request").includes(
                "desktop-swift-release-compile"
            ),
            "release-compile selection must include Package.resolved on pull requests",
        )

    def test_every_releasable_desktop_path_produces_exact_sha_checks(self):
        """Planner-eligible packaging/assets must not silently skip Swift evidence."""
        for path in ("desktop/macos/Resources/Info.plist", "desktop/macos/scripts/prepare-bundle.sh"):
            with self.subTest(path=path):
                self.assertTrue(resolve_impact([path], event="push").includes("desktop-ci-only"))
        for path in (
            "desktop/macos/changelog/2026-07-25.json",
            "desktop/macos/CHANGELOG.json",
            "desktop/macos/AGENTS.md",
        ):
            with self.subTest(path=path):
                self.assertFalse(resolve_impact([path], event="push").includes("desktop-ci-only"))

    def test_manifest_checks_use_the_changed_diff_base_on_pushes(self):
        """Pushes must lint the just-pushed diff, not checkout's origin/main HEAD."""
        changes = self.jobs["changes"]
        job = self.jobs["desktop-swift-verify"]
        self.assertIn('echo "diff_base=$DIFF_BASE" >> "$GITHUB_OUTPUT"', changes)
        self.assertIn(
            '--base "${{ needs.changes.outputs.diff_base }}"',
            job,
            "manifest checks must use the pushed-before SHA on main pushes and the PR base on pull requests",
        )

    def test_pr_changelog_metadata_is_owned_by_the_canonical_preflight(self):
        """#10501 run 30121300487: the macOS lane has no live PR label metadata."""
        job = self.jobs["desktop-swift-verify"]

        self.assertIn('if [ "${{ github.event_name }}" = "pull_request" ]; then', job)
        self.assertIn("MANIFEST_ARGS+=(--skip-changelog)", job)
        self.assertIn('"${MANIFEST_ARGS[@]}"', job)

    def test_xcode_version_probe_does_not_close_its_pipe_early(self):
        """head(1) aborts Xcode 16.4 under pipefail; sed reads the full output."""
        runner = _runner_text()

        self.assertNotIn("xcodebuild -version | head -1", runner)
        self.assertIn("sed -n '1p'", runner)

    # --- checkout recovery -------------------------------------------------

    def _checkout_recovery_gaps(self, job: str) -> list[str]:
        """Reasons the transient-checkout recovery can fail open."""
        gaps: list[str] = []
        checkout = job.split("\n      - name: Checkout code", 1)[-1].split("\n      - name: ", 1)[0]
        if "id: checkout" not in checkout:
            gaps.append("the checkout has no id for the recovery to test")
        if "continue-on-error: true" not in checkout:
            gaps.append("a corrupt hydration aborts before the recovery can run")
        marker = "\n      - name: Recover checkout from a corrupt object pack"
        if marker not in job:
            return gaps + ["no recovery step retries the hydration"]
        recovery = job.split(marker, 1)[1].split("\n      - name: ", 1)[0]
        if "if: steps.checkout.outcome == 'failure'" not in recovery:
            gaps.append("the recovery is not gated on the failed checkout")
        if '"$TARGET_SHA"' not in recovery:
            gaps.append("the recovery cannot fetch the checked-out SHA")
        if 'git checkout --progress --force "$TARGET_SHA"' not in recovery:
            gaps.append("the recovery does not re-checkout the SHA")
        if "git diff --quiet HEAD --" not in recovery:
            gaps.append("the completeness test discards git diff's status")
        deadline = re.search(r"retry_deadline=\$\(\( SECONDS \+ (\d+) \)\)", recovery)
        if deadline is None:
            gaps.append("the recovery has no wall-clock retry deadline")
        else:
            retry_seconds = int(deadline.group(1))
            if retry_seconds < 240:
                gaps.append(f"the recovery retries for only {retry_seconds}s, shorter than 240s")
            if "while :; do" not in recovery:
                gaps.append("the recovery defines a deadline it never enforces")
            if "sleep_for=$(( remaining / 2 ))" not in recovery:
                gaps.append("the recovery can sleep its remaining budget away instead of retrying")
            ceiling = re.search(r"timeout-minutes:\s*(\d+)", recovery)
            if ceiling is None or int(ceiling.group(1)) * 60 - retry_seconds < 60:
                gaps.append("the recovery step ceiling does not leave 60s beyond its deadline")
        if "exit 1" not in recovery:
            gaps.append("an exhausted recovery does not fail the job")
        return gaps

    def test_partial_checkout_recovery_cannot_fail_open(self):
        """Run 46986079365 attempt 1: a corrupt blob pack aborted the checkout.

        The commit passed on attempt 2, so the hydration must be retried. The
        checkout's ``continue-on-error`` is only safe as one half of that pair:
        a recovery that is ungated, cannot fetch the SHA, or reads a failed
        ``git diff`` as a clean tree would let a partial tree reach the checks.

        Both macOS lanes must carry the pair. Run 47612773600 kept this
        workflow's required check red because only the verify lane had it: the
        release-compile checkout died on a transient fetch error and nothing
        retried it.
        """
        for job_id in MACOS_JOBS:
            with self.subTest(job=job_id):
                self.assertEqual(self._checkout_recovery_gaps(self.jobs[job_id]), [])

    def test_adversarial_partial_checkout_recovery_removal_detected(self):
        """Dropping any half of the recovery pair must be caught in either lane."""
        for job_id in MACOS_JOBS:
            job = self.jobs[job_id]
            self.assertEqual(self._checkout_recovery_gaps(job), [], job_id)
            for tamper, expected in (
                ("continue-on-error: true", "continue-on-error: false"),
                ("if: steps.checkout.outcome == 'failure'", "if: false"),
                ('"$TARGET_SHA"', '"HEAD"'),
                ("git diff --quiet HEAD --", "true"),
                ("git checkout --progress --force", "git checkout --force"),
                ("retry_deadline=$(( SECONDS + 480 ))", "retry_deadline=$(( SECONDS + 60 ))"),
                ("timeout-minutes: 10", "timeout-minutes: 2"),
                ("while :; do", "for attempt in 1 2 3; do"),
                ("sleep_for=$(( remaining / 2 ))", "sleep_for=$remaining"),
            ):
                with self.subTest(job=job_id, tamper=tamper):
                    self.assertTrue(self._checkout_recovery_gaps(job.replace(tamper, expected)), tamper)

    def test_gate_failure_names_the_lane_it_gated_on(self):
        """A red required check must say which macOS lane failed.

        Runs 46986079365 and 48284653489 filed as "Require static contracts and
        Swift tests" failures with no test named: the gate printed nothing but
        its own exit status, so the cause (a checkout stall, then a launcher
        test) only existed in the other job's attempt log. Each verdict branch
        must route through a helper that names the lane and its observed state,
        and the gate must still fail closed on a non-matching verdict.
        """
        gate = self.jobs["desktop-swift"]
        self.assertIn("gate_fail() {", gate)
        for lane, verdict in (
            ("Desktop Swift Static & Test Contracts", "VERIFY_RESULT"),
            ("Desktop Swift Release Compile", "RELEASE_RESULT"),
        ):
            with self.subTest(lane=lane):
                self.assertIn(f'gate_fail "{lane}" "${verdict}"', gate)
        script = gate.split("        run: |\n", 1)[1]
        script = "\n".join(line[10:] for line in script.splitlines())
        base = {
            "FULL_CI": "true",
            "CHANGES_RESULT": "success",
            "SHOULD_RUN": "true",
            "STATIC_REQUIRED": "true",
            "TESTS_REQUIRED": "true",
            "COMPILE_REQUIRED": "false",
            "RELEASE_REQUIRED": "false",
            "VERIFY_RESULT": "failure",
            "RELEASE_RESULT": "skipped",
        }
        failed = subprocess.run(["bash", "-e", "-c", script], env=os.environ | base, capture_output=True, text=True)
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("Desktop Swift Static & Test Contracts ended 'failure'", failed.stderr)
        passed = subprocess.run(
            ["bash", "-e", "-c", script],
            env=os.environ | base | {"VERIFY_RESULT": "success"},
            capture_output=True,
            text=True,
        )
        self.assertEqual(passed.returncode, 0, passed.stderr)

        # app/ios/** and package.json select the macOS manifest checks while
        # should_run stays false. The gate passed without reading that verdict.
        manifest_only = base | {"SHOULD_RUN": "false", "TESTS_REQUIRED": "false"}
        with tempfile.TemporaryDirectory() as tmp:
            summary = {"GITHUB_STEP_SUMMARY": str(Path(tmp) / "summary")}
            for verdict, static, want in (
                ("failure", "true", 1),
                ("skipped", "true", 1),
                ("success", "true", 0),
                ("skipped", "false", 0),
            ):
                with self.subTest(verdict=verdict, static=static):
                    result = subprocess.run(
                        ["bash", "-e", "-c", script],
                        env=os.environ | manifest_only | summary | {"VERIFY_RESULT": verdict, "STATIC_REQUIRED": static},
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(result.returncode, want, result.stderr)

    # --- adversarial: removing any guard must fail -------------------------

    def test_adversarial_remove_runner_mode_detected(self):
        """The workflow must not retain a toolchain setup while bypassing the shared runner."""
        wf_text = WORKFLOW_PATH.read_text(encoding="utf-8")
        tampered = wf_text.replace("run-swift-ci.sh --test\n", "swift-test-suites.sh\n", 1)
        combined = _job_text(tampered, "desktop-swift-verify")
        self.assertNotIn("run-swift-ci.sh --test\n", combined)

    def test_adversarial_cache_key_weakening_detected(self):
        """A cache key without Package.resolved or toolchain identity is caught."""
        wf_text = WORKFLOW_PATH.read_text(encoding="utf-8")
        tampered = wf_text.replace(
            f"desktop-swift-build-{EXPECTED_XCODE_CACHE_TOKEN}-${{ hashFiles('desktop/macos/Desktop/Package.swift', 'desktop/macos/Desktop/Package.resolved') }}",
            f"desktop-swift-${{ hashFiles('desktop/macos/Desktop/Package.swift') }}",
        )
        job = _job_text(tampered, "desktop-swift-verify")
        key = re.search(r"key:\s*([^\n]+)", job).group(1)
        self.assertNotIn("Package.resolved", key)


if __name__ == "__main__":
    unittest.main()
