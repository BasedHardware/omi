#!/usr/bin/env python3
"""Keep required checks present when a PR or merge group changes unrelated files."""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from pathlib import Path

import yaml

# Backend contexts: ruleset 28966904. UI: ruleset 26293389. Mobile: main branch protection.
# "Backend Go gate" is listed before the ruleset admits it, so the workflow is
# already held to the no-path-filter rule on the day an admin adds the context;
# "Release Eligibility" likewise (David 2026-12-19, ANX event:ev-c939df02e00757f5d8bd).
REQUIRED_CONTEXTS = (
    "Backend unit suite",
    "Backend emulator proofs",
    "Backend Go gate",
    "Release Eligibility",
    "UI author approval",
    "Mobile Release Eligibility",
)
WORKFLOWS = Path(__file__).resolve().parents[1] / "workflows"
DEFAULT_TYPES = {
    "pull_request": ("opened", "synchronize", "reopened"),
    "pull_request_target": ("opened", "synchronize", "reopened"),
    "merge_group": ("checks_requested",),
}
PATH_FILTERS = {"paths", "paths-ignore"}


def event_map(value: str | list | dict) -> dict:
    if isinstance(value, dict):
        return value
    events = [value] if isinstance(value, str) else value
    return dict.fromkeys(events, {})


def required_jobs(filename: str, jobs: dict):
    for job_id, job in jobs.items():
        if "uses" in job:
            # Jobs inside reusable workflows get the calling job's name as a prefix.
            continue
        context = job.get("name", job_id)
        if filename == "ui-author-approval.yml" and job_id == "resolve":
            # This job requests or posts the commit status via ui-author-approval.cjs.
            # Its Actions job name is "Request UI approval evaluation".
            context = "UI author approval"
        if context in REQUIRED_CONTEXTS:
            yield context, job


def success_fallback(job: dict) -> bool:
    """Recognize an explicit unconditional success job without evaluating Actions expressions."""
    condition = job.get("if", "true").strip()
    if condition not in {"true", "${{ true }}"} or job.get("needs") or job.get("strategy"):
        return False
    steps = job.get("steps", [])
    return (
        bool(job.get("runs-on"))
        and len(steps) == 1
        and "if" not in steps[0]
        and steps[0].get("run", "").strip() in {"true", "exit 0"}
    )


def covers_trigger(event: str, original: dict, fallback: dict) -> bool:
    """An alternate workflow must cover the same activity types and base branches."""
    default_types = DEFAULT_TYPES[event]
    if not set(original.get("types", default_types)) <= set(fallback.get("types", default_types)):
        return False
    branch_filters = {"branches", "branches-ignore"} & fallback.keys()
    return not branch_filters or all(
        fallback.get(key) == original.get(key) for key in ("branches", "branches-ignore")
    )


def check_workflows(directory: Path) -> list[str]:
    emitters = set()
    filtered = []
    fallbacks = defaultdict(list)

    for path in sorted(directory.glob("*.yml")):
        # BaseLoader preserves unquoted `on` as a string instead of YAML 1.1's True.
        workflow = yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
        triggers = event_map(workflow["on"])
        for context, job in required_jobs(path.name, workflow["jobs"]):
            for event in DEFAULT_TYPES.keys() & triggers.keys():
                emitters.add(context)
                options = triggers[event] or {}
                filters = PATH_FILTERS & options.keys()
                if filters:
                    filtered.append((context, path.name, event, options, filters))
                elif success_fallback(job):
                    fallbacks[context, event].append(options)

    findings = [f"Missing PR or merge-group workflow for required context {context!r}" for context in REQUIRED_CONTEXTS
                if context not in emitters]
    for context, filename, event, options, filters in filtered:
        if any(covers_trigger(event, options, fallback) for fallback in fallbacks[context, event]):
            continue
        keys = ", ".join(sorted(filters))
        findings.append(
            f"{filename}: on.{event} uses {keys} for required check {context!r}. "
            "Move path selection into the job or provide an unfiltered success job with the same check name and event."
        )
    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workflows-dir", type=Path, default=WORKFLOWS)
    args = parser.parse_args()

    findings = check_workflows(args.workflows_dir)
    if findings:
        print("\n".join(findings), file=sys.stderr)
        return 1
    print("Verified required check triggers:")
    for context in REQUIRED_CONTEXTS:
        print(f"  {context}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
