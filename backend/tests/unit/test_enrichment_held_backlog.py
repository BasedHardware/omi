"""Experiment held_backlog_summaries: paid owners' held backlog conversations skip the 72 h age gate."""

import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from google.api_core.exceptions import Aborted

from config import held_backlog as policy
from config.policy import ProjectionPolicy
from config.reliability_experiments import HELD_BACKLOG_SUMMARIES_FLAG_KEY
from database.batch_pipeline_projection import ProjectionStore
from database.outbox import Claim, Outcome
from database.outbox_firestore import ENRICHMENT_OUTBOX, FirestoreEnrichmentOutbox
from database.read_boundary import MalformedDocError
from tests.unit.fixtures.strict_firestore_transaction import (
    StrictFirestore,
    StrictFirestoreDocument,
    StrictFirestoreTransaction,
)
from tests.unit.test_batch_pipeline_projection import binding  # noqa: F401
from tests.unit.test_enrichment_route import client, rows, KEY  # noqa: F401
from tests.unit.test_sync_reprocess_coalesce import state  # noqa: F401
from utils.enrichment import age_gate, consumer, custody, held_backlog, outbox
from utils.enrichment.custody import mutate_with_privacy_fence
from utils.sync import reprocess

NOW = 1_800_000_000
DAY = 24 * 3600


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv('OMI_RELIABILITY_EXPERIMENTS', HELD_BACKLOG_SUMMARIES_FLAG_KEY)


@pytest.mark.parametrize(
    'entry,job,expected',
    [
        ({'late_capture': True, 'backlog_release': True}, {}, True),
        ({'late_capture': False, 'backlog_release': True}, {}, False),
        ({'late_capture': True, 'committed_at': 10 * DAY}, {'ready_at': 9 * DAY, 'fresh_capture': False}, True),
        ({'late_capture': True, 'committed_at': 10 * DAY}, {'ready_at': 9 * DAY}, True),
        ({'late_capture': True, 'committed_at': 10 * DAY}, {'ready_at': 9.5 * DAY, 'fresh_capture': False}, False),
        ({'late_capture': True, 'committed_at': 10 * DAY}, {'ready_at': 1 * DAY, 'fresh_capture': True}, False),
        ({'late_capture': True, 'committed_at': 10 * DAY}, {'fresh_capture': False}, False),
        ({'committed_at': 10 * DAY}, {'ready_at': 1 * DAY, 'fresh_capture': False}, False),
    ],
)
def test_held_is_a_gate_token_or_a_day_ready_behind_the_merge_head(entry, job, expected):
    assert policy.held(entry, job) is expected


def test_only_created_conversations_are_marked_never_appends():
    assert policy.created_by({'conversation_id': 'c', 'created': True}, 'c')
    assert not policy.created_by({'conversation_id': 'c', 'created': False}, 'c')
    rollover = {
        'conversation_id': 'a',
        'created': False,
        'size_rollover_outputs': [
            {'conversation_id': 'a', 'created': False},
            {'conversation_id': 'b', 'created': True},
        ],
    }
    assert not policy.created_by(rollover, 'a') and policy.created_by(rollover, 'b')


def _old_marked(rows, now, **extra):
    row = rows[0][KEY]
    row.update(first_pending_at=now - 73 * 3600, **extra)
    return row


def test_http_preflight_reaches_direct_budgeted_claim(rows, pilot, client, monkeypatch):  # noqa: F811
    now = time.time()
    held_backlog.time.time = lambda: now
    pilot.budget['expires_at'] = now + DAY
    pilot.paid_read.return_value = (_subscription('unlimited_v2', end=now + DAY), {})
    row = _old_marked(rows, now, due_at=0, **{policy.FIELD: True})
    tx = Mock()
    process = Mock(return_value=None)

    def fenced(key, operation, **kwargs):
        updated, result = operation(rows[0][key], transaction=tx)
        rows[0][key] = updated
        return result

    monkeypatch.setattr(ENRICHMENT_OUTBOX, '_client', lambda: pilot.client)
    monkeypatch.setattr(custody, 'mutate_with_privacy_fence', fenced)
    monkeypatch.setattr(consumer.EnrichmentConsumer, '_callback', lambda _: process)
    response = client.post(
        '/v2/enrichment/run', json={'kind': 'enrichment', 'key': KEY, 'task_token': row['task_token']}
    )
    assert response.status_code == 200
    tx.update.assert_called_once_with(pilot.ref, {'reserved_micro_usd': 18_900_000})
    process.assert_called_once()


