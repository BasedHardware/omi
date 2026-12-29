"""Conversation delete serialization and durable batch purge on the Firestore emulator.

Real transactions for the account gate, the hold writer, the tombstone+obligation
batch and the obligation lifecycle. Storage/vector side effects are stubbed.
Run: firebase emulators:exec --only firestore --project demo-omi \
  "cd backend && FIRESTORE_EMULATOR_HOST=127.0.0.1:8080 .venv/bin/python -m pytest \
  tests/integration/test_conversation_batch_purge_emulator.py"
"""

from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
import requests
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.exceptions import FailedPrecondition, ServiceUnavailable
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
from google.oauth2 import id_token
from prometheus_client import REGISTRY

from database import batch_privacy_late_intents as late_intents, batch_privacy_late_sweeps as late_sweeps
from database import batch_go_privacy, batch_pipeline_conversation_purge, batch_pipeline_conversation_purge_scans
from database import conversation_batch_purge_jobs as purge_jobs
from database import go_conversation_purge
from routers import users as users_router
from database.batch_pipeline_store import FirestoreStore
from config.firestore_read_levers import _parse as parse_levers
from config.policy import BatchUnitPolicy
from utils import funded_processing, stt_cap_dispatch
from utils.batch_pipeline import intake
from utils.batch_pipeline.artifact_policy import create_artifact_store
from utils.batch_pipeline.audio import audio_unit
from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem
from dataclasses import asdict, replace
from utils.stt import batch_language
from utils.other.local_storage import LocalBlob, LocalStorageClient

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _one_execution_step_per_tick(monkeypatch):
    # These tests walk execution one step per tick. Continuing an intent
    # within a tick is covered by test_batch_privacy_late_sweep_history.
    monkeypatch.setenv('BATCH_PRIVACY_LATE_SWEEP_EXECUTE_STEPS', '1')


def _assert_commit_proof(intent):
    # SCA-6348: a Commit whose own write fixes the scope certifies its intent.
    data = intent.reference.get().to_dict()
    assert data['scope_verified'] is True and data['scope_proof'] == late_intents.COMMIT_PROOF
    assert 'due_at' not in data and 'execute_at' in data


@pytest.fixture
def plane(monkeypatch, tmp_path):
    host = os.getenv('FIRESTORE_EMULATOR_HOST', '')
    if not host.startswith(('127.0.0.1:', 'localhost:')):
        pytest.skip('loopback emulator required; no cloud fallback')
    monkeypatch.setenv('MEMORY_ENABLED', 'on')
    # WAL orphan sweeps use their own imported factory. Keep storage synthetic
    # even when a test separately replaces the artifact-delete transport.
    from utils.batch_pipeline import record_wal_erasure
    from utils.other import local_storage

    objects = local_storage.LocalStorageClient(tmp_path / 'wal-storage')
    monkeypatch.setattr(record_wal_erasure, 'create_storage_client', lambda: objects)
    monkeypatch.setattr(local_storage, 'create_storage_client', lambda: objects)
    from database import _client

    client = firestore.Client(project=f'demo-purge-{uuid4().hex[:10]}', credentials=AnonymousCredentials())
    monkeypatch.setattr(_client, '_firestore_client', client)
    monkeypatch.setattr(_client, '_data_plane_firestore_client', client)  # process singleton
    uid = f'synthetic-purge-{uuid4().hex[:10]}'
    client.collection('users').document(uid).set({'data_protection_level': 'standard'})
    return SimpleNamespace(client=client, uid=uid, key=hashlib.sha256(uid.encode()).hexdigest())


@pytest.fixture
def route(monkeypatch, plane):
    from routers import conversations as routes
    from utils.conversations import deletion_batch_purge

    for name in (
        'delete_owner_prompt_embedding_cache',
        'delete_conversation_screen_frames',
        'delete_privacy_conversation_audio',
        'delete_vector',
        'delete_transcript_chunk_vectors',
        'delete_action_item_vectors_batch',
        'record_product_event',
    ):
        monkeypatch.setattr(routes, name, MagicMock())
    monkeypatch.setattr(deletion_batch_purge, 'is_conversation_batch_purge_dispatch_configured', lambda: True)
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.auth.get_current_user_uid] = lambda: plane.uid
    return SimpleNamespace(app=app, routes=routes)


def _conversation(plane, cid):
    plane.client.collection('users').document(plane.uid).collection('conversations').document(cid).set(
        {'id': cid, 'status': 'completed'}
    )


def test_deleting_parked_jobs_retires_hold_owner_exactly_once(plane):
    from database.batch_pipeline_purge import _delete_job

    holds = plane.client.collection('batch_pipeline_prod_allowance_holds').document(plane.key)
    holds.set({'owner_key': plane.key, 'owner_id': plane.uid, 'held_count': 2, 'active': True, 'revision': 2})
    jobs = plane.client.collection('batch_pipeline_prod_jobs')
    for index in range(2):
        ref = jobs.document(f'held-{index}')
        ref.set(
            {
                'owner_id': plane.uid,
                'owner_key': plane.key,
                'priority': 2,
                'state': 'allowance_held',
                'conversation_id': f'conversation-{index}',
            }
        )
        snapshot = ref.get()
        _delete_job(plane.client, 'batch_pipeline_prod', snapshot, retain_ordering=True)
        assert holds.get().to_dict()['held_count'] == 1 - index
        assert holds.get().to_dict()['active'] is (index == 0)
        # A repeated purge of the same snapshot cannot spend the count twice.
        _delete_job(plane.client, 'batch_pipeline_prod', snapshot, retain_ordering=True)
        assert holds.get().to_dict()['held_count'] == 1 - index


def test_purge_erases_intake_parked_unit_and_debits_owner_once(plane, monkeypatch):
    from config.policy import BatchUnitPolicy
    from database.batch_pipeline_allowance_hold import IntakeRefusal
    from database.batch_pipeline_intake import admit
    from database import batch_pipeline_purge
    from database.batch_pipeline_store import FirestoreStore
    from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem

    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.delenv('BATCH_ALLOWANCE_PARK_ENABLED', raising=False)
    monkeypatch.delenv('BATCH_ALLOWANCE_INTAKE_PARK_ENABLED', raising=False)
    namespace = 'batch_pipeline_test_allowance_purge'
    store = FirestoreStore(namespace, firestore_client=plane.client)
    now = time.time()
    cid = 'intake-capture'
    _conversation(plane, cid)
    item = WorkItem(
        'held',
        plane.uid,
        now - 30,
        'gs://synthetic/held',
        30,
        Priority.FRESH,
        conversation_id=cid,
        privacy_generation=0,
        requires_compute_admission=True,
    )
    binding = ProjectionBinding(plane.uid, 'bp_held', 'intake-content', ('held',))
    assert (
        admit(
            store,
            [item],
            binding,
            now,
            namespace=namespace,
            policy=BatchUnitPolicy(batch_enabled=True),
            intake={'lane': 'fresh', 'owner_id': plane.uid, 'owner_key': plane.key, 'segment_ids': ['held']},
            intake_refusal=IntakeRefusal(now, (None, None)),
        )['outcome']
        == 'batch'
    )
    job = plane.client.collection(f'{namespace}_jobs').document('held')
    held = plane.client.collection(f'{namespace}_allowance_holds').document(plane.key)
    snapshot = job.get()
    assert snapshot.to_dict()['state'] == 'allowance_held'
    assert held.get().to_dict()['held_count'] == 1

    plane.client.document(f'users/{plane.uid}/deleted_conversations/{cid}').set({'deleted': True})
    monkeypatch.setattr(batch_pipeline_purge, 'purge_jobstore_owner', MagicMock())
    delete_uri = MagicMock()
    for _ in range(2):
        batch_pipeline_purge.purge_batch_owner(
            plane.uid,
            firestore_client=plane.client,
            conversation_id=cid,
            namespaces=(namespace,),
            delete_uri=delete_uri,
        )
        owner = held.get().to_dict()
        assert owner['held_count'] == 0 and not owner['active']
        assert not job.get().exists
    delete_uri.assert_called_once_with(plane.uid, item.audio_uri)


def _exists(plane, *path):
    return plane.client.document('/'.join(path)).get().exists


def _seed_batch(plane, cid, *, mine, others):
    """Owner rows across scan pages (100/page); ``mine`` belong to ``cid``."""
    plane.client.collection('batch_pipeline_prod_owners').document(plane.key).set(
        {'owner_key': plane.key, 'projection_watermark': 'seg-none'}
    )
    batch, count = plane.client.batch(), 0
    for index in range(mine + others):
        owner = cid if index < mine else f'other-{index}'
        batch.set(
            plane.client.collection('batch_pipeline_prod_results').document(f'{plane.uid}-r{index:04d}'),
            {'owner_key': plane.key, 'conversation_id': owner, 'segment_id': f'{plane.uid}-r{index:04d}'},
        )
        count += 1
        if count % 400 == 0:
            batch.commit()
            batch = plane.client.batch()
    batch.commit()


def _results_left(plane, cid):
    rows = plane.client.collection('batch_pipeline_prod_results').where('owner_key', '==', plane.key).stream()
    return sum(
        1
        for row in rows
        if (row.to_dict() or {}).get('conversation_id') == cid and 'projection_state' not in row.to_dict()
    )


def test_six_parallel_same_account_cascade_deletes_all_succeed(monkeypatch, plane, route):
    """Prod 2026-11-11 shape: one phone deletes six at once; old code answered 1x204 + 5x409."""
    original = route.routes.delete_conversation_and_frame_evidence

    def slower(*args, **kwargs):
        time.sleep(0.5)  # in-gate work so the six genuinely contend
        return original(*args, **kwargs)

    monkeypatch.setattr(route.routes, 'delete_conversation_and_frame_evidence', slower)
    ids = [f'conv-{index}-{uuid4().hex[:6]}' for index in range(6)]
    for cid in ids:
        _conversation(plane, cid)
    statuses, errors = [], []

    def delete(cid):
        try:
            with TestClient(route.app) as client:
                statuses.append(client.delete(f'/v1/conversations/{cid}?cascade=true').status_code)
        except Exception as error:  # surface, don't drop, a thread's failure
            errors.append(f'{type(error).__name__}: {error}')

    threads = [threading.Thread(target=delete, args=(cid,)) for cid in ids]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)
    assert statuses == [204] * 6, errors
    # Hidden at once: erased in the request, or accepted behind a peer (row marked deleted).
    for cid in ids:
        row = plane.client.document(f'users/{plane.uid}/conversations/{cid}').get()
        assert not row.exists or row.to_dict().get('deleted') is True
    _drain_erasures(monkeypatch, route)
    assert not any(_exists(plane, 'users', plane.uid, 'conversations', cid) for cid in ids)


def _drain_erasures(monkeypatch, route, passes=30):
    """Reconciler passes plus the consumer running each dispatched erasure, until none is owed."""
    from database import conversation_batch_purge_jobs as purge_jobs
    from utils.conversations import deletion_batch_purge

    monkeypatch.setattr(deletion_batch_purge, 'conversation_batch_purge_consumer_ready', lambda: True)
    outcomes = []
    monkeypatch.setattr(deletion_batch_purge, 'conversation_batch_purge_task_pending', lambda *a, **k: False)
    for _ in range(passes):
        sent = []
        monkeypatch.setattr(
            deletion_batch_purge,
            'enqueue_conversation_batch_purge',
            lambda job, gen, erasure=False: sent.append((job, gen)) if erasure else None,
        )
        future = purge_jobs._now() + timedelta(hours=2)  # every spread/busy timer has elapsed
        monkeypatch.setattr(purge_jobs, '_now', lambda: future)
        deletion_batch_purge.reconcile_conversation_batch_purges()
        if not sent:
            break
        for job, gen in sent:
            outcomes.append(purge_jobs.run_erasure_job(job, gen, erase=route.routes.erase_accepted_conversation))
    return outcomes


def test_lost_response_worker_leaves_audio_owed_until_the_runner_erases_it(monkeypatch, plane, route, tmp_path):
    from database import conversation_batch_purge_jobs as purge_jobs
    from utils.other import storage

    cid = 'lost-worker'
    _conversation(plane, cid)
    local_storage = LocalStorageClient(tmp_path / 'purge-audio')
    bucket = local_storage.bucket('qa-conversation-audio')
    audio = bucket.blob(f'audio/{plane.uid}/{cid}/recording.wav')
    unrelated = bucket.blob(f'audio/{plane.uid}/different-recording/recording.wav')
    for blob in (audio, unrelated):
        blob.upload_from_string(b'synthetic audio')
    monkeypatch.delenv('BUCKET_CANONICAL_AUDIO', raising=False)
    monkeypatch.delenv('BUCKET_AUDIO_DERIVED', raising=False)
    monkeypatch.setattr(storage, 'private_cloud_sync_bucket', bucket.name)
    monkeypatch.setattr(storage, '_get_storage_client', lambda: local_storage)
    monkeypatch.setattr(route.routes, 'delete_privacy_conversation_audio', storage.delete_privacy_conversation_audio)
    # Discard the response callback to model a process exit after sending the 204.
    monkeypatch.setattr(route.routes, '_delete_privacy_audio_after_response', lambda *args, **kwargs: None)

    with TestClient(route.app) as client:
        response = client.delete(f'/v1/conversations/{cid}?cascade=true')
        assert response.status_code == 204 and response.headers['X-Omi-Delete-Outcome'] == 'tombstoned'
        job = purge_jobs.erasure_job_ref(plane.client, plane.uid, cid)
        owed = job.get().to_dict()
        assert owed is not None and owed['due_at'] > purge_jobs._now()
        retry = client.delete(f'/v1/conversations/{cid}?cascade=true')
        assert retry.status_code == 204 and retry.headers['X-Omi-Delete-Outcome'] == 'already_deleted'
        assert job.get().to_dict() == owed

    assert audio.exists()
    assert _drain_erasures(monkeypatch, route) == ['erased']
    assert not audio.exists() and unrelated.exists()
    assert not job.get().exists


def test_53_same_second_deletes_are_accepted_and_erased_in_order_on_real_transactions(monkeypatch, plane, route):
    """Prod 2026-11-12 shape: one phone sent 53 cascade deletes in the same second."""
    from database import conversation_batch_purge_jobs as purge_jobs

    original = route.routes.delete_conversation_and_frame_evidence
    inside, peak = [0], [0]
    lock = threading.Lock()

    def slower(*args, **kwargs):
        with lock:
            inside[0] += 1
            peak[0] = max(peak[0], inside[0])
        try:
            time.sleep(0.3)  # in-gate work so the burst genuinely contends
            return original(*args, **kwargs)
        finally:
            with lock:
                inside[0] -= 1

    monkeypatch.setattr(route.routes, 'delete_conversation_and_frame_evidence', slower)
    ids = [f'conv-{index}-{uuid4().hex[:6]}' for index in range(53)]
    for cid in ids:
        _conversation(plane, cid)
    keep = f'keep-{uuid4().hex[:6]}'
    _conversation(plane, keep)
    statuses, elapsed, errors = [], [], []
    start = threading.Barrier(len(ids))

    def delete(cid):
        try:
            with TestClient(route.app) as client:
                start.wait()
                began = time.monotonic()
                statuses.append(client.delete(f'/v1/conversations/{cid}?cascade=true').status_code)
                elapsed.append(time.monotonic() - began)
        except Exception as error:  # surface, don't drop, a thread's failure
            errors.append(f'{type(error).__name__}: {error}')

    threads = [threading.Thread(target=delete, args=(cid,)) for cid in ids]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=180)
    assert statuses == [204] * 53, errors
    assert max(elapsed) < 5.0, sorted(elapsed)[-5:]  # serialized: 53 x >=0.3 s, and 409 past 20 s
    accepted = []
    for cid in ids:
        assert _exists(plane, 'users', plane.uid, 'deleted_conversations', cid)
        row = plane.client.document(f'users/{plane.uid}/conversations/{cid}').get()
        assert not row.exists or row.to_dict().get('deleted') is True
        if (
            plane.client.collection(purge_jobs.ERASURE_COLLECTION)
            .document(purge_jobs.erasure_job_id(plane.uid, cid))
            .get()
            .exists
        ):
            accepted.append(cid)
    assert accepted, 'the burst must exercise the accept path'

    outcomes = _drain_erasures(monkeypatch, route)

    assert outcomes.count('erased') == len(accepted), outcomes
    assert not any(_exists(plane, 'users', plane.uid, 'conversations', cid) for cid in ids)
    assert _exists(plane, 'users', plane.uid, 'conversations', keep)
    assert peak[0] == 1, 'two same-account cascades erased inside the account gate at once'
    assert not any(
        plane.client.collection(purge_jobs.ERASURE_COLLECTION)
        .document(purge_jobs.erasure_job_id(plane.uid, cid))
        .get()
        .exists
        for cid in ids
    )
    for cid in ids:  # every erasure armed its batch purge next to the tombstone
        assert plane.client.collection(purge_jobs.COLLECTION).document(purge_jobs.job_id(plane.uid, cid)).get().exists


def test_hold_after_acceptance_keeps_the_conversation_hidden_and_retained(monkeypatch, plane, route):
    from database import conversation_batch_purge_jobs as purge_jobs
    from database import legal_holds

    cid = f'conv-{uuid4().hex[:8]}'
    _conversation(plane, cid)
    legal_holds.acquire_destructive_operation(plane.uid, kind='explicit_memory_deletion', token='peer-delete')
    with TestClient(route.app) as client:
        assert client.delete(f'/v1/conversations/{cid}?cascade=true').status_code == 204
    legal_holds.finish_destructive_operation(
        plane.uid, kind='explicit_memory_deletion', token='peer-delete', outcome='completed'
    )
    legal_holds.place_legal_hold(plane.uid, issuer='legal_hold_service')

    assert _drain_erasures(monkeypatch, route, passes=1) == ['held']
    row = plane.client.document(f'users/{plane.uid}/conversations/{cid}').get()
    assert row.exists and row.to_dict()['deleted'] is True  # hidden, retained under the hold
    owed = plane.client.collection(purge_jobs.ERASURE_COLLECTION).document(purge_jobs.erasure_job_id(plane.uid, cid))
    assert owed.get().to_dict()['last_outcome'] == 'held'


def test_delete_arms_obligation_atomically_and_retry_keeps_the_tombstone(plane, route):
    from database import conversation_batch_purge_jobs as purge_jobs

    cid = f'conv-{uuid4().hex[:8]}'
    _conversation(plane, cid)
    with TestClient(route.app) as client:
        assert client.delete(f'/v1/conversations/{cid}?cascade=true').status_code == 204
    tombstone = plane.client.document(f'users/{plane.uid}/deleted_conversations/{cid}').get().to_dict()
    job = plane.client.collection(purge_jobs.COLLECTION).document(purge_jobs.job_id(plane.uid, cid))
    assert job.get().to_dict()['conversation_id'] == cid
    job.update({'generation': 3})
    with TestClient(route.app) as client:  # retried delete after the doc is gone
        assert client.delete(f'/v1/conversations/{cid}?cascade=true').status_code == 204
    again = plane.client.document(f'users/{plane.uid}/deleted_conversations/{cid}').get().to_dict()
    assert again['deleted_at'] == tombstone['deleted_at']  # original binding preserved
    assert job.get().to_dict()['generation'] == 3  # re-armed, not reset


def _reconcile(monkeypatch):
    from utils.conversations import deletion_batch_purge

    sent = []
    monkeypatch.setattr(deletion_batch_purge, '_clock', lambda: 0.0)  # A loaded test host is not a slow Firestore.
    monkeypatch.setattr(deletion_batch_purge, 'conversation_batch_purge_consumer_ready', lambda: True)
    monkeypatch.setattr(deletion_batch_purge, 'conversation_batch_purge_task_pending', lambda *a, **k: False)
    monkeypatch.setattr(
        deletion_batch_purge,
        'enqueue_conversation_batch_purge',
        lambda job, gen, erasure=False: None if erasure else sent.append((job, gen)),
    )
    deletion_batch_purge.reconcile_conversation_batch_purges()
    return sent


def _delete(plane, route, cid):
    _conversation(plane, cid)
    with TestClient(route.app) as client:
        assert client.delete(f'/v1/conversations/{cid}?cascade=true').status_code == 204


def _quick(job, generation, **kwargs):
    from database import conversation_batch_purge_jobs as purge_jobs

    kwargs.setdefault('sleep', lambda seconds: None)
    return purge_jobs.run_job(job, generation, **kwargs)


def _owed(plane, job):
    from database import conversation_batch_purge_jobs as purge_jobs

    return list(plane.client.collection(purge_jobs.COLLECTION).document(job).collection('segments').stream())


def _redrive(monkeypatch, plane, job):
    from database import conversation_batch_purge_jobs as purge_jobs

    plane.client.collection(purge_jobs.COLLECTION).document(job).update({'due_at': purge_jobs._now()})
    return _reconcile(monkeypatch)


def test_reconciled_purge_erases_only_its_conversation_then_clears(monkeypatch, plane, route):
    from database import conversation_batch_purge_jobs as purge_jobs

    cid = f'conv-{uuid4().hex[:8]}'
    _delete(plane, route, cid)
    _seed_batch(plane, cid, mine=3, others=150)
    [(job, generation)] = _reconcile(monkeypatch)
    assert _quick(job, generation) == 'purged'
    assert _results_left(plane, cid) == 0
    others = list(plane.client.collection('batch_pipeline_prod_results').where('owner_key', '==', plane.key).stream())
    assert sum(1 for row in others if (row.to_dict() or {}).get('conversation_id', '').startswith('other-')) == 150
    assert not plane.client.collection(purge_jobs.COLLECTION).document(job).get().exists
    assert _owed(plane, job) == []
    assert _quick(job, generation) == 'missing'


