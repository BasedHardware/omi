#!/usr/bin/env python3
"""Freeze the plugin SDK's models-only scope and the legacy monolith's route surface.

(a) ``plugins/omi-plugin-sdk/`` is models only: it must not import a web
    framework or HTTP client (``fastapi``, ``starlette``, ``requests``). Its
    auth/webhook/FastAPI helpers were removed in July 2026.
(b) ``plugins/main.py`` is a legacy monolith kept only for its Cloud Run target:
    its routers, routes and mounts are frozen at the set below. Removing one is
    fine; adding one fails. New plugin behavior goes in an ``omi-*-app/`` service.

Stdlib-only and static (AST), so it runs without the plugin dependencies.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

PLUGINS = Path(__file__).resolve().parents[1]
SDK_ROOT = PLUGINS / "omi-plugin-sdk"
MONOLITH = PLUGINS / "main.py"

SDK_BANNED_IMPORTS = frozenset({"fastapi", "starlette", "requests"})

# Every app registration in plugins/main.py as of 2026-12-18: 6 routers, root, /health, one static mount.
MONOLITH_REGISTRATIONS = frozenset(
    {
        "include_router(basic_conversation_created_router.router)",
        "include_router(oauth_conversation_created_router.router)",
        "include_router(zapier_conversation_created_router.router)",
        "include_router(multion_router.router)",
        "include_router(subscription_router.router)",
        "include_router(hey_omi.router)",
        "get('/')",
        "add_api_route('/health')",
        "mount('/templates/static')",
    }
)
APP_REGISTRATION_METHODS = frozenset(
    {"include_router", "add_api_route", "add_route", "mount", "route", "api_route", "websocket", "add_websocket_route"}
    | {"get", "post", "put", "patch", "delete", "head", "options", "trace"}
)


def sdk_violations(sdk_root: Path = SDK_ROOT) -> list[str]:
    found: list[str] = []
    for path in sorted(sdk_root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                modules = [node.module]
            else:
                continue
            for module in modules:
                if module.split(".")[0] in SDK_BANNED_IMPORTS:
                    found.append(f"{path.relative_to(sdk_root.parent)}:{node.lineno}: imports {module}")
    return found


def _registration(call: ast.Call) -> str:
    """Render ``app.<method>(...)`` as its frozen key: router name, or the path literal."""
    method = call.func.attr  # type: ignore[union-attr]
    if method == "include_router":
        return f"include_router({ast.unparse(call.args[0]) if call.args else ''})"
    first = call.args[0] if call.args else None
    return f"{method}({ast.unparse(first) if first is not None else ''})"


def monolith_registrations(source: str) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    for node in ast.walk(ast.parse(source)):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "app"
            and node.func.attr in APP_REGISTRATION_METHODS
        ):
            found.append((node.lineno, _registration(node)))
    return sorted(found)


def monolith_violations(source: str, label: str = "plugins/main.py") -> list[str]:
    return [
        f"{label}:{line}: new app registration {key}"
        for line, key in monolith_registrations(source)
        if key not in MONOLITH_REGISTRATIONS
    ]


def main() -> int:
    sdk = sdk_violations()
    monolith = monolith_violations(MONOLITH.read_text(encoding="utf-8"))
    for line in sdk:
        print(f"FAIL: {line}", file=sys.stderr)
    if sdk:
        print("Fix: omi-plugin-sdk is models only; put HTTP/framework code in the omi-*-app service.", file=sys.stderr)
    for line in monolith:
        print(f"FAIL: {line}", file=sys.stderr)
    if monolith:
        print(
            "Fix: plugins/main.py is frozen; add the route to an independently deployed omi-*-app/ service instead.",
            file=sys.stderr,
        )
    if sdk or monolith:
        return 1
    print("OK: plugin SDK is models-only and the legacy monolith route surface is unchanged.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
