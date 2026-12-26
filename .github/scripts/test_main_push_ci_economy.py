#!/usr/bin/env python3
"""Static workflow contract for main-push CI runner economy.

A burst of main merges must not queue a full superseded CI suite for every
intermediate SHA, and must not cancel the one run already in flight. Most
workflows that retain main-push checks use a ref-keyed concurrency group with
`cancel-in-progress: ${{ github.event_name == 'pull_request' }}`: PR runs still
supersede that PR's older run, while on main the running run finishes and
GitHub replaces only the pending run. Workflows that no longer trigger on
pushes keep their PR and nightly group behavior.

Two workflows keep deliberate exceptions and are asserted as such:

* ``desktop-swift-ci.yml`` keys main runs per SHA (``github.sha``). Desktop
  release planning (``plan-desktop-release.py``) requires this workflow's
  checks on the exact source SHA, so collapsing intermediate main SHAs would
  make them permanently unreleasable. It also must not gain push ``paths``.
* ``mobile-app-checks.yml`` supplies release evidence from the main push run
  on the exact source SHA (keyed per SHA like desktop-swift-ci), while
  retaining ``workflow_dispatch`` for manual re-minting. It deliberately has
  no merge_group trigger (SCA-9202): no ruleset requires its checks, so queue
  runs only held runners the required backend checks waited on.

Backend unit tests still trigger on schedule, manual dispatch, or the merge
queue, and guard the ref collapse with ``github.event_name == 'push'`` so those
events do not share the main-push group; a manual run on a branch shares that
branch's PR group instead. Its merge groups use their exact head
SHA so groups stay independent of each other and main pushes. A cancelled push
check fails ``scripts/pre_push_ci_verified.py``. Backend hermetic E2E no longer
triggers on push; its merge groups use their exact head SHA too, and its
scheduled and main runs keep per-run groups.

Every workflow in COLLAPSE_WORKFLOW_GROUPS also isolates its nightly
``workflow_call`` runs (unique ``nightly-{run_id}``) from the push group.
"""

from pathlib import Path
import re
import subprocess
import sys
import unittest

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = REPO_ROOT / ".github" / "workflows"
sys.path.insert(0, str(REPO_ROOT / ".github/actions/ci-tier"))

from backend_unit_scope import covers  # noqa: E402

PR_CANCEL = "${{ github.event_name == 'pull_request' }}"
# SCA-9202: manual runs on non-main branches use their own `dispatch-<ref>`
# group so a newer dispatch cancels the older one while PR runs share a group
# only with PR runs and can never be cancelled or evicted by a dispatch.
BRANCH_DISPATCH = "github.event_name == 'workflow_dispatch' && github.ref != 'refs/heads/main'"
BRANCH_KEY = "(" + BRANCH_DISPATCH + " && format('dispatch-{0}', github.ref_name))"
PR_KEY = "github.event_name == 'pull_request' && format('pr-{0}', github.event.pull_request.number)"
BRANCH_CANCEL = "${{ github.event_name == 'pull_request' || (" + BRANCH_DISPATCH + " && inputs.nightly_main_sha == '') }}"
NIGHTLY_SUFFIX = "${{ inputs.nightly_main_sha != '' && format('nightly-{0}', github.run_id) || 'normal' }}"

# workflow file -> expected concurrency group expression for workflows that
# retain the ref-keyed main-push collapse.
COLLAPSE_WORKFLOW_GROUPS = {
    "backend-checks.yml": "backend-checks-${{ github.event.pull_request.number || github.ref }}-" + NIGHTLY_SUFFIX,
    "desktop-checks.yml": "desktop-checks-${{ github.event.pull_request.number || github.ref }}-" + NIGHTLY_SUFFIX,
    "python-cli-ci.yml": "python-cli-ci-${{ github.event_name == 'pull_request' && format('pr-{0}', github.event.pull_request.number) || github.ref }}-" + NIGHTLY_SUFFIX,
    "web-checks.yml": "web-checks-${{ github.event.pull_request.number || github.ref }}-" + NIGHTLY_SUFFIX,
}

