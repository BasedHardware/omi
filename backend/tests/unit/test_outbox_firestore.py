"""FirestoreEnrichmentOutbox state machine on the in-memory row store (contract (b)).

The emulator conformance suite (lane 12, ``tests/integration/test_outbox_conformance.py``) proves Firestore
persistence; this file pins the row semantics and their compatibility with ``mark``/``run``.
"""

from unittest.mock import Mock

import pytest

import database.outbox_firestore as outbox_firestore_module
from database.enrichment_outbox_schema import RECEIPT_OWNER_FIELD, receipt_owner_key
from database.outbox import Claim, Outcome
from database.outbox_firestore import ENRICHMENT_OUTBOX as outbox, firestore_outbox
from database.outbox import OutboxKind
from tests.unit.test_sync_reprocess_coalesce import state, sweep_query  # noqa: F401
from utils.enrichment import custody
from utils.enrichment import outbox as reprocess

KEY = reprocess.key('u', 'c')
PAYLOAD = {'conversation_id': 'c', 'language': 'en'}


@pytest.fixture
def rows(state, monkeypatch):  # noqa: F811
    monkeypatch.setenv('DEMAND_PROCESSING_ENABLED', 'false')
    monkeypatch.setenv('FIRST_WEEK_SUMMARY_GUARANTEE_ENABLED', 'false')
    monkeypatch.setattr(custody, 'discard_blocked', lambda _row_id, **_kwargs: False)
    return state


def _enqueue(available_at, *, now=0.0, **kwargs):
    return outbox.enqueue(KEY, 'u', PAYLOAD, available_at, now=now, **kwargs)


def _claim(rows, *, now=1000.0, lease=120.0):
    claimed = outbox.claim_key(KEY, rows[0][KEY]['task_token'], lease, now=now)
    assert isinstance(claimed, Claim), claimed
    return claimed


def test_first_week_stamp_is_part_of_the_claim_payload_contract():
    assert 'first_week_summary' in outbox_firestore_module._PAYLOAD_FIELDS


def test_new_producer_rows_reuse_the_conversation_window(monkeypatch):
    stamp = {'policy_id': 'first_week_summary.v1', 'paid_since': 10, 'window_end_at': 20, 'interval': 'unknown'}

    class Snapshot:
        exists = True

        def to_dict(self):
            return {'created_at': 11, 'first_week_summary': stamp}

    class Ref:
        def get(self, **kwargs):
            assert kwargs['field_paths'] == ['created_at', 'started_at', 'first_week_summary', 'processing_tier']
            return Snapshot()

    class Conversations:
        def document(self, _conversation_id):
            return Ref()

    class User:
        def collection(self, _name):
            return Conversations()

    class Users:
        def document(self, _uid):
            return User()

    class Client:
        def collection(self, _name):
            return Users()

    monkeypatch.setattr(outbox_firestore_module.users_db, 'first_week_stamp_for', lambda *_args: None)
    assert outbox_firestore_module._first_week_for_enqueue(Client(), 'u', 'c') == stamp


def test_enqueue_writes_a_mark_compatible_row_and_wakes_after_commit(rows):
    state_rows, tasks = rows
    result = _enqueue(600.0, policy_id='p1')
    row = state_rows[KEY]
    assert result.row_id == KEY and not result.coalesced and result.wake_token == row['task_token']
    assert row['due_at'] == 120.0 and row['policy_id'] == 'p1' and row['uid'] == 'u'
    assert tasks[-1]['task_token'] == row['task_token']  # non-transactional enqueue wakes itself
    # The same row is claimable by today's run(): row compatibility (invariant 7).
    assert reprocess.run(KEY, row['task_token'], lambda *_: None, now=601) == 'processed'
    assert KEY not in state_rows


def test_enqueue_coalesces_with_min_and_max_rules(rows):
    state_rows, _tasks = rows
    _enqueue(600.0)
    state_rows[KEY]['summary_seen'] = True
    assert _enqueue(900.0, coalesce='max').coalesced
    assert state_rows[KEY]['due_at'] == 900.0 and state_rows[KEY]['version'] == 2
    assert _enqueue(300.0, coalesce='min').coalesced
    assert state_rows[KEY]['due_at'] == 300.0 and state_rows[KEY]['version'] == 3
    assert len(state_rows) == 1


def test_enqueue_rejects_a_foreign_dedupe_key(rows):
    with pytest.raises(ValueError):
        outbox.enqueue(reprocess.key('u', 'other'), 'u', PAYLOAD, 1.0, now=0.0)


