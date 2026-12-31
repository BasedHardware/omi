"""Shared task handoff must offload synchronous Firestore calls from the event loop."""

import ast
from pathlib import Path

SOURCE_PATHS = (Path(__file__).resolve().parents[2] / "utils" / "task_integrations_ops.py",)
BLOCKING = {
    "get_task_integration",
    "set_task_integration",
    "update_task_integration_sign_in",
    "delete_task_integration",
}


def _trees():
    return [ast.parse(path.read_text(encoding="utf-8")) for path in SOURCE_PATHS]


def _async_funcs(tree):
    return [n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef)]


def test_run_blocking_is_imported():
    # Semantic check (not an exact-string match) so import reordering or reformatting does not break it.
    imported = set()
    for tree in _trees():
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "utils.executors":
                imported.update(alias.name for alias in node.names)
    assert {"db_executor", "run_blocking"} <= imported


def test_no_async_handler_calls_task_integration_db_directly():
    # In an async function, a direct call is `Call(func=users_db.<fn>)`. The offloaded form passes
    # `users_db.<fn>` as a bare argument to run_blocking, so it is an Attribute, not a Call.
    offenders = []
    for tree in _trees():
        for fn in _async_funcs(tree):
            for node in ast.walk(fn):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "users_db"
                    and node.func.attr in BLOCKING
                ):
                    offenders.append((fn.name, node.func.attr, node.lineno))
    assert (
        not offenders
    ), f"async handlers call sync task-integration Firestore directly (use run_blocking): {offenders}"


def test_async_handlers_offload_task_integration_calls():
    # Confirm the offloading is actually present (not just that the direct calls vanished).
    wrapped = set()
    for tree in _trees():
        for fn in _async_funcs(tree):
            for node in ast.walk(fn):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "run_blocking":
                    if any(isinstance(a, ast.Attribute) and a.attr in BLOCKING for a in node.args):
                        wrapped.add(fn.name)
    assert {"_go_on_with", "perform_request_with_token_retry"} <= wrapped
