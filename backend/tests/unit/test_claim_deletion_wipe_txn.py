"""Unit tests for the _claim_deletion_wipe_txn transaction logic.

Tests the P1 race-condition fix: a fresh ``pending`` marker (recently
re-queued by a retrying delete request) must NOT be claimed inside the
transaction, because Firebase auth deletion may not have succeeded yet.

The real ``database.users`` module cannot be imported without Firestore
credentials (``_client.py`` calls ``firestore.Client()`` at module level),
so we stub only ``database._client`` before importing. Everything else in
``database.users`` is real Python that operates on the passed-in
transaction/doc_ref objects.
"""

import os
import sys
import types
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

os.environ.setdefault('ENCRYPTION_SECRET', 'test-secret-for-ci')

# ---------------------------------------------------------------------------
# Module stubbing with cleanup
# ---------------------------------------------------------------------------
# The real ``database.users`` module cannot be imported without Firestore
# credentials, so we install lightweight stubs for its transitive imports.
# We track every entry we touch so an autouse fixture can restore sys.modules
# after this module's tests finish — preventing the stubs from leaking into
# other unit tests in a multi-file pytest run (e.g. test_rate_limiting.py
# expects the real database.redis_db.check_rate_limit).
_STUB_PRIORS: dict[str, 'types.ModuleType | None'] = {}


def _install_stub(name, mod):
    """Install *mod* under *name*, remembering the prior sys.modules entry."""
    if name not in _STUB_PRIORS:
        _STUB_PRIORS[name] = sys.modules.get(name)
    sys.modules[name] = mod


# Stub database._client so firestore.Client() is never called at import time.
# We only need this for module load; the transaction function under test does
# not use the db singleton at all (it receives doc_ref as an argument).
_fake_client_mod = types.ModuleType('database._client')
setattr(_fake_client_mod, 'db', MagicMock())
setattr(_fake_client_mod, 'delete_collection_recursive', MagicMock())
setattr(_fake_client_mod, 'document_id_from_seed', MagicMock())
setattr(_fake_client_mod, 'get_firestore_client', MagicMock())
setattr(_fake_client_mod, 'get_data_plane_firestore_client', MagicMock())
setattr(_fake_client_mod, 'run_transactional', MagicMock())
setattr(_fake_client_mod, 'data_plane_db', getattr(_fake_client_mod, 'db'))
_install_stub('database._client', _fake_client_mod)

# Stub database.firestore_cache and database.redis_db since database/users.py
# imports from them at module level, and they transitively require real clients.
for _mod_name in ('database.firestore_cache', 'database.redis_db'):
    _mod = types.ModuleType(_mod_name)
    for _attr in (
        'CachePolicy',
        'get_or_fetch',
        'invalidate',
        'delete_cached_user_geolocation',
        'try_acquire_client_device_write_lock',
        'try_acquire_user_platform_write_lock',
    ):
        setattr(_mod, _attr, MagicMock())
    _install_stub(_mod_name, _mod)

# Stub utils.subscription (imported at module level for get_default_basic_subscription)
_utils_sub = types.ModuleType('utils.subscription')
setattr(_utils_sub, 'get_default_basic_subscription', MagicMock())
_install_stub('utils.subscription', _utils_sub)

# The deletion modules are imported against the stubs above, so record their prior
# sys.modules entry now; the autouse fixture below restores/removes it so the
# half-stubbed module does not leak into other unit-test modules.
for _module_name in ('database.account_deletion_grace', 'database.users'):
    if _module_name not in _STUB_PRIORS:
        _STUB_PRIORS[_module_name] = sys.modules.get(_module_name)

from database import users as users_db  # noqa: E402
from database import account_deletion_grace as deletion_grace_db  # noqa: E402

# Restore all stubbed sys.modules entries IMMEDIATELY after capturing the
# users_db reference. pytest imports/collects later test modules before any
# module-scoped fixture teardown runs, so if we waited for fixture teardown
# the half-stubbed entries (database._client, database.redis_db, etc.) would
# still be in sys.modules while later tests are collected, causing them to
# bind MagicMock-backed helpers instead of their own stubs or the real modules.
for _name, _prior in _STUB_PRIORS.items():
    if _prior is None:
        sys.modules.pop(_name, None)
    else:
        sys.modules[_name] = _prior
_db_pkg = sys.modules.get('database')
if _db_pkg is not None:
    for _attribute in ('users', 'account_deletion_grace'):
        if hasattr(_db_pkg, _attribute):
            delattr(_db_pkg, _attribute)


@pytest.fixture(autouse=True)
def legacy_transition_fixture(monkeypatch):
    # These stubbed references test transition guards only. The emulator suite
    # exercises those guards with the atomic writer and actual SDK transactions.
    monkeypatch.setenv('BATCH_ACCOUNT_PRIVACY_WRITER_ENABLED', 'false')


def _make_snapshot(data):
    """Create a minimal mock snapshot object."""
    snap = types.SimpleNamespace()
    snap.exists = data is not None
    snap.to_dict = lambda: data
    snap.id = data.get('uid') if data else None
    return snap


def _make_txn():
    """Create a mock transaction that records update calls."""
    updates = []
    sets = []
    txn = types.SimpleNamespace()
    txn._updates = updates
    txn._sets = sets
    txn.update = lambda ref, fields: updates.append((ref, fields))
    txn.set = lambda ref, fields, **kwargs: sets.append((ref, fields, kwargs))
    return txn


def _run_claim(data, stale_after=timedelta(minutes=10), running_stale_after=users_db.DELETION_WIPE_RUNNING_STALE_AFTER):
    """Run the claim transaction with given doc data, return (result, updates).

    The @transactional decorator wraps the raw function in a _Transactional
    object. We access the raw function via .to_wrap and call it directly with
    lightweight mocks, avoiding the need for a real Firestore transaction.
    """
    txn = _make_txn()
    txn_obj = users_db._claim_deletion_wipe_txn
    raw_fn = getattr(txn_obj, 'to_wrap', txn_obj)
    snapshot = _make_snapshot(data)

    class FakeDocRef:
        def get(self, transaction=None):
            return snapshot

    result = raw_fn(txn, FakeDocRef(), stale_after, running_stale_after, operation_id='claim')
    return result, txn._updates


def _run_task_claim(data):
    txn = _make_txn()
    snapshot = _make_snapshot(data)
    doc_ref = types.SimpleNamespace(get=lambda transaction=None: snapshot)
    raw_fn = getattr(users_db._claim_deletion_wipe_task_txn, 'to_wrap', users_db._claim_deletion_wipe_task_txn)
    return raw_fn(txn, doc_ref, users_db.DELETION_WIPE_RUNNING_STALE_AFTER, operation_id='task-claim'), txn._updates


def _run_restore(data):
    txn = _make_txn()
    snapshot = _make_snapshot(data)
    doc_ref = types.SimpleNamespace(get=lambda transaction=None: snapshot)
    raw_fn = getattr(
        deletion_grace_db._restore_user_deletion_txn,
        'to_wrap',
        deletion_grace_db._restore_user_deletion_txn,
    )
    return raw_fn(txn, doc_ref, operation_id='restore'), txn._updates


