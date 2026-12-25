"""Custody state machine with original receipts; synthetic accounts/audio only."""

import asyncio
from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
import json
import struct
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from tests.support.batch_coalescing_scan import scanner

from config import batch_pipeline_coalescing as config
from config.policy import BatchUnitPolicy
from database import batch_pipeline_coalescing as rows
from database.batch_pipeline_coalescing_identity import digest
from database.batch_pipeline_staging import reap_one
from tests.unit.test_batch_pipeline_audio import pcm
from tests.unit.test_batch_pipeline_scheduler import MemoryStore, MemoryTransaction, item

# Load the supervisor once during collection, outside per-test call CPU accounting.
from utils.batch_pipeline import serving, upload_coalescing
from utils.batch_pipeline.artifacts import ProtectionContext
from utils.batch_pipeline.go_transport import AdmissionFailure, GoAdmissionUnavailable
from utils.batch_pipeline.upload_coalescing import _pack, _unpack, member_status, queued
from utils.metrics import OMI_FALLBACK_TOTAL
from utils.sync.upload_response_attribution import attribute


def store():
    result = MemoryStore()
    result.namespace = 'batch_pipeline_test_coalescing'
    result.rows['coalesce_quota', 'global'] = {'groups': 0, 'owners': {}, 'last_scan_at': 10}
    return result


@pytest.fixture
def serving_module():
    # Shared import setup is excluded from the per-test call-phase CPU budget.
    from utils.batch_pipeline import serving

    return serving


@pytest.mark.asyncio
async def test_supervisor_drains_existing_holds_while_producer_off(monkeypatch, serving_module):
    serving = serving_module
    monkeypatch.setenv('BATCH_PIPELINE_UPLOAD_COALESCING_ENABLED', 'false')
    monkeypatch.setenv('BATCH_PIPELINE_SERVING_ENABLED', 'true')
    service = serving.Serving(store())
    service.reconcile_async = AsyncMock()
    service.dispatch_recovery = Mock()
    service.projector = SimpleNamespace(sweep=Mock(), has_async_followups=False, owes_drains=False)
    monkeypatch.setattr(serving, 'current_stage', lambda: 'dev')
    monkeypatch.setattr(serving, 'serving_for_stage', lambda stage: service)
    monkeypatch.setattr(serving, 'drain_recordings', AsyncMock(return_value=0))
    seen = []

    async def drain_existing(target, *, leader):
        assert target is service.store
        seen.append(target)
        runtime[0].set()
        return 0

    monkeypatch.setattr(upload_coalescing, 'drain', drain_existing)
    runtime = serving.start_serving_from_env()
    try:
        await asyncio.wait_for(runtime[1], timeout=5)
    finally:
        await serving.stop_serving(runtime)
    assert seen == [service.store]


def member(name, start=100, **changes):
    work = item('hold-' + name, owner='owner')
    return {
        'owner_id': 'owner',
        'owner_key': 'owner-hash',
        'conversation_id': 'recording',
        'privacy_generation': 0,
        'content_id': name,
        'job_id': 'bp_' + name,
        'item': asdict(work),
        'uri': 'gs://synthetic/object#1',
        'bytes': 100,
        'files': 1,
        'filenames': [name],
        'seconds': 10,
        'start': start,
        'end': start + 10,
        'original_units': 1,
        'lane': 'fresh',
        'hold_seconds': 60,
        **changes,
    }


def group(s):
    return next(v for (table, _), v in s.rows.items() if table == 'coalesce_groups')


