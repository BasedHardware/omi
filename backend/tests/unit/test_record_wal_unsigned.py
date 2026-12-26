"""Expired C2 + S1 uploads without a server manifest, synthetic Firestore and object storage only."""

from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import json
from time import time
from unittest.mock import AsyncMock, Mock

import pytest

from database.batch_engine_pin import EnginePin
from routers import sync as router
from tests.unit import test_record_wal_rollover as cases
from tests.unit.test_record_wal_handoff import UID, CID, ROW_PATH, world  # noqa: F401
from tests.unit.test_record_wal_packet_diff import _make_opus_pack_bytes
from tests.unit.test_record_wal_rollover import (
    FIRST,
    ORIGIN,
    OWNER,
    UNIT,
    INTAKE,
    JOB,
    conflict,
    rollover,
    sealed,
)  # noqa: F401
from tests.unit.test_record_wal_rollover_s1 import (
    ROOT,
    HEADER,
    archived,
    claim,
    evidence,
    manifest,
    store,
)  # noqa: F401
from tests.unit.test_sync_capture_time_skew import client  # noqa: F401
from utils.batch_pipeline import record_wal_packet_diff as packets
from utils.capture import shared_receipts, shared_receipt_http

FLAG = 'RECORD_WAL_UNSIGNED_ROLLOVER_OWNER_KEY'
QA_KEY = cases.privacy_owner_key(UID)
SIGNED_KEY = 'RECORD_WAL_ROLLOVER_S1_OWNER_KEY'


@pytest.fixture
def old_clock(monkeypatch):
    monkeypatch.setattr(cases, 'time', lambda: time() - 21600)


@pytest.fixture
def old(old_clock, archived, sealed, client, monkeypatch):
    case = archived
    monkeypatch.setattr(cases.live, 'cached_record_wait', lambda *a: None)
    monkeypatch.setattr(router.backfill_hours_cap, 'cap_enabled', lambda: False)
    monkeypatch.setenv(FLAG, QA_KEY)
    monkeypatch.delenv(SIGNED_KEY, raising=False)
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_PERCENT', '10')
    monkeypatch.setenv('RECORD_WAL_HANDOFF_ENABLED', 'false')
    monkeypatch.setenv('RECORD_WAL_HANDOFF_SETTLE_ENABLED', 'true')
    monkeypatch.setenv('SYNC_RECORD_COVERAGE_RECOVERY_PERCENT', '0')
    # test_record_wal_device_shadow covers the count a changed device id starts.
    monkeypatch.setenv('RECORD_WAL_DEVICE_SHADOW_ENABLED', 'false')
    start = int(case.name[:-4].split('_')[-1])
    for path, offset in [(FIRST, -120), (ROW_PATH, 0)]:
        case.rows[path].update(
            started_at=datetime.fromtimestamp(start + offset - 1, timezone.utc),
            finished_at=datetime.fromtimestamp(start + offset + 1, timezone.utc),
        )
    raw = _make_opus_pack_bytes(case.payloads[1:-1])
    case.raw = raw
    case.skip = Mock(return_value=[])
    monkeypatch.setattr(router, 'archive_mobile_batch_raw_files', case.skip)
    monkeypatch.setattr(shared_receipt_http, 'limit_capture_query', lambda _: None)
    monkeypatch.setattr(shared_receipts, 'check_read', lambda *_: True)
    monkeypatch.setattr(shared_receipts.storage, 'get_private_cloud_sync_bucket', lambda: case.pack.bucket)
    monkeypatch.setattr(shared_receipts, 'candidates', lambda *_: [(case.pack, 0, 12)])
    monkeypatch.setattr(
        shared_receipts, 'committed_frames', lambda *a, **kw: (json.loads(manifest(case).data)['frames'], 16000)
    )

    def post(*, data=raw, s1=False, headers=None, params=None, receipt=False, extra=()):
        path = '/v2/sync-local-files'
        fields = {'X-App-Platform': 'android', 'X-Device-Id-Hash': '12345678', 'X-Omi-Wal-Coverage': '1'}
        if s1:
            fields.update(evidence(claim(case.name)))
        if receipt:
            path = '/v2/capture-receipts/upload'
            fields['X-Omi-Shared-Receipt'] = json.dumps(
                dict(
                    name=case.name,
                    sha256=hashlib.sha256(data).hexdigest(),
                    conversation=CID,
                    root=ROOT,
                    hour=1,
                    epoch=0,
                    first=1,
                    count=10,
                )
            )
            data = bytes(40)
        return client.post(
            path,
            params=params
            or dict(
                conversation_id=CID,
                recording_session_id=ORIGIN,
                audio_start_seconds=start + 0.02,
                audio_end_seconds=start + 0.22,
            ),
            files=[('files', (case.name, data, 'application/octet-stream')), *extra],
            headers=fields | (headers or {}),
        )

    case.unsigned = post
    return case