def test_claim_key_fences_stale_wakes_busy_leases_and_not_due_rows(rows):
    state_rows, tasks = rows
    _enqueue(600.0)
    token = state_rows[KEY]['task_token']
    assert outbox.claim_key(KEY, 'f' * 32, 120, now=700) is Outcome.STALE
    deferred = outbox.claim_key(KEY, token, 120, now=10)
    assert deferred is Outcome.DEFERRED
    assert state_rows[KEY]['task_token'] != token and tasks[-1]['task_token'] == state_rows[KEY]['task_token']
    assert outbox.claim_key(KEY, token, 120, now=700) is Outcome.STALE  # the old wake is now stale
    claim = _claim(rows, now=700)
    assert claim.owner_id == 'u' and claim.attempt == 1 and claim.payload['conversation_id'] == 'c'
    assert outbox.claim_key(KEY, claim.wake_token, 120, now=701) is Outcome.BUSY


def test_privacy_fence_discards_before_claim(rows, monkeypatch):
    _enqueue(1.0)
    monkeypatch.setattr(custody, 'discard_blocked', lambda _row_id, **_kwargs: True)
    assert outbox.claim_key(KEY, rows[0][KEY]['task_token'], 120, now=10) is Outcome.DISCARDED


def test_lease_token_fences_every_later_call(rows):
    state_rows, _tasks = rows
    _enqueue(1.0)
    first = _claim(rows, now=10, lease=120)
    assert outbox.heartbeat(first, 120, now=100)
    assert state_rows[KEY]['lease_until'] == 220
    assert not outbox.heartbeat(first, 120, now=221)  # expired leases are not renewed
    second = _claim(rows, now=300)
    assert second.lease_token != first.lease_token and second.attempt == 2
    assert not outbox.ack(first, 'processed', now=301)
    assert not outbox.release(first, 'locked', now=301)
    assert outbox.defer(first, 900, 'policy_defer', now=301) is None
    assert outbox.ack(second, 'processed', now=302)


def test_ack_retires_or_rearms_by_version(rows):
    state_rows, tasks = rows
    _enqueue(1.0)
    claim = _claim(rows, now=10)
    _enqueue(50.0, now=20)  # an append during processing bumps the version
    assert outbox.ack(claim, 'processed', now=30)
    assert state_rows[KEY]['lease_until'] == 0 and state_rows[KEY]['task_token'] != claim.wake_token
    assert tasks[-1]['task_token'] == state_rows[KEY]['task_token']
    again = _claim(rows, now=60)
    assert outbox.ack(again, 'processed', now=61)
    assert KEY not in state_rows


def test_a_wake_token_rotated_under_a_live_lease_does_not_strand_the_holder(rows):
    """M1 L09-3: a producer (mark_update / mark_effects) may rotate task_token mid-lease; invariant 1 fences
    on lease_token only, so the live holder still records its summary and settles."""
    state_rows, _tasks = rows
    _enqueue(1.0)
    claim = _claim(rows, now=10)
    state_rows[KEY]['task_token'] = 'e' * 32  # mark_effects merges a new token and keeps the lease
    assert outbox.heartbeat(claim, 120, now=20)
    assert outbox.record_summary(claim)
    assert outbox.ack(claim, 'processed', now=21)
    assert state_rows[KEY]['dormant'] and state_rows[KEY]['summary_seen']


def test_release_after_a_rotation_rearms_under_a_fresh_wake(rows):
    """The queue retries the released (now stale) task, and the rotated wake may have been answered BUSY."""
    state_rows, tasks = rows
    _enqueue(1.0)
    claim = _claim(rows, now=10)
    state_rows[KEY]['task_token'] = 'e' * 32
    assert outbox.release(claim, 'dependency', now=20)
    fresh = state_rows[KEY]['task_token']
    assert fresh not in ('e' * 32, claim.wake_token) and tasks[-1]['task_token'] == fresh
    assert state_rows[KEY]['lease_until'] == 0 and state_rows[KEY]['owner'] is None


def test_release_without_a_rotation_keeps_the_wake_for_the_queue_retry(rows):
    state_rows, tasks = rows
    _enqueue(1.0)
    claim = _claim(rows, now=10)
    woken = len(tasks)
    assert outbox.release(claim, 'dependency', now=20)
    assert state_rows[KEY]['task_token'] == claim.wake_token and len(tasks) == woken


