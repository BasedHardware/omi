"""Serving compositions against real loopback transactions and generation-pinned encrypted files."""

import base64
import json
import os
import time
from contextlib import nullcontext
from dataclasses import asdict
from uuid import uuid4

import pytest
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore

from database import fsr_read_cache, llm_usage, monthly_usage_totals
from database.pendant_journal_erasure import erase_owner
from database.pendant_journal_page import IntakeDenied
from utils import fair_use
from utils.batch_pipeline import cap_hold_admission, go_session
from utils.sync import cap_hold_recovery, cap_hold_reservations as reservations
from utils.batch_pipeline import pendant_journal_service as service
from utils.batch_pipeline import pendant_journal_worker as worker
from utils.batch_pipeline.pendant_journal_wire import Source, encode, manifest
from utils.other.local_storage import LocalStorageClient

pytestmark = pytest.mark.skipif(
    not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith('127.0.0.1:'), reason='requires loopback Firestore'
)


@pytest.fixture
def serving(monkeypatch, tmp_path):
    from utils.other import storage

    project = os.environ['GOOGLE_CLOUD_PROJECT']
    assert project.startswith('demo-')
    client = firestore.Client(project=project, credentials=AnonymousCredentials())
    bucket = LocalStorageClient(tmp_path).bucket('demo-raw')
    uid = 'fixture-' + uuid4().hex
    client.collection('users').document(uid).set(
        {
            'private_cloud_sync_enabled': True,
            'data_protection_level': 'enhanced',
            'store_recording_permission': True,
            'subscription': {'plan': 'unlimited', 'status': 'active', 'current_period_end': int(time.time()) + 86400},
        }
    )
    from utils.other import local_storage

    monkeypatch.setenv('BUCKET_BATCH_PIPELINE', 'demo-batch')
    monkeypatch.setattr(local_storage, 'create_storage_client', lambda: LocalStorageClient(tmp_path))
    import config.batch_pipeline_pendant_journal as journal_config

    monkeypatch.setattr(journal_config, 'ENROLLMENT_UNLOCKED', True)
    monkeypatch.setenv('PENDANT_JOURNAL_ENROLL_PERCENT', '100')
    monkeypatch.setenv('OMI_ENV_STAGE', 'offline')
    monkeypatch.setattr(service, 'get_data_plane_firestore_client', lambda: client)
    monkeypatch.setattr(storage, 'get_private_cloud_sync_bucket', lambda: bucket)
    yield uid, Source('ab' * 32, uuid4().hex), client, bucket
    client.close()


def message(source, gen, start=0):
    extent, raw = encode(source, start, (b'\xf8\xff\xfe',) * 50)
    return {
        'version': 1,
        'operation': 'put',
        'epoch': source.epoch,
        'device': source.device,
        'generation': gen,
        'leaves': [{**asdict(extent), 'body': base64.b64encode(raw).decode()}],
        'manifest': manifest(source, (extent,)),
    }


@pytest.mark.asyncio
async def test_registered_replay_worker_and_generation_erase(serving, monkeypatch):
    uid, source, client, bucket = serving
    receipt = service.capability(uid, source)
    assert receipt == service.capability(uid, source)
    assert receipt['release'] is False
    data = json.dumps(message(source, receipt['generation'])).encode()
    answer = service.dispatch(uid, data, 'socket')
    assert answer['leaves'][0]['state'] == 'stored'
    monkeypatch.setenv('PENDANT_JOURNAL_ENROLL_PERCENT', '0')
    with pytest.raises(IntakeDenied):
        service.capability(uid, source)
    assert service.capability(uid)['replay']
    # Disabling enrollment also holds the already-registered epoch; the phone keeps its copy.
    with pytest.raises(IntakeDenied, match='enrollment disabled'):
        service.dispatch(uid, data, 'upload')
    monkeypatch.setenv('PENDANT_JOURNAL_ENROLL_PERCENT', '100')
    assert service.dispatch(uid, data, 'upload') == answer
    queue = client.collection('pendant_journal_dispatch_dev')
    [pending] = [entry for entry in queue.stream() if entry.get('uid') == uid]

    async def admit(principal, key, work, extents, registered_at, store):
        assert principal == uid and len(list(worker.units(source, extents, registered_at, 60))) == 1
        store.run(lambda view: view.put('intakes', work, {'owner_id': uid}))
        return True

    await worker.process(client, 'dev', pending, bucket=bucket, submit=admit)
    assert not pending.reference.get().exists
    assert client.collection('batch_pipeline_test_pendant_journal_intakes').document(pending.id).get().exists
    erase_owner(uid, client=client, bucket=bucket, revoke=True)
    assert all(blob.download_as_bytes() == b'omi.pendant.erased.v1' for blob in bucket.list_blobs())
    with pytest.raises(IntakeDenied):
        service.dispatch(uid, data, 'upload')
    client.collection('users').document(uid).update({'store_recording_permission': True})
    monkeypatch.setenv('PENDANT_JOURNAL_ENROLL_PERCENT', '100')
    assert service.capability(uid, source)['generation'] > receipt['generation']
    erase_owner(uid, client=client, bucket=bucket, expected=receipt['generation'])
    assert service.capability(uid)['replay']


