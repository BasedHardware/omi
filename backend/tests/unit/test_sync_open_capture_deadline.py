"""Sync speech waits on an open capture once: a finish wakes it, a deadline releases it."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tests.unit.test_sync_reprocess_coalesce import state, pipeline  # noqa: F401
from utils.conversations.summary_delivery import PROCESS_CONTEXT
from utils.enrichment import age_gate
from utils.sync import bridge, bridge_pending, bridge_wake, capture_deadline, reprocess

NOW = 1_000_000.0
OPEN = {'id': 'live', 'status': 'in_progress', 'external_data': {'recording_session_id': 's'}}


@pytest.fixture
def world(monkeypatch):
    """A donor bridged to ``live``; ``rows`` are the stored conversations."""
    donor = {'id': 'wal', 'status': 'completed', bridge_pending.FIELD: {'target_id': 'live', 'expires_at': NOW}}
    rows = {'wal': donor, 'live': dict(OPEN, recording=True)}
    clock = [NOW - 300]
    monkeypatch.setattr(bridge_pending, 'current_time', lambda: clock[0])
    monkeypatch.setattr(bridge.conversations_db, 'get_conversation', lambda uid, cid, **kw: deepcopy(rows.get(cid)))
    monkeypatch.setattr(bridge, 'sync_finalize_target_recovery_enabled', lambda: False)
    monkeypatch.setattr(capture_deadline.conversations_db, 'get_firestore_client', Mock())
    lease = Mock(return_value=None)
    monkeypatch.setattr(capture_deadline.jobs_db, 'recording_session_lease_expiry', lease)
    finalize = Mock(return_value={'status': 'refused_source', 'job_id': None})
    monkeypatch.setattr(capture_deadline.lifecycle, 'request_finalization', finalize)
    wake = Mock()
    monkeypatch.setattr(capture_deadline.v3_triggers, 'changed', wake)
    return SimpleNamespace(rows=rows, donor=donor, clock=clock, lease=lease, finalize=finalize, v3=wake)


def resume(world):
    context = {}
    return bridge.resume_pending('u', 'wal', deepcopy(world.donor), context), context


def test_inside_the_window_one_wake_is_set_at_the_deadline(world):
    result, context = resume(world)
    assert result == ('wal', None)
    assert context == {'defer_reason': 'pending_live_bridge', 'defer_until': NOW}


def test_a_target_that_never_finishes_releases_the_donor_at_the_deadline(world):
    world.clock[0] = NOW + 1
    (conversation_id, row), context = resume(world)
    assert conversation_id == 'wal' and row['id'] == 'wal' and not context  # No further wake.
    world.finalize.assert_not_called()  # A recording is never finalized from here.


def test_a_live_recording_lease_is_waited_on_for_one_more_window(world):
    world.clock[0] = NOW + 1
    world.lease.return_value = datetime.now(timezone.utc) + timedelta(minutes=5)
    result, context = resume(world)
    assert result == ('wal', None)
    assert context['defer_until'] == NOW + 1 + bridge_pending.MAX_WAIT_SECONDS


@pytest.mark.parametrize('change', [{'status': 'completed'}, {'deleted': True}, None])
def test_finished_deleted_or_missing_targets_never_hold_the_donor(world, change):
    world.clock[0] = NOW + 1
    world.lease.return_value = datetime.now(timezone.utc) + timedelta(minutes=5)
    if change is None:
        world.rows.pop('live')
    else:
        world.rows['live'].update(change)
    (_, row), context = resume(world)
    assert row['id'] == 'wal' and not context


def test_an_abandoned_legacy_target_is_offered_to_recovery_and_waited_on(world):
    world.rows['live'].pop('recording')
    world.clock[0] = NOW + 1
    world.finalize.return_value = {'status': 'queued', 'job_id': 'job'}
    result, context = resume(world)
    assert result == ('wal', None) and context['defer_reason'] == 'pending_live_bridge'
    assert world.finalize.call_args.kwargs['require_expired_recording_lease'] is True


def test_an_open_recording_row_owes_no_summary_and_wakes_its_builder_once(world):
    context = {}
    capture_deadline.wait('u', 'live', world.rows['live'], context)
    assert context == {'hold_skipped': True}
    world.v3.assert_called_once_with('u', 'live', source='finalize')


def test_an_open_row_that_nothing_can_close_is_parked_after_one_window(world, state, pipeline, monkeypatch):
    rows, tasks = state
    row = dict(OPEN, id='c', sync_live_target=True)
    monkeypatch.setattr(pipeline.conversations_db, 'get_conversation', lambda *_, **__: deepcopy(row))
    monkeypatch.setattr(pipeline, 'repair_fenced', lambda *_: False)
    monkeypatch.setenv('FIRST_SUMMARY_PRESERVE_ADMITTED_ENABLED', 'true')
    monkeypatch.setenv('DEMAND_PROCESSING_ENABLED', 'false')
    reprocess.mark('u', 'c', 'en', now=0)
    key = reprocess.key('u', 'c')
    process = pipeline._reprocess_conversation_after_update
    world.clock[0] = 120
    assert reprocess.run(key, tasks[-1]['task_token'], process, now=120) == 'deferred'
    assert rows[key]['due_at'] == 120 + bridge_pending.MAX_WAIT_SECONDS
    world.clock[0] = 720
    assert reprocess.run(key, tasks[-1]['task_token'], process, now=720) == 'deferred'
    assert rows[key]['dormant'] and age_gate.parked(rows[key]) and len(tasks) == 2


def test_new_content_reopens_a_parked_row(state):
    rows, tasks = state
    reprocess.mark('u', 'c', 'en', now=0)
    key = reprocess.key('u', 'c')
    rows[key].update(age_gate.park_row(rows[key], now=10))
    later = 10 * 86400
    reprocess.mark('u', 'c', 'en', now=later)
    assert not rows[key]['dormant'] and not age_gate.parked(rows[key])
    assert rows[key]['first_pending_at'] == later
    assert not age_gate.expired(rows[key], created_at=1.0, now=later + 60)
    assert len(tasks) == 2


def test_a_live_wait_older_than_two_days_is_parked_not_backfilled():
    row = {'deferred_reason': 'pending_live_bridge', 'deferred_since': NOW, 'first_pending_at': NOW}
    assert not age_gate.expired(row, now=NOW + 47 * 3600)
    assert age_gate.expired(row, now=NOW + 49 * 3600)


def test_finishing_the_target_wakes_it_and_its_donors_once(monkeypatch):
    woken = []
    monkeypatch.setattr(bridge_wake.sync_bridges_db, 'pending_bridge_waiter_ids', lambda *a, **kw: ['wal'])
    monkeypatch.setattr(bridge_wake.outbox, 'mutate_row', lambda key, update: {'key': key})
    monkeypatch.setattr(bridge_wake.outbox, 'wake_row', woken.append)
    bridge_wake.wake_waiters('u', 'live')
    assert [row['key'] for row in woken] == [reprocess.key('u', 'live'), reprocess.key('u', 'wal')]


def test_a_failed_wake_never_fails_the_completion(monkeypatch):
    monkeypatch.setattr(bridge_wake.sync_bridges_db, 'pending_bridge_waiter_ids', Mock(side_effect=RuntimeError()))
    bridge_wake.wake_waiters('u', 'live')  # The waiter's own deadline still runs.


def test_speech_that_lands_during_an_unclosable_callback_keeps_the_row_armed(state, pipeline, monkeypatch):
    rows, tasks = state
    monkeypatch.setenv('FIRST_SUMMARY_PRESERVE_ADMITTED_ENABLED', 'true')
    monkeypatch.setenv('DEMAND_PROCESSING_ENABLED', 'false')
    reprocess.mark('u', 'c', 'en', now=0)
    key = reprocess.key('u', 'c')

    def unclosable(*_):
        rows[key]['version'] += 1  # An append landed after recovery refused.
        PROCESS_CONTEXT.get().update(defer_reason=age_gate.UNCLOSABLE, defer_until=720)

    assert reprocess.run(key, tasks[-1]['task_token'], unclosable, now=120) == 'deferred'
    assert not rows[key]['dormant'] and rows[key]['deferred_reason'] == 'open_live_target'


def test_reopening_does_not_extend_the_live_wait_bound():
    row = {'deferred_reason': 'open_live_target', 'deferred_since': NOW, 'age_gate_reopened_at': NOW}
    assert age_gate.expired(row, now=NOW + 49 * 3600)
