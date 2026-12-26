"""Synthetic rollover across two Listen generations, through the multipart upload route."""

from collections import Counter
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import socket
import hashlib
from pathlib import Path
from time import time, monotonic
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from config.record_audio import record_identity
from database import batch_pipeline_reads, listen_batch_reconnect, record_wal_handoff as receipts, server_batch_audio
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
    record_wal_handoff,
    record_wal_metrics,
    record_wal_packet_diff as packets,
    record_wal_sample,
    record_wal_rollover,
    record_wal_rollover_shadow as probe,
)
from utils.batch_pipeline.artifact_reads import ArtifactReadLimit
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


@pytest.mark.parametrize('route', ['sync', 'receipt'])
def test_completed_rollover_replays_without_writes(rollover, client, route):
    before = deepcopy(rollover.rows)
    for _ in range(2):
        result = observed_post(rollover, 'replayed', route)
        assert result.status_code == 202, result.text
        assert result.json() == dict(
            job_id=JOB, status='completed', total_files=1, total_segments=1, poll_after_ms=0, lane='fresh'
        )
        poll = client.get(f'/v2/sync-local-files/{JOB}')
        assert poll.status_code == 200 and poll.json()['status'] == 'completed'
        assert rollover.rows == before


def conflict(response):
    assert response.status_code == 409, response.text
    assert response.json() == dict(code='record_capture_conflict', detail='Retain local audio', retryable=False)


@pytest.mark.parametrize(
    'path,change',
    [
        (session(ORIGIN), dict(conversation_id='unrelated')),
        (session(LATEST), dict(conversation_id=ORIGIN)),
        (session(LATEST), dict(uid='other')),
        (session(LATEST), dict(recording_session_id='other')),
        (FIRST, dict(client_device_id='other')),
        (FIRST, dict(source='phone')),
        (FIRST, dict(deleted=True)),
        (ROW_PATH, dict(external_data=dict(recording_origin_id='other', recording_session_id=LATEST))),
        (ROW_PATH, dict(external_data=dict(recording_origin_id=ORIGIN))),
        (ROW_PATH, dict(owner_id='other')),
        (ROW_PATH, dict(uid='other')),
        (ROW_PATH, dict(record_lane_owner='batch_sync_v1')),
        (ROW_PATH, dict(client_device_id='other')),
        (ROW_PATH, dict(source='phone')),
        (ROW_PATH, dict(uses_custom_stt=True)),
        (ROW_PATH, dict(private_cloud_sync_enabled=False)),
        (ROW_PATH, dict(record_audio_closed=False)),
        (ROW_PATH, dict(record_audio_partial=True)),
        (ROW_PATH, dict(status='processing')),
        (ROW_PATH, dict(record_upload_sessions={'active': True})),
        (ROW_PATH, dict(record_wal_handoff_present=True)),
        (ROW_PATH, dict(wal_duplicate_settled_v1=True)),
        (ROW_PATH, dict(sync_merged_from=['prior'])),
        (ROW_PATH, dict(v3_claims_transferred_to='other')),
        (ROW_PATH, dict(is_locked=True)),
        (ROW_PATH, dict(discarded=True)),
        (ROW_PATH, dict(retained_without_transcription_at=None)),
        (('users', UID), dict(private_cloud_sync_enabled=False)),
        (('users', UID), dict(byok={'active': True})),
        (('users', UID), dict(stt_byok_enabled=True)),
        (OWNER, dict(owner_id='other')),
        (OWNER, dict(batch_engine='go')),
        (OWNER, dict(batch_engine='to_python')),
        (OWNER, dict(batch_engine='to_go')),
        (INTAKE, dict(coalesce_group='other')),
        (INTAKE, dict(owner_cancelled_at=1)),
        (INTAKE, dict(segment_ids=[SEGMENT, SEGMENT])),
        (UNIT, dict(engine='go')),
        (UNIT, dict(state='queued')),
        (UNIT, dict(owner_id='other')),
        (UNIT, dict(record_input_upload_revision=6)),
        (UNIT, dict(privacy_generation=1)),
        (UNIT, dict(live_receipt_overlap_samples=1)),
        (UNIT, dict(artifact_disposition={'state': 'missing'})),
        (UNIT, dict(projection_binding={})),
        (UNIT, dict(record_go_handback=True)),
        (UNIT, dict(capture_source_conversation_id='foreign')),
        ('ledger', dict(status='processing')),
        ('ledger', dict(engine='go')),
        ('ledger', dict(expires_at=None)),
        ('ledger', dict(coalescing={'members': ['other']})),
        ('ledger', dict(batch_pipeline=dict(segment_ids=['other'], namespace=NS, protocol_version=1))),
        ('ledger', dict(batch_pipeline=dict(segment_ids=[SEGMENT], namespace='other', protocol_version=1))),
        ('ledger', dict(result=dict(total_segments=1, failed_segments=0, errors=[], updated_memories=['other']))),
    ],
)
def test_refuse_before_storage(rollover, path, change):
    path = rollover.ledger if path == 'ledger' else path
    rollover.rows[path].update(change)
    before = deepcopy(rollover.rows)
    response = rollover.post()
    if 'uses_custom_stt' in change or 'private_cloud_sync_enabled' in change:
        assert response.status_code == 409 and response.json()['code'] == 'record_capture_privacy_blocked'
    else:
        conflict(response)
    rollover.load.assert_not_called()
    assert rollover.rows == before


