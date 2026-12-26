"""Admission protocol fencing and rollback with synthetic content identities."""

import asyncio
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
import json
import threading
import time
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock

import pytest

from config.policy import ProjectionPolicy
from database.batch_engine_pin import EnginePin, GoCohortRefused
from database.batch_pipeline_intake import AdmissionDisabled, admit
from database.batch_pipeline_projection import ProjectionStore
from database.batch_pipeline_store import FirestoreStore, Store
from database.sync_ledger import sync_content_ledger_ref
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from database.batch_pipeline_staging import artifact_id
from database.batch_pipeline_upload_metrics import INTAKE_SILENCE_DROPS
from utils.batch_pipeline import backlog_release, go_session, go_session_intake, intake, intake_silence
from utils.batch_pipeline.artifacts import ArtifactStore, ProtectionContext
from utils.batch_pipeline.audio import audio_unit
from utils.batch_pipeline.contracts import WorkItem, WorkResult
from utils.batch_pipeline.merge import OrderedMerge
from utils.batch_pipeline.projection import Projector
from utils.batch_pipeline.recovery_disposition import silence_payload
from utils.batch_pipeline.scheduler import Scheduler
from utils.stt import local_vad
from utils.observability import batch_rollout
from utils.sync.legacy_dark import LegacySyncMode
from utils.sync.upload_response_attribution import attribute
from config.record_audio import record_identity
from tests.unit.test_batch_pipeline_artifacts import ObjectClient
from tests.unit.test_batch_pipeline_scheduler import MemoryStore, item
from utils.batch_pipeline import intake_support
from utils.batch_pipeline.contracts import ProjectionBinding
from utils.batch_pipeline.intake import durable_status, get_durable_job_status
from utils.batch_pipeline.scheduler import owner_key


def python_intake_errors():
    """Python admission errors across every reason label."""
    return sum(
        sample.value
        for metric in batch_rollout.INTAKE.collect()
        for sample in metric.samples
        if sample.name.endswith('_total')
        and sample.labels['engine'] == 'python'
        and sample.labels['outcome'] == 'error'
    )


NAMESPACE = 'batch_pipeline_test_intake'


@pytest.fixture
def cohort(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_UID_ALLOWLIST', 'synthetic-owner')
    monkeypatch.setenv('BATCH_PIPELINE_PERCENT', '0')


def proposal(job='bp_first', segment='segment'):
    work = replace(item(segment, owner='synthetic-owner'), privacy_generation=0)
    binding = ProjectionBinding('synthetic-owner', job, 'content', (segment,))
    return [work], binding


def submit(store, works, binding, now=100):
    return admit(
        store,
        works,
        binding,
        now,
        namespace=NAMESPACE,
        intake={
            'owner_id': binding.owner_id,
            'owner_key': owner_key(binding.owner_id),
            'content_id': binding.content_id,
            'segment_ids': list(binding.segment_ids),
            'total_files': 1,
            'lane': 'backfill',
        },
    )


@pytest.mark.parametrize('marked', [True, False])
def test_retained_desktop_record_origin_admission(cohort, marked):
    store = MemoryStore()
    works, binding = proposal()
    binding = replace(
        binding, source='desktop', record_origin=True, native_record=False, target_conversation_id='capture'
    )
    target = store.rows['conversations', 'synthetic-owner/capture'] = {
        'status': 'in_progress',
        'record_lane_owner': 'batch_sync_v1',
        'record_audio_closed': True,
    }
    if marked:
        target['retained_without_transcription_at'] = None
        before = dict(store.rows)
        with pytest.raises(ValueError, match='registered record target unavailable'):
            submit(store, works, binding)
        assert store.rows == before
    else:
        assert submit(store, works, binding)['outcome'] == 'batch'


def test_pair_counts_winning_commit_once_even_when_the_job_id_is_reused(cohort, monkeypatch):
    from tests.support.firestore_read_pair import paired

    store = MemoryStore()
    for expected in ('batch', 'retry'):
        with paired(monkeypatch, 'synthetic-owner') as state:
            assert submit(store, *proposal())['outcome'] == 'batch'
            assert state.outcome == expected


def test_competing_uploads_seal_one_protocol_and_one_public_job(cohort):
    store = MemoryStore()
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda args: submit(store, *args), [proposal(), proposal('bp_second', 'other')]))
    assert outcomes[0]['job_id'] == outcomes[1]['job_id']
    assert sum(table == 'jobs' for table, _ in store.rows) == 1
    ledger = store.rows[('content', 'synthetic-owner/content')]
    assert ledger['dispatch_protocol'] == 'batch_v1'
    assert ledger['batch_pipeline']['namespace'] == NAMESPACE
    assert sum(table == 'intakes' for table, _ in store.rows) == 1


def test_rollback_retries_existing_route_but_never_admits_new_content(cohort, monkeypatch):
    store = MemoryStore()
    assert submit(store, *proposal())['outcome'] == 'batch'
    monkeypatch.setenv('BATCH_PIPELINE_ENABLED', 'false')
    assert submit(store, *proposal('bp_retry', 'retry')) == {'outcome': 'batch', 'job_id': 'bp_first'}
    works, binding = proposal('bp_new', 'new')
    with pytest.raises(AdmissionDisabled):
        submit(store, works, replace(binding, content_id='new-content'))
    assert ('jobs', 'new') not in store.rows


def test_legacy_owner_cannot_be_taken_even_when_redis_expired(cohort):
    store = MemoryStore()
    store.rows['content', 'synthetic-owner/content'] = {'status': 'processing', 'job_id': 'legacy', 'updated_at': 0}
    assert submit(store, *proposal()) == {'outcome': 'busy', 'job_id': 'legacy'}
    assert not any(table == 'jobs' for table, _ in store.rows)


@pytest.mark.parametrize('native_record', [False, True])
@pytest.mark.parametrize(
    'ledger',
    [
        {},
        {'dispatch_protocol': 'batch_v1', 'job_id': 'batch'},
        {'status': 'processing'},
        {
            'status': 'completed',
            'result': {
                'new_memories': [],
                'updated_memories': [],
                'failed_segments': 0,
                'total_segments': 1,
                'errors': [],
            },
        },
    ],
)
@pytest.mark.parametrize('obligation_source', ['unit', 'canonical', 'partial_parent'])
def test_restore_pending_record_is_fenced_before_new_admission_or_ledger_replay(
    cohort, native_record, ledger, obligation_source
):
    store = MemoryStore()
    works, binding = proposal()
    binding = replace(binding, record_origin=True, native_record=native_record, target_conversation_id='capture')
    store.rows['conversations', 'synthetic-owner/capture'] = {'discarded': True}
    segment = {
        'unit': binding.segment_ids[0],
        'canonical': record_identity(binding.owner_id, 'capture')[1],
        'partial_parent': 'partial-parent',
    }[obligation_source]
    store.rows['jobs', segment] = {'registration_origin': 'restore', 'state': 'record_pending'}
    before = dict(store.rows)
    if ledger:
        store.rows['content', 'synthetic-owner/content'] = dict(ledger)
    with pytest.raises(ValueError, match='^registered record target unavailable$'):
        admit(
            store,
            works,
            binding,
            100,
            namespace=NAMESPACE,
            intake={'record_partial_parent': segment} if obligation_source == 'partial_parent' else None,
        )
    assert {key: value for key, value in store.rows.items() if key[0] != 'content'} == before
    assert store.rows.get(('content', 'synthetic-owner/content'), {}) == ledger


@pytest.mark.parametrize('registration_origin', [None, 'capture'])
@pytest.mark.parametrize('native_record', [False, True])
@pytest.mark.parametrize('ledger_outcome', [None, 'batch', 'busy', 'completed'])
def test_ordinary_discarded_record_still_admits(
    cohort, monkeypatch, registration_origin, native_record, ledger_outcome
):
    monkeypatch.setenv('BATCH_PIPELINE_RECORD_PROTOCOL_READY', 'true')
    store = MemoryStore()
    works, binding = proposal()
    binding = replace(binding, record_origin=True, native_record=native_record, target_conversation_id='capture')
    store.rows['conversations', 'synthetic-owner/capture'] = {
        'discarded': True,
        'status': 'completed',
        'record_lane_owner': 'batch_sync_v1',
        'record_audio_closed': True,
        'relevance_decision': {'verdict': 'discard', 'decided_by': 'rule', 'reason': 'empty_transcript'},
    }
    _, segment = record_identity(binding.owner_id, 'capture')
    store.rows['jobs', segment] = {
        'state': 'record_pending',
        'registration_origin': registration_origin,
        'owner_key': owner_key(binding.owner_id),
        'merge_pending': False,
    }
    if ledger_outcome is not None:
        store.rows['content', 'synthetic-owner/content'] = {
            'batch': {'dispatch_protocol': 'batch_v1', 'job_id': 'existing'},
            'busy': {'status': 'processing', 'job_id': 'legacy'},
            'completed': {
                'status': 'completed',
                'result': {
                    'new_memories': [],
                    'updated_memories': [],
                    'failed_segments': 0,
                    'total_segments': 1,
                    'errors': [],
                },
            },
        }[ledger_outcome]
    assert submit(store, works, binding)['outcome'] == (ledger_outcome or 'batch')
    assert store.rows['conversations', 'synthetic-owner/capture']['discarded'] is True
    if ledger_outcome is None:
        assert store.rows['jobs', binding.segment_ids[0]]['projection_binding']['record_origin'] is True


def test_late_capture_admits_without_rewriting_high_watermark(cohort):
    store = MemoryStore()
    watermark = {'capture_at': 2, 'segment_id': 'committed'}
    store.rows['owners', owner_key('synthetic-owner')] = {'watermark': watermark}
    assert submit(store, *proposal())['outcome'] == 'batch'
    job = store.rows['jobs', 'segment']
    assert job['capture_at'] == 1 and job['late_capture'] and job['merge_pending']
    assert store.rows['owners', owner_key('synthetic-owner')]['watermark'] == watermark
    assert durable_status(store, 'synthetic-owner', 'bp_first')['status'] == 'queued'


