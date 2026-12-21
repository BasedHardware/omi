"""FirestoreEnrichmentOutbox state machine on the in-memory row store (contract (b)).

The emulator conformance suite (lane 12, ``tests/integration/test_outbox_conformance.py``) proves Firestore
persistence; this file pins the row semantics and their compatibility with ``mark``/``run``.
"""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import database.outbox_firestore as outbox_firestore_module
from database.enrichment_outbox_schema import RECEIPT_OWNER_FIELD, receipt_owner_key
from database.guarded_scan import SATURATED as SCAN_SATURATED
from database.outbox import Claim, Outcome, OutboxKind
from database.outbox_firestore import ENRICHMENT_OUTBOX as outbox, FirestoreOutbox, firestore_outbox
from tests.unit.test_sync_reprocess_coalesce import state, sweep_query  # noqa: F401
from utils.enrichment import custody
from utils.enrichment import outbox as reprocess
from utils.enrichment import scan as enrichment_scan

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


def test_consumer_route_backs_off_only_when_switched_on(rows, monkeypatch):
    # outbox_firestore.defer: wake_check_after follows due, so the sweep cannot re-wake before the new due.
    state_rows, tasks = rows

    def episode_ages(end):
        now, ages = 10.0, []
        while now < end:
            claim = _claim(rows, now=now)
            token = outbox.defer(claim, now + reprocess.LIVE_DEFER_SECONDS, 'pending_live_bridge', now=now)
            row = state_rows[KEY]
            assert row['deferred_since'] == 10 and tasks[-1]['task_token'] == token == row['task_token']
            assert row['due_at'] == row['task_due_at'] == row['wake_check_after']
            ages.append(now - 10)
            now = row['due_at']
        return ages

    _enqueue(1.0)
    initial = dict(state_rows[KEY])
    monkeypatch.delenv('ENRICHMENT_STUCK_DEFER_PROGRESSIVE_BACKOFF', raising=False)  # unset is the default: off
    default = episode_ages(10 + 26 * 3600)
    state_rows[KEY] = dict(initial)
    monkeypatch.setenv('ENRICHMENT_STUCK_DEFER_PROGRESSIVE_BACKOFF', 'true')
    progressive = episode_ages(10 + 26 * 3600)
    grace = reprocess.STUCK_DEFER_GRACE_SECONDS

    def windows(ages):
        return sum(a < grace for a in ages), sum(grace <= a < 86400 for a in ages), sum(86400 <= a for a in ages)

    assert windows(default) == (180, 18, 2)
    assert windows(progressive) == (22, 18, 2)
    assert progressive[:6] == default[:6]
    poll = reprocess.STUCK_DEFER_POLL_SECONDS
    assert all(
        b - a <= max(reprocess.LIVE_DEFER_SECONDS, min(a / 4, poll)) for a, b in zip(progressive, progressive[1:])
    )


@pytest.mark.parametrize('progressive', ['false', 'true'])
def test_consumer_route_keeps_the_caller_floor_and_episode_rules(rows, monkeypatch, progressive):
    monkeypatch.setenv('ENRICHMENT_STUCK_DEFER_PROGRESSIVE_BACKOFF', progressive)
    state_rows, _ = rows
    _enqueue(1.0)
    outbox.defer(_claim(rows, now=10), 10 + 120, 'open_live_target', now=10)
    assert state_rows[KEY]['deferred_since'] == 10 and state_rows[KEY]['due_at'] == 130  # fresh: caller's wake
    at = 10 + 2 * 3600
    outbox.defer(_claim(rows, now=at), at + 3 * 3600, 'open_live_target', now=at)
    assert state_rows[KEY]['due_at'] == at + 3 * 3600  # never earlier than the caller's own wake
    later = at + 3 * 3600
    outbox.defer(_claim(rows, now=later), later + 30, 'pending_live_bridge', now=later)
    assert state_rows[KEY]['deferred_since'] == later and state_rows[KEY]['due_at'] == later + 30  # new episode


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


