"""Projection binding validation and provider-free retry/publication guards."""

from dataclasses import replace
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from copy import deepcopy
from types import SimpleNamespace
from config.policy import BatchUnitPolicy, ProjectionPolicy, resolve_batch_policy, resolve_stage_policy
import logging
from unittest.mock import Mock, call

from google.api_core.exceptions import Aborted, InvalidArgument
import pytest

from utils.batch_pipeline.contracts import ProjectionBinding
from database import batch_pipeline_projection as completion
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.batch_pipeline_projection import ProjectionStore
from utils.batch_pipeline import projection
from utils.sync import bridge
from database.sync_ledger import sync_content_ledger_ref
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.fixtures.deleted_time import before, switch_on, switch_on_unreadable
from utils.batch_pipeline.scheduler import owner_key
from utils.conversations.v3.live import FINISH_RECORDING_FIELD
from utils.sync.capture import chunk_identity


@pytest.fixture
def binding():
    return ProjectionBinding('synthetic-owner', 'job', 'content', ('segment',))


@pytest.mark.parametrize(
    'field,value',
    [
        ('segment_ids', ()),
        ('segment_ids', ('same', 'same')),
        ('segment_ids', tuple(str(n) for n in range(129))),
        ('owner_id', ''),
        ('content_id', 'path/id'),
        ('data_protection_level', 'e2ee'),
        ('run_token', 'without-epoch'),
        ('privacy_generation', -1),
    ],
)
def test_invalid_projection_binding_refused(binding, field, value):
    with pytest.raises(ValueError):
        replace(binding, **{field: value})


def test_read_contention_retry_uses_fresh_transactions_when_enabled(monkeypatch):
    monkeypatch.setenv('SYNC_ASSIGNMENT_CONTENTION_RETRY_ENABLED', 'true')
    from database import firestore_transaction_retry

    actual = firestore_transaction_retry.run_with_transaction_contention_retry

    def fast(*args, **kwargs):
        return actual(*args, **kwargs, sleep=lambda _: None)

    monkeypatch.setattr(firestore_transaction_retry, 'run_with_transaction_contention_retry', fast)
    client = Mock()
    client.transaction.side_effect = [object(), object()]
    operation = Mock(side_effect=[Aborted('synthetic'), 'persisted'])
    store = ProjectionStore(Mock(client=client))
    assert store.run(operation, policy=resolve_stage_policy('synthetic-owner', 'projection')) == 'persisted'
    assert operation.call_args_list[0] != operation.call_args_list[1]


def test_read_contention_default_off_and_non_contention_never_replayed(monkeypatch):
    monkeypatch.delenv('SYNC_ASSIGNMENT_CONTENTION_RETRY_ENABLED', raising=False)
    client = Mock()
    operation = Mock(side_effect=Aborted('synthetic'))
    store = ProjectionStore(Mock(client=client))
    with pytest.raises(Aborted):
        store.run(operation)
    assert operation.call_count == 1
    monkeypatch.setenv('SYNC_ASSIGNMENT_CONTENTION_RETRY_ENABLED', 'true')
    operation = Mock(side_effect=InvalidArgument('not contention'))
    with pytest.raises(InvalidArgument):
        store.run(operation)
    assert operation.call_count == 1


def test_custom_enrichment_mutation_cannot_bypass_runtime_stage_guard(monkeypatch):
    from utils.sync import reprocess

    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.delenv('FIRESTORE_EMULATOR_HOST', raising=False)
    mutate = Mock()
    with pytest.raises(RuntimeError, match='production or a Firestore emulator'):
        reprocess.mark('synthetic-owner', 'conversation', 'en', mutate=mutate)
    mutate.assert_not_called()


@pytest.mark.parametrize(
    'spans',
    [
        None,
        [],
        [{'start': 2, 'end': 1}],
        [{'start': 0, 'end': float('nan')}],
        [{'start': -1, 'end': 1}],
        [{'start': 0, 'end': 5}],
        [{'start': 0, 'end': 2}, {'start': 1, 'end': 3}],
    ],
)
def test_original_vad_span_contract_rejects_invalid_or_noncanonical_union(spans):
    from utils.batch_pipeline.contracts import projection_speech_spans

    with pytest.raises(ValueError):
        projection_speech_spans({'speech_spans': spans, 'speech_seconds': 2}, 4)


def test_original_vad_union_must_agree_with_speech_metering():
    from utils.batch_pipeline.contracts import projection_speech_spans

    payload = {'speech_spans': [{'start': 0, 'end': 1}, {'start': 150, 'end': 151}], 'speech_seconds': 2}
    assert projection_speech_spans(payload, 160) == payload['speech_spans']
    payload['speech_seconds'] = 3
    with pytest.raises(ValueError, match='accounting'):
        projection_speech_spans(payload, 160)


def test_decoded_eof_span_overrunning_admitted_duration_is_clamped():
    from utils.batch_pipeline.contracts import projection_speech_spans

    # The worker's fetch_decode check admits decoded audio up to 0.1s longer
    # than the admitted capture, and span edges ride the decoded sample clock,
    # so a sample-rounded EOF span ends past the admitted duration (reentry29
    # probe, 2026-10-28: admitted 1.00001s, 16001 decoded samples).
    admitted, decoded_eof = 1.00001, 16001 / 16000
    payload = {'speech_spans': [{'start': 0.0, 'end': decoded_eof}], 'speech_seconds': decoded_eof}
    assert projection_speech_spans(payload, admitted) == [{'start': 0.0, 'end': admitted}]
    # The worker's own tolerance boundary (exactly 0.1s) still clamps.
    payload = {'speech_spans': [{'start': 0.0, 'end': 4.1}], 'speech_seconds': 4.1}
    assert projection_speech_spans(payload, 4) == [{'start': 0.0, 'end': 4}]


def test_vad_span_overrun_beyond_decode_tolerance_is_still_rejected():
    from utils.batch_pipeline.contracts import projection_speech_spans

    payload = {'speech_spans': [{'start': 0.0, 'end': 4.2}], 'speech_seconds': 4.2}
    with pytest.raises(ValueError, match='ordered nonoverlapping'):
        projection_speech_spans(payload, 4)
    # A span starting at or past the admitted duration degenerates after the
    # clamp (start >= end), whether or not its own overrun is within tolerance.
    payload = {'speech_spans': [{'start': 4.05, 'end': 4.1}], 'speech_seconds': 0.05}
    with pytest.raises(ValueError, match='ordered nonoverlapping'):
        projection_speech_spans(payload, 4)


def test_clamped_eof_span_keeps_overlapping_spans_rejected():
    from utils.batch_pipeline.contracts import projection_speech_spans

    # Overlap against a span the clamp shortened must still fail: the second
    # span cannot survive inside the admitted tail the first span now owns.
    payload = {'speech_spans': [{'start': 3.9, 'end': 4.1}, {'start': 3.95, 'end': 4.05}], 'speech_seconds': 0.2}
    with pytest.raises(ValueError, match='ordered nonoverlapping'):
        projection_speech_spans(payload, 4)


def test_speech_accounting_tolerates_the_eof_clamp_only_within_one_sample():
    from utils.batch_pipeline.contracts import projection_speech_spans

    # speech_seconds counts the decoded-clock union (the worker sums the same
    # spans it emits), so the clamp must not break the accounting fence: the
    # pre-clamp union is compared, and a real disagreement still fails.
    admitted, decoded_eof = 1.00001, 16001 / 16000
    spans = [{'start': 0.5, 'end': decoded_eof}]
    payload = {'speech_spans': spans, 'speech_seconds': decoded_eof - 0.5}
    assert projection_speech_spans(payload, admitted) == [{'start': 0.5, 'end': admitted}]
    payload['speech_seconds'] = decoded_eof - 0.5 + 0.001
    with pytest.raises(ValueError, match='accounting'):
        projection_speech_spans(payload, admitted)


def test_production_result_cannot_invent_vad_groups_from_transcript_gaps():
    from utils.batch_pipeline.contracts import WorkItem, Priority
    from utils.batch_pipeline.projection_parts import split_result

    item = WorkItem(
        'segment', 'synthetic-owner', 0, 'gs://synthetic/wav', 200, Priority.FRESH, requires_compute_admission=True
    )
    payload = {'audio_seconds': 200, 'words': [{'word': 'Text.', 'timestamp': [0, 1]}]}
    with pytest.raises(ValueError, match='speech_spans'):
        split_result(item, payload)


def test_assignment_held_without_recovery_matrix():
    """Which quarantined-receipt rows the held-partial scan may treat as held."""
    from utils.batch_pipeline.held_terminal import assignment_held_without_recovery

    quarantined = {'projection': {'state': 'quarantined'}}
    assert assignment_held_without_recovery({'recovery_state': 'held'}, quarantined)
    # Not recovery-held, or the receipt can still change: not a partial yet.
    assert not assignment_held_without_recovery({}, quarantined)
    assert not assignment_held_without_recovery({'recovery_state': 'held'}, {'projection': {'state': 'persisted'}})
    assert not assignment_held_without_recovery({'recovery_state': 'held'}, {})
    # An open operator intent means a reviewed change is already in flight.
    assert not assignment_held_without_recovery(
        {'recovery_state': 'held', 'speech_redrive': {'state': 'pending'}}, quarantined
    )
    assert assignment_held_without_recovery(
        {'recovery_state': 'held', 'speech_redrive': {'state': 'completed'}}, quarantined
    )