def test_client_poll_redrives_historical_dead_even_after_admission_rollback(cohort, monkeypatch):
    from utils.batch_pipeline.scheduler import Scheduler

    store = MemoryStore()
    submit(store, *proposal())
    queue = Scheduler(store)
    queue.pull(100)
    store.rows['jobs', 'segment'].update(state='dead', token='', lease_until=0)
    monkeypatch.setenv('BATCH_PIPELINE_ENABLED', 'false')
    status = durable_status(store, 'synthetic-owner', 'bp_first')
    assert status['status'] == 'queued' and status['failed_segments'] == 0
    assert status['poll_after_ms'] == 3000
    assert queue.pull(9999999999)[0].item.segment_id == 'segment'
    assert sum(table == 'jobs' for table, _ in store.rows) == 1


def test_lost_admission_ack_retries_without_duplicate_queue_or_binding(cohort):
    store = MemoryStore()
    original = store.run

    def uncertain(body):
        original(body)
        raise TimeoutError('synthetic lost reply')

    store.run = uncertain
    with pytest.raises(TimeoutError):
        submit(store, *proposal())
    store.run = original
    assert submit(store, *proposal('bp_retry', 'retry'))['job_id'] == 'bp_first'
    assert sum(table == 'jobs' for table, _ in store.rows) == 1


def test_state_only_poll_skips_privacy_but_upload_and_rollback_keep_it(cohort, monkeypatch):
    from fastapi import HTTPException
    from database.batch_pipeline_privacy import BatchPrivacyBlocked
    from tests.unit.test_batch_pipeline_scheduler import MemoryTransaction

    store = MemoryStore()
    submit(store, *proposal())

    def reject(*args, **kwargs):
        raise BatchPrivacyBlocked('account_deleted')

    monkeypatch.setattr(MemoryTransaction, 'check_privacy', reject)
    answer = durable_status(store, 'synthetic-owner', 'bp_first', poll=True)
    assert answer['status'] == 'queued' and answer['result'] is None
    with pytest.raises(HTTPException) as foreign_owner:
        durable_status(store, 'other-owner', 'bp_first', poll=True)
    assert foreign_owner.value.status_code == 403
    with pytest.raises(BatchPrivacyBlocked, match='account_deleted'):
        durable_status(store, 'synthetic-owner', 'bp_first')
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"bpp_status_skip":0}')
    with pytest.raises(BatchPrivacyBlocked, match='account_deleted'):
        durable_status(store, 'synthetic-owner', 'bp_first', poll=True)


def test_state_poll_keeps_fence_when_it_may_redrive(cohort, monkeypatch):
    from database.batch_pipeline_privacy import BatchPrivacyBlocked
    from tests.unit.test_batch_pipeline_scheduler import MemoryTransaction

    store = MemoryStore()
    submit(store, *proposal())
    store.rows['jobs', 'segment'].update(state='dead', merge_pending=True)

    def reject(*args, **kwargs):
        raise BatchPrivacyBlocked('account_deleted')

    monkeypatch.setattr(MemoryTransaction, 'check_privacy', reject)
    with pytest.raises(BatchPrivacyBlocked, match='account_deleted'):
        durable_status(store, 'synthetic-owner', 'bp_first', poll=True)
    assert store.rows['jobs', 'segment']['state'] == 'dead'


def test_status_is_durable_and_completed_result_is_authoritative(cohort):
    store = MemoryStore()
    submit(store, *proposal())
    assert durable_status(store, 'synthetic-owner', 'bp_first')['status'] == 'queued'
    ledger = store.rows['content', 'synthetic-owner/content']
    completed_at = datetime(2026, 11, 22, 1, 0, tzinfo=timezone.utc)
    ledger.update(
        status='completed',
        completed_at=completed_at,
        result={'new_memories': [], 'updated_memories': [], 'failed_segments': 0, 'total_segments': 1, 'errors': []},
    )
    status = durable_status(store, 'synthetic-owner', 'bp_first')
    assert status['status'] == 'completed'
    assert status['completed_at'] == completed_at
    with pytest.raises(Exception) as error:
        durable_status(store, 'foreign-owner', 'bp_first')
    assert error.value.status_code == 403


def test_legacy_poll_has_no_new_store_or_stage_lookup(monkeypatch):
    def forbidden(*args):
        raise AssertionError('legacy poll touched durable batch store')

    monkeypatch.setattr('utils.batch_pipeline.intake.FirestoreStore', forbidden)
    monkeypatch.setattr('utils.batch_pipeline.intake.current_stage', forbidden)
    assert get_durable_job_status('legacy-uuid', 'synthetic-owner') is None


def test_expired_route_receipt_cannot_rebind_a_retained_segment(cohort):
    store = MemoryStore()
    submit(store, *proposal())
    original = dict(store.rows['jobs', 'segment']['projection_binding'])
    del store.rows['content', 'synthetic-owner/content']
    with pytest.raises(ValueError, match='immutable intake binding'):
        submit(store, *proposal('bp_relabel'))
    assert store.rows['jobs', 'segment']['projection_binding'] == original
    assert ('content', 'synthetic-owner/content') not in store.rows


def test_ordinary_binding_stays_legacy_readable_and_partial_authority_is_immutable(cohort):
    store = MemoryStore()
    works, binding = proposal()
    submit(store, works, binding)
    saved = store.rows['jobs', 'segment']['projection_binding']
    assert 'partial_record' not in saved
    # Explicit false from a newer writer is equivalent to an absent default.
    saved['partial_record'] = False
    del store.rows['content', 'synthetic-owner/content']
    assert submit(store, works, binding)['outcome'] == 'batch'
    del store.rows['content', 'synthetic-owner/content']
    with pytest.raises(ValueError, match='immutable intake binding'):
        submit(store, works, replace(binding, partial_record=True))


def test_completed_legacy_content_gets_durable_alias_without_gpu_or_redis(cohort):
    from database.batch_pipeline_intake import cache_completed

    store = MemoryStore()
    result = {
        'new_memories': ['conversation'],
        'updated_memories': [],
        'failed_segments': 0,
        'total_segments': 2,
        'errors': [],
    }
    store.rows['content', 'synthetic-owner/content'] = {'status': 'completed', 'job_id': 'old', 'result': result}
    assert cache_completed(
        store,
        'synthetic-owner',
        'content',
        'bp_cached',
        {
            'owner_key': owner_key('synthetic-owner'),
            'total_files': 1,
            'lane': 'backfill',
        },
        100,
    )
    status = durable_status(store, 'synthetic-owner', 'bp_cached')
    assert status['status'] == 'completed' and status['total_segments'] == 2
    assert status['result'] == result
    assert not any(table == 'jobs' for table, _ in store.rows)


@pytest.mark.asyncio
@pytest.mark.parametrize('journal', [False, True], ids=['legacy-store', 'claim-fenced-store'])
async def test_prior_batch_receipt_or_ambiguous_error_never_selects_legacy(monkeypatch, journal):
    from utils.batch_pipeline import intake

    store = MemoryStore()
    store.rows['content', 'synthetic-owner/content'] = {'dispatch_protocol': 'batch_v1', 'job_id': 'bp_prior'}
    monkeypatch.setattr(intake, 'FirestoreStore', lambda *a, **kw: store)
    monkeypatch.setattr(intake, 'current_stage', lambda: 'dev')
    arguments = dict(
        uid='synthetic-owner',
        job_id='retry',
        content_id='content',
        paths=['retained.bin'],
        lane='backfill',
        recording_age_seconds=60,
        source='omi',
        should_lock=False,
        conversation_id=None,
        client_device_id=None,
        client_platform='ios',
    )
    if journal:
        # A namespace-cached primary could belong to a different journal claim.
        monkeypatch.setattr(intake, 'shadow_from_env', lambda _: pytest.fail('cached a claim-scoped store'))
        arguments['admission_store'] = store
    response = await intake.accept_upload(**arguments)
    assert response is not None and response.status_code == 409

    def ambiguous(*args):
        raise TimeoutError('synthetic lost database reply')

    monkeypatch.setattr(store, 'run', ambiguous)
    response = await intake.accept_upload(**arguments)
    assert response is not None and response.status_code == 503


@pytest.mark.asyncio
async def test_store_initialization_leaves_event_loop_and_fails_closed(monkeypatch):
    import threading
    from utils.batch_pipeline import intake

    request_thread = threading.get_ident()
    initialization_threads = []

    def unavailable(namespace):
        initialization_threads.append(threading.get_ident())
        raise TimeoutError('synthetic client initialization timeout')

    monkeypatch.setattr(intake, 'FirestoreStore', unavailable)
    monkeypatch.setattr(intake, 'current_stage', lambda: 'dev')
    response = await intake.accept_upload(
        uid='synthetic-owner',
        job_id='retry',
        content_id='content',
        paths=['retained.bin'],
        lane='backfill',
        recording_age_seconds=60,
        source='omi',
        should_lock=False,
        conversation_id=None,
        client_device_id=None,
        client_platform='ios',
    )
    assert initialization_threads and initialization_threads[0] != request_thread
    assert response is not None and response.status_code == 503


def test_admitted_duration_emits_only_after_new_committed_ownership(cohort, monkeypatch):
    from database import batch_pipeline_intake as module

    metric = Mock()
    monkeypatch.setattr(module, 'record_correctness', metric)
    store = MemoryStore()
    works, binding = proposal()
    submit(store, works, binding)
    submit(store, works, binding)
    metric.assert_called_once_with('admitted', seconds=works[0].duration_seconds)


@pytest.mark.parametrize('recovery_state', ['held', 'prepared', 'running', 'cancelled', None])
def test_quarantine_poll_distinguishes_recoverable_and_terminal(cohort, recovery_state):
    store = MemoryStore()
    submit(store, *proposal())
    job = store.rows['jobs', 'segment']
    job.update(state='quarantined', recovery_state=recovery_state, merge_pending=False)
    status = durable_status(store, 'synthetic-owner', 'bp_first')
    recoverable = recovery_state in {'held', 'prepared', 'running'}
    assert status['status'] == ('processing' if recoverable else 'failed')
    assert status['failed_segments'] == (0 if recoverable else 1)
    assert status['poll_after_ms'] == (3000 if recoverable else 0)
    assert status['errors'] == ([] if recoverable else ['batch_worker_quarantined'])
    assert 'reason_code' not in status