def test_demand_parks_expired_marker_before_it_can_schedule_another_wake(rows, pilot, monkeypatch):  # noqa: F811
    monkeypatch.setattr('config.demand_processing.enabled', lambda *args: True)
    admit = Mock(return_value=False)
    monkeypatch.setattr('utils.conversations.demand_processing.admit', admit)
    row = _old_marked(rows, NOW, due_at=NOW + 60, **{policy.FIELD: True})
    assert ENRICHMENT_OUTBOX.claim_key(KEY, row['task_token'], 120, now=NOW) == Outcome.STALE
    assert age_gate.parked(rows[0][KEY])
    admit.assert_not_called()
    pilot.ref.get.assert_not_called()
    pilot.paid_read.assert_not_called()


@pytest.mark.parametrize('case', ['unmarked', 'experiment_off', 'coalesced', 'repaired'])
def test_every_other_old_row_still_parks(rows, on, monkeypatch, case):  # noqa: F811
    monkeypatch.setenv('ENRICHMENT_MAX_AGE_HOURS', '72')
    now = time.time()
    _old_marked(rows, now, **({} if case == 'unmarked' else {policy.FIELD: True}))
    if case == 'experiment_off':
        monkeypatch.delenv('OMI_RELIABILITY_EXPERIMENTS')
    if case == 'coalesced':
        rows[0][KEY]['version'] = 2
    if case == 'repaired':
        rows[0][KEY]['summary_repair'] = True
    assert age_gate.park_if_expired(KEY, rows[0][KEY]['task_token'], now=now)
    assert rows[0][KEY]['deferred_reason'] == age_gate.REASON


def test_demand_parks_an_expired_creation_time_too(rows, on, monkeypatch):  # noqa: F811
    monkeypatch.setenv('ENRICHMENT_MAX_AGE_HOURS', '72')
    now = time.time()
    rows[0][KEY].update(first_pending_at=now - 60, **{policy.FIELD: True})
    monkeypatch.setattr(age_gate, 'conversation_created_at', lambda *_: now - 30 * DAY)
    assert age_gate.park_if_expired(KEY, rows[0][KEY]['task_token'], now=now, allow_pilot=False) is True


def _subscription(plan, status='active', end=NOW + 3600):
    return SimpleNamespace(plan=plan, status=status, current_period_end=end)


@pytest.mark.parametrize(
    'subscription,expected',
    [
        (_subscription('unlimited_v2'), True),
        (_subscription('operator'), True),
        (_subscription('unlimited_v2', end=NOW), True),
        (_subscription('unlimited_v2', end=NOW - 1), False),
        (_subscription('unlimited_v2', end=None), False),
        (_subscription('unlimited', 'inactive', NOW + 60), True),
        (_subscription('unlimited', 'inactive', NOW - 60), False),
        (_subscription('basic'), False),
        (None, False),
    ],
)
def test_paid_is_the_commercial_plan(pilot, subscription, expected):
    pilot.paid_read.return_value = (subscription, {})
    assert _reserve(pilot) is expected


def test_preflight_has_no_pilot_reads(rows, pilot):  # noqa: F811
    row = _old_marked(rows, NOW, **{policy.FIELD: True})
    assert age_gate.expiration_patch(row, pilot.client, now=NOW) is None
    pilot.client.collection.assert_not_called()
    pilot.paid_read.assert_not_called()


