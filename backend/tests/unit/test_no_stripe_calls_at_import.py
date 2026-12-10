"""Booting a backend container must not call Stripe.

Every Cloud Run instance imports ``main``. When ``main`` validated each configured Stripe
price with ``stripe.Price.retrieve`` at import time, a fleet-wide rollout of ``backend``,
``backend-integration`` and ``backend-sync`` sent hundreds of calls at once and exhausted
the account's shared Stripe rate limit, so user requests such as
``/v1/payments/available-plans`` also saw 429s. These tests read the module-level
statements of the startup modules and fail if a Stripe call or the price validator comes back.
"""

import ast
from pathlib import Path

import pytest

_BACKEND = Path(__file__).resolve().parents[2]
_STARTUP_MODULES = ("main.py", "utils/subscription.py")


def _module_level_nodes(tree: ast.Module):
    """Yield nodes that run at import: everything except function and class bodies."""
    stack = list(tree.body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        if isinstance(node, ast.ClassDef):
            # Decorators, bases and keywords run at import; method bodies do not.
            stack.extend(node.decorator_list)
            stack.extend(node.bases)
            stack.extend(node.keywords)
            stack.extend(n for n in node.body if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)))
            continue
        yield node
        stack.extend(ast.iter_child_nodes(node))


def _call_name(call: ast.Call) -> str:
    parts = []
    func = call.func
    while isinstance(func, ast.Attribute):
        parts.append(func.attr)
        func = func.value
    if isinstance(func, ast.Name):
        parts.append(func.id)
    return ".".join(reversed(parts))


def _import_time_calls(relative_path: str) -> list[str]:
    tree = ast.parse((_BACKEND / relative_path).read_text(), filename=relative_path)
    return [_call_name(node) for node in _module_level_nodes(tree) if isinstance(node, ast.Call)]


@pytest.mark.parametrize("relative_path", _STARTUP_MODULES)
def test_startup_module_does_not_validate_stripe_prices_at_import(relative_path):
    calls = _import_time_calls(relative_path)
    assert "validate_stripe_price_ids" not in calls, (
        f"{relative_path} calls validate_stripe_price_ids() at import; every booting container would "
        "hit the Stripe API and a rollout exhausts the shared Stripe rate limit"
    )


@pytest.mark.parametrize("relative_path", _STARTUP_MODULES)
def test_startup_module_makes_no_stripe_calls_at_import(relative_path):
    stripe_calls = [name for name in _import_time_calls(relative_path) if name.split(".")[0] == "stripe"]
    assert stripe_calls == [], f"{relative_path} calls Stripe at import time: {stripe_calls}"


def test_scanner_sees_a_module_level_call():
    """Guard the guard: a top-level call is reported, one inside a function is not."""
    tree = ast.parse(
        "import stripe\n"
        "validate_stripe_price_ids()\n"
        "if True:\n"
        "    stripe.Price.retrieve('p')\n"
        "def later():\n"
        "    stripe.Customer.retrieve('c')\n"
    )
    calls = [_call_name(node) for node in _module_level_nodes(tree) if isinstance(node, ast.Call)]
    assert "validate_stripe_price_ids" in calls
    assert "stripe.Price.retrieve" in calls
    assert "stripe.Customer.retrieve" not in calls