@pytest.mark.parametrize('bound', [False, True])
def test_projection_enrichment_and_receipt_share_transaction_on_unbound_host(binding, monkeypatch, bound):
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
    from utils.sync import reprocess

    client = StrictFirestore()
    store = ProjectionStore(Mock(client=client))
    receipt_ref = client.collection('receipts').document('segment')
    receipt_ref.create({'state': 'persisted'})
    session = Mock()
    session.job = {'priority': 0}
    session.prepare.side_effect = lambda transaction, **_: receipt_ref.get(transaction=transaction)
    session.guard.side_effect = lambda transaction, _: receipt_ref.get(transaction=transaction)
    session.receipt.return_value = {'state': 'persisted'}
    session.write_receipt.side_effect = lambda transaction, receipt: transaction.set(receipt_ref, receipt)
    monkeypatch.setattr(store, 'session', lambda *a, **k: session)
    monkeypatch.setattr(store, 'run', lambda operation, **kwargs: operation(client.transaction()))
    monkeypatch.setattr(reprocess, 'owns_runtime', lambda: True)
    monkeypatch.setenv('SYNC_TASKS_QUEUE', 'sync-jobs' if bound else '')
    monkeypatch.setenv('SYNC_TASKS_HANDLER_URL', 'https://fresh.invalid/v2/sync-jobs/run')
    monkeypatch.setenv('SYNC_TASKS_INVOKER_SA', 'invoker@example.invalid')
    monkeypatch.delenv('SYNC_TASKS_OIDC_AUDIENCE', raising=False)
    enqueue = Mock()

    def after_commit(row):
        assert receipt_ref.get().to_dict()['state'] == 'ready'
        assert client.collection(reprocess.COLLECTION).document(reprocess.key(binding.owner_id, 'c')).get().exists
        enqueue(row)

    monkeypatch.setattr(reprocess, '_enqueue', after_commit)
    store.mark_enrichment('segment', binding, 0, 'c', 'en', policy=ProjectionPolicy())
    transaction = client.transactions[0]
    assert [path for path, _ in transaction.sets] == [
        (reprocess.COLLECTION, reprocess.key(binding.owner_id, 'c')),
        ('receipts', 'segment'),
    ]
    outbox = transaction.sets[0][1]
    assert '_wake' not in outbox
    assert (outbox['dispatch'] is not None) == bound
    assert enqueue.call_count == int(bound)
    session.guard.assert_called_once_with(transaction, ['c'])
    session.receipt.return_value = {'state': 'ready'}
    store.mark_enrichment('segment', binding, 1, 'c', 'en', policy=ProjectionPolicy())
    assert not client.transactions[1].sets
    assert enqueue.call_count == int(bound)
    assert (
        client.collection(reprocess.COLLECTION)
        .document(reprocess.key(binding.owner_id, 'c'))
        .get()
        .to_dict()['version']
        == 1
    )


def test_late_follow_up_does_not_reopen_parked_notes_for_old_text(binding, monkeypatch):
    """Week-old text leaves the age-gated row parked; new text still reopens it with a full window."""
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
    from utils.sync import reprocess

    monkeypatch.setenv('ENRICHMENT_MAX_AGE_HOURS', '72')
    written, now = 1_000_000.0, 1_000_000.0 + 7 * 86400
    client = StrictFirestore()
    store = ProjectionStore(Mock(client=client))
    row_id = reprocess.key(binding.owner_id, 'c')
    parked = {'uid': binding.owner_id, 'conversation_id': 'c', 'version': 1, 'dormant': True, 'age_gate_parked': True}
    client.collection(reprocess.COLLECTION).document(row_id).create(parked)
    session = Mock(job={'priority': 0}, ledger={})
    monkeypatch.setattr(store, 'session', lambda *a, **k: session)
    monkeypatch.setattr(store, 'run', lambda operation, **kwargs: operation(client.transaction()))
    monkeypatch.setattr(reprocess, 'owns_runtime', lambda: True)
    wake = Mock()
    monkeypatch.setattr(reprocess, '_enqueue', wake)

    def follow_up(persisted_at):
        session.receipt.return_value = {'state': 'persisted', 'persisted_at': persisted_at}
        store.mark_enrichment('segment', binding, now, 'c', 'en', policy=ProjectionPolicy())
        return client.collection(reprocess.COLLECTION).document(row_id).get().to_dict()

    assert follow_up(written) == parked
    wake.assert_not_called()
    row = follow_up(now - 3600)
    assert row['version'] == 2 and not row['age_gate_parked'] and row['age_gate_reopened_at'] == now


@pytest.mark.parametrize('invalid_field', ['audience', 'invoker_sa'])
def test_projection_cannot_override_mark_with_poison_backfill_binding(binding, monkeypatch, invalid_field):
    from database.batch_pipeline_projection import ProjectionBlocked
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
    from utils.sync import reprocess

    client = StrictFirestore()
    store = ProjectionStore(Mock(client=client))
    session = Mock()
    session.job = {'priority': 1}
    session.receipt.return_value = {'state': 'persisted'}
    monkeypatch.setattr(store, 'session', lambda *a, **k: session)
    monkeypatch.setattr(store, 'run', lambda operation, **kwargs: operation(client.transaction()))
    monkeypatch.setattr(reprocess, 'owns_runtime', lambda: True)
    monkeypatch.setenv('SYNC_BACKFILL_ROUTING_ENABLED', 'true')
    monkeypatch.setenv('SYNC_BACKFILL_TASKS_QUEUE', 'sync-backfill')
    monkeypatch.setenv('SYNC_BACKFILL_TASKS_HANDLER_URL', 'https://backfill.invalid/v2/sync-jobs/run')
    monkeypatch.setenv('SYNC_BACKFILL_TASKS_OIDC_AUDIENCE', 'https://backfill.invalid/v2/sync-jobs/run')
    monkeypatch.setenv('SYNC_TASKS_INVOKER_SA', 'invoker@example.invalid')
    monkeypatch.setenv(
        'SYNC_BACKFILL_TASKS_OIDC_AUDIENCE' if invalid_field == 'audience' else 'SYNC_TASKS_INVOKER_SA',
        'https://sibling.invalid/v2/sync-jobs/run' if invalid_field == 'audience' else '',
    )
    with pytest.raises(ProjectionBlocked, match='complete backfill'):
        store.mark_enrichment('segment', binding, 0, 'c', 'en', policy=ProjectionPolicy())
    assert not client.transactions[0].sets
    session.write_receipt.assert_not_called()


@pytest.mark.parametrize(
    'flag', ['SYNC_ASSIGNMENT_CONTENTION_RETRY_ENABLED', 'BATCH_PIPELINE_PROJECTION_CONTENTION_ENABLED']
)
def test_batch_contention_control_retries_projection_transactions(monkeypatch, flag):
    from database import firestore_transaction_retry

    monkeypatch.delenv('SYNC_ASSIGNMENT_CONTENTION_RETRY_ENABLED', raising=False)
    monkeypatch.delenv('BATCH_PIPELINE_PROJECTION_CONTENTION_ENABLED', raising=False)
    monkeypatch.setenv(flag, 'true')
    actual = firestore_transaction_retry.run_with_transaction_contention_retry
    monkeypatch.setattr(
        firestore_transaction_retry,
        'run_with_transaction_contention_retry',
        lambda *args, **kwargs: actual(*args, **kwargs, sleep=lambda _: None),
    )
    client = Mock()
    client.transaction.side_effect = [object(), object()]
    operation = Mock(side_effect=[Aborted('synthetic'), 'persisted'])
    assert (
        ProjectionStore(Mock(client=client)).run(
            operation, policy=resolve_stage_policy('synthetic-owner', 'projection')
        )
        == 'persisted'
    )
    assert operation.call_count == 2


@pytest.fixture
def claim_redis(monkeypatch):
    import fakeredis
    from database import batch_pipeline_projection_claim as claims

    redis = fakeredis.FakeRedis()
    redis.eval('return 1', 0)  # Load the Lua emulator in harness setup.
    claims._redis_client.cache_clear()
    factory = Mock(return_value=redis)
    monkeypatch.setattr(claims.redis_db, 'create_bounded_redis_client', factory)
    try:
        yield redis
        factory.assert_called_once_with(1.0)
    finally:
        claims._redis_client.cache_clear()


def test_owner_claim_is_shared_token_fenced_with_bounded_ttl(monkeypatch, claim_redis):
    from database import batch_pipeline_projection_claim as claims

    redis = claim_redis
    with claims.projection_claim('synthetic', 'owner') as first:
        assert first
        assert 0 < redis.ttl('batch_projection:synthetic:owner') <= claims.LEASE_SECONDS
        with claims.projection_claim('synthetic', 'owner') as second:
            assert not second
        # A timed-out caller must never release the replacement's token.
        redis.set('batch_projection:synthetic:owner', 'replacement', ex=300)
    assert redis.get('batch_projection:synthetic:owner') == b'replacement'
    redis.delete('batch_projection:synthetic:owner')
    with pytest.raises(RuntimeError):
        with claims.projection_claim('synthetic', 'owner') as acquired:
            assert acquired
            raise RuntimeError('synthetic interruption')
    assert not redis.exists('batch_projection:synthetic:owner')