def _run_mark_grace(data, due_at):
    txn = _make_txn()
    snapshot = _make_snapshot(data)
    doc_ref = types.SimpleNamespace(id='uid1', get=lambda transaction=None: snapshot)
    raw_fn = getattr(
        deletion_grace_db._mark_user_deletion_grace_intent_txn,
        'to_wrap',
        deletion_grace_db._mark_user_deletion_grace_intent_txn,
    )
    result = raw_fn(txn, doc_ref, 'new-job', due_at)
    return result, txn._sets, txn._updates


def _run_mark_billing_failed(data):
    txn = _make_txn()
    txn_obj = users_db._mark_user_deletion_billing_failed_txn
    raw_fn = getattr(txn_obj, 'to_wrap', txn_obj)
    snapshot = _make_snapshot(data)

    class FakeDocRef:
        def get(self, transaction=None):
            return snapshot

    result = raw_fn(txn, FakeDocRef(), 'uid1', 'sub_123', 'stripe down', operation_id='billing')
    return result, txn._sets


def _run_mark_completed(data):
    txn = _make_txn()
    txn_obj = users_db._mark_user_deletion_wipe_completed_txn
    raw_fn = getattr(txn_obj, 'to_wrap', txn_obj)
    snapshot = _make_snapshot(data)

    class FakeDocRef:
        def get(self, transaction=None):
            return snapshot

    result = raw_fn(txn, FakeDocRef(), operation_id='complete')
    return result, txn._sets


def _run_record_late_cleanup(data, expected_instance_id='707'):
    txn = _make_txn()
    txn_obj = users_db._record_late_agent_vm_cleanup_txn
    raw_fn = getattr(txn_obj, 'to_wrap', txn_obj)
    snapshot = _make_snapshot(data)

    class FakeDocRef:
        def get(self, transaction=None):
            return snapshot

    result = raw_fn(
        txn,
        FakeDocRef(),
        'omi-agent-late',
        'us-central1-a',
        expected_instance_id,
        operation_id='late-cleanup',
    )
    return result, txn._sets


def _run_adopt_legacy_late_cleanup(data, expected_instance_id='808'):
    txn = _make_txn()
    txn_obj = users_db._adopt_legacy_late_agent_vm_cleanup_txn
    raw_fn = getattr(txn_obj, 'to_wrap', txn_obj)
    snapshot = _make_snapshot(data)

    class FakeDocRef:
        def get(self, transaction=None):
            return snapshot

    result = raw_fn(
        txn,
        FakeDocRef(),
        'omi-agent-legacyowner',
        'us-central1-a',
        expected_instance_id,
    )
    return result, txn._updates


def test_mark_completed_refuses_outstanding_late_vm_cleanup():
    result, sets = _run_mark_completed(
        {'wipe_status': 'running', 'late_agent_vm_cleanup': {'vmName': 'omi-agent-uid', 'zone': 'us-central1-a'}}
    )

    assert result is False
    assert sets[0][1]['wipe_status'] == 'failed'


def test_mark_completed_commits_without_late_vm_cleanup():
    result, sets = _run_mark_completed({'wipe_status': 'running'})

    assert result is True
    assert sets[0][1]['wipe_status'] == 'completed'


def test_record_late_cleanup_persists_numeric_instance_fence():
    result, sets = _run_record_late_cleanup({'wipe_status': 'running'})

    assert result is True
    assert sets[0][1]['late_agent_vm_cleanup'] == {
        'vmName': 'omi-agent-late',
        'zone': 'us-central1-a',
        'expectedInstanceId': '707',
    }


def test_record_late_cleanup_rejects_malformed_instance_fence():
    import pytest

    with pytest.raises(ValueError, match='must be numeric'):
        _run_record_late_cleanup({'wipe_status': 'running'}, 'not-an-id')


def test_adopt_legacy_late_cleanup_adds_exact_instance_fence():
    result, updates = _run_adopt_legacy_late_cleanup(
        {
            'wipe_status': 'failed',
            'late_agent_vm_cleanup': {'vmName': 'omi-agent-legacyowner', 'zone': 'us-central1-a'},
        }
    )

    assert result is True
    assert updates[0][1] == {'late_agent_vm_cleanup.expectedInstanceId': '808'}


def test_adopt_legacy_late_cleanup_refuses_a_changed_record():
    result, updates = _run_adopt_legacy_late_cleanup(
        {
            'wipe_status': 'failed',
            'late_agent_vm_cleanup': {'vmName': 'omi-agent-other', 'zone': 'us-central1-a'},
        }
    )

    assert result is False
    assert updates == []


def test_mark_billing_failed_allows_pre_wipe_states():
    result, sets = _run_mark_billing_failed({'uid': 'uid1', 'wipe_status': 'deleting_auth'})

    assert result is True
    assert len(sets) == 1
    _, fields, kwargs = sets[0]
    assert fields['wipe_status'] == 'billing_failed'
    assert fields['billing_subscription_id'] == 'sub_123'
    assert fields['billing_error'] == 'stripe down'
    assert kwargs == {'merge': True}


def test_mark_billing_failed_does_not_clobber_terminal_wipes():
    for status in ('cancelled', 'completed'):
        result, sets = _run_mark_billing_failed({'uid': 'uid1', 'wipe_status': status})
        assert result is False
        assert sets == []


def test_claim_txn_skips_fresh_pending_marker():
    """P1: a fresh pending marker (recently queued) must NOT be claimed.

    This is the exact race condition flagged in the review: the reconciler
    query returns a stale pending record, but by the time the transaction
    runs a new delete request has refreshed wipe_queued_at. Claiming it
    would enqueue a wipe before Firebase auth deletion has succeeded.
    """
    now = datetime.now(timezone.utc)
    data = {
        'uid': 'uid1',
        'wipe_status': 'pending',
        'wipe_queued_at': now - timedelta(seconds=30),  # fresh: only 30s old
    }
    result, updates = _run_claim(data)
    assert result is None
    assert len(updates) == 0  # no transaction.update called


def test_claim_txn_claims_stale_pending_marker():
    """A stale pending marker (older than stale_after) IS claimed."""
    now = datetime.now(timezone.utc)
    data = {
        'uid': 'uid1',
        'wipe_status': 'pending',
        'wipe_queued_at': now - timedelta(minutes=15),  # stale: 15min old
    }
    result, updates = _run_claim(data)
    assert result == 'uid1'
    assert len(updates) == 1
    assert updates[0][1]['wipe_status'] == 'retrying'
    assert 'wipe_claimed_at' in updates[0][1]


def test_claim_txn_claims_failed_marker():
    """A failed marker is always claimable regardless of age."""
    now = datetime.now(timezone.utc)
    data = {
        'uid': 'uid1',
        'wipe_status': 'failed',
        'wipe_failed_at': now - timedelta(seconds=5),  # recent failure
    }
    result, updates = _run_claim(data)
    assert result == 'uid1'
    assert updates[0][1]['wipe_status'] == 'retrying'