@pytest.mark.parametrize('mode', ['off', 'shadow'])
def test_no_work_outside_enforce(rollover, monkeypatch, mode):
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', mode)
    mode_gate = Mock(wraps=live.packet_diff_mode)
    monkeypatch.setattr(live, 'packet_diff_mode', mode_gate)
    conflict(observed_post(rollover, 'skip_not_selected'))
    mode_gate.assert_called_once_with(UID)
    assert rollover.snapshots == 0


@pytest.mark.parametrize('route', ['sync', 'receipt'])
@pytest.mark.parametrize(
    'header',
    [
        {'X-Omi-Capture-Evidence': '{"position":{}}'},
        {router.RECOVERY_HEADER: 'invalid'},
        {'X-Omi-Upload-Recovered': '1'},
        {'X-Omi-Upload-Journal-Recovery': 'mixed'},
    ],
)
def test_no_recovery_or_position_requests(rollover, header, route, monkeypatch):
    gate = Mock(side_effect=AssertionError('ineligible request checked cohort'))
    monkeypatch.setattr(live, 'packet_diff_mode', gate)
    expected = 'skip_capture_evidence' if 'X-Omi-Capture-Evidence' in header else 'skip_recovery'
    conflict(observed_post(rollover, expected, route, headers=header))
    gate.assert_not_called()
    assert rollover.snapshots == 0


def test_actual_bytes_must_all_be_admitted(rollover):
    before = deepcopy(rollover.rows)
    payloads = rollover.payloads
    # The outer packets exist in live storage but the committed unit trimmed both.
    for frames in (payloads, payloads[1:4], [*payloads[1:9], b'\xf8\xee', payloads[10]]):
        conflict(rollover.post(_make_opus_pack_bytes(frames)))
    conflict(rollover.post(_make_opus_pack_bytes(payloads[1:-1]) + b'\x00'))
    assert rollover.rows == before


@pytest.mark.parametrize('kind', ['bundle', 'file', 'duplicate', 'alias', 'terminal'])
def test_existing_receipt_blocks_replay(rollover, tmp_path, kind):
    path = tmp_path / rollover.name
    path.write_bytes(_make_opus_pack_bytes(rollover.payloads[1:-1]))
    files = record_wal_handoff.inspect_files([path])
    file_id = receipts.file_identity(UID, CID, 0, files[0])
    keys = dict(
        bundle=receipts.bundle_id(UID, CID, files),
        file='wal_file_' + file_id,
        duplicate='wal_duplicate_' + file_id,
        terminal='wal_duplicate_terminal_' + JOB,
    )
    address = (
        (*rollover.ledger[:-1], compute_sync_content_id(UID, [path]))
        if kind == 'alias'
        else (NS + '_intakes', keys[kind])
    )
    rollover.rows[address] = {}
    conflict(rollover.post())


