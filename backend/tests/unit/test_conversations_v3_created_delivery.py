"""Conversation-created delivery for v3-derived rows: armed once, delivered once, never for hidden work."""

from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import yaml

from database import conversations_v3 as store, conversations_v3_leases as leases
from database import conversations_v3_processing as writers
from utils.app_integrations import ExternalIntegrationFanoutError
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.conversations.v3 import created, delivery_origin, outline, planner, policy, processing, service
from utils.conversations.v3.finish_stamp import FINALIZATION_FINISH_OBSERVED_AT, FINALIZATION_JOB_PATH
from utils.conversations.v3.live import FINISH_RECORDING_FIELD, FINISH_STAMP_FIELD, FINISH_WINDOW_FIELD
from utils.other.request_deadline import RequestDeadlineExceeded
from tests.unit.test_conversations_v3_review import AT, builder, source  # noqa: F401
from tests.unit.test_conversations_v3_transactions import strict  # noqa: F401

C = ('users', 'synthetic', 'conversations', 'c')


def derived(**updates):
    return {
        'id': 'c',
        'v3_derived': True,
        'status': 'completed',
        'home_hidden': False,
        'sync_content_revision': 1,
        'transcript_segments': [{'text': 'a real conversation about the plan'}],
        'structured': {'title': 'Plan'},
        **updates,
    }


def settle(strict, *, notes=True, cid='c'):
    token = leases.acquire('synthetic', f'summary-{cid}', firestore_client=strict)
    armed = writers.settle_processing('synthetic', cid, token, 1, AT, notes=notes, firestore_client=strict)
    leases.release('synthetic', f'summary-{cid}', token, firestore_client=strict)
    return armed


