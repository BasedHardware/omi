"""Full S1 evidence must agree with the exact committed packets on either upload route."""

import hashlib
import json
from copy import deepcopy

import pytest
from fastapi.responses import JSONResponse
from prometheus_client import Counter

from config.policy import BatchUnitPolicy
from database.batch_pipeline_privacy import privacy_owner_key
from routers import sync as router
from tests.unit.test_record_wal_handoff import CID, UID, world  # noqa: F401
from tests.unit.test_record_wal_packet_diff import _make_opus_pack_bytes
from tests.unit.test_record_wal_rollover import (
    DEVICE,
    INTAKE,
    JOB,
    ORIGIN,
    FIRST,
    conflict,
    observed_post,
    outcomes,
    rollover,  # noqa: F401
    session,
)
from tests.unit.test_sync_capture_time_skew import client  # noqa: F401
from utils.batch_pipeline import live_upload as live, record_wal_packet_diff as packets
from utils.sync import upload_response_attribution as attribution
from utils.capture import shared_receipts, shared_receipt_http
from utils.sync.capture_manifest import issue_capture_manifest

ROOT = '00000000-0000-0000-0000-000000000001'
HEADER = 'X-Omi-Capture-Evidence'


def claim(name, **changes):
    return (
        dict(
            name=name,
            capture_root=ROOT,
            clock_epoch=0,
            source_frame_start=1,
            frame_count=10,
            rate_hz=16000,
            codec='opus',
            channel='mono',
        )
        | changes
    )


def evidence(*claims):
    return {HEADER: json.dumps(dict(version=1, files=claims))}


def manifest(case):
    return case.pack.bucket.blobs[f'audio-outbox/{UID}/{CID}/pack/manifest.json']


def store(case, data):
    blob = manifest(case)
    blob.data = json.dumps(data).encode()
    blob.metadata['sha256'] = hashlib.sha256(blob.data).hexdigest()
    blob.size = len(blob.data)


@pytest.fixture
def archived(rollover):
    data = json.loads(manifest(rollover).data)
    for i, row in enumerate(data['frames']):
        row['source'] = dict(capture_root=ROOT, clock_epoch=0, source_frame=i)
    store(rollover, data)
    rollover.pack.metadata['capture_session_id'] = 'captured'
    return rollover


S1_OWNER_KEY = 'RECORD_WAL_ROLLOVER_S1_OWNER_KEY'


@pytest.fixture
def selected_s1(archived, monkeypatch):
    # Let the unsigned control discover its owner without a manifest snapshot.
    monkeypatch.setattr(router, 'ramp_admission_policy', lambda *a, **kw: BatchUnitPolicy(live_admission_enabled=True))
    # The synthetic owner is outside this nonzero cohort.
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_PERCENT', '1')
    monkeypatch.setenv(S1_OWNER_KEY, privacy_owner_key(UID))
    assert live.packet_diff_mode(UID) == 'off'
    return archived


@pytest.mark.parametrize('route', ['sync', 'receipt'])
def test_selected_s1_replays_only_the_signed_upload(selected_s1, route, monkeypatch):
    case = selected_s1
    before = deepcopy(case.rows)
    headers = evidence(claim(case.name))
    conflict(observed_post(case, 'skip_not_selected', route))
    unsigned = {'X-Omi-Sync-Capture-Manifest': ''}
    conflict(observed_post(case, 'skip_not_selected', route, headers=unsigned))
    conflict(observed_post(case, 'skip_capture_evidence', route, headers=headers | unsigned))
    case.load.assert_not_called()
    result = observed_post(case, 's1_replayed', route, headers=headers)
    assert result.json()['job_id'] == JOB and result.json()['status'] == 'completed'
    assert live.packet_diff_mode(UID) == 'off'
    monkeypatch.delenv(S1_OWNER_KEY)
    conflict(observed_post(case, 's1_skip_not_selected', route, headers=headers))
    case.load.assert_called_once()
    assert case.rows == before