@pytest.mark.parametrize(
    'path,change',
    [
        (ROW_PATH, dict(record_upload_revision=8)),
        (ROW_PATH, dict(discarded=True)),
        (FIRST, dict(record_upload_revision=8)),
        (OWNER, dict(batch_engine_epoch=2)),
        (session(ORIGIN), dict(lifecycle_sequence=99)),
        (session(LATEST), dict(lifecycle_sequence=99)),
        (INTAKE, dict(total_files=2)),
        (UNIT, dict(audio_uri='gs://other')),
        ('ledger', dict(status='failed')),
        (('users', UID), dict(private_cloud_sync_enabled=False)),
        (('batch_pipeline_privacy', privacy_owner_key(UID)), dict(generation=1)),
    ],
)
def test_authority_rechecked_after_matching(rollover, monkeypatch, path, change):
    def change_row():
        rollover.rows.setdefault(rollover.ledger if path == 'ledger' else path, {}).update(change)

    _conflict_after_match(rollover, monkeypatch, change_row)


def _conflict_after_match(rollover, monkeypatch, mutate):
    recheck = packets.recheck_manifest_inventory

    def race(*args):
        recheck(*args)
        mutate()

    fired = Mock(side_effect=race)
    monkeypatch.setattr(packets, 'recheck_manifest_inventory', fired)
    conflict(observed_post(rollover, 'authority_refused'))
    fired.assert_called_once()


def test_no_chunk_window_fallback(rollover):
    job = rollover.rows[UNIT]
    artifacts = SimpleNamespace(
        load_record_source_table=lambda *a, **kw: (
            job['capture_at'],
            [dict(bucket='omi-private-cloud-sync', path=f'chunks/{UID}/{CID}/chunk', start_frame=0, frames=3200)],
        )
    )
    rollover.artifacts = artifacts
    conflict(observed_post(rollover, 'not_attested'))


def test_slot_busy_and_missing_or_empty_proof(rollover, monkeypatch):
    assert packets._slot.acquire(blocking=False)
    try:
        conflict(observed_post(rollover, 'skipped_busy'))
        assert rollover.snapshots == 0
    finally:
        packets._slot.release()
    for outcome in [
        packets.PacketDiff('matched'),
        packets.PacketDiff('matched', 0.02),
        packets.PacketDiff('matched', 0.2, 0.02),
        packets.PacketDiff('matched', 0.2, unmatched_runs={'private': ((0, 1),)}),
        packets.PacketDiff('timed_out'),
    ]:
        monkeypatch.setattr(packets, 'verdict', Mock(return_value=outcome))
        conflict(observed_post(rollover, 'inexact_match' if outcome.state == 'matched' else 'timed_out'))


@pytest.mark.parametrize('route', ['sync', 'receipt'])
@pytest.mark.parametrize('state', ['unmatched', 'partial', 'no_live_packets', 'unsupported', 'authority_refused'])
def test_packet_refusals(rollover, monkeypatch, route, state):
    monkeypatch.setattr(packets, 'verdict', Mock(return_value=packets.PacketDiff(state)))
    conflict(observed_post(rollover, state, route))


@pytest.mark.parametrize(
    'error,expected',
    [
        (ArtifactReadLimit('artifact read deadline'), 'timed_out'),
        (ArtifactReadLimit('WAL sample packet count'), 'over_limit'),
        (TimeoutError(), 'timed_out'),
        (PermissionError(), 'authority_refused'),
        (RuntimeError('private'), 'check_failed'),
    ],
)
def test_failure_preserves_shared_packet_counter(rollover, monkeypatch, error, expected):
    monkeypatch.setattr(record_wal_rollover, 'read_staged_packets', Mock(side_effect=error))
    shared = record_wal_metrics.packet_diff.labels(mode='enforce', state='check_failed')
    before = shared._value.get()
    conflict(observed_post(rollover, expected))
    assert shared._value.get() == before + 1
    assert rollover.snapshots == 0