# The backend-unit-tests workflow also triggers on schedule, dispatch or
# merge_group; its push key must be guarded so other events keep per-run groups.
COLLAPSE_PUSH_GUARDED_WORKFLOW_GROUPS = {
    "backend-unit-tests.yml": "backend-unit-tests-${{ " + PR_KEY + " || (github.event_name == 'merge_group' && format('merge-group-{0}', github.event.merge_group.head_sha)) || (github.event_name == 'push' && github.ref) || " + BRANCH_KEY + " || format('run-{0}', github.run_id) }}-" + NIGHTLY_SUFFIX,
}

PUSH_RANGE_WORKFLOW_GROUPS = {
    "repo-checks.yml": (
        "repo-checks-${{ github.event.pull_request.number || (github.event_name == 'push' && format('push-{0}', github.run_id)) || github.ref }}-" + NIGHTLY_SUFFIX,
        PR_CANCEL,
    ),
}

TRIMMED_MAIN_PUSH_WORKFLOWS = {
    "backend-checks.yml": {"workflow_call"},
    "backend-hermetic-e2e.yml": {"workflow_call", "pull_request", "merge_group", "schedule", "workflow_dispatch"},
    "openapi-contract.yml": {"workflow_call", "workflow_dispatch"},
    "desktop-backend-contracts.yml": {"workflow_call"},
    "runtime_image_contracts.yml": {"workflow_call", "workflow_dispatch"},
    "backend-emulator-proofs.yml": {"workflow_call", "pull_request", "merge_group"},
    "backend-go-checks.yml": {"workflow_call", "pull_request", "merge_group"},
}

# Workflows whose push-event runs are consumed as per-SHA release evidence;
# a pending push run replaced by a newer event leaves a cancelled check that
# release admission treats as absent (skipped and absent never qualify).
PER_SHA_PUSH_EVIDENCE_GROUPS = {
    "desktop-swift-ci.yml": "desktop-swift-${{ github.event.pull_request.number || github.sha }}-" + NIGHTLY_SUFFIX,
}

DRAFT_SKIP_WORKFLOWS = {
    "repo-checks.yml",
    "backend-unit-tests.yml",
    "backend-hermetic-e2e.yml",
    "backend-emulator-proofs.yml",
    "backend-go-checks.yml",
    "mobile-pr-checks.yml",
    "desktop-checks.yml",
    "desktop-swift-ci.yml",
    "desktop-windows-ci.yml",
    "web-checks.yml",
    "role_images.yml",
}
DRAFT_GUARD = "github.event_name != 'pull_request' || !github.event.pull_request.draft"
# Detector jobs that never claim a runner for a draft (SCA-9202).
DRAFT_SKIP_DETECTORS = {
    "backend-checks.yml": "changes",
    "backend-hermetic-e2e.yml": "scope",
    "desktop-checks.yml": "changes",
    "desktop-swift-ci.yml": "changes",
    "web-checks.yml": "changes",
}
# detect-changes output -> pull_request-filtered workflow whose jobs it gates.
PULL_REQUEST_PATH_FILTERS = {
    "has_backend_runtime_env": "repo-checks.yml",
    "hermetic_applies": "backend-hermetic-e2e.yml",
}
PUSH_ONLY_JOBS = {
    "backend-hermetic-e2e.yml": {"post-merge-failure-issues"},
    "desktop-swift-ci.yml": {"post-merge-failure-issue"},
    "repo-checks.yml": {"main-push-manifest"},
}

# workflow file -> push paths minimum set. These mirror the detect-changes /
# pre_push_ci_prediction filters that gate each workflow's jobs, so a push the
# workflow would fully skip internally also skips the workflow trigger.
PUSH_PATH_MIRRORS = {
    "desktop-checks.yml": {
        "desktop/macos/agent/**",
        "desktop/macos/pi-mono-extension/**",
        "desktop/macos/run.sh",
        "desktop/macos/scripts/audit-desktop-bundle-deps.sh",
        "desktop/macos/scripts/prepare-agent-runtime.sh",
        "desktop/macos/scripts/prepare-desktop-bundle-native-deps.sh",
        "desktop/macos/scripts/test-tool-surfaces.sh",
        "desktop/macos/scripts/agent-logic-harness.sh",
        "codemagic.yaml",
        "scripts/pre-push",
        "scripts/pre_push_ci_prediction.py",
        ".github/actions/detect-changes/**",
        ".github/workflows/desktop-checks.yml",
    },
    "web-checks.yml": {
        "web/frontend/**",
        "web/app/**",
        "web/admin/**",
        "web/personas-open-source/**",
        "web/packages/note-shared/**",
        "firestore.indexes.json",
        ".github/actions/detect-changes/**",
        ".github/workflows/web-checks.yml",
    },
}