def enable_discovery(monkeypatch):
    policy = router.resolve_batch_policy(UID)
    monkeypatch.setattr(router, 'ramp_admission_policy', lambda *a, **kw: replace(policy, live_admission_enabled=True))


@pytest.fixture
def selected(old, monkeypatch):
    enable_discovery(monkeypatch)
    return old


@pytest.mark.parametrize('receipt', [False, True])
@pytest.mark.parametrize('percent', ['1', '10'])
def test_replay_only_an_exact_completed_bound_upload(selected, monkeypatch, client, receipt, percent):
    old = selected
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_PERCENT', percent)
    expected = 'off' if percent == '1' else 'enforce'
    assert cases.live.packet_diff_mode(UID) == expected
    initial = deepcopy(old.rows)
    for _ in range(2):
        counts = cases.outcomes()
        reply = old.unsigned(s1=True, receipt=receipt)
        assert cases.live.packet_diff_mode(UID) == expected
        assert reply.status_code == 202, reply.text
        assert cases.outcomes() - counts == {("receipt" if receipt else "sync", "unsigned_replayed"): 1}
        assert reply.json()['job_id'] == JOB and reply.json()['status'] == 'completed', reply.text
        assert client.get('/v2/sync-local-files/' + JOB).json()['status'] == 'completed'
        assert old.rows == initial
    assert old.load.call_count == 2
    old.skip.assert_not_called()


@pytest.mark.parametrize(
    'flag,value',
    [
        (FLAG, None),
        (FLAG, 'false'),
        (FLAG, '1'),
        (FLAG, 'True'),
        (FLAG, ''),
        (FLAG, '*'),
        (FLAG, QA_KEY[:63]),
        (FLAG, QA_KEY.upper()),
        (FLAG, QA_KEY + '\n'),
        (FLAG, QA_KEY + ',' + QA_KEY),
        (FLAG, cases.privacy_owner_key('someone-else')),
        ('RECORD_WAL_PACKET_DIFF_PERCENT', 'bad'),
        ('RECORD_WAL_PACKET_DIFF_PERCENT', '101'),
        ('K_SERVICE', 'other'),
        ('RECORD_WAL_PACKET_DIFF_MODE', 'shadow'),
        ('RECORD_WAL_PACKET_DIFF_MODE', 'off'),
        ('RECORD_WAL_PACKET_DIFF_PERCENT', '0'),
    ],
)
def test_no_new_lookup_or_routing_when_disabled(old, monkeypatch, flag, value):
    if value is None:
        monkeypatch.delenv(flag)
    else:
        monkeypatch.setenv(flag, value)
    counts = cases.outcomes()
    old.unsigned(s1=True)
    old.skip.assert_called_once()
    old.load.assert_not_called()
    assert cases.outcomes() == counts and old.snapshots == 0
    enable_discovery(monkeypatch)
    conflict(old.unsigned(s1=True))
    old.load.assert_not_called()
    assert cases.outcomes() - counts == {('sync', 'skip_capture_evidence'): 1}


