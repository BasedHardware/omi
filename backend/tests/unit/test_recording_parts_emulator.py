"""Local Firestore, encrypted local objects and the uploaded batch journal container."""

from datetime import datetime, timezone
import os
import struct
from uuid import uuid4

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest

from database import _client, audio_purge
from database.batch_pipeline_store import FirestoreStore
from utils.batch_pipeline import recording_parts as parts, go_session
from utils.other import recording_part_storage, storage
from utils.other.local_storage import LocalBucket
from utils.stt import local_vad
from utils.sync.content_id import compute_sync_content_id

pytestmark = pytest.mark.skipif(
    not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith('127.0.0.1:'), reason='requires loopback emulator'
)


@pytest.fixture
def upload(tmp_path, monkeypatch):
    monkeypatch.setenv('ENCRYPTION_SECRET', 'synthetic-custody-secret')
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    uid = 'journal-' + uuid4().hex
    client = firestore.Client(project='demo-custody-' + uuid4().hex[:10], credentials=AnonymousCredentials())
    store = FirestoreStore('batch_pipeline_dev', firestore_client=client)
    user = client.collection('users').document(uid)
    user.set({'private_cloud_sync_enabled': True})
    bucket = LocalBucket(tmp_path, 'private')
    monkeypatch.setattr(_client, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(storage, 'get_private_cloud_sync_bucket', lambda: bucket)
    monkeypatch.setattr(
        storage.users_db,
        'get_user_private_cloud_sync_enabled',
        lambda uid: user.get().to_dict()['private_cloud_sync_enabled'],
    )
    monkeypatch.setattr(storage.conversation_tombstones, 'is_deleted', lambda uid, cid: False)
    monkeypatch.setattr(
        local_vad, 'offline_pcm_speech_segments', lambda pcm: [dict(start=0, end=0.01)] if any(pcm) else []
    )
    start = 1700000000
    for i in range(3):
        user.collection('conversations').document(str(i)).set(
            dict(
                started_at=datetime.fromtimestamp(start + i * 0.01, timezone.utc),
                finished_at=datetime.fromtimestamp(start + (i + 1) * 0.01, timezone.utc),
                created_at=datetime.fromtimestamp(start, timezone.utc),
                record_lane_owner='batch_live_v1',
                source='omi',
                client_device_id='phone',
                private_cloud_sync_enabled=True,
                record_audio_closed=True,
                external_data=dict(recording_origin_id='origin'),
            )
        )

    def plan(owner, offer):
        assert owner == uid
        return dict(
            version=1,
            transcribe=False,
            cuts=[dict(id=str(i), first=i, limit=i + 1) for i in range(3)],
            parts=['silent' if p['silent'] else 'original_stored' for p in offer.get('readback', [])],
        )

    monkeypatch.setattr(go_session, 'recording_offer', plan)

    def post(samples=(1, 2, 3), ahead=0):
        path = tmp_path / f'audio_omimobilebatch_pcm16_16000_1_fs160_{start}.bin'
        path.write_bytes(b''.join(struct.pack('<I', 320) + struct.pack('<h', x) * 160 for x in samples))
        paths = [str(path)]
        return parts.take(
            store,
            uid,
            '0',
            'origin',
            'omi',
            'phone',
            (start + 2 + ahead, start + 2),
            compute_sync_content_id(uid, paths),
            paths,
        )[0]

    return uid, user, bucket, post


def test_journal_replay_and_conversation_delete(upload):
    uid, _, bucket, post = upload
    receipt = post()
    assert post() == receipt == parts.status(uid, receipt['job_id'])
    assert len(list(bucket.list_blobs())) == 3
    audio_purge.delete_linked_originals(bucket, uid, '1', real_gcs=False, keep_shared=True)
    assert {b.metadata['conversation_id'] for b in bucket.list_blobs()} == {'0', '2'}
    assert parts.cancel(uid, receipt['job_id'])['erasure'] == 'complete'
    assert not list(bucket.list_blobs())


@pytest.mark.parametrize('sounds,stored', [((0, 0, 0), 0), ((1, 0, 2), 2)])
def test_silence(upload, sounds, stored):
    _, _, bucket, post = upload
    receipt = post(sounds)
    assert receipt['reason_code'] == 'silent'
    assert len(list(bucket.list_blobs())) == stored


@pytest.mark.parametrize('case', ['off', 'write_off', 'deleted', 'missing_end', 'crash'])
def test_refusal(upload, case, monkeypatch):
    _, user, bucket, post = upload
    if case == 'off':
        user.update({'private_cloud_sync_enabled': False})
    elif case == 'write_off':
        monkeypatch.setattr(storage.users_db, 'get_user_private_cloud_sync_enabled', lambda uid: False)
    elif case == 'crash':

        def crash(*args):
            raise OSError('lost readback')

        monkeypatch.setattr(recording_part_storage, 'read_recording_part', crash)
    else:
        marker = dict(
            deleted_at=datetime.now(timezone.utc), started_at=datetime.fromtimestamp(1700000000, timezone.utc)
        )
        if case == 'deleted':
            marker.update(finished_at=datetime.fromtimestamp(1700000001, timezone.utc))
        user.collection('deleted_conversations').document('other').set(marker)
    with pytest.raises(Exception):
        post()
    jobs = list(user.collection(parts.COLLECTION).stream())
    assert all(j.to_dict()['state'] == 'pending' for j in jobs)
    objects = list(bucket.list_blobs())
    if case == 'crash':
        assert objects[0].name == jobs[0].to_dict()['parts'][0]['path']
    else:
        assert not objects


def test_gated_expiry(upload, monkeypatch):
    from datetime import timedelta
    from config import conversations_v3
    from database import legal_holds

    uid, user, bucket, post = upload
    monkeypatch.setattr(parts, 'coverage', lambda *a: [])
    handle = post()['job_id']
    client = user._client
    ref = user.collection(parts.COLLECTION).document(handle)
    now = datetime.now(timezone.utc)
    ref.update({'review_at': now, 'proof': {str(i): now - timedelta(days=8) for i in range(3)}})
    monkeypatch.setenv('SYNC_PART_CUSTODY', 'true')
    monkeypatch.setattr(parts, 'coverage', lambda *a: [])
    monkeypatch.setattr(conversations_v3, 'released_audio_purge_paused', lambda: True)
    parts.sweep(client, now)
    assert len(list(bucket.list_blobs())) == 3
    monkeypatch.setattr(conversations_v3, 'released_audio_purge_paused', lambda: False)
    legal_holds.place_legal_hold(uid, issuer='admin', firestore_client=client)
    parts.sweep(client, now)
    assert len(list(bucket.list_blobs())) == 3
    assert ref.get().to_dict()['review_at'] == now + timedelta(hours=1)
    ref.update({'review_at': now})
    legal_holds.place_legal_hold(uid, issuer='admin', active=False, firestore_client=client)
    parts.sweep(client, now)
    assert not list(bucket.list_blobs())


def test_durable_budget(upload):
    uid, user, _, post = upload
    client = user._client
    job = post()['job_id']
    ref = client.collection('recording_part_budget').document('catchup')
    ref.set(dict(date=datetime.now(timezone.utc).date().isoformat(), daily=1990, total=9000))
    assert not parts.reserve(client, uid, job, 11)
    ref.update(dict(daily=0, total=9990))
    assert not parts.reserve(client, uid, job, 11)
    ref.update(dict(total=0))
    assert parts.reserve(client, uid, job, 11)
    assert not parts.reserve(client, uid, job, 11)
    assert ref.get().to_dict()['total'] == 11


@pytest.mark.parametrize('ahead', [-0.3, 0.4])
def test_frame_times_use_server_clock(upload, ahead, monkeypatch):
    _, user, _, post = upload
    start = 1700000000 - ahead
    boundaries = [start + offset for offset in (0.002, 0.011, 0.019, 0.028)]
    for i in range(3):
        user.collection('conversations').document(str(i)).update(
            dict(
                started_at=datetime.fromtimestamp(boundaries[i], timezone.utc),
                finished_at=datetime.fromtimestamp(boundaries[i + 1], timezone.utc),
            )
        )
    plan = go_session.recording_offer

    def check(owner, offer):
        assert offer['edges'] == pytest.approx([start + i * 0.01 for i in range(4)], abs=1e-6)
        return plan(owner, offer)

    monkeypatch.setattr(go_session, 'recording_offer', check)
    receipt = post(ahead=ahead)
    row = user.collection(parts.COLLECTION).document(receipt['job_id']).get().to_dict()
    assert [part['start'] for part in row['parts']] == pytest.approx([start + i * 0.01 for i in range(3)], abs=1e-6)


@pytest.mark.parametrize('change', ['before_write', 'before_commit', 'bounds', 'delete'])
def test_changed_overlap_withdraws_pending_parts(upload, monkeypatch, change):
    uid, user, bucket, post = upload
    rows = user.collection('conversations')
    plan = go_session.recording_offer

    def race(owner, offer):
        if ('readback' in offer) == (change != 'before_write'):
            row = rows.document('0')
            if change == 'bounds':
                row.update({'started_at': datetime.fromtimestamp(1700000000.001, timezone.utc)})
            elif change == 'delete':
                row.update({'deleted': True})
            else:
                rows.document('new').set(dict(row.get().to_dict(), client_device_id='another'))
        return plan(owner, offer)

    monkeypatch.setattr(go_session, 'recording_offer', race)
    with pytest.raises((ValueError, RuntimeError)):
        post()
    assert not list(bucket.list_blobs())
    jobs = list(user.collection(parts.COLLECTION).stream())
    assert len(jobs) == (0 if change == 'before_write' else 1)
    for job in jobs:
        assert job.to_dict()['state'] == 'cancelled'
        assert parts.status(uid, job.id) is None


@pytest.mark.parametrize('ahead', [-1.01, 1.01])
def test_untrusted_clock_never_stages(upload, ahead):
    _, user, bucket, post = upload
    with pytest.raises(ValueError, match='untrusted clock'):
        post(ahead=ahead)
    assert not list(user.collection(parts.COLLECTION).stream())
    assert not list(bucket.list_blobs())


def test_poison_row_does_not_stall_expiry(upload, monkeypatch):
    from datetime import timedelta
    from config import conversations_v3

    uid, user, bucket, post = upload
    monkeypatch.setattr(parts, 'coverage', lambda *a: [])
    handle = post()['job_id']
    now = datetime.now(timezone.utc)
    jobs = user.collection(parts.COLLECTION)
    due = {'review_at': now, 'proof': {str(i): now - timedelta(days=8) for i in range(3)}}
    jobs.document(handle).update(due)
    poison = user._client.collection('users').document('0-first').collection(parts.COLLECTION).document(handle)
    row = jobs.document(handle).get().to_dict()
    for part in row['parts']:
        part['path'] = part['path'].replace(uid, '0-first')  # objects that are already gone
    poison.set(dict(row, review_at=now - timedelta(days=1)))

    def coverage(store, owner, part):
        if owner != uid:
            raise RuntimeError('unreadable manifest')
        return []

    monkeypatch.setattr(parts, 'coverage', coverage)
    monkeypatch.setenv('SYNC_PART_CUSTODY', 'true')
    monkeypatch.setattr(conversations_v3, 'released_audio_purge_paused', lambda: False)
    parts.sweep(user._client, now)
    assert not list(bucket.list_blobs())
    assert poison.get().to_dict()['review_at'] == now + timedelta(hours=1)
    assert not poison.get().to_dict().get('expired')

    monkeypatch.setattr(parts, 'coverage', lambda *a: [])
    parts.sweep(user._client, now + timedelta(hours=1))
    row = poison.get().to_dict()
    assert row['expired'] == ['0', '1', '2'] and not {'review_at', 'review_failures'} & row.keys()


def test_status_follows_a_merge_until_its_result_is_deleted(upload):
    uid, user, bucket, post = upload
    receipt = post()
    rows = user.collection('conversations')
    rows.document('0').set({'deleted': True, 'discarded': True, 'sync_merged_into': '1'})
    rows.document('1').update({'sync_merged_from': ['0'], 'started_at': rows.document('1').get().get('created_at')})
    assert parts.status(uid, receipt['job_id']) == receipt

    # A manual merge removes the rest. Its marks name the result.
    user.collection('conversations').document('m').set(
        dict(rows.document('1').get().to_dict(), external_data={'merge_metadata': {}}, sync_merged_from=['1', '2'])
    )
    marks = user.collection('deleted_conversations')
    for cid in '12':
        rows.document(cid).delete()
        marks.document(cid).set(dict(deleted_at=datetime.now(timezone.utc), kept_by_merge=True, sync_merged_into='m'))
    assert parts.status(uid, receipt['job_id']) == receipt

    rows.document('m').delete()
    marks.document('m').set(dict(deleted_at=datetime.now(timezone.utc), has_merged_sources=True))
    assert parts.status(uid, receipt['job_id']) is None
    assert len(list(bucket.list_blobs())) == 3  # status only reads