@pytest.mark.parametrize(
    'value',
    [
        '',
        '*',
        privacy_owner_key(UID)[:63],
        privacy_owner_key(UID).upper(),
        privacy_owner_key(UID) + '\n',
        privacy_owner_key(UID) + ',' + privacy_owner_key(UID),
        privacy_owner_key('other'),
    ],
)
def test_s1_requires_one_exact_owner_key(selected_s1, value, monkeypatch):
    monkeypatch.setenv(S1_OWNER_KEY, value)
    conflict(observed_post(selected_s1, 's1_skip_not_selected', headers=evidence(claim(selected_s1.name))))
    selected_s1.load.assert_not_called()


@pytest.mark.parametrize(
    'name,value',
    [
        ('K_SERVICE', 'backend'),
        ('RECORD_WAL_PACKET_DIFF_PERCENT', '0'),
        ('RECORD_WAL_PACKET_DIFF_PERCENT', '101'),
        ('RECORD_WAL_PACKET_DIFF_PERCENT', 'bad'),
        ('RECORD_WAL_PACKET_DIFF_MODE', 'off'),
        ('RECORD_WAL_PACKET_DIFF_MODE', 'shadow'),
        ('RECORD_WAL_PACKET_DIFF_MODE', 'bad'),
    ],
)
def test_s1_owner_cannot_start_enforcement(selected_s1, name, value, monkeypatch):
    monkeypatch.setenv(name, value)
    conflict(selected_s1.post(headers=evidence(claim(selected_s1.name))))
    selected_s1.load.assert_not_called()


@pytest.mark.parametrize('failure', ['consent', 'session', 'coordinate', 'bytes'])
def test_s1_owner_still_requires_authority_and_exact_frames(selected_s1, failure):
    case = selected_s1
    if failure == 'consent':
        case.rows[FIRST]['private_cloud_sync_enabled'] = False
    elif failure == 'session':
        case.rows[session(ORIGIN)]['mapping_conflict'] = True
    first = 0 if failure == 'coordinate' else 1
    data = _make_opus_pack_bytes(case.payloads[1:-2] + [b'\xf8\xfe']) if failure == 'bytes' else None
    before = deepcopy(case.rows)
    conflict(case.post(data=data, headers=evidence(claim(case.name, source_frame_start=first))))
    if failure in ('consent', 'session'):
        case.load.assert_not_called()
    else:
        case.load.assert_called_once()
    assert case.rows == before


@pytest.mark.parametrize('route', ['sync', 'receipt'])
def test_same_completed_job_with_exact_legacy_coordinates(archived, client, monkeypatch, route):
    case = archived
    before = deepcopy(case.rows)
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_PERCENT', '10')
    monkeypatch.setenv(S1_OWNER_KEY, privacy_owner_key('other'))
    raw = _make_opus_pack_bytes(case.payloads[1:-1])
    file = dict(name=case.name, sha256=hashlib.sha256(raw).hexdigest())
    headers = {
        'X-App-Platform': 'android',
        'X-Device-Id-Hash': '12345678',
        'X-Omi-Wal-Retry': '1',
        'X-Omi-Sync-Capture-Manifest': issue_capture_manifest(UID, DEVICE, CID, [file]),
        **evidence(claim(case.name)),
    }
    path = '/v2/sync-local-files'
    if route == 'receipt':
        # Exercise sparse expansion, including the real byte and hash checks.
        monkeypatch.setattr(shared_receipt_http, 'limit_capture_query', lambda _: None)
        monkeypatch.setattr(shared_receipts, 'check_read', lambda *_: True)
        monkeypatch.setattr(shared_receipts.storage, 'get_private_cloud_sync_bucket', lambda: case.pack.bucket)
        monkeypatch.setattr(shared_receipts, 'candidates', lambda *_: [(case.pack, 0, 12)])
        frames = json.loads(manifest(case).data)['frames']
        monkeypatch.setattr(shared_receipts, 'committed_frames', lambda *a, **kw: (frames, 16000))
        headers['X-Omi-Shared-Receipt'] = json.dumps(
            dict(**file, conversation=CID, root=ROOT, hour=1, epoch=0, first=1, count=10)
        )
        raw = bytes(40)
        path = '/v2/capture-receipts/upload'
    counts = outcomes()
    response = client.post(
        path,
        params=dict(conversation_id=CID, recording_session_id=ORIGIN),
        files=[('files', (case.name, raw, 'application/octet-stream'))],
        headers=headers,
    )
    assert response.status_code == 202, response.text
    assert outcomes() - counts == {(route, 's1_replayed'): 1}
    assert response.json()['job_id'] == JOB and response.json()['status'] == 'completed'
    case.load.assert_called_once()
    assert case.rows == before