@pytest.mark.parametrize(
    'expected',
    [
        'skip_missing_binding',
        'skip_no_jobs',
        'skip_coalesced',
        'skip_lease',
        'invalid_identity',
        'skip_routing',
        'skip_source_or_device',
        'skip_pin_or_checkpoint',
        'skip_prior',
    ],
)
def test_mismatch_without_proof(rollover, monkeypatch, expected, tmp_path):
    params = dict(conversation_id=CID, recording_session_id=ORIGIN)
    if expected == 'skip_routing':
        monkeypatch.setattr(router.legacy_dark, 'read_ledger_row', lambda *_: dict(engine='python'))
    elif expected == 'skip_source_or_device':
        rollover.source = 'sdcard'
        monkeypatch.setattr(router, 'detect_source_from_filenames', lambda _: SimpleNamespace(value='sdcard'))
    elif expected == 'skip_pin_or_checkpoint':
        params['end_id'] = 'invalid'
    elif expected == 'skip_prior':
        path = tmp_path / rollover.name
        path.write_bytes(_make_opus_pack_bytes(rollover.payloads[1:-1]))
        rollover.rows[(*rollover.ledger[:-1], compute_sync_content_id(UID, [path]))] = dict(status='pending')
    elif expected == 'skip_missing_binding':
        del rollover.rows[session(ORIGIN)]
    elif expected == 'skip_no_jobs':
        rollover.rows[INTAKE]['segment_ids'] = []
    elif expected == 'skip_coalesced':
        rollover.rows[INTAKE]['coalesce_group'] = 'group'
    elif expected == 'skip_lease':
        monkeypatch.setattr(router.custody_lease, 'upload_session', lambda *_: 'active')
    else:
        rollover.rows[session(ORIGIN)]['conversation_id'] = '-'
    conflict(observed_post(rollover, expected, params=params))
    assert rollover.snapshots == 0


def test_only_final_completed_answer_counts(rollover, monkeypatch):
    start = live.start_response
    monkeypatch.setattr(live, 'start_response', lambda status: start(dict(status, status='failed')))
    assert observed_post(rollover, None).json()['status'] == 'failed'
    monkeypatch.setattr(live, 'start_response', start)
    monkeypatch.setenv(attribution.SWITCH, 'off')
    assert observed_post(rollover, None).json()['status'] == 'completed'


def test_other_session_refusal_and_unlisted_outcomes(rollover, monkeypatch):
    monkeypatch.setattr(live.recording_sessions, 'get_recording_session', Mock(side_effect=ValueError))
    conflict(observed_post(rollover, None))
    monkeypatch.setattr(live.recording_sessions, 'get_recording_session', lambda *a, **kw: dict(conversation_id=ORIGIN))
    monkeypatch.setattr(packets, 'bounded_check', AsyncMock(return_value=(packets.PacketDiff('private'), None)))
    conflict(observed_post(rollover, 'unknown'))


def test_no_release_for_incomplete_or_overlapping_multipart(rollover):
    sibling = f"audio_omi_opus_16000_1_fs320_{int(time()) - 7199}.bin"
    first = _make_opus_pack_bytes(rollover.payloads[1:6])
    second = _make_opus_pack_bytes(rollover.payloads[6:-1])
    for data, expected in [(second + b'\x01', 'unsupported'), (first, 'partial'), (b'', 'skip_multipart')]:
        extra = [('files', (sibling, data, 'application/octet-stream'))]
        conflict(observed_post(rollover, expected, data=first, extra=extra))
    assert rollover.post(first, extra=[('files', (sibling, second, 'application/octet-stream'))]).status_code == 202


def test_reject_changed_live_generation_or_conflicting_source(rollover, monkeypatch):
    rollover.rows[INTAKE]['wal_duplicate_source_v1'] = dict(
        bucket='omi-private-cloud-sync',
        revision=7,
        units=[SEGMENT],
        slices=[dict(unit=SEGMENT, path=rollover.pack.name, generation=rollover.pack.generation, first=0, count=3840)],
    )
    conflict(rollover.post())
    del rollover.rows[INTAKE]['wal_duplicate_source_v1']
    recheck = packets.recheck_manifest_inventory

    def replaced(*args):
        pack = rollover.pack
        pack.bucket.put(pack.name, pack.data, pack.metadata)
        recheck(*args)

    monkeypatch.setattr(packets, 'recheck_manifest_inventory', replaced)
    conflict(rollover.post())