def test_record_summary_keeps_a_dormant_receipt(rows):
    state_rows, _tasks = rows
    _enqueue(1.0)
    claim = _claim(rows, now=10)
    assert outbox.record_summary(claim)
    assert outbox.ack(claim, 'processed', now=11)
    receipt = state_rows[KEY]
    assert receipt['dormant'] and receipt['summary_seen'] and receipt['uid'] is None
    assert receipt[RECEIPT_OWNER_FIELD] == receipt_owner_key('u')
    assert 'summary_seen_by' not in receipt


def test_defer_mints_a_new_wake_and_release_keeps_it(rows):
    state_rows, tasks = rows
    _enqueue(1.0)
    claim = _claim(rows, now=10)
    token = outbox.defer(claim, 500.0, 'open_live_target', now=11)
    assert token and token != claim.wake_token and tasks[-1]['task_token'] == token
    assert state_rows[KEY]['deferred_reason'] == 'open_live_target' and state_rows[KEY]['due_at'] == 500.0
    claim = _claim(rows, now=600)
    assert outbox.release(claim, 'locked', now=601)
    assert state_rows[KEY]['lease_until'] == 0 and state_rows[KEY]['task_token'] == claim.wake_token
    assert isinstance(outbox.claim_key(KEY, claim.wake_token, 120, now=602), Claim)  # the queue retry claims


def test_long_stuck_custody_deferral_polls_hourly_on_the_consumer_route(rows):
    # The C3 consumer serves prod; the same episode rule as the sync handler's run() applies (#24264).
    state_rows, _ = rows
    grace = reprocess.STUCK_DEFER_GRACE_SECONDS
    _enqueue(1.0)
    claim = _claim(rows, now=10)
    outbox.defer(claim, 130.0, 'redirect_unresolved', now=10)
    assert state_rows[KEY]['deferred_since'] == 10 and state_rows[KEY]['due_at'] == 130.0  # fresh: cadence kept
    late = 10 + grace
    claim = _claim(rows, now=late)
    outbox.defer(claim, late + 120, 'redirect_unresolved', now=late)
    assert state_rows[KEY]['deferred_since'] == 10
    assert state_rows[KEY]['due_at'] == late + reprocess.STUCK_DEFER_POLL_SECONDS
    assert state_rows[KEY]['task_due_at'] == state_rows[KEY]['wake_check_after'] == state_rows[KEY]['due_at']


def test_new_cause_or_completed_callback_restarts_the_consumer_episode(rows):
    state_rows, _ = rows
    grace = reprocess.STUCK_DEFER_GRACE_SECONDS
    _enqueue(1.0)
    outbox.defer(_claim(rows, now=10), 20.0, 'redirect_unresolved', now=10)
    late = 10 + grace
    # A different cause starts a new episode: its first deferral keeps the requested cadence.
    outbox.defer(_claim(rows, now=late), late + 120, 'pending_live_bridge', now=late)
    assert state_rows[KEY]['deferred_since'] == late and state_rows[KEY]['due_at'] == late + 120
    # A cause outside the stuck set never backs off, however long it lasts.
    later = late + grace
    outbox.defer(_claim(rows, now=later), later + 30, 'not_due', now=later)
    assert state_rows[KEY]['due_at'] == later + 30
    # A completed callback ends the episode.
    claim = _claim(rows, now=later + 40)
    _enqueue(later + 1, now=later + 40)  # an append during processing: ack re-arms instead of retiring the row
    assert outbox.ack(claim, 'processed', now=later + 41)
    assert 'deferred_since' not in state_rows[KEY]


def test_transactional_enqueue_defers_the_wake_to_the_caller(rows, monkeypatch):
    state_rows, tasks = rows
    written = {}

    class Snapshot:
        exists = False

        def to_dict(self):
            return None

    class Ref:
        def get(self, transaction):
            return Snapshot()

    class Collection:
        def document(self, _document_id):
            return Ref()

    class Client:
        def collection(self, _name):
            return Collection()

    class Transaction:
        def set(self, _ref, value):
            written['row'] = value

    monkeypatch.setattr(reprocess, 'get_firestore_client', lambda: Client())
    before = len(tasks)
    result = _enqueue(1.0, tx=Transaction())
    assert written['row']['summary_lane'] == 'batch' and result.wake_token == written['row']['task_token']
    assert len(tasks) == before  # no task before the caller commits
    state_rows[KEY] = written['row']  # the caller's commit

    class Stored:
        exists = True

        def to_dict(self):
            return dict(state_rows[KEY])

    Ref.get = lambda self, transaction=None: Stored()
    outbox.wake(KEY, result.wake_token)
    outbox.wake(KEY, 'f' * 32)  # a superseded token never wakes
    assert len(tasks) == before + 1 and tasks[-1]['task_token'] == result.wake_token


