"""Regional custody, tested through the HTTP route with strict transactions and immutable GCS generations."""

import base64
import hashlib
import json
import time
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from database import raw_live_route_writes, session_audio_purge_jobs as jobs
from routers import pendant_journal_gaps as api
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_audio_durable_outbox import Bucket
from utils.batch_pipeline import go_session_audio, pendant_journal_gaps as gaps, record_wal_sample
from utils.other import raw_audio, storage

ROOT = 'a510fb4e-c653-4be0-87b6-a70aca0bd699'
URL = '/v1/sync/audio/journal-gaps'
CID = ('users', 'owner', 'conversations', 'cid')
PACKET = b'\xf8\xff\xfe'
FRAME = base64.b64encode(PACKET).decode()


def anchor(w, ordinal, timestamp, *, framed=True, source=True):
    path = f'raw-live/owner/cid/0/0/{"a"*32}/{ordinal}/{timestamp}.bin'
    manifest = path.replace('raw-live/', 'audio-outbox/')
    media = dict(bucket=w.bucket.name, path=path, generation='7', sha256='a' * 64)
    frame = dict(
        sequence=ordinal,
        start=timestamp,
        samples=320,
        gap_before=False,
        source=dict(capture_root=ROOT, clock_epoch=1, source_frame=ordinal),
    )
    if not source:
        del frame['source']
    capture = dict(sample_rate=16000)
    if framed:
        capture['frame_schema'] = gaps.FRAME_SCHEMA
    payload = json.dumps(dict(schema=gaps.SCHEMA, media=media, capture=capture, frames=[frame])).encode()
    blob = w.bucket.blob(manifest)
    blob.upload_from_string(payload, if_generation_match=0)
    receipt = dict(
        **media,
        conversation_id='cid',
        sample_rate=16000,
        samples=320,
        start=timestamp,
        manifest_path=manifest,
        manifest_generation='17',
        manifest_sha256=hashlib.sha256(payload).hexdigest(),
    )
    w.db.rows[gaps.route_ref(w.db, 'owner', path).path] = dict(
        path=path, conversation_id='cid', bucket=w.bucket.name, published_for='cid', receipt=receipt
    )
    return dict(path=path, generation='7')


@pytest.fixture
def world(monkeypatch):
    app = FastAPI()
    app.include_router(api.router)
    app.dependency_overrides[api.auth.get_current_user_uid] = lambda: 'owner'
    user = dict(private_cloud_sync_enabled=True, data_protection_level='standard')
    db = StrictFirestore(
        {CID: dict(status='in_progress', private_cloud_sync_enabled=True), CID[:2]: user}, require_begun=True
    )
    bucket, private = Bucket(), Bucket()
    bucket.name = 'omi-audio-canonical-uc1'
    private.client = SimpleNamespace(bucket=lambda name: bucket if name == bucket.name else private)
    monkeypatch.setenv('BUCKET_AUDIO_CANONICAL_REGIONAL', bucket.name)
    monkeypatch.setenv('AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED', 'true')
    for mod in (gaps, jobs, go_session_audio):
        monkeypatch.setattr(mod, 'get_firestore_client', lambda: db)
    monkeypatch.setattr(storage, '_get_storage_client', lambda: private.client)
    monkeypatch.setattr(storage, 'audio_purge_gate', Mock(return_value=nullcontext()))
    monkeypatch.setattr(gaps.legal_holds, 'external_write_fence', lambda *a, **kw: nullcontext())
    monkeypatch.setattr(gaps, 'assert_batch_write_allowed', Mock(return_value=42))
    monkeypatch.setattr(gaps.users, 'db', db)
    monkeypatch.setattr(api.omi_flags, 'resolve', Mock(return_value=SimpleNamespace(enabled=True)))
    monkeypatch.setattr(api.redis_db, 'check_rate_limit', Mock(return_value=(True, 1, 0)))
    w = SimpleNamespace(db=db, bucket=bucket, client=TestClient(app), app=app)
    w.body = dict(
        conversation_id='cid',
        recording_session_id='session',
        capture_root=ROOT,
        clock_epoch=1,
        first_frame=10,
        attempt=0,
        frames=[FRAME] * 3,
        before_receipt=dict(**anchor(w, 9, 3599.96), end_ts=3599.98, end_frame=10),
        after_receipt=dict(**anchor(w, 100, 3601.78), start_ts=3601.78, start_frame=100),
    )
    w.post = lambda **kw: w.client.post(URL, json={**w.body, **kw})
    w.objects = lambda: [b for b in bucket.list_blobs('') if '/gap-' in b.name]
    w.jobs = lambda: [p[1] for p in db.rows if p[0] == jobs.SESSION_AUDIO_COLLECTION]
    yield w
    assert all('pending_for' not in row for row in db.rows.values())


