"""Test ownership: the account_deletions collection for tests that keep the real status reader and access rule."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from database import account_deletion_marker, fsr_read_cache

BLOCKED_STATUSES = ('pending_deletion', 'pending', 'running', 'completed', '')


@pytest.fixture
def markers(monkeypatch):
    """Statuses by uid, or an exception for an unreadable one."""
    rows = {}

    def read(uid):
        if isinstance(rows.get(uid), Exception):
            raise rows[uid]
        return SimpleNamespace(exists=uid in rows, to_dict=lambda: {'wipe_status': rows.get(uid)})

    monkeypatch.setattr(account_deletion_marker, 'account_deletion_firestore_client', lambda **_kw: MagicMock())
    monkeypatch.setattr(account_deletion_marker, 'mcp_auth_client', lambda: None)
    monkeypatch.setattr(
        account_deletion_marker,
        'account_deletion_document',
        lambda uid, **_kw: SimpleNamespace(get=lambda **_options: read(uid)),
    )
    monkeypatch.setattr(fsr_read_cache, 'cached_read', lambda _family, _uid, _variant, fetch, **_kw: fetch())
    return rows
