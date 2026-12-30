"""A rejected create belongs to the call that made it, even after its socket leaves."""

import asyncio
import os
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import WebSocketException
from google.cloud.firestore import Client

from config import listen_producer_wait, listen_reconnect
from database import conversations, listen_batch_reconnect, recording_sessions, server_batch_audio
from routers.listen import conversations as listen
from tests.unit.test_conversation_quiet_finalization import NOW, ROW, store as store
from tests.unit.test_listen_batch_reconnect_grace import batch as batch, claim
from tests.unit.test_listen_generation_limit import setup_rotation
from utils.conversations import lifecycle, typesense_index

pytestmark = pytest.mark.asyncio


async def finish_cleanup():
    tasks = [task for task in asyncio.all_tasks() if task.get_name() == 'listen_rejected_generations']
    if tasks:
        _, pending = await asyncio.wait(tasks, timeout=3)
        assert not pending


async def timeout_split(monkeypatch):
    rotation = await setup_rotation(monkeypatch)
    host = rotation[0].host
    host.state.last_audio_received_time = None
    host.wait = AsyncMock(side_effect=[False, True])
    monkeypatch.setenv('LISTEN_LIFECYCLE_EPOCH', 'off')
    monkeypatch.setattr(
        listen, 'decide_lifecycle_action', lambda **_: listen.ConversationLifecycleAction.process_and_create_new
    )
    return rotation


async def reject(monkeypatch):
    rotation = await timeout_split(monkeypatch)
    monkeypatch.setattr(listen, 'server_batch_capture_compatible', lambda *_: False)
    return rotation


def real_delete(monkeypatch, delete):
    """Put the real empty-row delete back, without its photo, cache and search calls."""
    monkeypatch.setattr(lifecycle, 'delete_empty_recording_conversation', delete)
    monkeypatch.setattr(conversations, 'delete_conversation_photos', lambda *_: None)
    monkeypatch.setattr(recording_sessions, 'invalidate_people_stats_cache', lambda *_: None)
    monkeypatch.setattr(typesense_index, 'delete_conversation_index_doc', lambda *_: None)


async def test_split_switches_without_waiting_for_either_rejected_row(monkeypatch):
    controller, current, sealed, calls, written, harness = await timeout_split(monkeypatch)
    monkeypatch.setattr(listen, 'server_batch_capture_compatible', lambda *_: len(written) == 3)
    release = asyncio.Event()
    call = controller.host.persistence.call

    async def delay(fn, *args, **kwargs):
        if fn is lifecycle.delete_empty_recording_conversation:
            await release.wait()
        return await call(fn, *args, **kwargs)

    controller.host.persistence.call = delay
    try:
        await asyncio.wait_for(controller.lifecycle_loop(), timeout=2)
        assert sealed == [current] and controller.host.state.current_conversation_id == written[2]['id']
        assert not harness.deleted
    finally:
        release.set()
        await finish_cleanup()
    assert sorted(harness.deleted) == sorted(row['id'] for row in written[:2])
    assert calls['close_server_batch_audio'] == 2
    assert not set(harness.deleted).intersection(controller.host.recording_session_ids_by_conversation)


@pytest.mark.parametrize('entry', ['end', 'rollover', 'connect', 'phone'])
async def test_rejection_outside_split(monkeypatch, entry):
    controller, current, _, calls, written, harness = await reject(monkeypatch)
    host = controller.host
    monkeypatch.setattr(controller, '_continuation', AsyncMock(return_value=None))
    if entry in ('connect', 'phone'):
        host.state.current_conversation_id = None
        host.client_conversation_id = 'phone-id' if entry == 'phone' else None
        host.recording_session_id = host.client_conversation_id or 'new-session'
        host._policy_resume_candidate = None
        host.server_batch_only = False
        monkeypatch.setattr(
            conversations,
            'create_conversation_if_absent_with_lifecycle',
            lambda uid, data: conversations.upsert_conversation_with_lifecycle(uid, data) or True,
        )
        with pytest.raises(WebSocketException) as exc:
            await controller.prepare()
        assert exc.value.code == 1013
    else:
        with pytest.raises(RuntimeError, match='attempt limit'):
            await controller.create_new_in_progress_conversation(
                rollover=True, supersede=current if entry == 'end' else None
            )
    await finish_cleanup()
    assert len(written) == 3
    if entry == 'phone':
        assert written[0]['id'] == 'phone-id' and 'phone-id' in harness.rows
    expected = [row['id'] for row in written if row['id'] != 'phone-id']
    assert sorted(harness.deleted) == sorted(expected)
    assert calls['close_server_batch_audio'] == len(expected)