@pytest.mark.parametrize(
    'value,expected', [(None, False), ('false', False), ('1', False), ('on', False), ('true', True), (' TRUE ', True)]
)
def test_only_explicit_true_enables_new_holds(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv('BATCH_PIPELINE_UPLOAD_COALESCING_ENABLED', raising=False)
    else:
        monkeypatch.setenv('BATCH_PIPELINE_UPLOAD_COALESCING_ENABLED', value)
    assert config.enabled() is expected


@pytest.mark.parametrize(
    'deadline,reserve,expected',
    [
        (None, None, 0),
        (600, None, 0),
        (600, 100, 60),
        (440, 100, 40),
        (400, 100, 0),
        (399, 100, 0),
        (float('nan'), 1, 0),
        (600, -1, 0),
    ],
)
def test_real_stale_budget_never_guessed_or_reset(deadline, reserve, expected):
    assert config.hold_seconds(deadline=deadline, reserve=reserve, now=300) == expected
    assert config.hold_seconds(now=300, batch_pre_unit=True) == 60


def test_reordered_duplicate_uploads_seal_one_fixed_deadline(monkeypatch):
    from tests.support.firestore_read_pair import paired

    s = store()
    with paired(monkeypatch, 'owner') as state:
        assert rows.enqueue(s, member('later', 120), 'record-key', 10) == 'bp_later'
        assert state.outcome == 'batch'
    rows.note_scan(s, producer_enabled=True, scan=scanner(s, now=30).guard())
    assert rows.enqueue(s, member('earlier', 100), 'record-key', 30) == 'bp_earlier'
    before = deepcopy(s.rows)
    with paired(monkeypatch, 'owner') as state:
        assert rows.enqueue(s, member('later', 120), 'record-key', 50) == 'bp_later'
        assert state.outcome == 'retry'
    assert s.rows == before
    assert group(s)['release_by'] == 70
    assert rows.claim(s, group(s)['id'], 69.9, producer_enabled=True) is None
    sealed = rows.claim(s, group(s)['id'], 70, producer_enabled=True)
    assert [m['content_id'] for m in sealed['members']] == ['earlier', 'later']
    assert rows.claim(s, sealed['id'], 71, producer_enabled=True) is None
    assert rows.enqueue(s, member('next', 140), 'record-key', 71) == 'wait'


@pytest.mark.asyncio
async def test_coalescing_wait_keeps_one_second_retry(monkeypatch, tmp_path):
    monkeypatch.setenv('BATCH_PIPELINE_UPLOAD_COALESCING_ENABLED', 'true')
    monkeypatch.setattr(rows, 'enqueue', Mock(return_value='wait'))
    response = await upload_coalescing.offer(
        store(),
        SimpleNamespace(stage_audio=Mock(return_value='gs://synthetic/audio#1')),
        item('seed', owner='owner'),
        arguments={
            'uid': 'owner',
            'job_id': 'job',
            'content_id': 'content',
            'paths': [pcm(tmp_path, 1750000100, 16000)],
            'lane': 'fresh',
            'source': 'omi',
            'should_lock': False,
            'conversation_id': 'recording',
            'client_device_id': 'pendant',
            'client_platform': 'ios',
            'intake_context': {'recording_session_id': 'session'},
        },
        context=ProtectionContext('standard', 0),
        language='en',
        policy=BatchUnitPolicy(batch_enabled=True),
    )
    assert response.status_code == 503
    assert json.loads(response.body)['code'] == 'sync_batch_unavailable'
    assert response.headers['Retry-After'] == '1'
    assert attribute(response) == ('503', 'sync_batch_unavailable', 'coalescing_wait', '-')


def test_overlap_is_not_timestamp_dedup_and_releases_predecessor():
    s = store()
    rows.enqueue(s, member('first'), 'key', 10)
    assert rows.enqueue(s, member('different-bytes', 105), 'key', 11) == 'wait'
    assert group(s)['release_by'] == 11
    assert len(group(s)['members']) == 1
    assert ('content', 'owner/different-bytes') not in s.rows


def test_global_and_per_owner_quotas_decline_without_claiming_upload(monkeypatch):
    monkeypatch.setattr(config, 'MAX_OWNER_GROUPS', 1)
    s = store()
    rows.enqueue(s, member('first'), 'key1', 10)
    assert rows.enqueue(s, member('second'), 'key2', 11) is None
    assert ('content', 'owner/second') not in s.rows
    assert s.rows['coalesce_quota', 'global']['groups'] == 1


def test_missing_or_stalled_drainer_does_not_accept_new_custody():
    s = store()
    assert rows.enqueue(s, member('first'), 'key', 16) is None
    del s.rows['coalesce_quota', 'global']
    assert rows.enqueue(s, member('first'), 'key', 10) is None
    rows.note_scan(s, producer_enabled=False, scan=scanner(s, now=10).guard())
    assert ('coalesce_quota', 'global') not in s.rows
    rows.note_scan(s, producer_enabled=True, scan=scanner(s, now=10).guard())
    assert rows.enqueue(s, member('first'), 'key', 11) == 'bp_first'


def test_scan_cursor_survives_restart_and_rejects_stale_scanners():
    s = store()
    assert rows.scan_position(s, scan=scanner(s).guard()) == (0, None)
    boundary = {'scan_at': 70.0, 'id': 'synthetic-boundary'}
    rows.advance_scan(s, 0, boundary, scan=scanner(s).guard())
    restarted = store()
    restarted.rows = deepcopy(s.rows)
    assert rows.scan_position(restarted, scan=scanner(restarted).guard()) == (1, boundary)
    rows.advance_scan(restarted, 0, {'scan_at': 20.0, 'id': 'stale'}, scan=scanner(restarted).guard())
    assert rows.scan_position(restarted, scan=scanner(restarted).guard()) == (1, boundary)
    rows.advance_scan(restarted, 1, None, scan=scanner(restarted).guard())
    assert rows.scan_position(restarted, scan=scanner(restarted).guard()) == (2, None)
    empty = MemoryStore()
    rows.advance_scan(empty, 0, None, scan=scanner(empty).guard())
    assert ('coalesce_quota', 'global') not in empty.rows


def test_off_restart_keeps_individual_mode_even_if_enabled_again():
    s = store()
    rows.enqueue(s, member('first'), 'key', 10)
    rows.enqueue(s, member('second', 120), 'key', 11)
    first = rows.claim(s, group(s)['id'], 12, producer_enabled=False)
    assert first['mode'] == 'individual'
    resumed = rows.claim(s, first['id'], first['lease_until'] + 1, producer_enabled=True)
    assert resumed['mode'] == 'individual'
    with pytest.raises(ValueError, match='lease lost'):
        s.run(lambda tx: rows.guard(tx, first, 13))


def test_off_after_merged_admission_never_splits_immutable_units():
    s = store()
    rows.enqueue(s, member('first'), 'key', 10)
    merged_id = 'bp_' + digest([group(s)['id'], 'merged'])
    s.rows['intakes', merged_id] = {'owner_id': 'owner', 'segment_ids': ['persisted-unit']}
    claimed = rows.claim(s, group(s)['id'], 11, producer_enabled=False)
    assert claimed['mode'] == 'merged'


def test_crash_between_admission_and_fanout_replays_targets_once():
    s = store()
    rows.enqueue(s, member('first'), 'key', 10)
    rows.enqueue(s, member('second', 120), 'key', 11)
    claimed = rows.claim(s, group(s)['id'], 70, producer_enabled=True)
    s.rows['intakes', 'bp_merged'] = {'owner_id': 'owner', 'segment_ids': ['unit']}
    resumed = rows.claim(s, claimed['id'], 191, producer_enabled=True)
    from database.batch_pipeline_staging import artifact_id

    for m in resumed['members']:
        s.rows['artifacts', artifact_id(m['item']['segment_id'], m['uri'])] = {
            'uri': m['uri'],
            'segment_id': m['item']['segment_id'],
        }
    rows.finish(s, resumed, ['bp_merged', 'bp_merged'], 192)
    assert s.rows['coalesce_quota', 'global']['groups'] == 0
    assert 'scan_at' not in group(s)
    assert s.rows['intakes', 'bp_first']['coalesce_target'] == 'bp_merged'
    assert s.rows['intakes', 'bp_second']['coalesce_target'] == 'bp_merged'
    assert rows.claim(s, resumed['id'], 1000, producer_enabled=True) is None
    assert s.rows['coalesce_sources', 'hold-first']['uri'] == 'gs://synthetic/object#1'


def test_fanout_cannot_complete_from_missing_target_or_partial_set():
    s = store()
    rows.enqueue(s, member('first'), 'key', 10)
    claimed = rows.claim(s, group(s)['id'], 70, producer_enabled=True)
    with pytest.raises(ValueError, match='complete'):
        rows.finish(s, claimed, [], 71)
    with pytest.raises(ValueError, match='missing'):
        rows.finish(s, claimed, ['bp_missing'], 71)
    assert group(s)['state'] == 'sealed'
    assert s.rows['coalesce_quota', 'global']['groups'] == 1


GO_HANDLE = 'bp_go_' + 'd' * 64


def held_by_go(**changes):
    """One sealed individual group whose upload Go holds, with the stored original."""
    from database.batch_pipeline_staging import artifact_id

    s = store()
    rows.enqueue(s, member('first'), 'key', 10)
    artifact = artifact_id('hold-first', 'gs://synthetic/object#1')
    s.rows['artifacts', artifact] = {'uri': 'gs://synthetic/object', 'segment_id': 'hold-first', 'kind': 'audio'}
    s.rows['content', 'owner/first'] = {'engine': 'go', 'job_id': GO_HANDLE, 'status': 'go_session_receipt', **changes}
    return s, group(s)['id'], artifact


@pytest.mark.asyncio
async def test_a_group_go_holds_closes_on_its_receipt_without_python_work(monkeypatch):
    monkeypatch.delenv('BATCH_PIPELINE_UPLOAD_COALESCING_ENABLED', raising=False)
    s, group_id, artifact = held_by_go()
    content = deepcopy(s.rows['content', 'owner/first'])
    custody = {key: deepcopy(s.rows[key]) for key in (('artifacts', artifact), ('coalesce_sources', 'hold-first'))}
    artifacts, admit_upload = Mock(), AsyncMock()
    read_receipt = Mock(wraps=rows._go_receipt)
    monkeypatch.setattr(rows, '_go_receipt', read_receipt)

    assert await upload_coalescing.drain_group(s, artifacts, group_id, admit_upload=admit_upload, now=70)
    assert read_receipt.call_count == 1  # finish reuses the receipt the drain read
    artifacts.fetch_audio.assert_not_called()
    admit_upload.assert_not_called()
    assert group(s)['state'] == 'done' and 'scan_at' not in group(s)
    assert s.rows['coalesce_quota', 'global'] == {'groups': 0, 'owners': {}, 'last_scan_at': 10}
    assert s.rows['content', 'owner/first'] == content
    # Closing never schedules a deletion of the held audio.
    assert {key: s.rows[key] for key in custody} == custody
    assert not await upload_coalescing.drain_group(s, artifacts, group_id, admit_upload=admit_upload, now=1000)
    assert {key for table, key in s.rows if table == 'intakes'} == {'bp_first'}

    intake = s.rows['intakes', 'bp_first']
    assert intake['coalesce_target'] == GO_HANDLE
    assert intake['expires_at'] == datetime.fromtimestamp(70, timezone.utc) + timedelta(days=45)
    monkeypatch.setattr(upload_coalescing.go_session, 'status', lambda *_: {'job_id': GO_HANDLE, 'status': 'completed'})
    read_status = Mock()
    assert member_status(s, 'owner', intake, read_status) == {'job_id': 'bp_first', 'status': 'completed'}
    read_status.assert_not_called()


@pytest.mark.parametrize(
    'reply, reason',
    [
        (None, 'unconfigured'),
        (AdmissionFailure.TIMEOUT, 'timeout'),
        (AdmissionFailure.TRANSPORT, 'connection_error'),
        (AdmissionFailure.UNAUTHORIZED, 'auth_error'),
        (AdmissionFailure.HTTP, 'http_error'),
        ({'job_id': 'bp_go_' + 'e' * 64}, 'malformed'),
        (AdmissionFailure.GONE, 'unavailable'),
    ],
)
def test_an_unreadable_go_status_answers_queued_and_is_counted(monkeypatch, reply, reason):
    monkeypatch.delenv('GO_BATCH_WORKERD_URL', raising=False)
    monkeypatch.delenv('GO_BATCH_SESSION_EDGE_KEY', raising=False)
    if reply is not None:

        def call(*_args, **_kwargs):
            if isinstance(reply, dict):
                return reply
            raise GoAdmissionUnavailable('synthetic outage', reason=reply)

        monkeypatch.setattr(upload_coalescing.go_session, '_call', call)
    s = store()
    intake = {**member('first'), 'coalesce_group': 'group', 'coalesce_target': GO_HANDLE}
    counted = OMI_FALLBACK_TOTAL.labels(
        component='sync_dispatch', from_mode='go_status', to_mode='queued', reason=reason, outcome='degraded'
    )
    before = counted._value.get()
    assert member_status(s, 'owner', intake, Mock()) == queued(intake)
    assert counted._value.get() == before + 1


def test_a_go_job_that_go_no_longer_has_answers_queued_and_is_counted(monkeypatch):
    monkeypatch.setattr(upload_coalescing.go_session, '_call', lambda *_a, **_k: None)  # Go's 404 or 410
    s = store()
    intake = {**member('first'), 'coalesce_group': 'group', 'coalesce_target': GO_HANDLE}
    counted = OMI_FALLBACK_TOTAL.labels(
        component='sync_dispatch', from_mode='go_status', to_mode='queued', reason='input_missing', outcome='degraded'
    )
    before = counted._value.get()
    assert member_status(s, 'owner', intake, Mock()) == queued(intake)
    assert counted._value.get() == before + 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'content',
    [
        {'engine': 'python'},
        {'status': 'processing'},
        {'status': 'owner_cancelled'},
        {'job_id': 'bp_first'},
        {'job_id': None},
    ],
)
async def test_only_a_committed_go_receipt_closes_a_group(monkeypatch, content):
    monkeypatch.delenv('BATCH_PIPELINE_UPLOAD_COALESCING_ENABLED', raising=False)
    s, group_id, _ = held_by_go(**content)
    artifacts = Mock()
    artifacts.fetch_audio.side_effect = TimeoutError
    with pytest.raises(TimeoutError):  # the ordinary drain, which needs the audio
        await upload_coalescing.drain_group(s, artifacts, group_id, admit_upload=AsyncMock(), now=70)
    with pytest.raises(ValueError, match='target intake missing'):
        rows.finish(s, group(s), [GO_HANDLE], 71)
    assert group(s)['state'] == 'sealed'
    assert s.rows['coalesce_quota', 'global']['groups'] == 1