# Workflows whose push-event runs are consumed as per-SHA release evidence;
# path-filtering their push trigger would make non-matching SHAs unreleasable.
NO_PUSH_PATHS_WORKFLOWS = ("desktop-swift-ci.yml",)

# Deploy/release/nightly workflows whose concurrency semantics are
# load-bearing and outside this contract. Exact expected values guard against
# accidental edits while this contract evolves.
UNTOUCHED_CONCURRENCY = {
    "gcp_backend.yml": ("deploy-backend-stack-", "false"),
    # Schema writer locks are job-scoped; local push/PR checks cannot queue
    # ahead of a release-pinned dispatch. Dedicated schema tests cover writers.
    "gcp_firestore_indexes.yml": (None, None),
    "main_nightly_full.yml": ("main-nightly-full-${{ github.ref }}", "true"),
    "release-eligibility.yml": (None, None),
}


def load_workflow(name: str) -> dict:
    doc = yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))
    # PyYAML (YAML 1.1) parses the bare `on:` key as boolean True.
    if isinstance(doc, dict) and "on" not in doc and True in doc:
        doc["on"] = doc.pop(True)
    return doc


def push_trigger(doc: dict):
    on = doc.get("on") or {}
    return on.get("push") if isinstance(on, dict) else None


def push_paths(doc: dict):
    trigger = push_trigger(doc)
    if not isinstance(trigger, dict):
        return None
    paths = trigger.get("paths")
    if isinstance(paths, str):
        paths = [paths]
    return paths