@pytest.mark.parametrize('stage', ['create', 'delete'])
async def test_cancelled_split_finishes_removal_even_for_late_commit(monkeypatch, stage):
    controller, current, _, calls, written, harness = await reject(monkeypatch)
    blocked, release = asyncio.Event(), asyncio.Event()
    call = controller.host.persistence.call

    async def delay(fn, *args, **kwargs):
        if (stage == 'create' and fn is lifecycle.create_in_progress_conversation and len(written) == 1) or (
            stage == 'delete' and fn is lifecycle.delete_empty_recording_conversation and len(harness.deleted) == 1
        ):
            blocked.set()
            await release.wait()
        return await call(fn, *args, **kwargs)

    controller.host.persistence.call = delay
    task = asyncio.create_task(controller.lifecycle_loop())
    try:
        await asyncio.wait_for(blocked.wait(), timeout=2)
        assert task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=1)
    finally:
        release.set()
        await finish_cleanup()
    assert len(written) == (2 if stage == 'create' else 3)
    assert sorted(harness.deleted) == sorted(row['id'] for row in written)
    assert calls['close_server_batch_audio'] == len(written)
    assert harness.pointer == current
    assert not set(harness.deleted).intersection(controller.host.recording_session_ids_by_conversation)


@pytest.mark.parametrize('binding', ['existing', 'adopted', 'not_created', 'snapshot'])
async def test_binding_is_not_proof_this_call_created_the_row(monkeypatch, binding):
    controller, current, _, calls, _, harness = await reject(monkeypatch)
    call = controller.host.persistence.call

    async def rebound(fn, *args, **kwargs):
        if fn is lifecycle.open_live_recording_session and binding != 'not_created':
            cid = args[2] if binding == 'snapshot' else 'other'
            row = harness.row(cid) if binding != 'adopted' else None
            return dict(
                conversation_id=cid,
                requires_rollover=False,
                conversation_snapshot_known=True,
                conversation_snapshot=row,
            )
        if fn is lifecycle.create_in_progress_conversation and binding == 'not_created':
            return False
        return await call(fn, *args, **kwargs)

    controller.host.persistence.call = rebound
    await controller.lifecycle_loop()
    await finish_cleanup()
    assert not calls['close_server_batch_audio'] and not harness.deleted
    assert harness.pointer == current


