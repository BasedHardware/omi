"""Record projection/finalize/WAL ownership with real Firestore contention."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace, asdict
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
import asyncio
import time

import pytest
import fakeredis

from database.conversations import get_conversation
from database import batch_pipeline_projection_claim as projection_claims
from tests.integration.test_batch_pipeline_projection_firestore import lane, active_rows, frozen_manifest
from utils.batch_pipeline.live import register_recording, record_identity
from utils.batch_pipeline import empty_transcription
from utils.batch_pipeline.scheduler import owner_key
from utils.batch_pipeline.projection import build_incoming
from utils.sync.assignment_errors import SyncAssignmentConflict
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.batch_pipeline_intake import admit
from utils.batch_pipeline.contracts import ProjectionBinding, WorkItem, Priority, WorkResult

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def record_protocol_ready(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_RECORD_PROTOCOL_READY', 'true')


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'change,legacy_trigger',
    [
        (None, False),
        pytest.param(None, True, id='legacy-capture-end'),
        ('transcript', False),
        ('photo', False),
        ('opt_out', False),
        ('opt_out_registered', False),
        ('discard', False),
    ],
)
async def test_capture_end_hands_sealed_native_audio_to_batch_once(lane, monkeypatch, change, legacy_trigger):
    from database.batch_pipeline_store import FirestoreStore
    from database import conversation_finalization_jobs as jobs
    from utils.batch_pipeline import live as live_batch
    from utils.conversations import finalizer, home_step, transcribing_hold
    from utils.conversations.processing_trigger import ProcessingTrigger, trigger_for_finalization_job

    # The fixture uses an anonymous client in an isolated emulator project.
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    now = datetime.now(timezone.utc)
    cid, job_id = 'sealed-capture', 'leased-finalization'
    parent = lane.user.collection('conversations').document(cid)
    audio = [{'id': 'retained-audio', 'uid': lane.uid, 'conversation_id': cid, 'duration': 60, 'chunk_timestamps': []}]
    lane.user.update({'private_cloud_sync_enabled': True})
    parent.set(
        lane.conversations.encode_conversation_for_write(
            lane.uid,
            {
                'id': cid,
                'source': 'omi',
                'started_at': now - timedelta(minutes=1),
                'created_at': now - timedelta(minutes=1),
                'finished_at': now,
                'status': 'processing',
                'finalization_status': 'queued',
                'finalization_job_id': job_id,
                'finalization_revision': 1,
                'record_lane_owner': 'batch_live_v1',
                'record_audio_closed': True,
                'has_content': True,
                'private_cloud_sync_enabled': True,
                'audio_files': audio,
                'transcript_segments': [],
                'structured': {},
            },
            'standard',
        )
    )
    job_ref = lane.client.collection(jobs.FINALIZATION_JOBS_COLLECTION).document(job_id)
    job = {
        'uid': lane.uid,
        'conversation_id': cid,
        'finalization_revision': 1,
        'force_process': False,
        'status': 'leased',
        'lease_epoch': 1,
        'dispatch_generation': 1,
        'lease_expires_at': now + timedelta(minutes=5),
    }
    if not legacy_trigger:
        job['processing_trigger'] = ProcessingTrigger.CAPTURE_END.value
    job_ref.set(job)
    trigger = trigger_for_finalization_job(job)

    def read(owner, conversation, **kwargs):
        return get_conversation(owner, conversation, firestore_client=lane.client, **kwargs)

    def forbid_intelligence(*args, **kwargs):
        pytest.fail('an empty sealed preview must not enter enrichment')

    # Keep real read hydration, the finalizer and both Firestore write owners.
    monkeypatch.setattr(finalizer.conversations_db, 'get_conversation', read)
    monkeypatch.setattr(live_batch, 'observe_admitted', lambda *_: None)
    monkeypatch.setattr(finalizer, 'await_meeting_evidence', AsyncMock(return_value='not_applicable'))
    monkeypatch.setattr(finalizer, 'warm_rollout_cohorts', AsyncMock())
    monkeypatch.setattr(finalizer, 'process_conversation', forbid_intelligence)
    monkeypatch.setattr(jobs, 'stop_quiet_check_for_conversation', lambda *args, **kwargs: None)
    monkeypatch.setattr(jobs, 'invalidate_people_stats_cache', lambda *_: None)

    batch_collection = lane.client.collection('batch_pipeline_dev_jobs')
    _, segment = record_identity(lane.uid, cid)
    batch_ref = batch_collection.document(segment)
    if change == 'opt_out_registered':
        assert live_batch.register_recording(
            lane.uid,
            parent.get().to_dict(),
            store=FirestoreStore('batch_pipeline_dev', firestore_client=lane.client),
        )
    previous = batch_ref.get()
    complete = finalizer.lifecycle_service.complete_server_batch_capture
    if change:

        def race(*args, **kwargs):
            if change == 'transcript':
                parent.update(
                    {
                        'transcript_segments': [{'text': 'Synthetic late speech', 'start': 0, 'end': 2}],
                        'transcript_segments_compressed': False,
                    }
                )
            elif change == 'photo':
                parent.update({'has_photos': True})
            elif change in {'opt_out', 'opt_out_registered'}:
                lane.user.update({'private_cloud_sync_enabled': False})
            else:
                parent.update({'discarded': True})
            return complete(*args, **kwargs)

        monkeypatch.setattr(finalizer.lifecycle_service, 'complete_server_batch_capture', race)

    async def finalize():
        return await finalizer.finalize_persisted_conversation(
            lane.uid, cid, finalization_job_id=job_id, dispatch_generation=1, lease_epoch=1, trigger=trigger
        )

    if change:
        result = await finalize()
    else:
        result, duplicate = await asyncio.gather(finalize(), finalize())
        assert duplicate is finalizer.ConversationFinalizationDisposition.completed
    row, job = parent.get().to_dict(), job_ref.get().to_dict()
    if change:
        assert row['status'] == 'processing' and row['audio_files'] == audio
        assert batch_ref.get().update_time == previous.update_time
        assert 'home_transcription_pending_at' not in row
        if change == 'transcript':
            assert row['transcript_segments'][0]['text'] == 'Synthetic late speech'
        elif change == 'photo':
            assert row['has_photos']
        if change in {'transcript', 'photo'}:
            assert result is finalizer.ConversationFinalizationDisposition.deferred
            assert job['status'] == 'queued' and job['attempt_count'] == 0
        else:
            assert result is finalizer.ConversationFinalizationDisposition.fenced
        return

    assert result is finalizer.ConversationFinalizationDisposition.completed
    assert row['status'] == row['finalization_status'] == 'completed'
    assert not row.get('discarded') and row['audio_files'] == audio
    assert 'server_batch_only' not in row and 'record_projection_revision' not in row
    wire = transcribing_hold.project(read(lane.uid, cid), now=now)
    assert wire['status'] == 'processing' and wire['structured']['title'] == 'Transcribing…'
    assert home_step.project(wire)['home_step'] == 'transcribing'
    assert job['status'] == job['fanout_status'] == 'completed'
    first = batch_ref.get()
    assert first.to_dict()['state'] == 'record_pending'
    assert first.to_dict()['conversation_id'] == cid
    assert await finalize() is finalizer.ConversationFinalizationDisposition.completed
    assert batch_ref.get().update_time == first.update_time
    assert [document.id for document in batch_collection.stream()] == [segment]


def native(lane, *, capture_at=1750000100, status='completed', private=True, custom=False):
    lane.payload['speech_spans'] = [{'start': 0.0, 'end': 4.0}]
    content, segment = record_identity(lane.uid, 'live-record')
    item = WorkItem(
        segment,
        lane.uid,
        capture_at,
        'gs://synthetic/audio#1',
        30,
        Priority.FRESH,
        conversation_id='live-record',
        privacy_generation=0,
    )
    binding = ProjectionBinding(
        lane.uid,
        'bp_' + content,
        content,
        (segment,),
        target_conversation_id='live-record',
        private_cloud_sync_enabled=private,
        data_protection_level='standard',
        record_origin=True,
        native_record=True,
    )
    live = build_incoming(item, binding, lane.payload)
    live.update(
        id='live-record',
        record_lane_owner='batch_live_v1',
        private_cloud_sync_enabled=private,
        uses_custom_stt=custom,
        status=status,
        record_audio_closed=True,
    )
    lane.user.update({'private_cloud_sync_enabled': private})
    lane.user.collection('conversations').document('live-record').set(
        lane.conversations.encode_conversation_for_write(lane.uid, live, 'standard')
    )
    return item, binding, live


def complete(lane, item, binding):
    admit(lane.store, [item], binding, 0, namespace=lane.store.namespace)
    lease = lane.queue.pull(0)[0]
    assert lane.queue.complete(WorkResult(item.segment_id, 'gs://synthetic/result#1'), lease.token, 1)
    lane.merge.commit_next(lane.uid, 2)


@pytest.mark.parametrize('engine', ['python', 'to_go', 'go'])
def test_finalize_racing_projection_and_replay_preserve_one_visible_record(lane, engine):
    owner = lane.client.collection(f'{lane.store.namespace}_owners').document(owner_key(lane.uid))
    owner.set({'batch_engine': engine, 'batch_engine_epoch': 7})
    item, binding, live = native(lane, status='processing')
    register_recording(lane.uid, live, store=lane.store, now=0)
    # Current admission requires completed finalization. Admit a completed row,
    # then reproduce a later finalizer race at the projection boundary.
    reference = lane.user.collection('conversations').document('live-record')
    with pytest.raises(ValueError, match='barrier not closed'):
        complete(lane, item, binding)
    reference.update({'status': 'completed'})
    complete(lane, item, binding)
    reference.update({'status': 'processing'})
    with pytest.raises(SyncAssignmentConflict, match='finalize'):
        lane.projector.project(item.segment_id)
    reference = lane.user.collection('conversations').document('live-record')
    reference.update({'status': 'completed'})
    result = lane.projector.project(item.segment_id)
    row = active_rows(lane)[0]
    assert row['id'] == 'live-record' and row['record_projection_revision'] == 1
    assert len(row['transcript_segments']) == 1
    assert row['transcript_segments'][0]['speaker_id_scope'].startswith('final:batch:')
    assert lane.projector.project(item.segment_id) == result
    assert len(active_rows(lane)) == 1 and active_rows(lane)[0]['record_projection_revision'] == 1
    accounting = lane.projector.store.prepare_accounting(binding, 3)
    assert accounting['seconds'] == 4 and accounting['completed'] and not accounting['updates']
    assert owner.get().get('batch_engine') == engine and owner.get().get('batch_engine_epoch') == 7


@pytest.mark.parametrize(
    'trigger,lease_mode,manual',
    [('client_finalize', 'off', True), ('client_finalize', 'serve', True), ('capture_end', 'off', False)],
)
@pytest.mark.parametrize('silent', [False, True])
def test_native_zero_preview_stop_wakes_v3_only_after_projection(
    lane, monkeypatch, trigger, lease_mode, manual, silent
):
    from config.record_audio import require_record_audio_barrier
    from database import conversation_finalization_jobs as jobs
    from utils.conversations.v3 import triggers

    monkeypatch.setenv('CONVERSATIONS_V3_BATCH_MANUAL_END', 'on')
    monkeypatch.setenv('RECORD_TOKEN_LEASE_MODE', lease_mode)
    monkeypatch.setenv('BATCH_PIPELINE_RECORD_PROTOCOL_READY', 'true')
    item, binding, live = native(lane, status='processing')
    cid, jid = 'live-record', 'finalize-live-record'
    row_ref = lane.user.collection('conversations').document(cid)
    job_ref = lane.client.collection(jobs.FINALIZATION_JOBS_COLLECTION).document(jid)
    patch = {
        'recording': True,
        'server_batch_only': True,
        'has_content': True,
        'server_batch_audio_start': item.capture_at,
        'server_batch_audio_end': item.capture_at + item.duration_seconds,
        'finished_at': datetime.fromtimestamp(item.capture_at + item.duration_seconds, timezone.utc),
        'finalization_job_id': jid,
        'finalization_revision': 1,
        'record_upload_revision': 7,
        'record_sealed_at': item.capture_at + item.duration_seconds,
        'transcript_segments': [],
        'transcript_segments_compressed': False,
    }
    row_ref.update(patch)
    capture = {**live, **patch}
    job_ref.set(
        {
            'uid': lane.uid,
            'conversation_id': cid,
            'status': 'leased',
            'dispatch_generation': 1,
            'lease_epoch': 1,
            'finalization_revision': 1,
            'fanout_status': 'pending',
            'processing_trigger': trigger,
        }
    )
    tasks = []
    monkeypatch.setattr(triggers, 'enqueue_named_task', lambda queue, url, key, body, **kw: tasks.append(key))
    assert register_recording(lane.uid, capture, store=lane.store, now=0)
    with pytest.raises(ValueError, match='barrier not closed'):
        complete(lane, item, binding)
    completed = jobs.firestore.transactional(jobs._complete_server_batch_capture_txn)(
        lane.client.transaction(), job_ref, row_ref, lane.uid, cid, capture, 1, 1, datetime.now(timezone.utc)
    )
    assert completed == 'completed'
    sealed = row_ref.get().to_dict()
    assert 'v3_manual_end' not in sealed
    admit(
        lane.store,
        [item],
        binding,
        0,
        namespace=lane.store.namespace,
        record_barrier=require_record_audio_barrier(sealed),
    )
    admitted = lane.client.collection(lane.store.namespace + '_jobs').document(item.segment_id).get().to_dict()
    assert admitted.get('record_input_upload_revision') == (7 if lease_mode == 'serve' else None)
    assert admitted.get('v3_native_manual_input_revision') == (7 if manual else None)
    lease = lane.queue.pull(0)[0]
    work = (
        WorkResult(item.segment_id, 'gs://synthetic/result#1', 'silence')
        if silent
        else WorkResult(item.segment_id, 'gs://synthetic/result#1')
    )
    assert lane.queue.complete(work, lease.token, 1)
    lane.merge.commit_next(lane.uid, 2)
    result = lane.projector.project(item.segment_id)
    assert lane.projector.project(item.segment_id) == result
    projected = active_rows(lane)[0]
    if silent:
        assert not projected.get('transcript_segments')
    else:
        assert projected['transcript_segments'][-1]['text'].strip().endswith('project.')
    assert bool(projected.get('v3_manual_end')) == manual
    if manual:
        assert projected['v3_pending'] is True
    assert sum('-native-ready-' in key for key in tasks) == int(manual)


async def test_allowance_held_recording_releases_and_publishes_one_transcript(lane, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from routers import conversations
    from tests.unit.test_batch_pipeline_artifacts import ObjectClient
    from utils import stt_cap_dispatch
    from utils.batch_pipeline import admission, allowance_hold, pump as pump_module
    from utils.batch_pipeline.artifact_policy import create_artifact_store
    from utils.batch_pipeline.contracts import PoolCapacity
    from utils.batch_pipeline.projection import Projector
    from utils.conversations import transcribing_hold

    monkeypatch.setenv('BATCH_PIPELINE_RECORD_PROTOCOL_READY', 'true')
    # Past the 24-hour queue wait, still inside the 72-hour historical boundary.
    item, binding, live = native(lane, capture_at=int(time.time()) - 48 * 3600)
    segment = item.segment_id
    captured = datetime.fromtimestamp(item.capture_at, timezone.utc)
    live.update(
        transcript_segments=[],
        structured={'title': '', 'overview': '', 'emoji': '', 'category': 'other'},
        home_transcription_pending_at=captured,
        home_transcription_deadline_at=captured + timedelta(hours=2),
    )
    reference = lane.user.collection('conversations').document(live['id'])
    reference.set(lane.conversations.encode_conversation_for_write(lane.uid, live, 'standard'))
    assert register_recording(lane.uid, live, store=lane.store, now=captured.timestamp())

    # Exercise the real HTTP list/detail readers against the fixture's namespace.
    app = FastAPI()
    app.include_router(conversations.router)
    app.dependency_overrides[conversations.auth.get_current_user_uid] = lambda: lane.uid
    monkeypatch.setattr(transcribing_hold, 'current_stage', lambda: 'dev')
    monkeypatch.setattr(transcribing_hold, '_open_admission_store', lambda _: lane.store)

    def read_wire():
        with TestClient(app) as client, monkeypatch.context() as scope:
            scope.setattr(lane.conversations, 'get_conversation', get_conversation)
            listed = client.get('/v1/conversations')
            detail = client.get(f"/v1/conversations/{live['id']}")
        assert listed.status_code == detail.status_code == 200, (listed.text, detail.text)
        [home] = listed.json()
        return home, detail.json()

    # The object transport is synthetic. The artifact store encrypts, registers,
    # generation-pins and authorizes each read.
    objects = ObjectClient()
    artifacts = create_artifact_store(
        lane.store, objects, 'synthetic-batch-bucket', b'synthetic-master-key-0123456789012345'
    )
    audio = frozen_manifest(lane, SimpleNamespace(items=[item], binding=binding))
    item = replace(item, audio_uri=artifacts.stage_audio(item, audio), requires_compute_admission=True)
    [(source_key, source_object)] = list(objects.objects.items())
    assert audio not in source_object[1]
    intake = {'owner_id': lane.uid, 'lane': 'backfill', 'total_audio_seconds': item.duration_seconds}
    assert (
        admit(
            lane.store,
            [item],
            binding,
            time.time(),
            namespace=lane.store.namespace,
            intake=intake,
            require_artifacts=True,
        )['outcome']
        == 'batch'
    )

    def read_job():
        return lane.store.run(lambda tx: tx.get('jobs', segment))

    eligible = False

    def funded_allowance(*args, **kwargs):
        reason = 'plan_within_allowance' if eligible else 'plan_allowance_exhausted'
        return SimpleNamespace(managed=eligible, reason=reason)

    monkeypatch.setenv('BATCH_ALLOWANCE_PARK_ENABLED', 'true')
    monkeypatch.setenv('STT_CAP_OFFLINE_ENFORCEMENT', 'true')
    monkeypatch.setenv('SYNC_BACKFILL_ADMISSION_LIMITS', 'false')
    monkeypatch.setattr(stt_cap_dispatch, 'funded_allowance', funded_allowance)
    monkeypatch.setattr(allowance_hold, 'get_data_plane_firestore_client', lambda: lane.client)

    def authorize(leases):
        return asyncio.run(
            admission.authorize(
                lane.store, [{'segment_id': lease.item.segment_id, 'token': lease.token} for lease in leases]
            )
        )

    class Worker:
        calls = 0

        def process_batch(self, items, *, authorize_dispatch):
            self.calls += 1
            [work] = items
            assert work.segment_id == segment and artifacts.fetch_audio(work) == audio
            assert authorize_dispatch({segment}) == {segment: None}
            return [WorkResult(segment, artifacts.persist_result(work, lane.payload))]

    worker = Worker()
    pump = pump_module.Pump(
        lane.queue, worker, capacity=lambda: PoolCapacity(time.time(), 1), authorize_compute=authorize
    )
    controller = allowance_hold.AllowanceHolds(lane.store, allowance_hold.entitlement)
    assert await pump.run_once() == 0
    held_job = read_job()
    assert held_job['state'] == 'allowance_held'
    assert held_job['compute_decision']['reason'] == 'allowance_exhausted'
    assert held_job['attempt'] == worker.calls == 0
    assert objects.objects[source_key] == source_object
    for row in read_wire():
        assert row['id'] == live['id']
        assert row['transcription_admission'] == 'allowance_held'
        assert row['transcription_wait'] == 'overdue'
        assert not row.get('transcript_segments')
    assert await pump.run_once() == 0

    # Skip the polling interval while preserving the real owner-generation
    # transaction, readiness timestamps and leases.
    monkeypatch.setattr(allowance_hold, 'CHECK_SECONDS', 0)
    assert controller.tick(time.time()) == 0
    lane.user.update({'subscription': {'plan': 'plus', 'status': 'active'}})
    eligible = True
    assert controller.tick(time.time()) == 1
    assert read_job()['state'] == 'ready'
    assert read_job()['audio_uri'] == item.audio_uri
    home, detail = read_wire()
    assert home['home_step'] == 'transcribing'
    for row in (home, detail):
        assert row['transcription_admission'] == 'processing'
        assert row['status'] == 'processing'
        assert row.get('transcription_wait') is None
    assert controller.tick(time.time()) == 0
    assert await pump.run_once() == 1
    assert worker.calls == 1 and read_job()['attempt'] == 1

    projector = Projector(
        lane.store,
        artifacts.load_result,
        fetch_audio=artifacts.fetch_audio,
        publish=lambda _, result: lane.published.append(result),
    )
    result = projector.project(segment)
    assert result['outcome'] == 'success' and result['failed_segments'] == 0
    assert lane.published == [result]
    tasks_at_completion = list(lane.tasks)
    [row] = active_rows(lane)
    assert row['id'] == live['id'] and row['record_projection_revision'] == 1
    assert [entry['text'] for entry in row['transcript_segments']] == ['We discussed the project.']
    assert projector.status(lane.uid, binding.content_id)['status'] == 'completed'
    home, detail = read_wire()
    for view in (home, detail):
        assert view['id'] == live['id']
        assert view.get('transcription_admission') is None
    assert [entry['text'] for entry in detail['transcript_segments']] == ['We discussed the project.']
    assert projector.project(segment) == result
    assert await pump.run_once() == controller.tick(time.time()) == 0
    [replayed] = active_rows(lane)
    assert replayed['record_projection_revision'] == 1
    assert replayed['transcript_segments'] == row['transcript_segments']
    assert read_wire() == (home, detail)
    # The completion signal can be redelivered, with the same result.
    assert all(published == result for published in lane.published)
    assert worker.calls == 1
    assert tasks_at_completion and lane.tasks == tasks_at_completion
    assert objects.objects[source_key] == source_object


def test_concurrent_wal_and_record_admission_share_one_obligation(lane):
    item, binding, live = native(lane)
    register_recording(lane.uid, live, store=lane.store, now=0)
    # The upload fence resolves to the native immutable record identity; two
    # independent reconcilers/requests can lose replies without enqueueing twins.
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(
            pool.map(lambda _: admit(lane.store, [item], binding, 1, namespace=lane.store.namespace), range(2))
        )
    assert outcomes == [{'outcome': 'batch', 'job_id': binding.job_id}] * 2
    jobs = list(lane.client.collection(lane.store.namespace + '_jobs').stream())
    assert len(jobs) == 1 and jobs[0].to_dict()['state'] == 'ready'


@pytest.mark.parametrize('change', ['custom', 'consent', 'e2ee', 'deleted'])
def test_current_privacy_fences_record_before_enqueue(lane, change):
    item, binding, live = native(lane)
    if change == 'custom':
        lane.user.collection('conversations').document('live-record').update({'uses_custom_stt': True})
    elif change == 'consent':
        lane.user.collection('conversations').document('live-record').update({'private_cloud_sync_enabled': False})
    elif change == 'e2ee':
        lane.user.update({'data_protection_level': 'e2ee'})
    else:
        lane.user.collection('deleted_conversations').document('live-record').set({'deleted': True})
    with pytest.raises(BatchPrivacyBlocked):
        register_recording(lane.uid, live, store=lane.store, now=0)
    assert not list(lane.client.collection(lane.store.namespace + '_jobs').stream())


async def test_real_wal_upload_race_and_rollback_replay_use_record_receipt(lane, monkeypatch, tmp_path):
    import asyncio
    import json
    import struct
    from utils.batch_pipeline import live_upload
    from utils.batch_pipeline.audio import audio_unit

    item, binding, live = native(lane)
    register_recording(lane.uid, live, store=lane.store, now=0)
    admit(
        lane.store,
        [item],
        binding,
        0,
        namespace=lane.store.namespace,
        intake={
            'owner_id': lane.uid,
            'owner_key': owner_key(lane.uid),
            'content_id': binding.content_id,
            'conversation_id': 'live-record',
            'segment_ids': [item.segment_id],
            'total_files': 1,
            'lane': 'fresh',
        },
    )
    monkeypatch.setattr(live_upload, 'FirestoreStore', lambda *_: lane.store)
    monkeypatch.setattr(live_upload, 'current_stage', lambda: 'local')
    pcm = b'\x01\x00' * 16000
    wav = audio_unit(1750000100, pcm * 30).wav
    calls = []
    artifacts = SimpleNamespace(fetch_audio=lambda _: calls.append('fetch') or wav)
    monkeypatch.setattr(live_upload, 'artifacts_for', lambda _: artifacts)
    paths = []
    for index in range(2):
        directory = tmp_path / str(index)
        directory.mkdir()
        path = directory / 'audio_omi_pcm16_16000_1_fs160_1750000100.bin'
        path.write_bytes((len(pcm).to_bytes(4, 'little') + pcm) * 30)
        paths.append(str(path))
    kwargs = dict(
        uid=lane.uid,
        conversation_id='live-record',
        content_id='wal-content',
        source='omi',
        client_device_id=None,
        loaded_conversation=live,
    )
    responses = await asyncio.gather(
        *(live_upload.registered_record_response(paths=[path], **kwargs) for path in paths)
    )
    assert all(response.status_code == 202 for response in responses)
    assert {json.loads(response.body)['job_id'] for response in responses} == {binding.job_id}
    assert len(list(lane.client.collection(lane.store.namespace + '_jobs').stream())) == 1
    monkeypatch.setenv('BATCH_PIPELINE_ENABLED', 'false')
    monkeypatch.setenv('BATCH_PIPELINE_LIVE_ADMISSION_ENABLED', 'false')
    monkeypatch.setattr(artifacts, 'fetch_audio', lambda _: pytest.fail('replay read expired audio'))
    replay = await live_upload.registered_record_response(paths=[paths[0]], **kwargs)
    assert replay.status_code == 202 and json.loads(replay.body)['job_id'] == binding.job_id


async def test_pre_enable_capture_holds_wal_until_finalizer_reserves_owner(lane, monkeypatch):
    from utils.batch_pipeline import live_upload
    from database.conversations import claim_record_lane_owner

    item, binding, live = native(lane, status='processing')
    reference = lane.user.collection('conversations').document('live-record')
    reference.update({'record_lane_owner': None, 'language': 'en'})
    monkeypatch.setenv('BATCH_PIPELINE_LIVE_ADMISSION_ENABLED', 'true')
    monkeypatch.setattr(live_upload, 'FirestoreStore', lambda *_: lane.store)
    response = await live_upload.registered_record_response(
        uid=lane.uid,
        conversation_id='live-record',
        content_id='early-wal',
        paths=[],
        source='omi',
        client_device_id=None,
    )
    assert response.status_code == 503
    assert not list(lane.client.collection(lane.store.namespace + '_jobs').stream())
    snapshot = reference.get()
    assert (
        claim_record_lane_owner(
            lane.uid, 'live-record', 'batch_live_v1', snapshot.update_time, firestore_client=lane.client
        )
        is not None
    )
    register_recording(lane.uid, live, store=lane.store, now=0)
    # Ownership alone cannot bypass the current completed-finalization barrier.
    with pytest.raises(ValueError, match='barrier not closed'):
        admit(lane.store, [item], binding, 0, namespace=lane.store.namespace)
    reference.update({'status': 'completed'})
    admit(lane.store, [item], binding, 0, namespace=lane.store.namespace)
    jobs = list(lane.client.collection(lane.store.namespace + '_jobs').stream())
    assert len(jobs) == 1 and jobs[0].to_dict()['state'] == 'ready'


@pytest.mark.parametrize('batch_enabled,owner', [(False, 'legacy_final_pass_v1'), (True, 'batch_sync_v1')])
async def test_enabled_wal_routing_fences_existing_dispatcher_against_native_twin(
    lane, monkeypatch, batch_enabled, owner
):
    from utils.batch_pipeline import live_upload, live as admission

    # Enabled in-progress captures deliberately hold WALs for native reservation.
    # A finalized unowned row can instead freeze its existing upload dispatcher.
    native(lane)
    reference = lane.user.collection('conversations').document('live-record')
    reference.update({'record_lane_owner': None, 'language': 'en'})
    monkeypatch.setenv('BATCH_PIPELINE_ENABLED', str(batch_enabled).lower())
    monkeypatch.setenv('BATCH_PIPELINE_LIVE_ADMISSION_ENABLED', 'true')
    monkeypatch.setattr(live_upload, 'FirestoreStore', lambda *_: lane.store)
    response = await live_upload.registered_record_response(
        uid=lane.uid,
        conversation_id='live-record',
        content_id='pre-enable-wal',
        paths=[],
        source='omi',
        client_device_id=None,
    )
    expected = live_upload.RecordUploadRoute.BATCH if batch_enabled else live_upload.RecordUploadRoute.LEGACY
    assert response is expected  # Existing dispatcher keeps its route through cohort changes.
    monkeypatch.setenv('BATCH_PIPELINE_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_LIVE_ADMISSION_ENABLED', 'true')
    row = reference.get().to_dict()
    assert row['record_lane_owner'] == owner
    assert admission.reserve_recording(lane.uid, row) == owner
    assert not admission.register_recording(lane.uid, row, store=lane.store, now=0)
    assert not list(lane.client.collection(lane.store.namespace + '_jobs').stream())
    monkeypatch.setenv('BATCH_PIPELINE_ENABLED', str(not batch_enabled).lower())
    replay = await live_upload.registered_record_response(
        uid=lane.uid,
        conversation_id='live-record',
        content_id='pre-enable-wal',
        paths=[],
        source='omi',
        client_device_id=None,
    )
    assert replay is expected


def test_desktop_upload_projects_into_existing_from_segments_record(lane):
    item, binding, live = native(lane)
    target = lane.user.collection('conversations').document('live-record')
    target.update({'record_lane_owner': None, 'source': 'desktop'})
    binding = replace(binding, native_record=False, source='desktop')
    playback = []
    lane.projector.playback = lambda item, canonical: playback.append(canonical)
    complete(lane, item, binding)
    result = lane.projector.project(item.segment_id)
    assert result['updated_memories'] == ['live-record']
    assert playback == ['live-record']
    row = active_rows(lane)[0]
    assert row['record_lane_owner'] == 'batch_sync_v1'
    assert row['record_projection_revision'] == 1
    assert len(row['transcript_segments']) == 1


def test_stale_finalizer_and_late_socket_cannot_overwrite_record(lane):
    from models.conversation import Conversation

    item, binding, live = native(lane)
    # Internal markers do not round-trip through the public model dump. The
    # canonical finalizer must retain both the route and pusher's close receipt.
    processed = Conversation(**live).model_dump()
    # The completed finalizer must satisfy main's kept-summary receipt fence;
    # this case tests stale record ownership, not empty summary acceptance.
    processed['structured']['overview'] = 'Synthetic finalized summary.'
    assert 'record_lane_owner' not in processed
    assert lane.conversations.persist_processing_result_with_lifecycle(lane.uid, processed)
    current = lane.user.collection('conversations').document('live-record').get().to_dict()
    assert current['record_lane_owner'] == 'batch_live_v1' and current['record_audio_closed']
    register_recording(lane.uid, live, store=lane.store, now=0)
    complete(lane, item, binding)
    lane.projector.project(item.segment_id)
    assert not lane.conversations.persist_processing_result_with_lifecycle(lane.uid, dict(live))
    assert not lane.conversations.update_conversation_segments(
        lane.uid,
        'live-record',
        live['transcript_segments'],
        live_segments=live['transcript_segments'],
        firestore_client=lane.client,
        return_segments=True,
    )
    assert active_rows(lane)[0]['record_projection_revision'] == 1


@pytest.mark.parametrize('contended', [False, True])
def test_true_vad_silence_replaces_unprotected_provisional_speech(lane, monkeypatch, contended):
    monkeypatch.setenv('BATCH_PIPELINE_RECORD_PROTOCOL_READY', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_CONTENTION_ENABLED', str(contended).lower())
    if contended:
        redis = fakeredis.FakeRedis()
        monkeypatch.setattr(projection_claims, '_redis_client', lambda: redis)
        assign = lane.projector.assign_record_silence

        def lost_reply(item, binding, session, **kwargs):
            assign(item, binding, session, **kwargs)
            # The receipt committed; surface a competing projector's replay
            # before completion and verify the remaining obligations resume.
            lane.projector.store.check(session)

        monkeypatch.setattr(lane.projector, 'assign_record_silence', lost_reply)
    item, binding, live = native(lane)
    job_id = 'synthetic-finalizer'
    lane.user.collection('conversations').document(live['id']).update(
        {'finalization_job_id': job_id, 'finalization_revision': 1, 'finalization_status': 'queued'}
    )
    finalizer = lane.client.collection('conversation_finalization_jobs').document(job_id)
    finalizer_receipt = {
        'uid': lane.uid,
        'conversation_id': live['id'],
        'finalization_revision': 1,
        'status': 'completed',
        'terminal_outcome': 'success',
        'finalization_outcome': 'server_batch_capture',
        'fanout_status': 'completed',
    }
    finalizer.set(finalizer_receipt)
    register_recording(lane.uid, live, store=lane.store, now=0)
    admit(lane.store, [item], binding, 0, namespace=lane.store.namespace)
    lease = lane.queue.pull(0)[0]
    assert lane.queue.complete(WorkResult(item.segment_id, 'gs://synthetic/silence#1', 'silence'), lease.token, 1)
    lane.merge.commit_next(lane.uid, 2)
    result = lane.projector.project(item.segment_id)
    row = active_rows(lane)[0]
    assert result['updated_memories'] == ['live-record']
    assert row['record_projection_revision'] == 1 and not row['transcript_segments']
    assert empty_transcription.terminal(row)
    assert row['finalization_status'] == 'completed'
    assert 'summary_projection_finalization' not in row
    assert finalizer.get().to_dict() == finalizer_receipt


@pytest.mark.parametrize('origin', ['words', 'recording'])
def test_a_silent_recording_keeps_uploaded_words(lane, origin):
    from database.conversations import is_visible_conversation

    item, binding, live = native(lane)
    ref = lane.user.collection('conversations').document(live['id'])
    # Words a client sends carry no provider scope or store.
    for line in live['transcript_segments']:
        for key in ('speaker_id_scope', 'provider_speaker', 'provider_segment_id'):
            line.pop(key, None)
    if origin == 'words':
        live['external_data'] = {'from_segments_client_session_id': 'client-session'}
    ref.set(lane.conversations.encode_conversation_for_write(lane.uid, dict(live), 'standard'))
    before = active_rows(lane)[0]
    register_recording(lane.uid, live, store=lane.store, now=0)
    admit(lane.store, [item], binding, 0, namespace=lane.store.namespace)
    lease = lane.queue.pull(0)[0]
    assert lane.queue.complete(WorkResult(item.segment_id, 'gs://synthetic/silence#1', 'silence'), lease.token, 1)
    lane.merge.commit_next(lane.uid, 2)
    lane.projector.project(item.segment_id)
    row = active_rows(lane)[0]
    assert before['transcript_segments']
    if origin == 'recording':  # The provisional words of a recording still give way to a silent result.
        assert row['record_projection_revision'] == 1 and not row['transcript_segments']
        return
    words = [[(line['id'], line['text']) for line in found['transcript_segments']] for found in (before, row)]
    assert words[0] == words[1]
    assert row['has_content'] and row['record_projection_revision'] == 1
    assert is_visible_conversation(row, hide_home=True, presentation=True)


def test_native_record_preserves_real_correction_translation_and_manual_receipt(lane):
    from database import review_store
    from utils.agent_capabilities import transcripts

    item, binding, live = native(lane)
    original = live['transcript_segments'][0]
    original.update(
        person_id='synthetic-person',
        speaker_label_source='manual',
        speaker_id_scope='live:synthetic',
        translations=[{'lang': 'fr', 'text': 'Synthetic translation.'}],
    )
    live.update(
        has_transcript_corrections=True,
        manual_speaker_assignments={'segments': {original['id']: {'person_id': 'synthetic-person', 'is_user': False}}},
    )
    target = lane.user.collection('conversations').document('live-record')
    target.set(lane.conversations.encode_conversation_for_write(lane.uid, live, 'standard'))
    correction = {
        'segment_id': original['id'],
        'segment_index': 0,
        'start': original['start'],
        'before': 'project',
        'after': 'plan',
        'kind': 'word',
        'source': 'human',
        'change_id': 'synthetic-edit',
        'undone': False,
    }
    overlay = review_store.encode_doc(lane.uid, {'source': [correction]})
    correction_ref = lane.user.collection('transcript_corrections').document('live-record')
    correction_ref.set(overlay)
    register_recording(lane.uid, live, store=lane.store, now=0)
    complete(lane, item, binding)
    lane.projector.project(item.segment_id)
    row = active_rows(lane)[0]
    stored = row['transcript_segments'][0]
    assert row['id'] == 'live-record' and len(row['transcript_segments']) == 1
    for field in ('id', 'text', 'translations', 'person_id', 'speaker_label_source'):
        assert stored[field] == original[field]
    assert stored['speaker_id_scope'].startswith('final:batch:')
    projected = transcripts.project(lane.uid, row, firestore_client=lane.client)
    assert projected['transcript_segments'][0]['text'] == 'We discussed the plan.'
    assert correction_ref.get().to_dict() == overlay


def test_inflight_recording_and_legacy_final_pass_cas_choose_exactly_one_owner(lane):
    item, binding, live = native(lane, status='processing')
    ref = lane.user.collection('conversations').document('live-record')
    ref.update({'record_lane_owner': None})
    revision = ref.get().update_time
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(
            pool.map(
                lambda owner: lane.conversations.claim_record_lane_owner(lane.uid, 'live-record', owner, revision),
                ['batch_live_v1', 'legacy_final_pass_v1'],
            )
        )
    assert sum(result is not None for result in outcomes) == 1
    assert ref.get().to_dict()['record_lane_owner'] in {'batch_live_v1', 'legacy_final_pass_v1'}


def test_enablement_reserves_already_inflight_capture_from_loaded_revision(lane, monkeypatch):
    from utils.batch_pipeline.live import reserve_recording

    item, binding, live = native(lane, status='processing')
    ref = lane.user.collection('conversations').document('live-record')
    ref.update({'record_lane_owner': None})
    snapshot = ref.get()
    loaded = dict(live, record_lane_owner=None, language='en', updated_at=snapshot.update_time)
    monkeypatch.setenv('BATCH_PIPELINE_LIVE_ADMISSION_ENABLED', 'true')
    assert reserve_recording(lane.uid, loaded) == 'batch_live_v1'
    assert ref.get().to_dict()['record_lane_owner'] == 'batch_live_v1'


@pytest.mark.parametrize('kind', ['words_sync_on', 'words_without_a_session', 'words_sync_off', 'recording'])
def test_only_a_recording_is_reserved_for_batch(lane, monkeypatch, kind):
    from database.conversations import is_visible_conversation
    from utils.batch_pipeline.live import reserve_recording
    from utils.conversations import smart_merge
    from utils.conversations.processing_trigger import ProcessingTrigger

    _, _, live = native(lane, status='processing', private=kind != 'words_sync_off')
    ref = lane.user.collection('conversations').document('live-record')
    external = {
        'recording': None,
        'words_without_a_session': {'capture_evidence': {'version': 1, 'origin': 'from_segments'}},
    }.get(kind, {'from_segments_client_session_id': 'client-session'})
    now = datetime.now(timezone.utc)
    ref.update(
        {
            'record_lane_owner': None,
            'record_audio_closed': None,
            'language': 'en',
            'external_data': external,
            'structured': {'title': 'Dentist booking', 'overview': 'Booked the dentist.'},
            'started_at': now - timedelta(seconds=40),
            'finished_at': now - timedelta(seconds=20),
        }
    )
    snapshot = ref.get()
    loaded = {**snapshot.to_dict(), 'id': 'live-record', 'updated_at': snapshot.update_time}
    words = snapshot.to_dict()['transcript_segments']
    monkeypatch.setenv('BATCH_PIPELINE_LIVE_ADMISSION_ENABLED', 'true')
    owner = reserve_recording(lane.uid, loaded)
    registered = register_recording(lane.uid, loaded, store=lane.store, now=0)
    ref.update({'status': 'completed'})
    row = ref.get().to_dict()
    jobs = list(lane.client.collection(lane.store.namespace + '_jobs').stream())
    recorded = kind == 'recording'
    assert (owner, registered, len(jobs)) == (('batch_live_v1', True, 1) if recorded else (None, False, 0))
    assert row.get('record_lane_owner') == ('batch_live_v1' if recorded else None)
    assert words and row['transcript_segments'] == words
    # The finalizer offers what it loaded to the conversation before it. A reserved recording waits instead.
    offered = []
    monkeypatch.setattr(smart_merge, 'decide_and_apply', lambda *args, **_: offered.append(args) or False)
    asyncio.run(
        smart_merge.smart_merge_step(
            lane.uid, 'live-record', loaded, trigger=ProcessingTrigger.CLIENT_FINALIZE, owner='synthetic'
        )
    )
    assert len(offered) == (0 if recorded else 1)
    # A short conversation waiting for batch is held back from lists; words that are already here are not.
    assert is_visible_conversation(row, hide_home=True) is (not recorded)


def test_native_reference_proof_outlives_gpu_result_for_first_late_wal(lane):
    from datetime import timedelta

    item, binding, live = native(lane)
    register_recording(lane.uid, live, store=lane.store, now=0)
    complete(lane, item, binding)
    refs = lane.client.collection(lane.store.namespace + '_artifacts')
    for kind in ('audio', 'results'):
        refs.document(kind).set(
            {
                'segment_id': item.segment_id,
                'owner_id': lane.uid,
                'owner_key': owner_key(lane.uid),
                'kind': kind,
                'uri': 'gs://synthetic/proof#1',
            }
        )
    lane.projector.project(item.segment_id)
    audio = refs.document('audio').get().to_dict()['cleanup_after']
    result = refs.document('results').get().to_dict()['cleanup_after']
    assert audio - result == timedelta(days=44)


def test_registered_nonterminal_stt_is_not_settled_by_summary_exhaustion(lane):
    item, binding, live = native(lane)
    pending = datetime(2026, 11, 15, 15, tzinfo=timezone.utc)
    live.update(
        transcript_segments=[],
        structured={},
        summary_blocked_reason='empty_output_exhausted',
        summary_output_present=False,
        home_transcription_pending_at=pending,
        server_batch_audio_received=True,
    )
    lane.user.collection('conversations').document('live-record').set(
        lane.conversations.encode_conversation_for_write(lane.uid, live, 'standard')
    )
    assert register_recording(lane.uid, live, store=lane.store, now=0)
    job = lane.projector.store.ref('jobs', item.segment_id).get().to_dict()
    assert job['state'] == 'record_pending'
    assert not empty_transcription.terminal(active_rows(lane)[0])


@pytest.mark.parametrize('engine', ['to_go', 'go'])
def test_native_claim_and_python_admission_have_one_winner(lane, engine):
    from threading import Barrier
    from utils.batch_pipeline import go_native_record

    item, binding, row = native(lane)
    row['record_upload_revision'] = 1
    lane.user.collection('conversations').document(row['id']).update({'record_upload_revision': 1})
    assert register_recording(lane.uid, row, store=lane.store, now=0)
    owner = lane.client.collection(f'{lane.store.namespace}_owners').document(owner_key(lane.uid))
    owner.set({'batch_engine': engine, 'batch_engine_epoch': 7})
    marker = {'engine_epoch': 7, 'handle': 'bp_go_' + 'a' * 64, 'claim_token': 'one', 'upload_revision': 1}
    start = Barrier(2, timeout=10)

    def claim():
        start.wait()
        return getattr(go_native_record, '_claim')(
            lane.store, lane.uid, binding.content_id, item.segment_id, marker, 1, None, None, lease_until=601
        )

    with ThreadPoolExecutor(max_workers=1) as pool:
        go = pool.submit(claim)
        start.wait()
        python = admit(lane.store, [item], binding, 1, namespace=lane.store.namespace)
        winner = go.result(timeout=30)
    job = lane.store.run(lambda tx: tx.get('jobs', item.segment_id))
    ledger = lane.store.run(lambda tx: tx.get('content', f'{lane.uid}/{binding.content_id}'))
    if winner == 'claimed':
        assert python == {'outcome': 'busy', 'job_id': marker['handle']}
        assert job['state'] == 'record_pending' and ledger['claim_token'] == marker['claim_token']
        assert not owner.get().to_dict().get('revision')
    else:
        assert winner == 'python' and python == {'outcome': 'batch', 'job_id': binding.job_id}
        assert job['state'] == 'ready' and ledger['job_id'] == binding.job_id
        assert owner.get().get('revision') == 1
