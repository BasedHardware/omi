"""Real Firestore cutover races with fake objects and a fake workerd."""

import asyncio
from functools import partial
import json
import os
from types import SimpleNamespace
from uuid import uuid4

import pytest
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore

pytestmark = pytest.mark.integration


@pytest.fixture
def plane(monkeypatch):
    if not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith(('127.0.0.1:', 'localhost:')):
        pytest.skip('owned loopback Firestore emulator required')
    from database import _client
    from database.batch_pipeline_store import FirestoreStore

    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setenv('BATCH_PIPELINE_LIVE_ADMISSION_ENABLED', 'false')
    monkeypatch.setenv('BATCH_PIPELINE_UPLOAD_COALESCING_ENABLED', 'false')
    monkeypatch.setenv('BATCH_SOURCE_REUSE_ENABLED', 'false')
    client = firestore.Client(project=f'demo-edge-{uuid4().hex[:8]}', credentials=AnonymousCredentials())
    monkeypatch.setattr(_client, '_firestore_client', client)
    monkeypatch.setattr(_client, '_data_plane_firestore_client', client)
    uid = 'synthetic-owner'
    client.collection('users').document(uid).set(
        {'data_protection_level': 'standard', 'private_cloud_sync_enabled': True}
    )
    store = FirestoreStore(f'batch_pipeline_test_{uuid4().hex}', firestore_client=client)
    yield client, store, uid
    client.close()


def _configured(monkeypatch, uid):
    monkeypatch.setenv('GO_BATCH_SESSION_UID_ALLOWLIST', uid)
    monkeypatch.setenv('GO_BATCH_SESSION_EDGE_KEY', 'x' * 32)
    monkeypatch.setenv('GO_BATCH_WORKERD_URL', 'https://fixture.invalid')
    monkeypatch.setenv('GO_BATCH_WORKERD_AUDIENCE', 'test')


@pytest.mark.asyncio
async def test_inflight_go_retry_during_transport_pause_keeps_one_admission_owner(plane, monkeypatch):
    from config.policy import BatchUnitPolicy
    from database.batch_engine_pin import EnginePin, begin_go_handoff
    from utils.batch_pipeline import go_session, intake
    from utils.batch_pipeline.scheduler import owner_key

    client, store, uid = plane
    _configured(monkeypatch, uid)
    monkeypatch.setattr(intake, 'FirestoreStore', lambda *args, **kwargs: store)
    monkeypatch.setattr(intake, 'shadow_from_env', lambda store: store)
    resumes = asyncio.Event()
    started = asyncio.Event()
    requests = []

    def authorize(store, seed, *, snapshots):
        snapshots['user'] = {'private_cloud_sync_enabled': True}
        return SimpleNamespace(generation=0)

    monkeypatch.setattr(intake, 'batch_artifact_authorize', authorize)
    monkeypatch.setattr(intake.legacy_dark, 'current_mode', lambda uid: intake.LegacySyncMode.DARK)

    async def admit_go(*args, **kwargs):
        requests.append(args[3])
        started.set()
        await resumes.wait()
        # The original process lost its reply when the operator stopped transport.
        return intake.sync_unavailable_response()

    monkeypatch.setattr(intake, 'admit_session_upload', admit_go)
    monkeypatch.setattr(go_session, '_call', lambda *a, **k: {'version': 1, 'ready': True})
    assert await asyncio.to_thread(begin_go_handoff, store, uid) == EnginePin('to_go', 1)
    fields = dict(
        uid=uid,
        content_id='synthetic-content',
        paths=['capture.bin'],
        lane='backfill',
        recording_age_seconds=10000,
        source='omi',
        should_lock=False,
        conversation_id=None,
        client_device_id=None,
        client_platform='ios',
        policy=BatchUnitPolicy(batch_enabled=True),
    )
    first = asyncio.create_task(intake.accept_upload(job_id='first', **fields))
    try:
        await asyncio.wait_for(started.wait(), 10)
        monkeypatch.delenv('GO_BATCH_SESSION_EDGE_KEY')
        retry = await intake.accept_upload(job_id='retry', **fields)
        assert retry.status_code == 503
        assert json.loads(retry.body)['code'] == 'sync_batch_unavailable'
    finally:
        resumes.set()
        assert (await first).status_code == 503
    assert requests == [EnginePin('to_go', 1)]
    assert not list(client.collection(f'{store.namespace}_jobs').stream())
    assert client.collection(f'{store.namespace}_owners').document(owner_key(uid)).get().get('batch_engine') == 'to_go'


