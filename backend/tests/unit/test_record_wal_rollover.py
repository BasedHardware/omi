"""Synthetic rollover across two Listen generations, through the multipart upload route."""

from collections import Counter
from datetime import datetime, timedelta, timezone
import json
import socket
import hashlib
from time import time, monotonic
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from config.record_audio import record_identity
from database import batch_pipeline_reads
from database.batch_pipeline_privacy import privacy_owner_key
from database.batch_pipeline_store import FirestoreTransaction
from routers import sync as router
from tests.unit.test_record_wal_handoff import CID, NS, ROW_PATH, UID, world  # noqa: F401
from tests.unit.test_record_wal_packet_diff import (
    _MemoryBucket,
    _add_live_opus_pack,
    _artifact_store,
    _make_opus_pack_bytes,
    _stage_record_job,
)
from tests.unit.test_sync_capture_time_skew import client  # noqa: F401
from utils.batch_pipeline import (
    intake,
    live_upload as live,
    record_wal_packet_diff as packets,
    record_wal_sample,
)
from utils.sync import upload_response_attribution as attribution
from utils.sync.capture_manifest import issue_capture_manifest
from utils.sync.content_id import compute_sync_content_id

ORIGIN = 'first'
LATEST = 'second'
FIRST = ('users', UID, 'conversations', ORIGIN)
OWNER = (NS + '_owners', privacy_owner_key(UID))
RECORD, SEGMENT = record_identity(UID, CID)
JOB = 'bp_' + RECORD
UNIT = (NS + '_jobs', SEGMENT)
INTAKE = (NS + '_intakes', JOB)
DEVICE = 'android_12345678'


def session(key):
    return ('users', UID, 'recording_sessions', key)


