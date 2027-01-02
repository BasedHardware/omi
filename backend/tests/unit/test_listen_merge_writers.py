"""Manual merge versus active Listen writers. Only synthetic Firestore and storage clients."""

import asyncio
import logging
import threading
from contextlib import ExitStack, nullcontext
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from google.api_core.exceptions import InvalidArgument, NotFound, ServiceUnavailable
from google.cloud import firestore

from config import listen_merge_drain
from database import (
    _client,
    conversation_tombstones,
    go_conversation_purge,
    raw_live_route_writes,
    raw_live_routes,
    record_audio,
    sync_bridges,
)
from database import conversation_merge_jobs as jobs, listen_audio_writers as writers, recording_sessions
from database.conversation_merge_policy import UploadPending
from database.conversation_batch_purge_jobs import SESSION_AUDIO_COLLECTION
from database.record_audio import fence_record_audio_removal
from routers import pusher
from routers.listen.conversations import _LifecyclePlan
from tests.unit.fixtures.listen_merge import SOURCES, attempt as attempt
from tests.unit.fixtures.listen_merge_drain import DATABASE, drain as drain, receipt
from tests.unit.test_audio_durable_outbox import Socket, _audio_frames, _window_harness, remote  # noqa: F401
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
from tests.unit.fixtures.listen_merge_routes import CID, UID, route, world as world
from tests.unit.test_audio_custody_frames import frame
from utils.executors import drain_background_tasks, start_background_task
from utils.conversations import merge_conversations, merge_conversations_job as coordinator, smart_merge
from utils.pusher_merge_writer import PusherMergeWriter
from utils.other import audio_outbox, live_audio_hold, storage
from utils.sync import bridge, merge_audio
from utils.sync.assignment_errors import SyncAudioWriterUnavailable
from utils.sync.failure_reason import persistence_failure_fingerprint
from utils.sync.intake_completion import complete_sync_intake
from utils.other.live_audio_archive import LiveAudioArchive
from utils.transcribe_decisions import ConversationLifecycleAction

DEFAULT_RECEIPT = listen_merge_drain.RECEIPT


def test_writer_start_warns_once_per_process_with_stored_identity(monkeypatch, caplog):
    pids = iter((101, 101, 102, 102))
    monkeypatch.setattr(writers, 'os', SimpleNamespace(getpid=lambda: next(pids)))
    processes = set()
    expected = []
    with caplog.at_level(logging.INFO, logger=writers.logger.name):
        for pid in (101, 102):
            process = writers.initial('first')[writers.WRITERS]['first']
            assert writers.initial('second')[writers.WRITERS]['second'] == process
            processes.add(process)
            expected.append((logging.WARNING, f'event=listen_audio_writer_started process={process} pid={pid}'))
    assert len(processes) == 2
    assert [(r.levelno, r.getMessage()) for r in caplog.records if r.name == writers.logger.name] == expected