def test_sweep_discards_privacy_fenced_rows_instead_of_rewaking(rows, monkeypatch, sweep_query):  # noqa: F811
    _enqueue(1.0)
    monkeypatch.setattr(custody, 'discard_blocked', lambda _row_id: True)
    counts = outbox.sweep(now=10_000)
    assert counts.discarded == 1 and counts.rewoken == 0


def test_selector_serves_only_the_built_kinds():
    assert firestore_outbox(OutboxKind.ENRICHMENT) is outbox
    with pytest.raises(NotImplementedError):
        firestore_outbox(OutboxKind.CAP_HOLD_REDRIVE)  # reserved; provider_stt is lane 8's


def test_pull_claims_due_rows_by_their_stored_wake(rows, monkeypatch):
    state_rows, _tasks = rows
    _enqueue(1.0)
    monkeypatch.setattr(reprocess, 'due_rows', lambda **_: [(key, dict(row)) for key, row in state_rows.items()])
    claims = outbox.claim(5, 120, now=10)
    assert [claim.row_id for claim in claims] == [KEY]
    assert outbox.claim(5, 120, now=11) == []  # the leased row answers BUSY, not a second claim


def test_outbox_for_selects_the_firestore_enrichment_outbox():
    from database.outbox import outbox_for

    assert outbox_for(OutboxKind.ENRICHMENT) is outbox


def test_not_due_deferral_is_not_a_processing_attempt(rows):
    _enqueue(600.0)
    assert outbox.claim_key(KEY, rows[0][KEY]['task_token'], 120, now=10) is Outcome.DEFERRED
    assert not rows[0][KEY].get('claim_attempts')
    assert _claim(rows, now=700).attempt == 1


def test_conformance_factory_uses_the_injected_privacy_check_and_wake(rows, monkeypatch):
    from database.outbox_firestore import FirestoreOutbox

    # Contract (b) seams, as testing/store_fixtures.py injects them: privacy_blocked(owner_id, payload) and
    # create_wake(row_id, wake_token, available_at). The injected creator stands in for the queue binding.
    wakes, blocked = [], set()
    injected = FirestoreOutbox(
        OutboxKind.ENRICHMENT,
        privacy_blocked=lambda owner_id, payload: (owner_id, payload['conversation_id']) in blocked,
        create_wake=lambda row_id, token, at: wakes.append((row_id, token, at)),
    )
    monkeypatch.setattr(custody, 'discard_blocked', Mock(side_effect=AssertionError('default fence used')))
    result = injected.enqueue(KEY, 'u', PAYLOAD, 1.0, now=0.0)
    assert [(row_id, token) for row_id, token, _ in wakes] == [(KEY, result.wake_token)]
    blocked.add(('u', PAYLOAD['conversation_id']))
    assert injected.claim_key(KEY, result.wake_token, 120, now=10) is Outcome.DISCARDED
    assert injected.claim_key(KEY, result.wake_token, 120, now=11) is Outcome.STALE  # the row was discarded
    assert injected.claim_key('not-a-row', result.wake_token, 120, now=12) is Outcome.STALE
    with pytest.raises(NotImplementedError):
        FirestoreOutbox(OutboxKind.CAP_HOLD_REDRIVE)


def test_enqueue_snapshots_the_first_summary_policy_once(rows):
    state_rows, _tasks = rows
    _enqueue(600.0, snapshot_summary=True)
    snapshot = state_rows[KEY]['first_summary_policy']
    assert snapshot is not None and state_rows[KEY]['first_summary_policy_source'] == 'creation'
    _enqueue(900.0, snapshot_summary=True)  # a coalesced append keeps the admitted decision
    assert state_rows[KEY]['first_summary_policy'] == snapshot
    assert state_rows[KEY]['first_summary_policy_source'] == 'creation'


def test_claim_stamps_a_fallback_snapshot_on_a_batch_row_without_one(rows):
    state_rows, _tasks = rows
    _enqueue(1.0)
    state_rows[KEY]['summary_lane'] = 'batch'
    state_rows[KEY].pop('first_summary_policy', None)
    claim = _claim(rows, now=10)
    assert state_rows[KEY]['first_summary_policy_source'] == 'fallback'
    assert claim.payload['first_summary_policy'] == state_rows[KEY]['first_summary_policy']


