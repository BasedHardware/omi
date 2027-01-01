#!/usr/bin/env python3
"""Hermetic fixtures for the CI inventory and budget ratchet."""

import copy
import json
import tempfile
import unittest
from pathlib import Path

from check_ci_budget import PR_SLIM_RUNNER, SLIM_RUNNER, inventory, refresh, totals, trigger_widened, validate

WORKFLOW = """name: Fixture
on:
  pull_request:
    branches: main
jobs:
  test:
    runs-on: ubuntu-latest
    steps: []
"""
MERGE_GROUP_WORKFLOW = WORKFLOW.replace(
    "  pull_request:\n    branches: main\n",
    "  pull_request:\n    branches: main\n  merge_group:\n    types: [checks_requested]\n",
)
PUSH_WORKFLOW = WORKFLOW.replace(
    "  pull_request:\n    branches: main\n",
    "  pull_request:\n    branches: main\n  push:\n    branches: main\n",
)


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / ".github/workflows/fixture.yml"
        self.path.parent.mkdir(parents=True)
        self.path.write_text(WORKFLOW)
        refresh(self.root)
        self.base = json.loads((self.root / ".github/ci-budget.yaml").read_text())

    def save(self, data):
        (self.root / ".github/ci-budget.yaml").write_text(json.dumps(data))

    def test_current_inventory_passes(self):
        self.assertEqual(validate(self.root, self.base), [])

    def test_new_workflow_and_job_require_inventory(self):
        (self.path.parent / "new.yml").write_text(WORKFLOW)
        self.assertIn("inventory IDs differ", " ".join(validate(self.root, self.base)))
        refresh(self.root)
        self.assertIn("new entry needs reviewed rationale", " ".join(validate(self.root, self.base)))

    def test_widened_trigger_needs_refresh_and_rationale(self):
        self.path.write_text(WORKFLOW.replace("branches: main", "branches: [main, develop]"))
        self.assertIn("stale triggers", " ".join(validate(self.root, self.base)))
        refresh(self.root)
        self.assertIn("rationale change", " ".join(validate(self.root, self.base)))

    def test_removing_only_optional_call_inputs_does_not_widen_triggers(self):
        optional = {"type": "boolean", "default": "false"}
        required = {"type": "string", "required": "true"}
        before = {"workflow_call": {"inputs": {"flag": optional, "ref": required}}}
        after = {"workflow_call": {"inputs": {"ref": required}}}
        self.assertFalse(trigger_widened(before, after))
        self.assertTrue(trigger_widened(after, before))
        self.assertTrue(trigger_widened(before, {"workflow_call": {"inputs": {"flag": optional}}}))
        self.assertTrue(trigger_widened(before, {"workflow_call": {"inputs": {"ref": optional}}}))
        self.assertTrue(trigger_widened(before, {**after, "push": {}}))

    def test_dispatch_help_refresh_keeps_reviewed_job_budget(self):
        workflow = WORKFLOW.replace(
            "  pull_request:\n    branches: main",
            "  workflow_dispatch:\n    inputs:\n      flag:\n        description: Old help\n"
            "        type: boolean\n        default: false",
        )
        self.path.write_text(workflow)
        refresh(self.root)
        inventory_path = self.root / ".github/ci-budget.yaml"
        base = json.loads(inventory_path.read_text())
        updated = workflow.replace("Old help", "New help")
        self.path.write_text(updated)
        self.assertIn("stale triggers", " ".join(validate(self.root, base)))

        def check(source):
            self.path.write_text(source)
            refresh(self.root)
            data = json.loads(inventory_path.read_text())
            data["workflows"]["fixture.yml"]["rationale"] = "Updated help for the manual flag."
            self.save(data)
            return validate(self.root, base)

        self.assertEqual(check(updated), [])
        for change in (updated.replace("false", "true"), updated.replace("flag:", "other:")):
            self.assertIn("trigger change needs explicit budget", " ".join(check(change)))

    def test_dispatch_modes_only_charge_jobs_that_can_receive_the_new_mode(self):
        workflow = """name: Fixture
on:
  workflow_dispatch:
    inputs:
      mode:
        type: choice
        default: standard
        options: [standard, env, env-inverse]
      dry_run:
        type: boolean
        default: 'false'
jobs:
  test:
    if: inputs.mode == 'env' || inputs.mode == 'env-inverse'
    runs-on: ubuntu-latest
    steps: []
  deploy:
    if: inputs.mode != 'env' && inputs.mode != 'env-inverse'
    runs-on: ubuntu-latest
    steps: []
"""
        self.path.write_text(workflow)
        refresh(self.root)
        self.base = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        expanded = workflow.replace(
            "options: [standard, env, env-inverse]",
            "options: [standard, env, env-inverse, t4]\n      t4_operation:\n        type: choice\n        default: plan\n        options: [plan, apply]",
        )

        def check(source):
            self.path.write_text(source)
            refresh(self.root)
            data = json.loads((self.root / ".github/ci-budget.yaml").read_text())
            data["workflows"]["fixture.yml"]["rationale"] = "Manual T4 plan and apply use only the deploy job"
            self.save(data)
            return validate(self.root, self.base)

        errors = check(expanded)
        self.assertEqual(errors, ["fixture.yml/deploy: trigger change needs explicit budget or expected-runs change"])
        data = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        data["jobs"]["fixture.yml/deploy"]["expected_runs_per_day"] += 2
        data["jobs"]["fixture.yml/deploy"]["rationale"] = "Reserve manual T4 plan and apply"
        self.save(data)
        self.assertEqual(validate(self.root, self.base), [])

        # Ambiguous or changed guards, input semantics and indirect input reads
        # retain the existing numerical-budget requirement.
        rejected = {
            "changed guard": expanded.replace("inputs.mode == 'env-inverse'", "inputs.mode == 't4'"),
            "negative guard": expanded.replace("inputs.mode == 'env' || inputs.mode == 'env-inverse'", "inputs.mode != 'standard'"),
            "default changed": expanded.replace("default: standard", "default: t4"),
            "other input semantics": expanded.replace("default: 'false'", "default: 'true'"),
            "required input": expanded.replace("t4_operation:\n", "t4_operation:\n        required: true\n"),
            "direct new input": expanded.replace("    steps: []", "    env:\n      OP: ${{ inputs.t4_operation }}\n    steps: []", 1),
            "case-insensitive new input": expanded.replace("    steps: []", "    env:\n      OP: ${{ INPUTS.T4_OPERATION }}\n    steps: []", 1),
            "unwrapped step condition": expanded.replace("    steps: []", "    steps:\n      - if: inputs.t4_operation == 'apply'\n        run: echo selected", 1),
            "workflow env input": expanded.replace("jobs:\n", "env:\n  OP: ${{ inputs.t4_operation }}\njobs:\n"),
            "indexed input": expanded.replace("    steps: []", "    env:\n      OP: ${{ inputs['t4_operation'] }}\n    steps: []", 1),
            "serialized inputs": expanded.replace("    steps: []", "    env:\n      OP: ${{ toJSON(inputs) }}\n    steps: []", 1),
            "serialized event": expanded.replace("    steps: []", "    env:\n      OP: ${{ tojson(github.event) }}\n    steps: []", 1),
            "raw event file": expanded.replace("    steps: []", "    steps:\n      - run: cat \"$GITHUB_EVENT_PATH\"", 1),
            "event path context": expanded.replace("    steps: []", "    env:\n      EVENT: ${{ github.event_path }}\n    steps: []", 1),
            "additional event": expanded.replace("on:\n", "on:\n  push:\n    branches: [main]\n", 1),
            "new mode matches case-insensitively": expanded.replace("options: [standard, env, env-inverse, t4]", "options: [standard, env, env-inverse, t4, ENV]"),
        }
        for name, source in rejected.items():
            with self.subTest(name=name):
                self.assertIn("fixture.yml/test: trigger change needs explicit budget or expected-runs change", check(source))

    def test_push_path_widening_does_not_raise_pr_day_budget(self):
        workflow = WORKFLOW.replace(
            "  pull_request:\n    branches: main\n",
            "  pull_request:\n    branches: main\n  push:\n    branches: [main]\n    paths: ['src/**']\n",
        )
        self.path.write_text(workflow)
        refresh(self.root)
        self.base = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        widened = workflow.replace("    paths: ['src/**']", "    paths: ['src/**', '.github/actions/**']")
        self.path.write_text(widened)
        refresh(self.root)
        data = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        data["workflows"]["fixture.yml"]["rationale"] = "Push paths cover another reviewed source without changing PR traffic"
        self.save(data)
        self.assertEqual(validate(self.root, self.base), [])

    def test_push_path_widening_is_budgeted_when_pr_scope_reads_it(self):
        workflow = WORKFLOW.replace(
            "  test:\n    runs-on:",
            "  test:\n    if: needs.ci-tier.outputs.applies == 'true'\n    runs-on:",
        ).replace(
            "  pull_request:\n    branches: main\n",
            "  pull_request:\n    branches: main\n  push:\n    branches: [main]\n    paths: ['src/**']\n",
        )
        self.path.write_text(workflow)
        refresh(self.root)
        baseline = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        baseline["workflows"]["fixture.yml"]["pr_scope_uses_push_paths"] = True
        self.save(baseline)
        self.base = baseline

        widened = workflow.replace("paths: ['src/**']", "paths: ['src/**', '.github/actions/**']")
        self.path.write_text(widened)
        refresh(self.root)
        data = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        data["workflows"]["fixture.yml"]["rationale"] = "The PR applicability resolver reads push paths"
        self.save(data)
        self.assertIn(
            "push path widening changes PR scope",
            " ".join(validate(self.root, self.base)),
        )

        data["jobs"]["fixture.yml/test"]["expected_runs_per_day"] += 1
        data["jobs"]["fixture.yml/test"]["rationale"] = "One extra daily PR is reserved for the new scoped path"
        self.save(data)
        self.assertEqual(validate(self.root, self.base), [])

    def test_push_trigger_with_guarded_existing_job_does_not_add_pr_budget(self):
        baseline = WORKFLOW.replace(
            "  test:\n    runs-on: ubuntu-latest",
            "  test:\n    if: github.event_name != 'pull_request' || !github.event.pull_request.draft\n"
            "    runs-on: ubuntu-latest",
        )
        self.path.write_text(baseline)
        refresh(self.root)
        self.base = json.loads((self.root / ".github/ci-budget.yaml").read_text())

        updated = baseline.replace(
            "  pull_request:\n    branches: main\n",
            "  pull_request:\n    branches: main\n  push:\n    branches: [main]\n",
        ).replace(
            "    if: github.event_name != 'pull_request' || !github.event.pull_request.draft",
            "    if: (github.event_name != 'pull_request' || !github.event.pull_request.draft) "
            "&& github.event_name != 'push'",
        )
        self.path.write_text(updated)
        refresh(self.root)
        data = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        data["workflows"]["fixture.yml"]["rationale"] = "A dedicated push-only job owns the added trigger"
        data["jobs"]["fixture.yml/test"]["rationale"] = "The existing job explicitly excludes new push events"
        self.save(data)
        self.assertEqual(validate(self.root, self.base), [])

    def test_push_trigger_skips_jobs_pinned_to_another_event(self):
        baseline = MERGE_GROUP_WORKFLOW + """  pr-only:
    if: github.event_name == 'pull_request' && !github.event.pull_request.draft
    runs-on: ubuntu-latest
    steps: []
  either:
    if: github.event_name == 'pull_request' || github.event_name == 'schedule'
    runs-on: ubuntu-latest
    steps: []
"""
        self.path.write_text(baseline)
        refresh(self.root)
        self.base = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        self.path.write_text(baseline.replace(
            "  merge_group:\n    types: [checks_requested]\n",
            "  push:\n    branches: main\n",
        ))
        refresh(self.root)
        data = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        data["workflows"]["fixture.yml"]["rationale"] = "Push replaces the merge group"
        self.save(data)
        errors = validate(self.root, self.base)
        self.assertIn("fixture.yml/test: trigger change needs explicit budget or expected-runs change", errors)
        self.assertIn("fixture.yml/either: trigger change needs explicit budget or expected-runs change", errors)
        self.assertNotIn("fixture.yml/pr-only: trigger change needs explicit budget or expected-runs change", errors)

    def test_draft_guard_defers_heavy_check_until_ready_without_budget_expansion(self):
        updated = WORKFLOW.replace(
            "  pull_request:\n    branches: main",
            "  pull_request:\n    branches: main\n    types: [opened, synchronize, reopened, ready_for_review]",
        ).replace(
            "  test:\n    runs-on: ubuntu-latest",
            "  test:\n    if: ${{ github.event_name != 'pull_request' || !github.event.pull_request.draft }}\n    runs-on: ubuntu-latest",
        )
        self.path.write_text(updated)
        refresh(self.root)
        data = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        data["workflows"]["fixture.yml"]["rationale"] = "Draft PRs defer the same check until ready_for_review"
        self.save(data)
        self.assertEqual(validate(self.root, self.base), [])

    def test_draft_guard_does_not_hide_matrix_expansion(self):
        updated = WORKFLOW.replace(
            "  pull_request:\n    branches: main",
            "  pull_request:\n    branches: main\n    types: [opened, synchronize, reopened, ready_for_review]",
        ).replace(
            "  test:\n    runs-on: ubuntu-latest",
            "  test:\n    if: ${{ github.event_name != 'pull_request' || !github.event.pull_request.draft }}\n"
            "    strategy:\n      matrix:\n        shard: [1, 2]\n    runs-on: ubuntu-latest",
        )
        self.path.write_text(updated)
        refresh(self.root)
        self.assertIn("expanded job needs explicit budget", " ".join(validate(self.root, self.base)))

    def test_draft_guard_does_not_hide_budget_raise_without_rationale(self):
        updated = WORKFLOW.replace(
            "  pull_request:\n    branches: main",
            "  pull_request:\n    branches: main\n    types: [opened, synchronize, reopened, ready_for_review]",
        ).replace(
            "  test:\n    runs-on: ubuntu-latest",
            "  test:\n    if: ${{ github.event_name != 'pull_request' || !github.event.pull_request.draft }}\n"
            "    runs-on: ubuntu-latest",
        )
        self.path.write_text(updated)
        refresh(self.root)
        data = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        data["jobs"]["fixture.yml/test"]["budget_p50_minutes"] += 1
        self.save(data)
        self.assertIn("rationale change", " ".join(validate(self.root, self.base)))

    def test_ready_event_without_draft_guard_still_needs_budget_change(self):
        updated = WORKFLOW.replace(
            "  pull_request:\n    branches: main",
            "  pull_request:\n    branches: main\n    types: [opened, synchronize, reopened, ready_for_review]",
        ).replace(
            "  test:\n    runs-on: ubuntu-latest",
            "  test:\n    if: always()\n    runs-on: ubuntu-latest",
        )
        self.path.write_text(updated)
        refresh(self.root)
        self.assertIn("explicit budget or expected-runs change", " ".join(validate(self.root, self.base)))

    def test_matrix_expansion_needs_budget_and_rationale(self):
        self.path.write_text(WORKFLOW.replace("    steps: []", "    strategy:\n      matrix:\n        shard: [1, 2]\n    steps: []"))
        refresh(self.root)
        data = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        key = "fixture.yml/test"
        data["jobs"][key]["rationale"] = "New matrix coverage"
        self.save(data)
        self.assertIn("explicit budget", " ".join(validate(self.root, self.base)))
        data["jobs"][key]["budget_p50_minutes"] += 1
        self.save(data)
        self.assertEqual(validate(self.root, self.base), [])

    def test_dynamic_matrix_uses_its_declared_runner_bound(self):
        workflow = WORKFLOW.replace(
            "    steps: []",
            "    strategy:\n      max-parallel: 8\n      matrix:\n        shard: ${{ fromJSON(needs.plan.outputs.shards) }}\n    steps: []",
        )
        (self.path.parent / "fixture.yml").write_text(workflow)
        job = inventory(self.root)["jobs"]["fixture.yml/test"]
        self.assertEqual(job["matrix_size"], 8)
        self.assertEqual(job["runner_counts"], {"linux": 8})

    def test_move_to_slim_runner_needs_rationale_but_no_budget_change(self):
        for slim in (SLIM_RUNNER, PR_SLIM_RUNNER):
            with self.subTest(slim=slim):
                self.path.write_text(WORKFLOW.replace("ubuntu-latest", slim))
                self.save(copy.deepcopy(self.base))
                refresh(self.root)
                self.assertEqual(validate(self.root, self.base), ["fixture.yml/test: structural or budget change needs rationale change"])
                data = json.loads((self.root / ".github/ci-budget.yaml").read_text())
                data["jobs"]["fixture.yml/test"]["rationale"] = "Moved to ubuntu-slim."
                self.save(data)
                self.assertEqual(validate(self.root, self.base), [])

    def test_runner_upgrade_needs_budget_and_rationale(self):
        self.path.write_text(WORKFLOW.replace("ubuntu-latest", "macos-latest"))
        refresh(self.root)
        data = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        data["jobs"]["fixture.yml/test"]["rationale"] = "macOS coverage"
        self.save(data)
        self.assertIn("explicit budget", " ".join(validate(self.root, self.base)))

    def test_budget_raise_needs_rationale(self):
        data = copy.deepcopy(self.base)
        data["jobs"]["fixture.yml/test"]["budget_p50_minutes"] += 1
        self.save(data)
        self.assertIn("rationale change", " ".join(validate(self.root, self.base)))

    def test_cap_rejects_total(self):
        data = copy.deepcopy(self.base)
        data["jobs"]["fixture.yml/test"]["expected_runs_per_day"] = 10
        data["caps"]["pr_linux_minutes_per_day"] = 1
        data["caps_rationale"] = "Intentional fixture"
        self.save(data)
        self.assertIn("exceeds cap", " ".join(validate(self.root, self.base)))

    def test_pr_dispatcher_preserves_reusable_worker_cost(self):
        data = copy.deepcopy(self.base)
        expected = totals(data)[0]
        data["workflows"]["fixture.yml"]["triggers"] = {"workflow_call": {}}
        data["workflows"]["dispatcher.yml"] = {"triggers": {"pull_request": {}}}
        call = dict(data["jobs"]["fixture.yml/test"], reusable="./.github/workflows/fixture.yml",
                    runner_counts={"reusable": 1})
        data["jobs"]["dispatcher.yml/call"] = call
        self.assertEqual(totals(data)[0], expected)

    def test_dispatcher_sample_and_critical_path_include_called_jobs(self):
        self.path.write_text(WORKFLOW.replace("pull_request:", "workflow_call:").replace("    branches: main\n", ""))
        dispatcher = self.path.parent / "dispatcher.yml"
        dispatcher.write_text("""name: Dispatcher
on: pull_request
jobs:
  route:
    runs-on: ubuntu-slim
    steps: []
  call:
    name: Priority
    needs: route
    uses: BasedHardware/omi/.github/workflows/fixture.yml@main
  gate:
    runs-on: ubuntu-slim
    needs: call
    steps: []
""")
        runs, jobs = self.root / "runs", self.root / "jobs"
        runs.write_text("1\tDispatcher\n2\tDispatcher\n")
        jobs.write_text("".join(f"{run}\tPriority / test\tsuccess\t2026-01-01T00:00:00Z\t2026-01-01T00:04:00Z\n"
                                for run in (1, 2)))
        data = refresh(self.root, (runs, jobs), reseed=True)
        self.assertEqual(data["jobs"]["fixture.yml/test"]["expected_runs_per_day"], 2)
        self.assertEqual(totals(data)[1], 15)

    def test_refresh_preserves_human_fields(self):
        data = copy.deepcopy(self.base)
        data["jobs"]["fixture.yml/test"]["rationale"] = "Human reason"
        self.save(data)
        self.path.write_text(WORKFLOW.replace("branches: main", "branches: develop"))
        fresh = refresh(self.root)
        self.assertEqual(fresh["jobs"]["fixture.yml/test"]["rationale"], "Human reason")
        self.assertEqual(fresh["workflows"]["fixture.yml"]["triggers"]["pull_request"]["branches"], "develop")

    def test_signal_uses_dependency_graph_even_when_jobs_are_out_of_order(self):
        data = copy.deepcopy(self.base)
        job = data["jobs"]["fixture.yml/test"]
        job["needs"] = ["setup"]
        setup = copy.deepcopy(job)
        setup["needs"] = []
        setup["budget_p50_minutes"] = 3
        data["jobs"]["fixture.yml/setup"] = setup
        self.assertEqual(totals(data)[1], 8)

    def test_additional_nightly_frequency_preserves_pr_total_and_caps(self):
        data = copy.deepcopy(self.base)
        row = data["jobs"]["fixture.yml/test"]
        before = totals(data)
        row["expected_runs_per_day"] += 1
        row["expected_nightly_runs_per_day"] = 1
        row["rationale"] = "One additional nightly, separate from the unchanged PR forecast"
        self.save(data)
        self.assertEqual(totals(data), before)
        self.assertEqual(validate(self.root, self.base), [])
        self.assertEqual(refresh(self.root)["jobs"]["fixture.yml/test"]["expected_nightly_runs_per_day"], 1)
        reseeded = refresh(self.root, reseed=True)
        self.assertEqual(reseeded["jobs"]["fixture.yml/test"]["expected_runs_per_day"], 2)
        self.assertEqual(totals(reseeded), before)

    def test_merge_group_forecast_is_separate_from_pr_frequency(self):
        self.path.write_text(MERGE_GROUP_WORKFLOW)
        refresh(self.root)
        data = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        row = data["jobs"]["fixture.yml/test"]
        row["expected_merge_group_runs_per_day"] = 4
        row["rationale"] = "Forecast four merge-group checks per day separately from PR events"
        data["workflows"]["fixture.yml"]["rationale"] = "Fixture workflow with a reviewed merge-group forecast"
        self.save(data)

        self.assertEqual(validate(self.root, self.base), [])
        self.assertEqual(totals(data)[0]["linux"], row["budget_p50_minutes"] * 5)
        self.assertEqual(refresh(self.root)["jobs"]["fixture.yml/test"]["expected_merge_group_runs_per_day"], 4)

    def test_fail_fast_merge_group_gate_preserves_existing_run_forecast(self):
        old_if = "${{ (github.event_name != 'pull_request' || !github.event.pull_request.draft) && !cancelled() }}"
        fail_fast_if = "${{ always() && (github.event_name != 'pull_request' || !github.event.pull_request.draft) && (github.event_name == 'merge_group' || !cancelled()) }}"
        self.path = self.path.rename(self.path.with_name("backend-hermetic-e2e.yml"))
        job = "  test:\n    runs-on: ubuntu-latest\n"
        old_workflow = MERGE_GROUP_WORKFLOW.replace(
            job, f"  merge-gate:\n    if: {old_if}\n    runs-on: ubuntu-latest\n"
        )
        self.path.write_text(old_workflow)
        refresh(self.root)
        base = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        key = "backend-hermetic-e2e.yml/merge-gate"
        base["jobs"][key]["rationale"] = "Required gate runs once for each existing workflow event"
        self.save(base)
        self.base = copy.deepcopy(base)

        fail_fast_workflow = old_workflow.replace(f"if: {old_if}", f"if: {fail_fast_if}")
        self.path.write_text(fail_fast_workflow)
        refresh(self.root)
        data = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        data["jobs"][key]["rationale"] = (
            "Required gate survives merge-group fail-fast cancellation without adding workflow runs"
        )
        self.save(data)
        self.assertEqual(validate(self.root, self.base), [])

        # Keep the exception narrow: an unrelated always-on broadening still
        # needs an explicit run or budget forecast.
        self.path.write_text(fail_fast_workflow.replace(fail_fast_if, "${{ always() }}"))
        refresh(self.root)
        data = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        data["jobs"][key]["rationale"] = "Unconditionally active gate"
        self.save(data)
        self.assertIn(
            "expanded job needs explicit budget or expected-runs change",
            " ".join(validate(self.root, self.base)),
        )

    def test_emulator_proofs_gate_cancellation_guard_preserves_existing_run_forecast(self):
        old_if = "${{ always() && (github.event_name != 'pull_request' || !github.event.pull_request.draft) }}"
        cancel_guard_if = "${{ always() && (github.event_name != 'pull_request' || !github.event.pull_request.draft) && (github.event_name == 'merge_group' || !cancelled()) }}"
        self.path = self.path.rename(self.path.with_name("backend-emulator-proofs.yml"))
        job = "  test:\n    runs-on: ubuntu-latest\n"
        old_workflow = MERGE_GROUP_WORKFLOW.replace(
            job, f"  emulator-proofs-gate:\n    if: {old_if}\n    runs-on: ubuntu-latest\n"
        )
        self.path.write_text(old_workflow)
        refresh(self.root)
        base = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        key = "backend-emulator-proofs.yml/emulator-proofs-gate"
        base["jobs"][key]["rationale"] = "Required gate runs once for each existing workflow event"
        self.save(base)
        self.base = copy.deepcopy(base)

        guarded_workflow = old_workflow.replace(f"if: {old_if}", f"if: {cancel_guard_if}")
        self.path.write_text(guarded_workflow)
        refresh(self.root)
        data = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        data["jobs"][key]["rationale"] = (
            "Superseded pull-request runs leave the gate skipped without adding workflow runs"
        )
        self.save(data)
        self.assertEqual(validate(self.root, self.base), [])

        # Keep the exception narrow: an unrelated always-on broadening still
        # needs an explicit run or budget forecast.
        self.path.write_text(guarded_workflow.replace(cancel_guard_if, "${{ always() }}"))
        refresh(self.root)
        data = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        data["jobs"][key]["rationale"] = "Unconditionally active gate"
        self.save(data)
        self.assertIn(
            "expanded job needs explicit budget or expected-runs change",
            " ".join(validate(self.root, self.base)),
        )

    def test_fail_fast_merge_group_budget_exception_does_not_cover_other_jobs(self):
        old_if = "${{ !cancelled() }}"
        fail_fast_if = "${{ always() && (github.event_name == 'merge_group' || !cancelled()) }}"
        job = "  test:\n    runs-on: ubuntu-latest\n"
        old_workflow = MERGE_GROUP_WORKFLOW.replace(job, f"  test:\n    if: {old_if}\n    runs-on: ubuntu-latest\n")
        self.path.write_text(old_workflow)
        refresh(self.root)
        base = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        key = "fixture.yml/test"
        base["jobs"][key]["rationale"] = "Required test job retains its existing run forecast"
        self.save(base)
        self.base = copy.deepcopy(base)

        self.path.write_text(old_workflow.replace(f"if: {old_if}", f"if: {fail_fast_if}"))
        refresh(self.root)
        data = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        data["jobs"][key]["rationale"] = "Unrelated test job condition was widened"
        self.save(data)
        self.assertIn(
            "expanded job needs explicit budget or expected-runs change",
            " ".join(validate(self.root, self.base)),
        )

    def test_failure_only_merge_group_job_can_have_no_pr_frequency(self):
        fail_if = "${{ failure() && github.event_name == 'merge_group' }}"
        workflow = MERGE_GROUP_WORKFLOW.replace(
            "  test:\n    runs-on: ubuntu-latest\n",
            f"  test:\n    if: {fail_if}\n    runs-on: ubuntu-latest\n",
        )
        self.path.write_text(workflow)
        refresh(self.root)
        data = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        key = "fixture.yml/test"
        data["jobs"][key]["expected_runs_per_day"] = 0
        data["jobs"][key]["expected_runs_class"] = "merge-group-only"
        data["jobs"][key]["expected_merge_group_runs_per_day"] = 2
        data["jobs"][key]["budget_p50_minutes"] = 1
        data["jobs"][key]["rationale"] = "Failure-only coordinator has a reviewed merge-group forecast"
        self.save(data)
        self.base = copy.deepcopy(data)

        self.assertEqual(validate(self.root, self.base), [])

    def test_merge_group_selected_and_noop_forecasts_have_separate_costs(self):
        self.path.write_text(MERGE_GROUP_WORKFLOW)
        refresh(self.root)
        data = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        row = data["jobs"]["fixture.yml/test"]
        row["budget_p50_minutes"] = 5
        row["expected_merge_group_runs_per_day"] = 4
        row["expected_merge_group_noop_runs_per_day"] = 6
        row["merge_group_noop_p50_minutes"] = 0.5
        row["merge_group_p50_minutes"] = 6
        row["rationale"] = "Four selected and six short no-op merge-group runs are budgeted separately"
        data["workflows"]["fixture.yml"]["rationale"] = "Fixture workflow with selected and no-op merge-group forecasts"
        self.save(data)

        self.assertEqual(validate(self.root, self.base), [])
        # One PR run at five minutes, four selected queue runs at six minutes,
        # and six short no-op queue runs at half a minute.
        self.assertEqual(totals(data)[0]["linux"], 32)
        refreshed = refresh(self.root)["jobs"]["fixture.yml/test"]
        self.assertEqual(refreshed["expected_merge_group_noop_runs_per_day"], 6)
        self.assertEqual(refreshed["merge_group_noop_p50_minutes"], 0.5)
        self.assertEqual(refreshed["merge_group_p50_minutes"], 6)

    def test_merge_group_only_job_has_no_pr_run_budget(self):
        self.path.write_text(MERGE_GROUP_WORKFLOW.replace(
            "  test:\n", "  test:\n    if: github.event_name == 'merge_group'\n"
        ))
        refresh(self.root)
        data = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        row = data["jobs"]["fixture.yml/test"]
        row["expected_runs_per_day"] = 0
        row["expected_runs_class"] = "merge-group-only"
        row["expected_merge_group_runs_per_day"] = 60
        row["rationale"] = "This job is scheduled only for merge groups, not PRs"
        data["workflows"]["fixture.yml"]["rationale"] = "Fixture workflow forecasts one daily merge-group-only job"
        self.save(data)
        self.assertEqual(validate(self.root, self.base), [])

    def test_pull_request_skipped_job_has_no_pr_run_budget(self):
        self.path.write_text(MERGE_GROUP_WORKFLOW.replace(
            "  test:\n", "  test:\n    if: github.event_name != 'pull_request'\n"
        ))
        refresh(self.root)
        data = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        row = data["jobs"]["fixture.yml/test"]
        row["expected_runs_per_day"] = 0
        row["expected_merge_group_runs_per_day"] = 60
        row["rationale"] = "Skipped on pull requests; runs only in merge groups"
        data["workflows"]["fixture.yml"]["rationale"] = "Fixture workflow skips its job on pull requests"
        self.save(data)
        self.assertEqual(validate(self.root, self.base), [])
        row["if"] = "github.event_name != 'push'"
        self.save(data)
        self.assertIn("PR job needs nonzero expected runs/day", " ".join(validate(self.root, self.base)))

    def test_merge_group_noop_forecast_requires_nonnegative_runs_and_positive_p50(self):
        self.path.write_text(MERGE_GROUP_WORKFLOW)
        refresh(self.root)
        data = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        row = data["jobs"]["fixture.yml/test"]
        row["expected_merge_group_noop_runs_per_day"] = 2
        row["merge_group_noop_p50_minutes"] = 0
        self.save(data)
        self.assertIn("positive merge-group no-op p50", " ".join(validate(self.root, self.base)))

    def test_queue_inactive_job_can_record_zero_merge_group_runs(self):
        manual_workflow = WORKFLOW.replace(
            "    steps: []", "    if: github.event_name == 'workflow_dispatch'\n    steps: []"
        )
        self.path.write_text(manual_workflow)
        refresh(self.root)
        self.base = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        self.path.write_text(manual_workflow.replace(
            "  pull_request:\n    branches: main\n",
            "  pull_request:\n    branches: main\n  merge_group:\n    types: [checks_requested]\n",
        ))
        refresh(self.root)
        data = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        row = data["jobs"]["fixture.yml/test"]
        row["expected_merge_group_runs_per_day"] = 0
        row["rationale"] = "This manual-only job remains skipped on merge groups"
        data["workflows"]["fixture.yml"]["rationale"] = "Fixture workflow with a reviewed merge-group forecast"
        self.save(data)
        self.assertEqual(validate(self.root, self.base), [])

    def test_merge_group_trigger_requires_a_forecast_or_explicit_rationale(self):
        self.path.write_text(MERGE_GROUP_WORKFLOW)
        refresh(self.root)
        data = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        data["jobs"]["fixture.yml/test"]["rationale"] = self.base["jobs"]["fixture.yml/test"]["rationale"]
        self.save(data)
        self.assertIn("merge_group trigger needs", " ".join(validate(self.root, self.base)))

    def test_nightly_attribution_cannot_hide_existing_pr_cost(self):
        data = copy.deepcopy(self.base)
        row = data["jobs"]["fixture.yml/test"]
        row["expected_nightly_runs_per_day"] = 1
        row["rationale"] = "Attempted reclassification of existing PR frequency"
        self.save(data)
        self.assertIn("cannot reduce the PR forecast", " ".join(validate(self.root, self.base)))

    def test_invalid_nightly_frequency_is_rejected(self):
        for value in (-1, 100, "1"):
            data = copy.deepcopy(self.base)
            data["jobs"]["fixture.yml/test"]["expected_nightly_runs_per_day"] = value
            self.save(data)
            self.assertIn("nightly frequency", " ".join(validate(self.root, self.base)))

    def test_removed_push_trigger_is_a_narrowing_when_other_triggers_are_unchanged(self):
        self.path.write_text(PUSH_WORKFLOW)
        refresh(self.root)
        self.base = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        self.path.write_text(WORKFLOW)
        refresh(self.root)
        self.assertEqual(validate(self.root, self.base), [])

    def test_removed_push_trigger_exemption_rejects_a_schedule_change(self):
        before = PUSH_WORKFLOW.replace(
            "  push:\n    branches: main\n",
            "  push:\n    branches: main\n  schedule:\n    - cron: '0 0 * * *'\n",
        )
        self.path.write_text(before)
        refresh(self.root)
        self.base = json.loads((self.root / ".github/ci-budget.yaml").read_text())

        after = before.replace("  push:\n    branches: main\n", "").replace("'0 0 * * *'", "'0 * * * *'")
        self.path.write_text(after)
        refresh(self.root)

        errors = validate(self.root, self.base)
        self.assertIn("structural or budget change needs rationale change", " ".join(errors))

    def test_dormant_push_only_job_can_have_zero_frequency_after_trigger_removal(self):
        push_only = WORKFLOW.replace(
            "  pull_request:\n    branches: main\n",
            "  pull_request:\n    branches: main\n  push:\n    branches: main\n",
        ).replace(
            "  test:\n    runs-on:",
            "  test:\n    if: github.event_name == 'push'\n    runs-on:",
        )
        self.path.write_text(push_only)
        refresh(self.root)
        self.base = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        self.path.write_text(push_only.replace("  push:\n    branches: main\n", ""))
        refresh(self.root)
        data = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        row = data["jobs"]["fixture.yml/test"]
        row["expected_runs_per_day"] = 0
        row["expected_runs_class"] = "disabled-push-trigger"
        row["rationale"] = "The workflow no longer triggers on push, so this push-only job is dormant"
        self.save(data)
        self.assertEqual(validate(self.root, self.base), [])

    def test_removed_push_job_condition_is_a_narrowing(self):
        before = WORKFLOW.replace(
            "    runs-on: ubuntu-latest\n",
            "    if: ${{ inputs.nightly || github.event_name == 'push' || github.event_name == 'schedule' }}\n"
            "    runs-on: ubuntu-latest\n",
        )
        after = WORKFLOW.replace(
            "    runs-on: ubuntu-latest\n",
            "    if: ${{ inputs.nightly || github.event_name == 'schedule' }}\n"
            "    runs-on: ubuntu-latest\n",
        )
        self.path.write_text(before)
        refresh(self.root)
        self.base = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        self.path.write_text(after)
        refresh(self.root)
        data = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        data["jobs"]["fixture.yml/test"]["rationale"] = "Removed the main push route; schedule and nightly remain"
        self.save(data)
        self.assertEqual(validate(self.root, self.base), [])

    def test_removed_push_job_branch_with_push_specific_predicate_is_a_narrowing(self):
        before = WORKFLOW.replace(
            "    runs-on: ubuntu-latest\n",
            "    if: ${{ !cancelled() && (github.event_name == 'workflow_call' || "
            "(github.event_name == 'push' && needs.publisher.outputs.go_changed == 'true') || "
            "(github.event_name == 'pull_request' && needs.tests.outputs.go_changed == 'true')) }}\n"
            "    runs-on: ubuntu-latest\n",
        )
        after = WORKFLOW.replace(
            "    runs-on: ubuntu-latest\n",
            "    if: ${{ !cancelled() && (github.event_name == 'workflow_call' || "
            "(github.event_name == 'pull_request' && needs.tests.outputs.go_changed == 'true')) }}\n"
            "    runs-on: ubuntu-latest\n",
        )
        self.path.write_text(before)
        refresh(self.root)
        self.base = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        self.path.write_text(after)
        refresh(self.root)
        data = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        data["jobs"]["fixture.yml/test"]["rationale"] = "Removed the push-specific publisher dependency"
        self.save(data)
        self.assertEqual(validate(self.root, self.base), [])

    def test_removed_push_job_branch_and_dependency_are_a_narrowing(self):
        before = WORKFLOW.replace(
            "    runs-on: ubuntu-latest\n",
            "    needs: [publisher, tests]\n"
            "    if: ${{ !cancelled() && (github.event_name == 'workflow_call' || "
            "(github.event_name == 'push' && needs.publisher.outputs.go_changed == 'true') || "
            "(github.event_name == 'pull_request' && needs.tests.outputs.go_changed == 'true')) }}\n"
            "    runs-on: ubuntu-latest\n",
        )
        after = WORKFLOW.replace(
            "    runs-on: ubuntu-latest\n",
            "    needs: [tests]\n"
            "    if: ${{ !cancelled() && (github.event_name == 'workflow_call' || "
            "(github.event_name == 'pull_request' && needs.tests.outputs.go_changed == 'true')) }}\n"
            "    runs-on: ubuntu-latest\n",
        )
        self.path.write_text(before)
        refresh(self.root)
        self.base = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        self.path.write_text(after)
        refresh(self.root)
        data = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        data["jobs"]["fixture.yml/test"]["rationale"] = "Removed the push publisher and dependency"
        self.save(data)
        self.assertEqual(validate(self.root, self.base), [])

    def test_draft_deferral_rejects_widened_remainder_condition(self):
        before = MERGE_GROUP_WORKFLOW.replace(
            "  test:\n    runs-on: ubuntu-latest\n",
            "  test:\n    if: github.event_name == 'merge_group'\n    runs-on: ubuntu-latest\n",
        )
        after = MERGE_GROUP_WORKFLOW.replace(
            "  pull_request:\n",
            "  pull_request:\n    types: [opened, synchronize, reopened, ready_for_review]\n",
        ).replace(
            "  test:\n    runs-on: ubuntu-latest\n",
            "  test:\n    if: ${{ (github.event_name != 'pull_request' || !github.event.pull_request.draft) && "
            "(github.event_name == 'merge_group' || github.event_name == 'pull_request') }}\n"
            "    runs-on: ubuntu-latest\n",
        )
        self.path.write_text(before)
        refresh(self.root)
        self.base = json.loads((self.root / ".github/ci-budget.yaml").read_text())
        self.path.write_text(after)
        refresh(self.root)
        errors = " ".join(validate(self.root, self.base))
        self.assertIn("expanded job needs explicit budget or expected-runs change", errors)


if __name__ == "__main__":
    unittest.main()
