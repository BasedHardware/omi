"""Backend Go gate: the one always-reporting context a ruleset can require.

On 2026-12-12 47 merge groups in a row failed `make check` and merged anyway
(SCA-8664): the Go check only signalled, because a path-filtered workflow
cannot be required without blocking every pull request outside its paths.
These tests pin the two halves of the fix: the workflow reports on every pull
request and merge group, and the gate step passes only on a real pass or a
decided out-of-scope change.
"""

import os
import subprocess
import unittest
from pathlib import Path

import yaml

WORKFLOW = Path(__file__).resolve().parents[1] / "workflows" / "backend-go-checks.yml"
# BaseLoader keeps the unquoted `on` key a string instead of YAML 1.1's True.
DOC = yaml.load(WORKFLOW.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
GATE = DOC["jobs"]["gate"]

PORT_TASKS_RECOVERY_DEADLINE_SECONDS = 480


def port_tasks_checkout_recovery_gaps(text):
    """Reasons the port-tasks full-history checkout can red a clean main push during an outage."""
    gaps = []
    document = yaml.safe_load(text)
    jobs = document.get("jobs", {}) if isinstance(document, dict) else {}
    job = jobs.get("port-tasks")
    if not isinstance(job, dict):
        return ["port-tasks has no port-tasks job"]
    ceiling = job.get("timeout-minutes")
    if not isinstance(ceiling, int) or ceiling < 30:
        gaps.append("port-tasks job ceiling cannot admit checkout, recovery and work")
    steps = job.get("steps", [])
    checkouts = [index for index, step in enumerate(steps) if str(step.get("uses", "")).startswith("actions/checkout@")]
    if len(checkouts) != 1:
        return gaps + ["port-tasks must have exactly one checkout"]
    index = checkouts[0]
    checkout = steps[index]
    options = checkout.get("with", {})
    if str(options.get("fetch-depth")) != "0":
        gaps.append("checkout no longer fetches the full history the first-parent range needs")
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
            f"retry_deadline=$(( SECONDS + {PORT_TASKS_RECOVERY_DEADLINE_SECONDS} ))",
            "has no wall-clock retry deadline",
        ),
        ("while :; do", "does not loop until the deadline"),
        ("remaining=$(( retry_deadline - SECONDS ))", "never enforces the retry deadline"),
        ("sleep_for=$(( remaining / 2 ))", "can sleep its remaining budget away"),
        (
            "'+refs/heads/*:refs/remotes/origin/*'",
            "does not restore the branch heads the first-parent range needs",
        ),
        ('git checkout --progress --force "$TARGET_SHA"', "does not re-checkout the target"),
        ("git diff --quiet HEAD --", "drops the tree-completeness gate"),
    ):
        if needed not in script:
            gaps.append(f"recovery {reason}")
    if "--depth=1" in script:
        gaps.append("full-history recovery re-fetches at depth 1")
    if "--filter=blob:none" in script:
        gaps.append("full-history recovery uses the blobless filter")
    if not script.strip() or script.strip().splitlines()[-1].strip() != "exit 1":
        gaps.append("recovery does not fail the job when exhausted")
    return gaps


def run_gate(scope_result, go_changed, check_result):
    env = {
        "PATH": os.environ["PATH"],
        "SCOPE_RESULT": scope_result,
        "GO_CHANGED": go_changed,
        "CHECK_RESULT": check_result,
    }
    return subprocess.run(
        ["bash", "-c", GATE["steps"][0]["run"]], env=env, capture_output=True, text=True, check=False
    )


class GateVerdict(unittest.TestCase):
    def test_a_passing_make_check_passes(self):
        self.assertEqual(run_gate("success", "true", "success").returncode, 0)

    def test_a_decided_out_of_scope_change_passes_without_make_check(self):
        result = run_gate("success", "false", "skipped")
        self.assertEqual(result.returncode, 0)
        self.assertIn("Outside Go scope", result.stdout)

    def test_a_failing_make_check_fails(self):
        for check_result in ("failure", "cancelled"):
            with self.subTest(check_result=check_result):
                result = run_gate("success", "true", check_result)
                self.assertEqual(result.returncode, 1)
                self.assertIn("::error::make check ended", result.stdout)

    def test_a_skipped_make_check_fails_unless_scope_said_false(self):
        # In scope but skipped, and scope left unset: neither is a pass.
        for go_changed in ("true", ""):
            with self.subTest(go_changed=go_changed):
                self.assertEqual(run_gate("success", go_changed, "skipped").returncode, 1)

    def test_an_unknown_scope_fails_whatever_make_check_did(self):
        for scope_result in ("failure", "cancelled", "skipped"):
            for check_result in ("success", "skipped"):
                with self.subTest(scope_result=scope_result, check_result=check_result):
                    result = run_gate(scope_result, "false", check_result)
                    self.assertEqual(result.returncode, 1)
                    self.assertIn("Go scope is unknown", result.stdout)


class NightlyRunsMakeCheck(unittest.TestCase):
    def test_check_runs_on_the_nightly_call_and_alone_seeds_the_go_cache(self):
        # A reusable workflow sees its caller's event name (schedule), so a test
        # for 'workflow_call' skipped this job every night.
        check = DOC["jobs"]["check"]
        self.assertIn("inputs.nightly_main_sha != ''", check["if"])
        self.assertNotIn("'workflow_call'", check["if"])
        saves = [step for step in check["steps"] if step.get("uses", "").startswith("actions/cache/save@")]
        self.assertEqual(
            ["inputs.nightly_main_sha != '' && github.ref == 'refs/heads/main'"], [step["if"] for step in saves]
        )
        setup = next(step for step in check["steps"] if step.get("uses", "").startswith("actions/setup-go@"))
        self.assertEqual("false", setup["with"]["cache"])