def test_drained_producer_must_agree_with_both_bindings(rollover):
    for path, sid in ((FIRST, ORIGIN), (ROW_PATH, LATEST)):
        rollover.rows[session(sid)]['listen_producer_token'] = sid
        rollover.rows[path]['listen_batch_producer'] = dict(
            version=1,
            origin_id=ORIGIN,
            recording_session_id=sid,
            token=sid,
            phase='ended',
            drained=True,
            deadline_at=datetime.now(timezone.utc),
        )
    assert rollover.post().status_code == 202
    for path in (FIRST, ROW_PATH):
        producer = rollover.rows[path]['listen_batch_producer']
        for field in ('origin_id', 'recording_session_id', 'token', 'phase'):
            original = producer[field]
            producer[field] = 'wrong'
            conflict(rollover.post())
            producer[field] = original


@pytest.mark.asyncio
async def test_only_explicit_original_target_can_replay_at_expiry(rollover, tmp_path):
    path = tmp_path / rollover.name
    path.write_bytes(_make_opus_pack_bytes(rollover.payloads[1:-1]))
    now = time()
    assert not live.record_wait_expired(now - 3599)
    for target in (None, ORIGIN, CID):
        before = outcomes()
        response = await live.registered_record_response(
            uid=UID,
            conversation_id=CID,
            recording_session_id=ORIGIN,
            source='omi',
            client_device_id=DEVICE,
            paths=[str(path)],
            content_id=compute_sync_content_id(UID, [path]),
            loaded_conversation=rollover.rows[ROW_PATH],
            policy=SimpleNamespace(live_admission_enabled=False),
            audio_end_seconds=now - 3600,
            rollover_target=target,
        )
        attribution.begin('/v2/sync-local-files').finish(response)
        assert outcomes() - before == {('sync', 'replayed' if target == CID else 'skip_target'): 1}
        if target == CID:
            assert response.status_code == 202
        else:
            assert response.status_code == 409 and b'record_capture_conflict' in response.body
            assert not rollover.snapshots


def test_mixed_sources_cannot_share_the_batch_source(rollover):
    rollover.source = 'phone'
    for path in (FIRST, ROW_PATH):
        rollover.rows[path]['source'] = 'phone'
    rollover.rows[UNIT]['projection_binding']['source'] = 'phone'
    sibling = rollover.name.replace('_omi_', '_phonemic_')
    first = _make_opus_pack_bytes(rollover.payloads[1:6])
    second = _make_opus_pack_bytes(rollover.payloads[6:-1])
    conflict(rollover.post(first, extra=[('files', (sibling, second, 'application/octet-stream'))]))
    rollover.load.assert_not_called()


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


def test_current_seal_without_token_revision(sealed):
    for manual in (False, True):
        if manual:
            sealed.rows[UNIT]['v3_native_manual_input_revision'] = 7
        before = deepcopy(sealed.rows)
        assert sealed.post().status_code == 202
        assert sealed.rows == before


def test_finalized_expired_transport_still_requires_every_packet(finalized, client):
    before = deepcopy(finalized.rows)
    for _ in range(2):
        response = finalized.post()
        assert response.status_code == 202 and response.json()['job_id'] == JOB
        assert client.get(f'/v2/sync-local-files/{JOB}').json()['status'] == 'completed'
    conflict(finalized.post(_make_opus_pack_bytes(finalized.payloads)))
    assert finalized.rows == before


@pytest.mark.parametrize(
    'path,change',
    [
        (ROW_PATH, dict(record_sealed_at=None)),
        (ROW_PATH, dict(record_units_landed_seal_at=1.0)),
        (ROW_PATH, dict(v3_native_manual_ready_revision=8)),
        (UNIT, dict(record_sealed_at=123.0)),
        (UNIT, dict(record_sealed_at=None)),
        (UNIT, dict(record_input_upload_revision=None)),
        (UNIT, dict(record_input_upload_revision=8)),
        (UNIT, dict(v3_native_manual_input_revision=8)),
        (UNIT, dict(v3_native_manual_input_revision=True)),
        (UNIT, dict(record_input_upload_revision=7, v3_native_manual_input_revision=8)),
        (UNIT, dict(record_input_upload_revision=7, record_sealed_at=1.0)),
    ],
)
def test_seal_never_overrides_contradictions(sealed, path, change):
    sealed.rows[path].update(change)
    conflict(sealed.post())
    sealed.load.assert_not_called()