@pytest.mark.parametrize('stall', ['create', 'delete'])
async def test_returning_phone_gets_answer_during_failed_timeout_split(monkeypatch, batch, stall):  # noqa: F811
    assert claim(batch, 'holder') == 'claimed'
    controller, current, _, _, written, harness = await reject(monkeypatch)
    host = controller.host
    monkeypatch.setattr(controller, 'batch_producer_token', lambda cid: 'holder' if cid == current else None)
    monkeypatch.setenv('LISTEN_BATCH_RECONNECT_ENABLED', 'true')
    host.request.websocket.headers = {'user-agent': 'Dart/3.12'}
    host.receiver = SimpleNamespace(silence=lambda: listen_producer_wait.SILENT_SECONDS)
    controller.clock = lambda: NOW
    release = asyncio.Event()
    call = host.persistence.call
    polls = []
    asked = []

    async def wait(seconds):
        polls.append(seconds)
        return len(polls) > 2

    async def delay(fn, *args, **kwargs):
        if fn is conversations.get_conversation and args[1] == current:
            return deepcopy(batch.rows[ROW])
        if fn is listen_batch_reconnect.renew:
            return fn('synthetic', 'old', 'recording-old', *args[3:], firestore_client=batch, **kwargs)
        if fn is lifecycle.create_in_progress_conversation and len(written) == 1:
            asked.append(asyncio.get_running_loop().time())
            assert (
                listen_batch_reconnect.claim(
                    'synthetic',
                    'old',
                    'recording-old',
                    token='returning',
                    origin_id='origin',
                    source='omi',
                    device_id='phone',
                    now=NOW,
                    timeout=1800,
                    waiter=listen_producer_wait.Waiter(NOW),
                    firestore_client=batch,
                )
                == 'busy'
            )
            if stall == 'create':
                await release.wait()
        if fn is lifecycle.delete_empty_recording_conversation and stall == 'delete':
            await release.wait()
        if fn is listen_batch_reconnect.answer_handover:
            return fn('synthetic', 'old', *args[2:], firestore_client=batch, **kwargs)
        return await call(fn, *args, **kwargs)

    host.wait = wait
    host.persistence.call = delay
    try:
        await asyncio.wait_for(controller.lifecycle_loop(), timeout=4)
        elapsed = asyncio.get_running_loop().time() - asked[0] + sum(polls[1:])
        assert elapsed < listen_producer_wait.WAIT_SECONDS
        assert batch.rows[ROW][listen_reconnect.FIELD]['handover']['answer'] == 'closing'
        assert not host.state.active and host.state.close_code == 1013
    finally:
        release.set()
        await finish_cleanup()
    assert len(written) >= 2 and len(harness.deleted) == len(written)


@pytest.mark.parametrize('arrived', ['nothing', 'audio', 'words', 'photo', 'pending', 'registered'])
async def test_rejected_batch_row_uses_transactional_content_checks(monkeypatch, arrived):
    if os.environ.get('FIRESTORE_EMULATOR_HOST', '').rpartition(':')[0] not in ('127.0.0.1', 'localhost', '[::1]'):
        pytest.skip('requires a loopback Firestore emulator')
    delete = lifecycle.delete_empty_recording_conversation
    controller, _, _, _, written, _ = await timeout_split(monkeypatch)
    real_delete(monkeypatch, delete)
    monkeypatch.setattr(listen, 'server_batch_capture_compatible', lambda *_: len(written) > 1)
    client = Client(project='demo-listen-' + uuid4().hex[:12])
    user = client.collection('users').document('u')
    call = controller.host.persistence.call
    results = []

    async def persist(fn, *args, **kwargs):
        if fn is lifecycle.create_in_progress_conversation:
            result = await call(fn, *args, **kwargs)
            data = written[-1]
            sid = data['external_data']['recording_session_id']
            user.collection('recording_sessions').document(sid).set(
                dict(uid='u', conversation_id=data['id'], recording_session_id=sid, lifecycle_phase='in_progress')
            )
            user.collection('conversations').document(data['id']).set(data)
            return result
        if fn is server_batch_audio.close_server_batch_audio:
            return fn(*args, **kwargs, firestore_client=client)
        if fn is delete:
            uid, cid, sid = args
            row = user.collection('conversations').document(cid)
            if arrived == 'audio':
                assert server_batch_audio.note_server_batch_audio_received(uid, cid, firestore_client=client)
            if arrived == 'pending':
                user.collection('recording_sessions').document(sid).update({'capture_end': {'pending_wals': True}})
            if arrived == 'words':
                row.update({'transcript_segments': [{'text': 'hello'}]})
            if arrived == 'photo':
                row.update({'photos': [{'id': 'photo'}]})
            if arrived == 'registered':
                row.update({'audio_files': [{'id': 'sound'}]})
            results.append(fn(*args, **kwargs, firestore_client=client))
            return results[-1]
        return await call(fn, *args, **kwargs)

    controller.host.persistence.call = persist
    try:
        await controller.lifecycle_loop()
        await finish_cleanup()
        assert len(written) == 2 and controller.host.state.current_conversation_id == written[1]['id']
        data = written[0]
        row = user.collection('conversations').document(data['id']).get()
        session = user.collection('recording_sessions').document(data['external_data']['recording_session_id']).get()
        assert results == [arrived == 'nothing']
        if arrived == 'nothing':
            assert not row.exists and session.get('lifecycle_phase') == 'discarded'
        else:
            assert row.exists and row.get('server_batch_audio_closed') is True
            assert session.get('lifecycle_phase') == 'in_progress'
    finally:
        client.close()


