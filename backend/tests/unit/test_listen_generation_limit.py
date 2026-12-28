"""Exercise the listen create and batch reservation together, with synthetic storage."""

from collections import Counter
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from config import server_batch
from config.batch_live_preview import capture_snapshot
from database import conversations, redis_db, server_batch_audio
from routers.listen import conversations as listen, generation_cleanup
from tests.unit.test_listen_v3_rotation_continuation import _connect, _harness
from tests.unit.test_audio_durable_outbox import remote, host as archive_host  # noqa: F401
from utils.batch_pipeline.live import register_recording
from utils.other import live_audio_archive
from utils.conversations import lifecycle
from utils.conversations.v3 import triggers


async def setup_rotation(monkeypatch, *, requested='en', resolved='en', stored='en', preview=True):
    harness = _harness(monkeypatch)
    controller, sealed = _connect(harness)
    await controller.prepare()
    host = controller.host
    current = host.state.current_conversation_id
    host.request.local_preview = True
    host.request.language = requested
    host.request.websocket = SimpleNamespace(
        close=AsyncMock(), query_params={} if requested is None else {'language': requested}
    )
    host.language = resolved
    host.private_cloud_sync_enabled = host.pusher_enabled = True
    host.server_batch_only = host.server_batch_initialized = True
    row = harness.rows[current]
    row.update(
        language=stored,
        private_cloud_sync_enabled=True,
        data_protection_level='standard',
        record_lane_owner='batch_live_v1',
    )
    row['external_data'][server_batch.MARKER] = True
    if preview:
        row['external_data'][server_batch.PREVIEW_CUSTODY_MARKER] = True
    host.batch_record_capture = capture_snapshot(row)
    harness.store.rows[('users', 'u', 'conversations', current)] = row
    for key in ('SERVER_BATCH_ONLY_ENABLED', 'AUDIO_DURABLE_OUTBOX_ENABLED'):
        monkeypatch.setenv(key, 'true')
    for key in ('SERVER_BATCH_ONLY_MOBILE_PERCENT', 'SERVER_BATCH_ONLY_AUTO_LANGUAGE_PERCENT'):
        monkeypatch.setenv(key, '100')
    monkeypatch.setenv('HOSTED_PUSHER_API_URL', 'http://pusher.invalid')
    monkeypatch.setenv('LISTEN_BATCH_RECONNECT_ENABLED', 'false')
    monkeypatch.setattr(redis_db, 'get_user_data_protection_level', lambda uid: 'standard')
    monkeypatch.setattr(triggers, 'conversations_v3_enabled', lambda uid: True)
    calls = Counter()
    written = []

    def persist(uid, data):
        written.append(deepcopy(data))
        harness.rows[data['id']] = data
        harness.store.rows[('users', uid, 'conversations', data['id'])] = data

    monkeypatch.setattr(conversations, 'upsert_conversation_with_lifecycle', persist)
    original = host.persistence.call

    async def call(fn, *args, **kwargs):
        calls[fn.__name__] += 1
        if fn is lifecycle.create_in_progress_conversation:
            return fn(*args, **kwargs)
        if fn is server_batch_audio.close_server_batch_audio:
            return True
        if fn is lifecycle.delete_empty_recording_conversation:
            return harness.delete_empty(*args)
        return await original(fn, *args, **kwargs)

    host.persistence.call = call
    return controller, current, sealed, calls, written, harness


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'requested,resolved,stored',
    [
        ('en', 'en', 'en'),  # missing learned profile
        ('en', 'es', 'en'),  # resolved language changed
        ('en-US', 'en', 'en-US'),  # preserve exact stored language
        ('auto', 'en', 'multi'),  # resolved speech language is not a declaration
        ('multi', 'multi', 'multi'),  # auto without a learned profile
        (None, 'en', 'multi'),  # FastAPI default, no language on the wire
    ],
)
async def test_preview_successor_preserves_custody(monkeypatch, requested, resolved, stored):
    controller, current, sealed, calls, written, _ = await setup_rotation(
        monkeypatch, requested=requested, resolved=resolved, stored=stored
    )
    host = controller.host
    await controller._rotate_recording(current)
    assert len(written) == 1, calls
    assert sealed == [current]
    successor = written[0]
    assert server_batch.capture_compatible(host, successor)
    assert server_batch.owned(successor)
    assert successor['external_data'][server_batch.PREVIEW_CUSTODY_MARKER]
    assert successor['language'] == stored
    assert successor['private_cloud_sync_enabled'] is True
    assert successor['data_protection_level'] == 'standard'
    assert host.state.current_conversation_id == successor['id']


