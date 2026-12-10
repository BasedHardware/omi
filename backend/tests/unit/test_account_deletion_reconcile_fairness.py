"""The account-deletion reconciler shares its budget fairly and survives a raising record (SCA-7909).

``get_pending_deletion_wipes`` used to fill one ``limit`` in status order. ``limit`` records that stay due in
an early status (failed records whose claim keeps failing, grace admissions whose immediate actions keep
failing) took the whole budget on every 300 s pass, so wipes in later statuses were never re-enqueued.
"""

import logging
from datetime import datetime, timedelta, timezone

import pytest

from database import account_deletion_grace as grace_db
from database import guarded_scan
from database import users as users_db
from services.users import account_deletion

LOOP = 'account_deletion_reconcile'


@pytest.fixture(autouse=True)
def _fresh_lane_cursors():
    users_db._RECONCILE_LANE_CURSORS.clear()
    yield
    users_db._RECONCILE_LANE_CURSORS.clear()


def test_the_guard_and_the_kill_switch_share_one_loop_name():
    assert account_deletion.DELETION_RECONCILE_SCAN.loop == users_db.DELETION_RECONCILE_LOOP == LOOP


class _Doc:
    def __init__(self, uid, data):
        self.id = uid
        self._data = data

    def to_dict(self):
        return dict(self._data)


class _Store:
    """Markers keyed by uid; ``where(wipe_status == x).stream()`` yields them in document-id order."""

    def __init__(self, markers):
        self.markers = markers
        self.queried: list[str] = []

    def where(self, field, op, value):
        assert (field, op) == ('wipe_status', '==')
        self.queried.append(value)
        return _Query(self, value)


class _Query:
    def __init__(self, store, status):
        self._store, self._status = store, status

    def stream(self):
        for uid in sorted(self._store.markers):
            data = self._store.markers[uid]
            if data.get('wipe_status') == self._status:
                yield _Doc(uid, data)


def _flood_store(now):
    markers = {}
    # A full budget of failed wipes at the head whose claim raises every pass, so they stay due.
    for i in range(100):
        markers[f'a-failed-{i:03d}'] = {'wipe_status': 'failed', 'wipe_attempts': 1, 'wipe_job_id': f'job-f{i}'}
    # A full budget of grace admissions whose immediate actions keep failing; the first one's failure report
    # itself raises.
    markers['b-boom'] = {
        'wipe_status': 'pending_deletion',
        'grace_actions_complete': False,
        'wipe_job_id': 'job-boom',
        'wipe_due_at': now + timedelta(days=10),
    }
    for i in range(100):
        markers[f'c-grace-{i:03d}'] = {
            'wipe_status': 'pending_deletion',
            'grace_actions_complete': False,
            'wipe_job_id': f'job-g{i}',
            'wipe_due_at': now + timedelta(days=10),
        }
    # Behind them: a grace wipe whose window ended and a stale pending wipe in a later status.
    markers['z-grace-due'] = {
        'wipe_status': 'pending_deletion',
        'grace_actions_complete': True,
        'wipe_job_id': 'job-grace-due',
        'wipe_due_at': now - timedelta(hours=1),
    }
    markers['z-pending-stale'] = {
        'wipe_status': 'pending',
        'wipe_job_id': 'job-pending-stale',
        'wipe_queued_at': now - timedelta(minutes=15),
    }
    return _Store(markers)


@pytest.fixture
def flood(monkeypatch):
    now = datetime.now(timezone.utc)
    store = _flood_store(now)
    enqueued: list[str] = []

    def claim(uid):
        if uid.startswith('a-failed-'):
            raise RuntimeError('claim contention')
        return uid

    def immediate_steps(_uid):
        raise RuntimeError('billing provider down')

    def record_failure(uid, attempts, overdue):
        store.markers[uid] |= {
            'grace_actions_failed_attempts': attempts,
            'grace_actions_last_failed_at': datetime.now(timezone.utc),
            'grace_actions_overdue': overdue,
        }

    def telemetry(uid, _event, _properties):
        if uid == 'b-boom':
            raise TypeError('telemetry exploded')

    monkeypatch.delenv(guarded_scan.LEGACY_ENV, raising=False)
    monkeypatch.setattr(users_db, 'account_deletion_collection', lambda **_kwargs: store)
    monkeypatch.setattr(account_deletion.users_db, 'claim_deletion_wipe', claim)
    monkeypatch.setattr(account_deletion, '_run_immediate_deletion_steps', immediate_steps)
    monkeypatch.setattr(account_deletion.deletion_grace_db, 'record_grace_actions_failure', record_failure)
    monkeypatch.setattr(account_deletion, '_emit_deletion_telemetry', telemetry)
    monkeypatch.setattr(account_deletion, 'enqueue_account_deletion_wipe', enqueued.append)
    return store, enqueued