def test_claim_txn_skips_fresh_retrying_claim():
    """A retrying claim that is not stale is refused."""
    now = datetime.now(timezone.utc)
    data = {
        'uid': 'uid1',
        'wipe_status': 'retrying',
        'wipe_claimed_at': now - timedelta(seconds=30),  # fresh claim
    }
    result, updates = _run_claim(data)
    assert result is None
    assert len(updates) == 0


def test_claim_txn_skips_queued_retrying_claim():
    """A retrying claim that is stale for ``stale_after`` (10 min) but fresh
    for ``running_stale_after`` (45 min) is NOT re-claimed.

    This is the review fix: a queued-but-not-yet-running retrying claim
    should not be re-enqueued by the periodic reconciler.
    """
    now = datetime.now(timezone.utc)
    data = {
        'uid': 'uid1',
        'wipe_status': 'retrying',
        'wipe_claimed_at': now - timedelta(minutes=15),  # stale for 10 min, fresh for 45 min
    }
    result, updates = _run_claim(data)
    assert result is None
    assert len(updates) == 0


def test_claim_txn_reclaims_stale_retrying_claim():
    """A retrying claim older than ``running_stale_after`` (45 min) is re-claimed.

    The longer window is used because a retrying wipe was just claimed and
    enqueued; if the executor backlog is full the future may sit queued
    beyond the 10-min ``stale_after`` without transitioning to ``running``.
    """
    now = datetime.now(timezone.utc)
    data = {
        'uid': 'uid1',
        'wipe_status': 'retrying',
        'wipe_claimed_at': now - timedelta(minutes=46),  # stale: 46min > 45min running_stale_after
    }
    result, updates = _run_claim(data)
    assert result == 'uid1'
    # Only updates wipe_claimed_at (doesn't re-set wipe_status, already retrying)
    assert 'wipe_status' not in updates[0][1]
    assert 'wipe_claimed_at' in updates[0][1]


def test_grace_wipe_cannot_be_reconciled_before_its_deadline_or_action_receipt():
    now = datetime.now(timezone.utc)
    for data in (
        {
            'uid': 'uid1',
            'wipe_status': 'pending_deletion',
            'wipe_due_at': now + timedelta(seconds=1),
            'grace_actions_complete': True,
        },
        {
            'uid': 'uid1',
            'wipe_status': 'pending_deletion',
            'wipe_due_at': now - timedelta(seconds=1),
            'grace_actions_complete': False,
        },
    ):
        result, updates = _run_claim(data)
        assert result is None
        assert updates == []


def test_grace_intent_persists_due_time_and_starts_fenced():
    due_at = datetime.now(timezone.utc) + timedelta(days=14)
    result, sets, updates = _run_mark_grace(None, due_at)

    assert result['wipe_job_id'] == 'new-job'
    assert result['mode'] == 'created'
    assert sets[0][1]['wipe_status'] == 'pending_deletion'
    assert sets[0][1]['wipe_due_at'] == due_at
    assert sets[0][1]['grace_actions_complete'] is False
    assert updates == []


def test_repeated_grace_intent_preserves_the_original_deadline():
    original_due_at = datetime.now(timezone.utc) + timedelta(days=7)
    result, sets, updates = _run_mark_grace(
        {
            'uid': 'uid1',
            'wipe_status': 'pending_deletion',
            'wipe_job_id': 'existing-job',
            'wipe_due_at': original_due_at,
            'grace_actions_complete': True,
        },
        original_due_at + timedelta(days=14),
    )

    assert result == {
        'wipe_job_id': 'existing-job',
        'dispatch_claimed': False,
        'mode': 'joined',
        'wipe_status': 'pending_deletion',
        'wipe_due_at': original_due_at,
    }
    assert sets == []
    assert updates == []


def test_grace_wipe_becomes_reconcilable_only_after_deadline_and_immediate_actions():
    data = {
        'uid': 'uid1',
        'wipe_status': 'pending_deletion',
        'wipe_due_at': datetime.now(timezone.utc) - timedelta(seconds=1),
        'grace_actions_complete': True,
    }
    result, updates = _run_claim(data)
    assert result == 'uid1'
    assert updates[0][1]['wipe_status'] == 'retrying'


def test_cloud_task_wipe_claim_rechecks_grace_deadline():
    future = {
        'uid': 'uid1',
        'wipe_status': 'pending_deletion',
        'wipe_due_at': datetime.now(timezone.utc) + timedelta(days=1),
        'grace_actions_complete': True,
    }
    result, updates = _run_task_claim(future)
    assert result == 'not_actionable'
    assert updates == []

    due = {
        **future,
        'wipe_due_at': datetime.now(timezone.utc) - timedelta(seconds=1),
    }
    result, updates = _run_task_claim(due)
    assert result == 'claimed'
    assert updates[0][1]['wipe_status'] == 'retrying'


def test_restore_and_due_wipe_race_has_one_transactional_winner():
    future = {
        'uid': 'uid1',
        'wipe_status': 'pending_deletion',
        'wipe_due_at': datetime.now(timezone.utc) + timedelta(days=1),
        'grace_actions_complete': True,
    }
    result, updates = _run_restore(future)
    assert result == 'restored'
    assert updates[0][1]['wipe_status'] == 'cancelled'

    expired = {**future, 'wipe_due_at': datetime.now(timezone.utc) - timedelta(seconds=1)}
    result, updates = _run_restore(expired)
    assert result == 'window_expired'
    assert updates == []


def test_claim_txn_returns_none_for_missing_doc():
    """A non-existent document returns None."""
    result, updates = _run_claim(None)
    assert result is None
    assert len(updates) == 0


def test_claim_txn_returns_none_for_unknown_status():
    """An unknown status (e.g. 'completed', 'cancelled') returns None."""
    data = {
        'uid': 'uid1',
        'wipe_status': 'completed',
        'wipe_completed_at': datetime.now(timezone.utc),
    }
    result, updates = _run_claim(data)
    assert result is None
    assert len(updates) == 0


# ---------------------------------------------------------------------------
# running state tests (review P2: don't reclaim live wipes solely by age)
# ---------------------------------------------------------------------------


def test_claim_txn_skips_fresh_running_marker():
    """A fresh ``running`` marker belongs to a live worker — must NOT be claimed.

    This is the core fix for the review concern: a slow but live wipe should
    not be duplicate-claimed just because it has been running for a while.
    The ``running`` stale window (default 45 min) is much longer than the
    ``pending`` stale window (10 min).
    """
    now = datetime.now(timezone.utc)
    data = {
        'uid': 'uid1',
        'wipe_status': 'running',
        'wipe_running_at': now - timedelta(minutes=12),  # 12 min: stale for pending, fresh for running
    }
    result, updates = _run_claim(data)
    assert result is None
    assert len(updates) == 0


