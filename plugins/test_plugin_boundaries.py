"""Tests for plugins/scripts/check_plugin_boundaries.py.

Run: python3 plugins/test_plugin_boundaries.py
"""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "scripts"))

import check_plugin_boundaries as check  # noqa: E402


def test_current_tree_passes():
    assert check.sdk_violations() == []
    assert check.monolith_violations(check.MONOLITH.read_text(encoding="utf-8")) == []
    assert check.main() == 0


def test_current_monolith_matches_the_frozen_set_exactly():
    keys = {key for _, key in check.monolith_registrations(check.MONOLITH.read_text(encoding="utf-8"))}
    assert keys == check.MONOLITH_REGISTRATIONS


def test_sdk_rejects_framework_and_http_imports():
    with tempfile.TemporaryDirectory() as tmp:
        sdk = Path(tmp) / "omi-plugin-sdk"
        (sdk / "src").mkdir(parents=True)
        (sdk / "src" / "auth.py").write_text(
            "import requests\nfrom fastapi import Depends\nfrom starlette.requests import Request\nimport pydantic\n"
        )
        found = check.sdk_violations(sdk)
    assert found == [
        "omi-plugin-sdk/src/auth.py:1: imports requests",
        "omi-plugin-sdk/src/auth.py:2: imports fastapi",
        "omi-plugin-sdk/src/auth.py:3: imports starlette.requests",
    ], found


def test_monolith_rejects_new_router_and_route():
    source = check.MONOLITH.read_text(encoding="utf-8") + (
        "\napp.include_router(mentor_router.router)\n"
        "@app.post('/mentor')\nasync def mentor():\n    pass\n"
        "app.add_api_route('/x', mentor)\n"
    )
    found = [line.split(": ", 1)[1] for line in check.monolith_violations(source)]
    assert found == [
        "new app registration include_router(mentor_router.router)",
        "new app registration post('/mentor')",
        "new app registration add_api_route('/x')",
    ], found


def test_monolith_allows_removing_a_router():
    source = check.MONOLITH.read_text(encoding="utf-8").replace("app.include_router(multion_router.router)\n", "")
    assert check.monolith_violations(source) == []


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"PASS {t.__name__}")
    print(f"\n{len(tests)} passed")