@pytest.mark.parametrize(
    'gate,status',
    [
        ('auth', 401),
        ('flag', 403),
        ('cloud', 403),
        ('privacy', 403),
        ('minute', 429),
        ('daily', 429),
        ('redis', 503),
        ('attempt', 429),
    ],
)
def test_before_lookup(world, monkeypatch, gate, status):
    lookup = Mock(side_effect=AssertionError)
    monkeypatch.setattr(gaps, '_published', lookup)
    if gate == 'auth':
        world.app.dependency_overrides.clear()
    if gate == 'flag':
        api.omi_flags.resolve.return_value = None
    if gate == 'cloud':
        world.db.rows[CID[:2]]['private_cloud_sync_enabled'] = False
    if gate == 'privacy':
        gaps.assert_batch_write_allowed.side_effect = gaps.BatchPrivacyBlocked()
    if gate == 'minute':
        api.redis_db.check_rate_limit.return_value = (False, 0, 40)
    if gate == 'daily':
        api.redis_db.check_rate_limit.side_effect = [(True, 1, 0), (False, 0, 40)]
    if gate == 'redis':
        api.redis_db.check_rate_limit.side_effect = TimeoutError
    assert world.post(attempt=3 if gate == 'attempt' else 0).status_code == status
    if gate == 'daily':
        api.redis_db.check_rate_limit.assert_called_with('owner', 'journal_gaps:day', 500, 86400)
    lookup.assert_not_called()
    assert not world.objects() and not world.jobs()


@pytest.mark.parametrize('change', ['missing', 'absent', 'private', 'generation', 'unpublished', 'time', 'ordinal'])
def test_neighbours(world, change):
    edge = world.body['before_receipt']
    key = gaps.route_ref(world.db, 'owner', edge['path']).path
    if change == 'missing':
        del world.body['after_receipt']
    if change == 'absent':
        del world.db.rows[key]
    if change == 'private':
        world.db.rows[key]['bucket'] = 'private'
    if change == 'generation':
        edge['generation'] = '8'
    if change == 'unpublished':
        del world.db.rows[key]['published_for']
    if change == 'time':
        edge['end_ts'] -= 2
    if change == 'ordinal':
        edge['end_frame'] += 1
    response = world.post()
    assert response.status_code in (409, 422)
    if change == 'private':
        assert response.json()['detail'] == 'private_bucket_unsupported'
    assert not world.objects()


@pytest.mark.parametrize('change, status', [('unframed', 200), ('missing_source', 422), ('unreadable', 409)])
def test_unframed_listen_neighbour(world, change, status):
    edge = anchor(world, 8, 3599.94, framed=False, source=change != 'missing_source')
    world.body['before_receipt'] = dict(**edge, end_ts=3599.96, end_frame=9)
    if change == 'unreadable':
        world.bucket.blob(edge['path'].replace('raw-live/', 'audio-outbox/')).data = b'corrupt'
    assert world.post().status_code == status
    if status != 200:
        assert not world.objects() and not world.jobs()