@pytest.mark.parametrize('reply', [None, {'version': 1, 'ready': True}])
def test_unusable_transport_or_byok_cannot_write_go_pin(plane, monkeypatch, reply):
    from database.batch_engine_pin import GoCohortRefused, begin_go_handoff
    from utils.batch_pipeline import go_session
    from utils.batch_pipeline.scheduler import owner_key

    client, store, uid = plane
    _configured(monkeypatch, uid)
    monkeypatch.setattr(go_session, '_call', lambda *a, **k: reply)
    if reply:
        client.collection('users').document(uid).update({'byok.active': True})
    with pytest.raises(GoCohortRefused, match='BYOK' if reply else 'readiness'):
        begin_go_handoff(store, uid)
    assert not client.collection(f'{store.namespace}_owners').document(owner_key(uid)).get().exists


def test_protection_purge_keeps_engine_authority_and_drops_fairness(plane, monkeypatch):
    from database import batch_pipeline_purge
    from utils.batch_pipeline.scheduler import owner_key

    client, store, uid = plane
    owner = client.collection(f'{store.namespace}_owners').document(owner_key(uid))
    pin = {'batch_engine': 'go', 'batch_engine_epoch': 7}
    owner.set({**pin, 'revision': 33, 'log_sequence': 10})
    monkeypatch.setattr(batch_pipeline_purge, 'purge_jobstore_owner', lambda *args: None)
    batch_pipeline_purge.purge_batch_owner(
        uid,
        firestore_client=client,
        reason='data_protection',
        namespaces=(store.namespace,),
        delete_uri=lambda *args: None,
    )
    assert owner.get().to_dict() == pin


@pytest.mark.asyncio
@pytest.mark.parametrize('in_next_bucket', [True, False])
async def test_external_handback_projects_sealed_receipts_before_the_next_admission(plane, monkeypatch, in_next_bucket):
    from config import go_batch
    from database import batch_engine_pin as fence
    from database.sync_ledger import sync_content_reference
    from utils.batch_pipeline import go_session, go_session_intake

    client, store, uid = plane
    _configured(monkeypatch, 'step0')
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    percent = [100]
    monkeypatch.setattr(go_batch, 'runtime_percent', lambda name, *, env_default: percent[0])
    monkeypatch.setattr(go_batch, 'go_intake_open', lambda: True)
    monkeypatch.setattr(fence, 'legacy_sync_mode', lambda uid: 'dark')
    monkeypatch.setattr(fence, 'account_authority_writer_enabled', lambda: True)
    monkeypatch.setattr(go_session, 'require_ready_transport', lambda uid: None)
    assert fence.begin_go_handoff(store, uid) == fence.EnginePin('to_go', 1)

    percent[0] = 0
    assert fence.park_external_go_owner(store, uid) == fence.EnginePin('to_python', 1)
    owner = fence.owner_reference(store, uid)
    with pytest.raises(fence.GoAdmissionRequired):
        fence.require_python_admission(owner.get().to_dict())

    def draining(uid, epoch, after):
        raise go_session.GoAdmissionUnavailable('custody still draining')

    monkeypatch.setattr(go_session, 'sealed_receipts', draining)
    with pytest.raises(go_session.GoAdmissionUnavailable, match='still draining'):
        fence.finish_external_go_handback(store, uid, 1)

    content, handle = 'a' * 64, 'bp_go_' + 'b' * 64
    monkeypatch.setattr(
        go_session, 'sealed_receipts', lambda uid, epoch, after, **_: [] if after else [(content, handle, False)]
    )
    assert fence.finish_external_go_handback(store, uid, 1) == fence.EnginePin('to_python', 1)
    with pytest.raises(fence.GoAdmissionRequired):
        fence.require_python_admission(owner.get().to_dict())
    assert sync_content_reference(client, uid, content).get().get('job_id') == handle
    percent[0] = 100 if in_next_bucket else 1  # the next ramp can start before this parked owner retries
    monkeypatch.setattr(go_batch, 'cohort_bucket', lambda uid, salt: 50)
    if in_next_bucket:
        assert await go_session_intake.admission_pin(uid, store) == fence.EnginePin('to_go', 2)
        with pytest.raises(fence.GoAdmissionRequired):
            fence.require_python_admission(owner.get().to_dict())
    else:
        # Owners outside the new bucket use the existing Python transaction fence.
        await go_session_intake.resume_external_handback(uid, store, fence.EnginePin('to_python', 1))
        fence.require_python_admission(owner.get().to_dict())