@pytest.fixture
def rollover(client, world, monkeypatch):
    def denied(*args, **kwargs):
        pytest.fail('unexpected network or write path')

    monkeypatch.setattr(socket.socket, 'connect', denied)
    monkeypatch.setattr(router, 'archive_mobile_batch_raw_files', denied)
    monkeypatch.setenv('K_SERVICE', 'backend-sync')
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'enforce')
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_PERCENT', '100')
    monkeypatch.setattr(router, 'compute_sync_content_id', compute_sync_content_id)
    monkeypatch.setattr(router, 'has_transcription_credits', lambda _: True)
    monkeypatch.setattr(router, 'resolve_transcription_allowance', lambda *a, **kw: SimpleNamespace(managed=True))
    monkeypatch.setattr(router, 'admit_sync_job_poll', lambda _: True)
    monkeypatch.setattr(intake, 'FirestoreStore', lambda _: world.store)
    monkeypatch.setattr(router.legacy_dark, 'current_mode', lambda _: live.LegacySyncMode.DARK)
    client._transport.raise_server_exceptions = True
    client.app.dependency_overrides[router.auth.get_current_user_uid] = lambda: UID

    def provenance(*args, snapshot_out, **kwargs):
        snapshot_out.update(record_lane_owner='batch_live_v1', source=case.source, client_device_id=DEVICE)
        return True

    monkeypatch.setattr(router, '_capture_matches_server_conversation', provenance)
    now = int(time()) - 7200
    name = f'audio_omi_opus_16000_1_fs320_{now}.bin'
    payloads = [bytes((0xF8, i + 1)) for i in range(12)]
    archive = _MemoryBucket('omi-private-cloud-sync')
    pack = _add_live_opus_pack(archive, UID, CID, 'pack', payloads, float(now))
    artifacts = _artifact_store(_MemoryBucket('omi-staging-test'), generation=0)
    monkeypatch.setattr(record_wal_sample, 'get_private_cloud_sync_bucket', lambda: archive)
    monkeypatch.setenv('BUCKET_PRIVATE_CLOUD_SYNC', archive.name)
    case = SimpleNamespace(artifacts=artifacts, snapshots=0, source='omi', mints=[])
    authorize = artifacts.authorize_read

    def authorize_read(item, *, read_budget, allow_token_mint=True):
        case.mints.append(allow_token_mint)
        return authorize(item, read_budget=read_budget)

    artifacts.authorize_read = authorize_read
    load = Mock(side_effect=lambda _: case.artifacts)
    monkeypatch.setattr(live, 'artifacts_for', load)
    rows = world.client.rows
    for sid, cid in ((ORIGIN, ORIGIN), (LATEST, CID)):
        rows[session(sid)] = dict(uid=UID, recording_session_id=sid, conversation_id=cid, lifecycle_phase='completed')
        rows[('users', UID, 'conversations', cid)] = dict(
            rows[ROW_PATH],
            id=cid,
            client_device_id=DEVICE,
            finished_at=datetime.now(timezone.utc),
            external_data=dict(recording_origin_id=ORIGIN, recording_session_id=sid),
        )
    rows[OWNER] = dict(batch_engine='python', batch_engine_epoch=1)
    rows[INTAKE] = dict(
        owner_id=UID, conversation_id=CID, content_id=RECORD, segment_ids=[SEGMENT], total_files=1, lane='fresh'
    )
    ledger = FirestoreTransaction(world.client, NS, None)._ref('content', f'{UID}/{RECORD}').path
    rows[ledger] = dict(
        expires_at=datetime.now(timezone.utc) + timedelta(days=1),
        batch_pipeline=dict(segment_ids=[SEGMENT], namespace=NS, protocol_version=1),
        job_id=JOB,
        dispatch_protocol='batch_v1',
        status='completed',
        result=dict(total_segments=1, failed_segments=0, errors=[], updated_memories=[CID]),
    )
    refs = [
        dict(
            bucket=archive.name,
            path=pack.name,
            generation=pack.generation,
            offset_frame=320,
            frames=10 * 320,
            sample_rate=16000,
        )
    ]
    rows[UNIT] = _stage_record_job(artifacts, UID, CID, SEGMENT, now + 0.02, 0.2, refs, generation=0)
    rows[UNIT].update(
        record_input_upload_revision=7,
        record_lane_owner='batch_live_v1',
        projection_binding=dict(
            owner_id=UID,
            job_id=JOB,
            content_id=RECORD,
            segment_ids=[SEGMENT],
            native_record=True,
            record_origin=True,
            source='omi',
            client_device_id=DEVICE,
            private_cloud_sync_enabled=True,
            target_conversation_id=CID,
            privacy_generation=0,
            data_protection_level='enhanced',
        ),
    )

    def snapshot(store, body, budget, **kwargs):
        assert not kwargs['write']
        case.snapshots += 1
        budget.deadline = min(budget.deadline, monotonic() + 2.9)
        tx = store.client.transaction()
        view = FirestoreTransaction(store.client, NS, tx, read_budget=budget)
        result = body(view)
        assert not (view.writes or view.patches or view.external)
        return result

    def status_snapshot(self, body, budget):
        # StrictFirestore supplies transaction objects, not the SDK's RPC transport.
        budget.deadline = min(budget.deadline, monotonic() + 2.9)
        tx = world.client.transaction()
        result = body(tx)
        assert not tx.has_written
        return result

    monkeypatch.setattr(batch_pipeline_reads.BudgetedSnapshot, 'run_status', status_snapshot)
    monkeypatch.setattr(batch_pipeline_reads, '_snapshot', snapshot)

    def post(data=None, headers=None, params=None, extra=(), route='sync'):
        raw = data if data is not None else _make_opus_pack_bytes(payloads[1:-1])
        name = case.name
        files = [('files', (name, raw, 'application/octet-stream')), *extra]
        claims = [dict(name=n, sha256=hashlib.sha256(body).hexdigest()) for _, (n, body, _) in files]
        token = issue_capture_manifest(UID, DEVICE, CID, claims)
        if route == 'receipt':
            shared = router.shared_receipt_http
            monkeypatch.setattr(shared, 'limit_capture_query', lambda _: None)
            monkeypatch.setattr(shared.receipts, 'check_read', lambda *_: True)
            monkeypatch.setattr(shared.receipts, 'recover', lambda *_: raw)
            descriptor = dict(
                **claims[0],
                conversation=CID,
                root='00000000-0000-0000-0000-000000000001',
                hour=1,
                epoch=0,
                first=1,
                count=10,
            )
            headers = {'X-Omi-Shared-Receipt': json.dumps(descriptor), **(headers or {})}
            files = [('files', (name, bytes(40), 'application/octet-stream'))]
        return client.post(
            '/v2/sync-local-files' if route == 'sync' else '/v2/capture-receipts/upload',
            params=params or dict(conversation_id=CID, recording_session_id=ORIGIN),
            headers={
                'X-App-Platform': 'android',
                'X-Device-Id-Hash': '12345678',
                'X-Omi-Sync-Capture-Manifest': token,
                **(headers or {}),
            },
            files=files,
        )

    case.rows, case.post, case.payloads = rows, post, payloads
    case.ledger, case.pack, case.name, case.load = ledger, pack, name, load
    return case