@pytest.fixture
def purge_task(monkeypatch, plane):
    # Start with no Go notice, as when the original deletion notice was already acknowledged.
    plane.client.document(f'users/{plane.uid}/deleted_conversations/notice').set({'id': 'notice'})
    job = purge_jobs.job_ref(plane.client, plane.uid, 'notice')
    job.set(purge_jobs.arm_fields(plane.uid, 'notice'))
    generation, _ = purge_jobs.claim_dispatch(job.id)
    monkeypatch.setattr(batch_pipeline_conversation_purge_scans, 'enabled', lambda: False)
    monkeypatch.setattr(batch_pipeline_conversation_purge, 'purge_conversation', MagicMock())
    monkeypatch.setenv('GO_BATCH_WORKERD_URL', 'https://fixture.invalid')
    monkeypatch.setenv('GO_BATCH_WORKERD_AUDIENCE', 'fixture')
    monkeypatch.setenv('GO_BATCH_SESSION_UID_ALLOWLIST', plane.uid)
    monkeypatch.setenv('BATCH_GO_PRIVACY_PUSH_ENABLED', 'true')
    monkeypatch.setattr(id_token, 'fetch_id_token', lambda *_: 'fixture')
    app = FastAPI()
    app.include_router(users_router.router)
    app.dependency_overrides[users_router.verify_conversation_batch_purge_cloud_tasks_oidc] = lambda: 0
    with TestClient(app) as client:

        def deliver():
            return client.post(
                '/v1/conversations/deletion-batch-purges/run', json={'job_id': job.id, 'generation': generation}
            )

        yield deliver


@pytest.mark.parametrize('status', [503, 400, 401, 403])
def test_rejected_notice_retries_independently_after_purge(monkeypatch, plane, purge_task, caplog, status):
    post = MagicMock()
    monkeypatch.setattr(requests.Session, 'post', post)
    reply = post.return_value.__enter__.return_value
    reply.status_code = status
    reply.text = 'private response'
    response = purge_task()
    assert response.status_code == 200 and response.json()['outcome'] == 'purged'
    assert purge_task().json()['outcome'] == 'missing'
    assert post.call_count == 1
    rejection = 'transient' if status == 503 else 'permanent'
    assert f'status={status} rejection={rejection}' in caplog.text
    assert 'private response' not in caplog.text

    [notice] = list(plane.client.collection(purge_jobs.COLLECTION).stream())
    assert set(notice.to_dict()) == {'go_owner', 'conversation_id', 'go_notice_due_at'}
    assert go_conversation_purge.reconcile() == 0  # workerd still refuses
    assert post.call_count == 2
    assert notice.reference.get().get('go_notice_due_at') > datetime.now(timezone.utc)
    assert go_conversation_purge.reconcile() == 0 and post.call_count == 2

    monkeypatch.setenv('BATCH_GO_PRIVACY_PUSH_ENABLED', 'false')
    notice.reference.update({'go_notice_due_at': datetime.now(timezone.utc)})
    assert go_conversation_purge.reconcile() == 0 and post.call_count == 2
    assert notice.reference.get().exists
    monkeypatch.setenv('BATCH_GO_PRIVACY_PUSH_ENABLED', 'true')
    reply.status_code = 204
    notice.reference.update({'go_notice_due_at': datetime.now(timezone.utc)})
    assert go_conversation_purge.reconcile() == 1
    assert not notice.reference.get().exists
    assert go_conversation_purge.reconcile() == 0 and post.call_count == 3
    for call in post.call_args_list:
        assert call.args == ('https://fixture.invalid/internal/batch/privacy/conversation-delete',)
        assert call.kwargs['json'] == {'version': 1, 'uid': plane.uid, 'conversation_id': 'notice'}


def test_rejected_notice_write_failure_keeps_purge_retryable(monkeypatch, plane, purge_task):
    send = MagicMock(side_effect=batch_go_privacy.NoticeRejected(503))
    monkeypatch.setattr(batch_go_privacy, '_send', send)
    ref = MagicMock()
    ref.set.side_effect = ServiceUnavailable('notice store unavailable')
    monkeypatch.setattr(go_conversation_purge, 'notice', lambda *_: (ref, {}))
    response = purge_task()
    assert response.status_code == 500 and response.json()['status'] == 'retry'
    ref.set.assert_called_once()
    job = purge_jobs.job_ref(plane.client, plane.uid, 'notice').get()
    assert job.get('last_outcome') == 'failed' and job.get('due_at')
    send.side_effect = None
    assert purge_task().json()['outcome'] == 'purged'


def test_unrelated_purge_failure_still_retries(monkeypatch, plane, purge_task):
    purge = MagicMock(side_effect=RuntimeError('synthetic purge failure'))
    monkeypatch.setattr(batch_pipeline_conversation_purge, 'purge_conversation', purge)
    response = purge_task()
    assert response.status_code == 500 and response.json()['status'] == 'retry'
    [job] = list(plane.client.collection(purge_jobs.COLLECTION).stream())
    assert job.get('last_outcome') == 'failed' and job.get('due_at')


def test_rejected_notice_only_rearms_affected_delayed_members(monkeypatch, plane):
    for cid in ('accepted', 'refused'):
        plane.client.document(f'users/{plane.uid}/deleted_conversations/{cid}').set({'id': cid})
        job, fields = purge_jobs.post_window_job(plane.client, plane.uid, cid)
        job.set(fields, merge=True)
    now = purge_jobs._now() + timedelta(days=2)
    monkeypatch.setattr(purge_jobs, '_now', lambda: now)
    batch = plane.client.batch()
    go_conversation_purge.arm(batch, plane.client, plane.uid, 'refused', {'sync_batch_session_id': 'session'})
    batch.commit()
    previous = go_conversation_purge.notice(plane.client, plane.uid, 'refused')[0].get()
    generation, _ = purge_jobs.claim_dispatch(job.id)
    monkeypatch.setattr(batch_pipeline_conversation_purge, 'purge_conversations', MagicMock())
    monkeypatch.setattr(batch_go_privacy, 'in_privacy_scope', lambda _uid: True)
    monkeypatch.setattr(batch_go_privacy, '_target', lambda: ('https://fixture.invalid', 'fixture'))
    send = MagicMock(side_effect=[batch_go_privacy.NoticeRejected(503), None])
    monkeypatch.setattr(batch_go_privacy, '_send', send)
    assert _quick(job.id, generation) == 'purged'
    assert [call.args[1]['conversation_id'] for call in send.call_args_list] == ['refused', 'accepted']
    [notice] = list(plane.client.collection(purge_jobs.COLLECTION).stream())
    assert notice.get('conversation_id') == 'refused' and notice.get('go_notice_due_at')
    # An acknowledgement for the notice read before the purge cannot clear this re-arm.
    with pytest.raises(FailedPrecondition):
        previous.reference.delete(option=plane.client.write_option(last_update_time=previous.update_time))
    assert notice.reference.get().exists


def test_hold_between_purge_units_stops_erasure_until_release(monkeypatch, plane, route):
    from database import legal_holds

    cid = f'conv-{uuid4().hex[:8]}'
    _delete(plane, route, cid)
    _seed_batch(plane, cid, mine=150, others=0)
    units = []

    def hold_after_two_units(_seconds):
        units.append(True)
        if len(units) == 2:  # between units: no gate held
            legal_holds.place_legal_hold(plane.uid, issuer='admin', active=True)

    [(job, generation)] = _reconcile(monkeypatch)
    assert _quick(job, generation, sleep=hold_after_two_units) == 'held'
    assert _results_left(plane, cid) == 130, 'erased after the hold committed'
    assert len(_owed(plane, job)) == 130  # remaining segment work is durable

    legal_holds.place_legal_hold(plane.uid, issuer='admin', active=False)
    previous = generation
    [(job, generation)] = _redrive(monkeypatch, plane, job)
    assert generation > previous
    assert _quick(job, generation) == 'purged'
    assert _results_left(plane, cid) == 0 and _owed(plane, job) == []


def test_hold_before_artifact_unit_resume_erases_segment_only_artifact(monkeypatch, plane, route):
    """Reviewer round-2 resume probe: the artifact carries only its segment id."""
    from database import batch_pipeline_purge, legal_holds
    from database import conversation_batch_purge_jobs as purge_jobs
    from utils.batch_pipeline import retention

    cid = f'conv-{uuid4().hex[:8]}'
    _delete(plane, route, cid)
    _seed_batch(plane, cid, mine=1, others=0)
    segment = f'{plane.uid}-r0000'
    artifact = plane.client.collection('batch_pipeline_prod_artifacts').document(f'{segment}-audio')
    uri = f'gs://synthetic/batch-pipeline/batch_pipeline_prod/owners/{plane.key}/audio/object'
    artifact.set(
        {
            'owner_key': plane.key,
            'owner_id': plane.uid,
            'segment_id': segment,
            'conversation_ids': [],
            'uri': uri,
            'kind': 'audio',
        }
    )
    objects_deleted = []
    monkeypatch.setattr(
        retention,
        'delete_batch_object',
        lambda uid, uri, timeout=None, storage_client=None: objects_deleted.append(uri),
    )
    real_page = batch_pipeline_purge.queries.owner_documents
    held = []

    def page_then_hold(client, namespace, table, key, *, after=None):
        rows = real_page(client, namespace, table, key, after=after)
        if namespace == 'batch_pipeline_prod' and table == 'artifacts' and rows and not held:
            legal_holds.place_legal_hold(plane.uid, issuer='admin', active=True)
            held.append(True)
        return rows

    real_union = batch_pipeline_purge.queries.owner_artifacts

    def union_then_hold(client, namespace, key, uid, *, after=None):
        rows = real_union(client, namespace, key, uid, after=after)
        if namespace == 'batch_pipeline_prod' and rows and not held:
            legal_holds.place_legal_hold(plane.uid, issuer='admin', active=True)
            held.append(True)
        return rows

    monkeypatch.setattr(batch_pipeline_purge.queries, 'owner_documents', page_then_hold)
    monkeypatch.setattr(batch_pipeline_purge.queries, 'owner_artifacts', union_then_hold)
    [(job, generation)] = _reconcile(monkeypatch)
    assert _quick(job, generation) == 'held'
    assert artifact.get().exists and objects_deleted == []
    assert [row.to_dict()['segment_id'] for row in _owed(plane, job)] == [segment]

    monkeypatch.setattr(batch_pipeline_purge.queries, 'owner_documents', real_page)
    monkeypatch.setattr(batch_pipeline_purge.queries, 'owner_artifacts', real_union)
    legal_holds.place_legal_hold(plane.uid, issuer='admin', active=False)
    [(job, generation)] = _redrive(monkeypatch, plane, job)
    assert _quick(job, generation) == 'purged'
    assert not artifact.get().exists and objects_deleted == [uri]
    assert _results_left(plane, cid) == 0
    assert not plane.client.collection(purge_jobs.COLLECTION).document(job).get().exists


def test_checkpointed_runs_resume_from_real_cursors_until_done(monkeypatch, plane, route):
    from database import batch_pipeline_purge
    from database import conversation_batch_purge_jobs as purge_jobs

    cid = f'conv-{uuid4().hex[:8]}'
    _delete(plane, route, cid)
    _seed_batch(plane, cid, mine=0, others=250)  # a long unmatched prefix ...
    mine = plane.client.collection('batch_pipeline_prod_results').document(f'{plane.uid}-zzzz')
    mine.set({'owner_key': plane.key, 'conversation_id': cid, 'segment_id': f'{plane.uid}-zzzz'})  # ... then ours
    real_page = batch_pipeline_purge.queries.owner_documents
    cursors = []

    def recording_page(client, namespace, table, key, *, after=None):
        if namespace == 'batch_pipeline_prod' and table == 'results':
            cursors.append(after.id if after is not None else None)
        return real_page(client, namespace, table, key, after=after)

    monkeypatch.setattr(batch_pipeline_purge.queries, 'owner_documents', recording_page)
    [(job, generation)] = _reconcile(monkeypatch)
    outcomes = []
    for _ in range(80):  # one checkpoint per run: every page, table and phase boundary
        outcomes.append(_quick(job, generation, budget_seconds=0))  # hand off at every checkpoint
        if outcomes[-1] == 'purged':
            break
        [(job, generation)] = _reconcile(monkeypatch)
    assert outcomes[-1] == 'purged' and 'checkpointed' in outcomes
    assert cursors[:3] == [None, f'{plane.uid}-r0099', f'{plane.uid}-r0199']  # each run resumed after the last
    assert not mine.get().to_dict().get('conversation_id')
    assert not plane.client.collection(purge_jobs.COLLECTION).document(job).get().exists


def test_account_wipe_gate_fails_the_run_retryably_and_keeps_the_obligation(monkeypatch, plane, route):
    from database import legal_holds
    from database import conversation_batch_purge_jobs as purge_jobs

    cid = f'conv-{uuid4().hex[:8]}'
    _delete(plane, route, cid)
    _seed_batch(plane, cid, mine=2, others=5)
    legal_holds.acquire_destructive_operation(plane.uid, kind='account_deletion', token='synthetic-wipe')
    [(job, generation)] = _reconcile(monkeypatch)
    with pytest.raises(legal_holds.DestructiveOperationInProgress):
        _quick(job, generation)
    assert _results_left(plane, cid) == 2
    row = plane.client.collection(purge_jobs.COLLECTION).document(job).get().to_dict()
    assert row['last_outcome'] == 'failed' and row['progress']['phase'] == 'segments'
    assert len(_owed(plane, job)) == 2


def _scripted_storage(monkeypatch, plane, statuses, *, seconds=4.5):
    """The real google-cloud-storage SDK; only its HTTP responses are scripted."""
    import requests
    from google.cloud import storage
    from utils.other import local_storage

    client = storage.Client(project='demo-storage-sdk', credentials=AnonymousCredentials())
    calls = []

    def http(method, url, headers, data, target_object, timeout):
        calls.append(timeout)
        time.sleep(seconds)
        response = requests.Response()
        response.status_code = statuses[min(len(calls), len(statuses)) - 1]
        response._content = b'{"error": {"message": "scripted transient storage outage"}}'
        if response.status_code == 204:
            response._content = b''
        response.headers['content-type'] = 'application/json'
        response.request = requests.Request(method, url).prepare()
        return response

    monkeypatch.setattr(client._connection, '_do_request', http)
    monkeypatch.setattr(local_storage, 'create_storage_client', lambda: client)
    monkeypatch.setenv('BUCKET_BATCH_PIPELINE', 'synthetic-bucket')
    return calls


def test_storage_sdk_retries_cannot_hold_the_gate_past_a_foreground_delete(monkeypatch, plane, route):
    """Reviewer round-3 probe: four 503s then 204, 4.5 s each, used to hold the gate 33 s (foreground 409)."""
    from database import conversation_batch_purge_jobs as purge_jobs

    cid = f'conv-{uuid4().hex[:8]}'
    _delete(plane, route, cid)
    _conversation(plane, 'foreground-conversation')
    calls = _scripted_storage(monkeypatch, plane, [503, 503, 503, 503, 204])
    uri = f'gs://synthetic-bucket/batch-pipeline/batch_pipeline_prod/owners/{plane.key}/audio/test.enc#123'
    artifact = plane.client.collection('batch_pipeline_prod_artifacts').document('artifact-1')
    artifact.set({'owner_key': plane.key, 'owner_id': plane.uid, 'conversation_ids': [cid], 'uri': uri})
    [(job, generation)] = _reconcile(monkeypatch)
    outcomes, errors = [], []

    def background():
        try:
            outcomes.append(_quick(job, generation))
        except Exception as error:
            errors.append(type(error).__name__)

    worker = threading.Thread(target=background)
    worker.start()
    for _ in range(100):  # wait until the purge is inside its storage call, holding the gate
        if calls:
            break
        time.sleep(0.05)
    with TestClient(route.app) as foreground:
        started = time.monotonic()
        response = foreground.delete('/v1/conversations/foreground-conversation?cascade=true')
        waited = time.monotonic() - started
    worker.join(timeout=60)
    assert response.status_code == 204, waited
    assert waited < 10.0
    # One bounded attempt, no SDK retry; the unit failed retryably and released the gate.
    assert len(calls) == 1 and calls[0] <= 5.0
    assert errors == ['ServiceUnavailable'] and outcomes == []
    assert artifact.get().exists
    row = plane.client.collection(purge_jobs.COLLECTION).document(job).get().to_dict()
    assert row['last_outcome'] == 'failed'  # the debt is kept

    # Storage recovers: the queue's retry of the same generation completes the purge.
    calls_after = _scripted_storage(monkeypatch, plane, [204], seconds=0.0)
    assert _quick(job, generation) == 'purged'
    assert calls_after and not artifact.get().exists


def test_real_unit_gate_expiry_frees_foreground_deletes_when_release_is_lost(monkeypatch, plane, route):
    from database import legal_holds

    _conversation(plane, 'foreground-conversation')
    monkeypatch.setattr(legal_holds, 'UNIT_EXPIRY_SECONDS', 1.0)
    monkeypatch.setattr(legal_holds, 'UNIT_HOLD_SECONDS', 0.8)
    monkeypatch.setattr(legal_holds, 'UNIT_BODY_SECONDS', 0.5)
    monkeypatch.setattr(legal_holds, '_release_bounded_unit', lambda *args, **kwargs: None)  # release never lands
    with legal_holds.bounded_destructive_unit(plane.uid):
        pass
    gate = plane.client.document(f'legal_hold_deletion_gates/{plane.uid}').get().to_dict()
    assert gate['state'] == 'running' and gate['expires_at']
    with TestClient(route.app) as foreground:
        started = time.monotonic()
        response = foreground.delete('/v1/conversations/foreground-conversation?cascade=true')
        waited = time.monotonic() - started
    assert response.status_code == 204
    assert waited < 5.0


def test_real_firestore_rpc_past_the_unit_deadline_is_not_sent(plane):
    from database import rpc_deadline

    rpc_deadline.bind_firestore_client(plane.client)
    ref = plane.client.collection('synthetic_deadline').document('d1')
    with rpc_deadline.rpc_deadline(rpc_deadline.now() - 0.001):
        with pytest.raises(rpc_deadline.RpcDeadlineExceeded):
            ref.set({'erased': True})
    with rpc_deadline.rpc_deadline(rpc_deadline.now() + 5):
        ref.set({'erased': True})  # one bounded attempt on the real client
    assert ref.get().to_dict() == {'erased': True}


def test_slow_remote_erasure_keeps_the_gate_until_it_resolves_real_transport(monkeypatch, plane, route):
    """Reviewer round-4 probe as a regression: a slowly progressing storage response outlives the unit's
    10 s expiry. Real google-cloud-storage SDK and requests transport over a loopback socket, real gate,
    real hold writer, real public route. The gate must not change hands, nor a hold commit, before the
    erasure's outcome is known."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from google.cloud import storage
    from database import legal_holds
    from utils.other import local_storage

    cid = f'conv-{uuid4().hex[:8]}'
    _delete(plane, route, cid)
    _conversation(plane, 'foreground-conversation')
    entered, erased_at, timeline = threading.Event(), {}, {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_DELETE(self):
            timeline['http_started'] = time.monotonic()
            entered.set()
            self.wfile.write(b'HTTP/1.1 204 No Content\r\nX-Progress: ')
            self.wfile.flush()
            for _ in range(13):  # progress below the socket read timeout, past the unit expiry
                time.sleep(1)
                self.wfile.write(b'x')
                self.wfile.flush()
            erased_at['t'] = time.monotonic()  # the remote side effect lands here
            self.wfile.write(b'\r\nContent-Length: 0\r\nConnection: close\r\n\r\n')
            self.wfile.flush()

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    client = storage.Client(
        project='demo-slow-http',
        credentials=AnonymousCredentials(),
        client_options={'api_endpoint': f'http://127.0.0.1:{server.server_port}'},
    )
    monkeypatch.setattr(local_storage, 'create_storage_client', lambda: client)
    monkeypatch.setenv('BUCKET_BATCH_PIPELINE', 'synthetic-bucket')
    uri = f'gs://synthetic-bucket/batch-pipeline/batch_pipeline_prod/owners/{plane.key}/audio/a.enc#123'
    artifact = plane.client.collection('batch_pipeline_prod_artifacts').document('artifact-1')
    artifact.set({'owner_key': plane.key, 'owner_id': plane.uid, 'conversation_ids': [cid], 'uri': uri})
    [(job, generation)] = _reconcile(monkeypatch)
    errors = []
    worker = threading.Thread(target=lambda: _run_capturing(job, generation, errors))
    try:
        worker.start()
        assert entered.wait(10)
        time.sleep(10.5)  # past the unit gate's 10 s expiry, request still in flight
        hold_attempt = {}
        try:
            legal_holds.place_legal_hold(plane.uid, issuer='admin')
            hold_attempt['committed_at'] = time.monotonic()
        except legal_holds.DestructiveOperationInProgress:
            hold_attempt['rejected_at'] = time.monotonic()
        with TestClient(route.app) as foreground:
            response = foreground.delete('/v1/conversations/foreground-conversation?cascade=true')
        timeline['foreground_done'] = time.monotonic()
        # The busy gate accepts the foreground delete without erasing anything: hidden, owed, retained.
        row = plane.client.document(f'users/{plane.uid}/conversations/foreground-conversation').get()
        erased_before_resolution = not row.exists
        worker.join(20)
        assert 'rejected_at' in hold_attempt, 'a hold committed while the erasure was unresolved'
        assert response.status_code == 204
        assert not erased_before_resolution, 'the foreground erased while the remote erasure was unresolved'
        assert row.to_dict()['deleted'] is True
        legal_holds.place_legal_hold(plane.uid, issuer='admin')  # now it can, and nothing erases after it
        assert not worker.is_alive()
        assert _drain_erasures(monkeypatch, route, passes=1) == ['held']
        assert _exists(plane, 'users', plane.uid, 'conversations', 'foreground-conversation')
    finally:
        worker.join(20)
        server.shutdown()
        server.server_close()
        client.close()


def _run_capturing(job, generation, errors):
    try:
        _quick(job, generation)
    except BaseException as error:  # the late response overran the unit: retryable failure, debt kept
        errors.append(type(error).__name__)


def test_unanswered_delete_is_not_settled_by_a_retry_503_real_transport(monkeypatch, plane, route):
    """Round-5 item 1 on the real transport: the first DELETE is never answered (client times out) but
    lands later; the retries get 503. The gate must stay held, so no hold commits before that erasure,
    and only a later definitive 404 for the same pinned generation settles it."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from google.cloud import storage
    from database import conversation_batch_purge_jobs as purge_jobs
    from database import legal_holds
    from utils.other import local_storage

    cid = f'conv-{uuid4().hex[:8]}'
    _delete(plane, route, cid)
    _conversation(plane, 'foreground-conversation')
    first_landed, lock, calls = threading.Event(), threading.Lock(), []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_DELETE(self):
            with lock:
                calls.append(time.monotonic())
                number = len(calls)
            if number == 1:
                time.sleep(8)  # the client gives up; the server operation continues
                first_landed.set()
                status, body = 204, b''
            elif first_landed.is_set():
                status, body = 404, b'{"error": {"code": 404, "message": "gone"}}'
            else:
                status, body = 503, b'{"error": {"code": 503, "message": "unavailable"}}'
            try:
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    client = storage.Client(
        project='demo-unanswered',
        credentials=AnonymousCredentials(),
        client_options={'api_endpoint': f'http://127.0.0.1:{server.server_port}'},
    )
    monkeypatch.setattr(local_storage, 'create_storage_client', lambda: client)
    monkeypatch.setenv('BUCKET_BATCH_PIPELINE', 'synthetic-bucket')
    uri = f'gs://synthetic-bucket/batch-pipeline/batch_pipeline_prod/owners/{plane.key}/audio/a.enc#123'
    artifact = plane.client.collection('batch_pipeline_prod_artifacts').document('artifact-1')
    artifact.set({'owner_key': plane.key, 'owner_id': plane.uid, 'conversation_ids': [cid], 'uri': uri})
    gate_ref = plane.client.document(f'legal_hold_deletion_gates/{plane.uid}')
    try:
        [(job, generation)] = _reconcile(monkeypatch)
        with pytest.raises(Exception) as unanswered:
            _quick(job, generation)
        assert type(unanswered.value).__name__ in {'ReadTimeout', 'ConnectionError', 'Timeout'}
        assert len(calls) == 1 + legal_holds.UNIT_REMOTE_RESOLVE_ATTEMPTS  # retries answered 503
        gate = gate_ref.get().to_dict()
        assert gate['state'] == 'running' and gate['remote_inflight'] is True  # not settled by a 503
        with pytest.raises(legal_holds.DestructiveOperationInProgress):
            legal_holds.place_legal_hold(plane.uid, issuer='admin')  # no hold before the late erasure
        assert first_landed.wait(10)

        # The next run settles it: the same pinned delete now answers 404, the generation is gone.
        gate_ref.update({'remote_inflight_at': gate['remote_inflight_at'] - timedelta(minutes=5)})
        plane.client.collection(purge_jobs.COLLECTION).document(job).update({'due_at': purge_jobs._now()})
        [(job, generation)] = _reconcile(monkeypatch)
        assert _quick(job, generation) == 'purged'
        assert not artifact.get().exists
        with TestClient(route.app) as foreground:
            assert foreground.delete('/v1/conversations/foreground-conversation?cascade=true').status_code == 204
        legal_holds.place_legal_hold(plane.uid, issuer='admin')  # after the erasure, not before it
    finally:
        server.shutdown()
        server.server_close()
        client.close()


