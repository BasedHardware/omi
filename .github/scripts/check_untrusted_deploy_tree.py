#!/usr/bin/env python3
"""A job that can mint a cloud identity must not run scripts from an unreviewed dispatch ref.

WHY: GitHub environment rules look at the ref the workflow was dispatched from. A dispatch from `main` that
checks out `inputs.branch` and then runs `python3 backend/scripts/...` executes that branch's code in a job
with `id-token: write`, so any branch could use the deployer identity (2027-01-02 audit, W8D: config_train,
gcp_plugins and gcp_llm_gateway). Use the requested ref as data or a Docker context, and run scripts from a
checkout of `github.workflow_sha`.

For every job with `id-token: write` the check follows the steps in order, separately for prod and nonprod
runs because most deploys admit only merged commits for prod:
- `actions/checkout` of a ref that reads a dispatch input marks that directory unreviewed. So does a
  `git checkout`/`git switch` to a shell variable that is an input or is computed in the script.
- `git reset --hard`, `git merge` and `git pull` move a tree the same way, and so does FETCH_HEAD.
- `git merge-base --is-ancestor`, or equality with the tip of origin/main, makes it reviewed again, but only
  for the runs that reach it: one inside `if [[ "$ENV" == prod ]]` says nothing about nonprod. A check whose
  failure is ignored (`|| true`, continue-on-error) proves nothing.
- Running a repository script, a `python -m` repository module or a local action from an unreviewed
  directory is a finding.
- firestore-readiness checks out `source_sha` itself and imports that commit's index registry, so a dispatch
  input with no ancestor check, or a value computed in an unreviewed workspace, is a finding too.

KNOWN_UNREVIEWED lists nonprod jobs that had this shape before the check existed. It only shrinks: an entry
whose job is clean fails. This reads workflow text, it is not a sandbox: it stops the shape from returning.

Usage: check_untrusted_deploy_tree.py [WORKFLOW ...]   (default: every .github/workflows/*.yml)
Exit 0 clean, 1 findings.
"""
from __future__ import annotations

import posixpath
import re
import sys
from pathlib import Path
from typing import NamedTuple

import yaml

ROOT = Path(__file__).resolve().parents[2]
KNOWN_UNREVIEWED = frozenset({
    ("gcp_backend_listen_helm.yml", "helm-upgrade"),
    ("gcp_backend_pusher.yml", "deploy"),
    ("gcp_diarizer.yml", "deploy"),
    ("gcp_finops_unit_cost_job.yml", "deploy"),
    ("gcp_notifications_job.yml", "deploy"),
    ("gcp_x_connector_sync_job.yml", "deploy"),
})

PROD, NONPROD = frozenset({"prod"}), frozenset({"nonprod"})
BOTH = PROD | NONPROD

INPUT = re.compile(r"(?<![\w.])(?:github\.event\.)?inputs\.")
# `<env> == 'prod' && A || B`: A is used by prod runs, B by the others.
BY_ENVIRONMENT = re.compile(r"==\s*'prod'\)?\s*&&\s*(.+?)\s*\|\|\s*(.+?)\s*(?:\}\}|$)")
IS_PROD = re.compile(r"==\s*[\"']?prod[\"']?(?![\w-])")
NOT_PROD = re.compile(r"!=\s*[\"']?prod[\"']?(?![\w-])|==\s*[\"']?(?:development|dev|staging)[\"']?(?![\w-])")
MOVE = re.compile(r"\bgit (?:-C (?P<tree>\S+) )?(?:checkout|switch|pull|merge(?!-)|reset\s+--(?:hard|keep|merge))\b"
                  r"(?!\s+-[bB]\b)(?![^;&|]* -- )[^;&|]*?(?:\$\{?(?P<variable>\w+)|\bFETCH_HEAD\b)")
REVIEWED = re.compile(r"\bgit (?:-C \S+ )?merge-base --is-ancestor\b|^test .*\bgit rev-parse ['\"]?origin/main\b")
IGNORED = re.compile(r"\|\|\s*(?:(?:true|:)(?=[\s;)]|$)|(?:echo|printf)\b(?!.*\b(?:exit|return)\b))")
# Proves that a commit named by `--sha` passed the Release Eligibility push run on main.
ADMITTED = re.compile(r"\bverify_backend_release_admission\.py\b")
INPUT_NAME = re.compile(r"(?<![\w.])(?:github\.event\.)?inputs\.([\w-]+)")
COMPUTED = re.compile(r"(?<![\w.])(?:env|steps|needs)\.")
READINESS = "/.github/actions/firestore-readiness"
OPEN = re.compile(r"(?:if|for|while|until|case)\b")
CLOSE = re.compile(r"\b(?:fi|done|esac)\b")
# A relative path to a script, optionally behind a variable: "$ROOT/backend/scripts/x.py" or "$ROOT"/backend/...
SCRIPT = re.compile(r"(?<![\w./}$-])(?:\"?\$\{?(\w+)\}?\"?/)?((?:[\w.-]+/)+[\w.-]+\.(?:py|sh|bash|js|cjs|mjs|ts))\b")
MODULE = re.compile(r"\bpython3?\s+(?:-\w\s+)*-m\s+((?:backend|scripts|testing|utils)\.[\w.]+)")
IN_CONTAINER = re.compile(r"\s--\s+(?:sh|bash)\s+-c\s.*")