def test_claim_txn_claims_stale_running_marker():
    """A ``running`` marker older than ``running_stale_after`` IS claimed.

    The worker almost certainly crashed or the pod was killed mid-execution.
    """
    now = datetime.now(timezone.utc)
    data = {
        'uid': 'uid1',
        'wipe_status': 'running',
        'wipe_running_at': now - timedelta(minutes=46),  # 46 min: stale even for running window
    }
    result, updates = _run_claim(data)
    assert result == 'uid1'
    assert updates[0][1]['wipe_status'] == 'retrying'


def test_claim_txn_skips_running_marker_near_stale_boundary():
    """A ``running`` marker just under the stale boundary is NOT claimed.

    Uses 44 min to avoid sub-second timing flakiness with the default
    45 min ``running_stale_after``.
    """
    now = datetime.now(timezone.utc)
    data = {
        'uid': 'uid1',
        'wipe_status': 'running',
        'wipe_running_at': now - timedelta(minutes=44),  # 44 min: just under 45 min boundary
    }
    result, updates = _run_claim(data)
    assert result is None
    assert len(updates) == 0


# ---------------------------------------------------------------------------
# get_pending_deletion_wipes: over-fetch regression test (review P2)
# ---------------------------------------------------------------------------


class _FakeDocSnapshot:
    def __init__(self, data):
        self._data = data
        self.id = data.get('uid')

    def to_dict(self):
        return self._data


class _FakeCollection:
    """Minimal Firestore collection mock that streams a list of doc dicts."""

    def __init__(self, docs_by_status):
        # docs_by_status: {'pending': [...], 'failed': [...], 'retrying': [...]}
        self._docs_by_status = docs_by_status
        self._status = None

    def where(self, field, op, value):
        # Only equality filters are used in get_pending_deletion_wipes.
        assert op == '=='
        self._status = value
        return self

    def limit(self, n):
        # Should no longer be called for age-filtered queries after the fix.
        # Record it but still return all docs so the test is robust.
        return self

    def stream(self):
        for data in self._docs_by_status.get(self._status, []):
            yield _FakeDocSnapshot(data)


def test_get_pending_deletion_wipes_finds_stale_after_fresh_window():
    """P2: stale pending docs beyond a fresh window must not be skipped.

    Before the fix, ``.limit(budget)`` capped the query before the age filter,
    so a page of fresh ``pending`` docs hid stale records that needed recovery.
    After the fix the query over-fetches all docs of each status and ages them
    in Python, breaking as soon as ``limit`` actionable records are collected.
    """
    now = datetime.now(timezone.utc)
    stale_after = timedelta(minutes=10)

    docs_by_status = {
        'failed': [],
        'pending': [
            # Fresh pending docs come first — these would fill a tight limit.
            {'uid': 'fresh1', 'wipe_status': 'pending', 'wipe_queued_at': now - timedelta(seconds=30)},
            {'uid': 'fresh2', 'wipe_status': 'pending', 'wipe_queued_at': now - timedelta(seconds=60)},
            # Stale pending doc beyond the fresh window — must be returned.
            {'uid': 'stale1', 'wipe_status': 'pending', 'wipe_queued_at': now - timedelta(minutes=15)},
        ],
        'retrying': [],
    }

    fake_collection = _FakeCollection(docs_by_status)
    fake_db = types.SimpleNamespace()
    fake_db.collection = lambda name: fake_collection

    with patch.object(users_db, 'account_deletion_collection', lambda **_kwargs: fake_collection):
        result = users_db.get_pending_deletion_wipes(limit=100, stale_after=stale_after)

    uids = [r['uid'] for r in result]
    assert 'stale1' in uids, 'stale pending record must be found past the fresh window'
    assert 'fresh1' not in uids
    assert 'fresh2' not in uids


def test_get_pending_deletion_wipes_selects_incomplete_grace_and_due_completed_markers():
    now = datetime.now(timezone.utc)
    docs_by_status = {
        'failed': [],
        'billing_failed': [],
        'pending_deletion': [
            {
                'uid': 'due',
                'wipe_status': 'pending_deletion',
                'wipe_due_at': now - timedelta(seconds=1),
                'grace_actions_complete': True,
            },
            {
                'uid': 'early',
                'wipe_status': 'pending_deletion',
                'wipe_due_at': now + timedelta(days=1),
                'grace_actions_complete': True,
            },
            {
                'uid': 'unfinished',
                'wipe_status': 'pending_deletion',
                'wipe_due_at': now - timedelta(seconds=1),
                'grace_actions_complete': False,
            },
        ],
        'pending': [],
        'running': [],
        'deleting_auth': [],
        'retrying': [],
    }
    fake_collection = _FakeCollection(docs_by_status)

    with patch.object(users_db, 'account_deletion_collection', lambda **_kwargs: fake_collection):
        result = users_db.get_pending_deletion_wipes(limit=100)

    assert [row['uid'] for row in result] == ['due', 'unfinished']


def test_get_pending_deletion_wipes_respects_limit_with_over_fetch():
    """The limit is still honoured even when over-fetching: only ``limit``
    actionable records are returned (failed first, then stale pending)."""
    now = datetime.now(timezone.utc)
    stale_after = timedelta(minutes=10)

    docs_by_status = {
        'failed': [
            {'uid': 'fail1', 'wipe_status': 'failed'},
            {'uid': 'fail2', 'wipe_status': 'failed'},
        ],
        'pending': [
            {'uid': 'stale1', 'wipe_status': 'pending', 'wipe_queued_at': now - timedelta(minutes=15)},
        ],
        'retrying': [],
    }

    fake_collection = _FakeCollection(docs_by_status)
    fake_db = types.SimpleNamespace()
    fake_db.collection = lambda name: fake_collection

    with patch.object(users_db, 'account_deletion_collection', lambda **_kwargs: fake_collection):
        result = users_db.get_pending_deletion_wipes(limit=2, stale_after=stale_after)

    uids = {r['uid'] for r in result}
    assert uids == {'fail1', 'fail2'}
    assert len(result) == 2


def test_get_pending_deletion_wipes_includes_stale_running():
    """Stale ``running`` records (worker crashed mid-execution) are recovered.

    A ``running`` marker older than ``running_stale_after`` (default 45 minutes)
    is included so the reconciler can re-enqueue a wipe whose worker died.
    """
    now = datetime.now(timezone.utc)

    docs_by_status = {
        'failed': [],
        'pending': [],
        'running': [
            # Fresh running — worker is live, should NOT be recovered.
            {'uid': 'live1', 'wipe_status': 'running', 'wipe_running_at': now - timedelta(minutes=12)},
            # Stale running — worker probably crashed, SHOULD be recovered.
            {'uid': 'crashed1', 'wipe_status': 'running', 'wipe_running_at': now - timedelta(minutes=46)},
        ],
        'retrying': [],
    }

    fake_collection = _FakeCollection(docs_by_status)
    fake_db = types.SimpleNamespace()
    fake_db.collection = lambda name: fake_collection

    with patch.object(users_db, 'account_deletion_collection', lambda **_kwargs: fake_collection):
        result = users_db.get_pending_deletion_wipes(limit=100)

    uids = [r['uid'] for r in result]
    assert 'crashed1' in uids, 'stale running record must be recovered'
    assert 'live1' not in uids, 'fresh running record must not be recovered'


