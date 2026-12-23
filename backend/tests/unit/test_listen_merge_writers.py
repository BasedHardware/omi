"""Manual merge versus active Listen writers. Only synthetic Firestore and storage clients."""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from google.api_core.exceptions import ServiceUnavailable

from database import _client, conversation_tombstones, go_conversation_purge, raw_live_route_writes, raw_live_routes
from database import conversation_merge_jobs as jobs, listen_audio_writers as writers, recording_sessions
from database.conversation_merge_policy import UploadPending
from database.record_audio import fence_record_audio_removal
from routers.listen.conversations import _LifecyclePlan
from tests.unit.fixtures.listen_merge import SOURCES, attempt as attempt
from tests.unit.test_audio_durable_outbox import remote  # noqa: F401
from tests.unit.test_listen_process_pending_shutdown import _CreateConversationController, _CreateConversationHost
from tests.unit.test_live_audio_hold import (
    Account,
    gate_down,
    gate_up,
    host,
    quick as quick,
    settled,
    speak,
    stalled as stalled,
    until,
)  # noqa: F401
from tests.unit.test_raw_live_receipt_recovery import CID, UID, _route, world  # noqa: F401
from utils.conversations import merge_conversations_job as coordinator
from utils.other import live_audio_hold, storage
from utils.other.live_audio_archive import LiveAudioArchive
from utils.transcribe_decisions import ConversationLifecycleAction

LEGACY_GUARD = 'LISTEN_MERGE_LEGACY_GUARD_ENABLED'


@pytest.fixture
def recording(world, monkeypatch):
    db = world.db
    world.rows = db.rows
    conversations = db.collection('users').document(UID).collection('conversations')
    world.ref = conversations.document(CID)
    monkeypatch.setenv(LEGACY_GUARD, 'false')
    monkeypatch.setattr(_client, 'get_data_plane_firestore_client', lambda: db)
    monkeypatch.setattr(storage, 'uses_real_gcs_bucket', lambda bucket: False)
    for module in (writers, jobs):
        monkeypatch.setattr(module, 'get_firestore_client', lambda: db)
    monkeypatch.setattr(conversation_tombstones, 'db', db)
    monkeypatch.setattr(
        conversation_tombstones, 'is_deleted', lambda uid, cid: ('users', uid, 'deleted_conversations', cid) in db.rows
    )
    now = datetime.now(timezone.utc)
    for cid in SOURCES:
        conversations.document(cid).create(
            dict(
                id=cid,
                created_at=now,
                started_at=now,
                finished_at=now,
                language='en',
                source='omi',
                transcript_segments=[],
                status='in_progress',
            )
        )
    recording_sessions.create_or_get_recording_session(UID, 'session', CID, firestore_client=db)
    world.source = db.rows[world.ref.path]

    def admit():
        for cid in SOURCES:
            db.rows[conversations.document(cid).path]['status'] = 'completed'
        event = recording_sessions.record_lifecycle_event(UID, 'session', CID, 'completed', firestore_client=db)
        assert event['accepted']
        return jobs.admit(UID, SOURCES, False)

    world.admit = admit
    return world


@pytest.mark.parametrize('fault', ['gate', 'private', 'regional', 'regional_old'])
@pytest.mark.asyncio
async def test_merge_preserves_sources_until_retry_commits(recording, attempt, monkeypatch, fault):
    # Pause between attempts. For the gate case let merge race after the gate reopens.
    monkeypatch.setattr(live_audio_hold, 'RETRY_FIRST_SECONDS', 20)
    monkeypatch.setattr(live_audio_hold, 'RETRY_MAX_SECONDS', 20)
    monkeypatch.setenv('AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT', '0' if fault == 'private' else '100')
    calls = []
    reserve = raw_live_route_writes.reserve

    def count_reservation(*args):
        calls.append(True)
        return reserve(*args)

    def offline(*args, **kwargs):
        raise ServiceUnavailable('offline')

    monkeypatch.setattr(raw_live_route_writes, 'reserve', count_reservation)
    archive = LiveAudioArchive(host())
    account = Account()
    assert await archive.resume_writer(CID)
    if fault == 'gate':
        gate_up(recording, UID)
    try:
        with monkeypatch.context() as patch:
            if fault != 'gate':
                patch.setattr(storage, 'archive_capture_bytes', offline)
            await speak(archive, 0, 1, CID)
            await archive.leave()
        assert calls and archive.failed and archive.uncommitted
        if fault == 'gate':
            assert not any('raw_live_routes' in key for key in recording.rows)
            gate_down(recording, UID)
        elif fault == 'private':
            assert _route(recording)['bucket'] == recording.private.name and 'pending_for' not in _route(recording)
        else:
            assert _route(recording)['pending_for'] == CID
            if fault == 'regional_old':
                query = raw_live_routes.committed_and_pending_routes
                old = datetime.now(timezone.utc) - timedelta(hours=2)
                monkeypatch.setattr(
                    raw_live_routes,
                    'committed_and_pending_routes',
                    lambda *a, **kw: [dict(row, reserved_at=old) for row in query(*a, **kw)],
                )
        job = recording.admit()
        assert attempt(job) == 'wait'
        assert archive.uncommitted
    finally:
        if fault == 'gate':
            gate_down(recording, UID)
        archive._retry_now.set()
        await settled(archive)
    assert account.delta() == {'received': 1, 'committed': 1}
    await until(lambda: not recording.source[writers.WRITERS])
    assert attempt(job) == 'merged'


