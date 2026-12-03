#!/usr/bin/env python3
"""Hermetic fixtures for the CI inventory and budget ratchet."""

import copy
import json
import tempfile
import unittest
from pathlib import Path

from check_ci_budget import inventory, refresh, totals, validate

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


if __name__ == "__main__":
    unittest.main()
