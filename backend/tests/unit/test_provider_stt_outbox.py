"""Provider-STT Firestore outbox: contract (b) invariants on an in-memory CAS fake (synthetic only)."""

from datetime import datetime, timedelta, timezone
import hashlib
import logging
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from google.api_core.exceptions import AlreadyExists, DeadlineExceeded, FailedPrecondition, ServiceUnavailable

from google.cloud import firestore  # noqa: F401  # warm the CAS path's lazy import outside the call budget

from config.batch_pipeline_retention import LIFECYCLE_DAYS
from database import outbox_firestore
from database.outbox import Claim, OutboxKind, Outcome
from utils import cloud_tasks, provider_stt_tasks
from database.outbox_provider_stt import REWAKE_AFTER_SECONDS, FirestoreProviderSttOutbox, collection_name, task_name

ROW = hashlib.sha256(b'content:0').hexdigest()
OWNER = 'synthetic-owner'


class Doc:
    def __init__(self, store, key):
        self.store, self.key, self.id = store, key, key[1]

    def get(self, transaction=None):
        data = self.store.rows.get(self.key)
        return SimpleNamespace(
            exists=data is not None,
            to_dict=lambda: dict(data) if data is not None else None,
            update_time=self.store.versions.get(self.key),
            id=self.key[1],
        )

    def create(self, data):
        if self.key in self.store.rows:
            raise AlreadyExists('exists')
        self.store.write(self.key, data)

    def update(self, data, option=None):
        if option is not None and getattr(option, '_last_update_time') != self.store.versions.get(self.key):
            raise FailedPrecondition('stale')
        merged = {**self.store.rows[self.key], **data}
        self.store.write(self.key, {key: value for key, value in merged.items() if value is not firestore.DELETE_FIELD})


class Query:
    def __init__(self, store, name, filters=(), limit=None, after=None):
        self.store, self.name, self.filters, self._limit = store, name, filters, limit
        self.after = after

    def where(self, *, filter):
        return Query(self.store, self.name, (*self.filters, filter), self._limit, self.after)

    def limit(self, n):
        return Query(self.store, self.name, self.filters, n, self.after)

    def order_by(self, field):
        assert field == '__name__'
        return self

    def start_after(self, snapshot):
        return Query(self.store, self.name, self.filters, self._limit, snapshot.id)

    def stream(self):
        out = []
        for (name, key), row in sorted(self.store.rows.items()):
            if (
                name == self.name
                and (self.after is None or key > self.after)
                and all(row.get(f.field_path) == f.value for f in self.filters)
            ):
                out.append(SimpleNamespace(id=key, to_dict=lambda row=row: dict(row)))
        return out[: self._limit]


class Collection:
    def __init__(self, store, name):
        self.store, self.name = store, name

    def document(self, key):
        return Doc(self.store, (self.name, key))

    def where(self, *, filter):
        return Query(self.store, self.name).where(filter=filter)


class Fake:
    def __init__(self):
        self.rows, self.versions, self.clock = {}, {}, 0

    def write(self, key, data):
        self.clock += 1
        self.rows[key], self.versions[key] = dict(data), self.clock

    def collection(self, name):
        return Collection(self, name)


@pytest.fixture
def box():
    client, woken, blocked = Fake(), [], set()
    outbox = FirestoreProviderSttOutbox(
        client,
        privacy_blocked=lambda owner_id, payload: payload['segment_id'] in blocked,
        create_wake=lambda row_id, token, available_at: woken.append(token),
        collection='batch_pipeline_test_provider_stt_outbox',
    )
    return SimpleNamespace(outbox=outbox, client=client, woken=woken, blocked=blocked)


def row(box):
    return box.client.rows[('batch_pipeline_test_provider_stt_outbox', ROW)]


def enqueue(box, now=100.0, available_at=100.0, **kwargs):
    return box.outbox.enqueue(ROW, OWNER, {'segment_id': ROW}, available_at, now=now, **kwargs)


def test_collection_is_stage_scoped_and_task_names_are_bounded():
    assert collection_name('prod') != collection_name('dev')
    name = task_name(ROW, 'a' * 32)
    assert name.startswith('pst-') and len(name) <= 100