@pytest.fixture
def delivery(strict, monkeypatch):
    monkeypatch.setattr(store, 'get_firestore_client', lambda: strict)

    async def blocking(pool, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    monkeypatch.setattr(created, 'run_blocking', blocking)
    monkeypatch.setattr(
        writers,
        'pending_created',
        lambda uid: [
            key[-1] for key, row in strict.rows.items() if key[2] == 'conversations' and row.get('v3_created_pending')
        ][: writers.CREATED_PAGE],
    )
    monkeypatch.setattr(created, 'stored_row', lambda uid, cid: dict(strict.rows[C]))
    monkeypatch.setattr(created, 'visible_cards', lambda _uid, rows, budget: rows)
    monkeypatch.setattr(created, 'deserialize_conversation', lambda data: SimpleNamespace(id=data['id']))
    sent, wakes, failures, ready = [], [], [], []
    monkeypatch.setattr(created, 'announce_conversation_ready', lambda uid, conversation: ready.append(conversation.id))
    monkeypatch.setattr(created, 'submit_with_context', lambda _pool, fn, *args: fn(*args))

    async def trigger(uid, conversation, **kwargs):
        if failures:
            raise failures.pop(0)
        sent.append((uid, conversation.id, kwargs))
        return []

    monkeypatch.setattr(created, 'trigger_external_integrations', trigger)
    monkeypatch.setattr(created, 'enqueue', lambda uid, at=None, **_: wakes.append(at))
    return SimpleNamespace(sent=sent, wakes=wakes, failures=failures, ready=ready)


@pytest.mark.parametrize('on_open', [False, True])
@pytest.mark.parametrize(
    'fields, quiet, armed',
    [
        ({}, True, False),
        ({'v3_speech_landed_at': None}, False, True),
        ({'v3_notes_written': True}, False, True),
        ({'v3_created_delivered_at': AT}, False, False),
        ({'v3_created_withheld': True}, False, False),
        ({'backfilled': True}, False, False),
        ({'processing_tier': 'historical'}, False, False),
    ],
)
def test_first_notes_on_old_words(strict, on_open, fields, quiet, armed):
    strict.rows[C] = derived(**{'finished_at': AT, 'v3_speech_landed_at': AT, **fields})
    if on_open:
        token = leases.acquire('synthetic', 'summary-c', firestore_client=strict)
        notes = {'title': 'Plan', 'overview': 'Notes'}
        result = writers.store_summary('synthetic', 'c', token, 1, notes, AT, firestore_client=strict)
        assert strict.rows[C]['structured']['overview'] == 'Notes'
    else:
        result = settle(strict)
    saved = strict.rows[C]
    assert bool(saved.get('v3_quiet_repair')) is quiet
    assert saved['v3_notes_written'] and saved['tile_state'] == 'done' and not saved['home_hidden']
    assert result is armed and bool(saved.get('v3_created_pending')) is armed
    if quiet:
        if on_open:
            leases.release('synthetic', 'summary-c', token, firestore_client=strict)
        assert not settle(strict)
        assert strict.rows[C]['v3_quiet_repair'] and not strict.rows[C].get('v3_created_pending')


@pytest.mark.asyncio
@pytest.mark.parametrize('fresh', [False, True])
async def test_recovery_of_native_notes_uses_the_newest_source_clock(builder, monkeypatch, fresh):
    committed, _ = builder
    prior = _prior(
        home_hidden=False,
        v3_notes_written=False,
        v3_process_pending=True,
        v3_speech_landed_at=AT,
        **{policy.NATIVE_MANUAL_NOTES_VISIBILITY: {'finished_at': AT}},
    )
    recording = {**source(), 'v3_speech_landed_at': datetime.now(timezone.utc) if fresh else AT}
    monkeypatch.setattr(store, 'load', lambda *a, **kw: ({'r': recording}, {'c': prior}, []))
    _visible_rebuild(monkeypatch, prior)
    assert await service.reconcile('u') == 'committed'
    (saved,) = committed[0][4]
    assert saved['v3_notes_written'] and not saved['home_hidden']
    assert bool(saved.get('v3_created_pending')) is fresh
    assert bool(saved.get('v3_quiet_repair')) is not fresh


def test_notes_settle_arms_one_delivery_for_a_visible_completed_row(strict):
    strict.rows[C] = derived()
    assert settle(strict) is True
    assert strict.rows[C]['v3_created_pending'] is True and strict.rows[C]['v3_notes_written'] is True


@pytest.mark.parametrize(
    'updates',
    [
        {'home_hidden': True},
        {'terminal_no_derived_effects': True},
        {'backfilled': True},
        {'is_locked': True},
        {'discarded': True},
        {'recording': True},
        {'status': 'processing'},
        {'v3_created_delivered_at': AT},
        {'data_protection_level': 'private'},
        {'processing_tier': 'historical'},
    ],
)
def test_notes_settle_never_arms_hidden_suppressed_or_delivered_rows(strict, updates):
    strict.rows[C] = derived(**updates)
    assert settle(strict) is False
    assert 'v3_created_pending' not in strict.rows[C]


def test_short_path_settle_writes_no_notes_and_owes_nothing(strict):
    strict.rows[C] = derived()
    assert settle(strict, notes=False) is False
    assert 'v3_notes_written' not in strict.rows[C] and 'v3_created_pending' not in strict.rows[C]


def test_completed_word_floor_is_observed_once_on_settlement(strict, monkeypatch):
    strict.rows[C] = derived(v3_process_pending=True)
    observe = Mock()
    monkeypatch.setattr(writers.metrics, 'observe_word_floor', observe)
    token = leases.acquire('synthetic', 'summary-c', firestore_client=strict)
    for _ in range(2):
        writers.settle_processing(
            'synthetic', 'c', token, 1, AT, word_floor_outcomes=(True, False), firestore_client=strict
        )
    observe.assert_called_once_with(True, False)


@pytest.mark.parametrize(
    'updates,outcome',
    [
        ({}, ('visible', 'conversation')),
        ({'home_hidden': True}, ('hidden', 'conversation')),
        ({'kind': 'media'}, ('visible', 'media')),
        ({'sync_merged_into': 'other'}, ('hidden', 'conversation')),
        ({'kind': 'unexpected'}, ('visible', 'other')),
        ({'discarded': True}, None),
        ({'deleted': True}, None),
        ({'backfilled': True}, None),
        ({'status': 'failed'}, None),
        ({'manual_end': False}, None),
    ],
)
def test_manual_end_visibility_counts_successful_settlements(strict, monkeypatch, updates, outcome):
    row = derived(manual_end=True, v3_process_pending=True, kind='conversation')
    strict.rows[C] = {**row, **updates}
    counter = Mock()
    monkeypatch.setattr(writers.metrics, 'MANUAL_END_HOME', counter)
    settle(strict, notes=False)
    settle(strict, notes=False)  # No additional settlement is owed here.
    if outcome is None:
        counter.labels.assert_not_called()
    else:
        counter.labels.assert_called_once_with(*outcome)
        counter.labels.return_value.inc.assert_called_once_with()


def _finish_latency(monkeypatch):
    histogram = Mock()
    monkeypatch.setattr(writers.metrics, 'FINISH_TO_VISIBLE', histogram)
    return histogram


@pytest.mark.parametrize('path', ['tail', 'newer', 'newer_dual'])
def test_finish_to_visible_is_observed_once_at_the_first_visible_settlement(strict, monkeypatch, path):
    requested = datetime.now(timezone.utc) - timedelta(seconds=42)
    strict.rows[C] = derived(
        manual_end=True,
        v3_process_pending=True,
        kind='conversation',
        **{FINISH_WINDOW_FIELD: 'c', FINISH_STAMP_FIELD: {'at': requested, 'path': path}},
    )
    histogram = _finish_latency(monkeypatch)

    settle(strict, notes=False)
    # A late rewrite re-settles the same row, and a second settle finds nothing owed: neither samples again.
    strict.rows[C].update(v3_process_pending=True, summary_covers_through=None)
    settle(strict, notes=False)
    settle(strict, notes=False)

    histogram.labels.assert_called_once_with(path)
    histogram.labels.return_value.observe.assert_called_once()
    (seconds,), _ = histogram.labels.return_value.observe.call_args
    assert 42 <= seconds < 120


@pytest.mark.parametrize(
    'updates',
    [
        {FINISH_STAMP_FIELD: {'at': datetime.now(timezone.utc) - timedelta(hours=2, minutes=1), 'path': 'tail'}},
        {FINISH_STAMP_FIELD: {'at': datetime.now(timezone.utc), 'path': 'tail'}, 'home_hidden': True},
        {FINISH_STAMP_FIELD: {'at': datetime.now(timezone.utc), 'path': 'unexpected'}},
        {FINISH_STAMP_FIELD: {'path': 'tail'}},
        {},
    ],
    ids=['stale', 'hidden', 'unknown_path', 'no_time', 'unstamped'],
)
def test_finish_to_visible_drops_stale_hidden_and_unstamped_rows(strict, monkeypatch, updates):
    strict.rows[C] = derived(manual_end=True, v3_process_pending=True, kind='conversation', **updates)
    histogram = _finish_latency(monkeypatch)
    counter = Mock()
    monkeypatch.setattr(writers.metrics, 'MANUAL_END_HOME', counter)

    settle(strict, notes=False)

    counter.labels.assert_called_once()  # the settlement itself still counts
    histogram.labels.assert_not_called()


def test_finish_to_visible_dual_card_samples_only_the_response_target(strict, monkeypatch):
    """A's window carries the newer_dual stamp; B's own card has no stamp. Settling both samples A alone."""
    requested = datetime.now(timezone.utc) - timedelta(seconds=30)
    strict.rows[C] = derived(
        manual_end=True,
        v3_process_pending=True,
        **{FINISH_WINDOW_FIELD: 'c', FINISH_STAMP_FIELD: {'at': requested, 'path': 'newer_dual'}},
    )
    b_card = ('users', 'synthetic', 'conversations', 'b-card')
    strict.rows[b_card] = {**derived(manual_end=True, v3_process_pending=True), 'id': 'b-card'}
    histogram = _finish_latency(monkeypatch)

    settle(strict, notes=False)
    token = leases.acquire('synthetic', 'summary-b-card', firestore_client=strict)
    writers.settle_processing('synthetic', 'b-card', token, 1, AT, notes=False, firestore_client=strict)

    histogram.labels.assert_called_once_with('newer_dual')
    assert strict.rows[b_card]['v3_manual_end_home_counted'] is True


def test_finalization_finish_samples_first_visible_summary_across_rows_and_reprocessing(strict, monkeypatch):
    now = datetime.now(timezone.utc)
    requested = now - timedelta(seconds=42)
    stamp = {'at': requested, 'path': FINALIZATION_JOB_PATH}
    recording = source(v3_manual_end=True, **{FINISH_STAMP_FIELD: stamp})
    raw = (*C[:-1], 'r')
    strict.rows[raw] = recording
    [stretch] = outline.stretches([recording], now)
    [window] = planner.windows([stretch], [[{'first_line': 1, 'kind': 'conversation', 'title': 'Plan', 'line': ''}]])
    row = planner.build('synthetic', window, {'r': recording})
    assert row[FINISH_STAMP_FIELD] == {**stamp, 'recording_id': 'r'}
    histogram = _finish_latency(monkeypatch)

    for cid, hidden, notes in [('hidden', True, True), ('other', False, False), ('c', False, True)]:
        strict.rows[(*C[:-1], cid)] = {
            **row,
            'id': cid,
            'status': 'completed',
            'home_hidden': hidden,
            'v3_process_pending': True,
        }
        settle(strict, cid=cid, notes=notes)
    for cid in ('c', 'other'):
        strict.rows[(*C[:-1], cid)]['v3_process_pending'] = True
        settle(strict, cid=cid)

    assert strict.rows[raw][FINALIZATION_FINISH_OBSERVED_AT] == requested
    histogram.labels.assert_called_once_with(FINALIZATION_JOB_PATH)
    histogram.labels.return_value.observe.assert_called_once()
    (seconds,), _ = histogram.labels.return_value.observe.call_args
    assert 42 <= seconds < 120


@pytest.mark.parametrize('offset', [None, timedelta(hours=-3), timedelta(minutes=5)])
def test_finalization_finish_does_not_claim_missing_stale_or_future_anchors(strict, monkeypatch, offset):
    at = datetime.now(timezone.utc) + offset if offset is not None else None
    stamp = {'at': at, 'path': FINALIZATION_JOB_PATH}
    raw = (*C[:-1], 'r')
    strict.rows[raw] = source(v3_manual_end=True, **{FINISH_STAMP_FIELD: stamp})
    strict.rows[C] = derived(
        manual_end=True, v3_process_pending=True, **{FINISH_STAMP_FIELD: {**stamp, 'recording_id': 'r'}}
    )
    histogram = _finish_latency(monkeypatch)
    settle(strict)
    assert FINALIZATION_FINISH_OBSERVED_AT not in strict.rows[raw]
    histogram.labels.assert_not_called()


def test_cloud_run_sync_scrapes_finish_to_visible():
    profile = Path(__file__).resolve().parents[2] / 'deploy' / 'cloud_run_gmp_sync.yaml'
    rules = yaml.safe_load(profile.read_text())['spec']['endpoints'][0]['metricRelabeling']
    (rule,) = [r for r in rules if r['action'] == 'keep' and r['sourceLabels'] == ['__name__']]
    names = {s.name for f in writers.metrics.FINISH_TO_VISIBLE.collect() for s in f.samples}
    assert {n for n in names if not n.endswith('_created')} == {
        f'omi_conversations_v3_finish_to_visible_seconds_{suffix}' for suffix in ('bucket', 'count', 'sum')
    }
    assert all(re.fullmatch(rule['regex'], n) for n in names if not n.endswith('_created'))


def test_manual_end_visibility_ignores_late_rewrite_resettlement(strict, monkeypatch):
    strict.rows[C] = derived(manual_end=True, v3_process_pending=True, kind='conversation')
    counter = Mock()
    monkeypatch.setattr(writers.metrics, 'MANUAL_END_HOME', counter)
    settle(strict, notes=False)
    # Late transcript re-arms the settled row; its rewrite settlement is not a second manual finish.
    strict.rows[C].update(v3_process_pending=True, summary_covers_through=None)
    settle(strict, notes=False)
    counter.labels.assert_called_once_with('visible', 'conversation')
    assert strict.rows[C]['v3_manual_end_home_counted'] is True


@pytest.mark.parametrize(
    'counter,label_keys,outcomes',
    [
        (
            writers.metrics.WORD_FLOOR_COMPLETIONS,
            ('method', 'floor'),
            {('legacy', 'below'), ('legacy', 'met'), ('script_aware', 'below'), ('script_aware', 'met')},
        ),
        (
            writers.metrics.MANUAL_END_HOME,
            ('visibility', 'kind'),
            {(v, k) for v in ('visible', 'hidden') for k in writers.metrics.MANUAL_END_KINDS},
        ),
    ],
)
def test_cloud_run_sync_scrapes_v3_processing_outcomes(counter, label_keys, outcomes):
    profile = Path(__file__).resolve().parents[2] / 'deploy' / 'cloud_run_gmp_sync.yaml'
    rules = yaml.safe_load(profile.read_text())['spec']['endpoints'][0]['metricRelabeling']
    (rule,) = [r for r in rules if r['action'] == 'keep' and r['sourceLabels'] == ['__name__']]
    samples = [sample for family in counter.collect() for sample in family.samples if sample.name.endswith('_total')]
    assert {tuple(s.labels[key] for key in label_keys) for s in samples} == outcomes
    assert all(re.fullmatch(rule['regex'], sample.name) for sample in samples)


def test_discovery_skips_parked_deliveries_without_hiding_python_work(monkeypatch):
    def snapshot(cid, engine):
        return SimpleNamespace(id=cid, to_dict=lambda: {'finalization_engine': engine, 'finalization_owner_epoch': 1})

    pending = snapshot('a', 'pending')
    go = snapshot('b', 'go')
    python = SimpleNamespace(id='c', to_dict=lambda: {})
    monkeypatch.setattr(writers, 'CREATED_PAGE', 2)
    collection = Mock()
    query = collection.where.return_value
    query.limit.return_value.stream.return_value = [pending, go]
    query.start_after.return_value.limit.return_value.stream.return_value = [python]
    monkeypatch.setattr(store, 'user_conversations', lambda *_: collection)

    assert writers.pending_created('synthetic', firestore_client=object()) == ['c']
    query.start_after.assert_called_once_with(go)

    query.reset_mock()
    query.limit.return_value.stream.return_value = [python]
    assert writers.pending_created('synthetic', firestore_client=object()) == ['c']
    query.limit.return_value.stream.assert_called_once()
    query.start_after.assert_not_called()


@pytest.mark.parametrize('engine', ['pending', 'go'])
@pytest.mark.asyncio
async def test_marked_created_delivery_preserves_claim_and_owed_marker(strict, delivery, monkeypatch, engine):
    strict.rows[C] = derived(
        v3_notes_written=True, v3_created_pending=True, finalization_engine=engine, finalization_owner_epoch=1
    )
    blocked = dict(strict.rows[C])
    assert await created.deliver('synthetic') == 0
    assert strict.rows[C] == blocked

    strict.rows[C] = derived(v3_notes_written=True, v3_created_pending=True)

    def read_after_claim(*_):
        strict.rows[C].update(finalization_engine=engine, finalization_owner_epoch=1)
        return dict(strict.rows[C])

    monkeypatch.setattr(created, 'stored_row', read_after_claim)
    assert await created.deliver('synthetic') == 0
    blocked = dict(strict.rows[C])
    assert not delivery.sent and not delivery.wakes
    assert blocked['v3_created_pending'] and blocked['v3_created_attempts'] == 1
    for delivered, dropped in [(True, False), (False, True), (False, False)]:
        assert not writers.finish_created('synthetic', 'c', 1, delivered=delivered, dropped=dropped)
        assert strict.rows[C] == blocked


@pytest.mark.asyncio
async def test_delivery_is_exactly_once_across_redrains_and_re_notes(strict, delivery):
    strict.rows[C] = derived()
    settle(strict)
    assert await created.deliver('synthetic') == 1
    assert await created.deliver('synthetic') == 0
    # A late rewrite or explicit Retry writes notes again; the conversation was already created.
    assert settle(strict) is False
    assert await created.deliver('synthetic') == 0
    assert len(delivery.sent) == 1
    uid, cid, kwargs = delivery.sent[0]
    assert (uid, cid) == ('synthetic', 'c')
    assert kwargs.pop('still_owed') and kwargs.pop('on_refused')
    assert kwargs == {'idempotency_key': 'v3-created:c', 'require_delivery': True, 'last_delivery_attempt': False}
    assert strict.rows[C]['v3_created_pending'] is False and strict.rows[C]['v3_created_delivered_at']
    assert delivery.ready == ['c']


@pytest.mark.asyncio
async def test_failed_delivery_stays_owed_and_wakes_the_owner_later(strict, delivery):
    strict.rows[C] = derived()
    settle(strict)
    delivery.failures.append(ExternalIntegrationFanoutError('1 durable integration deliveries failed'))
    before = datetime.now(timezone.utc)
    assert await created.deliver('synthetic') == 0
    assert strict.rows[C]['v3_created_pending'] is True and strict.rows[C]['v3_created_claim_until'] is None
    assert len(delivery.wakes) == 1 and delivery.wakes[0] - before >= created.RETRY - timedelta(seconds=1)
    assert delivery.ready == []
    assert await created.deliver('synthetic') == 1
    assert delivery.ready == ['c']  # Once, although the apps took two tries.
    # The replay carries the same key, so a receiver that saw the first attempt deduplicates it.
    assert [kwargs['idempotency_key'] for _, _, kwargs in delivery.sent] == ['v3-created:c']


@pytest.mark.asyncio
async def test_final_attempt_drops_receiver_failures_instead_of_retrying(strict, delivery):
    strict.rows[C] = derived(v3_created_attempts=writers.CREATED_MAX_ATTEMPTS - 1)
    settle(strict)
    assert await created.deliver('synthetic') == 1
    assert delivery.sent[0][2]['last_delivery_attempt'] is True


@pytest.mark.asyncio
async def test_a_row_that_stops_qualifying_drops_its_obligation(strict, delivery):
    strict.rows[C] = derived()
    settle(strict)
    strict.rows[C]['deleted'] = True
    assert await created.deliver('synthetic') == 0
    assert delivery.ready == []
    assert delivery.sent == [] and strict.rows[C]['v3_created_pending'] is False


def test_live_claim_blocks_a_concurrent_deliverer_and_a_stale_finish(strict):
    strict.rows[C] = derived()
    settle(strict)
    first = writers.claim_created('synthetic', 'c', firestore_client=strict)
    assert first == 1
    assert writers.claim_created('synthetic', 'c', firestore_client=strict) is None
    # Expired claim: a successor takes attempt 2; the first worker's late finish is fenced out.
    strict.rows[C]['v3_created_claim_until'] = datetime.now(timezone.utc) - timedelta(seconds=1)
    assert writers.claim_created('synthetic', 'c', firestore_client=strict) == 2
    assert not writers.finish_created('synthetic', 'c', first, delivered=True, firestore_client=strict)
    assert 'v3_created_delivered_at' not in strict.rows[C]


def test_claims_are_bounded_when_delivery_never_completes(strict):
    strict.rows[C] = derived(v3_created_attempts=writers.CREATED_MAX_ATTEMPTS + 1)
    settle(strict)
    assert writers.claim_created('synthetic', 'c', firestore_client=strict) is None
    assert strict.rows[C]['v3_created_pending'] is False


def _visible_rebuild(monkeypatch, prior):
    def build(uid, window, recordings, existing=None, *, allocated=None, manual_end_home_visible=True):
        return {
            **(existing or prior),
            'home_hidden': False,
            'home_hidden_reason': None,
            'status': 'processing',
            '_v3_claims': {},
        }

    monkeypatch.setattr(service.planner, 'build', build)
    monkeypatch.setattr(service.late_absorb, 'late_rewrite', lambda **kw: False)
    monkeypatch.setattr(service.visibility, 'hydrate_recognition', lambda *a: None)


def _prior(**updates):
    return {
        'id': 'c',
        'v3_derived': True,
        'started_at': AT,
        'finished_at': AT + timedelta(seconds=10),
        'status': 'completed',
        'tile_state': 'done',
        'home_hidden': True,
        'v3_notes_written': True,
        'v3_recording_ids': ['r'],
        'transcript_segments': [{'text': 'speech for a synthetic plan', 'start': 0, 'end': 10}],
        '_v3_revision': 1,
        **updates,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'updates, owed',
    [
        ({}, True),
        ({'home_hidden': False}, False),
        ({'v3_notes_written': False}, False),
        ({'v3_created_delivered_at': AT}, False),
        ({'v3_created_withheld': True}, False),
    ],
)
async def test_hidden_window_with_notes_owes_delivery_when_it_first_shows(builder, monkeypatch, updates, owed):
    committed, _ = builder
    prior = _prior(**updates)
    monkeypatch.setattr(store, 'load', lambda *a, **kw: ({'r': source()}, {'c': prior}, []))
    _visible_rebuild(monkeypatch, prior)
    assert await service.reconcile('u') == 'committed'
    rows = committed[0][4]
    assert [row['id'] for row in rows] == ['c']
    assert bool(rows[0].get('v3_created_pending')) is owed


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'trigger, fields',
    [
        (
            ProcessingTrigger.MERGE,
            {'merge_target_job_id': 'job', 'v3_recording_ids': ['a', 'b'], 'v3_speech_landed_at': AT},
        ),
        (ProcessingTrigger.USER_REPROCESS, {'v3_speech_landed_at': AT, 'v3_recording_ids': ['a']}),
        (
            ProcessingTrigger.FIRST_OPEN,
            {'source': 'desktop', 'v3_recording_ids': ['a', 'b'], 'v3_speech_landed_at': AT},
        ),
    ],
)
async def test_first_notes_by_request_on_old_speech_deliver_once(strict, delivery, monkeypatch, trigger, fields):
    # A merge creates its own stub. A retry can finish a visible card without another builder pass.
    strict.rows[C] = derived(finished_at=AT, structured={}, **fields)
    monkeypatch.setattr(processing.models, 'notes_mode', lambda *a, **kw: nullcontext())
    monkeypatch.setattr(processing, 'enqueue', Mock())
    conversation = SimpleNamespace(id='c', is_locked=False, finished_at=AT, model_dump=lambda: dict(strict.rows[C]))

    def write(uid, language, conversation, *, persistence_observer, **kwargs):
        strict.rows[C].update(status='completed', structured={'title': 'Plan', 'overview': 'Notes'})
        persistence_observer(True)
        return SimpleNamespace(status='completed', home_hidden=False, structured=SimpleNamespace(title='Plan'))

    processing.run_external(write, 'synthetic', 'en', conversation, trigger=trigger)
    assert strict.rows[C]['v3_created_pending'] and not strict.rows[C].get('v3_quiet_repair')
    assert await created.deliver('synthetic') == 1
    processing.run_external(write, 'synthetic', 'en', conversation, trigger=ProcessingTrigger.USER_REPROCESS)
    assert await created.deliver('synthetic') == 0
    assert len(delivery.sent) == 1