@pytest.mark.asyncio
async def test_concurrent_retries_return_a_parked_owner_once_and_resent_files_stay_matched(plane, monkeypatch):
    """Two phone retries race over a page and the move. Afterwards each old file answers from its receipt."""
    import threading

    from config import go_batch
    from config.policy import BatchUnitPolicy
    from database import batch_engine_pin as fence
    from database.sync_ledger import sync_content_reference
    from utils.batch_pipeline import go_session, go_session_intake, intake

    client, store, uid = plane
    _configured(monkeypatch, 'step0')
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setattr(go_batch, 'runtime_percent', lambda name, *, env_default: 100)
    monkeypatch.setattr(go_batch, 'go_intake_open', lambda: True)
    monkeypatch.setattr(fence, 'legacy_sync_mode', lambda uid: 'dark')
    monkeypatch.setattr(fence, 'account_authority_writer_enabled', lambda: True)
    owner = fence.owner_reference(store, uid)
    owner.set({'batch_engine': 'to_python', 'batch_engine_epoch': 4, fence.EXTERNAL_PIN: True, 'revision': 9})
    kept, cancelled, fresh = 'a' * 64, 'b' * 64, 'c' * 64
    together = threading.Barrier(2, timeout=20)
    # The emulator locks what a transaction reads, so two at once can take several turns to finish.
    monkeypatch.setattr(client, 'transaction', partial(client.transaction, max_attempts=20))
    requests = []

    def seal(method, path, subject, body):
        request = json.loads(body)
        assert (path, subject, request['early']) == ('/internal/batch/session-seal', uid, True)
        requests.append(request['after'])
        together.wait()
        rows = [
            {'content_id': content, 'handle': 'bp_go_' + content, 'cancelled': content == cancelled}
            for content in (kept, cancelled)
            if content > request['after']
        ]
        return {'version': 1, 'epoch': 4, 'drained': True, 'receipts': rows}

    monkeypatch.setattr(go_session, '_call', seal)
    pins = await asyncio.gather(*(go_session_intake.admission_pin(uid, store) for _ in range(2)))
    moved = fence.EnginePin('to_go', 5)
    assert pins == [moved, moved]
    assert requests == ['', '', cancelled, cancelled]
    row = owner.get().to_dict()
    assert row.pop('handoff_started_at') is not None
    assert row == {'batch_engine': 'to_go', 'batch_engine_epoch': 5, fence.EXTERNAL_PIN: True, 'revision': 9}
    assert {doc.id for doc in sync_content_reference(client, uid, kept).parent.stream()} == {kept, cancelled}

    admitted = []

    async def admit_go(uid, paths, decoder, pin, *args, content_id, **kwargs):
        admitted.append((content_id, pin))
        return intake.start_response(status(uid, 'bp_go_' + content_id))

    def status(subject, handle, *, replay=False):
        return {
            'job_id': handle,
            'status': 'queued',
            'reason_code': 'allowance_held',  # still held in the old epoch
            'total_files': 1,
            'total_segments': 1,
            'poll_after_ms': 300000,
            'lane': 'fresh',
        }

    def authorize(store, seed, *, snapshots):
        snapshots['user'] = {'private_cloud_sync_enabled': True}
        return SimpleNamespace(generation=0)

    monkeypatch.setattr(intake, 'FirestoreStore', lambda *args, **kwargs: store)
    monkeypatch.setattr(intake, 'shadow_from_env', lambda store: store)
    monkeypatch.setattr(intake, 'batch_artifact_authorize', authorize)
    monkeypatch.setattr(intake.legacy_dark, 'current_mode', lambda uid: intake.LegacySyncMode.DARK)
    monkeypatch.setattr(intake, 'admit_session_upload', admit_go)
    monkeypatch.setattr(go_session, 'status', status)
    answers = {}
    for content in (kept, cancelled, fresh):
        response = await intake.accept_upload(
            uid=uid,
            job_id='retry',
            content_id=content,
            paths=['capture.bin'],
            lane='fresh',
            recording_age_seconds=10,
            source='omi',
            should_lock=False,
            conversation_id=None,
            client_device_id=None,
            client_platform='ios',
            policy=BatchUnitPolicy(batch_enabled=True),
            routing_pin=moved,
        )
        assert response is not None and response.status_code == 202, response and response.body
        answers[content] = json.loads(response.body)
    assert admitted == [(fresh, moved)]
    assert answers[kept]['job_id'] == 'bp_go_' + kept and answers[kept]['status'] == 'queued'
    assert (answers[cancelled]['status'], answers[cancelled]['reason_code']) == ('failed', 'owner_cancelled')


