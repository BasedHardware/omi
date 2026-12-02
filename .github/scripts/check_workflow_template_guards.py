#!/usr/bin/env python3
"""Refuse a workflow expression that parses an optional dispatch input with fromJSON without a guard.

2026-11-25 (2759f0d) to 2026-12-02: a step env in gcp_backend_listen_helm.yml read
`fromJSON(inputs.evidence_request).overlay_state` unguarded. GitHub evaluates a step's env even when its `if`
skips the step, and fromJSON('') throws, so every deploy and rollback dispatch with the default empty input
failed template validation before any job ran. Nothing dispatched those modes for a week, so nobody saw it.

Rule: inside one expression, a `fromJSON(inputs.X)` (or `github.event.inputs.X`) of an input that can be
empty must sit behind a short-circuit guard: in the `||` alternative that contains it, an earlier `&&` term
must come first (for example `inputs.mode == 'evidence' && fromJSON(inputs.x).y`). An input can be empty
when it is not required, or its default is empty. This is a static check of every workflow file, so it runs
at PR time (checks-manifest) and nightly (deploy-workflow-template-nightly.yml) without dispatching anything.

Usage: check_workflow_template_guards.py [WORKFLOW ...]   (default: every .github/workflows/*.yml)
Exit 0 clean, 1 findings.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
EXPR = re.compile(r"\$\{\{(.*?)\}\}", re.S)
# fromJSON(<argument>) with up to two levels of nested parentheses; the inputs it reads are found inside.
FROM_JSON_CALL = re.compile(r"fromJSON\(((?:[^()]|\((?:[^()]|\([^()]*\))*\))*)\)")
INPUT_REF = re.compile(r"(?<![A-Za-z0-9_.])(?:github\.event\.)?inputs\.([A-Za-z0-9_-]+)")


def parsed_inputs(text: str) -> list[str]:
    """Inputs read inside any fromJSON(...) argument in ``text`` (wrapped in || '', format() and so on)."""
    return [name for argument in FROM_JSON_CALL.findall(text) for name in INPUT_REF.findall(argument)]


def optional_inputs(doc: dict) -> set[str]:
    on = doc.get("on") or {}
    out: set[str] = set()
    if not isinstance(on, dict):
        return out
    for trigger in ("workflow_dispatch", "workflow_call"):
        inputs = ((on.get(trigger) or {}) if isinstance(on.get(trigger), dict) else {}).get("inputs") or {}
        for name, spec in inputs.items():
            spec = spec or {}
            required = str(spec.get("required", "false")).lower() == "true"
            if not required or str(spec.get("default", "")) == "":
                out.add(name)
    return out


def split_top(expr: str, op: str) -> list[str]:
    """Split ``expr`` on ``op`` outside parentheses and quotes."""
    parts, depth, quote, start, i = [], 0, False, 0, 0
    while i < len(expr):
        ch = expr[i]
        if ch == "'":
            quote = not quote
        elif not quote and ch == "(":
            depth += 1
        elif not quote and ch == ")":
            depth -= 1
        elif not quote and depth == 0 and expr.startswith(op, i):
            parts.append(expr[start:i])
            start = i + len(op)
            i += len(op)
            continue
        i += 1
    parts.append(expr[start:])
    return parts


def unguarded(expr: str, optional: set[str]) -> list[str]:
    """Optional inputs parsed by fromJSON with no earlier `&&` term in their `||` alternative."""
    found = []
    for alternative in split_top(expr.strip(), "||"):
        first = split_top(alternative, "&&")[0].strip()
        if first.startswith("(") and first.endswith(")"):
            found += unguarded(first[1:-1], optional)  # a parenthesised first term follows the same rule
        else:
            found += [name for name in parsed_inputs(first) if name in optional]
    return found


def expressions(node, path=()):
    """(location, expression) for every `${{ }}` in the document, plus bare `if:` values."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "if" and isinstance(value, str) and "${{" not in value:
                yield ".".join(map(str, path + (key,))), value
            yield from expressions(value, path + (key,))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from expressions(value, path + (index,))
    elif isinstance(node, str):
        for match in EXPR.finditer(node):
            yield ".".join(map(str, path)), match.group(1)


def check_file(path: Path) -> list[str]:
    doc = yaml.load(path.read_text(), Loader=yaml.BaseLoader) or {}
    optional = optional_inputs(doc)
    if not optional:
        return []
    findings = []
    for location, expr in expressions(doc):
        for name in unguarded(expr, optional):
            findings.append(f"{path.relative_to(ROOT) if path.is_relative_to(ROOT) else path}: {location}: "
                            f"fromJSON(inputs.{name}) runs unguarded; an empty {name} fails the whole run at load. "
                            f"Put a guard first, e.g. `inputs.mode == '...' && fromJSON(inputs.{name})...`")
    return findings


def main(argv: list[str]) -> int:
    files = [Path(a).resolve() for a in argv] or sorted((ROOT / ".github/workflows").glob("*.y*ml"))
    findings = [f for path in files for f in check_file(path)]
    for finding in findings:
        print(finding)
    print(f"workflow template guards: {len(files)} files, {len(findings)} findings")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