@pytest.mark.parametrize('late', [False, True])
@pytest.mark.parametrize('trigger, asked', [(ProcessingTrigger.CAPTURE_END, False), (ProcessingTrigger.MERGE, True)])
def test_quiet_first_notes_wake_the_memory_stage(strict, delivery, monkeypatch, trigger, asked, late):
    strict.rows[C] = derived(finished_at=AT, structured={}, v3_speech_landed_at=AT)
    monkeypatch.setattr(processing.models, 'notes_mode', lambda *a, **kw: nullcontext())
    monkeypatch.setattr(processing, 'enqueue', Mock())
    wake = Mock(side_effect=RuntimeError)  # A lost wake must not fail notes that are already stored.
    monkeypatch.setattr(processing, 'enqueue_memory', wake)
    conversation = SimpleNamespace(id='c', is_locked=False, finished_at=AT, model_dump=lambda: dict(strict.rows[C]))

    def write(uid, language, conversation, *, persistence_observer, **kwargs):
        notes = {'status': 'completed', 'structured': {'title': 'Plan', 'overview': 'Notes'}}
        quiet = processing.fence.stage_quiet_notes(strict.rows[C], notes, [])
        strict.rows[C].update(notes)
        processing.fence.record_persistence_outcome(uid, 'c', None, quiet=quiet)
        persistence_observer(True)
        if late:
            raise RequestDeadlineExceeded('memory')
        return SimpleNamespace(status='completed', home_hidden=False, structured=SimpleNamespace(title='Plan'))

    with pytest.raises(RequestDeadlineExceeded) if late else nullcontext():
        processing.run_external(write, 'synthetic', 'en', conversation, trigger=trigger)
    assert bool(strict.rows[C].get('v3_memory_pending')) is not asked
    assert wake.call_count == (0 if asked else 1)


