"""C8 provider-STT stage on the real admission, intent and merge transactions (synthetic only)."""

from utils.batch_pipeline import intake_support
from utils.batch_pipeline import provider_stt_admission

import asyncio
import json
import logging
import math
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI
from google.api_core.exceptions import NotFound, ServiceUnavailable
from fastapi.testclient import TestClient

from database import (
    batch_pipeline_intake,
    batch_privacy_cert,
    batch_provider_dispatch,
    deleted_time as stored_deleted_time,
)
from database.batch_pipeline_policy import unit_privacy_ids
from database.deleted_time import AccountScope
from database.jobstore.postgres_store import PostgresStore
from database import sync_ledger  # noqa: F401  # warm legacy_dark's lazy ledger import outside the call budget
from database.firestore_transaction_retry import FirestoreContentionExhausted
from routers import batch_provider_stt
from utils.batch_pipeline.intake import stranded_adopter
from testing.pipeline_sim.store import CustomerData, SimStore
from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem, WorkResult
from utils.batch_pipeline.merge import OrderedMerge
from utils.batch_pipeline import dispatch_hold, merge, provider_stt, vendor_admission, vendor_route_metrics
from unittest.mock import Mock

from config.batch_pipeline import allowance_hold_retry_seconds
from config.policy import BatchUnitPolicy
from testing.pipeline_sim.trace import GOLDEN_CONFIGS
from utils.batch_pipeline import admission  # warm its fair-use/backfill imports outside the call budget
from utils.batch_pipeline.provider_stt import ABANDON_SECONDS, RUNNING, ProviderSttStage
from utils.batch_pipeline.provider_stt_admission import PENDING, SttRoute, resolve_route
from utils.batch_pipeline.vendor_route_contracts import CUT_FIELD
from utils.batch_pipeline.recovery_disposition import RecoveryFailure
from utils.batch_pipeline.scheduler import Scheduler, owner_key
from utils.observability.reasons import DispatchRefusalReason, VendorAttemptOutcome

OWNER = 'synthetic-owner'
# Traces of the C8 simulation configs (testing/pipeline_sim/trace.py GOLDEN_CONFIGS).
GOLDEN_DIR = Path(__file__).parent / 'fixtures' / 'pipeline_sim_goldens'
PROVIDER_GOLDENS = ('provider_stt_ja', 'provider_stt_unsupported', 'provider_stt_byok')
RETIREMENT_GOLDENS = (*PROVIDER_GOLDENS, 'legacy_retirement_multi', 'legacy_retirement_und')
JA = SttRoute('provider', 'unsupported_language', 'modulate', 'ja')
POLICY = BatchUnitPolicy(batch_enabled=True, batch_percent=100.0)


# --- route decision -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    'language,byok,expected',
    [
        ('en', False, ('parakeet', 'none', 'none', 'en')),
        ('pt-BR', False, ('parakeet', 'none', 'none', 'pt')),
        (None, False, ('parakeet', 'none', 'none', 'multi')),
        ('', True, ('parakeet', 'byok', 'none', 'multi')),
        ('en', True, ('parakeet', 'byok', 'none', 'en')),
        ('ja', False, ('provider', 'unsupported_language', 'modulate', 'ja')),
        ('zh_Hans', True, ('provider', 'byok', 'modulate', 'zh')),
    ],
)
def test_route_is_decided_by_language_and_byok_only_records_funding(language, byok, expected):
    route = resolve_route(language, byok=byok)
    assert (route.stt_route, route.provider_reason, route.provider_service, route.language) == expected


@pytest.mark.parametrize(
    'values',
    [
        ('gpu', 'none', 'none', 'en'),
        ('provider', 'none', 'none', 'ja'),
        ('parakeet', 'none', 'modulate', 'en'),
        ('provider', 'unsupported_language', 'whisper', 'ja'),
        ('provider', 'unsupported_language', 'modulate', ''),
    ],
)
def test_route_fields_are_closed(values):
    with pytest.raises(ValueError):
        SttRoute(*values)


# --- harness ------------------------------------------------------------------------------------


class Artifacts:
    """Deterministic per-token result objects, as ArtifactStore.persist_recovery_result."""

    def __init__(self):
        self.results: dict[str, dict] = {}
        self.fetches = 0
        self.fail_persist = False

    def fetch_audio(self, item):
        self.fetches += 1
        return b'synthetic-only'

    def persist_recovery_result(self, item, payload, token):
        if self.fail_persist:
            raise OSError('synthetic storage outage')
        uri = f'gs://synthetic/results/{item.segment_id}/{token}.enc'
        self.results[uri] = payload
        return uri

    def recover_result(self, item, token):
        uri = f'gs://synthetic/results/{item.segment_id}/{token}.enc'
        return (uri, self.load_result(item, uri)) if uri in self.results else None

    def load_result(self, item, uri):
        return self.results[uri]


class Outbox:
    """Records transactional enqueues; the row write itself is lane 9's (contract (b))."""

    def __init__(self):
        self.enqueued: list[tuple] = []

    def enqueue(self, dedupe_key, owner_id, payload, available_at, *, tx=None, now):
        assert tx is not None, 'provider rows must commit with their admission'
        self.enqueued.append((dedupe_key, owner_id, dict(payload), available_at))
        from database.outbox import EnqueueResult

        return EnqueueResult(dedupe_key, False, f'wake-{dedupe_key}')


class Vendor:
    """``before`` runs ahead of the dispatch check, which runs where both real clients run it."""

    def __init__(self, error: Exception | None = None, *, before=lambda: None):
        self.calls = 0
        self.error, self.before = error, before

    def __call__(self, item, language, inspected, *, service):
        self.before()
        try:
            next(vendor_admission.AudioDispatch().sync_auth_flow(None))
        except Exception:
            raise provider_stt._AdmissionRefused('provider', 'operation_failed') from None
        self.calls += 1
        if self.error is not None:
            raise self.error
        _, duration, spans = inspected
        return {
            'audio_seconds': duration,
            'speech_seconds': sum(s['end'] - s['start'] for s in spans),
            'speech_spans': spans,
            'words': [{'word': 'synthetic', 'timestamp': [0.5, 1.0], 'speaker': 'SPEAKER_00'}],
            'diarization': {'turns': []},
            'words_provider': service,
            'language': 'ja',
            'recovery_version': 1,
        }


SPEECH = (b'\0\0' * 16000 * 5, 5.0, [{'start': 0.5, 'end': 3.0}])
SILENCE = (b'\0\0' * 16000 * 5, 5.0, [])


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_PERCENT', '100')
    customer = CustomerData()
    customer.add_user(OWNER)
    customer.add_conversation(OWNER, 'conv-1')
    return customer, SimStore(customer)


def item(segment_id, capture_at, *, compute=False):
    return WorkItem(
        segment_id,
        OWNER,
        capture_at,
        f'gs://synthetic/audio/{segment_id}',
        5.0,
        Priority.FRESH,
        conversation_id='conv-1',
        privacy_generation=0,
        requires_compute_admission=compute,
    )


def admit(monkeypatch, store, items, content_id, route=None):
    """The real admit() transaction with its ``enqueue`` hook."""
    binding = ProjectionBinding(
        OWNER, 'bp_' + content_id, content_id, tuple(i.segment_id for i in items), language='ja'
    )
    enqueue = provider_stt_admission.provider_enqueue(route, Outbox(), {}) if route is not None else None
    outcome = batch_pipeline_intake.admit(store, items, binding, 100.0, namespace=store.namespace, enqueue=enqueue)
    assert outcome['outcome'] == 'batch'
    return binding


def job(store, segment_id):
    return store.get('jobs', segment_id)


def stage(store, artifacts, vendor, *, allowed=lambda *_: True, inspect=lambda *_: SPEECH, now=200.0):
    return ProviderSttStage(store, artifacts, stt=vendor, allowed=allowed, inspect=inspect, clock=lambda: now)


# --- admission ----------------------------------------------------------------------------------


def test_provider_unit_is_admitted_outside_the_gpu_ring(world, monkeypatch):
    _, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    row = job(store, 'p1')
    assert row['state'] == PENDING and row['merge_pending'] is True
    assert row['provider_eligible_at'] == 100.0
    assert row['provider_eligibility_source'] == 'provider_admission'
    assert row['stt_route'] == {
        'stt_route': 'provider',
        'provider_reason': 'unsupported_language',
        'provider_service': 'modulate',
        'language': 'ja',
    }
    # The admission policy snapshot is recorded on provider units exactly as the GPU ring does (E1).
    assert row['policy_source'] == 'admission' and row['policy']['policy_id']
    assert not [key for key in store.rows if key[0] in {'queues', 'control'}]
    assert Scheduler(store).pull(200.0, limit=4) == []
    assert store.get('owners', owner_key(OWNER))['revision'] == 1
    assert store.get('content', f'{OWNER}/content-p')['dispatch_protocol'] == 'batch_v1'


def test_provider_enqueue_is_idempotent_and_immutable(world):
    _, store = world
    work = item('p1', 10)
    enqueue = provider_stt_admission.provider_enqueue(JA, Outbox(), {})
    assert store.run(lambda tx: enqueue(tx, work, 100.0, policy=POLICY)) is True
    assert store.run(lambda tx: enqueue(tx, work, 101.0, policy=POLICY)) is False
    other = provider_stt_admission.provider_enqueue(
        SttRoute('provider', 'unsupported_language', 'modulate', 'ko'), Outbox(), {}
    )
    with pytest.raises(ValueError):
        store.run(lambda tx: other(tx, work, 102.0, policy=POLICY))
    with pytest.raises(ValueError):
        store.run(lambda tx: enqueue(tx, item('p2', 11, compute=True), 100.0, policy=POLICY))
    with pytest.raises(ValueError):
        provider_stt_admission.enqueue_in_transaction(None, work, 100.0, route=resolve_route('en'), policy=POLICY)


@pytest.mark.parametrize('timing_store', [None, 'batch', 'sync'])
def test_provider_job_timing_store_is_optional_durable_and_immutable(world, timing_store):
    _, store = world
    work = replace(item('p1', 10), timing_store=timing_store)
    enqueue = provider_stt_admission.provider_enqueue(JA, Outbox(), {})
    assert store.run(lambda tx: enqueue(tx, work, 100.0, policy=POLICY))
    row = job(store, work.segment_id)
    if timing_store is None:
        assert 'timing_store' not in row
    else:
        assert row['timing_store'] == timing_store
    assert not store.run(lambda tx: enqueue(tx, work, 101.0, policy=POLICY))
    if timing_store is None:
        store.run(lambda tx: tx.put('jobs', work.segment_id, {**row, 'timing_store': None}))
        assert not store.run(lambda tx: enqueue(tx, work, 101.0, policy=POLICY))
    for other in {None, 'batch', 'sync'} - {timing_store}:
        with pytest.raises(ValueError, match='different immutable work'):
            store.run(lambda tx: enqueue(tx, replace(work, timing_store=other), 102.0, policy=POLICY))


# --- the stage ----------------------------------------------------------------------------------


def test_one_paid_call_then_result_ready_and_merge_in_capture_order(world, monkeypatch):
    _, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    admit(monkeypatch, store, [item('g1', 20, compute=True)], 'content-g')
    # The later GPU unit finishes first; OrderedMerge must hold it behind the provider unit.
    gpu = Scheduler(store)
    lease = gpu.pull(150.0)[0]
    assert lease.item.segment_id == 'g1'
    store.run(lambda tx: tx.put('jobs', 'g1', {**tx.get('jobs', 'g1'), 'compute_admission_token': lease.token}))
    assert gpu.complete(WorkResult('g1', 'gs://synthetic/results/g1'), lease.token, 151.0)
    merge = OrderedMerge(store)
    assert merge.commit_next(OWNER, 152.0) is None

    artifacts, vendor = Artifacts(), Vendor()
    outcome = stage(store, artifacts, vendor).run('p1')
    assert (outcome.outcome, outcome.reason, outcome.provider_reason) == ('done', 'processed', 'unsupported_language')
    assert vendor.calls == 1
    row = job(store, 'p1')
    assert row['state'] == 'result_ready' and row['result']['outcome'] == 'success'
    assert row['provider_intent']['service'] == 'modulate' and row['provider_intent']['settled_at'] == 200.0
    # Route proof the rollout observer reads from the job doc (no worker route log on this path).
    assert row['stt_route']['stt_route'] == 'provider' and row['stt_route']['provider_service'] == 'modulate'
    assert row['provider_intent']['token'] and 'failure' not in row['provider_intent']
    assert row['provider_intent']['eligible_at'] == 100.0
    assert row['provider_attempts'][0]['eligible_at'] == 100.0
    assert row['provider_attempts'][0]['eligibility_source'] == 'provider_admission'
    provider_entry = merge.commit_next(OWNER, 201.0)
    # Vendor speaker labels are used directly, so projection needs the recovered-result marker.
    assert provider_entry['segment_id'] == 'p1' and provider_entry['recovery_version'] == 1
    gpu_entry = merge.commit_next(OWNER, 202.0)
    assert gpu_entry['segment_id'] == 'g1' and 'recovery_version' not in gpu_entry

    # A duplicate delivery after settlement never calls the vendor again.
    assert stage(store, artifacts, vendor).run('p1').reason == 'superseded'
    assert vendor.calls == 1


def test_byok_unit_is_never_re_held_by_the_keyless_funding_check(world, monkeypatch):
    _, store = world
    unit = item('p1', 10)
    admit(monkeypatch, store, [unit], 'content-p', SttRoute('provider', 'byok', 'soniox', 'tr'))
    artifacts, vendor = Artifacts(), Vendor()
    before = _bucket_audio('soniox', 'modulate_tail', 'byok')
    assert stage(store, artifacts, vendor, allowed=lambda *_: False).run('p1').reason == 'processed'
    assert vendor.calls == 1
    assert _bucket_audio('soniox', 'modulate_tail', 'byok') == before + unit.duration_seconds


def test_unfunded_owner_is_deferred_without_download_or_spend(world, monkeypatch):
    _, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    artifacts, vendor = Artifacts(), Vendor()
    outcome = stage(store, artifacts, vendor, allowed=lambda *_: False).run('p1')
    assert (outcome.outcome, outcome.reason, outcome.available_at) == ('deferred', 'not_due', 260.0)
    assert artifacts.fetches == 0 and vendor.calls == 0
    assert job(store, 'p1')['state'] == PENDING
    assert job(store, 'p1')['provider_eligible_at'] == 260.0
    assert job(store, 'p1')['provider_eligibility_source'] == 'eligibility_deferred_until'


def test_funding_reeligibility_uses_the_persisted_due_boundary(world, monkeypatch):
    _, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    artifacts, vendor = Artifacts(), Vendor()
    denied = stage(store, artifacts, vendor, allowed=lambda *_: _DENIED).run('p1')
    assert denied.outcome == 'deferred'
    assert job(store, 'p1')['provider_eligible_at'] == 2000.0
    assert job(store, 'p1')['provider_eligibility_source'] == 'eligibility_deferred_until'

    assert stage(store, artifacts, vendor, now=2050.0).run('p1').reason == 'processed'
    row = job(store, 'p1')
    assert row['provider_intent']['eligible_at'] == 2000.0
    assert row['provider_intent']['eligibility_source'] == 'eligibility_deferred_until'
    assert row['provider_attempts'][0]['eligible_at'] == 2000.0
    assert row['provider_attempts'][0]['started_at'] == 2050.0


def test_legacy_pending_row_without_eligibility_stays_unpaired_at_start(world, monkeypatch):
    _, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    legacy = job(store, 'p1')
    legacy.pop('provider_eligible_at')
    legacy.pop('provider_eligibility_source')
    store.run(lambda tx: tx.put('jobs', 'p1', legacy))

    outcome = stage(store, Artifacts(), Vendor(), now=2050.0).run('p1')

    assert outcome.reason == 'processed'
    row = job(store, 'p1')
    attempt = row['provider_attempts'][0]
    assert attempt['started_at'] == 2050.0
    assert 'eligible_at' not in attempt
    assert 'eligibility_source' not in attempt
    assert 'eligible_at' not in row['provider_intent']


@pytest.mark.parametrize('reason', ['allowance_exhausted', 'budget_exhausted'])
def test_exhausted_allowance_parks_for_the_hold_window_not_a_minute(world, monkeypatch, reason):
    """A durable denial must not re-wake every minute: those loops starved entitled owners (2026-11-12)."""
    _, store = world
    monkeypatch.setenv('BATCH_ALLOWANCE_HOLD_RETRY_SECONDS', '1800')
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    artifacts, vendor = Artifacts(), Vendor()
    outcome = stage(store, artifacts, vendor, allowed=lambda *_: (False, reason)).run('p1')
    assert (outcome.outcome, outcome.reason, outcome.available_at) == ('deferred', 'not_due', 2000.0)
    assert artifacts.fetches == 0 and vendor.calls == 0
    assert job(store, 'p1')['state'] == PENDING


_DAY = 86400.0
_STAGED = 'gs://based-hardware-batch-pipeline-staging/session-staging/x'
_KEPT = 'gs://based-hardware-batch-pipeline-staging/owners/x'
_DENIED = (False, 'allowance_exhausted')


@pytest.mark.parametrize(
    'age_days, expected',
    [
        (1.0, _DAY),  # far from expiry: the configured 24 h window
        (29.0, _DAY),  # the old terminal is now far from expiry
        (57.5, 0.5 * _DAY),  # next re-check lands at the start of the last day (58 d)
        (58.0, 7200.0),  # inside the last day before the 59-day end: the 2 h re-check
        (58.9, 7200.0),
        (60.0, 7200.0),  # past the end: never longer than the 2 h re-check
    ],
)
def test_long_allowance_hold_rechecks_before_the_staged_audio_expires(monkeypatch, age_days, expected):
    """A 24 h hold must not carry a unit past its audio: a renewal in the last day is seen within 2 h."""
    monkeypatch.setenv('BATCH_ALLOWANCE_HOLD_RETRY_SECONDS', '86400')
    now = 100 * _DAY
    row = {'audio_uri': _STAGED, 'enqueued_at': now - age_days * _DAY}
    assert provider_stt.funding_retry_seconds(_DENIED, job=row, now=now) == pytest.approx(expected)