@pytest.mark.parametrize('seal', [None, True, 0, -1, float('inf'), float('nan'), '123', 10**11])
def test_invalid_matching_seal_is_not_proof(sealed, seal):
    sealed.rows[ROW_PATH].update(record_sealed_at=seal, record_units_landed_seal_at=seal)
    sealed.rows[UNIT]['record_sealed_at'] = seal
    conflict(sealed.post())
    sealed.load.assert_not_called()


@pytest.mark.parametrize('path,sid', [(FIRST, ORIGIN), (ROW_PATH, LATEST)])
def test_expiry_alone_never_proves_closure(finalized, path, sid):
    row = finalized.rows[path]
    producer = row['listen_batch_producer']
    current = finalized.rows[session(sid)]
    future = datetime.now(timezone.utc) + timedelta(hours=1)
    for target, key, bad in (
        (row, 'finalization_job_id', None),
        (row, 'record_audio_closed', False),
        (row, 'record_upload_sessions', {'other': True}),
        (row, 'server_batch_audio_start', None),
        (row['external_data'], 'server_batch_only', False),
        (producer, 'origin_id', 'other'),
        (producer, 'recording_session_id', 'other'),
        (producer, 'token', 'other'),
        (producer, 'lease_expires_at', future),
        (producer, 'lease_expires_at', None),
        (producer, 'lease_expires_at', producer['lease_expires_at'] - timedelta(minutes=1)),
        (producer, 'drained', True),
        (current, 'lease_expires_at', future),
        (current, 'lease_expires_at', None),
        (current, 'listen_producer_token', 'other'),
        (current, 'lifecycle_phase', 'in_progress'),
    ):
        previous = target[key]
        target[key] = bad
        conflict(finalized.post())
        target[key] = previous
    finalized.load.assert_not_called()


def test_every_sibling_must_have_the_same_seal(sealed):
    rows = sealed.rows
    other = 'another'
    keys = [SEGMENT, other]
    rows[INTAKE]['segment_ids'] = rows[sealed.ledger]['batch_pipeline']['segment_ids'] = keys
    rows[sealed.ledger]['result']['total_segments'] = 2
    rows[UNIT]['projection_binding']['segment_ids'] = keys
    sibling = rows[(NS + '_jobs', other)] = deepcopy(rows[UNIT])
    sibling.update(segment_id=other, record_sealed_at=1.0)
    conflict(sealed.post())
    sibling.update(record_sealed_at=rows[UNIT]['record_sealed_at'], record_input_upload_revision=7)
    conflict(sealed.post())
    sealed.load.assert_not_called()


@pytest.mark.parametrize('change', ['reseal', 'renew', 'revision'])
def test_fresh_closure_must_survive_proof(finalized, monkeypatch, change):
    def race():
        rows = finalized.rows
        if change == 'reseal':
            seal = time() - 10
            rows[ROW_PATH].update(record_sealed_at=seal, record_units_landed_seal_at=seal)
            rows[UNIT]['record_sealed_at'] = seal
        elif change == 'renew':
            rows[session(LATEST)]['lease_expires_at'] = datetime.now(timezone.utc) + timedelta(minutes=5)
        else:
            rows[ROW_PATH]['record_upload_revision'] += 1

    _conflict_after_match(finalized, monkeypatch, race)


def test_stale_producer_cannot_renew_or_extend_the_finalized_window(finalized, world):
    before = deepcopy(finalized.rows)
    for cid, sid in ((ORIGIN, ORIGIN), (CID, LATEST)):
        now = datetime.now(timezone.utc)
        assert not listen_batch_reconnect.renew(UID, cid, sid, sid, now=now, firestore_client=world.client)
        assert not server_batch_audio.note_server_batch_audio_received(
            UID, cid, producer_token=sid, firestore_client=world.client
        )
        assert (
            server_batch_audio.note_server_batch_audio(
                UID, cid, now.timestamp() - 1, now.timestamp(), producer_token=sid, firestore_client=world.client
            )
            == 'finalized'
        )
    assert finalized.rows == before