def held_upload(store, sibling_state='committed'):
    """One terminally held unit beside one sibling in ``sibling_state``."""
    works, binding = proposal()
    sibling = replace(works[0], segment_id='sibling', capture_at=works[0].capture_at + 30)
    submit(store, [works[0], sibling], replace(binding, segment_ids=('segment', 'sibling')))
    store.rows['jobs', 'segment'].update(state='quarantined', recovery_state='failed_held', merge_pending=False)
    store.rows['jobs', 'sibling'].update(state=sibling_state, conversation_id='projected-sibling')


def test_terminally_held_upload_keeps_custody_without_ids_or_writes(cohort):
    store = MemoryStore()
    held_upload(store)
    before = dict(store.rows)
    status = durable_status(store, 'synthetic-owner', 'bp_first')
    assert status['status'] == 'processing' and status['reason_code'] == 'batch_unit_held'
    assert status['poll_after_ms'] == 300000 and status['errors'] == []
    assert status['total_segments'] == 2 and status['failed_segments'] == 1
    assert status['processed_segments'] == status['successful_segments'] == 1
    assert status['result']['new_memories'] == status['result']['updated_memories'] == []
    assert 'projected-sibling' not in repr(status)
    assert store.rows == before
    assert store.rows['content', 'synthetic-owner/content']['status'] == 'processing'


@pytest.mark.parametrize(
    'intent', ['speech_redrive', 'terminal_disposition', 'silence_disposition'], ids=lambda value: value
)
def test_open_operator_intent_waits_instead_of_completing(cohort, intent):
    store = MemoryStore()
    held_upload(store)
    store.rows['jobs', 'segment'][intent] = {'state': 'prepared'}
    status = durable_status(store, 'synthetic-owner', 'bp_first')
    assert status['status'] == 'processing' and status['poll_after_ms'] == 3000
    assert status['result'] is None and 'reason_code' not in status


@pytest.mark.parametrize('sibling_state', ['ready', 'leased', 'retry', 'result_ready'])
def test_in_flight_sibling_waits_beside_held_unit(cohort, sibling_state):
    store = MemoryStore()
    held_upload(store, sibling_state)
    status = durable_status(store, 'synthetic-owner', 'bp_first')
    assert status['status'] == 'processing' and status['poll_after_ms'] == 3000


@pytest.mark.parametrize('recovery_state', ['held', 'prepared', 'running'])
def test_recoverable_quarantined_sibling_waits_beside_held_unit(cohort, recovery_state):
    store = MemoryStore()
    held_upload(store)
    store.rows['jobs', 'sibling'].update(state='quarantined', recovery_state=recovery_state)
    status = durable_status(store, 'synthetic-owner', 'bp_first')
    assert status['status'] == 'processing' and status['poll_after_ms'] == 3000
    assert 'reason_code' not in status


def test_operator_call_that_settled_failed_held_is_closed(cohort):
    store = MemoryStore()
    held_upload(store)
    store.rows['jobs', 'segment']['speech_redrive'] = {'state': 'failed_held'}
    status = durable_status(store, 'synthetic-owner', 'bp_first')
    assert status['status'] == 'processing' and status['reason_code'] == 'batch_unit_held'


def test_mixed_held_and_other_failure_keeps_failed(cohort):
    store = MemoryStore()
    held_upload(store)
    store.rows['jobs', 'sibling'].update(state='quarantined', recovery_state='cancelled')
    status = durable_status(store, 'synthetic-owner', 'bp_first')
    assert status['status'] == 'failed' and status['errors'] == ['batch_worker_quarantined']