class Line(NamedTuple):
    text: str
    runs: frozenset[str]  # which of prod/nonprod reach it
    blocks: tuple[int, ...]  # enclosing shell blocks whose condition is more than the environment


def split_condition(condition: str) -> tuple[frozenset[str], bool]:
    """(runs the condition lets through, whether it tests anything besides the environment)."""
    extra = bool(re.search(r"&&|\|\||\balways\(", condition))
    if "||" in condition:
        return BOTH, True
    if IS_PROD.search(condition):
        return PROD, extra
    if NOT_PROD.search(condition):
        return NONPROD, extra
    return BOTH, True


def by_run(expression: str) -> dict[str, str]:
    """The part of an expression that prod and nonprod runs each use."""
    split = BY_ENVIRONMENT.search(expression)
    return dict(zip(("prod", "nonprod"), split.groups() if split else (expression, expression)))


def shell_lines(script: str, runs: frozenset[str]) -> list[Line]:
    """Every command line with the runs that reach it; comments dropped, continuations joined."""
    out: list[Line] = []
    stack: list[tuple[frozenset[str], int | None, frozenset[str]]] = []  # runs here, block id, runs left for else
    block = 0
    for raw in re.sub(r"\\\n", " ", script).split("\n"):
        text = raw.strip()
        if not text or text.startswith("#"):
            continue
        if CLOSE.match(text) and stack:
            stack.pop()
        branch = re.match(r"(elif|else)\b", text)
        outer = stack[-2][0] if len(stack) > 1 else runs
        if branch and stack:
            left = stack[-1][2]
            block += 1
            if branch.group(1) == "elif":
                allowed, _ = split_condition(text)
                stack[-1] = (left & allowed, block, left)
            else:
                stack[-1] = (left, None if left != outer else block, left)
        here = stack[-1][0] if stack else runs
        inline = PROD if re.match(r"(?:if )?\[\[ [^&|]*== \"?prod\"? \]\] &&", text) else BOTH
        out.append(Line(text, here & inline, tuple(b for _, b, _ in stack if b is not None)))
        if OPEN.match(text) and not CLOSE.search(text):
            block += 1
            allowed, extra = split_condition(text) if text.startswith("if ") else (BOTH, True)
            left = here if extra else here - allowed
            stack.append((here & allowed, block if extra else None, left))
    return out