def _install_paged_due_query(state_rows, monkeypatch):
    """Fake Firestore collection that enforces <=100 per-page limits and DocumentSnapshot start_after cursors."""
    stream_calls: list[tuple[int, tuple | None]] = []

    class _Snapshot:
        exists = True

        def __init__(self, doc_id: str, row: dict):
            self.id = doc_id
            self.reference = SimpleNamespace(id=doc_id)
            self._row = dict(row)

        def to_dict(self):
            return dict(self._row)

    class _Query:
        def __init__(self, max_due=None, orders=(), page_limit=100, cursor=None):
            self._max_due = max_due
            self._orders = orders
            self._limit = page_limit
            self._cursor = cursor

        def where(self, field, op, value):
            assert (field, op) == ('due_at', '<=')
            return _Query(value, self._orders, self._limit, self._cursor)

        def order_by(self, field):
            return _Query(self._max_due, (*self._orders, field), self._limit, self._cursor)

        def limit(self, count):
            assert 1 <= count <= 100
            return _Query(self._max_due, self._orders, count, self._cursor)

        def start_after(self, snapshot):
            if isinstance(snapshot, dict):
                raise TypeError('Firestore query ordered by __name__ requires a DocumentSnapshot cursor')
            assert isinstance(snapshot, _Snapshot)
            row = snapshot.to_dict()
            return _Query(self._max_due, self._orders, self._limit, (row['due_at'], snapshot.id))

        def stream(self):
            assert self._orders == ('due_at', '__name__')
            stream_calls.append((self._limit, self._cursor))
            items = [
                (doc_id, dict(row))
                for doc_id, row in state_rows.items()
                if row.get('due_at') is not None and row['due_at'] <= self._max_due
            ]
            items.sort(key=lambda item: (item[1]['due_at'], item[0]))
            if self._cursor is not None:
                items = [item for item in items if (item[1]['due_at'], item[0]) > self._cursor]
            page = items[: self._limit]
            return [_Snapshot(doc_id, row) for doc_id, row in page]

    class _Collection(_Query):
        def document(self, doc_id):
            def _get(transaction=None):
                if doc_id in state_rows:
                    return _Snapshot(doc_id, state_rows[doc_id])
                return SimpleNamespace(exists=False, to_dict=lambda: None)

            return SimpleNamespace(id=doc_id, get=_get)

    monkeypatch.setattr(
        reprocess,
        'get_firestore_client',
        lambda: SimpleNamespace(collection=lambda name: _Collection() if name == reprocess.COLLECTION else None),
    )
    return stream_calls


def test_pl002_live_lease_prefix_cannot_hide_runnable_work(rows, monkeypatch):
    state_rows, _tasks = rows
    stream_calls = _install_paged_due_query(state_rows, monkeypatch)
    t0 = 1000.0
    for i in range(101):
        cid = f'leased-{i}'
        queued = outbox.enqueue(
            reprocess.key('u', cid), 'u', {'conversation_id': cid, 'language': 'en'}, t0 - 200 + i, now=t0
        )
        assert isinstance(outbox.claim_key(queued.row_id, queued.wake_token, 120.0, now=t0), Claim)
    valid = outbox.enqueue(
        reprocess.key('u', 'runnable'), 'u', {'conversation_id': 'runnable', 'language': 'en'}, t0, now=t0
    )

    claims = outbox.claim(1, 120.0, now=t0 + 1)
    assert [claim.row_id for claim in claims] == [valid.row_id]
    assert len(stream_calls) >= 2
    assert outbox.ack(claims[0], 'done', now=t0 + 2)
    assert outbox.claim(1, 120.0, now=t0 + 3) == []


def test_pl002_retired_privacy_prefix_cannot_consume_the_claim_budget(rows, monkeypatch):
    state_rows, _tasks = rows
    stream_calls = _install_paged_due_query(state_rows, monkeypatch)
    t0 = 1000.0
    blocked: set[tuple[str, str]] = set()
    injected = FirestoreOutbox(
        OutboxKind.ENRICHMENT,
        privacy_blocked=lambda owner_id, payload: (owner_id, payload['conversation_id']) in blocked,
        create_wake=lambda *_args: None,
    )
    for i in range(101):
        cid = f'deleted-{i}'
        injected.enqueue(reprocess.key('u', cid), 'u', {'conversation_id': cid, 'language': 'en'}, t0 - 200 + i, now=t0)
        blocked.add(('u', cid))
    valid = injected.enqueue(
        reprocess.key('u', 'runnable'), 'u', {'conversation_id': 'runnable', 'language': 'en'}, t0, now=t0
    )

    claims = injected.claim(1, 120.0, now=t0)
    assert [claim.row_id for claim in claims] == [valid.row_id]
    assert len(stream_calls) >= 2
    assert set(state_rows) == {valid.row_id}
    assert injected.ack(claims[0], 'done', now=t0 + 1)
    assert injected.claim(1, 120.0, now=t0 + 2) == []