def test_explicit_retry_settle_wakes_the_owner_to_deliver(monkeypatch):
    monkeypatch.setattr(processing.leases, 'acquire', lambda *a: 'token')
    monkeypatch.setattr(processing.leases, 'keepalive', lambda *a: nullcontext())
    monkeypatch.setattr(processing.leases, 'release', lambda *a: None)
    monkeypatch.setattr(processing.fence, 'writer', lambda *a: nullcontext())
    monkeypatch.setattr(processing.models, 'notes_mode', lambda *a, **kw: nullcontext())
    monkeypatch.setattr(processing.writers, 'begin_processing', lambda *a, **kw: True)
    settles = []
    monkeypatch.setattr(processing.writers, 'settle_processing', lambda *a, **kw: settles.append(kw) or True)
    wakes = []
    monkeypatch.setattr(processing, 'enqueue', lambda uid, at=None, **_: wakes.append((uid, at)))
    conversation = SimpleNamespace(
        id='c',
        is_locked=False,
        finished_at=AT,
        tile_state=None,
        summary_retryable=None,
        model_dump=lambda: {'id': 'c', 'sync_content_revision': 1},
    )
    result = SimpleNamespace(
        status='completed', home_hidden=False, structured=SimpleNamespace(title='Plan'), tile_state=None
    )

    def fn(uid, language, conversation, *, persistence_observer, **kwargs):
        persistence_observer(True)
        return result

    assert processing.run_external(fn, 'u', 'en', conversation) is result
    assert settles[0]['notes'] is True
    assert len(wakes) == 1 and wakes[0][0] == 'u'