def check_job(job: dict) -> list[str]:
    job_env = job.get("env") or {}
    unreviewed: dict[str, dict[str, str]] = {}  # checkout directory -> {prod/nonprod: why}
    runs_of_step: dict[str, frozenset[str]] = {}
    findings = []
    admitted: list[tuple[str, frozenset[str], str]] = []  # (input, runs, condition of the step that checked it)

    def mark(directory: str, runs: frozenset[str], why: str | None) -> None:
        state = unreviewed.setdefault(directory, {})
        for run in runs:
            state.pop(run, None)
            if why:
                state[run] = why

    def reasons(path: str) -> dict[str, str]:
        path = posixpath.normpath(path)
        holders = [d for d in unreviewed if d == "." or path == d or path.startswith(d + "/")]
        return unreviewed[max(holders, key=lambda d: 0 if d == "." else len(d))] if holders else {}

    def report_source(source: str, runs: frozenset[str], step: str, condition: str) -> None:
        """A firestore-readiness `source_sha` whose registry no reviewed commit vouches for."""
        for run in sorted(runs):
            value = by_run(source)[run]
            for name in re.findall(r"(?<![\w.])env\.(\w+)", value):
                value = f"{value} {by_run(job_env[name])[run]}" if name in job_env else value
            checked = {name for name, reached, when in admitted if run in reached and when in ("", condition)}
            loose = sorted(set(INPUT_NAME.findall(value)) - checked)
            why = f"input `{loose[0]}` with no ancestor check" if loose else (
                reasons(".").get(run) if COMPUTED.search(value) else None)
            if why:
                findings.append(f"step {step!r} imports the index registry of `source_sha: {source}` in {run} from {why}")

    def report(path: str, runs: frozenset[str], step: str, shown: str) -> None:
        why = reasons(path)
        for run in sorted(runs & why.keys()):
            findings.append(f"step {step!r} runs {shown} in {run} from {why[run]}")

    for index, step in enumerate(job.get("steps") or []):
        name = step.get("name") or step.get("id") or f"#{index + 1}"
        condition = step.get("if", "")
        runs, extra = split_condition(condition) if condition else (BOTH, False)
        ignored = step.get("continue-on-error", "false") != "false"
        if "||" not in condition:
            for dependency in re.findall(r"steps\.([\w-]+)\.outcome == 'success'", condition):
                runs &= runs_of_step.get(dependency, BOTH)
        if "id" in step:
            runs_of_step[step["id"]] = runs

        uses = step.get("uses", "")
        options = step.get("with") or {}
        if uses.startswith("actions/checkout@"):
            directory = posixpath.normpath(options.get("path") or ".")
            ref = options.get("ref", "")
            for run, value in by_run(ref).items():
                if run in runs:
                    mark(directory, frozenset({run}), f"`ref: {ref}`" if INPUT.search(value) else None)
        elif uses.startswith("./"):
            report(uses, runs, name, f"local action `{uses}`")
            if uses.endswith(READINESS):
                report_source(options.get("source_sha", ""), runs, name, condition)

        workdir = posixpath.normpath(step.get("working-directory") or ".")
        env = {**job_env, **(step.get("env") or {})}
        reviewed: list[Line] = []
        for line in shell_lines(step.get("run", ""), runs):
            proves = not ignored and not IGNORED.search(line.text)
            if proves and not line.blocks and (REVIEWED.search(line.text) or ADMITTED.search(line.text)):
                for variable in re.findall(r"\$\{?(\w+)", line.text):
                    for run, value in by_run(env.get(variable, "")).items():
                        admitted += [(item, line.runs & {run}, condition if extra else "")
                                     for item in INPUT_NAME.findall(value)]
            if proves and REVIEWED.search(line.text):
                reviewed.append(line)
                if not line.blocks and not extra:
                    mark(workdir, line.runs, None)
            moved = MOVE.search(line.text)
            if moved and moved["variable"] not in ("GITHUB_SHA", "GITHUB_WORKFLOW_SHA"):
                values = by_run(env.get(moved["variable"], "inputs.<computed in the script>"))
                tree = (moved["tree"] or ".").strip("\"'")
                tree = workdir if tree.startswith("$") else posixpath.normpath(posixpath.join(workdir, tree))
                covered = frozenset().union(*(r.runs for r in reviewed if line.blocks[:len(r.blocks)] == r.blocks))
                for run in line.runs - covered:
                    if INPUT.search(values[run]):
                        mark(tree, frozenset({run}), f"`{line.text}` with no ancestor check")
            command = IN_CONTAINER.sub("", line.text)
            for variable, path in SCRIPT.findall(command):
                if variable and variable not in env:
                    continue  # RUNNER_TEMP and values computed in the script
                roots = by_run(env[variable]) if variable else dict.fromkeys(BOTH, workdir)
                for run in sorted(line.runs):
                    report(posixpath.join(roots[run].strip("'"), path), frozenset({run}), name, f"`{path}`")
            for module in MODULE.findall(command):
                report(workdir, line.runs, name, f"`python -m {module}`")
    return findings


def grants_oidc(doc: dict, job: dict) -> bool:
    permissions = job.get("permissions", doc.get("permissions"))
    return permissions == "write-all" or isinstance(permissions, dict) and permissions.get("id-token") == "write"


def check_file(path: Path) -> dict[str, list[str]]:
    """Findings per job id."""
    doc = yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader) or {}
    found = {job_id: check_job(job) for job_id, job in (doc.get("jobs") or {}).items() if grants_oidc(doc, job)}
    return {job_id: items for job_id, items in found.items() if items}


def errors_for(path: Path, known: frozenset[tuple[str, str]] = KNOWN_UNREVIEWED) -> list[str]:
    found = check_file(path)
    errors = []
    for job_id, items in found.items():
        # The ledger covers nonprod only: unreviewed code in a prod run always fails.
        listed = (path.name, job_id) in known
        errors += [f"{path.name}: job {job_id}: {item}; run it from a checkout of github.workflow_sha"
                   for item in items if not (listed and " in nonprod from " in item)]
    errors += [f"{name}: job {job_id} is clean; remove it from KNOWN_UNREVIEWED"
               for name, job_id in sorted(known) if name == path.name and job_id not in found]
    return errors


def main(argv: list[str]) -> int:
    files = [Path(a).resolve() for a in argv] or sorted((ROOT / ".github/workflows").glob("*.y*ml"))
    errors = [error for path in files for error in errors_for(path)]
    for error in errors:
        print(error)
    print(f"untrusted deploy tree: {len(files)} files, {len(errors)} findings, "
          f"{len(KNOWN_UNREVIEWED)} known nonprod jobs")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