@pytest.mark.parametrize('adopted', [False, True])
@pytest.mark.parametrize('refusal', ['attempts', 'policy'])
async def test_reconnecting_socket_keeps_the_rejected_row_it_resumed(monkeypatch, refusal, adopted):
    """Without a client ID, a reconnect resumes the newest open row while cleanup is still waiting."""
    if os.environ.get('FIRESTORE_EMULATOR_HOST', '').rpartition(':')[0] not in ('127.0.0.1', 'localhost', '[::1]'):
        pytest.skip('requires a loopback Firestore emulator')
    delete = lifecycle.delete_empty_recording_conversation
    controller, _, _, _, written, _ = await reject(monkeypatch)
    real_delete(monkeypatch, delete)
    client = Client(project='demo-listen-' + uuid4().hex[:12])
    monkeypatch.setattr(conversations, 'db', client)
    rows = client.collection('users').document('u').collection('conversations')
    host = controller.host
    host.state.current_conversation_id = host.client_conversation_id = host._policy_resume_candidate = None
    host.recording_session_id = 'first-socket'
    host.server_batch_only = refusal == 'policy'
    if refusal == 'policy':
        host.private_cloud_sync_enabled = False
    started, ticks = controller.clock(), iter(range(10**6))
    controller.clock = lambda: started + timedelta(milliseconds=next(ticks))
    call, release = host.persistence.call, asyncio.Event()

    async def persist(fn, *args, **kwargs):
        if fn is lifecycle.open_live_recording_session:
            return fn(*args, **kwargs, firestore_client=client)
        if fn is lifecycle.create_in_progress_conversation:
            result = await call(fn, *args, **kwargs)
            rows.document(written[-1]['id']).set(written[-1])
            return result
        if fn is server_batch_audio.close_server_batch_audio:
            await release.wait()
            return fn(*args, **kwargs, firestore_client=client)
        if fn is delete:
            return fn(*args, **kwargs, firestore_client=client)
        return await call(fn, *args, **kwargs)

    host.persistence.call = persist
    try:
        if refusal == 'policy':
            await controller.prepare()
            assert host.state.close_code == 1013
        else:
            with pytest.raises(WebSocketException):
                await controller.prepare()
        found = conversations.get_in_progress_conversation('u')
        assert found['id'] == written[-1]['id']
        if adopted:
            binding = lifecycle.open_live_recording_session('u', 'second-socket', found['id'], firestore_client=client)
            assert binding['conversation_id'] == found['id'] and not binding['requires_rollover']
        release.set()
        await finish_cleanup()
        left = {row.id: row.to_dict() for row in rows.stream()}
        assert set(left) == ({found['id']} if adopted else set())
        if adopted:
            assert not left[found['id']].get('server_batch_audio_closed')
    finally:
        release.set()
        client.close()


@pytest.mark.parametrize('poll', [True, False])
async def test_only_the_lifecycle_split_is_timed(monkeypatch, poll):
    controller, current, *_ = await timeout_split(monkeypatch)
    monkeypatch.setattr(controller, 'batch_producer_token', lambda cid: 'holder' if cid == current else None)
    controller.process_conversation = AsyncMock(return_value=True)
    call = controller.host.persistence.call

    async def slow(fn, *args, **kwargs):
        if fn is lifecycle.create_in_progress_conversation:
            await asyncio.sleep(3.3)
        return await call(fn, *args, **kwargs)

    controller.host.persistence.call = slow
    if poll:
        await controller._rotate_recording(current)
    else:
        await controller.rollover_unwritable_conversation(v3_recording=True)
    await finish_cleanup()
    assert (controller.host.state.current_conversation_id == current) is poll