OPEN = {'due_at': 220.0, 'task_due_at': 220.0, 'task_token': 'old', 'lease_until': 0, 'version': 3}


@pytest.mark.parametrize(
    'row',
    [
        None,
        {**OPEN, 'dormant': True},
        {**OPEN, 'age_gate_parked': True},
        {**OPEN, 'summary_blocked_reason': 'empty_output_exhausted'},
        {**OPEN, 'lease_until': 150.0},
        {**OPEN, 'due_at': 100.0},
    ],
    ids=['missing', 'dormant', 'parked', 'empty_blocked', 'leased', 'already_due'],
)
def test_expedite_never_creates_reopens_or_interrupts_an_obligation(row):
    update = reprocess.expedite_update(100.0)
    assert update(row) == (row, None)


def test_expedite_makes_an_open_obligation_due_now_under_a_new_token():
    new, result = reprocess.expedite_update(100.0)(dict(OPEN))
    assert new is result
    assert (new['due_at'], new['task_due_at'], new['version']) == (100.0, 100.0, 4)
    assert new['task_token'] != 'old'
    # Everything else on the obligation is untouched.
    assert {k: v for k, v in new.items() if k not in {'due_at', 'task_due_at', 'task_token', 'version'}} == {
        'lease_until': 0
    }


@pytest.mark.parametrize(
    ('effects', 'version', 'revision', 'expected'),
    [(True, 2, 7, 7), (False, 2, 7, None), (True, 3, 7, None), (True, 2, True, None), (True, 2, -1, None)],
)
def test_go_eager_metadata_is_scoped_to_the_published_effects_version(effects, version, revision, expected):
    row = dict(
        uid='u',
        owner='owner',
        task_token='a' * 32,
        lease_until=123,
        version=version,
        effects_only=effects,
        go_eager_version=2,
        go_eager_revision=revision,
    )
    claim = outbox_firestore_module._claim(row, KEY)
    assert claim.payload.get('go_eager_revision') == expected


def test_expired_go_notes_reservation_keeps_its_paid_turn_and_releases_new_versions(rows):
    _enqueue(1.0)
    row = rows[0][KEY]
    row.update(go_session_summary='session', go_batch_version=row['version'], go_batch_notes_key='operation')
    assert outbox.claim_key(KEY, row['task_token'], 120, now=1000) == Outcome.BUSY
    assert reprocess.run(KEY, row['task_token'], lambda *_: pytest.fail('duplicate paid turn'), now=1000) == 'busy'
    _enqueue(50.0, now=20)
    assert _claim(rows).lease_token


@pytest.mark.parametrize('route', ['enrichment', 'sync'])
def test_tail_rolls_both_limits_forward_and_delivers_latest_revision_once(rows, route, monkeypatch):
    from utils.enrichment import tail_refresh

    data, tasks = rows
    counts = [tail_refresh.STARTS.labels(window=window) for window in ('30m', '24h')]
    limits = [tail_refresh.LIMITED.labels(window=window) for window in ('30m', '24h')]

    def sample():
        return [
            *[sum(bucket.get() for bucket in metric._buckets) for metric in counts],
            *[metric._value.get() for metric in limits],
        ]

    before = sample()
    # Replay the mutation closure on a discarded transaction attempt before every commit.
    mutate = reprocess._mutate

    def replay(key, operation, **kwargs):
        from copy import deepcopy

        operation(deepcopy(data.get(key)))
        return mutate(key, operation, **kwargs)

    monkeypatch.setattr(reprocess, '_mutate', replay)
    starts, saved = [], []
    reprocess.mark('u', 'c', 'en', end_tail=True, tail_summary_seen=True, now=0)

    def deliver(now, expected):
        token = data[KEY]['task_token']
        if route == 'sync':

            def process(*args):
                starts.append(now)
                saved.append(data[KEY]['version'])
                return {'structured': {'overview': 'Synthetic notes'}}

            assert reprocess.run(KEY, token, process, now=now) == expected
            assert reprocess.run(KEY, token, process, now=now) == 'stale'
        else:
            claim = outbox.claim_key(KEY, token, 120, now=now)
            if expected == 'deferred':
                assert claim == Outcome.DEFERRED
            else:
                assert isinstance(claim, Claim)
                starts.append(now)
                saved.append(claim.payload['version'])
                assert outbox.record_summary(claim)
                assert outbox.ack(claim, 'processed', now=now + 0.25)
            assert outbox.claim_key(KEY, token, 120, now=now) == Outcome.STALE
        assert len(data[KEY]['tail_starts']) <= 12

    for index in range(12):
        now = data[KEY]['due_at']
        if index == 6:
            deliver(now, 'deferred')
            assert data[KEY]['due_at'] == starts[0] + 1800
            now = data[KEY]['due_at']
        deliver(now, 'processed')
        reprocess.mark('u', 'c', 'en', end_tail=True, now=now + 1)
    deliver(data[KEY]['due_at'], 'deferred')
    assert data[KEY]['due_at'] == 86410
    for arrived in (7200, 14400, 18000):
        reprocess.mark('u', 'c', 'en', end_tail=True, now=arrived)
    assert data[KEY]['due_at'] == 86410
    deliver(86410, 'processed')
    assert data[KEY]['dormant'] and saved.count(data[KEY]['version']) == 1
    assert starts[:6] == [10, 31, 72, 153, 314, 635]
    assert all(b - a >= 1800 for a, b in zip(starts, starts[6:]))
    assert starts[12] - starts[0] == 86400
    assert [end - start for end, start in zip(sample(), before)] == [13, 13, 1, 1]