@pytest.mark.asyncio
@pytest.mark.parametrize('refusal', ['protection raised', 'account gone'])
async def test_a_remembered_privacy_decision_never_moves_a_parked_owner(plane, monkeypatch, refusal):
    """The account refuses during the seal call while the memo still answers "allowed". The owner stays parked.

    The write fence rotates the memo token with an account change, so the stale entry is put back by hand.
    """
    from config import go_batch
    from database import batch_engine_pin as fence
    from database import batch_pipeline_privacy as privacy
    from utils.batch_pipeline import go_session, go_session_intake

    client, store, uid = plane
    _configured(monkeypatch, 'step0')
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"bpp_owner_memo": 100, "bpp_owner_memo_enforce": 100}')
    monkeypatch.setattr(go_batch, 'runtime_percent', lambda name, *, env_default: 100)
    monkeypatch.setattr(go_batch, 'go_intake_open', lambda: True)
    monkeypatch.setattr(fence, 'legacy_sync_mode', lambda uid: 'dark')
    monkeypatch.setattr(fence, 'account_authority_writer_enabled', lambda: True)
    owner, account = fence.owner_reference(store, uid), client.collection('users').document(uid)
    parked = {'batch_engine': 'to_python', 'batch_engine_epoch': 4, fence.EXTERNAL_PIN: True}
    owner.set(parked)

    @firestore.transactional
    def remembered(tx):
        rows = {}
        privacy.assert_batch_write_allowed(client, tx, uid, snapshots=rows)
        return 'user' not in rows  # A decision from the memo exports no account row.

    def seal(_method, _path, _uid, body):
        assert json.loads(body)['early'] is True  # Allowed when the retry began.
        if refusal == 'account gone':
            account.delete()
        else:
            account.update({'data_protection_level': 'e2ee'})
        token = client.collection(privacy.PRIVACY_COLLECTION).document(privacy.privacy_owner_key(uid)).get()
        now = privacy.PROCESS_OWNERS.clock()
        entry = (privacy.token_version(token), token.to_dict().get('generation', 0), frozenset(), True, now)
        assert entry[0] and privacy.PROCESS_OWNERS.put((client, uid), entry, started=now)
        assert remembered(client.transaction())
        return {'version': 1, 'epoch': 4, 'drained': True, 'receipts': []}

    monkeypatch.setattr(go_session, '_call', seal)
    with pytest.raises(go_session.GoAdmissionUnavailable, match='cannot hand back'):
        await go_session_intake.resume_external_handback(uid, store, fence.EnginePin('to_python', 4))
    assert owner.get().to_dict() == parked


def test_external_zero_cannot_park_a_step0_pin_after_allowlist_change(plane, monkeypatch):
    from config import go_batch
    from database import batch_engine_pin as fence
    from utils.batch_pipeline import go_session

    _, store, uid = plane
    _configured(monkeypatch, uid)
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setattr(go_batch, 'runtime_percent', lambda name, *, env_default: 0)
    monkeypatch.setattr(go_batch, 'go_intake_open', lambda: True)
    monkeypatch.setattr(go_session, 'require_ready_transport', lambda uid: None)
    assert fence.begin_go_handoff(store, uid) == fence.EnginePin('to_go', 1)

    monkeypatch.setenv('GO_BATCH_SESSION_UID_ALLOWLIST', 'different-owner')
    with pytest.raises(fence.GoCohortRefused, match='outside external Go Batch custody'):
        fence.park_external_go_owner(store, uid)
    pin = fence.read_pin(fence.owner_reference(store, uid).get().to_dict())
    assert pin == fence.EnginePin('to_go', 1)