@pytest.mark.parametrize('age_days', (1.0, 57.5, 58.0, 60.0, 120.0))
def test_a_hold_on_kept_audio_keeps_the_configured_window_at_any_age(monkeypatch, age_days):
    """Kept audio has no last day, so an old hold must not fall back to a 2 h re-check forever (#27930)."""
    monkeypatch.setenv('BATCH_ALLOWANCE_HOLD_RETRY_SECONDS', '86400')
    now = 200 * _DAY
    row = {'audio_uri': _KEPT, 'enqueued_at': now - age_days * _DAY}
    assert provider_stt.funding_retry_seconds(_DENIED, job=row, now=now) == _DAY


def test_restaged_audio_clock_is_the_one_the_hold_respects(monkeypatch):
    monkeypatch.setenv('BATCH_ALLOWANCE_HOLD_RETRY_SECONDS', '86400')
    now = 100 * _DAY
    row = {'audio_uri': _STAGED, 'enqueued_at': now - 58.5 * _DAY, 'audio_staged_at': now - 2 * _DAY}
    assert provider_stt.funding_retry_seconds(_DENIED, job=row, now=now) == _DAY


def test_hold_window_is_unchanged_without_a_staged_clock_or_when_already_short(monkeypatch):
    now = 100 * _DAY
    old = {'audio_uri': _STAGED, 'enqueued_at': now - 58.5 * _DAY}
    monkeypatch.setenv('BATCH_ALLOWANCE_HOLD_RETRY_SECONDS', '86400')
    assert provider_stt.funding_retry_seconds(_DENIED, job={'audio_uri': 'gs://other/x'}, now=now) == _DAY
    assert provider_stt.funding_retry_seconds(_DENIED) == _DAY
    monkeypatch.setenv('BATCH_ALLOWANCE_HOLD_RETRY_SECONDS', '1800')
    assert provider_stt.funding_retry_seconds(_DENIED, job=old, now=now) == 1800.0
    assert provider_stt.funding_retry_seconds((False, 'allowance_unavailable'), job=old, now=now) == (
        provider_stt.FUNDING_RETRY_SECONDS
    )


def test_stage_passes_the_unit_and_clock_to_the_hold(world, monkeypatch):
    _, store = world
    monkeypatch.setenv('BATCH_ALLOWANCE_HOLD_RETRY_SECONDS', '86400')
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    seen = {}
    real = provider_stt.funding_retry_seconds

    def spy(decision, *, job=None, now=None):
        seen.update(job=job, now=now)
        return real(decision, job=job, now=now)

    monkeypatch.setattr(provider_stt, 'funding_retry_seconds', spy)
    stage(store, Artifacts(), Vendor(), allowed=lambda *_: _DENIED).run('p1')
    assert seen['now'] == 200.0 and seen['job']['segment_id'] == 'p1'


def test_transient_denial_keeps_the_short_funding_retry(world, monkeypatch):
    _, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    outcome = stage(store, Artifacts(), Vendor(), allowed=lambda *_: (False, 'allowance_unavailable')).run('p1')
    assert (outcome.outcome, outcome.available_at) == ('deferred', 200.0 + provider_stt.FUNDING_RETRY_SECONDS)


def test_exhausted_allowance_after_inspection_also_parks(world, monkeypatch):
    _, store = world
    monkeypatch.setenv('BATCH_ALLOWANCE_HOLD_RETRY_SECONDS', '1800')
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    vendor = Vendor()
    allowed = Mock(side_effect=[(True, 'entitled'), (False, 'allowance_exhausted')])
    outcome = stage(store, Artifacts(), vendor, allowed=allowed).run('p1')
    assert (outcome.outcome, outcome.available_at) == ('deferred', 2000.0)
    assert vendor.calls == 0 and 'provider_intent' not in job(store, 'p1')


def test_funded_tuple_decision_proceeds_to_the_vendor(world, monkeypatch):
    _, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    vendor = Vendor()
    assert stage(store, Artifacts(), vendor, allowed=lambda *_: (True, 'entitled')).run('p1').reason == 'processed'
    assert vendor.calls == 1


def test_crash_after_paid_call_reconciles_without_a_second_call(world, monkeypatch):
    _, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    artifacts, vendor = Artifacts(), Vendor()
    artifacts.fail_persist = True
    assert stage(store, artifacts, vendor).run('p1').outcome == 'retry'
    assert vendor.calls == 1 and job(store, 'p1')['state'] == RUNNING

    # Redelivery while the result object is missing and the intent is young: wait, never re-spend.
    artifacts.fail_persist = False
    waiting = stage(store, artifacts, vendor, now=300.0).run('p1')
    assert (waiting.outcome, waiting.reason, waiting.available_at) == (
        'deferred',
        'lease_held',
        200.0 + ABANDON_SECONDS,
    )
    assert vendor.calls == 1
    assert job(store, 'p1')['provider_attempts'][0]['eligible_at'] == 100.0

    # The killed delivery had in fact persisted the deterministic object: settle from it.
    token = job(store, 'p1')['provider_intent']['token']
    artifacts.results[f'gs://synthetic/results/p1/{token}.enc'] = Vendor()(None, 'ja', SPEECH, service='modulate')
    assert stage(store, artifacts, vendor, now=310.0).run('p1').reason == 'processed'
    assert vendor.calls == 1 and job(store, 'p1')['state'] == 'result_ready'


@pytest.mark.parametrize('fault', ['persist', 'settle', 'refused'])
def test_provider_result_write_logs_stage_and_type_without_private_content(world, monkeypatch, caplog, fault):
    _, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    artifacts, vendor = Artifacts(), Vendor()
    runner = stage(store, artifacts, vendor)
    private = 'PRIVATE_TRANSCRIPT_AUDIO_SENTINEL'
    if fault == 'persist':
        monkeypatch.setattr(artifacts, 'persist_recovery_result', Mock(side_effect=OSError(private)))
    elif fault == 'settle':
        monkeypatch.setattr(runner.protocol, 'settle', Mock(side_effect=TimeoutError(private)))
    else:
        monkeypatch.setattr(runner.protocol, 'settle', Mock(return_value=False))
    with caplog.at_level(logging.WARNING):
        outcome = runner.run('p1')
    assert outcome.outcome == ('done' if fault == 'refused' else 'retry')
    assert f'route=provider stage={"persist" if fault == "persist" else "settle"}' in caplog.text
    assert (
        f'exception_type={"OSError" if fault == "persist" else "TimeoutError" if fault == "settle" else "none"}'
        in caplog.text
    )
    if fault == 'refused':
        assert 'reason=refused' in caplog.text
    assert private not in caplog.text
    assert all(record.exc_info is None for record in caplog.records)
    assert vendor.calls == 1


# A vendor-called intent always measured positive speech (spans are validated start < end); an
# intent measuring 0 skipped the vendor and settles as silence (test_a_legacy_silent_intent_...).
@pytest.mark.parametrize('stored_speech', [None, 0.5])
def test_abandoned_running_intent_settles_failed_held_without_spend(world, monkeypatch, stored_speech):
    _, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    artifacts, vendor = Artifacts(), Vendor()
    artifacts.fail_persist = True
    stage(store, artifacts, vendor).run('p1')
    assert job(store, 'p1')['provider_intent']['measured_vad_speech_seconds'] == 2.5

    def legacy_or_silence(tx):
        row = tx.get('jobs', 'p1')
        if stored_speech is None:
            row['provider_intent'].pop('measured_vad_speech_seconds')
        else:
            row['provider_intent']['measured_vad_speech_seconds'] = stored_speech
        tx.put('jobs', 'p1', row)

    store.run(legacy_or_silence)
    inspect = Mock(side_effect=AssertionError('reconciliation must not inspect audio'))
    replay = stage(store, artifacts, vendor, inspect=inspect, now=200.0 + ABANDON_SECONDS + 1)
    outcome = replay.run('p1')
    assert (outcome.outcome, outcome.provider_reason) == ('done', 'provider_failed')
    row = job(store, 'p1')
    assert (row['state'], row['recovery_state'], row['merge_pending']) == ('quarantined', 'failed_held', False)
    assert row['provider_intent']['failure'] == {'stage': 'provider', 'reason': 'abandoned_running'}
    if stored_speech is None:
        assert 'measured_held_vad_speech_seconds' not in row
    else:
        assert row['measured_held_vad_speech_seconds'] == stored_speech
    # The builtin route's terminal hold stays outside recovery; duplicate
    # deliveries neither re-download audio nor reopen a paid intent.
    assert replay.protocol.fence.prepare('p1', OWNER, 1200.0) is None
    assert replay.run('p1').reason == 'superseded'
    assert vendor.calls == 1 and artifacts.fetches == 1
    inspect.assert_not_called()


@pytest.mark.parametrize(
    'old, uri, expired',
    [(False, None, False), (True, None, True), (True, _STAGED, True), (False, _STAGED, False), (True, _KEPT, False)],
)
def test_abandoned_provider_attempt_only_fails_over_with_retained_input(world, monkeypatch, old, uri, expired):
    from config.batch_pipeline_retention import LIFECYCLE_SECONDS

    _, store = world
    monkeypatch.setenv('BATCH_VENDOR_FAILOVER_ENABLED', 'true')
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    artifacts, vendor = Artifacts(), Vendor()
    artifacts.fail_persist = True
    stage(store, artifacts, vendor).run('p1')
    if uri is not None:
        store.run(lambda tx: tx.put('jobs', 'p1', {**tx.get('jobs', 'p1'), 'audio_uri': uri}))
    now = 100.0 + LIFECYCLE_SECONDS if old else 201.0 + ABANDON_SECONDS
    replay = stage(store, artifacts, vendor, now=now)
    replay.armed = lambda: True
    replay.failover_routes = lambda _: ('soniox',)

    outcome = replay.run('p1')

    assert outcome.outcome == ('done' if expired else 'deferred')
    assert job(store, 'p1')['state'] == ('quarantined' if expired else PENDING)
    assert vendor.calls == 1 and artifacts.fetches == 1


def test_vad_is_durable_before_vendor_call_and_losing_start_keeps_it(world, monkeypatch):
    _, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)

    def vendor(work, language, inspected, *, service):
        row = job(store, 'p1')
        assert row['provider_intent']['measured_vad_speech_seconds'] == 2.5
        # A concurrent delivery cannot overwrite the winning intent's evidence.
        losing = provider_stt.ProviderSttStore(store).start(
            'p1', 'loser', 201.0, service, measured_vad_speech_seconds=0.0
        )
        assert losing['provider_intent'] == row['provider_intent']
        return Vendor()(work, language, inspected, service=service)

    assert stage(store, Artifacts(), vendor).run('p1').reason == 'processed'
    # The stage catches vendor exceptions, including assertions in this fake.
    # Require success so a failed pre-call assertion cannot pass as failed_held.
    assert job(store, 'p1')['state'] == 'result_ready'


@pytest.mark.parametrize('terminal', [False, True])
@pytest.mark.parametrize('incoming,expected', [(None, 0.5), (0.0, 0.5), (1.0, 1.0)])
def test_every_terminal_hold_reuses_intent_vad(world, monkeypatch, terminal, incoming, expected):
    _, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    protocol = provider_stt.ProviderSttStore(store)
    protocol.start('p1', 'paid-once', 200.0, 'modulate', measured_vad_speech_seconds=0.5)
    failure = {'stage': 'provider', 'reason': 'provider_failed'}
    if terminal:
        # Exhausted failover returns to pending with the prior intent intact.
        def pending(tx):
            row = tx.get('jobs', 'p1')
            row['state'] = PENDING
            tx.put('jobs', 'p1', row)

        store.run(pending)
        assert protocol.terminal('p1', 202.0, failure, measured_held_vad_speech_seconds=incoming)
    else:
        assert (
            protocol.settle('p1', 'paid-once', 202.0, failure=failure, measured_held_vad_speech_seconds=incoming)
            == 'settled'
        )
    assert job(store, 'p1')['measured_held_vad_speech_seconds'] == expected


@pytest.mark.parametrize('next_measurement,expected', [(None, 0.5), (0.0, 0.5), (1.0, 1.0)])
def test_failover_intent_keeps_prior_vad_if_next_inspection_is_missing_or_lower(
    world, monkeypatch, next_measurement, expected
):
    _, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    protocol = provider_stt.ProviderSttStore(store)
    protocol.start('p1', 'first', 200.0, 'modulate', measured_vad_speech_seconds=0.5)
    failure = {'stage': 'provider', 'reason': 'abandoned_running'}
    assert (
        protocol.settle(
            'p1',
            'first',
            1101.0,
            failure=failure,
            attempt_outcome=provider_stt.VendorAttemptOutcome.ABANDONED,
            failover_to=('soniox',),
        )
        == 'failover'
    )
    started = protocol.start('p1', 'alternate', 1102.0, 'soniox', measured_vad_speech_seconds=next_measurement)
    assert started['provider_intent']['measured_vad_speech_seconds'] == expected
    assert protocol.settle('p1', 'alternate', 2003.0, failure=failure) == 'settled'
    assert job(store, 'p1')['measured_held_vad_speech_seconds'] == expected


@pytest.mark.parametrize(
    'error,expected',
    [
        (RecoveryFailure('provider', 'provider_failed'), {'stage': 'provider', 'reason': 'provider_failed'}),
        (RecoveryFailure('response_validation', 'empty_asr'), {'stage': 'response_validation', 'reason': 'empty_asr'}),
        (RuntimeError('synthetic'), {'stage': 'provider', 'reason': 'operation_failed'}),
    ],
)
def test_kill_switch_off_keeps_vendor_failure_terminal(world, monkeypatch, error, expected):
    monkeypatch.setenv('BATCH_PIPELINE_INDEPENDENT_LANGUAGE_RECOVERY_ENABLED', 'false')
    _, store = world
    unit = item('p1', 10)
    admit(monkeypatch, store, [unit], 'content-p', JA)
    artifacts, vendor = Artifacts(), Vendor(error)
    before = _bucket_audio('modulate', 'ja', 'unsupported_language')
    outcome = stage(store, artifacts, vendor).run('p1')
    assert (outcome.outcome, outcome.reason, outcome.provider_reason) == ('done', 'processed', 'provider_failed')
    row = job(store, 'p1')
    # Not 'held': quarantine recovery's candidate query (held/prepared/running) must not spend a second call.
    assert (row['state'], row['recovery_state'], row['merge_pending']) == ('quarantined', 'failed_held', False)
    assert row['provider_intent']['failure'] == expected
    # Held VAD evidence from the CPU Silero inspection (SPEECH: 0.5s), as quarantine recovery records it.
    assert row['measured_held_vad_speech_seconds'] == 2.5
    assert vendor.calls == 1
    assert _bucket_audio('modulate', 'ja', 'unsupported_language') == before + unit.duration_seconds


def test_silence_settles_without_a_vendor_call(world, monkeypatch):
    _, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    artifacts, vendor = Artifacts(), Vendor()
    assert stage(store, artifacts, vendor, inspect=lambda *_: SILENCE).run('p1').reason == 'processed'
    assert vendor.calls == 0
    assert job(store, 'p1')['result']['outcome'] == 'silence'


def test_invalid_audio_settles_failed_held_without_a_vendor_call(world, monkeypatch):
    _, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)

    def broken(*_):
        raise RecoveryFailure('audio_validation', 'invalid_audio')

    artifacts, vendor = Artifacts(), Vendor()
    stage(store, artifacts, vendor, inspect=broken).run('p1')
    assert vendor.calls == 0
    assert job(store, 'p1')['provider_intent']['failure'] == {'stage': 'audio_validation', 'reason': 'invalid_audio'}
    # No inspection, no measurement: the held VAD census stays unknown rather than claiming silence.
    assert 'measured_held_vad_speech_seconds' not in job(store, 'p1')


def test_privacy_fence_discards_before_any_spend(world, monkeypatch):
    customer, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    customer.block_privacy(OWNER)
    artifacts, vendor = Artifacts(), Vendor()
    assert stage(store, artifacts, vendor).run('p1').reason == 'privacy_blocked'
    assert artifacts.fetches == 0 and vendor.calls == 0


def _gpu_sibling_ready(store, monkeypatch):
    """A later GPU capture for the same owner, completed and waiting behind the provider unit."""
    admit(monkeypatch, store, [item('g1', 20, compute=True)], 'content-g')
    gpu = Scheduler(store)
    lease = gpu.pull(150.0)[0]
    store.run(lambda tx: tx.put('jobs', 'g1', {**tx.get('jobs', 'g1'), 'compute_admission_token': lease.token}))
    from utils.batch_pipeline.contracts import WorkResult

    assert gpu.complete(WorkResult('g1', 'gs://synthetic/results/g1'), lease.token, 151.0)
    merge = OrderedMerge(store)
    assert merge.commit_next(OWNER, 152.0) is None  # held behind p1
    return merge


def test_superseded_provider_unit_releases_the_owner_merge(world, monkeypatch):
    """M1 L08-1: a ProjectionBlocked unit used to close its outbox row and keep merge_pending forever."""
    _, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    merge = _gpu_sibling_ready(store, monkeypatch)
    ledger_key = f'{OWNER}/content-p'
    store.run(lambda tx: tx.put('content', ledger_key, {**tx.get('content', ledger_key), 'dispatch_protocol': 'v2'}))
    artifacts, vendor = Artifacts(), Vendor()
    outcome = stage(store, artifacts, vendor).run('p1')
    assert (outcome.outcome, outcome.reason) == ('discarded', 'superseded')
    assert artifacts.fetches == 0 and vendor.calls == 0
    row = job(store, 'p1')
    assert row['state'] == provider_stt.SUPERSEDED and row['merge_pending'] is False
    assert merge.commit_next(OWNER, 210.0)['segment_id'] == 'g1'  # the later sibling now commits


def test_redirect_topology_fence_defers_and_keeps_the_unit(world, monkeypatch):
    """Invalid redirect topology is not deletion (custody precedent): keep the row and the job."""
    customer, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    customer.client.rows[('users', OWNER, 'conversations', 'conv-1')] = {'deleted': True, 'sync_merged_into': 'gone'}
    artifacts, vendor = Artifacts(), Vendor()
    outcome = stage(store, artifacts, vendor).run('p1')
    assert (outcome.outcome, outcome.reason) == ('deferred', 'not_due')
    assert outcome.defer_cause == 'dispatch_unavailable_1'
    assert vendor.calls == 0 and job(store, 'p1')['state'] == PENDING and job(store, 'p1')['merge_pending']