def test_tail_retry_release_and_ack_without_output_keep_prior_starts(rows):
    data, tasks = rows
    reprocess.mark('u', 'c', 'en', end_tail=True, tail_summary_seen=True, now=0)
    first = _claim(rows, now=10)
    assert outbox.release(first, 'dependency_warming', now=11)
    assert outbox.claim_key(KEY, first.wake_token, 120, now=12) == Outcome.DEFERRED
    assert data[KEY]['due_at'] == 30
    second = _claim(rows, now=30)
    assert outbox.ack(second, 'processed', now=31)
    assert data[KEY]['summary_seen']
    assert data[KEY]['uid'] is None and data[KEY][RECEIPT_OWNER_FIELD] == receipt_owner_key('u')
    reprocess.mark('u', 'c', 'en', end_tail=True, now=32)
    assert data[KEY]['due_at'] == 72 and data[KEY]['tail_starts'] == [10, 30]


def test_tail_delay_cannot_take_over_non_tail_sync_or_be_reset_by_it(rows):
    data, _ = rows
    reprocess.mark('u', 'c', 'en', end_tail=True, tail_summary_seen=True, now=0)
    first = _claim(rows, now=10)
    assert outbox.record_summary(first)
    assert outbox.ack(first, 'processed', now=11)
    reprocess.mark('u', 'c', 'en', end_tail=True, now=12)
    data[KEY]['due_at'] = 9000  # A prior daily deferral belongs to tail work alone.
    reprocess.mark('u', 'c', 'en', now=13, sync_hold=True)
    reprocess.mark('u', 'c', 'en', end_tail=True, now=14)
    assert data[KEY]['due_at'] == 613 and data[KEY]['sync_hold']
    claim = _claim(rows, now=613)
    assert data[KEY]['tail_starts'] == [10]
    assert outbox.record_summary(claim)
    assert outbox.ack(claim, 'processed', now=614)
    reprocess.mark('u', 'c', 'en', end_tail=True, now=615)
    assert data[KEY]['due_at'] == 635


@pytest.mark.parametrize('route', ['sync', 'enrichment'])
def test_first_summary_after_end_keeps_deadline_even_with_full_tail_budget(rows, route, monkeypatch):
    data, _ = rows
    monkeypatch.setenv('FIRST_SUMMARY_DEADLINE_SECONDS', '120')
    reprocess.mark('u', 'c', 'en', now=5000, end_tail=True)
    full = [10, 31, 72, 153, 314, 635, 1810, 2411, 3012, 3613, 4214, 4815]
    data[KEY].update(tail_starts=full, due_at=86410)
    reprocess.mark('u', 'c', 'en', now=5050, end_tail=True)
    assert data[KEY]['due_at'] == 5060
    reprocess.mark('u', 'c', 'en', now=5115, end_tail=True)
    assert data[KEY]['due_at'] == data[KEY]['summary_deadline_at'] == 5120
    data[KEY]['due_at'] = 86410  # A worker reading the previous producer's over-budget row.
    if route == 'sync':
        process = Mock(return_value={'structured': {'overview': 'First summary'}})
        assert reprocess.run(KEY, data[KEY]['task_token'], process, now=5120) == 'processed'
        process.assert_called_once()
    else:
        claim = _claim(rows, now=5120)
        assert outbox.record_summary(claim)
        assert outbox.ack(claim, 'processed', now=5121)
    assert data[KEY]['summary_seen'] and data[KEY]['tail_starts'] == full