@pytest.mark.asyncio
async def test_erase_between_archive_read_and_batch_admission(serving):
    uid, source, client, bucket = serving
    gen = service.capability(uid, source)['generation']
    service.dispatch(uid, json.dumps(message(source, gen)).encode(), 'upload')
    [pending] = [d for d in client.collection('pendant_journal_dispatch_dev').stream() if d.get('uid') == uid]

    async def interrupted(principal, key, work, extents, registered_at, store):
        erase_owner(uid, client=client, bucket=bucket, revoke=True)
        store.run(lambda tx: tx.put('intakes', work, {'owner_id': uid}))
        pytest.fail('stale generation was allowed to commit')

    with pytest.raises(IntakeDenied):
        await worker.process(client, 'dev', pending, bucket=bucket, submit=interrupted)
    assert not client.collection('batch_pipeline_test_pendant_journal_intakes').document(pending.id).get().exists


def test_delete_recordings_closes_batch_reader_and_staged_only_copy(serving, tmp_path):
    from dataclasses import replace
    from urllib.parse import urlsplit

    from config.batch_pipeline import Priority
    from database.batch_pipeline_privacy import BatchPrivacyBlocked
    from database.batch_pipeline_store import FirestoreStore
    from utils.batch_pipeline.artifact_policy import create_artifact_store
    from utils.batch_pipeline.contracts import WorkItem
    from utils.batch_pipeline.retention import batch_artifact_authorize

    uid, source, client, original_bucket = serving
    gen = service.capability(uid, source)['generation']
    store = FirestoreStore('batch_pipeline_test_pendant_journal', firestore_client=client)
    blobs = LocalStorageClient(tmp_path)
    artifacts = create_artifact_store(store, blobs, 'demo-batch', b'0' * 32)
    item = WorkItem(
        'ab' * 32, uid, 0, 'intake:pending', 1, Priority.RECENT, privacy_generation=0, journal_generation=gen
    )
    uri = artifacts.stage_audio(item, b'synthetic batch input')
    address = urlsplit(uri)
    blob = blobs.bucket('demo-batch').blob(address.path.lstrip('/'))
    assert blob.download_as_bytes() != b'omi.pendant.erased.v1'
    erase_owner(uid, client=client, bucket=original_bucket, revoke=True)
    assert blob.download_as_bytes() == b'omi.pendant.erased.v1'
    with pytest.raises(BatchPrivacyBlocked):
        batch_artifact_authorize(store, replace(item, audio_uri=uri))
    client.collection('users').document(uid).update({'store_recording_permission': True})
    assert service.capability(uid, source)['generation'] > gen
    with pytest.raises(BatchPrivacyBlocked):
        batch_artifact_authorize(store, item)


@pytest.mark.asyncio
async def test_reader_defers_journal_but_never_skips_conversation_delete(serving, monkeypatch):
    from database import _client
    from database.batch_pipeline_privacy import privacy_owner_key
    from database.pendant_journal_erasure import revoke_journal_recordings
    from database.pendant_journal_intake import erasure_queue, owners

    uid, source, client, bucket = serving
    generation = service.capability(uid, source)['generation']
    data = json.dumps(message(source, generation)).encode()
    service.dispatch(uid, data, 'socket')
    owner = privacy_owner_key(uid)
    root = owners(client, 'dev').document(owner)
    root.update({'readers': {'fixture-reader': time.time() + 45}})
    monkeypatch.setattr(_client, 'get_data_plane_firestore_client', lambda: client)
    conversation = bucket.blob(uid + '/conversation.wav')
    conversation.upload_from_string(b'synthetic conversation')
    marker = erasure_queue(client, 'dev').document(owner)

    def purge_legacy(principal):
        assert principal == uid
        assert client.collection('users').document(uid).get().get('store_recording_permission') is False
        assert marker.get().get('generation') == generation
        conversation.delete()

    revoke_journal_recordings(uid, delete_recordings=purge_legacy)
    assert not conversation.exists()
    assert root.get().get('state') == 'draining'
    assert marker.get().exists
    root.update({'readers': {}})
    marker.update({'available': 0})
    await worker.sweep(client=client, bucket=bucket)
    assert root.get().get('state') == 'erased'
    assert not marker.get().exists