def _mark(binding, monkeypatch, *, entry, receipt):  # noqa: F811
    client = StrictFirestore()
    store = ProjectionStore(Mock(client=client))
    session = Mock()
    session.job = {'priority': 0, 'ready_at': 1.0, 'fresh_capture': False}
    session.entry = entry
    session.receipt.return_value = receipt
    monkeypatch.setattr(store, 'session', lambda *a, **k: session)
    monkeypatch.setattr(store, 'run', lambda operation, **kwargs: operation(client.transaction()))
    monkeypatch.setattr(reprocess, 'owns_runtime', lambda: True)
    monkeypatch.setenv('SYNC_TASKS_QUEUE', '')
    store.mark_enrichment('segment', binding, 0, 'c', 'en', policy=ProjectionPolicy())
    return client.collection(reprocess.COLLECTION).document(reprocess.key(binding.owner_id, 'c')).get().to_dict()


RELEASED = {'late_capture': True, 'backlog_release': True}


@pytest.mark.parametrize('enabled', [False, True])
def test_projection_marks_only_a_created_held_conversation(binding, monkeypatch, enabled):  # noqa: F811
    if enabled:
        monkeypatch.setenv('OMI_RELIABILITY_EXPERIMENTS', HELD_BACKLOG_SUMMARIES_FLAG_KEY)
    created = {'state': 'persisted', 'conversation_id': 'c', 'created': True}
    row = _mark(binding, monkeypatch, entry=RELEASED, receipt=created)
    assert row.get(policy.FIELD) is (True if enabled else None)


@pytest.mark.parametrize(
    'entry,receipt',
    [
        (RELEASED, {'state': 'persisted', 'conversation_id': 'c', 'created': False}),
        ({'late_capture': False}, {'state': 'persisted', 'conversation_id': 'c', 'created': True}),
    ],
)
def test_projection_never_marks_an_append_or_a_fresh_result(binding, monkeypatch, entry, receipt):  # noqa: F811
    monkeypatch.setenv('OMI_RELIABILITY_EXPERIMENTS', HELD_BACKLOG_SUMMARIES_FLAG_KEY)
    assert policy.FIELD not in _mark(binding, monkeypatch, entry=entry, receipt=receipt)


@pytest.fixture
def pilot_budget(monkeypatch):
    monkeypatch.setattr(held_backlog, 'time', SimpleNamespace(time=lambda: NOW))
    monkeypatch.setenv('OMI_RELIABILITY_EXPERIMENTS', HELD_BACKLOG_SUMMARIES_FLAG_KEY)
    monkeypatch.setenv('ENRICHMENT_MAX_AGE_HOURS', '72')
    monkeypatch.setenv('OMI_BACKEND_RELEASE_SHA', 'a' * 40)
    return dict(
        enabled=True,
        release_sha='a' * 40,
        route='legacy_enrichment_v1',
        proof_sha256='b' * 64,
        expires_at=NOW + DAY,
        overhead_micro_usd=1_000_000,
        dispatch_micro_usd=100_000,
        reserved_micro_usd=18_800_000,
    )


@pytest.fixture
def pilot(monkeypatch, pilot_budget):
    budget = pilot_budget
    client = Mock()
    ledger = Mock()
    client.collection.side_effect = lambda key: ledger if key == held_backlog.PILOT_COLLECTION else users
    users = Mock()
    source = users.document.return_value.collection.return_value.document.return_value.get.return_value
    source.exists = True
    source.to_dict.return_value = {}
    ref = ledger.document.return_value
    ref.get.return_value.to_dict.side_effect = lambda: dict(budget)
    paid_read = Mock(return_value=(_subscription('unlimited_v2'), {}))
    monkeypatch.setattr(held_backlog.users_db, 'get_existing_user_subscription_and_fields', paid_read)
    return SimpleNamespace(client=client, budget=budget, ref=ref, source=source, paid_read=paid_read)


def _reserve(pilot, **changes):
    transaction = Mock()
    row = {'uid': 'u', 'conversation_id': 'c', policy.FIELD: True, 'version': 1, **changes}
    ok = held_backlog.reserve(row, pilot.client, transaction, now=NOW)
    if not ok:
        transaction.update.assert_not_called()
    return ok


