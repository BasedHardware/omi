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


def run_gate(scope_result, go_changed, check_result, event="pull_request", images="", images_result="skipped"):
    env = {
        "PATH": os.environ["PATH"],
        "SCOPE_RESULT": scope_result,
        "GO_CHANGED": go_changed,
        "CHECK_RESULT": check_result,
        "GITHUB_EVENT_NAME": event,
        "IMAGES": images,
        "IMAGES_RESULT": images_result,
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

    def test_a_merge_group_needs_its_planned_image_builds(self):
        plan = '["backend-go/Dockerfile.apid"]'
        for images, images_result, code in (
            (plan, "success", 0),
            ("[]", "skipped", 0),
            (plan, "failure", 1),
            (plan, "cancelled", 1),
            (plan, "skipped", 1),
            ("", "skipped", 1),  # the scope wrote no plan
        ):
            with self.subTest(images=images, images_result=images_result):
                result = run_gate("success", "true", "success", "merge_group", images, images_result)
                self.assertEqual(result.returncode, code)
        # A root .dockerignore change is outside Go scope and still builds images.
        self.assertEqual(run_gate("success", "false", "skipped", "merge_group", plan, "failure").returncode, 1)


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


class TestResultCache(unittest.TestCase):
    """What a pull request may replay from the nightly run, and when it may not."""

    CHECK = DOC["jobs"]["check"]
    STEPS = {step["name"]: step for step in CHECK["steps"] if "name" in step}

    def count(self, nightly="", go_uncached="", kill_switch=""):
        """Evaluate the GO_TEST_COUNT expression; && and || short-circuit as Python's do."""
        text = self.STEPS["make check"]["env"]["GO_TEST_COUNT"].removeprefix("${{").removesuffix("}}")
        for name, value in (
            ("vars.GO_TEST_COUNT", kill_switch),
            ("inputs.nightly_main_sha", nightly),
            ("needs.port-task-tests.outputs.go_uncached", go_uncached),
        ):
            text = text.replace(name, repr(value))
        return eval(text.replace("&&", " and ").replace("||", " or ").strip(), {"__builtins__": {}})

    def test_only_a_decided_module_only_change_replays_cached_passes(self):
        self.assertEqual("", self.count(go_uncached="false"))
        self.assertEqual("-count=1", self.count(go_uncached="true"))
        self.assertEqual("-count=1", self.count(go_uncached=""))  # the scope job wrote no verdict
        self.assertEqual("-count=1", self.count(go_uncached="false", kill_switch="-count=1"))

    def test_the_nightly_runs_every_test_and_keeps_the_passes(self):
        # -count=1 would run them too, but the go command then stores nothing.
        self.assertEqual("", self.count(nightly="a" * 40))
        discard = self.STEPS["Discard cached test results before the nightly run"]
        self.assertEqual("inputs.nightly_main_sha != ''", discard["if"])
        self.assertEqual("go clean -testcache", discard["run"])

    def test_steps_run_in_the_order_the_cache_and_fail_fast_need(self):
        names = [step.get("name") or step["uses"].split("@")[0] for step in self.CHECK["steps"]]
        order = [
            "Restore Go build and lint caches",
            "make lint",
            "Install firebase-tools",
            "Discard cached test results before the nightly run",
            "Give the module's files content-derived mtimes",
            "make check",
            "Save Go build and lint caches from the nightly main run",
        ]
        self.assertEqual(order, [name for name in names if name in order])
        self.assertEqual(names.index("make check"), names.index(order[4]) + 1)
        self.assertEqual("python3 scripts/content_mtimes.py", self.STEPS[order[4]]["run"])
        self.assertEqual("make lint", self.STEPS["make lint"]["run"])
        self.assertEqual("make -o lint check", self.STEPS["make check"]["run"])

    def test_both_scopes_publish_the_verdict(self):
        job = DOC["jobs"]["port-task-tests"]
        steps = {step.get("id"): step for step in job["steps"]}
        for step_id in ("scope", "merge-group-scope"):
            self.assertIn(f"steps.{step_id}.outputs.go_uncached", job["outputs"]["go_uncached"])
            self.assertIn("--uncached-only", steps[step_id]["run"])
            self.assertIn('echo "go_uncached=$go_uncached" >> "$GITHUB_OUTPUT"', steps[step_id]["run"])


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
        self.assertEqual(["port-task-tests", "check", "images"], GATE["needs"])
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


if __name__ == "__main__":
    unittest.main()