def outcomes():
    return Counter(
        {
            (sample.labels['route'], sample.labels['outcome']): sample.value
            for metric in attribution.ROLLOVER.collect()
            for sample in metric.samples
            if sample.name.endswith('_total')
        }
    )


def observed_post(case, expected, route='sync', **kwargs):
    before = outcomes()
    path = '/v2/sync-local-files' if route == 'sync' else '/v2/capture-receipts/upload'
    labels = (
        ('202', 'accepted', '-')
        if expected in ('replayed', 's1_replayed')
        else ('409', 'record_capture_conflict', 'session_mismatch')
    )
    series = dict(zip(('status', 'reason', 'branch'), labels), route=path, memo='-')
    # A global registry scrape can run unrelated Redis gauges under the no-network guard.
    responses = attribution.RESPONSES.labels(**series)
    count = responses._value.get()
    response = case.post(route=route, **kwargs)
    assert outcomes() - before == ({(route, expected): 1} if expected else {})
    if expected:
        assert responses._value.get() == count + 1
    return response


def conflict(response):
    assert response.status_code == 409, response.text
    assert response.json() == dict(code='record_capture_conflict', detail='Retain local audio', retryable=False)


def _conflict_after_match(rollover, monkeypatch, mutate):
    recheck = packets.recheck_manifest_inventory

    def race(*args):
        recheck(*args)
        mutate()

    fired = Mock(side_effect=race)
    monkeypatch.setattr(packets, 'recheck_manifest_inventory', fired)
    conflict(observed_post(rollover, 'authority_refused'))
    fired.assert_called_once()


@pytest.fixture
def sealed(rollover):
    """Token lease rollout off at intake. Projection committed the current seal."""
    seal = time() - 7000
    rows = rollover.rows
    del rows[UNIT]['record_input_upload_revision']
    rows[UNIT]['record_sealed_at'] = seal
    rows[ROW_PATH].update(record_sealed_at=seal, record_units_landed_seal_at=seal)
    return rollover


@pytest.fixture
def finalized(sealed):
    """Listen finalized before disconnect could replace its active transport marker."""
    ended = datetime.now(timezone.utc) - timedelta(hours=2)
    for path, sid in ((FIRST, ORIGIN), (ROW_PATH, LATEST)):
        row = sealed.rows[path]
        expires = ended + timedelta(seconds=300)
        row['external_data']['server_batch_only'] = True
        row.setdefault('record_sealed_at', ended.timestamp() + 10)
        row.update(
            record_upload_sessions={},
            finalization_job_id='finalize-' + sid,
            finished_at=ended,
            server_batch_audio_start=ended.timestamp() - 10,
            server_batch_audio_end=ended.timestamp(),
            listen_batch_producer=dict(
                version=1,
                origin_id=ORIGIN,
                recording_session_id=sid,
                token=sid,
                phase='active',
                drained=False,
                lease_expires_at=expires,
            ),
        )
        sealed.rows[session(sid)].update(listen_producer_token=sid, lease_expires_at=expires)
    return sealed