def test_gap_proves_canonical_wal_packets(world):
    receipt = world.post().json()['receipt']
    media = world.bucket.blob(receipt['path'])
    manifest = world.bucket.blob(receipt['manifest_path'])
    manifest.metageneration = 1
    budget = record_wal_sample.ArtifactReadBudget(time.monotonic() + 10, manifest.size, 1)
    packets = record_wal_sample._manifest(
        world.bucket, 'owner', 'cid', media, manifest, budget, strict_s1=True, receipt=receipt
    )
    assert [packet.source for packet in packets] == [(ROOT, 1, i) for i in range(10, 13)]
    assert all(packet.digest == hashlib.sha256(PACKET).hexdigest() for packet in packets)


def test_event_and_piece_edges(world):
    event = world.post().json()
    assert set(event) == {'type', 'recording_session_id', 'channel', 'capture_root', 'frames', 'receipt'}
    assert (event['type'], event['recording_session_id'], event['channel']) == ('audio_custody', 'session', '0')
    root = event['capture_root']
    assert len(root) == 32 and int(root, 16)
    receipt = event['receipt']
    assert set(receipt) == set(gaps.AudioReceipt.__dataclass_fields__)
    assert receipt['bucket'] == world.bucket.name and receipt['conversation_id'] == 'cid'
    assert receipt['generation'] == receipt['manifest_generation'] == '17'
    assert receipt['samples'] == 960 and receipt['sample_rate'] == 16000 and receipt['pcm_sha256'] is None
    assert receipt['start'] == world.body['before_receipt']['end_ts']
    assert receipt['path'] == f'raw-live/owner/cid/0/0/{root}/gap-10/{receipt["sha256"]}.bin'
    assert receipt['manifest_path'] == receipt['path'].replace('raw-live/', 'audio-outbox/')
    blob = world.bucket.blob(receipt['path'])
    assert blob.metadata['codec'] == 'opus' and blob.metadata['format'] == raw_audio.WAL_FORMAT
    assert list(raw_audio.wal_packets(blob.data)) == [PACKET] * 3
    assert len(raw_audio.decode_capture(blob.data, blob.metadata)) == 960 * 2
    assert hashlib.sha256(blob.data).hexdigest() == receipt['sha256']
    rows, rate = gaps.receipt_frames(world.bucket, 'owner', receipt)
    assert rate == 16000 and event['frames'] == rows
    for i, row in enumerate(rows):
        assert row == dict(
            sequence=i,
            byte_offset=i * 7,
            bytes=7,
            start=3599.98 + i * 0.02,
            samples=320,
            gap_before=False,
            sha256=hashlib.sha256(PACKET).hexdigest(),
            source=dict(capture_root=ROOT, clock_epoch=1, source_frame=10 + i),
        )
    assert gaps.assert_batch_write_allowed.call_args.kwargs['expected_generation'] == 42
    second = world.post(first_frame=13).json()['receipt']
    assert second['start'] == receipt['start'] + 0.06 and second['path'] != receipt['path']
    assert not world.jobs()
    assert world.db.rows[CID] == dict(status='in_progress', private_cloud_sync_enabled=True)


@pytest.mark.parametrize('seconds,status', [(0.5, 200), (1, 200), (1.01, 422)])
def test_overlap(world, seconds, status):
    ts = 3599.98 + 0.06 - seconds
    world.body['after_receipt'] = dict(**anchor(world, 100, ts), start_ts=ts, start_frame=100)
    count = gaps.OVERLAPS._value.get()
    assert world.post().status_code == status
    assert gaps.OVERLAPS._value.get() == count + (status == 200)