@pytest.mark.parametrize('duration', [0.25, 8])
def test_eight_hours_of_continuous_words_wait_for_quiet_and_save_once(rows, duration):
    data, wakes = rows
    for at in range(0, 8 * 3600, 5):
        reprocess.mark('u', 'c', 'en', now=at, end_tail=True, tail_summary_seen=True)
        if wakes[0]['task_due_at'] <= at:
            task = wakes.pop(0)
            assert outbox.claim_key(KEY, task['task_token'], 120, now=at) == Outcome.DEFERRED
    assert len(wakes) == 1
    due = data[KEY]['due_at']
    if wakes[0]['task_due_at'] < due:
        task = wakes.pop(0)
        assert outbox.claim_key(KEY, task['task_token'], 120, now=task['task_due_at']) == Outcome.DEFERRED
    claim = _claim(rows, now=due)
    assert claim.payload['version'] == 5760 and data[KEY]['tail_starts'] == [28805]
    assert outbox.record_summary(claim)
    assert outbox.ack(claim, 'processed', now=due + duration)
    assert outbox.claim_key(KEY, claim.wake_token, 120, now=due + duration + 1) == Outcome.STALE


def _deliver_tail(data, route, now, process):
    from utils.enrichment.consumer import EnrichmentConsumer

    token = data[KEY]['task_token']
    if route == 'sync':
        return reprocess.run(KEY, token, process, now=now)
    result = EnrichmentConsumer(outbox, process=process).run_push(KEY, token, now=now)
    return 'processed' if result.outcome == Outcome.DONE else result.outcome.value


@pytest.mark.parametrize('route', ['sync', 'enrichment'])
@pytest.mark.parametrize('provider_accepted', [False, True])
def test_two_hour_outage_retries_without_spending_regular_starts(rows, route, provider_accepted):
    from fastapi import HTTPException
    from utils.enrichment import tail_refresh

    data, _ = rows
    attempts, accepted = [], []
    before = tail_refresh.WARMING_FAILURES._value.get()

    def generate(*args):
        attempts.append(now)
        if provider_accepted:
            accepted.append(now)
        if now == 10:
            reprocess.mark('u', 'c', 'en', now=now + 1, end_tail=True)
        if now < 7200:
            raise HTTPException(status_code=503)
        return {'structured': {'overview': 'Current summary'}}

    reprocess.mark('u', 'c', 'en', now=0, end_tail=True, tail_summary_seen=True)
    for _ in range(15):
        now = data[KEY]['due_at']
        if _deliver_tail(data, route, now, generate) == 'processed':
            break
        assert not data[KEY]['tail_starts']
        assert data[KEY]['tail_warming_starts'] == attempts
    assert attempts == [10 + 900 * i for i in range(9)]
    assert accepted == (attempts if provider_accepted else [])
    assert data[KEY]['tail_starts'] == [7210] and data[KEY]['version'] == 2
    assert data[KEY]['dormant'] and now - 7200 == 10
    assert tail_refresh.WARMING_FAILURES._value.get() - before == 8


@pytest.mark.parametrize('route', ['sync', 'enrichment'])
def test_twelve_warming_failures_cannot_guess_the_next_outcome(rows, route):
    from fastapi import HTTPException
    from utils.enrichment import tail_refresh

    data, _ = rows
    metric = tail_refresh.LIMITED.labels(window='warming_24h')
    before = metric._value.get()
    reprocess.mark('u', 'c', 'en', now=0, end_tail=True, tail_summary_seen=True)
    failed = Mock(side_effect=HTTPException(status_code=503))
    for _ in range(13):
        assert _deliver_tail(data, route, data[KEY]['due_at'], failed) == 'deferred'
    assert failed.call_count == 12
    assert data[KEY]['tail_warming_starts'] == [10 + 900 * i for i in range(12)]
    assert data[KEY]['due_at'] == 86410 and metric._value.get() == before + 1
    assert (
        _deliver_tail(data, route, 86410, Mock(return_value={'structured': {'overview': 'New notes'}})) == 'processed'
    )
    assert len(data[KEY]['tail_warming_starts']) == 11 and data[KEY]['tail_starts'] == [86410]


@pytest.mark.parametrize('route', ['sync', 'enrichment'])
def test_warming_start_still_counts_in_rolling_half_hour(rows, route):
    from fastapi import HTTPException

    data, _ = rows
    data[KEY] = dict(version=5, dormant=True, summary_seen=True, tail_starts=[10, 31, 72, 153, 314])
    reprocess.mark('u', 'c', 'en', end_tail=True, now=315)
    failed = Mock(side_effect=HTTPException(status_code=503))
    assert _deliver_tail(data, route, 635, failed) == 'deferred'
    assert _deliver_tail(data, route, 1535, failed) == 'deferred'
    assert data[KEY]['due_at'] == 1810 and failed.call_count == 1
    assert data[KEY]['tail_warming_starts'] == [635]