def _other_owner_rows(plane):
    key = hashlib.sha256(b'synthetic-unrelated-owner').hexdigest()
    ref = plane.client.collection('batch_pipeline_prod_results').document(f'{plane.uid}-unrelated')
    ref.set({'owner_key': key, 'conversation_id': 'late-a', 'segment_id': ref.id})
    return ref


def _late_writes(plane, cids, *, others):
    for cid in cids:
        plane.client.collection('batch_pipeline_prod_results').document(f'{plane.uid}-{cid}').set(
            {'owner_key': plane.key, 'conversation_id': cid, 'segment_id': f'{plane.uid}-{cid}'}
        )
    for cid in others:
        _seed_batch(plane, cid, mine=0, others=1)


def test_delayed_pass_erases_a_day_of_late_writes_in_one_owner_traversal(plane, route, monkeypatch):
    from database import conversation_batch_purge_jobs as jobs
    from database import privacy_check_metrics

    cids = ['late-a', 'late-b', 'late-c']
    for cid in cids:
        _delete(plane, route, cid)
    for immediate, generation in _reconcile(monkeypatch):
        assert _quick(immediate, generation) == 'purged'
    delayed = list(plane.client.collection(jobs.COLLECTION).stream())
    assert len(delayed) == 3 and all(row.get('post_window') is True for row in delayed)
    assert len({row.get('post_window_due_at').timestamp() % 86400 for row in delayed}) == 1, 'one owner, one slot'
    assert _reconcile(monkeypatch) == []

    # Writes from in-flight attempts become visible after the first pass removed its jobs.
    _late_writes(plane, cids, others=['kept'])
    unrelated = _other_owner_rows(plane)
    now = datetime.now(timezone.utc) + timedelta(days=2)
    monkeypatch.setattr(jobs, '_now', lambda: now)
    [(leader, generation)] = _reconcile(monkeypatch)  # one dispatch for the owner
    completed = privacy_check_metrics.POST_WINDOW_SWEEPS.labels('conversation_deleted')
    before = completed._value.get()
    assert _quick(leader, generation) == 'purged'
    assert [_results_left(plane, cid) for cid in cids] == [0, 0, 0]
    assert _results_left(plane, 'other-0') == 1 and unrelated.get().exists
    assert list(plane.client.collection(jobs.COLLECTION).stream()) == []
    assert completed._value.get() == before + 1


def test_delayed_pass_notifies_every_member_and_keeps_all_jobs_if_the_last_notice_fails(plane, route, monkeypatch):
    from database import batch_go_privacy
    from database import conversation_batch_purge_jobs as jobs

    cids = ['notice-a', 'notice-b', 'notice-c']
    for cid in cids:
        _delete(plane, route, cid)
    for immediate, generation in _reconcile(monkeypatch):
        assert _quick(immediate, generation) == 'purged'
    sent, fail = [], [True]

    def send(_target, payload, *, read_timeout=2):
        sent.append(payload['conversation_id'])
        if fail[0] and len(sent) == len(cids):
            raise RuntimeError('synthetic notice failure')

    monkeypatch.setattr(batch_go_privacy, 'in_privacy_scope', lambda _uid: True)
    monkeypatch.setattr(batch_go_privacy, '_target', lambda: ('https://go.invalid', 'audience'))
    monkeypatch.setattr(batch_go_privacy, '_send', send)
    now = datetime.now(timezone.utc) + timedelta(days=2)
    monkeypatch.setattr(jobs, '_now', lambda: now)
    [(leader, generation)] = _reconcile(monkeypatch)
    with pytest.raises(RuntimeError, match='notice unavailable'):
        _quick(leader, generation)
    assert sorted(sent) == cids
    assert len(list(plane.client.collection(jobs.COLLECTION).stream())) == 3

    fail[0] = False
    sent.clear()
    now += timedelta(seconds=jobs.MAX_REDRIVE_SECONDS)
    for job, generation in _reconcile(monkeypatch):
        assert _quick(job, generation) == 'purged'
    assert sorted(sent) == cids
    assert list(plane.client.collection(jobs.COLLECTION).stream()) == []


def test_delayed_pass_keeps_every_member_under_a_legal_hold(plane, route, monkeypatch):
    from database import conversation_batch_purge_jobs as jobs
    from database import legal_holds

    cids = ['held-a', 'held-b']
    for cid in cids:
        _delete(plane, route, cid)
    for immediate, generation in _reconcile(monkeypatch):
        assert _quick(immediate, generation) == 'purged'
    _late_writes(plane, cids, others=[])
    legal_holds.place_legal_hold(plane.uid, issuer='admin')
    now = datetime.now(timezone.utc) + timedelta(days=2)
    monkeypatch.setattr(jobs, '_now', lambda: now)
    assert _reconcile(monkeypatch) == []  # Nothing starts for a held person.
    leader = jobs.post_window_job(plane.client, plane.uid, cids[0])[0].id  # Nor does a run already sent erase.
    assert _quick(leader, jobs.claim_dispatch(leader)[0]) == 'held'
    assert [_results_left(plane, cid) for cid in cids] == [1, 1]
    assert len(list(plane.client.collection(jobs.COLLECTION).stream())) == 2


def test_delayed_pass_keeps_a_member_deleted_again_while_it_ran(plane, route, monkeypatch):
    from database import conversation_batch_purge_jobs as jobs

    cids = ['again-a', 'again-b']
    for cid in cids:
        _delete(plane, route, cid)
    for immediate, generation in _reconcile(monkeypatch):
        assert _quick(immediate, generation) == 'purged'
    now = datetime.now(timezone.utc) + timedelta(days=2)
    monkeypatch.setattr(jobs, '_now', lambda: now)
    [(leader, generation)] = _reconcile(monkeypatch)
    [follower] = [row for row in plane.client.collection(jobs.COLLECTION).stream() if row.id != leader]
    real = jobs.finish_run

    def rearm_then_finish(*args, **kwargs):
        follower.reference.set({'arm_revision': 'deleted-again'}, merge=True)
        return real(*args, **kwargs)

    monkeypatch.setattr(jobs, 'finish_run', rearm_then_finish)
    assert _quick(leader, generation) == 'purged'
    [left] = plane.client.collection(jobs.COLLECTION).stream()
    assert left.id == follower.id and left.get('post_window_due_at') <= now


def test_filtered_execution_scan_pages_past_tied_execute_at_rows(plane, monkeypatch):
    monkeypatch.setenv('BATCH_PRIVACY_LATE_SWEEP_EXECUTE_REASONS', 'account_deleted')
    now = datetime.now(timezone.utc)
    execute_at = now - timedelta(minutes=20)
    intents = plane.client.collection(late_sweeps.COLLECTION)
    batch = plane.client.batch()
    for index in range(late_sweeps.RESTRICTED_EXECUTE_SCAN):
        batch.set(
            intents.document(f'a-skipped-{index:04d}'),
            {'uid': plane.uid, 'reason': 'recording_policy', 'execute_at': execute_at},
        )
    batch.commit()
    intents.document('z-admitted').set({'uid': plane.uid, 'reason': 'account_deleted', 'execute_at': execute_at})

    found = list(
        late_sweeps._execution_candidates(
            plane.client,
            now,
            cap=4,
            reasons=frozenset({'account_deleted'}),
        )
    )

    assert [event.id for event in found] == ['z-admitted']


@pytest.mark.parametrize(
    'policy',
    [
        'account_deleted',
        'data_protection',
        'recording_policy',
        'conversation_recording',
        'replaced_recording',
        'replaced_recording_without_sync',
    ],
)
def test_late_privacy_sweep_recovers_an_inflight_object(plane, monkeypatch, tmp_path, policy):
    from datetime import datetime, timezone

    from database import batch_privacy_late_intents as intents, batch_privacy_late_sweeps as sweeps
    from database import legal_holds, privacy_check_metrics as metrics
    from utils.other.local_storage import LocalStorageClient

    client, uid = plane.client, plane.uid
    scoped = policy in {'conversation_recording', 'replaced_recording', 'replaced_recording_without_sync'}
    reason = 'recording_policy' if scoped else policy
    storage = LocalStorageClient(tmp_path / 'late-purge')
    name = 'synthetic-late-batch'
    monkeypatch.setenv('BUCKET_BATCH_PIPELINE', name)
    monkeypatch.setattr(sweeps, 'create_storage_client', lambda: storage)
    mirrored = []

    def reconcile_postgres(namespace, owner):
        mirrored.append((namespace, owner))
        return 1

    monkeypatch.setattr(sweeps, 'purge_owner', reconcile_postgres)
    artifacts = client.collection('batch_pipeline_prod_artifacts')
    cid = 'synthetic-recording'
    pending = datetime.now(timezone.utc) + timedelta(minutes=30)

    def receipt(key, owner=uid, source=cid, record_origin=True):
        segment = f'synthetic-{key}'
        object_name = f'batch-pipeline/batch_pipeline_prod/owners/{plane.key}/results/{segment}/{uuid4().hex}.enc'
        ref = artifacts.document(key)
        ref.set(
            {
                'owner_key': plane.key,
                'owner_id': owner,
                'segment_id': segment,
                'conversation_ids': [source],
                'kind': 'results',
                'record_origin': record_origin,
                'record_lane_owner': 'batch_live_v1',
                'uri': f'gs://{name}/{object_name}',
                'write_pending_until': pending,
            }
        )
        return ref, storage.bucket(name).blob(object_name)

    old, stale = receipt('late')
    other, unrelated = receipt('unrelated', owner='another-synthetic-owner')
    unrelated.upload_from_string(b'outside the erasure scope')
    if reason == 'recording_policy':
        nonrecord, nonrecord_audio = receipt('nonrecord', record_origin=False)
        nonrecord_audio.upload_from_string(b'known non-recording audio')
    user = client.collection('users').document(uid)
    if scoped:
        conversation = user.collection('conversations').document(cid)
        conversation.set({'record_lane_owner': 'batch_live_v1', 'private_cloud_sync_enabled': True})
        other_source, other_audio = receipt('another-recording', source='another-synthetic-conversation')
        other_audio.upload_from_string(b'outside the recording scope')
        if policy == 'replaced_recording':
            conversation.set({'record_lane_owner': 'batch_live_v1', 'private_cloud_sync_enabled': False})
        elif policy == 'replaced_recording_without_sync':
            conversation.set({'record_lane_owner': 'batch_live_v1'})
        else:
            conversation.update({'private_cloud_sync_enabled': False})
        # Even a re-enable before reconciliation cannot cancel the earlier obligation.
        conversation.update({'private_cloud_sync_enabled': True})
    elif reason == 'account_deleted':
        # Irreversible completion, after the primary wipe has removed the root.
        user.delete()
        client.collection('account_deletions').document(uid).set({'wipe_status': 'completed'})
    elif reason == 'data_protection':
        user.update({'data_protection_level': 'e2ee'})
    else:
        user.update({'private_cloud_sync_enabled': False})

    [intent] = list(client.collection(intents.COLLECTION).stream())
    data = intent.to_dict()
    assert data['reason'] == reason
    if policy == 'conversation_recording':
        # A masked edit that omits the lane leaves the committed lane to the reconciler.
        assert 'scope_verified' not in data
        assert sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=client) == {'scope_verified': 1}
    else:
        if reason != 'account_deleted':
            _assert_commit_proof(intent)
        assert sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=client) == {}

    # The delayed provider write lands after the privacy mutation, while the
    # original create-only receipt still predates the new policy.
    stale.upload_from_string(b'in-flight object')
    # workerd stages audio without a receipt; only an account wipe sweeps that prefix.
    staging = f'batch-pipeline/batch_pipeline_prod/session-staging/owners/{plane.key}/chunk/audio'
    staged = storage.bucket(name).blob(staging)
    other_staged = storage.bucket(name).blob(staging.replace(plane.key, 'another-owner-key'))
    staged.upload_from_string(b'staged by a leased worker')
    other_staged.upload_from_string(b'another owner')
    if reason != 'account_deleted':
        new, fresh = receipt('newer')
        fresh.upload_from_string(b'new-policy object')

    clock = [data['changed_at'] + intents.DELAY + timedelta(seconds=1)]
    monkeypatch.setattr(sweeps, '_now', lambda: clock[0])
    assert sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=client) == {'waiting_for_upload': 1}
    assert stale.exists()

    clock[0] = pending + timedelta(seconds=10)
    legal_holds.place_legal_hold(uid, issuer='legal_hold_service', firestore_client=client)
    assert sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=client) == {'held': 1}
    assert old.get().exists and stale.exists() and staged.exists()
    legal_holds.place_legal_hold(uid, issuer='legal_hold_service', active=False, firestore_client=client)

    clock[0] += sweeps.HOLD_RETRY + timedelta(seconds=5)
    completed = metrics.POST_WINDOW_SWEEPS.labels(reason)
    before = completed._value.get()
    for _ in range(10):
        sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=client)
        if not intent.reference.get().exists:
            break
        clock[0] += timedelta(seconds=10)

    assert not intent.reference.get().exists
    assert not old.get().exists and not stale.exists()
    assert other.get().exists and unrelated.exists()
    assert staged.exists() is (reason != 'account_deleted') and other_staged.exists()
    if reason != 'account_deleted':
        assert new.get().exists and fresh.exists()
    if scoped:
        assert other_source.get().exists and other_audio.exists()
    if reason == 'recording_policy':
        assert nonrecord.get().exists and nonrecord_audio.exists()
    assert ('batch_pipeline_prod', uid) in mirrored
    assert completed._value.get() == before + 1
    assert sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=client) == {}


@pytest.mark.parametrize(
    'origin,legacy',
    [(True, False), (True, True), (False, False)],
    ids=['native-provenance', 'missing-provenance', 'known-non-recording'],
)
def test_recording_revocation_recovers_crashed_pre_admission_upload(plane, monkeypatch, tmp_path, origin, legacy):
    client, uid = plane.client, plane.uid
    namespace, bucket = 'batch_pipeline_dev', 'synthetic-late-batch'
    storage = LocalStorageClient(tmp_path / 'crashed-upload')
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setenv('BUCKET_BATCH_PIPELINE', bucket)
    monkeypatch.setattr(late_sweeps, 'create_storage_client', lambda: storage)
    monkeypatch.setattr(late_sweeps, 'purge_owner', lambda namespace, owner: 0)
    user = client.collection('users').document(uid)
    user.update({'private_cloud_sync_enabled': True})
    cid = 'synthetic-recording'
    user.collection('conversations').document(cid).set(
        {'private_cloud_sync_enabled': True, **({'record_lane_owner': 'batch_live_v1'} if origin else {})}
    )
    store = FirestoreStore(namespace, firestore_client=client)
    artifacts = create_artifact_store(store, storage, bucket, b'x' * 32)
    item = WorkItem(
        'synthetic-unit', uid, 100, 'record:pending', 1, Priority.FRESH, conversation_id=cid, privacy_generation=0
    )
    receipt_collection = client.collection(f'{namespace}_artifacts')
    unit_job = client.collection(f'{namespace}_jobs').document(item.segment_id)

    class UploadProcessExited(BaseException):
        pass

    upload = LocalBlob.upload_from_file

    def revoke_during_upload(blob, file_obj, *args, **kwargs):
        assert not unit_job.get().exists
        [receipt] = receipt_collection.stream()
        assert receipt.get('record_origin') is origin
        if legacy:
            receipt.reference.update({'record_origin': firestore.DELETE_FIELD})
        assert not blob.exists()
        user.update({'private_cloud_sync_enabled': False})
        upload(blob, file_obj, *args, **kwargs)
        raise UploadProcessExited()

    monkeypatch.setattr(LocalBlob, 'upload_from_file', revoke_during_upload)
    with pytest.raises(UploadProcessExited):
        artifacts.stage_audio(
            item, b'synthetic audio', record_origin=origin, record_lane_owner='batch_live_v1' if origin else None
        )

    [receipt] = receipt_collection.stream()
    assert ('record_origin' in receipt.to_dict()) is not legacy
    [intent] = client.collection(late_intents.COLLECTION).stream()
    assert intent.get('reason') == 'recording_policy'
    assert not unit_job.get().exists
    blob = storage.bucket(bucket).blob(receipt.get('uri').removeprefix(f'gs://{bucket}/'))
    assert blob.exists()
    _assert_commit_proof(intent)
    assert late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=client) == {}

    clock = [intent.get('changed_at') + late_intents.DELAY + timedelta(seconds=1)]
    monkeypatch.setattr(late_sweeps, '_now', lambda: clock[0])
    # The first page visits the empty prod-named namespace of this emulator.
    assert late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=client) == {'progress': 1}
    clock[0] += late_sweeps.PAGE_RETRY
    expected = 'waiting_for_upload' if origin else 'progress'
    assert late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=client) == {expected: 1}
    assert blob.exists()

    clock[0] = receipt.get('write_pending_until') + timedelta(seconds=10)
    for _ in range(10):
        outcomes = late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=client)
        assert 'retry' not in outcomes
        if outcomes == {'completed': 1}:
            break
        clock[0] += late_sweeps.PAGE_RETRY

    assert not intent.reference.get().exists
    assert receipt.reference.get().exists is (not origin)
    assert blob.exists() is (not origin)


