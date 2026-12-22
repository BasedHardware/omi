"""Released desktop paywall wire fields retain the permanently-disabled answers."""

import ast
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[2]


def _function(path, name, namespace):
    tree = ast.parse((BACKEND / path).read_text())
    function = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    function.decorator_list = []
    # Route annotations/defaults are dependency injection, irrelevant to this pure answer.
    function.returns = None
    for arg in function.args.args:
        arg.annotation = None
    function.args.defaults = []
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(path), 'exec'), namespace)
    return namespace[name]


@pytest.mark.parametrize('platform', [None, 'desktop', 'macos', 'windows', 'ios', 'android'])
def test_paywall_status_remains_false_without_any_entitlement_or_cache_lookup(platform):
    from pydantic import BaseModel

    class Response(BaseModel):
        paywalled: bool

    answer = _function('routers/users.py', 'get_user_paywall_status', {'PaywallStatusResponse': Response})
    assert answer('any-user', platform, platform).model_dump() == {'paywalled': False}