def test_mark_billing_failed_allows_started_wipe_before_auth_deletion():
    for status in ('pending', 'retrying', 'running', 'failed'):
        result, sets = _run_mark_billing_failed({'uid': 'uid1', 'wipe_status': status})
        assert result is True
        assert sets[0][1]['wipe_status'] == 'billing_failed'


def test_mark_billing_failed_never_restores_access_after_auth_deletion():
    for status in ('running', 'failed'):
        result, sets = _run_mark_billing_failed(
            {'uid': 'uid1', 'wipe_status': status, 'wipe_auth_deleted_at': datetime.now(timezone.utc)}
        )
        assert result is False
        assert sets == []


def test_reconcile_query_and_claim_recover_only_already_gone_billing_failures():
    errors = [
        'stripe cancel returned no subscription',
        'No such subscription: sub_123',
        'resource_missing',
        'A canceled subscription can only update its cancellation_details and metadata.',
        'already canceled',
        'subscription is incomplete_expired',
        'Stripe timeout',
        'Stripe rate limit 429',
        'Stripe server error 503',
    ]
    docs = [{'uid': str(i), 'wipe_status': 'billing_failed', 'billing_error': error} for i, error in enumerate(errors)]
    with patch.object(
        users_db, 'account_deletion_collection', lambda **_kwargs: _FakeCollection({'billing_failed': docs})
    ):
        result = users_db.get_pending_deletion_wipes()
    assert [row['uid'] for row in result] == [str(i) for i in range(6)]
    for i, data in enumerate(docs):
        claimed, updates = _run_claim(data)
        assert claimed == (str(i) if i < 6 else None)
        if i < 6:
            assert updates[0][1]['wipe_status'] == 'retrying'
        else:
            assert updates == []


def test_task_delivery_can_retry_transient_billing_failure():
    txn = _make_txn()
    snapshot = _make_snapshot({'uid': 'uid1', 'wipe_status': 'billing_failed', 'billing_error': 'Stripe timeout'})
    doc_ref = types.SimpleNamespace(get=lambda transaction=None: snapshot)
    raw_fn = getattr(users_db._claim_deletion_wipe_task_txn, 'to_wrap', users_db._claim_deletion_wipe_task_txn)
    assert raw_fn(txn, doc_ref, users_db.DELETION_WIPE_RUNNING_STALE_AFTER, operation_id='task-claim') == 'claimed'
    assert txn._updates[0][1]['wipe_status'] == 'retrying'


def test_heartbeat_keeps_running_wipe_unclaimable_without_resurrecting_other_states():
    assert users_db.DELETION_WIPE_RUNNING_STALE_AFTER == timedelta(minutes=45)
    raw_fn = getattr(users_db._heartbeat_user_deletion_wipe_txn, 'to_wrap', users_db._heartbeat_user_deletion_wipe_txn)
    for status in ('running', 'billing_failed', 'failed', 'completed', 'retrying'):
        data = {
            'uid': 'uid1',
            'wipe_status': status,
            'wipe_running_at': datetime.now(timezone.utc) - timedelta(minutes=46),
        }
        txn = _make_txn()
        snapshot = _make_snapshot(data)
        doc_ref = types.SimpleNamespace(get=lambda transaction=None: snapshot)
        raw_fn(txn, doc_ref)
        if status == 'running':
            assert len(txn._updates) == 1
            data.update(txn._updates[0][1])
            assert _run_claim(data)[0] is None
        else:
            assert txn._updates == []


# ---------------------------------------------------------------------------
# R14 (David, 2026-11-08): legacy markers with no wipe_status stay quarantined
# ---------------------------------------------------------------------------

_LEGACY_MARKER = {
    'uid': 'legacy1',
    'reason': 'synthetic',
    'reason_details': 'synthetic',
    'timestamp': datetime(2026, 6, 1, tzinfo=timezone.utc),
}


class _StatusEqualityCollection:
    """Serve every marker by real equality on its stored wipe_status."""

    def __init__(self, docs):
        self._docs, self.queried = docs, []

    def where(self, field, op, value):
        assert (field, op) == ('wipe_status', '==')
        self.queried.append(value)
        matched = _StatusEqualityCollection([d for d in self._docs if d.get('wipe_status') == value])
        matched.queried = self.queried
        return matched

    def limit(self, n):
        return self

    def stream(self):
        for data in self._docs:
            yield _FakeDocSnapshot(data)


def test_r14_legacy_marker_without_status_is_never_claimed_or_redriven():
    # Neither claim path may write or enqueue a marker with no wipe_status,
    # and the reconciler's equality-only queries can never return one.
    result, updates = _run_claim(dict(_LEGACY_MARKER))
    assert result is None and updates == []
    result, updates = _run_task_claim(dict(_LEGACY_MARKER))
    assert result == 'not_actionable' and updates == []

    stale = datetime.now(timezone.utc) - timedelta(days=1)
    collection = _StatusEqualityCollection(
        [dict(_LEGACY_MARKER), {'uid': 'failed1', 'wipe_status': 'failed', 'wipe_failed_at': stale}]
    )
    with patch.object(users_db, 'account_deletion_collection', lambda **_kwargs: collection):
        uids = [row['uid'] for row in users_db.get_pending_deletion_wipes(limit=100)]
    assert 'legacy1' not in uids and collection.queried
    assert None not in collection.queried


def test_stale_task_cannot_claim_a_replacement_deletion_generation():
    txn = _make_txn()
    snapshot = _make_snapshot({'uid': 'uid1', 'wipe_status': 'pending', 'wipe_job_id': 'replacement'})
    doc_ref = types.SimpleNamespace(get=lambda transaction=None: snapshot)
    raw_fn = getattr(users_db._claim_deletion_wipe_task_txn, 'to_wrap', users_db._claim_deletion_wipe_task_txn)
    assert (
        raw_fn(txn, doc_ref, users_db.DELETION_WIPE_RUNNING_STALE_AFTER, operation_id='old', expected_job_id='original')
        == 'not_actionable'
    )
    assert txn._updates == []
    assert txn._sets == []


def test_legacy_task_defers_if_wipe_arms_after_job_lookup():
    result, updates = _run_task_claim(
        {
            'uid': 'uid1',
            'wipe_status': 'failed',
            'go_queue_erase_armed_at': datetime.now(timezone.utc),
        }
    )
    assert result == 'erase_required'
    assert updates == []


def test_legacy_mark_running_uses_the_original_authority_merge():
    from unittest.mock import Mock

    client, document = Mock(), Mock()
    with (
        patch.object(users_db, 'account_deletion_firestore_client', return_value=client),
        patch.object(users_db, 'account_deletion_document', return_value=document),
        patch.object(users_db, 'merge_account_authority') as merge,
    ):
        assert users_db.mark_user_deletion_wipe_running('uid1') is None

    merge.assert_called_once()
    assert merge.call_args.args[:2] == (client, document)
    assert set(merge.call_args.args[2]) == {'wipe_status', 'wipe_running_at'}
    assert merge.call_args.args[2]['wipe_status'] == 'running'
    client.transaction.assert_not_called()