@pytest.mark.parametrize('route', ['sync', 'receipt'])
@pytest.mark.parametrize(
    'problem',
    [
        'malformed',
        'extra_key',
        'extra_file',
        'duplicate_key',
        'duplicate_file',
        'wrong_file',
        'position',
        'ring',
        'type',
        'version',
        'empty',
    ],
)
def test_incomplete_or_extended_header_never_falls_back_to_bytes(archived, route, problem):
    file = claim(archived.name)
    envelope = dict(version=1, files=[file])
    if problem in ('extra_key', 'version'):
        envelope.update({problem: 2})
    elif problem in ('extra_file', 'duplicate_file'):
        envelope['files'].append(file if problem == 'duplicate_file' else claim('unknown.bin'))
    elif problem == 'wrong_file':
        file['name'] = 'unknown.bin'
    elif problem in ('position', 'ring'):
        file[problem] = dict(kind='live')
    elif problem == 'type':
        file['clock_epoch'] = False
    wire = json.dumps(envelope)
    if problem == 'duplicate_key':
        wire = wire.replace('"clock_epoch": 0', '"clock_epoch": 7, "clock_epoch": 0')
    elif problem == 'malformed':
        wire = wire[:-1]
    elif problem == 'empty':
        wire = ''
    conflict(observed_post(archived, 'skip_capture_evidence', route, headers={HEADER: wire}))
    archived.load.assert_not_called()


@pytest.mark.parametrize('route', ['sync', 'receipt'])
@pytest.mark.parametrize(
    'change',
    [
        dict(capture_root=ROOT[:-1] + '2'),
        dict(clock_epoch=1),
        dict(source_frame_start=0),
        dict(frame_count=9),
        dict(rate_hz=8000),
        dict(codec='pcm16'),
        dict(channel='stereo'),
    ],
)
def test_valid_bytes_never_override_a_different_claim(archived, route, change):
    before = deepcopy(archived.rows)
    conflict(archived.post(route=route, headers=evidence(claim(archived.name, **change))))
    assert archived.rows == before


@pytest.mark.parametrize('route', ['sync', 'receipt'])
@pytest.mark.parametrize(
    'problem',
    [
        'no_provenance',
        'no_session',
        'missing_frame',
        'wrong_epoch',
        'wrong_root',
        'wrong_frame',
        'bool_epoch',
        'ordinal_duplicated_outside_slice',
        'frame_hash',
        'frame_offset',
        'frame_length',
        'samples',
        'manifest_hash',
        'changed_generation',
        'changed_metageneration',
        'changed_input',
        'empty_duplicate',
        'channel',
        'codec',
        'rate',
    ],
)
def test_incomplete_or_contradictory_archive_keeps_conflict(archived, route, problem, monkeypatch):
    case = archived
    data = json.loads(manifest(case).data)
    rows = data['frames']
    row = rows[5]
    raw = None
    if problem == 'no_provenance':
        for item in rows:
            del item['source']
    elif problem == 'no_session':
        del case.pack.metadata['capture_session_id']
    elif problem == 'missing_frame':
        del row['source']
    elif problem == 'wrong_epoch':
        row['source']['clock_epoch'] += 1
    elif problem == 'wrong_root':
        row['source']['capture_root'] = ROOT[:-1] + '2'
    elif problem == 'wrong_frame':
        row['source']['source_frame'] += 100
    elif problem == 'bool_epoch':
        row['source']['clock_epoch'] = False
    elif problem == 'ordinal_duplicated_outside_slice':
        rows[0]['source'] = row['source']
    elif problem == 'empty_duplicate':
        rows[-1].update(samples=0, source=row['source'])
    elif problem == 'channel':
        data['capture']['channels'] = True
    elif problem == 'codec':
        data['capture']['codec'] = 'pcm16'
    elif problem == 'rate':
        data['capture']['sample_rate'] = 16000.5
    elif problem == 'frame_hash':
        row['sha256'] = '0' * 64
    elif problem == 'frame_offset':
        row['byte_offset'] += 1
    elif problem == 'frame_length':
        row['bytes'] += 1
    elif problem == 'samples':
        row['samples'] -= 1
    elif problem == 'changed_input':
        raw = _make_opus_pack_bytes(case.payloads[1:-2] + [b'\xf8\xfe'])
    elif problem.startswith('changed_'):
        check = packets.recheck_manifest_inventory

        def replace(*args):
            if problem == 'changed_generation':
                case.pack.bucket.put(case.pack.name, case.pack.data, case.pack.metadata)
            else:
                # Keep the listed object fixed while the backing store changes.
                blob = case.pack.bucket.blob(manifest(case).name)
                blob.metageneration += 1
                case.pack.bucket.blobs[blob.name] = blob
            check(*args)

        monkeypatch.setattr(packets, 'recheck_manifest_inventory', replace)
    store(case, data)
    if problem == 'manifest_hash':
        manifest(case).metadata['sha256'] = '0' * 64
    before = deepcopy(case.rows)
    conflict(case.post(data=raw, route=route, headers=evidence(claim(case.name))))
    case.load.assert_called_once()
    assert case.rows == before