@pytest.mark.parametrize('superseded', [True, False])
def test_processing_fence_skips_failure_and_persisted_deadline_still_settles(monkeypatch, superseded):
    monkeypatch.setattr(processing.leases, 'acquire', lambda *a: 'token')
    monkeypatch.setattr(processing.leases, 'keepalive', lambda *a: nullcontext())
    monkeypatch.setattr(processing.leases, 'release', lambda *a: None)
    monkeypatch.setattr(processing.fence, 'writer', lambda *a: nullcontext())
    monkeypatch.setattr(processing.models, 'notes_mode', lambda *a, **kw: nullcontext())
    monkeypatch.setattr(processing.writers, 'begin_processing', lambda *a, **kw: True)
    settles = []
    monkeypatch.setattr(processing.writers, 'settle_processing', lambda *a, **kw: settles.append(kw) or True)
    monkeypatch.setattr(
        processing.writers,
        'fail_processing',
        lambda *a, **kw: pytest.fail('persisted summary must not be marked failed'),
    )
    monkeypatch.setattr(processing, 'enqueue', lambda *a, **kw: None)
    conversation = SimpleNamespace(
        id='c',
        is_locked=False,
        finished_at=AT,
        model_dump=lambda: {'id': 'c', 'sync_content_revision': 1},
    )

    def fn(uid, language, conversation, *, persistence_observer, **kwargs):
        persistence_observer(True)
        raise RequestDeadlineExceeded('request budget spent after summary persistence')

    if superseded:

        def stale(*args, **kwargs):
            raise processing.SyncConversationPersistenceFenced('revision changed')

        with pytest.raises(processing.SyncConversationPersistenceFenced):
            processing.run_external(stale, 'u', 'en', conversation)
        assert not settles
        return

    with pytest.raises(RequestDeadlineExceeded, match='after summary persistence'):
        processing.run_external(fn, 'u', 'en', conversation)

    assert len(settles) == 1 and settles[0]['notes'] is True


