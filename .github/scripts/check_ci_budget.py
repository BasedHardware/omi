#!/usr/bin/env python3
"""Offline GitHub Actions inventory and reviewed runner-minute budget gate.

The inventory is JSON (a YAML subset) so refreshes have deterministic diffs.
Only workflow-derived fields are regenerated; the remaining fields are owned by
reviewers. Run with --refresh after editing workflows, then edit new/raised
budgets and their rationale before committing.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
import statistics
import subprocess
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import yaml

INVENTORY = Path(".github/ci-budget.yaml")
DEFAULT_BUDGET = 5
PR_EVENTS = {"pull_request", "pull_request_target"}
DRAFT_SKIP_CONDITION = "github.event_name != 'pull_request' || !github.event.pull_request.draft"
DEFAULT_PULL_REQUEST_TYPES = {"opened", "synchronize", "reopened"}


def normalized(value):
    return json.loads(json.dumps(value, sort_keys=True))


def runner_class(runs_on, uses) -> str:
    if uses:
        return "reusable"
    value = json.dumps(runs_on).lower()
    if "macos" in value or "xcode" in value:
        return "macos"
    if "windows" in value:
        return "windows"
    if "ubuntu" in value or "linux" in value:
        return "linux"
    return "dynamic"


SLIM_RUNNER = "${{ vars.OMI_CI_SLIM_DISABLED == 'true' && 'ubuntu-latest' || 'ubuntu-slim' }}"

PR_SLIM_RUNNER = "${{ github.event_name == 'pull_request' && vars.OMI_CI_SLIM_DISABLED != 'true' && 'ubuntu-slim' || 'ubuntu-latest' }}"


def moved_to_slim(before, after) -> bool:
    """A standard job routed to the one-CPU ubuntu-slim label keeps its Linux forecast."""
    return before == "ubuntu-latest" and after in (SLIM_RUNNER, PR_SLIM_RUNNER)


def matrix_size(strategy) -> int:
    if not isinstance(strategy, dict):
        return 1
    matrix = strategy.get("matrix", {})
    if not isinstance(matrix, dict):
        return 1
    result = 1
    dimensions = 0
    dynamic_dimensions = 0
    for key, values in matrix.items():
        if key not in ("include", "exclude") and isinstance(values, list):
            result *= len(values)
            dimensions += 1
        elif key not in ("include", "exclude") and isinstance(values, str) and "${{" in values:
            dynamic_dimensions += 1
    if isinstance(matrix.get("include"), list):
        result = (result if dimensions else 0) + len(matrix["include"])
    if isinstance(matrix.get("exclude"), list):
        result = max(0, result - len(matrix["exclude"]))
    if dynamic_dimensions:
        # Dynamic matrices must declare a runner budget bound. For the unit
        # suite, the planner and its contract test cap the emitted matrix at
        # this same max-parallel value, so the inventory keeps the safe max.
        maximum = strategy.get("max-parallel")
        if not isinstance(maximum, str) or not maximum.isdigit() or int(maximum) < 1:
            raise ValueError("dynamic workflow matrices require a positive max-parallel budget bound")
        result *= int(maximum)
    return result


def runner_counts(runs_on, strategy, runner, size) -> dict:
    matrix = (strategy or {}).get("matrix", {})
    if runner == "dynamic" and isinstance(matrix, dict) and isinstance(matrix.get("include"), list):
        counts = defaultdict(int)
        for row in matrix["include"]:
            if not isinstance(row, dict):
                return {"dynamic": size}
            possible = [value for value in row.values() if isinstance(value, str) and ("ubuntu" in value or "macos" in value or "windows" in value)]
            if len(possible) != 1:
                return {"dynamic": size}
            counts[runner_class(possible[0], None)] += 1
        return dict(counts)
    return {runner: size}


def inventory(root: Path) -> dict:
    workflows = {}
    jobs = {}
    for path in sorted((root / ".github/workflows").glob("*.y*ml")):
        doc = yaml.load(path.read_text(), Loader=yaml.BaseLoader)
        if not isinstance(doc, dict):
            raise ValueError(f"{path}: expected mapping")
        name = path.name
        trigger = doc.get("on", {})
        if isinstance(trigger, str):
            trigger = {trigger: None}
        if isinstance(trigger, list):
            trigger = {item: None for item in trigger}
        if not isinstance(trigger, dict):
            raise ValueError(f"{path}: invalid trigger")
        workflows[name] = {"name": doc.get("name", name), "triggers": normalized(trigger)}
        for job_id, job in (doc.get("jobs") or {}).items():
            if not isinstance(job, dict):
                raise ValueError(f"{path}: invalid job {job_id}")
            key = f"{name}/{job_id}"
            runner = runner_class(job.get("runs-on"), job.get("uses"))
            size = matrix_size(job.get("strategy"))
            jobs[key] = {
                "display_name": job.get("name", job_id),
                "runner": runner,
                "runner_counts": runner_counts(job.get("runs-on"), job.get("strategy"), runner, size),
                "runs_on": normalized(job.get("runs-on")),
                "reusable": job.get("uses"),
                "if": job.get("if"),
                "needs": normalized(job.get("needs", [])),
                "matrix": normalized((job.get("strategy") or {}).get("matrix", {})),
                "matrix_size": size,
            }
    return {"workflows": workflows, "jobs": jobs}


def sample(dayruns: Path, dayjobs: Path) -> tuple[dict, dict]:
    run_workflows = {}
    counts = defaultdict(int)
    durations = defaultdict(list)
    with dayruns.open() as handle:
        for row in csv.reader(handle, delimiter="\t"):
            if len(row) >= 2:
                run_workflows[row[0]] = row[1]
    with dayjobs.open() as handle:
        for row in csv.reader(handle, delimiter="\t"):
            if len(row) < 5 or row[2] == "skipped":
                continue
            try:
                start = datetime.fromisoformat(row[3].replace("Z", "+00:00"))
                end = datetime.fromisoformat(row[4].replace("Z", "+00:00"))
            except ValueError:
                continue
            if end > start:
                durations[(run_workflows.get(row[0]), row[1])].append((end - start).total_seconds() / 60)
                counts[(run_workflows.get(row[0]), row[1])] += 1
    return counts, durations


def observed(values: dict, workflow: str, display_name: str) -> list:
    """Match concrete matrix job names to their expression-bearing YAML name."""
    pattern = re.compile("^" + ".+?".join(re.escape(part) for part in re.split(r"\$\{\{.*?\}\}", display_name)) + "$")
    return [item for (wf, name), group in values.items() if wf == workflow and pattern.match(name) for item in (group if isinstance(group, list) else [group])]


def reusable_target(job: dict) -> str | None:
    uses = job.get("reusable") or ""
    for prefix in ("./.github/workflows/", "BasedHardware/omi/.github/workflows/"):
        if uses.startswith(prefix):
            return uses[len(prefix):].split("@", 1)[0]
    return None


def pr_workflows(data: dict) -> set[str]:
    reached = {name for name, workflow in data["workflows"].items() if PR_EVENTS.intersection(workflow["triggers"])}
    pending = list(reached)
    while pending:
        caller = pending.pop()
        for key, job in data["jobs"].items():
            target = reusable_target(job)
            if key.split("/", 1)[0] == caller and target in data["workflows"] and target not in reached:
                reached.add(target)
                pending.append(target)
    return reached


def sample_names(data: dict) -> dict:
    """Jobs API nests reusable jobs under the calling run and call-job display name."""
    names = defaultdict(set)
    jobs = defaultdict(list)
    for key, job in data["jobs"].items():
        jobs[key.split("/", 1)[0]].append((key, job))

    def collect(root, workflow, prefix, ancestors):
        for key, job in jobs[workflow]:
            display = prefix + job["display_name"]
            names[key].add((root, display))
            child = reusable_target(job)
            if child in data["workflows"] and child not in ancestors:
                collect(root, child, display + " / ", ancestors | {child})

    for filename, workflow in data["workflows"].items():
        collect(workflow["name"], filename, "", {filename})
    return names


def refresh(root: Path, sample_paths: tuple[Path, Path] | None = None, reseed: bool = False) -> dict:
    path = root / INVENTORY
    prior = json.loads(path.read_text()) if path.exists() else {}
    data = inventory(root)
    old_jobs = prior.get("jobs", {})
    old_workflows = prior.get("workflows", {})
    pr_names = pr_workflows(data)
    aliases = sample_names(data) if sample_paths else {}
    counts, durations = sample(*sample_paths) if sample_paths else ({}, {})
    for name, wf in data["workflows"].items():
        old = old_workflows.get(name, {})
        wf["owner"] = old.get("owner", "CI maintainers")
        wf["rationale"] = old.get("rationale", "Initial workflow inventory")
        if old.get("pr_scope_uses_push_paths") is True:
            wf["pr_scope_uses_push_paths"] = True
    for key, job in data["jobs"].items():
        old = old_jobs.get(key, {})
        workflow = key.split("/", 1)[0]
        minutes = [value for wf, name in aliases.get(key, ()) for value in observed(durations, wf, name)]
        executions = sum(value for wf, name in aliases.get(key, ()) for value in observed(counts, wf, name))
        seeded = max(1, math.ceil(statistics.median(minutes) * 1.25)) if minutes else DEFAULT_BUDGET
        job["budget_p50_minutes"] = seeded if reseed else old.get("budget_p50_minutes", seeded)
        triggers = data["workflows"][workflow]["triggers"]
        pr = workflow in pr_names
        expected = math.ceil(executions / max(1, job["matrix_size"])) if executions else (1 if pr else 0)
        # The sample is a PR day; explicit nightly calls remain additional when
        # re-seeding rather than subtracting from the new PR sample below.
        nightly = old.get("expected_nightly_runs_per_day", 0)
        job["expected_runs_per_day"] = expected + nightly if reseed else old.get("expected_runs_per_day", expected)
        job["expected_runs_class"] = old.get("expected_runs_class", "sampled-pr-day" if executions else ("unsampled-pr-sentinel" if pr else "non-pr"))
        if "expected_nightly_runs_per_day" in old:
            job["expected_nightly_runs_per_day"] = old["expected_nightly_runs_per_day"]
        if "merge_group" in triggers:
            job["expected_merge_group_runs_per_day"] = old.get("expected_merge_group_runs_per_day", 0)
            if "expected_merge_group_noop_runs_per_day" in old:
                job["expected_merge_group_noop_runs_per_day"] = old["expected_merge_group_noop_runs_per_day"]
            if "merge_group_noop_p50_minutes" in old:
                job["merge_group_noop_p50_minutes"] = old["merge_group_noop_p50_minutes"]
            if "merge_group_p50_minutes" in old:
                job["merge_group_p50_minutes"] = old["merge_group_p50_minutes"]
        job["owner"] = old.get("owner", "CI maintainers")
        job["rationale"] = old.get("rationale", "2026-09-26 PR sample p50 x 1.25, rounded up" if minutes else "Unobserved in one-day PR sample; conservative 5-minute placeholder")
    data["schema"] = 1
    data["seed"] = prior.get("seed", "2026-09-26 one-day PR sample; refresh and re-seed after lane/ci-diet merges")
    data["caps"] = prior.get("caps", {"pr_linux_minutes_per_day": 16000, "pr_macos_minutes_per_day": 2500, "internal_time_to_signal_minutes": 45})
    data["caps_rationale"] = prior.get("caps_rationale", "Seeded above 2026-09-26 per-job p50 x 1.25: 14,385 Linux, 2,146 macOS minutes/day and 37 minutes critical path")
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    return data


def load_base(root: Path, base: str) -> dict | None:
    verified = subprocess.run(["git", "rev-parse", "--verify", f"{base}^{{commit}}"], cwd=root, capture_output=True, text=True)
    if verified.returncode:
        raise ValueError(f"cannot resolve CI budget comparison base {base!r}")
    result = subprocess.run(["git", "show", f"{base}:{INVENTORY}"], cwd=root, capture_output=True, text=True)
    if result.returncode:
        return None
    return json.loads(result.stdout)


def push_condition_narrowed(before: str | None, after: str | None) -> bool:
    """Return true when a job condition differs only by excluding push events."""
    if not isinstance(before, str) or not isinstance(after, str):
        return False
    guard = "&&github.event_name!='push'"
    before_normalized = re.sub(r"\s+", "", _normalize_if(before))
    after_normalized = re.sub(r"\s+", "", _normalize_if(after))
    if "github.event_name!='push'" not in before_normalized and after_normalized.endswith(guard):
        prefix = after_normalized[: -len(guard)]
        if re.sub(r"\s+", "", _normalize_if(prefix)) == before_normalized:
            return True
    if "github.event_name == 'push'" not in before or "github.event_name == 'push'" in after:
        return False
    narrowed = re.sub(
        r"\s*\(\s*github\.event_name\s*==\s*'push'\s*&&[^()]*\)\s*\|\|\s*",
        " ",
        before,
    )
    narrowed = narrowed.replace(" || github.event_name == 'push'", "")
    narrowed = narrowed.replace("github.event_name == 'push' || ", "")
    narrowed = narrowed.replace("(github.event_name == 'schedule')", "github.event_name == 'schedule'")
    return re.sub(r"\s+", "", narrowed) == re.sub(r"\s+", "", after)


def pinned_to_other_event(condition: str | None) -> bool:
    """Return true when a top-level `&&` term pins the job to one non-push event.

    Such a job (`github.event_name == 'pull_request' && ...`) can never run on
    an added push trigger, so the push adds no runs to it.
    """
    text = _normalize_if(condition or "")
    terms, depth, start = [], 0, 0
    for idx, ch in enumerate(text):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif depth == 0 and text.startswith("||", idx):
            return False
        elif depth == 0 and text.startswith("&&", idx):
            terms.append(text[start:idx])
            start = idx + 2
    terms.append(text[start:])
    return any(
        (match := re.fullmatch(r"github\.event_name\s*==\s*'([a-z_]+)'", term.strip())) and match[1] != "push"
        for term in terms
    )


def dependencies_narrowed(before, after) -> bool:
    """Return true when a job only drops one or more upstream dependencies."""
    before = [before] if isinstance(before, str) else before
    after = [after] if isinstance(after, str) else after
    if not isinstance(before, list) or not isinstance(after, list):
        return False
    return set(after) < set(before)


def is_push_only_job(job_if: str | None) -> bool:
    return isinstance(job_if, str) and "github.event_name == 'push'" in job_if


def only_push_trigger_removed(before: dict, after: dict) -> bool:
    """Return true only when the entire trigger diff removes the push event."""
    if not isinstance(before, dict) or not isinstance(after, dict) or "push" not in before or "push" in after:
        return False
    remaining = dict(before)
    del remaining["push"]
    return remaining == after


def normalize_narrowed_inventory(section: str, previous: dict, row: dict, generated: dict) -> dict:
    """Ignore budget comparisons for changes that only remove main-push work."""
    changed_fields = {field for field in generated if previous.get(field) != row.get(field)}
    if (
        section == "workflows"
        and changed_fields == {"triggers"}
        and only_push_trigger_removed(previous.get("triggers", {}), row.get("triggers", {}))
    ):
        previous = dict(previous)
        previous["triggers"] = row["triggers"]
    elif (
        section == "jobs"
        and changed_fields in ({"if"}, {"if", "needs"})
        and push_condition_narrowed(previous.get("if"), row.get("if"))
        and (
            "needs" not in changed_fields
            or dependencies_narrowed(previous.get("needs"), row.get("needs"))
        )
    ):
        previous = dict(previous)
        previous["if"] = row.get("if")
        if "needs" in changed_fields:
            previous["needs"] = row.get("needs")
    return previous


def _normalize_if(expr: str) -> str:
    text = " ".join((expr or "").split())
    if text.startswith("${{") and text.endswith("}}"):
        text = text[3:-2].strip()
    while text.startswith("(") and text.endswith(")"):
        depth = 0
        balanced = True
        for idx, ch in enumerate(text):
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0 and idx < len(text) - 1:
                    balanced = False
                    break
        if balanced and depth == 0:
            text = text[1:-1].strip()
        else:
            break
    return text


def _strip_draft_skip_prefix(expr: str) -> str | None:
    text = _normalize_if(expr)
    guard = _normalize_if(DRAFT_SKIP_CONDITION)
    if text == guard:
        return ""
    for prefix in (f"({guard}) && ", f"{guard} && "):
        if text.startswith(prefix):
            return _normalize_if(text[len(prefix):])
    return None


def is_draft_deferral(before_workflow: dict, after_workflow: dict, before_job: dict, after_job: dict) -> bool:
    """Draft skips plus ready_for_review defer the same PR checks to a real head."""
    before_if = before_job.get("if") or ""
    after_if = after_job.get("if") or ""
    if DRAFT_SKIP_CONDITION not in after_if or DRAFT_SKIP_CONDITION in before_if:
        return False
    remainder = _strip_draft_skip_prefix(after_if)
    if remainder is None or remainder != _normalize_if(before_if):
        return False
    changed_fields = {
        key for key in set(before_job) | set(after_job)
        if key not in {"if", "rationale"} and before_job.get(key) != after_job.get(key)
    }
    if changed_fields:
        return False
    before_pr = (before_workflow.get("triggers") or {}).get("pull_request") or {}
    after_pr = (after_workflow.get("triggers") or {}).get("pull_request") or {}
    if not isinstance(before_pr, dict):
        before_pr = {}
    if not isinstance(after_pr, dict):
        after_pr = {}
    before_types = set(before_pr.get("types") or DEFAULT_PULL_REQUEST_TYPES)
    after_types = set(after_pr.get("types") or DEFAULT_PULL_REQUEST_TYPES)
    return after_types - before_types == {"ready_for_review"} and before_types <= after_types


def dispatch_input_settings(inputs):
    """Keep input names and behavior when comparing manual dispatches for cost."""
    if not isinstance(inputs, dict):
        return inputs
    return {
        name: {key: value for key, value in spec.items() if key != "description"}
        if isinstance(spec, dict) else spec
        for name, spec in inputs.items()
    }


def trigger_widened(before: dict, after: dict) -> bool:
    """A conservative semantic comparison of GitHub event filters."""
    if set(after) - set(before):
        return True
    for event in set(before) & set(after):
        old = before[event] if isinstance(before[event], dict) else {}
        new = after[event] if isinstance(after[event], dict) else {}
        if event == "workflow_dispatch" and "inputs" in old and "inputs" in new:
            old = {**old, "inputs": dispatch_input_settings(old["inputs"])}
            new = {**new, "inputs": dispatch_input_settings(new["inputs"])}
        for field in ("branches", "paths", "types"):
            old_values = old.get(field)
            new_values = new.get(field)
            old_set = set(old_values if isinstance(old_values, list) else [old_values]) if old_values is not None else None
            new_set = set(new_values if isinstance(new_values, list) else [new_values]) if new_values is not None else None
            if old_set is not None and (new_set is None or not new_set <= old_set):
                return True
        for field in ("branches-ignore", "paths-ignore"):
            old_values = old.get(field)
            new_values = new.get(field)
            old_set = set(old_values if isinstance(old_values, list) else [old_values]) if old_values is not None else set()
            new_set = set(new_values if isinstance(new_values, list) else [new_values]) if new_values is not None else set()
            if not old_set <= new_set:
                return True
        for field in set(old) | set(new):
            if field in ("branches", "paths", "types", "branches-ignore", "paths-ignore"):
                continue
            old_val = old.get(field)
            new_val = new.get(field)
            if event == "workflow_dispatch" and field == "inputs" and isinstance(old_val, dict) and isinstance(new_val, dict):
                old_val = {k: {ik: iv for ik, iv in v.items() if ik != "description"} if isinstance(v, dict) else v for k, v in old_val.items()}
                new_val = {k: {ik: iv for ik, iv in v.items() if ik != "description"} if isinstance(v, dict) else v for k, v in new_val.items()}
            # Dropping optional workflow_call inputs cannot admit new callers.
            # Keep checking changes to retained inputs and required inputs.
            if event == "workflow_call" and field == "inputs" and isinstance(old_val, dict) and isinstance(new_val, dict):
                old_val = {
                    name: spec for name, spec in old_val.items()
                    if name in new_val or str(spec.get("required", "false")).lower() != "false"
                }
            if old_val != new_val:
                return True
    return False


def push_paths_only_widened(before: dict, after: dict) -> bool:
    """Return whether a trigger change only widens the push path selector."""
    if "push" not in before or set(before) != set(after):
        return False
    if any(before[event] != after[event] for event in before if event != "push"):
        return False
    old = before.get("push")
    new = after.get("push")
    if not isinstance(old, dict) or not isinstance(new, dict):
        return False
    old_paths = set(old.get("paths", []))
    new_paths = set(new.get("paths", []))
    if not old_paths < new_paths or not old_paths <= new_paths:
        return False
    return {key: value for key, value in old.items() if key != "paths"} == {
        key: value for key, value in new.items() if key != "paths"
    }


def dispatch_mode_excludes_expansion(before: dict, after: dict, old_job: dict, job: dict, source: dict) -> bool:
    """Prove an unchanged positive mode guard excludes every added dispatch choice."""
    if set(before) != {"workflow_dispatch"} or set(after) != {"workflow_dispatch"}:
        return False
    old_dispatch, new_dispatch = before["workflow_dispatch"], after["workflow_dispatch"]
    if not isinstance(old_dispatch, dict) or not isinstance(new_dispatch, dict):
        return False
    if set(old_dispatch) != {"inputs"} or set(new_dispatch) != {"inputs"}:
        return False
    condition = _normalize_if(job.get("if") or "")
    if condition != _normalize_if(old_job.get("if") or ""):
        return False
    terms = [re.fullmatch(r"inputs\.([A-Za-z_][A-Za-z0-9_]*) == '([A-Za-z0-9_-]+)'", term.strip()) for term in condition.split("||")]
    if not terms or any(term is None for term in terms) or len({term[1] for term in terms}) != 1:
        return False
    selector = terms[0][1]
    allowed = {term[2].casefold() for term in terms}
    old_inputs, new_inputs = old_dispatch["inputs"], new_dispatch["inputs"]
    if not isinstance(old_inputs, dict) or not isinstance(new_inputs, dict) or not old_inputs.keys() <= new_inputs.keys():
        return False
    if selector not in old_inputs:
        return False
    old_mode, new_mode = old_inputs[selector], new_inputs[selector]
    if old_mode.get("type") != "choice" or new_mode.get("type") != "choice":
        return False
    old_options, new_options = old_mode.get("options"), new_mode.get("options")
    if not isinstance(old_options, list) or not isinstance(new_options, list):
        return False
    old_choices, new_choices = {str(v) for v in old_options}, {str(v) for v in new_options}
    old_values = {value.casefold() for value in old_choices}
    added_values = {value.casefold() for value in new_choices - old_choices}
    if not old_choices < new_choices or not allowed <= old_values or allowed & added_values:
        return False
    for name, old_input in old_inputs.items():
        ignored = {"description", "options"} if name == selector else {"description"}
        if {k: v for k, v in old_input.items() if k not in ignored} != {k: v for k, v in new_inputs[name].items() if k not in ignored}:
            return False
    added = new_inputs.keys() - old_inputs.keys()
    if any(str(new_inputs[name].get("required", "false")).lower() != "false" for name in added):
        return False
    # Added optional inputs must be unused. Reject indirect/dynamic context reads,
    # which cannot prove exclusion with this deliberately small expression parser.
    source_text = json.dumps(source)
    if re.search(r"GITHUB_EVENT_PATH|github\.event_path", source_text, re.IGNORECASE):
        return False
    expressions = re.findall(r"\$\{\{(.*?)\}\}", source_text, re.DOTALL)
    pending = [source]
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            if isinstance(value.get("if"), str):
                expressions.append(value["if"])
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)
    for expression in expressions:
        if re.search(r"\btojson\s*\(|\bgithub(?:\.event)?\s*\[", expression, re.IGNORECASE) or len(re.findall(r"\binputs\b", expression, re.IGNORECASE)) != len(re.findall(r"\binputs\.[A-Za-z_][A-Za-z0-9_]*", expression, re.IGNORECASE)):
            return False
        if {name.casefold() for name in added}.intersection(name.casefold() for name in re.findall(r"\binputs\.([A-Za-z_][A-Za-z0-9_]*)", expression, re.IGNORECASE)):
            return False
    return True


def totals(data: dict) -> tuple[dict, float]:
    daily = {"linux": 0, "macos": 0}
    signal = {}
    pr_names = pr_workflows(data)
    for key, job in data["jobs"].items():
        workflow = key.split("/", 1)[0]
        triggers = data["workflows"][workflow]["triggers"]
        if workflow in pr_names:
            for runner, count in job["runner_counts"].items():
                if runner in daily:
                    # Reusable nightly calls increase total frequency without
                    # consuming the separately reviewed PR-only daily cap.
                    pr_runs = job["expected_runs_per_day"] - job.get("expected_nightly_runs_per_day", 0)
                    daily[runner] += job["budget_p50_minutes"] * count * pr_runs
        if "merge_group" in triggers:
            merge_group_runs = job.get("expected_merge_group_runs_per_day", 0)
            merge_group_noop_runs = job.get("expected_merge_group_noop_runs_per_day", 0)
            merge_group_p50 = job.get("merge_group_p50_minutes", job["budget_p50_minutes"])
            for runner, count in job["runner_counts"].items():
                if runner in daily:
                    daily[runner] += merge_group_p50 * count * merge_group_runs
                    daily[runner] += job.get("merge_group_noop_p50_minutes", 0) * count * merge_group_noop_runs

    def path_minutes(key: str, visiting: set[str]) -> float:
        if key in signal:
            return signal[key]
        if key in visiting:
            raise ValueError(f"cyclic needs graph at {key}")
        job = data["jobs"][key]
        workflow = key.split("/", 1)[0]
        needs = job["needs"]
        if isinstance(needs, str):
            needs = [needs]
        parents = [f"{workflow}/{need}" for need in needs if f"{workflow}/{need}" in data["jobs"]]
        parent = max((path_minutes(parent, visiting | {key}) for parent in parents), default=0)
        target = reusable_target(job)
        if target in data["workflows"]:
            duration = max((path_minutes(child, visiting | {key}) for child in data["jobs"]
                            if child.split("/", 1)[0] == target), default=0)
        else:
            duration = job["budget_p50_minutes"]
        signal[key] = parent + duration * job["matrix_size"]
        return signal[key]

    pr_keys = [key for key in data["jobs"] if key.split("/", 1)[0] in pr_names
               or "merge_group" in data["workflows"][key.split("/", 1)[0]]["triggers"]]
    return daily, max((path_minutes(key, set()) for key in pr_keys), default=0)


def validate(root: Path, base: dict | None = None) -> list[str]:
    path = root / INVENTORY
    if not path.exists():
        return [f"{INVENTORY}: missing; run check_ci_budget.py --refresh"]
    data = json.loads(path.read_text())
    actual = inventory(root)
    errors = []
    for section in ("workflows", "jobs"):
        if set(data.get(section, {})) != set(actual[section]):
            errors.append(f"{section}: inventory IDs differ from workflows; run --refresh")
        for key, generated in actual[section].items():
            row = data.get(section, {}).get(key, {})
            for field, value in generated.items():
                if row.get(field) != value:
                    errors.append(f"{key}: stale {field}; run --refresh")
            if not row.get("owner") or not row.get("rationale"):
                errors.append(f"{key}: owner and rationale are required")
    pr_names = pr_workflows(actual)
    for workflow, row in data.get("workflows", {}).items():
        if "pr_scope_uses_push_paths" in row and not isinstance(row["pr_scope_uses_push_paths"], bool):
            errors.append(f"{workflow}: pr_scope_uses_push_paths must be boolean")
    for key, job in data.get("jobs", {}).items():
        if not isinstance(job.get("budget_p50_minutes"), (int, float)) or job["budget_p50_minutes"] <= 0:
            errors.append(f"{key}: positive p50 budget required")
        if not isinstance(job.get("expected_runs_per_day"), (int, float)) or job["expected_runs_per_day"] < 0:
            errors.append(f"{key}: nonnegative expected runs/day required")
        nightly = job.get("expected_nightly_runs_per_day", 0)
        if not isinstance(nightly, (int, float)) or nightly < 0 or nightly > job.get("expected_runs_per_day", 0):
            errors.append(f"{key}: nightly frequency must be nonnegative and within total expected runs/day")
        if not job.get("expected_runs_class"):
            errors.append(f"{key}: expected runs/day class required")
        workflow = key.split("/", 1)[0]
        triggers = actual["workflows"].get(workflow, {}).get("triggers", {})
        condition = _normalize_if(job.get("if") or "")
        merge_group_only = condition in {
            "github.event_name == 'merge_group'",
            "failure() && github.event_name == 'merge_group'",
        } or re.fullmatch(
            r"github\.event_name == 'merge_group' && failure\(\)(?: && needs\.[\w-]+\.result == 'failure')?",
            condition,
        ) or (
            # A merge_group test ANDed with further terms and no `||` can only
            # run on merge groups (`&&` binds tighter than `||`).
            condition.startswith("github.event_name == 'merge_group' && ") and "||" not in condition
        )
        dormant_push_only = is_push_only_job(job.get("if")) and "push" not in triggers
        # A job skipped on pull requests reports a passing required check there
        # without a runner, so it has no PR runs to forecast.
        pr_skipped = condition == "github.event_name != 'pull_request'"
        if (
            workflow in pr_names
            and job.get("expected_runs_per_day", 0) == 0
            and not merge_group_only
            and not dormant_push_only
            and not pr_skipped
        ):
            errors.append(f"{key}: PR job needs nonzero expected runs/day")
        if "merge_group" in actual["workflows"].get(workflow, {}).get("triggers", {}):
            group_runs = job.get("expected_merge_group_runs_per_day")
            if not isinstance(group_runs, (int, float)) or group_runs < 0:
                errors.append(f"{key}: nonnegative expected merge-group runs/day required")
            noop_runs = job.get("expected_merge_group_noop_runs_per_day", 0)
            if not isinstance(noop_runs, (int, float)) or noop_runs < 0:
                errors.append(f"{key}: nonnegative expected merge-group no-op runs/day required")
            noop_p50 = job.get("merge_group_noop_p50_minutes", 0)
            if noop_runs > 0 and (not isinstance(noop_p50, (int, float)) or noop_p50 <= 0):
                errors.append(f"{key}: positive merge-group no-op p50 required when no-op runs are forecast")
            group_p50 = job.get("merge_group_p50_minutes")
            if group_p50 is not None and (not isinstance(group_p50, (int, float)) or group_p50 <= 0):
                errors.append(f"{key}: positive merge-group p50 required when specified")
        elif job.get("expected_merge_group_noop_runs_per_day", 0) > 0:
            errors.append(f"{key}: merge-group no-op forecast requires a merge_group trigger")
        elif job.get("merge_group_p50_minutes") is not None:
            errors.append(f"{key}: merge-group p50 requires a merge_group trigger")
        if "dynamic" in job.get("runner_counts", {}):
            errors.append(f"{key}: dynamic runner cannot be budgeted; resolve the matrix runner classes")
    if errors:
        return errors
    daily, signal = totals(data)
    caps = data["caps"]
    for runner in ("linux", "macos"):
        if daily[runner] > caps[f"pr_{runner}_minutes_per_day"]:
            errors.append(f"PR {runner} budget {daily[runner]} exceeds cap {caps[f'pr_{runner}_minutes_per_day']}")
    if signal > caps["internal_time_to_signal_minutes"]:
        errors.append(f"internal time-to-signal budget {signal} exceeds cap {caps['internal_time_to_signal_minutes']}")
    if base:
        if data["caps"] != base.get("caps") and data["caps_rationale"] == base.get("caps_rationale"):
            errors.append("caps: change requires updated rationale")
        for section in ("workflows", "jobs"):
            for key, row in data[section].items():
                previous = base.get(section, {}).get(key)
                if previous is None:
                    # New entries have no earlier rationale to compare, but must
                    # explicitly replace the refresh placeholder.
                    if row["rationale"].startswith(("Initial workflow", "Unobserved in one-day", "2026-09-26 PR sample")):
                        errors.append(f"{key}: new entry needs reviewed rationale")
                    continue
                generated = actual[section][key]
                previous = normalize_narrowed_inventory(section, previous, row, generated)
                group_runs = row.get("expected_merge_group_runs_per_day", 0)
                previous_group_runs = previous.get("expected_merge_group_runs_per_day", 0)
                noop_runs = row.get("expected_merge_group_noop_runs_per_day", 0)
                previous_noop_runs = previous.get("expected_merge_group_noop_runs_per_day", 0)
                noop_p50 = row.get("merge_group_noop_p50_minutes", 0)
                previous_noop_p50 = previous.get("merge_group_noop_p50_minutes", 0)
                group_p50 = row.get("merge_group_p50_minutes", 0)
                previous_group_p50 = previous.get("merge_group_p50_minutes", 0)
                group_runs_changed = (
                    group_runs != previous_group_runs
                    or noop_runs != previous_noop_runs
                    or noop_p50 != previous_noop_p50
                    or group_p50 != previous_group_p50
                )
                changed = any(previous.get(field) != row.get(field) for field in generated) or group_runs_changed
                raised = section == "jobs" and (row["budget_p50_minutes"] > previous["budget_p50_minutes"] or row["expected_runs_per_day"] > previous["expected_runs_per_day"])
                raised = raised or (section == "jobs" and group_runs > previous_group_runs)
                raised = raised or (section == "jobs" and (noop_runs > previous_noop_runs or noop_p50 > previous_noop_p50))
                raised = raised or (section == "jobs" and group_p50 > previous_group_p50)
                if section == "jobs":
                    nightly_added = row.get("expected_nightly_runs_per_day", 0) - previous.get("expected_nightly_runs_per_day", 0)
                    total_added = row["expected_runs_per_day"] - previous["expected_runs_per_day"]
                    if key.split("/", 1)[0] in pr_names and nightly_added > 0 and nightly_added > total_added:
                        errors.append(f"{key}: nightly attribution cannot reduce the PR forecast; add it to total expected runs/day")
                    raised = raised or nightly_added > 0
                workflow_name = key.split("/", 1)[0]
                deferred_draft_check = (
                    section == "jobs"
                    and is_draft_deferral(
                        base.get("workflows", {}).get(workflow_name, {}),
                        data.get("workflows", {}).get(workflow_name, {}),
                        previous,
                        row,
                    )
                )
                merge_group_fail_fast_gate = (
                    section == "jobs"
                    and key == "backend-hermetic-e2e.yml/merge-gate"
                    and previous.get("if") == "${{ (github.event_name != 'pull_request' || !github.event.pull_request.draft) && !cancelled() }}"
                    and row.get("if") == "${{ always() && (github.event_name != 'pull_request' || !github.event.pull_request.draft) && (github.event_name == 'merge_group' || !cancelled()) }}"
                    and "merge_group" in actual["workflows"][workflow_name]["triggers"]
                )
                emulator_proofs_cancel_gate = (
                    section == "jobs"
                    and key == "backend-emulator-proofs.yml/emulator-proofs-gate"
                    and previous.get("if") == "${{ always() && (github.event_name != 'pull_request' || !github.event.pull_request.draft) }}"
                    and row.get("if") == "${{ always() && (github.event_name != 'pull_request' || !github.event.pull_request.draft) && (github.event_name == 'merge_group' || !cancelled()) }}"
                    and "merge_group" in actual["workflows"][workflow_name]["triggers"]
                )
                if changed or raised:
                    if row["rationale"] == previous.get("rationale") and not deferred_draft_check:
                        errors.append(f"{key}: structural or budget change needs rationale change")
                    if section == "jobs" and changed and row["budget_p50_minutes"] == previous["budget_p50_minutes"] and row["expected_runs_per_day"] == previous["expected_runs_per_day"] and group_runs == previous_group_runs and noop_runs == previous_noop_runs and noop_p50 == previous_noop_p50 and group_p50 == previous_group_p50:
                        # Pure narrowing is allowed without a number change.
                        widening = (
                            row["matrix_size"] > previous.get("matrix_size", 1)
                            or row["runner"] != previous.get("runner")
                            or (
                                row["if"] != previous.get("if")
                                and not deferred_draft_check
                                and not merge_group_fail_fast_gate
                                and not emulator_proofs_cancel_gate
                            )
                            or (row["runs_on"] != previous.get("runs_on") and not moved_to_slim(previous.get("runs_on"), row["runs_on"]))
                        )
                        if widening:
                            errors.append(f"{key}: expanded job needs explicit budget or expected-runs change")
        for workflow, row in data["workflows"].items():
            previous = base.get("workflows", {}).get(workflow)
            if previous and trigger_widened(previous.get("triggers", {}), row["triggers"]):
                if push_paths_only_widened(previous.get("triggers", {}), row["triggers"]):
                    if row.get("pr_scope_uses_push_paths") is not True:
                        # Push-only path coverage does not change PR selection
                        # unless a PR scope resolver reads that same list.
                        continue
                    # Some always-on PR workflows use their push path list as
                    # the applicability policy for expensive jobs. Only those
                    # scoped jobs gain PR runs when the list widens; their
                    # daily forecast and rationale must move explicitly.
                    for key, job in data["jobs"].items():
                        if not key.startswith(workflow + "/") or key not in base.get("jobs", {}):
                            continue
                        if "needs.ci-tier.outputs.applies" not in str(job.get("if") or ""):
                            continue
                        before = base["jobs"][key]
                        if (
                            job["budget_p50_minutes"] == before["budget_p50_minutes"]
                            and job["expected_runs_per_day"] == before["expected_runs_per_day"]
                        ):
                            errors.append(
                                f"{workflow}: push path widening changes PR scope; "
                                f"{key} needs an updated expected-runs or p50 budget"
                            )
                    continue
                added_events = set(row["triggers"]) - set(previous.get("triggers", {}))
                workflow_source = yaml.load((root / ".github/workflows" / workflow).read_text(), Loader=yaml.BaseLoader)
                for key, job in data["jobs"].items():
                    if key.startswith(workflow + "/") and key in base.get("jobs", {}):
                        before = base["jobs"][key]
                        job_source = {"workflow": {k: v for k, v in workflow_source.items() if k != "jobs"}, "job": workflow_source["jobs"][key.split("/", 1)[1]]}
                        if dispatch_mode_excludes_expansion(previous["triggers"], row["triggers"], before, job, job_source):
                            continue
                        if "push" in added_events and push_condition_narrowed(before.get("if"), job.get("if")):
                            continue
                        if (
                            added_events == {"push"}
                            and _normalize_if(before.get("if") or "") == _normalize_if(job.get("if") or "")
                            and pinned_to_other_event(job.get("if"))
                        ):
                            continue
                        if "merge_group" in added_events:
                            before_group_runs = before.get("expected_merge_group_runs_per_day", 0)
                            after_group_runs = job.get("expected_merge_group_runs_per_day")
                            if after_group_runs != before_group_runs or job["rationale"] != before.get("rationale"):
                                continue
                            errors.append(f"{key}: merge_group trigger needs a reviewed merge-group forecast or rationale")
                            continue
                        if job["budget_p50_minutes"] == before["budget_p50_minutes"] and job["expected_runs_per_day"] == before["expected_runs_per_day"]:
                            errors.append(f"{key}: trigger change needs explicit budget or expected-runs change")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--base", default="origin/main")
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--seed-dayruns", type=Path)
    parser.add_argument("--seed-dayjobs", type=Path)
    parser.add_argument("--reseed", action="store_true", help="replace sampled runtime and frequency numbers after CI diet merges")
    args = parser.parse_args()
    root = args.root.resolve()
    if args.refresh:
        if args.reseed and not (args.seed_dayruns and args.seed_dayjobs):
            parser.error("--reseed requires --seed-dayruns and --seed-dayjobs")
        paths = (args.seed_dayruns, args.seed_dayjobs) if args.seed_dayruns and args.seed_dayjobs else None
        refresh(root, paths, args.reseed)
        print(f"Refreshed {INVENTORY}")
        return 0
    try:
        errors = validate(root, load_base(root, args.base))
    except ValueError as exc:
        print(f"CI budget check failed: {exc}")
        return 1
    if errors:
        print("\n".join(errors))
        return 1
    print("CI budget check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
