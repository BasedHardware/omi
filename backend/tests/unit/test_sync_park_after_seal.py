"""Released native park clients send a session alone on every cut, even after reconnect."""

from datetime import datetime, timezone
from time import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from config.policy import BatchUnitPolicy
from routers import sync
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_batch_pipeline_scheduler import MemoryStore, MemoryTransaction
from tests.unit.test_sync_capture_time_skew import client, _default_skew  # noqa: F401
from utils.batch_pipeline import live_upload as live


@pytest.fixture
def park(client, monkeypatch):
    uid, cid, sid = 'synthetic-uid', 'record', 'session'
    seal = int(time()) - 7200
    row = dict(
        record_lane_owner=live.OWNER,
        status='completed',
        source='omi',
        client_device_id='ios_12345678',
        record_audio_closed=True,
        finished_at=datetime.fromtimestamp(seal - 1, timezone.utc),
        record_sealed_at=seal,
        private_cloud_sync_enabled=True,
    )
    store = MemoryStore()
    store.client = StrictFirestore(
        {
            ('users', uid, 'recording_sessions', sid): dict(uid=uid, recording_session_id=sid, conversation_id=cid),
            ('users', uid, 'conversations', cid): row,
        }
    )
    content, _ = live.record_identity(uid, cid)
    store.rows['intakes', 'bp_' + content] = {'segment_ids': ['unit']}
    store.rows['jobs', 'unit'] = dict(
        capture_at=seal - 30, duration_seconds=30, state='committed', owner_id=uid, conversation_id=cid
    )
    monkeypatch.setattr(live, 'FirestoreStore', lambda *_: store)
    policy = BatchUnitPolicy(batch_enabled=True, live_record_enabled=True, live_admission_enabled=True)
    monkeypatch.setattr(sync, 'resolve_batch_policy', lambda _: policy)
    monkeypatch.setattr(sync, 'ramp_admission_policy', lambda uid, candidate, **kwargs: candidate)
    monkeypatch.setattr(sync.custody_lease.lease, 'token_lease_mode', lambda: 'serve')
    monkeypatch.setattr(sync.custody_lease.lease, 'token_lease_serving', lambda _: True)
    append = sync.custody_lease.record_custody_append
    monkeypatch.setattr(append, 'get_firestore_client', lambda: store.client)
    monkeypatch.setattr(append, 'begin', Mock(return_value=True))
    finish = Mock()
    monkeypatch.setattr(append, 'finish', finish)
    archive = Mock(return_value=['stored'])
    monkeypatch.setattr(sync, 'archive_mobile_batch_raw_files', archive)
    mark = Mock()
    monkeypatch.setattr(sync.mobile_batch_guard, 'mark_archived', mark)
    admit = AsyncMock(return_value=sync.JSONResponse(status_code=202, content={'job_id': 'bp_new'}))
    monkeypatch.setattr(sync, 'accept_batch_upload', admit)
    coverage = AsyncMock(return_value=live._pending(live.RecordUploadWait.AUDIO_COVERAGE_UNPROVEN))
    monkeypatch.setattr(live, '_answer_registered_upload', coverage)

    def post(*offsets, **params):
        return client.post(
            '/v2/sync-local-files',
            params=dict(recording_session_id=sid, **params),
            headers={'x-app-platform': 'ios', 'x-device-id-hash': '12345678'},
            files=[
                (
                    'files',
                    (
                        f'audio_omibatchpark{i:032x}_opus_fs320_16000_1_fs320_{seal+offset}.bin',
                        bytes(32),
                        'application/octet-stream',
                    ),
                )
                for i, offset in enumerate(offsets)
            ],
        )

    return SimpleNamespace(
        post=post,
        admit=admit,
        coverage=coverage,
        archive=archive,
        finish=finish,
        mark=mark,
        seal=seal,
        row=store.client.rows['users', uid, 'conversations', cid],
        store=store,
    )


@pytest.mark.parametrize('offset', [1, 7100])
def test_separate_batch_has_no_live_append_and_keeps_deletion_source(park, offset):
    response = park.post(offset)
    assert response.status_code == 202, response.text
    assert response.json() == {'job_id': 'bp_new'}
    park.coverage.assert_not_awaited()
    park.mark.assert_not_called()
    assert park.finish.call_count == 1 and park.finish.call_args.kwargs['accepted'] is False
    assert park.archive.call_args.args[2]['conversation_id'] is None
    args = park.admit.await_args.kwargs
    assert args['conversation_id'] is args['intake_context']['recording_session_id'] is None
    assert args['intake_context']['capture_source_conversation_id'] == 'record'


@pytest.mark.parametrize(
    'offsets,patch',
    [
        ((0,), {}),
        ((-1, 7100), {}),
        ((7100,), {'record_audio_closed': False}),
        ((7100,), {'record_sealed_at': None}),
        ((7100,), {'finished_at': None}),
        ((7100,), {'deleted': True}),
        ((7100,), {'record_audio_removal_pending': True}),
        ((7100,), {'client_device_id': 'ios_87654321'}),
        ((7100,), {'deleted_spans': [1]}),
    ],
)
def test_no_escape_for_uncertain_or_overlapping_cuts(park, offsets, patch):
    park.row.update(patch)
    response = park.post(*offsets)
    assert response.status_code in (409, 503), response.text
    park.admit.assert_not_awaited()


def test_trailing_unit_and_earlier_client_start_both_veto(park):
    assert park.post(7100, audio_start_seconds=park.seal, audio_end_seconds=park.seal + 7110).status_code == 503
    park.store.rows['jobs', 'unit']['duration_seconds'] = 7130
    assert park.post(7100).status_code == 503
    park.admit.assert_not_awaited()


def test_privacy_denial_precedes_archive_and_batch(park, monkeypatch):
    monkeypatch.setattr(MemoryTransaction, 'check_privacy', Mock(side_effect=live.BatchPrivacyBlocked('blocked')))
    assert park.post(7100).status_code == 409
    park.archive.assert_not_called()
    park.admit.assert_not_awaited()


@pytest.mark.parametrize('status', ['completed', 'processing'])
def test_existing_handoff_only_releases_a_settled_receipt(park, monkeypatch, status):
    park.row['record_wal_handoff_present'] = True
    lookup = AsyncMock(return_value={'status': status})
    monkeypatch.setattr(live.record_wal_handoff, 'handoff', lookup)
    response = park.post(7100)
    assert lookup.await_args.kwargs['replay_only']
    if status == 'completed':
        assert response.status_code == 200
        park.admit.assert_not_awaited()
    else:
        assert response.status_code == 202
        park.admit.assert_awaited_once()


def test_lost_batch_response_reaches_content_replay_but_record_alias_does_not(park):
    key = ('content', 'synthetic-uid/content-1')
    park.store.rows[key] = dict(dispatch_protocol='batch_v1', job_id='bp_new')
    assert park.post(7100).status_code == 202
    park.store.rows[key]['record_content_id'] = 'other-record'
    assert park.post(7100).status_code == 503
    park.admit.assert_awaited_once()


def test_ordinary_wal_or_future_clock_is_not_park_proof(park):
    assert sync._park_capture_start(['audio_omi_opus_16000_1_fs160_1790000000.bin'], time(), None, None) is None
    assert park.post(7300).status_code == 503
    park.admit.assert_not_awaited()
