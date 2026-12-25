"""Replay a late mobile journal through the normal recording coordinator."""

from datetime import timedelta
from functools import partial

import pytest
from tests.unit.test_record_retry_audio import bucket as bucket

from config import listen_reconnect
from database import mobile_late_admission as late, mobile_late_metrics
from tests.unit.test_record_retry_partial import (
    CID,
    END,
    JOB,
    PROOF,
    REQ as BASE,
    ROW,
    SESSION,
    START,
    UID,
    USER,
    store as store,
)
from utils.batch_pipeline import record_retry_partial as retry

REQ = {**BASE, 'device_id': 'ios_aaaaaaaa'}


@pytest.fixture(params=['empty_closed', 'pending_wals'])
def closed(store, monkeypatch, request):
    monkeypatch.setenv('MOBILE_LATE_UPLOAD_ENABLED', 'true')
    rows = store.client.rows
    row = rows[ROW]
    producer = row[listen_reconnect.FIELD]
    producer.update(phase='ended', drained=True, deadline_at=END)
    row.update(
        client_device_id=REQ["device_id"],
        record_audio_closed=True,
        server_batch_audio_closed=True,
        mobile_batch_wait_until=END + timedelta(hours=1),
    )
    session = rows[SESSION]
    session.update(schema_version=1, lifecycle_version=1, lifecycle_sequence=3)
    session['mobile_late_upload'] = dict(
        version=1,
        reason=request.param,
        file_count=1,
        conversation_id=CID,
        privacy_generation=0,
        batch_engine_epoch=0,
        sequence=3,
        client_device_id='ios_aaaaaaaa',
        client_platform='ios',
        source='omi',
        language='en',
        producer_token='old',
        started_at=START,
        finished_at=END,
        marked_at=END + timedelta(hours=1),
    )
    if request.param == 'empty_closed':
        session.update(lifecycle_phase='discarded')
        del rows[ROW]
    else:
        session['capture_end'] = {'pending_wals': 1}
    return store


def test_only_one_coordinator(closed, monkeypatch):
    seen = []
    monkeypatch.setattr(mobile_late_metrics, 'observe', seen.append)
    rows = closed.client.rows
    c = late.prepare(closed, **REQ)
    assert c and retry.check_authority(closed, c)
    assert not late.prepare(closed, **REQ)
    assert JOB not in rows
    assert retry.commit(closed, c, **PROOF)
    assert rows[ROW]['status'] == 'completed'
    assert rows[JOB]['partial_coordinator']
    assert not late.prepare(closed, **REQ)
    assert not retry.check_authority(closed, c)
    assert rows[SESSION]['lifecycle_phase'] == 'completed'
    assert not retry.commit(closed, c, **PROOF)
    assert seen == ['coordinator_registered']


@pytest.mark.parametrize(
    'change', ['account', 'deleted', 'device', 'session', 'job', 'source', 'disabled', 'consent', 'lease']
)
def test_fence_wins_before_commit(closed, monkeypatch, change):
    seen = []
    monkeypatch.setattr(mobile_late_metrics, 'observe', seen.append)
    rows = closed.client.rows
    c = late.prepare(closed, **REQ)
    assert c
    if change == 'account':
        rows['account_deletions', UID] = {'status': 'pending'}
    elif change == 'deleted':
        rows[(*USER, 'deleted_conversations', CID)] = {'deleted': True}
    elif change == 'device':
        rows[SESSION]['mobile_late_upload']['client_device_id'] = 'another'
    elif change == 'session':
        rows[SESSION]['conversation_id'] = 'another'
    elif change == 'source':
        rows[ROW] = {'deleted': True}
    elif change == 'job':
        rows[JOB] = {'state': 'claimed'}
    elif change == 'disabled':
        monkeypatch.delenv('MOBILE_LATE_UPLOAD_ENABLED')
    elif change == 'consent':
        rows[USER]['private_cloud_sync_enabled'] = False
    else:
        rows[SESSION]['listen_producer_token'] = 'new'
    assert not retry.check_authority(closed, c)
    assert not retry.commit(closed, c, **PROOF)
    assert rows.get(ROW, {}).get('status') != 'completed'
    assert not rows.get(JOB, {}).get('partial_coordinator')
    assert not seen


@pytest.mark.parametrize(
    'patch', [{'device_id': 'other'}, {'cid': 'another'}, {'session_id': 'another'}, {'audio_end': END.timestamp() + 1}]
)
def test_bad_binding(closed, patch):
    assert not late.prepare(closed, **(REQ | patch))


def test_no_historical_grant(closed):
    del closed.client.rows[SESSION]['mobile_late_upload']
    assert not late.prepare(closed, **REQ)