@pytest.mark.parametrize('address', ['other/first', 'owner/second'])
def test_an_unrelated_go_receipt_leaves_the_sealed_group_untouched(address):
    s = store()
    rows.enqueue(s, member('first'), 'key', 10)
    s.rows['content', address] = {'engine': 'go', 'job_id': GO_HANDLE, 'status': 'go_session_receipt'}
    claimed = rows.claim(s, group(s)['id'], 70, producer_enabled=False)
    before = deepcopy(s.rows)

    assert rows.go_receipts(s, claimed) == {}
    with pytest.raises(ValueError, match='target intake missing'):
        rows.finish(s, claimed, [GO_HANDLE], 71)
    assert s.rows == before


def test_a_merged_group_never_closes_on_a_go_receipt():
    s, group_id, _ = held_by_go()
    claimed = rows.claim(s, group_id, 70, producer_enabled=True)
    assert claimed['mode'] == 'merged' and rows.go_receipts(s, claimed) == {}
    with pytest.raises(ValueError, match='target intake missing'):
        rows.finish(s, claimed, [GO_HANDLE], 71)


def test_revocation_blocks_join_seal_and_fanout(monkeypatch):
    s = store()
    rows.enqueue(s, member('first'), 'key', 10)

    def denied(*args, **kwargs):
        from database.batch_pipeline_privacy import BatchPrivacyBlocked

        raise BatchPrivacyBlocked('synthetic_revocation')

    monkeypatch.setattr(MemoryTransaction, 'check_privacy', denied)
    from database.batch_pipeline_privacy import BatchPrivacyBlocked

    with pytest.raises(BatchPrivacyBlocked):
        rows.enqueue(s, member('second', 120), 'key', 11)
    with pytest.raises(BatchPrivacyBlocked):
        rows.claim(s, group(s)['id'], 70, producer_enabled=True)
    assert ('content', 'owner/second') not in s.rows