@pytest.mark.asyncio
@pytest.mark.parametrize('decode_failure', [False, True])
async def test_rollover_drains_old_writer_while_successor_keeps_recording(recording, attempt, stalled, decode_failure):
    h = _CreateConversationHost()
    h.request.uid = UID
    h.request.onboarding_mode = False
    h.private_cloud_sync_enabled = True
    h.state.current_conversation_id = CID
    h.transcripts = SimpleNamespace(flush_speaker_assignments=AsyncMock())
    archive = LiveAudioArchive(host())
    h.receiver = SimpleNamespace(raw_archive=archive)
    controller = _CreateConversationController(h)
    controller.process_conversation = AsyncMock(return_value=True)
    assert await archive.resume_writer(CID)
    await speak(archive, 0, 1, CID)

    if decode_failure:
        await controller.rollover_after_transcript_decode_failure()
    else:
        plan = _LifecyclePlan(ConversationLifecycleAction.process_and_create_new, recording.source)
        assert await controller._lifecycle_act(CID, plan)
    await until(lambda: stalled.running == 1)
    controller.process_conversation.assert_awaited_once_with(CID)
    successor = h.state.current_conversation_id
    assert successor != CID
    payload = next(args[1] for name, args, _ in h.calls if name == 'create_in_progress_conversation')
    successor_ref = recording.ref.parent.document(successor)
    successor_ref.create(payload)
    # A frame bound just before the rollover must join the successor, never the retired pack.
    await speak(archive, 1, 1, CID)
    assert archive.packs[0].conversation_id == successor
    job = recording.admit()
    assert attempt(job) == 'wait'
    gate_up(recording, UID)
    try:
        stalled.release.set()
        await until(lambda: archive.failed)
        assert archive.uncommitted and recording.source[writers.WRITERS]
        assert attempt(job) == 'wait'
    finally:
        gate_down(recording, UID)
        archive._retry_now.set()
    await until(lambda: not recording.source[writers.WRITERS])
    assert attempt(job) == 'merged'
    assert successor_ref.get().to_dict()[writers.WRITERS]
    assert archive.packs[0].conversation_id == successor
    await archive.leave()
    await live_audio_hold.drain_held_audio()
    assert not successor_ref.get().to_dict()[writers.WRITERS]


@pytest.mark.asyncio
@pytest.mark.parametrize('with_pack', [False, True])
async def test_shutdown_drains_settlements_including_those_started_by_the_last_pack(recording, with_pack):
    archive = LiveAudioArchive(host())
    assert await archive.resume_writer(CID)
    if with_pack:
        await speak(archive, 0, 1, CID)
    archive.hand_over()
    assert recording.source[writers.WRITERS]
    await live_audio_hold.drain_held_audio()
    assert not recording.source[writers.WRITERS]
    assert archive.audio.committed == (16000 if with_pack else 0)


@pytest.mark.asyncio
async def test_startup_failure_releases_only_this_socket(recording):
    archive = LiveAudioArchive(host())
    recording.source.update(writers.initial('prior'))
    assert await archive.resume_writer(CID)
    assert await archive.resume_writer(CID)
    assert recording.source[writers.REVISION] == 2
    archive.finish_idle_writers()
    await until(lambda: list(recording.source[writers.WRITERS]) == ['prior'])


@pytest.mark.asyncio
async def test_independent_reconnects_and_claim(recording):
    first, second = LiveAudioArchive(host()), LiveAudioArchive(host())
    first.seed_writer(recording.source)
    assert await second.resume_writer(CID)
    assert len(recording.source[writers.WRITERS]) == 2
    job = recording.admit()
    assert not await LiveAudioArchive(host()).resume_writer(CID)
    assert not writers.register(UID, 'other', 'late')
    await second.leave()
    await until(lambda: len(recording.source[writers.WRITERS]) == 1)
    assert jobs.claim(job['job_id'])
    with pytest.raises(UploadPending):
        jobs.renew(job['job_id'], 1, phase='target_started')
    await first.leave()
    await until(lambda: not recording.source[writers.WRITERS])
    assert jobs.renew(job['job_id'], 1, phase='target_started')


