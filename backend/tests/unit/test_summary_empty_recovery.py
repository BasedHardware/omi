"""Transcript recovery is lifetime-bounded; ownership races spend no empty budget."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import importlib
from unittest.mock import Mock

import pytest
from google.api_core.exceptions import DeadlineExceeded

from database import summary_processing
from database.enrichment_outbox_schema import RECEIPT_OWNER_FIELD, receipt_owner_key
from services import summary_debt_repair as repair
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreDocument
from tests.unit.test_sync_cross_job_assignment import chunk, intake
from utils.conversations import summary_delivery as delivery
from utils.enrichment import age_gate, custody, outbox
from utils.observability import batch_rollout, queue_flow_transaction

CONVERSATION = ('users', 'u', 'conversations', 'c')
KEY = outbox.key('u', 'c')
OUTBOX = (outbox.COLLECTION, KEY)


@pytest.fixture(autouse=True)
def disable_first_week_for_empty_recovery_contracts(monkeypatch):
    monkeypatch.setenv('FIRST_WEEK_SUMMARY_GUARANTEE_ENABLED', 'false')


@pytest.fixture(scope='module', autouse=True)
def load_live_writer():
    # Import failures still fail the suite, while per-call CPU guards measure
    # transaction behavior rather than one-time dependency initialization.
    importlib.import_module('database.conversations')


@pytest.fixture
def store(monkeypatch):
    monkeypatch.setenv('ENRICHMENT_MAX_AGE_HOURS', '0')
    monkeypatch.setattr(repair, 'account_deletion_blocks_user_work', lambda *_: False)
    monkeypatch.setattr(repair, 'assert_batch_write_allowed', lambda *_args, **_kwargs: None)
    monkeypatch.setattr(outbox, '_recent_conversation', lambda *_: False)
    monkeypatch.setattr(outbox, 'owns_runtime', lambda: True)
    monkeypatch.setattr(
        outbox,
        'dispatch_binding',
        lambda **_: {
            'queue': 'synthetic',
            'handler': 'https://worker.invalid/v2/enrichment/run',
            'audience': 'https://worker.invalid/v2/enrichment/run',
            'invoker_sa': 'synthetic@example.invalid',
        },
    )
    monkeypatch.setattr(outbox, '_enqueue', Mock())
    row = {
        **chunk('c', 1000),
        'data_protection_level': 'standard',
        'sync_content_revision': 3,
        'summary_title_provenance': 'server_minimum',
        'structured': {'title': 'Synthetic minimum', 'overview': '', 'title_provenance': 'server_minimum'},
        'summary_first_pending_at': 100,
        'summary_due_at': None,
        'summary_empty_failures': 3,
        'summary_blocked_reason': 'empty_output_exhausted',
        'summary_processing_owner': 'worker',
    }
    pending = {
        'uid': 'u',
        'conversation_id': 'c',
        'language': 'en',
        'owner': 'worker',
        'task_token': 'old-token',
        'version': 1,
        'dormant': True,
        'summary_empty_failures': 3,
        'summary_blocked_reason': 'empty_output_exhausted',
        'due_at': None,
        'lease_until': 0,
        'first_pending_at': 100,
    }
    return StrictFirestore({('users', 'u'): {}, CONVERSATION: row, OUTBOX: pending})


def test_transcript_append_reopens_debt_and_repair_reopens_exhausted_outbox(store):
    before = deepcopy(store.rows[CONVERSATION])
    result, created, survivors = intake(store, chunk('append', 1060), target_id='c')
    row = store.rows[CONVERSATION]
    assert not created and survivors and result['id'] == 'c'
    assert row['sync_content_revision'] == 4
    assert row['summary_blocked_reason'] is None and row['summary_empty_failures'] == 0
    assert row['summary_due_at'] > 100 and row['summary_first_pending_at'] == 100
    assert row['structured'] == before['structured']
    assert delivery.refusal(row) is None
    assert repair.redrive(store, 'u', 'c', now=row['summary_due_at'] + 1)
    pending = store.rows[OUTBOX]
    assert pending['summary_blocked_reason'] is None and pending['summary_empty_failures'] == 0
    assert not pending['dormant'] and pending['summary_expected_revision'] == 4
    assert pending['task_token'] != 'old-token'
    outbox._enqueue.assert_called_once()


def test_same_transcript_replay_keeps_both_rows_blocked(store):
    before = deepcopy(store.rows[CONVERSATION])
    result, created, survivors = intake(store, chunk('c', 1000))
    assert not created and not survivors
    row = store.rows[CONVERSATION]
    assert row['summary_blocked_reason'] == 'empty_output_exhausted'
    assert row['summary_due_at'] is None and row['summary_empty_failures'] == 3
    assert row['structured'] == before['structured']
    assert not repair.redrive(store, 'u', 'c', now=10000)
    assert store.rows[OUTBOX]['task_token'] == 'old-token'
    outbox._enqueue.assert_not_called()


@pytest.mark.parametrize('changed', [False, True])
def test_live_append_recomputes_debt_with_the_transcript_revision(store, monkeypatch, changed):
    from database import conversations as db
    from models.transcript_segment import TranscriptSegment

    monkeypatch.setattr(db, 'invalidate_people_stats_cache', lambda *_: None)
    store.rows[CONVERSATION]['sync_live_target'] = True
    old_segment = TranscriptSegment(
        id='existing', start=0.0, end=9.5, text='The first topic.', speaker_id=0, is_user=False
    ).model_dump()
    store.rows[CONVERSATION]['transcript_segments'] = [old_segment]
    incoming = (
        [{'id': 'new', 'start': 10.0, 'end': 15.0, 'text': 'The next topic.', 'speaker_id': 0, 'is_user': False}]
        if changed
        else [deepcopy(old_segment)]
    )
    db.update_conversation_segments('u', 'c', incoming, live_segments=incoming, firestore_client=store)
    row = store.rows[CONVERSATION]
    assert row['sync_content_revision'] == (4 if changed else 3)
    assert row['summary_empty_failures'] == (0 if changed else 3)
    assert row['summary_blocked_reason'] == (None if changed else 'empty_output_exhausted')
    assert (row['summary_due_at'] is not None) is changed


@pytest.mark.parametrize('revision', [None, 2, 3])
def test_missing_older_or_unchanged_revision_does_not_rearm(store, revision):
    write = {'sync_content_revision': revision}
    delivery.rearm_on_revision_change(store.rows[CONVERSATION], write, now=200)
    assert write == {'sync_content_revision': revision}


@pytest.mark.parametrize('failures', [0, 1, 2])
def test_conversation_owner_mismatch_is_recorded_without_spending_attempts(store, failures):
    store.rows[OUTBOX].update(dormant=False, summary_empty_failures=failures)
    store.rows[CONVERSATION]['summary_processing_owner'] = 'replacement'
    conversation = deepcopy(store.rows[CONVERSATION])
    prior = deepcopy(store.rows[OUTBOX])
    result = summary_processing.record_empty_failure(store, outbox.COLLECTION, KEY, 'worker', 'old-token')
    assert result is summary_processing.EmptyFailureOutcome.OWNER_MISMATCH
    assert store.rows[CONVERSATION] == conversation
    assert store.rows[OUTBOX] == {**prior, 'summary_empty_outcome': 'owner_mismatch'}


@pytest.mark.parametrize('field,value', [('owner', 'replacement'), ('task_token', 'replacement'), ('dormant', True)])
def test_stale_outbox_owner_or_token_cannot_record_anything(store, field, value):
    store.rows[OUTBOX].update(dormant=False)
    store.rows[OUTBOX][field] = value
    before = deepcopy(store.rows)
    assert (
        summary_processing.record_empty_failure(store, outbox.COLLECTION, KEY, 'worker', 'old-token')
        is summary_processing.EmptyFailureOutcome.STALE
    )
    assert store.rows == before


def test_strike_is_fenced_to_the_claimed_content_version(store):
    """A sync append bumps ``version`` without rotating the token; the strike must not follow it."""
    store.rows[OUTBOX].update(dormant=False, summary_empty_failures=0, version=2)
    store.rows[CONVERSATION].update(summary_blocked_reason=None, summary_due_at=220)
    before = deepcopy(store.rows)
    assert (
        summary_processing.record_empty_failure(
            store, outbox.COLLECTION, KEY, 'worker', 'old-token', expected_version=1
        )
        is summary_processing.EmptyFailureOutcome.SUPERSEDED
    )
    assert store.rows == before


def test_strike_records_the_version_it_was_charged_against(store):
    store.rows[OUTBOX].update(dormant=False, summary_empty_failures=0, version=4)
    store.rows[CONVERSATION].update(summary_blocked_reason=None, summary_due_at=220)
    assert (
        summary_processing.record_empty_failure(
            store, outbox.COLLECTION, KEY, 'worker', 'old-token', expected_version=4
        )
        is summary_processing.EmptyFailureOutcome.RETRY
    )
    assert store.rows[OUTBOX]['summary_empty_version'] == 4


def test_first_week_empty_failure_persists_durable_attempt_receipt(store, monkeypatch):
    monkeypatch.setenv('FIRST_WEEK_SUMMARY_GUARANTEE_ENABLED', 'true')
    stamp = {
        'policy_id': 'first_week_summary.v1',
        'paid_since': 100,
        'window_end_at': 100 + 7 * 24 * 60 * 60,
        'interval': 'monthly',
    }
    store.rows[OUTBOX].update(
        dormant=False,
        summary_empty_failures=0,
        first_week_summary=stamp,
    )
    store.rows[CONVERSATION].update(summary_empty_failures=0, summary_blocked_reason=None, summary_due_at=220)

    result = summary_processing.record_empty_failure(store, outbox.COLLECTION, KEY, 'worker', 'old-token')

    assert result is summary_processing.EmptyFailureOutcome.RETRY
    assert store.rows[OUTBOX]['first_week_attempts'] == 1
    assert store.rows[OUTBOX]['first_week_last_class'] == 'attempt_failed'
    assert store.rows[CONVERSATION]['first_week_summary'] == stamp
    assert store.rows[CONVERSATION]['first_week_attempts'] == 1
    assert store.rows[CONVERSATION]['first_week_last_class'] == 'attempt_failed'
    assert store.rows[CONVERSATION]['first_week_outcome'] is None


def test_first_week_nonempty_attempt_failure_persists_receipt(store, monkeypatch):
    monkeypatch.setenv('FIRST_WEEK_SUMMARY_GUARANTEE_ENABLED', 'true')
    stamp = {
        'policy_id': 'first_week_summary.v1',
        'paid_since': 100,
        'window_end_at': 100 + 7 * 24 * 60 * 60,
        'interval': 'monthly',
    }
    store.rows[OUTBOX].update(dormant=False, first_week_summary=stamp)
    store.rows[CONVERSATION].update(summary_output_present=False, summary_completed_at=None)

    recorded = summary_processing.record_first_week_attempt_failure(
        store,
        outbox.COLLECTION,
        KEY,
        'worker',
        'old-token',
        expected_version=1,
    )

    assert recorded is True
    assert store.rows[OUTBOX]['first_week_attempts'] == 1
    assert store.rows[OUTBOX]['first_week_last_class'] == 'attempt_failed'
    assert store.rows[CONVERSATION]['first_week_summary'] == stamp
    assert store.rows[CONVERSATION]['first_week_attempts'] == 1
    assert store.rows[CONVERSATION]['first_week_outcome'] is None


@pytest.mark.parametrize('engine', ['go', 'python'])
@pytest.mark.parametrize('lifetime_exhausted', [False, True])
def test_three_owned_empty_outputs_exhaust_once_and_preserve_structured_content(
    store, engine, lifetime_exhausted, monkeypatch
):
    store.rows[OUTBOX].update(
        dormant=False, summary_empty_failures=0, batch_rollout_engine=engine, batch_rollout_accepted_at=1
    )
    store.rows[CONVERSATION].update(
        summary_blocked_reason=None,
        summary_due_at=220,
        summary_empty_rearms=delivery.MAX_EMPTY_REARMS if lifetime_exhausted else 0,
    )
    tracked = Mock()
    monkeypatch.setattr(batch_rollout, 'observe_session', tracked)
    before = deepcopy(store.rows[CONVERSATION]['structured'])
    outcomes = [
        summary_processing.record_empty_failure(store, outbox.COLLECTION, KEY, 'worker', 'old-token') for _ in range(3)
    ]
    assert outcomes == [
        summary_processing.EmptyFailureOutcome.RETRY,
        summary_processing.EmptyFailureOutcome.RETRY,
        summary_processing.EmptyFailureOutcome.BLOCKED,
    ]
    assert store.rows[OUTBOX]['dormant'] and store.rows[OUTBOX]['summary_empty_failures'] == 3
    assert store.rows[OUTBOX].get('expires_at') is None
    assert store.rows[CONVERSATION]['summary_due_at'] is None
    assert store.rows[CONVERSATION]['structured'] == before
    assert (
        summary_processing.record_empty_failure(store, outbox.COLLECTION, KEY, 'worker', 'old-token')
        is summary_processing.EmptyFailureOutcome.STALE
    )
    if lifetime_exhausted:
        tracked.assert_called_once_with(engine, 'error')
        assert store.rows[CONVERSATION][batch_rollout.SESSION_ERROR_RECEIPT]
    else:
        tracked.assert_not_called()


def test_lost_ack_preserves_a_banked_summary_despite_owner_change(store, monkeypatch):
    monkeypatch.setattr(summary_processing.time, 'time', lambda: 1000.0)
    store.rows[OUTBOX].update(dormant=False, summary_empty_failures=2, record_notes_producers={'c': 3})
    store.rows[CONVERSATION].update(
        summary_processing_owner='winner', summary_output_present=True, summary_completed_at=150
    )
    before = deepcopy(store.rows[CONVERSATION])
    assert (
        summary_processing.record_empty_failure(store, outbox.COLLECTION, KEY, 'worker', 'old-token')
        is summary_processing.EmptyFailureOutcome.BLOCKED
    )
    assert store.rows[CONVERSATION] == before
    receipt = store.rows[OUTBOX]
    assert outbox.flow_state(receipt) == 'receipt'
    assert receipt[RECEIPT_OWNER_FIELD] == receipt_owner_key('u')
    assert receipt['record_notes_producers'] == {}
    assert receipt['expires_at'] == datetime.fromtimestamp(1000, timezone.utc) + timedelta(days=30)


@pytest.mark.parametrize('engine', ['go', 'python'])
def test_repeated_empty_cycles_stop_after_nine_calls_even_with_more_transcripts(store, engine, monkeypatch):
    store.rows[OUTBOX].update(
        dormant=False,
        summary_empty_failures=0,
        summary_blocked_reason=None,
        batch_rollout_engine=engine,
        batch_rollout_accepted_at=100,
    )
    store.rows[CONVERSATION].update(summary_empty_failures=0, summary_blocked_reason=None, summary_due_at=220)
    tracked = Mock()
    monkeypatch.setattr(batch_rollout, 'observe_session', tracked)
    calls = 0
    for cycle in range(3):
        token = store.rows[OUTBOX]['task_token']
        for expected in (
            summary_processing.EmptyFailureOutcome.RETRY,
            summary_processing.EmptyFailureOutcome.RETRY,
            summary_processing.EmptyFailureOutcome.BLOCKED,
        ):
            assert summary_processing.record_empty_failure(store, outbox.COLLECTION, KEY, 'worker', token) is expected
            calls += 1
        reason = delivery.EMPTY_LIFETIME_BLOCKED_REASON if cycle == 2 else delivery.EMPTY_BLOCKED_REASON
        assert store.rows[CONVERSATION]['summary_blocked_reason'] == reason
        assert store.rows[OUTBOX]['summary_blocked_reason'] == reason
        intake(store, chunk(f'append-{cycle}', 1060 + cycle * 60), target_id='c')
        row = store.rows[CONVERSATION]
        if cycle < 2:
            assert row['summary_empty_rearms'] == cycle + 1
            assert repair.redrive(store, 'u', 'c', now=row['summary_due_at'] + 1)
            assert batch_rollout.summary_source(store.rows[OUTBOX]) == (engine, 100)
            store.rows[OUTBOX], _ = outbox.mark_update(
                'u', 'c', 'en', current=1200, settle_at=1210, coalesce='max', effects_only=False, batch=False
            )(store.rows[OUTBOX])
            assert batch_rollout.summary_source(store.rows[OUTBOX]) == (engine, 100)
            tracked.assert_not_called()
            store.rows[OUTBOX]['owner'] = 'worker'
        else:
            assert row['summary_empty_rearms'] == 2
            assert row['summary_due_at'] is None
            assert not repair.redrive(store, 'u', 'c', now=10000)
    assert calls == 9
    for revision in range(3, 6):
        intake(store, chunk(f'append-{revision}', 1060 + revision * 60), target_id='c')
        row = store.rows[CONVERSATION]
        assert row['summary_blocked_reason'] == delivery.EMPTY_LIFETIME_BLOCKED_REASON
        assert row['summary_empty_rearms'] == 2 and row['summary_due_at'] is None
        assert delivery.refusal(row) == delivery.EMPTY_LIFETIME_BLOCKED_REASON
        assert not repair.redrive(store, 'u', 'c', now=10000)
    assert store.rows[OUTBOX]['dormant']
    tracked.assert_called_once_with(engine, 'error')


@pytest.mark.parametrize(
    'engine,committed,read_failures',
    [('go', True, 0), ('python', True, 1), ('go', True, 1), ('go', True, 2), ('python', False, 1), (None, True, 0)],
)
def test_terminal_strike_commit_timeout_confirms_only_its_own_stamped_receipt(
    store, monkeypatch, caplog, engine, committed, read_failures
):
    store.rows[OUTBOX].update(
        dormant=False, summary_empty_failures=2, batch_rollout_engine=engine, batch_rollout_accepted_at=100
    )
    store.rows[CONVERSATION].update(summary_blocked_reason=None, summary_empty_rearms=delivery.MAX_EMPTY_REARMS)
    before = deepcopy(store.rows)
    original_transaction = store.transaction
    original_get = StrictFirestoreDocument.get
    observed = Mock()
    reads = []

    def get(ref, *args, **kwargs):
        if kwargs.get('transaction') is None:
            reads.append(ref.path)
            if len(reads) <= read_failures:
                raise DeadlineExceeded('synthetic receipt read timeout')
        return original_get(ref, *args, **kwargs)

    def transaction(max_attempts=None):
        tx = original_transaction(max_attempts)

        def timeout():
            # StrictFirestore applies writes on update(). Rewind the fixture
            # when simulating a deadline before the server applied the write.
            if not committed:
                store.rows.clear()
                store.rows.update(deepcopy(before))
            raise DeadlineExceeded('synthetic commit response timeout')

        tx._commit = timeout
        return tx

    monkeypatch.setattr(StrictFirestoreDocument, 'get', get)
    monkeypatch.setattr(store, 'transaction', transaction)
    monkeypatch.setattr(batch_rollout, 'observe_session', observed)
    result = summary_processing.record_empty_failure(store, outbox.COLLECTION, KEY, 'worker', 'old-token')
    monkeypatch.setattr(store, 'transaction', original_transaction)
    if read_failures == 2:
        assert 'event=batch_rollout_session outcome=unconfirmed engine=go' in caplog.text
    if committed and engine and read_failures < 2:
        assert result is summary_processing.EmptyFailureOutcome.BLOCKED
        assert (
            summary_processing.record_empty_failure(store, outbox.COLLECTION, KEY, 'worker', 'old-token')
            is summary_processing.EmptyFailureOutcome.STALE
        )
        observed.assert_called_once_with(engine, 'error')
    else:
        assert result is summary_processing.EmptyFailureOutcome.UNAVAILABLE
        observed.assert_not_called()
    assert reads == ([CONVERSATION] * min(2, 1 + read_failures) if engine else [])


@pytest.mark.parametrize('rearms', [0, 2])
def test_final_record_replacement_rearms_in_its_assignment_transaction(store, rearms):
    store.rows[CONVERSATION].update(summary_empty_rearms=rearms, record_lane_owner='batch_live_v1')
    incoming = chunk('final', 1000, text='New final recording transcript.')
    incoming['transcript_segments'][0]['id'] = 'final-segment'
    incoming['_batch_replace_live'] = {'start': 1000, 'end': 1010}
    intake(store, incoming, target_id='c')
    row = store.rows[CONVERSATION]
    assert row['sync_content_revision'] == 4
    assert row['transcript_segments'][0]['text'] == 'New final recording transcript.'
    assert row['summary_empty_rearms'] == min(rearms + 1, 2)
    assert row['summary_empty_failures'] == (0 if rearms == 0 else 3)
    assert (row['summary_due_at'] is not None) is (rearms == 0)
    assert row['summary_blocked_reason'] == (None if rearms == 0 else delivery.EMPTY_LIFETIME_BLOCKED_REASON)


@pytest.mark.parametrize(
    'target,expected',
    [
        ('absent', []),
        ('receipt', []),
        ('live', ['done']),
        ('age_gate', ['parked']),
        ('leased_age_gate', []),
        *((r, ['parked']) for r in delivery.EMPTY_BLOCKED_REASONS),
    ],
)
def test_redirect_accounts_for_surviving_custody_and_preserves_empty_budgets(store, monkeypatch, target, expected):
    donor_key = outbox.key('u', 'donor')
    source = (outbox.COLLECTION, donor_key)
    store.rows[source] = {
        **store.rows[OUTBOX],
        'conversation_id': 'donor',
        'dormant': False,
        'due_at': 220,
        'batch_rollout_engine': 'go',
        'batch_rollout_accepted_at': 100,
    }
    if target == 'absent':
        del store.rows[OUTBOX]
    elif target == 'receipt':
        store.rows[OUTBOX] = {'dormant': True, 'summary_seen': True}
    elif target == 'live':
        store.rows[OUTBOX].update(dormant=False, due_at=240, summary_blocked_reason=None)
    elif target in {'age_gate', 'leased_age_gate'}:
        store.rows[OUTBOX] = age_gate.park_row(store.rows[OUTBOX], now=100)
        store.rows[OUTBOX].update(merge_hold=True, summary_blocked_reason=None)
        if target == 'leased_age_gate':
            store.rows[OUTBOX].update(dormant=False, due_at=240, lease_until=250, owner='other-worker')
    else:
        store.rows[OUTBOX]['summary_blocked_reason'] = target

    def privacy_snapshot(_client, _transaction, _uid, *, conversation_ids, snapshots):
        snapshots['conversations'] = {
            'donor': {'deleted': True, 'sync_merged_into': 'c'},
            'c': {'deleted': False},
        }

    events = []
    monkeypatch.setattr(queue_flow_transaction, 'record_queue_rows', lambda *args: events.append(args))
    monkeypatch.setattr(outbox, 'get_firestore_client', lambda: store)
    monkeypatch.setattr(custody, 'assert_batch_write_allowed', privacy_snapshot)
    if target == 'leased_age_gate':
        with pytest.raises(outbox.FirstSummaryCallbackPending, match='waiting for a lease'):
            custody.transfer_redirect(donor_key, 'old-token', 'worker', 'c', now=200)
        assert source in store.rows and store.rows[OUTBOX]['owner'] == 'other-worker'
        assert not events
        return
    result = custody.transfer_redirect(donor_key, 'old-token', 'worker', 'c', now=200)
    assert source not in store.rows
    assert events == [('enrichment_outbox', event, 1) for event in expected]
    pending = store.rows[OUTBOX]
    assert pending['batch_rollout_engine'] == 'go' and pending['batch_rollout_accepted_at'] == 100
    if target in delivery.EMPTY_BLOCKED_REASONS:
        assert result is None and pending['dormant'] and pending['due_at'] is None
        assert pending['summary_blocked_reason'] == target and pending['summary_empty_failures'] == 3
    elif target == 'age_gate':
        assert result is None and pending['dormant'] and pending['due_at'] is None
        assert pending['deferred_reason'] == age_gate.REASON and pending['deferred_since'] == 100
        assert pending['merge_hold'] and pending['task_due_at'] is None
    else:
        assert result and not pending['dormant'] and pending['due_at'] == 220


def _expired_commits(store, monkeypatch, *, failures):
    """Make the first ``failures`` transaction commits report a retired transaction id.

    The fixture applies a transaction's writes at ``update`` time, so these tests
    assert the outcome and the restart count, not the row's final counter.
    """
    from google.api_core.exceptions import InvalidArgument

    original = store.transaction
    attempts = {'n': 0}

    def transaction(max_attempts=None):
        tx = original(max_attempts)
        attempts['n'] += 1
        if attempts['n'] <= failures:

            def expired():
                raise InvalidArgument('The referenced transaction has expired or is no longer valid.')

            tx._commit = expired
        return tx

    monkeypatch.setattr(store, 'transaction', transaction)
    return attempts


def test_expired_strike_transaction_restarts_with_a_fresh_transaction(store, monkeypatch):
    """SCA-2865: the SDK replays a retired id; a fresh transaction still records the strike."""
    store.rows[OUTBOX].update(dormant=False, summary_empty_failures=0)
    attempts = _expired_commits(store, monkeypatch, failures=1)
    assert (
        summary_processing.record_empty_failure(store, outbox.COLLECTION, KEY, 'worker', 'old-token')
        is summary_processing.EmptyFailureOutcome.RETRY
    )
    assert attempts['n'] == 2


def test_unavailable_strike_write_returns_unavailable_instead_of_raising(store, monkeypatch):
    """SCA-2865: a strike write that cannot land must not escape the request as a 500."""
    store.rows[OUTBOX].update(dormant=False, summary_empty_failures=0)
    attempts = _expired_commits(store, monkeypatch, failures=99)
    assert (
        summary_processing.record_empty_failure(store, outbox.COLLECTION, KEY, 'worker', 'old-token')
        is summary_processing.EmptyFailureOutcome.UNAVAILABLE
    )
    assert attempts['n'] == 3


def test_permanent_strike_write_rejection_still_raises(store, monkeypatch):
    """Only a retryable Firestore fault becomes UNAVAILABLE; a refused write stays a bug."""
    from google.api_core.exceptions import PermissionDenied

    store.rows[OUTBOX].update(dormant=False, summary_empty_failures=0)
    original = store.transaction

    def transaction(max_attempts=None):
        tx = original(max_attempts)

        def denied():
            raise PermissionDenied('caller does not have permission')

        tx._commit = denied
        return tx

    monkeypatch.setattr(store, 'transaction', transaction)
    with pytest.raises(PermissionDenied):
        summary_processing.record_empty_failure(store, outbox.COLLECTION, KEY, 'worker', 'old-token')