def test_late_writer_after_claim_takeover_replays_receipt_and_keeps_replacement_claim(monkeypatch, claim_redis):
    """A writer whose advisory claim expired mid-flight cannot corrupt projection.

    The claim is advisory and never a mutation fence: the Firestore projection
    receipts are. Writer A's lease expires, writer B takes the same owner claim
    and commits the segment. A's late transaction body must fence on B's
    committed receipt (ProjectionReplay, nothing staged), its completion must
    replay B's committed result without a write, and A's token-fenced release
    must never evict B's live claim.
    """
    import contextlib
    from dataclasses import asdict
    from types import SimpleNamespace

    from database import batch_pipeline_projection_claim as claims
    from database.batch_pipeline_projection import ProjectionReplay
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
    from utils.batch_pipeline.contracts import WorkItem, Priority
    from utils.batch_pipeline.scheduler import owner_key

    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')  # unprefixed production ledger name, entirely in memory
    monkeypatch.delenv('SYNC_ASSIGNMENT_CONTENTION_RETRY_ENABLED', raising=False)
    monkeypatch.delenv('BATCH_PIPELINE_PROJECTION_CONTENTION_ENABLED', raising=False)
    monkeypatch.setattr('database.batch_pipeline_projection.writing', lambda *a, **k: contextlib.nullcontext())
    uid, sid, namespace = 'synthetic-owner', 'segment', 'batch_pipeline_dev'
    binding = ProjectionBinding(uid, 'job', 'content', (sid,))
    work = WorkItem(sid, uid, 1000.0, 'gs://synthetic/segment#1', 30, Priority.DEEP, privacy_generation=0)
    result = {'outcome': 'success'}
    committed = {'state': 'ready', 'conversation_id': 'synthetic-b-conversation', 'created': True, 'speech_seconds': 4}
    ledger_result = {'failed_segments': 0, 'total_segments': 1, 'errors': [], 'outcome': 'success'}
    key = owner_key(uid)
    client = StrictFirestore(
        {
            ('users', uid): {'data_protection_level': 'standard'},
            ('users', uid, 'conversations', committed['conversation_id']): {'id': committed['conversation_id']},
            (f'{namespace}_jobs', sid): {**asdict(work), 'projection_binding': asdict(binding), 'result': result},
            # Writer B's committed projection receipt is already durable here.
            (f'{namespace}_results', sid): {
                'protocol_version': 1,
                'segment_id': sid,
                'owner_key': key,
                'capture_at': work.capture_at,
                'previous_segment_id': None,
                'result': result,
                'projection_state': 'ready',
                'projection': committed,
            },
            (f'{namespace}_owners', key): {'projection_watermark': sid},
            ('users', uid, 'sync_content_ledger', binding.content_id): {
                'dispatch_protocol': 'batch_v1',
                'status': 'completed',
                'job_id': binding.job_id,
                'batch_pipeline': {'protocol_version': 1, 'namespace': namespace, 'segment_ids': [sid]},
                'result': ledger_result,
            },
        }
    )
    store = ProjectionStore(SimpleNamespace(client=client, namespace=namespace))
    store.policy = lambda _: ProjectionPolicy()
    claim_key = f'batch_projection:{namespace}:{key}'

    with claims.projection_claim(namespace, key) as writer_a:
        assert writer_a
        # The Redis TTL expires A's lease; writer B takes the same owner claim.
        claim_redis.delete(claim_key)
        claim_redis.set(claim_key, b'writer-b-token', ex=claims.LEASE_SECONDS)

        # A's late assignment body (the before_assign fence) replays B's
        # committed receipt instead of appending again.
        session = store.session(sid, binding, 2.0, policy=ProjectionPolicy())
        transaction = client.transaction()
        with pytest.raises(ProjectionReplay) as replay:
            session.prepare(transaction)
        assert replay.value.receipt == committed
        assert not transaction.sets and not transaction.updates

        # A's late completion replays B's committed result without a write.
        accounting = {
            'seconds': 4,
            'source': 'sync_fresh',
            'updates': {},
            'hour': '',
            'completed': True,
            'charged': 0.0,
            'steps': [0.0],
            'step_times': [],
        }
        assert store.complete(sid, binding, 2.0, accounting, policy=ProjectionPolicy()) == ledger_result
        late = client.transactions[-1]
        assert not late.sets and not late.updates
        assert client.rows[(f'{namespace}_results', sid)]['projection'] == committed

    # A's token-fenced release never evicts writer B's live claim.
    assert claim_redis.get(claim_key) == b'writer-b-token'


def test_claim_redis_unavailable_keeps_firestore_as_authority(monkeypatch):
    import time as real_time

    from database import batch_pipeline_projection_claim as claims
    from database import firestore_transaction_retry

    redis = Mock()
    redis.set.side_effect = ConnectionError('synthetic')
    monkeypatch.setattr(claims, '_redis_client', lambda: redis)
    with claims.projection_claim('synthetic', 'owner') as acquired:
        assert acquired
        # The fail-open path carries the same local lease budget: without it,
        # its retries would fall back to the attempt count with no wall-time
        # bound at all.
        now = real_time.monotonic()
        deadline = firestore_transaction_retry._retry_deadline.get()
        assert claims.LEASE_SECONDS - 5 < deadline - now <= claims.LEASE_SECONDS
    assert firestore_transaction_retry._retry_deadline.get() is None


def test_claim_scopes_the_transaction_retry_deadline_to_its_full_lease(claim_redis):
    import time as real_time

    from database import batch_pipeline_projection_claim as claims
    from database import firestore_transaction_retry

    with claims.projection_claim('synthetic', 'owner'):
        now = real_time.monotonic()
        deadline = firestore_transaction_retry._retry_deadline.get()
        # Anchored at claim start over the full lease — never lease minus a
        # margin, which suppressed the claim's first transaction.
        assert claims.LEASE_SECONDS - 5 < deadline - now <= claims.LEASE_SECONDS
    assert firestore_transaction_retry._retry_deadline.get() is None


def test_claim_lease_runs_the_first_chain_and_bounds_the_storm(monkeypatch, claim_redis):
    import time as real_time
    from functools import partial

    from database import batch_pipeline_projection_claim as claims
    from database import firestore_transaction_retry
    from database.firestore_transaction_retry import (
        FIRESTORE_TRANSACTION_CHAIN_SECONDS,
        FirestoreContentionExhausted,
    )

    EXPIRED = 'The referenced transaction has expired or is no longer valid.'

    class Clock:
        """One time base for the claim's lease anchor and the retry gates."""

        def __init__(self):
            self.now = real_time.monotonic()

        def monotonic(self):
            return self.now

        def sleep(self, seconds):
            self.now += seconds

    monkeypatch.delenv('SYNC_ASSIGNMENT_CONTENTION_RETRY_ENABLED', raising=False)
    monkeypatch.setenv('SYNC_ASSIGNMENT_CONTENTION_RETRY_ENABLED', 'true')
    clock = Clock()
    actual = firestore_transaction_retry.run_with_transaction_contention_retry
    # Production retry configuration: no estimate override and no clock
    # shortcut beyond the shared time base.
    monkeypatch.setattr(
        firestore_transaction_retry,
        'run_with_transaction_contention_retry',
        partial(actual, sleep=clock.sleep, random_value=lambda: 0, monotonic=clock.monotonic),
    )
    client = Mock()
    store = ProjectionStore(Mock(client=client))
    policy = resolve_stage_policy('synthetic-owner', 'projection')
    calls = []

    # Real work time (> the 30 s reserve floor) passes between claim
    # acquisition and helper entry; the first transaction still runs and fast
    # Aborted contention spends the five-attempt cap inside the lease.
    def fast_aborted(transaction):
        calls.append(transaction)
        clock.now += 0.01
        raise Aborted('synthetic contention')

    claim_started = clock.monotonic()
    with claims.projection_claim('synthetic', 'owner', monotonic=clock.monotonic) as acquired:
        assert acquired
        clock.now += 31.0
        with pytest.raises(FirestoreContentionExhausted) as raised:
            store.run(fast_aborted, policy=policy)
        assert raised.value.reason == 'attempts_exhausted'
        assert len(calls) == 5
    assert clock.monotonic() - claim_started <= claims.LEASE_SECONDS

    # A chain that consumed real time raises the next reserve (270 s x 1.5),
    # so an expired-chain storm stops inside the accepted bound: the lease
    # plus one in-flight chain the helper cannot stop.
    calls.clear()

    def slow_expired(transaction):
        calls.append(transaction)
        clock.now += FIRESTORE_TRANSACTION_CHAIN_SECONDS
        raise InvalidArgument(EXPIRED)

    claim_started = clock.monotonic()
    with claims.projection_claim('synthetic', 'owner', monotonic=clock.monotonic) as acquired:
        assert acquired
        clock.now += 31.0
        with pytest.raises(FirestoreContentionExhausted) as raised:
            store.run(slow_expired, policy=policy)
        assert raised.value.reason == 'deadline_exhausted'
        assert len(calls) == 1
    assert clock.monotonic() - claim_started <= claims.LEASE_SECONDS + FIRESTORE_TRANSACTION_CHAIN_SECONDS


def test_default_off_projection_uses_one_existing_read_and_no_claim(monkeypatch):
    from types import SimpleNamespace
    from utils.batch_pipeline import projection

    monkeypatch.delenv('BATCH_PIPELINE_PROJECTION_CONTENTION_ENABLED', raising=False)
    claim = Mock(side_effect=AssertionError('dark flag touched Redis'))
    monkeypatch.setattr(projection, 'projection_claim', claim)
    projector = projection.Projector(Mock(), Mock())
    projector.store = Mock()
    job, entry, binding = (
        {'policy_parts': {'projection': ProjectionPolicy().to_dict()}},
        {},
        SimpleNamespace(owner_id='synthetic-owner', policy=BatchUnitPolicy()),
    )
    projector.store.read.return_value = (job, entry, binding)
    projector._project = Mock(return_value={'outcome': 'success'})
    assert projector.project('synthetic-segment') == {'outcome': 'success'}
    projector.store.read.assert_called_once_with('synthetic-segment')
    projector._project.assert_called_once_with('synthetic-segment', job, entry, binding, hint=None)
    claim.assert_not_called()


def test_dark_control_preserves_empty_race_failure_boundary(monkeypatch, binding):
    monkeypatch.setenv('BATCH_PIPELINE_SILENCE_READ_SKIP_ENABLED', 'false')
    from dataclasses import asdict
    from utils.batch_pipeline.contracts import WorkItem, Priority
    from utils.batch_pipeline.projection import Projector
    from database.batch_pipeline_projection import ProjectionReplay

    monkeypatch.delenv('BATCH_PIPELINE_PROJECTION_CONTENTION_ENABLED', raising=False)
    projector = Projector(Mock(), Mock())
    projector.store = Mock()
    projector.store.session.return_value.persist_empty.side_effect = ProjectionReplay({'state': 'persisted'})
    item = WorkItem('segment', binding.owner_id, 0, 'gs://synthetic/audio', 1, Priority.DEEP)
    with pytest.raises(ProjectionReplay):
        projector._project(
            'segment',
            {**asdict(item), 'policy_parts': {'projection': ProjectionPolicy().to_dict()}},
            {'result': {'outcome': 'silence'}},
            binding,
        )
    projector.store.complete.assert_not_called()


@pytest.mark.parametrize(
    'flag', ['SYNC_ASSIGNMENT_CONTENTION_RETRY_ENABLED', 'BATCH_PIPELINE_PROJECTION_CONTENTION_ENABLED']
)
def test_contention_control_retains_existing_expired_transaction_restart(monkeypatch, flag):
    monkeypatch.delenv('SYNC_ASSIGNMENT_CONTENTION_RETRY_ENABLED', raising=False)
    monkeypatch.delenv('BATCH_PIPELINE_PROJECTION_CONTENTION_ENABLED', raising=False)
    monkeypatch.setenv(flag, 'true')
    client = Mock()
    client.transaction.side_effect = [object(), object()]
    operation = Mock(
        side_effect=[InvalidArgument('The referenced transaction has expired or is no longer valid'), 'persisted']
    )
    assert (
        ProjectionStore(Mock(client=client)).run(
            operation, policy=resolve_stage_policy('synthetic-owner', 'projection')
        )
        == 'persisted'
    )
    assert operation.call_count == client.transaction.call_count == 2
    assert operation.call_args_list[0] != operation.call_args_list[1]