def test_no_seal_fallback_without_proof_of_projection(sealed):
    del sealed.rows[ROW_PATH]['record_units_landed_seal_at']
    conflict(sealed.post())
    sealed.load.assert_not_called()


def test_session_lease_is_checked_even_without_a_producer(sealed):
    sealed.rows[session(LATEST)]['lease_expires_at'] = datetime.now(timezone.utc) + timedelta(minutes=5)
    conflict(sealed.post())
    sealed.load.assert_not_called()


def probe_count(label):
    return attribution.ROLLOVER_PROBE.labels(label)._value.get()


@pytest.mark.parametrize('flag', [None, '0', '1000', '-1', 'invalid', '1', '10'])
def test_rollover_shadow_scope(monkeypatch, flag):
    from config import record_wal_rollover_shadow as shadow

    monkeypatch.setenv('K_SERVICE', 'backend-sync')
    if flag is None:
        monkeypatch.delenv('RECORD_WAL_ROLLOVER_SHADOW_PERMILLE', raising=False)
    else:
        monkeypatch.setenv('RECORD_WAL_ROLLOVER_SHADOW_PERMILLE', flag)
    assert sum(shadow.selected(f'{i:064x}') for i in range(1000)) == (int(flag) if flag in ('1', '10') else 0)
    monkeypatch.setenv('K_SERVICE', 'other')
    assert not shadow.selected('0' * 64)


@pytest.mark.parametrize(
    'outcome',
    ['exact_packets', 'exact_pcm', 'audio_bytes_differ', 'unknown', 'authority_refused', 'busy', 'gap', 'raw'],
)
def test_shadow_never_changes_session_refusal(rollover, monkeypatch, outcome):
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'off')
    monkeypatch.setattr(probe, 'selected', lambda _: True)
    if outcome in ('exact_pcm', 'audio_bytes_differ', 'gap', 'raw'):
        monkeypatch.setattr(packets, 'verdict', lambda *a, **kw: packets.PacketDiff('not_attested'))
        from tests.unit.test_sync_admission_diagnostics import _wav

        job = rollover.rows[UNIT]
        pcm = bytes(6400) if outcome == "gap" else bytes([1, 0]) * 3200
        wal = pcm if outcome == 'exact_pcm' else bytes(len(pcm))
        unit = SimpleNamespace(wav=_wav(wal), capture_at=job['capture_at'], duration_seconds=0.2)
        monkeypatch.setattr(probe, '_decode', lambda *args: unit)
        start = int(outcome == 'gap')
        prefix = 'raw-live' if outcome == 'raw' else 'chunks'
        rollover.artifacts = SimpleNamespace(
            authorize_read=Mock(),
            fetch_audio=Mock(return_value=_wav(pcm)),
            load_record_source_table=Mock(
                return_value=(0, [dict(path=f'{prefix}/{UID}/{CID}/input', start_frame=start, frames=3200 - start)])
            ),
        )
    if outcome == 'unknown':
        monkeypatch.setattr(packets, 'verdict', Mock(side_effect=ValueError('internal only')))
    if outcome == 'authority_refused':
        rollover.rows[FIRST]['deleted'] = True
    if outcome == 'busy':
        monkeypatch.setattr(probe, '_slot', Mock(acquire=Mock(return_value=False)))
    before = deepcopy(rollover.rows)
    expected = 'unknown' if outcome in ('gap', 'raw') else outcome
    count = probe_count(expected)
    conflict(observed_post(rollover, 'skip_not_selected'))
    assert rollover.rows == before
    assert probe_count(expected) == count + 1
    if outcome in ('gap', 'raw'):
        rollover.artifacts.load_record_source_table.assert_called_once()
        rollover.artifacts.fetch_audio.assert_not_called()
    if outcome == 'exact_packets':
        assert rollover.mints and not any(rollover.mints)
    if outcome == 'busy':
        assert not rollover.snapshots
    if outcome in ('exact_packets', 'exact_pcm'):
        assert rollover.snapshots >= 2


def test_probe_read_error_is_unknown(rollover, monkeypatch):
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'off')
    monkeypatch.setattr(probe, 'selected', lambda _: True)
    original = Path.open

    def fail_read(path, *args, **kwargs):
        if path.name == rollover.name and args == ('rb',):
            raise OSError('staged upload unavailable')
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'open', fail_read)
    before = probe_count('unknown')
    conflict(observed_post(rollover, 'skip_not_selected'))
    assert probe_count('unknown') == before + 1