@pytest.mark.parametrize('route', ['sync', 'enrichment'])
def test_warming_with_a_saved_lease_receipt_stays_regular(rows, route):
    from fastapi import HTTPException
    from utils.enrichment import tail_refresh

    data, _ = rows
    before = tail_refresh.WARMING_FAILURES._value.get()
    reprocess.mark('u', 'c', 'en', end_tail=True, tail_summary_seen=True, now=0)

    def saved_then_lost_response(*args):
        claimed = outbox_firestore_module._claim(data[KEY], KEY)
        assert outbox.record_summary(claimed)
        raise HTTPException(status_code=503)

    assert _deliver_tail(data, route, 10, saved_then_lost_response) == 'deferred'
    assert data[KEY]['tail_starts'] == [10]
    assert not data[KEY].get('tail_warming_starts')
    assert tail_refresh.WARMING_FAILURES._value.get() == before


@pytest.mark.parametrize('route', ['sync', 'enrichment'])
def test_ambiguous_summary_commit_keeps_its_regular_charge(rows, route):
    from fastapi import HTTPException
    from utils.enrichment import tail_refresh

    data, _ = rows
    reprocess.mark('u', 'c', 'en', end_tail=True, tail_summary_seen=True, now=0)

    def ambiguous(*args):
        tail_refresh.writing_summary()
        raise HTTPException(status_code=503)

    if route == 'sync':
        with pytest.raises(HTTPException):
            _deliver_tail(data, route, 10, ambiguous)
    else:
        assert _deliver_tail(data, route, 10, ambiguous) == 'retry'
    assert data[KEY]['tail_starts'] == [10] and not data[KEY].get('tail_warming_starts')


@pytest.mark.parametrize('delivered', [True, False])
def test_committed_end_tail_preserves_first_summary_and_processing_hold(rows, delivered):
    import threading
    from utils.sync import legacy_segment_core, processing_hold
    from utils.sync.intake_completion import complete_sync_intake

    data, _ = rows
    assigned = {
        'id': 'c',
        'sync_relevance': 'keep',
        'sync_content_revision': 1,
        'end_tail_revision': 1,
        processing_hold.FIELD: {'late_runs': 0},
        'structured': {'overview': 'Original summary'} if delivered else {},
    }
    response = {'updated_memories': set()}
    complete_sync_intake(
        uid='u',
        assigned=assigned,
        created=False,
        survivors=[],
        response=response,
        lock=threading.Lock(),
        language='en',
        audio_enabled=False,
        store_audio=Mock(),
        finish=Mock(),
        mark_finalize=Mock(),
        acknowledge=Mock(),
    )
    legacy_segment_core._reprocess_merged_conversations('u', response)
    row = data[KEY]
    assert row['sync_hold'] and '_end_tails' not in response
    assert reprocess.first_summary_pending(row) is (not delivered)
    assert row['due_at'] == row['latest_pending_at'] + 10


@pytest.mark.parametrize('route', ['sync', 'enrichment'])
@pytest.mark.parametrize('warming', [False, True])
def test_mixed_daily_limits_require_both_outcomes_to_have_space(rows, route, warming):
    from fastapi import HTTPException

    data, _ = rows
    data[KEY] = dict(
        version=22,
        summary_seen=True,
        dormant=True,
        tail_starts=[10 + 1800 * i for i in range(11)],
        tail_warming_starts=[910 + 1800 * i for i in range(11)],
    )
    reprocess.mark('u', 'c', 'en', end_tail=True, now=25000)
    process = Mock(return_value={'structured': {'overview': 'New notes'}})
    if warming:
        process.side_effect = HTTPException(status_code=503)
    _deliver_tail(data, route, 25600, process)
    if not warming:
        reprocess.mark('u', 'c', 'en', end_tail=True, now=25601)
    assert _deliver_tail(data, route, data[KEY]['due_at'], process) == 'deferred'
    assert process.call_count == 1
    assert len(data[KEY]['tail_starts']) == (11 if warming else 12)
    assert len(data[KEY]['tail_warming_starts']) == (12 if warming else 11)
    assert data[KEY]['due_at'] == (87310 if warming else 86410)