class CheckoutsReadOnlyWhatTheyOpen(unittest.TestCase):
    # Both jobs run on every in-scope change and the scope job on every change;
    # the full tree was about 50 s of each (SCA-9202).
    CONES = {
        "port-task-tests": [".github", "backend-go/docs", "backend-go/tools/replay", "scripts"],
        "check": [".github", "backend", "backend-go", "contracts", "scripts"],
    }

    def test_both_checkouts_are_sparse_and_recover_the_same_cone(self):
        for job_id, cone in self.CONES.items():
            with self.subTest(job_id=job_id):
                steps = DOC["jobs"][job_id]["steps"]
                checkout = next(step for step in steps if step.get("id") == "checkout")
                self.assertEqual(cone, checkout["with"]["sparse-checkout"].split())
                self.assertEqual("0", checkout["with"]["fetch-depth"])  # both diff from the merge base
                recovery = steps[steps.index(checkout) + 1]
                self.assertEqual(" ".join(cone), recovery["env"]["SPARSE_PATTERNS"])


class GateReportsEverywhere(unittest.TestCase):
    def test_pull_requests_and_merge_groups_start_the_workflow_unfiltered(self):
        triggers = DOC["on"]
        self.assertEqual(
            {"types": ["opened", "synchronize", "reopened", "ready_for_review"]}, triggers["pull_request"]
        )
        self.assertEqual({"types": ["checks_requested"]}, triggers["merge_group"])

    def test_the_gate_is_a_literal_named_job_over_scope_and_check(self):
        self.assertEqual("Backend Go gate", GATE["name"])
        self.assertEqual(["port-task-tests", "check"], GATE["needs"])
        condition = GATE["if"]
        # It must run after a failed or skipped need, and after a cancelled merge group.
        self.assertIn("always()", condition)
        self.assertIn("github.event_name == 'merge_group' ||", condition)
        self.assertIn("github.event_name == 'pull_request' && !cancelled()", condition)
        self.assertEqual(1, len(GATE["steps"]))
        self.assertNotIn("if", GATE["steps"][0])

    def test_both_scopes_write_an_explicit_verdict_from_git(self):
        steps = {step.get("id"): step for step in DOC["jobs"]["port-task-tests"]["steps"]}
        pull_request = steps["scope"]["run"]
        self.assertIn('scripts/changed-files --null "origin/$BASE_REF...$HEAD_SHA"', pull_request)
        self.assertIn('echo "go_changed=$go_changed" >> "$GITHUB_OUTPUT"', pull_request)
        self.assertNotIn("gh api", pull_request)  # every pull request runs this: no API quota
        # The fetch-depth 0 checkout already fetched every branch head; a
        # redundant live fetch on this hot path is a github.com outage timeout.
        self.assertNotIn("git fetch", pull_request)
        self.assertIn('echo "go_changed=$go_changed" >> "$GITHUB_OUTPUT"', steps["merge-group-scope"]["run"])

    def test_make_check_runs_in_scope_and_skips_only_on_a_literal_verdict(self):
        condition = DOC["jobs"]["check"]["if"]
        self.assertIn(
            "github.event_name == 'pull_request' && needs.port-task-tests.outputs.go_changed == 'true'", condition
        )
        self.assertIn(
            "github.event_name == 'merge_group' && needs.port-task-tests.outputs.go_changed != 'false'", condition
        )


class PortTasksCheckoutRecovery(unittest.TestCase):
    def test_port_tasks_full_history_checkout_retries_through_a_github_outage(self):
        """SCA-10773: a brief github.com outage must not red a main-push port-tasks run.

        Backend Go Checks run 50374238184 attempt 1 (port-tasks job
        155408839926, push on main) failed inside actions/checkout's
        full-history ref fetch with `fatal: unable to access
        'https://github.com/BasedHardware/omi/': Failed to connect to
        github.com port 443 after 16 ms: Could not connect to server` across
        all three built-in retries; attempt 2 of the same commit passed.
        actions/checkout's retries span only ~40s, and the fetch-depth 0
        checkout had no recovery step, so a brief outage redded the job. The
        recovery must restore full branch history for the first-parent range
        instead of retrying at a shallow depth.
        """
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertEqual(port_tasks_checkout_recovery_gaps(text), [])
        for tamper, replacement in (
            ("continue-on-error: true", "continue-on-error: false"),
            ("if: steps.checkout.outcome == 'failure'", "if: success()"),
            ("fetch-depth: 0", "fetch-depth: 1"),
            ("TARGET_SHA: ${{ github.sha }}", "TARGET_SHA: ${{ github.ref }}"),
            ("retry_deadline=$(( SECONDS + 480 ))", "retry_deadline=$(( SECONDS + 60 ))"),
            ("while :; do", "for attempt in 1 2 3; do"),
            ("sleep_for=$(( remaining / 2 ))", "sleep_for=$remaining"),
            ("git checkout --progress --force", "git checkout"),
            ("git diff --quiet HEAD --", "true"),
            ("exit 1", "exit 0"),
        ):
            self.assertIn(tamper, text)
            with self.subTest(tamper=tamper):
                self.assertTrue(port_tasks_checkout_recovery_gaps(text.replace(tamper, replacement)), tamper)


if __name__ == "__main__":
    unittest.main()