@pytest.mark.asyncio
async def test_preview_admission_is_independent_of_new_batch_selection(monkeypatch):
    controller, current, sealed, _, written, _ = await setup_rotation(
        monkeypatch, requested='auto', resolved='en', stored='multi'
    )
    controller.host.request.local_preview = False
    monkeypatch.setenv('SERVER_BATCH_ONLY_MOBILE_PERCENT', '0')
    monkeypatch.setenv('SERVER_BATCH_ONLY_AUTO_LANGUAGE_PERCENT', '0')
    await controller._rotate_recording(current)
    assert sealed == [current]
    assert written[0]['external_data'][server_batch.PREVIEW_CUSTODY_MARKER]
    assert written[0]['language'] == 'multi'


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['sync_off', 'private', 'language', 'custom', 'unmarked', 'unsupported'])
async def test_lookup_permission_cannot_override_current_policy(monkeypatch, change):
    controller, current, sealed, _, written, _ = await setup_rotation(monkeypatch, preview=change != 'unmarked')
    host = controller.host
    if change == 'sync_off':
        host.private_cloud_sync_enabled = False
    if change == 'private':
        monkeypatch.setattr(redis_db, 'get_user_data_protection_level', lambda uid: 'private')
    if change == 'language':
        host.request.language = 'fr'
    if change == 'unsupported':
        host.request.language = 'ja'
    if change == 'custom':
        host.use_custom_stt = True
    await controller._rotate_recording(current)
    assert not sealed and len(written) == 1
    assert not server_batch.owned(written[0])
    assert server_batch.PREVIEW_CUSTODY_MARKER not in written[0]['external_data']
    assert written[0]['private_cloud_sync_enabled'] == host.private_cloud_sync_enabled
    assert host.state.current_conversation_id == current
    host.request.websocket.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_ordinary_batch_stays_ordinary(monkeypatch):
    controller, current, sealed, _, written, _ = await setup_rotation(monkeypatch, preview=False)
    controller.host.language_profile = SimpleNamespace(primary='en', expected=('en',))
    await controller._rotate_recording(current)
    assert sealed == [current] and server_batch.owned(written[0])
    assert server_batch.PREVIEW_CUSTODY_MARKER not in written[0]['external_data']


@pytest.mark.asyncio
async def test_attempt_limit_restores_binding_and_audio(remote, monkeypatch):  # noqa: F811
    controller, current, sealed, calls, written, harness = await setup_rotation(monkeypatch)
    host = controller.host
    session = host.recording_session_id
    before = dict(host.recording_session_ids_by_conversation)
    prior = host.batch_record_capture
    outcomes = []
    monkeypatch.setattr(listen, 'record_rotation', outcomes.append)
    monkeypatch.setattr(generation_cleanup, 'record_rotation', outcomes.append)
    monkeypatch.setattr(listen, 'server_batch_capture_compatible', lambda *_: False)
    audio = archive_host()
    host.request.client_device_context = audio.request.client_device_context
    host.request.codec = audio.request.codec
    host.request.sample_rate = audio.request.sample_rate
    host.request.websocket.headers = {}
    host.request.websocket.query_params.update(audio.request.websocket.query_params)
    host.spawn = audio.spawn
    host.conversations = controller
    archive = live_audio_archive.LiveAudioArchive(host)
    host.receiver = SimpleNamespace(raw_archive=archive)
    for name in ('note_server_batch_audio', 'note_server_batch_audio_received'):
        fn = getattr(server_batch_audio, name)
        monkeypatch.setattr(
            live_audio_archive, name, lambda *args, _fn=fn, **kw: _fn(*args, firestore_client=harness.store, **kw)
        )
    await controller._rotate_recording(current)
    assert len(written) == calls['open_live_recording_session'] == 3
    assert len(harness.deleted) == 3
    assert outcomes == ['attempt_limit', 'create_failed']
    assert host.state.active and not sealed and host.state.current_conversation_id == current
    assert host.recording_session_id == session and host.batch_record_capture == prior
    assert host.recording_session_ids_by_conversation == before
    assert harness.pointer == current
    assert controller._rotation_retry_at == harness.now + timedelta(seconds=60)
    packet = bytes(320)
    await archive.append(packet, host.state.current_conversation_id, 1000, 160, decoded=packet)
    await archive.close()
    row = harness.store.rows[('users', 'u', 'conversations', current)]
    assert row['server_batch_audio_start'] == 1000 and row['server_batch_audio_end'] == 1000.01
    assert not archive.uncommitted