def test_erasure_fence_releases_the_unit_before_the_row_is_acked(world, monkeypatch):
    """A deletion fence revokes the unit through the fence-bypass store write (no purge is assumed)."""
    customer, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    customer.delete_conversation(OWNER, 'conv-1')
    vendor = Vendor()
    assert stage(store, Artifacts(), vendor).run('p1').reason == 'privacy_blocked'
    row = job(store, 'p1')
    assert row['state'] == 'privacy_blocked' and row['merge_pending'] is False and vendor.calls == 0


def test_deleted_merge_survivor_releases_the_donor_unit(world, monkeypatch):
    """M1 re-review L08-4: deleting the survivor tombstones only the survivor, so no purge reaches a job that
    still names the donor; the walk donor -> survivor raises conversation_deleted at the stage."""
    customer, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    customer.merge_conversation(OWNER, 'conv-1', 'conv-2')
    customer.delete_conversation(OWNER, 'conv-2')
    assert stage(store, Artifacts(), Vendor()).run('p1').reason == 'privacy_blocked'
    row = job(store, 'p1')
    assert row['state'] == 'privacy_blocked' and row['merge_pending'] is False


def test_gpu_units_are_never_taken_by_the_provider_stage(world, monkeypatch):
    _, store = world
    admit(monkeypatch, store, [item('g1', 20, compute=True)], 'content-g')
    artifacts, vendor = Artifacts(), Vendor()
    assert stage(store, artifacts, vendor).run('g1').reason == 'superseded'
    assert artifacts.fetches == 0 and vendor.calls == 0
    assert job(store, 'g1')['state'] == 'ready'


# --- goldens ------------------------------------------------------------------------------------


def _golden(name):
    return json.loads((GOLDEN_DIR / f'{name}.json').read_text())


@pytest.mark.parametrize('name', ('provider_stt_ja', 'provider_stt_unsupported'))
def test_provider_goldens_pin_one_paid_call_and_no_gpu_or_legacy(name):
    golden = _golden(name)
    assert golden['config'] == name and golden['schema'] == 'pipeline_sim.trace/v1'
    assert golden['segments']
    for segment in golden['segments'].values():
        states = [entry.split(' ', 1)[1] for entry in segment['job_transitions']]
        assert states[0] == PENDING and 'leased' not in states and 'ready' not in states
        assert segment['paid_calls'] == 1
        assert segment['final_job']['state'] == 'committed'
        assert segment['final_job']['stt_route']['stt_route'] == 'provider'
    assert golden['totals']['paid_calls'] == len(golden['segments'])
    # Every upload is admitted to batch and projected: no legacy fallback.
    assert all(u['intake'] == 'admitted' and u['conversation']['projected'] for u in golden['uploads'])


def test_byok_golden_pins_the_ordinary_gpu_route_and_no_vendor_spend():
    golden = _golden('provider_stt_byok')
    for segment in golden['segments'].values():
        states = [entry.split(' ', 1)[1] for entry in segment['job_transitions']]
        assert states[:2] == ['ready', 'leased'] and PENDING not in states
        assert segment['paid_calls'] == 0
        assert 'stt_route' not in segment['final_job']
        assert segment['final_job']['policy']['provider_reason'] == 'byok'
        assert segment['final_job']['policy']['stt_route'] == 'parakeet'
    assert golden['totals']['paid_calls'] == 0


@pytest.mark.parametrize('name', PROVIDER_GOLDENS)
def test_provider_golden_is_pinned_by_the_simulation(name):
    # test_pipeline_characterization re-runs every GOLDEN_CONFIGS entry and requires a byte-identical trace.
    assert name in GOLDEN_CONFIGS and (GOLDEN_DIR / f'{name}.json').exists()


@pytest.fixture(scope='module')
def retirement_traces():
    from dataclasses import replace
    from testing.pipeline_sim.trace import trace

    return {
        (name, mode): trace(replace(GOLDEN_CONFIGS[name](), legacy_sync=mode))
        for name in RETIREMENT_GOLDENS
        for mode in ('draining', 'dark')
    }


@pytest.mark.parametrize('name', RETIREMENT_GOLDENS)
@pytest.mark.parametrize('mode', ['draining', 'dark'])
def test_retirement_modes_match_the_c8_characterization_goldens(name, mode, retirement_traces):
    assert retirement_traces[name, mode] == _golden(name)


@pytest.mark.parametrize('name', ['legacy_retirement_multi', 'legacy_retirement_und'])
def test_unknown_language_goldens_pin_worker_barrier_and_retained_recovery(name):
    golden = _golden(name)
    assert golden['segments']
    for segment in golden['segments'].values():
        states = [entry.split(' ')[1] for entry in segment['job_transitions']]
        assert 'quarantined' in states
        assert segment['paid_calls'] == 1
        assert segment['final_job']['state'] == 'committed'
        assert segment['final_job']['recovery_state'] == 'recovered'
    assert all(upload['intake'] == 'admitted' and upload['conversation']['projected'] for upload in golden['uploads'])


@pytest.mark.parametrize('language', ['', 'multi', 'en', 'pt', 'uk', 'ja', 'ko', 'zh', 'sw', 'xx'])
@pytest.mark.parametrize('byok', [False, True])
def test_intake_fallback_condition_is_unchanged_at_legacy_sync_on(language, byok):
    from config.stt_provider_policy import PARAKEET_SUPPORTED_LANGUAGES_BY_MODEL

    before = language not in (PARAKEET_SUPPORTED_LANGUAGES_BY_MODEL['nvidia/parakeet-tdt-0.6b-v3'] - {'multi'})
    after = resolve_route(language, byok=byok).stt_route == 'provider' or language in {'', 'multi'}
    assert before == after


# --- admit() hooks --------------------------------------------------------------------------------


def test_provider_enqueue_writes_the_outbox_row_in_the_admission_transaction(world):
    _, store = world
    outbox, wakes = Outbox(), {}
    binding = ProjectionBinding(OWNER, 'bp_content-p', 'content-p', ('p1',))
    enqueue = provider_stt_admission.provider_enqueue(JA, outbox, wakes)
    batch_pipeline_intake.admit(store, [item('p1', 10)], binding, 100.0, namespace=store.namespace, enqueue=enqueue)
    assert outbox.enqueued == [('p1', OWNER, {'segment_id': 'p1'}, 100.0)]
    assert 'adopted_legacy_job_id' not in store.get('content', f'{OWNER}/content-p')
    assert wakes == {'p1': 'wake-p1'}
    # A retried upload finds the batch ledger and enqueues nothing new.
    batch_pipeline_intake.admit(store, [item('p1', 10)], binding, 101.0, namespace=store.namespace, enqueue=enqueue)
    assert len(outbox.enqueued) == 1


def _stranded(store, row):
    store.run(lambda tx: tx.put('content', f'{OWNER}/content-s', row))


def test_admit_adopts_only_what_the_hook_re_validates(world):
    _, store = world
    stranded = {'status': 'retryable', 'job_id': 'legacy-1'}
    _stranded(store, stranded)
    binding = ProjectionBinding(OWNER, 'bp_content-s', 'content-s', ('s1',))
    work = item('s1', 10, compute=True)
    assert batch_pipeline_intake.admit(store, [work], binding, 100.0, namespace=store.namespace)['outcome'] == 'busy'
    # The row changed after the caller classified it: no takeover.
    changed = stranded_adopter({**stranded, 'job_id': 'legacy-0'})
    outcome = batch_pipeline_intake.admit(store, [work], binding, 100.0, namespace=store.namespace, adopt=changed)
    assert outcome['outcome'] == 'busy' and not job(store, 's1')
    outcome = batch_pipeline_intake.admit(
        store, [work], binding, 100.0, namespace=store.namespace, adopt=stranded_adopter(stranded)
    )
    assert outcome == {'outcome': 'batch', 'job_id': 'bp_content-s'}
    ledger = store.get('content', f'{OWNER}/content-s')
    assert ledger['dispatch_protocol'] == 'batch_v1' and ledger['job_id'] == 'bp_content-s'
    # The zero-lost census attributes the takeover (scripts/legacy_dark/lost_recordings.py).
    assert ledger['adopted_legacy_job_id'] == 'legacy-1'
    assert job(store, 's1')['state'] == 'ready'
    # Once only: a second adoption attempt sees the batch owner.
    again = batch_pipeline_intake.admit(
        store, [work], binding, 101.0, namespace=store.namespace, adopt=stranded_adopter(stranded)
    )
    assert again == {'outcome': 'batch', 'job_id': 'bp_content-s'}


def test_active_legacy_rows_are_never_adoptable():
    from datetime import datetime, timezone

    active = {'status': 'processing', 'job_id': 'legacy-1', 'updated_at': datetime.now(timezone.utc)}
    assert stranded_adopter(active)(active) is False
    from datetime import timedelta

    paused = {
        'status': 'retryable',
        'job_id': 'legacy-1',
        'repeat_failure_pause_until': active['updated_at'] + timedelta(hours=1),
    }
    assert stranded_adopter(paused)(paused) is False  # a repeat-failure pause keeps its purpose until it expires


# --- consumer and route -----------------------------------------------------------------------------


class StubStage:
    def __init__(self, outcome):
        self.outcome, self.seen = outcome, []

    def run(self, segment_id):
        self.seen.append(segment_id)
        return self.outcome


class PushOutbox:
    """Minimal claim_key/ack/defer/release fake for run_push."""

    def __init__(self, claim):
        self.claim, self.calls = claim, []

    def claim_key(self, row_id, wake_token, lease_seconds, *, now):
        self.calls.append(('claim_key', row_id, wake_token, lease_seconds))
        return self.claim

    def ack(self, claim, reason, *, now):
        self.calls.append(('ack', reason))
        return True

    def defer(self, claim, available_at, reason, *, now):
        self.calls.append(('defer', available_at, reason))
        return 'new-wake'

    def release(self, claim, reason, *, now):
        self.calls.append(('release', reason))
        return True

    def heartbeat(self, claim, lease_seconds, *, now):
        return True


def _claim(segment_id='p1', row_id='p1'):
    from database.outbox import Claim, OutboxKind

    return Claim(OutboxKind.PROVIDER_STT, row_id, 'lease', 'wake', 1, 2000.0, OWNER, {'segment_id': segment_id}, None)


@pytest.mark.parametrize(
    'unit,status,call',
    [
        (provider_stt.UnitOutcome('done', 'processed'), 200, ('ack', 'processed')),
        (provider_stt.UnitOutcome('deferred', 'not_due', 260.0), 200, ('defer', 260.0, 'not_due')),
        (provider_stt.UnitOutcome('discarded', 'privacy_blocked'), 200, ('ack', 'privacy_blocked')),
        (provider_stt.UnitOutcome('retry', 'dependency_warming'), 409, ('release', 'dependency_warming')),
    ],
)
def test_push_delivery_maps_stage_outcomes_onto_contract_d(unit, status, call):
    from routers.batch_provider_stt import run_delivery
    from utils.workers.consumer import http_response

    stage = StubStage(unit)
    outbox = PushOutbox(_claim())
    consumer = provider_stt.ProviderSttConsumer(lambda: stage, clock=lambda: 100.0)
    response = http_response(run_delivery('p1', 'wake', consumer=consumer, outbox=outbox))
    assert response.status_code == status
    assert outbox.calls[0] == ('claim_key', 'p1', 'wake', 1800.0)
    assert outbox.calls[-1] == call
    assert stage.seen == ['p1']


def test_consumer_contract_and_malformed_rows_close_without_work():
    from database.outbox import Outcome as RowOutcome

    assert provider_stt.ProviderSttConsumer.lease_seconds > 1500
    assert provider_stt.ProviderSttConsumer.heartbeat_seconds == 0
    stage = StubStage(provider_stt.UnitOutcome('done', 'processed'))
    consumer = provider_stt.ProviderSttConsumer(lambda: stage)
    assert consumer.process(_claim(row_id='other'), lambda: True).outcome is RowOutcome.DISCARDED
    assert stage.seen == []


@pytest.mark.parametrize(
    'body',
    [
        {'kind': 'provider_stt', 'row_id': 'p1'},
        {'kind': 'enrichment', 'row_id': 'p1', 'wake_token': 'w'},
        {'kind': 'provider_stt', 'row_id': 'a/b', 'wake_token': 'w'},
        {'kind': 'provider_stt', 'row_id': 'p1', 'wake_token': 'w', 'uid': 'x'},
        ['provider_stt'],
    ],
)
def test_route_rejects_malformed_tasks_with_400_and_requires_task_auth(body, monkeypatch):
    app = FastAPI()
    app.include_router(batch_provider_stt.router)
    client = TestClient(app)
    monkeypatch.delenv('PROVIDER_STT_TASKS_OIDC_AUDIENCE', raising=False)
    monkeypatch.delenv('PROVIDER_STT_TASKS_HANDLER_URL', raising=False)
    assert client.post(batch_provider_stt.ROUTE, json=body).status_code == 403  # not a task target here
    app.dependency_overrides[batch_provider_stt.verify_provider_stt_task] = lambda: 0
    monkeypatch.setattr(batch_provider_stt, 'run_delivery', lambda *a, **k: pytest.fail('malformed task ran'))
    assert client.post(batch_provider_stt.ROUTE, json=body).status_code == 400


# --- intake in draining/dark ------------------------------------------------------------------------


UPLOAD = dict(
    uid=OWNER,
    job_id='retry',
    content_id='content',
    paths=['retained.bin'],
    lane='fresh',
    recording_age_seconds=60,
    source='omi',
    should_lock=False,
    conversation_id=None,
    client_device_id=None,
    client_platform='ios',
)


@pytest.fixture
def dark_intake(world, monkeypatch):
    # Pin the existing provider route independently of admission exclusion.
    monkeypatch.setenv('BATCH_ADMISSION_LANGUAGE_EXCLUSION_ENABLED', 'false')
    from types import SimpleNamespace
    from utils.batch_pipeline import intake
    from utils.sync.legacy_dark import LegacySyncMode

    customer, store = world
    mode = {'value': LegacySyncMode.DRAINING}
    monkeypatch.setattr(intake.legacy_dark, 'current_mode', lambda uid=None: mode['value'])
    monkeypatch.setattr(intake, 'FirestoreStore', lambda *a, **k: store)
    monkeypatch.setattr(intake, 'current_stage', lambda: 'dev')
    user = {'language': 'en'}

    def authorize(_store, _seed, *, snapshots):
        snapshots['user'] = user
        snapshots['conversations'] = {}
        return SimpleNamespace(generation=0, level='standard')

    unit = SimpleNamespace(capture_at=10.0, duration_seconds=5.0, wav=b'synthetic')
    monkeypatch.setattr(intake, 'batch_artifact_authorize', authorize)
    monkeypatch.setattr(
        intake, 'provider_config', lambda: SimpleNamespace(pool_kind='dedicated_batch', max_unit_seconds=600)
    )
    monkeypatch.setattr(intake_support, 'decode_units', lambda paths, max_seconds: (u for u in [unit]))
    contexts = []
    monkeypatch.setattr(intake, 'with_context', lambda wav, context: contexts.append(context) or wav)
    monkeypatch.setattr(
        intake,
        'artifacts_for',
        lambda _store: SimpleNamespace(stage_audio=lambda i, w, *, record_origin: 'gs://synthetic/a'),
    )
    monkeypatch.setattr(
        intake,
        'durable_status',
        lambda *a: {
            'job_id': a[2],
            'status': 'queued',
            'total_files': 1,
            'total_segments': 1,
            'poll_after_ms': 3000,
            'lane': 'fresh',
        },
    )
    calls = []

    def admit(store_, items, binding, now, **kwargs):
        calls.append((items, kwargs))
        return {'outcome': 'batch', 'job_id': binding.job_id}

    monkeypatch.setattr(intake, 'admit', admit)
    woken = []
    outbox = SimpleNamespace(wake=lambda row_id, token: woken.append((row_id, token)))
    monkeypatch.setattr(intake, 'outbox_for', lambda kind: outbox)
    return SimpleNamespace(
        intake=intake, store=store, mode=mode, user=user, calls=calls, woken=woken, contexts=contexts
    )


@pytest.mark.asyncio
async def test_active_legacy_owner_is_acknowledged_never_readmitted(dark_intake):
    from datetime import datetime, timezone

    dark_intake.store.run(
        lambda tx: tx.put(
            'content',
            f'{OWNER}/content',
            {'status': 'processing', 'job_id': 'legacy-1', 'updated_at': datetime.now(timezone.utc)},
        )
    )
    response = await dark_intake.intake.accept_upload(**UPLOAD)
    assert response.status_code == 409 and json.loads(response.body)['job_id'] == 'legacy-1'
    assert dark_intake.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize('enabled', [True, False])