def test_external_privacy_projection_survives_account_writer_rollback(plane, monkeypatch):
    from database import batch_account_authority, batch_go_privacy
    from database.batch_pipeline_privacy import privacy_owner_key

    client, _, uid = plane
    _configured(monkeypatch, 'step0')
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setattr(batch_account_authority, 'account_authority_writer_enabled', lambda: False)
    notices = []
    monkeypatch.setattr(batch_go_privacy, '_send', lambda target, notice, **_: notices.append(notice))
    owner = client.collection(batch_go_privacy.PRIVACY_COLLECTION).document(privacy_owner_key(uid))
    owner.set({batch_go_privacy.GO_BATCH_CUSTODY: True}, merge=True)

    user = client.collection('users').document(uid)
    batch_account_authority.merge_account_authority(client, user, {'data_protection_level': 'e2ee'})
    assert user.get().get('data_protection_level') == 'e2ee'
    assert owner.get().get('go_user_refused') is True
    assert len(notices) == 1 and notices[0]['purge_staging'] is True


@pytest.mark.parametrize('engine', ['to_go', 'go'])
@pytest.mark.parametrize('route,seconds,expected', [('off', 1, 'batch'), ('on', 1, 'go'), ('on', 1801, 'batch')])
async def test_protected_sessions_and_native_drain_share_one_pin(plane, monkeypatch, engine, route, seconds, expected):
    import hashlib
    from datetime import datetime, timezone
    from unittest.mock import AsyncMock

    from config.policy import BatchUnitPolicy
    from config.record_audio import record_identity
    from database.batch_engine_pin import owner_reference
    from database.batch_pipeline_staging import artifact_id
    from utils.batch_pipeline import go_session, go_session_intake, intake, live
    from utils.batch_pipeline.audio import audio_unit, RATE

    client, store, uid = plane
    _configured(monkeypatch, uid)
    monkeypatch.setenv('GO_BATCH_NATIVE_RECORD_ROUTE', route)
    monkeypatch.setenv('GO_BATCH_NATIVE_RECORD_UID_ALLOWLIST', uid)
    monkeypatch.setenv('BATCH_PIPELINE_RECORD_PROTOCOL_READY', 'true')
    owner = owner_reference(store, uid)
    owner.set({'batch_engine': engine, 'batch_engine_epoch': 7})
    monkeypatch.setattr(intake, 'FirestoreStore', lambda *args: store)
    monkeypatch.setattr(intake, 'shadow_from_env', lambda store: store)
    monkeypatch.setattr(intake.legacy_dark, 'current_mode', lambda uid: intake.LegacySyncMode.DARK)
    monkeypatch.setattr(go_session_intake, 'select_intake_route', lambda *a, **k: (None, False, None))
    posts = []

    def workerd(method, path, owner_id, body=None, **kwargs):
        assert owner_id == uid
        if method == 'GET':
            return {'job_id': path.rsplit('/', 1)[1], 'status': 'completed'}
        assert path == go_session.ADMISSION_PATH and body is not None
        wire = json.loads(body)
        assert wire['chunks'][0]['meta']['engine_epoch'] == 7
        posts.append(wire.get('kind', 'ordinary'))
        return {'version': 1, 'disposition': 'accepted', 'upload_id': 'bp_go_' + wire['chunk_keys'][0]}

    monkeypatch.setattr(go_session, '_call', workerd)
    result = await intake.accept_upload(
        uid=uid,
        job_id='ordinary',
        content_id='ordinary',
        paths=['capture.bin'],
        lane='fresh',
        recording_age_seconds=1,
        source='omi',
        should_lock=False,
        conversation_id=None,
        client_device_id=None,
        client_platform='ios',
        policy=BatchUnitPolicy(batch_enabled=True),
        decode=lambda _: iter([audio_unit(10, bytes(2 * RATE))]),
    )
    assert result is not None and result.status_code == 202 and posts == ['ordinary']
    cid = 'native-conversation'
    content, segment = record_identity(uid, cid)
    row = {
        'id': cid,
        'record_lane_owner': 'batch_live_v1',
        'record_audio_closed': True,
        'record_upload_revision': 1,
        'private_cloud_sync_enabled': True,
        'status': 'completed',
        'finished_at': datetime.fromtimestamp(100 + seconds, timezone.utc),
        'language': 'en',
    }
    client.collection('users').document(uid).collection('conversations').document(cid).set(row)
    assert live.register_recording(uid, row, store=store, now=100)
    pending = store.run(lambda tx: tx.get('jobs', segment))
    pcm = b'\x01\x00' * RATE
    ref = {
        'bucket': 'fixture',
        'path': 'fixture.pcm',
        'generation': 1,
        'start_frame': 0,
        'offset_frame': 0,
        'frames': RATE,
        'pcm_sha256': hashlib.sha256(pcm).hexdigest(),
    }

    def retained(*args, **kwargs):
        yield 100, seconds, [ref]

    def stage(item, body, **kwargs):
        uri = 'gs://fixture/manifest#1'
        store.run(
            lambda tx: tx.put(
                'artifacts',
                artifact_id(item.segment_id, uri),
                {'owner_id': uid, 'privacy_generation': item.privacy_generation},
            )
        )
        return uri

    monkeypatch.setattr(live, 'create_storage_client', object)
    monkeypatch.setattr(
        live, 'create_artifact_store', lambda *a: SimpleNamespace(key_for_owner=lambda uid: b'x', stage_audio=stage)
    )
    monkeypatch.setattr(
        live, 'authorize_record_language', AsyncMock(return_value=(SimpleNamespace(level='standard'), False))
    )
    monkeypatch.setattr(live, 'list_audio_chunks', lambda *a, **k: [ref])
    monkeypatch.setattr(live, 'retained_record_units', retained)
    monkeypatch.setattr(live, 'read_reference', lambda *a, **k: pcm)
    first = await live.admit_recording(store, pending, now=2000)
    assert first['outcome'] == expected
    replay = await live.admit_recording(store, pending, now=2010)
    ledger = store.run(lambda tx: tx.get('content', f'{uid}/{content}'))
    job = store.run(lambda tx: tx.get('jobs', segment))
    assert ledger['job_id'] == first['job_id'] == replay['job_id']
    if expected == 'go':
        assert posts == ['ordinary', 'native_record'] and ledger['engine'] == 'go'
        assert job['state'] == 'committed' and replay['outcome'] == 'go_completed'
        assert not list(client.collection(f'{store.namespace}_intakes').stream())
    else:
        assert posts == ['ordinary'] and ledger['dispatch_protocol'] == 'batch_v1'
        assert job['state'] == 'ready' and job['requires_compute_admission']
        assert owner.get().get('revision') == 1
    assert owner.get().get('batch_engine') == engine and owner.get().get('batch_engine_epoch') == 7