@pytest.fixture
def recording(world, monkeypatch, drain):
    db = world.db
    world.rows = db.rows
    conversations = db.collection('users').document(UID).collection('conversations')
    world.ref = conversations.document(CID)
    db._database_string = DATABASE
    monkeypatch.setattr(_client, 'get_data_plane_firestore_client', lambda: db)
    monkeypatch.setattr(storage, 'uses_real_gcs_bucket', lambda bucket: False)
    for module in (writers, jobs):
        monkeypatch.setattr(module, 'get_firestore_client', lambda: db)
    # Only a successful merge removes a source in this fixture. The real lookup uses a
    # projection and a 10s timeout that StrictFirestore does not implement.
    monkeypatch.setattr(jobs, 'merged_away', lambda uid, cid: not conversations.document(cid).get().exists)
    monkeypatch.setattr(conversation_tombstones, 'db', db)
    monkeypatch.setattr(
        conversation_tombstones,
        'is_deleted',
        lambda uid, cid, **_kw: ('users', uid, 'deleted_conversations', cid) in db.rows,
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


@pytest.mark.parametrize('regional', [False, True])
@pytest.mark.parametrize('smart', [False, True], ids=['sync-late', 'smart'])
def test_manual_merge_waits_for_bridge_audio(recording, attempt, monkeypatch, drain, regional, smart):
    drain({})
    monkeypatch.setenv('AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT', '100' if regional else '0')
    monkeypatch.setattr(sync_bridges, 'get_firestore_client', lambda: recording.db)
    monkeypatch.setattr(merge_conversations, 'owner_storage_write_gate', storage.owner_storage_write_gate)
    monkeypatch.setattr(merge_conversations.conversations_db, 'rebuild_playback_list', lambda *a, **kw: [])
    monkeypatch.setattr(smart_merge, 'transfer_donor', lambda *a: None)
    monkeypatch.setattr(smart_merge, 'retract_sync_bridge_source', lambda *a: None)

    def read(uid, cid, **kwargs):
        return recording.ref.parent.document(cid).get().to_dict()

    monkeypatch.setattr(merge_conversations.conversations_db, 'get_conversation', read)
    monkeypatch.setattr(merge_conversations.conversations_db, 'get_conversation_raw_snapshot', read)
    recording.source.update(status='completed', private_cloud_sync_enabled=True, sync_merged_from=['settled', 'donor'])
    donor = recording.ref.parent.document('donor')
    # Late sync invalidates the old receipt. Smart merge has never issued one.
    prior = {} if smart else dict(sync_bridge_cleaned_revision=2, sync_bridge_audio_target=CID)
    donor.create(dict(id='donor', deleted=True, sync_merged_into=CID, sync_content_revision=2, **prior))
    if smart:
        recording.rows[donor.path]['smart_merge'] = dict(role='donor', survivor_id=CID)
    # A second donor has already finished. Its receipt cannot stand in for the paused one.
    recording.ref.parent.document('settled').create(
        dict(
            deleted=True,
            sync_merged_into=CID,
            sync_content_revision=1,
            sync_bridge_cleaned_revision=1,
            sync_bridge_audio_target=CID,
        )
    )
    pcm = b'\x02\x00' * 16000
    receipt = audio_outbox.commit_pcm_window(UID, pcm, 'donor', 1001.0, 16000, 'root', 0, [frame(pcm, 1001.0)])
    bucket = recording.regional if regional else recording.private
    assert receipt.bucket == bucket.name
    original = b'\x01\x00' * 16000
    audio_outbox.commit_pcm_window(UID, original, CID, 1000.0, 16000, 'root', 0, [frame(original, 1000.0)])
    listing = merge_conversations.list_audio_chunks

    def pause_after_listing(uid, cid, **kwargs):
        chunks = listing(uid, cid, **kwargs)
        if cid == 'donor':
            assert chunks and donor.get().to_dict().get('sync_bridge_audio_target') is None
            # Run the competing transaction after real donor discovery, before its first projection.
            assert recording.admit() is None
            assert all('merge_job_id' not in read(uid, source) for source in SOURCES)
            assert bucket.blob(receipt.path).data
        return chunks

    with monkeypatch.context() as patch:
        patch.setattr(merge_conversations, 'list_audio_chunks', pause_after_listing)
        if smart:
            smart_merge._cleanup_donor(UID, 'donor', donor.get().to_dict(), CID)
        else:
            assert bridge.finish_sync_bridges(UID, CID, audio_source_id='donor') == CID
    assert donor.get().to_dict()['sync_bridge_audio_target'] == CID
    recording.expected_pcm = original + pcm
    job = jobs.admit(UID, SOURCES, False)
    assert attempt(job) == 'merged'
    if smart:
        assert donor.get().to_dict()['smart_merge']['survivor_id'] == job['merge_target_id']


def test_bridge_allows_repeat_merge_of_manual_go_redirect(recording):
    recording.source['sync_batch_session_id'] = 'go'
    job = recording.admit()
    assert jobs.claim(job['job_id'])
    recording.rows[(jobs.COLLECTION, job['job_id'])]['phase'] = 'source_cleanup'
    target = job['merge_target_id']
    recording.source['transcript_corrections_moved_to'] = target
    survivor = recording.ref.parent.document(target)
    survivor.create(dict(id=target, status='completed', merge_target_job_id=job['job_id']))
    recording.ref.parent.document('third').create(dict(id='third', status='completed'))
    go_conversation_purge.delete_document(
        recording.db, recording.ref, UID, CID, target, merge_claim=jobs.CleanupClaim(job['job_id'], 1, target)
    )
    assert survivor.get().to_dict()['sync_merged_from'] == [CID]
    assert 'sync_bridge_audio_target' not in recording.ref.get().to_dict()
    recording.rows[survivor.path]['merge_target_job_id'] = 'foreign'
    assert jobs.admit(UID, [target, 'third'], False) is None
    recording.rows[survivor.path]['merge_target_job_id'] = job['job_id']
    assert jobs.admit(UID, [target, 'third'], False)[jobs.MERGE_COPIES][target][CID]


@pytest.mark.parametrize('regional', [False, True])
@pytest.mark.parametrize('pause', ['survivor', 'donor'])
def test_late_bridge_follows_manual_handoff_after_source_cleanup(recording, attempt, monkeypatch, regional, pause):
    monkeypatch.setenv('AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT', '100' if regional else '0')
    monkeypatch.setattr(sync_bridges, 'get_firestore_client', lambda: recording.db)
    monkeypatch.setattr(merge_conversations, 'owner_storage_write_gate', storage.owner_storage_write_gate)
    recording.source.update(private_cloud_sync_enabled=True, sync_merged_from=['donor'])
    donor = recording.ref.parent.document('donor')
    donor.create(
        dict(
            id='donor',
            deleted=True,
            sync_merged_into=CID,
            sync_content_revision=2,
            sync_bridge_cleaned_revision=2,
            sync_bridge_audio_target=CID,
        )
    )
    original = b'\x01\x00' * 16000
    late = b'\x02\x00' * 16000
    for cid, pcm, start in [(CID, original, 1000.0), ('donor', late, 1001.0)]:
        audio_outbox.commit_pcm_window(UID, pcm, cid, start, 16000, 'root', 0, [frame(pcm, start)])
    job = recording.admit()
    target = job['merge_target_id']
    read = bridge.read_metadata
    paused = False
    remove = merge_conversations._delete_conversation_and_related_data

    def cleanup(uid, cid, **kwargs):
        if cid == CID:
            assert recording.ref.get().to_dict()['sync_merged_from'] == []
            assert recording.ref.parent.document(target).get().to_dict()['sync_merged_from'] == ['donor']
        remove(uid, cid, **kwargs)

    def pause_after_read(db, uid, cid, **kwargs):
        nonlocal paused
        row = read(db, uid, cid, **kwargs)
        if not paused and cid == (CID if pause == 'survivor' else 'donor'):
            paused = True
            assert attempt(job) == 'merged'
            assert not recording.ref.get().exists
        return row

    monkeypatch.setattr(merge_conversations, '_delete_conversation_and_related_data', cleanup)
    monkeypatch.setattr(bridge, 'read_metadata', pause_after_read)
    monkeypatch.setattr(
        merge_conversations.conversations_db,
        'get_conversation_raw_snapshot',
        lambda uid, cid, **kw: recording.ref.parent.document(cid).get().to_dict(),
    )
    assert bridge.finish_sync_bridges(UID, CID, audio_source_id='donor') == target
    assert paused and donor.get().to_dict()['sync_bridge_audio_target'] == target
    assert not sync_bridges.mark_sync_bridge_cleaned(UID, 'donor', 2, CID)
    chunks = storage.list_audio_chunks(UID, target)
    assert (
        storage.download_audio_chunks_and_merge(
            UID,
            target,
            [chunk['timestamp'] for chunk in chunks],
            fill_gaps=False,
            sample_rate=16000,
            listed_chunks=chunks,
        )
        == original + late
    )


@pytest.mark.parametrize('change', [None, {'sync_bridge_cleaned_revision': 1}, {'sync_bridge_audio_target': CID}])
def test_bridge_requires_current_copy_on_each_source(recording, change):
    recording.rows[recording.ref.parent.document('other').path].update(
        private_cloud_sync_enabled=True, sync_merged_from=['donor']
    )
    if change is not None:
        recording.ref.parent.document('donor').create(
            dict(
                deleted=True,
                sync_merged_into='other',
                sync_content_revision=2,
                sync_bridge_cleaned_revision=2,
                sync_bridge_audio_target='other',
            )
            | change
        )
    assert recording.admit() is None


def test_late_bridge_recopy_after_listing_rolls_back_merge(recording, attempt, monkeypatch):
    recording.source.update(private_cloud_sync_enabled=True, sync_merged_from=['donor'])
    recording.ref.parent.document('donor').create(
        dict(
            deleted=True,
            sync_merged_into=CID,
            sync_content_revision=2,
            sync_bridge_cleaned_revision=2,
            sync_bridge_audio_target=CID,
        )
    )
    job = recording.admit()
    completed = []

    def recopy(uid, target):
        assert CID in recording.listed
        for destination in (None, CID):
            assert sync_bridges.mark_sync_bridge_cleaned(uid, 'donor', 2, destination, firestore_client=recording.db)
        completed.append(target)

    monkeypatch.setattr(merge_conversations.lifecycle_service, 'complete', recopy)
    monkeypatch.setattr(coordinator.legal_holds, 'destructive_operation_gate', lambda *a, **kw: nullcontext())
    monkeypatch.setattr(
        merge_conversations,
        'cleanup_failed_merge_target',
        lambda uid, target, *a, **kw: recording.rows.pop(recording.ref.parent.document(target).path),
    )
    assert attempt(job) == 'stopped'
    assert completed == [job['merge_target_id']]
    assert not recording.ref.parent.document(job['merge_target_id']).get().exists
    assert all(recording.ref.parent.document(cid).get().to_dict()['status'] == 'completed' for cid in SOURCES)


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
            assert route(recording)['bucket'] == recording.private.name and 'pending_for' not in route(recording)
        else:
            assert route(recording)['pending_for'] == CID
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
    if fault != 'private':
        published = route(recording)
        assert 'pending_for' not in published and published['published_for'] == CID and published['receipt']
    await until(lambda: not recording.source[writers.WRITERS])
    assert attempt(job) == 'merged'


def test_pending_writer_on_second_source_blocks_all_listing(recording, attempt):
    assert writers.register(UID, 'other', 'active')
    assert attempt(recording.admit()) == 'wait'
    assert not recording.listed


@pytest.mark.parametrize('v3_derived', [False, True])
def test_pending_regional_route_on_second_source_blocks_all_listing_without_a_socket(
    recording, attempt, monkeypatch, v3_derived
):
    other = recording.rows[recording.ref.parent.document('other').path]
    other['v3_derived'] = v3_derived
    if v3_derived:
        from unittest.mock import MagicMock

        from utils.conversations import media_disclosure

        start = other['started_at']
        end = start + timedelta(seconds=10)
        for cid in SOURCES:
            recording.rows[recording.ref.parent.document(cid).path]['finished_at'] = end
        other['v3_recording_ids'] = ['rec-other']
        other['transcript_segments'] = [{'id': 's1', 'start': 0.0, 'end': 1.0, 'text': 'Synthetic', 'is_user': True}]
        rec = dict(
            id='rec-other',
            owner_uid=UID,
            recording=True,
            started_at=start,
            finished_at=end,
            claims=[{'conversation_id': 'other', 'start': start, 'end': end}],
        )
        recording.ref.parent.document('rec-other').create(rec)
        monkeypatch.setattr(
            media_disclosure,
            '_load',
            lambda client, user, ids, **limits: {rid: (dict(rec, updated_at=end), False) for rid in ids},
        )
        monkeypatch.setattr(media_disclosure, 'get_firestore_client', lambda: MagicMock())
    path = f'raw-live/{UID}/other/pack'
    raw_live_route_writes.reserve(UID, 'other', path, lambda: recording.regional.name)
    assert route(recording)['pending_for'] == 'other'
    job = recording.admit()
    assert attempt(job) == 'wait'
    assert not recording.listed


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
        await controller.rollover_unwritable_conversation()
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
    ordinary = start_background_task(asyncio.Event().wait(), name='test_shutdown')
    await drain_background_tasks(timeout=1)
    assert ordinary.cancelled() and stalled.running == 1
    assert not archive.uncommitted and recording.source[writers.WRITERS]
    job = recording.admit()
    assert jobs.claim(job['job_id'])
    with pytest.raises(UploadPending):
        jobs.renew(job['job_id'], 1, phase='target_started')
    stalled.release.set()
    await live_audio_hold.drain_writer_settlements(1)
    assert not recording.source[writers.WRITERS]
    assert stalled.running == 0 and jobs.renew(job['job_id'], 1, phase='target_started')


@pytest.mark.asyncio
async def test_registration_only_keeps_manual_merge_and_skips_new_route_checks(recording, attempt, monkeypatch):
    monkeypatch.setattr(listen_merge_drain, 'RECEIPT', DEFAULT_RECEIPT)
    assert not listen_merge_drain.verified(recording.db)
    archive = LiveAudioArchive(host())
    assert await archive.resume_writer(CID)
    await speak(archive, 0, 1, CID)
    await archive.leave()
    await live_audio_hold.drain_held_audio()
    assert recording.source[writers.WRITERS] == {}
    recording.source['external_data'] = {'recording_session_id': 'session'}
    assert writers.register(UID, CID, 'another-socket')
    job = recording.admit()
    assert writers.REVISIONS not in job
    monkeypatch.setattr(coordinator, 'regional_pack_paths', lambda *a, **kw: pytest.fail('unexpected route read'))
    assert attempt(job) == 'merged'
    writers.settle(UID, CID, 'another-socket')
    assert not recording.ref.get().exists


@pytest.mark.parametrize('verified', [False, True])
def test_legacy_recording_without_tokens_is_mergeable_in_both_stages(recording, drain, verified):
    recording.source['external_data'] = {'recording_session_id': 'session'}
    if not verified:
        drain({})
    job = recording.admit()
    assert (writers.REVISIONS in job) is verified
    assert jobs.claim(job['job_id'])
    assert jobs.renew(job['job_id'], 1, phase='target_started')


@pytest.mark.parametrize(
    'change',
    [
        {'database': 'projects/test/databases/other'},
        {'registered': []},
        {'terminated': ['different']},
        {'legacy': [], 'terminated': [], 'private': {}, 'regional': {}},
        {'unknown_writers': 1},
        {'open_holds': 1},
        {'unresolved_uploads': 1},
        {'private': {}},
        {'regional': {'old': {'submitted': 2, 'terminal': 1}}},
        {'uploads_ref': ''},
        {'serving': ['listen:only'], 'registered': ['listen:only']},
        {'storage_drain_ref': ''},
        {'last_exit_at': '2026-12-26T00:00:00Z'},
        {'regional': receipt()['regional'] | {'scope': 'pending_for'}},
        {'regional': receipt()['regional'] | {'complete': False}},
        {'regional': receipt()['regional'] | {'explained': 0}},
        {'regional': receipt()['regional'] | {'explained': True}},
        {'private': receipt()['private'] | {'scope': 'all_private_raw_live'}},
        {'private': receipt()['private'] | {'dispositions_ref': ''}},
        {'private': receipt()['private'] | {'started_at': '2026-12-25T10:00:00Z'}},
        {'private': receipt()['private'] | {'matched': 3}},
    ],
)
def test_incomplete_drain_keeps_registration_only(recording, drain, change):
    drain(receipt() | change)
    recording.source.update(writers.initial('active'))
    job = recording.admit()
    assert writers.REVISIONS not in job
    assert jobs.claim(job['job_id'])
    assert jobs.renew(job['job_id'], 1, phase='target_started')


@pytest.mark.asyncio
async def test_registration_only_tracks_a_refused_pack_without_delaying_merge(recording, drain):
    drain({})
    archive = LiveAudioArchive(host())
    assert await archive.resume_writer(CID)
    gate_up(recording, UID)
    try:
        await speak(archive, 0, 1, CID)
        await archive.leave()
        assert archive.uncommitted and recording.source[writers.WRITERS]
        job = recording.admit()
        assert jobs.claim(job['job_id'])
        assert jobs.renew(job['job_id'], 1, phase='target_started')
    finally:
        gate_down(recording, UID)
        archive._retry_now.set()
        await settled(archive)
    await live_audio_hold.drain_writer_settlements(1)
    assert not recording.source[writers.WRITERS]


def test_rollback_keeps_existing_claim_protected_and_new_admissions_unchanged(recording, drain):
    recording.source.update(writers.initial('held'))
    job = recording.admit()
    drain({})
    assert not listen_merge_drain.verified(recording.db)
    assert jobs.claim(job['job_id'])
    with pytest.raises(UploadPending):
        jobs.renew(job['job_id'], 1, phase='target_started')
    writers.settle(UID, CID, 'held')
    assert jobs.renew(job['job_id'], 1, phase='target_started')
    other = recording.ref.parent
    for cid in ('a', 'b'):
        other.document(cid).create({'status': 'completed', **writers.initial('active')})
    assert writers.REVISIONS not in jobs.admit(UID, ['a', 'b'], False)


def test_crash_uncertainty(recording, monkeypatch):
    recording.source.update(writers.initial('orphan'))
    monkeypatch.setattr(writers, '_process', lambda pid: 'replacement')
    writers.settle(UID, CID, 'orphan')
    assert 'orphan' in recording.source[writers.WRITERS]
    job = recording.admit()
    assert jobs.claim(job['job_id'])
    with pytest.raises(UploadPending):
        jobs.renew(job['job_id'], 1, phase='target_started')


def test_guarded_source_deletion_also_schedules_later_audio_erasure(recording):
    job = recording.admit()
    assert jobs.claim(job['job_id'])
    assert jobs.renew(job['job_id'], 1, phase='target_started')
    recording.rows[(jobs.COLLECTION, job['job_id'])]['phase'] = 'source_cleanup'
    target = job['merge_target_id']
    recording.source['transcript_corrections_moved_to'] = target
    claim = jobs.CleanupClaim(job['job_id'], 1, target)
    go_conversation_purge.delete_document(
        recording.db, recording.ref, UID, CID, target, erase_later=True, merge_claim=claim
    )
    assert not recording.ref.get().exists
    (erasure,) = [row for key, row in recording.rows.items() if key[0] == SESSION_AUDIO_COLLECTION]
    assert erasure['uid'] == UID and erasure['conversation_ids'] == [CID]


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
        go_conversation_purge.delete_document(db, recording.ref, UID, CID, target, erase_later=True, merge_claim=claim)
    assert not any(key[0] == SESSION_AUDIO_COLLECTION for key in recording.rows)
    recording.source.pop(writers.WRITERS)
    recording.source.pop(writers.REVISION)
    recording.source['merge_job_id'] = 'different'
    with pytest.raises(RuntimeError, match='claim changed'):
        fence_record_audio_removal(UID, CID, firestore_client=db, merge_claim=claim)
    assert recording.ref.get().exists


@pytest.mark.parametrize('hours', [0, 2])
def test_pending_route_alone_blocks_even_after_regional_rollback(recording, monkeypatch, hours):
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
async def test_uncertain_resume_uses_new_recording_and_leaves_old_token(recording, monkeypatch, caplog):
    def ambiguous(uid, cid, token):
        recording.source.update(writers.initial(token))
        raise ServiceUnavailable('commit response lost')

    monkeypatch.setattr(writers, 'register', ambiguous)
    archive = LiveAudioArchive(host())
    assert not await archive.resume_writer(CID)
    assert 'registration_uncertain type=ServiceUnavailable reason=unavailable document=none' in caplog.text
    assert 'commit response lost' not in caplog.text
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


@pytest.fixture
def relay(recording, monkeypatch):
    _window_harness(recording.private, monkeypatch, chunk_duration=0)
    monkeypatch.setenv('PUSHER_RECORD_CLOSE_FAST_PATH_ENABLED', 'false')
    monkeypatch.setattr(pusher, 'PusherMergeWriter', PusherMergeWriter)
    monkeypatch.setattr(pusher, 'upload_audio_chunks_batch', lambda *a, **kw: [])
    monkeypatch.setattr(pusher.PusherAudioProjection, 'refresh', lambda *a, **kw: None)
    socket = Socket(_audio_frames(CID, [b'\x01\x00' * 16000]))
    return socket


@pytest.mark.asyncio
@pytest.mark.parametrize('regional', [False, True])
async def test_pusher_merge_waits_before_reservation_then_copies_settled_audio(
    recording, relay, attempt, monkeypatch, regional
):
    monkeypatch.setenv('AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT', '100' if regional else '0')
    entered, release = threading.Event(), threading.Event()
    commit = pusher.commit_pcm_window

    def pending(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return commit(*args, **kwargs)

    monkeypatch.setattr(pusher, 'commit_pcm_window', pending)
    task = asyncio.create_task(pusher._websocket_util_trigger(relay, UID, 16000, audio_timeline=2, audio_custody=1))
    try:
        await until(entered.is_set)
        assert recording.source[writers.WRITERS]
        assert not recording.private.blobs and not recording.regional.blobs
        assert not any('raw_live_routes' in key for key in recording.rows)
        job = recording.admit()
        assert attempt(job) == 'wait'
    finally:
        release.set()
        await asyncio.wait_for(task, 5)
    assert len(relay.sent) == 2 and not recording.source[writers.WRITERS]
    expected = recording.regional if regional else recording.private
    assert route(recording)['bucket'] == expected.name
    assert expected.list_blobs(f'raw-live/{UID}/{CID}/')
    recording.expected_pcm = b'\x01\x00' * 16000
    assert attempt(job) == 'merged'


@pytest.mark.asyncio
async def test_pusher_cannot_attach_to_claimed_source(recording, relay):
    recording.admit()
    await pusher._websocket_util_trigger(relay, UID, 16000, audio_custody=1)
    assert relay.close_code == 1011 and not relay.sent
    record_audio.seal_record_audio.assert_not_called()
    assert not recording.private.blobs and not recording.regional.blobs


@pytest.mark.asyncio
async def test_pusher_ambiguous_dispatch_keeps_token(recording, relay, attempt, monkeypatch):
    def uncertain(*args, **kwargs):
        raise ServiceUnavailable('lost reply')

    monkeypatch.setattr(pusher, 'commit_pcm_window', uncertain)
    await pusher._websocket_util_trigger(relay, UID, 16000, audio_custody=1)
    assert not relay.sent and recording.source[writers.WRITERS]
    assert attempt(recording.admit()) == 'wait'


@pytest.mark.asyncio
@pytest.mark.parametrize('regional', [False, True])
async def test_listen_revision_changed_after_copy_requires_new_admission(
    recording, attempt, monkeypatch, stalled, regional
):
    monkeypatch.setenv('AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT', '100' if regional else '0')
    archive = LiveAudioArchive(host())
    assert await archive.resume_writer(CID)
    await speak(archive, 0, 1, CID)
    try:
        archive.hand_over()
        await until(lambda: stalled.running == 1)
        assert not recording.private.blobs and not recording.regional.blobs
        job = recording.admit()
        assert attempt(job) == 'wait'
    finally:
        stalled.release.set()
        await until(lambda: not recording.source[writers.WRITERS])
    assert route(recording)['bucket'] == (recording.regional if regional else recording.private).name

    def change_revision(uid, target):
        assert storage.list_audio_chunks(uid, target)
        recording.source[writers.REVISION] += 1

    with monkeypatch.context() as patch:
        patch.setattr(merge_conversations.lifecycle_service, 'complete', change_revision)
        patch.setattr(coordinator.legal_holds, 'destructive_operation_gate', lambda *a, **kw: nullcontext())
        patch.setattr(
            merge_conversations,
            'cleanup_failed_merge_target',
            lambda uid, target, *a, **kw: recording.rows.pop(recording.ref.parent.document(target).path),
        )
        assert attempt(job) == 'stopped'
    assert recording.source[writers.REVISION] > job[writers.REVISIONS][CID]
    assert all(recording.ref.parent.document(cid).get().to_dict()['status'] == 'completed' for cid in SOURCES)
    # StrictFirestore stores DELETE_FIELD literally. Apply the verified rollback patch.
    for cid in SOURCES:
        assert recording.rows[recording.ref.parent.document(cid).path].pop('merge_job_id') is firestore.DELETE_FIELD
    recording.expected_pcm = b'\x01\x00' * 16000
    fresh = jobs.admit(UID, SOURCES, False)
    assert attempt(fresh) == 'merged'


def test_writer_restarts_only_expired_transactions(recording, monkeypatch):
    factory = recording.db.transaction
    attempts = []

    def expire_once():
        tx = factory()
        attempts.append(tx)
        if len(attempts) in (1, 3):

            def expired(*args, **kwargs):
                raise InvalidArgument('The referenced transaction has expired or is no longer valid')

            tx._begin = expired
        return tx

    monkeypatch.setattr(recording.db, 'transaction', expire_once)
    assert writers.register(UID, CID, 't')
    writers.settle(UID, CID, 't')
    assert len(attempts) == 4 and not recording.source[writers.WRITERS]
    assert recording.source[writers.REVISION] == 1

    def invalid():
        attempts.append(None)
        raise InvalidArgument('invalid document')

    monkeypatch.setattr(recording.db, 'transaction', invalid)
    with pytest.raises(InvalidArgument, match='invalid document'):
        writers.register(UID, CID, 'another')
    assert len(attempts) == 5


@pytest.mark.asyncio
async def test_pusher_switch_settles_old_binding_without_clearing_listen(recording, relay):
    recording.source.update(writers.initial('listen'))
    relay.frames.extend(_audio_frames('other', [b'\x01\x00' * 16000]))
    await pusher._websocket_util_trigger(relay, UID, 16000, audio_timeline=2, audio_custody=1)
    assert len(relay.sent) == 3
    assert list(recording.source[writers.WRITERS]) == ['listen']
    assert recording.source[writers.REVISION] == 2
    other = recording.ref.parent.document('other').get().to_dict()
    assert other[writers.REVISION] == 1 and not other[writers.WRITERS]


@pytest.fixture
def pending_bridge(recording, attempt, monkeypatch):
    owner = recording.ref.parent.parent
    owner.create({'private_cloud_sync_enabled': True})
    donor = recording.ref.parent.document('donor')
    donor.create(
        dict(
            deleted=True,
            sync_merged_into=CID,
            sync_content_revision=2,
            sync_bridge_cleaned_revision=2,
            sync_bridge_audio_target=None,
        )
    )
    for cid in SOURCES:
        recording.rows[recording.ref.parent.document(cid).path]['status'] = 'completed'
    recording.source.update(private_cloud_sync_enabled=False, sync_content_revision=3, sync_merged_from=['donor'])
    monkeypatch.setattr(jobs.bridge_retry.archive_links, 'open_paths', lambda *a, **kw: set())
    monkeypatch.setattr(jobs.bridge_retry, 'has_route', lambda *a: False)
    monkeypatch.delenv('BUCKET_CANONICAL_AUDIO', raising=False)
    monkeypatch.delenv('BUCKET_AUDIO_DERIVED', raising=False)
    monkeypatch.setattr(merge_conversations, 'owner_storage_write_gate', storage.owner_storage_write_gate)
    monkeypatch.setattr(merge_conversations.conversations_db, 'rebuild_playback_list', lambda *a, **kw: [])
    monkeypatch.setattr(coordinator.legal_holds, 'destructive_operation_gate', lambda *a, **kw: nullcontext())
    monkeypatch.setattr(
        merge_conversations,
        'cleanup_failed_merge_target',
        lambda uid, target, *a, **kw: recording.rows.pop(recording.ref.parent.document(target).path),
    )
    recording.donor = donor
    recording.retry = lambda: coordinator.admit(UID, SOURCES, False, firestore_client=recording.db)
    recording.row = recording.rows[donor.path]
    return recording


@pytest.mark.parametrize('regional', [False, True])
def test_retry_bridge_replays_strict_copy(pending_bridge, attempt, monkeypatch, regional):
    world = pending_bridge
    world.source['private_cloud_sync_enabled'] = True
    monkeypatch.setenv('AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT', '100' if regional else '0')
    world.expected_pcm = b'\x02\x00' * 16000
    receipt = audio_outbox.commit_pcm_window(
        UID, world.expected_pcm, 'donor', 1000.0, 16000, 'root', 0, [frame(world.expected_pcm, 1000.0)]
    )
    assert receipt.bucket == (world.regional if regional else world.private).name
    job = world.retry()
    assert world.row['sync_bridge_audio_target'] == CID
    assert attempt(job) == 'merged'


@pytest.mark.parametrize('change', ['late', 'redirect', 'revision', 'consent', 'failed'])
def test_retry_bridge_never_certifies_a_stale_copy(pending_bridge, monkeypatch, change):
    world = pending_bridge
    world.source['private_cloud_sync_enabled'] = True
    calls = []

    def copy(uid, donor, survivor):
        calls.append((donor, survivor))
        if change == 'late':
            # A second upload can invalidate the same revision and leave it null.
            assert sync_bridges.mark_sync_bridge_cleaned(uid, donor, 2, None, firestore_client=world.db)
        elif change == 'redirect':
            world.row['sync_merged_into'] = 'other'
        elif change == 'revision':
            world.row['sync_content_revision'] += 1
        elif change == 'consent':
            world.rows[world.ref.parent.parent.path]['private_cloud_sync_enabled'] = False
        else:
            raise RuntimeError('failed copy')

    monkeypatch.setattr(merge_conversations, 'copy_sync_bridge_audio', copy)
    assert world.retry() is None
    assert calls == [('donor', CID)]
    assert world.row['sync_bridge_audio_target'] is None
    assert 'merge_job_id' not in world.source


def test_retry_bridge_empty_is_only_for_one_job(pending_bridge, attempt, monkeypatch):
    world = pending_bridge
    monkeypatch.setattr(merge_conversations, 'copy_sync_bridge_audio', lambda *a: pytest.fail('sync off'))
    pcm = b'\x02\x00' * 16000
    audio_outbox.commit_pcm_window(UID, pcm, 'other', 1000.0, 16000, 'root', 0, [frame(pcm, 1000.0)])
    job = world.retry()
    assert set(job[jobs.bridge_retry.EMPTY]) == {'donor'}
    assert world.row['sync_bridge_audio_target'] is None
    assert attempt(job) == 'merged'
    assert world.row['sync_merged_into'] == job['merge_target_id']
    assert world.row['sync_bridge_audio_target'] is None


@pytest.mark.parametrize('bucket', ['private', 'derived', 'regional'])
def test_retry_bridge_refuses_every_purged_prefix(pending_bridge, monkeypatch, bucket):
    world = pending_bridge
    monkeypatch.setattr(merge_conversations, 'copy_sync_bridge_audio', lambda *a: pytest.fail('sync off'))
    target = world.private if bucket == 'private' else world.regional
    if bucket == 'derived':
        monkeypatch.setenv('BUCKET_AUDIO_DERIVED', target.name)
    for kind in ('chunks', 'audio', 'merged', 'playback', 'raw-live', 'audio-outbox', 'record-wal'):
        if bucket == 'regional' and kind not in ('raw-live', 'audio-outbox', 'record-wal'):
            continue
        blob = target.blob(f'{kind}/{UID}/donor/set-aside/skipped')
        blob.data = b'audio'
        assert world.retry() is None, (bucket, kind)
        blob.data = None
    assert 'merge_job_id' not in world.source


def test_retry_bridge_refuses_noncurrent_and_linked_originals(pending_bridge, monkeypatch):
    world = pending_bridge
    for kind in ('chunks', 'raw-sync', 'raw-mobile-batch'):

        def versions(prefix, **kwargs):
            assert kwargs['versions'] is True
            return (
                [SimpleNamespace(metadata={'conversation_ids': '["donor"]'})] if prefix.startswith(kind + '/') else []
            )

        monkeypatch.setattr(world.private, 'list_blobs', versions)
        assert world.retry() is None


@pytest.mark.parametrize('pending', ['route', 'archive', 'writer', 'record', 'sync', 'drain', 'failure'])
def test_retry_bridge_refuses_unsettled_audio(pending_bridge, monkeypatch, pending, drain):
    world = pending_bridge
    if pending == 'route':
        monkeypatch.setattr(jobs.bridge_retry, 'has_route', lambda *a: True)
    elif pending == 'archive':
        monkeypatch.setattr(jobs.bridge_retry.archive_links, 'open_paths', lambda *a, **kw: None)
    elif pending == 'writer':
        world.row.update(writers.initial('pending'))
    elif pending == 'record':
        world.row['record_upload_sessions'] = {'session': True}
    elif pending == 'sync':
        world.row['sync_audio_writers'] = {'token': True}
    elif pending == 'drain':
        drain({})
    else:
        monkeypatch.setattr(world.private, 'list_blobs', lambda **kw: (_ for _ in ()).throw(ServiceUnavailable('test')))
    assert world.retry() is None
    assert 'merge_job_id' not in world.source


@pytest.mark.parametrize('change', ['upload', 'writer', 'survivor', 'sync_upload'])
def test_retry_bridge_late_change_stops_empty_handoff(pending_bridge, attempt, monkeypatch, change):
    world = pending_bridge
    job = world.retry()
    assert job is not None

    def late(uid, target):
        if change == 'upload':
            world.private.blob(f'chunks/{uid}/donor/late').data = b'audio'
        elif change == 'writer':
            world.row.update(writers.initial('late'))
        elif change == 'sync_upload':
            world.source[sync_bridges.UPLOAD_REVISION] = 1
        else:
            world.source['sync_content_revision'] += 1

    monkeypatch.setattr(merge_conversations.lifecycle_service, 'complete', late)
    assert attempt(job) == 'stopped'
    assert world.row['sync_merged_into'] == CID
    assert world.row['sync_bridge_audio_target'] is None


@pytest.fixture
def fenced_bridge(pending_bridge, monkeypatch):
    world = pending_bridge

    # Model the SDK's single-field update with StrictFirestore's map replacement.
    def update(ref, patch):
        if sync_bridges.UPLOAD_REVISION in patch:
            patch.pop(sync_bridges.UPLOAD_REVISION)
            row = world.rows[ref.path]
            row[sync_bridges.UPLOAD_REVISION] = row.get(sync_bridges.UPLOAD_REVISION, 0) + 1
        ((path, value),) = patch.items()
        field, key = path.split('.')
        current = dict(world.rows[ref.path].get(field, {}))
        if value is firestore.DELETE_FIELD:
            current.pop(key)
        else:
            current[key] = value
        world.db.transaction().update(ref, {field: current})

    monkeypatch.setattr(type(world.donor), 'update', update, raising=False)
    monkeypatch.setattr(sync_bridges, 'get_firestore_client', lambda: world.db)
    monkeypatch.setattr(storage, 'uses_real_gcs_bucket', lambda bucket: True)
    return world


def test_bridge_copy_failure_releases_writer_for_retry(fenced_bridge, monkeypatch):
    world = fenced_bridge
    world.source['private_cloud_sync_enabled'] = True
    attempts = []

    def copy(*args, **kwargs):
        assert world.source[sync_bridges.AUDIO_WRITERS]
        attempts.append(kwargs['strict'])
        if len(attempts) == 1:
            raise ServiceUnavailable('copy interrupted')

    monkeypatch.setattr(merge_conversations, '_copy_audio_chunks_for_merge', copy)
    assert world.retry() is None
    assert not world.source[sync_bridges.AUDIO_WRITERS]
    assert world.row['sync_bridge_audio_target'] is None
    assert world.retry()
    assert attempts == [True, True]
    assert world.row['sync_bridge_audio_target'] == CID


def test_sync_preparation_failure_never_registers_a_writer(fenced_bridge, monkeypatch):
    world = fenced_bridge

    def fail(*args):
        raise ValueError('encryption failed')

    monkeypatch.setattr(storage, 'owner_storage_write_gate', lambda *a: nullcontext())
    monkeypatch.setattr(storage, 'encode_pcm_to_opus', lambda data: data)
    monkeypatch.setattr(storage.encryption, 'encrypt_audio_chunk', fail)
    with pytest.raises(ValueError, match='encryption failed'):
        storage.upload_audio_chunk(b'00', UID, CID, 1000.0, data_protection_level='enhanced')
    assert sync_bridges.AUDIO_WRITERS not in world.source
    assert sync_bridges.UPLOAD_REVISION not in world.source


def test_retry_bridge_actual_sync_writer_crosses_inventory(fenced_bridge, monkeypatch):
    world = fenced_bridge
    inspect = storage.bridge_audio_absent

    def late(uid, donors):
        assert inspect(uid, donors)
        with storage.sync_audio_writer(uid, 'donor', world.private):
            with storage.sync_audio_writer(uid, 'donor', world.private):
                assert len(world.row['sync_audio_writers']) == 2
            assert len(world.row['sync_audio_writers']) == 1
            assert world.retry() is None
        assert not world.row['sync_audio_writers']
        return True

    monkeypatch.setattr(storage, 'bridge_audio_absent', late)
    assert world.retry() is None
    assert 'merge_job_id' not in world.source
    with pytest.raises(ServiceUnavailable):
        with storage.sync_audio_writer(UID, 'donor', world.private):
            raise ServiceUnavailable('upload result unknown')
    assert world.row['sync_audio_writers']
    assert world.retry() is None


def test_retry_bridge_account_opt_out_wins_over_survivor(pending_bridge, monkeypatch):
    world = pending_bridge
    world.source['private_cloud_sync_enabled'] = True
    world.rows[world.ref.parent.parent.path]['private_cloud_sync_enabled'] = False
    monkeypatch.setattr(merge_conversations, 'copy_sync_bridge_audio', lambda *a: pytest.fail('account opted out'))
    assert set(world.retry()[jobs.bridge_retry.EMPTY]) == {'donor'}
    assert world.row['sync_bridge_audio_target'] is None


@pytest.mark.parametrize('cid', [CID, 'donor'])
@pytest.mark.parametrize('settle', [False, True])
def test_upload_after_bridge_publication_blocks_claim(fenced_bridge, monkeypatch, cid, settle):
    world = fenced_bridge
    world.source['private_cloud_sync_enabled'] = True
    monkeypatch.setattr(merge_conversations, '_copy_audio_chunks_for_merge', lambda *a, **kw: [])
    tx_type = type(world.db.transaction())
    commit = tx_type._commit
    arrivals = []
    uploads = ExitStack()

    def interleave(tx):
        commit(tx)
        if any(patch == {'sync_bridge_audio_target': CID} for _, patch in tx.updates):
            assert world.row['sync_bridge_audio_target'] == CID
            uploads.enter_context(sync_bridges.audio_writer(UID, cid))
            arrivals.append(cid)
            if settle:
                uploads.close()

    monkeypatch.setattr(tx_type, '_commit', interleave)
    with uploads:
        assert world.retry() is None
        assert arrivals == [cid] and 'merge_job_id' not in world.source
        if not settle:
            assert world.retry() is None


@pytest.mark.parametrize('partial', [False, True])
@pytest.mark.parametrize('missing', [False, True])
def test_sync_registration_failure_retries_before_ack(fenced_bridge, monkeypatch, partial, missing):
    world = fenced_bridge
    if missing:
        world.rows.pop(world.ref.path)

    def refuse(ref, patch):
        assert ref.path == world.ref.path
        if ref.path not in world.rows:
            raise NotFound('target missing')
        raise ServiceUnavailable('registration unavailable')

    monkeypatch.setattr(type(world.ref), 'update', refuse)
    monkeypatch.setattr(storage, 'owner_storage_write_gate', lambda *a: nullcontext())
    monkeypatch.setattr(storage, 'encode_pcm_to_opus', lambda pcm: pcm)
    monkeypatch.setattr(merge_audio, '_wav_bytes_to_pcm16_16k', lambda data: data)
    survivors = [{'start': 0, 'end': 1}]
    with pytest.raises(SyncAudioWriterUnavailable) as failure:
        complete_sync_intake(
            uid=UID,
            assigned={'id': CID, 'sync_relevance': 'keep'},
            created=False,
            survivors=survivors,
            response={'updated_memories': set()},
            lock=threading.Lock(),
            language='en',
            audio_enabled=True,
            store_audio=lambda cid: merge_audio.store_intake_audio(
                UID, 1000.0, bytes(32000), 'standard', survivors, 2 if partial else 1, True, cid
            ),
            finish=lambda *a, **kw: pytest.fail('finalized an unregistered chunk'),
            mark_finalize=lambda: pytest.fail('left persistence before storage'),
            acknowledge=lambda: pytest.fail('acknowledged an unregistered chunk'),
        )
    assert isinstance(failure.value.__cause__, NotFound if missing else ServiceUnavailable)
    assert persistence_failure_fingerprint(failure.value, 'persistence') is None
    assert (world.ref.path in world.rows) is not missing
    assert not list(world.private.list_blobs(prefix=f'chunks/{UID}/{CID}/'))


def test_retry_bridge_mixed_donors_keep_separate_evidence(pending_bridge, monkeypatch):
    world = pending_bridge
    world.rows[world.ref.parent.document('other').path].update(
        private_cloud_sync_enabled=True, sync_merged_from=['copy-me']
    )
    other = world.ref.parent.document('copy-me')
    other.create(dict(world.row, sync_merged_into='other'))
    copied = []
    monkeypatch.setattr(merge_conversations, 'copy_sync_bridge_audio', lambda *args: copied.append(args))
    job = world.retry()
    assert copied == [(UID, 'copy-me', 'other')]
    assert other.get().to_dict()['sync_bridge_audio_target'] == 'other'
    assert set(job[jobs.bridge_retry.EMPTY]) == {'donor'}
    assert world.row['sync_bridge_audio_target'] is None


def test_retry_bridge_rechecks_consent_between_donors(pending_bridge, monkeypatch):
    world = pending_bridge
    world.source.update(private_cloud_sync_enabled=True, sync_merged_from=['donor', 'second'])
    world.ref.parent.document('second').create(dict(world.row))
    copied = []

    def copy(uid, donor, target):
        copied.append(donor)
        world.rows[world.ref.parent.parent.path]['private_cloud_sync_enabled'] = False

    monkeypatch.setattr(merge_conversations, 'copy_sync_bridge_audio', copy)
    assert world.retry() is None
    assert copied == ['donor']
    assert world.row['sync_bridge_audio_target'] is None


def test_retry_bridge_late_audio_during_strict_copy(pending_bridge, monkeypatch, attempt):
    world = pending_bridge
    world.source['private_cloud_sync_enabled'] = True
    original = b'\x01\x00' * 16000
    late = b'\x02\x00' * 16000
    audio_outbox.commit_pcm_window(UID, original, 'donor', 1000.0, 16000, 'root', 0, [frame(original, 1000.0)])
    listing = merge_conversations.list_audio_chunks

    def arrive_after_list(uid, cid, **kw):
        chunks = listing(uid, cid, **kw)
        if cid == 'donor':
            audio_outbox.commit_pcm_window(UID, late, cid, 1001.0, 16000, 'root', 0, [frame(late, 1001.0)])
            assert sync_bridges.mark_sync_bridge_cleaned(uid, cid, 2, None, firestore_client=world.db)
        return chunks

    with monkeypatch.context() as patch:
        patch.setattr(merge_conversations, 'list_audio_chunks', arrive_after_list)
        assert world.retry() is None
    assert world.row['sync_bridge_audio_target'] is None
    assert 'merge_job_id' not in world.source
    world.expected_pcm = original + late
    assert attempt(world.retry()) == 'merged'