@pytest.mark.parametrize('denied_at_commit', [True, False], ids=['opt-out', 'same-commit-restore'])
def test_audio_admission_preserves_recording_erasure_window(plane, monkeypatch, tmp_path, denied_at_commit):
    from utils.batch_pipeline.live import record_identity, register_recording
    from utils.batch_pipeline.record_provider import admit_record_units

    client, uid = plane.client, plane.uid
    namespace, bucket = 'batch_pipeline_dev', 'synthetic-late-batch'
    storage = LocalStorageClient(tmp_path / 'admitted-audio')
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setenv('BUCKET_BATCH_PIPELINE', bucket)
    monkeypatch.setenv('BATCH_PIPELINE_RECORD_PROTOCOL_READY', 'true')
    monkeypatch.setattr(late_sweeps, 'create_storage_client', lambda: storage)
    monkeypatch.setattr(late_sweeps, 'purge_owner', lambda *_: 0)
    user = client.collection('users').document(uid)
    user.update({'private_cloud_sync_enabled': True})
    cid = 'synthetic-recording'
    row = {
        'id': cid,
        'status': 'completed',
        'record_lane_owner': 'batch_live_v1',
        'record_audio_closed': True,
        'private_cloud_sync_enabled': True,
        'finished_at': datetime.now(timezone.utc),
    }
    user.collection('conversations').document(cid).set(row)
    store = FirestoreStore(namespace, firestore_client=client)
    assert register_recording(uid, row, store=store)
    content, segment = record_identity(uid, cid)
    binding = ProjectionBinding(
        uid,
        'bp_' + content,
        content,
        (segment,),
        target_conversation_id=cid,
        record_origin=True,
        native_record=True,
        language='en',
        private_cloud_sync_enabled=True,
    )
    item = WorkItem(
        segment, uid, time.time() - 10, 'record:pending', 1, Priority.FRESH, conversation_id=cid, privacy_generation=0
    )
    artifacts = create_artifact_store(store, storage, bucket, b'x' * 32)
    receipts = client.collection(f'{namespace}_artifacts')
    upload = LocalBlob.upload_from_file
    reserved = []

    def change_policy_before_object_lands(blob, file_obj, *args, **kwargs):
        [receipt] = receipts.stream()
        reserved.append(receipt)
        # Firestore's REQUEST_TIME has millisecond precision; separate it from reservation creation.
        time.sleep(0.005)
        batch = client.batch()
        batch.update(user, {'private_cloud_sync_enabled': False})
        if not denied_at_commit:
            batch.update(user, {'private_cloud_sync_enabled': True})
        batch.commit()
        assert not blob.exists()
        upload(blob, file_obj, *args, **kwargs)
        if denied_at_commit:
            user.update({'private_cloud_sync_enabled': True})

    monkeypatch.setattr(LocalBlob, 'upload_from_file', change_policy_before_object_lands)
    uri = artifacts.stage_audio(item, b'synthetic audio', record_origin=True, record_lane_owner='batch_live_v1')
    [before_admission] = reserved
    [intent] = client.collection(late_intents.COLLECTION).stream()
    changed_at = intent.get('changed_at')
    deadline = before_admission.get('write_pending_until')
    assert before_admission.create_time <= changed_at <= deadline
    assert (
        admit_record_units(
            store,
            [replace(item, audio_uri=uri)],
            binding,
            time.time(),
            namespace=namespace,
            policy=BatchUnitPolicy(batch_enabled=True),
            require_artifacts=True,
        )['outcome']
        == 'batch'
    )
    receipt = before_admission.reference
    assert 'write_pending_until' not in receipt.get().to_dict()
    blob = storage.bucket(bucket).blob(uri.removeprefix(f'gs://{bucket}/').split('#', 1)[0])
    assert blob.exists()

    clock = [changed_at + late_intents.DELAY + timedelta(seconds=1)]
    assert clock[0] < deadline
    monkeypatch.setattr(late_sweeps, '_now', lambda: clock[0])
    reconcile = late_sweeps.reconcile_batch_privacy_late_sweeps
    if denied_at_commit:
        _assert_commit_proof(intent)
        for _ in range(8):
            clock[0] += late_sweeps.PAGE_RETRY
            if reconcile(firestore_client=client) == {'completed': 1}:
                break
    else:
        assert reconcile(firestore_client=client) == {'superseded': 1}

    assert not intent.reference.get().exists
    assert blob.exists() is (not denied_at_commit)
    assert receipt.get().exists is (not denied_at_commit)


def test_existing_record_job_supplies_artifact_provenance_without_projection_binding(plane, monkeypatch, tmp_path):
    namespace = 'batch_pipeline_dev'
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    store = FirestoreStore(namespace, firestore_client=plane.client)
    storage = LocalStorageClient(tmp_path / 'record-job-artifact')
    artifacts = create_artifact_store(store, storage, 'synthetic-late-batch', b'x' * 32)
    item = WorkItem('synthetic-unit', plane.uid, 100, 'record:pending', 1, Priority.FRESH, privacy_generation=0)
    plane.client.collection(f'{namespace}_jobs').document(item.segment_id).set(
        {'owner_id': plane.uid, 'record_origin': True}
    )

    artifacts.stage_audio(item, b'synthetic audio')

    [receipt] = plane.client.collection(f'{namespace}_artifacts').stream()
    assert receipt.get('record_origin') is True


@pytest.mark.parametrize('origin', [False, True])
async def test_sync_intake_persists_provenance_before_admission(plane, monkeypatch, tmp_path, origin):
    namespace = 'batch_pipeline_dev'
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setenv('BATCH_ADMISSION_LANGUAGE_EXCLUSION_ENABLED', 'false')
    monkeypatch.setattr(funded_processing, 'consent_allows', lambda *_: True)
    monkeypatch.setattr(stt_cap_dispatch, 'sync_allowed', lambda *a, **k: True)
    store = FirestoreStore(namespace, firestore_client=plane.client)
    storage = LocalStorageClient(tmp_path / 'sync-stage')
    artifacts = create_artifact_store(store, storage, 'synthetic-late-batch', b'x' * 32)
    monkeypatch.setattr(intake, 'artifacts_for', lambda _: artifacts)
    monkeypatch.setattr(intake.legacy_dark, 'current_mode', lambda *_: intake.LegacySyncMode.ON)
    monkeypatch.setattr(
        batch_language,
        'resolve_language',
        lambda *a, **k: SimpleNamespace(
            language='en', evidence='declared', confidence=1.0, parakeet_safe=True, probe_seconds=0
        ),
    )
    user = plane.client.collection('users').document(plane.uid)
    user.update({'language': 'en', 'private_cloud_sync_enabled': True})
    cid = 'synthetic-sync-capture'
    user.collection('conversations').document(cid).set(
        {'language': 'en', **({'record_lane_owner': 'batch_sync_v1'} if origin else {})}
    )

    class StopBeforeAdmission(BaseException):
        pass

    observed = {}

    def check_receipt(blob, file_obj, *args, **kwargs):
        [receipt] = plane.client.collection(f'{namespace}_artifacts').stream()
        observed['record_origin'] = receipt.get('record_origin')
        observed['job_exists'] = (
            plane.client.collection(f'{namespace}_jobs').document(receipt.get('segment_id')).get().exists
        )
        observed['object_exists'] = blob.exists()
        raise StopBeforeAdmission()

    monkeypatch.setattr(LocalBlob, 'upload_from_file', check_receipt)
    with pytest.raises(StopBeforeAdmission):
        await intake.accept_upload(
            uid=plane.uid,
            job_id='synthetic-sync',
            content_id='synthetic-sync',
            paths=[],
            lane='fresh',
            recording_age_seconds=0,
            source='desktop' if origin else 'omi',
            should_lock=False,
            conversation_id=cid,
            client_device_id=None,
            client_platform='ios',
            decode=lambda _: (unit for unit in (audio_unit(100, b'\x01\x00' * 16000),)),
            policy=BatchUnitPolicy(batch_enabled=True, live_record_enabled=origin),
        )
    assert observed == {'record_origin': origin, 'job_exists': False, 'object_exists': False}


@pytest.mark.parametrize('policy', [{'uses_custom_stt': True}, {'private_cloud_sync_enabled': False}])
@pytest.mark.parametrize('claim_after_edit', [False, True])
def test_ordinary_conversation_policy_edit_preserves_pending_unknown_artifact(
    plane, monkeypatch, tmp_path, policy, claim_after_edit
):
    client, uid = plane.client, plane.uid
    bucket = 'synthetic-late-batch'
    storage = LocalStorageClient(tmp_path / 'ordinary-capture')
    monkeypatch.setenv('BUCKET_BATCH_PIPELINE', bucket)
    monkeypatch.setattr(late_sweeps, 'create_storage_client', lambda: storage)
    mirror = MagicMock(return_value=0)
    monkeypatch.setattr(late_sweeps, 'purge_owner', mirror)
    cid = 'ordinary-sync-conversation'
    conversation = client.collection('users').document(uid).collection('conversations').document(cid)
    conversation.set({'private_cloud_sync_enabled': True})
    path = f'batch-pipeline/batch_pipeline_prod/owners/{plane.key}/audio/unit/{uuid4().hex}.enc'
    blob = storage.bucket(bucket).blob(path)
    blob.upload_from_string(b'pending ordinary audio')
    receipt = client.collection('batch_pipeline_prod_artifacts').document('ordinary-audio')
    deadline = datetime.now(timezone.utc) + timedelta(minutes=30)
    receipt.set(
        {
            'owner_key': plane.key,
            'owner_id': uid,
            'conversation_ids': [cid],
            'kind': 'audio',
            'segment_id': 'unit',
            'uri': f'gs://{bucket}/{path}',
            'write_pending_until': deadline,
        }
    )
    conversation.update(policy)
    if claim_after_edit:
        conversation.update({'record_lane_owner': 'batch_live_v1'})
    clock = [deadline + timedelta(seconds=10)]
    monkeypatch.setattr(late_sweeps, '_now', lambda: clock[0])
    for _ in range(8):
        late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=client)
        clock[0] += timedelta(seconds=10)
    assert receipt.get().exists and blob.exists()
    assert not list(client.collection(late_intents.COLLECTION).stream())
    mirror.assert_not_called()


def test_maskless_account_revocation_arms_recording_erasure(plane):
    user = plane.client.collection('users').document(plane.uid)
    user.set({'private_cloud_sync_enabled': True})
    assert not list(plane.client.collection(late_intents.COLLECTION).stream())
    user.set({'private_cloud_sync_enabled': False})
    [intent] = plane.client.collection(late_intents.COLLECTION).stream()
    assert intent.get('reason') == 'recording_policy'
    assert intent.get('conversation_id') == ''


def _register_pending_artifact(plane, monkeypatch, tmp_path, variant, *, kind='result'):
    bucket, namespace, uid = 'synthetic-late-batch', 'batch_pipeline_dev', plane.uid
    storage = LocalStorageClient(tmp_path / 'artifact-upload')
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setenv('BUCKET_BATCH_PIPELINE', bucket)
    monkeypatch.setattr(late_sweeps, 'create_storage_client', lambda: storage)
    monkeypatch.setattr(late_sweeps, 'purge_owner', lambda *_: 0)
    user = plane.client.collection('users').document(uid)
    user.update({'private_cloud_sync_enabled': True})
    cid, segment = 'synthetic-source', 'synthetic-unit'
    origin = variant != 'legacy-nonrecording'
    lane = {'desktop-sync': 'batch_sync_v1', 'native': 'batch_live_v1'}.get(variant)
    user.collection('conversations').document(cid).set(
        {'private_cloud_sync_enabled': True, **({'record_lane_owner': lane} if lane else {})}
    )
    binding = ProjectionBinding(
        uid,
        'synthetic-job',
        'synthetic-content',
        (segment,),
        source='desktop' if variant == 'desktop-sync' else 'omi',
        target_conversation_id=cid,
        record_origin=origin,
        native_record=variant == 'native',
    )
    job = {'owner_id': uid, 'state': 'leased', 'conversation_id': cid, 'projection_binding': asdict(binding)}
    if variant == 'native':
        job.update(record_lane_owner=lane, record_origin=True)
    job_ref = plane.client.collection(f'{namespace}_jobs').document(segment)
    job_ref.set(job)
    artifacts = create_artifact_store(
        FirestoreStore(namespace, firestore_client=plane.client), storage, bucket, b'x' * 32
    )
    item = WorkItem(segment, uid, 100, 'record:pending', 1, Priority.FRESH, conversation_id=cid, privacy_generation=0)
    if kind == 'audio':
        uri = artifacts.stage_audio(item, b'synthetic audio', record_origin=origin, record_lane_owner=lane)
        job_ref.update({'audio_uri': uri})
    else:
        uri = artifacts.persist_result(item, {'synthetic_result': True})
    blob = storage.bucket(bucket).blob(uri.removeprefix(f'gs://{bucket}/').split('#', 1)[0])
    [receipt] = plane.client.collection(f'{namespace}_artifacts').stream()
    return user, receipt, blob


@pytest.mark.parametrize('variant', ['desktop-sync', 'legacy-nonrecording', 'native', 'legacy-unstamped'])
def test_account_opt_out_preserves_allowed_admitted_results(plane, monkeypatch, tmp_path, variant):
    user, receipt, blob = _register_pending_artifact(
        plane, monkeypatch, tmp_path, 'native' if variant == 'legacy-unstamped' else variant
    )
    start = receipt.create_time
    assert receipt.get('record_origin') is (variant != 'legacy-nonrecording')
    if variant == 'desktop-sync':
        assert receipt.get('record_lane_owner') == 'batch_sync_v1'
    if variant == 'legacy-unstamped':
        receipt.reference.update({'record_lane_owner': firestore.DELETE_FIELD})
        monkeypatch.setenv('BATCH_PRIVACY_LATE_SWEEP_PERMANENT_ATTEMPTS', '1')
    user.update({'private_cloud_sync_enabled': False})
    [intent] = plane.client.collection(late_intents.COLLECTION).stream()
    # Preserve the emulator's real Commit revision for historical proof and
    # simulate the five-minute offset on the independent reservation clock.
    intent.reference.update({'changed_at': start + timedelta(minutes=5)})
    clock = [start + timedelta(minutes=5)]
    monkeypatch.setattr(late_sweeps, '_now', lambda: clock[0])
    reconcile = late_sweeps.reconcile_batch_privacy_late_sweeps
    _assert_commit_proof(intent)
    assert reconcile(firestore_client=plane.client) == {}
    clock[0] = start + timedelta(minutes=30)
    for _ in range(8):
        if reconcile(firestore_client=plane.client) == {'completed': 1}:
            break
        clock[0] += late_sweeps.PAGE_RETRY
    assert not intent.reference.get().exists
    assert receipt.reference.get().exists is (variant != 'native')
    assert blob.exists() is (variant != 'native')
    if variant == 'legacy-unstamped':
        [debt] = plane.client.collection(late_intents.COLLECTION).stream()
        assert debt.get('artifact_id') == receipt.id
        assert debt.get('dead_letter_error') == 'recording_lane_unproven'
        assert 'execute_at' not in debt.to_dict()


@pytest.mark.parametrize('kind', ['result', 'audio'])
def test_sweep_first_run_after_orphan_grace_still_erases(plane, monkeypatch, tmp_path, kind):
    from database.batch_pipeline_staging import ORPHAN_GRACE, reap

    client = plane.client
    user, receipt, blob = _register_pending_artifact(plane, monkeypatch, tmp_path, 'native', kind=kind)
    user.update({'private_cloud_sync_enabled': False})
    [intent] = client.collection(late_intents.COLLECTION).stream()
    reconcile = late_sweeps.reconcile_batch_privacy_late_sweeps
    _assert_commit_proof(intent)
    user.update({'private_cloud_sync_enabled': True})
    deadline = receipt.get('write_pending_until')
    clock = [deadline + ORPHAN_GRACE + timedelta(seconds=1)]
    monkeypatch.setattr(late_sweeps, '_now', lambda: clock[0])
    storage = late_sweeps.create_storage_client
    mocked_storage = MagicMock(side_effect=storage)
    monkeypatch.setattr(late_sweeps, 'create_storage_client', mocked_storage)
    assert intent.reference.get().exists and receipt.reference.get().exists and blob.exists()
    if kind == 'result':
        client.collection('batch_pipeline_dev_jobs').document(receipt.get('segment_id')).update(
            {'result.result_uri': receipt.get('uri')}
        )
    store = FirestoreStore('batch_pipeline_dev', firestore_client=client)
    assert reap(store, clock[0]) == 1
    retired = receipt.reference.get().to_dict()
    assert 'write_pending_until' not in retired and 'cleanup_after' not in retired
    monkeypatch.setattr(
        late_sweeps, '_historical_scope', MagicMock(side_effect=AssertionError('proof must be durable'))
    )
    for _ in range(8):
        if reconcile(firestore_client=client) == {'completed': 1}:
            break
        clock[0] += late_sweeps.PAGE_RETRY
    assert not intent.reference.get().exists
    assert not blob.exists(), 'the late sweep must erase the staged object'
    assert not receipt.reference.get().exists
    assert retired['late_erasure_pending_until'] == deadline
    assert _pending_count('artifact_execution') == 0


def _stage_coalesced_source(store, artifacts, item, now):
    from database import batch_pipeline_coalescing as coalescing

    uri = artifacts.stage_audio(item, b'synthetic held audio', record_origin=False)
    uid = item.owner_id
    member = {'owner_id': uid, 'item': replace(item, audio_uri=uri).to_dict(), 'uri': uri, 'job_id': 'original-intake'}
    group = {
        'id': 'coalesce-group',
        'key': 'coalesce-head',
        'owner_id': uid,
        'owner_key': hashlib.sha256(uid.encode()).hexdigest(),
        'conversation_id': item.conversation_id,
        'privacy_generation': item.privacy_generation,
        'state': 'sealed',
        'mode': 'merged',
        'token': 'held-lease',
        'lease_until': now + 60,
        'members': [member],
    }

    def seed(tx):
        tx.put('coalesce_groups', group['id'], group)
        tx.put('coalesce_sources', item.segment_id, member)
        tx.put('coalesce_quota', 'global', {'groups': 1, 'owners': {group['owner_key']: 1}})
        tx.put('intakes', member['job_id'], {'coalesce_group': group['id']})
        tx.put('intakes', 'merged-intake', {'owner_id': uid, 'segment_ids': ['merged-unit']})

    store.run(seed)
    return uri, lambda: coalescing.finish(store, group, ['merged-intake'], now)


def _stage_reupload(store, artifacts, item, binding, now):
    from database.batch_pipeline_artifact_missing import ArtifactMissingStore

    old_uri = 'gs://synthetic-late-batch/missing#1'
    snapshot = {
        **replace(item, audio_uri=old_uri).to_dict(),
        'owner_key': hashlib.sha256(item.owner_id.encode()).hexdigest(),
        'projection_binding': asdict(binding),
        'state': 'quarantined',
        'recovery_state': 'failed_held',
        'merge_pending': False,
        'artifact_disposition': {
            'state': 'missing',
            'privacy_generation': item.privacy_generation,
            'evidence': {'uri_sha256': hashlib.sha256(old_uri.encode()).hexdigest()},
        },
    }

    def seed(tx):
        tx.put('jobs', item.segment_id, snapshot)
        tx.put(
            'content',
            f'{item.owner_id}/{binding.content_id}',
            {
                'job_id': binding.job_id,
                'status': 'partial',
                'dispatch_protocol': 'batch_v1',
                'batch_pipeline': {
                    'protocol_version': 1,
                    'namespace': store.namespace,
                    'segment_ids': list(binding.segment_ids),
                },
            },
        )

    store.run(seed)
    protocol = ArtifactMissingStore(store)
    _, _, snapshots = protocol.reupload_snapshot(item.owner_id, binding.content_id)
    uri = artifacts.stage_audio(item, b'synthetic replacement audio')

    def retire():
        assert (
            protocol.restore_reupload(item.owner_id, binding.content_id, snapshots, {item.segment_id: uri}, now)
            == binding.job_id
        )

    return uri, retire


def _stage_alias(store, artifacts, item, binding, now, *, require_artifacts):
    from database.batch_pipeline_intake import admit
    from database.batch_pipeline_source_reuse import TABLE, receipt_id
    from database.batch_pipeline_staging import artifact_id

    uid, source_id, source_key = item.owner_id, hashlib.sha256(b'canonical-unit').hexdigest(), 'a' * 64
    canonical = replace(item, segment_id=source_id, source_reuse_key=source_key, audio_uri='gs://synthetic/audio#1')
    canonical_binding = replace(
        binding, job_id='canonical-job', content_id='canonical-content', segment_ids=(source_id,)
    )
    result = {'segment_id': source_id, 'result_uri': 'gs://synthetic/result#1', 'outcome': 'success'}

    def seed(tx):
        tx.put(
            'jobs',
            source_id,
            {
                **canonical.to_dict(),
                'state': 'committed',
                'projection_binding': asdict(canonical_binding),
                'result': result,
            },
        )
        tx.put('results', source_id, {'result': result, 'projection': {'state': 'ready'}})
        tx.put(
            TABLE,
            receipt_id(source_key),
            {
                'owner_id': uid,
                'segment_id': source_id,
                'privacy_generation': 0,
                'complete': True,
                'expires_at': datetime.fromtimestamp(now, timezone.utc) + timedelta(hours=1),
            },
        )
        tx.put(
            'content',
            f'{uid}/{canonical_binding.content_id}',
            {'status': 'completed', 'job_id': canonical_binding.job_id},
        )
        for uri in (canonical.audio_uri, result['result_uri']):
            tx.put('artifacts', artifact_id(source_id, uri), {'owner_id': uid, 'privacy_generation': 0})

    store.run(seed)
    alias = replace(item, source_reuse_key=source_key, source_alias_of=source_id)
    alias = replace(alias, audio_uri=artifacts.stage_audio(alias, b'synthetic alias audio'))
    marker = artifacts.persist_result(alias, {'synthetic_alias': True})

    def retire():
        assert admit(
            store,
            [alias],
            binding,
            now,
            namespace=store.namespace,
            policy=BatchUnitPolicy(batch_enabled=True),
            require_artifacts=require_artifacts,
            source_aliases={item.segment_id: {'segment_id': source_id, 'result_uri': marker}},
        ) == {'outcome': 'batch', 'job_id': binding.job_id}

    return alias.audio_uri, marker, retire


