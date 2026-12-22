#!/usr/bin/env python3
"""Phase 1.2 gate: assert no route handler has a ``data: dict`` body parameter.

Every JSON request body must be a Pydantic model so FastAPI validates the shape
and the OpenAPI spec carries a real schema. The shrinking baseline below records existing notification payloads. New raw
bodies fail, and removed entries must be deleted from the baseline.

Exit 0 if clean; exit 1 if any unjustified ``data: dict`` remains.
"""

from __future__ import annotations

import ast
import pathlib
import sys

ROUTER_DIR = pathlib.Path(__file__).resolve().parent.parent / "routers"
METHODS = {"get", "post", "put", "patch", "delete", "api_route", "head", "options", "websocket"}

# (file, function_name) -> reason
LEGIT_FREE_FORM = {
    ("notifications.py", "send_notification_to_user"): "Existing free-form notification payload",
    ("notifications.py", "send_app_notification_to_user"): "Existing free-form app notification payload",
}


def _is_route_handler(node: ast.AST) -> bool:
    for dec in getattr(node, "decorator_list", []):
        call = dec if isinstance(dec, ast.Call) else None
        if call and isinstance(call.func, ast.Attribute) and call.func.attr in METHODS:
            return True
    return False


def _has_data_dict_arg(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    # Inspect every parameter kind (positional, positional-only, keyword-only)
    # so a `def route(*, data: dict)` cannot bypass the gate.
    all_args = list(node.args.args) + list(node.args.kwonlyargs) + list(node.args.posonlyargs)
    for arg in all_args:
        if arg.arg != "data":
            continue
        ann = arg.annotation
        root = ann.value if isinstance(ann, ast.Subscript) else ann
        # Both imported Dict and qualified typing.Dict remain free-form bodies.
        if isinstance(root, ast.Name) and root.id in {"dict", "Dict"}:
            return True
        if isinstance(root, ast.Attribute) and root.attr in {"dict", "Dict"}:
            return True
    return False


def findings(router_dir: pathlib.Path) -> set[tuple[str, str]]:
    if not router_dir.is_dir():
        raise FileNotFoundError(router_dir)
    result = set()
    for p in sorted(router_dir.rglob("*.py")):
        tree = ast.parse(p.read_text(), filename=str(p))
        for node in ast.walk(tree):
            if (
                isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and _is_route_handler(node)
                and _has_data_dict_arg(node)
            ):
                result.add((p.relative_to(router_dir).as_posix(), node.name))
    return result


def violations(router_dir: pathlib.Path, baseline=LEGIT_FREE_FORM) -> list[str]:
    actual = findings(router_dir)
    return [f"New data: dict body: {key}" for key in sorted(actual - set(baseline))] + [
        f"Remove stale baseline: {key}" for key in sorted(set(baseline) - actual)
    ]


def main() -> int:
    try:
        errors = violations(ROUTER_DIR)
    except (OSError, SyntaxError) as error:
        print(error, file=sys.stderr)
        return 2
    print("\n".join(errors) if errors else f"OK: data dict bodies ({len(LEGIT_FREE_FORM)} baseline)")
    return int(bool(errors))


if __name__ == "__main__":
    sys.exit(main())
