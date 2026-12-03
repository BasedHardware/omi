"""Real Firestore retry/abort and process-independent replay. Synthetic loopback only."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import hashlib
import os
from uuid import uuid4

import pytest
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore

from database.pendant_journal_intake import Intake, IntakeDenied
from database.pendant_journal_page import Key, identity
from utils.batch_pipeline.pendant_journal_archive import Original
from utils.batch_pipeline.pendant_journal_wire import Source, encode

pytestmark = pytest.mark.skipif(
    not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith(('127.0.0.1:', 'localhost:')),
    reason='loopback Firestore emulator required',
)


@pytest.fixture
def world():
    project = os.environ['GOOGLE_CLOUD_PROJECT']
    assert project.startswith('demo-')
    client = firestore.Client(project=project, credentials=AnonymousCredentials())
    key = Key(hashlib.sha256(uuid4().bytes).hexdigest(), Source('ab' * 32, uuid4().hex), 1, 0)

    def new():
        return Intake(client, 'dev', lambda tx, k: None)

    repo = new()
    owner = repo._owner(key)
    owner.set({'generation': 1, 'state': 'open'})
    owner.collection('epochs').document(identity(key.payload[:-1])).set({'key': key.payload[:-1], 'frontier': 0})
    leaves = tuple(encode(key.source, start, (b'\xf8\xff\xfe',))[0] for start in range(4))
    return new, key, leaves, owner


def test_socket_upload_race_replays_missing_only_across_new_receivers(world):
    new, key, (a, b, c, _), owner = world
    x, y = (a, c), (a, b)
    _, i1 = new().prepare(key, x, 100)
    _, i2 = new().prepare(key, y, 100)
    packs = [Original(i, 'demo', 1, 'ab' * 32) for i in (i1, i2)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        fs = [pool.submit(new().stored, key, extents, ref) for extents, ref in zip((x, y), packs)]
        assert [f.result() for f in fs] == [['stored'] * 2, ['stored'] * 2]
    assert new().offer(key, (a, b, c)) == ['stored'] * 3
    assert new().prepare(key, x, 100) == (['stored', 'stored'], None)
    assert sorted(
        extent['start']
        for doc in owner.collection('pendant_journal_work').stream()
        for extent in doc.to_dict()['extents']
    ) == [0, 1, 2]
    assert owner.collection('quota').document('pending').get().to_dict() == {'objects': 0, 'bytes': 0}
    assert new().stored(key, x, packs[0]) == ['stored', 'stored']
    assert new().offer(key, (replace(a, sha256='00' * 32),)) == ['conflict']


def test_crash_or_revocation_between_create_and_commit_keeps_durable_intent(world):
    new, key, (a, _, _, _), owner = world
    _, intent = new().prepare(key, (a,), 111)
    assert new().prepare(key, (a,), 111)[1] == intent
    owner.update({'state': 'erasing'})
    with pytest.raises(IntakeDenied):
        new().stored(key, (a,), Original(intent, 'demo', 2, 'bb' * 32))
    assert owner.collection('intents').document(intent.attempt).get().to_dict()['state'] == 'pending'
    assert not list(owner.collection('pendant_journal_work').stream())
    with pytest.raises(IntakeDenied):
        new().offer(key, (a,))


def test_end_before_bytes_holes_and_conflicting_replays(world):
    new, key, (a, b, _, d), owner = world
    assert new().end(key, 2) == 2
    assert new().end(key, 2) == 2
    with pytest.raises(IntakeDenied):
        new().end(key, 3)
    with pytest.raises(IntakeDenied):
        new().prepare(key, (d,), 32)
    assert new().offer(key, (a, b)) == ['missing', 'missing']
    assert not list(owner.collection('pendant_journal_work').stream())


def test_authenticated_http_and_socket_share_the_same_coverage(world, tmp_path):
    import base64
    import json

    from fastapi import FastAPI, Header, HTTPException
    from fastapi.testclient import TestClient
    from utils.batch_pipeline.pendant_journal_routes import routes
    from utils.batch_pipeline.pendant_journal_transport import handle
    from utils.batch_pipeline.pendant_journal_wire import manifest
    from utils.other.local_storage import LocalStorageClient

    new, key, leaves, _ = world
    uid = 'synthetic-adapter-owner'
    key = replace(key, owner_key=hashlib.sha256(uid.encode()).hexdigest())
    owner = new()._owner(key)
    owner.set({'state': 'open', 'generation': 1})
    owner.collection('epochs').document(identity(key.payload[:-1])).set({'key': key.payload[:-1], 'frontier': 0})
    bucket = LocalStorageClient(tmp_path).bucket('demo-raw')
    app = FastAPI()

    async def auth(authorization: str = Header()):
        if authorization != 'demo-synthetic':
            raise HTTPException(status_code=403)
        return uid

    async def dispatch(principal, body):
        return handle(new(), bucket, principal, body)

    for r in routes(dispatch, authenticate_http=auth, authenticate_socket=auth):
        app.include_router(r)
    headers = {'Authorization': 'demo-synthetic'}

    def envelope(operation, starts):
        from dataclasses import asdict

        specs = [encode(key.source, start, (b'\xf8\xff\xfe',)) for start in starts]
        return {
            'version': 1,
            'generation': 1,
            'epoch': key.source.epoch,
            'device': key.source.device,
            'operation': operation,
            'manifest': manifest(key.source, tuple(e for e, _ in specs)),
            'leaves': [
                asdict(e) | ({'body': base64.b64encode(b).decode()} if operation == 'put' else {}) for e, b in specs
            ],
        }

    with TestClient(app) as client:
        with client.websocket_connect(
            '/v1/pendant-journal/stream', headers=headers, subprotocols=['omi.pendant.journal.v1']
        ) as ws:
            ws.send_bytes(json.dumps(envelope('put', [0, 2])).encode())
            assert [x['state'] for x in ws.receive_json()['leaves']] == ['stored', 'stored']
        query = client.post('/v1/pendant-journal', json=envelope('offer', [0, 1, 2]), headers=headers)
        assert [e['state'] for e in query.json()['leaves']] == ['stored', 'missing', 'stored']
        put = client.post('/v1/pendant-journal', json=envelope('put', [1]), headers=headers)
        assert [e['state'] for e in put.json()['leaves']] == ['stored']
        assert not owner.collection('epochs').document(identity(key.payload[:-1])).get().to_dict().get('exclusive')
        assert (
            client.post(
                '/v1/pendant-journal', json=envelope('put', [1]), headers={'Authorization': 'wrong'}
            ).status_code
            == 403
        )
        assert client.post('/v1/pendant-journal', json={'version': 2}, headers=headers).status_code == 422


def test_processing_claim_rehydrates_original_and_obeys_erasure_fence(world, tmp_path):
    import time
    from utils.batch_pipeline.pendant_journal_archive import erase_versions, pack, store_pack
    from utils.other.local_storage import LocalStorageClient

    new, key, _, _ = world
    uid = 'synthetic-worker-' + uuid4().hex
    key = replace(key, owner_key=hashlib.sha256(uid.encode()).hexdigest())
    owner = new()._owner(key)
    owner.set({'state': 'open', 'generation': 1})
    owner.collection('epochs').document(identity(key.payload[:-1])).set({'key': key.payload[:-1], 'frontier': 0})
    bucket = LocalStorageClient(tmp_path).bucket('demo-raw')
    leaf = encode(key.source, 0, (b'\xf8\xff\xfe',))
    _, attempt = new().prepare(key, (leaf[0],), len(pack(key.source, (leaf,))))
    original = store_pack(bucket, uid, attempt, key.source, (leaf,))
    new().stored(key, (leaf[0],), original)
    (work,) = owner.collection('pendant_journal_work').stream()
    now = time.time()
    first = new().claim_work(key, work.id, '11' * 16, now)
    assert new().claim_work(key, work.id, '12' * 16, now) is None
    assert new().read_for_processing(bucket, uid, key, first) == [leaf]
    second = new().claim_work(key, work.id, '12' * 16, now + 46)
    with pytest.raises(IntakeDenied):
        new().read_for_processing(bucket, uid, key, first)
    assert new().read_for_processing(bucket, uid, key, second) == [leaf]

    def only_erasure(tx, k):
        assert k == key

    new().fence_owner(key, only_erasure)
    with pytest.raises(IntakeDenied):
        new().read_for_processing(bucket, uid, key, second)
    assert erase_versions(bucket, attempt)
    with pytest.raises(ValueError):
        store_pack(bucket, uid, attempt, key.source, (leaf,))


@pytest.mark.parametrize("check_privacy", [False, True])
def test_single_pack_firestore_operation_cost(world, monkeypatch, check_privacy):
    """Count actual issued point reads and queued commit operations on a retry-free emulator path."""
    from collections import Counter
    from google.cloud.firestore_v1.document import DocumentReference
    from google.cloud.firestore_v1.transaction import Transaction

    new, key, (a, _, _, _), _ = world
    if check_privacy:
        from database.batch_pipeline_privacy import PRIVACY_COLLECTION, privacy_owner_key
        from database.pendant_journal_privacy import require_private_archive

        uid = 'synthetic-cost-' + uuid4().hex
        client = new().client
        key = replace(key, owner_key=privacy_owner_key(uid))
        client.collection('users').document(uid).set(
            {'private_cloud_sync_enabled': True, 'data_protection_level': 'enhanced'}
        )
        client.collection(PRIVACY_COLLECTION).document(key.owner_key).set(
            {'generation': key.generation, 'blocked': False, 'purging': False}
        )

        def new():
            return Intake(client, 'dev', lambda tx, key: require_private_archive(client, tx, uid, key))

        owner = new()._owner(key)
        owner.set({'state': 'open', 'generation': key.generation})
        owner.collection('epochs').document(identity(key.payload[:-1])).set({'key': key.payload[:-1], 'frontier': 0})
    auth_reads = 3 if check_privacy else 0
    original_get = DocumentReference.get
    original_commit = Transaction._commit
    ops = Counter()

    def get(ref, *args, **kwargs):
        ops['reads'] += 1
        return original_get(ref, *args, **kwargs)

    def commit(tx, *args, **kwargs):
        n = len(tx._write_pbs)
        result = original_commit(tx, *args, **kwargs)
        ops['writes'] += n
        return result

    monkeypatch.setattr(DocumentReference, 'get', get)
    monkeypatch.setattr(Transaction, '_commit', commit)
    _, intent = new().prepare(key, (a,), 123)
    assert dict(ops) == {'reads': 5 + auth_reads, 'writes': 2}
    ops.clear()
    new().stored(key, (a,), Original(intent, 'demo', 1, 'aa' * 32))
    assert dict(ops) == {'reads': 5 + auth_reads, 'writes': 5}
    ops.clear()
    assert new().offer(key, (a,)) == ['stored']
    assert dict(ops) == {'reads': 3 + auth_reads, 'writes': 0}


def test_loopback_qualification_rehearsal():
    from scripts.qualify_pendant_journal import run

    assert run() == {
        'layer': 'loopback_firestore_and_local_files',
        'gap_before_repair': ['stored', 'missing', 'stored'],
        'sibling_reconstructed': True,
        'release_emitted': False,
    }