@pytest.mark.asyncio
async def test_cancellation_waits_for_storage_thread(recording, stalled, quick):
    quick(HOLD_SECONDS=0.2, SETTLE_WAIT_SECONDS=0.02)
    archive = LiveAudioArchive(host())
    assert await archive.resume_writer(CID)
    await speak(archive, 0, 1, CID)
    await archive.leave()
    await until(lambda: stalled.running == 1)
    await settled(archive)
    quick(DRAIN_SECONDS_AFTER_SIGTERM=0, DRAIN_FLOOR_SECONDS=0.01, WRITER_DRAIN_FLOOR_SECONDS=0.01)
    await asyncio.wait_for(live_audio_hold.drain_held_audio(), timeout=1)
    assert stalled.running == 1
    assert not archive.uncommitted and recording.source[writers.WRITERS]
    job = recording.admit()
    assert jobs.claim(job['job_id'])
    with pytest.raises(UploadPending):
        jobs.renew(job['job_id'], 1, phase='target_started')
    stalled.release.set()
    await until(lambda: not recording.source[writers.WRITERS])
    assert stalled.running == 0 and jobs.renew(job['job_id'], 1, phase='target_started')


def test_rollout_and_crash_uncertainty(recording, monkeypatch):
    monkeypatch.delenv(LEGACY_GUARD)
    assert recording.admit() is None
    recording.source.update(writers.initial('orphan'))
    assert recording.admit() is None
    monkeypatch.setenv(LEGACY_GUARD, 'false')
    monkeypatch.setattr(writers, '_process', lambda pid: 'replacement')
    writers.settle(UID, CID, 'orphan')
    assert 'orphan' in recording.source[writers.WRITERS]
    job = recording.admit()
    assert jobs.claim(job['job_id'])
    with pytest.raises(UploadPending):
        jobs.renew(job['job_id'], 1, phase='target_started')


def test_atomic_deletion_rejects_changed_revision_or_claim(recording):
    job = recording.admit()
    assert jobs.claim(job['job_id'])
    assert jobs.renew(job['job_id'], 1, phase='target_started')
    db = recording.db
    db.rows[(jobs.COLLECTION, job['job_id'])]['phase'] = 'source_cleanup'
    target = job['merge_target_id']
    recording.source['transcript_corrections_moved_to'] = target
    claim = jobs.CleanupClaim(job['job_id'], 1, target)
    assert not fence_record_audio_removal(UID, CID, firestore_client=db, merge_claim=claim)
    recording.source.update({writers.WRITERS: {}, writers.REVISION: 2})
    with pytest.raises(RuntimeError, match='claim changed'):
        go_conversation_purge.delete_document(db, recording.ref, UID, CID, target, merge_claim=claim)
    recording.source.pop(writers.WRITERS)
    recording.source.pop(writers.REVISION)
    recording.source['merge_job_id'] = 'different'
    with pytest.raises(RuntimeError, match='claim changed'):
        fence_record_audio_removal(UID, CID, firestore_client=db, merge_claim=claim)
    assert recording.ref.get().exists


@pytest.mark.parametrize('hours', [0, 2])
def test_pending_route_alone_blocks_even_after_switch_rollback(recording, monkeypatch, hours):
    monkeypatch.setenv('RAW_LIVE_RECEIPT_RECOVERY_ENABLED', 'false')
    route = {'path': 'pending', 'reserved_at': datetime.now(timezone.utc) - timedelta(hours=hours)}
    monkeypatch.setattr(raw_live_routes, 'committed_and_pending_routes', lambda *a, **kw: [route])
    with pytest.raises(UploadPending):
        coordinator.regional_pack_paths(UID, CID, before_copy=True)
    with monkeypatch.context() as rollback:
        rollback.delenv('BUCKET_AUDIO_CANONICAL_REGIONAL', raising=False)
        with pytest.raises(UploadPending):
            coordinator.regional_pack_paths(UID, CID, before_copy=True)
    route['receipt'] = {'path': 'pending'}
    assert coordinator.regional_pack_paths(UID, CID, before_copy=True) == {'pending'}


@pytest.mark.asyncio
async def test_uncertain_resume_uses_new_recording_and_leaves_old_token(recording, monkeypatch):
    def ambiguous(uid, cid, token):
        recording.source.update(writers.initial(token))
        raise ServiceUnavailable('commit response lost')

    monkeypatch.setattr(writers, 'register', ambiguous)
    archive = LiveAudioArchive(host())
    assert not await archive.resume_writer(CID)
    archive.seed_writer(recording.rows[recording.ref.parent.document('other').path])
    await speak(archive, 0, 1, 'other')
    await archive.leave()
    await settled(archive)
    await until(lambda: not recording.rows[recording.ref.parent.document('other').path][writers.WRITERS])
    assert archive.audio.committed == 16000
    job = recording.admit()
    assert jobs.claim(job['job_id'])
    with pytest.raises(UploadPending):
        jobs.renew(job['job_id'], 1, phase='target_started')