def test_enqueue_is_durable_before_wake_and_coalesces(box):
    first = enqueue(box)
    assert not first.coalesced and box.woken == [first.wake_token] == [row(box)['task_token']]
    again = enqueue(box, now=101.0)
    assert again.coalesced and again.wake_token is None and len(box.woken) == 1
    with pytest.raises(ValueError):
        box.outbox.enqueue('not-a-segment', OWNER, {'segment_id': 'not-a-segment'}, 100.0, now=100.0)


def test_transactional_enqueue_writes_in_the_callers_transaction_and_does_not_wake(box):
    staged = {}
    transaction = SimpleNamespace(set=lambda ref, data: staged.update({ref.key: data}))
    tx = SimpleNamespace(transaction=transaction, client=box.client)
    result = enqueue(box, tx=tx)
    assert result.wake_token and box.woken == [] and not box.client.rows
    (((_, key), data),) = staged.items()
    assert key == ROW and data['task_token'] == result.wake_token and data['state'] == 'open'
    box.client.write(('batch_pipeline_test_provider_stt_outbox', ROW), data)  # commit
    box.outbox.wake(ROW, result.wake_token)
    box.outbox.wake(ROW, 'f' * 32)  # superseded token: no task
    assert box.woken == [result.wake_token]


def test_claim_fencing_busy_stale_and_expired_lease(box):
    token = enqueue(box).wake_token
    assert box.outbox.claim_key(ROW, 'f' * 32, 1800, now=200.0) is Outcome.STALE
    claim = box.outbox.claim_key(ROW, token, 1800, now=200.0)
    assert isinstance(claim, Claim) and claim.kind is OutboxKind.PROVIDER_STT and claim.attempt == 1
    assert claim.payload == {'segment_id': ROW} and claim.owner_id == OWNER
    assert box.outbox.claim_key(ROW, token, 1800, now=300.0) is Outcome.BUSY
    assert box.outbox.heartbeat(claim, 1800, now=300.0)
    later = box.outbox.claim_key(ROW, token, 1800, now=200.0 + 1800 + 301)
    assert isinstance(later, Claim) and later.lease_token != claim.lease_token and later.attempt == 2
    assert box.outbox.ack(claim, 'processed', now=2400.0) is False  # the old holder is fenced out
    assert box.outbox.ack(later, 'processed', now=2400.0) is True
    assert row(box)['state'] == 'closed' and row(box)['closed_reason'] == 'processed'
    assert box.outbox.claim_key(ROW, token, 1800, now=2500.0) is Outcome.STALE


def test_not_due_and_defer_mint_new_wakes(box):
    token = enqueue(box, available_at=500.0).wake_token
    assert box.outbox.claim_key(ROW, token, 1800, now=200.0) is Outcome.DEFERRED
    fresh = row(box)['task_token']
    assert fresh != token and box.woken[-1] == fresh
    assert box.outbox.claim_key(ROW, token, 1800, now=600.0) is Outcome.STALE
    claim = box.outbox.claim_key(ROW, fresh, 1800, now=600.0)
    with (
        patch.object(box.outbox, '_wake', wraps=box.outbox._wake) as wake,
        patch('database.outbox_provider_stt.record_fallback') as fallback,
    ):
        new = box.outbox.defer(claim, 700.0, 'not_due', now=600.0)
        wake.assert_called_once_with(row(box))
        fallback.assert_not_called()
    assert new and new != fresh and box.woken[-1] == new and row(box)['lease_token'] is None
    assert box.outbox.defer(claim, 800.0, 'not_due', now=600.0) is None  # stale lease


@pytest.mark.parametrize('error', [DeadlineExceeded, ServiceUnavailable])
def test_defer_returns_committed_token_and_sweep_recovers_failed_wake(box, caplog, error):
    token = enqueue(box).wake_token
    claim = box.outbox.claim_key(ROW, token, 1800, now=100.0)
    with (
        patch.object(box.outbox, '_wake', side_effect=error('sensitive details')),
        patch('utils.observability.fallback.OMI_FALLBACK_TOTAL') as counter,
    ):
        new = box.outbox.defer(claim, 200.0, 'not_due', now=101.0)

    counter.labels.assert_called_once_with(
        component='stt_prerecorded',
        from_mode='dispatch',
        to_mode='sweeper',
        reason='enqueue_failed',
        outcome='degraded',
    )
    counter.labels.return_value.inc.assert_called_once_with()
    assert new and new != token and new == row(box)['task_token']
    assert row(box)['due_at'] == 200.0
    assert row(box)['lease_token'] is None
    assert (
        'database.outbox_provider_stt',
        logging.WARNING,
        f'event=provider_stt_outbox action=wake outcome=error exception_type={error.__name__}',
    ) in caplog.record_tuples
    assert 'sensitive details' not in caplog.text

    assert box.outbox.sweep(now=101.0 + REWAKE_AFTER_SECONDS).rewoken == 1
    assert box.woken == [token, row(box)['task_token']]