def test_projection_bridge_superseded_keeps_the_receipt_canonical(binding, monkeypatch, caplog):
    from utils.sync.assignment_errors import SyncAssignmentSuperseded

    projector = projection.Projector(Mock(), Mock(), playback=Mock())
    monkeypatch.setattr(projector.store, 'settle_deleted_output', Mock())
    mark = Mock()
    monkeypatch.setattr(projector.store, 'mark_enrichment', mark)
    monkeypatch.setattr(
        bridge,
        'finish_sync_bridges',
        Mock(side_effect=SyncAssignmentSuperseded('sync anchor is user managed')),
    )
    receipt = {
        'state': 'persisted',
        'conversation_id': 'managed',
        'audio_required': False,
        'enrichment_required': True,
        'language': 'en',
    }
    policy = resolve_stage_policy(binding.owner_id, 'projection')

    with caplog.at_level(logging.DEBUG, logger=projection.__name__):
        projector.finish_part(Mock(), binding, receipt, None, policy=policy)

    assert 'event=batch_projection action=bridge outcome=superseded' in caplog.text
    # The assignment already committed: follow-up stays on its own canonical.
    mark.assert_called_once()
    assert mark.call_args.args[3] == 'managed'


@pytest.mark.parametrize('engine', ['go', 'pending'])
def test_projection_bridge_refuses_foreign_target_before_followup(binding, monkeypatch, engine):
    from utils.sync import processing_hold

    projector = projection.Projector(Mock(), Mock(), playback=Mock())
    monkeypatch.setattr(projector.store, 'settle_deleted_output', Mock())
    monkeypatch.setattr(projector.store, 'mark_enrichment', Mock())
    receipt = {'state': 'persisted', 'conversation_id': 'donor', 'audio_required': True, 'enrichment_required': True}
    read = Mock(
        side_effect=[
            {'deleted': True, 'sync_merged_into': 'target'},
            {'finalization_engine': engine, 'finalization_owner_epoch': 1},
        ]
    )
    monkeypatch.setattr(bridge, 'read_metadata', read)
    policy = resolve_stage_policy(binding.owner_id, 'projection')

    with pytest.raises(processing_hold.ProcessingDeferred, match='finalization_owned_elsewhere'):
        projector.finish_part(Mock(), binding, receipt, None, policy=policy)

    assert [call.args[2] for call in read.call_args_list] == ['donor', 'target']
    projector.playback.assert_not_called()
    projector.store.mark_enrichment.assert_not_called()


@pytest.mark.parametrize('enabled', [False, True])
def test_phase_timing_preserves_playback_retry_and_never_logs_private_error(binding, monkeypatch, caplog, enabled):

    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_TIMING_ENABLED', str(enabled).lower())
    policy = resolve_stage_policy(binding.owner_id, 'projection')
    monkeypatch.setattr(bridge, 'finish_sync_bridges', lambda *_, **kw: 'synthetic-conversation')
    playback = Mock(side_effect=ValueError('private-error-must-never-be-logged'))
    projector = projection.Projector(Mock(), Mock(), playback=playback)
    monkeypatch.setattr(projector.store, 'settle_deleted_output', Mock())
    receipt = {
        'state': 'persisted',
        'conversation_id': 'synthetic-conversation',
        'audio_required': True,
        'enrichment_required': True,
    }
    mark = Mock()
    monkeypatch.setattr(projector.store, 'mark_enrichment', mark)
    with caplog.at_level(logging.INFO, logger=projection.__name__):
        with pytest.raises(ValueError, match='private-error'):
            projector.finish_part(Mock(), binding, receipt, None, policy=policy)
    mark.assert_not_called()  # Playback failure retains its durable retry obligation.
    text = caplog.text
    assert 'private-error-must-never-be-logged' not in text
    assert 'synthetic-conversation' not in text
    if enabled:
        assert 'phase=bridge outcome=completed elapsed_ms=' in text
        assert 'phase=playback outcome=started' in text
        assert 'phase=playback outcome=error elapsed_ms=' in text
        assert 'exception_type=ValueError' in text
    else:
        assert 'event=batch_projection_phase' not in text


@pytest.mark.parametrize(
    'percent,key,expected', [('0', 'unit', False), ('1', 'in', True), ('1', 'out', False), ('100', 'out', True)]
)
def test_phase_sampling_keeps_pairs_and_unsampled_errors(monkeypatch, caplog, percent, key, expected):
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_PHASE_SAMPLE_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_PHASE_SAMPLE_PERCENT', percent)
    cohort = Mock(side_effect=lambda unit, _: 0.5 if unit == 'in' else 1.5)
    monkeypatch.setattr(projection, 'cohort_bucket', cohort)
    policy = Mock(projection_timing=True)

    with caplog.at_level(logging.INFO, logger=projection.__name__):
        with projection.projection_phase('test_success', policy, unit_key=key):
            pass
        with pytest.raises(ValueError):
            with projection.projection_phase('test_failure', policy, unit_key=key):
                raise ValueError('private')
        monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_PHASE_SAMPLE_ENABLED', 'false')
        with projection.projection_phase('test_rollback', policy, unit_key=key):
            pass

    assert ('phase=test_success outcome=started' in caplog.text) is expected
    assert ('phase=test_success outcome=completed' in caplog.text) is expected
    assert 'phase=test_failure outcome=error' in caplog.text
    assert 'private' not in caplog.text
    assert 'phase=test_rollback outcome=started' in caplog.text
    assert 'phase=test_rollback outcome=completed' in caplog.text
    assert cohort.call_count == (2 if percent == '1' else 0)


@pytest.mark.parametrize('finish', [False, True])
@pytest.mark.parametrize('failure', ['superseded', 'conflict'])
def test_assignment_supersession_settles_part_but_conflicts_still_retry(binding, monkeypatch, finish, failure):
    from utils.batch_pipeline.contracts import WorkItem, Priority
    from utils.sync.assignment_errors import SyncAssignmentSuperseded, SyncAssignmentConflict

    item = WorkItem('segment', binding.owner_id, 0, 'gs://synthetic/audio', 1, Priority.DEEP)
    payload = {
        'words': [{'word': 'Fixture.', 'timestamp': [0, 1]}],
        'audio_seconds': 1,
        'speech_seconds': 1,
        'diarization': {'turns': []},
    }
    projector = projection.Projector(Mock(), Mock(return_value=payload))
    projector.store = Mock()
    session = projector.store.session.return_value
    receipt = {'state': 'ready', 'disposition': 'superseded', 'conversation_id': None, 'speech_seconds': 0.0}
    session.persist_empty.return_value = receipt
    projector.finish_part = Mock()
    monkeypatch.setattr(
        projection,
        'build_incoming',
        lambda *a, **k: {
            'started_at': Mock(timestamp=lambda: 0),
            'finished_at': Mock(timestamp=lambda: 1),
            'transcript_segments': [{'speaker_id_scope': 'sync:fixture'}],
        },
    )
    monkeypatch.setattr(projection.conversations_db, 'get_closest_conversation_to_timestamps', lambda *a: None)
    error = (
        SyncAssignmentSuperseded('private fixture reason')
        if failure == 'superseded'
        else SyncAssignmentConflict('fixture')
    )
    assign = Mock(side_effect=error)
    monkeypatch.setattr(projection.conversations_db, 'assign_sync_conversation', assign)
    if failure == 'conflict':
        with pytest.raises(SyncAssignmentConflict):
            projector.assign_parts(item, {'result': {'result_uri': 'fixture'}}, binding, finish=finish)
        session.persist_empty.assert_not_called()
    else:
        projector.assign_parts(item, {'result': {'result_uri': 'fixture'}}, binding, finish=finish)
        session.persist_empty.assert_called_once_with(superseded=True)
        assert session.speech_seconds == session.total_speech_seconds == 1
        assert projector.finish_part.call_count == int(finish)


def test_supersession_losing_assignment_race_preserves_committed_receipt(binding):
    from database.batch_pipeline_projection import ProjectionReplay

    projector = projection.Projector(Mock(), Mock())
    winner = {'state': 'persisted', 'conversation_id': 'synthetic-winner', 'speech_seconds': 4}
    session = Mock()
    session.persist_empty.side_effect = ProjectionReplay(winner)
    assert projector.supersede(session) == winner


def test_supersession_cannot_bypass_privacy_fence(binding):
    from database.batch_pipeline_privacy import BatchPrivacyBlocked

    projector = projection.Projector(Mock(), Mock())
    session = Mock()
    session.persist_empty.side_effect = BatchPrivacyBlocked('privacy_generation_changed')
    with pytest.raises(BatchPrivacyBlocked):
        projector.supersede(session)


