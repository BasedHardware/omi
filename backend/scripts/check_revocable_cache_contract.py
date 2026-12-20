#!/usr/bin/env python3
"""Tripwires for SCA-9157/8001: degraded vocabularies and revocable read caches.

Local assignment dependency tracking is deliberately conservative, not a Python
interpreter. People caches are allowed only with a read_people_generation-derived
key; request-local caches are unaffected. Missing source and parse errors fail closed.
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PATHS = (
    'backend/utils/batch_pipeline/admission_vocabulary.py',
    'backend/utils/llm/known_spellings.py',
    'backend/utils/batch_pipeline/retention.py',
)


def name(node):
    return node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else ''


def dependencies(node, assignments, seen=frozenset()):
    result = list(ast.walk(node))
    for child in list(result):
        if isinstance(child, ast.Name) and child.id in assignments and child.id not in seen:
            for value in assignments[child.id]:
                result.extend(dependencies(value, assignments, seen | {child.id}))
    return result


def findings(source: str, path: str) -> list[str]:
    tree = ast.parse(source, filename=path)
    errors = []
    if path == PATHS[1] and any(isinstance(n, ast.Name) and n.id == 'SEED_CACHE_TTL' for n in ast.walk(tree)):
        errors.append('SEED_CACHE_TTL: revoked seeds must not survive a request')
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        assignments = {}
        for n in ast.walk(fn):
            if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value is not None:
                targets = n.targets if isinstance(n, ast.Assign) else [n.target]
                for target in targets:
                    if isinstance(target, ast.Name):
                        assignments.setdefault(target.id, []).append(n.value)
        for node in ast.walk(fn):
            if isinstance(node, ast.Call) and name(node.func) == 'set_generic_cache':
                values = node.args[1:2] + [k.value for k in node.keywords if k.arg in {'value', 'data'}]
                if path == PATHS[0]:
                    for value in values:
                        for call in dependencies(value, assignments):
                            if isinstance(call, ast.Call) and name(call.func) == 'user_vocabulary':
                                if not any(
                                    k.arg == 'strict' and isinstance(k.value, ast.Constant) and k.value.value is True
                                    for k in call.keywords
                                ):
                                    errors.append(
                                        f'{fn.name}:{call.lineno}: cached user_vocabulary requires strict=True'
                                    )
                if path == PATHS[1]:
                    keys = node.args[:1] + [k.value for k in node.keywords if k.arg == 'key']
                    fenced = any(
                        isinstance(n, ast.Call) and name(n.func) == 'read_people_generation'
                        for key in keys
                        for n in dependencies(key, assignments)
                    )
                    if not fenced:
                        errors.append(f'{fn.name}:{node.lineno}: unfenced seed cache; use a People generation key')
            if path == PATHS[2] and isinstance(node, ast.If):
                ttl = any(name(n) in {'legal_read_at', 'CLEANUP_LEGAL_HOLDS_SECONDS'} for n in ast.walk(node.test))
                cached = any(
                    isinstance(n, ast.Return) and isinstance(n.value, ast.Attribute) and n.value.attr == 'legal_held'
                    for stmt in node.body
                    for n in ast.walk(stmt)
                )
                if ttl and cached:
                    errors.append(f'{fn.name}:{node.lineno}: re-read legal holds for every delete page')
    return sorted(set(errors))


def main() -> int:
    errors = []
    for path in PATHS:
        errors.extend(f'{path}: {error}' for error in findings((ROOT / path).read_text(), path))
    print('\n'.join(errors) if errors else 'OK: revocable cache contracts')
    return int(bool(errors))


if __name__ == '__main__':
    raise SystemExit(main())