@pytest.mark.parametrize(('age', 'expected'), [(5, 'claimed'), (3, 'running')])
def test_protected_task_reclaims_only_after_four_minutes(age, expected):
    txn = _make_txn()
    snapshot = _make_snapshot(
        {
            'uid': 'uid1',
            'wipe_status': 'running',
            'wipe_job_id': 'job',
            'wipe_running_at': datetime.now(timezone.utc) - timedelta(minutes=age),
            'go_queue_erase_armed_at': datetime.now(timezone.utc) - timedelta(minutes=age),
        }
    )
    ref = types.SimpleNamespace(get=lambda transaction=None: snapshot)
    raw_fn = users_db._claim_deletion_wipe_task_txn.to_wrap
    assert (
        raw_fn(txn, ref, users_db.DELETION_WIPE_RUNNING_STALE_AFTER, operation_id='redelivery', expected_job_id='job')
        == expected
    )
    assert bool(txn._sets or txn._updates) == (expected == 'claimed')


def test_unprotected_wipe_heartbeat_refuses_armed_generation_without_writing():
    txn = _make_txn()
    snapshot = _make_snapshot(
        {
            'wipe_status': 'running',
            'go_queue_erase_armed_at': datetime.now(timezone.utc),
        }
    )
    ref = types.SimpleNamespace(get=lambda transaction=None: snapshot)
    assert users_db._heartbeat_user_deletion_wipe_txn.to_wrap(txn, ref) is False
    assert not (txn._sets or txn._updates)


def test_restore_and_a_new_intent_start_the_failed_admission_record_from_zero():
    # A first deletion failed its admission cancel 5 times and went overdue, then finished and was restored.
    marker = {
        'uid': 'uid1',
        'wipe_status': 'pending_deletion',
        'wipe_due_at': datetime.now(timezone.utc) + timedelta(days=1),
        'grace_actions_complete': True,
        'grace_actions_failed_attempts': 5,
        'grace_actions_last_failed_at': datetime.now(timezone.utc),
        'grace_actions_overdue': True,
    }
    result, updates = _run_restore(marker)
    assert result == 'restored'
    marker = {**marker, **updates[0][1]}
    assert marker['grace_actions_failed_attempts'] == 0 and marker['grace_actions_overdue'] is False
    assert marker['grace_actions_last_failed_at'] is None

    # The account is deleted again: the merged intent write resets the record even if a restore never ran.
    stale = {**marker, 'grace_actions_failed_attempts': 5, 'grace_actions_overdue': True}
    result, sets, _ = _run_mark_grace(stale, datetime.now(timezone.utc) + timedelta(days=14))
    assert result['mode'] == 'created'
    fields, kwargs = sets[0][1], sets[0][2]
    assert kwargs.get('merge') is True
    merged = {**stale, **fields}
    assert merged['grace_actions_failed_attempts'] == 0
    assert merged['grace_actions_overdue'] is False
    assert merged['grace_actions_last_failed_at'] is None


def test_terminal_failed_in_terminal_statuses():
    assert 'terminal_failed' in users_db._DELETION_WIPE_TERMINAL_STATUSES
    assert users_db.DELETION_WIPE_MAX_ATTEMPTS >= 5
    assert not hasattr(users_db, 'mark_user_deletion_wipe_terminal_failed')


def test_claim_txn_caps_attempts_and_transitions_to_terminal_failed():
    now = datetime.now(timezone.utc)
    data = {
        'uid': 'poisoned_uid',
        'wipe_status': 'failed',
        'wipe_attempts': users_db.DELETION_WIPE_MAX_ATTEMPTS,
        'wipe_failed_at': now - timedelta(hours=2),
        'wipe_error': 'Firestore 403 permission denied',
    }
    result, updates = _run_claim(data)
    assert result is None
    assert len(updates) == 1
    assert updates[0][1]['wipe_status'] == 'terminal_failed'
    assert updates[0][1]['terminal_reason'] == 'max_attempts_exceeded'
    assert updates[0][1]['terminal_error'] == 'Firestore 403 permission denied'


def test_claim_txn_respects_backoff_inside_transaction():
    now = datetime.now(timezone.utc)
    data = {
        'uid': 'backing_off_uid',
        'wipe_status': 'failed',
        'wipe_attempts': 3,
        'wipe_failed_at': now - timedelta(minutes=2),
    }
    result, updates = _run_claim(data)
    assert result is None
    assert len(updates) == 0


def test_claim_txn_allows_failed_marker_when_backoff_elapsed():
    now = datetime.now(timezone.utc)
    data = {
        'uid': 'ready_uid',
        'wipe_status': 'failed',
        'wipe_attempts': 3,
        'wipe_failed_at': now - timedelta(minutes=15),
    }
    result, updates = _run_claim(data)
    assert result == 'ready_uid'
    assert len(updates) == 1
    assert updates[0][1]['wipe_status'] == 'retrying'


def test_claim_txn_running_marker_without_wipe_running_at_falls_back():
    now = datetime.now(timezone.utc)
    # Fresh via wipe_claimed_at -> skip
    data_fresh = {
        'uid': 'running_fresh',
        'wipe_status': 'running',
        'wipe_claimed_at': now - timedelta(minutes=10),
    }
    result_fresh, updates_fresh = _run_claim(data_fresh, running_stale_after=timedelta(hours=6))
    assert result_fresh is None
    assert len(updates_fresh) == 0

    # Stale via wipe_claimed_at -> reclaim
    data_stale = {
        'uid': 'running_stale',
        'wipe_status': 'running',
        'wipe_claimed_at': now - timedelta(hours=7),
    }
    result_stale, updates_stale = _run_claim(data_stale, running_stale_after=timedelta(hours=6))
    assert result_stale == 'running_stale'
    assert updates_stale[0][1]['wipe_status'] == 'retrying'


def test_claim_deletion_wipe_task_txn_terminal_failed_is_not_actionable():
    txn = _make_txn()
    txn_obj = users_db._claim_deletion_wipe_task_txn
    raw_fn = getattr(txn_obj, 'to_wrap', txn_obj)
    snapshot = _make_snapshot(
        {
            'uid': 'terminal_uid',
            'wipe_status': 'terminal_failed',
            'wipe_terminal_at': datetime.now(timezone.utc),
        }
    )

    class FakeDocRef:
        def get(self, transaction=None):
            return snapshot

    outcome = raw_fn(txn, FakeDocRef(), running_stale_after=timedelta(hours=6), operation_id='op-test-1')
    assert outcome == 'not_actionable'