@pytest.mark.parametrize(
    'source',
    [
        'live',
        'donor_only',
        'output_only',
        'direct_deleted',
        'redirect_deleted',
        'soft_deleted',
        'retained',
        'retained_sync',
    ],
)
def test_privacy_disposition_requires_transactional_input_tombstone_proof(binding, source, monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_SOURCE_DELETED_ENABLED', 'false')
    monkeypatch.setenv('OMI_ENV_STAGE', 'local')
    client = StrictFirestore()
    store = ProjectionStore(SimpleNamespace(client=client, namespace='batch_privacy_proof'))
    user = client.collection('users').document(binding.owner_id)
    user.create({'data_protection_level': 'standard'})
    cid = chunk_identity(binding.owner_id, binding.source, binding.client_device_id, binding.is_locked, 1000)
    if source in {'retained', 'retained_sync'}:
        binding = replace(
            binding,
            native_record=source == 'retained',
            record_origin=source == 'retained_sync',
            target_conversation_id='capture',
        )
        user.collection('conversations').document('capture').create({'retained_without_transcription_at': None})
    if source == 'direct_deleted':
        user.collection('deleted_conversations').document(cid).create({'deleted': True})
    elif source == 'redirect_deleted':
        user.collection('conversations').document(cid).create({'deleted': True, 'sync_merged_into': 'deleted-survivor'})
        user.collection('deleted_conversations').document('deleted-survivor').create({'deleted': True})
    elif source == 'soft_deleted':
        user.collection('conversations').document(cid).create({'deleted': True})
    elif source in {'donor_only', 'output_only'}:
        user.collection('deleted_conversations').document('unrelated-donor').create({'deleted': True})
    result = {'outcome': 'success', 'result_uri': 'gs://synthetic/result'}
    store.ref('jobs', 'segment').create(
        {
            'projection_binding': asdict(binding),
            'owner_id': binding.owner_id,
            'capture_at': 1000,
            'privacy_generation': 0,
            'result': result,
            **({'conversation_ids': ['unrelated-donor']} if source == 'output_only' else {}),
        }
    )
    store.ref('results', 'segment').create(
        {
            'owner_key': owner_key(binding.owner_id),
            'protocol_version': 1,
            'segment_id': 'segment',
            'capture_at': 1000,
            'previous_segment_id': None,
            'result': result,
        }
    )
    store.ref('owners', owner_key(binding.owner_id)).create({'projection_watermark': None})
    sync_content_ledger_ref(client, binding.owner_id, binding.content_id).create(
        {
            'dispatch_protocol': 'batch_v1',
            'status': 'processing',
            'job_id': binding.job_id,
            'batch_pipeline': {'protocol_version': 1, 'namespace': store.store.namespace, 'segment_ids': ['segment']},
        }
    )
    session = store.session('segment', binding, 10000, policy=ProjectionPolicy())
    transaction = client.transaction()
    before = deepcopy(client.rows)
    if source in {'retained', 'retained_sync'}:
        with pytest.raises(projection.ProjectionBlocked, match='retained without transcription'):
            session.prepare(transaction)
        assert client.rows == before
        return
    if source == 'output_only':
        session.prepare(transaction)
        assert client.rows == before
        transaction = client.transaction()
    if source in {'direct_deleted', 'redirect_deleted'}:
        session.prepare(transaction, privacy_deleted=True)
        receipt = session.persist(transaction, superseded=True, privacy_deleted=True)
        assert receipt['privacy_reason'] == 'conversation_deleted' and receipt['speech_seconds'] == 0
        assert store.projection_watermark(owner_key(binding.owner_id)) == 'segment'
    else:
        with pytest.raises(projection.ProjectionBlocked, match='requires a source deletion tombstone'):
            session.prepare(transaction, privacy_deleted=True)
        assert client.rows == before


@pytest.mark.parametrize('deleted', [False, True])
def test_separate_output_guards_preserve_distinct_document_budget(binding, deleted, monkeypatch):
    from database.batch_pipeline_privacy import BatchPrivacyBlocked

    monkeypatch.setenv('OMI_ENV_STAGE', 'local')
    client = StrictFirestore()
    store = ProjectionStore(SimpleNamespace(client=client, namespace='batch_privacy_budget'))
    user = client.collection('users').document(binding.owner_id)
    user.create({'data_protection_level': 'standard'})
    session = store.session('segment', binding, 10000, policy=ProjectionPolicy())
    session._privacy_fence_ids = set()  # The grouped input/output prepare phase.
    transaction = client.transaction()
    for index in range(256):
        cid = f'output-{index}'
        if deleted:
            user.collection('deleted_conversations').document(cid).create({'deleted': True})
            with pytest.raises(BatchPrivacyBlocked, match='conversation_deleted'):
                session.guard(transaction, [cid])
        else:
            session.guard(transaction, [cid])
    # Rechecking a previously seen source does not consume another slot.
    if deleted:
        with pytest.raises(BatchPrivacyBlocked, match='conversation_deleted'):
            session.guard(transaction, ['output-0'])
    else:
        session.guard(transaction, ['output-0'])
    with pytest.raises(BatchPrivacyBlocked, match='conversation_fence_budget'):
        session.guard(transaction, ['later-input'])
    session._privacy_fence_ids = None  # Later validate_plan keeps its existing budget.
    session.guard(transaction, ['later-input'])


@pytest.mark.parametrize('case', ['allowed', 'deleted', 'budget'])
def test_decision_only_guard_checks_capture_source_and_counts_it_in_prepare(binding, monkeypatch, case):
    from database.batch_pipeline_privacy import BatchPrivacyBlocked

    monkeypatch.setenv('OMI_ENV_STAGE', 'local')
    client = StrictFirestore()
    store = ProjectionStore(SimpleNamespace(client=client, namespace='batch_capture_source_privacy'))
    user = client.collection('users').document(binding.owner_id)
    user.create({'data_protection_level': 'standard'})
    session = store.session('segment', binding, 10000, policy=ProjectionPolicy())
    session.job['capture_source_conversation_id'] = 'capture-source'
    session._privacy_fence_ids = {f'prior-{index}' for index in range(255)} if case == 'budget' else set()
    if case == 'deleted':
        user.collection('deleted_conversations').document('capture-source').create({'deleted': True})
    transaction = client.transaction()
    if case == 'allowed':
        session.guard(transaction, ['output'])
    else:
        reason = 'conversation_deleted' if case == 'deleted' else 'conversation_fence_budget'
        with pytest.raises(BatchPrivacyBlocked, match=reason):
            session.guard(transaction, ['output'])
    assert {'capture-source', 'output'} <= session._privacy_fence_ids


def test_prepare_fence_counts_redirect_survivors_across_guards(binding, monkeypatch):
    """Two redirect chains each fit the per-call cap, together they must not."""
    from database.batch_pipeline_privacy import BatchPrivacyBlocked

    monkeypatch.setenv('OMI_ENV_STAGE', 'local')
    client = StrictFirestore()
    store = ProjectionStore(SimpleNamespace(client=client, namespace='batch_privacy_hops'))
    user = client.collection('users').document(binding.owner_id)
    user.create({'data_protection_level': 'standard'})

    def chain(prefix, hops):
        for index in range(hops):
            user.collection('conversations').document(f'{prefix}-{index}').create(
                {'deleted': True, 'sync_merged_into': f'{prefix}-{index + 1}'}
            )
        user.collection('conversations').document(f'{prefix}-{hops}').create({})

    chain('first', 129)  # 130 distinct documents: under the walk's per-call cap
    chain('second', 129)
    session = store.session('segment', binding, 10000, policy=ProjectionPolicy())
    session._privacy_fence_ids = set()
    transaction = client.transaction()
    session.guard(transaction, ['first-0'])
    with pytest.raises(BatchPrivacyBlocked, match='conversation_fence_budget'):
        session.guard(transaction, ['second-0'])
    assert len(session._privacy_fence_ids) == 260


def test_prepare_fence_counts_blocked_redirect_prefixes_across_guards(binding, monkeypatch):
    """A deletion refusal still charges every redirect row read to the prepare."""
    from database.batch_pipeline_privacy import BatchPrivacyBlocked

    monkeypatch.setenv('OMI_ENV_STAGE', 'local')
    client = StrictFirestore()
    store = ProjectionStore(SimpleNamespace(client=client, namespace='batch_privacy_blocked_hops'))
    user = client.collection('users').document(binding.owner_id)
    user.create({'data_protection_level': 'standard'})

    def blocked_chain(prefix, redirects):
        for index in range(redirects):
            user.collection('conversations').document(f'{prefix}-{index}').create(
                {'deleted': True, 'sync_merged_into': f'{prefix}-{index + 1}'}
            )
        target = f'{prefix}-{redirects}'
        user.collection('deleted_conversations').document(target).create({'deleted': True})

    blocked_chain('first', 126)  # 126 conversation rows plus the refusing tombstone ID = 127
    blocked_chain('second', 129)  # 129 rows plus the refusing tombstone ID = 130; aggregate = 257
    session = store.session('segment', binding, 10000, policy=ProjectionPolicy())
    session._privacy_fence_ids = set()
    transaction = client.transaction()

    with pytest.raises(BatchPrivacyBlocked, match='conversation_deleted'):
        session.guard(transaction, ['first-0'])
    assert len(session._privacy_fence_ids) == 127

    with pytest.raises(BatchPrivacyBlocked, match='conversation_fence_budget'):
        session.guard(transaction, ['second-0'])
    assert len(session._privacy_fence_ids) == 257


@pytest.mark.parametrize('reason', ['conversation_fence_budget', 'conversation_deleted', 'private-text-not-a-reason'])
def test_assignment_privacy_fence_logs_bounded_reason(binding, monkeypatch, caplog, reason):
    from database.batch_pipeline_privacy import BatchPrivacyBlocked
    from utils.batch_pipeline.contracts import WorkItem, Priority

    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_CONTENTION_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_TIMING_ENABLED', 'true')
    policy = resolve_stage_policy(binding.owner_id, 'projection')
    item = WorkItem('segment', binding.owner_id, 0, 'gs://synthetic/audio', 1, Priority.DEEP)
    payload = {
        'words': [{'word': 'Fixture.', 'timestamp': [0, 1]}],
        'audio_seconds': 1,
        'speech_seconds': 1,
        'diarization': {'turns': []},
    }
    projector = projection.Projector(Mock(), Mock(return_value=payload))
    projector.store = Mock()
    monkeypatch.setattr(
        projection,
        'build_incoming',
        lambda *a, **k: {
            'started_at': Mock(timestamp=lambda: 0),
            'finished_at': Mock(timestamp=lambda: 1),
            'transcript_segments': [{'speaker_id_scope': 'sync:fixture'}],
        },
    )
    monkeypatch.setattr(projection.conversations_db, 'get_closest_conversation_to_timestamps', lambda *a: None)
    monkeypatch.setattr(
        projection.conversations_db, 'assign_sync_conversation', Mock(side_effect=BatchPrivacyBlocked(reason))
    )
    session = projector.store.session.return_value
    session.persist_empty.return_value = {'state': 'ready', 'privacy_reason': 'conversation_deleted'}
    with caplog.at_level(logging.INFO):
        if reason == 'conversation_deleted':
            projector.assign_parts(item, {'result': {'result_uri': 'fixture'}}, binding, policy=policy)
            session.persist_empty.assert_called_once_with(superseded=True, privacy_deleted=True)
        else:
            with pytest.raises(BatchPrivacyBlocked):
                with projection.projection_phase('assignment', policy):
                    projector.assign_parts(item, {'result': {'result_uri': 'fixture'}}, binding, policy=policy)
    expected = reason if reason != 'private-text-not-a-reason' else 'unknown'
    text = caplog.text
    if reason == 'conversation_deleted':
        assert 'action=assignment outcome=privacy_terminal fence_reason=conversation_deleted' in text
        assert 'phase=assignment outcome=error' not in text
        assert text.count(f'fence_reason={expected}') == 1
    else:
        assert f'action=assignment outcome=error exception_type=BatchPrivacyBlocked fence_reason={expected}' in text
        assert 'phase=assignment outcome=error' in text
        assert text.count(f'fence_reason={expected}') == 2
    assert 'private-text' not in text
    assert binding.owner_id not in text


def test_non_privacy_errors_log_no_fence_reason(caplog):
    policy = Mock(projection_timing=True)
    with caplog.at_level(logging.INFO, logger=projection.__name__):
        with pytest.raises(ValueError):
            with projection.projection_phase('assignment', policy):
                raise ValueError('private')
    assert 'exception_type=ValueError' in caplog.text
    assert 'fence_reason' not in caplog.text


def test_split_rollover_enqueues_every_output_before_acknowledging_and_resumes(monkeypatch, binding):
    from utils.sync import reprocess

    client = StrictFirestore()
    store = ProjectionStore(Mock(client=client))
    receipt_ref = client.collection('receipts').document('segment')
    receipt_ref.create(
        {
            'state': 'persisted',
            'conversation_id': 'part-0',
            'size_rollover_outputs': [{'conversation_id': f'part-{i}', 'created': True} for i in range(3)],
        }
    )
    session = Mock(job={'priority': 0})
    session.prepare.side_effect = lambda transaction, **_: receipt_ref.get(transaction=transaction)
    session.guard.side_effect = lambda transaction, _: receipt_ref.get(transaction=transaction)
    session.receipt.side_effect = lambda: receipt_ref.get().to_dict()
    session.write_receipt.side_effect = lambda transaction, receipt: transaction.set(receipt_ref, receipt)
    monkeypatch.setattr(store, 'session', lambda *a, **k: session)
    monkeypatch.setattr(store, 'run', lambda operation, **kwargs: operation(client.transaction()))
    monkeypatch.setattr(reprocess, 'owns_runtime', lambda: True)
    monkeypatch.setenv('SYNC_TASKS_QUEUE', 'sync-jobs')
    monkeypatch.setenv('SYNC_TASKS_HANDLER_URL', 'https://fresh.invalid/v2/sync-jobs/run')
    monkeypatch.setenv('SYNC_TASKS_INVOKER_SA', 'invoker@example.invalid')
    calls = []

    def wake(row):
        calls.append(row['conversation_id'])
        if len(calls) == 1:
            assert receipt_ref.get().to_dict()['state'] == 'persisted'
            raise RuntimeError('interrupted after first durable enqueue')

    monkeypatch.setattr(reprocess, '_enqueue', wake)
    with pytest.raises(RuntimeError, match='interrupted'):
        store.mark_enrichment('segment', binding, 0, 'part-0', 'en', policy=ProjectionPolicy())
    store.mark_enrichment('segment', binding, 1, 'part-0', 'en', policy=ProjectionPolicy())
    assert calls == ['part-0', 'part-1', 'part-2']
    assert receipt_ref.get().to_dict()['state'] == 'ready'
    assert receipt_ref.get().to_dict()['size_rollover_enriched'] == calls
    assert all(
        client.collection(reprocess.COLLECTION).document(reprocess.key(binding.owner_id, cid)).get().exists
        for cid in calls
    )


def test_claim_peek_is_non_acquiring_and_observes_release(claim_redis):
    from database import batch_pipeline_projection_claim as claims

    assert not claims.projection_claim_held('synthetic', 'owner')
    assert not claim_redis.exists('batch_projection:synthetic:owner')
    with claims.projection_claim('synthetic', 'owner') as acquired:
        assert acquired and claims.projection_claim_held('synthetic', 'owner')
        assert not claims.projection_claim_held('different-stage', 'owner')
    assert not claims.projection_claim_held('synthetic', 'owner')


def test_claim_peek_error_fails_open(monkeypatch):
    from database import batch_pipeline_projection_claim as claims

    monkeypatch.setattr(claims, '_redis_client', Mock(side_effect=RuntimeError('synthetic outage')))
    assert claims.projection_claim_held('synthetic', 'owner') is False


def test_claim_peek_uses_only_get(monkeypatch):
    from database import batch_pipeline_projection_claim as claims
    from unittest.mock import call

    client = Mock()
    client.get.side_effect = [b'other-walker', None]
    monkeypatch.setattr(claims, '_redis_client', lambda: client)
    assert claims.projection_claim_held('synthetic', 'owner')
    assert not claims.projection_claim_held('synthetic', 'owner')
    assert client.method_calls == [
        call.get('batch_projection:synthetic:owner'),
        call.get('batch_projection:synthetic:owner'),
    ]


def _ledger_completion_store(client=None):
    store = ProjectionStore(SimpleNamespace(client=client or Mock(), namespace='synthetic'))
    store.policy = lambda _: ProjectionPolicy()
    store._mirror = lambda *args, **kwargs: None
    return store


def _recording_binding():
    return ProjectionBinding(
        'synthetic-owner', 'job', 'content', ('segment',), target_conversation_id='capture', record_origin=True
    )


def test_first_completion_writes_transcribed_on_the_completion_clock(monkeypatch):
    from database import pipeline_ledger

    writes = []
    monkeypatch.setattr(pipeline_ledger, 'advance', lambda *args, **kwargs: writes.append((args, kwargs)) or True)
    client = Mock()
    store = _ledger_completion_store(client)
    store.run = lambda operation, policy=None: ({'outcome': 'success'}, True, 4.5)
    accounting = {'seconds': 4.5, 'source_deleted': False}

    assert store.complete('segment', _recording_binding(), 1234.5, accounting)['outcome'] == 'success'

    ((args, kwargs),) = writes
    assert args == ('synthetic-owner', 'capture', pipeline_ledger.TRANSCRIBED)
    assert kwargs['now'] == 1234.5  # the completion clock, not the ledger-write time
    assert kwargs['speech_seconds'] == 4.5 and kwargs['has_speech'] is True
    assert kwargs['speech_basis'] == 'transcript'
    assert kwargs['firestore_client'] is client


def test_replayed_completion_does_not_write_a_second_transcription(monkeypatch):
    from database import pipeline_ledger

    writes = []
    monkeypatch.setattr(pipeline_ledger, 'advance', lambda *args, **kwargs: writes.append(args) or True)
    store = _ledger_completion_store()
    store.run = lambda operation, policy=None: ({'outcome': 'success'}, False, 4.5)

    assert store.complete('segment', _recording_binding(), 2.0, {'seconds': 4.5})['outcome'] == 'success'
    assert not writes


@pytest.mark.parametrize(
    'accounting,result',
    [({'seconds': 4.5, 'source_deleted': True}, {}), ({'seconds': 0.0}, {'reason_code': 'source_deleted'})],
)
def test_source_deletion_keeps_its_erasure_fence(monkeypatch, accounting, result):
    from database import pipeline_ledger

    writes = []
    monkeypatch.setattr(pipeline_ledger, 'advance', lambda *args, **kwargs: writes.append(args) or True)
    store = _ledger_completion_store()
    store.run = lambda operation, policy=None: (result or {'outcome': 'success'}, True, 0.0)

    store.complete('segment', _recording_binding(), 2.0, accounting)
    assert not writes


def test_transcription_writer_is_fail_open_and_needs_a_capture_identity(monkeypatch):
    from database import pipeline_ledger

    store = _ledger_completion_store()
    binding = replace(_recording_binding(), target_conversation_id=None)
    store._observe_transcription(binding, 2.0, {'seconds': 4.5}, {'outcome': 'success'})
    monkeypatch.setattr(pipeline_ledger, 'advance', Mock(side_effect=RuntimeError('synthetic outage')))
    store._observe_transcription(_recording_binding(), 2.0, {'seconds': 4.5}, {'outcome': 'success'})


def native_finish_completion(
    monkeypatch,
    db,
    uid,
    cid,
    unit_count,
    *,
    empty_outcome=None,
    native_record=True,
    settle_allowance=None,
    admitted_binding=None,
    run=None,
    namespace='synthetic',
    job=None,
):
    """Supply ready sibling fixtures; use the real completion transaction and ledger writer."""
    from contextlib import nullcontext

    from config.record_audio import record_identity
    from database import batch_pipeline_projection as completion

    monkeypatch.setattr(completion, 'writing', lambda *_: nullcontext())
    monkeypatch.setattr(completion, 'record_notes_eager_enabled', lambda: False)
    monkeypatch.setattr(completion.capture_end, 'enabled', lambda: False)
    content, first = record_identity(uid, cid)
    binding = admitted_binding or ProjectionBinding(
        uid,
        'bp_' + content,
        content,
        (first, *(f'second-{i}' for i in range(unit_count - 1))),
        target_conversation_id=cid,
        record_origin=native_record,
        native_record=native_record,
    )
    ledger = sync_content_ledger_ref(db, uid, binding.content_id)
    db.rows.setdefault(
        ledger.path,
        {
            'status': 'processing',
            'dispatch_protocol': 'batch_v1',
            'job_id': binding.job_id,
            'batch_pipeline': {'segment_ids': list(binding.segment_ids)},
        },
    )
    for sid in binding.segment_ids:
        db.rows[f'{namespace}_jobs', sid] = {'projection_binding': asdict(binding), 'duration_seconds': 3.0}
        db.rows[f'{namespace}_results', sid] = {
            'result': {'outcome': empty_outcome or 'success'},
            'projection': {
                'state': 'ready',
                'conversation_id': None if empty_outcome else cid,
                'created': False,
                'speech_seconds': 0.0 if empty_outcome else 1.0,
            },
        }

    store = _ledger_completion_store(db)
    store.store.namespace = namespace
    session = Mock(job=job or {}, ledger_ref=ledger)
    session.prepare.side_effect = lambda tx, **_: setattr(session, 'ledger', ledger.get(transaction=tx).to_dict())
    monkeypatch.setattr(store, 'session', lambda *a, **k: session)
    monkeypatch.setattr(store, '_observe_transcription', Mock())
    monkeypatch.setattr(store, '_settle_allowance', settle_allowance if settle_allowance is not None else Mock())
    monkeypatch.setattr(store, 'run', run or (lambda operation, **_: operation(db.transaction())))
    accounting = {'seconds': 0.0 if empty_outcome else float(unit_count), 'updates': {}}

    def complete(now):
        return store.complete(binding.segment_ids[0], binding, now, accounting)

    return complete, ledger.path, [db.rows[f'{namespace}_results', sid]['projection'] for sid in binding.segment_ids]


@pytest.mark.parametrize(
    'lane,partial,missing_stamp,lose_commit',
    [
        ('gpu', False, False, False),
        ('soniox', False, False, False),
        ('gpu', True, False, False),
        ('soniox', False, True, False),
        ('gpu', False, False, True),
    ],
)
def test_native_finish_receipt_at_canonical_commit(monkeypatch, lane, partial, missing_stamp, lose_commit):
    from database import native_finish_transcript as metric
    from config.record_audio import record_identity
    from prometheus_client import REGISTRY
    from utils.conversations.v3.finish_stamp import FINISH_STAMP_FIELD

    monkeypatch.setenv('OMI_ENV_STAGE', 'offline')
    monkeypatch.setattr('utils.conversations.v3.triggers.wake_native_manual_ready', Mock())
    uid, cid = 'synthetic-owner', 'native-capture'
    content, sid = record_identity(uid, cid)
    started = datetime.fromtimestamp(100, timezone.utc)
    seal = 115.0
    finish = {'job_id': 'finish-job', 'revision': 4}
    stamp = None if missing_stamp else {'at': started, 'path': 'finalization_job'}
    source_path = ('users', uid, 'conversations', cid)
    job_path = ('conversation_finalization_jobs', finish['job_id'])
    db = StrictFirestore(
        {
            source_path: {
                'id': cid,
                'recording': True,
                'status': 'completed',
                'finished_at': started,
                'record_projection_revision': 2,
                'private_cloud_sync_enabled': True,
                'data_protection_level': 'standard',
                'record_lane_owner': 'batch_live_v1',
                'record_audio_closed': True,
                'record_upload_revision': 7,
                'record_sealed_at': seal,
                'finalization_revision': 4,
                'finalization_job_id': finish['job_id'],
                'v3_native_manual_stop': {**finish, 'finished_at': started},
                # Summary state does not affect the transcript milestone.
                'summary_output_present': True,
                FINISH_STAMP_FIELD: stamp,
            },
            job_path: {
                'uid': uid,
                'conversation_id': cid,
                'finalization_revision': 4,
                'finalization_outcome': 'server_batch_capture',
                metric.FIELD: metric.pending(stamp, started),
            },
        }
    )

    def run(operation, **_):
        # Model two callback executions with the first transaction rolled back.
        # No observations may escape either callback before the final commit.
        transaction = db.transaction()
        snapshot = deepcopy(db.rows)
        operation(transaction)
        db.rows.clear()
        db.rows.update(snapshot)
        transaction = db.transaction()
        transaction.commit_time = datetime.fromtimestamp(175, timezone.utc)
        result = operation(transaction)
        if lose_commit and result[1]:
            raise RuntimeError('synthetic commit acknowledgement lost')
        return result

    binding = ProjectionBinding(
        uid,
        'bp_' + content,
        content,
        (sid, 'sibling'),
        target_conversation_id=cid,
        native_record=True,
        record_origin=True,
        partial_record=partial,
    )
    proof = {
        'v3_native_manual_input_revision': 7,
        'record_sealed_at': seal,
        metric.UNIT_IDENTITY: finish,
        'priority': 0,
    }
    complete, ledger, _ = native_finish_completion(
        monkeypatch,
        db,
        uid,
        cid,
        2,
        admitted_binding=binding,
        job=proof,
        run=run,
    )
    for segment in binding.segment_ids:
        result = {'outcome': 'success'}
        vendor = (
            {'provider_intent': {'service': 'soniox', 'settled_at': 140}, 'provider_attempts': [{'outcome': 'ok'}]}
            if lane == 'soniox'
            else {}
        )
        db.rows['synthetic_jobs', segment].update(
            {**proof, **vendor},
            owner_id=uid,
            privacy_generation=binding.privacy_generation,
            result=result,
            capture_at=101,
        )
        db.rows['synthetic_results', segment].update(
            owner_key=owner_key(uid),
            segment_id=segment,
            capture_at=101,
            projection_state='ready',
        )

    samples = 'omi_native_finish_to_durable_transcript_seconds'
    labels = {'lane': lane, 'outcome': 'transcript', 'priority': 'fresh'}
    expected_state = 'pending' if partial else 'missing_intent_stamp' if missing_stamp else 'transcript'
    coverage = 'omi_native_finish_transcript_settlements_total'
    coverage_labels = {'outcome': expected_state}

    def value(name, sample_labels):
        return REGISTRY.get_sample_value(name, sample_labels) or 0

    count_before = value(samples + '_count', labels)
    sum_before = value(samples + '_sum', labels)
    coverage_before = value(coverage, coverage_labels)
    # One unit has finished; whole-record proof is still pending.
    db.rows['synthetic_results', 'sibling']['projection']['state'] = 'persisted'
    assert complete(155) is None
    assert value(samples + '_count', labels) == count_before
    db.rows['synthetic_results', 'sibling']['projection']['state'] = 'ready'
    if lose_commit:
        with pytest.raises(RuntimeError, match='acknowledgement lost'):
            complete(160)
    else:
        assert complete(160)['outcome'] == 'success'

    assert db.rows[ledger]['status'] == 'completed'
    assert db.rows[job_path][metric.FIELD]['state'] == expected_state
    winner_receipt = deepcopy(db.rows[job_path][metric.FIELD])
    assert complete(210)['outcome'] == 'success'
    assert not db.transactions[-1].updates
    assert db.rows[job_path][metric.FIELD]['state'] == winner_receipt['state']
    sampled = expected_state == 'transcript' and not lose_commit
    assert value(samples + '_count', labels) - count_before == int(sampled)
    assert value(samples + '_sum', labels) - sum_before == (75 if sampled else 0)
    assert value(coverage, coverage_labels) - coverage_before == int(not (partial or lose_commit))


def test_ordinary_upload_observes_first_durable_transcript_only(monkeypatch):
    from database import batch_pipeline_upload_metrics as metrics

    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setattr(completion, 'time', lambda: 175.0)
    uid, cid = 'synthetic-owner', 'synthetic-conversation'
    db = StrictFirestore({('users', uid, 'conversations', cid): {'status': 'completed'}})
    settle_allowance = Mock(side_effect=[RuntimeError('synthetic post-commit failure'), None])
    complete, ledger_path, _ = native_finish_completion(
        monkeypatch, db, uid, cid, 2, native_record=False, settle_allowance=settle_allowance
    )
    db.rows[ledger_path].update(
        upload_arrived_at=100.0,
        upload_entitlement='free',
        upload_hold_state='bg300',
        upload_recovered=True,
        upload_app_platform='ios',
        upload_wal_seal_age_ms=300_500,
    )
    delivered = Mock()
    monkeypatch.setattr(metrics, 'DELIVERED', delivered)

    with pytest.raises(RuntimeError, match='synthetic post-commit failure'):
        complete(172.0)
    assert db.rows[ledger_path]['status'] == 'completed'
    assert complete(200.0) is not None
    assert delivered.labels.call_args_list == [
        call('free', 'bg300', 'true', 'ios', ''),
        call('free', 'bg300', 'true', 'ios', 'wal_seal'),
    ]
    assert delivered.labels.return_value.observe.call_args_list == [call(72.0), call(375.5)]


@pytest.mark.parametrize('marker_mode', ['on', 'off'])
def test_full_multi_unit_completion_consumes_late_v3_finish_once(monkeypatch, marker_mode):
    from datetime import datetime, timezone

    from database import batch_pipeline_projection as completion
    from utils.conversations.v3.live import FINISH_WINDOW_FIELD

    monkeypatch.setenv('OMI_ENV_STAGE', 'offline')
    monkeypatch.setenv('CONVERSATIONS_V3_BATCH_MANUAL_END', marker_mode)
    enqueue = Mock()
    monkeypatch.setattr(completion.v3_triggers, 'enqueue_pending', enqueue)

    uid, cid = 'synthetic-owner', 'capture'
    path = ('users', uid, 'conversations', cid)
    db = StrictFirestore(
        {
            path: {
                'recording': True,
                'status': 'completed',
                'finished_at': datetime.fromtimestamp(1, timezone.utc),
                'record_projection_revision': 1,
                'v3_manual_end_requested': True,
                FINISH_WINDOW_FIELD: 'visible-window',
            }
        }
    )
    complete, ledger_path, receipts = native_finish_completion(monkeypatch, db, uid, cid, 2)
    receipts[1]['state'] = 'persisted'
    assert complete(2) is None
    assert 'v3_manual_end' not in db.rows[path]
    assert not db.transactions[-1].updates
    enqueue.assert_not_called()

    receipts[1]['state'] = 'ready'
    db.rows[path]['record_projection_revision'] = 2
    assert complete(3)['outcome'] == 'success'
    assert db.rows[ledger_path]['status'] == 'completed'
    if marker_mode == 'on':
        assert db.rows[path]['v3_manual_end'] and db.rows[path]['v3_pending']
        enqueue.assert_called_once_with(uid, source='manual_end', manual_end_id=cid)
    else:
        assert db.rows[path]['v3_manual_end_requested'] and 'v3_manual_end' not in db.rows[path]
        enqueue.assert_not_called()
    assert complete(4)['outcome'] == 'success'
    assert not db.transactions[-1].updates
    assert enqueue.call_count == int(marker_mode == 'on')


@pytest.mark.parametrize('unit_count', [1, 2])
def test_native_completion_resolves_recording_finish_on_the_redirect_donor(monkeypatch, unit_count):
    monkeypatch.setenv('OMI_ENV_STAGE', 'offline')
    monkeypatch.setenv('CONVERSATIONS_V3_BATCH_MANUAL_END', 'on')
    counter, enqueue = Mock(), Mock()
    monkeypatch.setattr(completion.v3_metrics, 'FINISH_NO_POINTER', counter)
    monkeypatch.setattr(completion.v3_triggers, 'enqueue_pending', enqueue)
    uid, cid = 'synthetic-owner', 'capture'
    path = ('users', uid, 'conversations', cid)
    destination_path = (*path[:-1], 'survivor')
    end = datetime.fromtimestamp(1, timezone.utc)
    survivor = {'recording': True, 'status': 'completed', 'finished_at': end + timedelta(seconds=10)}
    db = StrictFirestore(
        {
            path: {
                'recording': True,
                'status': 'completed',
                'finished_at': end,
                'record_projection_revision': unit_count,
                'deleted': True,
                'discarded': True,
                'sync_merged_into': 'survivor',
                'v3_manual_end_requested': True,
                FINISH_RECORDING_FIELD: True,
            },
            destination_path: dict(survivor),
        }
    )
    complete, ledger_path, receipts = native_finish_completion(monkeypatch, db, uid, cid, unit_count)
    receipts[-1]['state'] = 'persisted'
    assert complete(2) is None
    assert db.rows[path]['v3_manual_end_requested'] is True
    counter.labels.assert_not_called()

    receipts[-1]['state'] = 'ready'
    for now in (3, 4):
        assert complete(now)['updated_memories'] == ['survivor']
    assert db.rows[ledger_path]['status'] == 'completed'
    assert db.rows[path]['v3_manual_end_requested'] is False
    assert 'v3_manual_end' not in db.rows[path]
    assert db.rows[destination_path] == survivor
    counter.labels.assert_called_once_with('whole_record_redirected')
    counter.labels.return_value.inc.assert_called_once_with()
    enqueue.assert_not_called()


@pytest.fixture(params=[1, 2])
def recovered_capture(monkeypatch, request):
    from config.record_audio import record_identity
    from database.conversation_finalization_jobs import derive_job_id

    monkeypatch.setenv('OMI_ENV_STAGE', 'offline')
    uid, cid, sid = 'synthetic-owner', 'capture', 'rollover'
    content, first = record_identity(uid, cid)
    finalization = derive_job_id(uid, cid, 2)
    ended = datetime.fromtimestamp(110, timezone.utc)
    producer = dict(
        version=1,
        origin_id='original',
        recording_session_id=sid,
        token='owner',
        phase='ended',
        drained=True,
        deadline_at=ended,
        lease_expires_at=ended + timedelta(minutes=5),
    )
    row = dict(
        id=cid,
        recording=True,
        status='completed',
        finished_at=ended,
        private_cloud_sync_enabled=True,
        source='omi',
        client_platform='android',
        client_device_id='phone',
        external_data=dict(server_batch_only=True, recording_origin_id='original', recording_session_id=sid),
        listen_batch_producer=producer,
        server_batch_audio_start=100.0,
        server_batch_audio_end=110.0,
        has_content=True,
        server_batch_audio_closed=True,
        record_lane_owner='batch_live_v1',
        record_audio_closed=True,
        record_upload_revision=3,
        record_projection_revision=request.param,
        record_sealed_at=111.0,
        finalization_revision=2,
        finalization_job_id=finalization,
        finalization_status='completed',
    )
    session = dict(
        schema_version=1,
        uid=uid,
        conversation_id=cid,
        recording_session_id=sid,
        lifecycle_phase='in_progress',
        lifecycle_sequence=0,
        lifecycle_version=1,
        listen_producer_token='owner',
        lease_expires_at=ended,
    )
    job = dict(
        uid=uid,
        conversation_id=cid,
        processing_trigger='server_recovery',
        finalization_revision=2,
        status='completed',
        terminal_outcome='success',
        finalization_outcome='server_batch_capture',
        lease_epoch=1,
        fanout_lease_epoch=1,
        fanout_status='completed',
        dispatch_generation=1,
    )
    row_path = ('users', uid, 'conversations', cid)
    session_path = ('users', uid, 'recording_sessions', sid)
    job_path = ('conversation_finalization_jobs', finalization)
    db = StrictFirestore({row_path: row, session_path: session, job_path: job})
    binding = ProjectionBinding(
        uid,
        'bp_' + content,
        content,
        (first, 'second')[: request.param],
        target_conversation_id=cid,
        native_record=True,
        record_origin=True,
        private_cloud_sync_enabled=True,
        client_platform='android',
        client_device_id='phone',
    )
    complete, ledger, receipts = native_finish_completion(
        monkeypatch, db, uid, cid, request.param, admitted_binding=binding, job={'record_sealed_at': 111.0}
    )
    for unit in binding.segment_ids:
        db.rows['synthetic_jobs', unit].update(
            owner_id=uid,
            segment_id=unit,
            record_lane_owner='batch_live_v1',
            record_origin=True,
            capture_at=101,
            privacy_generation=0,
            result={'outcome': 'success'},
            record_sealed_at=111.0,
        )
        db.rows['synthetic_results', unit].update(
            owner_key=owner_key(uid),
            segment_id=unit,
            capture_at=101,
            projection_state='ready',
        )
    return SimpleNamespace(
        db=db,
        complete=complete,
        row=row_path,
        session=session_path,
        job=job_path,
        ledger=ledger,
        receipts=receipts,
        unit=('synthetic_jobs', binding.segment_ids[-1]),
    )


@pytest.mark.parametrize('phase,sequence', [('in_progress', 0), ('processing', 3)])
def test_recovered_capture_completes_bound_session_with_last_speech_unit(recovered_capture, phase, sequence):
    from database import recording_sessions

    case = recovered_capture
    db = case.db
    db.rows[case.session].update(lifecycle_phase=phase, lifecycle_sequence=sequence)
    before = deepcopy(db.rows[case.session])
    case.receipts[-1]['state'] = 'persisted'
    assert case.complete(130) is None
    assert db.rows[case.session] == before
    case.receipts[-1]['state'] = 'ready'
    assert case.complete(150)['outcome'] == 'success'
    assert db.rows[case.ledger]['status'] == 'completed'
    assert db.rows[case.session] == dict(
        before,
        lifecycle_phase='completed',
        lifecycle_sequence=sequence + 1,
        updated_at=datetime.fromtimestamp(150, timezone.utc),
    )
    assert 'v3_manual_end' not in db.rows[case.row]
    assert case.complete(151)['outcome'] == 'success'
    assert not db.transactions[-1].updates
    ref = db.collection('users').document('synthetic-owner').collection('recording_sessions').document('rollover')
    for callback in ('processing', 'completed'):
        event = recording_sessions._record_lifecycle_event_txn(db.transaction(), ref, 'rollover', 'capture', callback)
        assert event['accepted'] == (callback == 'completed')
        assert event['lifecycle_sequence'] == sequence + 1


@pytest.mark.parametrize(
    'document,patch',
    [
        ('session', {'conversation_id': 'successor'}),
        ('session', {'mapping_conflict': True}),
        ('session', {'uid': 'different-user'}),
        ('session', {'lifecycle_sequence': -1}),
        ('session', {'lifecycle_phase': 'discarded'}),
        ('session', {'lifecycle_phase': 'failed'}),
        ('session', {'lifecycle_phase': 'completed'}),
        ('session', {'listen_producer_token': 'replacement'}),
        ('session', {'lease_expires_at': datetime.fromtimestamp(155, timezone.utc)}),
        ('job', {'processing_trigger': 'capture_end'}),
        ('job', {'processing_trigger': 'client_finalize'}),
        ('job', {'status': 'leased'}),
        ('job', {'terminal_outcome': 'stale'}),
        ('job', {'fanout_lease_epoch': 2}),
        ('job', {'finalization_revision': 3}),
        ('row', {'record_audio_partial': True}),
        ('row', {'record_upload_sessions': {'tail': True}}),
        ('row', {'record_upload_failed': True}),
        ('row', {'server_batch_audio_closed': False}),
        ('row', {'record_sealed_at': 120.0}),
        ('row', {'discarded': True}),
        ('row', {'is_locked': True}),
        ('producer', {'phase': 'active', 'drained': False}),
        ('producer', {'phase': 'disconnected', 'deadline_at': datetime.fromtimestamp(160, timezone.utc)}),
        ('unit', {'engine': 'go'}),
        ('unit', {'recovery_state': 'held'}),
        ('unit', {'record_sealed_at': 109.0}),
        ('unit', {'record_input_upload_revision': 1}),
    ],
)
def test_projection_leaves_other_sessions_alone(recovered_capture, document, patch):
    case = recovered_capture
    rows = case.db.rows
    target = rows[case.row]['listen_batch_producer'] if document == 'producer' else rows[getattr(case, document)]
    target.update(patch)
    before = deepcopy(rows[case.session])
    assert case.complete(150)['outcome'] == 'success'
    assert rows[case.session] == before


@pytest.mark.parametrize('case,saved', [('old', False), ('unread', False), ('new', True), ('off', True)])
def test_text_from_a_deleted_time_joins_no_conversation(binding, monkeypatch, case, saved):
    """Also text that was made before the time was set."""
    held = switch_on(monkeypatch, {binding.owner_id: before(5000.0)}, mode='off' if case == 'off' else 'on')
    if case == 'unread':
        switch_on_unreadable(monkeypatch)
    projector = projection.Projector(Mock(), Mock())
    reached = Mock(side_effect=RuntimeError('goes on'))
    monkeypatch.setattr(projector.store, 'session', reached)
    policy = {'projection': ProjectionPolicy().to_dict()}
    job = {
        'owner_id': binding.owner_id,
        'segment_id': 'segment',
        'conversation_id': 'target',
        'capture_at': 91_400.0 if case == 'new' else 1000.0,
        'duration_seconds': 60.0,
        'audio_uri': 'gs://synthetic/segment',
        'priority': 0,
        'policy_parts': policy,
        'enqueued_at': 91_500.0,
        'projection_binding': {'client_device_id': 'ios_1'},
    }
    refusal = {'old': 'DELETED_TIME'}.get(case, 'deleted_time_unread')
    with pytest.raises(RuntimeError if saved else BatchPrivacyBlocked, match='goes on' if saved else refusal):
        projector._assign('segment', job, {'result': {'outcome': 'success'}}, binding)
    assert reached.called is saved
    assert len(held.rows) == (1 if case == 'old' else 0)
