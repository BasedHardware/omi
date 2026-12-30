"""Experiment held_backlog_summaries: one charged, bounded, summary-only first summary for new held conversations."""

import contextvars
import random
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from google.api_core.exceptions import Aborted

from config import held_backlog as policy
from config.policy import ProjectionPolicy
from config.rate_card import get_rate_card
from config.reliability_experiments import HELD_BACKLOG_SUMMARIES_FLAG_KEY
from database.batch_pipeline_projection import ProjectionStore
from database.outbox import Claim, Outcome
from database.outbox_firestore import ENRICHMENT_OUTBOX, FirestoreEnrichmentOutbox, _claim
from database.read_boundary import MalformedDocError
from tests.unit.fixtures.strict_firestore_transaction import (
    StrictFirestore,
    StrictFirestoreDocument,
    StrictFirestoreTransaction,
)
from tests.unit.test_batch_pipeline_projection import binding  # noqa: F401
from tests.unit.test_enrichment_route import client, rows, KEY  # noqa: F401
from tests.unit.test_sync_reprocess_coalesce import state  # noqa: F401
from utils.conversations import media_disclosure
from utils.conversations.processing_trigger import (
    PROCESSING_MODES,
    ProcessingTrigger,
    RelevancePolicy,
    held_summary_active,
    held_summary_authorized,
    reprocess_trigger,
)
from utils.enrichment import age_gate, callback, consumer, custody, held_backlog, outbox
from utils.enrichment.custody import mutate_with_privacy_fence
from utils.llm.model_config import get_model_config
from utils.sync import reprocess

NOW = 1_800_000_000
DAY = 24 * 3600
PRICE = policy.ATTEMPT_MICRO_USD
USER = ('users', 'u')
SOURCE = (*USER, 'conversations', 'c')
CAMPAIGN = (held_backlog.COLLECTION, held_backlog.CAMPAIGN_ID)
SHARD = (held_backlog.COLLECTION, held_backlog.SHARDS[0])
PLAN = dict(plan='unlimited_v2', status='active', current_period_end=NOW + DAY)


def _at(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc)


def _source(now=NOW, **changes):
    return {
        'status': 'completed',
        'started_at': _at(now - 8 * DAY),
        'finished_at': _at(now - 8 * DAY + 600),
        'sync_content_revision': 3,
        **changes,
    }


def _campaign(ceiling=20_000_000, overhead=1_000_000, debited=0, enabled=True):
    return dict(enabled=enabled, ceiling_micro_usd=ceiling, overhead_micro_usd=overhead, debited_micro_usd=debited)


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv('OMI_RELIABILITY_EXPERIMENTS', HELD_BACKLOG_SUMMARIES_FLAG_KEY)


@pytest.fixture
def held(monkeypatch, on):
    """Production field masks on the strict double: it seeds only projected fields, so ignore the mask."""
    monkeypatch.setenv('ENRICHMENT_MAX_AGE_HOURS', '72')
    monkeypatch.setattr(held_backlog, 'time', SimpleNamespace(time=lambda: NOW))
    get = StrictFirestoreDocument.get
    masks = {}

    def read(ref, field_paths=None, *, transaction=None, **_kwargs):
        if field_paths is not None and not isinstance(field_paths, list):
            field_paths, transaction = None, field_paths
        masks[ref.path] = field_paths
        return get(ref, transaction=transaction)

    monkeypatch.setattr(StrictFirestoreDocument, 'get', read)
    monkeypatch.setattr(StrictFirestoreTransaction, 'write_results', (), raising=False)
    return masks


def _db(source=None, campaign=None, user=None, extra=None):
    rows = {USER: user or {'subscription': PLAN}, SOURCE: _source() if source is None else source, **(extra or {})}
    if campaign is not False:
        rows[CAMPAIGN] = campaign or _campaign()
    return StrictFirestore(rows)


def _reserve(db, pick=lambda _: 0, **changes):
    transaction = db.transaction()
    row = {'uid': 'u', 'conversation_id': 'c', policy.FIELD: True, 'version': 1, **changes}
    return held_backlog.reserve(row, db, transaction, now=NOW, pick=pick)


def _writes(db):
    return [path for transaction in db.transactions for path, _ in transaction.sets + transaction.updates]


# --- provenance ---------------------------------------------------------------------------------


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


def _old_marked(rows, now, **extra):
    row = rows[0][KEY]
    row.update(first_pending_at=now - 73 * 3600, **extra)
    return row