@pytest.mark.parametrize(
    'mode_name,vendor_table,ja_service,und_service',
    [
        ('DRAINING', True, 'modulate', 'soniox'),
        ('DRAINING', False, 'modulate', 'modulate'),
        ('ON', True, 'modulate', 'modulate'),
    ],
)
async def test_guarded_sync_units_use_provider_before_gpu_admission(
    dark_intake, monkeypatch, enabled, mode_name, vendor_table, ja_service, und_service
):
    from types import SimpleNamespace

    from utils.stt import batch_language
    from utils.batch_pipeline import route_selection
    from utils.batch_pipeline.vendor_route_contracts import AlwaysHealthy
    from utils.sync.legacy_dark import LegacySyncMode

    intake, store = dark_intake.intake, dark_intake.store
    dark_intake.mode['value'] = LegacySyncMode[mode_name]
    monkeypatch.setenv('BATCH_ADMISSION_GUARDED_UNIT_PROVIDER_ENABLED', str(enabled).lower())
    monkeypatch.setenv('BATCH_ADMISSION_LANGUAGE_EXCLUSION_ENABLED', 'true')
    monkeypatch.setenv('BATCH_VENDOR_ROUTING_ENABLED', 'true')
    monkeypatch.setenv(
        'BATCH_VENDOR_ROUTE_TABLE',
        (Path(__file__).parents[2] / 'deploy/batch-pipeline/vendor_route_table.prod.json').read_text(),
    )
    monkeypatch.setattr(route_selection, 'vendor_routing_percent', lambda _: 100)
    monkeypatch.setattr(route_selection, '_health', AlwaysHealthy())
    monkeypatch.setattr(intake, 'resolve_batch_policy', lambda _: POLICY)
    monkeypatch.setenv('BATCH_PIPELINE_LANGUAGE_INHERITANCE_ENABLED', 'true')
    monkeypatch.setenv('STT_PRERECORDED_LANGUAGE_GUARD_ENABLED', 'true')
    dark_intake.user.update(language='en', live_stt_language_sessions_v2=[{'ja': 12, 'en': 10}] * 2)

    def authorize(_store, _seed, *, snapshots):
        snapshots['user'] = dark_intake.user
        target = {'language': 'en'}
        if mode_name == 'ON':
            target['record_lane_owner'] = 'batch_sync_v1'
        snapshots['conversations'] = {'conv-1': target}
        return SimpleNamespace(generation=0, level='standard')

    monkeypatch.setattr(intake, 'batch_artifact_authorize', authorize)
    decisions = {
        b'english': batch_language.LanguageDecision('en', 0.99, 'audio_lid', 5),
        b'japanese': batch_language.LanguageDecision('ja', 0.99, 'audio_lid', 5),
        b'unknown': batch_language.LanguageDecision('und', 0.0, 'unavailable'),
    }

    def classify(language, wav, **kwargs):
        assert language == 'multi'
        return decisions[wav]

    def decode(_):
        capture_at = time.time() - 60
        for index, wav in enumerate(decisions):
            yield SimpleNamespace(capture_at=capture_at + index * 5, duration_seconds=5.0, wav=wav)

    def admit_real(store, items, binding, now, **kwargs):
        # The fixture stubs the encrypted staging store. Exercise the real admission transaction.
        return batch_pipeline_intake.admit(store, items, binding, now, **{**kwargs, 'require_artifacts': False})

    outbox = Outbox()
    outbox.wake = lambda row_id, token: dark_intake.woken.append((row_id, token))
    monkeypatch.setattr(intake, 'outbox_for', lambda _: outbox)
    monkeypatch.setattr(intake, 'admit', admit_real)
    monkeypatch.setattr(batch_language, 'resolve_language', classify)

    response = await intake.accept_upload(
        **{**UPLOAD, 'conversation_id': 'conv-1'}, decode=decode, vendor_table=vendor_table
    )
    assert response.status_code == 202
    receipt = store.get('content', f'{OWNER}/content')
    ids = store.get('intakes', receipt['job_id'])['segment_ids']
    rows = [job(store, segment_id) for segment_id in ids]
    assert [row['state'] for row in rows] == (['ready', PENDING, PENDING] if enabled else ['ready'] * 3)
    assert [row['requires_compute_admission'] for row in rows] == [True, not enabled, not enabled]
    if not enabled:
        assert outbox.enqueued == [] and dark_intake.woken == []
        return
    assert [row['policy']['provider_service'] for row in rows] == ['none', ja_service, und_service]
    assert [row['stt_route']['language'] for row in rows[1:]] == ['ja', 'und']
    assert [entry[0] for entry in outbox.enqueued] == ids[1:]
    assert [entry[0] for entry in dark_intake.woken] == ids[1:]
    now = rows[0]['enqueued_at'] + 1
    gpu = Scheduler(store)
    (lease,) = gpu.pull(now, limit=4)
    assert lease.item.segment_id == ids[0]
    store.run(lambda tx: tx.put('jobs', ids[0], {**tx.get('jobs', ids[0]), 'compute_admission_token': lease.token}))
    assert gpu.complete(WorkResult(ids[0], 'gs://synthetic/results/english'), lease.token, now)

    artifacts, vendor = Artifacts(), Vendor()
    provider = stage(store, artifacts, vendor, now=now)
    for segment_id in ids[1:]:
        assert provider.run(segment_id).reason == 'processed'
        assert job(store, segment_id)['state'] == 'result_ready'
    assert vendor.calls == 2
    assert [result['words_provider'] for result in artifacts.results.values()] == [ja_service, und_service]
    merge = OrderedMerge(store)
    assert [merge.commit_next(OWNER, now)['segment_id'] for _ in ids] == ids


@pytest.mark.asyncio
async def test_fresh_claim_whose_redis_owner_expired_is_adopted(dark_intake, monkeypatch):
    """M1 review L10-3: the same Redis existence check claim_sync_content makes."""
    from datetime import datetime, timezone

    from database import sync_jobs

    monkeypatch.setattr(sync_jobs, 'get_sync_job', lambda job_id: None)
    row = {'status': 'processing', 'job_id': 'legacy-1', 'updated_at': datetime.now(timezone.utc)}
    dark_intake.store.run(lambda tx: tx.put('content', f'{OWNER}/content', row))
    response = await dark_intake.intake.accept_upload(**UPLOAD)
    assert response.status_code == 202
    ((_, kwargs),) = dark_intake.calls
    assert kwargs['adopt'](dict(row)) is True
    # The same row with a live owner job stays legacy's (409, never re-admitted).
    assert stranded_adopter(row, owner_job_present=True)(dict(row)) is False


@pytest.mark.asyncio
async def test_stranded_legacy_row_is_admitted_with_the_adoption_fence(dark_intake):
    dark_intake.store.run(
        lambda tx: tx.put('content', f'{OWNER}/content', {'status': 'retryable', 'job_id': 'legacy-1'})
    )
    response = await dark_intake.intake.accept_upload(**UPLOAD)
    assert response.status_code == 202
    ((items, kwargs),) = dark_intake.calls
    assert kwargs['adopt'] is not None and kwargs['enqueue'] is None
    assert items[0].requires_compute_admission is True


@pytest.mark.asyncio
async def test_unsupported_language_takes_the_provider_route_and_wakes_after_commit(dark_intake, monkeypatch):
    from utils.batch_pipeline import intake

    dark_intake.user['language'] = 'ja'
    seen = {}

    def enqueue_hook(route, outbox, wakes):
        seen['route'] = route
        wakes['row-1'] = 'wake-1'  # as if the admission transaction committed one row
        return lambda *a, **k: True

    monkeypatch.setattr(intake, 'provider_enqueue', enqueue_hook)
    response = await dark_intake.intake.accept_upload(**{**UPLOAD, 'byok_enabled': True})
    assert response.status_code == 202
    ((items, kwargs),) = dark_intake.calls
    assert seen['route'].stt_route == 'provider' and seen['route'].provider_reason == 'byok'
    assert kwargs['enqueue'] is not None
    assert items[0].requires_compute_admission is False
    assert dark_intake.woken == [('row-1', 'wake-1')]


@pytest.mark.asyncio
async def test_on_mode_keeps_todays_routes(dark_intake, monkeypatch):
    from utils.sync.legacy_dark import LegacySyncMode

    dark_intake.mode['value'] = LegacySyncMode.ON
    dark_intake.store.run(
        lambda tx: tx.put('content', f'{OWNER}/content', {'status': 'retryable', 'job_id': 'legacy-1'})
    )
    assert await dark_intake.intake.accept_upload(**UPLOAD) is None  # legacy claimant stays authoritative
    dark_intake.store.run(lambda tx: tx.put('content', f'{OWNER}/content', {}))
    dark_intake.user['language'] = 'ja'
    # Batch eligibility (lead 41e13b): a known unsupported language stays on legacy sync at 'on'.
    assert await dark_intake.intake.accept_upload(**{**UPLOAD, 'byok_enabled': True}) is None
    assert dark_intake.calls == []
    monkeypatch.setenv('BATCH_PIPELINE_LANGUAGE_ELIGIBILITY_ENABLED', 'false')
    response = await dark_intake.intake.accept_upload(**{**UPLOAD, 'byok_enabled': True})
    assert response.status_code == 202  # kill switch off: BYOK admitted like any upload; GPU route at 'on'
    ((items, kwargs),) = dark_intake.calls
    assert kwargs['enqueue'] is None and kwargs['adopt'] is None and items[0].requires_compute_admission is True


# --- admission policy route stamp (contract (c)) ----------------------------------------------------

ROUTE_FIELDS = ('stt_route', 'provider_reason', 'provider_service')


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['draining', 'dark'])
@pytest.mark.parametrize('language,byok', [('en', True), ('ja', False), ('multi', False), ('und', False)])
async def test_no_upload_class_is_refused_by_both_lanes_at_any_percent(dark_intake, monkeypatch, mode, language, byok):
    from types import SimpleNamespace
    from utils.rollout import runtime_percent
    from utils.sync import legacy_dark

    # Leave the deployed exclusion ON deliberately: the runtime safety backstop
    # must work even while revisions are receiving the coupled env update.
    monkeypatch.setenv('BATCH_ADMISSION_LANGUAGE_EXCLUSION_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_LANGUAGE_INHERITANCE_ENABLED', 'true')
    monkeypatch.setenv('STT_PRERECORDED_LANGUAGE_GUARD_ENABLED', 'true')
    monkeypatch.setattr(runtime_percent, 'cohort_bucket', lambda uid, salt: 0)
    monkeypatch.setattr(
        legacy_dark, 'current_mode', lambda uid=None: legacy_dark.LegacySyncMode(runtime_percent.legacy_sync_mode(uid))
    )
    dark_intake.user['language'] = language
    for percent in range(101):
        snapshot = SimpleNamespace(
            legacy_sync=mode, percents={'legacy-sync': percent, 'batch-pipeline': percent}, source='firestore'
        )
        monkeypatch.setattr(runtime_percent, 'ramp_snapshot', lambda: snapshot)
        dark_intake.calls.clear()
        response = await dark_intake.intake.accept_upload(
            **{**UPLOAD, 'byok_enabled': byok, 'policy': BatchUnitPolicy(batch_enabled=False)}
        )
        served = legacy_dark.current_mode(OWNER)
        if response is None:
            assert legacy_dark.legacy_admission_allowed(served)
            assert percent == 0
        else:
            assert response.status_code == 202
            ((items, kwargs),) = dark_intake.calls
            assert kwargs['policy'].batch_enabled
            assert kwargs['policy'].stt_route == ('provider' if language == 'ja' else 'parakeet')
            assert items[0].requires_compute_admission is (language != 'ja')
            if language in {'multi', 'und'}:
                assert dark_intake.contexts[-1]['stt_language'] == 'und'


def test_policy_route_fields_default_validate_and_fail_closed_on_read():
    from dataclasses import replace

    assert tuple(getattr(POLICY, key) for key in ROUTE_FIELDS) == ('parakeet', 'none', 'none')
    byok = replace(POLICY, provider_reason='byok')
    assert byok.policy_id != POLICY.policy_id
    assert BatchUnitPolicy.from_dict(byok.to_dict()) == byok
    for bad in ({'stt_route': 'provider'}, {'provider_reason': 'free'}, {'provider_service': 'modulate'}):
        with pytest.raises(ValueError):
            replace(POLICY, **bad)
    # A row stamped before the fields existed, or a malformed one, reads as no BYOK funding claim.
    stamped = byok.to_dict()
    assert BatchUnitPolicy.from_dict({k: v for k, v in stamped.items() if k not in ROUTE_FIELDS}) == POLICY
    assert BatchUnitPolicy.from_dict({**stamped, 'provider_service': 'modulate'}).provider_reason == 'none'


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'mode_name,language,byok,expected',
    [
        ('DRAINING', 'en', False, ('parakeet', 'none', 'none')),
        ('DRAINING', 'en', True, ('parakeet', 'byok', 'none')),
        ('DRAINING', 'ja', False, ('provider', 'unsupported_language', 'modulate')),
        ('DRAINING', 'ja', True, ('provider', 'byok', 'modulate')),
        # legacy_sync 'on' never takes the provider route; only the BYOK funding decision is kept.
        # (A known unsupported language reaches batch at 'on' only with the eligibility kill switch off.)
        ('ON', 'ja', False, ('parakeet', 'none', 'none')),
        ('ON', 'ja', True, ('parakeet', 'byok', 'none')),
    ],
)
async def test_intake_records_the_route_it_takes_in_the_admission_policy(
    dark_intake, monkeypatch, mode_name, language, byok, expected
):
    from utils.sync.legacy_dark import LegacySyncMode

    if mode_name == 'ON':
        monkeypatch.setenv('BATCH_PIPELINE_LANGUAGE_ELIGIBILITY_ENABLED', 'false')
    dark_intake.mode['value'] = LegacySyncMode[mode_name]
    dark_intake.user['language'] = language
    response = await dark_intake.intake.accept_upload(**{**UPLOAD, 'byok_enabled': byok})
    assert response.status_code == 202
    ((_, kwargs),) = dark_intake.calls
    policy = kwargs['policy']
    assert policy.batch_enabled and tuple(getattr(policy, key) for key in ROUTE_FIELDS) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize('byok', [True, False])
async def test_byok_gpu_unit_is_funded_once_at_admission_end_to_end(dark_intake, monkeypatch, byok):
    """Lane 6's e2e: a BYOK upload's GPU unit is never re-held by the keyless dispatch re-check."""
    from utils.sync.legacy_dark import LegacySyncMode

    dark_intake.mode['value'] = LegacySyncMode.ON
    # The real admission transaction; the fixture's synthetic staging writes no artifact reservation.
    monkeypatch.setattr(
        dark_intake.intake,
        'admit',
        lambda *a, **k: batch_pipeline_intake.admit(*a, **{**k, 'require_artifacts': False}),
    )
    response = await dark_intake.intake.accept_upload(**{**UPLOAD, 'byok_enabled': byok})
    assert response.status_code == 202
    store = dark_intake.store
    (lease,) = Scheduler(store).pull(200.0, limit=4)
    assert store.get('jobs', lease.item.segment_id)['policy']['provider_reason'] == ('byok' if byok else 'none')

    # Main #22494 scopes dispatch by cohort and lane and code-fences the batch lane; open it as
    # tests/unit/fixtures/cap_rollout.py does, so the non-BYOK unit meets the funded gate.
    from config import stt_cap_dispatch as cap_policy

    monkeypatch.setenv('STT_CAP_DISPATCH_COHORT', 'all')
    monkeypatch.setenv('STT_CAP_DISPATCH_LANES', 'live,sync,batch')
    monkeypatch.setattr(cap_policy, '_BATCH_LANE_READY', True)
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'true')
    gate = Mock(return_value=(False, 'allowance_exhausted'))  # the owner's keyless allowance is exhausted
    monkeypatch.setattr(admission, 'sync_admission', gate)
    monkeypatch.setattr(admission, 'get_hard_restriction_status', Mock(return_value=(False, None)))
    monkeypatch.setattr(admission, 'is_daily_audio_ceiling_exceeded', Mock(return_value=False))
    monkeypatch.setattr(admission, 'reserve_backfill_speech', Mock(return_value=type('R', (), {'allowed': True})()))
    receipt = await admission.authorize(store, [{'segment_id': lease.item.segment_id, 'token': lease.token}], now=201.0)
    if byok:
        assert receipt['allowed'] == [lease.item.segment_id]
        gate.assert_not_called()
    else:
        assert receipt == {
            'allowed': [],
            # #24271: an exhausted allowance parks for the allowance hold window, not the 60 s retry.
            'retry_after': {lease.item.segment_id: allowance_hold_retry_seconds()},
            'held_reason': {lease.item.segment_id: 'allowance_exhausted'},
        }


@pytest.mark.asyncio
@pytest.mark.parametrize('byok,flag', [(False, 'on'), (True, 'on'), (False, 'off')])
async def test_admitted_upload_never_probes_or_parks_at_intake(dark_intake, monkeypatch, byok, flag):
    monkeypatch.setenv('CLOUD_ADMISSION_GATE_ENABLED', 'true')
    from tests.unit.cloud_admission_enrollment import enroll_everyone_named

    enroll_everyone_named(monkeypatch)
    from database.batch_pipeline_allowance_hold import OWNERS
    from utils import stt_cap_dispatch
    from utils.batch_pipeline.scheduler import owner_key
    from utils.sync.legacy_dark import LegacySyncMode

    dark_intake.mode['value'] = LegacySyncMode.ON
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"usage_month_total":100}')
    monkeypatch.setenv('BATCH_ALLOWANCE_INTAKE_PARK_ENABLED', flag)
    monkeypatch.setenv('BATCH_ALLOWANCE_PARK_ENABLED', 'on')
    monkeypatch.setenv('STT_CAP_OFFLINE_ENFORCEMENT', 'true')
    probe = Mock()
    monkeypatch.setattr(stt_cap_dispatch, 'funded_allowance', probe)
    monkeypatch.setattr(
        dark_intake.intake,
        'admit',
        lambda *a, **k: batch_pipeline_intake.admit(*a, **{**k, 'require_artifacts': False}),
    )
    response = await dark_intake.intake.accept_upload(**{**UPLOAD, 'byok_enabled': byok})
    assert response.status_code == 202
    store = dark_intake.store
    receipt = store.get('intakes', json.loads(response.body)['job_id'])
    (segment,) = receipt['segment_ids']
    assert store.get('jobs', segment)['state'] == 'ready'
    assert not store.get(OWNERS, owner_key(OWNER)).get('held_count')
    probe.assert_not_called()
    if flag == 'off':
        queue = Scheduler(store)
        (lease,) = queue.pull(200)
        assert queue.defer(segment, lease.token, 201, held_reason='allowance_exhausted', admission_refused=True)
        assert store.get('jobs', segment)['state'] == 'allowance_held'


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'answer,byok,flag,expected',
    [
        ('plan_allowance_exhausted', False, 'on', 'allowance_held'),
        ('plan_within_allowance', False, 'on', 'ready'),
        ('allowance_unavailable', False, 'on', 'ready'),
        ('usage_invalid', False, 'on', 'ready'),
        ('usage_budget_exhausted', False, 'on', 'ready'),
        ('subscription_inactive', False, 'on', 'ready'),
        ('unlimited_v2_backfill_day_tx_hours_cap', False, 'on', 'ready'),
        (None, False, 'on', 'ready'),
        ('plan_allowance_exhausted', True, 'on', 'ready'),
        ('plan_allowance_exhausted', False, 'off', 'ready'),
    ],
)
async def test_sync_intake_parks_only_a_definitive_monthly_refusal(
    dark_intake, monkeypatch, answer, byok, flag, expected
):
    from database.batch_pipeline_allowance_hold import OWNERS
    from utils import stt_cap_dispatch
    from utils.batch_pipeline.scheduler import owner_key
    from utils.sync.legacy_dark import LegacySyncMode
    from utils.transcription_allowance import TranscriptionAllowance

    dark_intake.mode['value'] = LegacySyncMode.ON
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"usage_month_total":100}')
    monkeypatch.setenv('BATCH_ALLOWANCE_INTAKE_PARK_ENABLED', flag)
    monkeypatch.setenv('BATCH_ALLOWANCE_PARK_ENABLED', 'on')
    monkeypatch.setenv('STT_CAP_OFFLINE_ENFORCEMENT', 'true')
    probe = Mock(
        return_value=TranscriptionAllowance(
            'managed' if answer == 'plan_within_allowance' else 'on_device', 0, answer or 'allowance_unavailable'
        ),
        side_effect=TimeoutError('synthetic policy fault') if answer is None else None,
    )
    monkeypatch.setattr(stt_cap_dispatch, 'funded_allowance', probe)
    monkeypatch.setattr(
        dark_intake.intake,
        'admit',
        lambda *a, **k: batch_pipeline_intake.admit(*a, **{**k, 'require_artifacts': False}),
    )
    response = await dark_intake.intake.accept_upload(**{**UPLOAD, 'byok_enabled': byok})
    assert response.status_code == 202
    store = dark_intake.store
    receipt = store.get('intakes', json.loads(response.body)['job_id'])
    (segment,) = receipt['segment_ids']
    assert store.get('jobs', segment)['state'] == expected
    owner = store.get(OWNERS, owner_key(OWNER))
    assert owner.get('held_count', 0) == int(expected == 'allowance_held')
    if byok or flag == 'off':
        probe.assert_not_called()
    else:
        probe.assert_called_once_with(OWNER, lane='batch', ready_usage_only=True)
    if flag == 'off':
        queue = Scheduler(store)
        (lease,) = queue.pull(200)
        assert queue.defer(segment, lease.token, 201, held_reason='allowance_exhausted', admission_refused=True)
        assert store.get('jobs', segment)['state'] == 'allowance_held'


