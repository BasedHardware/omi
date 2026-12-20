#!/usr/bin/env python3
"""Diff-scoped AST lint blocking new unbounded Firestore collection scans in backend/utils/."""

from __future__ import annotations

import argparse
import ast
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

_GUARDED_COLLECTIONS = frozenset({"users", "conversations"})
_COLLECTION_METHODS = frozenset({"collection", "collection_group"})
_BOUNDING_METHODS = frozenset({"where", "limit", "limit_to_last"})
_ALLOW_MARKER_RE = re.compile(r"#\s*allow-full-scan:\s*\S+")


@dataclass(frozen=True)
class ScanFinding:
    path: str
    line: int
    collection: str
    function: str


def _literal_collection_name(node: ast.Call) -> str | None:
    if not node.args:
        return None
    arg = node.args[0]
    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
        return arg.value
    return None


def _resolve_collection_chain(expr: ast.expr, bindings: dict[str, tuple[str, bool]]) -> tuple[str, bool] | None:
    """Return `(collection_name, is_bounded)` if *expr* originates from a guarded collection/collection_group."""
    has_bound = False
    cur: ast.expr = expr
    while True:
        if isinstance(cur, ast.Call) and isinstance(cur.func, ast.Attribute):
            method = cur.func.attr
            if method in _BOUNDING_METHODS:
                has_bound = True
            elif method in _COLLECTION_METHODS:
                name = _literal_collection_name(cur)
                if name in _GUARDED_COLLECTIONS:
                    return (name, has_bound)
                return None
            elif method == "document":
                return None
            cur = cur.func.value
        elif isinstance(cur, ast.Name):
            bound = bindings.get(cur.id)
            if bound is None:
                return None
            col_name, var_bounded = bound
            return (col_name, has_bound or var_bounded)
        else:
            return None


def _unbounded_collection_for_stream(call: ast.Call, bindings: dict[str, tuple[str, bool]]) -> str | None:
    """Return the guarded collection name if *call* is an unbounded `.stream()` chain."""
    if not isinstance(call.func, ast.Attribute) or call.func.attr != "stream":
        return None
    resolved = _resolve_collection_chain(call.func.value, bindings)
    if resolved is None:
        return None
    col_name, is_bounded = resolved
    return None if is_bounded else col_name


def _has_allow_comment(lines: list[str], start_line: int, end_line: int) -> bool:
    # Accept a preceding-line directive only when that line is comment-only so an
    # inline comment on an earlier statement cannot silently exempt the next line.
    if start_line >= 2:
        prev = lines[start_line - 2]
        if prev.lstrip().startswith("#") and _ALLOW_MARKER_RE.search(prev):
            return True
    hi = min(len(lines), end_line)
    for lineno in range(max(1, start_line), hi + 1):
        if _ALLOW_MARKER_RE.search(lines[lineno - 1]):
            return True
    return False


def scan_source(path: str, source: str) -> list[ScanFinding]:
    """Return unbounded `.collection('users'|'conversations')...stream()` calls in *source*."""
    try:
        tree = ast.parse(source, filename=path)
    except SyntaxError:
        return []
    lines = source.splitlines()
    findings: list[ScanFinding] = []

    class _Visitor(ast.NodeVisitor):
        def __init__(self) -> None:
            self._fn_stack: list[str] = ["<module>"]
            self._bindings_stack: list[dict[str, tuple[str, bool]]] = [{}]

        def _visit_fn(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
            self._fn_stack.append(node.name)
            self._bindings_stack.append({})
            self.generic_visit(node)
            self._bindings_stack.pop()
            self._fn_stack.pop()

        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            self._visit_fn(node)

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            self._visit_fn(node)

        def _record_binding(self, target: ast.expr, value: ast.expr | None) -> None:
            if not isinstance(target, ast.Name):
                return
            bindings = self._bindings_stack[-1]
            resolved = _resolve_collection_chain(value, bindings) if value is not None else None
            if resolved is not None:
                bindings[target.id] = resolved
            else:
                bindings.pop(target.id, None)

        def visit_Assign(self, node: ast.Assign) -> None:
            self.visit(node.value)
            for target in node.targets:
                self._record_binding(target, node.value)

        def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
            if node.value is not None:
                self.visit(node.value)
            self._record_binding(node.target, node.value)

        def visit_Call(self, node: ast.Call) -> None:
            col = _unbounded_collection_for_stream(node, self._bindings_stack[-1])
            if col is not None:
                start = getattr(node, "lineno", 1)
                end = getattr(node, "end_lineno", start)
                if not _has_allow_comment(lines, start, end):
                    findings.append(ScanFinding(path=path, line=start, collection=col, function=self._fn_stack[-1]))
            self.generic_visit(node)

    _Visitor().visit(tree)
    return findings


def _git_show(root: Path, ref: str, path: str) -> str | None:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    proc = subprocess.run(
        ["git", "show", f"{ref}:{path}"],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.stdout if proc.returncode == 0 else None


def find_new_violations(root: Path, base: str, paths: list[str]) -> list[ScanFinding]:
    """Compare AST scan counts per (function, collection) against *base* so existing lines are grandfathered."""
    violations: list[ScanFinding] = []
    for rel in paths:
        if not rel.startswith("backend/utils/") or not rel.endswith(".py"):
            continue
        candidate = root / rel
        if not candidate.is_file():
            continue
        current_findings = scan_source(rel, candidate.read_text(encoding="utf-8"))
        if not current_findings:
            continue
        base_text = _git_show(root, base, rel)
        base_counts: dict[tuple[str, str], int] = {}
        if base_text is not None:
            for item in scan_source(rel, base_text):
                key = (item.function, item.collection)
                base_counts[key] = base_counts.get(key, 0) + 1
        seen: dict[tuple[str, str], int] = {}
        for item in current_findings:
            key = (item.function, item.collection)
            seen[key] = seen.get(key, 0) + 1
            if seen[key] > base_counts.get(key, 0):
                violations.append(item)
    return violations


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--changed-files", required=True, type=Path)
    parser.add_argument("--base", required=True)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    args = parser.parse_args()

    paths = [p.strip() for p in args.changed_files.read_text(encoding="utf-8").splitlines() if p.strip()]
    violations = find_new_violations(args.root.resolve(), args.base, paths)
    if violations:
        print("FAIL: new unbounded Firestore collection scan(s) detected in backend/utils/:", file=sys.stderr)
        for v in violations:
            print(
                f"  - {v.path}:{v.line} ({v.function}): .collection({v.collection!r})...stream() "
                "without .where(...)/.limit(...) or `# allow-full-scan: <budget-ref>`",
                file=sys.stderr,
            )
        return 1
    print("Unbounded Firestore scan lint passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