@pytest.mark.asyncio
@pytest.mark.parametrize('projected', [True, False])
@pytest.mark.parametrize(
    'mode',
    [
        'accepted',
        'disabled',
        'account_deleted',
        'conversation_deleted',
        'no_original',
        'unlinked',
        'unfunded',
        'claimed',
    ],
)
async def test_late_upload_pipeline(closed, bucket, tmp_path, monkeypatch, mode, projected):
    from utils.sync.fsr_metadata import PROVENANCE_FIELDS
    from types import SimpleNamespace
    from pathlib import Path
    from tests.unit import test_record_retry_audio as fixture
    from utils.batch_pipeline import live_upload
    from utils.other import storage
    from utils.sync.content_id import compute_sync_content_id

    monkeypatch.setattr(fixture, 'UID', UID)
    monkeypatch.setattr(fixture, 'CID', CID)
    monkeypatch.setattr(live_upload, 'FirestoreStore', lambda *_: closed)
    monkeypatch.setattr(live_upload, 'gap_fill_enabled', lambda _: False)
    monkeypatch.delenv('SYNC_RECORD_RETRY_PARTIAL_KEY', raising=False)
    rows = closed.client.rows
    if ROW in rows:
        rows[ROW]['closed_batch_lease_review_at'] = END + timedelta(hours=1)
    if mode == 'disabled':
        monkeypatch.delenv('MOBILE_LATE_UPLOAD_ENABLED')
    paths = [fixture.wal(tmp_path, second=f'{START.timestamp()+5:.6f}')]
    original = Path(paths[0]).read_bytes()
    content = compute_sync_content_id(UID, paths)

    async def archive(*, verified_cid=None):
        if mode != 'no_original':
            if mode == 'unlinked':
                # An earlier attempt archived the same generation without a link.
                storage.archive_mobile_batch_raw_files(UID, paths)
            storage.archive_mobile_batch_raw_files(UID, paths, {'conversation_id': verified_cid})
        if mode == 'account_deleted':
            rows['account_deletions', UID] = {'status': 'pending'}
        if mode == 'conversation_deleted':
            rows[(*USER, 'deleted_conversations', CID)] = {'deleted': True}
            rows.pop(ROW, None)

    async def post():
        snapshot = {k: v for k, v in rows.get(ROW, {}).items() if k in PROVENANCE_FIELDS} if projected else None
        return await live_upload.registered_record_response(
            uid=UID,
            conversation_id=CID if projected else None,
            recording_session_id=SESSION[-1],
            content_id=content,
            paths=paths,
            source='omi',
            client_device_id=REQ['device_id'],
            loaded_conversation=snapshot if (snapshot or {}).get('record_lane_owner') else None,
            audio_end_seconds=END.timestamp(),
            before_coverage=archive,
            late_funded=mode != 'unfunded',
            rollover_skip='skip_routing' if mode == 'claimed' else None,
            policy=SimpleNamespace(live_admission_enabled=True, live_record_enabled=True),
        )

    from starlette.responses import Response

    reply = await post()
    assert isinstance(reply, Response)
    assert Path(paths[0]).read_bytes() == original
    if mode != 'accepted':
        assert reply.status_code in (409, 503)
        assert JOB not in rows and not bucket.chunks()
        return
    assert reply.status_code == 503 and reply.headers['X-Omi-Record-Retry'] == 'missing-jobs-v1'
    assert rows[JOB]['partial_coordinator'] and len(bucket.chunks()) == 1
    before = rows[JOB].copy()
    await post()
    assert rows[JOB] == before and len(bucket.chunks()) == 1

    from database.audio_purge import delete_linked_originals

    def versions(*, prefix, versions):
        assert versions
        for name in list(bucket.objects):
            if name.startswith(prefix):
                blob = bucket.blob(name)
                blob.reload()
                blob.delete = lambda path=name: bucket.objects.pop(path)
                yield blob

    monkeypatch.setattr(bucket, 'list_blobs', versions, raising=False)
    erase = partial(delete_linked_originals, bucket, UID, upload_users=lambda _path: set(), real_gcs=False)
    erase(['different'], holder=lambda _cid: None)
    assert any(name.startswith('raw-mobile-batch/') for name in bucket.objects)
    erase([CID], holder=lambda _cid: None)
    assert not any(name.startswith('raw-mobile-batch/') for name in bucket.objects)


@pytest.mark.parametrize('change', ['subset', 'moved', 'file_count', 'bundle'])
def test_partial_or_moved_bundle_never_claims(closed, change):
    s = closed.client.rows[SESSION]
    if s['lifecycle_phase'] == 'discarded':
        assert late.prepare(closed, **REQ, file_ids=('a' * 64, 'b' * 64)) is None
        return
    s['capture_end']['pending_wals'] = 2
    s['mobile_late_upload']['file_count'] = 2
    files = ('a' * 64, 'c' * 64)
    if change == 'subset':
        assert late.prepare(closed, **REQ) is None
        assert 'mobile_late_claim' not in s
        return
    c = late.prepare(closed, **REQ, file_ids=files)
    assert c and retry.check_authority(closed, c)
    if change == 'moved':
        s['capture_end']['pending_wals'] = 1
    elif change == 'file_count':
        s['mobile_late_upload']['file_count'] = True
    else:
        closed.client.rows[SESSION]['mobile_late_claim']['content_id'] = 'f' * 64
    assert not retry.commit(closed, c, **PROOF)
    assert JOB not in closed.client.rows