def test_held_terminal_kill_switch_restores_failed(cohort, monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_HELD_TERMINAL_STATUS_ENABLED', 'false')
    store = MemoryStore()
    held_upload(store)
    status = durable_status(store, 'synthetic-owner', 'bp_first')
    assert status['status'] == 'failed' and status['errors'] == ['batch_worker_quarantined']
    assert 'reason_code' not in status


def deleting_privacy(monkeypatch, reason='conversation_deleted'):
    from database.batch_pipeline_privacy import BatchPrivacyBlocked
    from tests.unit.test_batch_pipeline_scheduler import MemoryTransaction

    def check(tx, uid, conversation_ids=(), expected_generation=None):
        # Models the real walk's first-hit behaviour: a deletion may surface
        # before another denied ID in the same receipt.
        ids = set(conversation_ids)
        if 'deleted' in ids:
            raise BatchPrivacyBlocked(reason)
        if 'redirect-missing' in ids:
            raise BatchPrivacyBlocked('conversation_redirect_missing')
        return expected_generation or 0

    monkeypatch.setattr(MemoryTransaction, 'check_privacy', check)


def completed_receipt(store):
    result = {
        'new_memories': ['deleted'],
        'updated_memories': ['survivor'],
        'failed_segments': 0,
        'total_segments': 3,
        'errors': [],
    }
    store.rows['content', 'synthetic-owner/content'] = {'status': 'completed', 'job_id': 'old', 'result': result}


def test_deleted_conversation_completes_cached_alias_without_ids(cohort, monkeypatch):
    store = MemoryStore()
    completed_receipt(store)
    store.rows['intakes', 'bp_cached'] = {
        'owner_id': 'synthetic-owner',
        'content_id': 'content',
        'segment_ids': [],
        'total_files': 1,
        'lane': 'backfill',
    }
    deleting_privacy(monkeypatch)
    status = durable_status(store, 'synthetic-owner', 'bp_cached')
    assert status['status'] == 'completed' and status['reason_code'] == 'conversation_deleted'
    assert status['total_segments'] == status['successful_segments'] == 3
    assert status['result'] == {
        'new_memories': [],
        'updated_memories': [],
        'failed_segments': 0,
        'total_segments': 3,
        'errors': [],
    }
    assert 'deleted' not in repr(status['result']) and 'survivor' not in repr(status)


@pytest.mark.parametrize('reason', ['account_deleted', 'privacy_generation_changed', 'conversation_redirect_missing'])
def test_other_privacy_denials_still_raise(cohort, monkeypatch, reason):
    from database.batch_pipeline_privacy import BatchPrivacyBlocked

    store = MemoryStore()
    completed_receipt(store)
    store.rows['intakes', 'bp_cached'] = {
        'owner_id': 'synthetic-owner',
        'content_id': 'content',
        'segment_ids': [],
        'total_files': 1,
        'lane': 'backfill',
    }
    deleting_privacy(monkeypatch, reason)
    with pytest.raises(BatchPrivacyBlocked):
        durable_status(store, 'synthetic-owner', 'bp_cached', poll=True)


def test_deletion_beside_another_denial_never_acks(cohort, monkeypatch):
    from database.batch_pipeline_privacy import BatchPrivacyBlocked

    store = MemoryStore()
    completed_receipt(store)
    store.rows['content', 'synthetic-owner/content']['result']['updated_memories'] = ['redirect-missing']
    store.rows['intakes', 'bp_cached'] = {
        'owner_id': 'synthetic-owner',
        'content_id': 'content',
        'segment_ids': [],
        'total_files': 1,
        'lane': 'backfill',
    }
    deleting_privacy(monkeypatch)
    with pytest.raises(BatchPrivacyBlocked) as raised:
        durable_status(store, 'synthetic-owner', 'bp_cached')
    assert raised.value.reason.value == 'conversation_redirect_missing'


@pytest.mark.asyncio
async def test_reupload_with_deletion_beside_another_denial_keeps_409(cohort, monkeypatch):
    from utils.batch_pipeline import intake

    store = MemoryStore()
    completed_receipt(store)
    store.rows['content', 'synthetic-owner/content']['result']['updated_memories'] = ['redirect-missing']
    monkeypatch.setattr(intake, 'FirestoreStore', lambda *a, **kw: store)
    monkeypatch.setattr(intake, 'current_stage', lambda: 'dev')
    deleting_privacy(monkeypatch)
    response = await intake.accept_upload(**upload_arguments())
    assert response is not None and response.status_code == 409


def test_deleted_conversation_on_unfinished_upload_still_raises(cohort, monkeypatch):
    from database.batch_pipeline_privacy import BatchPrivacyBlocked

    store = MemoryStore()
    submit(store, *proposal())
    store.rows['jobs', 'segment']['conversation_id'] = 'deleted'
    deleting_privacy(monkeypatch)
    with pytest.raises(BatchPrivacyBlocked):
        durable_status(store, 'synthetic-owner', 'bp_first')


def upload_arguments() -> dict[str, Any]:
    return dict(
        uid='synthetic-owner',
        job_id='retry',
        content_id='content',
        paths=['retained.bin'],
        lane='backfill',
        recording_age_seconds=60,
        source='omi',
        should_lock=False,
        conversation_id=None,
        client_device_id=None,
        client_platform='ios',
    )


@pytest.mark.asyncio
async def test_reupload_of_deleted_legacy_receipt_acks_synchronously(cohort, monkeypatch):
    import json
    from utils.batch_pipeline import intake

    store = MemoryStore()
    completed_receipt(store)
    monkeypatch.setattr(intake, 'FirestoreStore', lambda *a, **kw: store)
    monkeypatch.setattr(intake, 'current_stage', lambda: 'dev')
    deleting_privacy(monkeypatch)
    response = await intake.accept_upload(**upload_arguments())
    assert response is not None and response.status_code == 200
    assert json.loads(response.body) == {
        'new_memories': [],
        'updated_memories': [],
        'failed_segments': 0,
        'total_segments': 3,
        'errors': [],
    }
    assert not any(table in {'intakes', 'jobs'} for table, _ in store.rows)


@pytest.mark.asyncio
async def test_reupload_of_held_batch_upload_keeps_original_owner_and_custody(cohort, monkeypatch):
    import json
    from utils.batch_pipeline import intake

    store = MemoryStore()
    held_upload(store)
    monkeypatch.setattr(intake, 'FirestoreStore', lambda *a, **kw: store)
    monkeypatch.setattr(intake, 'current_stage', lambda: 'dev')
    response = await intake.accept_upload(**upload_arguments())
    assert response is not None and response.status_code == 202
    body = json.loads(response.body)
    assert body['status'] == 'processing' and body['job_id'] == 'bp_first' and body['poll_after_ms'] == 300000


def allowance_upload(store, sibling_state='allowance_held'):
    works, binding = proposal()
    sibling = replace(works[0], segment_id='sibling', capture_at=works[0].capture_at + 30)
    submit(store, [works[0], sibling], replace(binding, segment_ids=('segment', 'sibling')))
    store.rows['jobs', 'segment'].update(state='allowance_held')
    store.rows['jobs', 'sibling'].update(state=sibling_state)


@pytest.mark.parametrize('sibling_state', ['allowance_held', 'committed'])
def test_held_upload_has_no_automatic_release_eta(cohort, sibling_state):
    store = MemoryStore()
    allowance_upload(store, sibling_state)
    before = dict(store.rows)
    status = durable_status(store, 'synthetic-owner', 'bp_first')
    assert status['status'] == ('queued' if sibling_state == 'allowance_held' else 'processing')
    assert status['reason_code'] == 'allowance_held'
    assert status.get('retry_after') is None and status['poll_after_ms'] == 300000
    assert store.rows == before


@pytest.mark.parametrize('sibling_state', ['ready', 'retry'])
def test_an_upload_with_other_waiting_work_keeps_the_plain_queued_answer(cohort, sibling_state):
    store = MemoryStore()
    allowance_upload(store, sibling_state)
    status = durable_status(store, 'synthetic-owner', 'bp_first')
    assert status['status'] == 'queued' and 'reason_code' not in status and status['poll_after_ms'] == 3000


class GateStore(MemoryStore):
    """Counts the gate reads a poll makes outside its own transaction."""

    namespace = NAMESPACE

    def __init__(self, gate):
        super().__init__()
        self.gate_reads = 0
        self.rows['backlog_release', 'gate'] = gate

    def run_read_only(self, body, *, deadline=None):
        self.gate_reads += 1
        return self.run(body)


@pytest.fixture
def release_gate(cohort, monkeypatch):
    monkeypatch.setattr(backlog_release, '_observed', {})
    for name in ('BATCH_PIPELINE_BACKLOG_RELEASE_METER_ENABLED', 'BATCH_PIPELINE_PROVIDER_BACKLOG_RELEASE_ENABLED'):
        monkeypatch.delenv(name, raising=False)

    def build(state='closed', age=0, sibling='committed', fresh=False, route='provider'):
        now = time.time()
        store = GateStore(
            dict(
                state=state,
                rate_per_hour=1,
                reach_seconds=0,
                window=int((now - age) // 3600),
                tokens_used=0,
                updated_at=now - age,
            )
        )
        works, binding = proposal()
        beside = replace(works[0], segment_id='sibling', capture_at=works[0].capture_at + 30)
        submit(store, [works[0], beside], replace(binding, segment_ids=('segment', 'sibling')))
        store.rows['jobs', 'segment'].update(
            state='result_ready', fresh_capture=fresh, stt_route={'stt_route': route}, merge_pending=True
        )
        store.rows['jobs', 'sibling'].update(state=sibling, fresh_capture=True)
        return store

    return build


@pytest.mark.parametrize('fresh', [False, None])
@pytest.mark.parametrize('sibling', ['committed', 'result_ready'])
def test_upload_behind_the_closed_release_is_asked_about_hours_later(release_gate, fresh, sibling):
    store = release_gate(fresh=fresh, sibling=sibling)
    before = deepcopy(store.rows)
    status = durable_status(store, 'synthetic-owner', 'bp_first', poll=True)
    assert 4 * 3600 * 1000 <= status['poll_after_ms'] < 6 * 3600 * 1000
    # Phones keep their copy while the answer is `processing`, and a reason code would change what they show.
    assert status['status'] == 'processing' and 'reason_code' not in status
    assert status['result'] is None and status['failed_segments'] == 0 and status['errors'] == []
    assert store.rows == before
    assert durable_status(store, 'synthetic-owner', 'bp_first', poll=True) == status
    assert store.gate_reads == 1


@pytest.mark.parametrize('age', [0, 120])
def test_a_held_upload_is_asked_about_every_one_to_two_hours_while_the_release_drains(release_gate, age):
    store = release_gate(state='open', age=age)
    before = deepcopy(store.rows)
    status = durable_status(store, 'synthetic-owner', 'bp_first', poll=True)
    assert 3600 * 1000 <= status['poll_after_ms'] < 2 * 3600 * 1000
    assert status['status'] == 'processing' and 'reason_code' not in status and store.rows == before
    # Its turn came: the same poll answers it, whatever the release does for the others.
    store.rows['jobs', 'segment'].update(state='committed', merge_pending=False)
    assert durable_status(store, 'synthetic-owner', 'bp_first', poll=True)['poll_after_ms'] == 3000
    assert store.gate_reads == 1


def test_a_release_for_named_accounts_keeps_every_phone_on_the_closed_interval(release_gate):
    store = release_gate(state='open')
    store.rows['backlog_release', 'gate'].update(schema_version=2, mode='allowlist_only', owner_keys=['a' * 64])
    status = durable_status(store, 'synthetic-owner', 'bp_first', poll=True)
    assert 4 * 3600 * 1000 <= status['poll_after_ms'] < 6 * 3600 * 1000


def test_the_long_interval_spreads_phones_and_one_phones_uploads():
    def minutes(owner, state='closed'):
        ids = [f'bp_{hashlib.sha256(f"{owner}/{index}".encode()).hexdigest()}' for index in range(200)]
        return Counter(backlog_release.held_poll_ms(state, job_id) // 60_000 for job_id in ids)

    one, other = minutes('one'), minutes('other')
    assert set(one) | set(other) <= set(range(240, 360))
    # Evenly spread, 200 uploads are two a minute. The app itself allows 18.
    assert max(one.values()) <= 9 and len(one) >= 80
    assert one != other
    assert set(minutes('one', 'open')) <= set(range(60, 120)) and len(minutes('one', 'open')) >= 45
    first_uploads = Counter(
        backlog_release.held_poll_ms('closed', f'bp_{hashlib.sha256(str(phone).encode()).hexdigest()}') // 60_000
        for phone in range(1200)
    )
    assert max(first_uploads.values()) <= 30


@pytest.mark.parametrize('state, per_upload', [('closed', 1 / 4), ('open', 1)])
@pytest.mark.parametrize('uploads', [200, 1200])
def test_requests_an_hour_stay_below_one_per_held_upload(state, per_upload, uploads):
    ids = [f'bp_{hashlib.sha256(str(index).encode()).hexdigest()}' for index in range(uploads)]
    an_hour = sum(3600 * 1000 / backlog_release.held_poll_ms(state, job_id) for job_id in ids)
    assert 0.6 * uploads * per_upload < an_hour < 0.9 * uploads * per_upload


@pytest.mark.parametrize('release', ['closed', 'open'])
def test_a_new_recording_keeps_the_ordinary_answers_while_an_old_upload_waits(release_gate, release):
    store = release_gate(state=release)
    works, binding = proposal('bp_new', 'new')
    submit(store, works, replace(binding, content_id='new-content'))
    assert durable_status(store, 'synthetic-owner', 'bp_first', poll=True)['poll_after_ms'] >= 3600 * 1000
    for state, answer in (('ready', 'queued'), ('leased', 'processing'), ('result_ready', 'processing')):
        store.rows['jobs', 'new'].update(state=state, fresh_capture=True, stt_route={'stt_route': 'provider'})
        status = durable_status(store, 'synthetic-owner', 'bp_new', poll=True)
        assert (status['status'], status['poll_after_ms']) == (answer, 3000)


def test_a_released_upload_answers_completed_even_while_the_gate_reads_closed(release_gate):
    store = release_gate()
    assert durable_status(store, 'synthetic-owner', 'bp_first', poll=True)['poll_after_ms'] >= 4 * 3600 * 1000
    store.rows['jobs', 'segment'].update(state='committed', merge_pending=False)
    committed = durable_status(store, 'synthetic-owner', 'bp_first', poll=True)
    assert committed['status'] == 'processing' and committed['poll_after_ms'] == 3000
    store.rows['content', 'synthetic-owner/content'].update(
        status='completed',
        result={
            'new_memories': ['made'],
            'updated_memories': [],
            'failed_segments': 0,
            'total_segments': 2,
            'errors': [],
        },
    )
    done = durable_status(store, 'synthetic-owner', 'bp_first', poll=True)
    assert done['status'] == 'completed' and done['poll_after_ms'] == 0


@pytest.mark.parametrize('release', ['closed', 'open'])
@pytest.mark.parametrize(
    'case',
    [
        {'fresh': True},
        {'route': 'parakeet'},
        {'sibling': 'ready'},
        {'sibling': 'leased'},
        {'sibling': 'provider_pending'},
    ],
    ids=str,
)
def test_upload_that_can_still_move_keeps_the_ordinary_interval_without_a_gate_read(release_gate, release, case):
    store = release_gate(state=release, **case)
    status = durable_status(store, 'synthetic-owner', 'bp_first', poll=True)
    assert status['status'] == 'processing' and status['poll_after_ms'] == 3000
    assert store.gate_reads == 0


@pytest.mark.parametrize('case', [{'age': 600}, {'state': 'open', 'age': 600}, {'state': 'unknown'}], ids=str)
def test_a_gate_without_a_live_state_keeps_the_ordinary_interval(release_gate, case):
    status = durable_status(release_gate(**case), 'synthetic-owner', 'bp_first', poll=True)
    assert status['status'] == 'processing' and status['poll_after_ms'] == 3000


def test_an_unreadable_gate_keeps_the_ordinary_interval(release_gate, monkeypatch):
    store = release_gate()
    monkeypatch.setattr(store, 'run_read_only', Mock(side_effect=TimeoutError))
    status = durable_status(store, 'synthetic-owner', 'bp_first', poll=True)
    assert status['status'] == 'processing' and status['poll_after_ms'] == 3000


def test_opening_the_release_shortens_the_interval_within_a_minute(release_gate, monkeypatch):
    store = release_gate()
    assert durable_status(store, 'synthetic-owner', 'bp_first', poll=True)['poll_after_ms'] >= 4 * 3600 * 1000
    store.rows['backlog_release', 'gate']['state'] = 'open'
    read_at, state = backlog_release._observed[NAMESPACE]
    monkeypatch.setitem(backlog_release._observed, NAMESPACE, (read_at - 60, state))
    assert durable_status(store, 'synthetic-owner', 'bp_first', poll=True)['poll_after_ms'] < 2 * 3600 * 1000


@pytest.fixture
def vad_intake(cohort, monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'local')
    store = MemoryStore()
    monkeypatch.setattr(store, 'namespace', NAMESPACE, raising=False)
    monkeypatch.setattr(intake, 'FirestoreStore', lambda _: store)
    monkeypatch.setattr(intake, 'shadow_from_env', lambda store: store)
    monkeypatch.setattr(intake.legacy_dark, 'current_mode', lambda _: LegacySyncMode.DARK)
    monkeypatch.setattr(intake, 'current_stage', lambda: 'local')
    monkeypatch.setattr(intake.time, 'time', lambda: 1000.0)
    monkeypatch.delenv('BATCH_PIPELINE_INTAKE_SILENCE_DROP_ENABLED', raising=False)
    monkeypatch.setenv('BATCH_ADMISSION_LANGUAGE_EXCLUSION_ENABLED', 'false')

    def authorize(store, work, snapshots):
        snapshots['user'] = {'language': 'en'}
        return ProtectionContext('standard', 0)

    def reserve(work, uri, kind, context, *, intake_silence=False, **_):
        store.rows['artifacts', artifact_id(work.segment_id, uri)] = {
            'uri': uri,
            'kind': kind,
            'owner_id': work.owner_id,
            'privacy_generation': context.generation,
            'write_pending_until': datetime.fromtimestamp(1100, timezone.utc),
            'segment_id': work.segment_id,
            'intake_silence_result': intake_silence,
        }

    artifacts = ArtifactStore(
        ObjectClient(),
        bucket='synthetic',
        namespace=NAMESPACE,
        authorize=lambda _: ProtectionContext('standard', 0),
        key_for_owner=lambda _: b'k' * 32,
        register_artifact=reserve,
    )
    monkeypatch.setattr(artifacts, 'stage_intake_silence', Mock(wraps=artifacts.stage_intake_silence))
    monkeypatch.setattr(
        intake,
        'select_intake_route',
        lambda *a, **k: (intake.SttRoute('parakeet', 'none', 'none', 'en'), False, None),
    )
    monkeypatch.setattr(intake, 'batch_artifact_authorize', authorize)
    monkeypatch.setattr(intake, 'artifacts_for', lambda _: artifacts)
    monkeypatch.setattr(intake, '_cached_decode_refusal', _no_decode_refusal)
    classify = Mock(
        return_value=(
            SimpleNamespace(language='en', parakeet_safe=True, evidence='audio_lid', confidence=1.0, probe_seconds=0.0),
            None,
        )
    )

    async def classify_unit(*args):
        return classify(*args)

    monkeypatch.setattr(intake, '_classify_unit', classify_unit)
    probe = Mock(return_value=[])
    monkeypatch.setattr(local_vad, 'offline_pcm_speech_segments', probe)
    return store, artifacts, classify, probe


async def _no_decode_refusal(*args):
    return None, False


def one_unit(max_seconds):
    yield audio_unit(990.0, bytes(32000))


def silence_drops():
    return next(
        sample.value
        for metric in INTAKE_SILENCE_DROPS.collect()
        for sample in metric.samples
        if sample.name == 'omi_batch_pipeline_intake_silence_drops_total'
    )


@pytest.mark.asyncio
async def test_intake_rejects_a_replaced_silence_generation_without_publishing_a_receipt(vad_intake):
    store, artifacts, _, _ = vad_intake
    stage = artifacts.stage_intake_silence

    def replace_generation(work, *args, **kwargs):
        uri = stage(work, *args, **kwargs)
        reservation = store.rows['artifacts', artifact_id(work.segment_id, uri)]
        reservation.update(result_reservation_id='reserved', result_object_generation='999')
        return uri

    artifacts.stage_intake_silence = replace_generation
    before = silence_drops()
    response = await intake.accept_upload(**upload_arguments(), decode=one_unit)
    assert response is not None and response.status_code == 503
    assert not any(table in {'jobs', 'content', 'queues'} for table, _ in store.rows)
    assert silence_drops() == before


@pytest.mark.asyncio
@pytest.mark.parametrize('provider_route', [False, True])
async def test_strict_silence_admits_same_result_as_gpu_with_no_dispatch_and_retains_audio(
    vad_intake, monkeypatch, provider_route
):
    store, artifacts, classify, probe = vad_intake
    if provider_route:
        monkeypatch.setattr(
            intake,
            'select_intake_route',
            lambda *a, **k: (intake.SttRoute('provider', 'unsupported_language', 'modulate', 'ja'), True, None),
        )
    outbox = Mock(side_effect=AssertionError('silence started a provider outbox'))
    monkeypatch.setattr(intake, 'outbox_for', outbox)
    dropped_before = silence_drops()

    response = await intake.accept_upload(**upload_arguments(), decode=one_unit)
    assert response is not None and response.status_code == 202
    assert json.loads(bytes(response.body))['status'] == 'processing'  # Ordered projection follows intake.
    outbox.assert_not_called()
    classify.assert_not_called()
    probe.assert_called_once_with(bytes(32000))
    artifacts.stage_intake_silence.assert_called_once()
    assert not any(table in {'queues', 'control'} for table, _ in store.rows)

    job = next(value for (table, _), value in store.rows.items() if table == 'jobs')
    assert job['state'] == 'result_ready'
    assert job['intake_vad_speech_seconds'] == 0
    assert job['attempt'] == 0
    assert not job['requires_compute_admission']
    result = WorkResult(job['segment_id'], job['result']['result_uri'], 'silence')
    assert job['result'] == result.to_dict()
    assert artifacts.load_result(WorkItem.from_dict(job), result.result_uri) == silence_payload(1.0)
    assert artifacts.fetch_audio(WorkItem.from_dict(job))[:4] == b'RIFF'
    assert store.rows['artifacts', artifact_id(job['segment_id'], job['audio_uri'])]['cleanup_after'] == (
        datetime.fromtimestamp(1000, timezone.utc) + timedelta(hours=24)
    )
    assert silence_drops() == dropped_before + 1
    duplicate = upload_arguments()
    duplicate['job_id'] = 'duplicate'
    reply = await intake.accept_upload(**duplicate, decode=one_unit)
    assert reply is not None
    assert json.loads(bytes(reply.body)) == json.loads(bytes(response.body))
    assert silence_drops() == dropped_before + 1

    previous = MemoryStore()
    previous.rows = {key: value for key, value in store.rows.items() if key[0] != 'jobs'}
    gpu_job = {**job, 'state': 'leased', 'attempt': 1, 'token': 'gpu-lease', 'lease_until': 1100.0}
    gpu_job.pop('result')
    previous.rows['jobs', job['segment_id']] = gpu_job
    assert Scheduler(cast(Store, previous)).complete(result, 'gpu-lease', 1000.0)
    assert OrderedMerge(store).commit_next(job['owner_id'], 1001.0) == (
        OrderedMerge(cast(Store, previous)).commit_next(job['owner_id'], 1001.0)
    )
    status = _project_silence(store, job, monkeypatch)
    assert status is not None
    assert status == _project_silence(previous, job, monkeypatch)
    assert status['status'] == 'completed'
    assert status['poll_after_ms'] == 0
    assert status['result'] == {
        'new_memories': [],
        'updated_memories': [],
        'total_segments': 1,
        'failed_segments': 0,
        'errors': [],
        'outcome': 'expected_silence',
    }


def _project_silence(memory, job, monkeypatch):
    # Exercise real assignment and completion with the strict document fake.
    client = StrictFirestore()
    store = ProjectionStore(cast(FirestoreStore, SimpleNamespace(client=client, namespace=NAMESPACE)))
    monkeypatch.setattr(store, 'run', lambda operation, **kw: operation(client.transaction()))
    monkeypatch.setattr(store, '_mirror', lambda *a, **k: None)
    binding = ProjectionBinding(**job['projection_binding'])
    client.collection('users').document(binding.owner_id).create({'data_protection_level': 'standard'})
    policy = ProjectionPolicy()
    for (table, key), row in memory.rows.items():
        if table in {'owners', 'jobs', 'results'}:
            if table == 'jobs':
                row = {**row, 'policy_parts': {'projection': policy.to_dict()}}
            store.ref(table, key).create(row)
    ledger_key = binding.owner_id + '/' + binding.content_id
    ledger = sync_content_ledger_ref(client, binding.owner_id, binding.content_id)
    ledger.create(memory.rows['content', ledger_key])
    projector = Projector.__new__(Projector)
    projector.store, projector.clock = store, lambda: 1002.0
    monkeypatch.setattr(projector, 'publish_completion', lambda _, result, **kw: result)
    sid = job['segment_id']
    store.session(sid, binding, 1002.0, policy=policy).persist_empty(silence=True)
    projector.complete_content(sid, binding, policy=policy, silence=True)
    memory.rows['content', ledger_key] = ledger.get().to_dict()
    return durable_status(memory, binding.owner_id, binding.job_id)


@pytest.mark.asyncio
@pytest.mark.parametrize('decision', ['disabled', 'error', 'timeout', 'speech', 'stage_error'])
async def test_no_confident_silence_keeps_compute_admission(vad_intake, monkeypatch, decision):
    store, artifacts, classify, probe = vad_intake
    if decision == 'disabled':
        monkeypatch.setenv('BATCH_PIPELINE_INTAKE_SILENCE_DROP_ENABLED', 'false')
    elif decision == 'error':
        probe.side_effect = RuntimeError('synthetic VAD failure')
    elif decision == 'timeout':
        monkeypatch.setattr(intake_silence, 'VAD_TIMEOUT_SECONDS', 0)
    elif decision == 'stage_error':
        artifacts.stage_intake_silence.side_effect = RuntimeError('synthetic result staging failure')
    else:
        probe.return_value = [{'start': 0.0, 'end': 0.032}]

    response = await intake.accept_upload(**upload_arguments(), decode=one_unit)
    assert response is not None and response.status_code == 202
    assert json.loads(bytes(response.body))['status'] == 'queued'
    classify.assert_called_once()
    if decision == 'stage_error':
        artifacts.stage_intake_silence.assert_called_once()
    else:
        artifacts.stage_intake_silence.assert_not_called()
    job = next(value for (table, _), value in store.rows.items() if table == 'jobs')
    assert job['state'] == 'ready' and job['requires_compute_admission']
    assert 'cleanup_after' not in store.rows['artifacts', artifact_id(job['segment_id'], job['audio_uri'])]
    if decision in {'disabled', 'timeout'}:
        probe.assert_not_called()


@pytest.mark.asyncio
async def test_timed_out_intake_vad_does_not_occupy_record_language_pool(monkeypatch):
    from utils.executors import record_language_executor

    pool = ThreadPoolExecutor(max_workers=1)
    started, release = threading.Event(), threading.Event()

    def blocked_vad(*_):
        started.set()
        release.wait(timeout=2)
        return None, 0.0, []

    monkeypatch.setattr(intake_silence, 'intake_vad_executor', pool)
    monkeypatch.setattr(intake_silence, 'inspect_audio', blocked_vad)
    monkeypatch.setattr(intake_silence, 'VAD_TIMEOUT_SECONDS', 0.5)
    monkeypatch.setattr(intake_silence, 'record_fallback', Mock())
    try:
        task = asyncio.create_task(intake_silence.inspect_intake_audio(object(), b''))
        assert await asyncio.wait_for(asyncio.to_thread(started.wait), timeout=1)
        assert await task is None
        assert record_language_executor.submit(lambda: 'available').result(timeout=1) == 'available'
    finally:
        release.set()
        pool.shutdown(wait=True)


@pytest.mark.asyncio
async def test_long_intake_audio_skips_non_cancellable_full_unit_vad(monkeypatch):
    inspect = Mock(side_effect=AssertionError('long units must bypass full-unit VAD'))
    monkeypatch.setattr(intake_silence, 'inspect_audio', inspect)

    item = SimpleNamespace(duration_seconds=intake_silence.MAX_VAD_SCAN_SECONDS + 0.01)
    assert await intake_silence.silence_duration(item, b'') is None
    inspect.assert_not_called()


@pytest.mark.asyncio
async def test_sampled_all_silent_upload_skips_fallback_and_language_probe(vad_intake, monkeypatch):
    store, _, classify, probe = vad_intake
    monkeypatch.setenv('BATCH_ADMISSION_LANGUAGE_EXCLUSION_ENABLED', 'true')
    monkeypatch.setenv('BATCH_ADMISSION_LANGUAGE_SAMPLE_ENABLED', 'true')
    monkeypatch.setattr(intake.legacy_dark, 'current_mode', lambda _: LegacySyncMode.ON)
    monkeypatch.setattr(intake, '_batch_admission', lambda *_: ('multi', 'unknown_multilingual_conversation'))
    response = await intake.accept_upload(**upload_arguments(), decode=one_unit)
    assert response is not None and response.status_code == 202
    classify.assert_not_called()
    probe.assert_called_once()
    assert [row['state'] for (table, _), row in store.rows.items() if table == 'jobs'] == ['result_ready']


@pytest.mark.asyncio
async def test_mixed_upload_keeps_speech_in_the_gpu_ring(vad_intake):
    store, _, classify, probe = vad_intake
    probe.side_effect = [[], [{'start': 0.0, 'end': 0.032}]]

    def mixed_units(max_seconds):
        yield from one_unit(max_seconds)
        yield audio_unit(992.0, bytes(32000))

    response = await intake.accept_upload(**upload_arguments(), decode=mixed_units)
    assert response is not None and response.status_code == 202
    classify.assert_called_once()
    jobs = sorted((row for (table, _), row in store.rows.items() if table == 'jobs'), key=lambda row: row['capture_at'])
    assert [job['state'] for job in jobs] == ['result_ready', 'ready']
    assert Scheduler(store).pull(1001.0)[0].item.segment_id == jobs[1]['segment_id']


@pytest.mark.asyncio
async def test_a_unit_placed_by_its_receipt_says_so(vad_intake):
    store, *_ = vad_intake

    def reset_clock(max_seconds):
        yield from one_unit(max_seconds)
        yield replace(audio_unit(788918400.0, bytes(32000)), stored_capture_at=995.0)

    response = await intake.accept_upload(**upload_arguments(), decode=reset_clock)
    assert response is not None and response.status_code == 202
    jobs = [row for (table, _), row in store.rows.items() if table == 'jobs']
    assert {row['capture_at']: row['capture_clock_reset'] for row in jobs} == {990.0: False, 995.0: True}


def test_batch_owned_upload_with_unsupported_language_uses_provider_even_with_legacy_on(cohort):
    from config.policy import resolve_batch_policy

    route, provider, overflow = intake_support.select_intake_route(
        'ja',
        uid='synthetic-owner',
        byok=False,
        policy=resolve_batch_policy('synthetic-owner'),
        mode=LegacySyncMode.ON,
        vendor_table=False,
        store=MemoryStore(),
        priority=0,
        sync_predecessor=False,
        batch_owned=True,
    )
    assert provider
    assert route.stt_route == 'provider'
    assert route.provider_reason == 'unsupported_language'
    assert overflow is None


@pytest.mark.asyncio
async def test_journal_claim_never_routes_a_go_pinned_owner_to_go(monkeypatch):
    store = MemoryStore()
    monkeypatch.setattr(intake, 'current_stage', lambda: 'dev')
    monkeypatch.setattr(intake, 'session_log_configured', lambda: True)
    monkeypatch.setattr(intake, 'admit_session_upload', lambda *a, **kw: pytest.fail('journal submitted to Go'))
    monkeypatch.setattr(
        go_session_intake, 'enroll_external_owner', lambda *a, **kw: pytest.fail('journal enrolled owner in Go')
    )
    response = await intake.accept_upload(
        uid='synthetic-owner',
        job_id='journal',
        content_id='journal-work',
        paths=['retained.bin'],
        lane='backfill',
        recording_age_seconds=60,
        source='omi',
        should_lock=False,
        conversation_id=None,
        client_device_id=None,
        client_platform=None,
        admission_store=store,
        routing_pin=EnginePin('go', 7),
    )
    # Retryable: the journal keeps the original until a Python batch receipt exists.
    assert response is not None and response.status_code == 503
    assert not any(table == 'jobs' for table, _ in store.rows)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'result',
    [
        'complete',
        'empty',
        'draining',
        'pages',
        'replay',
        'expired',
        'deleted_target',
        'cancelled',
        'repinned',
        'unavailable',
    ],
)
async def test_parked_owner_retries_only_fenced_admission(vad_intake, monkeypatch, result):
    store, artifacts, classify, _ = vad_intake
    monkeypatch.setenv('BATCH_PIPELINE_INTAKE_SILENCE_DROP_ENABLED', 'false')
    args = upload_arguments()
    owner = 'owners', owner_key(args['uid'])
    ledger = 'content', f"{args['uid']}/{args['content_id']}"
    # An owner an operator already parked keeps today's path. Serving never parks one.
    store.rows[owner] = {'batch_engine': 'to_python', 'batch_engine_epoch': 4, 'go_batch_external': True}
    handle = 'bp_go_' + 'a' * 64
    calls = []

    check = Mock(side_effect=go_session_intake.BatchPrivacyBlocked('conversation_deleted'))
    if result == 'deleted_target':
        args['conversation_id'] = 'target'
        monkeypatch.setattr(go_session_intake, 'check_replay_target', check)

    def finish(store, uid, epoch):
        assert epoch == 4 and store.rows[owner]['batch_engine'] == 'to_python'
        calls.append(epoch)
        if result == 'draining':
            raise go_session.GoEpochDraining('outstanding work')
        if result == 'unavailable':
            raise go_session.GoAdmissionUnavailable('lost response')
        if result == 'pages' or (result != 'empty' and len(calls) == 1):
            if result in ('replay', 'expired', 'deleted_target', 'cancelled'):
                status = 'owner_cancelled' if result == 'cancelled' else 'go_session_receipt'
                store.rows[ledger] = {'engine': 'go', 'status': status, 'job_id': handle}
            return EnginePin('to_python', epoch)
        store.rows[owner] = {'batch_engine': 'python', 'batch_engine_epoch': epoch + 1}
        if result == 'repinned':
            store.rows[owner] = {'batch_engine': 'to_go', 'batch_engine_epoch': epoch + 2}
        return EnginePin('python', epoch + 1)

    monkeypatch.setattr(go_session_intake, 'finish_external_go_handback', finish)
    status = Mock(
        return_value=dict(
            job_id=handle, status='completed', total_files=1, total_segments=1, poll_after_ms=0, lane='backfill'
        )
    )
    if result == 'expired':
        status.return_value = _go_status(handle)
    monkeypatch.setattr(go_session, 'status', status)
    decode = Mock(side_effect=one_unit)
    stage = Mock(wraps=artifacts.stage_audio)
    monkeypatch.setattr(artifacts, 'stage_audio', stage)
    errors = python_intake_errors()
    response = await intake.accept_upload(**args, decode=decode)
    assert response is not None
    assert python_intake_errors() == errors + int(response.status_code == 503)
    decode.assert_called_once()
    stage.assert_called_once()
    classify.assert_called_once()
    assert len(calls) == (1 if result in ('draining', 'unavailable', 'empty') else 2)
    assert sum(table == 'jobs' for table, _ in store.rows) == int(result in ('complete', 'empty', 'expired'))
    if result == 'deleted_target':
        assert response.status_code == 409
        check.assert_called_once_with(store, args['uid'], 'target', store.rows[ledger])
        status.assert_not_called()
        return
    if result in ('complete', 'empty', 'expired', 'replay', 'cancelled'):
        assert response.status_code == 202
        body = json.loads(bytes(response.body))
        assert body['job_id'] == ('bp_retry' if result in ('complete', 'empty', 'expired') else handle)
        if result == 'cancelled':
            assert body['reason_code'] == 'owner_cancelled'
        replay = await intake.accept_upload(**args, decode=decode)
        assert replay is not None and replay.body == response.body
        decode.assert_called_once()
        stage.assert_called_once()
        assert len(calls) == (1 if result == 'empty' else 2)
    else:
        assert ledger not in store.rows
        assert response.headers['Retry-After'] == '30'
        assert attribute(response) == (
            '503',
            'sync_batch_unavailable',
            {
                'draining': 'go_epoch_draining',
                'pages': 'go_receipt_page',
                'repinned': 'go_pin_changed',
                'unavailable': 'go_handback_unavailable',
            }[result],
            '-',
        )
    assert status.call_count == {'replay': 2, 'expired': 1}.get(result, 0)


def _go_status(handle, status='failed', reason='allowance_expired', **extra):
    answer = dict(job_id=handle, status=status, total_files=1, total_segments=1, poll_after_ms=0, lane='backfill')
    if reason is not None:
        answer['reason_code'] = reason
    return answer | extra


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'case',
    [
        'expired',
        'missing_reason',
        'plain_failed',
        'partial',
        'completed',
        'processing',
        'other_reason',
        'unreadable',
        'absent',
        'target',
        'record',
        'go_pinned',
        'returned_to_go',
        'old_workerd',
    ],
)
async def test_go_receipt_for_expired_allowance_is_a_new_attempt_only_when_every_chunk_lapsed(
    vad_intake, monkeypatch, case
):
    store, artifacts, classify, _ = vad_intake
    monkeypatch.setenv('BATCH_PIPELINE_INTAKE_SILENCE_DROP_ENABLED', 'false')
    args = upload_arguments()
    owner = 'owners', owner_key(args['uid'])
    ledger = 'content', f"{args['uid']}/{args['content_id']}"
    handle = 'bp_go_' + 'b' * 64
    store.rows[owner] = {'batch_engine': 'python', 'batch_engine_epoch': 5}
    receipt = {'engine': 'go', 'status': 'go_session_receipt', 'job_id': handle}
    store.rows[ledger] = dict(receipt)
    answer = {
        'expired': _go_status(handle),
        'missing_reason': _go_status(handle, reason=None),
        'old_workerd': _go_status(handle, reason=None),
        'plain_failed': _go_status(handle, reason=None),
        'partial': _go_status(handle, status='partial_failure'),
        'completed': _go_status(handle, status='completed'),
        'processing': _go_status(handle, status='processing', reason=None),
        'other_reason': _go_status(handle, reason='allowance_held'),
        'unreadable': go_session.GoAdmissionUnavailable('status lost'),
        'absent': None,
        'target': _go_status(handle),
        'record': _go_status(handle),
        'go_pinned': _go_status(handle),
        'returned_to_go': _go_status(handle),
    }[case]
    if case == 'target':
        args['conversation_id'] = 'target'
        monkeypatch.setattr(go_session_intake, 'check_replay_target', Mock())
    if case == 'record':
        store.rows[ledger]['record_content_id'] = 'record'
    if case == 'go_pinned':
        store.rows[owner] = {'batch_engine': 'go', 'batch_engine_epoch': 5}
        args['routing_pin'] = EnginePin('go', 5)
    if case == 'returned_to_go':
        # Parked by the rollback, then returned to Go at a later epoch: the expired receipt stays.
        store.rows[owner] = {'batch_engine': 'go', 'batch_engine_epoch': 5}
        store.rows[ledger]['engine_epoch'] = 2
        args['routing_pin'] = EnginePin('go', 5)
    status = Mock(side_effect=answer) if isinstance(answer, Exception) else Mock(return_value=answer)
    monkeypatch.setattr(go_session, 'status', status)
    decode = Mock(side_effect=one_unit)
    response = await intake.accept_upload(**args, decode=decode)
    jobs = sum(table == 'jobs' for table, _ in store.rows)
    if case == 'expired':
        assert response is not None and response.status_code == 202
        assert json.loads(bytes(response.body))['job_id'] == 'bp_retry'
        assert jobs == 1 and store.rows[ledger].get('engine') != 'go'
        # The same retry now replays the new job and never admits a second one.
        again = await intake.accept_upload(**args, decode=decode)
        assert again is not None and again.body == response.body
        assert sum(table == 'jobs' for table, _ in store.rows) == 1
        return
    assert jobs == 0 and store.rows[ledger]['engine'] == 'go'
    assert response is not None
    if case in ('unreadable', 'absent'):
        assert response.status_code == 503
    elif case == 'record':
        assert response.status_code == 503
    elif case in ('go_pinned', 'returned_to_go'):
        assert response.status_code == 202 and json.loads(bytes(response.body))['status'] == 'failed'
    else:
        assert response.status_code in (202, 409)
        if response.status_code == 202:
            assert json.loads(bytes(response.body))['job_id'] == handle
    decode.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'pin,reopenable,readmitted',
    [
        (EnginePin('go', 5), True, True),
        (EnginePin('go', 5), False, False),
        (EnginePin('python', 5), True, True),
        (EnginePin('python', 5), False, True),
        (None, False, True),
    ],
    ids=['go_reopens', 'go_keeps_expired', 'python_expired', 'python_expired_plain', 'no_pin'],
)
async def test_expired_receipt_and_reopen_never_both_answer(monkeypatch, pin, reopenable, readmitted):
    """A receipt from an earlier epoch whose upload lapsed: an owner back in Go re-admits it only when Go
    would transcribe it again; any owner not in Go re-admits it as an expired upload."""
    handle = 'bp_go_' + 'd' * 64
    receipt = {'engine': 'go', 'status': 'go_session_receipt', 'job_id': handle, 'engine_epoch': 2}
    answer = _go_status(handle, **({'reopenable': True} if reopenable else {}))
    monkeypatch.setattr(go_session, 'status', Mock(return_value=answer))
    from tests.support.firestore_read_pair import paired

    with paired(monkeypatch, 'uid') as state:
        response = await go_session_intake.prior_go_response('uid', receipt, None, pin=pin, readmit_expired=True)
        assert state.outcome == ('unresolved' if readmitted else 'retry')
    if readmitted:
        assert response is None
    else:
        assert response is not None and json.loads(bytes(response.body))['job_id'] == handle


