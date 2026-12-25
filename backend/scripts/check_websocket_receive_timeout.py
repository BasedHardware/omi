#!/usr/bin/env python3
"""Reject unbounded WebSocket receives in backend routers.

A bare ``await websocket.receive()`` waits forever on a silent client, pinning
the handler, its per-connection tasks and any upstream socket it holds. The
omni relay shipped exactly that (``routers/omni_relay.py`` client pump) while
every other router bounded its receive. Every ``await <socket>.receive*()``
under ``backend/routers/`` must therefore sit inside ``asyncio.wait_for(...)``
or an ``async with asyncio.timeout(...)`` block.
"""

from __future__ import annotations

import argparse
import ast
import sys
from dataclasses import dataclass
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
SOURCE_ROOT = Path("backend/routers")
RECEIVE_METHODS = frozenset({"receive", "receive_text", "receive_bytes", "receive_json"})

FIX = (
    "Fix: msg = await asyncio.wait_for(websocket.receive(), timeout=WS_RECEIVE_TIMEOUT) "
    "and handle asyncio.TimeoutError by ending the session (see routers/pusher.py), "
    "or wrap the receive in `async with asyncio.timeout(...)`."
)


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    call: str


def _is_timeout_context(item: ast.withitem) -> bool:
    expr = item.context_expr
    if not isinstance(expr, ast.Call):
        return False
    func = expr.func
    name = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else None
    return name in {"timeout", "timeout_at"}


class _Visitor(ast.NodeVisitor):
    def __init__(self) -> None:
        self.timeout_depth = 0
        self.found: list[tuple[int, str]] = []

    def visit_AsyncWith(self, node: ast.AsyncWith) -> None:
        bounded = any(_is_timeout_context(item) for item in node.items)
        for item in node.items:
            self.visit(item)
        self.timeout_depth += bounded
        for statement in node.body:
            self.visit(statement)
        self.timeout_depth -= bounded

    def visit_Await(self, node: ast.Await) -> None:
        call = node.value
        if (
            self.timeout_depth == 0
            and isinstance(call, ast.Call)
            and isinstance(call.func, ast.Attribute)
            and call.func.attr in RECEIVE_METHODS
        ):
            self.found.append((node.lineno, ast.unparse(call)))
        self.generic_visit(node)


def findings(source: str, relative_path: str) -> list[Finding]:
    visitor = _Visitor()
    visitor.visit(ast.parse(source, filename=relative_path))
    return [Finding(relative_path, line, call) for line, call in visitor.found]


def collect_findings(repository_root: Path) -> list[Finding]:
    source_root = repository_root / SOURCE_ROOT
    if not source_root.is_dir():
        raise RuntimeError(f"scan root not found: {source_root}")
    result: list[Finding] = []
    for path in sorted(source_root.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        result.extend(findings(path.read_text(encoding="utf-8"), path.relative_to(repository_root).as_posix()))
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, default=REPOSITORY_ROOT, help="Repository root to scan.")
    args = parser.parse_args()
    try:
        result = collect_findings(args.root.resolve())
    except (OSError, SyntaxError, UnicodeDecodeError, RuntimeError) as exc:
        print(f"FAIL: websocket receive-timeout check could not run: {exc}", file=sys.stderr)
        return 2
    if result:
        print("FAIL: unbounded WebSocket receive in backend/routers:", file=sys.stderr)
        for finding in result:
            print(f"{finding.path}:{finding.line}: await {finding.call}", file=sys.stderr)
        print(FIX, file=sys.stderr)
        return 1
    print("OK: every WebSocket receive in backend/routers is bounded by a timeout.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