@pytest.mark.parametrize('route', ['sync', 'receipt'])
@pytest.mark.parametrize('mode', ['off', 'shadow', 'outside'])
def test_exact_source_never_bypasses_enforcement_cohort(archived, route, mode, monkeypatch):
    if mode == 'outside':
        monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_PERCENT', '0')
    else:
        monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', mode)
    conflict(observed_post(archived, 's1_skip_not_selected', route, headers=evidence(claim(archived.name))))
    archived.load.assert_not_called()


@pytest.mark.parametrize('change', [dict(first=0), dict(sha256='0' * 64), dict(position={})])
def test_sparse_receipt_must_agree_with_file_and_s1_even_after_expansion(archived, change):
    raw = _make_opus_pack_bytes(archived.payloads[1:-1])
    receipt = dict(
        name=archived.name,
        sha256=hashlib.sha256(raw).hexdigest(),
        root=ROOT,
        hour=1,
        conversation=CID,
        first=1,
        count=10,
        epoch=0,
    )
    headers = evidence(claim(archived.name))
    headers['X-Omi-Shared-Receipt'] = json.dumps(receipt | change)
    conflict(observed_post(archived, 'skip_capture_evidence', 'receipt', headers=headers))
    archived.load.assert_not_called()


def test_exact_source_requires_every_file_and_disjoint_admitted_frames(archived):
    case = archived
    before = deepcopy(case.rows)
    prefix, stamp = case.name[:-4].rsplit('_', 1)
    other = f'{prefix}_{int(stamp)+1}.bin'
    first = _make_opus_pack_bytes(case.payloads[1:6])
    second = _make_opus_pack_bytes(case.payloads[6:-1])
    a = claim(case.name, frame_count=5)
    b = claim(other, source_frame_start=6, frame_count=5)

    def upload(data, *files):
        return case.post(
            data=first, headers=evidence(*files), extra=[('files', (other, data, 'application/octet-stream'))]
        )

    conflict(upload(second, a))
    conflict(upload(second, a, b | dict(source_frame_start=5)))
    conflict(upload(first, a, b | dict(source_frame_start=1)))
    conflict(upload(second + b'\x01', a, b))
    assert upload(second, a, b).status_code == 202
    assert case.rows == before


@pytest.mark.parametrize('first', [0, 2])
def test_trimmed_raw_packet_is_not_committed(archived, first):
    raw = _make_opus_pack_bytes(archived.payloads[first : first + 10])
    conflict(archived.post(data=raw, headers=evidence(claim(archived.name, source_frame_start=first))))


