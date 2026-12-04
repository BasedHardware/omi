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


if __name__ == "__main__":
    unittest.main()
