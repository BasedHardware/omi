"""Hermetic unit tests for feedback admin router key verification."""

import hashlib

import pytest
from fastapi import HTTPException

import routers.feedback_admin as fa


def _key_id(key):
    return hashlib.sha256(key.encode()).hexdigest()[:8]


def test_verify_admin_key_valid(monkeypatch):
    """Valid key returns the unattributed audit identity."""
    monkeypatch.setenv('ADMIN_KEY', 'k')

    assert fa._verify_admin_key(x_admin_key='k', x_admin_user=None) == f'admin:{_key_id("k")}/unattributed'


def test_verify_admin_key_unset_403(monkeypatch):
    """Unset ADMIN_KEY rejects any presented key with 403."""
    monkeypatch.delenv('ADMIN_KEY', raising=False)

    with pytest.raises(HTTPException) as exc_info:
        fa._verify_admin_key(x_admin_key='anything')
    assert exc_info.value.status_code == 403


def test_verify_admin_key_invalid_header(monkeypatch):
    """Wrong key raises 403 with the invalid-key detail."""
    monkeypatch.setenv('ADMIN_KEY', 'k')

    with pytest.raises(HTTPException) as exc_info:
        fa._verify_admin_key(x_admin_key='wrong-key')
    assert exc_info.value.status_code == 403
    assert exc_info.value.detail == 'Invalid admin key'


def test_verify_admin_key_attribution(monkeypatch):
    """X-Admin-User is carried into the returned audit identity."""
    monkeypatch.setenv('ADMIN_KEY', 'k')

    assert fa._verify_admin_key(x_admin_key='k', x_admin_user='uid-123') == f'admin:{_key_id("k")}/uid-123'


def test_verify_admin_key_attribution_truncated(monkeypatch):
    """X-Admin-User longer than 64 chars is truncated in the identity."""
    monkeypatch.setenv('ADMIN_KEY', 'k')

    identity = fa._verify_admin_key(x_admin_key='k', x_admin_user='u' * 100)
    assert identity == f'admin:{_key_id("k")}/{"u" * 64}'