@pytest.mark.parametrize(
    'bad',
    [
        {'enabled': False},
        {'enabled': 1},
        {'release_sha': 'c' * 40},
        {'route': 'other'},
        {'proof_sha256': None},
        {'expires_at': NOW},
        {'expires_at': float('nan')},
        {'overhead_micro_usd': 0},
        {'dispatch_micro_usd': False},
        {'dispatch_micro_usd': 0},
        {'reserved_micro_usd': -1},
        {'reserved_micro_usd': 18_900_001},
        {'reserved_micro_usd': 0.0},
    ],
)
def test_budget_rejects_unverified_or_excess_spend(pilot, bad):
    pilot.budget.update(bad)
    assert not _reserve(pilot)


def test_claim_requires_the_worker_release_even_when_other_stamps_match(pilot, monkeypatch):
    monkeypatch.setenv('GIT_SHA', pilot.budget['release_sha'])
    monkeypatch.setenv('OMI_BACKEND_RELEASE_SHA', 'a' * 7)
    assert not _reserve(pilot)
    pilot.ref.get.assert_not_called()
    monkeypatch.setenv('OMI_BACKEND_RELEASE_SHA', 'c' * 40)
    assert not _reserve(pilot)
    pilot.paid_read.assert_not_called()
    monkeypatch.setenv('OMI_BACKEND_RELEASE_SHA', pilot.budget['release_sha'])
    assert _reserve(pilot)


def test_budget_is_never_created_or_reset(pilot, monkeypatch):
    monkeypatch.delenv('OMI_BACKEND_RELEASE_SHA')
    assert not _reserve(pilot)
    monkeypatch.setenv('OMI_BACKEND_RELEASE_SHA', 'a' * 40)
    pilot.budget.clear()
    assert not _reserve(pilot)


@pytest.mark.parametrize(
    'bad',
    [
        {'recording': True},
        {'deleted': True},
        {'is_deleted': True},
        {'is_locked': True},
        {'sync_merged_into': 'another'},
        {'discarded': True},
        {'finalization_engine': 'go'},
        {'go_finalization_custody': {'epoch': 1}},
        {'structured': {'overview': 'already delivered'}},
    ],
)
def test_current_source_can_veto_reservation(pilot, bad):
    pilot.source.to_dict.return_value = bad
    assert not _reserve(pilot)


def test_rechecks_plan_marker_and_scope(pilot, monkeypatch):
    assert not _reserve(pilot, **{policy.FIELD: False})
    assert not _reserve(pilot, version=2)
    assert not _reserve(pilot, effects_only=True)
    assert not _reserve(pilot, summary_seen=True)
    assert not _reserve(pilot, summary_repair=True)
    assert not _reserve(pilot, age_gate_parked=True)
    pilot.source.exists = False
    assert not _reserve(pilot)
    pilot.source.exists = True
    pilot.paid_read.return_value = (_subscription('basic'), {})
    assert not _reserve(pilot)
    pilot.paid_read.return_value = (_subscription('unlimited_v2'), {})
    monkeypatch.delenv('OMI_RELIABILITY_EXPERIMENTS')
    assert not _reserve(pilot)


