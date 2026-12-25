"""Synthetic retry partial through actual registration, transactional fences and wake."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from config.record_audio import require_record_audio_barrier
from database.batch_pipeline_privacy import privacy_owner_key
from database.record_partial import update_run
from tests.unit import test_record_retry_partial as first
from tests.unit.test_record_retry_partial import store  # noqa: F401
from utils.batch_pipeline import record_retry_next as next_wal, record_partial
from utils.batch_pipeline.record_partial_audio import digest, RATE, missing_units

WAL = 'c' * 64
START = first.START.timestamp()
PROOF: dict[str, Any] = dict(
    audio_start=START + 8,
    audio_end=START + 10,
    proof_sha256='a' * 64,
    audio_spans=[dict(capture=START + 8, samples=2 * RATE)],
)
REQUEST: dict[str, Any] = {**first.REQ, 'content_id': WAL, 'audio_start': START + 8, 'audio_end': START + 10}
ANOTHER: dict[str, Any] = {**REQUEST, 'content_id': 'd' * 64}
CONTENT = digest(['1' * 64, 1, 0, '2' * 64])
IDS = [digest([CONTENT, i]) for i in range(2)]
INTAKE = ('batch_pipeline_dev_intakes', 'bp_' + CONTENT)
LEDGER = (*first.USER, 'sync_content_ledger_dev', CONTENT)
CHILD = ('batch_pipeline_dev_jobs', IDS[1])
PRIVACY = ('batch_pipeline_privacy', privacy_owner_key(first.UID))


@pytest.fixture
def settled(store):
    candidate = first.retry.prepare(store, **first.REQ)
    assert candidate and first.retry.commit(store, candidate, **first.PROOF)
    rows = store.client.rows
    row, job = rows[first.ROW], rows[first.JOB]
    assert next_wal.prepare(store, **REQUEST) is None
    row['record_projection_revision'] = 1
    coverage = [{'start': round(first.PROOF['audio_start'] * RATE), 'end': round(first.PROOF['audio_end'] * RATE)}]
    run = dict(
        fingerprint='1' * 64,
        generation=1,
        page=1,
        units=2,
        coverage=coverage,
        plan_digest='2' * 64,
        complete=True,
        inventory_changed_at=START,
        next_inventory_at=START + 3600,
    )
    assert update_run(store, job, require_record_audio_barrier(row), None, run, now=START + 1, applied=True)
    rows[INTAKE] = dict(
        owner_id=first.UID,
        conversation_id=first.CID,
        content_id=CONTENT,
        record_partial_parent=first.SEGMENT,
        record_partial_generation=1,
        record_partial_page=0,
        record_partial_content=CONTENT,
        segment_ids=IDS,
    )
    rows[LEDGER] = dict(status='completed', job_id=INTAKE[1], dispatch_protocol='batch_v1')
    for segment in IDS:
        rows['batch_pipeline_dev_jobs', segment] = dict(
            state='committed',
            segment_id=segment,
            owner_id=first.UID,
            conversation_id=first.CID,
            privacy_generation=job['privacy_generation'],
            projection_binding=dict(
                owner_id=first.UID,
                job_id=INTAKE[1],
                content_id=CONTENT,
                segment_ids=IDS,
                privacy_generation=job['privacy_generation'],
                target_conversation_id=first.CID,
                native_record=True,
                record_origin=True,
                private_cloud_sync_enabled=True,
                data_protection_level='enhanced',
                client_device_id='phone',
                client_platform='ios',
                source='omi',
                partial_record=True,
            ),
        )
    return rows


@pytest.mark.parametrize('retired', [False, True])
def test_wakes_same_coordinator_preserving_applied_coverage(store, settled, retired):
    job = settled[first.JOB]
    if retired:
        job['state'] = 'partial_retired'
        job['partial_run']['retired_at'] = START
    before = deepcopy(settled)
    candidate = next_wal.prepare(store, **REQUEST)
    assert candidate and next_wal.check_authority(store, candidate)
    assert candidate.started_at == candidate.row['started_at'] == first.START
    assert candidate.finished_at == candidate.row['finished_at'] == first.END
    for field in ('start', 'end'):
        assert candidate.row['record_retry_current_' + field] == before[first.ROW]['recorded_' + field]
    assert candidate.row['privacy_generation'] == job['privacy_generation']
    assert not next_wal.prepare(store, **REQUEST)
    assert not update_run(
        store, job, require_record_audio_barrier(settled[first.ROW]), job['partial_run'], {}, now=START + 3
    )
    assert next_wal.commit(store, candidate, **PROOF)
    changed = deepcopy(settled)
    run = settled[first.JOB]['partial_run']
    assert run['coverage'] == before[first.JOB]['partial_run']['coverage'] == candidate.row['record_retry_coverage']
    assert run['complete'] and run['generation'] == 1 and run['page'] == 1 and run['fingerprint'] == '1' * 64
    assert 'retired_at' not in run and 'retry_nonce' not in run
    assert settled[first.JOB]['state'] == 'record_pending'
    assert settled[first.JOB]['available_at'] == run['next_inventory_at'] <= datetime.now(timezone.utc).timestamp()
    end = datetime.fromtimestamp(PROOF['audio_end'], timezone.utc)
    assert settled[first.ROW]['finished_at'] == settled[first.ROW]['recorded_end'] == end
    assert settled[first.JOB]['record_snapshot']['finished_at'] == end
    require_record_audio_barrier(settled[first.ROW])
    assert settled[first.ROW]['started_at'] == before[first.ROW]['started_at']
    assert settled[first.ROW]['record_audio_partial']['generation'] == 1
    assert {k: v for k, v in settled.items() if k not in (first.ROW, first.JOB)} == {
        k: v for k, v in before.items() if k not in (first.ROW, first.JOB)
    }
    assert not next_wal.commit(store, candidate, **PROOF)
    assert not next_wal.prepare(store, **REQUEST)
    assert not next_wal.prepare(store, **ANOTHER)
    assert settled == changed
    units, _ = missing_units([(START + 1, 9, [dict(start_frame=0, offset_frame=0, frames=9 * RATE)])], run['coverage'])
    assert len(units) == 1 and units[0][:2] == (round((START + 8) * RATE) / RATE, 2)


def test_aged_repair_keeps_top_level_identity(store, settled):
    del settled[first.ROW]['record_audio_partial']['retry_proof_sha256']
    settled[first.ROW]['record_audio_partial']['repair_attempted_at'] = first.NOW
    assert next_wal.prepare(store, **REQUEST)


@pytest.mark.parametrize(
    'key,patch',
    [
        (first.ROW, {'record_retry_partial': None}),
        (first.ROW, {'record_upload_revision': 5}),
        (first.SESSION, {'uid': 'other'}),
        (first.SESSION, {'record_retry_window': {'start': first.START, 'end': first.END + timedelta(seconds=1)}}),
        (first.ROW, {'recorded_end': first.END}),
        (first.ROW, {'record_upload_revision': None}),
        (first.SESSION, {'listen_producer_token': 'other'}),
        (first.ROW, {'deleted': True}),
        (first.ROW, {'private_cloud_sync_enabled': False}),
        (first.ROW, {'client_device_id': 'other'}),
        (first.USER, {'private_cloud_sync_enabled': False}),
        (first.OWNER, {'batch_engine': 'go', 'batch_engine_epoch': 1}),
        (first.JOB, {'partial_coordinator': False}),
        (first.JOB, {'state': 'committed'}),
        (first.JOB, {'policy': {'provider_reason': 'byok'}}),
        (PRIVACY, {'generation': 1}),
        (PRIVACY, {'purging': True}),
        (CHILD, {'owner_id': 'other'}),
        (CHILD, {'state': 'ready'}),
        (CHILD, {'privacy_generation': 1}),
        (LEDGER, {'status': 'processing'}),
        (INTAKE, {'record_partial_generation': 2}),
        (INTAKE, {'segment_ids': IDS[:1]}),
    ],
)
@pytest.mark.parametrize('late', [False, True])
def test_refuse_before_and_after_reserving(store, settled, key, patch, late):
    c = next_wal.prepare(store, **REQUEST) if late else None
    settled.setdefault(key, {}).update(patch)
    before = deepcopy(settled)
    if late:
        assert c and not next_wal.check_authority(store, c)
        assert not next_wal.commit(store, c, **PROOF)
    else:
        assert not next_wal.prepare(store, **REQUEST)
    assert settled == before


@pytest.mark.parametrize('patch', [{'complete': False}, {'coverage': []}, {'generation': 2}, {'page': 0}, {'units': 0}])
def test_incomplete_or_invalid_generation_does_not_move(store, settled, patch):
    settled[first.JOB]['partial_run'].update(patch)
    before = deepcopy(settled)
    assert not next_wal.prepare(store, **REQUEST)
    assert settled == before


@pytest.mark.parametrize(
    'patch',
    [
        {'audio_start': START + 8.125},
        {'audio_start': START + 7.5},
        {'audio_start': START + 0.25, 'audio_end': START + 0.5},
        {'audio_end': first.END.timestamp() + 0.001},
        {'audio_start': float('nan')},
        {'audio_end': START + 999},
        {'proof_sha256': 'f' * 64},
    ],
)
def test_no_overlap_or_proof_replay(store, settled, patch):
    c = next_wal.prepare(store, **REQUEST)
    before = deepcopy(settled)
    assert c and not next_wal.commit(store, c, **{**PROOF, **patch})
    assert settled == before


@pytest.mark.parametrize('patch', [{'generation': 2}, {'applied_generation': 0}, {'retry_proof_sha256': '0' * 64}])
def test_changed_proof_or_generations_block_reservation(store, settled, patch):
    settled[first.ROW]['record_audio_partial'].update(patch)
    assert not next_wal.prepare(store, **REQUEST)


def test_mismatched_producer_window_blocks_a_claim(store, settled):
    settled[first.ROW]['listen_batch_producer']['retry_window_end'] += timedelta(seconds=1)
    assert not next_wal.prepare(store, **REQUEST)


def test_recheck_child_device_before_commit(store, settled):
    c = next_wal.prepare(store, **REQUEST)
    settled[CHILD]['projection_binding']['client_device_id'] = 'other'
    assert c and not next_wal.check_authority(store, c)
    assert not next_wal.commit(store, c, **PROOF)


def test_expired_reservation_cannot_overwrite_a_successor(store, settled, monkeypatch):
    old = next_wal.prepare(store, **REQUEST)
    assert old

    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return old.lease_expires_at + timedelta(seconds=5)

    monkeypatch.setattr(next_wal, 'datetime', Later)
    successor = next_wal.prepare(store, **ANOTHER)
    assert successor and successor.nonce != old.nonce
    assert not next_wal.commit(store, old, **PROOF)
    assert next_wal.commit(store, successor, **PROOF)


async def test_retired_wakes_and_real_planner_subtracts_only_prior_frames(store, settled, monkeypatch):
    from types import SimpleNamespace

    job = settled[first.JOB]
    job['state'] = 'partial_retired'
    job['partial_run']['retired_at'] = START
    c = next_wal.prepare(store, **REQUEST)
    assert c and next_wal.commit(store, c, **PROOF)
    now = datetime.now(timezone.utc).timestamp()
    plans = []

    def stage(seed, plan, **kwargs):
        plans.append(plan)
        return 'test-plan'

    artifacts = SimpleNamespace(authorize=lambda seed: None, key_for_owner=lambda uid: None, stage_record_plan=stage)

    def read(*args, **kwargs):
        yield START + 1, 9, [dict(start_frame=0, offset_frame=0, frames=RATE * 9)]

    monkeypatch.setattr(record_partial, 'list_audio_chunks', lambda *a, **kw: [{'path': 'synthetic', 'generation': 1}])
    assert await record_partial.drain_partial(
        store, settled[first.JOB], settled[first.ROW], None, artifacts, read, now=now
    ) == {'outcome': 'partial'}
    run = settled[first.JOB]['partial_run']
    assert run['generation'] == 2 and run['complete'] is False and run['page'] == 0
    assert plans[0]['prior_coverage'] == job['partial_run']['coverage']
    assert plans[0]['units'][0][2] == [dict(start_frame=0, offset_frame=7 * RATE, frames=2 * RATE)]
    assert settled[first.ROW]['record_audio_partial']['applied_generation'] == 1
    assert next_wal.prepare(store, **ANOTHER) is None


@pytest.mark.parametrize('aged', [False, True])
async def test_interrupted_storage_blocks_hourly_or_aged_poll_until_commit(store, settled, monkeypatch, aged):
    from types import SimpleNamespace

    candidate = next_wal.prepare(store, **REQUEST)
    assert candidate
    now = candidate.lease_expires_at.timestamp() + 90000
    row, job = settled[first.ROW], settled[first.JOB]
    if aged:
        from database.record_partial import finish_partial
        import time

        proof = dict(namespace='prod-omi-backend', captured_at=time.time(), pods={}, resource_version='synthetic')
        assert (
            finish_partial(store, '/'.join(first.ROW), reason='tail_lagging', proof=proof, now=now, retry_aged=True)
            == 'partial_finished'
        )
        row, job = settled[first.ROW], settled[first.JOB]
        assert job['partial_run']['next_inventory_at'] == now
        assert 'retry_proof_sha256' not in row['record_audio_partial']
    monkeypatch.delenv('SYNC_RECORD_RETRY_PARTIAL_KEY', raising=False)
    before = deepcopy(settled)

    def no_read(*args, **kwargs):
        pytest.fail('attempted to plan unverified storage')

    monkeypatch.setattr(record_partial, 'list_audio_chunks', no_read)
    for attempt in (now, now + 3600):
        assert await record_partial.drain_partial(store, job, row, None, SimpleNamespace(), no_read, now=attempt) == {
            'outcome': 'partial'
        }
    assert before == settled
    require_record_audio_barrier(row)
    assert job['partial_run']['complete'] and row['record_audio_partial']['applied_generation'] == 1

    from utils.batch_pipeline import live

    monkeypatch.setenv('BATCH_PIPELINE_RECORD_PROTOCOL_READY', 'true')
    monkeypatch.setattr(live.time, 'time', lambda: now)
    monkeypatch.setattr(live, 'create_storage_client', lambda: None)
    monkeypatch.setattr(live, 'create_artifact_store', lambda *a: None)
    monkeypatch.setattr(store, 'due_records', lambda *args, **kwargs: [(job['segment_id'], now)])
    assert not await live.drain_recordings(store)
    assert settled[first.JOB]['available_at'] == now + 3600
    assert settled[first.JOB]['partial_run'] == before[first.JOB]['partial_run']

    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromtimestamp(now + 3601, timezone.utc)

    monkeypatch.setattr(next_wal, 'datetime', Later)
    successor = next_wal.prepare(store, **REQUEST)
    assert successor and successor.nonce != candidate.nonce
    assert not next_wal.commit(store, candidate, **PROOF)
    assert next_wal.commit(store, successor, **PROOF)
    assert 'retry_nonce' not in settled[first.JOB]['partial_run']


@pytest.mark.parametrize('left, right', [(1, 2), (7.75, 8.01), (0, 0.5), (10, 181)])
def test_stale_or_rebundled_ranges_leave_no_nonce_or_poll_change(store, settled, left, right):
    before = deepcopy(settled)
    assert next_wal.prepare(store, **{**REQUEST, 'audio_start': START + left, 'audio_end': START + right}) is None
    assert before == settled