def test_pl003_explicit_backlog_budget_is_not_silently_capped_at_100(rows, monkeypatch):
    state_rows, _tasks = rows
    stream_calls = _install_paged_due_query(state_rows, monkeypatch)
    t0 = 1000.0
    expected = {
        outbox.enqueue(
            reprocess.key('u', f'due-{i:03}'),
            'u',
            {'conversation_id': f'due-{i:03}', 'language': 'en'},
            t0 - 200 + i,
            now=t0,
        ).row_id
        for i in range(125)
    }
    future = outbox.enqueue(
        reprocess.key('u', 'future'),
        'u',
        {'conversation_id': 'future', 'language': 'en'},
        t0 + 60,
        now=t0,
    )

    claims = outbox.claim(125, 120.0, now=t0)
    assert len(claims) == 125
    assert {claim.row_id for claim in claims} == expected
    assert all(claim.attempt == 1 for claim in claims)
    assert len(stream_calls) == 2
    assert outbox.claim(125, 120.0, now=t0 + 1) == []
    for claim in claims:
        assert outbox.ack(claim, 'done', now=t0 + 2)
    assert outbox.claim(125, 120.0, now=t0 + 59) == []
    assert [claim.row_id for claim in outbox.claim(125, 120.0, now=t0 + 60)] == [future.row_id]


def test_due_rows_passes_real_firestore_document_snapshot_cursor_across_pages():
    import threading
    from google.auth.credentials import AnonymousCredentials
    from google.cloud import firestore
    from google.cloud.firestore_v1.base_document import DocumentSnapshot
    from google.cloud.firestore_v1.query import Query

    client = firestore.Client(project='test-outbox', credentials=AnonymousCredentials())
    # Simulate an active gRPC channel lock on the live client (deepcopying a dict with a DocumentReference fails).
    client._live_channel_lock = threading.Lock()
    collection = client.collection(reprocess.COLLECTION)

    page1 = [
        DocumentSnapshot(
            reference=collection.document(f'{i:064x}'),
            data={'due_at': 10.0 + i, 'lease_until': 0.0, 'task_token': f'{i + 1:032x}'},
            exists=True,
            read_time=None,
            create_time=None,
            update_time=None,
        )
        for i in range(2)
    ]
    page2 = [
        DocumentSnapshot(
            reference=collection.document(f'{2:064x}'),
            data={'due_at': 12.0, 'lease_until': 0.0, 'task_token': f'{3:032x}'},
            exists=True,
            read_time=None,
            create_time=None,
            update_time=None,
        )
    ]
    seen_queries = []

    def fake_stream(self, *_args, **_kwargs):
        pb = self._to_protobuf()
        seen_queries.append(pb)
        return iter(page1 if len(seen_queries) == 1 else page2)

    original_stream = Query.stream
    Query.stream = fake_stream
    try:
        yielded = list(reprocess.due_rows(now=100.0, limit=2, client=client))
    finally:
        Query.stream = original_stream

    assert [doc_id for doc_id, _ in yielded] == [f'{0:064x}', f'{1:064x}', f'{2:064x}']
    assert len(seen_queries) == 2
    assert not seen_queries[0]._pb.HasField('start_at')
    assert seen_queries[1]._pb.HasField('start_at')
    assert seen_queries[1].start_at.before is False
    assert seen_queries[1].start_at.values[0].double_value == 11.0
    assert seen_queries[1].start_at.values[1].reference_value.endswith(f'/{reprocess.COLLECTION}/{1:064x}')


def test_pl004_failed_wakes_are_errors_until_a_repair_actually_succeeds(rows, monkeypatch):
    state_rows, _tasks = rows
    stream_calls = _install_paged_due_query(state_rows, monkeypatch)
    monkeypatch.setattr(enrichment_scan, 'observe', lambda *_: None)

    wakes: list[tuple[str, str, float]] = []
    fail_wakes = [False]

    def create_wake(row_id: str, token: str, available_at: float) -> None:
        if fail_wakes[0]:
            raise RuntimeError('simulated Cloud Tasks outage')
        wakes.append((row_id, token, available_at))

    injected = FirestoreOutbox(
        OutboxKind.ENRICHMENT,
        privacy_blocked=lambda *_args: False,
        create_wake=create_wake,
    )
    t0 = 1000.0
    tx = SimpleNamespace(set=lambda ref, value: state_rows.__setitem__(ref.id, dict(value)))
    queued = {
        injected.enqueue(
            reprocess.key('u', f'pending-{i}'),
            'u',
            {'conversation_id': f'pending-{i}', 'language': 'en'},
            t0 - 10 + i,
            tx=tx,
            now=t0,
        ).row_id
        for i in range(3)
    }
    assert wakes == []

    fail_wakes[0] = True
    failed = injected.sweep(now=t0 + 1, limit=2)
    assert (failed.rewoken, failed.expired_leases, failed.discarded, failed.errors) == (0, 0, 0, 3)
    assert wakes == []
    assert all(state_rows[row_id].get('wake_check_after', 0) == 0 for row_id in queued)
    assert len(stream_calls) == 2

    fail_wakes[0] = False
    repaired = injected.sweep(now=t0 + 2, limit=2)
    assert (repaired.rewoken, repaired.expired_leases, repaired.discarded, repaired.errors) == (3, 0, 0, 0)
    assert {row_id for row_id, _, _ in wakes} == queued
    assert len(stream_calls) == 4

    wakes.clear()
    settled = injected.sweep(now=t0 + 3, limit=2)
    assert (settled.rewoken, settled.expired_leases, settled.discarded, settled.errors) == (0, 0, 0, 0)
    assert wakes == []