# --- a legacy_final_pass_v1 conversation in draining/dark (M3 review; lead ruling b209a5) ---------


def _final_pass_target(dark_intake, monkeypatch):
    from types import SimpleNamespace

    def authorize(_store, _seed, *, snapshots):
        snapshots['user'] = dark_intake.user
        snapshots['conversations'] = {'record': {'record_lane_owner': 'legacy_final_pass_v1'}}
        return SimpleNamespace(generation=0, level='standard')

    monkeypatch.setattr(dark_intake.intake, 'batch_artifact_authorize', authorize)


@pytest.mark.asyncio
@pytest.mark.parametrize('outcome', ['rehomed', 'already_batch'])
async def test_stranded_final_pass_owner_is_rehomed_then_admitted(dark_intake, monkeypatch, outcome):
    """No live legacy job: the owner moves to batch_sync_v1 and this upload is admitted to batch,
    instead of the in-progress ACK that held the phone's audio for good."""
    from utils.sync import final_pass_rehome
    from utils.sync.legacy_dark import LegacySyncMode

    _final_pass_target(dark_intake, monkeypatch)
    rehomed = []
    monkeypatch.setattr(
        final_pass_rehome,
        'upload_rehome',
        lambda mode, uid, cid, **kwargs: rehomed.append((mode, uid, cid)) or final_pass_rehome.RehomeOutcome(outcome),
    )
    response = await dark_intake.intake.accept_upload(**{**UPLOAD, 'conversation_id': 'record'})
    assert response.status_code == 202
    assert rehomed == [(LegacySyncMode.DRAINING, OWNER, 'record')]
    assert len(dark_intake.calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize('outcome', ['held', 'not_applicable'])
async def test_final_pass_owner_held_by_a_live_legacy_job_keeps_the_ack(dark_intake, monkeypatch, outcome):
    """A live legacy job for the uid, the flip grace or a lost CAS: the in-flight owner's ACK,
    no batch unit."""
    from utils.sync import final_pass_rehome

    _final_pass_target(dark_intake, monkeypatch)
    monkeypatch.setattr(final_pass_rehome, 'upload_rehome', lambda *a, **k: final_pass_rehome.RehomeOutcome(outcome))
    response = await dark_intake.intake.accept_upload(**{**UPLOAD, 'conversation_id': 'record'})
    assert response.status_code == 409
    assert json.loads(response.body) == {
        'code': 'sync_content_in_progress',
        'detail': 'The same audio is already processing',
        'job_id': None,
        'poll_after_ms': 10000,
    }
    assert dark_intake.calls == []


@pytest.mark.asyncio
async def test_final_pass_owner_keeps_the_legacy_receipt_at_on(dark_intake, monkeypatch):
    from utils.sync import final_pass_rehome
    from utils.sync.legacy_dark import LegacySyncMode

    _final_pass_target(dark_intake, monkeypatch)
    dark_intake.mode['value'] = LegacySyncMode.ON
    monkeypatch.setattr(final_pass_rehome, 'upload_rehome', lambda *a, **k: pytest.fail('re-home ran at on'))
    assert await dark_intake.intake.accept_upload(**{**UPLOAD, 'conversation_id': 'record'}) is None
    assert dark_intake.calls == []


@pytest.mark.parametrize('access', ['capped', 'byok', 'reviewer', 'paid', 'kill_off'])
def test_default_provider_gate_uses_batch_scope_without_vendor_spend(world, monkeypatch, access):
    from types import SimpleNamespace
    from utils import stt_cap_dispatch as cap

    _, store = world
    monkeypatch.setenv('STT_CAP_OFFLINE_ENFORCEMENT', 'false' if access == 'kill_off' else 'true')
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'false')
    monkeypatch.setenv('LADDER_V1_BUDGET_ENFORCEMENT_ENABLED', 'false')
    route = SttRoute('provider', 'byok', 'modulate', 'ja') if access == 'byok' else JA
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', route)
    resolver = Mock(
        return_value=SimpleNamespace(managed=access in {'reviewer', 'paid'}, reason='plan_allowance_exhausted')
    )
    monkeypatch.setattr(cap, 'funded_allowance', resolver)
    artifacts, vendor = Artifacts(), Vendor()
    runner = ProviderSttStage(store, artifacts, stt=vendor, inspect=lambda *_: SPEECH, clock=lambda: 200)
    result = runner.run('p1')
    assert vendor.calls == (0 if access == 'capped' else 1)
    if access == 'capped':
        assert result.outcome == 'deferred' and job(store, 'p1')['state'] == PENDING
        assert artifacts.fetches == 0
    if access in {'byok', 'kill_off'}:
        resolver.assert_not_called()


def test_allowance_exhausted_during_inspection_leaves_vendor_intent_unspent(world, monkeypatch):
    _, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    vendor = Vendor()
    allowed = Mock(side_effect=[True, False])
    result = stage(store, Artifacts(), vendor, allowed=allowed).run('p1')
    assert result.outcome == 'deferred' and vendor.calls == 0
    assert job(store, 'p1')['state'] == PENDING
    assert 'provider_intent' not in job(store, 'p1')


@pytest.mark.parametrize('changed', [None, 'owner_id', 'conversation_id', 'privacy_generation'])
def test_native_provider_placeholder_conversion_preserves_owner_fence(world, changed):
    _, store = world
    work = item('p1', 10)
    pending = {
        'state': 'record_pending',
        'owner_id': work.owner_id,
        'conversation_id': work.conversation_id,
        'privacy_generation': work.privacy_generation,
    }
    if changed:
        pending[changed] = 1 if changed == 'privacy_generation' else 'other'
    store.rows['jobs', work.segment_id] = pending
    enqueue = provider_stt_admission.provider_enqueue(JA, Outbox(), {}, native_record=True)
    if changed:
        with pytest.raises(ValueError, match='pending recording owner cannot change'):
            store.run(lambda tx: enqueue(tx, work, 100, policy=POLICY))
        assert job(store, work.segment_id) == pending
    else:
        with pytest.raises(ValueError, match='pending recording cannot take'):
            store.run(lambda tx: provider_stt_admission.enqueue_in_transaction(tx, work, 100, route=JA, policy=POLICY))
        assert store.run(lambda tx: enqueue(tx, work, 100, policy=POLICY))
        assert job(store, work.segment_id)['state'] == PENDING
        assert not [key for key in store.rows if key[0] in {'queues', 'control'}]


# GPU-overflow spend (omi_batch_pipeline_vendor_overflow_audio_seconds_total, the $50/day alert):
# billed vendor audio for a unit routed over a capable GPU (provider_reason 'none') counts on every
# settle path, including reconciliation; capability routing to a vendor never counts.
EN_OVERFLOW = SttRoute('provider', 'none', 'modulate', 'en')


def _overflow_spent():
    from utils.batch_pipeline import vendor_route_metrics as metrics

    return metrics.OVERFLOW_AUDIO.labels(route='modulate')._value.get()


@pytest.mark.parametrize('route,counts', [(EN_OVERFLOW, True), (JA, False)])
def test_a_reconciled_saved_result_counts_overflow_spend(world, monkeypatch, route, counts):
    _, store = world
    unit = item('p1', 10)
    admit(monkeypatch, store, [unit], 'content-p', route)
    artifacts, vendor = Artifacts(), Vendor()
    artifacts.fail_persist = True
    before = _overflow_spent()
    assert stage(store, artifacts, vendor).run('p1').outcome == 'retry'  # billed, then settle never ran
    assert _overflow_spent() == before
    artifacts.fail_persist = False
    token = job(store, 'p1')['provider_intent']['token']
    artifacts.results[f'gs://synthetic/results/p1/{token}.enc'] = Vendor()(None, 'ja', SPEECH, service='modulate')
    assert stage(store, artifacts, vendor, now=310.0).run('p1').reason == 'processed'
    assert _overflow_spent() - before == (unit.duration_seconds if counts else 0)


@pytest.mark.parametrize('route,bucket,counts', [(EN_OVERFLOW, 'en', True), (JA, 'ja', False)])
def test_an_abandoned_billed_intent_counts_overflow_spend(world, monkeypatch, route, bucket, counts):
    _, store = world
    unit = item('p1', 10)
    admit(monkeypatch, store, [unit], 'content-p', route)
    artifacts, vendor = Artifacts(), Vendor()
    artifacts.fail_persist = True
    stage(store, artifacts, vendor).run('p1')
    before = _overflow_spent()
    before_bucket = _bucket_audio('modulate', bucket, route.provider_reason)
    stage(store, artifacts, vendor, now=200.0 + ABANDON_SECONDS + 1).run('p1')
    assert _overflow_spent() - before == (unit.duration_seconds if counts else 0)
    assert _bucket_audio('modulate', bucket, route.provider_reason) == before_bucket + unit.duration_seconds


def test_an_abandoned_silent_intent_never_counts_overflow_spend(world, monkeypatch):
    # Strict VAD found no speech, so the stage answered silence without calling the vendor; the
    # abandoned intent settles as that silence and bills nothing anywhere.
    from utils.batch_pipeline import vendor_route_metrics as metrics

    _, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', EN_OVERFLOW)
    artifacts, vendor = Artifacts(), Vendor()
    artifacts.fail_persist = True
    stage(store, artifacts, vendor, inspect=lambda *_: SILENCE).run('p1')
    artifacts.fail_persist = False
    attempt_audio = metrics.ATTEMPT_AUDIO.labels(provider='modulate', outcome='abandoned')
    before, before_audio = _overflow_spent(), attempt_audio._value.get()
    late = stage(store, artifacts, vendor, inspect=lambda *_: SILENCE, now=200.0 + ABANDON_SECONDS + 1)
    assert late.run('p1').reason == 'processed' and vendor.calls == 0
    assert _overflow_spent() == before and attempt_audio._value.get() == before_audio
    attempts = job(store, 'p1').get('provider_attempts') or []
    assert attempts and 'abandoned' not in [a.get('outcome') for a in attempts]
    assert all(a['audio_seconds'] == 0 for a in attempts)


# A strict-VAD-silent unit never reaches the vendor: an abandoned intent for it settles as the same
# local silence (lead2 ccadcc), never an ABANDONED vendor attempt that bills audio or feeds the breaker.


def _real_health(clock):
    from utils.batch_pipeline import route_selection
    from utils.batch_pipeline import vendor_health as health_module

    return health_module.VendorHealthService(
        shared=health_module.MemoryStore(),
        local=health_module.MemoryStore(),
        routes=lambda: route_selection.current_table()[0].routes,
        enabled=lambda: True,
        clock=clock,
        rng=lambda: 0.5,
        background=False,
    )


def _silent_abandon(store, artifacts, vendor, health, segment_id, started, inspected=None):
    inspected = SILENCE if inspected is None else inspected
    first = ProviderSttStage(
        store,
        artifacts,
        stt=vendor,
        inspect=lambda *_: inspected,
        clock=lambda: started,
        health=health,
        armed=lambda: True,
    )
    artifacts.fail_persist = True
    assert first.run(segment_id).outcome == 'retry'  # local silence computed, its save failed
    artifacts.fail_persist = False
    late = started + ABANDON_SECONDS + 1
    replay = ProviderSttStage(
        store,
        artifacts,
        stt=vendor,
        inspect=lambda *_: inspected,
        clock=lambda: late,
        health=health,
        armed=lambda: True,
    )
    return replay.run(segment_id)


def test_a_silent_unit_intent_is_marked_vendor_skipped(world, monkeypatch):
    _, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    artifacts, vendor = Artifacts(), Vendor()
    artifacts.fail_persist = True
    stage(store, artifacts, vendor, inspect=lambda *_: SILENCE).run('p1')
    assert vendor.calls == 0
    assert job(store, 'p1')['provider_intent']['vendor_skipped'] is True


SHORT_SPEECH = (b'\0\0' * 16000 * 5, 5.0, [{'start': 0.5, 'end': 1.0}, {'start': 2.0, 'end': 2.5}])


def test_short_speech_settles_as_silence_without_a_vendor_call(world, monkeypatch):
    # David 2026-11-13: under 2 s of strict-VAD speech in a ~31 s span is not worth a paid call.
    _, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    artifacts, vendor = Artifacts(), Vendor()
    before = _sample('omi_batch_pipeline_vendor_short_speech_skipped_audio_seconds_total', {'provider': 'modulate'})
    assert stage(store, artifacts, vendor, inspect=lambda *_: SHORT_SPEECH).run('p1').reason == 'processed'
    assert vendor.calls == 0
    row = job(store, 'p1')
    assert row['result']['outcome'] == 'silence'
    assert row['provider_intent']['vendor_skipped'] is True
    # Measured speech stays on the intent, so a short-speech skip is distinguishable from silence.
    assert row['provider_intent']['measured_vad_speech_seconds'] == pytest.approx(1.0)
    after = _sample('omi_batch_pipeline_vendor_short_speech_skipped_audio_seconds_total', {'provider': 'modulate'})
    assert after - before == pytest.approx(5.0)


def test_short_speech_skip_threshold_zero_restores_the_no_spans_rule(world, monkeypatch):
    _, store = world
    monkeypatch.setenv('BATCH_VENDOR_MIN_SPEECH_SECONDS', '0')
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    artifacts, vendor = Artifacts(), Vendor()
    stage(store, artifacts, vendor, inspect=lambda *_: SHORT_SPEECH).run('p1')
    assert vendor.calls == 1
    assert 'vendor_skipped' not in job(store, 'p1')['provider_intent']


@pytest.mark.parametrize('raw', ['abc', '-1', 'nan', '11'])
def test_malformed_min_speech_keeps_the_default(monkeypatch, raw):
    from config.batch_pipeline_vendor_failover import min_speech_seconds

    monkeypatch.setenv('BATCH_VENDOR_MIN_SPEECH_SECONDS', raw)
    assert min_speech_seconds() == 2.0


def test_speech_at_the_minimum_still_calls_the_vendor(world, monkeypatch):
    _, store = world
    monkeypatch.setenv('BATCH_VENDOR_MIN_SPEECH_SECONDS', '2')
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    artifacts, vendor = Artifacts(), Vendor()
    stage(store, artifacts, vendor, inspect=lambda *_: (SPEECH[0], 5.0, [{'start': 0.0, 'end': 2.0}])).run('p1')
    assert vendor.calls == 1


def _sample(name, labels):
    from prometheus_client import REGISTRY

    value = REGISTRY.get_sample_value(name, labels)
    return value or 0.0


def _bucket_audio(provider, language_bucket, provider_reason):
    return _sample(
        'omi_batch_pipeline_vendor_attempt_audio_seconds_by_bucket_total',
        {'provider': provider, 'language_bucket': language_bucket, 'provider_reason': provider_reason},
    )


def test_a_speech_unit_intent_is_not_marked_vendor_skipped(world, monkeypatch):
    _, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    artifacts, vendor = Artifacts(), Vendor()
    artifacts.fail_persist = True
    stage(store, artifacts, vendor).run('p1')
    assert vendor.calls == 1
    assert 'vendor_skipped' not in job(store, 'p1')['provider_intent']


def test_an_abandoned_skipped_intent_settles_as_silence_without_billing(world, monkeypatch):
    _, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    artifacts, vendor = Artifacts(), Vendor()
    health = _real_health(lambda: 200.0)
    attempt = Mock(wraps=vendor_route_metrics.attempt)
    monkeypatch.setattr(vendor_route_metrics, 'attempt', attempt)
    before = _bucket_audio('modulate', 'ja', 'unsupported_language')
    outcome = _silent_abandon(store, artifacts, vendor, health, 'p1', 200.0)
    assert outcome.reason == 'processed' and vendor.calls == 0
    attempt.assert_called_once_with('modulate', VendorAttemptOutcome.SILENCE, 0.0, route=JA)
    assert _bucket_audio('modulate', 'ja', 'unsupported_language') == before
    row = job(store, 'p1')
    assert row['state'] == 'result_ready'
    outcomes = [a.get('outcome') for a in row.get('provider_attempts') or []]
    assert 'abandoned' not in outcomes and outcomes[-1] == 'silence'
    assert all(a.get('audio_seconds', 0) == 0 for a in row['provider_attempts'])


