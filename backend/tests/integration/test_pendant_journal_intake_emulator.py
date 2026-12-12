"""Real Firestore retry/abort and process-independent replay. Synthetic loopback only."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import hashlib
import os
from types import SimpleNamespace
from uuid import uuid4

import pytest
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore

from database.pendant_journal_intake import Intake, IntakeDenied
from database.pendant_journal_page import Key, identity
from utils.batch_pipeline.pendant_journal_archive import Original
from utils.batch_pipeline.pendant_journal_wire import Source, encode

DEMO_BUCKET = SimpleNamespace(name='demo')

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
    _, i1 = new().prepare(key, x, 100, DEMO_BUCKET)
    _, i2 = new().prepare(key, y, 100, DEMO_BUCKET)
    packs = [Original(i, 'demo', 1, 'ab' * 32) for i in (i1, i2)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        fs = [pool.submit(new().stored, key, extents, ref) for extents, ref in zip((x, y), packs)]
        assert [f.result() for f in fs] == [['stored'] * 2, ['stored'] * 2]
    assert new().offer(key, (a, b, c)) == ['stored'] * 3
    assert new().prepare(key, x, 100, DEMO_BUCKET) == (['stored', 'stored'], None)
    assert sorted(
        extent['start']
        for doc in owner.collection('pendant_journal_work').stream()
        for extent in doc.to_dict()['extents']
    ) == [0, 1, 2]
    assert owner.collection('quota').document('pending').get().to_dict() == {'active': {}}
    assert new().stored(key, x, packs[0]) == ['stored', 'stored']
    assert new().offer(key, (replace(a, sha256='00' * 32),)) == ['conflict']


def test_crash_or_revocation_between_create_and_commit_keeps_durable_intent(world):
    new, key, (a, _, _, _), owner = world
    _, intent = new().prepare(key, (a,), 111, DEMO_BUCKET)
    assert new().prepare(key, (a,), 111, DEMO_BUCKET)[1] == intent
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
        new().prepare(key, (d,), 32, DEMO_BUCKET)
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
    _, attempt = new().prepare(key, (leaf[0],), len(pack(key.source, (leaf,))), bucket)
    original = store_pack(bucket, uid, attempt, key.source, (leaf,))
    new().stored(key, (leaf[0],), original)
    (work,) = owner.collection('pendant_journal_work').stream()
    first = new().claim_work(key, work.id, '11' * 16)
    assert new().claim_work(key, work.id, '12' * 16) is None
    assert new().read_for_processing(bucket, uid, key, first) == [leaf]
    work.reference.update({'until': 0})
    second = new().claim_work(key, work.id, '12' * 16)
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


def test_loopback_qualification_rehearsal():
    from scripts.qualify_pendant_journal import run

    assert run() == {
        'layer': 'loopback_firestore_and_local_files',
        'gap_before_repair': ['stored', 'missing', 'stored'],
        'sibling_reconstructed': True,
        'release_emitted': False,
    }


@pytest.mark.parametrize('size,limit', [(64, 64), (1024 * 1024, 16)])
def test_abandoned_reservations_recover_after_restart(world, tmp_path, size, limit):
    from database.pendant_journal_reservations import UploadBusy
    from utils.batch_pipeline.pendant_journal_archive import store_pack, read_pack
    from utils.other.local_storage import LocalStorageClient

    new, key, _, owner = world
    uid = 'fixture'
    bucket = LocalStorageClient(tmp_path).bucket('demo')
    leaves = [encode(key.source, i, (b'\xf8\xff\xfe',)) for i in range(limit + 1)]
    slots = [new().prepare(key, (leaf,), size, bucket)[1] for leaf, _ in leaves[:-1]]
    with pytest.raises(UploadBusy):
        new().prepare(key, (leaves[-1][0],), size, bucket)
    original = store_pack(bucket, uid, slots[1], key.source, (leaves[1],))
    quota = owner.collection('quota').document('pending')

    def expire(slot):
        quota.update({f'active.{slot.attempt}.until': 0})

    # Only the deadline is aged. The reservation, encrypted object and competing
    # creators are real; the recovery runs through ordinary prepare on a new instance.
    expire(slots[0])
    assert new().prepare(key, (leaves[-1][0],), size, bucket)[1]
    with pytest.raises(ValueError):
        store_pack(bucket, uid, slots[0], key.source, (leaves[0],))
    old = owner.collection('intents').document(slots[0].attempt)
    assert (
        old.collection('pendant_journal_prior_attempts').document(slots[0].attempt).get().to_dict()['kind']
        == 'empty_sealed'
    )

    expire(slots[1])
    _, replacement = new().prepare(key, (leaves[1][0],), size, bucket)
    assert replacement != slots[1]
    with pytest.raises((IntakeDenied, ValueError)):
        new().stored(key, (leaves[1][0],), original)
    assert read_pack(bucket, uid, original, key.source, (leaves[1][0],)) == (leaves[1][1],)
    history = (
        owner.collection('intents')
        .document(slots[1].attempt)
        .collection('pendant_journal_prior_attempts')
        .document(slots[1].attempt)
    )
    assert history.get().to_dict() == {
        'kind': 'retained_object',
        'bucket': bucket.name,
        'generation': original.generation,
    }
    fresh = store_pack(bucket, uid, replacement, key.source, (leaves[1],))
    assert new().stored(key, (leaves[1][0],), fresh) == ['stored']
    assert len(quota.get().to_dict()['active']) == limit - 1


def test_erase_during_object_read_denies_handoff_and_drains(world, tmp_path, monkeypatch):
    from threading import Event
    from database import pendant_journal_reads
    from utils.batch_pipeline.pendant_journal_archive import pack, store_pack
    from utils.other.local_storage import LocalStorageClient

    new, key, _, _ = world
    uid = 'synthetic-race-' + uuid4().hex
    key = replace(key, owner_key=hashlib.sha256(uid.encode()).hexdigest())
    owner = new()._owner(key)
    owner.set({'generation': 1, 'state': 'open'})
    owner.collection('epochs').document(identity(key.payload[:-1])).set({'key': key.payload[:-1], 'frontier': 0})
    bucket = LocalStorageClient(tmp_path).bucket('demo')
    leaf = encode(key.source, 0, (b'\xf8\xff\xfe',))
    _, attempt = new().prepare(key, (leaf[0],), len(pack(key.source, (leaf,))), bucket)
    original = store_pack(bucket, uid, attempt, key.source, (leaf,))
    new().stored(key, (leaf[0],), original)
    (work,) = owner.collection('pendant_journal_work').stream()
    claim = new().claim_work(key, work.id, uuid4().hex)
    fetched, resume = Event(), Event()
    actual = pendant_journal_reads.read_pack

    def pause_after_fetch(*args):
        data = actual(*args)
        fetched.set()
        assert resume.wait(15)
        return data

    monkeypatch.setattr(pendant_journal_reads, 'read_pack', pause_after_fetch)
    with ThreadPoolExecutor(max_workers=1) as pool:
        worker = pool.submit(new().read_for_processing, bucket, uid, key, claim)
        try:
            assert fetched.wait(15)
            assert new().fence_owner(key, lambda tx, k: None) is False
            assert owner.get().to_dict()['state'] == 'draining'
            with pytest.raises(IntakeDenied):
                new().read_for_processing(bucket, uid, key, claim)
        finally:
            resume.set()
        with pytest.raises(IntakeDenied):
            worker.result(timeout=15)
    assert new().fence_owner(key, lambda tx, k: None) is True
    assert owner.get().to_dict()['state'] == 'erasing'


def test_whole_capture_hour_firestore_operations(world, tmp_path, monkeypatch):
    """Meter actual Firestore SDK RPCs across 60 full pages of 20-ms pendant packets."""
    from collections import Counter
    from database.batch_pipeline_privacy import PRIVACY_COLLECTION, privacy_owner_key
    from database.pendant_journal_privacy import require_private_archive
    from utils.batch_pipeline.pendant_journal_archive import pack, store_pack
    from utils.batch_pipeline.pendant_journal_wire import manifest
    from utils.other.local_storage import LocalStorageClient

    new, key, _, _ = world
    uid = 'demo-hour-' + uuid4().hex
    key = replace(key, owner_key=privacy_owner_key(uid))
    client = new().client
    client.collection('users').document(uid).create(
        {'private_cloud_sync_enabled': True, 'data_protection_level': 'enhanced'}
    )
    client.collection(PRIVACY_COLLECTION).document(key.owner_key).set(
        {'generation': key.generation, 'blocked': False, 'purging': False}
    )
    repo = Intake(client, 'dev', lambda tx, k: require_private_archive(client, tx, uid, k))
    owner = repo._owner(key)
    owner.create({'state': 'open', 'generation': 1})
    owner.collection('epochs').document(identity(key.payload[:-1])).create({'key': key.payload[:-1], 'frontier': 0})
    bucket = LocalStorageClient(tmp_path).bucket('demo')
    counter = Counter()
    api = client._firestore_api
    get, commit = api.batch_get_documents, api.commit

    def count_reads(request, **kwargs):
        counter['reads'] += len(request['documents'])
        return get(request=request, **kwargs)

    def count_writes(request, **kwargs):
        result = commit(request=request, **kwargs)
        counter['writes'] += len(request['writes'])
        return result

    def unexpected(*args, **kwargs):
        raise AssertionError('unexpected unmetered query or single-document RPC')

    monkeypatch.setattr(api, 'batch_get_documents', count_reads)
    monkeypatch.setattr(api, 'commit', count_writes)
    monkeypatch.setattr(api, 'get_document', unexpected)
    monkeypatch.setattr(api, 'run_query', unexpected)
    for page in range(60):
        k = replace(key, page=page)
        leaves = tuple(encode(k.source, page * 3000 + i * 50, (b'\xf8\xff\xfe',) * 50) for i in range(60))
        extents = tuple(e for e, _ in leaves)
        assert repo.offer(k, extents) == ['missing'] * 60
        _, attempt = repo.prepare(k, extents, len(pack(k.source, leaves)), bucket)
        original = store_pack(bucket, uid, attempt, k.source, leaves)
        assert repo.stored(k, extents, original) == ['stored'] * 60
        work_id = identity(['pendant-obligation/v1', k.payload, manifest(k.source, extents)])
        claim = repo.claim_work(k, work_id, uuid4().hex)
        assert repo.read_for_processing(bucket, uid, k, claim) == list(leaves)
    print(f'capture_hour frames=180000 packs=60 reads={counter["reads"]} writes={counter["writes"]}')
    assert dict(counter) == {'reads': 2280, 'writes': 600}


def test_largest_fragmented_page_fits_and_replays_last_ordinal(world):
    from dataclasses import asdict

    from database.pendant_journal_page import admit, decisions
    from utils.batch_pipeline.pendant_journal_wire import MAX_ORDINAL, PAGE_FRAMES

    _, key, _, owner = world
    key = replace(key, page=MAX_ORDINAL // PAGE_FRAMES - 1)
    start = key.page * PAGE_FRAMES
    frames = [encode(key.source, start + i, (b'\xf8\xff\xfe',))[0] for i in range(PAGE_FRAMES)]
    # A distinct original and obligation per ordinal exercises the largest
    # supported page without requiring 3,000 independent uploads in CI.
    entries = [
        {'extent': asdict(extent), 'pack': identity(['pack', i]), 'obligation': identity(['work', i])}
        for i, extent in enumerate(frames[:-1])
    ]
    prior = {'schema': 1, 'key': key.payload, 'entries': entries}
    page, work, states = admit(key, prior, (frames[-1],), identity(['pack', PAGE_FRAMES - 1]))
    assert work and page and states == ['stored']
    ref = owner.collection('pages').document(key.id)
    ref.set(page)
    saved = ref.get().to_dict()
    assert len(saved['entries']) == PAGE_FRAMES
    assert saved['entries'][-1]['obligation'] == work['id']
    assert decisions(key, saved, (frames[0], frames[-1])) == ['stored', 'stored']