def test_precise_open_is_idempotent_owner_scoped_and_does_not_promote_priority():
    s = store()
    rows.enqueue(s, member('first'), 'key', 10)
    assert rows.release_for_open(s, 'foreign', 'bp_first', 12) is False
    assert group(s)['release_by'] == 70
    assert rows.release_for_open(s, 'owner', 'bp_first', 12)
    assert rows.release_for_open(s, 'owner', 'bp_first', 13)
    assert group(s)['release_by'] == 12
    assert group(s)['members'][0]['lane'] == 'fresh'
    assert 'priority' not in group(s)


def test_member_receipt_waits_for_all_group_persistence():
    s = store()
    m = member('first')
    m.update(coalesce_group='group', coalesce_target='bp_merged')
    s.rows['intakes', m['job_id']] = deepcopy(m)
    s.rows['content', 'owner/first'] = {'job_id': m['job_id'], 'status': 'processing'}
    status = {
        'job_id': 'bp_merged',
        'status': 'processing',
        'total_files': 2,
        'total_segments': 2,
        'processed_segments': 1,
        'failed_segments': 1,
        'result': {'held_segments': 1},
    }
    assert member_status(s, 'owner', m, lambda *a: status)['result'] is None
    assert member_status(s, 'owner', m, lambda *a: status)['processed_segments'] == 0
    status.update(
        status='completed',
        failed_segments=0,
        result={
            'total_segments': 2,
            'failed_segments': 0,
            'new_memories': ['recording'],
            'updated_memories': [],
            'errors': [],
        },
    )
    mapped = member_status(s, 'owner', m, lambda *a: status)
    assert mapped['job_id'] == 'bp_first'
    assert mapped['total_segments'] == mapped['processed_segments'] == 1
    assert mapped['result']['total_segments'] == 1
    assert 'expires_at' in s.rows['intakes', m['job_id']]
    assert s.rows['content', 'owner/first']['status'] == 'completed'