def test_release_keeps_the_wake_for_the_queue_retry(box):
    token = enqueue(box).wake_token
    claim = box.outbox.claim_key(ROW, token, 1800, now=200.0)
    assert box.outbox.release(claim, 'dependency_warming', now=201.0)
    assert row(box)['task_token'] == token and row(box)['lease_until'] == 0.0
    assert isinstance(box.outbox.claim_key(ROW, token, 1800, now=202.0), Claim)


def test_privacy_fenced_rows_are_discarded_at_claim_and_sweep(box):
    token = enqueue(box).wake_token
    box.blocked.add(ROW)
    assert box.outbox.claim_key(ROW, token, 1800, now=200.0) is Outcome.DISCARDED
    assert row(box)['state'] == 'closed' and row(box)['closed_reason'] == 'privacy_blocked'
    box.client.rows.clear()
    enqueue(box)
    assert box.outbox.sweep(now=200.0).discarded == 1


def test_sweep_rewakes_only_lost_wakes(box):
    enqueue(box)
    assert box.outbox.sweep(now=200.0).rewoken == 0  # the first wake may still be queued
    counts = box.outbox.sweep(now=100.0 + REWAKE_AFTER_SECONDS + 1)
    assert counts.rewoken == 1 and box.woken[-1] == row(box)['task_token']
    claim = box.outbox.claim_key(ROW, row(box)['task_token'], 60, now=1000.0)
    assert box.outbox.sweep(now=1030.0).rewoken == 0  # live lease
    counts = box.outbox.sweep(now=1000.0 + 60 + REWAKE_AFTER_SECONDS)
    assert counts.expired_leases == 1 and counts.rewoken == 1
    assert box.outbox.ack(claim, 'processed', now=2000.0) is False


def test_pull_claims_due_unleased_rows(box):
    enqueue(box, available_at=500.0)
    assert box.outbox.claim(4, 1800, now=200.0) == []
    (claim,) = box.outbox.claim(4, 1800, now=600.0)
    assert claim.row_id == ROW


def test_selector_and_factory_return_the_provider_outbox():
    assert isinstance(outbox_firestore.firestore_outbox(OutboxKind.PROVIDER_STT), FirestoreProviderSttOutbox)
    built = outbox_firestore.FirestoreOutbox(OutboxKind.PROVIDER_STT, client=Fake())
    assert isinstance(built, FirestoreProviderSttOutbox)


def test_wake_task_shape(monkeypatch):
    sent = []
    monkeypatch.setattr(cloud_tasks, 'enqueue_named_task', lambda *a, **k: sent.append((a, k)))
    monkeypatch.setenv('PROVIDER_STT_TASKS_HANDLER_URL', 'https://workers.example/')
    monkeypatch.setenv('PROVIDER_STT_TASKS_QUEUE', 'provider-stt')
    monkeypatch.delenv('PROVIDER_STT_TASKS_OIDC_AUDIENCE', raising=False)
    provider_stt_tasks.create_wake(ROW, 'a' * 32, due_at=1234.2)
    ((args, kwargs),) = sent
    assert args == (
        'provider-stt',
        'https://workers.example/v2/batch-pipeline/provider-stt/run',
        task_name(ROW, 'a' * 32),
        {'kind': 'provider_stt', 'row_id': ROW, 'wake_token': 'a' * 32},
    )
    assert kwargs['audience'] == 'https://workers.example' and kwargs['schedule_at'] == 1235
    monkeypatch.delenv('PROVIDER_STT_TASKS_QUEUE')
    with pytest.raises(RuntimeError):
        provider_stt_tasks.create_wake(ROW, 'a' * 32, due_at=0)