@pytest.mark.parametrize('route', ['sync', 'receipt'])
@pytest.mark.parametrize('s1', [False, True])
@pytest.mark.parametrize(
    'outcome',
    ['replayed', 'skip_lease', 'skip_recovery', 'skip_missing_binding', 'skip_coalesced', 'authority_refused'],
)
def test_outcomes_separate_strict_s1_from_headerless(archived, route, s1, outcome, monkeypatch):
    headers = evidence(claim(archived.name)) if s1 else {}
    if outcome == 'skip_lease':
        monkeypatch.setattr(router.custody_lease, 'upload_session', lambda *_: 'active')
    elif outcome == 'skip_recovery':
        headers['X-Omi-Upload-Journal-Recovery'] = 'mixed'
    elif outcome == 'skip_missing_binding':
        del archived.rows[session(ORIGIN)]
    elif outcome == 'skip_coalesced':
        archived.rows[INTAKE]['coalesce_group'] = 'group'
    elif outcome == 'authority_refused':
        archived.rows[FIRST]['deleted'] = True
    expected = f's1_{outcome}' if s1 else outcome
    response = observed_post(archived, expected, route, headers=headers)
    if outcome == 'replayed':
        assert response.status_code == 202 and response.json()['status'] == 'completed'
    else:
        conflict(response)
        archived.load.assert_not_called()


@pytest.mark.parametrize('route', ['sync', 'receipt'])
def test_strict_source_refusal_and_incomplete_response(archived, route, monkeypatch):
    file = claim(archived.name)
    headers = evidence(file)
    start = live.start_response
    monkeypatch.setattr(live, 'start_response', lambda status: start(dict(status, status='failed')))
    assert observed_post(archived, None, route, headers=headers).json()['status'] == 'failed'
    monkeypatch.setattr(live, 'start_response', start)
    del archived.pack.metadata['capture_session_id']
    conflict(observed_post(archived, 's1_not_attested', route, headers=headers))
    monkeypatch.setenv(attribution.SWITCH, 'off')
    conflict(observed_post(archived, None, route, headers=headers))


def test_rollover_outcomes_are_bounded_and_count_only_the_original_answer(monkeypatch):
    counter = Counter('omi_record_wal_handoff_rollover_total', 'test', ('route', 'outcome'), registry=None)
    monkeypatch.setattr(attribution, 'ROLLOVER', counter)
    for route in ('/v2/sync-local-files', '/v2/capture-receipts/upload'):
        for s1, unsigned in ((False, False), (True, False), (True, True)):
            for refusal in (*attribution._ROLLOVER_REFUSALS, 's1_replayed', 'user-supplied', 'replayed'):
                response = JSONResponse({}, status_code=409)
                attribution.mark_rollover(response, refusal, s1=s1, unsigned=unsigned)
                attribution._observe_rollover(route, response, '409', 'session_mismatch')
            answer = JSONResponse({'status': 'completed'}, status_code=202)
            attribution.mark_rollover(answer, 'replayed', s1=s1, unsigned=unsigned)
            for status in (202, 503):
                replacement = JSONResponse({'status': 'completed'}, status_code=status)
                attribution._observe_rollover(route, replacement, str(status), '-')
            attribution._observe_rollover(route, answer, '202', '-')
    values = outcomes()
    assert len(values) == 162
    for route in ('sync', 'receipt'):
        for prefix in ('', 's1_', 'unsigned_'):
            assert values[route, prefix + 'replayed'] == 1
            assert values[route, prefix + 'unknown'] == 3
            assert all(values[route, prefix + reason] == 1 for reason in attribution._ROLLOVER_REFUSALS)


@pytest.mark.parametrize('route', ['sync', 'receipt'])
@pytest.mark.parametrize('veto', ['none', 'false', 'null', 'missing_user', 'missing_record_flag', 'wrong_packet'])
def test_signed_account_default_preserves_other_checks(selected_s1, route, veto):
    case = selected_s1
    user = case.rows[('users', UID)]
    user.pop('private_cloud_sync_enabled')
    if veto == 'false':
        user['private_cloud_sync_enabled'] = False
    elif veto == 'null':
        user['private_cloud_sync_enabled'] = None
    elif veto == 'missing_user':
        del case.rows[('users', UID)]
    elif veto == 'missing_record_flag':
        del case.rows[FIRST]['private_cloud_sync_enabled']
    data = _make_opus_pack_bytes(case.payloads[1:-2] + [b'\xf8\xfe']) if veto == 'wrong_packet' else None
    before = deepcopy(case.rows)
    reply = case.post(route=route, headers=evidence(claim(case.name)), data=data)
    assert case.rows == before
    if veto == 'none':
        assert reply.status_code == 202
        assert reply.json()['status'] == 'completed' and reply.json()['job_id'] == JOB
    else:
        assert reply.status_code == 409
        if veto != 'wrong_packet':
            case.load.assert_not_called()