@pytest.mark.parametrize('other', ['same_target', 'non_native', 'recent'])
def test_unrelated_upload_keeps_normal_routing(old, other):
    params = {}
    if other == 'same_target':
        params = dict(conversation_id=CID, recording_session_id=cases.LATEST)
    elif other == 'non_native':
        old.rows[ROW_PATH]['record_lane_owner'] = 'batch_sync_v1'
    else:
        params = dict(conversation_id=CID, recording_session_id=ORIGIN, audio_end_seconds=time() - 3600)
    old.unsigned(s1=True, params=params)
    old.load.assert_not_called()
    old.skip.assert_called_once()


@pytest.mark.parametrize('s1', [False, True])
def test_signed_upload_is_unchanged(old, s1):
    reply = cases.observed_post(
        old, 's1_replayed' if s1 else 'replayed', headers=evidence(claim(old.name)) if s1 else {}
    )
    assert reply.json()['job_id'] == JOB


@pytest.mark.parametrize(
    'path,change',
    [
        (cases.session(ORIGIN), dict(conversation_id='unrelated')),
        (cases.session(cases.LATEST), dict(uid='other')),
        (FIRST, dict(client_device_id='other')),
        (FIRST, dict(source='phone')),
        (FIRST, dict(deleted=True)),
        (ROW_PATH, dict(external_data=dict(recording_origin_id='other', recording_session_id=cases.LATEST))),
        (ROW_PATH, dict(client_device_id='other')),
        (ROW_PATH, dict(private_cloud_sync_enabled=False)),
        (ROW_PATH, dict(record_audio_closed=False)),
        (ROW_PATH, dict(record_audio_partial=True)),
        (ROW_PATH, dict(uses_custom_stt=True)),
        (ROW_PATH, dict(status='processing')),
        (ROW_PATH, dict(discarded=True)),
        (ROW_PATH, dict(deleted=True)),
        (ROW_PATH, dict(record_units_landed_seal_at=None)),
        (ROW_PATH, dict(record_sealed_at=None)),
        (ROW_PATH, dict(started_at=None)),
        (ROW_PATH, dict(finished_at=datetime.now(timezone.utc))),
        (('users', UID), dict(private_cloud_sync_enabled=False)),
        (('users', UID), dict(stt_byok_enabled=True)),
        (OWNER, dict(batch_engine_epoch=0)),
        (OWNER, dict(batch_engine='go')),
        (OWNER, dict(batch_engine='to_python')),
        (OWNER, dict(owner_id='other')),
        (INTAKE, dict(coalesce_group='other')),
        (UNIT, dict(engine='go')),
        (UNIT, dict(state='queued')),
        (UNIT, dict(owner_id='other')),
        (UNIT, dict(privacy_generation=1)),
        (UNIT, dict(record_sealed_at=0)),
        (UNIT, dict(projection_binding={})),
    ],
)
def test_only_confirmed_native_authority_reaches_media(selected, path, change):
    old = selected
    old.rows[path].update(change)
    before = deepcopy(old.rows)
    assert old.unsigned(s1=True).status_code == 409
    old.skip.assert_not_called()
    old.load.assert_not_called()
    assert old.rows == before