@pytest.mark.parametrize('conflicting', [False, True])
def test_two_phones_retry_after_close_and_recut_across_hour(world, monkeypatch, conflicting):
    publish = gaps._publish
    replies = []

    def racing(*args):
        if not replies:
            replies.append(None)
            other = world.post(attempt=1, frames=['+AE='] if conflicting else [FRAME] * 3)
            assert other.status_code == (409 if conflicting else 200)
            replies[0] = other.json()
        publish(*args)

    monkeypatch.setattr(gaps, '_publish', racing)
    result = world.post().json()
    assert replies == [{'detail': 'frame_conflict'} if conflicting else result]
    assert len(world.objects()) == 2 and not world.jobs()
    assert len([row for row in world.db.rows.values() if '/gap-' in row.get('path', '')]) == 1
    world.db.rows[CID]['status'] = 'completed'
    assert world.post().json() == result
    assert world.post(first_frame=11, frames=[FRAME]).json() == result
    assert world.post(first_frame=11, frames=['+AE=']).json() == {'detail': 'frame_conflict'}
    assert world.post(first_frame=13).json() == {'status': 'closed'}
    assert len(world.objects()) == 2


@pytest.mark.parametrize('change', ['bytes', 'partial', 'start', 'unindexed', 'source'])
def test_overlapping_piece_never_writes(world, change):
    receipt = world.post().json()['receipt']
    request = dict(first_frame=11, frames=['+AE='])
    if change == 'partial':
        request = dict(first_frame=12, frames=[FRAME, FRAME])
    if change == 'start':
        # Same deterministic media path, but an edge within the neighbour tolerance has shifted.
        request = dict(before_receipt={**world.body['before_receipt'], 'end_ts': 3599.9805})
    if change == 'unindexed':
        world.bucket.blob(receipt['path']).metadata = {}
        assert world.post(first_frame=11, frames=[FRAME]).json()['receipt'] == receipt
    if change == 'source':
        # The index claims this ordinal, but the pinned table binds a different epoch.
        request = dict(first_frame=11, frames=[FRAME])
        blob = world.bucket.blob(receipt['manifest_path'])
        manifest = json.loads(blob.data)
        manifest['frames'][1]['source']['clock_epoch'] += 1
        blob.data = json.dumps(manifest).encode()
        ref = gaps.route_ref(world.db, 'owner', receipt['path'])
        world.db.rows[ref.path]['receipt']['manifest_sha256'] = hashlib.sha256(blob.data).hexdigest()
    before = world.db.rows.copy()
    response = world.post(**request)
    assert response.status_code == 409 and response.json()['detail'] == 'frame_conflict'
    assert world.db.rows == before and len(world.objects()) == 2 and not world.jobs()


@pytest.mark.parametrize(
    'reason', ['tombstone', 'closed', 'deleted', 'consent', 'generation', 'lost', 'republished', 'gate_busy']
)
def test_publish_race(world, monkeypatch, reason):
    publish = gaps._publish

    def racing(*args):
        if reason == 'tombstone':
            world.db.rows[('users', 'owner', gaps.conversation_tombstones.COLLECTION, 'cid')] = {}
        elif reason == 'closed':
            world.db.rows[CID]['server_batch_audio_closed'] = True
        elif reason == 'deleted':
            world.db.rows[CID]['deleted'] = True
        elif reason == 'consent':
            world.db.rows[CID[:2]]['private_cloud_sync_enabled'] = False
        elif reason == 'generation':
            gaps.assert_batch_write_allowed.side_effect = gaps.BatchPrivacyBlocked()
        elif reason in ('republished', 'gate_busy'):

            def enter_gate(uid):
                if reason == 'gate_busy':
                    raise api.DestructiveOperationInProgress()
                # The other phone gets fresh authorization and commits after the first route read.
                publish(*args)
                return nullcontext()

            storage.audio_purge_gate.side_effect = enter_gate
            raise gaps.BatchPrivacyBlocked()
        publish(*args)
        raise TimeoutError

    monkeypatch.setattr(gaps, '_publish', racing)
    response = world.post()
    if reason in ('republished', 'gate_busy'):
        storage.audio_purge_gate.assert_called_once_with('owner')
        assert response.status_code == 403 and len(world.objects()) == 2
        if reason == 'gate_busy':
            assert len(world.jobs()) == 1
            return
        assert world.post().status_code == 200
    elif reason == 'lost':
        assert response.status_code == 200 and len(world.objects()) == 2
    else:
        assert response.status_code in (403, 409) and not world.objects()
        assert not any('/gap-' in row.get('path', '') for row in world.db.rows.values())
    assert not world.jobs()