def test_get_pending_deletion_wipes_returns_capped_failed_for_dead_lettering():
    now = datetime.now(timezone.utc)
    docs_by_status = {
        'failed': [
            {
                'uid': 'capped1',
                'wipe_status': 'failed',
                'wipe_attempts': users_db.DELETION_WIPE_MAX_ATTEMPTS + 2,
                'wipe_failed_at': now - timedelta(hours=2),
            },
            {
                'uid': 'eligible1',
                'wipe_status': 'failed',
                'wipe_attempts': 2,
                'wipe_failed_at': now - timedelta(hours=1),
            },
        ],
        'pending': [],
        'running': [],
        'retrying': [],
    }
    fake_collection = _FakeCollection(docs_by_status)
    with patch.object(users_db, 'account_deletion_collection', lambda **_kwargs: fake_collection):
        result = users_db.get_pending_deletion_wipes(limit=10)

    uids = [r['uid'] for r in result]
    assert 'eligible1' in uids
    assert 'capped1' in uids


def test_new_intent_on_cancelled_marker_rearms():
    txn = _make_txn()
    snapshot = _make_snapshot(
        {
            'uid': 'uid1',
            'wipe_status': 'cancelled',
            'wipe_job_id': 'old-job-1',
            'wipe_attempts': 9,
            'wipe_error': 'old error',
            'wipe_failed_at': datetime.now(timezone.utc) - timedelta(days=1),
        }
    )
    doc_ref = types.SimpleNamespace(id='uid1', get=lambda transaction=None: snapshot)
    raw_fn = getattr(
        users_db._mark_user_deletion_wipe_intent_txn,
        'to_wrap',
        users_db._mark_user_deletion_wipe_intent_txn,
    )

    result = raw_fn(txn, doc_ref, 'new-job-2')

    assert result == {'wipe_job_id': 'new-job-2', 'dispatch_claimed': True}
    assert len(txn._sets) == 1
    fields = txn._sets[0][1]
    assert fields['wipe_status'] == 'pending'
    assert fields['wipe_job_id'] == 'new-job-2'
    assert fields['wipe_attempts'] == 0
    assert fields['wipe_error'] is None
    assert fields['wipe_failed_at'] is None


def test_cancel_user_deletion_wipe_resets_wipe_attempts_and_error():
    doc_ref = MagicMock()
    with (
        patch.object(users_db, 'account_deletion_firestore_client', return_value=MagicMock()),
        patch.object(users_db, 'account_deletion_document', return_value=doc_ref),
    ):
        users_db.cancel_user_deletion_wipe('uid123')

    payload, kwargs = doc_ref.set.call_args[0][0], doc_ref.set.call_args[1]
    assert kwargs == {'merge': True}
    assert payload['wipe_status'] == 'cancelled'
    assert payload['wipe_attempts'] == 0
    assert payload['wipe_error'] is None
    assert payload['wipe_failed_at'] is None


def test_grace_restore_and_new_intent_reset_wipe_attempts_and_error():
    stale_marker = {
        'uid': 'uid1',
        'wipe_status': 'pending_deletion',
        'wipe_due_at': datetime.now(timezone.utc) + timedelta(days=1),
        'grace_actions_complete': True,
        'wipe_attempts': 8,
        'wipe_error': 'old wipe failure',
        'wipe_failed_at': datetime.now(timezone.utc) - timedelta(days=1),
    }
    outcome, updates = _run_restore(stale_marker)
    assert outcome == 'restored'
    assert updates[0][1]['wipe_attempts'] == 0
    assert updates[0][1]['wipe_error'] is None
    assert updates[0][1]['wipe_failed_at'] is None

    result, sets, _ = _run_mark_grace(
        {**stale_marker, 'wipe_status': 'cancelled'},
        datetime.now(timezone.utc) + timedelta(days=14),
    )
    assert result['mode'] == 'created'
    assert sets[0][1]['wipe_attempts'] == 0
    assert sets[0][1]['wipe_error'] is None
    assert sets[0][1]['wipe_failed_at'] is None


def test_new_intent_on_terminal_failed_marker_joins_without_rearming():
    txn = _make_txn()
    snapshot = _make_snapshot(
        {
            'uid': 'uid1',
            'wipe_status': 'terminal_failed',
            'wipe_job_id': 'dead-job-1',
        }
    )
    doc_ref = types.SimpleNamespace(id='uid1', get=lambda transaction=None: snapshot)
    raw_fn = getattr(
        users_db._mark_user_deletion_wipe_intent_txn,
        'to_wrap',
        users_db._mark_user_deletion_wipe_intent_txn,
    )

    result = raw_fn(txn, doc_ref, 'new-job-2')

    assert result == {'wipe_job_id': 'dead-job-1', 'dispatch_claimed': False}
    assert txn._sets == []
    assert txn._updates == []


def test_mark_user_deletion_wipe_failed_sanitizes_and_caps_wipe_error():
    doc_ref = MagicMock()
    raw_error = 'Typesense failed for alice@example.com with sk_live_1234567890\n' + ('a' * 600)
    with (
        patch.object(users_db, 'account_deletion_firestore_client', return_value=MagicMock()),
        patch.object(users_db, 'account_deletion_document', return_value=doc_ref),
    ):
        users_db.mark_user_deletion_wipe_failed('uid123', error=raw_error)

    payload, kwargs = doc_ref.set.call_args[0][0], doc_ref.set.call_args[1]
    assert kwargs == {'merge': True}
    assert payload['wipe_status'] == 'failed'
    assert 'wipe_error' in payload
    assert 'alice@example.com' not in payload['wipe_error']
    assert 'sk_live_1234567890' not in payload['wipe_error']
    assert '\n' not in payload['wipe_error']
    assert len(payload['wipe_error']) <= 500


def test_claim_txn_reclaims_running_marker_with_no_timestamps():
    result, updates = _run_claim({'uid': 'running_notimestamp', 'wipe_status': 'running'})
    assert result == 'running_notimestamp'
    assert len(updates) == 1
    assert updates[0][1]['wipe_status'] == 'retrying'


def test_claim_deletion_wipe_task_txn_caps_failed_redelivery_to_terminal_failed():
    data = {
        'uid': 'capped_task_uid',
        'wipe_status': 'failed',
        'wipe_attempts': users_db.DELETION_WIPE_MAX_ATTEMPTS,
        'wipe_error': 'cell_directory_purge: alice@example.com secret_1234567890',
    }
    outcome, updates = _run_task_claim(data)
    assert outcome == 'not_actionable'
    assert len(updates) == 1
    fields = updates[0][1]
    assert fields['wipe_status'] == 'terminal_failed'
    assert fields['terminal_reason'] == 'max_attempts_exceeded'
    assert 'alice@example.com' not in fields['terminal_error']
    assert 'secret_1234567890' not in fields['terminal_error']


def test_parse_deletion_wipe_max_attempts_handles_malformed_and_nonpositive():
    from database.account_deletion_policy import (
        DEFAULT_DELETION_WIPE_MAX_ATTEMPTS,
        parse_deletion_wipe_max_attempts,
    )

    assert parse_deletion_wipe_max_attempts('not-a-number') == DEFAULT_DELETION_WIPE_MAX_ATTEMPTS
    assert parse_deletion_wipe_max_attempts('') == DEFAULT_DELETION_WIPE_MAX_ATTEMPTS
    assert parse_deletion_wipe_max_attempts(None) == DEFAULT_DELETION_WIPE_MAX_ATTEMPTS
    assert parse_deletion_wipe_max_attempts(True) == DEFAULT_DELETION_WIPE_MAX_ATTEMPTS
    assert parse_deletion_wipe_max_attempts(0) == 1
    assert parse_deletion_wipe_max_attempts('-5') == 1
    assert parse_deletion_wipe_max_attempts('12') == 12