@pytest.mark.asyncio
async def test_concurrent_reuploads_of_an_expired_go_receipt_admit_one_job(vad_intake, monkeypatch):
    store, artifacts, classify, _ = vad_intake
    monkeypatch.setenv('BATCH_PIPELINE_INTAKE_SILENCE_DROP_ENABLED', 'false')
    args = upload_arguments()
    handle = 'bp_go_' + 'c' * 64
    store.rows['owners', owner_key(args['uid'])] = {'batch_engine': 'python', 'batch_engine_epoch': 5}
    store.rows['content', f"{args['uid']}/{args['content_id']}"] = {
        'engine': 'go',
        'status': 'go_session_receipt',
        'job_id': handle,
    }
    monkeypatch.setattr(go_session, 'status', Mock(return_value=_go_status(handle)))
    first, second = await asyncio.gather(
        intake.accept_upload(**args, decode=Mock(side_effect=one_unit)),
        intake.accept_upload(**args, decode=Mock(side_effect=one_unit)),
    )
    assert sum(table == 'jobs' for table, _ in store.rows) == 1
    assert {first.status_code, second.status_code} <= {202, 409}
    assert 202 in (first.status_code, second.status_code)


@pytest.mark.asyncio
@pytest.mark.parametrize('engine', ['to_go', 'go'])
async def test_go_owner_is_never_parked_by_python(vad_intake, monkeypatch, engine):
    """A Go owner reaching Python is refused with the retryable 503 and moved nowhere."""
    store, _, _, _ = vad_intake
    args = upload_arguments()
    owner = 'owners', owner_key(args['uid'])
    row = {'batch_engine': engine, 'batch_engine_epoch': 4, 'go_batch_external': True}
    store.rows[owner] = dict(row)
    finish = Mock()
    monkeypatch.setattr(go_session_intake, 'finish_external_go_handback', finish)
    assert not hasattr(go_session_intake, 'park_external_go_owner')
    response = await intake.accept_upload(**args, decode=Mock(side_effect=one_unit))
    assert response is not None and response.status_code == 503
    assert response.headers['Retry-After'] == '30'
    assert attribute(response)[2] == 'go_intake_paused'
    assert store.rows[owner] == row
    finish.assert_not_called()
    assert not any(table == 'jobs' for table, _ in store.rows)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'engine,step0,enabled,enroll',
    [
        ('python', False, False, False),
        ('python', False, True, True),
        ('python', True, True, False),
        ('go', False, False, False),
        ('to_go', False, False, False),
        ('to_python', False, False, False),
    ],
)
async def test_external_enrollment_requires_record_settlement(monkeypatch, engine, step0, enabled, enroll):
    monkeypatch.setenv('GO_BATCH_EXTERNAL_RECORD_SETTLEMENT_ENABLED', str(enabled).lower())
    monkeypatch.setattr(go_session_intake, 'session_log_configured', lambda: True)
    monkeypatch.setattr(go_session_intake, 'step0_session_cohort_contains', lambda uid: step0)
    monkeypatch.setattr(go_session_intake, 'external_session_cohort_contains', lambda uid, **_: True)
    handoff = Mock(return_value=EnginePin('to_go', 5))
    monkeypatch.setattr(go_session_intake, 'begin_go_handoff', handoff)
    pin = EnginePin(engine, 4)
    policy = SimpleNamespace(batch_enabled=True, policy_id='test')
    result, cause = await go_session_intake.enroll_external_owner(
        'uid', None, 'content', pin, None, LegacySyncMode.DARK, policy, exclusions=()
    )
    assert cause is None
    assert result is (handoff.return_value if enroll else pin)
    assert handoff.call_count == int(enroll)