def test_append_removes_marker_before_wake(rows, on):  # noqa: F811
    _old_marked(rows, NOW, **{policy.FIELD: True})
    ENRICHMENT_OUTBOX.enqueue(KEY, 'u', {'conversation_id': 'c', 'language': 'en'}, NOW, now=NOW)
    assert not rows[0][KEY].get(policy.FIELD)


# --- every other row keeps the age gate ---------------------------------------------------------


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


def test_preflight_makes_no_credit_or_plan_read(rows, on):  # noqa: F811
    client = Mock()
    row = _old_marked(rows, NOW, **{policy.FIELD: True})
    assert age_gate.expiration_patch(row, client, now=NOW) is None
    client.collection.assert_not_called()


def test_demand_parks_expired_marker_before_it_can_schedule_another_wake(rows, held, monkeypatch):  # noqa: F811
    admit = Mock(return_value=False)
    # Imports the module, which must bind the real ``enabled``: under the next patch it would keep the stub for good.
    monkeypatch.setattr('utils.conversations.demand_processing.admit', admit)
    monkeypatch.setattr('config.demand_processing.enabled', lambda *args: True)
    reserve = Mock(side_effect=AssertionError('demand must not charge'))
    monkeypatch.setattr(held_backlog, 'reserve', reserve)
    row = _old_marked(rows, NOW, due_at=NOW + 60, **{policy.FIELD: True})
    assert ENRICHMENT_OUTBOX.claim_key(KEY, row['task_token'], 120, now=NOW) == Outcome.STALE
    assert age_gate.parked(rows[0][KEY])
    admit.assert_not_called()


def test_alternate_route_cannot_issue_a_held_lease(rows, held, monkeypatch):  # noqa: F811
    monkeypatch.setattr(outbox, 'owns_runtime', lambda: False)
    monkeypatch.setattr(held_backlog, 'reserve', Mock(side_effect=AssertionError('no transaction, no charge')))
    row = _old_marked(rows, NOW, **{policy.FIELD: True})
    assert ENRICHMENT_OUTBOX.claim_key(KEY, row['task_token'], 120, now=NOW) == Outcome.STALE
    assert age_gate.parked(rows[0][KEY])


# --- admission: plan, source, attempts ----------------------------------------------------------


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
def test_paid_is_the_commercial_plan(held, monkeypatch, subscription, expected):
    read = Mock(return_value=(subscription, {}))
    monkeypatch.setattr(held_backlog.users_db, 'get_existing_user_subscription_and_fields', read)
    db = _db()
    assert isinstance(_reserve(db), held_backlog.Grant) is expected
    assert read.call_args.args[1] == ('byok',)
    if not expected:
        assert not _writes(db)


def test_a_byok_owner_is_never_charged(held, monkeypatch):
    byok = {'active': True, 'last_seen_at': datetime.now(timezone.utc)}
    db = _db(user={'subscription': PLAN, 'byok': byok})
    assert _reserve(db) == 'byok'
    assert not _writes(db)


@pytest.mark.parametrize(
    'bad,reason',
    [
        ({'structured': {'overview': 'already delivered'}}, 'duplicate'),
        ({'summary_completed_at': NOW}, 'duplicate'),
        ({'summary_output_present': True}, 'duplicate'),
        ({'recording': True}, 'source'),
        ({'v3_derived': True}, 'source'),
        ({'deleted': True}, 'source'),
        ({'is_deleted': True}, 'source'),
        ({'is_locked': True}, 'source'),
        ({'discarded': True}, 'source'),
        ({'deferred': True}, 'source'),
        ({'client_processing': {'state': 'local'}}, 'source'),
        ({'processing_state': 'local_pending'}, 'source'),
        ({'data_protection_level': 'e2ee'}, 'source'),
        ({'user_title': 'Mine'}, 'source'),
        ({'user_overview': ''}, 'source'),
        ({'summary_blocked_reason': 'empty_output_exhausted'}, 'source'),
        ({'summary_blocked_reason': 'blocked_byok'}, 'source'),
        ({'finalization_status': 'leased'}, 'source'),
        ({'idle_backlog': {'mode': 'title_emoji'}}, 'source'),
        ({'smart_merge': {'role': 'survivor'}}, 'source'),
        ({'sync_merged_into': 'another'}, 'source'),
        ({'status': 'in_progress'}, 'source'),
        ({'sync_live_target': 'live', 'status': 'processing', 'finalization_job_id': 'j'}, 'source'),
        ({'sync_bridge_pending': {'target': 'live'}}, 'source'),
        ({'finalization_engine': 'go'}, 'source'),
        ({'go_finalization_custody': {'epoch': 1}}, 'source'),
        ({'finished_at': _at(NOW - 8 * DAY + policy.MAX_DURATION_SECONDS + 1)}, 'too_long'),
        ({'finished_at': None}, 'too_long'),
    ],
)
def test_current_source_can_veto_the_charge(held, bad, reason):
    db = _db(source=_source(**bad))
    assert _reserve(db) == reason
    assert not _writes(db)