async def test_split_overlaps_independent_reads_before_slow_create(monkeypatch):
    controller, current, sealed, _, written, harness = await timeout_split(monkeypatch)
    controller._batch_producer_tokens[current] = 'holder'
    host = controller.host
    host.receiver = SimpleNamespace(speaker_provider_epoch=SimpleNamespace(current_scope='scope'))
    harness.meetings = [dict(id='meeting', calendar_event_id='event', start_time=harness.now, duration_minutes=5)]
    call = host.persistence.call
    started = set()
    ready = asyncio.Event()

    async def slow(fn, *args, **kwargs):
        if fn in (
            lifecycle.open_live_recording_session,
            listen.calendar_db.get_meetings_in_time_range,
            listen.recording_carry,
        ):
            started.add(fn)
            if len(started) == 3:
                ready.set()
            await asyncio.wait_for(ready.wait(), 1)
            await asyncio.sleep(0.2)
            if fn is listen.recording_carry:
                return {'generation': 1, 'speakers': {}}
        if fn is lifecycle.create_in_progress_conversation:
            await asyncio.sleep(2.2)
        return await call(fn, *args, **kwargs)

    host.persistence.call = slow
    await controller._rotate_recording(current)
    assert sealed == [current] and host.state.current_conversation_id == written[0]['id']
    assert written[0]['external_data']['calendar_meeting_context']['calendar_event_id'] == 'event'
    assert written[0]['manual_speaker_assignments']['generation'] == 1


@pytest.mark.parametrize('arrived', ['nothing', 'audio', 'adoption', 'retry', 'new_token', 'same_id'])
async def test_losing_split_retires_only_its_unused_successor(monkeypatch, arrived):
    delete = lifecycle.delete_empty_recording_conversation
    controller, current, sealed, _, written, harness = await timeout_split(monkeypatch)
    real_delete(monkeypatch, delete)
    monkeypatch.setattr(recording_sessions, 'stop_quiet_check_for_conversation', lambda *a, **kw: None)
    monkeypatch.setenv('LISTEN_BATCH_RECONNECT_ENABLED', 'true')
    monkeypatch.setenv('LISTEN_QUIET_FINALIZATION_ENABLED', 'true')
    host = controller.host
    db = harness.store
    root = db.rows[('users', 'u', 'recording_sessions', 'original')]
    winner = dict(conversation_id='winner', recording_session_id='winner-session')
    root['live_continuation'] = winner.copy()
    harness.pointer = 'winner'
    winner_key = ('users', 'u', 'conversations', 'winner')
    original = harness.row('winner')
    db.rows[winner_key] = deepcopy(original)
    call = host.persistence.call
    attempts = []

    async def persist(fn, *args, **kwargs):
        if fn is listen.supersede_live_continuation:
            attempts.append(kwargs['proposed'])
            if arrived == 'retry' and len(attempts) == 1:
                raise TimeoutError
            cid = kwargs['proposed']['conversation_id']
            row = db.rows[('users', 'u', 'conversations', cid)]
            if arrived == 'same_id':
                winner['conversation_id'] = cid
                root['live_continuation'] = winner.copy()
                return 'other_owner'
            if arrived == 'new_token':
                row[listen_reconnect.FIELD]['token'] = 'winner'
                row['server_batch_audio_closed'] = True
            if arrived == 'audio':
                assert server_batch_audio.note_server_batch_audio_received(
                    'u', cid, producer_token=controller.batch_producer_token(cid), firestore_client=db
                )
            if arrived == 'adoption':
                row['external_data']['recording_session_id'] = 'adopted'
        if fn in (server_batch_audio.close_server_batch_audio, delete):
            if fn is delete:
                assert kwargs['creator_only'] is True
            return fn(*args, **kwargs, firestore_client=db)
        return await call(fn, *args, **kwargs)

    host.persistence.call = persist
    await controller.lifecycle_loop()
    await finish_cleanup()
    # The socket stays: closing it would send the phone back to the original row, which splits and loses again.
    assert host.state.active and not hasattr(host.state, 'close_code')
    assert host.state.current_conversation_id == current and not sealed
    assert controller._rotation_retry_at > controller.clock()
    assert len(written) == 1 and len(attempts) == (2 if arrived == 'retry' else 1)
    assert root['live_continuation'] == winner and harness.pointer == 'winner'
    assert db.rows[winner_key] == original
    key = ('users', 'u', 'conversations', written[0]['id'])
    if arrived == 'new_token':
        assert db.rows[key][listen_reconnect.FIELD]['token'] == 'winner'
    elif arrived in ('audio', 'adoption', 'same_id'):
        assert not db.rows[key].get('server_batch_audio_closed')
    else:
        assert key not in db.rows