@pytest.mark.asyncio
@pytest.mark.parametrize('generation', [None, 0, 17])
async def test_backfill_go_replay_after_lost_ack_uses_committed_content(vad_intake, monkeypatch, generation):
    monkeypatch.setenv('GO_BATCH_EXTERNAL_RECORD_SETTLEMENT_ENABLED', 'true')
    from utils.batch_pipeline import go_backfill

    store, *_ = vad_intake
    content = 'a' * 64
    monkeypatch.setenv('GO_BATCH_BACKFILL_ROUTE', 'on')
    monkeypatch.setattr(intake, 'session_log_configured', lambda: True)
    for module in (go_backfill, go_session_intake):
        monkeypatch.setattr(module, 'external_session_cohort_contains', lambda uid, **_: True)
        monkeypatch.setattr(module, 'step0_session_cohort_contains', lambda uid: False)
    monkeypatch.setattr(go_session_intake, 'session_log_configured', lambda: True)
    monkeypatch.setattr(go_session_intake, 'session_cohort_contains', lambda uid, **_: True)
    monkeypatch.setattr(go_session_intake, '_refuse_denied_recording_policy', lambda user: None)
    monkeypatch.setattr(go_session_intake, 'begin_go_handoff', lambda *args, **kw: EnginePin('to_go', 5))
    kwargs = upload_arguments()
    kwargs.update(content_id=content, job_id=content[:32], routing_pin=EnginePin(), decode=one_unit, vendor_table=False)
    if generation is not None:
        store.generation = generation
        store.claim_token = 'b' * 32
        store.prepare_go = lambda uid, keys: ('test-bucket', 1025)
        kwargs.update(admission_store=store, backfill=go_backfill.Backfill(content, generation=generation))
    else:
        kwargs.update(backfill=go_backfill.Backfill(content, '2026-10', 'trial', accepted_at=1791000000.5))
    durable = {'content_id': content, 'found': False}
    sends, headers = [], []

    def call(method, path, uid, *args, **kwargs):
        if method == 'GET':
            assert path.endswith(content)
            return durable.copy()
        body = json.loads(args[0])
        sends.append(body)
        headers.append(json.loads(kwargs['capture'] or b'{}'))
        durable.update(found=True, job_id='bp_go_' + body['chunk_keys'][0], segments=1)
        raise TimeoutError('synthetic lost reply')

    monkeypatch.setattr(go_session, '_call', call)
    first = await intake.accept_upload(**kwargs)
    assert first.status_code == 503 and len(sends) == 1
    [sent] = sends
    assert sent['content_id'] == content and sent['lane'] == 'backfill'
    meta = sent['chunks'][0]['meta']
    assert meta['fresh'] is False and meta['engine_epoch'] == 5
    if generation is None:
        assert meta['hold_period'] == '2026-10' and meta['hold_release'] == 'trial' and meta['hold_content'] == content
        assert headers[0]['hold_accepted_at'] == '2026-10-03T04:00:00.500000+00:00'
        assert 'hold_accepted_at' not in meta  # A workerd that does not know a body field refuses the upload.
    else:
        assert meta['journal_generation'] == generation and sent['journal_claim'] == store.claim_token
        assert 'hold_accepted_at' not in headers[0]
    kwargs.update(routing_pin=EnginePin('go', 5), decode=lambda _: pytest.fail('re-decoded committed work'))
    replay = await intake.accept_upload(**kwargs)
    assert replay.status_code == 202 and json.loads(replay.body)['job_id'] == durable['job_id']
    assert len(sends) == 1 and not any(table == 'jobs' for table, _ in store.rows)