@pytest.mark.parametrize('committed', [False, True], ids=['before-commit', 'lost-commit-reply'])
def test_begin_erasure_failure_preserves_legacy_purge_and_requires_retry(serving, monkeypatch, committed):
    from database import _client, pendant_journal_erasure as erasure, users
    from database.batch_pipeline_privacy import privacy_owner_key
    from database.pendant_journal_intake import erasure_queue, owners

    uid, source, client, bucket = serving
    generation = service.capability(uid, source)['generation']
    monkeypatch.setattr(_client, 'get_data_plane_firestore_client', lambda: client)
    monkeypatch.setattr(users, 'db', client)
    owner = privacy_owner_key(uid)
    marker = erasure_queue(client, 'dev').document(owner)
    root = owners(client, 'dev').document(owner)
    conversation = bucket.blob(uid + '/conversation.wav')
    conversation.upload_from_string(b'synthetic conversation')
    begin = erasure._begin_erasure

    def interrupted(*args, **kwargs):
        if committed:
            begin(*args, **kwargs)
        raise TimeoutError('journal transaction unavailable')

    def purge_legacy(principal):
        assert principal == uid
        assert client.collection('users').document(uid).get().get('store_recording_permission') is False
        if conversation.exists():
            conversation.delete()

    with monkeypatch.context() as failure:
        failure.setattr(erasure, '_begin_erasure', interrupted)
        with pytest.raises(TimeoutError, match='journal transaction unavailable'):
            erasure.revoke_journal_recordings(uid, delete_recordings=purge_legacy)
    assert not conversation.exists()
    assert marker.get().exists is committed
    with pytest.raises(IntakeDenied):
        service.capability(uid, source)
    erasure.revoke_journal_recordings(uid, delete_recordings=purge_legacy)
    assert root.get().get('generation') == generation + 1
    assert root.get().get('state') == 'erased'
    assert not marker.get().exists


def test_transports_distinguish_rate_limits_and_privacy_refusals():
    from fastapi import FastAPI, HTTPException
    from fastapi.testclient import TestClient

    from database.batch_pipeline_privacy import BatchPrivacyBlocked
    from utils.batch_pipeline.pendant_journal_routes import routes

    async def refuse(uid, body):
        if body == b'rate':
            raise HTTPException(429, headers={'Retry-After': '17'})
        raise BatchPrivacyBlocked('account_deleted')

    http, ws = routes(refuse, authenticate_http=lambda: 'fixture', authenticate_socket=lambda: 'fixture')
    app = FastAPI()
    app.include_router(http)
    app.include_router(ws)
    with TestClient(app) as client:
        limit = client.post('/v1/pendant-journal', content=b'rate')
        assert limit.status_code == 429 and limit.headers['Retry-After'] == '17'
        held = client.post('/v1/pendant-journal', content=b'privacy')
        assert held.status_code == 409 and held.json()['status'] == 'held'
        with client.websocket_connect('/v1/pendant-journal/stream', subprotocols=['omi.pendant.journal.v1']) as sock:
            sock.send_bytes(b'privacy')
            assert sock.receive_json()['status'] == 'held'


