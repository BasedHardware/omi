"""Transactional account-deletion fence for default subscription provisioning on read.

Ensures _s4_get_user_subscription_uncached never recreates users/{uid} when a blocking
account_deletions/{uid} marker exists, while preserving normal provisioning for active
and restored accounts.
"""

import pytest

from database import users as users_db
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore


@pytest.mark.parametrize('wipe_status', ['pending_deletion', 'pending', 'running', 'completed', None, 123])
def test_default_subscription_read_does_not_recreate_deleting_user_doc(monkeypatch, wipe_status):
    db = StrictFirestore()
    uid = 'uid-deleting'
    db.rows[('account_deletions', uid)] = {} if wipe_status is None else {'wipe_status': wipe_status}
    observed = []
    monkeypatch.setattr(users_db, 'observe_subscription', lambda *args: observed.append(args))

    sub = users_db._s4_get_user_subscription_uncached(uid, firestore_client=db)

    assert sub.plan.value == 'basic'
    assert ('users', uid) not in db.rows
    assert observed == []


@pytest.mark.parametrize('wipe_status', [None, 'cancelled', 'billing_failed'])
def test_default_subscription_read_provisions_active_or_restored_user(monkeypatch, wipe_status):
    db = StrictFirestore()
    uid = 'uid-active'
    if wipe_status is not None:
        db.rows[('account_deletions', uid)] = {'wipe_status': wipe_status}

    sub = users_db._s4_get_user_subscription_uncached(uid, firestore_client=db)

    assert sub.plan.value == 'basic'
    assert ('users', uid) in db.rows
    assert db.rows[('users', uid)]['subscription']['plan'] == 'basic'


def test_default_subscription_read_preserves_existing_user_fields_and_does_not_clobber(monkeypatch):
    db = StrictFirestore({('users', 'uid-existing'): {'language': 'en'}})
    sub = users_db._s4_get_user_subscription_uncached('uid-existing', firestore_client=db)

    assert sub.plan.value == 'basic'
    assert db.rows[('users', 'uid-existing')]['language'] == 'en'
    assert db.rows[('users', 'uid-existing')]['subscription']['plan'] == 'basic'


def test_default_subscription_read_does_not_overwrite_concurrent_paid_subscription(monkeypatch):
    db = StrictFirestore()
    uid = 'uid-race'
    observed = []
    monkeypatch.setattr(users_db, 'observe_subscription', lambda *args: observed.append(args))

    # Simulate a paid subscription written after the initial read and before the transaction runs.
    orig_user_snapshot = users_db.user_snapshot

    def _inject_concurrent_paid(*args, **kwargs):
        snap = orig_user_snapshot(*args, **kwargs)
        db.rows[('users', uid)] = {'subscription': {'plan': 'unlimited', 'status': 'active'}}
        return snap

    monkeypatch.setattr(users_db, 'user_snapshot', _inject_concurrent_paid)

    users_db._s4_get_user_subscription_uncached(uid, firestore_client=db)

    assert db.rows[('users', uid)]['subscription']['plan'] == 'unlimited'
    assert observed == []