@pytest.mark.asyncio
async def test_repeated_binding_refusal_is_also_bounded(monkeypatch):
    controller, current, sealed, _, written, _ = await setup_rotation(monkeypatch)
    call = controller.host.persistence.call
    sessions = []

    async def refuse(fn, *args, **kwargs):
        if fn is lifecycle.open_live_recording_session:
            sessions.append(args[1])
            return {'requires_rollover': True}
        return await call(fn, *args, **kwargs)

    controller.host.persistence.call = refuse
    await controller._rotate_recording(current)
    assert len(sessions) == len(set(sessions)) == 3
    assert not sealed and not written and controller._rotation_retry_at


@pytest.mark.asyncio
@pytest.mark.parametrize('closed', [False, True])
async def test_stale_empty_successor_is_hidden_but_active_reconnect_cannot_delete_it(monkeypatch, closed):
    controller, current, _, _, written, harness = await setup_rotation(monkeypatch)
    await controller._rotate_recording(current)
    orphan = written[0]
    orphan['server_batch_audio_closed'] = closed
    cid = orphan['id']
    harness.rows[cid] = orphan
    reconnect = harness.connect()
    reconnect.host.state.current_conversation_id = 'different'
    reconnect.schedule_finalization = AsyncMock()
    real_call = reconnect.host.persistence.call
    outcomes = []
    monkeypatch.setattr(listen, 'record_stale_recovery_outcome', outcomes.append)

    async def stale_page(fn, *args, **kwargs):
        if fn is listen.get_stale_recovery_page:
            return [{'id': cid}]
        return await real_call(fn, *args, **kwargs)

    reconnect.host.persistence.call = stale_page
    await reconnect.recover_stale_in_progress()
    assert outcomes == ['not_admitted']
    reconnect.schedule_finalization.assert_not_awaited()
    assert cid in harness.rows and not harness.deleted
    assert not conversations.is_visible_conversation(orphan)
    assert not register_recording('u', orphan)


@pytest.mark.asyncio
async def test_bound_session_without_a_committed_row_also_reports_kept(monkeypatch):
    controller, current, sealed, calls, written, harness = await setup_rotation(monkeypatch)
    outcomes = []
    monkeypatch.setattr(listen, 'record_rotation', outcomes.append)
    monkeypatch.setattr(generation_cleanup, 'record_rotation', outcomes.append)

    def fail_before_commit(uid, data):
        raise RecursionError

    monkeypatch.setattr(conversations, 'upsert_conversation_with_lifecycle', fail_before_commit)
    before = set(harness.rows)
    await controller._rotate_recording(current)
    assert calls['open_live_recording_session'] == 1
    assert outcomes == ['successor_kept', 'create_failed']
    assert set(harness.rows) == before and not written and not sealed


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['sync_off', 'language'])
async def test_policy_change_during_write_rechecks_before_switching(monkeypatch, change):
    controller, current, sealed, _, written, harness = await setup_rotation(monkeypatch)
    host = controller.host
    save = conversations.upsert_conversation_with_lifecycle

    def change_while_saving(uid, data):
        save(uid, data)
        if change == 'sync_off':
            host.private_cloud_sync_enabled = False
        else:
            host.request.language = 'fr'

    monkeypatch.setattr(conversations, 'upsert_conversation_with_lifecycle', change_while_saving)
    await controller._rotate_recording(current)
    assert not sealed and host.state.current_conversation_id == current
    assert len(written) == len(harness.deleted) == 2
    assert server_batch.owned(written[0]) and not server_batch.owned(written[1])
    host.request.websocket.close.assert_awaited_once()