@pytest.mark.asyncio
@pytest.mark.parametrize('accepted_at', [1791000000.5, None])
async def test_python_keeps_when_a_held_file_was_accepted(vad_intake, accepted_at):
    from utils.batch_pipeline import go_backfill

    store, *_ = vad_intake
    held = go_backfill.Backfill('a' * 64, '2026-10', 'trial', accepted_at=accepted_at)
    response = await intake.accept_upload(**upload_arguments(), decode=one_unit, backfill=held)
    assert response.status_code == 202
    for name in ('intakes', 'jobs'):
        [row] = [value for (table, _), value in store.rows.items() if table == name]
        assert row.get('held_accepted_at') == accepted_at and ('held_accepted_at' in row) is bool(accepted_at)


@pytest.mark.parametrize('flag', [None, 'off', 'true', 'ON'])
def test_backfill_default_closed_and_send_time_rollback(monkeypatch, flag):
    from utils.batch_pipeline import go_backfill

    monkeypatch.setattr(go_backfill, 'external_session_cohort_contains', lambda uid, **_: True)
    monkeypatch.setattr(go_session_intake, 'session_cohort_contains', lambda uid, **_: True)
    if flag is None:
        monkeypatch.delenv('GO_BATCH_BACKFILL_ROUTE', raising=False)
    else:
        monkeypatch.setenv('GO_BATCH_BACKFILL_ROUTE', flag)
    source = go_backfill.Backfill('a' * 64, generation=0)
    assert not source.enabled('synthetic-owner')
    assert go_session_intake._submit_admitted('synthetic-owner', None, 1, 'backfill', {'backfill': source}) is None