def test_exhausted_row_settles_as_a_no_op_instead_of_raising(monkeypatch):
    monkeypatch.setattr(processing.leases, 'acquire', lambda *a: 'token')
    monkeypatch.setattr(processing.leases, 'keepalive', lambda *a: nullcontext())
    monkeypatch.setattr(processing.leases, 'release', lambda *a: None)
    monkeypatch.setattr(processing.fence, 'writer', lambda *a: nullcontext())
    monkeypatch.setattr(processing.writers, 'begin_processing', lambda *a, **kw: writers.TERMINAL)
    conversation = SimpleNamespace(id='c', is_locked=False, model_dump=lambda: {'id': 'c'})
    assert (
        processing.run_external(lambda *a, **kw: pytest.fail('paid work ran'), 'u', 'en', conversation) is conversation
    )


def test_unavailable_row_still_raises(monkeypatch):
    monkeypatch.setattr(processing.leases, 'acquire', lambda *a: 'token')
    monkeypatch.setattr(processing.leases, 'keepalive', lambda *a: nullcontext())
    monkeypatch.setattr(processing.leases, 'release', lambda *a: None)
    monkeypatch.setattr(processing.fence, 'writer', lambda *a: nullcontext())
    monkeypatch.setattr(processing.writers, 'begin_processing', lambda *a, **kw: False)
    conversation = SimpleNamespace(id='c', is_locked=False, model_dump=lambda: {'id': 'c'})
    with pytest.raises(RuntimeError, match='v3_processing_unavailable'):
        processing.run_external(lambda *a, **kw: pytest.fail('paid work ran'), 'u', 'en', conversation)


@pytest.mark.asyncio
async def test_a_full_page_schedules_a_continuation_for_the_rest(strict, delivery, monkeypatch):
    strict.rows[C] = derived()
    settle(strict)
    monkeypatch.setattr(writers, 'pending_created', lambda uid: ['c'] + [f'gone-{n}' for n in range(7)])
    assert await created.deliver('synthetic') == 1
    assert len(delivery.wakes) == 1


def test_on_open_notes_arm_a_completed_visible_row(strict, monkeypatch):
    monkeypatch.setattr(store, 'get_firestore_client', lambda: strict)
    monkeypatch.setattr(
        writers.conversations, '_prepare_conversation_for_write', lambda row, *a, **kw: {**row}, raising=False
    )
    strict.rows[C] = derived(tile_state='failed', v3_process_failed=True, structured={})
    token = leases.acquire('synthetic', 'summary-c', firestore_client=strict)
    assert writers.store_summary('synthetic', 'c', token, 1, {'title': 'Plan'}, AT, firestore_client=strict) is True
    assert strict.rows[C]['v3_created_pending'] is True and strict.rows[C]['v3_notes_written'] is True
    strict.rows[C].update(v3_created_pending=False, v3_created_delivered_at=AT)
    assert writers.store_summary('synthetic', 'c', token, 1, {'title': 'Plan'}, AT, firestore_client=strict) is False


def test_notes_written_on_open_keep_the_users_own_summary(strict, monkeypatch):
    monkeypatch.setattr(
        writers.conversations, '_prepare_conversation_for_write', lambda row, *a, **kw: {**row}, raising=False
    )
    token = leases.acquire('synthetic', 'summary-c', firestore_client=strict)
    shown = []
    for own in ('My words.', None):
        strict.rows[C] = derived(structured={}, user_overview=own)
        notes = {'title': 'Plan', 'overview': 'Generated', 'sections': [{'heading': 'New', 'body_markdown': 'Text'}]}
        writers.store_summary('synthetic', 'c', token, 1, notes, AT, firestore_client=strict)
        saved = strict.rows[C]['structured']
        shown.append((saved['overview'], len(saved['sections'])))
    assert shown == [('My words.', 0), ('Generated', 1)]