@pytest.mark.parametrize('receipt', [False, True])
@pytest.mark.parametrize(
    'outcome',
    [
        'skip_lease',
        'skip_missing_binding',
        'skip_recovery',
        'skip_no_jobs',
        'skip_coalesced',
        'authority_refused',
        'not_attested',
    ],
)
def test_drop_reasons_marked_on_both_routes(selected, receipt, outcome, monkeypatch):
    old = selected
    headers = {}
    if outcome == 'skip_lease':
        monkeypatch.setattr(router.custody_lease, 'upload_session', lambda *_: 'active')
    elif outcome == 'skip_recovery':
        headers['X-Omi-Upload-Journal-Recovery'] = 'mixed'
    elif outcome == 'skip_missing_binding':
        del old.rows[cases.session(ORIGIN)]
    elif outcome == 'skip_coalesced':
        old.rows[INTAKE]['coalesce_group'] = 'group'
    elif outcome == 'skip_no_jobs':
        del old.rows[INTAKE]
    elif outcome == 'authority_refused':
        monkeypatch.setattr(router.go_session_intake, 'admission_pin', AsyncMock(return_value=EnginePin('python', 2)))
    else:
        del old.pack.metadata['capture_session_id']
    counts = cases.outcomes()
    conflict(old.unsigned(s1=True, receipt=receipt, headers=headers))
    assert cases.outcomes() - counts == {('receipt' if receipt else 'sync', 'unsigned_' + outcome): 1}
    old.skip.assert_not_called()


@pytest.mark.parametrize(
    'headers',
    [
        {HEADER: '{'},
        {HEADER: ''},
        {'X-Omi-Sync-Capture-Manifest': ''},
        {'X-Omi-Sync-Capture-Manifest': 'invalid'},
        {'X-Omi-Wal-Retry': '1'},
        {'X-App-Platform': 'other'},
        {'X-Omi-Upload-Journal-Recovery': 'mixed'},
    ],
)
def test_invalid_wire_never_falls_back_to_headerless(selected, headers):
    old = selected
    conflict(old.unsigned(s1=True, headers=headers))
    old.load.assert_not_called()
    old.skip.assert_not_called()


@pytest.mark.parametrize(
    'change',
    [
        dict(ring={}),
        dict(position={}),
        dict(frame_count=9),
        dict(capture_root=ROOT[:-1] + '2'),
        dict(clock_epoch=1),
        dict(source_frame_start=2),
        dict(rate_hz=8000),
        dict(channel='stereo'),
        dict(codec='pcm16'),
    ],
)
@pytest.mark.parametrize('receipt', [False, True])
def test_bad_claim_stops_even_exact_bytes(selected, change, receipt):
    old = selected
    conflict(old.unsigned(receipt=receipt, headers=evidence(claim(old.name, **change))))
    old.skip.assert_not_called()


@pytest.mark.parametrize(
    'issue',
    [
        'missing_source',
        'repeated',
        'wrong_offset',
        'wrong_hash',
        'no_session',
        'media',
        'replacement',
        'trailing',
        'new_speech',
        'trimmed',
        'duplicate',
        'missing_epoch',
        'wrong_time',
    ],
)
def test_no_uncertain_bytes_or_sources(selected, issue):
    old = selected
    source = json.loads(manifest(old).data)
    frames = source['frames']
    data = old.raw
    extra = []
    if issue == 'missing_source':
        del frames[4]['source']
    elif issue == 'repeated':
        frames[-1]['source'] = frames[2]['source']
    elif issue == 'wrong_offset':
        frames[4]['byte_offset'] += 1
    elif issue == 'wrong_hash':
        frames[4]['sha256'] = '0' * 64
    elif issue == 'missing_epoch':
        del frames[4]['source']['clock_epoch']
    elif issue == 'no_session':
        del old.pack.metadata['capture_session_id']
    elif issue == 'media':
        old.pack.data = old.pack.data[:8] + b'\xff' + old.pack.data[9:]
    elif issue == 'replacement':
        old.pack.bucket.put(old.pack.name, old.pack.data, old.pack.metadata)
    elif issue == 'wrong_time':
        for frame in frames:
            frame['start'] += 21600
    elif issue == 'trailing':
        data += b'\x01'
    elif issue == 'new_speech':
        data = _make_opus_pack_bytes(old.payloads[1:-2] + [b'\xf8\xfe'])
    elif issue == 'trimmed':
        data = _make_opus_pack_bytes(old.payloads[:10])
    else:
        prefix, stamp = old.name[:-4].rsplit('_', 1)
        extra = [('files', (f'{prefix}_{int(stamp)+1}.bin', data, 'application/octet-stream'))]
    store(old, source)
    before = deepcopy(old.rows)
    conflict(old.unsigned(s1=True, data=data, extra=extra))
    assert old.rows == before
    old.skip.assert_not_called()