@pytest.mark.parametrize('cause', list(batch_rollout.RefusalCause))
async def test_fresh_refusal_preserves_python_receipt_and_counts_once(vad_intake, monkeypatch, cause):
    monkeypatch.setenv('GO_BATCH_EXTERNAL_RECORD_SETTLEMENT_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_PYTHON_INTAKE_REFUSE', 'true')
    monkeypatch.setattr(go_session_intake, 'session_log_configured', lambda: True)
    monkeypatch.setattr(go_session_intake, 'step0_session_cohort_contains', lambda uid: False)
    monkeypatch.setattr(go_session_intake, 'external_session_cohort_contains', lambda uid, **_: True)
    refusal = Mock(side_effect=GoCohortRefused('synthetic-private-detail', cause=cause))
    monkeypatch.setattr(go_session_intake, 'begin_go_handoff', refusal)
    monkeypatch.setattr(intake, 'decode_for_intake', lambda *a, **kw: one_unit(60))
    counter = batch_rollout.python_intake('ok', 'other', cause)
    before = counter._value.get()
    response = await intake.accept_upload(**upload_arguments(), routing_pin=EnginePin())
    assert response is not None and response.status_code == 202
    refusal.assert_called_once()
    assert counter._value.get() == before + 1


@pytest.mark.parametrize('race', ['none', 'charge', 'token', 'marker', 'revision', 'missing', 'ambiguous'])
def test_native_rollback_adopts_only_exact_unbilled_submission(cohort, monkeypatch, race):
    monkeypatch.setenv('BATCH_PIPELINE_RECORD_PROTOCOL_READY', 'true')
    store = MemoryStore()
    uid, cid = 'synthetic-owner', 'capture'
    content, segment = record_identity(uid, cid)
    works, binding = proposal(segment=segment)
    works = [replace(works[0], conversation_id=cid)]
    binding = replace(
        binding,
        content_id=content,
        record_origin=True,
        native_record=True,
        target_conversation_id=cid,
        privacy_generation=0,
    )
    store.rows['conversations', f'{uid}/{cid}'] = {
        'status': 'completed',
        'record_lane_owner': 'batch_live_v1',
        'record_audio_closed': True,
        'record_upload_revision': 2 if race == 'revision' else 1,
    }
    receipt = {
        'engine': 'go',
        'kind': 'native_record',
        'claim_token': 'a',
        'job_id': 'handle',
        'submit_state': 'ambiguous' if race == 'ambiguous' else 'submitted',
        'upload_revision': 1,
        'server_batch_only': True,
    }
    key = ('content', f'{uid}/{content}')
    store.rows[key] = dict(receipt)
    if race == 'charge':
        store.rows[key]['usage_committed_at'] = 100
    if race == 'token':
        store.rows[key]['claim_token'] = 'b'
    if race == 'missing':
        del store.rows[key]
    store.rows['jobs', segment] = {
        'state': 'record_pending',
        'owner_id': uid,
        'conversation_id': cid,
        'record_content_id': content,
        'privacy_generation': 0,
        'owner_key': owner_key(uid),
        'go_native_record': {'claim_token': 'b' if race == 'marker' else 'a', 'handle': 'handle'},
    }
    before = store.rows.get(key, {}).copy()
    outcome = admit(store, works, binding, 100, namespace=NAMESPACE, record_handback=receipt)
    if race == 'none':
        assert outcome['outcome'] == 'batch'
        assert store.rows[key]['job_id'] == binding.job_id
        assert 'go_native_record' not in store.rows['jobs', segment]
    else:
        assert outcome['outcome'] == 'busy'
        assert store.rows.get(key, {}) == before
        assert store.rows['jobs', segment]['state'] == 'record_pending'


@pytest.mark.asyncio
async def test_fully_overlapping_upload_never_publishes_a_chunk_anchor(vad_intake, monkeypatch):
    from database import archive_links
    from tests.unit.test_batch_wal_overlap import NOW, RATE, samples
    from tests.unit.test_sync_archive_links import snapshot, bucket
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestoreSnapshot
    from utils.batch_pipeline import archive_followup, wal_overlap
    from utils.sync.capture import chunk_identity

    store, artifacts, *_ = vad_intake
    monkeypatch.setattr(intake.time, 'time', lambda: NOW)
    args = {**upload_arguments(), 'client_device_id': 'device'}
    uid = args['uid']
    unit = audio_unit(NOW, samples(RATE, 1))
    anchor = chunk_identity(uid, args['source'], 'device', False, NOW)
    prior = replace(item('prior', owner=uid, capture=NOW, duration=1), conversation_id=anchor, privacy_generation=0)
    plan = wal_overlap.IntakeOverlap(store, artifacts, uid, 'device', args['source'], False, 0, 'prior', NOW)
    assert plan.trim(unit, 0) == [unit]
    plan.note(prior)
    admit(
        store,
        [prior],
        ProjectionBinding(uid, 'bp_prior', 'prior', ('prior',)),
        NOW,
        namespace=NAMESPACE,
        wal_overlap_commit=plan.commit,
    )
    monkeypatch.setattr(artifacts, 'fetch_audio', lambda _: unit.wav)
    monkeypatch.setattr(intake, 'decode_for_intake', lambda *a, **kw: (v for v in [unit]))
    client = StrictFirestore()
    client.write_option = Mock(return_value=None)
    monkeypatch.setattr(StrictFirestoreSnapshot, 'update_time', 1, raising=False)
    ref = archive_links.pending(client, uid, args['content_id'])
    b, blob = bucket()
    blob.name = f'raw-mobile-batch/{uid}/synthetic'
    blob.metadata = {}
    client.rows[ref.path] = {'owner': uid, 'state': 'waiting', 'paths': [blob.name], 'since': 1}
    run = store.run

    def bridge(body):
        def invoke(tx):
            tx.client = client
            tx.transaction = client.transaction()
            return body(tx)

        return run(invoke)

    monkeypatch.setattr(store, 'run', bridge)
    response = await intake.accept_upload(**args)
    assert response.status_code == 200
    assert client.rows[ref.path]['covered'] and not client.rows[ref.path]['ids']
    archive_followup.deliver(client, b, snapshot(ref))
    assert blob.metadata == {archive_links.UNCERTAIN: archive_links.INCOMPLETE}
    assert any(r.get('state') == 'covered' for r in client.rows.values())


def test_admission_records_live_overlap_without_upload_context(cohort):
    store = MemoryStore()
    works, binding = proposal()
    assert submit(store, [replace(works[0], live_receipt_overlap_samples=(0, 10))], binding)['outcome'] == 'batch'
    assert store.rows['intakes', binding.job_id]['archive_cut']
    assert store.rows['content', f'{binding.owner_id}/{binding.content_id}']['archive_cut']
