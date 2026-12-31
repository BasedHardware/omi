import inspect

import pytest
from fastapi import HTTPException
from fastapi.params import Header
from pydantic_core import PydanticUndefined

import routers.fair_use_admin as fua


def test_verify_admin_key_empty(monkeypatch):
    """Empty string passed as x_admin_key returns HTTP 403."""
    monkeypatch.setenv('ADMIN_KEY', 'secret_admin_key_abc')

    with pytest.raises(HTTPException) as exc_info:
        fua._verify_admin_key(x_admin_key='')
    assert exc_info.value.status_code == 403
    assert exc_info.value.detail == 'Invalid admin key'


@pytest.mark.parametrize('wrong_key', ['wrong_token', 'tést-key'])
def test_verify_admin_key_invalid(monkeypatch, wrong_key):
    """Invalid string returns HTTP 403."""
    monkeypatch.setenv('ADMIN_KEY', 'secret_admin_key_abc')

    with pytest.raises(HTTPException) as exc_info:
        fua._verify_admin_key(x_admin_key=wrong_key)
    assert exc_info.value.status_code == 403
    assert exc_info.value.detail == 'Invalid admin key'


def test_verify_admin_key_success(monkeypatch):
    """Matching key returns admin audit identity with exact truncated sha256 hash."""
    monkeypatch.setenv('ADMIN_KEY', 'secret_admin_key_abc')

    res = fua._verify_admin_key(x_admin_key='secret_admin_key_abc')
    assert res == 'admin:352d6b69'


def test_verify_admin_key_header_is_required_in_signature():
    """Verify that x_admin_key is marked as required via Header(alias='X-Admin-Key')."""
    sig = inspect.signature(fua._verify_admin_key)
    param = sig.parameters['x_admin_key']
    assert isinstance(param.default, Header)
    assert param.default.alias == 'X-Admin-Key'
    assert param.default.default is PydanticUndefined or param.default.default is ...
