"""Manual merge versus active Listen writers. Only synthetic Firestore and storage clients."""

from datetime import datetime, timedelta, timezone

import pytest
from google.api_core.exceptions import ServiceUnavailable

from database import _client, conversation_tombstones, go_conversation_purge, raw_live_route_writes, raw_live_routes
from database import conversation_merge_jobs as jobs, listen_audio_writers as writers, recording_sessions
from database.conversation_merge_policy import UploadPending
from database.record_audio import fence_record_audio_removal
from models.audio_file import AudioFile
from tests.unit.fixtures.single_pcm_world import CountingBlob
from tests.unit.test_audio_durable_outbox import Blob, remote  # noqa: F401
from tests.unit.test_live_audio_hold import (
    Account,
    gate_down,
    gate_up,
    host,
    settled,
    speak,
    stalled as stalled,
    until,
)  # noqa: F401
from tests.unit.test_raw_live_receipt_recovery import CID, UID, _route, world  # noqa: F401
from utils import notification_dispatch
from utils.conversations import merge_conversations as merge, merge_conversations_job as coordinator
from utils.other import live_audio_hold, storage
from utils.other.live_audio_archive import LiveAudioArchive

SOURCES = [CID, 'other']
COVERAGE = 'LISTEN_AUDIO_WRITER_COVERAGE_VERIFIED'


@pytest.fixture
def recording(world, monkeypatch):
    db = world.db
    world.rows = db.rows
    conversations = db.collection('users').document(UID).collection('conversations')
    world.ref = conversations.document(CID)
    monkeypatch.setenv(COVERAGE, 'true')
    monkeypatch.setattr(_client, 'get_data_plane_firestore_client', lambda: db)
    monkeypatch.setattr(writers, 'get_firestore_client', lambda: db)
    monkeypatch.setattr(jobs, 'get_firestore_client', lambda: db)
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


@pytest.fixture
def attempt(recording, monkeypatch):
    db = recording.db
    monkeypatch.setattr(Blob, 'open', CountingBlob.open, raising=False)
    monkeypatch.setattr(Blob, '_stored', lambda blob: None, raising=False)
    conversations = recording.ref.parent
    monkeypatch.setattr(merge, '_get_storage_client', lambda: recording.private.client)
    monkeypatch.setattr(merge, 'private_cloud_sync_bucket', recording.private.name)
    monkeypatch.setattr(merge, 'firestore_db', db)
    monkeypatch.setattr(
        merge.conversations_db, 'get_conversation', lambda uid, cid: conversations.document(cid).get().to_dict()
    )
    monkeypatch.setattr(merge, '_collect_all_photos', lambda *args: [])
    monkeypatch.setattr(merge, 'is_audio_merge_dispatch_enabled', lambda: False)
    monkeypatch.setattr(merge, 'canonical_intake_is_fenced', lambda: False)
    monkeypatch.setattr(merge.lifecycle_service, 'complete', lambda *args: None)
    monkeypatch.setattr(
        merge.lifecycle_service,
        'create_processing_conversation',
        lambda uid, row: conversations.document(row['id']).create(row),
    )
    monkeypatch.setattr(notification_dispatch, 'dispatch_merge_completed', lambda *args: None)
    monkeypatch.setattr(
        merge.conversations_db,
        'create_audio_files_from_chunks',
        lambda uid, cid: [AudioFile(id='file', uid=uid, conversation_id=cid, chunk_timestamps=[1000], duration=1)],
    )
    monkeypatch.setattr(storage, 'uses_real_gcs_bucket', lambda bucket: False)

    def remove(uid, cid, *, merged_into, merge_claim, **kwargs):
        # Keep the real audio and document fences without purging any objects.
        assert not fence_record_audio_removal(uid, cid, firestore_client=db, merge_claim=merge_claim)
        go_conversation_purge.delete_document(
            db, conversations.document(cid), uid, cid, merged_into, merge_claim=merge_claim
        )

    monkeypatch.setattr(merge, '_delete_conversation_and_related_data', remove)
    # The reused route fixture knows only the first source.
    for name in ('committed_receipts', 'committed_and_pending_routes'):
        lookup = getattr(raw_live_routes, name)
        monkeypatch.setattr(
            raw_live_routes, name, lambda uid, cid, lookup=lookup, **kw: lookup(uid, cid, **kw) if cid == CID else []
        )

    def run(job):
        claimed = jobs.claim(job['job_id'])
        target = job['merge_target_id']
        try:
            result = merge.perform_merge_async(
                UID,
                SOURCES,
                reprocess=False,
                merge_job_id=job['job_id'],
                merge_lease_epoch=claimed['lease_epoch'],
                merge_target_id=target,
            )
        except UploadPending:
            assert all(conversations.document(cid).get().exists for cid in SOURCES)
            assert not conversations.document(target).get().exists
            assert jobs.wait_for_audio(
                job['job_id'], claimed['lease_epoch'], delay=coordinator.AUDIO_WAIT_STEP, limit=coordinator.AUDIO_WAIT
            )
            return 'wait'
        assert result and all(not conversations.document(cid).get().exists for cid in SOURCES)
        assert conversations.document(target).get().to_dict()['audio_files']
        assert storage.list_audio_chunks(UID, target)
        return 'merged'

    return run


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
async def test_cancellation_waits_for_storage_thread(recording, stalled, monkeypatch):
    monkeypatch.setattr(live_audio_hold, 'HOLD_SECONDS', 0.2)
    monkeypatch.setattr(live_audio_hold, 'SETTLE_WAIT_SECONDS', 0.02)
    archive = LiveAudioArchive(host())
    assert await archive.resume_writer(CID)
    await speak(archive, 0, 1, CID)
    await archive.leave()
    await until(lambda: stalled.running == 1)
    await settled(archive)
    assert not archive.uncommitted and recording.source[writers.WRITERS]
    job = recording.admit()
    assert jobs.claim(job['job_id'])
    with pytest.raises(UploadPending):
        jobs.renew(job['job_id'], 1, phase='target_started')
    stalled.release.set()
    await until(lambda: not recording.source[writers.WRITERS])
    assert stalled.running == 0 and jobs.renew(job['job_id'], 1, phase='target_started')


def test_rollout_and_crash_uncertainty(recording, monkeypatch):
    monkeypatch.delenv(COVERAGE)
    assert recording.admit() is None
    recording.source.update(writers.initial('orphan'))
    assert recording.admit() is None
    monkeypatch.setenv(COVERAGE, 'true')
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