@pytest.mark.parametrize(
    'stage',
    [
        'binding',
        'calendar',
        'ingest',
        'donor',
        'carry',
        'claim',
        'arm',
        'pointer',
        'retry',
        'readback',
        'uncertain',
        'close',
    ],
)
async def test_cancel_split_during_admission_or_publication(monkeypatch, stage):
    controller, current, _, _, written, harness = await timeout_split(monkeypatch)
    controller._batch_producer_tokens[current] = 'holder'
    host = controller.host
    host.receiver = SimpleNamespace(speaker_provider_epoch=SimpleNamespace(current_scope='scope'))
    blocked, release = asyncio.Event(), asyncio.Event()
    call = host.persistence.call

    harness.meetings = [dict(id='meeting', calendar_event_id='event', start_time=harness.now, duration_minutes=5)]
    writes = 0

    async def pause(name):
        if name == stage:
            blocked.set()
            await release.wait()

    async def persist(fn, *args, **kwargs):
        nonlocal writes
        if fn is lifecycle.open_live_recording_session:
            await pause('binding')
        if fn is listen.ingest_context:
            await pause('ingest')
            return
        if fn is listen.calendar_db.get_meetings_in_time_range:
            await pause('calendar')
        if fn is conversations.get_conversation:
            await pause('donor')
        if fn is listen.recording_carry:
            await pause('carry')
            return {}
        if fn is listen.supersede_live_continuation:
            writes += 1
            if stage == 'uncertain' or (stage == 'retry' and writes == 1):
                raise TimeoutError
            await pause('pointer' if writes == 1 else 'retry')
            return 'other_owner'
        if fn is listen.read_live_continuation_pointer:
            await pause('uncertain' if writes == 2 else 'readback')
        if fn is server_batch_audio.close_server_batch_audio:
            await pause('close')
        return await call(fn, *args, **kwargs)

    async def claim_successor(*args):
        await pause('claim')
        return True

    host.persistence.call = persist
    controller._claim_batch_producer = claim_successor
    controller._persist_policy_and_arm_quiet_check = lambda cid: pause('arm')
    task = asyncio.create_task(controller._rotate_recording(current))
    try:
        await asyncio.wait_for(blocked.wait(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        release.set()
        await finish_cleanup()
    assert host.state.current_conversation_id == current
    assert harness.deleted == ([] if stage in ('pointer', 'retry', 'uncertain') else [row['id'] for row in written])


@pytest.mark.parametrize('error', [ValueError(), WebSocketException(code=1013, reason='taken')])
async def test_failed_split_names_its_first_error_and_the_slow_step(monkeypatch, caplog, error):
    controller, current, _, _, written, _ = await timeout_split(monkeypatch)
    controller._batch_producer_tokens[current] = 'holder'
    call = controller.host.persistence.call

    async def persist(fn, *args, **kwargs):
        if fn is lifecycle.open_live_recording_session:
            await asyncio.sleep(0.1)
            raise error
        return await call(fn, *args, **kwargs)

    controller.host.persistence.call = persist
    if isinstance(error, WebSocketException):  # Lost ownership still closes the socket, not a retry.
        with pytest.raises(WebSocketException):
            await controller._rotate_recording(current)
    else:
        await controller._rotate_recording(current)
    assert f'outcome=create_failed type={type(error).__name__} seconds=' in caplog.text
    assert controller._split_seconds['binding'] >= 0.1 and not written
    assert controller.host.state.current_conversation_id == current