class MainPushCICollapseContractTests(unittest.TestCase):
    def test_heavy_pull_request_workflows_skip_drafts_and_run_when_ready(self):
        for name in DRAFT_SKIP_WORKFLOWS:
            with self.subTest(workflow=name):
                doc = load_workflow(name)
                pull_request = doc["on"]["pull_request"]
                self.assertIn("ready_for_review", pull_request.get("types", []))
                jobs = doc["jobs"]
                support_jobs = {"changes", "scope"} & set(jobs)
                for job_name, job in jobs.items():
                    if job_name in support_jobs | PUSH_ONLY_JOBS.get(name, set()):
                        continue
                    condition = str(job.get("if") or "")
                    # Queue-only and explicitly non-PR jobs never start on a draft.
                    if "github.event_name == 'merge_group'" in condition and "pull_request" not in condition:
                        continue
                    if "github.event_name != 'pull_request'" in condition and DRAFT_GUARD not in condition:
                        continue
                    self.assertIn(DRAFT_GUARD, condition, f"{name}/{job_name}: draft guard missing")
                for job_name in PUSH_ONLY_JOBS.get(name, set()):
                    with self.subTest(workflow=name, push_only_job=job_name):
                        self.assertNotIn(DRAFT_GUARD, jobs[job_name].get("if") or "")

        mobile = load_workflow("mobile-pr-checks.yml")
        self.assertNotIn("branches", mobile["on"]["pull_request"], "stacked PRs must keep triggering mobile checks")

    def test_detector_jobs_start_no_runner_on_drafts(self):
        for name, job_name in DRAFT_SKIP_DETECTORS.items():
            with self.subTest(workflow=name):
                self.assertIn(DRAFT_GUARD, load_workflow(name)["jobs"][job_name].get("if") or "")

    def test_pull_request_paths_cover_what_can_wake_a_job(self):
        """A path the detector selects but the trigger omits would lose its check silently."""
        for name in PUSH_PATH_MIRRORS:
            with self.subTest(workflow=name):
                doc = load_workflow(name)
                self.assertEqual(push_paths(doc), doc["on"]["pull_request"]["paths"])

        action = (REPO_ROOT / ".github/actions/detect-changes/action.yml").read_text(encoding="utf-8")
        tracked = subprocess.run(["git", "ls-files", "-z"], cwd=REPO_ROOT, check=True, capture_output=True, text=True)
        tracked = tracked.stdout.split("\0")
        selectors = {
            "has_backend_runtime_env": r"has_backend_runtime_env=\$\(.*grep -qE '([^']+)'",
            "hermetic_applies": r"grep -Eq '([^']+)' <<<\"\$changed_files\"; then\n\s+hermetic_applies=true",
        }
        for output, name in PULL_REQUEST_PATH_FILTERS.items():
            with self.subTest(workflow=name):
                pattern = re.compile(re.search(selectors[output], action).group(1))
                selected = [path for path in tracked if pattern.search(path)]
                self.assertTrue(selected)
                paths = load_workflow(name)["on"]["pull_request"].get("paths", ["**"])
                self.assertEqual([path for path in selected if not covers(paths, [path])], [])

    def test_heavy_workflows_collapse_superseded_main_pushes(self):
        expected = {**COLLAPSE_WORKFLOW_GROUPS, **COLLAPSE_PUSH_GUARDED_WORKFLOW_GROUPS}
        for name, expected_group in expected.items():
            with self.subTest(workflow=name):
                doc = load_workflow(name)
                concurrency = doc.get("concurrency")
                self.assertIsInstance(concurrency, dict, f"{name}: workflow-level concurrency required")
                self.assertEqual(expected_group, concurrency.get("group"), f"{name}: concurrency group changed")
                cancel = BRANCH_CANCEL if name in COLLAPSE_PUSH_GUARDED_WORKFLOW_GROUPS else PR_CANCEL
                self.assertEqual(cancel, concurrency.get("cancel-in-progress"), (
                    f"{name}: cancel-in-progress must be false on main pushes; unconditional "
                    "'true' lets a newer main merge cancel the running run"
                ))

    def test_ref_keyed_workflows_do_not_use_per_run_groups_for_main(self):
        for name in COLLAPSE_WORKFLOW_GROUPS:
            with self.subTest(workflow=name):
                doc = load_workflow(name)
                on = doc.get("on") or {}
                self.assertFalse({"schedule", "workflow_dispatch", "merge_group"} & set(on), (
                    f"{name}: gained a non-push trigger; move it to COLLAPSE_PUSH_GUARDED_WORKFLOW_GROUPS "
                    "so that event keeps a per-run group"
                ))
                group = doc["concurrency"]["group"]
                self.assertNotIn("github.run_id)", group.split(NIGHTLY_SUFFIX)[0], (
                    f"{name}: the non-nightly fallback must stay ref-keyed, not per-run-id"
                ))

    def test_scheduled_or_dispatched_workflows_guard_the_push_collapse(self):
        for name in COLLAPSE_PUSH_GUARDED_WORKFLOW_GROUPS:
            with self.subTest(workflow=name):
                doc = load_workflow(name)
                on = doc.get("on") or {}
                self.assertTrue({"schedule", "workflow_dispatch", "merge_group"} & set(on), f"{name}: no longer needs the push guard")
                group = doc["concurrency"]["group"]
                self.assertIn("(github.event_name == 'push' && github.ref)", group, (
                    f"{name}: only push events may share the ref group; a cron or dispatch in the "
                    "same group evicts the newest pending push run and leaves a cancelled push check"
                ))
                self.assertIn("|| format('run-{0}', github.run_id)", group, f"{name}: non-push events must keep per-run groups")

    def test_backend_merge_groups_are_keyed_by_head_and_never_cancel_pushes(self):
        doc = load_workflow("backend-unit-tests.yml")
        concurrency = doc["concurrency"]
        self.assertIn(
            "github.event_name == 'merge_group' && format('merge-group-{0}', github.event.merge_group.head_sha)",
            concurrency["group"],
        )
        self.assertEqual(BRANCH_CANCEL, concurrency["cancel-in-progress"])
        self.assertIn("github.event_name == 'push' && github.ref", concurrency["group"])

    def test_backend_unit_guardrails_leave_main_pushes_to_the_merge_group(self):
        # The group runs them on the same SHA before it lands; a nightly call
        # must still win over the event name (SCA-9202).
        full_ci = load_workflow("backend-unit-tests.yml")["jobs"]["ci-tier"]["outputs"]["full_ci"]
        clauses = full_ci.removeprefix("${{ ").removesuffix(" }}").split(" || ")
        self.assertEqual(clauses[0], "inputs.nightly_main_sha != '' && 'true'")
        self.assertIn("(github.event_name == 'push' && 'false')", clauses)

    def test_backend_go_checks_leave_main_pushes_to_the_merge_group_and_the_nightly(self):
        workflow = load_workflow("backend-go-checks.yml")
        # The pull-request trigger carries no path filter: "Backend Go gate" must
        # report on every pull request, and port-task-tests scopes it in the job.
        self.assertNotIn("paths", workflow["on"]["pull_request"])
        self.assertEqual({"port-task-tests", "check", "gate"}, set(workflow["jobs"]))
        self.assertIn("inputs.nightly_main_sha != ''", workflow["jobs"]["check"]["if"])
        self.assertEqual(
            "backend-go-checks-${{ github.event.pull_request.number || github.ref }}-" + NIGHTLY_SUFFIX,
            workflow["concurrency"]["group"],
        )

    def test_main_push_ranges_keep_distinct_workflow_runs(self):
        for name, (expected_group, expected_cancel) in PUSH_RANGE_WORKFLOW_GROUPS.items():
            with self.subTest(workflow=name):
                concurrency = load_workflow(name)["concurrency"]
                self.assertEqual(expected_group, concurrency["group"])
                actual_cancel = concurrency["cancel-in-progress"]
                if not (isinstance(expected_cancel, str) and expected_cancel.startswith("${{")):
                    actual_cancel = str(actual_cancel).lower()
                self.assertEqual(expected_cancel, actual_cancel)

    def test_repo_checks_runs_only_the_per_commit_manifest_for_main_pushes(self):
        workflow = load_workflow("repo-checks.yml")
        push = workflow["on"]["push"]
        self.assertEqual({"branches": ["main"]}, push)
        self.assertNotIn("paths", push, "every main push range must reach the PR-body manifest")

        jobs = workflow["jobs"]
        self.assertEqual("github.event_name == 'push'", jobs["main-push-manifest"]["if"])
        self.assertIn("github.event_name != 'push'", jobs["hygiene"]["if"])
        self.assertIn("github.event_name != 'push'", jobs["formatting"]["if"])
        self.assertEqual("read", workflow["permissions"]["pull-requests"])
        self.assertIn("has_backend_runtime_env", jobs["changes"]["outputs"])
        steps = jobs["hygiene"]["steps"]
        self.assertEqual(sum(step.get("uses", "").startswith("actions/checkout@") for step in steps), 1)
        for command in ("pre-deploy-check.sh", "export_openapi.py", "runtime-image-source-closure",
                        "pytest backend/testing/contracts", "desktop-core-harness.sh"):
            matched = [step for step in steps if command in step.get("run", "")]
            self.assertTrue(matched, command)
            self.assertTrue(all(step.get("if") for step in matched))

        run_step = next(
            step for step in jobs["main-push-manifest"]["steps"]
            if step.get("name") == "Run main-push deterministic check manifest"
        )
        self.assertEqual("${{ github.token }}", run_step["env"]["GITHUB_TOKEN"])
        self.assertEqual("${{ github.repository }}", run_step["env"]["GITHUB_REPOSITORY"])
        self.assertIn("--base \"$DIFF_BASE\"", run_step["run"])
        self.assertIn("--head \"$GITHUB_SHA\"", run_step["run"])
        self.assertIn("--pr-body-per-commit", run_step["run"])
        self.assertNotIn("--skip-pr-body-checks", run_step["run"])

    def test_backend_hermetic_keeps_pr_and_non_push_runs_isolated(self):
        workflow = load_workflow("backend-hermetic-e2e.yml")
        group = workflow["concurrency"]["group"]
        expected = (
            "backend-hermetic-e2e-${{ " + PR_KEY + " || (github.event_name == 'merge_group' && format('merge-group-{0}', github.event.merge_group.head_sha)) || " + BRANCH_KEY + " || format('run-{0}', github.run_id) }}-"
            + NIGHTLY_SUFFIX
        )
        self.assertEqual(expected, group)
        self.assertEqual(BRANCH_CANCEL, workflow["concurrency"]["cancel-in-progress"])

    def test_path_filtered_workflows_mirror_their_internal_filters(self):
        for name, minimum in PUSH_PATH_MIRRORS.items():
            with self.subTest(workflow=name):
                paths = push_paths(load_workflow(name))
                self.assertIsNotNone(paths, f"{name}: push trigger needs paths (main pushes outside its component must skip it)")
                self.assertLessEqual(minimum, set(paths), f"{name}: push paths no longer cover its internal detect-changes filters")

    def test_release_evidence_workflows_keep_unfiltered_push(self):
        for name in NO_PUSH_PATHS_WORKFLOWS:
            with self.subTest(workflow=name):
                self.assertIsNone(push_paths(load_workflow(name)), (
                    f"{name}: push paths would leave non-matching main SHAs without the "
                    "per-SHA release evidence consumers require"
                ))

    def test_release_evidence_workflows_keep_per_sha_push_runs(self):
        for name, expected_group in PER_SHA_PUSH_EVIDENCE_GROUPS.items():
            with self.subTest(workflow=name):
                concurrency = load_workflow(name)["concurrency"]
                self.assertEqual(expected_group, concurrency["group"], (
                    f"{name}: push runs must key on github.sha; a ref-keyed group replaces a pending "
                    "push run with a newer one and release admission cannot re-mint that evidence"
                ))
                self.assertEqual(PR_CANCEL, concurrency["cancel-in-progress"])

    def test_mobile_release_evidence_uses_main_push_without_merge_group(self):
        doc = load_workflow("mobile-app-checks.yml")
        on = doc.get("on") or {}
        self.assertNotIn("merge_group", on)
        self.assertEqual({"branches": "main"}, on["push"])
        self.assertTrue({"push", "schedule", "workflow_call", "workflow_dispatch"}.issubset(on))
        self.assertNotIn("pull_request", on)
        concurrency = doc["concurrency"]
        self.assertIn("(github.event_name == 'push' && github.sha)", concurrency["group"])
        # Manual runs on main or release/* can be release evidence: never shared, never cancelled.
        dispatch = BRANCH_DISPATCH + " && !startsWith(github.ref_name, 'release/')"
        self.assertIn(
            "(" + dispatch + " && format('branch-{0}', github.ref_name)) || format('run-{0}', github.run_id) }}-"
            + NIGHTLY_SUFFIX,
            concurrency["group"],
        )
        self.assertEqual(
            "${{ github.event_name == 'pull_request' || (" + dispatch + " && inputs.nightly_main_sha == '') }}",
            concurrency["cancel-in-progress"],
        )
        self.assertEqual(
            "${{ always() && (github.event_name != 'pull_request' || !cancelled()) }}",
            doc["jobs"]["mobile-release-eligibility"]["if"],
        )
        self.assertIn("merge_group", doc["jobs"]["dart-tests-kiritimati"]["if"])
        self.assertIn("merge_group", doc["jobs"]["dart-tests-pago-pago"]["if"])

    def test_load_bearing_workflows_keep_their_concurrency(self):
        for name, (group, cancel) in UNTOUCHED_CONCURRENCY.items():
            with self.subTest(workflow=name):
                concurrency = load_workflow(name).get("concurrency")
                if group is None:
                    self.assertIsNone(concurrency, f"{name}: must stay without workflow-level concurrency")
                    continue
                self.assertIsInstance(concurrency, dict, f"{name}: workflow-level concurrency required")
                self.assertIn(group, concurrency.get("group", ""), f"{name}: concurrency group changed")
                self.assertEqual(cancel, str(concurrency.get("cancel-in-progress")).lower(), f"{name}: cancel-in-progress changed")

    def test_trimmed_workflows_keep_their_non_push_triggers(self):
        for name, expected_triggers in TRIMMED_MAIN_PUSH_WORKFLOWS.items():
            with self.subTest(workflow=name):
                on = load_workflow(name).get("on") or {}
                self.assertNotIn("push", on, f"{name}: main-push trigger still runs")
                self.assertEqual(expected_triggers, set(on), f"{name}: non-push triggers changed")


if __name__ == "__main__":
    unittest.main()
