#!/usr/bin/env python3
"""Reject paid GitHub-hosted runner labels in this public repository."""

from __future__ import annotations

import argparse
import re
from pathlib import Path

import yaml

FREE_STANDARD_RUNNER_ALLOWLIST = frozenset({
    "ubuntu-latest", "ubuntu-24.04", "ubuntu-22.04", "ubuntu-slim",
    "macos-15", "macos-14", "macos-26", "macos-latest", "windows-latest", "xcode-27",
})
PAID_RUNNER_LABELS = ("ubuntu-latest-m", "omi-pr-priority-2core")

# Only comparisons can precede the literal runner choices. A dynamic operand
# such as vars.runner || 'ubuntu-latest' could itself select a paid runner.
COMPARISON = r"[(\s]*[\w.]+\s*(?:==|!=)\s*'[^']*'[)\s]*"
CONDITIONAL = re.compile(
    rf"{COMPARISON}(?:(?:&&|\|\|){COMPARISON})*&&\s*'([^']+)'\s*\|\|\s*'([^']+)'"
)


def runner_targets(job: dict) -> list:
    target = job["runs-on"]
    if isinstance(target, list):
        return target
    expression = re.fullmatch(r"\$\{\{\s*(.*?)\s*\}\}", str(target), re.DOTALL)
    if not expression:
        return [target]
    value = expression.group(1)
    if value == "matrix.os":
        matrix = job.get("strategy", {}).get("matrix", {})
        if not isinstance(matrix, dict):
            return []
        axis = matrix.get("os", [])
        include = matrix.get("include", [])
        if not isinstance(axis, list) or not isinstance(include, list):
            return []
        return axis + [row["os"] for row in include if "os" in row]
    choices = CONDITIONAL.fullmatch(value) or re.fullmatch(r"'([^']+)'", value)
    return list(choices.groups()) if choices else []


def validate(root: Path) -> list[str]:
    workflows = root / ".github" / "workflows"
    errors: list[str] = []
    for path in sorted((*workflows.glob("*.yml"), *workflows.glob("*.yaml"))):
        source = path.read_text(encoding="utf-8")
        for line_number, line in enumerate(source.splitlines(), start=1):
            for label in PAID_RUNNER_LABELS:
                if label in line:
                    errors.append(
                        f"{path.relative_to(root)}:{line_number}: paid runner label {label!r} "
                        "is forbidden; public-repository jobs must use a standard runner"
                    )
        workflow = yaml.load(source, Loader=yaml.BaseLoader) or {}
        for name, job in workflow.get("jobs", {}).items():
            if "runs-on" not in job:
                continue  # Reusable workflow call.
            targets = runner_targets(job)
            for label in targets or [job["runs-on"]]:
                if isinstance(label, str) and label in FREE_STANDARD_RUNNER_ALLOWLIST:
                    continue
                if isinstance(label, str) and label in PAID_RUNNER_LABELS and label in source:
                    continue  # Already reported with its line number.
                errors.append(
                    f"{path.relative_to(root)}: job {name}: runs-on target {label!r} "
                    "must resolve to an approved free standard runner"
                )
    return errors


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path.cwd())
    args = parser.parse_args()
    errors = validate(args.root.resolve())
    if errors:
        print("\n".join(errors))
        return 1
    print("GitHub runner cost policy check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