def test_probe_drops_match_on_concurrent_delete(rollover, monkeypatch):
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'off')
    monkeypatch.setattr(probe, 'selected', lambda _: True)
    recheck = packets.recheck_manifest_inventory

    def delete_after_read(*args):
        recheck(*args)
        rollover.rows[FIRST]['deleted'] = True

    monkeypatch.setattr(packets, 'recheck_manifest_inventory', delete_after_read)
    count = probe_count('authority_refused')
    conflict(observed_post(rollover, 'skip_not_selected'))
    assert rollover.rows[FIRST]['deleted']
    assert probe_count('authority_refused') == count + 1


def test_probe_does_not_count_a_late_result(rollover, monkeypatch):
    monkeypatch.setattr(probe, 'selected', lambda _: True)
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'off')
    monkeypatch.setattr(probe, '_SECONDS', 0)
    count = probe_count('timeout')
    before = deepcopy(rollover.rows)
    conflict(observed_post(rollover, 'skip_not_selected'))
    assert rollover.rows == before
    assert probe_count('timeout') == count + 1


def test_probe_decoder_never_consumes_staged_input(tmp_path, monkeypatch):
    raw = _make_opus_pack_bytes([b'xx'] * 3)
    path = tmp_path / 'input.bin'
    path.write_bytes(raw)
    desc = dict(
        size=len(raw),
        sample_rate=16000,
        frame_size=320,
        sample_count=960,
        capture_start=1,
        sha256=hashlib.sha256(raw).hexdigest(),
    )
    decoder = Mock()
    decoder.decode.return_value = bytes(640)
    monkeypatch.setattr(probe, 'get_opus_decoder_class', lambda: lambda *_: decoder)
    assert probe._decode(path, desc, Mock()).duration_seconds == 0.06
    assert path.read_bytes() == raw and list(tmp_path.iterdir()) == [path]
    desc['sha256'] = '0' * 64
    with pytest.raises(ValueError):
        probe._decode(path, desc, Mock())


def test_probe_metrics_reach_both_scrapers():
    import re
    import yaml

    probe_count('unknown')
    for profile in ('cloud_run_gmp_sync.yaml', 'cloud_run_gmp_backend_sync.yaml'):
        cfg = yaml.safe_load((Path(__file__).resolve().parents[2] / 'deploy' / profile).read_text())
        for counter in (probe._cpu, probe._bytes, attribution.ROLLOVER_PROBE):
            name = counter._name + '_total'
            for rule in cfg['spec']['endpoints'][0]['metricRelabeling']:
                if rule['sourceLabels'] == ['__name__']:
                    assert bool(re.fullmatch(rule['regex'], name)) == (rule['action'] == 'keep')


def test_probe_receipt_path_preserves_refusal(rollover, monkeypatch):
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'off')
    monkeypatch.setattr(probe, 'selected', lambda _: True)
    before = deepcopy(rollover.rows)
    conflict(observed_post(rollover, 'skip_not_selected', route='receipt'))
    assert rollover.rows == before


@pytest.mark.asyncio
async def test_cancel_does_not_free_an_active_probe(monkeypatch):
    import asyncio
    import threading

    started, release = threading.Event(), threading.Event()

    def compare(*args):
        started.set()
        release.wait(3)
        return 'unknown'

    monkeypatch.setattr(probe, '_compare', compare)
    monkeypatch.setattr(probe, 'selected', lambda _: True)
    slot = threading.BoundedSemaphore(1)
    monkeypatch.setattr(probe, '_slot', slot)

    def run():
        return probe.observe(
            None,
            UID,
            CID,
            'omi',
            DEVICE,
            'digest',
            ORIGIN,
            first=ORIGIN,
            paths=['staged'],
            artifacts=None,
            covered=None,
            excluded=False,
        )

    task = asyncio.create_task(run())
    try:
        assert await asyncio.to_thread(started.wait, 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert await run() == 'busy'
    finally:
        release.set()
    assert await asyncio.to_thread(slot.acquire, True, 2)
    slot.release()