def test_historical_stand_in_cannot_consume_a_paid_attempt(held):
    stand_in = {'title': 'Afternoon conversation', 'title_provenance': 'historical_minimum'}
    source = _source(
        processing_tier='historical',
        terminal_no_derived_effects=True,
        summary_blocked_reason='historical_on_open',
        structured=stand_in,
    )
    assert 'processing_tier' in held_backlog.SOURCE_FIELDS
    db = _db(source=source)
    assert _reserve(db) == 'source'
    assert not _writes(db)


def test_a_missing_source_admits_nothing(held):
    db = _db()
    del db.rows[SOURCE]
    assert _reserve(db) == 'source'


def test_rechecks_marker_scope_and_experiment(held, monkeypatch):
    db = _db()
    assert _reserve(db, **{policy.FIELD: False}) is None
    assert _reserve(db, version=2) is None
    assert _reserve(db, effects_only=True) is None
    assert _reserve(db, summary_seen=True) is None
    assert _reserve(db, summary_repair=True) is None
    assert _reserve(db, age_gate_parked=True) is None
    monkeypatch.delenv('OMI_RELIABILITY_EXPERIMENTS')
    assert _reserve(db) is None
    assert not _writes(db)


@pytest.mark.parametrize(
    'charges,admitted',
    [
        (None, True),
        ({'revision': 3, 'count': 1}, True),
        ({'revision': 3, 'count': 2}, False),
        ({'revision': 3, 'count': 'two'}, False),
        ({'revision': 2, 'count': 2}, True),
    ],
)
def test_at_most_two_charges_per_conversation_revision(held, charges, admitted):
    db = _db()
    result = _reserve(db, **({held_backlog.CHARGES_FIELD: charges} if charges else {}))
    assert isinstance(result, held_backlog.Grant) is admitted
    if not admitted:
        assert result == 'attempts' and not _writes(db)


def test_malformed_plan_parks_without_a_charge_but_contention_aborts_the_claim(held, monkeypatch):
    monkeypatch.setattr(held_backlog, 'record_fallback', Mock())
    read = Mock(side_effect=MalformedDocError(document_path='synthetic', error_types=(), error_fields=()))
    monkeypatch.setattr(held_backlog.users_db, 'get_existing_user_subscription_and_fields', read)
    db = _db()
    assert _reserve(db) == 'plan'
    read.side_effect = Aborted('contention')
    with pytest.raises(Aborted):
        _reserve(db)
    assert not _writes(db)


def test_a_slow_final_read_past_the_paid_period_neither_charges_nor_leases(held, monkeypatch):
    db = _db(user={'subscription': {**PLAN, 'current_period_end': NOW + 1}})
    clock = iter([NOW + 2])
    monkeypatch.setattr(held_backlog, 'time', SimpleNamespace(time=lambda: next(clock)))
    assert _reserve(db) == 'plan'
    assert not _writes(db)


def test_an_unpriced_route_admits_nothing(held, monkeypatch):
    monkeypatch.setattr(held_backlog, 'get_model_config', lambda feature: ('another-model', 'openai'))
    db = _db()
    assert _reserve(db) == 'unpriced'
    assert not db.transactions[-1].sets and USER not in held


# --- prepaid credit -----------------------------------------------------------------------------


def test_the_first_charge_moves_one_block_and_later_charges_touch_only_the_shard(held):
    db = _db()
    grant = _reserve(db)
    assert grant == held_backlog.Grant(price_micro_usd=PRICE, revision=3, attempt=1)
    assert db.rows[CAMPAIGN]['debited_micro_usd'] == held_backlog.BLOCK_ATTEMPTS * PRICE
    assert db.rows[SHARD] == {'remaining_micro_usd': (held_backlog.BLOCK_ATTEMPTS - 1) * PRICE}
    assert isinstance(_reserve(db), held_backlog.Grant)
    last = db.transactions[-1]
    assert [path for path, _ in last.sets] == [SHARD] and not last.updates
    assert db.rows[SHARD]['remaining_micro_usd'] == (held_backlog.BLOCK_ATTEMPTS - 2) * PRICE