@pytest.mark.parametrize(
    'path', ['coalescing', 'reupload', 'alias-result', 'alias-audio-required', 'alias-audio-optional']
)
def test_late_first_sweep_erases_artifact_after_reservation_retirement(plane, monkeypatch, tmp_path, path):
    from database.batch_pipeline_staging import ORPHAN_GRACE, artifact_id

    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setenv('BATCH_SOURCE_REUSE_ENABLED', 'true')
    bucket = 'synthetic-late-batch'
    monkeypatch.setenv('BUCKET_BATCH_PIPELINE', bucket)
    storage = LocalStorageClient(tmp_path / 'retired-upload')
    monkeypatch.setattr(late_sweeps, 'create_storage_client', lambda: storage)
    monkeypatch.setattr(late_sweeps, 'purge_owner', lambda *_: 0)
    client, uid = plane.client, plane.uid
    store = FirestoreStore('batch_pipeline_dev', firestore_client=client)
    artifacts = create_artifact_store(store, storage, bucket, b'x' * 32)
    _conversation(plane, 'synthetic-source')
    item = WorkItem(
        'reserved-unit',
        uid,
        100,
        'gs://synthetic/unset#1',
        1,
        Priority.FRESH,
        conversation_id='synthetic-source',
        privacy_generation=0,
    )
    binding = ProjectionBinding(uid, 'synthetic-job', 'synthetic-content', (item.segment_id,))
    now = time.time()
    if path == 'coalescing':
        uri, retire = _stage_coalesced_source(store, artifacts, item, now)
    elif path == 'reupload':
        uri, retire = _stage_reupload(store, artifacts, item, binding, now)
    else:
        audio, marker, retire = _stage_alias(
            store, artifacts, item, binding, now, require_artifacts=path != 'alias-audio-optional'
        )
        uri = marker if path == 'alias-result' else audio

    address = uri.split('#', 1)[0]
    blob = storage.bucket(bucket).blob(address.removeprefix(f'gs://{bucket}/'))
    receipt = client.collection(f'{store.namespace}_artifacts').document(artifact_id(item.segment_id, uri))
    reserved = receipt.get()
    assert reserved.get('uri') == address
    deadline = reserved.get('write_pending_until')
    user = client.collection('users').document(uid)
    # These are non-recording paths. The data-protection Commit covers them, and
    # a later restore allows the real retirement transaction to run.
    time.sleep(0.005)  # Separate artifact creation from millisecond-precision policy REQUEST_TIME.
    user.update({'data_protection_level': 'e2ee'})
    [intent] = client.collection(late_intents.COLLECTION).stream()
    assert reserved.create_time <= intent.get('changed_at') <= deadline
    reconcile = late_sweeps.reconcile_batch_privacy_late_sweeps
    _assert_commit_proof(intent)
    user.update({'data_protection_level': 'standard'})
    retire()
    retired = receipt.get().to_dict()
    assert 'write_pending_until' not in retired and 'cleanup_after' not in retired
    clock = [deadline + ORPHAN_GRACE + timedelta(seconds=1)]
    monkeypatch.setattr(late_sweeps, '_now', lambda: clock[0])
    assert intent.reference.get().get('scope_verified') is True and blob.exists()

    for _ in range(10):
        if reconcile(firestore_client=client) == {'completed': 1}:
            break
        clock[0] += late_sweeps.PAGE_RETRY
    assert not blob.exists(), f'the late sweep must erase the {path} object'
    assert not receipt.get().exists and not intent.reference.get().exists
    assert retired['late_erasure_pending_until'] == deadline
    if path == 'coalescing':
        assert retired['segment_id'] == 'merged-unit' and retired['uri'] == uri


def _pending_count(phase):
    return REGISTRY.get_sample_value('omi_batch_pipeline_privacy_post_window_pending', {'phase': phase})


@pytest.mark.parametrize(
    'initial_state,restore,variant',
    [
        ('ready', False, 'attached'),
        ('ready', True, 'attached'),
        ('leased', False, 'attached'),
        ('leased', True, 'attached'),
        ('ready', True, 'retention-cleaned'),
        ('ready', True, 'replacement'),
        ('ready', True, 'different-generation'),
        ('staged', True, 'attached'),
    ],
)
def test_recording_erasure_retires_queued_and_leased_audio(
    plane, monkeypatch, tmp_path, initial_state, restore, variant
):
    from database.batch_pipeline_intake import admit
    from database.batch_pipeline_privacy import BatchPrivacyBlocked
    from database.batch_pipeline_staging import artifact_id
    from database.speaker_auto_enroll import update_privacy
    from utils.batch_pipeline.contracts import WorkResult
    from utils.batch_pipeline.scheduler import Scheduler

    namespace = 'batch_pipeline_dev'
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    bucket, segment = 'synthetic-late-batch', 'erased-input'
    monkeypatch.setenv('BUCKET_BATCH_PIPELINE', bucket)
    storage = LocalStorageClient(tmp_path / 'retired-input')
    monkeypatch.setattr(late_sweeps, 'create_storage_client', lambda: storage)
    monkeypatch.setattr(late_sweeps, 'purge_owner', lambda *_: 0)
    store = FirestoreStore(namespace, firestore_client=plane.client)
    scheduler = Scheduler(store)
    users = plane.client.collection('users')
    cid = 'native-recording'
    users.document(plane.uid).collection('conversations').document(cid).set(
        {'record_lane_owner': 'batch_live_v1', 'private_cloud_sync_enabled': True}
    )
    object_name = f'batch-pipeline/{namespace}/owners/{plane.key}/audio/{segment}/{uuid4().hex}.enc'
    blob = storage.bucket(bucket).blob(object_name)
    blob.upload_from_string(b'synthetic staged audio')
    uri = f'gs://{bucket}/{object_name}#{blob.generation}'
    now = time.time()
    receipt = plane.client.collection(f'{namespace}_artifacts').document(artifact_id(segment, uri))
    receipt.set(
        {
            'owner_key': plane.key,
            'owner_id': plane.uid,
            'kind': 'audio',
            'segment_id': segment,
            'record_origin': True,
            'privacy_generation': 0,
            'record_lane_owner': 'batch_live_v1',
            'uri': uri,
            'late_erasure_pending_until': datetime.now(timezone.utc) + timedelta(minutes=2),
        }
    )
    active_uri = uri
    if variant == 'retention-cleaned':
        blob.delete()
        receipt.update({'uri': firestore.DELETE_FIELD, 'expires_at': datetime.now(timezone.utc) + timedelta(days=45)})
    elif variant == 'replacement':
        replacement_name = f'batch-pipeline/{namespace}/owners/{plane.key}/audio/{segment}/{uuid4().hex}.enc'
        replacement = storage.bucket(bucket).blob(replacement_name)
        replacement.upload_from_string(b'synthetic replacement audio')
        active_uri = f'gs://{bucket}/{replacement_name}#{replacement.generation}'
    elif variant == 'different-generation':
        # A different pinned generation may still be attached to this job.
        # The local storage fixture only contains the generation being swept.
        active_uri = f'gs://{bucket}/{object_name}#{int(blob.generation) + 1}'
    job = WorkItem(segment, plane.uid, now, active_uri, 30, Priority.FRESH, conversation_id=cid, privacy_generation=0)
    sibling_before = replace(job, segment_id='before', conversation_id=None, audio_uri='gs://synthetic/before')
    sibling_after = replace(job, segment_id='after', conversation_id=None, audio_uri='gs://synthetic/after')
    if initial_state == 'ready':
        assert scheduler.enqueue(sibling_before, now)
    if initial_state != 'staged':
        assert scheduler.enqueue(job, now)
    lease = scheduler.pull(now + 1, 1)[0] if initial_state == 'leased' else None
    if lease:
        assert lease.item.segment_id == segment
    assert scheduler.enqueue(sibling_after, now)

    update_privacy(plane.uid, {'private_cloud_sync_enabled': False}, firestore_client=plane.client)
    [intent] = plane.client.collection(late_intents.COLLECTION).stream()
    _assert_commit_proof(intent)
    if restore:
        update_privacy(plane.uid, {'private_cloud_sync_enabled': True}, firestore_client=plane.client)

    clock = [intent.get('execute_at') + timedelta(seconds=10)]
    monkeypatch.setattr(late_sweeps, '_now', lambda: clock[0])
    ref = plane.client.collection(f'{namespace}_jobs').document(segment)
    original_delete = late_sweeps.delete_batch_object

    def check_before_delete(*args, **kwargs):
        assert receipt.get().get('erasure_requested') is True
        if initial_state == 'staged':
            assert not ref.get().exists
            binding = ProjectionBinding(plane.uid, 'bp_late_admission', 'late-admission', (segment,))
            with pytest.raises(ValueError, match='audio staging reservation missing or reclaimed'):
                admit(
                    store,
                    [job],
                    binding,
                    now,
                    namespace=namespace,
                    require_artifacts=True,
                    policy=BatchUnitPolicy(batch_enabled=True),
                )
            return original_delete(*args, **kwargs)
        row = ref.get().to_dict()
        if variant in {'replacement', 'different-generation'}:
            assert row['state'] == 'ready' and row['audio_uri'] == active_uri
            return original_delete(*args, **kwargs)
        assert row['state'] == 'privacy_blocked' and not row['merge_pending']
        assert not row['token'] and not row['lease_until']
        if lease:
            # Even a holder acting with a still-current clock can't publish.
            assert not scheduler.complete(WorkResult(segment, 'gs://synthetic/out'), lease.token, now + 2)
        return original_delete(*args, **kwargs)

    monkeypatch.setattr(late_sweeps, 'delete_batch_object', check_before_delete)
    for _ in range(12):
        late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=plane.client)
        if not intent.reference.get().exists:
            break
        clock[0] += late_sweeps.PAGE_RETRY
    assert not intent.reference.get().exists and not receipt.get().exists and not blob.exists()
    if initial_state == 'staged':
        assert not ref.get().exists
        return
    if variant == 'replacement':
        assert replacement.exists()
    if variant in {'replacement', 'different-generation'}:
        row = ref.get().to_dict()
        assert row['state'] == 'ready' and row['audio_uri'] == active_uri and 'audio_erased_at' not in row
        return
    assert ref.get().get('audio_erased_at') is not None

    # A fresh scheduler and a repeated attempt against the same input cannot
    # resurrect it. The neighboring ready jobs still drain in their order.
    scheduler = Scheduler(store)
    scheduler.recover(clock[0].timestamp() + 180)
    if restore:
        assert not scheduler.enqueue(job, clock[0].timestamp() + 180)
    expected = ['before', 'after'] if initial_state == 'ready' else ['after']
    assert [entry.item.segment_id for entry in scheduler.pull(clock[0].timestamp() + 180, 2)] == expected
    assert not plane.client.collection(f'{namespace}_results').document(segment).get().exists

    intake_id = 'bp_erased_audio'
    plane.client.collection(f'{namespace}_intakes').document(intake_id).set(
        {'owner_id': plane.uid, 'content_id': 'synthetic-content', 'segment_ids': [segment]}
    )
    with pytest.raises(BatchPrivacyBlocked, match='recording_privacy_changed'):
        intake.durable_status(store, plane.uid, intake_id, poll=True)