@pytest.mark.asyncio
async def test_a_row_that_turned_private_after_its_claim_is_never_sent(strict, delivery, monkeypatch):
    strict.rows[C] = derived()
    settle(strict)
    monkeypatch.setattr(
        created,
        'stored_row',
        lambda uid, cid: {**strict.rows[C], 'data_protection_level': 'private'},
    )
    assert await created.deliver('synthetic') == 0
    assert delivery.sent == [] and strict.rows[C]['v3_created_pending'] is False
    assert 'v3_created_delivered_at' not in strict.rows[C]


@pytest.mark.asyncio
async def test_an_unreadable_payload_stays_owed_instead_of_counting_as_delivered(strict, delivery, monkeypatch):
    strict.rows[C] = derived()
    settle(strict)
    monkeypatch.setattr(created, 'stored_row', lambda uid, cid: None)
    assert await created.deliver('synthetic') == 0
    assert delivery.sent == [] and strict.rows[C]['v3_created_pending'] is True
    assert 'v3_created_delivered_at' not in strict.rows[C] and len(delivery.wakes) == 1


@pytest.mark.asyncio
async def test_a_retry_wake_that_cannot_be_scheduled_fails_the_task(strict, delivery, monkeypatch):
    strict.rows[C] = derived()
    settle(strict)
    delivery.failures.append(ExternalIntegrationFanoutError('1 durable integration deliveries failed'))

    def unavailable(uid, at=None, **_):
        raise RuntimeError('conversations_v3_task_target_unconfigured')

    monkeypatch.setattr(created, 'enqueue', unavailable)
    with pytest.raises(RuntimeError, match='unconfigured'):
        await created.deliver('synthetic')
    assert strict.rows[C]['v3_created_pending'] is True


