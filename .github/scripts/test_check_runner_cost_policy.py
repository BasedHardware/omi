#!/usr/bin/env python3
"""Unit tests for check_runner_cost_policy.py."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from check_runner_cost_policy import validate


def write_workflow(root: Path, name: str, runs_on: str) -> None:
    workflows = root / ".github" / "workflows"
    workflows.mkdir(parents=True, exist_ok=True)
    (workflows / name).write_text(
        f"name: fixture\njobs:\n  test:\n    runs-on: {runs_on}\n    steps: []\n",
        encoding="utf-8",
    )


class RunnerCostPolicyTests(unittest.TestCase):
    def test_accepts_standard_public_runner(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for label in (
                "ubuntu-latest", "ubuntu-24.04", "ubuntu-22.04", "ubuntu-slim",
                "macos-15", "macos-14", "macos-26", "macos-latest", "windows-latest", "xcode-27",
            ):
                write_workflow(root, f"{label}.yml", label)
            write_workflow(root, "slim.yml", "${{ vars.OMI_CI_SLIM_DISABLED == 'true' && 'ubuntu-latest' || 'ubuntu-slim' }}")
            self.assertEqual(validate(root), [])

    def test_rejects_paid_runner_label(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_workflow(root, "paid.yml", "ubuntu-latest-m")
            self.assertEqual(
                validate(root),
                [
                    ".github/workflows/paid.yml:4: paid runner label 'ubuntu-latest-m' "
                    "is forbidden; public-repository jobs must use a standard runner"
                ],
            )

    def test_rejects_unapproved_static_and_conditional_runners(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for label in ("omi-pr-priority-2core", "ubuntu-latest-8-cores"):
                for target in (label, "${{ vars.enabled == 'true' && '" + label + "' || 'ubuntu-latest' }}"):
                    with self.subTest(target=target):
                        write_workflow(root, "test.yml", target)
                        self.assertIn(label, " ".join(validate(root)))

    def test_rejects_paid_labels_even_outside_runs_on(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_workflow(root, "test.yml", "ubuntu-latest # ubuntu-latest-m omi-pr-priority-2core")
            self.assertEqual(len(validate(root)), 2)

    def test_checks_matrix_axis_and_include(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for axis, include in (("macos-15", "windows-latest"), ("paid", "ubuntu-latest"), ("ubuntu-latest", "paid")):
                with self.subTest(axis=axis, include=include):
                    write_workflow(root, "test.yaml", "${{ matrix.os }}\n    strategy:\n"
                                   f"      matrix:\n        os: [{axis}]\n        include:\n          - os: {include}")
                    self.assertEqual(bool(validate(root)), "paid" in (axis, include))

    def test_rejects_unresolved_or_mixed_targets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for target in ("${{ matrix.os }}", "${{ vars.runner || 'ubuntu-latest' }}", "[ubuntu-latest, paid]",
                           "{group: paid, labels: ubuntu-latest}", "ubuntu-${{ vars.size }}"):
                with self.subTest(target=target):
                    write_workflow(root, "test.yml", target)
                    self.assertTrue(validate(root))

    def test_checks_yaml_extension(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_workflow(root, "paid.yaml", "ubuntu-latest-m")
            self.assertEqual(len(validate(root)), 1)


if __name__ == "__main__":
    unittest.main()
