"""Test ownership: the account-gated writes, for document doubles that have no transactions.

The deletion check itself is covered by ``test_no_writes_after_account_deletion`` and its emulator proof.
"""

import pytest

from database import live_account_writes


class _DirectTransaction:
    def set(self, ref, data, merge=False):
        ref.set(data, **({'merge': merge} if merge else {}))

    def create(self, ref, data):
        ref.create(data)


@pytest.fixture
def direct_account_writes(monkeypatch):
    """The account is open and each gated write goes straight to its document double."""
    monkeypatch.setattr(live_account_writes, 'transactional', lambda function: function)
    monkeypatch.setattr(live_account_writes, 'require_active_account', lambda *_: None)
    monkeypatch.setattr(live_account_writes, 'require_account_not_erasing', lambda *_: None)
    monkeypatch.setattr(
        live_account_writes, 'run_transactional', lambda _client, function, **_: function(_DirectTransaction())
    )