@pytest.mark.asyncio
async def test_rollback_pages_resume_at_durable_cursor_and_require_empty_proof(plane, monkeypatch):
    from database import batch_engine_pin as fence
    from database.sync_ledger import sync_content_reference
    from utils.batch_pipeline import go_session, go_session_intake

    client, store, uid = plane
    owner = fence.owner_reference(store, uid)
    owner.set({'batch_engine': 'to_python', 'batch_engine_epoch': 4, fence.EXTERNAL_PIN: True})
    parked = fence.EnginePin('to_python', 4)
    pages = ['a' * 64, 'b' * 64, 'c' * 64]
    cursors = []

    def seal(method, path, subject, body):
        assert (method, path, subject) == ('POST', '/internal/batch/session-seal', uid)
        request = json.loads(body)
        assert request['epoch'] == 4
        cursors.append(request['after'])
        assert fence.read_pin(owner.get().to_dict()) == parked
        receipts = []
        if len(cursors) <= len(pages):
            content = pages[len(cursors) - 1]
            receipts.append({'content_id': content, 'handle': 'bp_go_' + content, 'cancelled': len(cursors) == 2})
        return {'version': 1, 'epoch': 4, 'drained': True, 'receipts': receipts}

    monkeypatch.setattr(go_session, '_call', seal)
    with pytest.raises(go_session_intake.GoReceiptPagePending):
        await go_session_intake.resume_external_handback(uid, store, parked)
    assert cursors == ['', pages[0]]
    snapshot = owner.get().to_dict()
    assert snapshot['go_batch_handback_cursor'] == pages[1]
    with pytest.raises(fence.GoAdmissionRequired):
        fence.require_python_admission(snapshot)
    assert await go_session_intake.resume_external_handback(uid, store, parked) == fence.EnginePin('python', 5)
    assert cursors == ['', *pages]
    assert owner.get().to_dict() == {'batch_engine': 'python', 'batch_engine_epoch': 5}
    for index, content in enumerate(pages):
        receipt = sync_content_reference(client, uid, content).get().to_dict()
        assert receipt['job_id'] == 'bp_go_' + content
        assert receipt['status'] == ('owner_cancelled' if index == 1 else 'go_session_receipt')