def test_flood_and_raising_record_do_not_starve_later_statuses(flood, caplog):
    store, enqueued = flood
    caplog.set_level(logging.INFO)

    result = account_deletion.reconcile_pending_deletion_wipes(limit=100)

    # The due grace wipe and the stale pending wipe behind 201 records that stay due are re-enqueued on
    # this pass; the raising record is counted, not fatal.
    assert sorted(enqueued) == ['job-grace-due', 'job-pending-stale']
    assert result['requeued'] == 2
    assert result['row_errors'] == 1
    assert result['requeued'] + result['skipped'] == 100
    pass_lines = [r.getMessage() for r in caplog.records if 'event=scan_loop_pass' in r.getMessage()]
    assert len(pass_lines) == 1
    assert f'loop={LOOP} ' in pass_lines[0]
    assert 'error=1 ' in pass_lines[0] and 'error_types=TypeError:1' in pass_lines[0]
    assert 'requeued=2' in pass_lines[0]
    row_lines = [r.getMessage() for r in caplog.records if 'event=scan_loop_row' in r.getMessage()]
    assert row_lines == [f'event=scan_loop_row loop={LOOP} outcome=error exception_type=TypeError']

    # Grace admissions that failed twice now wait their backoff instead of retaking the grace lane.
    for uid, marker in store.markers.items():
        if uid.startswith('c-grace-') and 'grace_actions_failed_attempts' in marker:
            marker['grace_actions_failed_attempts'] = 2
    selected = {row['uid'] for row in users_db.get_pending_deletion_wipes(limit=100)}
    assert 'z-grace-due' in selected and 'z-pending-stale' in selected
    assert not any(
        uid.startswith('c-grace-') and 'grace_actions_failed_attempts' in store.markers[uid] for uid in selected
    )


def test_kill_switch_restores_the_status_order_selection(flood, monkeypatch):
    store, enqueued = flood
    monkeypatch.setenv(guarded_scan.LEGACY_ENV, LOOP)

    selected = [row['uid'] for row in users_db.get_pending_deletion_wipes(limit=100)]
    assert selected == [f'a-failed-{i:03d}' for i in range(100)]
    assert store.queried == ['failed']

    result = account_deletion.reconcile_pending_deletion_wipes(limit=100)
    assert enqueued == []
    assert result == {'requeued': 0, 'skipped': 100}


def test_fair_selection_lets_unused_share_flow_on(flood, monkeypatch):
    store, _ = flood
    for uid in [uid for uid in store.markers if uid.startswith(('b-', 'c-grace-'))]:
        del store.markers[uid]

    selected = [row['uid'] for row in users_db.get_pending_deletion_wipes(limit=100)]

    # Lanes interleave round-robin from their heads; the two short lanes take one slot each and the
    # failed lane takes the rest of the budget.
    assert selected[:3] == ['a-failed-000', 'z-grace-due', 'z-pending-stale']
    assert len(selected) == 100
    assert sum(uid.startswith('a-failed-') for uid in selected) == 98


def test_grace_action_retry_backoff():
    now = datetime.now(timezone.utc)
    never_failed = {'grace_actions_complete': False}
    once = {'grace_actions_failed_attempts': 1, 'grace_actions_last_failed_at': now}
    twice = {'grace_actions_failed_attempts': 2, 'grace_actions_last_failed_at': now}
    twice_long_ago = {'grace_actions_failed_attempts': 2, 'grace_actions_last_failed_at': now - timedelta(minutes=6)}
    reset = {'grace_actions_failed_attempts': 0, 'grace_actions_last_failed_at': None}

    assert grace_db.grace_actions_retry_due(never_failed, now)
    assert grace_db.grace_actions_retry_due(once, now)  # A transient failure retries on the next pass.
    assert not grace_db.grace_actions_retry_due(twice, now)
    assert grace_db.grace_actions_retry_due(twice_long_ago, now)
    assert grace_db.grace_actions_retry_due(reset, now)
    assert grace_db.grace_reconcile_lane(twice | {'grace_actions_complete': False}, now) is None
    assert grace_db.grace_reconcile_lane({'grace_actions_complete': True, 'wipe_due_at': now}, now) == 'due'


def test_a_full_lane_of_records_that_keep_failing_rotates_to_the_records_behind_it(monkeypatch):
    """Panel F2: more than ``limit`` failed markers whose claim keeps raising must not pin the rest."""
    store = _Store({f'a-failed-{i:03d}': {'wipe_status': 'failed', 'wipe_attempts': 1} for i in range(150)})
    monkeypatch.delenv(guarded_scan.LEGACY_ENV, raising=False)
    monkeypatch.setattr(users_db, 'account_deletion_collection', lambda **_kwargs: store)

    first = [row['uid'] for row in users_db.get_pending_deletion_wipes(limit=100)]
    second = [row['uid'] for row in users_db.get_pending_deletion_wipes(limit=100)]
    third = [row['uid'] for row in users_db.get_pending_deletion_wipes(limit=100)]

    assert first == [f'a-failed-{i:03d}' for i in range(100)]
    assert second == [f'a-failed-{i:03d}' for i in [*range(100, 150), *range(50)]]
    assert third == [f'a-failed-{i:03d}' for i in range(50, 150)]


def test_a_lane_that_fits_keeps_no_cursor(flood, monkeypatch):
    store, _ = flood
    for uid in [uid for uid in store.markers if uid.startswith(('a-', 'b-', 'c-grace-'))]:
        del store.markers[uid]
    users_db.get_pending_deletion_wipes(limit=100)
    assert users_db._RECONCILE_LANE_CURSORS == {}