@pytest.mark.parametrize(
    'path', ['same-commit-restore', 'later-restore', 'history-unreadable', 'history-transient', 'unverified-retry']
)
def test_account_recording_erasures_require_a_denial_at_the_policy_commit(plane, monkeypatch, tmp_path, path):
    client, uid = plane.client, plane.uid
    bucket = 'synthetic-late-batch'
    storage = LocalStorageClient(tmp_path / 'account-recording-policy')
    monkeypatch.setenv('BUCKET_BATCH_PIPELINE', bucket)
    monkeypatch.setattr(late_sweeps, 'create_storage_client', lambda: storage)
    monkeypatch.setattr(late_sweeps, 'purge_owner', lambda *_: 0)
    user = client.collection('users').document(uid)
    user.update({'private_cloud_sync_enabled': True})
    object_name = f'batch-pipeline/batch_pipeline_prod/owners/{plane.key}/audio/unit/{uuid4().hex}.enc'
    blob = storage.bucket(bucket).blob(object_name)
    pending = datetime.now(timezone.utc) + timedelta(minutes=30)
    receipt = client.collection('batch_pipeline_prod_artifacts').document('pending-recording')
    receipt.set(
        {
            'owner_key': plane.key,
            'owner_id': uid,
            'kind': 'audio',
            'segment_id': 'unit',
            'record_origin': True,
            'record_lane_owner': 'batch_live_v1',
            'uri': f'gs://{bucket}/{object_name}',
            'write_pending_until': pending,
        }
    )
    if path == 'same-commit-restore':
        batch = client.batch()
        batch.update(user, {'private_cloud_sync_enabled': False})
        batch.update(user, {'private_cloud_sync_enabled': True})
        batch.commit()
    else:
        user.update({'private_cloud_sync_enabled': False})
        user.update({'private_cloud_sync_enabled': True})
    assert user.get().get('private_cloud_sync_enabled') is True
    blob.upload_from_string(b'late recording audio')
    [intent] = client.collection(late_intents.COLLECTION).stream()
    assert intent.get('reason') == 'recording_policy' and intent.get('conversation_id') == ''
    assert receipt.get().create_time <= intent.create_time <= pending
    if path == 'same-commit-restore':
        # Two writes to the scope document in one Commit: proof stays with the reconciler.
        assert 'scope_verified' not in intent.to_dict()
    else:
        _assert_commit_proof(intent)
    if path in {'history-unreadable', 'history-transient', 'unverified-retry'}:
        # Intents written before Commit proof (SCA-6348) still need history.
        intent.reference.update(
            {
                'scope_verified': firestore.DELETE_FIELD,
                'scope_proof': firestore.DELETE_FIELD,
                'execute_at': firestore.DELETE_FIELD,
                'due_at': intent.get('changed_at'),
            }
        )
        intent = intent.reference.get()
    if path == 'later-restore':
        # A request-time stamp is written on a millisecond floor, so the stored
        # changed_at can land just below the artifact's Commit even though the
        # artifact was registered first. Pin that shape: the intent's own
        # Commit time, not the stamp's grain, bounds the window (SCA-6247).
        committed = receipt.get().create_time
        floored = committed.replace(microsecond=(committed.microsecond // 1000) * 1000)
        intent.reference.update(
            {'changed_at': floored if floored < committed else committed - timedelta(microseconds=1)}
        )
        intent = intent.reference.get()

    scheduled = intent.to_dict().get('due_at') or intent.get('execute_at')
    clock = [max(scheduled, pending) + timedelta(seconds=1)]
    monkeypatch.setattr(late_sweeps, '_now', lambda: clock[0])
    reconcile = late_sweeps.reconcile_batch_privacy_late_sweeps
    if path in {'history-unreadable', 'history-transient', 'unverified-retry'}:
        monkeypatch.delenv('BATCH_PRIVACY_LATE_SWEEP_PERMANENT_ATTEMPTS', raising=False)
        before = _dead_letter_count('scope_history_unavailable')

        def unavailable(_client, reference, field_paths, read_time):
            assert path in {'history-unreadable', 'history-transient'}
            assert reference.path == user.path
            assert tuple(field_paths) == ('private_cloud_sync_enabled',)
            assert read_time == intent.create_time
            if path == 'history-transient':
                raise ServiceUnavailable('historical read unavailable')
            raise FailedPrecondition('historical proof unavailable')

        monkeypatch.setattr(late_sweeps, '_historical_scope', unavailable)
        if path == 'unverified-retry':
            retry = intent.reference.parent.document('legacy-receipt-retry')
            retry.set({**intent.to_dict(), 'artifact_id': receipt.id, 'scope_verified': False})
            intent.reference.delete()
            intent = retry.get()
        for attempts in range(1, 5):
            assert reconcile(firestore_client=client) == {'retry': 1}
            assert intent.reference.get().get('permanent_attempts') == attempts
            assert reconcile(firestore_client=client) == {}
            assert _dead_letter_count('scope_history_unavailable') == before
            clock[0] += late_sweeps.RETRY
        # Unprovable history parks the obligation recoverably instead of dead-lettering it.
        assert reconcile(firestore_client=client) == {'proof_unresolved': 1}
        assert reconcile(firestore_client=client) == {}
        debt = intent.reference.get().to_dict()
        assert debt['permanent_attempts'] == 4
        assert debt['proof_unresolved_cause'] == 'scope_history_unavailable'
        assert 'dead_letter_error' not in debt
        committed = debt['changed_at'] if path == 'unverified-retry' else intent.create_time
        assert debt['due_at'] == committed + late_sweeps.LEGACY_HISTORY_RETENTION
        assert 'execute_at' not in debt
        assert _dead_letter_count('scope_history_unavailable') == before
        assert (
            late_sweeps.resolve_unresolved_proofs(
                cause='scope_history_unavailable', decision='erase', dry_run=False, firestore_client=client
            )
            == 1
        )
        requeued = intent.reference.get().to_dict()
        assert requeued['scope_verified'] is True and requeued['scope_proof'] == 'operator'
        assert 'proof_unresolved_cause' not in requeued and 'permanent_attempts' not in requeued
    elif path == 'same-commit-restore':
        assert reconcile(firestore_client=client) == {'superseded': 1}
        assert not intent.reference.get().exists
    else:
        assert intent.reference.get().get('scope_verified') is True
        assert receipt.get().exists and blob.exists()
        for _ in range(10):
            clock[0] += late_sweeps.PAGE_RETRY
            if reconcile(firestore_client=client) == {'completed': 1}:
                break
        assert not intent.reference.get().exists
    assert receipt.get().exists is (path != 'later-restore')
    assert blob.exists() is (path != 'later-restore')


@pytest.mark.parametrize('change', ['allowed-protection', 'clear-migration', 'same-commit-reenable'])
def test_allowed_protection_edit_preserves_pending_artifact(plane, monkeypatch, tmp_path, change):
    client, uid = plane.client, plane.uid
    bucket = 'synthetic-late-batch'
    storage = LocalStorageClient(tmp_path / 'protection-settings')
    monkeypatch.setenv('BUCKET_BATCH_PIPELINE', bucket)
    monkeypatch.setattr(late_sweeps, 'create_storage_client', lambda: storage)
    monkeypatch.setattr(late_sweeps, 'purge_owner', lambda *_: 0)
    path = f'batch-pipeline/batch_pipeline_prod/owners/{plane.key}/audio/unit/{uuid4().hex}.enc'
    blob = storage.bucket(bucket).blob(path)
    blob.upload_from_string(b'pending audio')
    receipt = client.collection('batch_pipeline_prod_artifacts').document('pending-audio')
    pending = datetime.now(timezone.utc) + timedelta(minutes=30)
    receipt.set(
        {
            'owner_key': plane.key,
            'owner_id': uid,
            'kind': 'audio',
            'segment_id': 'unit',
            'uri': f'gs://{bucket}/{path}',
            'write_pending_until': pending,
        }
    )
    user = client.collection('users').document(uid)
    if change == 'same-commit-reenable':
        batch = client.batch()
        batch.update(user, {'data_protection_level': 'e2ee'})
        batch.update(user, {'data_protection_level': 'enhanced'})
        batch.commit()
    else:
        fields = {'data_protection_level': 'standard'} if change == 'allowed-protection' else {'migration_status': None}
        user.update(fields)
    clock = [pending + timedelta(seconds=10)]
    monkeypatch.setattr(late_sweeps, '_now', lambda: clock[0])
    for _ in range(8):
        late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=client)
        clock[0] += timedelta(seconds=10)
    assert receipt.get().exists and blob.exists()
    assert not list(client.collection(late_intents.COLLECTION).stream())


def test_late_sweep_settles_receipt_after_normal_retention_cleanup(plane, monkeypatch, tmp_path):
    from database.batch_pipeline_staging import ORPHAN_GRACE, reap_one
    from utils.batch_pipeline import retention
    from utils.batch_pipeline.retention import cleanup_completed_artifacts

    client = plane.client
    user, reserved, blob = _register_pending_artifact(plane, monkeypatch, tmp_path, 'native')
    store = FirestoreStore('batch_pipeline_dev', firestore_client=client)
    receipt = reserved.reference
    deadline = reserved.get('write_pending_until')
    uri = reserved.get('uri')
    time.sleep(0.005)  # Separate receipt creation from the millisecond-precision policy REQUEST_TIME.
    user.update({'private_cloud_sync_enabled': False})
    [intent] = client.collection(late_intents.COLLECTION).stream()
    assert reserved.create_time <= intent.get('changed_at') <= deadline
    reconcile = late_sweeps.reconcile_batch_privacy_late_sweeps
    _assert_commit_proof(intent)
    assert reconcile(firestore_client=client) == {}

    client.collection('batch_pipeline_dev_jobs').document(reserved.get('segment_id')).update({'result.result_uri': uri})
    cleanup_at = deadline + ORPHAN_GRACE + timedelta(seconds=1)
    assert reap_one(store, receipt.id, cleanup_at)
    receipt.update({'cleanup_after': cleanup_at})
    monkeypatch.setenv('AUDIO_CLEANUP_HOLD_ENABLED', 'false')

    def delete_uri(uid, target):
        assert (uid, target) == (plane.uid, uri)
        blob.delete()

    retention.CLEANUP.reset()
    retention.CLEANUP.loaded = True  # From the head: other tests' checkpoints share this emulator.
    assert (
        cleanup_completed_artifacts(store, cleanup_at, delete_uri=delete_uri, read_legal_holds=lambda _limit: []) == 0
    )
    # SCA-8001: a pending late sweep keeps the owner's 45-day receipt, so the sweep can still find it and
    # erase the Postgres copy below.
    cleaned = receipt.get()
    assert cleaned.exists and not blob.exists()
    assert 'uri' not in cleaned.to_dict() and cleaned.get('late_erasure_pending_until') == deadline
    assert cleaned.get('expires_at') > cleanup_at

    storage_factory = MagicMock(wraps=late_sweeps.create_storage_client)
    monkeypatch.setattr(late_sweeps, 'create_storage_client', storage_factory)
    mirror = MagicMock(return_value=0)
    monkeypatch.setattr(late_sweeps, 'purge_owner', mirror)
    clock = [cleanup_at + timedelta(seconds=1)]
    monkeypatch.setattr(late_sweeps, '_now', lambda: clock[0])
    for _ in range(8):
        outcomes = reconcile(firestore_client=client)
        assert 'retry' not in outcomes and 'dead_lettered' not in outcomes
        if outcomes == {'completed': 1}:
            break
        clock[0] += late_sweeps.PAGE_RETRY

    assert not list(intent.reference.parent.stream())
    assert not receipt.get().exists and not blob.exists()
    storage_factory.assert_not_called()
    mirror.assert_called_once_with(store.namespace, plane.uid)


def test_late_sweep_settles_purged_pending_receipt_after_retention_cleanup(plane, monkeypatch, tmp_path):
    """SCA-8001 panel F1: an owner purge keeps a pending upload's receipt (erasure_requested). Cleanup keeps it as
    the 45-day receipt while a late sweep is queued, so the sweep still erases the owner's Postgres copy."""
    from database import batch_pipeline_purge
    from utils.batch_pipeline import retention
    from utils.batch_pipeline.retention import cleanup_completed_artifacts

    client = plane.client
    user, reserved, blob = _register_pending_artifact(plane, monkeypatch, tmp_path, 'native')
    store = FirestoreStore('batch_pipeline_dev', firestore_client=client)
    receipt = reserved.reference
    deadline = reserved.get('write_pending_until')
    time.sleep(0.005)  # Separate receipt creation from the millisecond-precision policy REQUEST_TIME.
    user.update({'private_cloud_sync_enabled': False})
    [intent] = client.collection(late_intents.COLLECTION).stream()
    reconcile = late_sweeps.reconcile_batch_privacy_late_sweeps
    _assert_commit_proof(intent)
    assert reconcile(firestore_client=client) == {}  # queued: execution is off until the lever below

    # An owner purge while the upload is still pending erases the object and keeps the receipt.
    monkeypatch.setattr(batch_pipeline_purge, 'purge_jobstore_owner', MagicMock())

    def purge_delete(uid, target):
        assert uid == plane.uid
        if blob.exists():
            blob.delete()

    batch_pipeline_purge.purge_batch_owner(
        plane.uid, firestore_client=client, namespaces=('batch_pipeline_dev',), delete_uri=purge_delete
    )
    purged = receipt.get()
    assert purged.exists and purged.get('erasure_requested') is True and not blob.exists()
    assert purged.get('cleanup_after') == deadline

    monkeypatch.setenv('AUDIO_CLEANUP_HOLD_ENABLED', 'false')
    retention.CLEANUP.reset()
    retention.CLEANUP.loaded = True  # From the head: other tests' checkpoints share this emulator.
    cleanup_at = deadline + timedelta(seconds=1)
    assert (
        cleanup_completed_artifacts(store, cleanup_at, delete_uri=lambda *_: False, read_legal_holds=lambda _limit: [])
        == 0
    )
    kept = receipt.get()
    assert kept.exists and kept.get('erasure_requested') is True
    assert not {'uri', 'cleanup_after', 'cleanup_hold'}.intersection(kept.to_dict())
    assert kept.get('expires_at') > cleanup_at

    storage_factory = MagicMock(wraps=late_sweeps.create_storage_client)
    monkeypatch.setattr(late_sweeps, 'create_storage_client', storage_factory)
    mirror = MagicMock(return_value=0)
    monkeypatch.setattr(late_sweeps, 'purge_owner', mirror)
    clock = [cleanup_at + timedelta(seconds=1)]
    monkeypatch.setattr(late_sweeps, '_now', lambda: clock[0])
    for _ in range(8):
        outcomes = reconcile(firestore_client=client)
        assert 'retry' not in outcomes and 'dead_lettered' not in outcomes
        if outcomes == {'completed': 1}:
            break
        clock[0] += late_sweeps.PAGE_RETRY

    assert not list(intent.reference.parent.stream())
    assert not receipt.get().exists  # the sweep deleted the receipt it matched
    storage_factory.assert_not_called()
    mirror.assert_called_once_with(store.namespace, plane.uid)


@pytest.mark.parametrize('sweep', ['queued', 'redriven'])
def test_late_sweep_after_the_cleanup_owner_read_still_finds_its_receipt(plane, monkeypatch, tmp_path, sweep):
    """SCA-8001 custody race: cleanup's owner read is warm and misses this owner. The late sweep is queued after it
    (and, for redriven, dead-lettered and re-driven); cleanup runs before the read refreshes. The receipt's window
    was still open at that read, so the row waits; the next read shows the sweep and keeps the receipt, and the
    sweep still erases the owner's Postgres copy."""
    from database import batch_pipeline_purge
    from utils.batch_pipeline import retention
    from utils.batch_pipeline.retention import cleanup_completed_artifacts

    client = plane.client
    user, reserved, blob = _register_pending_artifact(plane, monkeypatch, tmp_path, 'native')
    store = FirestoreStore('batch_pipeline_dev', firestore_client=client)
    receipt = reserved.reference
    deadline = reserved.get('write_pending_until')
    monkeypatch.setenv('AUDIO_CLEANUP_HOLD_ENABLED', 'false')

    # Warm the owner read before any sweep exists for this owner; the receipt is not due yet.
    retention.CLEANUP.reset()
    retention.CLEANUP.loaded = True  # From the head: other tests' checkpoints share this emulator.
    assert (
        cleanup_completed_artifacts(
            store, deadline - timedelta(minutes=2), delete_uri=lambda *_: False, read_legal_holds=lambda _limit: []
        )
        == 0
    )
    assert retention.CLEANUP.late_owners is not None and plane.uid not in retention.CLEANUP.late_owners

    time.sleep(0.005)  # Separate receipt creation from the millisecond-precision policy REQUEST_TIME.
    user.update({'private_cloud_sync_enabled': False})
    [intent] = client.collection(late_intents.COLLECTION).stream()
    _assert_commit_proof(intent)
    clock = [deadline + timedelta(seconds=2)]
    monkeypatch.setattr(late_sweeps, '_now', lambda: clock[0])
    if sweep == 'redriven':
        # What a sweep that exhausted its attempts writes (_intent_failure): out of the due queues, kept.
        intent.reference.update(
            {
                'dead_lettered_at': clock[0],
                'dead_letter_error': 'scope_history_unavailable',
                'due_at': firestore.DELETE_FIELD,
                'execute_at': firestore.DELETE_FIELD,
            }
        )

    # An owner purge while the upload is still pending erases the object and keeps the receipt, due at the
    # window's end.
    monkeypatch.setattr(batch_pipeline_purge, 'purge_jobstore_owner', MagicMock())

    def purge_delete(uid, target):
        assert uid == plane.uid
        if blob.exists():
            blob.delete()

    batch_pipeline_purge.purge_batch_owner(
        plane.uid, firestore_client=client, namespaces=('batch_pipeline_dev',), delete_uri=purge_delete
    )
    assert receipt.get().get('cleanup_after') == deadline

    # Cleanup before the owner read refreshes: a miss, but the read started before the window closed, so the row
    # waits.
    cleanup_at = deadline + timedelta(seconds=1)
    assert (
        cleanup_completed_artifacts(store, cleanup_at, delete_uri=lambda *_: False, read_legal_holds=lambda _limit: [])
        == 0
    )
    assert plane.uid not in retention.CLEANUP.late_owners  # still the warm read
    recheck = receipt.get().get('cleanup_after')
    assert recheck == cleanup_at + retention.CLEANUP_LATE_OWNERS_WAIT
    # The recheck runs on the next owner read (every ten minutes), which shows the sweep: the receipt stays.
    retention.CLEANUP.late_read_at = None
    assert (
        cleanup_completed_artifacts(store, recheck, delete_uri=lambda *_: False, read_legal_holds=lambda _limit: [])
        == 0
    )
    assert plane.uid in retention.CLEANUP.late_owners
    kept = receipt.get()
    assert kept.exists and kept.get('erasure_requested') is True
    assert not {'uri', 'cleanup_after', 'cleanup_hold'}.intersection(kept.to_dict())

    if sweep == 'redriven':
        assert (
            late_sweeps.resolve_unresolved_proofs(
                cause='scope_history_unavailable',
                decision='retry',
                include_dead_letters=True,
                dry_run=False,
                firestore_client=client,
            )
            == 1
        )
    storage_factory = MagicMock(wraps=late_sweeps.create_storage_client)
    monkeypatch.setattr(late_sweeps, 'create_storage_client', storage_factory)
    mirror = MagicMock(return_value=0)
    monkeypatch.setattr(late_sweeps, 'purge_owner', mirror)
    reconcile = late_sweeps.reconcile_batch_privacy_late_sweeps
    for _ in range(8):
        outcomes = reconcile(firestore_client=client)
        assert 'retry' not in outcomes and 'dead_lettered' not in outcomes
        if outcomes == {'completed': 1}:
            break
        clock[0] += late_sweeps.PAGE_RETRY

    assert not list(intent.reference.parent.stream())
    assert not receipt.get().exists  # the sweep deleted the receipt it matched
    storage_factory.assert_not_called()
    mirror.assert_called_once_with(store.namespace, plane.uid)


@pytest.mark.parametrize('invalid', ['identity', 'bucket', 'missing-uri', 'pending-cleanup', 'null-uri-with-ttl'])
def test_permanent_receipt_failure_dead_letters_and_valid_rows_recover(plane, monkeypatch, tmp_path, invalid):
    client, uid = plane.client, plane.uid
    bucket = 'synthetic-late-batch'
    storage = LocalStorageClient(tmp_path / 'dead-letter')
    monkeypatch.setenv('BUCKET_BATCH_PIPELINE', bucket)
    monkeypatch.setattr(late_sweeps, 'create_storage_client', lambda: storage)
    monkeypatch.setattr(late_sweeps, 'purge_owner', lambda *_: 0)
    artifacts = client.collection('batch_pipeline_prod_artifacts')
    user = client.collection('users').document(uid)
    user.update({'private_cloud_sync_enabled': True})
    pending = datetime.now(timezone.utc) + timedelta(minutes=30)
    root = f'batch-pipeline/batch_pipeline_prod/owners/{plane.key}/audio/unit'
    valid_path = f'{root}/{uuid4().hex}.enc'
    bad_bucket = 'synthetic-unconfigured' if invalid == 'bucket' else bucket
    bad_path = f'{root}/mutable.enc' if invalid == 'identity' else f'{root}/{uuid4().hex}.enc'
    common = {
        'owner_key': plane.key,
        'owner_id': uid,
        'kind': 'audio',
        'segment_id': 'unit',
        'record_origin': True,
        'record_lane_owner': 'batch_live_v1',
        'write_pending_until': pending,
    }
    good, bad = artifacts.document('b-valid'), artifacts.document('a-malformed')
    good.set({**common, 'uri': f'gs://{bucket}/{valid_path}'})
    invalid_fields = {
        'missing-uri': {},
        'pending-cleanup': {'cleanup_after': pending, 'expires_at': pending + timedelta(days=45)},
        'null-uri-with-ttl': {'uri': None, 'expires_at': pending + timedelta(days=45)},
    }
    bad.set({**common, **invalid_fields.get(invalid, {'uri': f'gs://{bad_bucket}/{bad_path}'})})
    good_blob = storage.bucket(bucket).blob(valid_path)
    bad_blob = storage.bucket(bad_bucket).blob(bad_path)
    good_blob.upload_from_string(b'valid recording')
    bad_blob.upload_from_string(b'unverified identity')
    user.update({'private_cloud_sync_enabled': False})
    [intent] = client.collection(late_intents.COLLECTION).stream()
    _assert_commit_proof(intent)
    assert late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=client) == {}
    error = 'artifact_identity' if invalid == 'identity' else 'artifact_address'
    before = _dead_letter_count(error)
    clock = [pending + timedelta(seconds=10)]
    monkeypatch.setattr(late_sweeps, '_now', lambda: clock[0])
    assert late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=client) == {'retry': 1}
    clock[0] += late_sweeps.PAGE_RETRY
    assert late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=client) == {'progress': 1}
    assert not good.get().exists and not good_blob.exists()
    for _ in range(4):
        clock[0] += late_sweeps.PAGE_RETRY
        late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=client)
    for _ in range(3):
        clock[0] += late_sweeps.RETRY + timedelta(seconds=10)
        assert late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=client) == {'retry': 1}
    clock[0] += late_sweeps.RETRY + timedelta(seconds=10)
    assert late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=client) == {'dead_lettered': 1}
    for _ in range(8):
        clock[0] += timedelta(seconds=10)
        late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=client)
    assert not good.get().exists and not good_blob.exists()
    assert bad.get().exists and bad_blob.exists()
    [debt] = list(client.collection(late_intents.COLLECTION).stream())
    assert debt.get('artifact_id') == bad.id
    assert debt.get('permanent_attempts') == 5
    assert 'due_at' not in debt.to_dict()
    assert _dead_letter_count(error) == before + 1


def test_late_sweep_read_budget_includes_full_artifact_page(plane, monkeypatch):
    from testing.firestore_read_budget import delta_reads, snapshot_reads

    client, uid = plane.client, plane.uid
    artifacts = client.collection('batch_pipeline_prod_artifacts')
    batch = client.batch()
    for i in range(100):
        # The scan still pays to read unrelated-to-the-event receipts.
        batch.set(artifacts.document(f'synthetic-{i:03}'), {'owner_key': plane.key, 'owner_id': uid})
    batch.commit()
    client.collection('users').document(uid).update({'private_cloud_sync_enabled': False})
    [event] = client.collection(late_intents.COLLECTION).stream()
    _assert_commit_proof(event)
    assert late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=client) == {}
    monkeypatch.setattr(
        late_sweeps, '_now', lambda: event.get('changed_at') + late_intents.DELAY + timedelta(seconds=1)
    )
    before = snapshot_reads()
    assert late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=client) == {'progress': 1}
    reads = delta_reads(before).reads
    manifest = json.loads(
        (Path(__file__).resolve().parents[3] / '.github/firestore-collection-budgets.json').read_text()
    )
    [budget] = [row for row in manifest['budgets'] if row['collection'] == late_intents.COLLECTION]
    assert 100 < reads <= budget['reads_per_unit_budget']
    # Execution steps per tick, each budgeting one full artifact page (SCA-6348).
    assert (
        budget['reads_per_day_budget'] >= budget['reads_per_unit_budget'] * late_sweeps.DEFAULT_EXECUTE_STEPS * 24 * 60
    )


@pytest.mark.parametrize('malformed', ['missing-owner', 'missing-scope', 'invalid-receipt-id', 'invalid-cursor'])
def test_malformed_intent_is_dead_lettered_at_configured_limit(plane, monkeypatch, malformed):
    client = plane.client
    clock = [datetime.now(timezone.utc)]
    monkeypatch.setattr(late_sweeps, '_now', lambda: clock[0])
    monkeypatch.setenv('BATCH_PRIVACY_LATE_SWEEP_PERMANENT_ATTEMPTS', '2')
    event = client.collection(late_intents.COLLECTION).document('synthetic-malformed')
    event.set(
        {
            'uid': plane.uid,
            'reason': 'recording_policy',
            'conversation_id': '',
            'changed_at': clock[0] - late_intents.DELAY,
            'due_at': clock[0],
        }
    )
    change = {
        'missing-owner': {'uid': firestore.DELETE_FIELD},
        'missing-scope': {'conversation_id': firestore.DELETE_FIELD},
        'invalid-receipt-id': {'artifact_id': None},
        'invalid-cursor': {'after': 'x' * 1501},
    }
    event.update(change[malformed])
    before = _dead_letter_count('malformed_intent')
    assert late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=client) == {'retry': 1}
    clock[0] += late_sweeps.RETRY
    assert late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=client) == {'dead_lettered': 1}
    assert late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=client) == {}
    row = event.get().to_dict()
    assert row['permanent_attempts'] == 2 and row['dead_letter_error'] == 'malformed_intent'
    assert _dead_letter_count('malformed_intent') == before + 1


def _dead_letter_count(error):
    return REGISTRY.get_sample_value('omi_batch_pipeline_privacy_post_window_dead_letters_total', {'error': error}) or 0


@pytest.mark.parametrize('site', ('probe', 'lease'))
def test_warm_write_cache_denies_after_opt_out_before_redis_invalidation(plane, monkeypatch, site):
    import fakeredis

    from database import batch_privacy_write_authority as authority, batch_privacy_write_cache as cache
    from database import batch_privacy_write_fence as fence
    from database.batch_pipeline_privacy import BatchPrivacyBlocked

    redis = fakeredis.FakeRedis()
    monkeypatch.setenv('REDIS_DB_HOST', 'synthetic-test-only')
    monkeypatch.setenv('ENCRYPTION_SECRET', 'synthetic-write-proof-key-for-test-only')
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"bpp_tokenless_write_cache":100}')
    monkeypatch.setattr(cache, '_redis', lambda: redis)
    monkeypatch.setattr(cache, 'available', lambda client: client is plane.client)
    monkeypatch.setattr(authority, 'ttl_disabled', lambda: False)

    user = plane.client.collection('users').document(plane.uid)
    user.update({'private_cloud_sync_enabled': True})
    user.collection('conversations').document('native').set(
        {'record_lane_owner': 'batch_live_v1', 'private_cloud_sync_enabled': True}
    )
    store = FirestoreStore('batch_pipeline_dev', firestore_client=plane.client)
    ref = plane.client.collection('batch_pipeline_dev_jobs').document('unleased')
    row = {
        'owner_id': plane.uid,
        'owner_key': plane.key,
        'conversation_id': 'native',
        'privacy_generation': 0,
        'state': 'ready',
        'requires_compute_admission': True,
        'segment_id': ref.id,
    }
    ref.set(row)

    def probe(tx):
        return tx._probe_write_privacy(plane.uid, ('native',), 0)

    def lease(tx):
        job = tx.get('jobs', ref.id)
        tx.put('jobs', ref.id, {**job, 'state': 'leased', 'attempt': 1, 'token': 'lease', 'lease_until': 123.0})

    action = probe if site == 'probe' else lease
    assert store.run(probe) == 0
    hits = cache.TOKENLESS.labels(f'{site}_hit')._value
    before_hit = hits.get()
    store.run(action)
    assert hits.get() == before_hit + 1
    ref.set(row)

    committed = threading.Event()
    release_notification = threading.Event()

    def pause_and_drop_notification(paths, commit_time):
        committed.set()
        assert release_notification.wait(timeout=10)

    monkeypatch.setattr(fence, 'invalidate_tokenless', pause_and_drop_notification)
    with ThreadPoolExecutor(max_workers=1) as writer:
        revoke = writer.submit(user.update, {'private_cloud_sync_enabled': False})
        try:
            assert committed.wait(timeout=5)
            assert user.get().get('private_cloud_sync_enabled') is False
            with pytest.raises(BatchPrivacyBlocked, match='recording_privacy_changed'):
                store.run(action)
        finally:
            release_notification.set()
            revoke.result(timeout=5)
    with pytest.raises(BatchPrivacyBlocked, match='recording_privacy_changed'):
        store.run(action)
    assert hits.get() == before_hit + 1
    assert ref.get().get('state') == 'ready'


def test_tokenless_write_cache_is_limited_to_existing_compute_admitted_leases(plane, monkeypatch):
    from dataclasses import replace

    import fakeredis

    from database import batch_privacy_write_authority as authority, batch_privacy_write_cache as cache
    from database import batch_privacy_write_audit as audit, batch_privacy_write_fence
    from database.batch_pipeline_privacy import BatchPrivacyBlocked
    from database.batch_pipeline_store import FirestoreStore
    from testing.firestore_read_budget import delta_reads, reads_for_caller, snapshot_reads

    redis = fakeredis.FakeRedis()
    monkeypatch.setenv('REDIS_DB_HOST', 'synthetic-test-only')
    monkeypatch.setenv('ENCRYPTION_SECRET', 'synthetic-write-proof-key-for-test-only')
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setattr(cache, '_redis', lambda: redis)
    monkeypatch.setattr(cache, 'available', lambda client: True)
    monkeypatch.setattr(authority, 'ttl_disabled', lambda: False)
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"bpp_tokenless_write_cache":100}')
    store = FirestoreStore('batch_pipeline_dev', firestore_client=plane.client)
    assert store.run(lambda tx: tx._probe_write_privacy(plane.uid, ('source',), 0)) == 0

    ref = plane.client.collection('batch_pipeline_dev_jobs').document('unleased')
    row = {
        'owner_id': plane.uid,
        'owner_key': plane.key,
        'conversation_id': 'source',
        'privacy_generation': 0,
        'state': 'ready',
        'requires_compute_admission': True,
        'segment_id': 'unleased',
    }
    ref.set(row)

    def lease(tx):
        job = tx.get('jobs', ref.id)
        tx.put(
            'jobs', ref.id, {**job, 'state': 'leased', 'attempt': 1, 'token': 'synthetic-lease', 'lease_until': 123.0}
        )

    def read_count(action):
        before = snapshot_reads()
        store.run(action)
        return reads_for_caller(delta_reads(before), 'database.batch_pipeline_privacy:read')

    assert read_count(lease) == 1
    ref.set(row)

    pending_audits = []
    monkeypatch.setattr(audit.random, 'randrange', lambda _: 0)
    monkeypatch.setattr(
        audit.read_cache_shadow_executor,
        'submit',
        lambda run, *args: pending_audits.append((run, args)) or MagicMock(),
    )
    # Install the controlled executor before enabling any audit reads.
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"bpp_tokenless_write_cache":100,"bpp_tokenless_write_audit":100}')
    monkeypatch.setattr(audit, '_ROLE', 'integration')
    agree_by_role = audit.AUDIT_BY_ROLE.labels('integration', 'agree')._value
    before_role = agree_by_role.get()
    assert read_count(lambda tx: tx._probe_write_privacy(plane.uid, ('source',), 0)) == 1
    assert read_count(lease) == 1
    assert [args[1].site for _, args in pending_audits] == ['probe', 'lease']
    assert ref.get().to_dict()['state'] == 'leased'
    assert agree_by_role.get() == before_role
    for run, args in pending_audits:
        agree = audit.AUDIT.labels(args[1].site, 'agree')._value
        before = agree.get()
        run(*args)
        assert agree.get() == before + 1
    assert agree_by_role.get() == before_role + 2
    lease_hit = next(hit for _, (_, hit, _) in pending_audits if hit.site == 'lease')
    pending_audits.clear()

    ref.set(row)
    shadow = cache.tokenless_shadow_counter('lease', 'match')
    before = shadow._value.get()
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"bpp_tokenless_write_cache":100,"bpp_tokenless_write_shadow":100}')
    probe_shadow = cache.tokenless_shadow_counter('probe', 'match')._value
    before_probe = probe_shadow.get()
    assert store.run(lambda tx: tx._probe_write_privacy(plane.uid, ('source',), 0)) == 0
    assert probe_shadow.get() == before_probe + 1
    assert read_count(lease) > 1
    assert shadow._value.get() == before + 1
    assert not pending_audits
    ref.set(row)
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"bpp_tokenless_write_cache":0}')
    assert read_count(lease) > 1

    # Keep the pre-change proof in Redis to model retrospective audit outcomes.
    # Content writes still call durable authority.
    monkeypatch.setattr(batch_privacy_write_fence, 'invalidate_tokenless', lambda *args: None)
    plane.client.collection('users').document(plane.uid).update({'migration_status': 'pending'})
    token = plane.client.collection(audit.PRIVACY_COLLECTION).document(plane.key).get()
    current_version = audit.token_version(token)
    assert current_version is not None and current_version != lease_hit.decision.version
    # Model a refusal with and without a token revision explaining the change.
    unexplained_hit = replace(lease_hit, decision=replace(lease_hit.decision, version=current_version))
    for hit, outcome in (
        (lease_hit, 'disagree_within_window'),
        (unexplained_hit, 'disagree_beyond_window'),
    ):
        counter = audit.AUDIT_BY_ROLE.labels('integration', outcome)._value
        before = counter.get()
        audit._run(plane.client, hit, audit._Budget(time.monotonic() + 2))
        assert counter.get() == before + 1

    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"bpp_tokenless_write_cache":100}')
    with pytest.raises(BatchPrivacyBlocked, match='data_protection_changed'):
        store.run(lambda tx: tx.put('jobs', ref.id, {**row, 'state': 'result_ready', 'result': {'outcome': 'silence'}}))