def test_an_abandoned_short_speech_intent_counts_the_skipped_audio(world, monkeypatch):
    _, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    artifacts, vendor = Artifacts(), Vendor()
    name = 'omi_batch_pipeline_vendor_short_speech_skipped_audio_seconds_total'
    before = _sample(name, {'provider': 'modulate'})
    outcome = _silent_abandon(store, artifacts, vendor, _real_health(lambda: 200.0), 'p1', 200.0, SHORT_SPEECH)
    assert outcome.reason == 'processed' and vendor.calls == 0
    assert job(store, 'p1')['result']['outcome'] == 'silence'
    assert _sample(name, {'provider': 'modulate'}) - before == pytest.approx(5.0)


def test_a_reconciled_saved_short_speech_skip_counts_the_skipped_audio(world, monkeypatch):
    # The silence result was saved but its settle never ran, so redelivery reconciles the saved
    # object: that path must count the unbilled audio too, exactly once.
    _, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    artifacts, vendor = Artifacts(), Vendor()
    name = 'omi_batch_pipeline_vendor_short_speech_skipped_audio_seconds_total'
    before = _sample(name, {'provider': 'modulate'})
    artifacts.fail_persist = True
    assert stage(store, artifacts, vendor, inspect=lambda *_: SHORT_SPEECH).run('p1').outcome == 'retry'
    assert vendor.calls == 0 and _sample(name, {'provider': 'modulate'}) == before
    artifacts.fail_persist = False
    token = job(store, 'p1')['provider_intent']['token']
    artifacts.results[f'gs://synthetic/results/p1/{token}.enc'] = provider_stt.silence_payload(5.0)
    assert stage(store, artifacts, vendor, inspect=lambda *_: SHORT_SPEECH, now=310.0).run('p1').reason == 'processed'
    assert vendor.calls == 0
    assert _sample(name, {'provider': 'modulate'}) - before == pytest.approx(5.0)


def test_a_burst_of_abandoned_silent_intents_never_opens_a_healthy_vendors_breaker(world, monkeypatch):
    # lead2 ccadcc: five or more silent units whose silence saves failed, reconciled within five
    # minutes, used to record five ABANDONED vendor failures and could open Modulate's breaker.
    _, store = world
    units = [item(f'p{n}', 10 + n) for n in range(6)]
    admit(monkeypatch, store, units, 'content-p', JA)
    artifacts, vendor = Artifacts(), Vendor()
    now = [200.0]
    health = _real_health(lambda: now[0])
    for n, unit in enumerate(units):
        now[0] = 200.0 + ABANDON_SECONDS + 1 + n * 30  # all six within five minutes
        assert _silent_abandon(store, artifacts, vendor, health, unit.segment_id, 200.0).reason == 'processed'
    assert vendor.calls == 0
    allowed, _ = health.allows('modulate')
    assert allowed


def test_a_legacy_silent_intent_without_the_marker_also_settles_as_silence(world, monkeypatch):
    # Rolling deploy: an older worker minted the intent with only measured_vad_speech_seconds == 0.
    _, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    artifacts, vendor = Artifacts(), Vendor()
    artifacts.fail_persist = True
    stage(store, artifacts, vendor, inspect=lambda *_: SILENCE).run('p1')

    def legacy(tx):
        row = tx.get('jobs', 'p1')
        row['provider_intent'].pop('vendor_skipped', None)
        assert row['provider_intent']['measured_vad_speech_seconds'] == 0
        tx.put('jobs', 'p1', row)

    store.run(legacy)
    artifacts.fail_persist = False
    outcome = stage(store, artifacts, vendor, inspect=lambda *_: SILENCE, now=200.0 + ABANDON_SECONDS + 1).run('p1')
    assert outcome.reason == 'processed' and vendor.calls == 0
    row = job(store, 'p1')
    assert row['state'] == 'result_ready'
    assert 'abandoned' not in [a.get('outcome') for a in row.get('provider_attempts') or []]


def test_provider_stage_transaction_exhaustion_releases_lease_and_retries(monkeypatch):

    outbox = PushOutbox(_claim())
    stage = ProviderSttStage(None, None)
    monkeypatch.setattr(stage, '_prepare', Mock(side_effect=FirestoreContentionExhausted('synthetic contention')))
    consumer = provider_stt.ProviderSttConsumer(lambda: stage)
    monkeypatch.setattr(batch_provider_stt, 'ProviderSttConsumer', lambda **kwargs: consumer)
    monkeypatch.setattr(batch_provider_stt, 'outbox_for', lambda kind: outbox)

    app = FastAPI()
    app.include_router(batch_provider_stt.router)
    app.dependency_overrides[batch_provider_stt.verify_provider_stt_task] = lambda: 0
    response = TestClient(app).post(
        batch_provider_stt.ROUTE, json={'kind': 'provider_stt', 'row_id': 'p1', 'wake_token': 'wake'}
    )
    assert response.status_code == 409
    assert response.json() == {'status': 'retry', 'reason': 'dependency_warming'}
    assert [call[0] for call in outbox.calls] == ['claim_key', 'release']


def test_native_finish_fallback_shadow_uses_provider_fences(world, monkeypatch):
    from testing.pipeline_sim.native_finish_fallback import attempt_key, decision
    from utils.batch_pipeline.vendor_route_contracts import VendorAttemptOutcome

    _, store = world
    segment = 'shadow-finish'
    route = SttRoute('provider', 'none', 'soniox', 'en')
    admit(monkeypatch, store, [item(segment, 10)], 'shadow-finish-content', route)
    protocol = provider_stt.ProviderSttStore(store)

    # Add the native and explicit-Finish provenance from record intake. This
    # simulation uses the real provider CAS and leaves the GPU ring untouched.
    def pin_finish(tx):
        row = tx.get('jobs', segment)
        row['projection_binding'].update(native_record=True, record_origin=True)
        row['native_finish_identity'] = {'job_id': 'synthetic-finish', 'revision': 2}
        tx.put('jobs', segment, row)

    store.run(pin_finish)

    def shadow(now=220, budget=True):
        return decision(protocol.read(segment), intent_at=100, now=now, gpu_reservation_available=budget)

    assert shadow(now=219) == 'before_deadline'
    assert shadow(budget=False) == 'gpu_budget_unavailable'
    assert shadow() == shadow() == 'candidate'
    assert attempt_key(segment, protocol.read(segment)) == ('synthetic-finish', 2, segment, 'gpu')
    assert Scheduler(store).pull(220, limit=4) == []

    started = protocol.start(segment, 'provider-token', 180, 'soniox')
    adopted = protocol.start(segment, 'redelivery-token', 221, 'soniox')
    assert adopted['provider_intent'] == started['provider_intent']
    assert len(adopted['provider_attempts']) == 1
    assert shadow() == 'reconcile_required'

    # Reconciliation can discover a late successful artifact, which owns the
    # unit. A repeated submit or settle cannot mint a second result.
    assert (
        protocol.settle(
            segment,
            'provider-token',
            240,
            'gs://synthetic/late.enc',
            attempt_outcome=VendorAttemptOutcome.OK,
            audio_seconds=5,
        )
        == 'settled'
    )
    assert shadow(now=241) == 'result_won'
    assert not protocol.settle(segment, 'provider-token', 242, 'gs://synthetic/duplicate.enc')
    assert Scheduler(store).pull(245, limit=4) == []


@pytest.mark.parametrize(
    'outcomes,expected',
    [
        (['rate_limited'], 'candidate'),
        (['abandoned'], 'reconcile_required'),
        (['timeout'], 'reconcile_required'),
        (['timeout', 'abandoned'], 'attempts_exhausted'),
        (['rate_limited'] * 4, 'attempts_exhausted'),
    ],
)
def test_native_finish_fallback_shadow_bounds_spend(outcomes, expected):
    from testing.pipeline_sim.native_finish_fallback import decision
    from utils.batch_pipeline.vendor_route_contracts import VendorAttempt, VendorAttemptOutcome

    row = {
        'native_finish_identity': {'job_id': 'finish', 'revision': 1},
        'projection_binding': {'native_record': True},
        'stt_route': SttRoute('provider', 'none', 'soniox', 'en').__dict__,
        'state': PENDING,
        'provider_attempts': [
            VendorAttempt(
                i, 'soniox' if i == 1 else 'modulate', f'k{i}', 0, 150, 'builtin', VendorAttemptOutcome(outcome), 151
            ).to_dict()
            for i, outcome in enumerate(outcomes, 1)
        ],
    }
    assert decision(row, intent_at=100, now=250, gpu_reservation_available=True) == expected


@pytest.mark.parametrize('provider_starts_first', [False, True])
def test_native_finish_shadow_handoff_requires_current_provider_owner(world, monkeypatch, provider_starts_first):
    from testing.pipeline_sim.native_finish_fallback import decision

    _, store = world
    sid = 'shadow-race'
    admit(monkeypatch, store, [item(sid, 10)], 'shadow-race-content', SttRoute('provider', 'none', 'soniox', 'en'))
    protocol = provider_stt.ProviderSttStore(store)

    def pin_finish(tx):
        row = tx.get('jobs', sid)
        row['projection_binding']['native_record'] = True
        row['native_finish_identity'] = {'job_id': 'synthetic-finish', 'revision': 1}
        tx.put('jobs', sid, row)

    store.run(pin_finish)

    def simulate_transfer(tx):
        # Counterfactual writes in the synthetic store only. Test the provider's
        # real start/settle CAS against a state change under its own owner fence.
        row, _ = protocol.fence.checked(tx, sid)
        if decision(row, intent_at=100, now=220, gpu_reservation_available=True) != 'candidate':
            return False
        row.update(state='ready', stt_route=SttRoute('parakeet', 'none', 'none', 'en').__dict__)
        tx.put('jobs', sid, row)
        return True

    if provider_starts_first:
        assert protocol.start(sid, 'provider-token', 219, 'soniox')['state'] == RUNNING
        assert not store.run(simulate_transfer)
        assert protocol.settle(sid, 'provider-token', 221, 'gs://synthetic/winner.enc') == 'settled'
    else:
        assert store.run(simulate_transfer)
        assert not store.run(simulate_transfer)
        assert protocol.start(sid, 'provider-token', 221, 'soniox') is None
        assert protocol.settle(sid, 'provider-token', 222, 'gs://synthetic/stale.enc') is False
    assert Scheduler(store).pull(230, limit=4) == []


def test_paid_vad_clips_valid_end_of_file_overrun_to_pcm_duration():
    inspection = (SPEECH[0], 5.0, [{'start': 0.0, 'end': 5.05}])
    assert provider_stt._vad_measurement(inspection) == {'audio': 5.0, 'speech': 5.0, 'retained': 5.0}


def _paid_vad():
    return tuple(
        counter.labels('modulate', 'ja')._value.get()
        for counter in (
            vendor_route_metrics.VAD_AUDIO,
            vendor_route_metrics.VAD_SPEECH,
            vendor_route_metrics.VAD_RETAINED,
        )
    )


@pytest.mark.parametrize(
    'path', ['success', 'timeout', 'reconciled', 'abandoned', 'credit_refusal', 'rate_limited', 'local_failure', 'skip']
)
def test_paid_vad_uses_paired_intent_once_per_billed_settlement(world, monkeypatch, path):
    _, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    # Padding clips at both ends, merges the first two spans and leaves a 1.25s interior gap.
    spans = [{'start': 0.0, 'end': 1.0}, {'start': 1.25, 'end': 2.25}, {'start': 4.0, 'end': 5.0}]
    inspected = SHORT_SPEECH if path == 'skip' else (SPEECH[0], 5.0, spans)
    error = None
    if path in ('timeout', 'credit_refusal', 'rate_limited', 'local_failure'):
        error = provider_stt.VendorCallFailure('provider', 'provider_failed', VendorAttemptOutcome(path))
    artifacts, vendor = Artifacts(), Vendor(error)
    artifacts.fail_persist = path in ('reconciled', 'abandoned')
    before = _paid_vad()
    stage(store, artifacts, vendor, inspect=lambda *_: inspected).run('p1')
    if artifacts.fail_persist:
        assert _paid_vad() == before
        intent = job(store, 'p1')['provider_intent']
        assert intent['attempt_vad'] == {'audio': 5.0, 'speech': 3.0, 'retained': 3.75}
        if path == 'reconciled':
            artifacts.fail_persist = False
            artifacts.persist_recovery_result(
                item('p1', 10), Vendor()(None, 'ja', inspected, service='modulate'), intent['token']
            )
        stage(store, artifacts, vendor, now=200.0 + ABANDON_SECONDS + 1).run('p1')
    # Redelivery cannot spend or measure the same attempt twice.
    stage(store, artifacts, vendor, now=200.0 + ABANDON_SECONDS + 2).run('p1')
    assert vendor.calls == (0 if path == 'skip' else 1)
    delta = tuple(after - old for after, old in zip(_paid_vad(), before))
    assert delta == ((5.0, 3.0, 3.75) if path in ('success', 'timeout', 'reconciled', 'abandoned') else (0, 0, 0))


@pytest.mark.parametrize(
    'measurement',
    [None, {}, {'audio': 1, 'speech': 2, 'retained': 1}, {'audio': 5, 'speech': float('nan'), 'retained': 3}],
)
def test_legacy_or_invalid_measurement_cannot_bias_any_paid_vad_series(measurement):
    before = _paid_vad()
    vendor_route_metrics.paid_vad('modulate', {'attempt_vad': measurement}, 'ja')
    assert _paid_vad() == before


def test_provider_stt_sends_full_audio_for_unsupported_language(world, monkeypatch):
    """K-043 removed vendor VAD slicing: the vendor, health caps and billing all see the full unit."""
    _, store = world
    route = SttRoute('provider', 'unsupported_language', 'modulate', 'ja')
    admit(monkeypatch, store, [replace(item('p1', 10), duration_seconds=10.0)], 'content-p', route)
    original = (b''.join(bytes([i, 0]) * 4000 for i in range(40)), 10.0, [{'start': 1.0, 'end': 9.0}])
    health = Mock()
    health.allows.return_value = (True, None)
    health.reserve.return_value = (True, None)
    vendor = Mock(side_effect=Vendor())
    ProviderSttStage(
        store,
        Artifacts(),
        stt=vendor,
        allowed=lambda *_: True,
        inspect=lambda *_: original,
        clock=lambda: 200.0,
        health=health,
        armed=lambda: True,
    ).run('p1')
    assert vendor.call_count == 1 and vendor.call_args.args[2] == original
    health.reserve.assert_called_once_with('modulate', 10.0)
    assert 'sent' not in job(store, 'p1')['provider_intent']['attempt_vad']
    assert job(store, 'p1')['provider_attempts'][0]['audio_seconds'] == 10


@pytest.mark.parametrize('timing', ['queued', 'before_intent', 'after_intent', 'unmarked'])
@pytest.mark.parametrize('native', [True, False])
def test_retained_provider_redelivery_preserves_obligation(world, monkeypatch, timing, native):
    _, store = world
    admit(monkeypatch, store, [item('late', 10)], 'content-late', JA)
    unit = store.rows['jobs', 'late']
    unit['projection_binding'].update(native_record=native, record_origin=not native, target_conversation_id='conv-1')
    target = store.rows['conversations', f'{OWNER}/conv-1'] = {'record_audio_closed': True}
    if timing == 'queued':
        target['retained_without_transcription_at'] = False

    def inspect(*args):
        if timing == 'before_intent':
            target['retained_without_transcription_at'] = None
        return SPEECH

    artifacts, vendor = Artifacts(), Vendor()
    worker = stage(store, artifacts, vendor, inspect=inspect)
    if timing == 'after_intent':
        start = worker.protocol.start

        def tag_after_start(*args, **kwargs):
            started = start(*args, **kwargs)
            target['retained_without_transcription_at'] = None
            return started

        monkeypatch.setattr(worker.protocol, 'start', tag_after_start)
    outcome = worker.run('late')
    if timing == 'unmarked':
        assert vendor.calls == 1
        return
    assert outcome.outcome == 'deferred'
    assert worker.run('late').outcome == 'deferred'
    assert not vendor.calls and not artifacts.results
    assert job(store, 'late')['state'] == (RUNNING if timing == 'after_intent' else PENDING)
    assert ('provider_intent' in job(store, 'late')) == (timing == 'after_intent')
    assert artifacts.fetches == int(timing != 'queued')


# --- deleted audio is never sent ----------------------------------------------------------------

CARDS = ('users', OWNER, 'conversations')


def at(second):
    return datetime.fromtimestamp(second, timezone.utc)


def cut(start, end):
    return {'conversation_id': 'gone', 'start': at(start), 'end': at(end)}


# The piece is [10, 15). The same table is the contract for the Go sender.
@pytest.mark.parametrize(
    'spans,expected',
    [
        ([], None),
        ([cut(0, 10)], None),  # touches the start
        ([cut(15, 20)], None),  # touches the end
        ([cut(0, 10), cut(15, 20)], None),
        ([cut(10, 15)], 'deleted'),
        ([cut(0, 60)], 'deleted'),
        ([cut(12, 20), cut(5, 12)], 'deleted'),  # only the union covers it
        ([cut(5, 13), cut(11, 14), cut(14, 16)], 'deleted'),
        ([cut(10, 12), cut(13, 15)], 'span_overlap'),  # one second survives
        ([cut(14, 20)], 'span_overlap'),
        ([cut(5, 11)], 'span_overlap'),
        ([cut(12, 13)], 'span_overlap'),
        ([{'start': at(0)}], 'span_unknown'),
        ([{'start': None, 'end': at(60)}], 'span_unknown'),
        ([cut(20, 20)], 'span_unknown'),
        ([cut(30, 20)], 'span_unknown'),
        (['synthetic'], 'span_unknown'),
        ([{'start': datetime(1970, 1, 1), 'end': at(60)}], 'span_unknown'),
        ([cut(0, 60), {'start': at(0)}], 'span_unknown'),
        ([cut(0, 10.000001)], 'span_overlap'),  # one microsecond in
        ([cut(10, 14.999999)], 'span_overlap'),  # one microsecond left
        ([{'start': '1970-01-01T00:00:10Z', 'end': '1970-01-01T00:00:15.000000Z'}], 'deleted'),
        ([{'start': 'synthetic', 'end': at(60)}], 'span_unknown'),
    ],
)
def test_a_piece_is_compared_with_the_union_of_deleted_spans(spans, expected):
    assert batch_provider_dispatch.span_outcome((10_000_000, 15_000_000), spans) == expected
    assert batch_provider_dispatch.span_outcome(None, spans) == ('span_unknown' if spans else None)