@pytest.mark.parametrize('count', [0, 101])
@pytest.mark.parametrize('mode', ['injected', 'cached'])
@pytest.mark.asyncio
async def test_external_rollback_firestore_cost(plane, monkeypatch, count, mode):
    """Keep the shared ramp refresh separate from park, sealed pages and two completed retries."""
    from contextlib import closing, contextmanager

    from config import rollout_cohorts as policy
    from database import batch_engine_pin as fence, rollout_cohorts as controls
    from database.batch_pipeline_store import FirestoreStore
    from database.sync_ledger import sync_content_reference
    from testing.batch_replay.meter.firestore import FirestoreMeter
    from utils.batch_pipeline import go_session, go_session_intake as intake
    from utils.rollout import runtime_percent as runtime

    direct, seed, uid = plane
    owner = fence.owner_reference(seed, uid)
    owner.set({'batch_engine': 'go', 'batch_engine_epoch': 1, fence.EXTERNAL_PIN: True})
    rows = [(f'{i:064x}', f'bp_go_{i:064x}', i == 1) for i in range(1, count + 1)]
    cursors = []

    def sealed(subject, epoch, after):
        assert (subject, epoch) == (uid, 1)
        cursors.append(int(after or '0', 16))
        return [row for row in rows if row[0] > after][:100]

    monkeypatch.setattr(go_session, 'sealed_receipts', sealed)
    monkeypatch.setenv('GO_BATCH_SESSION_UID_ALLOWLIST', '')
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setenv('OMI_DEPLOYMENT', 'prod')
    controls._ramp_ref(direct).set(
        {'schema_version': 1, 'revision': 1, 'envs': {'prod': {'percents': {controls.GO_BATCH_BUCKET_PERCENT: 0}}}}
    )

    with FirestoreMeter(os.environ['FIRESTORE_EMULATOR_HOST'], ['python']) as meter:
        monkeypatch.setenv('FIRESTORE_EMULATOR_HOST', meter.endpoint('python'))
        with closing(firestore.Client(project=direct.project, credentials=AnonymousCredentials())) as client:

            def store():
                return FirestoreStore(seed.namespace, firestore_client=client)

            @contextmanager
            def phase(name, reads, writes):
                with meter.window():
                    yield
                stats = meter.snapshot()['python']
                assert not (stats['failed_commit_rpcs'] or stats['deletes'] or stats['query_requests'])
                assert (stats['reads'], stats['writes']) == (reads, writes), (mode, count, name, stats)

            if mode == 'injected':
                monkeypatch.setattr(fence, 'external_batch_rollback_active', lambda: True)
                monkeypatch.setattr(fence, 'step0_session_cohort_contains', lambda uid: False)
            else:
                monkeypatch.setattr(controls, 'get_data_plane_firestore_client', lambda: client)
                monkeypatch.setattr(runtime, '_cache', runtime._RampCache(runtime._read_ramp_document))
                monkeypatch.setattr(policy, '_percent_resolver', lambda k, d: runtime.runtime_percent(k, env_default=d))
                with phase('refresh', 1, 0):
                    await runtime.warm_ramp()
                    assert fence.external_batch_rollback_active()

            parked = fence.EnginePin('to_python', 1)
            restored = fence.EnginePin('python', 2)
            with phase('park', 1, 1):
                assert fence.park_external_go_owner(store(), uid) == parked
            if count:
                with phase('first 100', 105, 101):
                    assert fence.finish_external_go_handback(store(), uid, 1) == parked
                with phase('last', 6, 2):
                    assert fence.finish_external_go_handback(store(), uid, 1) == parked
            with phase('empty', 2, 1):
                assert fence.finish_external_go_handback(store(), uid, 1) == restored
            for retry in range(2):
                with phase(f'replay {retry}', 1, 0):
                    assert fence.finish_external_go_handback(store(), uid, 1) == restored

    assert cursors == ([0, 100, 101] if count else [0])
    assert owner.get().to_dict() == {'batch_engine': 'python', 'batch_engine_epoch': 2}
    for content, handle, cancelled in rows:
        receipt = sync_content_reference(direct, uid, content).get().to_dict()
        assert (receipt['engine'], receipt['engine_epoch'], receipt['job_id']) == ('go', 1, handle)
        assert receipt['status'] == ('owner_cancelled' if cancelled else 'go_session_receipt')