@pytest.mark.asyncio
async def test_the_builder_drain_delivers_settled_notes(strict, delivery, monkeypatch):
    strict.rows[C] = derived()
    settle(strict)

    async def blocking(pool, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    monkeypatch.setattr(service, 'run_blocking', blocking)
    monkeypatch.setattr(service, 'pending_processing', lambda uid: [])
    await service.drain_processing('synthetic')
    assert [cid for _, cid, _ in delivery.sent] == ['c']


def test_no_pointer_finish_counts_only_the_accepted_windows_first_settlement(strict, monkeypatch):
    counter = Mock()
    monkeypatch.setattr(writers.metrics, 'FINISH_NO_POINTER', counter)
    strict.rows[C] = derived(
        manual_end=True, v3_process_pending=True, kind='conversation', **{FINISH_WINDOW_FIELD: 'c'}
    )
    settle(strict, notes=False)
    strict.rows[C]['v3_process_pending'] = True
    settle(strict, notes=False)
    counter.labels.assert_called_once_with('settled')
    counter.labels.return_value.inc.assert_called_once_with()


def test_recording_finish_counts_first_settlement_of_its_derived_window(strict, monkeypatch):
    counter = Mock()
    monkeypatch.setattr(writers.metrics, 'FINISH_NO_POINTER', counter)
    recording = source(v3_manual_end=True, **{FINISH_RECORDING_FIELD: True})
    groups = outline.stretches([recording], AT + timedelta(seconds=20))
    [window] = planner.windows(groups, [[{'first_line': 1, 'kind': 'conversation', 'title': 'Plan', 'line': ''}]])
    row = planner.build('synthetic', window, {'r': recording})
    cid = row['id']
    assert row[FINISH_WINDOW_FIELD] == cid and row['manual_end'] and row['status'] == 'processing'
    counter.labels.assert_not_called()

    path = (*C[:-1], cid)
    # The service arms processing and the notes writer then completes the row.
    strict.rows[path] = {**row, 'status': 'completed', 'v3_process_pending': True}
    token = leases.acquire('synthetic', f'summary-{cid}', firestore_client=strict)
    for _ in range(2):
        writers.settle_processing('synthetic', cid, token, 1, AT, notes=False, firestore_client=strict)
        strict.rows[path]['v3_process_pending'] = True
    counter.labels.assert_called_once_with('settled')
    counter.labels.return_value.inc.assert_called_once_with()


@pytest.mark.parametrize('enabled', [False, True])
def test_finish_to_visible_companion_carries_both_experiment_arms(strict, monkeypatch, enabled):
    from config import reliability_experiments

    monkeypatch.setenv(reliability_experiments.ENV, 'fast_end_feedback' if enabled else '')
    requested = datetime.now(timezone.utc) - timedelta(seconds=42)
    strict.rows[C] = derived(
        manual_end=True, v3_process_pending=True, **{FINISH_STAMP_FIELD: {'at': requested, 'path': 'tail'}}
    )
    legacy = _finish_latency(monkeypatch)
    by_arm = Mock()
    monkeypatch.setattr(writers.metrics, 'FINISH_TO_VISIBLE_BY_ARM', by_arm)
    settle(strict, notes=False)
    assert [args for args, _ in by_arm.labels.call_args_list] == [
        ('tail', 'fast_end_feedback', 'on' if enabled else 'off'),
        ('tail', 'manual_end_landing_wake', 'off'),
    ]
    assert by_arm.labels.return_value.observe.call_args_list == [legacy.labels.return_value.observe.call_args] * 2


def test_first_on_open_notes_observe_both_clocks_once_after_commit(strict, monkeypatch):
    from config.conversations_v3 import SPEECH_LANDED_FIELD

    monkeypatch.setattr(store, 'get_firestore_client', lambda: strict)
    monkeypatch.setattr(writers.conversations, '_prepare_conversation_for_write', lambda row, *a, **kw: {**row})
    strict.rows[C] = derived(tile_state='failed', v3_process_failed=True, finished_at=AT, **{SPEECH_LANDED_FIELD: AT})
    token = leases.acquire('synthetic', 'summary-c', firestore_client=strict)
    events = []

    def observe(name):
        assert strict.rows[C]['tile_state'] == 'done'
        assert strict.rows[C]['v3_notes_written']
        events.append(name)

    monkeypatch.setattr(writers.metrics, 'observe_server_to_summary', lambda *_: observe('stored'))
    monkeypatch.setattr(writers.metrics, 'observe_end_to_done', lambda _, path: observe(path))
    for _ in range(2):
        writers.store_summary(
            'synthetic', 'c', token, 1, {'title': 'Plan', 'overview': 'Details'}, AT, firestore_client=strict
        )
    assert events == ['stored', 'on_open']


@pytest.mark.asyncio
async def test_quiet_repair_drops_pending_app_retry_and_rewrite(strict, delivery):
    strict.rows[C] = derived(v3_quiet_repair=True, v3_created_pending=True, v3_notes_written=True)
    assert await created.deliver('synthetic') == 0
    assert not settle(strict)
    assert await created.deliver('synthetic') == 0
    assert not delivery.sent


@pytest.mark.parametrize('quiet, notes', [(True, True), (True, False), (False, True)])
def test_only_a_quiet_repair_with_notes_owes_its_memories(strict, quiet, notes):
    strict.rows[C] = derived(v3_process_pending=True, **({'v3_quiet_repair': True} if quiet else {}))
    token = leases.acquire('synthetic', 'summary-c', firestore_client=strict)
    writers.settle_processing('synthetic', 'c', token, 1, AT, notes=notes, content_hash='h1', firestore_client=strict)
    armed = {key: strict.rows[C].get(key) for key in writers.memory_patch('h1')}
    assert (armed == writers.memory_patch('h1')) is (quiet and notes)
    assert strict.rows[C]['v3_process_pending'] is False and not (quiet and strict.rows[C].get('v3_created_pending'))


@pytest.mark.parametrize('quiet, wakes', [(True, 1), (False, 0)])
def test_a_settled_quiet_repair_wakes_the_memory_stage(monkeypatch, quiet, wakes):
    from utils.conversations import process_conversation as processor
    from utils.conversations.v3 import summary_wake

    def notes(uid, language, conversation, **kw):
        kw['persistence_observer'](True)
        return SimpleNamespace(status='completed', structured=None)

    order = []
    monkeypatch.setattr(writers, 'begin_processing', lambda *a, **kw: True)
    monkeypatch.setattr(writers, 'settle_processing', lambda *a, **kw: order.append('settle'))
    monkeypatch.setattr(summary_wake, 'publish', lambda *a: None)
    monkeypatch.setattr(service, 'process_conversation', notes, raising=False)
    monkeypatch.setattr(processor, 'process_conversation', notes)

    def wake(uid):
        order.append('wake')
        raise RuntimeError  # The redrive sweep finds the mark, so a lost wake must not fail the settled pass.

    monkeypatch.setattr(service, 'enqueue_memory', wake)
    row = derived(
        id='w',
        kind='conversation',
        language='en',
        started_at=AT - timedelta(minutes=5),
        created_at=AT - timedelta(minutes=5),
        finished_at=AT,
        transcript_segments=[
            dict(text='word ' * 60, start=0.0, end=50.0, speaker='SPEAKER_00', speaker_id=0, is_user=True)
        ],
        v3_quiet_repair=quiet,
    )
    service._process('u', row, 'token')
    assert order == ['settle'] + ['wake'] * wakes


def test_failed_transcription_retry_runs_from_stored_words_without_live_audio(strict):
    row = derived(v3_process_failed=True, v3_process_failure_reason='transcription', tile_state='failed')
    strict.rows[C] = dict(row)
    token = leases.acquire('synthetic', 'summary-c', firestore_client=strict)
    assert writers.begin_processing('synthetic', row, token, force=True, firestore_client=strict)
    assert not strict.rows[C]['v3_process_failed']
    writers.settle_processing('synthetic', 'c', token, 1, AT, notes=True, firestore_client=strict)
    assert strict.rows[C]['v3_notes_written'] and strict.rows[C]['tile_state'] == 'done'


def test_worker_that_read_before_repair_cannot_begin_even_on_retry(strict):
    row = derived()
    strict.rows[C] = dict(row, v3_quiet_repair=True)
    token = leases.acquire('synthetic', 'summary-c', firestore_client=strict)
    assert not writers.begin_processing('synthetic', row, token, force=True, firestore_client=strict)


@pytest.mark.asyncio
async def test_sweep_continues_after_a_page_it_withheld(strict, delivery):
    for i in range(writers.CREATED_PAGE):
        strict.rows[(*C[:-1], str(i))] = derived(
            v3_created_pending=True, v3_notes_written=True, finished_at=datetime.now(timezone.utc) - timedelta(days=2)
        )
    strict.rows[C] = derived(
        v3_created_pending=True, v3_notes_written=True, finished_at=datetime.now(timezone.utc) - timedelta(minutes=5)
    )
    with delivery_origin('sweep'):
        assert await created.deliver('synthetic') == 0
        assert not delivery.sent and len(delivery.wakes) == 1
        assert await created.deliver('synthetic') == 1
    assert len(delivery.sent) == len(delivery.wakes) == 1
    assert not any(row['v3_created_pending'] for row in strict.rows.values())


@pytest.mark.asyncio
async def test_sweep_skips_a_full_page_of_expired_deliveries_without_chaining(strict, delivery):
    for i in range(writers.CREATED_PAGE):
        strict.rows[(*C[:-1], str(i))] = derived(
            v3_created_pending=True, v3_notes_written=True, finished_at=datetime.now(timezone.utc) - timedelta(days=8)
        )
    with delivery_origin('sweep'):
        assert await created.deliver('synthetic') == 0
    assert not delivery.sent and not delivery.wakes
    assert all(row['v3_created_pending'] for row in strict.rows.values())