@pytest.mark.parametrize(
    'age,setting,skipped',
    [
        (LIFECYCLE_DAYS + 1, 'on', True),
        (1, 'on', False),
        (LIFECYCLE_DAYS, 'on', False),
        (LIFECYCLE_DAYS + 1, 'off', False),
    ],
)
def test_sweep_age_gate_preserves_old_rows_and_counts(box, monkeypatch, age, setting, skipped):
    from copy import deepcopy
    from utils.observability.sweep_age import SKIPPED

    monkeypatch.setenv('BATCH_PIPELINE_SWEEP_AGE_GATE', setting)
    enqueue(box, now=100)
    box.woken.clear()
    before = deepcopy(row(box))
    versions = dict(box.client.versions)
    counter = SKIPPED.labels(queue='provider-stt', reason='max_age')
    count = counter._value.get()
    result = box.outbox.sweep(now=100 + age * 86400)
    assert result.rewoken == (0 if skipped else 1)
    assert result.errors == 0
    assert len(box.woken) == (0 if skipped else 1)
    assert counter._value.get() - count == int(skipped)
    if skipped:
        assert row(box) == before
        assert box.client.versions == versions


@pytest.mark.parametrize(
    'reason, rewoken', [('funding_hold', 1), ('vendor_hold', 1), ('not_due', 0), ('lease_held', 0)]
)
def test_sweep_recovers_a_lost_hold_wake_at_any_age(box, monkeypatch, reason, rewoken):
    """A hold's audio is kept, so its row must not go silent once it is older than the age gate (#27930)."""
    from utils.observability.sweep_age import SKIPPED

    monkeypatch.setenv('BATCH_PIPELINE_SWEEP_AGE_GATE', 'on')
    claim = box.outbox.claim_key(ROW, enqueue(box, now=100).wake_token, 100, now=101)
    assert box.outbox.defer(claim, 200, reason, now=102)
    box.woken.clear()
    counter = SKIPPED.labels(queue='provider-stt', reason='max_age')
    before = counter._value.get()
    counts = box.outbox.sweep(now=100 + 120 * 86400)
    assert counts.errors == 0 and counts.rewoken == rewoken
    assert len(box.woken) == rewoken and counter._value.get() - before == 1 - rewoken


@pytest.mark.parametrize('hold', ['funding_hold', 'vendor_hold'])
@pytest.mark.parametrize('legacy', [False, True])
def test_sweep_recovers_a_released_or_failed_over_hold_after_not_due_defer(box, monkeypatch, hold, legacy):
    """Once held, a follow-up slot-wait or failover defer keeps sweep recovery past day 60 (#27930)."""
    from utils.observability.sweep_age import SKIPPED

    monkeypatch.setenv('BATCH_PIPELINE_SWEEP_AGE_GATE', 'on')
    claim = box.outbox.claim_key(ROW, enqueue(box, now=100).wake_token, 100, now=101)
    held_token = box.outbox.defer(claim, 200, hold, now=102)
    assert held_token is not None
    if legacy:
        row(box).pop('hold_retained', None)  # Pre-existing live hold written before hold_retained existed.
    release_now = 100 + 120 * 86400
    released_claim = box.outbox.claim_key(ROW, held_token, 100, now=release_now)
    assert box.outbox.defer(released_claim, release_now + 30, 'not_due', now=release_now + 1)
    assert row(box)['deferred_reason'] == 'not_due'
    assert row(box)['hold_retained'] is True
    box.woken.clear()  # Simulate the follow-up wake being lost after the Firestore commit.
    counter = SKIPPED.labels(queue='provider-stt', reason='max_age')
    before = counter._value.get()
    counts = box.outbox.sweep(now=release_now + REWAKE_AFTER_SECONDS + 60)
    assert counts.errors == 0 and counts.rewoken == 1
    assert len(box.woken) == 1 and counter._value.get() == before