@pytest.mark.parametrize('gap', [1, 11])
def test_raw_custody_roundtrip_uses_existing_decoder_and_preserves_original_bytes(tmp_path, gap):
    paths = []
    original = []
    for index in range(2):
        path = tmp_path / f'audio_synthetic_pcm16_16000_1_fs160_{1700000000 + index * gap}.bin'
        frame = struct.pack('<h', 1000 + index) * 160
        data = (struct.pack('<I', len(frame)) + frame) * 100
        path.write_bytes(data)
        paths.append(str(path))
        original.append(data)
    packed = _pack(paths, {'uid': 'synthetic'})
    assert packed is not None
    body, size, start, end, seconds, count, names, source_frames = packed
    assert seconds == 1 + gap and count == 1
    assert source_frames == 32000
    assert [__import__('pathlib').Path(path).read_bytes() for path in paths] == original
    destination = tmp_path / 'recovered'
    destination.mkdir()
    arguments, recovered = _unpack(body, destination)
    assert arguments == {'uid': 'synthetic'}
    assert [__import__('pathlib').Path(path).read_bytes() for path in recovered] == original
    package = json.loads(body)
    package['files'][0]['name'] = '../escape.bin'
    with pytest.raises(ValueError, match='path'):
        _unpack(json.dumps(package).encode(), destination)
