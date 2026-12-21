#!/usr/bin/env python3
"""Catch uncoerced datetime parameters at UTC subtraction/day-formatting boundaries.

Regression tripwires for task_export_age (#28423) and MCP rollups (SCA-5050).
Tracks local aliases and normalization of the specific operand, not unrelated
normalization elsewhere in a module. This is a lexical AST check, not control-flow
proof. Baseline keys are exact path/function/operand expressions and must shrink.
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# Existing sites on origin/main, 2026-12-18. Remove entries as callers normalize.
BASELINE = {
    (
        'backend/utils/conversations/v3/finish_landing.py',
        'observe_builder_run',
        'datetime.now(timezone.utc) - landed_at',
    ),
    ('backend/utils/locked_content_recovery.py', 'recover_locked_content', 'next_month - now'),
    ('backend/utils/mcp_daily_rollup.py', 'flush_due', '_day(now - timedelta(days=offset))'),
}
EXCLUDED = {'tests', 'venv', 'env', '__pycache__', 'node_modules'}


def has_utc_now(node):
    return any(
        isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and n.func.attr == 'now'
        and any(isinstance(a, ast.Attribute) and a.attr == 'utc' for a in n.args)
        for n in ast.walk(node)
    )


def normalizes(node):
    return isinstance(node, ast.Call) and (
        isinstance(node.func, ast.Attribute)
        and (
            node.func.attr == 'astimezone'
            or node.func.attr == 'replace'
            and any(
                k.arg == 'tzinfo' and not (isinstance(k.value, ast.Constant) and k.value.value is None)
                for k in node.keywords
            )
        )
        or isinstance(node.func, ast.Name)
        and node.func.id in {'utc', 'ensure_utc', 'as_utc', 'to_utc'}
    )


def findings(source: str, path: str) -> set[tuple[str, str, str]]:
    tree = ast.parse(source, filename=path)
    result = set()
    day_helpers = {
        fn.name
        for fn in tree.body
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef))
        and any(
            isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute)
            and n.func.attr == 'strftime'
            and not normalizes(n.func.value)
            and any(isinstance(a, ast.Constant) and isinstance(a.value, str) and '%d' in a.value for a in n.args)
            for n in ast.walk(fn)
        )
    }
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        args = fn.args.posonlyargs + fn.args.args + fn.args.kwonlyargs
        tainted = {a.arg for a in args if a.annotation is not None and 'datetime' in ast.unparse(a.annotation)}
        utc_names = set()

        def unsafe(node):
            if normalizes(node):
                return False
            if isinstance(node, ast.Name):
                return node.id in tainted
            return any(unsafe(child) for child in ast.iter_child_nodes(node))

        def aware(node):
            return has_utc_now(node) or any(isinstance(n, ast.Name) and n.id in utc_names for n in ast.walk(node))

        # Source order handles assignments before uses; branches are lexical,
        # intentionally not a claim that every normalization path executes.
        for node in sorted(ast.walk(fn), key=lambda n: (getattr(n, 'lineno', 0), getattr(n, 'col_offset', 0))):
            if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                bad, utc = unsafe(node.value), aware(node.value)
                for target in targets:
                    if isinstance(target, ast.Name):
                        if bad:
                            tainted.add(target.id)
                        else:
                            tainted.discard(target.id)
                        if utc:
                            utc_names.add(target.id)
            if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Sub) and aware(node.left) and unsafe(node.right):
                result.add((path, fn.name, ast.unparse(node)))
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in day_helpers:
                for arg in node.args:
                    if aware(arg) and unsafe(arg):
                        result.add((path, fn.name, ast.unparse(node)))
    return result


def collect(root=ROOT):
    result = set()
    for directory in ('backend/utils', 'backend/routers'):
        base = root / directory
        if not base.is_dir():
            raise FileNotFoundError(base)
        for p in base.rglob('*.py'):
            if any(part in EXCLUDED or part.startswith('.') for part in p.relative_to(base).parts):
                continue
            result.update(findings(p.read_text(), p.relative_to(root).as_posix()))
    return result


def violations(actual, baseline=BASELINE):
    return [f'Uncoerced UTC datetime: {key}' for key in sorted(actual - baseline)] + [
        f'Remove stale baseline: {key}' for key in sorted(baseline - actual)
    ]


def main():
    errors = violations(collect())
    print('\n'.join(errors) if errors else f'OK: UTC datetime coercion ({len(BASELINE)} baseline)')
    return int(bool(errors))


if __name__ == '__main__':
    raise SystemExit(main())
