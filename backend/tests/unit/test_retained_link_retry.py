"""Synthetic link admission, deletion, and restart boundaries."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from google.api_core.exceptions import FailedPrecondition

from tests.unit.test_held_content_deletion import artifacts, authority, settled_source  # noqa: F401
from utils.sync import cap_hold_recovery as recovery, retained_sources as retained

JOB = 'bp_go_' + '1' * 64
RECEIPT = dict(job_id=JOB, projected=True, cancelled=False, seconds=1, segments=1)


def status():
    return dict(
        job_id=JOB,
        status='completed',
        total_segments=1,
        successful_segments=1,
        processed_segments=1,
        failed_segments=0,
        result=dict(new_memories=['destination'], updated_memories=[], failed_segments=0, total_segments=1, errors=[]),
    )


@pytest.fixture
def pending(artifacts, settled_source, monkeypatch):
    row, _, objects, _, snap = artifacts
    objects.remove(row.pop('audio_parts')[0])
    row.update(state='batch_admitted', batch_job_id=JOB, whole_audio_job=JOB, whole_audio_segments=1)
    snap.reference.path = 'users/synthetic/stt_cap_holds/hold'
    budget = recovery.StatusBudget()
    for _ in range(10):
        budget.reserve()
    lookup = Mock(return_value=status())
    monkeypatch.setattr(recovery.go_session, 'status', lookup)
    token = recovery.status_budget.set(budget)
    try:
        recovery._retain_source('synthetic', snap, row.copy(), RECEIPT, 'retained_unknown')
    finally:
        recovery.status_budget.reset(token)
    lookup.assert_not_called()
    assert row['retained_link_pending'] and row['retained_link_receipt']['job_id'] == JOB
    row['retained_at'] = datetime.now(timezone.utc)
    monkeypatch.setattr(retained, 'account_deletion_blocks_user_work', lambda uid, **kw: False)
    fresh = snap.reference.get.return_value
    fresh.reference = snap.reference
    snap.update_time = fresh.update_time = 1
    fresh.exists = True

    def update(fields, option, **kwargs):
        if option._last_update_time != fresh.update_time:
            raise FailedPrecondition('stale snapshot')
        row.update(fields)
        fresh.update_time += 1
        return SimpleNamespace(update_time=fresh.update_time)

    snap.reference.update.side_effect = update
    return row, fresh, lookup, objects


def test_pending_deletion_is_revisited_when_the_link_arrives(pending, monkeypatch):
    row, fresh, lookup, objects = pending
    deleted = Mock(return_value={'destination'})
    monkeypatch.setattr(retained, '_deleted', deleted)
    assert retained._visit(fresh, {}, {}, 'synthetic') == 'unknown_link'
    lookup.assert_not_called()
    with pytest.raises(ValueError):
        recovery.cap_hold.read_audio('synthetic', row, 'closed')
    assert row['state'] in recovery.cap_hold.UNCLAIMABLE_STATES
    assert retained._visit(fresh, {}, {}) == 'erased'
    assert not objects and row['retained_link_pending'] is False
    assert deleted.call_count == 2
    lookup.assert_called_once_with('synthetic', JOB, timeout=1)


def test_restart_after_reservation_and_same_day_replay(pending):
    row, fresh, lookup, objects = pending
    now = row['retained_at']
    lookup.side_effect = KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        retained._retry_link('synthetic', fresh, row.copy(), now)
    retained._retry_link('synthetic', fresh, row.copy(), now)
    assert lookup.call_count == 1 and row['retained_link_attempts'] == 1 and objects
    lookup.side_effect = None
    retained._retry_link('synthetic', fresh, row.copy(), now + timedelta(days=1))
    assert row['retained_links_complete'] is True and lookup.call_count == 2


def test_stale_revision_or_deletion_cannot_be_resurrected(pending):
    row, fresh, lookup, objects = pending

    def delete_during_read(*args, **kw):
        row['state'] = 'purged'
        fresh.update_time += 1
        return status()

    lookup.side_effect = delete_during_read
    _, counts = retained._check([fresh])
    assert counts['deferred'] == 1
    assert 'retained_conversation_ids' not in row and row['state'] == 'purged'
    assert objects


def test_after_seven_days_no_further_lookups_or_age_based_erasure(pending):
    row, fresh, lookup, objects = pending
    row['retained_at'] -= timedelta(days=8)
    _, counts = retained._check([fresh])
    assert counts['unknown_link'] == 1 and objects
    retained._publish_age(counts['oldest'], datetime.now(timezone.utc))
    assert retained.LINK_AGE._value.get() > 604800
    row['retained_at'] = datetime.now(timezone.utc)
    row['retained_link_attempts'] = 7
    retained._check([fresh])
    lookup.assert_not_called()


def test_pending_opt_out_does_not_need_status(pending, monkeypatch):
    _, fresh, lookup, objects = pending
    monkeypatch.setattr(recovery, 'storage_disabled', lambda uid: True)
    assert retained._visit(fresh, {}, {}) == 'erased'
    lookup.assert_not_called()
    assert not objects


def test_transport_forwards_only_requested_timeouts(monkeypatch):
    call = Mock(return_value=status())
    monkeypatch.setattr(recovery.go_session, '_call', call)
    recovery.go_session.status('synthetic', JOB, timeout=1)
    assert call.call_args.kwargs == {'timeout': 1, 'token_timeout': 1}
    recovery.go_session.status('synthetic', JOB)
    assert call.call_args.kwargs == {}


def test_fast_errors_return_unused_time(monkeypatch):
    lookup = Mock(side_effect=RuntimeError('temporary 503'))
    monkeypatch.setattr(recovery.go_session, 'status', lookup)
    token = recovery.status_budget.set(recovery.StatusBudget())
    try:
        for _ in range(20):
            with pytest.raises(RuntimeError):
                recovery._optional_status('synthetic', JOB)
        assert lookup.call_count == 20
    finally:
        recovery.status_budget.reset(token)


@pytest.mark.parametrize('route', ['account', 'explicit'])
def test_pending_link_does_not_block_direct_erasure_or_bypass_holds(pending, monkeypatch, route):
    from database import legal_holds
    from utils.other import storage
    from utils.support import held_uploads as support

    row, snap, lookup, objects = pending
    assert not row.get('retained_conversation_ids')
    uid = 'synthetic'
    if route == 'account':
        monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
        monkeypatch.delenv('PROVIDER_MODE', raising=False)
        monkeypatch.delenv('BUCKET_CANONICAL_AUDIO', raising=False)
        monkeypatch.delenv('BUCKET_AUDIO_DERIVED', raising=False)
        for name in ('speech_profiles_bucket', 'syncing_local_bucket', 'chat_files_bucket'):
            monkeypatch.setattr(storage, name, None)
        monkeypatch.setattr(storage, 'private_cloud_sync_bucket', 'synthetic-private')

        def listing(*, prefix, **kwargs):
            return [
                SimpleNamespace(name=p, delete=lambda p=p: objects.remove(p))
                for p in sorted(objects)
                if p.startswith(prefix)
            ]

        bucket = SimpleNamespace(list_blobs=listing)
        monkeypatch.setattr(storage, '_get_storage_client', lambda: SimpleNamespace(bucket=lambda name: bucket))

        def erase():
            storage.delete_all_user_storage_objects(
                uid, before_page=lambda: legal_holds.assert_account_deletion_permitted(uid)
            )

    else:
        store = Mock()
        store.client.collection.return_value.document.return_value.collection.return_value.document.return_value.get.return_value = (
            snap
        )
        ledger = dict(
            job_id='legacy',
            dispatch_protocol=support.HOLD_PROTOCOL,
            status='completed',
            result=status()['result'],
            cap_hold_ids=['hold'],
            pending_cap_hold_ids=[],
        )
        monkeypatch.setattr(support, '_resumable_ledger_row', lambda *args: ledger)

        def erase():
            with legal_holds.destructive_operation_gate(uid, kind=legal_holds.AUDIO_GATE_KIND):
                assert support._erase_completed(store, uid, 'legacy').erasure == 'complete'

    legal_holds.place_legal_hold(uid, issuer='admin')
    with pytest.raises(legal_holds.LegalHoldActive):
        erase()
    assert objects
    legal_holds.place_legal_hold(uid, issuer='admin', active=False)
    erase()
    assert not objects
    lookup.assert_not_called()