def test_lease_and_charge_share_transaction_and_retries_exhaust_lifetime_cap(
    rows, pilot_budget, monkeypatch
):  # noqa: F811
    old = _old_marked(rows, NOW, **{policy.FIELD: True})
    token = old['task_token']
    ledger = (held_backlog.PILOT_COLLECTION, held_backlog.PILOT_ID)
    obligation = (outbox.COLLECTION, KEY)
    user = ('users', 'u')
    source = (*user, 'conversations', 'c')
    plan = dict(plan='unlimited_v2', status='active', current_period_end=NOW + DAY)
    db = StrictFirestore(
        {obligation: old, ledger: pilot_budget, user: {'subscription': plan}, source: {}}, require_begun=True
    )
    store = FirestoreEnrichmentOutbox(client=db)
    get = StrictFirestoreDocument.get
    reads = []

    def read(ref, field_paths=None, *, transaction=None):
        # Only projected fields are seeded. Adapt the SDK's positional mask,
        # keeping the strict fixture's transaction ownership and ordering checks.
        assert transaction is db.transactions[-1]
        if ref.path == user:
            assert 'subscription' in field_paths
        if ref.path == source:
            assert 'structured.overview' in field_paths
        reads.append(ref.path)
        return get(ref, transaction=transaction)

    monkeypatch.setattr(StrictFirestoreDocument, 'get', read)
    monkeypatch.setattr(StrictFirestoreTransaction, 'write_results', (), raising=False)
    monkeypatch.setattr(custody, 'mutate_with_privacy_fence', mutate_with_privacy_fence)
    monkeypatch.setattr(custody, 'assert_batch_write_allowed', lambda *a, **kw: None)
    assert isinstance(store.claim_key(KEY, token, 120, now=NOW), Claim)
    assert reads == [obligation, ledger, user, source]
    assert [path for path, _ in db.transactions[-1].updates] == [ledger, obligation]
    assert db.rows[obligation]['lease_until'] > NOW
    assert db.rows[ledger]['reserved_micro_usd'] == 18_900_000
    assert store.claim_key(KEY, token, 120, now=NOW + 1) == Outcome.BUSY
    assert not db.transactions[-1].updates
    assert isinstance(store.claim_key(KEY, token, 120, now=NOW + 121), Claim)
    assert [path for path, _ in db.transactions[-1].updates] == [ledger, obligation]
    assert db.rows[ledger]['reserved_micro_usd'] == 19_000_000
    assert store.claim_key(KEY, token, 120, now=NOW + 242) == Outcome.STALE
    assert age_gate.parked(db.rows[obligation])
    assert db.rows[ledger]['reserved_micro_usd'] == 19_000_000
    assert [path for path, _ in db.transactions[-1].updates] == [obligation]


def test_alternate_route_cannot_issue_pilot_lease(rows, pilot, monkeypatch):  # noqa: F811
    monkeypatch.setattr(outbox, 'owns_runtime', lambda: False)
    row = _old_marked(rows, NOW, **{policy.FIELD: True})
    assert ENRICHMENT_OUTBOX.claim_key(KEY, row['task_token'], 120, now=NOW) == Outcome.STALE
    assert age_gate.parked(rows[0][KEY])
    pilot.ref.get.assert_not_called()


def test_append_removes_marker_before_wake(rows, on):  # noqa: F811
    _old_marked(rows, NOW, **{policy.FIELD: True})
    ENRICHMENT_OUTBOX.enqueue(KEY, 'u', {'conversation_id': 'c', 'language': 'en'}, NOW, now=NOW)
    assert not rows[0][KEY].get(policy.FIELD)


def test_malformed_plan_parks_without_debit_but_contention_aborts_claim(pilot, monkeypatch):
    monkeypatch.setattr(held_backlog, 'record_fallback', Mock())
    pilot.paid_read.side_effect = MalformedDocError(document_path='synthetic', error_types=(), error_fields=())
    assert not _reserve(pilot)
    pilot.paid_read.side_effect = Aborted('contention')
    with pytest.raises(Aborted):
        _reserve(pilot)


@pytest.mark.parametrize('deadline', ['pilot', 'subscription'])
def test_slow_final_read_past_expiry_neither_debits_nor_leases(rows, pilot, monkeypatch, deadline):  # noqa: F811
    if deadline == 'pilot':
        pilot.budget['expires_at'] = NOW + 1
    else:
        pilot.paid_read.return_value = (_subscription('unlimited_v2', end=NOW + 1), {})
    row = _old_marked(rows, NOW, **{policy.FIELD: True})
    tx = Mock()
    store = FirestoreEnrichmentOutbox(client=pilot.client)

    def slow_read():
        held_backlog.time.time = lambda: NOW + 2
        return {}

    def fenced(key, operation, **kwargs):
        updated, result = operation(rows[0][key], transaction=tx)
        rows[0][key] = updated
        return result

    pilot.source.to_dict.side_effect = slow_read
    monkeypatch.setattr(custody, 'mutate_with_privacy_fence', fenced)
    assert store.claim_key(KEY, row['task_token'], 120, now=NOW) == Outcome.STALE
    pilot.source.to_dict.assert_called_once()
    assert age_gate.parked(rows[0][KEY])
    assert rows[0][KEY]['lease_until'] == 0 and rows[0][KEY]['owner'] is None
    tx.update.assert_not_called()