def crash(world, monkeypatch):
    class Crash(BaseException):
        pass

    with monkeypatch.context() as patch:
        patch.setattr(gaps, '_publish', Mock(side_effect=Crash))
        with pytest.raises(Crash):
            gaps.accept('owner', gaps.Gap(**world.body))
    assert len(world.objects()) == 2
    for blob in world.bucket.list_blobs(''):
        blob.metageneration = 1
    return world.jobs()[0]


@pytest.mark.parametrize('mode', ['retry', 'kept', 'wiped', 'prefix', 'refused', 'corrupt'])
def test_crash_recovery(world, monkeypatch, mode):
    job = crash(world, monkeypatch)
    if mode == 'prefix':
        monkeypatch.setattr(raw_live_route_writes, 'delete_conversation_routes', Mock())
        monkeypatch.setattr(storage, 'uses_real_gcs_bucket', lambda b: b is world.bucket)
        storage.delete_conversation_audio_files('owner', 'cid')
        assert not world.objects()
        return
    if mode == 'refused':
        world.objects()[1].data = None
        monkeypatch.setattr(gaps, '_publish', Mock(side_effect=gaps.Closed))
        assert world.post().status_code == 409
        assert len(world.objects()) == 1 and world.objects()[0].name.startswith('raw-live/')
        return
    if mode == 'corrupt':
        world.objects()[0].stored_metadata['sha256'] = 'bad'
        assert world.post().status_code == 409
        return
    if mode == 'retry':
        assert world.post().status_code == 200
    if mode == 'wiped':
        del world.db.rows[CID]
        del world.db.rows[CID[:2]]
    if mode == 'kept':
        kept = world.post(first_frame=20).json()['receipt']
        world.db.rows[CID]['sync_merged_into'] = 'survivor'
    jobs.run(job, 0, erase=go_session_audio.erase_saved_audio)
    assert len(world.objects()) == (2 if mode in ('retry', 'kept') else 0)
    if mode == 'kept':
        assert world.bucket.get_blob(kept['path']) and world.bucket.get_blob(kept['manifest_path'])


@pytest.mark.parametrize(
    'args',
    [
        dict(frames=['!']),
        dict(frames=['BA==']),
        dict(frames=['AA==']),
        dict(first_frame=9),
        dict(first_frame=99),
        dict(frames=[FRAME] * 3001),
        dict(first_frame=True),
        dict(extra=1),
        dict(frames=[base64.b64encode(b'\xf8' * 1275).decode()] * 1300),
    ],
)
def test_invalid(world, args):
    if len(args.get('frames', [])) == 1300:
        world.body['after_receipt'] = dict(**anchor(world, 2000, 3650), start_ts=3650, start_frame=2000)
    assert world.post(**args).status_code == 422
    assert not world.objects()


def test_enhanced_and_manifest_limit(world, monkeypatch):
    world.db.rows[CID[:2]]['data_protection_level'] = 'enhanced'
    monkeypatch.setattr(gaps.encryption, 'derive_key', lambda uid: bytes(32))
    with monkeypatch.context() as patch:
        patch.setattr(gaps, 'MAX_MANIFEST_BYTES', 10)
        assert world.post().status_code == 422
        assert not world.objects()
    result = world.post().json()
    assert all(
        b.name.endswith('.bin.enc') and b.data != gaps.encryption.decrypt_audio_file(b.data, 'owner')
        for b in world.objects()
    )
    assert world.post().json() == result