@pytest.mark.parametrize(
    'change,expected',
    [
        ({}, None),  # merged into a live card: not a deletion
        ({'c': {'deleted': True}}, 'deleted'),  # the target was deleted after the merge
        ({'b': {'deleted': True}}, 'deleted'),  # merged into a card that was then deleted
        ({'b': {'deleted': True, 'sync_merged_into': 'conv-1'}}, 'unavailable'),  # loop
        ({'c': None}, 'unavailable'),  # broken chain
        ({'c': None, 'marker': 'conv-1'}, 'deleted'),  # a definite mark wins over a broken chain
        ({'c': {'sync_merged_into': 7}}, 'unavailable'),
        ({'c': {'v3_audio_erased': 'yes'}}, 'unavailable'),
        ({'conv-1': {'v3_audio_erased': 'yes'}, 'marker': 'conv-1'}, 'deleted'),
        *(({'marker': key}, 'deleted') for key in ('conv-1', 'b', 'c', 'job', 'chunk')),
        *(
            ({key: {**({} if key == 'c' else {'deleted': True, 'sync_merged_into': link}), flag: True}}, 'deleted')
            for key, link in (('conv-1', 'b'), ('b', 'c'), ('c', None))
            for flag in ('v3_audio_purge_pending', 'v3_audio_erased')
        ),
        ({'b': {'deleted': True, 'sync_merged_into': 'c', 'deleted_spans': [cut(0, 60)]}}, 'deleted'),
        ({'c': {'deleted_spans': [cut(0, 12)]}}, 'span_overlap'),
        ({'c': {'deleted_spans': [cut(60, 90)]}}, None),
        ({'c': {'deleted_spans': [{'start': at(0)}]}}, 'span_unknown'),
        ({'c': {'deleted_spans': 'synthetic'}}, 'span_unknown'),
        ({'c': {'deleted_spans': None}}, None),
        (
            {
                'b': {'deleted': True, 'sync_merged_into': 'c', 'deleted_spans': [cut(0, 12)]},
                'c': {'deleted_spans': [cut(12, 15)]},
            },
            'deleted',
        ),
    ],
)
def test_dispatch_resolves_the_whole_merge_chain(world, change, expected):
    rows = world[0].client.rows
    work = item('p1', 10)
    started = {
        'owner_id': OWNER,
        'capture_at': work.capture_at,
        'conversation_ids': ['job'],
        'projection_binding': {'target_conversation_id': 'conv-1', 'native_record': True},
        'capture_clock_reset': False,
    }
    (chunk,) = unit_privacy_ids(started) - {'job', 'conv-1'}
    cards = {
        'conv-1': {'deleted': True, 'sync_merged_into': 'b'},
        'b': {'deleted': True, 'sync_merged_into': 'c'},
        'c': {},
        **{key: value for key, value in change.items() if key != 'marker'},
    }
    for cid, row in cards.items():
        rows.pop(CARDS + (cid,), None)
        if row is not None:
            rows[CARDS + (cid,)] = row
    if 'marker' in change:
        marked = chunk if change['marker'] == 'chunk' else change['marker']
        rows[('users', OWNER, 'deleted_conversations', marked)] = {}
    if expected is None:
        batch_provider_dispatch.check_dispatch(world[0].client, work, started)
        return
    with pytest.raises(batch_provider_dispatch.DispatchBlocked) as refused:
        batch_provider_dispatch.check_dispatch(world[0].client, work, started)
    assert refused.value.outcome == expected


def claim(start, end, card='card'):
    return {'conversation_id': card, 'start': at(start), 'end': at(end)}


# Deleting a card marks it first; its claim leaves the recording and its span appears a moment later.
@pytest.mark.parametrize(
    'claims,spans,marked,expected',
    [
        ([claim(0, 60)], None, (), None),
        ([claim(0, 60)], None, ('card',), 'span_overlap'),  # a surviving card may keep part of it: never final
        ([claim(12, 60)], None, ('card',), 'span_overlap'),
        ([claim(15, 60)], None, ('card',), None),
        ([claim(0, 60, 'kept'), claim(60, 90)], None, ('card',), None),
        ([claim(0, 60)], [cut(0, 60)], ('card',), 'deleted'),  # published time decides
        ([claim(0, 12)], [cut(12, 60)], ('card',), 'span_overlap'),
        ([{'conversation_id': 'card'}], None, ('card',), 'span_unknown'),
        ([{'conversation_id': 'card'}], None, (), None),
        ([{'start': at(0), 'end': at(60)}], None, (), 'span_unknown'),
        ('synthetic', None, (), 'span_unknown'),
    ],
)
def test_a_card_being_deleted_holds_the_audio_it_claims(world, claims, spans, marked, expected):
    client = world[0].client
    client.rows[CARDS + ('conv-1',)].update(claims=claims, deleted_spans=spans)
    client.rows.update({('users', OWNER, 'deleted_conversations', card): {} for card in marked})
    assert dispatch(client) == expected


def dispatch(client, work=item('p1', 10), **kwargs):
    try:
        batch_provider_dispatch.check_dispatch(client, work, {'owner_id': OWNER, **work.to_dict()}, **kwargs)
    except batch_provider_dispatch.DispatchBlocked as refused:
        return refused.outcome
    return None


DELETED_TIME = ('users', OWNER, 'deletion_times', 'current')


def owner_deleted_before(client, seconds, **change):
    span = {'start': None, 'end': at(seconds), 'set_at': at(seconds), **change}
    client.rows[DELETED_TIME] = {'version': 1, 'revision': 1, 'spans': [span]}


@pytest.mark.parametrize(
    'mode,before,expected',
    [
        ('on', 15, 'span_overlap'),  # the piece is second 10 to 15; it waits and is never erased
        ('on', 10, None),
        ('on', 12, 'span_overlap'),  # it runs on into kept time and waits whole
        ('off', 15, None),
        (None, 15, None),
    ],
)
def test_sound_from_the_time_its_owner_deleted_waits(world, monkeypatch, mode, before, expected):
    monkeypatch.delenv('DELETED_TIME_ENABLED', raising=False)
    if mode is not None:
        monkeypatch.setenv('DELETED_TIME_ENABLED', mode)
    client = world[0].client
    owner_deleted_before(client, before)
    assert dispatch(client) == expected


@pytest.mark.parametrize('off', ['off', '', None])
def test_off_leaves_the_shared_read_alone(world, monkeypatch, off):
    client = world[0].client
    owner_deleted_before(client, 15)
    read = Mock(wraps=client.get_all)
    monkeypatch.setattr(client, 'get_all', read)
    monkeypatch.delenv('DELETED_TIME_ENABLED', raising=False)
    if off is not None:
        monkeypatch.setenv('DELETED_TIME_ENABLED', off)
    monkeypatch.setenv('DELETED_TIME_MODE', 'on')
    assert dispatch(client) is None
    assert read.call_args.kwargs['field_paths'] == batch_provider_dispatch.FIELDS
    assert not [ref for call in read.call_args_list for ref in call.args[0] if 'deletion_times' in ref.path]


@pytest.mark.parametrize(
    'left_out,listed,expected',
    [
        ('deletion_times', False, None),  # a current list says that this account has none
        ('deletion_times', True, 'unavailable'),
        ('account_deletions', False, 'unavailable'),
    ],
)
def test_an_answer_without_the_deleted_time_stops_only_who_may_have_one(world, monkeypatch, left_out, listed, expected):
    monkeypatch.setenv('DELETED_TIME_ENABLED', 'on')
    client = world[0].client
    get_all = client.get_all
    monkeypatch.setattr(
        client, 'get_all', lambda refs, **how: get_all([ref for ref in refs if left_out not in ref.path], **how)
    )
    accounts = AccountScope(lambda: frozenset({OWNER} if listed else ()), run=lambda load: load())
    accounts.clears(OWNER)
    monkeypatch.setattr(stored_deleted_time, 'scope', accounts)
    assert dispatch(client) == expected


def test_a_deleted_card_still_ends_its_sound_and_a_lost_clock_waits(world, monkeypatch):
    monkeypatch.setenv('DELETED_TIME_ENABLED', 'on')
    client = world[0].client
    owner_deleted_before(client, -86400, set_at=datetime.now(timezone.utc))
    assert dispatch(client) is None
    assert dispatch(client, replace(item('p1', 10), capture_time_trust='untrusted')) == 'span_overlap'
    client.rows[DELETED_TIME]['version'] = 2
    assert dispatch(client) == 'span_unknown'
    client.rows[CARDS + ('conv-1',)].update(deleted=True)
    assert dispatch(client) == 'deleted'


def test_the_owners_newer_sound_is_sent_while_the_old_piece_waits(world, monkeypatch):
    monkeypatch.setenv('DELETED_TIME_ENABLED', 'on')
    customer, store = world
    owner_deleted_before(customer.client, 30)
    admit(monkeypatch, store, [item('old', 10), item('new', 40)], 'content-p', JA)
    sent = {name: Vendor() for name in ('old', 'new')}
    outcomes = {name: stage(store, Artifacts(), vendor).run(name) for name, vendor in sent.items()}
    assert {name: vendor.calls for name, vendor in sent.items()} == {'old': 0, 'new': 1}
    assert outcomes['old'].defer_cause == 'dispatch_span_overlap_1' and outcomes['new'].outcome == 'done'
    waiting = job(store, 'old')
    assert waiting['state'] == PENDING and waiting[provider_stt.CUT_FIELD] is True
    del customer.client.rows[DELETED_TIME]  # taken back
    assert stage(store, Artifacts(), sent['old']).run('old').outcome == 'done'


def test_a_deletion_under_legal_hold_blocks_only_the_deleted_part(world, monkeypatch):
    """Accepted but not erasable yet: the mark exists, the claim stays and no span is published until the hold ends."""
    customer, store = world
    rows = customer.client.rows
    customer.add_conversation(OWNER, 'removed')
    customer.add_conversation(OWNER, 'kept')
    rows[CARDS + ('conv-1',)].update(recording=True, claims=[claim(0, 30, 'removed'), claim(30, 60, 'kept')])
    rows[CARDS + ('removed',)].update(deleted=True)
    rows['users', OWNER, 'deleted_conversations', 'removed'] = {}
    rows['legal_holds', OWNER] = {'active': True}
    admit(monkeypatch, store, [item('removed-part', 10), item('kept-part', 40)], 'content-p', JA)
    sent = {name: Vendor() for name in ('removed-part', 'kept-part')}
    outcomes = {name: stage(store, Artifacts(), vendor).run(name) for name, vendor in sent.items()}
    assert {name: vendor.calls for name, vendor in sent.items()} == {'removed-part': 0, 'kept-part': 1}
    assert outcomes['removed-part'].defer_cause == 'dispatch_span_overlap_1' and outcomes['kept-part'].outcome == 'done'
    waiting = job(store, 'removed-part')
    assert waiting['state'] == PENDING and provider_stt.ATTEMPTS_FIELD not in waiting


def test_the_measured_length_decides_when_it_is_longer_than_the_declared_one(world):
    client = world[0].client
    client.rows[CARDS + ('conv-1',)].update(deleted_spans=[cut(15, 60)])
    assert dispatch(client) is None and dispatch(client, seconds=4.9) is None
    assert dispatch(client, seconds=5.05) == 'span_overlap'


def test_a_link_that_moves_between_reads_cannot_retire_live_audio(world):
    client = world[0].client
    first, second, live = (CARDS + (cid,) for cid in ('conv-1', 'b', 'c'))
    client.rows[first].update(deleted=True, sync_merged_into='b')
    client.rows.update({second: {}, live: {}})
    reads, get_all = [], client.get_all

    def moving(*args, **kwargs):
        reads.append(1)
        if len(reads) == 2:
            client.rows[first]['sync_merged_into'] = 'c'
            client.rows[second]['deleted'] = True
        return get_all(*args, **kwargs)

    client.get_all = moving
    assert dispatch(client) is None and len(reads) == 3


@pytest.mark.parametrize('clock', [{'capture_time_trust': 'untrusted'}, {'capture_clock_reset': True}])
def test_a_receipt_clock_cannot_place_audio_against_deleted_time(world, clock):
    rows = world[0].client.rows
    work = replace(item('p1', 10), **clock)
    batch_provider_dispatch.check_dispatch(world[0].client, work, work.to_dict())
    rows[CARDS + ('conv-1',)]['deleted_spans'] = [cut(0, 60)]
    with pytest.raises(batch_provider_dispatch.DispatchBlocked) as refused:
        batch_provider_dispatch.check_dispatch(world[0].client, work, work.to_dict())
    assert refused.value.outcome == 'span_unknown'


@pytest.mark.parametrize('end,outcome', [(60, 'span_unknown'), (12, 'span_overlap'), (10, None)])
def test_a_unit_from_before_the_clock_mark_is_never_ended_by_deleted_time(world, monkeypatch, end, outcome):
    customer, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    row = job(store, 'p1')
    del row['capture_clock_reset']
    store.apply(('jobs', 'p1'), row)
    customer.client.rows[CARDS + ('conv-1',)].update(deleted_spans=[cut(0, end)])
    result = stage(store, Artifacts(), Vendor()).run('p1')
    assert result.defer_cause == (outcome and f'dispatch_{outcome}_1')
    assert job(store, 'p1')['state'] == (PENDING if outcome else 'result_ready')


def test_a_recordings_own_unit_from_before_the_clock_mark_still_ends_with_deleted_time(world):
    # Its time comes from kept pieces, never from receipt. Held for good, it would block the recording's later audio.
    client = world[0].client
    client.rows[CARDS + ('conv-1',)].update(deleted_spans=[cut(0, 60)])
    work = item('p1', 10)
    old = {'owner_id': OWNER, 'projection_binding': {'target_conversation_id': 'conv-1', 'native_record': True}}
    with pytest.raises(batch_provider_dispatch.DispatchBlocked) as refused:
        batch_provider_dispatch.check_dispatch(client, work, old)
    assert refused.value.outcome == 'deleted' and refused.value.inside_live
    old['projection_binding']['native_record'] = False
    with pytest.raises(batch_provider_dispatch.DispatchBlocked) as refused:
        batch_provider_dispatch.check_dispatch(client, work, old)
    assert refused.value.outcome == 'span_unknown'


BLOCKS = {
    'deleted': {'v3_audio_purge_pending': True},
    'span_overlap': {'deleted_spans': [cut(12, 60)]},
    'span_unknown': {'deleted_spans': [{'start': at(0)}]},
    'unavailable': {'sync_merged_into': 'missing'},
}


@pytest.mark.parametrize('moment', ['queued', 'at_request'])
@pytest.mark.parametrize('outcome', list(BLOCKS))
def test_a_blocked_unit_sends_nothing_and_keeps_no_attempt(world, monkeypatch, outcome, moment):
    customer, store = world
    admit(monkeypatch, store, [item('p1', 10), item('p2', 100)], 'content-p', JA)
    card = customer.client.rows[CARDS + ('conv-1',)]
    artifacts = Artifacts()
    vendor = Vendor(before=lambda: card.update(BLOCKS[outcome]) if moment == 'at_request' else None)
    worker = stage(store, artifacts, vendor)
    if moment == 'queued':
        card.update(BLOCKS[outcome])
        worker.health = Mock(side_effect=AssertionError('no fleet reservation'))
    counter = vendor_route_metrics.DISPATCH_BLOCKED.labels(outcome=outcome)
    counted = counter._value.get()

    result = worker.run('p1')

    row = job(store, 'p1')
    assert counter._value.get() == counted + 1
    assert not row.get(provider_stt.ATTEMPTS_FIELD) and not artifacts.results
    assert artifacts.fetches == int(moment == 'at_request')
    if outcome == 'deleted':
        assert (result.outcome, result.reason) == ('discarded', 'privacy_blocked')
        assert row['state'] == 'privacy_blocked' and row['merge_pending'] is False
    else:
        assert result.outcome == 'deferred' and result.defer_cause == f'dispatch_{outcome}_1'
        assert row['state'] == PENDING and row['merge_pending'] is True
        # Deleted time does not clear by itself: the owner's later audio passes at once.
        later = {'segment_id': 'p2', 'state': 'result_ready', 'ready_at': 200.0}
        picked, _ = merge._fresh_pick([row, later], 200.0, 600.0, skip_gone=True)
        assert picked == (None if outcome == 'unavailable' else later)
    if outcome == 'span_overlap':
        # The neighbour lies outside the cut and is sent.
        assert stage(store, artifacts, Vendor()).run('p2').reason == 'processed'


@pytest.mark.parametrize('moment', ['queued', 'at_request'])
def test_a_deleted_piece_of_a_live_recording_completes_without_words_or_charge(world, monkeypatch, moment):
    customer, store = world
    admit(monkeypatch, store, [item('p1', 10), item('p2', 100)], 'content-p', JA)
    card = customer.client.rows[CARDS + ('conv-1',)]
    artifacts, sent = Artifacts(), Vendor()
    cover = lambda: card.update(deleted_spans=[cut(0, 60)])
    if moment == 'queued':
        cover()
    blocked = vendor_route_metrics.DISPATCH_BLOCKED.labels(outcome='deleted')
    counted = blocked._value.get()
    result = stage(store, artifacts, Vendor(before=cover)).run('p1')
    if moment == 'at_request':
        assert (result.outcome, result.available_at) == ('deferred', 200.0)
        assert job(store, 'p1')['state'] == PENDING and not job(store, 'p1')[provider_stt.ATTEMPTS_FIELD]
        artifacts.fail_persist = True
        assert stage(store, artifacts, sent).run('p1').outcome == 'retry'
        artifacts.fail_persist = False
        # A lost save is answered again as silence, never as a sent and billed attempt.
        result = stage(store, artifacts, sent, now=200.0 + ABANDON_SECONDS + 1).run('p1')
        assert not sent.calls
    row = job(store, 'p1')
    assert result.reason == 'processed' and blocked._value.get() == counted + 1
    assert row['state'] == 'result_ready' and row['result']['outcome'] == 'silence'
    assert [a['audio_seconds'] for a in row[provider_stt.ATTEMPTS_FIELD]] == [0.0]
    assert artifacts.fetches == int(moment == 'at_request')
    (payload,) = artifacts.results.values()
    assert payload['words'] == []
    assert stage(store, artifacts, sent).run('p2').reason == 'processed'
    assert sent.calls == 1