@pytest.mark.parametrize(
    'suffix, retained',
    [
        ('owners/synthetic/segment.enc', True),
        ('session-staging/owners/synthetic/segment.enc', False),
    ],
)
def test_rearm_job_marks_kept_running_failover_candidate_as_hold_retained(box, monkeypatch, suffix, retained):
    """Re-arming an old kept provider_running job preserves sweep recovery across failover defers (#27930)."""
    from database import outbox_provider_stt
    from utils.batch_pipeline.input_retention import STAGING_BUCKET

    class Tx:
        def set(self, ref, data):
            ref.store.write(ref.key, data)

    monkeypatch.setenv('BATCH_PIPELINE_SWEEP_AGE_GATE', 'on')
    monkeypatch.setattr(outbox_provider_stt.firestore, 'transactional', lambda fn: fn)
    box.client.transaction = lambda max_attempts=3: Tx()
    enqueue(box, now=100, available_at=100)
    job_key = ('batch_pipeline_test_jobs', ROW)
    box.client.write(
        job_key,
        {
            'state': 'provider_running',
            'owner_id': OWNER,
            'enqueued_at': 100.0,
            'audio_uri': f'gs://{STAGING_BUCKET}/{suffix}',
        },
    )
    job_ref = SimpleNamespace(
        id=ROW,
        get=lambda transaction=None, timeout=None, retry=None: SimpleNamespace(
            to_dict=lambda: dict(box.client.rows[job_key])
        ),
    )
    orig_get = Doc.get
    monkeypatch.setattr(
        Doc, 'get', lambda self, transaction=None, timeout=None, retry=None: orig_get(self, transaction)
    )
    rearm_now = 100 + 120 * 86400
    fresh = box.outbox._rearm_running(job_ref, cutoff=rearm_now - 3600, now=rearm_now)
    assert fresh is not None
    assert bool(row(box).get('hold_retained')) is retained
    # Simulate _reconcile failing over to provider_pending with a 'not_due' defer whose wake is lost.
    claim = box.outbox.claim_key(ROW, fresh['task_token'], 100, now=rearm_now + 1)
    assert box.outbox.defer(claim, rearm_now + 30, 'not_due', now=rearm_now + 2)
    box.woken.clear()
    counts = box.outbox.sweep(now=rearm_now + REWAKE_AFTER_SECONDS + 60)
    assert counts.errors == 0 and counts.rewoken == int(retained)


def test_ancient_sweep_keeps_existing_privacy_discard(box, monkeypatch):
    from utils.observability.sweep_age import SKIPPED

    monkeypatch.setenv('BATCH_PIPELINE_SWEEP_AGE_GATE', 'on')
    enqueue(box, now=100)
    box.blocked.add(ROW)
    box.woken.clear()
    counter = SKIPPED.labels(queue='provider-stt', reason='max_age')
    before = counter._value.get()
    counts = box.outbox.sweep(now=100 + (LIFECYCLE_DAYS + 1) * 86400)
    assert counts.discarded == 1 and counts.rewoken == 0
    assert row(box)['closed_reason'] == 'privacy_blocked'
    assert not box.woken and counter._value.get() == before


def test_sweep_advances_past_ancient_page_and_wraps(box, monkeypatch):
    from copy import deepcopy

    monkeypatch.setenv('BATCH_PIPELINE_SWEEP_AGE_GATE', 'on')
    now = (LIFECYCLE_DAYS + 2) * 86400.0
    collection = 'batch_pipeline_test_provider_stt_outbox'
    ids = [f'{i:064x}' for i in range(4)]
    for key in ids:
        box.outbox.enqueue(key, OWNER, {'segment_id': key}, 100, now=100 if key != ids[-1] else now - 3600)
    ancient = {key: deepcopy(box.client.rows[(collection, key)]) for key in ids[:-1]}
    box.woken.clear()  # Simulate every original wake being lost.
    assert box.outbox.sweep(now=now, limit=3).rewoken == 0
    assert box.outbox.sweep(now=now, limit=3).rewoken == 1
    assert box.woken == [box.client.rows[(collection, ids[-1])]['task_token']]
    assert {key: box.client.rows[(collection, key)] for key in ids[:-1]} == ancient
    # A row inserted behind the cursor is reached after the short page wraps.
    box.client.rows[(collection, ids[0])]['created_at'] = now - 3600
    assert box.outbox.sweep(now=now, limit=3).rewoken == 1


