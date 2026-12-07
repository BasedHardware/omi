"""One pending recording that trips a closure budget on every pass must not freeze the owner's backlog (#27655)."""

from datetime import datetime, timedelta, timezone

import pytest

from database import conversations_v3 as store
from database.conversations_v3_row_codec import HARD_DOCUMENT_LIMIT
from utils.conversations.v3 import Conflict, UnlockedPage, metrics, service
from utils.metrics import OMI_FALLBACK_TOTAL
from utils.firestore_document_size import estimate_firestore_document_bytes
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestoreCollection, StrictFirestoreDocument
from tests.unit.test_conversations_v3_derived_budget import claim, derived
from tests.unit.test_conversations_v3_review import AT, MemoryQuery, source
from tests.unit.test_conversations_v3_size_quarantine import C, LEASE, hold, lease, owner, pending  # noqa: F401

BUDGET = 'v3_derived_budget'
SOURCES = 'v3_source_closure_budget'
PASSES = store.HEAD_SET_ASIDE_PASSES
RUN, LIST, WHY = store.BLOCKED_HEAD_FIELD, store.SIZE_QUARANTINE_FIELD, store.SET_ASIDE_REASON_FIELD


@pytest.fixture
def switched_on(owner, monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_HEAD_SET_ASIDE', 'on')
    started_by = store._pending_started_by
    # StrictFirestore models no queries: the peers of a head are read from the same rows through MemoryQuery.
    monkeypatch.setattr(
        store,
        '_pending_started_by',
        lambda coll, at, limit: started_by(
            owner.client.document('/'.join(coll._path)) if isinstance(coll, StrictFirestoreCollection) else coll,
            at,
            limit,
        ),
    )


def timed(lease, rid, hours=0, **updates):
    """A pending ten-second recording ``hours`` after AT."""
    at = AT + timedelta(hours=hours)
    row = {'started_at': at, 'finished_at': at + timedelta(seconds=10), 'v3_pending_since': at, **updates}
    lease.rows[C + rid] = source(rid, **row)


def park(head='a', reason=BUDGET, times=1):
    for _ in range(times):
        assert store.record_blocked('u', 'token', reason, head=head)


def ripen(held):
    """The run's first park is HEAD_SET_ASIDE_SPAN old."""
    held[RUN]['since'] -= store.HEAD_SET_ASIDE_SPAN


def run_out(held, head='a', reason=BUDGET):
    park(head, reason, times=PASSES - 1)
    ripen(held)
    park(head, reason)


def counted(reason, outcome):
    return metrics.SET_ASIDE.labels(reason, outcome)._value.get()


def fallbacks(outcome, to_mode='head_set_aside', reason='closure_budget'):
    labels = dict(component='conversations_v3', from_mode='pending_retry', to_mode=to_mode, reason=reason)
    return OMI_FALLBACK_TOTAL.labels(**labels, outcome=outcome)._value.get()


def test_the_run_is_the_backoff_ladder_of_an_owner_nothing_else_unparks():
    # Parks one to four wait 5, 10, 20 and 40 minutes; the fifth is the first to wait the full hour, after which
    # the owner is retried hourly for good. A head that fails that whole ladder the same way is not transient.
    delays = [timedelta(minutes=5) * (2 ** min(count - 1, 6)) for count in range(1, PASSES + 1)]
    assert all(delay < store.BLOCKED_BACKOFF_MAX for delay in delays[:-1])
    assert delays[-1] >= store.BLOCKED_BACKOFF_MAX
    assert sum(delays[:-1], timedelta()) == store.HEAD_SET_ASIDE_SPAN


def test_a_head_is_set_aside_after_its_run_and_the_next_seed_skips_the_backoff(lease, switched_on):
    timed(lease, 'a')
    timed(lease, 'b', 1)
    held = lease.rows[LEASE]
    before = counted(BUDGET, 'set_aside'), fallbacks('degraded')
    park(times=PASSES + 2)
    # Enough parks, but inside the span (commits of other work keep restarting the backoff ladder): not yet.
    # The head is on record, nothing is skipped and the owner waits out the usual backoff.
    assert LIST not in held
    assert {key: held[RUN][key] for key in ('id', 'reason', 'passes')} == {
        'id': 'a',
        'reason': BUDGET,
        'passes': PASSES,
    }
    assert store.backoff_state('u')[0] is not None and store.size_quarantined('u') == frozenset()
    ripen(held)
    park()
    assert held[LIST] == ['a'] and held[WHY] == {'a': BUDGET} and held[RUN] is None
    assert store.size_quarantined('u') == {'a'} and store.held_quarantine('u') == {'a'}
    # The backlog behind the head is not blocked: the next seed runs without the backoff.
    assert store.backoff_state('u') == (None, BUDGET)
    # The real counters: the shared fallback metric keeps the reason instead of folding it into "other".
    assert (counted(BUDGET, 'set_aside'), fallbacks('degraded')) == (before[0] + 1, before[1] + 1)
    assert fallbacks('degraded', reason='other') == 0


def test_only_another_head_or_reason_restarts_the_run(lease, switched_on):
    timed(lease, 'a')
    timed(lease, 'b', 1)
    held = lease.rows[LEASE]
    park(times=2)
    held['v3_blocked_count'] = 0  # A commit of other work (the open window) cleared the park in between.
    park()
    assert held[RUN]['passes'] == 3
    # Parks no head answers for (an open window was loaded too, or another conflict) prove nothing either way.
    assert store.record_blocked('u', 'token', BUDGET, on_open=True)
    assert store.record_blocked('u', 'token', 'document_too_large')
    park()
    assert held[RUN]['passes'] == 4
    park(head='b')  # Another head: its own run.
    assert (held[RUN]['id'], held[RUN]['passes']) == ('b', 1)
    park(head='b', reason=SOURCES)  # The same head failing differently.
    assert (held[RUN]['reason'], held[RUN]['passes']) == (SOURCES, 1)
    assert LIST not in held


@pytest.mark.parametrize('reason', ['account_deletion', 'target_exists', 'target_deleted', 'document_too_large'])
def test_only_the_closure_budgets_set_a_head_aside(lease, switched_on, reason):
    timed(lease, 'a')
    timed(lease, 'b', 1)
    park(reason=reason, times=PASSES + 2)
    held = lease.rows[LEASE]
    assert not held.get(LIST) and not held.get(RUN)
    assert store.backoff_state('u')[0] is not None


def test_with_the_switch_off_a_budget_park_is_todays_and_reads_only_its_lease(lease, monkeypatch):
    timed(lease, 'a')
    timed(lease, 'b', 1)
    reads = []
    document_get = StrictFirestoreDocument.get

    def recorded(self, transaction=None, **kw):
        reads.append((self.path[-1], transaction is not None))
        return document_get(self, transaction, **kw)

    monkeypatch.setattr(StrictFirestoreDocument, 'get', recorded)
    park(times=PASSES + 2)
    held = lease.rows[LEASE]
    assert reads == [('builder', True)] * (PASSES + 2)
    assert LIST not in held and RUN not in held and WHY not in held
    assert held['v3_blocked_count'] == PASSES + 2 and store.backoff_state('u')[0] is not None


def test_the_set_aside_counter_also_counts_size_quarantines_with_the_head_switch_off(lease):
    timed(lease, 'a')
    before = counted('document_too_large', 'set_aside')
    assert store.record_blocked('u', 'token', 'document_too_large', quarantine=('a',))
    assert counted('document_too_large', 'set_aside') == before + 1


def test_switching_off_stops_skipping_head_ids_at_once_and_the_next_size_park_drops_them(lease, monkeypatch):
    timed(lease, 's')
    timed(lease, 'h', 1)
    held = lease.rows[LEASE]
    held.update(hold('s', 'h'))
    held[WHY] = {'h': BUDGET}
    assert store.size_quarantined('u') == {'s'} and store.held_quarantine('u') == {'s'}
    monkeypatch.setenv('CONVERSATIONS_V3_HEAD_SET_ASIDE', 'on')
    assert store.size_quarantined('u') == {'s', 'h'}
    # The size switch is the skip machinery itself: off, nothing is skipped.
    monkeypatch.setenv('CONVERSATIONS_V3_SIZE_QUARANTINE', 'off')
    assert store.size_quarantined('u') == frozenset()
    monkeypatch.setenv('CONVERSATIONS_V3_SIZE_QUARANTINE', 'on')
    monkeypatch.setenv('CONVERSATIONS_V3_HEAD_SET_ASIDE', 'off')
    assert store.record_blocked('u', 'token', 'document_too_large')
    assert held[LIST] == ['s'] and held[WHY] == {} and list(held[store.SIZE_QUARANTINE_AT_FIELD]) == ['s']


def test_a_lapsed_head_that_fails_the_same_way_is_set_aside_again_on_that_attempt(lease, switched_on):
    timed(lease, 'a')
    timed(lease, 'b', 1)
    held = lease.rows[LEASE]
    run_out(held)
    held[store.SIZE_QUARANTINE_AT_FIELD]['a'] -= store.SIZE_QUARANTINE_HOLD
    held['v3_blocked_count'] = 0  # The backlog behind it committed meanwhile.
    assert store.size_quarantined('u') == frozenset()  # Seeded again once the hold lapses.
    park()
    assert held[LIST] == ['a'] and store.size_quarantined('u') == {'a'}
    assert datetime.now(timezone.utc) - held[store.SIZE_QUARANTINE_AT_FIELD]['a'] < timedelta(minutes=1)
    assert store.backoff_state('u') == (None, BUDGET)
    # A repaired head that landed leaves the list on the next park that prunes.
    lease.rows[C + 'a']['v3_pending'] = False
    park(head='b')
    assert held[LIST] == [] and held[WHY] == {}


def test_every_lapsed_head_is_set_aside_again_on_its_first_repeat_whatever_parked_in_between(lease, switched_on):
    for hours, rid in enumerate('abc'):
        timed(lease, rid, hours)
    held = lease.rows[LEASE]
    held.update(hold('a', 'b', ago=store.SIZE_QUARANTINE_HOLD))
    held[WHY] = {'a': BUDGET, 'b': SOURCES}
    before = counted(BUDGET, 'set_aside') + counted(SOURCES, 'set_aside')
    park('a')
    # The other lapsed head stays listed, unheld, through this park and through a size park that prunes.
    assert held[LIST] == ['b', 'a'] and store.size_quarantined('u') == {'a'}
    assert store.record_blocked('u', 'token', 'document_too_large')
    assert held[LIST] == ['b', 'a'] and held[WHY] == {'a': BUDGET, 'b': SOURCES}
    park('b', BUDGET)  # Failing another way is a new run, not a repeat.
    assert store.size_quarantined('u') == {'a'} and held[RUN]['passes'] == 1
    park('b', SOURCES)
    assert store.size_quarantined('u') == {'a', 'b'} and held[WHY] == {'a': BUDGET, 'b': SOURCES}
    assert counted(BUDGET, 'set_aside') + counted(SOURCES, 'set_aside') == before + 2


def test_a_full_list_is_reported_on_every_park_until_there_is_room(lease, switched_on, monkeypatch):
    monkeypatch.setattr(store, 'SIZE_QUARANTINE_MAX', 1)
    timed(lease, 's')
    timed(lease, 'a', 1)
    held = lease.rows[LEASE]
    held.update(hold('s'))
    before = counted(BUDGET, 'full'), fallbacks('exhausted')
    run_out(held)
    # No room: the head is not set aside, the owner backs off as today and the full list is reported.
    assert held[LIST] == ['s'] and store.backoff_state('u')[0] is not None
    park(times=2)
    assert (counted(BUDGET, 'full'), fallbacks('exhausted')) == (before[0] + 3, before[1] + 3)
    monkeypatch.setattr(store, 'SIZE_QUARANTINE_MAX', 2)
    park()
    assert held[LIST] == ['s', 'a'] and held[WHY] == {'a': BUDGET}


def test_heads_take_at_most_their_share_of_the_list_and_leave_room_for_a_size_closure(lease, switched_on, monkeypatch):
    # Half the shared list at most, and fewer than the terminal scan reads, so it always sees past them.
    assert store.HEAD_SET_ASIDE_MAX <= store.SIZE_QUARANTINE_MAX // 2
    assert store.HEAD_SET_ASIDE_MAX < store.TERMINAL_PENDING_SCAN_LIMIT
    monkeypatch.setattr(store, 'HEAD_SET_ASIDE_MAX', 1)
    for hours, rid in enumerate('haz'):
        timed(lease, rid, hours)
    held = lease.rows[LEASE]
    held.update(hold('h'))
    held[WHY] = {'h': BUDGET}
    full = counted(BUDGET, 'full')
    run_out(held)
    assert held[LIST] == ['h'] and counted(BUDGET, 'full') == full + 1
    assert store.record_blocked('u', 'token', 'document_too_large', quarantine=('z',))
    assert held[LIST] == ['h', 'z'] and held[WHY] == {'h': BUDGET}


def test_a_full_list_keeps_the_builder_lease_inside_the_room_its_outline_cache_leaves():
    # outline_cache_storage.fit leaves 16 KiB of the lease document for the fields written between passes (#27339).
    ids = [f'{i:08d}-0000-4000-8000-000000000000' for i in range(store.SIZE_QUARANTINE_MAX)]
    now = datetime.now(timezone.utc)
    fields = {
        LIST: ids,
        store.SIZE_QUARANTINE_AT_FIELD: {rid: now for rid in ids},
        WHY: {rid: SOURCES for rid in ids},
        RUN: {'id': ids[0], 'reason': SOURCES, 'passes': PASSES, 'since': now},
    }
    path = 'users/' + 'u' * 28 + '/conversation_v3_leases/builder'
    assert estimate_firestore_document_bytes(fields, path) < 16 * 1024 < HARD_DOCUMENT_LIMIT


def at(seconds, length=10, **updates):
    start = AT + timedelta(seconds=seconds)
    return {'started_at': start, 'finished_at': start + timedelta(seconds=length), **updates}


@pytest.mark.parametrize(
    'peer,alone',
    [
        (at(5), False),  # The same minutes: a second capture or a sync file of them.
        (at(11), False),  # Inside the duplicate rule's two seconds after the head's last line.
        (at(-3600, status='in_progress'), False),  # Started earlier and still recording.
        # Ended before the head began, but late text runs into it.
        (at(-60, transcript_segments=[{'text': 'late text', 'start': 0, 'end': 65}]), False),
        (at(13), True),
        (at(-60), True),
        (at(5, deleted=True), True),  # Terminal: never placed.
    ],
)
def test_a_head_is_set_aside_only_while_no_other_pending_recording_meets_its_time(lease, switched_on, peer, alone):
    # The head's lines run from AT to ten seconds later.
    timed(lease, 'a')
    lease.rows[C + 'p'] = source('p', v3_pending_since=AT, **peer)
    held = lease.rows[LEASE]
    kept = counted(BUDGET, 'overlap')
    run_out(held)
    assert (held.get(LIST) == ['a']) is alone
    if not alone:
        # Left parked exactly as before, and counted, on every park while the other recording is owed.
        assert held[RUN]['passes'] == PASSES and store.backoff_state('u')[0] is not None
        park()
        assert LIST not in held and counted(BUDGET, 'overlap') == kept + 2
        lease.rows[C + 'p']['v3_pending'] = False  # Placed, or deleted.
        park()
        assert held[LIST] == ['a']


def test_a_head_whose_time_cannot_be_proven_alone_is_left_parked(lease, switched_on, monkeypatch, caplog):
    held = lease.rows[LEASE]
    timed(lease, 'a', status='in_progress')  # Still recording: its time is not final.
    run_out(held)
    assert LIST not in held
    timed(lease, 'a')
    timed(lease, 'p', -2)
    timed(lease, 'q', -1)
    monkeypatch.setattr(store, 'HEAD_PEERS_LIMIT', 1)  # More pending recordings before its end than one read proves.
    park()
    assert LIST not in held
    monkeypatch.setattr(store, 'HEAD_PEERS_LIMIT', 32)

    def unreadable(*a):
        raise RuntimeError('transient')

    with monkeypatch.context() as patched, caplog.at_level('WARNING'):
        patched.setattr(store, '_pending_started_by', unreadable)
        park()
    assert LIST not in held
    assert 'event=v3_head_set_aside_peers outcome=error exception_type=RuntimeError' in caplog.messages
    park()
    assert held[LIST] == ['a']


def test_a_held_head_the_loader_seeded_again_loses_its_hold_and_starts_a_new_run(lease, switched_on):
    timed(lease, 'a')
    timed(lease, 'b', 1)
    held = lease.rows[LEASE]
    held.update(hold('a', 'b'))
    held[WHY] = {'a': BUDGET}
    park()  # Only store.load's _heads_met seeds a held head: a pending recording now meets its time.
    assert held[LIST] == ['b'] and held[WHY] == {} and store.size_quarantined('u') == {'b'}
    assert (held[RUN]['id'], held[RUN]['passes']) == ('a', 1)


def heavy_head(rows, rid='a', at=AT, since=AT):
    """A pending recording three finished windows own: over a derived limit of two by itself."""
    claims = []
    for i in range(3):
        start = at + timedelta(seconds=10 * i)
        rows[C + f'{rid}{i}'] = derived(f'{rid}{i}', start, 10, [rid])
        claims.append(claim(f'{rid}{i}', start, 10))
    rows[C + rid] = source(
        rid, started_at=at, finished_at=at + timedelta(seconds=30), claims=claims, v3_pending_since=since
    )


def healthy(rows, rid='c', hours=6):
    at = AT + timedelta(hours=hours)
    rows[C + rid] = source(
        rid,
        started_at=at,
        finished_at=at + timedelta(seconds=10),
        claims=[claim('d' + rid, at, 10)],
        v3_pending_since=at,
    )
    rows[C + 'd' + rid] = derived('d' + rid, at, 10, [rid])


def open_window(rows, heavy):
    """The lease's open window, loaded on every pass; ``heavy`` puts its own closure over the limit."""
    at = AT + timedelta(hours=12)
    claims = [claim('do', at, 10)]
    for i in range(3 if heavy else 0):
        start = at + timedelta(seconds=10 * (i + 1))
        rows[C + f'o{i}'] = derived(f'o{i}', start, 10, ['o'])
        claims.append(claim(f'o{i}', start, 10))
    rows[C + 'o'] = source('o', started_at=at, finished_at=at + timedelta(seconds=40), claims=claims)
    rows[C + 'o']['v3_pending'] = False
    rows[C + 'do'] = derived('do', at, 10, ['o'], status='in_progress')
    rows[LEASE] = {**rows.get(LEASE, {}), 'open_id': 'do'}


async def overflow(monkeypatch, rows, minute, limit=2, reason=BUDGET):
    client = MemoryQuery(rows)
    monkeypatch.setattr(store, 'account_deletion_blocks_user_work', lambda *a: False)
    monkeypatch.setattr(
        store, 'decode_row', lambda uid, snap: {**snap.to_dict(), '_v3_revision': 1} if snap.exists else None
    )
    monkeypatch.setattr(store, 'DERIVED_LIMIT', limit)

    async def run_fixture(_, fn, *args, **kwargs):
        if fn in (store.mark_bounded_attempt, store.clear_terminal_pending, service.leases.renew):
            return None
        return fn(*args, firestore_client=client, **kwargs)

    clock = AT.replace(minute=minute)  # Successive minutes lead with alternate one-seed lanes.
    monkeypatch.setattr(service, 'run_blocking', run_fixture)
    monkeypatch.setattr(service, 'datetime', type('Clock', (datetime,), {'now': staticmethod(lambda tz=None: clock)}))
    with pytest.raises(Conflict, match=reason) as caught:
        await service._load_live_batch('u', 'token', None, UnlockedPage())
    return caught.value


@pytest.mark.asyncio
@pytest.mark.parametrize('minute', [0, 1])
async def test_a_budget_overflow_names_the_head_when_its_closure_was_all_the_pass_loaded(monkeypatch, minute):
    rows = {}
    heavy_head(rows)
    healthy(rows)
    error = await overflow(monkeypatch, rows, minute)
    assert error.head == 'a'
    assert service._quarantine_park(error, None, UnlockedPage()) == {}  # Switched off: the park is today's.
    monkeypatch.setenv('CONVERSATIONS_V3_HEAD_SET_ASIDE', 'on')
    assert service._quarantine_park(error, None, UnlockedPage()) == {'head': 'a'}
    monkeypatch.setenv('CONVERSATIONS_V3_BOUNDED_PENDING', 'off')  # Nothing seeds past a held id then.
    assert service._quarantine_park(error, None, UnlockedPage()) == {}


@pytest.mark.asyncio
@pytest.mark.parametrize('minute', [0, 1])
async def test_a_source_closure_overflow_names_the_head_the_same_way(monkeypatch, minute):
    rows = {C + rid: source(rid, v3_pending=False) for rid in 'xy'}
    rows[C + 'a'] = source('a', claims=[claim('da', AT, 10)], v3_pending_since=AT)
    rows[C + 'da'] = derived('da', AT, 10, ['a', 'x', 'y'])
    monkeypatch.setattr(store, 'SOURCE_LIMIT', 2)
    error = await overflow(monkeypatch, rows, minute, limit=1024, reason=SOURCES)
    assert error.head == 'a'


@pytest.mark.asyncio
@pytest.mark.parametrize('minute', [0, 1])
@pytest.mark.parametrize('heavy', [False, True])
async def test_a_head_is_never_named_beside_an_open_window(monkeypatch, minute, heavy):
    rows = {}
    # Light: the head's three rows fit the limit alone and so does the window; only together are they over it.
    # Heavy: the window is over the limit by itself. Either way every pass loads the window, so setting heads
    # aside would walk healthy ones, one after another, into the same overflow.
    if heavy:
        healthy(rows, 'a', hours=0)
    else:
        heavy_head(rows)
    open_window(rows, heavy=heavy)
    error = await overflow(monkeypatch, rows, minute, limit=2 if heavy else 3)
    assert error.head is None
    monkeypatch.setenv('CONVERSATIONS_V3_HEAD_SET_ASIDE', 'on')
    assert service._quarantine_park(error, None, UnlockedPage()) == {}


def test_a_head_is_named_only_when_the_other_lane_loaded_nothing():
    assert service._pinned(Conflict(BUDGET), 'a', True).head == 'a'
    assert service._pinned(Conflict(BUDGET), 'a', False).head is None


def test_an_owner_on_the_locked_closure_allowance_is_never_set_aside(lease, switched_on, monkeypatch):
    # Its budget is larger while the day's allowance lasts: an overflow after that is spent is not the head's.
    monkeypatch.setenv('CONVERSATIONS_V3_LOCKED_CLOSURE_OWNERS', '*')
    timed(lease, 'a')
    held = lease.rows[LEASE]
    park(times=PASSES)
    assert RUN not in held and LIST not in held
    # A run the owner started before it was listed is not finished either.
    monkeypatch.delenv('CONVERSATIONS_V3_LOCKED_CLOSURE_OWNERS')
    park(times=PASSES - 1)
    ripen(held)
    monkeypatch.setenv('CONVERSATIONS_V3_LOCKED_CLOSURE_OWNERS', '*')
    park()
    assert LIST not in held and store.size_quarantined('u') == frozenset()
    assert store.backoff_state('u')[0] is not None


def late_copy(rows, rid='b', seconds=5):
    """A pending recording of the head's own minutes that turned up after the head was set aside."""
    start = AT + timedelta(seconds=seconds)
    rows[C + rid] = source(
        rid, started_at=start, finished_at=start + timedelta(seconds=10), v3_pending_since=AT + timedelta(hours=1)
    )


def test_the_loader_seeds_a_set_aside_head_with_a_pending_recording_that_meets_its_time(monkeypatch):
    monkeypatch.setattr(
        store, 'decode_row', lambda uid, snap: {**snap.to_dict(), '_v3_revision': 1} if snap.exists else None
    )
    monkeypatch.setenv('CONVERSATIONS_V3_HEAD_SET_ASIDE', 'on')
    rows = {}
    heavy_head(rows)  # Lines from AT to thirty seconds later.
    late_copy(rows)
    healthy(rows)
    rows[LEASE] = {**hold('a'), WHY: {'a': BUDGET}}

    def seeded():
        page = UnlockedPage()
        store.load('u', pending_limit=1, unlocked_page=page, firestore_client=MemoryQuery(rows))
        return page.pending_ids, page.quarantined

    # Never the copy without the head: the head is seeded again, ahead of it.
    assert seeded() == (('a',), frozenset())
    late_copy(rows, seconds=33)  # Clear of the head's lines: seeded past the head as before.
    assert seeded() == (('b',), frozenset({'a'}))
    late_copy(rows)
    rows[LEASE][WHY] = {}  # A size quarantine is not a head: its skip is unchanged.
    assert seeded() == (('b',), frozenset({'a'}))
    rows[LEASE][WHY] = {'a': BUDGET}
    rows[C + 'a']['v3_pending'] = False  # The head landed meanwhile: nothing to seed with the copy.
    assert seeded() == (('b',), frozenset({'a'}))


@pytest.fixture
def frozen(owner, monkeypatch):
    """An unparked owner whose oldest pending recording is over the derived budget by itself; ``c`` is healthy."""
    rows = owner.rows
    lease_row = {'token': 'token', 'until': datetime.now(timezone.utc) + timedelta(hours=1)}
    rows.clear()
    heavy_head(rows)
    healthy(rows)
    rows[LEASE] = lease_row
    owner.state.oversized = None
    monkeypatch.setattr(store, 'DERIVED_LIMIT', 2)

    async def passes(count):
        outcomes = []
        for _ in range(count):
            if rows[LEASE].get('v3_backoff_until'):
                rows[LEASE]['v3_backoff_until'] = datetime.now(timezone.utc) - timedelta(minutes=1)
            outcomes.append(await service.reconcile('u'))
        return outcomes

    owner.run = passes
    return owner


@pytest.mark.asyncio
async def test_one_over_budget_head_no_longer_freezes_the_recordings_behind_it(frozen, switched_on):
    rows = frozen.rows
    before = {key: dict(row) for key, row in rows.items() if key.startswith(C + 'a')}
    # The head fails the same way on every pass; until its run is long enough nothing changes.
    assert await frozen.run(PASSES - 1) == ['blocked'] * (PASSES - 1)
    assert LIST not in rows[LEASE] and rows[C + 'c']['v3_pending'] is True
    ripen(rows[LEASE])
    assert await frozen.run(1) == ['blocked']
    assert rows[LEASE][LIST] == ['a']
    assert frozen.wakes and frozen.wakes[-1].get('wake_key') == 'token'  # The next seed runs on the post-park wake.
    # The next pass seeds past the head and places the recording behind it.
    assert await service.reconcile('u') == 'committed'
    assert frozen.passes == [(['c'], ['dc'])]
    assert rows[C + 'c']['v3_pending'] is False
    # The head is untouched and still owed; the lease names it after the park cleared.
    assert {key: rows[key] for key in before} == before
    assert rows[C + 'a']['v3_pending'] is True
    assert rows[LEASE]['v3_blocked_reason'] is None and rows[LEASE][LIST] == ['a']
    assert len(frozen.passes) == 1  # The set-aside head does not chain another pass.


@pytest.mark.asyncio
async def test_a_recording_that_turns_up_over_a_set_aside_heads_time_is_never_placed_without_it(frozen, switched_on):
    # The head's deleted spans and its unplaced lines only mask a copy of the same speech while the head is
    # loaded with it: planned alone, the copy would bring back deleted speech or publish the head's lines twice.
    rows = frozen.rows
    rows[LEASE].update({**hold('a'), WHY: {'a': BUDGET}})
    late_copy(rows)
    overlap = counted(BUDGET, 'overlap')
    assert await frozen.run(1) == ['blocked']
    assert frozen.passes == [] and rows[C + 'b']['v3_pending'] is True and rows[C + 'c']['v3_pending'] is True
    # The hold is over, and while the copy is owed the head is not set aside again: parked as before the change.
    assert rows[LEASE][LIST] == [] and rows[LEASE][WHY] == {}
    assert await frozen.run(PASSES - 1) == ['blocked'] * (PASSES - 1)
    ripen(rows[LEASE])
    assert await frozen.run(2) == ['blocked'] * 2
    assert frozen.passes == [] and rows[LEASE][LIST] == [] and counted(BUDGET, 'overlap') == overlap + 2
    assert rows[C + 'b']['v3_pending'] is True and rows[C + 'c']['v3_pending'] is True


@pytest.mark.asyncio
@pytest.mark.parametrize('switch', ['on', 'off'])
async def test_the_sweep_wakes_an_owner_for_a_set_aside_head_only_with_the_switch_off(frozen, monkeypatch, switch):
    rows = frozen.rows
    monkeypatch.setenv('CONVERSATIONS_V3_HEAD_SET_ASIDE', switch)
    monkeypatch.setattr(service, 'python_owns_finalization', lambda row: True)
    rows[LEASE].update({**hold('a'), WHY: {'a': BUDGET}})
    rows[C + 'c']['v3_pending'] = False
    # On: the head is all that is left and it is held. Off (rollback): it is owed like any other at once.
    assert await service.sweep() == (0 if switch == 'on' else 1)
    assert len(frozen.wakes) == (0 if switch == 'on' else 1)
    rows[C + 'c']['v3_pending'] = True
    frozen.wakes.clear()
    assert await service.sweep() == 1 and len(frozen.wakes) == 1


@pytest.mark.asyncio
async def test_with_the_switch_off_the_head_keeps_the_owner_parked(frozen):
    rows = frozen.rows
    assert await frozen.run(PASSES + 2) == ['blocked'] * (PASSES + 2)
    assert LIST not in rows[LEASE] and RUN not in rows[LEASE]
    assert rows[C + 'c']['v3_pending'] is True and frozen.passes == []


@pytest.mark.asyncio
async def test_a_pending_account_deletion_keeps_blocking_all_work(frozen, switched_on, monkeypatch):
    rows = frozen.rows
    monkeypatch.setattr(store, 'account_deletion_blocks_user_work', lambda *a, **kw: True)
    assert await frozen.run(PASSES + 2) == ['blocked'] * (PASSES + 2)
    assert rows[LEASE]['v3_blocked_reason'] == 'account_deletion'
    assert not rows[LEASE].get(LIST) and not rows[LEASE].get(RUN)
    assert rows[C + 'c']['v3_pending'] is True and frozen.passes == []


@pytest.mark.asyncio
@pytest.mark.parametrize('reason', ['target_exists', 'target_deleted'])
async def test_a_target_conflict_stays_parked_with_every_recording_still_owed(frozen, switched_on, monkeypatch, reason):
    # Left parked on purpose: the planned id is the only fence these two conflicts have, and a recording of the
    # same stretch planned without the head would get another id. Nothing is set aside, written or dropped.
    rows = frozen.rows
    monkeypatch.setattr(store, 'DERIVED_LIMIT', 1024)
    before = {key: dict(row) for key, row in rows.items() if key != LEASE}

    def refused(*a, **kw):
        raise Conflict(reason)

    monkeypatch.setattr(service, '_commit', refused)
    assert await frozen.run(PASSES + 2) == ['blocked'] * (PASSES + 2)
    assert rows[LEASE]['v3_blocked_reason'] == reason
    assert not rows[LEASE].get(LIST) and not rows[LEASE].get(RUN)
    assert {key: row for key, row in rows.items() if key != LEASE} == before