def test_a_tombstone_during_the_call_ends_the_unit(world, monkeypatch):
    customer, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    mark = lambda: customer.client.rows.update({('users', OWNER, 'deleted_conversations', 'conv-1'): {}})
    outcome = stage(store, Artifacts(), Vendor(before=mark)).run('p1')
    assert (outcome.outcome, outcome.reason) == ('discarded', 'privacy_blocked')
    assert job(store, 'p1')['state'] == 'privacy_blocked' and job(store, 'p1')['merge_pending'] is False


def test_a_deletion_that_turns_into_a_broken_link_keeps_the_unit(world, monkeypatch):
    customer, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    card, quarantine = customer.client.rows[CARDS + ('conv-1',)], store.quarantine_fenced
    card.update(deleted=True)

    def moved(*args):
        card.update(sync_merged_into='missing')
        return quarantine(*args)

    monkeypatch.setattr(store, 'quarantine_fenced', moved)
    assert stage(store, Artifacts(), Vendor()).run('p1').outcome == 'retry'
    assert job(store, 'p1')['state'] == PENDING and job(store, 'p1')['merge_pending'] is True


def broken_link(customer, store, monkeypatch):
    card = customer.client.rows[CARDS + ('conv-1',)]
    card.update(deleted=True, sync_merged_into='missing')
    return lambda: card.update(deleted=False, sync_merged_into=None)


def storage_outage(customer, store, monkeypatch):
    settle, down = provider_stt.ProviderSttStore.settle, [True]

    def fail(self, *args, **kwargs):
        if down:
            raise ServiceUnavailable('synthetic')
        return settle(self, *args, **kwargs)

    # The same outage refuses the send and the write that gives the attempt back.
    customer.client.rows[CARDS + ('conv-1',)]['sync_merged_into'] = 'missing'
    monkeypatch.setattr(provider_stt.ProviderSttStore, 'settle', fail)
    return lambda: (down.clear(), customer.client.rows[CARDS + ('conv-1',)].update(sync_merged_into=None))


def lost_process(customer, store, monkeypatch):
    raise SystemExit


def expired_permit(customer, store, monkeypatch):
    # The permit outlived its window and its recheck fails: refused inside the client, raised when the scope ends.
    try:
        batch_privacy_cert._DISPATCH.get().at_dispatch()
    except TimeoutError:
        raise RecoveryFailure('provider', 'operation_failed') from None


@pytest.mark.parametrize('failure', [broken_link, storage_outage, lost_process, expired_permit])
def test_an_attempt_that_never_left_is_given_back_and_never_billed(world, monkeypatch, failure):
    customer, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    clock, lift, first, sent = [200.0], [], [True], Vendor()

    def vendor(*args, **kwargs):
        if first and first.pop():
            lift.append(failure(customer, store, monkeypatch))
        return sent(*args, **kwargs)

    def permit(*_):
        broken = failure is expired_permit and first
        check = Mock(side_effect=TimeoutError('synthetic permit recheck')) if broken else Mock()
        return batch_privacy_cert.Permit(0.0 if broken else math.inf, 'live', check=check)

    monkeypatch.setattr(batch_privacy_cert, 'precall_for_item', permit)
    consumer = provider_stt.ProviderSttConsumer(lambda: stage(store, Artifacts(), vendor, now=clock[0]))
    payload = {'segment_id': 'p1'}

    def deliver():
        try:
            result = consumer.process(Mock(row_id='p1', owner_id=OWNER, payload=payload), lambda: True)
        except (SystemExit, TimeoutError):
            return None
        # The outbox keeps 40 characters of the cause.
        payload['deferred_reason'] = result.defer_cause and result.defer_cause[:40]
        return result

    deliver()
    (attempt,) = job(store, 'p1')[provider_stt.ATTEMPTS_FIELD]
    assert attempt['outcome'] == 'running' and job(store, 'p1')['provider_intent']['sent_at'] is None
    clock[0] += ABANDON_SECONDS + 1
    if lift[0:] and lift[0]:
        # Still failing long after a sent attempt would have been settled as billed.
        for _ in range(3):
            assert deliver().reason == 'not_due'
        assert job(store, 'p1')['state'] == RUNNING
        lift[0]()
    deliver()
    assert job(store, 'p1')['state'] == PENDING and not job(store, 'p1')[provider_stt.ATTEMPTS_FIELD]
    assert sent.calls == 0
    deliver()
    (attempt,) = job(store, 'p1')[provider_stt.ATTEMPTS_FIELD]
    assert (attempt['outcome'], attempt['audio_seconds'], sent.calls) == ('ok', 5.0, 1)


def test_an_attempt_replaced_while_it_waited_sends_nothing(world, monkeypatch):
    _, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    late, current, seen = Vendor(), Vendor(), []
    expired = 200.0 + ABANDON_SECONDS + 1

    def redelivered():
        # A second delivery leaves a fresh attempt to its worker, then gives it back and sends.
        for now in (201.0, expired, expired):
            seen.append(stage(store, Artifacts(), current, now=now).run('p1').reason)

    late.before = redelivered
    assert stage(store, Artifacts(), late).run('p1').reason == 'superseded'
    assert seen == ['lease_held', 'not_due', 'processed']
    assert (late.calls, current.calls) == (0, 1)
    assert [a['outcome'] for a in job(store, 'p1')[provider_stt.ATTEMPTS_FIELD]] == ['ok']


def test_an_attempt_sent_while_a_redelivery_reads_it_stays_with_its_worker(world, monkeypatch):
    _, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    with pytest.raises(SystemExit):
        stage(store, Artifacts(), Vendor(before=Mock(side_effect=SystemExit))).run('p1')
    token, expired = job(store, 'p1')['provider_intent']['token'], 200.0 + ABANDON_SECONDS + 1
    artifacts, second = Artifacts(), Vendor()
    mark = provider_stt.ProviderSttStore(store).mark_sent
    artifacts.recover_result = lambda *_: mark('p1', token, expired) and None
    assert stage(store, artifacts, second, now=expired).run('p1').defer_cause == 'dispatch_unavailable_1'
    # It has the whole window from its request on, and then ends as sent and billed.
    waiting = stage(store, Artifacts(), second, now=expired + 60).run('p1')
    assert (waiting.reason, waiting.available_at) == ('lease_held', expired + ABANDON_SECONDS)
    stage(store, Artifacts(), second, now=expired + ABANDON_SECONDS + 1).run('p1')
    (attempt,) = job(store, 'p1')[provider_stt.ATTEMPTS_FIELD]
    assert (attempt['outcome'], attempt['audio_seconds'], second.calls) == ('abandoned', 5.0, 0)


@pytest.mark.parametrize('sent,seconds', [(False, 0.0), (True, 5.0)])
def test_a_failed_attempt_is_billed_only_when_its_paid_request_left(world, monkeypatch, sent, seconds):
    _, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    failure = provider_stt.VendorCallFailure('provider', 'provider_failed', VendorAttemptOutcome.ERROR_5XX)
    vendor = Vendor(failure) if sent else Vendor(before=Mock(side_effect=failure))
    stage(store, Artifacts(), vendor).run('p1')
    (attempt,) = job(store, 'p1')[provider_stt.ATTEMPTS_FIELD]
    assert (attempt['outcome'], attempt['audio_seconds']) == ('error_5xx', seconds)


def test_the_check_reads_the_recording_whichever_store_holds_the_queue(world, monkeypatch):
    customer, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    postgres = PostgresStore('batch_pipeline_dev', pool=Mock(), customer_client=customer.client)
    check = lambda: dispatch_hold.refusal(postgres, item('p1', 10), job(store, 'p1'))
    assert check() is None
    customer.client.rows[CARDS + ('conv-1',)].update(deleted_spans=[cut(12, 60)])
    assert check().outcome == 'span_overlap'


def test_only_the_billable_request_marks_the_attempt_and_an_unwritten_mark_sends_nothing(world, monkeypatch):
    _, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    seen, sent = [], Vendor()

    def upload():
        next(vendor_admission.AudioDispatch(billable=False).sync_auth_flow(None))
        seen.append(job(store, 'p1')['provider_intent']['sent_at'])

    sent.before = upload
    with monkeypatch.context() as down:
        down.setattr(provider_stt.ProviderSttStore, 'mark_sent', Mock(side_effect=ServiceUnavailable('synthetic')))
        assert stage(store, Artifacts(), sent).run('p1').defer_cause == 'dispatch_unavailable_1'
    assert sent.calls == 0 and not job(store, 'p1')[provider_stt.ATTEMPTS_FIELD]
    assert stage(store, Artifacts(), sent).run('p1').reason == 'processed'
    assert seen == [None, None] and sent.calls == 1


def test_an_attempt_that_may_have_left_is_never_given_back(world, monkeypatch):
    _, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    artifacts, vendor = Artifacts(), Vendor()
    artifacts.fail_persist = True
    stage(store, artifacts, vendor).run('p1')
    assert job(store, 'p1')['provider_intent']['sent_at'] == 200.0
    assert stage(store, artifacts, vendor, now=201.0).run('p1').reason == 'lease_held'
    row = job(store, 'p1')
    # An intent minted before this mark existed proves nothing, so it is treated as sent.
    del row['provider_intent']['sent_at']
    store.apply(('jobs', 'p1'), row)
    assert stage(store, artifacts, vendor, now=202.0).run('p1').reason == 'lease_held'
    stage(store, artifacts, vendor, now=200.0 + ABANDON_SECONDS + 1).run('p1')
    (attempt,) = job(store, 'p1')[provider_stt.ATTEMPTS_FIELD]
    assert (attempt['outcome'], attempt['audio_seconds'], vendor.calls) == ('abandoned', 5.0, 1)


@pytest.mark.parametrize(
    'decoded,outcome',
    [(5.05, 'dispatch_span_overlap_1'), (5.0, None), (4.95, None), ('erased', None), ('undecodable', None)],
)
def test_live_audio_after_a_cut_is_not_answered_as_silence(world, monkeypatch, decoded, outcome):
    '''The cut ends where the declared piece ends. The decoder accepts up to 0.1 s more.'''
    customer, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    customer.client.rows[CARDS + ('conv-1',)].update(deleted_spans=[cut(10, 15)])
    artifacts, vendor = Artifacts(), Vendor()
    if decoded == 'erased':
        artifacts.fetch_audio = Mock(side_effect=NotFound('synthetic'))

    def inspect(*_):
        if decoded == 'undecodable':
            raise RecoveryFailure('audio_validation', 'invalid_audio')
        return SPEECH[0], decoded, SPEECH[2]

    result = stage(store, artifacts, vendor, inspect=inspect).run('p1')
    row = job(store, 'p1')
    assert result.defer_cause == outcome and vendor.calls == 0
    if outcome:
        assert row['state'] == PENDING and row[CUT_FIELD] is True
    elif decoded == 'undecodable':
        assert 'result' not in row and row['provider_intent']['failure']['stage'] == 'audio_validation'
    else:
        assert row['result']['outcome'] == 'silence'


@pytest.mark.parametrize('deleted', ['part', 'chunk'])
@pytest.mark.parametrize('skip,now', [(True, 202.0), (False, 100.0 + 3600)])
def test_later_pieces_of_a_native_recording_pass_a_cut_one(world, monkeypatch, skip, now, deleted):
    customer, store = world
    monkeypatch.setattr(merge.merge_wait, 'skip_on', lambda _: skip)
    admit(monkeypatch, store, [item('p1', 10), item('p2', 15), item('p3', 100)], 'content-p', JA)
    for sid in ('p1', 'p2', 'p3'):
        row = job(store, sid)
        row['projection_binding'].update(native_record=True, record_origin=True, target_conversation_id='conv-1')
        store.apply(('jobs', sid), row)
    if deleted == 'part':
        customer.client.rows[CARDS + ('conv-1',)].update(deleted_spans=[cut(12, 14)])
        assert stage(store, Artifacts(), Vendor()).run('p1').defer_cause == 'dispatch_span_overlap_1'
    else:
        (chunk,) = unit_privacy_ids(job(store, 'p1')) - {'conv-1'}
        customer.client.rows[CARDS + (chunk,)] = {'v3_audio_erased': True}
        assert stage(store, Artifacts(), Vendor()).run('p1').reason == 'privacy_blocked'
    assert stage(store, Artifacts(), Vendor()).run('p3').reason == 'processed'
    ordered = OrderedMerge(store)
    assert ordered.commit_next(OWNER, 201.0) is None  # p2 is still on its way
    assert stage(store, Artifacts(), Vendor()).run('p2').reason == 'processed'
    assert [ordered.commit_next(OWNER, now)['segment_id'] for _ in range(2)] == ['p2', 'p3']


def test_a_released_piece_holds_its_place_before_its_download(world, monkeypatch):
    customer, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    card, artifacts = customer.client.rows[CARDS + ('conv-1',)], Artifacts()
    card.update(deleted_spans=[cut(12, 60)])
    stage(store, artifacts, Vendor()).run('p1')
    assert job(store, 'p1')[CUT_FIELD] is True
    card.update(deleted_spans=None)
    seen = []
    artifacts.fetch_audio = lambda *_: seen.append(job(store, 'p1')[CUT_FIELD]) or b'synthetic-only'
    assert stage(store, artifacts, Vendor()).run('p1').reason == 'processed'
    assert seen == [False]


def test_a_deleted_chunk_leaves_the_queue_and_the_merge(world, monkeypatch):
    customer, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    (chunk,) = unit_privacy_ids(job(store, 'p1')) - {'conv-1'}
    customer.client.rows[('users', OWNER, 'deleted_conversations', chunk)] = {}
    customer.delete_conversation(OWNER, chunk)
    assert stage(store, Artifacts(), Vendor()).run('p1').reason == 'privacy_blocked'
    assert job(store, 'p1')['state'] == 'privacy_blocked' and job(store, 'p1')['merge_pending'] is False


def test_a_unit_whose_revoke_changed_nothing_is_not_acked(world, monkeypatch):
    customer, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    customer.delete_conversation(OWNER, 'conv-1')
    monkeypatch.setattr(store, 'quarantine_fenced', lambda *_: False)
    assert stage(store, Artifacts(), Vendor()).run('p1').outcome == 'retry'


def test_decoded_audio_that_runs_into_a_cut_is_refused_at_the_request(world, monkeypatch):
    customer, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    card, sent = customer.client.rows[CARDS + ('conv-1',)], Vendor()
    card.update(deleted_spans=[cut(15.5, 60)])
    longer = lambda *_: (SPEECH[0], 6.0, SPEECH[2])
    assert stage(store, Artifacts(), sent, inspect=longer).run('p1').defer_cause == 'dispatch_span_overlap_1'
    waiting = job(store, 'p1')
    assert (waiting['state'], waiting[provider_stt.ATTEMPTS_FIELD], waiting[CUT_FIELD]) == (PENDING, [], True)
    card.update(deleted_spans=None)
    assert stage(store, Artifacts(), sent, inspect=longer).run('p1').reason == 'processed'
    assert CUT_FIELD not in job(store, 'p1')


@pytest.mark.parametrize(
    'second,result',
    [
        (TimeoutError(), ('deferred', 'dispatch_unavailable_1')),
        (dispatch_hold.DispatchBlocked(DispatchRefusalReason.DELETED), ('discarded', None)),
    ],
)
def test_the_second_look_at_a_deleted_piece_decides_before_the_download(world, monkeypatch, second, result):
    _, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    covered = dispatch_hold.DispatchBlocked(DispatchRefusalReason.DELETED, inside_live=True)
    monkeypatch.setattr(batch_provider_dispatch, 'check_dispatch', Mock(side_effect=[covered, second]))
    artifacts = Artifacts()
    outcome = stage(store, artifacts, Vendor()).run('p1')
    assert (outcome.outcome, outcome.defer_cause) == result
    assert artifacts.fetches == 0 and 'result' not in job(store, 'p1')
    assert (job(store, 'p1')['state'] == PENDING) is (result[0] == 'deferred')


def test_a_read_failure_at_the_request_is_retried_without_a_spent_attempt(world, monkeypatch):
    _, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    check = Mock(side_effect=[None, TimeoutError(), None, None])
    monkeypatch.setattr(batch_provider_dispatch, 'check_dispatch', check)
    worker = stage(store, Artifacts(), Vendor())
    assert worker.run('p1').defer_cause == 'dispatch_unavailable_1'
    assert job(store, 'p1')['state'] == PENDING and not job(store, 'p1')[provider_stt.ATTEMPTS_FIELD]
    assert worker.run('p1').reason == 'processed'
    assert len(job(store, 'p1')[provider_stt.ATTEMPTS_FIELD]) == 1


@pytest.mark.parametrize('block,reason', [('span_overlap', 'span_overlap'), ('fenced_link', 'unavailable')])
def test_refusals_in_a_row_wait_longer_up_to_fifteen_minutes(world, monkeypatch, block, reason):
    customer, store = world
    admit(monkeypatch, store, [item('p1', 10)], 'content-p', JA)
    blocks = {**BLOCKS, 'fenced_link': {'deleted': True, 'sync_merged_into': 'missing'}}
    customer.client.rows[CARDS + ('conv-1',)].update(blocks[block])
    counter = vendor_route_metrics.DISPATCH_BLOCKED.labels(outcome=reason)
    counted = counter._value.get()
    monkeypatch.setattr(dispatch_hold.random, 'uniform', lambda low, high: high)
    consumer = provider_stt.ProviderSttConsumer(lambda: stage(store, Artifacts(), Vendor()))
    payload, waits = {'segment_id': 'p1', 'deferred_reason': 'slot_wait'}, []
    for _ in range(7):
        result = consumer.process(Mock(row_id='p1', owner_id=OWNER, payload=payload), lambda: True)
        waits.append(result.available_at - 200.0)
        payload = {**payload, 'deferred_reason': result.defer_cause}
    assert waits == [60, 120, 240, 480, 900, 900, 900]
    assert payload['deferred_reason'] == f'dispatch_{reason}_7' and counter._value.get() == counted + 7
    monkeypatch.undo()
    assert all(675 <= dispatch_hold.wait_seconds(50) <= 900 for _ in range(50))