def test_completed_account_intent_is_inert_if_account_is_restored(plane, monkeypatch):
    from database import batch_privacy_late_intents as intents, batch_privacy_late_sweeps as sweeps

    client, uid = plane.client, plane.uid
    marker = client.collection('account_deletions').document(uid)
    user = client.collection('users').document(uid)
    user.delete()
    marker.set({'wipe_status': 'completed'})
    [intent] = list(client.collection(intents.COLLECTION).stream())
    marker.update({'wipe_status': 'cancelled'})
    user.set({'data_protection_level': 'standard'})
    clock = intent.to_dict()['changed_at'] + intents.DELAY + timedelta(seconds=5)
    monkeypatch.setattr(sweeps, '_now', lambda: clock)

    def unexpected_erase(*args, **kwargs):
        raise AssertionError('superseded sweep opened storage')

    monkeypatch.setattr(sweeps, 'create_storage_client', unexpected_erase)
    assert sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=client) == {'superseded': 1}
    assert not intent.reference.get().exists and user.get().exists


@pytest.fixture
def workerd_queue(plane):
    dsn = os.getenv('TEST_DATABASE_URL')
    if not dsn:
        pytest.skip('set TEST_DATABASE_URL to a disposable loopback Postgres server')

    import psycopg
    from psycopg import sql
    from psycopg.conninfo import conninfo_to_dict

    options = conninfo_to_dict(dsn)
    if options.get('host') not in {'127.0.0.1', 'localhost', '::1'} or options.get('hostaddr') not in {
        None,
        '127.0.0.1',
        '::1',
    }:
        pytest.fail('loopback Postgres required')
    schema = sql.Identifier(f'wipe_replay_{uuid4().hex}')
    migrations = Path(__file__).resolve().parents[3] / 'backend-go/internal/queue/migrations'
    with psycopg.connect(dsn, autocommit=True, connect_timeout=3) as conn:
        conn.execute(sql.SQL('CREATE SCHEMA {}').format(schema))
        try:
            conn.execute(sql.SQL('SET search_path TO {}').format(schema))
            for migration in sorted(migrations.glob('*.sql')):
                conn.execute(migration.read_text())

            with conn.transaction():
                for owner in (plane.uid, 'unrelated-owner'):
                    assert conn.execute('SELECT queue_acquire_tenant(%s)', (owner,)).fetchone() == (True,)
                    conn.execute('INSERT INTO queue_tenants (uid) VALUES (%s)', (owner,))
                    conn.execute(
                        '''
                        INSERT INTO queue_jobs (
                            job_key, uid, kind, format, subject, meta, order_at, order_sub_us,
                            order_sort, state, step, ready_at, run_at
                        ) VALUES (%s, %s, 'conversation_finalization', 1, 'retry-source', '{}',
                                  now(), 0, '', 'ready', 'finalize', now(), now())
                        ''',
                        (owner, owner),
                    )
            yield conn
        finally:
            conn.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(schema))


@pytest.mark.parametrize('commit_ack_lost', [False, True], ids=['pre-commit-crash', 'lost-commit-ack'])
@pytest.mark.parametrize('with_sql', [False, True], ids=['firestore', 'firestore-and-workerd-queue'])
def test_account_wipe_fences_late_intake_mark_and_redefer(
    plane, monkeypatch, tmp_path, request, with_sql, commit_ack_lost
):
    """Keep stale work in flight across the purge and its delayed sweep."""
    from google.cloud.firestore_v1.services.firestore import FirestoreClient

    from database import user_data_deletion, users
    from database._client import delete_collection_recursive
    from utils.enrichment import outbox
    from utils.sync import late_audio, processing_hold

    sql_queue = request.getfixturevalue('workerd_queue') if with_sql else None
    client, uid = plane.client, plane.uid
    user = client.collection('users').document(uid)
    marker = client.collection('account_deletions').document(uid)
    source = user.collection('conversations').document('batch-recording')
    source.set({'record_lane_owner': 'batch_live_v1', 'private_cloud_sync_enabled': True})
    intents = client.collection(late_intents.COLLECTION)
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setenv('BUCKET_BATCH_PIPELINE', 'synthetic-wipe')
    storage = LocalStorageClient(tmp_path / 'late-sweep')
    monkeypatch.setattr(late_sweeps, 'create_storage_client', lambda: storage)
    monkeypatch.setattr(late_sweeps, 'purge_owner', lambda *_: 0)

    class InterruptedCommit(Exception):
        pass

    commit = FirestoreClient.commit

    def interrupt(api, *args, **kwargs):
        if commit_ack_lost:
            commit(api, *args, **kwargs)
        raise InterruptedCommit()

    with monkeypatch.context() as fault:
        fault.setattr(FirestoreClient, 'commit', interrupt)
        with pytest.raises(InterruptedCommit):
            source.update({'private_cloud_sync_enabled': False})

    def target_intents():
        return [item for item in intents.stream() if item.get('uid') == uid]

    assert source.get().get('private_cloud_sync_enabled') is not commit_ack_lost
    assert len(target_intents()) == int(commit_ack_lost)
    if not commit_ack_lost:
        source.update({'private_cloud_sync_enabled': False})
    [denial] = target_intents()
    assert denial.get('reason') == 'recording_policy'
    assert denial.get('conversation_id') == source.id
    assert late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=client) == {'scope_verified': 1}

    queue = client.collection(outbox.COLLECTION)
    sentinel = queue.document('unrelated')
    sentinel.set({'uid': 'unrelated-owner', 'conversation_id': 'unrelated-source'})
    wakes = []
    monkeypatch.setattr(outbox, '_enqueue', lambda row: wakes.append(row))
    monkeypatch.setattr(outbox, 'first_week_enabled', lambda: False)

    retry_source = user.collection('conversations').document('retry-source')
    retry_source.set({'id': retry_source.id, 'status': 'completed'})
    outbox.mark(uid, retry_source.id, 'en', now=0)
    jobs = client.collection('conversation_finalization_jobs')
    jobs.document('target-job').set({'uid': uid, 'conversation_id': retry_source.id, 'status': 'pending'})
    task = queue.document(outbox.key(uid, retry_source.id))
    token = task.get().get('task_token')
    late_mark_ready, retry_ready, release = threading.Event(), threading.Event(), threading.Event()
    real_mark = outbox.mark
    late_ids = []

    def delayed_mark(owner, cid, *args, **kwargs):
        late_ids.append(cid)
        assert user.collection('conversations').document(cid).get().exists
        late_mark_ready.set()
        assert release.wait(15)
        return real_mark(owner, cid, *args, **kwargs)

    def deferred_callback(owner, cid, _language):
        assert (owner, cid) == (uid, retry_source.id)
        retry_ready.set()
        assert release.wait(15)
        raise processing_hold.ProcessingDeferred('fixture_byok_retry', 900)

    monkeypatch.setattr(outbox, 'mark', delayed_mark)
    monkeypatch.setattr(user_data_deletion, 'delete_generic_cache', lambda *_a, **_kw: None)
    monkeypatch.setattr(user_data_deletion, 'generation_ref', lambda _ref: SimpleNamespace(delete=lambda: None))
    monkeypatch.setattr('database.batch_pipeline_purge.purge_batch_owner', lambda _uid: None)

    started = datetime.now(timezone.utc) - timedelta(minutes=20)
    segment = {'id': 'late-segment', 'text': 'synthetic late intake', 'start': 0.0, 'end': 2.0}
    with ThreadPoolExecutor(max_workers=2) as pool:
        late = pool.submit(
            late_audio.ingest_late_transcript,
            uid,
            {'id': 'late-capture', 'source': 'omi', 'started_at': started, 'data_protection_level': 'standard'},
            [segment],
        )
        try:
            assert late_mark_ready.wait(15)
            user.update({'byok': {'active': True, 'last_seen_at': datetime.now(timezone.utc)}})
            assert users.is_byok_active(uid, firestore_client=client)
            retry = pool.submit(outbox.run, task.id, token, deferred_callback, now=600)
            assert retry_ready.wait(15)
            marker.set({'wipe_status': 'running'})
            if sql_queue is not None:
                # Use the same committed queue erase routine as Workerd while both
                # Firestore writers are still paused.
                assert sql_queue.execute('SELECT queue_erase_tenant(%s)', (uid,)).fetchone() == (False,)
            result = user_data_deletion.purge_user_subtree(uid, client, delete_collection_recursive)
            assert result['status'] == 'ok'
            marker.update({'wipe_status': 'completed'})
            assert not task.get().exists
            wake_count = len(wakes)
        finally:
            release.set()
        late.result(timeout=15)
        assert retry.result(timeout=15) == 'deferred'

    late_obligation = queue.document(outbox.key(uid, late_ids[0]))
    rebound_before_sweep = late_obligation.get().exists or task.get().exists
    candidates = target_intents()
    assert any(item.get('reason') == 'account_deleted' for item in candidates)
    clock = [max(item.get('changed_at') for item in candidates) + late_intents.DELAY + timedelta(seconds=1)]
    monkeypatch.setattr(late_sweeps, '_now', lambda: clock[0])
    for _ in range(12):
        late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=client)
        clock[0] += late_sweeps.PAGE_RETRY
        if not target_intents():
            break

    assert sentinel.get().exists
    residue = {
        'outbox_rebound_before_sweep': int(rebound_before_sweep),
        'new_wakes': len(wakes) - wake_count,
        'owners': int(user.get().exists),
        'conversations': len(list(user.collection('conversations').list_documents())),
        'firestore_jobs': sum(job.get('uid') == uid for job in jobs.stream()),
        'outbox_bindings': sum((item.to_dict() or {}).get('uid') == uid for item in queue.stream()),
        'late_sweep_candidates': len(target_intents()),
    }
    if sql_queue is not None:
        assert sql_queue.execute('SELECT queue_acquire_tenant(%s)', (uid,)).fetchone() == (False,)
        assert sql_queue.execute('SELECT uid FROM queue_tenants').fetchall() == [('unrelated-owner',)]
        assert sql_queue.execute('SELECT uid FROM queue_jobs').fetchall() == [('unrelated-owner',)]
    assert not any(residue.values()), residue


# --- SCA-6184: an export/import copy resets create/update times and drops history. ---


@pytest.fixture
def copied_plane(monkeypatch, tmp_path):
    """A source database with one recording revocation in flight, copied into a target database.

    The copy rewrites every document, so each one carries the copy time as its
    create and update time, as a managed import does. The policy Commit and the
    receipt reservation both close before the copy.
    """
    monkeypatch.setenv('GCP_AGENT_TIER', 'prod-operator')  # the re-drive's --apply preflight
    host = os.getenv('FIRESTORE_EMULATOR_HOST', '')
    if not host.startswith(('127.0.0.1:', 'localhost:')):
        pytest.skip('loopback emulator required; no cloud fallback')
    from database import _client, batch_privacy_write_fence as fence
    from database.batch_pipeline_privacy import privacy_owner_key

    project = f'demo-epoch-{uuid4().hex[:10]}'
    source = firestore.Client(project=project, credentials=AnonymousCredentials())
    target = firestore.Client(project=project, database='omi-uc1', credentials=AnonymousCredentials())
    monkeypatch.setattr(_client, '_firestore_client', target)
    monkeypatch.setattr(_client, '_data_plane_firestore_client', target)
    storage = LocalStorageClient(tmp_path / 'epoch-storage')
    bucket = 'synthetic-late-batch'
    monkeypatch.setenv('BUCKET_BATCH_PIPELINE', bucket)
    monkeypatch.setattr(late_sweeps, 'create_storage_client', lambda: storage)
    purged = []
    monkeypatch.setattr(late_sweeps, 'purge_owner', lambda namespace, owner: purged.append((namespace, owner)) or 1)
    uid = f'synthetic-epoch-{uuid4().hex[:10]}'
    key, cid = privacy_owner_key(uid), 'synthetic-recording'

    def receipt(client, name, pending, conversation=cid):
        segment = f'synthetic-{name}'
        path = f'batch-pipeline/batch_pipeline_prod/owners/{key}/results/{segment}/{uuid4().hex}.enc'
        client.collection('batch_pipeline_prod_artifacts').document(name).set(
            {
                'owner_key': key,
                'owner_id': uid,
                'segment_id': segment,
                'conversation_ids': [conversation],
                'kind': 'results',
                'record_origin': True,
                'record_lane_owner': 'batch_live_v1',
                'uri': f'gs://{bucket}/{path}',
                'write_pending_until': pending,
            }
        )
        blob = storage.bucket(bucket).blob(path)
        blob.upload_from_string(b'synthetic object')
        return blob

    user = source.collection('users').document(uid)
    user.set({'data_protection_level': 'standard', 'private_cloud_sync_enabled': True})
    conversation = user.collection('conversations').document(cid)
    conversation.set({'record_lane_owner': 'batch_live_v1', 'private_cloud_sync_enabled': True})
    # A short reservation that is open at the revocation and closed long before the copy.
    owed = receipt(source, 'owed', datetime.now(timezone.utc) + timedelta(seconds=2))
    conversation.update({'private_cloud_sync_enabled': False})
    [intent] = source.collection(late_intents.COLLECTION).stream()
    # Registered after the revocation: the write fence owns it, never this sweep.
    later = receipt(source, 'later', datetime.now(timezone.utc) + timedelta(seconds=2))
    time.sleep(2.5)
    epoch = datetime.now(timezone.utc)

    def copy(re_enabled=False):
        if re_enabled:
            # A later re-enable cannot cancel the obligation committed with the intent.
            conversation.update({'private_cloud_sync_enabled': True})
        time.sleep(0.05)
        rows = [*source.collection('users').stream(), *conversation.parent.stream()]
        rows += [*source.collection('batch_pipeline_prod_artifacts').stream()]
        rows += [*source.collection(late_intents.COLLECTION).stream()]
        # An import is not an application write: the write fence never sees it.
        monkeypatch.setattr(fence, 'late_sweep_writes', lambda writes: [])
        for row in rows:
            target.document(row.reference.path).set(row.to_dict())
        monkeypatch.setattr(fence, 'late_sweep_writes', late_intents.late_sweep_writes)
        return target.document(intent.reference.path)

    return SimpleNamespace(
        project=project,
        source=source,
        target=target,
        uid=uid,
        cid=cid,
        intent=intent,
        epoch=epoch,
        owed=owed,
        later=later,
        purged=purged,
        copy=copy,
        receipt=receipt,
    )


def _after_reservations(monkeypatch, plane):
    clock = [datetime.now(timezone.utc) + late_intents.DELAY + timedelta(minutes=1)]
    monkeypatch.setattr(late_sweeps, '_now', lambda: clock[0])
    return clock


def _drain(client, clock, reference, rounds=12):
    outcomes = Counter()
    for _ in range(rounds):
        outcomes.update(late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=client))
        if not reference.get().exists:
            break
        clock[0] += late_sweeps.PAGE_RETRY
    return outcomes


@pytest.mark.parametrize('re_enabled', [False, True], ids=['still-revoked', 're-enabled-before-copy'])
def test_copied_intent_without_an_epoch_silently_skips_its_erasure(copied_plane, monkeypatch, re_enabled):
    """The hazard this guard exists for (unchanged behaviour with the epoch unset)."""
    plane = copied_plane
    monkeypatch.delenv(late_sweeps.MIGRATION_EPOCH_ENV, raising=False)
    copied = plane.copy(re_enabled)
    clock = _after_reservations(monkeypatch, plane)
    outcomes = _drain(plane.target, clock, copied)
    # The intent is gone, counted as done or superseded, and the owed object survives.
    assert not copied.get().exists
    assert outcomes.keys() & {'completed', 'superseded'}
    assert 'dead_lettered' not in outcomes
    assert plane.owed.exists()


@pytest.mark.parametrize(
    're_enabled,source_ttl',
    [(False, False), (True, False), (False, True)],
    ids=['still-revoked', 're-enabled-before-copy', 'source-ttl-after-copy'],
)
def test_copied_intent_dead_letters_visibly_then_redrives_from_the_source(
    copied_plane, monkeypatch, re_enabled, source_ttl
):
    from database import privacy_check_metrics as metrics
    from scripts import redrive_batch_privacy_migration_epoch as redrive

    plane = copied_plane
    monkeypatch.setenv(late_sweeps.MIGRATION_EPOCH_ENV, plane.epoch.isoformat())
    copied = plane.copy(re_enabled)
    if source_ttl:
        # TTL keeps running on the frozen source after the copy.
        plane.source.document('batch_pipeline_prod_artifacts/owed').delete()
    clock = _after_reservations(monkeypatch, plane)
    dead = metrics.POST_WINDOW_DEAD_LETTERS.labels('migration_epoch')
    before = dead._value.get()
    assert late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=plane.target) == {'dead_lettered': 1}
    parked = copied.get().to_dict()
    assert parked['dead_letter_error'] == 'migration_epoch'
    assert 'due_at' not in parked and 'execute_at' not in parked
    assert dead._value.get() == before + 1
    assert late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=plane.target) == {}
    assert plane.owed.exists()

    # A receipt registered on the target after the flip is not in the source.
    fresh = plane.receipt(plane.target, 'after-flip', datetime.now(timezone.utc) - timedelta(seconds=1))
    args = ['--project', plane.project, '--target-database', 'omi-uc1', '--epoch', plane.epoch.isoformat()]
    assert redrive.main([*args, '--workers', '2']) == 0  # dry run
    assert copied.get().to_dict() == parked
    assert plane.owed.exists()

    assert redrive.main([*args, '--apply', '--workers', '2']) == 0
    assert not copied.get().exists
    assert not plane.owed.exists()
    assert not plane.target.document('batch_pipeline_prod_artifacts/owed').get().exists
    assert plane.later.exists() and fresh.exists()
    assert plane.target.document('batch_pipeline_prod_artifacts/later').get().exists
    assert ('batch_pipeline_prod', plane.uid) in plane.purged
    # Nothing was written to the source.
    assert plane.source.document(plane.intent.reference.path).get().exists
    assert plane.source.document('batch_pipeline_prod_artifacts/later').get().exists
    # Idempotent: a second pass finds nothing left to drive.
    assert redrive.main([*args, '--apply', '--workers', '2']) == 0


def test_redrive_claims_queued_pre_epoch_intents_before_the_live_sweep(copied_plane, monkeypatch, capsys):
    from scripts import redrive_batch_privacy_migration_epoch as redrive

    plane = copied_plane
    monkeypatch.setenv(late_sweeps.MIGRATION_EPOCH_ENV, plane.epoch.isoformat())
    copied = plane.copy()
    _after_reservations(monkeypatch, plane)
    assert 'due_at' in copied.get().to_dict()
    args = ['--project', plane.project, '--target-database', 'omi-uc1', '--epoch', plane.epoch.isoformat()]
    assert redrive.main([*args, '--apply', '--claim-only']) == 0
    claimed = copied.get().to_dict()
    assert claimed['dead_letter_error'] == 'migration_epoch' and 'due_at' not in claimed
    assert late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=plane.target) == {}
    capsys.readouterr()
    assert redrive.main([*args, '--apply']) == 0
    report = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert report['outcomes'] == {'completed': 1}
    assert report['rows_scanned'] > 0 and report['remaining_eligible'] == 0
    assert not plane.owed.exists() and plane.later.exists()


def test_post_epoch_intent_on_the_target_runs_normally(copied_plane, monkeypatch):
    plane = copied_plane
    monkeypatch.setenv(late_sweeps.MIGRATION_EPOCH_ENV, plane.epoch.isoformat())
    copied = plane.copy()
    copied.delete()
    conversation = plane.target.document(f'users/{plane.uid}/conversations/second')
    conversation.set({'record_lane_owner': 'batch_live_v1', 'private_cloud_sync_enabled': True})
    conversation.update({'private_cloud_sync_enabled': False})
    [fresh] = plane.target.collection(late_intents.COLLECTION).stream()
    assert fresh.get('changed_at') > plane.epoch
    assert late_sweeps.reconcile_batch_privacy_late_sweeps(firestore_client=plane.target) == {'scope_verified': 1}