def test_owner_who_enters_the_go_cohort_after_enrolling_is_held_over_http_and_websocket(serving, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from utils.batch_pipeline.pendant_journal_routes import routes

    uid, source, client, bucket = serving
    gen = service.capability(uid, source)['generation']  # enrolled outside the Go cohort
    data = json.dumps(message(source, gen)).encode()
    assert service.dispatch(uid, data, 'upload')['leaves'][0]['state'] == 'stored'

    async def dispatch(owner, body):
        return service.dispatch(owner, body, 'upload')

    http, socket = routes(dispatch, authenticate_http=lambda: uid, authenticate_socket=lambda: uid)
    app = FastAPI()
    app.include_router(http)
    app.include_router(socket)
    web = TestClient(app)
    monkeypatch.setattr(service, 'session_bucket_contains', lambda owner: owner == uid)  # enters Go later
    reply = web.post('/v1/pendant-journal', content=data)
    assert (reply.status_code, reply.json()) == (409, {'version': 1, 'status': 'held'})
    with web.websocket_connect('/v1/pendant-journal/stream', subprotocols=['omi.pendant.journal.v1']) as ws:
        ws.send_bytes(data)
        assert ws.receive_json() == {'version': 1, 'status': 'held'}


@pytest.mark.asyncio
@pytest.mark.parametrize('purge_seconds', [None, 0, 3.25])
async def test_go_staging_registers_erasure_before_send_and_acknowledges_original(serving, monkeypatch, purge_seconds):
    from database import pendant_journal_erasure
    from database.batch_pipeline_privacy import privacy_owner_key
    from utils.batch_pipeline import intake
    from starlette.responses import JSONResponse

    uid, source, client, bucket = serving
    gen = service.capability(uid, source)['generation']
    service.dispatch(uid, json.dumps(message(source, gen)).encode(), 'upload')
    [pending] = [d for d in client.collection('pendant_journal_dispatch_dev').stream() if d.get('uid') == uid]
    root = client.collection('pendant_journal_dev').document(privacy_owner_key(uid))
    handle = 'bp_go_' + '1' * 64
    monkeypatch.setattr(pendant_journal_erasure, 'persisted_bucket', lambda name: bucket)

    async def accept(**kwargs):
        assert kwargs['content_id'] == pending.id and kwargs['backfill'].generation == gen
        name, deadline = kwargs['admission_store'].prepare_go(uid, ['1' * 64])
        assert name == 'demo-batch' and time.time() < deadline
        [locator] = root.collection('batch_inputs').stream()
        _, path = pendant_journal_erasure._input_locator(uid, locator.get('uri'), 'dev')
        assert path.endswith('/' + '1' * 64 + '/audio')
        with pytest.raises(ValueError):
            pendant_journal_erasure._input_locator('other', locator.get('uri'), 'dev')
        return JSONResponse({'job_id': handle}, status_code=202)

    monkeypatch.setattr(intake, 'accept_upload', accept)
    await worker.process(client, 'dev', pending, bucket=bucket)
    work = root.collection('pendant_journal_work').document(pending.id)
    assert pending.reference.get().get('go_handle') == work.get().get('batch_job') == handle

    monkeypatch.setenv('GO_BATCH_BACKFILL_ROUTE', 'off')
    monkeypatch.setattr(llm_usage, 'resolve_usage_plan_id', lambda *a, **kw: 'plan')
    monkeypatch.setattr(fsr_read_cache, '_eval', lambda *args: None)
    owner = client.collection('users').document(uid)
    receipt = dict(found=True, job_id=handle, content_id=pending.id, cancelled=purge_seconds is not None)
    monkeypatch.setattr(go_session, 'backfill_receipt', lambda *args: receipt.copy())
    attempts = []

    def speech(principal, ms, **kw):
        attempts.append((principal, ms, kw['source'], kw['idempotency_key']))
        if len(attempts) == 1:
            raise TimeoutError('lost fair-use response')

    monkeypatch.setattr(fair_use, 'record_speech_ms', speech)

    async def poll():
        pending.reference.update({'available': 0})
        await worker.process(client, 'dev', pending, bucket=bucket, submit=lambda *a: pytest.fail('resubmitted'))

    await poll()
    assert 'usage_committed_at' not in work.get().to_dict()
    receipt['journal_seconds'] = 3.25 if purge_seconds is None else purge_seconds
    root.update({'generation': gen + 1})
    with pytest.raises(IntakeDenied):
        await poll()
    root.update({'generation': gen, 'state': 'revoked'})
    with pytest.raises(IntakeDenied):
        await poll()
    root.update({'state': 'open'})
    from database.batch_pipeline_privacy import PRIVACY_COLLECTION
    from database.legal_holds import DestructiveOperationInProgress
    from database.monthly_usage_totals import UsagePublicationRootMissing

    privacy = client.collection(PRIVACY_COLLECTION).document(root.id)
    privacy.set({'generation': (gen >> 24) + 1}, merge=True)
    with pytest.raises(IntakeDenied):
        await poll()
    privacy.set({'generation': gen >> 24}, merge=True)
    deletion = client.collection('account_deletions').document(uid)
    deletion.set({'wipe_status': 'running'})
    with pytest.raises(DestructiveOperationInProgress):
        await poll()
    deletion.delete()
    user = owner.get().to_dict()
    owner.delete()
    with pytest.raises(UsagePublicationRootMissing):
        await poll()
    owner.set(user)
    if purge_seconds is None:
        owner.update({'subscription.current_period_end': 1})
    else:
        owner.update({'store_recording_permission': False, 'private_cloud_sync_enabled': False})
    with pytest.raises(IntakeDenied):
        service.capability(uid, source)
    work.update({'batch_job': 'another'})
    with pytest.raises(RuntimeError, match='journal work changed'):
        await poll()
    work.update({'batch_job': handle})
    assert pending.reference.get().exists
    assert not list(owner.collection('hourly_usage').stream())
    if purge_seconds == 0:
        await poll()
        assert not pending.reference.get().exists
        assert not attempts and not list(owner.collection('hourly_usage').stream())
        assert work.get().get('allowance_billed_seconds') == 0
        return
    with pytest.raises(TimeoutError):
        await poll()
    assert pending.reference.get().exists
    await poll()
    assert not pending.reference.get().exists
    assert attempts == [(uid, 3250, 'sync_backfill', pending.id)] * 2
    assert work.get().get('allowance_billed_seconds') == 3
    [hour] = owner.collection('hourly_usage').stream()
    [month] = owner.collection('monthly_usage_totals').stream()
    for field in ('transcription_seconds', 'speech_seconds'):
        assert hour.get(field) == month.get('totals.' + field) == 3


def test_go_hold_usage_and_reservation_replay_after_failed_erase(serving, monkeypatch):

    uid, _, client, _ = serving
    monkeypatch.setattr(reservations, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(reservations, 'external_write_fence', lambda *a, **kw: nullcontext())
    monkeypatch.setattr(llm_usage, 'resolve_usage_plan_id', lambda *a, **kw: 'plan')
    handle = 'bp_go_' + 'c' * 64
    owner = client.collection('users').document(uid)
    ref = owner.collection('holds').document('one')
    ref.set({'state': 'batch_admitted', 'batch_job_id': handle})
    reservations.reserve(uid, 'one', units=2, period='2025-10', batch_job_id=handle)
    invalidations = []
    monkeypatch.setattr(fsr_read_cache, '_eval', lambda *args: invalidations.append(args))
    owner.delete()
    with pytest.raises(monthly_usage_totals.UsagePublicationRootMissing):
        reservations.settle_go(uid, ref.get(), handle, {'seconds': 2, 'period': '2025-10'})
    assert not list(owner.collection('hourly_usage').stream())
    owner.set({'active': True})
    for _ in range(2):
        assert reservations.settle_go(uid, ref.get(), handle, {'seconds': 2, 'period': '2025-10'})
    assert len(invalidations) == 6
    assert not owner.collection(reservations.COLLECTION).document('current').get().get('entries')
    assert owner.collection('hourly_usage').document('2025-10-31-23').get().get('transcription_seconds') == 2
    assert owner.collection('monthly_usage_totals').document('2025-10').get().get('totals.transcription_seconds') == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'cancelled,projected,seconds',
    [(True, False, 0), (True, False, 2), (True, True, 2), (False, False, 2), (False, False, 0)],
)
async def test_terminal_hold_releases_once_after_rollback(serving, monkeypatch, cancelled, projected, seconds):

    uid, _, client, _ = serving
    monkeypatch.setenv('GO_BATCH_BACKFILL_ROUTE', 'off')
    monkeypatch.setattr(reservations, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(reservations, 'external_write_fence', lambda *a, **kw: nullcontext())
    monkeypatch.setattr(llm_usage, 'resolve_usage_plan_id', lambda *a, **kw: 'plan')
    monkeypatch.setattr(fsr_read_cache, '_eval', lambda *args: None)
    owner = client.collection('users').document(uid)
    ref = owner.collection('holds').document('purged')
    handle = 'bp_go_' + 'c' * 64
    ref.set({'state': 'batch_admitted', 'batch_job_id': handle})
    reservations.reserve(uid, ref.id, units=2, period='2025-10', batch_job_id=handle)
    entries = owner.collection(reservations.COLLECTION).document('current')
    receipt = dict(
        content_id=cap_hold_admission.held_content_id(uid, ref.id),
        job_id=handle,
        found=True,
        cancelled=cancelled,
        failed=False,
        projected=projected,
        seconds=seconds,
    )
    erased = []
    monkeypatch.setattr(cap_hold_recovery, '_erase', lambda *args: erased.append(args[1].id))
    monkeypatch.setattr(go_session, 'backfill_receipt', lambda *args: receipt.copy())
    assert not await cap_hold_recovery.finish_handoff(uid, ref.get())
    assert entries.get().get('entries') and not erased
    receipt['purge_terminal' if cancelled else 'terminal'] = True
    owner.delete()
    assert not await cap_hold_recovery.finish_handoff(uid, ref.get())
    assert entries.get().get('entries') and not erased
    owner.set({'active': True})
    for _ in range(2):
        assert await cap_hold_recovery.finish_handoff(uid, ref.get()) is projected
    assert not entries.get().get('entries')
    assert erased == ([ref.id] * 2 if projected else [])
    if not projected:
        assert ref.get().get('state') == 'retained'
    month = owner.collection('monthly_usage_totals').document('2025-10').get()
    assert (month.get('totals.speech_seconds') if month.exists else 0) == seconds


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'seconds, already_debited, projected',
    [(0.25, False, True), (3.25, False, True), (3.25, True, True), (3.25, False, False)],
)
async def test_hold_replays_committed_speech_before_erase_or_retention(
    serving, monkeypatch, seconds: float, already_debited: bool, projected: bool
):
    uid, _, client, _ = serving
    monkeypatch.setenv('GO_BATCH_BACKFILL_ROUTE', 'off')
    monkeypatch.setattr(reservations, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(reservations, 'external_write_fence', lambda *a, **kw: nullcontext())
    monkeypatch.setattr(llm_usage, 'resolve_usage_plan_id', lambda *a, **kw: 'plan')
    monkeypatch.setattr(fsr_read_cache, '_eval', lambda *args: None)
    owner = client.collection('users').document(uid)
    ref = owner.collection('holds').document('projected')
    handle = 'bp_go_' + 'c' * 64
    ref.set({'state': 'batch_admitted', 'batch_job_id': handle})
    if already_debited:
        ref.update({'go_usage_job': handle})  # Previous worker left no speech receipt or reservation.
    else:
        reservations.reserve(uid, ref.id, units=4, period='2025-10', batch_job_id=handle)
    content = cap_hold_admission.held_content_id(uid, ref.id)
    receipt = dict(
        content_id=content, job_id=handle, found=True, terminal=True, failed=False, projected=projected, seconds=seconds
    )
    monkeypatch.setattr(go_session, 'backfill_receipt', lambda *args: receipt.copy())
    events = []

    def deliver(principal, ms, *, source, idempotency_key, raise_on_error):
        assert (principal, ms, source, idempotency_key, raise_on_error) == (
            uid,
            int(seconds * 1000),
            'sync_backfill',
            content,
            True,
        )
        events.append('speech')
        if len(events) == 1:
            raise TimeoutError('lost speech acknowledgment')

    def erase(*args):
        events.append('erase')
        if events.count('erase') == 1:
            raise TimeoutError('interrupted erase')
        ref.delete()

    monkeypatch.setattr(fair_use, 'record_speech_ms', deliver)
    monkeypatch.setattr(cap_hold_recovery, '_erase', erase)
    assert not await cap_hold_recovery.finish_handoff(uid, ref.get())
    assert events == ['speech']
    saved = ref.get().to_dict()
    assert saved['go_usage_job'] == handle and saved['go_usage_seconds'] == seconds
    receipt['seconds'] = 9  # A retry must use the original committed step.
    if not projected:
        assert saved['state'] == 'batch_admitted'
        receipt.clear()
        for _ in range(2):
            assert not await cap_hold_recovery.finish_handoff(uid, ref.get())
        assert ref.get().get('state') == 'retained'
        assert events == ['speech', 'speech']
    else:
        with pytest.raises(TimeoutError, match='interrupted erase'):
            await cap_hold_recovery.finish_handoff(uid, ref.get())
        assert ref.get().get('go_usage_at') == saved['go_usage_at']
        assert await cap_hold_recovery.finish_handoff(uid, ref.get())
        assert events == ['speech', 'speech', 'erase', 'speech', 'erase']
        assert not ref.get().exists
    for key, field in [('hourly_usage', 'speech_seconds'), ('monthly_usage_totals', 'totals.speech_seconds')]:
        assert sum(row.get(field) for row in owner.collection(key).stream()) == (0 if already_debited else int(seconds))