@pytest.mark.parametrize('change', ['disable', 'epoch', 'deleted', 'generation', 'privacy', 'seal'])
def test_recheck_after_actual_media_read(selected, monkeypatch, change):
    old = selected
    check = packets.recheck_manifest_inventory

    def replace_authority(*args):
        if change == 'disable':
            monkeypatch.delenv(FLAG)
        elif change == 'epoch':
            old.rows[OWNER]['batch_engine_epoch'] += 1
        elif change == 'deleted':
            old.rows[FIRST]['deleted'] = True
        elif change == 'generation':
            old.pack.bucket.put(old.pack.name, old.pack.data, old.pack.metadata)
        elif change == 'privacy':
            old.rows[('users', UID)]['private_cloud_sync_enabled'] = False
        else:
            old.rows[UNIT]['record_sealed_at'] -= 1
        return check(*args)

    recheck = Mock(side_effect=replace_authority)
    monkeypatch.setattr(packets, 'recheck_manifest_inventory', recheck)
    conflict(old.unsigned(s1=True))
    recheck.assert_called_once()
    old.skip.assert_not_called()


def test_actual_encrypted_bytes_are_required(selected, monkeypatch):
    old = selected
    from utils import encryption

    monkeypatch.setattr(encryption, 'derive_key', lambda uid: bytes(32))
    old.pack.data = encryption.encrypt_audio_chunk(old.pack.data, UID)
    old.pack.size = len(old.pack.data)
    old.pack.metadata['encrypted'] = 'true'
    assert old.unsigned(s1=True).json()['job_id'] == JOB
    old.pack.data = old.pack.data[:-1] + bytes([old.pack.data[-1] ^ 1])
    conflict(old.unsigned(s1=True))


@pytest.mark.parametrize('change', [dict(root=ROOT[:-1] + '2'), dict(epoch=2), dict(position={})])
def test_sparse_source_must_match_archive_without_trusting_either_header(selected, change):
    old = selected
    receipt = dict(
        name=old.name,
        sha256=hashlib.sha256(old.raw).hexdigest(),
        root=ROOT,
        hour=1,
        conversation=CID,
        first=1,
        count=10,
        epoch=0,
    )
    response = old.unsigned(s1=True, receipt=True, headers={'X-Omi-Shared-Receipt': json.dumps(receipt | change)})
    assert response.status_code == 409
    old.skip.assert_not_called()


def test_disjoint_and_covered_slices_only(selected, monkeypatch):
    old = selected
    derive = packets._derive_slices

    def contradictory(*args, **kwargs):
        slices = derive(*args, **kwargs)
        return slices + slices

    monkeypatch.setattr(packets, '_derive_slices', contradictory)
    conflict(old.unsigned(s1=True))
    old.skip.assert_not_called()


@pytest.mark.parametrize('receipt', [False, True])
@pytest.mark.parametrize('setting', ['absent', False, None, 1, 'true'])
def test_unsigned_account_default_never_substitutes_for_record_authority(selected, receipt, setting):
    row = selected.rows[('users', UID)]
    if setting == 'absent':
        row.pop('private_cloud_sync_enabled')
    else:
        row['private_cloud_sync_enabled'] = setting
    before = deepcopy(selected.rows)
    reply = selected.unsigned(s1=True, receipt=receipt)
    assert selected.rows == before
    if setting == 'absent':
        assert reply.status_code == 202
        assert reply.json()['status'] == 'completed' and reply.json()['job_id'] == JOB
    else:
        assert reply.status_code == 409
        selected.load.assert_not_called()