@pytest.mark.parametrize(
    'campaign',
    [
        False,
        _campaign(enabled=False),
        {**_campaign(), 'enabled': 1},
        {**_campaign(), 'release_sha': 'a' * 40},
        {key: value for key, value in _campaign().items() if key != 'overhead_micro_usd'},
        _campaign(debited=-1),
        _campaign(ceiling=20.0),
        _campaign(overhead=True),
        _campaign(ceiling=1_000_000, overhead=900_000, debited=200_000),
    ],
)
def test_a_missing_or_malformed_campaign_admits_nothing(held, campaign):
    db = _db(campaign=campaign)
    assert _reserve(db) == 'unconfigured'
    assert not _writes(db)


def test_a_corrupt_shard_admits_nothing(held):
    db = _db(extra={SHARD: {'remaining_micro_usd': 1, 'extra': 1}})
    assert _reserve(db) == 'corrupt'
    db = _db(extra={SHARD: {'remaining_micro_usd': PRICE}})  # More credit than the campaign ever debited.
    assert _reserve(db) == 'corrupt'
    assert not _writes(db)


def test_the_ceiling_is_lifetime_and_includes_overhead(held):
    overhead = 1_000_000
    db = _db(campaign=_campaign(ceiling=overhead + 3 * PRICE + PRICE // 2, overhead=overhead))
    results = [_reserve(db) for _ in range(5)]
    assert [isinstance(result, held_backlog.Grant) for result in results] == [True, True, True, False, False]
    assert results[-1] == 'exhausted'
    assert db.rows[CAMPAIGN]['debited_micro_usd'] == 3 * PRICE + PRICE // 2
    assert db.rows[SHARD]['remaining_micro_usd'] == PRICE // 2  # Never refunded, never overspent.


def test_the_approved_twenty_dollar_campaign_is_one_exact_shard(held):
    db = _db(campaign=_campaign(ceiling=20_000_000, overhead=1_000_000))
    picks = []
    grants = 0
    while isinstance(_reserve(db, pick=lambda n: picks.append(n) or 0), held_backlog.Grant):  # noqa: B023
        grants += 1
    assert set(picks) == {1}
    assert grants == (20_000_000 - 1_000_000) // PRICE
    assert db.rows[CAMPAIGN]['debited_micro_usd'] <= 19_000_000


def test_concurrent_deliveries_spread_over_shards_and_preserve_the_ceiling(held):
    overhead, attempts = 1_000_000, 2_000
    ceiling = overhead + attempts * PRICE
    db = _db(campaign=_campaign(ceiling=ceiling, overhead=overhead))
    chooser = random.Random(7)
    results = [_reserve(db, pick=chooser.randrange) for _ in range(attempts + 400)]
    grants = sum(isinstance(result, held_backlog.Grant) for result in results)
    debited = db.rows[CAMPAIGN]['debited_micro_usd']
    stranded = sum(
        db.rows.get((held_backlog.COLLECTION, shard), {}).get('remaining_micro_usd', 0) for shard in held_backlog.SHARDS
    )
    assert debited <= ceiling - overhead
    assert grants * PRICE + stranded == debited  # Every debited micro-dollar is a charge or prepaid credit.
    assert grants >= attempts - len(held_backlog.SHARDS) * held_backlog.BLOCK_ATTEMPTS
    campaign_writes = sum(
        1 for transaction in db.transactions if any(path == CAMPAIGN for path, _ in transaction.updates)
    )
    assert (
        campaign_writes * held_backlog.BLOCK_ATTEMPTS <= grants + len(held_backlog.SHARDS) * held_backlog.BLOCK_ATTEMPTS
    )
    assert campaign_writes < grants / 4  # The campaign document is not a per-attempt hot spot.


def test_a_rotated_release_sha_does_not_pause_spending(held, monkeypatch):
    db = _db()
    monkeypatch.setenv('OMI_BACKEND_RELEASE_SHA', 'a' * 40)
    assert isinstance(_reserve(db), held_backlog.Grant)
    monkeypatch.setenv('OMI_BACKEND_RELEASE_SHA', 'b' * 40)
    assert isinstance(_reserve(db), held_backlog.Grant)
    monkeypatch.delenv('OMI_BACKEND_RELEASE_SHA')
    assert isinstance(_reserve(db), held_backlog.Grant)


def test_the_attempt_price_covers_the_bounded_worst_case_at_list_rates():
    """The relevance check and the notes call, each retried once by the gateway, at the bounds, plus 20%."""
    assert get_model_config('conv_structure') == policy.PRICED_ROUTE
    assert get_model_config('conv_discard') == policy.PRICED_ROUTE
    model, provider = policy.PRICED_ROUTE
    card = get_rate_card()['models'][f'{provider}:{model}']
    prompt_tokens = policy.MAX_TRANSCRIPT_CHARS + 16_000  # One token per character, plus instructions and packet.
    assert prompt_tokens < card['long_context_threshold_tokens']

    def dispatch(output_tokens):
        cost = (
            prompt_tokens * card['input_micro_usd_per_million'] + output_tokens * card['output_micro_usd_per_million']
        )
        return cost / 1_000_000

    worst = 2 * dispatch(policy.MAX_DISCARD_OUTPUT_TOKENS) + 2 * dispatch(policy.MAX_OUTPUT_TOKENS)
    assert 1.2 * worst <= policy.ATTEMPT_MICRO_USD


def test_the_relevance_check_is_one_capped_dispatch(monkeypatch):
    from langchain_core.runnables import RunnableLambda

    from utils.llm import conversation_processing as notes

    calls = []

    def dispatched(_prompt):
        calls.append('dispatch')
        raise RuntimeError('synthetic provider')

    class Model:
        def bind(self, **kwargs):
            calls.append(('bind', kwargs))
            return RunnableLambda(dispatched)

    monkeypatch.setattr(notes, 'get_llm', lambda feature, **kwargs: calls.append((feature, kwargs)) or Model())
    with held_summary_authorized():
        # Below the keep word count, so the model decides; a provider error keeps the conversation.
        assert notes.should_discard_conversation('We planned the garden beds today.', [], 600.0) is False
    assert calls[-1] == 'dispatch'
    assert calls[:2] == [
        ('conv_discard', {'max_retries': 0}),
        ('bind', {'max_tokens': policy.MAX_DISCARD_OUTPUT_TOKENS}),
    ]


# --- the claim is the only authority ------------------------------------------------------------


def _claim_db(rows, now=NOW, begun=True):  # noqa: F811
    old = _old_marked(rows, now, **{policy.FIELD: True})
    user = {'subscription': {**PLAN, 'current_period_end': int(now) + DAY}}
    db = _db(source=_source(now), user=user, extra={(outbox.COLLECTION, KEY): old})
    db._require_begun = begun
    return db, old['task_token']


def _paths(transaction):
    return {path for path, _ in transaction.sets + transaction.updates}


def test_lease_and_charge_commit_together_and_a_revision_buys_two_attempts(rows, held, monkeypatch):  # noqa: F811
    db, token = _claim_db(rows)
    obligation = (outbox.COLLECTION, KEY)
    store = FirestoreEnrichmentOutbox(client=db)
    monkeypatch.setattr(custody, 'mutate_with_privacy_fence', mutate_with_privacy_fence)
    monkeypatch.setattr(custody, 'assert_batch_write_allowed', lambda *a, **kw: None)
    record = Mock()
    monkeypatch.setattr(held_backlog, 'record', record)

    first = store.claim_key(KEY, token, 120, now=NOW)
    assert isinstance(first, Claim) and first.held_summary == held_backlog.Grant(PRICE, 3, 1)
    assert held[SOURCE] == list(held_backlog.SOURCE_FIELDS)
    assert _paths(db.transactions[-1]) == {CAMPAIGN, SHARD, obligation}
    assert db.rows[obligation]['lease_until'] > NOW
    assert db.rows[obligation][held_backlog.CHARGES_FIELD]['count'] == 1
    assert db.rows[obligation][held_backlog.CHARGES_FIELD]['price_micro_usd'] == PRICE

    assert store.claim_key(KEY, token, 120, now=NOW + 1) == Outcome.BUSY  # A duplicate wake under the lease.
    assert not _writes_of(db.transactions[-1])

    second = store.claim_key(KEY, token, 120, now=NOW + 121)  # The lease lapsed: a timeout is not refunded.
    assert isinstance(second, Claim) and second.held_summary.attempt == 2
    assert db.rows[SHARD]['remaining_micro_usd'] == (held_backlog.BLOCK_ATTEMPTS - 2) * PRICE

    assert store.claim_key(KEY, token, 120, now=NOW + 242) == Outcome.STALE
    assert age_gate.parked(db.rows[obligation])
    assert _paths(db.transactions[-1]) == {obligation}
    assert db.rows[SHARD]['remaining_micro_usd'] == (held_backlog.BLOCK_ATTEMPTS - 2) * PRICE
    outcomes = [call.args for call in record.call_args_list]
    assert outcomes == [('eligible',), ('admitted',)] * 2 + [('eligible',), ('denied', 'attempts')]


def _writes_of(transaction):
    return transaction.sets + transaction.updates


def test_a_duplicate_wake_after_the_summary_landed_spends_nothing(rows, held, monkeypatch):  # noqa: F811
    db, token = _claim_db(rows)
    db.rows[SOURCE]['structured'] = {'overview': 'The held summary', 'sections': []}
    monkeypatch.setattr(custody, 'mutate_with_privacy_fence', mutate_with_privacy_fence)
    monkeypatch.setattr(custody, 'assert_batch_write_allowed', lambda *a, **kw: None)
    record = Mock()
    monkeypatch.setattr(held_backlog, 'record', record)
    store = FirestoreEnrichmentOutbox(client=db)
    assert store.claim_key(KEY, token, 120, now=NOW) == Outcome.STALE
    assert age_gate.parked(db.rows[(outbox.COLLECTION, KEY)])
    assert db.rows[CAMPAIGN]['debited_micro_usd'] == 0 and SHARD not in db.rows
    assert record.call_args.args == ('duplicate',)


def test_a_retried_transaction_never_leaks_an_earlier_attempts_grant(rows, held, monkeypatch):  # noqa: F811
    row = _old_marked(rows, NOW, **{policy.FIELD: True})
    decisions = iter([held_backlog.Grant(PRICE, 3, 1), 'exhausted'])
    monkeypatch.setattr(held_backlog, 'reserve', lambda *a, **kw: next(decisions))
    record = Mock()
    monkeypatch.setattr(held_backlog, 'record', record)

    def fenced(key, operation, **kwargs):
        operation(dict(rows[0][key]), transaction=Mock())  # Aborted at commit: its staged writes are dropped.
        updated, result = operation(dict(rows[0][key]), transaction=Mock())
        rows[0][key] = updated
        return result

    monkeypatch.setattr(custody, 'mutate_with_privacy_fence', fenced)
    store = FirestoreEnrichmentOutbox(client=Mock())
    assert store.claim_key(KEY, row['task_token'], 120, now=NOW) == Outcome.STALE
    assert age_gate.parked(rows[0][KEY]) and not rows[0][KEY].get('owner')
    assert [call.args for call in record.call_args_list] == [('eligible',), ('denied', 'exhausted')]


def test_http_preflight_reaches_the_charged_summary_only_attempt(rows, held, client, monkeypatch):  # noqa: F811
    now = time.time()
    monkeypatch.setattr(held_backlog, 'time', SimpleNamespace(time=lambda: now))
    db, token = _claim_db(rows, now, begun=False)
    seen = []

    def process(uid, conversation_id, language):
        seen.append((held_summary_active(), reprocess_trigger()))

    def fenced(key, operation, **kwargs):
        transaction = db.transaction()
        updated, result = operation(rows[0][key], transaction=transaction)
        rows[0][key] = updated
        return result

    monkeypatch.setattr(ENRICHMENT_OUTBOX, '_client', lambda: db)
    monkeypatch.setattr(custody, 'mutate_with_privacy_fence', fenced)
    monkeypatch.setattr(consumer.EnrichmentConsumer, '_callback', lambda _: process)
    response = client.post('/v2/enrichment/run', json={'kind': 'enrichment', 'key': KEY, 'task_token': token})
    assert response.status_code == 200
    assert seen == [(True, ProcessingTrigger.HELD_BACKLOG_SUMMARY)]
    assert db.rows[CAMPAIGN]['debited_micro_usd'] == held_backlog.BLOCK_ATTEMPTS * PRICE
    assert not held_summary_active()


def test_a_marker_without_a_committed_charge_runs_ordinary_processing(rows, on):  # noqa: F811
    rows[0][KEY][policy.FIELD] = True  # A young marked row: the age gate never asked for a charge.
    seen = []
    claim = ENRICHMENT_OUTBOX.claim_key(KEY, rows[0][KEY]['task_token'], 120, now=10_000)
    assert isinstance(claim, Claim) and getattr(claim, 'held_summary', None) is None
    result = consumer.EnrichmentConsumer(
        ENRICHMENT_OUTBOX, process=lambda *a: seen.append((held_summary_active(), reprocess_trigger()))
    ).process(claim, lambda: True)
    assert result.outcome == Outcome.DONE
    assert seen == [(False, ProcessingTrigger.SYNC_UPDATE)]


# --- the charged attempt ------------------------------------------------------------------------


def _granted_claim(**payload):
    row = {
        'owner': 'a' * 32,
        'task_token': 'b' * 32,
        'claim_attempts': 1,
        'lease_until': NOW + 120,
        'uid': 'u',
        'conversation_id': 'c',
        'language': 'en',
        'version': 1,
        'first_pending_at': NOW - 8 * DAY,
        **payload,
    }
    return _claim(row, KEY, (Mock(), _at(NOW)), held_summary=held_backlog.Grant(PRICE, 3, 1))


def _consumer(process, outbox_=None):
    return consumer.EnrichmentConsumer(outbox_ or Mock(record_summary=Mock(return_value=True)), process=process)


def test_a_charged_attempt_runs_once_summary_only_and_counts_usage(monkeypatch):
    seen, features, record = [], [], Mock()
    monkeypatch.setattr(held_backlog, 'record', record)

    class Usage:
        def __init__(self, uid, feature):
            features.append(feature)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr('utils.llm.usage_tracker.track_usage', Usage)

    def process(uid, conversation_id, language):
        seen.append((held_summary_active(), reprocess_trigger()))
        return SimpleNamespace(structured={'overview': 'One bounded summary'}, discarded=False)

    result = _consumer(process).process(_granted_claim(), lambda: True)
    assert result.outcome == Outcome.DONE
    assert seen == [(True, ProcessingTrigger.HELD_BACKLOG_SUMMARY)]
    assert features == ['held_backlog_summary']
    record.assert_called_once_with('persisted')


def test_an_over_bound_transcript_defers_before_any_model_call(monkeypatch):
    record = Mock()
    monkeypatch.setattr(held_backlog, 'record', record)
    process = Mock(side_effect=policy.OverBound('long'))
    result = _consumer(process).process(_granted_claim(), lambda: True)
    assert (result.outcome, result.defer_cause) == (Outcome.DEFERRED, 'held_summary_over_bound')
    record.assert_called_once_with('denied', 'too_long')


def test_a_provider_timeout_after_dispatch_retries_on_a_new_charge(monkeypatch):
    record = Mock()
    monkeypatch.setattr(held_backlog, 'record', record)
    process = Mock(side_effect=httpx.ReadTimeout('provider kept the request'))
    result = _consumer(process).process(_granted_claim(), lambda: True)
    assert result.outcome == Outcome.RETRY  # The lease is released; the next claim must charge again.
    record.assert_called_once_with('failed')


def test_a_lost_lease_never_settles_the_attempt(monkeypatch):
    monkeypatch.setattr(consumer.EnrichmentConsumer, 'heartbeat_seconds', 0.01)
    monkeypatch.setattr(held_backlog, 'record', Mock())
    lost = threading.Event()

    def heartbeat():
        lost.set()
        return False

    def process(uid, conversation_id, language):
        assert lost.wait(2)
        time.sleep(0.05)
        return SimpleNamespace(structured={'overview': 'late'}, discarded=False)

    outbox_ = Mock()
    result = _consumer(process, outbox_).process(_granted_claim(), heartbeat)
    assert result.outcome == Outcome.STALE
    outbox_.record_summary.assert_not_called()


def test_the_real_callback_takes_the_summary_only_trigger_and_sends_no_webhook(monkeypatch):
    data = {'id': 'c', 'sync_content_revision': 3}
    monkeypatch.setattr(callback.conversations_db, 'get_conversation', lambda *a, **_kwargs: data)
    monkeypatch.setattr(callback, 'repair_fenced', lambda _: False)
    conversation = SimpleNamespace(discarded=True, source='omi', client_platform='mobile')
    monkeypatch.setattr(callback, 'deserialize_conversation', lambda _: conversation)
    processed = SimpleNamespace(discarded=False)
    process = Mock(return_value=processed)
    monkeypatch.setattr(callback, 'process_conversation', process)
    monkeypatch.setattr(media_disclosure.copies, 'evidence', lambda *a, **kw: {})
    monkeypatch.setattr(
        callback, 'submit_with_context', lambda _executor, fn, *args: contextvars.copy_context().run(fn, *args)
    )
    webhook = Mock(side_effect=AssertionError('a held summary announces nothing'))
    monkeypatch.setattr('utils.webhooks.conversation_created_webhook', webhook)
    monkeypatch.setattr(callback, 'record_client_journey_accepted', lambda *a: None)
    monkeypatch.setattr(callback, 'record_client_journey_terminal', lambda *a: None)
    token = callback.PROCESS_CONTEXT.set(None)
    try:
        with held_summary_authorized():
            assert callback.enrich_conversation('u', 'c', 'en') is processed
    finally:
        callback.PROCESS_CONTEXT.reset(token)
    assert process.call_args.kwargs['trigger'] is ProcessingTrigger.HELD_BACKLOG_SUMMARY
    webhook.assert_not_called()


def test_the_trigger_assesses_relevance_and_takes_the_summary_only_seam():
    mode = PROCESSING_MODES[ProcessingTrigger.HELD_BACKLOG_SUMMARY]
    assert (mode.run_now, mode.reprocess, mode.relevance) == (True, True, RelevancePolicy.ASSESS)
    from utils.conversation_relevance_labels import DECISION_TRIGGERS

    assert ProcessingTrigger.HELD_BACKLOG_SUMMARY.value in DECISION_TRIGGERS  # Attributable, valid when stored.
    assert reprocess_trigger() is ProcessingTrigger.SYNC_UPDATE
    with held_summary_authorized():
        assert reprocess_trigger() is ProcessingTrigger.HELD_BACKLOG_SUMMARY
        assert reprocess_trigger(user_selected=True) is ProcessingTrigger.BACKLOG_CHOICE
        assert reprocess_trigger(first_week_forced=True) is ProcessingTrigger.FIRST_WEEK_FORCED_CLOSE


def test_the_notes_dispatch_is_one_bounded_one_shot_call(monkeypatch):
    from utils.llm import conversation_processing as notes
    from utils.llm.conversation_prompt_context import ConversationPromptPrefix

    monkeypatch.setenv('OMI_SHAPED_AGENT_MODE', 'on')
    monkeypatch.setenv('NOTES_TIER_ESCALATION_ENABLED', 'true')
    bounds, calls = [], []

    @asynccontextmanager
    async def isolated(model, **kwargs):
        bounds.append(kwargs)
        yield model

    class Dispatched(Exception):
        pass

    class Model:
        async def ainvoke(self, messages):
            calls.append(1)
            raise Dispatched

    monkeypatch.setattr(notes, 'isolated_notes_model', isolated)
    monkeypatch.setattr(notes, 'get_llm', lambda *a, **kw: Model())
    monkeypatch.setattr(notes, 'agentic_notes_payload', Mock(side_effect=AssertionError('no agentic expansion')))
    monkeypatch.setattr(
        notes, 'invoke_notes_model_with_route_fallback', Mock(side_effect=AssertionError('no route fallback'))
    )
    monkeypatch.setattr(notes, 'bind_notes_effort', Mock(side_effect=AssertionError('no escalation')))
    prefix = ConversationPromptPrefix(
        conversation_id='c', context='unused', shaped_context=' '.join(['word'] * 6000), has_usable_content=True
    )
    kwargs = dict(
        started_at=_at(NOW), language_code='en', output_language_code='en', tz='UTC', task_intelligence_capture=False
    )
    with held_summary_authorized(), pytest.raises(Dispatched):
        notes.get_conversation_notes(prefix, screen_frame_count=9, **kwargs)
    assert calls == [1]
    assert bounds == [{'max_output_tokens': policy.MAX_OUTPUT_TOKENS}]


def test_the_bounded_transport_caps_output_and_disables_sdk_retries():
    import asyncio

    from langchain_openai import ChatOpenAI

    from utils.llm.gateway_client import GatewayContextChatOpenAI
    from utils.llm.shaped_notes_transport import isolated_notes_model

    async def copy(model):
        async with isolated_notes_model(model, max_output_tokens=policy.MAX_OUTPUT_TOKENS) as isolated:
            return isolated

    gateway = GatewayContextChatOpenAI(model='gpt-6-luna', api_key='synthetic', base_url='http://gateway.invalid/v1')
    bounded = asyncio.run(copy(gateway))
    assert bounded.max_tokens == policy.MAX_OUTPUT_TOKENS
    assert bounded.root_async_client.max_retries == 0
    direct = ChatOpenAI(model='gpt-6-luna', api_key='synthetic', base_url='http://direct.invalid/v1')
    with pytest.raises(RuntimeError, match='managed gateway'):
        asyncio.run(copy(direct))


def test_nested_track_usage_preserves_held_backlog_summary_feature():
    from utils.llm.usage_tracker import Features, get_current_context, track_usage

    with track_usage('u1', Features.HELD_BACKLOG_SUMMARY):
        with track_usage('u1', Features.CONVERSATION_DISCARD):
            ctx = get_current_context()
            assert ctx is not None and ctx.feature == Features.HELD_BACKLOG_SUMMARY
        with track_usage('u1', Features.CONVERSATION_STRUCTURE):
            ctx = get_current_context()
            assert ctx is not None and ctx.feature == Features.HELD_BACKLOG_SUMMARY
        with track_usage('u2', Features.CONVERSATION_STRUCTURE):
            ctx = get_current_context()
            assert ctx is not None and ctx.feature == Features.CONVERSATION_STRUCTURE
