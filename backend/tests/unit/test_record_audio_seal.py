"""Real pusher sessions plus strict Firestore: reconnects cannot forget custody."""

import asyncio
import json
import struct
import threading
from types import SimpleNamespace
from typing import get_args
from unittest.mock import AsyncMock
from unittest.mock import Mock

import pytest

from database.record_audio import seal_record_audio, mark_record_upload_failed, set_record_upload_pending
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_pusher_audio_timeline import (
    env,
    FakeWebSocket,
    HeldOpenWebSocket,
    _audio,
    _conversation,
    _run,
    RATE,
)
import routers.pusher as pusher
from database import record_audio as record_audio_db
from utils.pusher_record_barrier import PusherRecordBarrier
from utils.pusher_record_barrier import RECORD_BARRIER_FAILURES
from utils.pusher_record_barrier import RECORD_SEAL_REFUSED
import utils.pusher_record_barrier as barrier_module

PATH = ('users', 'uid-at', 'conversations', 'record')


@pytest.fixture
def records(env, monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    registry = barrier_module._ProcessRecordTokens()
    monkeypatch.setattr(barrier_module, '_process_record_tokens', lambda: registry)
    client = StrictFirestore()
    client.rows[PATH] = {'record_lane_owner': 'batch_live_v1', 'status': 'completed', 'opaque_content': 'preserved'}
    monkeypatch.setattr(record_audio_db, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(record_audio_db, 'seal_record_audio', seal_record_audio)
    monkeypatch.setattr(record_audio_db, 'mark_record_upload_failed', mark_record_upload_failed)
    monkeypatch.setattr(record_audio_db, 'set_record_upload_pending', set_record_upload_pending)
    monkeypatch.setattr(pusher, 'process_conversation_task', AsyncMock())
    monkeypatch.setattr(pusher, 'start_background_task', lambda coro, **kwargs: coro.close())
    monkeypatch.setenv('BATCH_PIPELINE_LIVE_ADMISSION_ENABLED', 'false')
    return client


def _finalize():
    return struct.pack('<I', 104) + json.dumps({'conversation_id': 'record', 'language': 'en'}).encode()


@pytest.mark.parametrize('durable', [False, True])
@pytest.mark.parametrize('owner', ['batch_live_v1', 'batch_sync_v1'])
async def test_reconnect_finalize_without_audio_seals_persisted_batch_owner(records, env, monkeypatch, durable, owner):
    records.rows[PATH]['record_lane_owner'] = owner
    monkeypatch.setenv('AUDIO_DURABLE_OUTBOX_ENABLED', str(durable).lower())
    await _run(FakeWebSocket([_conversation('record'), _finalize()]))
    assert not env  # Nothing flushed in this session.
    assert records.rows[PATH]['record_audio_closed'] is True
    assert records.rows[PATH]['opaque_content'] == 'preserved'
    # The in-flight ledger may join the seal transaction; the conversation row
    # itself must still be updated, never replaced or recreated. Every
    # non-conversation set/create must target the sibling ledger or immutable recording outbox.
    assert all(
        not any(path == PATH for path, _ in tx.sets) and not any(path == PATH for path, _ in tx.creates)
        for tx in records.transactions
    )
    non_path_writes = [path for tx in records.transactions for path, _ in (*tx.sets, *tx.creates) if path != PATH]
    assert all(
        path[:2] == ('users', 'uid-at') and path[2] in ('pipeline_ledger', 'recording_facts')
        for path in non_path_writes
    )


@pytest.mark.parametrize('owner', [None, 'legacy_final_pass_v1'])
@pytest.mark.parametrize('durable', [False, True])
async def test_reconnect_never_seals_legacy_or_unowned(records, monkeypatch, owner, durable):
    records.rows[PATH]['record_lane_owner'] = owner
    monkeypatch.setenv('AUDIO_DURABLE_OUTBOX_ENABLED', str(durable).lower())
    await _run(FakeWebSocket([_conversation('record'), _finalize()]))
    assert 'record_audio_closed' not in records.rows[PATH]
    assert all(not tx.updates for tx in records.transactions)


@pytest.mark.parametrize('durable', [False, True])
async def test_earlier_exhausted_upload_survives_clean_reconnect(records, monkeypatch, durable):
    def failed(*args, **kwargs):
        raise ValueError('synthetic upload failure')

    monkeypatch.setattr(pusher, 'upload_audio_chunks_batch', failed)
    await _run(FakeWebSocket([_conversation('record'), _audio(100, b'\x01\x00' * RATE)]))
    assert records.rows[PATH]['record_upload_failed'] is True
    assert records.rows[PATH]['record_audio_closed'] is False
    monkeypatch.setenv('AUDIO_DURABLE_OUTBOX_ENABLED', str(durable).lower())
    await _run(FakeWebSocket([_conversation('record'), _finalize()]))
    assert records.rows[PATH]['record_audio_closed'] is False


async def test_old_session_pending_upload_blocks_empty_reconnect(records):
    assert set_record_upload_pending('uid-at', 'record', 'old-producer', True, firestore_client=records)
    await _run(FakeWebSocket([_conversation('record'), _finalize()]))
    assert not records.rows[PATH]['record_audio_closed']
    assert records.rows[PATH]['record_upload_sessions'] == {'old-producer': True}
    assert set_record_upload_pending('uid-at', 'record', 'old-producer', False, firestore_client=records)
    await _run(FakeWebSocket([_conversation('record'), _finalize()]))
    assert records.rows[PATH]['record_audio_closed']


def test_failure_invalidates_prior_seal_and_is_sticky(records):
    assert seal_record_audio('uid-at', 'record', firestore_client=records) is None
    assert mark_record_upload_failed('uid-at', 'record', firestore_client=records)
    assert seal_record_audio('uid-at', 'record', firestore_client=records) == 'upload_failed'
    assert records.rows[PATH]['record_upload_failed'] and not records.rows[PATH]['record_audio_closed']


def test_reconnect_reseal_admits_once_per_capture(records, monkeypatch):
    admits = []
    monkeypatch.setattr(record_audio_db.pipeline_ledger, 'observe_admission', lambda: admits.append(1))
    assert seal_record_audio('uid-at', 'record', firestore_client=records) is None
    assert set_record_upload_pending('uid-at', 'record', 'token', True, firestore_client=records)
    assert set_record_upload_pending('uid-at', 'record', 'token', False, firestore_client=records)
    assert seal_record_audio('uid-at', 'record', firestore_client=records) is None
    assert len(admits) == 1
    assert records.rows[PATH]['record_admitted_at'] is not None


def test_mark_record_upload_failed_persists_the_firing_clock(records, monkeypatch):
    monkeypatch.setattr(record_audio_db.time, 'time', lambda: 1234.5)
    assert mark_record_upload_failed('uid-at', 'record', firestore_client=records)
    assert records.rows[PATH]['record_upload_failed_at'] == 1234.5


def test_missing_row_never_recreated(records):
    records.rows.clear()
    assert seal_record_audio('uid-at', 'record', firestore_client=records) == 'deleted'
    assert not mark_record_upload_failed('uid-at', 'record', firestore_client=records)
    assert not set_record_upload_pending('uid-at', 'record', 'producer', True, firestore_client=records)
    assert not records.rows


def test_one_session_cannot_clear_another_sessions_upload(records):
    for token in ('producer-a', 'producer-b'):
        set_record_upload_pending('uid-at', 'record', token, True, firestore_client=records)
    set_record_upload_pending('uid-at', 'record', 'producer-a', False, firestore_client=records)
    assert seal_record_audio('uid-at', 'record', firestore_client=records) == 'producer_pending'
    assert records.rows[PATH]['record_upload_sessions'] == {'producer-b': True}


@pytest.mark.parametrize('late_failure', [False, True])
@pytest.mark.parametrize('initial_owner', [None, 'batch_live_v1'])
async def test_real_overlapping_sessions_withhold_seal_until_old_upload_finishes(
    records, monkeypatch, late_failure, initial_owner
):
    records.rows[PATH]['record_lane_owner'] = initial_owner
    loop = asyncio.get_running_loop()
    uploading = asyncio.Event()
    disconnect = asyncio.Event()
    release_upload = threading.Event()
    monkeypatch.setattr(pusher, 'PRIVATE_CLOUD_SYNC_PROCESS_INTERVAL', 0.001)
    monkeypatch.setattr(pusher, 'PRIVATE_CLOUD_CHUNK_DURATION', 0.001)
    monkeypatch.setattr(pusher, 'PRIVATE_CLOUD_BATCH_MAX_AGE', 0.001)
    monkeypatch.setattr(pusher, 'PRIVATE_CLOUD_SYNC_MAX_RETRIES', 0)

    def upload(*args, **kwargs):
        # Persisted before any accepted audio can be queued/uploaded.
        assert records.rows[PATH]['record_upload_sessions']
        loop.call_soon_threadsafe(uploading.set)
        assert release_upload.wait(10)
        if late_failure:
            raise OSError('synthetic delayed upload failure')

    monkeypatch.setattr(pusher, 'upload_audio_chunks_batch', upload)
    old = asyncio.create_task(
        _run(HeldOpenWebSocket([_conversation('record'), _audio(100, b'\x01\x00' * RATE)], disconnect))
    )
    try:
        await asyncio.wait_for(uploading.wait(), 5)
        # A finalizer may claim an unowned capture while the earlier upload is
        # still outstanding. Its pre-ownership producer token must survive.
        records.rows[PATH]['record_lane_owner'] = 'batch_live_v1'
        await _run(FakeWebSocket([_conversation('record'), _finalize()]))
        assert not records.rows[PATH]['record_audio_closed']
    finally:
        release_upload.set()
        disconnect.set()
        await asyncio.wait_for(old, 10)
    assert bool(records.rows[PATH].get('record_upload_failed')) == late_failure
    assert records.rows[PATH]['record_audio_closed'] is (not late_failure)


@pytest.mark.parametrize('phase', ['begin', 'finish', 'seal'])
async def test_firestore_bookkeeping_failure_never_prevents_audio_upload(records, env, monkeypatch, phase):
    real_pending = record_audio_db.set_record_upload_pending

    def pending(uid, cid, token, active, **kwargs):
        if active is (phase == 'begin'):
            raise OSError('synthetic bookkeeping outage')
        return real_pending(uid, cid, token, active, **kwargs)

    if phase == 'seal':
        monkeypatch.setattr(record_audio_db, 'seal_record_audio', Mock(side_effect=OSError('synthetic seal outage')))
    else:
        monkeypatch.setattr(record_audio_db, 'set_record_upload_pending', pending)
    before = RECORD_BARRIER_FAILURES.labels(stage=phase)._value.get()
    ws = FakeWebSocket([_conversation('record'), _audio(100, b'\x01\x00' * RATE)])
    await _run(ws)
    assert len(env) == 1 and len(env[0][1]['data']) == RATE * 2
    assert ws.close_code == 1000
    assert bool(records.rows[PATH].get('record_upload_failed')) is (phase == 'begin')
    assert not records.rows[PATH]['record_audio_closed']
    assert RECORD_BARRIER_FAILURES.labels(stage=phase)._value.get() == before + (1 if phase == 'begin' else 3)


async def test_failure_marker_outage_does_not_abort_remaining_uploads(records, env, monkeypatch):
    other_path = (*PATH[:-1], 'other')
    records.rows[other_path] = {'record_lane_owner': 'batch_live_v1'}
    original = pusher.upload_audio_chunks_batch

    def upload(chunks, uid, cid, *args, **kwargs):
        if cid == 'record':
            raise OSError('synthetic upload failure')
        return original(chunks, uid, cid, *args, **kwargs)

    monkeypatch.setattr(pusher, 'upload_audio_chunks_batch', upload)
    monkeypatch.setattr(pusher, 'PRIVATE_CLOUD_SYNC_MAX_RETRIES', 0)
    monkeypatch.setattr(record_audio_db, 'mark_record_upload_failed', Mock(side_effect=OSError('synthetic outage')))
    before = RECORD_BARRIER_FAILURES.labels(stage='failure_marker')._value.get()
    pcm = b'\x01\x00' * RATE
    await _run(FakeWebSocket([_conversation('record'), _audio(100, pcm), _conversation('other'), _audio(200, pcm)]))
    assert [cid for cid, _ in env] == ['other']
    assert not records.rows[PATH].get('record_audio_closed')
    assert records.rows[other_path]['record_audio_closed']
    assert RECORD_BARRIER_FAILURES.labels(stage='failure_marker')._value.get() == before + 1


@pytest.mark.parametrize('persisted_cap', [False, True])
async def test_session_token_cap_never_drops_audio(records, env, monkeypatch, persisted_cap):
    before = RECORD_BARRIER_FAILURES.labels(stage='capacity')._value.get()
    if persisted_cap:
        records.rows[PATH]['record_upload_sessions'] = {str(i): True for i in range(128)}
    else:
        barrier = PusherRecordBarrier('uid-at')
        barrier.checked_conversations = {str(i) for i in range(128)}
        monkeypatch.setattr(pusher, 'PusherRecordBarrier', lambda _: barrier)
    await _run(FakeWebSocket([_conversation('record'), _audio(100, b'\x01\x00' * RATE)]))
    assert len(env) == 1
    assert records.rows[PATH]['record_upload_failed']
    assert not records.rows[PATH]['record_audio_closed']
    assert RECORD_BARRIER_FAILURES.labels(stage='capacity')._value.get() == before + 1


async def test_legacy_audio_adds_no_record_metadata_writes(records, env):
    records.rows[PATH]['record_lane_owner'] = 'legacy_final_pass_v1'
    await _run(FakeWebSocket([_conversation('record'), _audio(100, b'\x01\x00' * RATE)]))
    assert len(env) == 1
    assert all(not tx.updates for tx in records.transactions)
    assert not mark_record_upload_failed('uid-at', 'record', firestore_client=records)
    assert all(not tx.updates for tx in records.transactions)


async def test_failed_token_clear_is_retained_and_can_retry_without_failure_marker(records, monkeypatch):
    barrier = PusherRecordBarrier('uid-at')
    await barrier.begin_recording('record')
    token = barrier.upload_sessions['record']
    original = record_audio_db.set_record_upload_pending
    monkeypatch.setattr(record_audio_db, 'set_record_upload_pending', Mock(side_effect=OSError('synthetic outage')))
    assert not await barrier.finish_recording('record')
    assert barrier.upload_sessions['record'] == token
    assert ('record', token) in barrier.pending_clears
    assert not records.rows[PATH].get('record_upload_failed')
    monkeypatch.setattr(record_audio_db, 'set_record_upload_pending', original)
    assert await barrier.finish_recording('record')
    assert records.rows[PATH]['record_audio_closed']
    assert not barrier.upload_sessions and not barrier.pending_clears


async def test_close_retries_without_another_finalize_and_then_clears(records, env, monkeypatch):
    original = record_audio_db.set_record_upload_pending
    clears = []

    def pending(uid, cid, token, active, **kwargs):
        if not active:
            clears.append(token)
            if len(clears) < 3:
                raise OSError('synthetic transient clear failure')
        return original(uid, cid, token, active, **kwargs)

    monkeypatch.setattr(record_audio_db, 'set_record_upload_pending', pending)
    await _run(FakeWebSocket([_conversation('record'), _audio(100, b'\x01\x00' * RATE)]))
    assert len(env) == 1 and len(clears) == 3
    assert records.rows[PATH]['record_audio_closed']
    assert records.rows[PATH]['record_upload_sessions'] == {}


async def test_degraded_failure_persistence_uses_shared_fallback(records, monkeypatch):
    import utils.pusher_record_barrier as module

    fallback = Mock()
    monkeypatch.setattr(module, 'record_fallback', fallback)
    monkeypatch.setattr(record_audio_db, 'mark_record_upload_failed', Mock(side_effect=OSError('synthetic outage')))
    await PusherRecordBarrier('uid-at').fail_recording('record')
    fallback.assert_called_once()
    assert fallback.call_args.kwargs['component'] == 'pusher'
    assert fallback.call_args.kwargs['outcome'] == 'degraded'


@pytest.mark.parametrize(
    ('patch', 'reason'),
    [
        ({'record_upload_sessions': {'another': True}}, 'producer_pending'),
        ({'record_upload_failed': True}, 'upload_failed'),
        ({'record_lane_owner': 'legacy_final_pass_v1'}, 'not_batch_owner'),
        ({'deleted': True}, 'deleted'),
    ],
)
async def test_refused_seal_reason_is_counted_without_identifiers(records, caplog, patch, reason):
    records.rows[PATH].update(patch)
    assert seal_record_audio('uid-at', 'record', firestore_client=records) == reason
    before = RECORD_SEAL_REFUSED.labels(reason=reason)._value.get()
    with caplog.at_level('INFO', logger='utils.pusher_record_barrier'):
        barrier = PusherRecordBarrier('uid-at')
        barrier.close_failures['record'] = 1
        barrier.close_retry_at['record'] = 0
        assert await barrier.finish_recording('record') is (reason != 'producer_pending')
    if reason == 'producer_pending':
        assert barrier.close_failures == {'record': 2}
    else:
        assert not barrier.close_failures and not barrier.close_retry_at
    assert RECORD_SEAL_REFUSED.labels(reason=reason)._value.get() == before + 1
    assert [r.getMessage() for r in caplog.records] == [f'event=record_seal_refused reason={reason}']
    if reason == 'producer_pending':
        assert records.rows[PATH]['record_seal_refused_at'] > 0
        assert sum(len(tx.updates) for tx in records.transactions) == 1
    else:
        assert all(not tx.updates for tx in records.transactions)


def test_seal_refusal_vocabulary_is_closed():
    assert set(get_args(record_audio_db.RecordSealRefusal)) == {
        'producer_pending',
        'upload_failed',
        'not_batch_owner',
        'deleted',
        'repair_hold',
    }


async def test_cancelled_finish_retains_token_for_background_retry(records, monkeypatch):
    import utils.pusher_record_barrier as module

    barrier = PusherRecordBarrier('uid-at')
    await barrier.begin_recording('record')
    token = barrier.upload_sessions['record']
    entered = asyncio.Event()
    original = module.run_blocking

    async def blocked(*args, **kwargs):
        entered.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(module, 'run_blocking', blocked)
    task = asyncio.create_task(barrier.finish_recording('record'))
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert set(records.rows[PATH]['record_upload_sessions']) == {token}
    assert records.rows[PATH]['record_audio_closed'] is False
    assert barrier.upload_sessions['record'] == token
    assert ('record', token) in barrier.pending_clears
    monkeypatch.setattr(module, 'run_blocking', original)
    assert await barrier.finish_recording('record')
    assert records.rows[PATH]['record_audio_closed']


async def test_held_token_then_later_successful_socket_seals(records, caplog):
    earlier = PusherRecordBarrier('uid-at')
    await earlier.begin_recording('record')
    earlier.hold_recording('record', tail_committed=True)
    held_token = earlier.upload_sessions['record']
    assert await earlier.finish_recording('record')
    assert held_token in records.rows[PATH]['record_upload_sessions']
    with caplog.at_level('INFO', logger='utils.pusher_record_barrier'):
        await _run(FakeWebSocket([_conversation('record'), _audio(100, b'\x01\x00' * RATE), _finalize()]))
    assert records.rows[PATH]['record_upload_sessions'] == {}
    assert records.rows[PATH]['record_audio_closed']
    assert 'event=record_tokens_recleared count=1' in [r.getMessage() for r in caplog.records]
    assert barrier_module._process_record_tokens().size == 0


async def test_empty_reconnect_cannot_certify_held_tail(records):
    earlier = PusherRecordBarrier('uid-at')
    await earlier.begin_recording('record')
    earlier.hold_recording('record')
    held = dict(records.rows[PATH]['record_upload_sessions'])
    await _run(FakeWebSocket([_conversation('record'), _finalize()]))
    assert records.rows[PATH]['record_upload_sessions'] == held
    assert not records.rows[PATH]['record_audio_closed']


async def test_later_new_audio_never_certifies_an_uncommitted_held_tail(records):
    earlier = PusherRecordBarrier('uid-at')
    await earlier.begin_recording('record')
    earlier.hold_recording('record')
    held = dict(records.rows[PATH]['record_upload_sessions'])
    await _run(FakeWebSocket([_conversation('record'), _audio(200, b'\x01\x00' * RATE), _finalize()]))
    assert records.rows[PATH]['record_upload_sessions'] == held
    assert not records.rows[PATH]['record_audio_closed']


async def test_recovery_uses_mint_order_when_registration_returns_out_of_order(records, monkeypatch):
    earlier, later = PusherRecordBarrier('uid-at'), PusherRecordBarrier('uid-at')
    registered = asyncio.Event()
    release = asyncio.Event()
    original = barrier_module.run_blocking
    pending_calls = 0

    async def delayed(executor, function, *args, **kwargs):
        nonlocal pending_calls
        first = False
        if function is record_audio_db.set_record_upload_pending and args[3] is True:
            pending_calls += 1
            first = pending_calls == 1
        result = await original(executor, function, *args, **kwargs)
        if first:
            registered.set()
            await release.wait()
        return result

    monkeypatch.setattr(barrier_module, 'run_blocking', delayed)
    first = asyncio.create_task(earlier.begin_recording('record'))
    try:
        await asyncio.wait_for(registered.wait(), 5)
        await later.begin_recording('record')
    finally:
        release.set()
        await asyncio.wait_for(first, 5)
    earlier.hold_recording('record', tail_committed=True)
    assert await later.finish_recording('record')
    assert records.rows[PATH]['record_upload_sessions'] == {}
    assert records.rows[PATH]['record_audio_closed']


@pytest.mark.parametrize('other_process', [False, True])
async def test_later_success_preserves_active_and_foreign_producers(records, other_process):
    earlier = PusherRecordBarrier('uid-at')
    await earlier.begin_recording('record')
    token = earlier.upload_sessions['record']
    if other_process:
        earlier.hold_recording('record', tail_committed=True)
        # Same hostname/start metadata alone is not ownership; an independent
        # process has no minting receipt in this process-local registry.
        barrier_module._process_record_tokens().forget('uid-at', 'record', token)
    later = PusherRecordBarrier('uid-at')
    await later.begin_recording('record')
    assert not await later.finish_recording('record')
    assert set(records.rows[PATH]['record_upload_sessions']) == {token}
    assert not records.rows[PATH]['record_audio_closed']


async def test_later_success_never_erases_permanent_failure(records):
    earlier = PusherRecordBarrier('uid-at')
    await earlier.begin_recording('record')
    await earlier.fail_recording('record')
    later = PusherRecordBarrier('uid-at')
    await later.begin_recording('record')
    assert await later.finish_recording('record')
    assert records.rows[PATH]['record_upload_failed']
    assert not records.rows[PATH]['record_audio_closed']


async def test_failure_marker_outage_preserves_terminal_token_across_later_success(records, monkeypatch):
    earlier = PusherRecordBarrier('uid-at')
    await earlier.begin_recording('record')
    held = earlier.upload_sessions['record']
    monkeypatch.setattr(record_audio_db, 'mark_record_upload_failed', Mock(side_effect=OSError('synthetic outage')))
    await earlier.fail_recording('record')
    later = PusherRecordBarrier('uid-at')
    await later.begin_recording('record')
    assert not await later.finish_recording('record')
    assert set(records.rows[PATH]['record_upload_sessions']) == {held}
    assert not records.rows[PATH]['record_audio_closed']


async def test_reclear_failure_keeps_retry_state_after_own_token_clears(records, monkeypatch):
    earlier = PusherRecordBarrier('uid-at')
    await earlier.begin_recording('record')
    earlier.hold_recording('record', tail_committed=True)
    held = earlier.upload_sessions['record']
    later = PusherRecordBarrier('uid-at')
    await later.begin_recording('record')
    real_pending = record_audio_db.set_record_upload_pending

    def pending(uid, cid, token, active, **kwargs):
        if token == held and not active:
            raise OSError('synthetic held clear failure')
        return real_pending(uid, cid, token, active, **kwargs)

    monkeypatch.setattr(record_audio_db, 'set_record_upload_pending', pending)
    assert not await later.finish_recording('record')
    assert ('record', held) in later.pending_clears
    assert not records.rows[PATH]['record_audio_closed']
    monkeypatch.setattr(record_audio_db, 'set_record_upload_pending', real_pending)
    assert await later.finish_recording('record')
    assert records.rows[PATH]['record_audio_closed']
    assert barrier_module._process_record_tokens().size == 0


@pytest.mark.parametrize('eviction', ['capacity', 'ttl', 'fork'])
async def test_registry_eviction_only_forgets_hint_and_never_clears_durable_token(records, monkeypatch, eviction):
    registry = barrier_module._process_record_tokens()
    earlier = PusherRecordBarrier('uid-at')
    await earlier.begin_recording('record')
    earlier.hold_recording('record', tail_committed=True)
    held = earlier.upload_sessions['record']
    if eviction == 'capacity':
        registry.max_tokens = 1
        registry.remember('synthetic-other-user', 'other', 'other-token')
    elif eviction == 'ttl':
        with monkeypatch.context() as clock:
            clock.setattr(barrier_module.time, 'monotonic', lambda: float('inf'))
            registry._prune()
    else:
        registry.pid = -1
        registry._prune()
    assert registry.recoverable_before('uid-at', 'record', held) == []
    later = PusherRecordBarrier('uid-at')
    await later.begin_recording('record')
    assert not await later.finish_recording('record')
    assert set(records.rows[PATH]['record_upload_sessions']) == {held}
    assert not records.rows[PATH]['record_audio_closed']


def test_registry_scopes_recovery_to_user_conversation_and_earlier_tokens():
    registry = barrier_module._ProcessRecordTokens()
    for uid, cid, token in [('u', 'c', 'old'), ('other', 'c', 'foreign-user'), ('u', 'other', 'foreign-cid')]:
        registry.remember(uid, cid, token)
        registry.ready(uid, cid, token)
    registry.remember('u', 'c', 'success')
    registry.remember('u', 'c', 'newer')
    registry.ready('u', 'c', 'newer')
    assert registry.recoverable_before('u', 'c', 'success') == ['old']
    assert registry.recoverable_before('u', 'c', 'unknown') == []


@pytest.mark.parametrize('durable', [False, True])
async def test_producer_pending_close_retries_then_seals_after_other_producer_drains(records, monkeypatch, durable):
    clock = [100.0]
    barrier = PusherRecordBarrier('uid-at')
    barrier.keep_close_pending = durable
    await barrier.begin_recording('record')
    monkeypatch.setattr(barrier_module, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(barrier_module.random, 'uniform', lambda low, high: high)
    set_record_upload_pending('uid-at', 'record', 'other', True, firestore_client=records)
    seal = Mock(wraps=record_audio_db.seal_record_audio)
    monkeypatch.setattr(record_audio_db, 'seal_record_audio', seal)
    assert not await barrier.finish_recording('record')
    assert barrier.close_failures == {'record': 1}
    assert records.rows[PATH]['record_upload_sessions'] == {'other': True}
    assert records.rows[PATH]['record_audio_closed'] is False
    assert not barrier.upload_sessions and not barrier.pending_clears
    if durable:
        assert barrier.close_retry_at == {'record': 102.0}
        for _ in range(10):
            assert not await barrier.finish_recording('record')
        assert seal.call_count == 1
        clock[0] = 102.0
    set_record_upload_pending('uid-at', 'record', 'other', False, firestore_client=records)
    assert await barrier.finish_recording('record')
    assert records.rows[PATH]['record_audio_closed'] is True
    assert not barrier.close_failures and not barrier.close_retry_at


async def test_producer_pending_legacy_close_stops_at_existing_retry_budget_without_sealing(records):
    records.rows[PATH]['record_upload_sessions'] = {'other': True}
    barrier = PusherRecordBarrier('uid-at')
    for attempt in range(1, barrier_module.CLOSE_RETRY_BUDGET):
        assert not await barrier.finish_recording('record')
        assert barrier.close_failures == {'record': attempt}
    # True here means legacy retry exhaustion, never durable closure proof.
    assert await barrier.finish_recording('record')
    assert not barrier.close_failures and not barrier.close_retry_at
    assert records.rows[PATH]['record_upload_sessions'] == {'other': True}
    assert not records.rows[PATH].get('record_audio_closed')


async def test_producer_pending_durable_close_preserves_existing_capped_backoff(records, monkeypatch):
    monkeypatch.setenv('PUSHER_RECORD_SEAL_PENDING_RETRY_BOUND_ENABLED', 'false')
    clock = [100.0]
    monkeypatch.setattr(barrier_module, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(barrier_module.random, 'uniform', lambda low, high: high)
    records.rows[PATH]['record_upload_sessions'] = {'other': True}
    barrier = PusherRecordBarrier('uid-at')
    barrier.keep_close_pending = True
    for attempt in range(1, 10):
        assert not await barrier.finish_recording('record')
        assert barrier.close_failures == {'record': min(attempt, 6)}
        assert barrier.close_retry_at['record'] == clock[0] + min(2.0**attempt, 60.0)
        clock[0] = barrier.close_retry_at['record']
    assert records.rows[PATH]['record_upload_sessions'] == {'other': True}
    assert not records.rows[PATH].get('record_audio_closed')


async def test_producer_pending_releases_retained_capacity_without_sealing_other_producer(records, monkeypatch):
    from utils import pusher_record_finish as finish_module

    monkeypatch.delenv('PUSHER_RECORD_SEAL_PENDING_RETRY_BOUND_ENABLED', raising=False)
    monkeypatch.setattr(finish_module, 'MAX_CLOSED_RECORD_DRAINS', 1)
    monkeypatch.setattr(finish_module, '_closed_record_drains', set())
    clock = [100.0]
    monkeypatch.setattr(barrier_module, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(barrier_module.random, 'uniform', lambda low, high: high)
    barrier = PusherRecordBarrier('uid-at')
    barrier.keep_close_pending = True
    await barrier.begin_recording('record')
    set_record_upload_pending('uid-at', 'record', 'other', True, firestore_client=records)
    start = asyncio.Event()
    release_fresh = asyncio.Event()

    async def old_drain():
        await start.wait()
        for _ in range(barrier_module.PRODUCER_PENDING_RETRY_BUDGET):
            if await barrier.finish_recording('record'):
                return
            clock[0] = barrier.close_retry_at['record']
        pytest.fail('seal-only retries retained the old drain indefinitely')

    old = asyncio.create_task(old_drain())
    fresh = asyncio.create_task(release_fresh.wait())
    try:
        assert finish_module.retain_closed_record_drain(old)
        assert not finish_module.retain_closed_record_drain(fresh)
        start.set()
        await asyncio.wait_for(old, 5)
        await asyncio.sleep(0)  # Run the retained-owner completion callbacks.
        assert finish_module.retain_closed_record_drain(fresh)
        assert records.rows[PATH]['record_upload_sessions'] == {'other': True}
        assert records.rows[PATH]['record_audio_closed'] is False
        assert not barrier.upload_sessions and not barrier.pending_clears
        assert not barrier.close_failures and not barrier.close_retry_at and not barrier.producer_pending_attempts
    finally:
        start.set()
        release_fresh.set()
        await asyncio.gather(old, fresh, return_exceptions=True)


def test_first_refusal_clock_is_stable_and_success_clears_atomically(records, monkeypatch):
    row = records.rows[PATH]
    row.update(status='in_progress', record_upload_sessions={'old': True})
    monkeypatch.setattr(record_audio_db, 'time', SimpleNamespace(time=lambda: 100))
    assert seal_record_audio('uid-at', 'record', firestore_client=records) == 'producer_pending'
    monkeypatch.setattr(record_audio_db, 'time', SimpleNamespace(time=lambda: 200))
    assert seal_record_audio('uid-at', 'record', firestore_client=records) == 'producer_pending'
    assert row['record_seal_refused_at'] == 100
    assert not records.transactions[-1].updates
    assert set_record_upload_pending('uid-at', 'record', 'old', False, firestore_client=records)
    assert seal_record_audio('uid-at', 'record', firestore_client=records) is None
    assert row['record_audio_closed'] and row['record_seal_refused_at'] is None
    # The ledger writes in its own transaction after the seal commits, so find
    # the seal transaction rather than assuming it is the last one.
    seal_updates = [
        payload
        for transaction in records.transactions
        for _, payload in transaction.updates
        if payload.get('record_audio_closed') is True
    ]
    assert seal_updates == [
        {
            'record_audio_closed': True,
            'record_seal_refused_at': None,
            'record_admitted_at': 200,
            'record_sealed_at': 200,
        }
    ]


def test_refusal_stamp_kill_switch_preserves_old_no_write_contract(records, monkeypatch):
    monkeypatch.setenv('RECORD_SEAL_REFUSED_STAMP_ENABLED', 'false')
    records.rows[PATH]['record_upload_sessions'] = {'old': True}
    assert seal_record_audio('uid-at', 'record', firestore_client=records) == 'producer_pending'
    assert all(not tx.updates for tx in records.transactions)


async def test_legacy_retry_exhaustion_keeps_durable_first_refusal(records):
    records.rows[PATH]['record_upload_sessions'] = {'old': True}
    barrier = PusherRecordBarrier('uid-at')
    for attempt in range(3):
        barrier.close_retry_at['record'] = 0
        assert await barrier.finish_recording('record') is (attempt == 2)
    assert records.rows[PATH]['record_seal_refused_at'] > 0
    assert records.rows[PATH]['record_upload_sessions'] == {'old': True}


@pytest.mark.parametrize('closed', [False, True])
def test_existing_refusal_clears_even_with_switch_off_and_does_not_rewrite(records, monkeypatch, closed):
    monkeypatch.setenv('RECORD_SEAL_REFUSED_STAMP_ENABLED', 'false')
    records.rows[PATH].update(record_seal_refused_at=100, record_audio_closed=closed)
    assert seal_record_audio('uid-at', 'record', firestore_client=records) is None
    assert records.rows[PATH]['record_seal_refused_at'] is None
    assert seal_record_audio('uid-at', 'record', firestore_client=records) is None
    assert not records.transactions[-1].updates


def test_partial_audio_does_not_clear_refusal_clock(records):
    records.rows[PATH].update(record_seal_refused_at=100, record_audio_partial=True)
    assert seal_record_audio('uid-at', 'record', firestore_client=records) is None
    assert records.rows[PATH]['record_seal_refused_at'] == 100
    assert not records.rows[PATH].get('record_audio_closed')
    assert not records.transactions[-1].updates


async def test_close_only_seals_empty_record_while_socket_continues_without_finalization(records, monkeypatch):
    monkeypatch.setenv("AUDIO_DURABLE_OUTBOX_ENABLED", "true")
    monkeypatch.setenv("PUSHER_PROJECTION_DEBT_DURABLE_ENABLED", "false")
    closed = asyncio.Event()
    original = record_audio_db.seal_record_audio

    loop = asyncio.get_running_loop()

    def signal_seal(*args, **kwargs):
        result = original(*args, **kwargs)
        if result is None:
            loop.call_soon_threadsafe(closed.set)
        return result

    monkeypatch.setattr(record_audio_db, 'seal_record_audio', signal_seal)
    controls = [
        struct.pack('<I', 104)
        + json.dumps(
            dict(conversation_id='record', record_close_only=True, request_id='test', phase=phase, watermark=0)
        ).encode()
        for phase in ('prepare', 'commit')
    ]

    class StillOpen(FakeWebSocket):
        async def receive_bytes(self):
            if not self.frames:
                await asyncio.wait_for(closed.wait(), 5)
            return await super().receive_bytes()

    await pusher._websocket_util_trigger(
        StillOpen([_conversation('record'), *controls]), 'uid-at', RATE, record_close_protocol=3
    )
    assert records.rows[PATH]['record_audio_closed'] is True
    pusher.process_conversation_task.assert_not_called()


@pytest.mark.parametrize('enabled', ['true', 'false'])
async def test_close_capability_requires_opt_in_and_kill_switch(records, monkeypatch, enabled):
    monkeypatch.setenv('AUDIO_DURABLE_OUTBOX_ENABLED', 'true')
    from utils.pusher_protocol import PUSHER_RECORD_CLOSE_ACK_OPCODE

    monkeypatch.setenv('PUSHER_RECORD_CLOSE_NOTIFY_ENABLED', enabled)
    monkeypatch.setenv('PUSHER_RECORD_CLOSE_NOTIFY_ENABLED_SERVE_PERCENT', '100')
    ws = FakeWebSocket([])
    ws.sent = []

    async def send(data):
        ws.sent.append(data)

    ws.send_bytes = send
    await pusher._websocket_util_trigger(ws, 'uid-at', RATE, record_close_protocol=3)
    assert any(struct.unpack('<I', f[:4])[0] == PUSHER_RECORD_CLOSE_ACK_OPCODE for f in ws.sent) is (enabled == 'true')


def test_dark_seal_emits_one_fact_and_respects_go_ownership(records, monkeypatch):
    monkeypatch.setenv('GO_RECORDING_SHADOW', 'true')
    records.rows[PATH].update(record_seal_engine='go', record_upload_revision=1)
    assert seal_record_audio('uid-at', 'record') == 'not_batch_owner'
    assert not records.rows[PATH].get('record_audio_closed')
    records.rows[PATH]['record_seal_engine'] = 'python'
    assert seal_record_audio('uid-at', 'record') is None
    assert seal_record_audio('uid-at', 'record') is None
    facts = [v for k, v in records.rows.items() if k[:3] == ('users', 'uid-at', 'recording_facts')]
    assert len(facts) == 1
    assert facts[0]['state'] == 'sealed'
    assert facts[0]['conversation_id'] == 'record'