def test_dead_letter_deletion_wipe_txn_enforces_status_and_attempt_preconditions():
    raw_fn = getattr(users_db._dead_letter_deletion_wipe_txn, 'to_wrap', users_db._dead_letter_deletion_wipe_txn)

    # Non-failed statuses must not be dead-lettered when allowed_statuses={'failed'}
    for status in ('running', 'pending', 'pending_deletion', 'cancelled', 'completed'):
        txn = _make_txn()
        snap = _make_snapshot({'uid': 'u1', 'wipe_status': status, 'wipe_attempts': 12})
        ref = types.SimpleNamespace(get=lambda transaction=None, s=snap: s)
        assert (
            raw_fn(
                txn,
                ref,
                reason='reconciliation_attempts_exhausted',
                error='boom',
                allowed_statuses=frozenset({'failed'}),
                min_attempts=10,
                operation_id='dl-1',
            )
            is False
        )
        assert txn._sets == [] and txn._updates == []

    # Failed below min_attempts is refused
    txn = _make_txn()
    snap = _make_snapshot({'uid': 'u1', 'wipe_status': 'failed', 'wipe_attempts': 9})
    ref = types.SimpleNamespace(get=lambda transaction=None: snap)
    assert (
        raw_fn(
            txn,
            ref,
            reason='reconciliation_attempts_exhausted',
            error='boom',
            allowed_statuses=frozenset({'failed'}),
            min_attempts=10,
            operation_id='dl-2',
        )
        is False
    )
    assert txn._sets == []

    # Eligible failed record transitions cleanly
    txn = _make_txn()
    snap = _make_snapshot({'uid': 'u1', 'wipe_status': 'failed', 'wipe_attempts': 10, 'wipe_error': '404 Queue'})
    ref = types.SimpleNamespace(get=lambda transaction=None: snap)
    assert (
        raw_fn(
            txn,
            ref,
            reason='reconciliation_attempts_exhausted',
            error='',
            allowed_statuses=frozenset({'failed'}),
            min_attempts=10,
            operation_id='dl-3',
        )
        is True
    )
    assert txn._updates[0][1]['wipe_status'] == 'terminal_failed'
    assert txn._updates[0][1]['terminal_error'] == '404 Queue'

    # Enqueue exhaustion on retrying record bumps attempt count, fences re-arm, and sanitizes error
    txn = _make_txn()
    snap = _make_snapshot({'uid': 'u1', 'wipe_status': 'retrying', 'wipe_attempts': 9})
    ref = types.SimpleNamespace(get=lambda transaction=None: snap)
    raw_error = '404 Queue failed for bob@example.com secret_9876543210 ' + ('z' * 600)
    assert (
        raw_fn(
            txn,
            ref,
            reason='enqueue_attempts_exhausted',
            error=raw_error,
            allowed_statuses=frozenset({'retrying', 'failed'}),
            min_attempts=9,
            increment_attempt=True,
            operation_id='dl-4',
        )
        is True
    )
    assert txn._updates[0][1]['wipe_status'] == 'terminal_failed'
    assert txn._updates[0][1]['wipe_attempts'] == 10
    assert 'bob@example.com' not in txn._updates[0][1]['terminal_error']
    assert 'secret_9876543210' not in txn._updates[0][1]['terminal_error']
    assert len(txn._updates[0][1]['terminal_error']) <= 500

    # Concurrent re-arm resetting attempts to 0 fails the enqueue min_attempts fence
    txn = _make_txn()
    snap = _make_snapshot({'uid': 'u1', 'wipe_status': 'retrying', 'wipe_attempts': 0})
    ref = types.SimpleNamespace(get=lambda transaction=None: snap)
    assert (
        raw_fn(
            txn,
            ref,
            reason='enqueue_attempts_exhausted',
            error='404 Queue not found',
            allowed_statuses=frozenset({'retrying', 'failed'}),
            min_attempts=9,
            increment_attempt=True,
            operation_id='dl-5',
        )
        is False
    )
    assert txn._sets == [] and txn._updates == []

    # max_attempts=1 edge case (min_attempts=0) still allows first-attempt enqueue exhaustion
    txn = _make_txn()
    snap = _make_snapshot({'uid': 'u1', 'wipe_status': 'retrying', 'wipe_attempts': 0})
    ref = types.SimpleNamespace(get=lambda transaction=None: snap)
    assert (
        raw_fn(
            txn,
            ref,
            reason='enqueue_attempts_exhausted',
            error='404 Queue not found',
            allowed_statuses=frozenset({'retrying', 'failed'}),
            min_attempts=0,
            increment_attempt=True,
            operation_id='dl-6',
        )
        is True
    )
    assert txn._updates[0][1]['wipe_status'] == 'terminal_failed'
    assert txn._updates[0][1]['wipe_attempts'] == 1


def test_get_pending_deletion_wipes_yields_timestampless_stuck_markers():
    now = datetime.now(timezone.utc)
    docs_by_status = {
        'failed': [],
        'billing_failed': [],
        'pending_deletion': [],
        'pending': [
            {'uid': 'pending_fresh', 'wipe_status': 'pending', 'wipe_queued_at': now - timedelta(seconds=10)},
            {'uid': 'pending_nots', 'wipe_status': 'pending'},
        ],
        'running': [
            {'uid': 'running_fresh', 'wipe_status': 'running', 'wipe_running_at': now - timedelta(minutes=1)},
            {'uid': 'running_nots', 'wipe_status': 'running'},
        ],
        'deleting_auth': [
            {'uid': 'auth_fresh', 'wipe_status': 'deleting_auth', 'wipe_intent_at': now - timedelta(seconds=10)},
            {'uid': 'auth_nots', 'wipe_status': 'deleting_auth'},
        ],
        'retrying': [
            {'uid': 'retrying_fresh', 'wipe_status': 'retrying', 'wipe_claimed_at': now - timedelta(minutes=1)},
            {'uid': 'retrying_nots', 'wipe_status': 'retrying'},
        ],
    }
    fake_collection = _FakeCollection(docs_by_status)
    with patch.object(users_db, 'account_deletion_collection', lambda **_kwargs: fake_collection):
        uids = [row['uid'] for row in users_db.get_pending_deletion_wipes(limit=100)]

    assert uids == ['pending_nots', 'running_nots', 'auth_nots', 'retrying_nots']
    retrying_result, retrying_updates = _run_claim({'uid': 'retrying_nots', 'wipe_status': 'retrying'})
    assert retrying_result == 'retrying_nots'
    assert 'wipe_claimed_at' in retrying_updates[0][1]