@pytest.mark.parametrize('cascade', [False, True], ids=['non-cascade', 'cascade'])
def test_conversation_delete_purges_primary_audio_for_both_cascade_modes_without_touching_active_or_merged(
    monkeypatch, plane, route, tmp_path, cascade
):
    from database import conversation_batch_purge_jobs as purge_jobs
    from utils.other import storage

    target_id = f'audio-target-{int(cascade)}'
    survivor_id = f'audio-survivor-{int(cascade)}'
    donor_id = f'audio-donor-{int(cascade)}'
    _conversation(plane, target_id)
    _conversation(plane, survivor_id)
    plane.client.document(f'users/{plane.uid}/conversations/{donor_id}').set(
        {'id': donor_id, 'status': 'completed', 'deleted': True, 'sync_merged_into': survivor_id}
    )
    task_ref = plane.client.document(f'users/{plane.uid}/action_items/task-{int(cascade)}')
    task_ref.set(
        {
            'id': f'task-{int(cascade)}',
            'description': 'synthetic follow-up',
            'completed': False,
            'conversation_id': target_id,
            'created_at': datetime.now(timezone.utc),
        }
    )

    local_storage = LocalStorageClient(tmp_path / f'purge-both-{int(cascade)}')
    bucket = local_storage.bucket('qa-conversation-audio')
    target_blobs = [
        bucket.blob(f'{prefix}/{plane.uid}/{target_id}/clip.bin')
        for prefix in ('chunks', 'audio', 'merged', 'playback', 'raw-live')
    ]
    survivor_blob = bucket.blob(f'chunks/{plane.uid}/{survivor_id}/keep.bin')
    donor_blob = bucket.blob(f'chunks/{plane.uid}/{donor_id}/shared.bin')
    for blob in (*target_blobs, survivor_blob, donor_blob):
        blob.upload_from_string(b'synthetic audio')

    monkeypatch.delenv('BUCKET_CANONICAL_AUDIO', raising=False)
    monkeypatch.delenv('BUCKET_AUDIO_DERIVED', raising=False)
    monkeypatch.setattr(storage, 'private_cloud_sync_bucket', bucket.name)
    monkeypatch.setattr(storage, '_get_storage_client', lambda: local_storage)
    monkeypatch.setattr(route.routes, 'delete_privacy_conversation_audio', storage.delete_privacy_conversation_audio)
    monkeypatch.setattr(route.routes, 'retraction_can_be_skipped', lambda *a, **k: True)

    with TestClient(route.app) as client:
        donor_resp = client.delete(f'/v1/conversations/{donor_id}?cascade={str(cascade).lower()}')
        assert donor_resp.status_code == 204 and donor_resp.content == b''
        assert donor_resp.headers['X-Omi-Delete-Outcome'] == 'already_deleted'
        assert _exists(plane, 'users', plane.uid, 'conversations', donor_id)
        assert not _exists(plane, 'users', plane.uid, 'deleted_conversations', donor_id)
        assert donor_blob.exists() and survivor_blob.exists()

        resp = client.delete(f'/v1/conversations/{target_id}?cascade={str(cascade).lower()}')
        assert resp.status_code == 204 and resp.content == b''
        assert resp.headers['X-Omi-Delete-Outcome'] == 'tombstoned'

    assert all(not blob.exists() for blob in target_blobs)
    assert survivor_blob.exists() and donor_blob.exists()
    assert not _exists(plane, 'users', plane.uid, 'conversations', target_id)
    assert _exists(plane, 'users', plane.uid, 'deleted_conversations', target_id)
    assert _exists(plane, 'users', plane.uid, 'conversations', survivor_id)
    assert not purge_jobs.erasure_job_ref(plane.client, plane.uid, target_id).get().exists
    assert task_ref.get().exists is (not cascade)


def test_non_cascade_audio_purge_failure_and_legal_hold_on_emulator(monkeypatch, plane, route, tmp_path):
    from database import conversation_batch_purge_jobs as purge_jobs, legal_holds
    from database.account_deletion_operational_holds import StoragePrefixPurgeError
    from utils.other import storage

    flaky_id = 'non-cascade-flaky'
    held_id = 'non-cascade-held'
    _conversation(plane, flaky_id)
    _conversation(plane, held_id)

    local_storage = LocalStorageClient(tmp_path / 'purge-flaky-held')
    bucket = local_storage.bucket('qa-conversation-audio')
    flaky_blob = bucket.blob(f'chunks/{plane.uid}/{flaky_id}/clip.bin')
    held_blob = bucket.blob(f'chunks/{plane.uid}/{held_id}/clip.bin')
    flaky_blob.upload_from_string(b'synthetic audio')
    held_blob.upload_from_string(b'synthetic audio')

    monkeypatch.delenv('BUCKET_CANONICAL_AUDIO', raising=False)
    monkeypatch.delenv('BUCKET_AUDIO_DERIVED', raising=False)
    monkeypatch.setattr(storage, 'private_cloud_sync_bucket', bucket.name)
    monkeypatch.setattr(storage, '_get_storage_client', lambda: local_storage)

    attempts = []

    def fail_once(uid, cid, *, source_ids=None, owner_delete=False, keep_shared_originals=False):
        attempts.append(cid)
        if len(attempts) == 1:
            raise StoragePrefixPurgeError('synthetic gcs failure')
        storage.delete_privacy_conversation_audio(
            uid, cid, source_ids=source_ids, owner_delete=owner_delete, keep_shared_originals=keep_shared_originals
        )

    monkeypatch.setattr(route.routes, 'delete_privacy_conversation_audio', fail_once)

    with TestClient(route.app) as client:
        first = client.delete(f'/v1/conversations/{flaky_id}')
        assert first.status_code == 503
        assert _exists(plane, 'users', plane.uid, 'conversations', flaky_id)
        assert flaky_blob.exists()
        assert not purge_jobs.erasure_job_ref(plane.client, plane.uid, flaky_id).get().exists

        second = client.delete(f'/v1/conversations/{flaky_id}')
        assert second.status_code == 204 and second.headers['X-Omi-Delete-Outcome'] == 'tombstoned'
        assert not _exists(plane, 'users', plane.uid, 'conversations', flaky_id)
        assert not flaky_blob.exists()
        assert not purge_jobs.erasure_job_ref(plane.client, plane.uid, flaky_id).get().exists

        legal_holds.place_legal_hold(plane.uid, issuer='legal_hold_service', firestore_client=plane.client)
        held = client.delete(f'/v1/conversations/{held_id}')
        assert held.status_code == 204 and held.headers['X-Omi-Delete-Outcome'] == 'held_deferred'
        assert plane.client.document(f'users/{plane.uid}/conversations/{held_id}').get().to_dict()['deleted'] is True
        assert held_blob.exists()
        assert not purge_jobs.erasure_job_ref(plane.client, plane.uid, held_id).get().exists


def test_developer_delete_purges_primary_audio_and_respects_legal_hold_on_emulator(monkeypatch, plane, tmp_path):
    from database import legal_holds
    from routers import developer as dev_routes
    from utils.other import storage

    target_id = 'dev-audio-target'
    keep_id = 'dev-audio-keep'
    _conversation(plane, target_id)
    _conversation(plane, keep_id)

    local_storage = LocalStorageClient(tmp_path / 'dev-purge-audio')
    bucket = local_storage.bucket('qa-conversation-audio')
    target_blob = bucket.blob(f'chunks/{plane.uid}/{target_id}/clip.bin')
    keep_blob = bucket.blob(f'chunks/{plane.uid}/{keep_id}/clip.bin')
    target_blob.upload_from_string(b'synthetic audio')
    keep_blob.upload_from_string(b'synthetic audio')

    monkeypatch.delenv('BUCKET_CANONICAL_AUDIO', raising=False)
    monkeypatch.delenv('BUCKET_AUDIO_DERIVED', raising=False)
    monkeypatch.setattr(storage, 'private_cloud_sync_bucket', bucket.name)
    monkeypatch.setattr(storage, '_get_storage_client', lambda: local_storage)
    monkeypatch.setattr('utils.screen_frames.store.delete_conversation_screen_frames', MagicMock())
    monkeypatch.setattr(dev_routes.vector_db, 'delete_vector', MagicMock())
    monkeypatch.setattr(dev_routes.vector_db, 'delete_transcript_chunk_vectors', MagicMock())

    app = FastAPI()
    app.include_router(dev_routes.router)
    app.dependency_overrides[dev_routes.get_auth_for_conversation_delete] = lambda: dev_routes.ApiKeyAuth(
        uid=plane.uid, scopes=['conversations:write']
    )

    with TestClient(app) as client:
        resp = client.delete(f'/v1/dev/user/conversations/{target_id}')
        assert resp.status_code == 200 and resp.json() == {'success': True}
        assert not target_blob.exists() and keep_blob.exists()
        assert not _exists(plane, 'users', plane.uid, 'conversations', target_id)
        assert _exists(plane, 'users', plane.uid, 'deleted_conversations', target_id)

        legal_holds.place_legal_hold(plane.uid, issuer='legal_hold_service', firestore_client=plane.client)
        blocked = client.delete(f'/v1/dev/user/conversations/{keep_id}')
        assert blocked.status_code == 409
        assert blocked.json() == {'detail': 'account_gate_busy'}
        assert keep_blob.exists()
        assert _exists(plane, 'users', plane.uid, 'conversations', keep_id)
        assert not _exists(plane, 'users', plane.uid, 'deleted_conversations', keep_id)


def test_non_cascade_deletes_merged_survivor_with_donors_and_waits_out_explicit_peer_on_emulator(
    monkeypatch, plane, route, tmp_path
):
    from database import conversation_batch_purge_jobs as purge_jobs, legal_holds
    from utils.conversations import merge_conversations
    from utils.other import storage

    survivor_id = 'merged-survivor-nc'
    donor_id = 'merged-donor-nc'
    sibling_id = 'unrelated-sibling-nc'
    plane.client.document(f'users/{plane.uid}/conversations/{survivor_id}').set(
        {'id': survivor_id, 'status': 'completed', 'sync_merged_from': [donor_id]}
    )
    plane.client.document(f'users/{plane.uid}/conversations/{donor_id}').set(
        {'id': donor_id, 'status': 'completed', 'deleted': True, 'sync_merged_into': survivor_id}
    )
    _conversation(plane, sibling_id)

    local_storage = LocalStorageClient(tmp_path / 'purge-merged-survivor')
    bucket = local_storage.bucket('qa-conversation-audio')
    survivor_blob = bucket.blob(f'chunks/{plane.uid}/{survivor_id}/s.bin')
    donor_blob = bucket.blob(f'chunks/{plane.uid}/{donor_id}/d.bin')
    sibling_blob = bucket.blob(f'chunks/{plane.uid}/{sibling_id}/k.bin')
    for blob in (survivor_blob, donor_blob, sibling_blob):
        blob.upload_from_string(b'synthetic audio')

    monkeypatch.delenv('BUCKET_CANONICAL_AUDIO', raising=False)
    monkeypatch.delenv('BUCKET_AUDIO_DERIVED', raising=False)
    monkeypatch.setattr(storage, 'private_cloud_sync_bucket', bucket.name)
    monkeypatch.setattr(storage, '_get_storage_client', lambda: local_storage)
    monkeypatch.setattr(route.routes, 'delete_privacy_conversation_audio', storage.delete_privacy_conversation_audio)
    monkeypatch.setattr(merge_conversations, 'retraction_can_be_skipped', lambda *a, **k: True)
    monkeypatch.setattr(merge_conversations, 'delete_vector', MagicMock())

    # Hold explicit_memory_deletion briefly (models a running batch-purge unit) while
    # foreground non-cascade delete arrives; it must wait and succeed with 204.
    peer_acquired = threading.Event()

    def hold_batch_purge_peer():
        with legal_holds.destructive_operation_gate(
            plane.uid, kind='explicit_memory_deletion', firestore_client=plane.client
        ):
            peer_acquired.set()
            time.sleep(0.35)

    peer_thread = threading.Thread(target=hold_batch_purge_peer)
    peer_thread.start()
    try:
        assert peer_acquired.wait(timeout=10)
        with TestClient(route.app) as client:
            resp = client.delete(f'/v1/conversations/{survivor_id}')
    finally:
        peer_thread.join(timeout=15)

    assert resp.status_code == 204 and resp.content == b''
    assert resp.headers['X-Omi-Delete-Outcome'] == 'tombstoned'
    assert not survivor_blob.exists() and not donor_blob.exists()
    assert sibling_blob.exists()
    assert not _exists(plane, 'users', plane.uid, 'conversations', survivor_id)
    assert not _exists(plane, 'users', plane.uid, 'conversations', donor_id)
    assert _exists(plane, 'users', plane.uid, 'conversations', sibling_id)
    assert not purge_jobs.erasure_job_ref(plane.client, plane.uid, survivor_id).get().exists


def test_developer_delete_arms_deferred_batch_purge_job_on_emulator(monkeypatch, plane, tmp_path):
    from database import conversation_batch_purge_jobs as purge_jobs
    from routers import developer as dev_routes
    from utils.conversations import deletion_batch_purge
    from utils.other import storage

    target_id = 'dev-deferred-batch'
    _conversation(plane, target_id)
    local_storage = LocalStorageClient(tmp_path / 'dev-deferred-purge')
    bucket = local_storage.bucket('qa-conversation-audio')
    blob = bucket.blob(f'chunks/{plane.uid}/{target_id}/clip.bin')
    blob.upload_from_string(b'synthetic audio')

    monkeypatch.delenv('BUCKET_CANONICAL_AUDIO', raising=False)
    monkeypatch.delenv('BUCKET_AUDIO_DERIVED', raising=False)
    monkeypatch.setattr(storage, 'private_cloud_sync_bucket', bucket.name)
    monkeypatch.setattr(storage, '_get_storage_client', lambda: local_storage)
    monkeypatch.setattr(deletion_batch_purge, 'is_conversation_batch_purge_dispatch_configured', lambda: True)
    monkeypatch.setattr('utils.screen_frames.store.delete_conversation_screen_frames', MagicMock())
    monkeypatch.setattr(dev_routes.vector_db, 'delete_vector', MagicMock())
    monkeypatch.setattr(dev_routes.vector_db, 'delete_transcript_chunk_vectors', MagicMock())

    app = FastAPI()
    app.include_router(dev_routes.router)
    app.dependency_overrides[dev_routes.get_auth_for_conversation_delete] = lambda: dev_routes.ApiKeyAuth(
        uid=plane.uid, scopes=['conversations:write']
    )

    with TestClient(app) as client:
        resp = client.delete(f'/v1/dev/user/conversations/{target_id}')
    assert resp.status_code == 200 and resp.json() == {'success': True}
    assert not blob.exists()
    assert not _exists(plane, 'users', plane.uid, 'conversations', target_id)
    assert purge_jobs.job_ref(plane.client, plane.uid, target_id).get().exists


@pytest.mark.parametrize('interleave', [False, True], ids=['concurrent', 'yield-hold-resume'])
def test_concurrent_whole_owner_groups_retry_on_one_scheduler_shard(plane, monkeypatch, interleave):
    from google.api_core.exceptions import Aborted
    from database import legal_holds
    from database.account_wipe_budget import ContinueWipe
    from config.batch_pipeline import scheduler_control_key
    from database import batch_pipeline_purge as purge, batch_pipeline_privacy as privacy

    client = plane.client
    ns = purge.NAMESPACES[0]
    monkeypatch.setattr(privacy, 'push_owner_privacy', lambda *args: None)
    monkeypatch.setattr(purge, 'purge_jobstore_owner', lambda *args: None)
    monkeypatch.setattr(purge, 'mirror_refresh', lambda *args: None)
    shard = scheduler_control_key(plane.key)
    owners = [plane.uid]
    for i in range(10000):
        candidate = f'synthetic-neighbor-{i}'
        if scheduler_control_key(purge.privacy_owner_key(candidate)) == shard:
            owners.append(candidate)
            if len(owners) == 3:
                break
    assert len(owners) == 3
    keys = [purge.privacy_owner_key(uid) for uid in owners]
    queues = [f'0_{key}' for key in keys]
    control = client.collection(ns + '_control').document(shard)
    jobs = client.collection(ns + '_jobs')
    queue = client.collection(ns + '_queues')
    results = client.collection(ns + '_results')
    batch = client.batch()
    batch.set(control, {'rings': {'0': queues}, 'unrelated': True})
    size = purge.OWNER_JOB_GROUP + 3
    for n, uid in enumerate(owners):
        batch.set(queue.document(queues[n]), {'head': f'{n}-0', 'tail': f'{n}-{size - 1}'})
        for i in range(size):
            segment = f'{n}-{i}'
            row = {'owner_key': keys[n], 'owner_id': uid, 'segment_id': segment}
            batch.set(
                jobs.document(segment),
                {**row, 'state': 'ready', 'priority': 0, 'next': f'{n}-{i + 1}' if i + 1 < size else ''},
            )
            batch.set(results.document(segment), row)
    batch.commit()
    for uid in owners[:2]:
        client.collection('account_deletions').document(uid).set({'wipe_status': 'running', 'wipe_job_id': 'job'})
        legal_holds.acquire_destructive_operation(
            uid, kind='account_deletion', token='account-deletion:' + uid, firestore_client=client
        )

    # Rendezvous before the shared read, while the two transactions still
    # hold disjoint locks. Force one contention failure even on a serial emulator.
    initial = threading.Barrier(2, timeout=20)
    first = set()
    transactions = []
    lock = threading.Lock()
    predecessors = purge.queries.predecessor_documents

    def collide(db, namespace, targets, tx):
        owner = targets[0].split('-')[0]
        with lock:
            fresh = owner not in first
            first.add(owner)
            if owner == '0':
                transactions.append(tx)
        if fresh:
            initial.wait()
            if owner == '0':
                raise Aborted('contention')
        return predecessors(db, namespace, targets, tx)

    paused = False

    def budget():
        if paused:
            raise ContinueWipe()

    def sweep(uid):
        return purge.purge_batch_owner(
            uid, namespaces=(ns,), firestore_client=client, delete_uri=lambda *args: None, check_budget=budget
        )

    if interleave:

        def pause_after_commit(namespace, touched):
            nonlocal paused
            paused = any(table == 'jobs' for table, _ in touched)

        monkeypatch.setattr(purge, 'mirror_refresh', pause_after_commit)
        with pytest.raises(ContinueWipe):
            sweep(owners[0])
        remaining = {s.id for s in jobs.stream() if s.id.startswith('0-')}
        assert len(remaining) == size - purge.OWNER_JOB_GROUP
        with pytest.raises(RuntimeError, match='owner jobs remain'):
            purge.assert_owner_queue_empty(client, owners[0], (ns,))
        paused = False
        monkeypatch.setattr(purge, 'mirror_refresh', lambda *args: None)
        gate = dict(kind='account_deletion', token='account-deletion:' + owners[0], firestore_client=client)
        legal_holds.finish_destructive_operation(owners[0], outcome='failed', **gate)
        marker = client.collection('account_deletions').document(owners[0])
        marker.update({'wipe_status': 'retrying'})
        legal_holds.place_legal_hold(owners[0], issuer='admin', firestore_client=client)
        with pytest.raises(legal_holds.LegalHoldActive):
            sweep(owners[0])
        assert sweep(owners[1]) == size
        for table in (jobs, results):
            assert {s.id for s in table.stream() if s.id.startswith('0-')} == remaining
        legal_holds.place_legal_hold(owners[0], issuer='admin', active=False, firestore_client=client)
        legal_holds.acquire_destructive_operation(owners[0], **gate)
        marker.update({'wipe_status': 'running'})
        assert sweep(owners[0]) == len(remaining)
    else:
        monkeypatch.setattr(purge.queries, 'predecessor_documents', collide)
        with ThreadPoolExecutor(max_workers=2) as pool:
            assert list(pool.map(sweep, owners[:2])) == [size, size]
        assert len(transactions) >= 3 and transactions[0] is not transactions[1]
    assert control.get().to_dict() == {'rings': {'0': [queues[2]]}, 'unrelated': True}
    assert [s.id for s in queue.stream()] == [queues[2]]
    for table in (jobs, results):
        assert {s.id for s in table.stream()} == {f'2-{i}' for i in range(size)}
    for key in keys[:2]:
        fence = client.collection(purge.PRIVACY_COLLECTION).document(key).get().to_dict()
        assert fence['blocked'] and not fence['purging']


def test_terminal_marker_refuses_a_late_queue_row_and_a_new_hold(plane):
    from database import account_deletion_transitions as transitions, batch_pipeline_purge as purge, legal_holds

    client, uid = plane.client, plane.uid
    marker = client.collection('account_deletions').document(uid)
    marker.set({'wipe_status': 'running', 'wipe_job_id': 'job'})
    purge.assert_owner_queue_empty(client, uid)
    late = client.collection('batch_pipeline_prod_jobs').document('late')
    late.set({'owner_key': plane.key, 'owner_id': uid})
    assert not transitions.mark_wipe_completed(client.transaction(), marker, operation_id='late')
    assert marker.get().get('wipe_status') == 'failed' and late.get().exists
    late.delete()
    legal_holds.place_legal_hold(uid, issuer='admin', firestore_client=client)
    with pytest.raises(legal_holds.LegalHoldActive):
        transitions.mark_wipe_completed(client.transaction(), marker, operation_id='held')
    assert marker.get().get('wipe_status') == 'failed'
    legal_holds.place_legal_hold(uid, issuer='admin', active=False, firestore_client=client)
    marker.update({'wipe_status': 'running'})
    assert transitions.mark_wipe_completed(client.transaction(), marker, operation_id='finished')
    assert marker.get().get('wipe_status') == 'completed'