def test_due_rows_cursor_survives_page_boundary_row_deletion_mid_scan(rows, monkeypatch):
    state_rows, _tasks = rows
    stream_calls = _install_paged_due_query(state_rows, monkeypatch)
    t0 = 1000.0
    ordered_ids = []
    for i in range(4):
        cid = f'boundary-{i}'
        res = outbox.enqueue(
            reprocess.key('u', cid),
            'u',
            {'conversation_id': cid, 'language': 'en'},
            t0 + i,
            now=t0,
        )
        ordered_ids.append(res.row_id)

    seen_ids = []
    for row_id, _row in reprocess.due_rows(now=t0 + 10, limit=2):
        seen_ids.append(row_id)
        if row_id == ordered_ids[1]:
            # Delete page 1's boundary row before advancing to page 2.
            state_rows.pop(row_id)

    assert seen_ids == ordered_ids
    assert len(stream_calls) == 3


def test_pull_claim_stops_at_max_pages_and_records_saturated(rows, monkeypatch):
    state_rows, _tasks = rows
    stream_calls = _install_paged_due_query(state_rows, monkeypatch)
    monkeypatch.setattr(reprocess, 'PULL_MAX_PAGES', 3)
    t0 = 1000.0
    # 120 live-leased prefix rows span 4 pages of 32; cap at 3 pages so one pull cannot walk the whole collection.
    for i in range(120):
        cid = f'leased-cap-{i:03}'
        queued = outbox.enqueue(
            reprocess.key('u', cid), 'u', {'conversation_id': cid, 'language': 'en'}, t0 - 300 + i, now=t0
        )
        assert isinstance(outbox.claim_key(queued.row_id, queued.wake_token, 120.0, now=t0), Claim)
    outbox.enqueue(
        reprocess.key('u', 'behind-cap'), 'u', {'conversation_id': 'behind-cap', 'language': 'en'}, t0, now=t0
    )

    before = SCAN_SATURATED.labels(loop=reprocess.PULL_LOOP_NAME)._value.get()
    claims = outbox.claim(1, 120.0, now=t0 + 1)
    assert claims == []
    assert len(stream_calls) == 3
    assert SCAN_SATURATED.labels(loop=reprocess.PULL_LOOP_NAME)._value.get() == before + 1


def test_pull_claim_stops_at_deadline_and_records_saturated(rows, monkeypatch):
    state_rows, _tasks = rows
    stream_calls = _install_paged_due_query(state_rows, monkeypatch)
    t0 = 1000.0
    for i in range(70):
        cid = f'leased-deadline-{i:03}'
        queued = outbox.enqueue(
            reprocess.key('u', cid), 'u', {'conversation_id': cid, 'language': 'en'}, t0 - 200 + i, now=t0
        )
        assert isinstance(outbox.claim_key(queued.row_id, queued.wake_token, 120.0, now=t0), Claim)

    # First clock read at loop start (0.0); once page 1 finishes, clock jumps past PULL_DEADLINE_SECONDS.
    ticks = iter([0.0] + [0.1] * 32 + [reprocess.PULL_DEADLINE_SECONDS + 1.0])
    monkeypatch.setattr(reprocess, 'monotonic', lambda: next(ticks, reprocess.PULL_DEADLINE_SECONDS + 1.0))

    before = SCAN_SATURATED.labels(loop=reprocess.PULL_LOOP_NAME)._value.get()
    claims = outbox.claim(1, 120.0, now=t0 + 1)
    assert claims == []
    assert len(stream_calls) == 1
    assert SCAN_SATURATED.labels(loop=reprocess.PULL_LOOP_NAME)._value.get() == before + 1