def test_sweep_cursor_wraps_an_exactly_full_last_page(box, monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_SWEEP_AGE_GATE', 'on')
    enqueue(box, now=100)
    assert box.outbox.sweep(now=(LIFECYCLE_DAYS + 2) * 86400, limit=1).rewoken == 0
    assert box.outbox._sweep_cursor is not None
    assert box.outbox.sweep(now=(LIFECYCLE_DAYS + 2) * 86400, limit=1).rewoken == 0
    assert box.outbox._sweep_cursor is None


def test_terminal_ttl_and_flow_are_fenced_across_reopen_and_hold(box, monkeypatch):
    from database import outbox_provider_stt

    events = []
    monkeypatch.setattr(
        outbox_provider_stt, 'record_queue_rows', lambda queue, event, **age: events.append((event, age))
    )
    token = enqueue(box).wake_token
    enqueue(box)
    claim = box.outbox.claim_key(ROW, token, 100, now=101)
    held = box.outbox.defer(claim, 110, 'funding_hold', now=102)
    claim = box.outbox.claim_key(ROW, held, 100, now=111)
    released = box.outbox.defer(claim, 120, 'not_due', now=112)
    claim = box.outbox.claim_key(ROW, released, 100, now=121)
    assert box.outbox.ack(claim, 'processed', now=125)
    assert not box.outbox.ack(claim, 'processed', now=140)
    assert row(box)['expires_at'] == datetime.fromtimestamp(125, timezone.utc) + timedelta(days=14)
    token = enqueue(box, now=150).wake_token
    assert 'expires_at' not in row(box)
    box.blocked.add(ROW)
    assert box.outbox.claim_key(ROW, token, 100, now=160) is Outcome.DISCARDED
    assert row(box)['expires_at'] == datetime.fromtimestamp(160, timezone.utc) + timedelta(days=14)
    assert events == [
        ('in', {}),
        ('parked', {}),
        ('released', {}),
        ('done', {'accepted_at': 100.0, 'disposition': 'done'}),
        ('in', {}),
        ('done', {'accepted_at': 150, 'disposition': 'deleted'}),
    ]


@pytest.mark.parametrize('hold', ['funding_hold', 'vendor_hold'])
def test_processed_ack_proves_direct_release_after_held_policy_poll(box, monkeypatch, hold):
    from database import outbox_provider_stt

    events = []
    monkeypatch.setattr(outbox_provider_stt, 'record_queue_rows', lambda queue, event, **kwargs: events.append(event))
    token = enqueue(box).wake_token
    first = box.outbox.claim_key(ROW, token, 100, now=101)
    token = box.outbox.defer(first, 110, hold, now=102)
    assert events == ['in', 'parked']
    poll = box.outbox.claim_key(ROW, token, 100, now=110)
    token = box.outbox.defer(poll, 120, hold, now=111)
    assert events == ['in', 'parked', 'noop']
    final = box.outbox.claim_key(ROW, token, 100, now=120)
    assert not box.outbox.ack(poll, 'processed', now=121)
    assert events == ['in', 'parked', 'noop']
    assert box.outbox.ack(final, 'processed', now=122)
    assert not box.outbox.ack(final, 'processed', now=123)
    assert events == ['in', 'parked', 'noop', 'released', 'done']


@pytest.mark.parametrize('reason', ['privacy_blocked', 'superseded'])
def test_administrative_closure_of_parked_work_does_not_claim_runnable_progress(box, monkeypatch, reason):
    from database import outbox_provider_stt

    events = []
    monkeypatch.setattr(outbox_provider_stt, 'record_queue_rows', lambda queue, event, **kwargs: events.append(event))
    first = box.outbox.claim_key(ROW, enqueue(box).wake_token, 100, now=101)
    token = box.outbox.defer(first, 110, 'funding_hold', now=102)
    final = box.outbox.claim_key(ROW, token, 100, now=110)
    assert box.outbox.ack(final, reason, now=111)
    assert events == ['in', 'parked']


def test_open_sweep_keeps_running_repair_across_retry_but_not_defer(box):
    token = enqueue(box).wake_token
    row(box)['running_wake_sequence'] = 1
    assert box.outbox.sweep(now=800).rewoken == 1
    assert box.woken[-1] == token and row(box)['running_wake_sequence'] == 2
    claim = box.outbox.claim_key(ROW, token, 1800, now=801)
    assert isinstance(claim, Claim)
    assert box.outbox.claim_key(ROW, token, 1800, now=802) is Outcome.BUSY
    assert box.outbox.sweep(now=1500).rewoken == 0
    assert box.outbox.release(claim, 'dependency_warming', now=1501)
    assert box.outbox.sweep(now=1502).rewoken == 1
    assert box.woken[-1] == token and row(box)['running_wake_sequence'] == 3
    claim = box.outbox.claim_key(ROW, token, 1800, now=1503)
    assert isinstance(claim, Claim)
    deferred = box.outbox.defer(claim, 1600, 'not_due', now=1504)
    assert deferred and deferred != token
    assert box.outbox.claim_key(ROW, token, 1800, now=1600) is Outcome.STALE
    assert box.outbox.sweep(now=2200).rewoken == 1
    assert box.woken[-1] != deferred and 'running_wake_sequence' not in row(box)
