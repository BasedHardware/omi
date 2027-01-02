"""One pending recording that trips a closure budget on every pass must not freeze the owner's backlog (#27655)."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from config import rollout_cohorts
from database import _client, account_deletion_marker, conversations_v3 as store
from database.conversations_v3_row_codec import HARD_DOCUMENT_LIMIT
from utils.conversations.v3 import Conflict, UnlockedPage, metrics, outline, receipt_copy, service, sync_repeats
from utils.metrics import OMI_FALLBACK_TOTAL
from utils.firestore_document_size import estimate_firestore_document_bytes
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestoreCollection, StrictFirestoreDocument
from tests.unit.test_conversations_v3_derived_budget import claim, derived
from tests.unit.test_conversations_v3_review import AT, MemoryQuery, source
from tests.unit.test_conversations_v3_size_quarantine import (
    C,
    LEASE,
    hold,
    lease,
    owner,
    pending,
    set_sweep_clock,
)  # noqa: F401
from tests.unit.test_conversations_v3_sync_repeats import LIVE_LINE, NOW, T0, seg, shown
from tests.unit.test_conversations_v3_transactions import (  # noqa: F401 -- fixtures
    AT as TX_AT,
    R,
    lifecycle_owner_import,
    strict,
)
from utils.sync.receipt_provenance import FILE

BUDGET = 'v3_derived_budget'
SOURCES = 'v3_source_closure_budget'
DELETED = 'target_deleted'
PASSES = store.HEAD_SET_ASIDE_PASSES
RUN, LIST, WHY = store.BLOCKED_HEAD_FIELD, store.SIZE_QUARANTINE_FIELD, store.SET_ASIDE_REASON_FIELD


@pytest.fixture
def switched_on(owner, monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_HEAD_SET_ASIDE', 'on')
    started_between = store._pending_started_between
    # StrictFirestore models no queries: the peers of a head are read from the same rows through MemoryQuery.
    monkeypatch.setattr(
        store,
        '_pending_started_between',
        lambda coll, *window: started_between(
            owner.client.document('/'.join(coll._path)) if isinstance(coll, StrictFirestoreCollection) else coll,
            *window,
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


def test_a_park_answers_since_when_the_owner_has_been_stopped(lease):
    timed(lease, 'a')
    row = lease.rows[LEASE]
    assert store.record_blocked('u', 'token', BUDGET) == row['v3_blocked_since']
    began = row['v3_blocked_since'] = row['v3_blocked_since'] - timedelta(hours=30)
    assert store.record_blocked('u', 'token', BUDGET) == row['v3_blocked_since'] == began
    assert store.record_blocked('u', 'stale', BUDGET) is None
    row['v3_blocked_count'] = 0  # A commit.
    assert store.record_blocked('u', 'token', BUDGET) == row['v3_blocked_since'] > began + timedelta(hours=29)


def test_a_run_of_parks_from_before_the_start_time_starts_its_day_now(lease):
    timed(lease, 'a')
    before = datetime.now(timezone.utc)
    lease.rows[LEASE]['v3_blocked_count'] = 200
    since = store.record_blocked('u', 'token', BUDGET)
    assert before <= since == lease.rows[LEASE]['v3_blocked_since'] == store.record_blocked('u', 'token', BUDGET)


@pytest.mark.parametrize('stored', [None, '2026-12-01', 1796000000.5, datetime(2026, 12, 1)])
def test_a_stored_start_that_is_no_usable_time_starts_the_day_now(lease, stored):
    timed(lease, 'a')
    lease.rows[LEASE].update(v3_blocked_count=5, v3_blocked_since=stored)
    before = datetime.now(timezone.utc)
    assert before <= store.record_blocked('u', 'token', BUDGET) == lease.rows[LEASE]['v3_blocked_since']


def test_another_reason_or_an_open_does_not_start_the_day_again(lease):
    timed(lease, 'a')
    began = store.record_blocked('u', 'token', BUDGET)
    assert store.record_blocked('u', 'token', 'document_too_large') == began
    assert store.record_blocked('u', 'token', BUDGET, on_open=True) == began
    assert store.record_blocked('u', 'token', 'target_deleted') == began == lease.rows[LEASE]['v3_blocked_since']


def test_the_series_an_alert_reads_exist_before_the_first_park():
    rows = [sample.labels for metric in metrics.BLOCKED.collect() for sample in metric.samples]
    series = {row['reason'] for row in rows if row['stopped'] == 'over_a_day'}
    offline = ('backfill_', 'rederive_', 'remove_')
    live = {reason for reason in service.BLOCKED if not reason.startswith(offline)}
    assert live - {'account_deletion'} <= series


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


@pytest.mark.parametrize('reason', ['account_deletion', 'target_exists', 'document_too_large'])
def test_only_the_listed_reasons_set_a_head_aside(lease, switched_on, reason):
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
        # Five seconds clear either side: a sync copy's phrases still pair with live ones that far away.
        (at(15), False),
        (at(-15), False),
        (at(20), False),  # Ten seconds: the edge of the sync-repeat window.
        (at(-3600, status='in_progress'), False),  # Started earlier and still recording.
        # Ended before the head began, but late text runs into it.
        (at(-60, transcript_segments=[{'text': 'late text', 'start': 0, 'end': 65}]), False),
        # The same with no end time: the outline ends such a line at its start.
        (at(-60, transcript_segments=[{'text': 'late text', 'start': 65}]), False),
        (at(21), True),
        (at(-60), True),
        (at(5, deleted=True), True),  # Terminal: never placed.
    ],
)
def test_a_head_is_set_aside_only_while_no_other_pending_recording_meets_its_time(lease, switched_on, peer, alone):
    # The head's lines run from AT to ten seconds later.
    timed(lease, 'a')
    timed(lease, 'b', 1)
    lease.rows[C + 'p'] = source('p', v3_pending_since=AT, **peer)
    held = lease.rows[LEASE]
    kept = counted(BUDGET, 'overlap'), counted(BUDGET, 'unproven')
    run_out(held)
    assert (held.get(LIST) == ['a']) is alone
    if not alone:
        # Left parked exactly as before, and counted, on every park while the other recording is owed.
        assert held[RUN]['passes'] == PASSES and store.backoff_state('u')[0] is not None
        park()
        assert LIST not in held
        assert (counted(BUDGET, 'overlap'), counted(BUDGET, 'unproven')) == (kept[0] + 2, kept[1])
        lease.rows[C + 'p']['v3_pending'] = False  # Placed, or deleted.
        park()
        assert held[LIST] == ['a']


def test_a_head_whose_time_cannot_be_checked_is_left_parked_and_counted_apart(lease, switched_on, monkeypatch, caplog):
    held = lease.rows[LEASE]
    lease.rows.pop(C + 'b')
    kept = counted(BUDGET, 'overlap'), counted(BUDGET, 'unproven')
    timed(lease, 'a', status='in_progress')  # Still recording: its time is not final.
    run_out(held)
    assert LIST not in held
    timed(lease, 'a')
    timed(lease, 'p', -2)
    timed(lease, 'q', -1)
    monkeypatch.setattr(store, 'HEAD_PEERS_LIMIT', 1)  # More pending recordings around it than one read proves.
    park()
    assert LIST not in held
    monkeypatch.setattr(store, 'HEAD_PEERS_LIMIT', 32)

    def unreadable(*a):
        raise RuntimeError('transient')

    with monkeypatch.context() as patched, caplog.at_level('WARNING'):
        patched.setattr(store, '_pending_started_between', unreadable)
        park()
    assert LIST not in held
    assert 'event=v3_head_set_aside_peers outcome=error exception_type=RuntimeError' in caplog.messages
    # Three parks that could not check: none of them says another recording meets the head's time.
    assert (counted(BUDGET, 'overlap'), counted(BUDGET, 'unproven')) == (kept[0], kept[1] + 3)
    park()
    assert held[LIST] == ['a']


def test_an_old_backlog_that_synced_late_does_not_use_up_the_peer_read(lease, switched_on):
    # Pending recordings from long before the head are outside the window the check reads, however many.
    lease.rows.pop(C + 'b')
    timed(lease, 'a')
    for i in range(store.HEAD_PEERS_LIMIT + 8):
        timed(lease, f'old{i}', -48 - i)
    held = lease.rows[LEASE]
    run_out(held)
    assert held[LIST] == ['a']
    assert store.HEAD_PEERS_REACH < timedelta(hours=48)


def test_the_heads_time_is_read_only_on_a_park_that_could_set_it_aside(lease, switched_on, monkeypatch):
    timed(lease, 'a')
    timed(lease, 'b', 1)
    held = lease.rows[LEASE]
    checks = []
    check = store._head_check
    monkeypatch.setattr(store, '_head_check', lambda *a, **kw: checks.append(a[-1]) or check(*a, **kw))
    park(times=PASSES + 2)  # Enough parks, inside the span.
    assert checks == []
    ripen(held)
    park()
    assert checks == ['a'] and held[LIST] == ['a']
    # A lapsed head is due on its first repeat.
    held[store.SIZE_QUARANTINE_AT_FIELD]['a'] -= store.SIZE_QUARANTINE_HOLD
    park()
    assert checks == ['a', 'a']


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


async def overflow(monkeypatch, rows, minute, limit=2, reason=BUDGET, **ladder):
    client = MemoryQuery(rows)
    monkeypatch.setattr(store, 'account_deletion_blocks_user_work', lambda *a: False)
    monkeypatch.setattr(
        store, 'decode_row', lambda uid, snap: {**snap.to_dict(), '_v3_revision': 1} if snap.exists else None
    )
    monkeypatch.setattr(store, 'DERIVED_LIMIT', limit)

    async def run_fixture(_, fn, *args, **kwargs):
        if fn is store.clear_terminal_pending:
            return None, None
        if fn in (store.mark_bounded_attempt, service.leases.renew):
            return None
        return fn(*args, firestore_client=client, **kwargs)

    clock = AT.replace(minute=minute)  # Successive minutes lead with alternate one-seed lanes.
    monkeypatch.setattr(service, 'run_blocking', run_fixture)
    monkeypatch.setattr(service, 'datetime', type('Clock', (datetime,), {'now': staticmethod(lambda tz=None: clock)}))
    with pytest.raises(Conflict, match=reason) as caught:
        await service._load_live_batch('u', 'token', None, UnlockedPage(), lease_row=rows.get(LEASE, {}), **ladder)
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


@pytest.mark.asyncio
@pytest.mark.parametrize('minute', [0, 1])
@pytest.mark.parametrize('heavy', [False, True])
async def test_a_window_closed_since_the_last_commit_does_not_hide_the_head(monkeypatch, minute, heavy):
    """A parked owner commits nothing, so its lease still points at the window that was open when it parked."""
    rows = {}
    heavy_head(rows)
    open_window(rows, heavy=heavy)
    rows[C + 'do']['status'] = 'completed'
    rows[LEASE]['v3_blocked_count'] = 1
    error = await overflow(monkeypatch, rows, minute)
    assert error.head == 'a'


@pytest.mark.parametrize(
    'parked, owed, loaded',
    [(1, False, {'dc'}), (1, True, {'dc', 'do'}), (0, False, {'dc', 'do'})],
)
def test_a_parked_owners_closed_window_is_loaded_only_for_a_recording_that_still_owes_it(
    monkeypatch, parked, owed, loaded
):
    rows = {}
    healthy(rows)
    open_window(rows, heavy=False)
    rows[C + 'do']['status'] = 'completed'
    rows[C + 'o'].update(v3_pending=owed, v3_pending_since=AT)
    rows[LEASE]['v3_blocked_count'] = parked
    monkeypatch.setattr(store, 'account_deletion_blocks_user_work', lambda *a: False)
    page = UnlockedPage()
    _, existing, _ = store.load('u', firestore_client=MemoryQuery(rows), unlocked_page=page)
    assert set(existing) == loaded
    assert page.closed_window == ('do' if parked else None)
    assert page.independent == (frozenset() if parked else {'do', 'o'})


@pytest.mark.parametrize(
    'error',
    [store.TranscriptBlobAbsent, store.MultipartTranscriptUnreadable, store.TranscriptSegmentsDecodeError],
)
@pytest.mark.parametrize(
    'window, parked, refusal',
    [
        ({'status': 'in_progress'}, 1, 'itself'),
        # Provisional: this pass may still move its edges.
        ({'status': 'completed', 'v3_unlocked': True}, 1, 'itself'),
        # Its admission can still be rolled back to an open window.
        ({'status': 'processing'}, 1, 'itself'),
        # A commit made for an opened card ends the park and keeps the pointer. This refusal parks the owner again.
        ({'status': 'completed'}, 0, Conflict),
        ({'status': 'completed'}, 1, None),
    ],
)
def test_an_unreadable_window_stops_the_pass_only_while_it_can_change(monkeypatch, window, parked, refusal, error):
    rows = {}
    healthy(rows)
    open_window(rows, heavy=False)
    rows[C + 'do'].update(window)
    rows[LEASE]['v3_blocked_count'] = parked
    decode = store.decode_row

    def unreadable(uid, snapshot, **options):
        if snapshot.id == 'do':
            raise error('synthetic unavailable text')
        return decode(uid, snapshot, **options)

    monkeypatch.setattr(store, 'decode_row', unreadable)
    monkeypatch.setattr(store, 'account_deletion_blocks_user_work', lambda *a: False)
    if refusal:
        with pytest.raises(error if refusal == 'itself' else refusal):
            store.load('u', firestore_client=MemoryQuery(rows))
    else:
        recordings, existing, _ = store.load('u', firestore_client=MemoryQuery(rows))
        assert 'c' in recordings and set(existing) == {'dc'}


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


@pytest.mark.parametrize('reason', [BUDGET, DELETED])
def test_the_loader_loads_a_set_aside_head_with_a_pending_recording_that_meets_its_time(monkeypatch, reason):
    monkeypatch.setattr(
        store, 'decode_row', lambda uid, snap: {**snap.to_dict(), '_v3_revision': 1} if snap.exists else None
    )
    monkeypatch.setenv('CONVERSATIONS_V3_HEAD_SET_ASIDE', 'on')
    # Lines from AT to thirty seconds later, none of them placed: nothing but its time ties the copy to it.
    rows = {C + 'a': source('a', finished_at=AT + timedelta(seconds=30), v3_pending_since=AT)}
    late_copy(rows)
    healthy(rows)
    rows[LEASE] = {**hold('a'), WHY: {'a': reason}}

    def loaded():
        page = UnlockedPage()
        recordings, _, _ = store.load('u', pending_limit=1, unlocked_page=page, firestore_client=MemoryQuery(rows))
        if page.fenced:
            assert recordings['a']['transcript_segments'] == rows[C + 'a']['transcript_segments']
        return page.pending_ids, set(recordings), page.fenced

    # Never the copy without the head: the head is loaded with it.
    assert loaded() == (('b',), {'a', 'b'}, {'a'})
    late_copy(rows, seconds=35)  # Five seconds after the head's last line: still inside the sync-repeat window.
    assert loaded() == (('b',), {'a', 'b'}, {'a'})
    late_copy(rows, seconds=41)  # Clear of the head's time: seeded past the head as before.
    assert loaded() == (('b',), {'b'}, frozenset())
    late_copy(rows)
    rows[LEASE][WHY] = {}  # A size quarantine is not a head: its skip is unchanged.
    assert loaded() == (('b',), {'b'}, frozenset())
    rows[LEASE][WHY] = {'a': reason}
    rows[C + 'a']['v3_pending'] = False  # The head landed meanwhile: nothing to load with the copy.
    assert loaded() == (('b',), {'b'}, frozenset())


def test_the_held_heads_are_read_once_per_load_ladder(monkeypatch):
    monkeypatch.setattr(
        store, 'decode_row', lambda uid, snap: {**snap.to_dict(), '_v3_revision': 1} if snap.exists else None
    )
    monkeypatch.setenv('CONVERSATIONS_V3_HEAD_SET_ASIDE', 'on')
    rows = {}
    heavy_head(rows)
    healthy(rows)
    rows[LEASE] = {**hold('a'), WHY: {'a': BUDGET}}
    reads = []
    get_all = MemoryQuery.get_all

    def counting(self, refs, field_paths=None):
        refs = list(refs)
        reads.append(sorted(ref.path.rsplit('/', 1)[-1] for ref in refs))
        return get_all(self, refs, field_paths)

    monkeypatch.setattr(MemoryQuery, 'get_all', counting)
    page = UnlockedPage()  # One load ladder: every attempt down it shares its page.
    for limit in (32, 8, 1):
        store.load('u', pending_limit=limit, unlocked_page=page, firestore_client=MemoryQuery(rows))
    assert reads.count(['a']) == 1
    rows[LEASE] = {**hold('a')}  # No head held (a size quarantine only): nothing is read for the fence.
    reads.clear()
    store.load('u', pending_limit=1, unlocked_page=UnlockedPage(), firestore_client=MemoryQuery(rows))
    assert ['a'] not in reads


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
async def test_the_first_commit_of_a_parked_owner_drops_the_pointer_to_a_closed_window(
    frozen, switched_on, monkeypatch
):
    """Kept, it would be loaded again once that commit ends the park, and park the owner after every commit."""
    rows = frozen.rows
    for key in [key for key in rows if key.startswith(C + 'a')]:
        del rows[key]
    open_window(rows, heavy=True)  # Its own closure is over the limit: loaded, it parks the owner.
    rows[C + 'do']['status'] = 'completed'
    rows[LEASE]['v3_blocked_count'] = 1
    healthy(rows, 'e', hours=20)
    del rows[C + 'de']
    rows[C + 'e']['claims'] = []
    monkeypatch.setattr(store, 'encrypt', lambda value, uid: value)
    monkeypatch.setattr(store, 'decrypt', lambda value, uid: value)
    monkeypatch.setattr(store.conversations, '_prepare_conversation_for_write', lambda row, *a, **kw: deepcopy(row))
    monkeypatch.setattr(
        store,
        'decode_row',
        lambda uid, snap: {**snap.to_dict(), '_v3_revision': snap.update_time} if snap.exists else None,
    )

    def commit(uid, token, recordings, existing, planned, cache, **kw):
        return store.commit_projection(
            uid, token, recordings, existing, planned, cache, firestore_client=frozen.strict, **kw
        )

    monkeypatch.setattr(service, '_commit', commit)
    assert await service.reconcile('u') == 'committed'
    assert rows[LEASE]['v3_blocked_count'] == 0 and rows[LEASE]['open_id'] is None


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
    before = counted(BUDGET, 'pulled_back'), counted(BUDGET, 'set_aside'), counted(BUDGET, 'overlap')
    # The head is loaded with the copy, so the pass overflows as it did before the head was set aside. The
    # copy is not blamed for the head's overflow. The hold is over, and counted: the head is seeded first again
    # and parks the owner as before the change.
    assert await frozen.run(PASSES + 1) == ['blocked'] * (PASSES + 1)
    assert frozen.passes == [] and rows[C + 'b']['v3_pending'] is True and rows[C + 'c']['v3_pending'] is True
    assert rows[LEASE][LIST] == ['a'] and rows[LEASE][WHY] == {'a': store.PULLED_BACK}
    assert store.size_quarantined('u') == frozenset() and rows[LEASE][RUN]['id'] == 'a'
    # It is not set aside again, however long it keeps failing: the next pass would only pull it back.
    ripen(rows[LEASE])
    assert await frozen.run(2) == ['blocked'] * 2
    assert frozen.passes == [] and store.size_quarantined('u') == frozenset()
    assert (counted(BUDGET, 'pulled_back'), counted(BUDGET, 'set_aside'), counted(BUDGET, 'overlap')) == (
        before[0] + 1,
        before[1],
        before[2],
    )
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
    set_sweep_clock(monkeypatch)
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
    # Both the initial guard and the fresh conflict check must see the same pending wipe.
    rows['/account_deletions/u'] = {'wipe_status': 'pending_deletion'}
    # Restore the harness stub before pytest_runtest_call restores the real marker reader.
    with monkeypatch.context() as patch:
        patch.setattr(_client, 'get_data_plane_firestore_client', lambda: frozen.client)
        patch.setattr(account_deletion_marker, 'get_user_deletion_wipe_status', service.get_user_deletion_wipe_status)
        patch.setattr(
            store, 'account_deletion_blocks_user_work', account_deletion_marker.account_deletion_blocks_user_work
        )
        assert await frozen.run(PASSES + 2) == ['blocked'] * (PASSES + 2)
    assert rows[LEASE]['v3_blocked_reason'] == 'account_deletion'
    assert not rows[LEASE].get(LIST) and not rows[LEASE].get(RUN)
    assert rows[C + 'c']['v3_pending'] is True and frozen.passes == []


@pytest.mark.asyncio
@pytest.mark.parametrize('reason', ['target_exists', 'target_deleted'])
async def test_a_target_conflict_stays_parked_with_every_recording_still_owed(frozen, switched_on, monkeypatch, reason):
    # A target conflict that names no head stays parked: target_exists always, and target_deleted whenever the
    # commit cannot pin the tombstoned id on one pending recording. Nothing is set aside, written or dropped.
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


def through_a_row(rows, owed=True):
    """A recording of the head's own minutes that only a row of the next seed's closure reaches: placed before,
    and owed again (a late file) after the head was set aside."""
    start = AT + timedelta(seconds=5)
    rows[C + 'p'] = source(
        'p',
        started_at=start,
        finished_at=start + timedelta(seconds=10),
        claims=[claim('dc', start, 10)],
        v3_pending=owed,
        v3_pending_since=AT + timedelta(hours=7),
    )
    rows[C + 'dc']['v3_recording_ids'] = ['c', 'p']


@pytest.mark.parametrize('owed', [True, False])
def test_the_loader_loads_a_set_aside_head_with_a_recording_its_closure_reaches_that_meets_its_time(monkeypatch, owed):
    monkeypatch.setattr(
        store, 'decode_row', lambda uid, snap: {**snap.to_dict(), '_v3_revision': 1} if snap.exists else None
    )
    monkeypatch.setenv('CONVERSATIONS_V3_HEAD_SET_ASIDE', 'on')
    rows = {C + 'a': source('a', finished_at=AT + timedelta(seconds=30), v3_pending_since=AT)}
    healthy(rows)
    through_a_row(rows, owed=owed)
    rows[LEASE] = {**hold('a'), WHY: {'a': BUDGET}}
    page = UnlockedPage()
    recordings, _, _ = store.load('u', pending_limit=1, unlocked_page=page, firestore_client=MemoryQuery(rows))
    # The seed is still the healthy recording; the head is loaded because of what the seed's closure reached.
    assert page.pending_ids == ('c',)
    assert set(recordings) == {'a', 'c', 'p'}
    assert page.fenced == {'a'}
    rows[C + 'p'].update(started_at=AT + timedelta(seconds=41), finished_at=AT + timedelta(seconds=51))
    page = UnlockedPage()
    recordings, _, _ = store.load('u', pending_limit=1, unlocked_page=page, firestore_client=MemoryQuery(rows))
    assert set(recordings) == {'c', 'p'} and not page.fenced  # Clear of the head's time: loaded past it as before.


@pytest.mark.asyncio
async def test_a_recording_a_closure_reaches_over_a_set_aside_heads_time_is_never_placed_without_it(
    frozen, switched_on
):
    rows = frozen.rows
    # A long head: its rows sit an hour in, out of reach of the time neighbours of anything at its start.
    heavy_head(rows, at=AT + timedelta(hours=1))
    rows[C + 'a']['started_at'] = AT
    rows[LEASE].update({**hold('a'), WHY: {'a': BUDGET}})
    through_a_row(rows)
    assert await frozen.run(PASSES) == ['blocked'] * PASSES
    assert frozen.passes == [] and rows[C + 'p']['v3_pending'] is True and rows[C + 'c']['v3_pending'] is True
    # The seed whose closure reached the head is not blamed for the head's overflow: nothing new is set aside,
    # and the only run is the released head's own.
    assert rows[LEASE][LIST] == ['a'] and rows[LEASE][WHY] == {'a': store.PULLED_BACK}
    assert rows[LEASE][RUN]['id'] == 'a'


@pytest.mark.asyncio
async def test_a_window_that_opens_between_the_two_lanes_is_not_blamed_on_the_head(monkeypatch):
    rows = {}
    heavy_head(rows)  # Three rows: inside a limit of three by itself.
    load = store.load

    def opening(uid, **options):
        result = load(uid, **options)
        if options.get('pending_limit') == 0:
            open_window(rows, heavy=False)  # After the lane without a pending seed found nothing to load.
        return result

    monkeypatch.setattr(store, 'load', opening)
    # Only the two one-seed lanes run (the retry after a commit-time cap), the lane without a seed first.
    error = await overflow(monkeypatch, rows, 1, limit=3, seed_ceiling=(1, 1, 1))
    assert error.head is None


def test_a_run_does_not_outlive_its_recording_landing(lease, switched_on):
    timed(lease, 'a')
    timed(lease, 'b', 1)
    held = lease.rows[LEASE]
    park(times=PASSES - 1)
    ripen(held)
    # It landed, and a late file made it pending again after the run began: a new obligation, counted from one.
    lease.rows[C + 'a']['v3_pending_since'] = datetime.now(timezone.utc) - timedelta(minutes=1)
    park()
    assert LIST not in held and held[RUN]['passes'] == 1
    assert datetime.now(timezone.utc) - held[RUN]['since'] < timedelta(minutes=1)
    # The same for a head whose hold lapsed: set aside again on its first repeat only if it was owed all along.
    held.update(hold('b', ago=store.SIZE_QUARANTINE_HOLD))
    held[WHY] = {'b': BUDGET}
    lease.rows[C + 'b']['v3_pending_since'] = datetime.now(timezone.utc) - timedelta(minutes=1)
    park('b')
    assert held[LIST] == [] and held[WHY] == {} and held[RUN]['passes'] == 1


def capture(rid, start, seconds, text, scope, **extra):
    """A completed recording ``start`` seconds after T0 holding one line as long as itself."""
    at = T0 + timedelta(seconds=start)
    segment = dict(seg(0.0, seconds, text, scope), id=f'{rid}-0')
    row = {'id': rid, 'status': 'completed', 'started_at': at, 'finished_at': at + timedelta(seconds=seconds)}
    return {**row, 'transcript_segments': [segment], **extra}


def met(left, right):
    return store._spans_meet(store._speech_span(left), store._speech_span(right))


def test_the_fence_is_as_wide_as_the_widest_window_the_outline_matches_two_recordings_over(monkeypatch):
    monkeypatch.delenv(sync_repeats.SYNC_REPEAT_DEDUPE_ENV, raising=False)
    # Every place the outline matches lines of two recordings by time: its duplicate rule (2 s), the sync-repeat
    # window (10 s, by phrase), and receipt copies (stored spans must overlap).
    assert store.SET_ASIDE_SLACK == max(outline.DUPLICATE_OVERLAP_SLACK, sync_repeats.WINDOW) == timedelta(seconds=10)
    # The head: a live capture whose only line, T0 to six seconds later, the user deleted.
    gone = [{'start': T0.isoformat(), 'end': (T0 + timedelta(seconds=6)).isoformat()}]
    head = capture('live', 0, 6, LIVE_LINE, 'socket:0', deleted_spans=gone)
    reworded = 'to Thursday because the venue is booked on Wednesday. And'
    # A pendant sync copy that starts five seconds after the head ends: hidden while the head is loaded with
    # it, and the deleted speech is back when it is planned alone. Two seconds of slack missed this pair.
    copy = capture('copy', 11, 4, reworded, 'sync:wal-1')
    assert shown(head, copy) == [] and shown(copy) == [('copy', reworded)]
    assert met(head, copy) and met(copy, head)
    # Past the window nothing ties the two: the copy shows the same with or without the head.
    clear = capture('copy', 17, 4, reworded, 'sync:wal-1')
    assert shown(head, clear) == shown(clear) == [('copy', reworded)]
    assert not met(head, clear) and not met(clear, head)


def test_a_receipt_copy_is_matched_only_to_a_capture_whose_stored_span_overlaps_its_own():
    # Receipt matching tolerates clocks up to a minute apart (receipt_copy.MAX_OFFSET), but only between two
    # recordings whose stored spans overlap, so the fence needs no minute of slack for it.
    shared = {'source': 'omi', 'client_device_id': 'test-phone'}
    live = capture('live', 0, 6, LIVE_LINE, 'socket:0', clock='device', sync_live_target=True, **shared)
    live['record_lane_owner'] = 'batch_live_v1'
    estimated = {'clock': 'imported', 'capture_time_trust': 'untrusted', FILE: 'a' * 64, **shared}

    def matched(receipt):
        rows = {'live': live, 'copy': receipt}
        lines = [
            {'conversation_id': rid, 'start': row['started_at'], 'end': row['finished_at'], 'text': LIVE_LINE}
            for rid, row in rows.items()
        ]
        return receipt_copy.matched_ids(lines, rows)

    apart = capture('copy', 11, 4, LIVE_LINE, 'sync:wal-1', **estimated)  # The same words, eleven seconds on.
    assert matched(apart) == set()
    touching = capture('copy', 5, 4, LIVE_LINE, 'sync:wal-1', **estimated)
    assert matched(touching) == {'copy'} and met(live, touching)
    assert receipt_copy.MAX_OFFSET > store.SET_ASIDE_SLACK.total_seconds()


def test_a_set_aside_head_a_load_pulled_back_in_is_released_counted_and_not_set_aside_again(
    lease, switched_on, monkeypatch
):
    timed(lease, 'a')
    timed(lease, 'b', 1)
    held = lease.rows[LEASE]
    run_out(held)
    assert store.size_quarantined('u') == {'a'}
    before = counted(BUDGET, 'pulled_back'), counted(BUDGET, 'set_aside'), fallbacks('degraded')
    # An id that is not a held head (unknown, or a size quarantine) changes nothing.
    assert store.record_blocked('u', 'token', BUDGET, pulled=('zz',))
    assert store.size_quarantined('u') == {'a'} and counted(BUDGET, 'pulled_back') == before[0]
    # A later seed's load read a recording of the head's time, pulled the head back in and overflowed.
    assert store.record_blocked('u', 'token', BUDGET, pulled=('a',))
    assert counted(BUDGET, 'pulled_back') == before[0] + 1
    # The hold is over: the head is seeded first again and the owner waits out the backoff, as before the change.
    assert store.size_quarantined('u') == frozenset() and store.backoff_state('u')[0] is not None
    assert held[LIST] == ['a'] and held[WHY] == {'a': store.PULLED_BACK}
    # Its stamp is now when it was pulled back, not a hold.
    assert datetime.now(timezone.utc) - held[store.SIZE_QUARANTINE_AT_FIELD]['a'] < timedelta(minutes=1)
    # It is never set aside again while it stays owed, and its time is not read for it either.
    checks = []
    monkeypatch.setattr(store, '_head_check', lambda *a, **kw: checks.append(a) or ('alone', None, ()))
    run_out(held)
    assert checks == []
    assert store.size_quarantined('u') == frozenset() and held[WHY] == {'a': store.PULLED_BACK}
    assert (counted(BUDGET, 'set_aside'), fallbacks('degraded')) == before[1:]
    assert store.backoff_state('u')[0] is not None
    # Once it lands the next park that prunes forgets it.
    lease.rows[C + 'a']['v3_pending'] = False
    park(head='b')
    assert held[LIST] == [] and held[WHY] == {}


def test_a_pull_back_is_ignored_with_the_switch_off(lease, monkeypatch):
    held = lease.rows[LEASE]
    held.update({**hold('a'), WHY: {'a': BUDGET}})
    stamp = dict(held[store.SIZE_QUARANTINE_AT_FIELD])
    lease.client.reads = []
    assert store.record_blocked('u', 'token', BUDGET, pulled=('a',))
    assert held[WHY] == {'a': BUDGET} and held[store.SIZE_QUARANTINE_AT_FIELD] == stamp


def back_to_back(rows):
    """A placed recording that starts five seconds after the long head ends, and a pending one whose time
    neighbours reach its row but none of the head's own (they sit at the head's start, two hours earlier)."""
    rows[C + 'a']['finished_at'] = AT + timedelta(hours=2)
    start = AT + timedelta(hours=2, seconds=5)
    rows[C + 'p'] = source(
        'p', started_at=start, finished_at=start + timedelta(seconds=10), claims=[claim('dp', start, 10)]
    )
    rows[C + 'p']['v3_pending'] = False
    rows[C + 'dp'] = derived('dp', start, 10, ['p'])
    healthy(rows, 'n', hours=2 + 30 / 3600)  # Thirty seconds after the head's last line: clear of its time.


@pytest.mark.asyncio
@pytest.mark.parametrize('minute', [0, 1])
async def test_an_overflow_names_the_set_aside_heads_its_load_pulled_back_in(monkeypatch, minute):
    monkeypatch.setenv('CONVERSATIONS_V3_HEAD_SET_ASIDE', 'on')
    rows = {}
    heavy_head(rows)
    back_to_back(rows)
    rows[LEASE] = {**hold('a'), WHY: {'a': BUDGET}}
    error = await overflow(monkeypatch, rows, minute)
    # The seed is not blamed, and the park learns which hold the load undid.
    assert error.head is None and error.pulled == ('a',)
    assert service._quarantine_park(error, None, UnlockedPage()) == {'pulled': ('a',)}
    monkeypatch.setenv('CONVERSATIONS_V3_HEAD_SET_ASIDE', 'off')
    assert service._quarantine_park(error, None, UnlockedPage()) == {}


@pytest.mark.asyncio
async def test_a_head_the_next_seed_pulls_back_in_is_not_set_aside_day_after_day(frozen, switched_on):
    # The time check reads only pending recordings, so it cannot see the placed neighbour. Without a record of
    # the pull-back the head would read as alone after every hold, be set aside on its first repeat and be
    # pulled back by the next pass, counted as set aside each time while the owner never moves.
    rows = frozen.rows
    back_to_back(rows)
    before = counted(BUDGET, 'set_aside'), counted(BUDGET, 'pulled_back'), fallbacks('degraded')
    assert await frozen.run(PASSES - 1) == ['blocked'] * (PASSES - 1)
    ripen(rows[LEASE])
    assert await frozen.run(1) == ['blocked']
    assert store.size_quarantined('u') == {'a'}
    # The next seed's neighbours reach the placed recording, the head is loaded with it and the load overflows.
    assert await frozen.run(1) == ['blocked']
    assert store.size_quarantined('u') == frozenset() and rows[LEASE][WHY] == {'a': store.PULLED_BACK}
    # From here the owner is parked on the head as on main, for as many days as it stays owed.
    for _ in range(3):
        assert await frozen.run(PASSES - 1) == ['blocked'] * (PASSES - 1)
        ripen(rows[LEASE])
        assert await frozen.run(2) == ['blocked'] * 2
        assert store.size_quarantined('u') == frozenset()
    assert frozen.passes == [] and rows[C + 'n']['v3_pending'] is True
    assert (counted(BUDGET, 'set_aside'), counted(BUDGET, 'pulled_back'), fallbacks('degraded')) == (
        before[0] + 1,
        before[1] + 1,
        before[2] + 1,
    )


def test_a_pull_back_mark_does_not_outlive_its_recording_landing(lease, switched_on):
    timed(lease, 'a')
    timed(lease, 'b', 1)
    held = lease.rows[LEASE]
    run_out(held)
    assert store.record_blocked('u', 'token', BUDGET, pulled=('a',))
    park(times=2)
    assert held[WHY] == {'a': store.PULLED_BACK}  # Owed since before the pull: the mark stands.
    # It landed, and a late file made it pending again before any park saw it land: a new obligation. The mark
    # was about the old one, so the next park forgets it and the head can earn a run of its own again.
    held[store.SIZE_QUARANTINE_AT_FIELD]['a'] -= timedelta(hours=3)  # Pulled back three hours ago.
    lease.rows[C + 'a']['v3_pending_since'] = datetime.now(timezone.utc) - timedelta(hours=2)
    park()
    assert held[LIST] == [] and held[WHY] == {} and store.size_quarantined('u') == frozenset()
    run_out(held)
    assert held[LIST] == ['a'] and held[WHY] == {'a': BUDGET} and store.size_quarantined('u') == {'a'}


def test_a_pull_back_whose_park_lands_after_the_hold_lapsed_still_marks_the_head(lease, switched_on):
    timed(lease, 'a')
    timed(lease, 'b', 1)
    held = lease.rows[LEASE]
    run_out(held)
    before = counted(BUDGET, 'pulled_back'), counted(BUDGET, 'set_aside')
    # The load pulled the head in while it was held; the park commits just after the 24 hour hold ran out.
    held[store.SIZE_QUARANTINE_AT_FIELD]['a'] -= store.SIZE_QUARANTINE_HOLD
    assert store.record_blocked('u', 'token', BUDGET, pulled=('a',))
    assert held[WHY] == {'a': store.PULLED_BACK} and counted(BUDGET, 'pulled_back') == before[0] + 1
    # Marking it twice counts once.
    assert store.record_blocked('u', 'token', BUDGET, pulled=('a',))
    assert counted(BUDGET, 'pulled_back') == before[0] + 1
    park()
    assert store.size_quarantined('u') == frozenset() and counted(BUDGET, 'set_aside') == before[1]


def test_pulled_back_heads_do_not_use_up_the_heads_share_of_the_list(lease, switched_on, monkeypatch):
    monkeypatch.setattr(store, 'HEAD_SET_ASIDE_MAX', 1)
    for hours, rid in enumerate('hab'):
        timed(lease, rid, hours)
    held = lease.rows[LEASE]
    held.update(hold('h'))
    held[WHY] = {'h': store.PULLED_BACK}
    full = counted(BUDGET, 'full')
    run_out(held)
    # The marked head keeps its place on the list of 64, but not one of the heads' places.
    assert held[LIST] == ['h', 'a'] and held[WHY] == {'h': store.PULLED_BACK, 'a': BUDGET}
    assert counted(BUDGET, 'full') == full and store.size_quarantined('u') == {'a'}


def window(cid, *sources):
    return {'id': cid, 'v3_recording_ids': list(sources)}


@pytest.mark.parametrize(
    'gone,planned,existing,recordings,head',
    [
        # One pending recording alone feeds the new window that takes the deleted id.
        ({'x'}, [window('x', 'a'), window('y', 'b')], {}, {'a': {'v3_pending': True}, 'b': {'v3_pending': True}}, 'a'),
        # ... also when it feeds two such windows.
        ({'x', 'z'}, [window('x', 'a'), window('z', 'a')], {}, {'a': {'v3_pending': True}}, 'a'),
        # A second recording feeds the window: its speech would plan the same id without the head.
        ({'x'}, [window('x', 'a', 'b')], {}, {'a': {'v3_pending': True}, 'b': {'v3_pending': True}}, None),
        (
            {'x'},
            [{**window('x', 'a'), 'recording_pieces': [{'recording_id': 'b'}]}],
            {},
            {'a': {'v3_pending': True}},
            None,
        ),
        # The tombstoned id is a stored row, or a patched neighbour that is no planned row: not the head's own.
        ({'x'}, [window('x', 'a')], {'x': {'id': 'x'}}, {'a': {'v3_pending': True}}, None),
        ({'x', 'n'}, [window('x', 'a')], {}, {'a': {'v3_pending': True}}, None),
        # The only source is not owed: nothing to set aside.
        ({'x'}, [window('x', 'a')], {}, {'a': {'v3_pending': False}}, None),
        ({'x'}, [window('x')], {}, {}, None),
    ],
)
def test_a_deleted_target_names_its_head_only_when_one_pending_recording_alone_feeds_the_new_window(
    gone, planned, existing, recordings, head
):
    assert store._deleted_head(gone, planned, existing, recordings) == head


def test_the_commit_still_parks_a_redirect_marker(strict):
    recording = {'recording': True, 'v3_pending': True}
    strict.rows[R] = dict(recording)
    strict.rows[('users', 'synthetic', 'deleted_conversations', 'c')] = {'sync_merged_into': 'moved'}
    token = store.leases.acquire('synthetic', 'builder', firestore_client=strict)
    row = {
        'id': 'c',
        'status': 'processing',
        'started_at': TX_AT,
        'finished_at': TX_AT,
        'v3_recording_ids': ['r'],
        'transcript_segments': [],
        'structured': {},
    }
    source_row = {'id': 'r', **recording, '_v3_revision': 1}
    with pytest.raises(Conflict, match='^target_deleted$') as parked:
        store.commit_projection('synthetic', token, {'r': source_row}, {}, [row], [], firestore_client=strict)
    assert parked.value.head == 'r' and parked.value.feeders == ('r',)
    assert strict.rows[R] == recording and R[:-1] + ('c',) not in strict.rows


def test_a_head_whose_new_window_takes_a_deleted_id_is_set_aside_after_its_run(lease, switched_on, monkeypatch):
    # Also for an owner on the locked-closure allowance: that rule is about budgets, not about a deleted id.
    monkeypatch.setenv('CONVERSATIONS_V3_LOCKED_CLOSURE_OWNERS', '*')
    timed(lease, 'a')
    timed(lease, 'b', 1)
    held = lease.rows[LEASE]
    before = counted(DELETED, 'set_aside'), fallbacks('degraded', reason='deleted_target')
    park(reason=DELETED, times=PASSES - 1)
    assert LIST not in held and held[RUN]['id'] == 'a' and held[RUN]['reason'] == DELETED
    ripen(held)
    park(reason=DELETED)
    assert held[LIST] == ['a'] and held[WHY] == {'a': DELETED} and held[RUN] is None
    assert store.size_quarantined('u') == frozenset({'a'})
    assert held['v3_backoff_until'] <= datetime.now(timezone.utc)  # the next seed runs without the backoff
    assert store.backoff_state('u') == (held['v3_backoff_until'], DELETED)
    assert (counted(DELETED, 'set_aside'), fallbacks('degraded', reason='deleted_target')) == (
        before[0] + 1,
        before[1] + 1,
    )


def test_deleted_target_holds_all_completed_copies_together_or_none(lease, switched_on, monkeypatch):
    timed(lease, 'a')
    late_copy(lease.rows)
    late_copy(lease.rows, 'd', seconds=20)
    held = lease.rows[LEASE]
    monkeypatch.setattr(store, 'HEAD_SET_ASIDE_MAX', 2)
    run_out(held, reason=DELETED)
    assert LIST not in held and store.backoff_state('u')[0] is not None
    monkeypatch.setattr(store, 'HEAD_SET_ASIDE_MAX', 3)
    park(reason=DELETED)
    assert store.size_quarantined('u') == {'a', 'b', 'd'}
    assert held[WHY] == dict.fromkeys('abd', DELETED)
    assert held[RUN] is None


def test_deleted_target_does_not_hold_a_partial_page(lease, switched_on, monkeypatch):
    timed(lease, 'a')
    late_copy(lease.rows)
    late_copy(lease.rows, 'd')
    monkeypatch.setattr(store, 'HEAD_PEERS_LIMIT', 1)
    run_out(lease.rows[LEASE], reason=DELETED)
    assert LIST not in lease.rows[LEASE]


def test_deleted_target_stays_parked_with_an_open_copy(lease, switched_on):
    timed(lease, 'a')
    lease.rows[C + 'b'] = source('b', **at(5, status='in_progress'))
    held = lease.rows[LEASE]
    run_out(held, reason=DELETED)
    assert LIST not in held and store.backoff_state('u')[0] is not None


def test_a_set_aside_head_that_feeds_a_deleted_id_again_when_pulled_back_in_loses_its_hold(monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_HEAD_SET_ASIDE', 'on')
    error = Conflict(DELETED)
    error.head, error.feeders = 'a', ('a',)
    # Not held: the park counts the head's run.
    assert service._quarantine_park(error, 32, UnlockedPage(pending_ids=('a', 'b'))) == {'head': 'a'}
    assert service._quarantine_park(error, 32, None) == {'head': 'a'}
    # Held, and a recording of its time pulled it back into this load: the hold ends, the head is not named.
    pulled_in = UnlockedPage(pending_ids=('b',), fenced=frozenset({'a', 'h'}))
    assert service._quarantine_park(error, 32, pulled_in) == {'pulled': ('a',)}
    # The same when it feeds the deleted id together with the recording that pulled it in (no head to name).
    error.head, error.feeders = None, ('a', 'b')
    assert service._quarantine_park(error, 32, pulled_in) == {'pulled': ('a',)}
    # A held head pulled into a pass that parks on someone else's deleted id keeps its hold.
    error.feeders = ('b',)
    assert service._quarantine_park(error, 32, pulled_in) == {}
    monkeypatch.setenv('CONVERSATIONS_V3_HEAD_SET_ASIDE', 'off')
    error.head, error.feeders = 'a', ('a',)
    assert service._quarantine_park(error, 32, UnlockedPage(pending_ids=('a',), fenced=frozenset({'a'}))) == {}


def test_a_pulled_back_deleted_target_head_is_released_and_not_set_aside_again(lease, switched_on):
    timed(lease, 'a')
    timed(lease, 'b', 1)
    held = lease.rows[LEASE]
    run_out(held, reason=DELETED)
    assert held[LIST] == ['a'] and held[WHY] == {'a': DELETED}
    before = counted(DELETED, 'pulled_back')
    assert store.record_blocked('u', 'token', DELETED, pulled=('a',))
    assert held[WHY] == {'a': store.PULLED_BACK} and store.size_quarantined('u') == frozenset()
    assert counted(DELETED, 'pulled_back') == before + 1
    run_out(held, reason=DELETED)
    assert held[WHY] == {'a': store.PULLED_BACK} and store.size_quarantined('u') == frozenset()


@pytest.mark.asyncio
@pytest.mark.parametrize('copies', [[], ['b']])
async def test_one_head_that_keeps_planning_a_deleted_id_no_longer_freezes_the_recordings_behind_it(
    frozen, switched_on, monkeypatch, copies
):
    rows = frozen.rows
    monkeypatch.setattr(store, 'DERIVED_LIMIT', 1024)
    for rid in copies:
        late_copy(rows, rid)
    group = ['a', *copies]
    landed = service._commit

    def commit(uid, token, recordings, existing, planned, cache, **kw):
        if 'a' in recordings:
            # As the real commit raises it: the head's own new window holds a deletion tombstone.
            conflict = Conflict(DELETED)
            conflict.head = 'a'
            raise conflict
        return landed(uid, token, recordings, existing, planned, cache, **kw)

    monkeypatch.setattr(service, '_commit', commit)
    before = {key: dict(row) for key, row in rows.items() if key.startswith(C + 'a')}
    assert await frozen.run(PASSES - 1) == ['blocked'] * (PASSES - 1)
    assert LIST not in rows[LEASE] and rows[C + 'c']['v3_pending'] is True
    ripen(rows[LEASE])
    assert await frozen.run(1) == ['blocked']
    assert rows[LEASE][LIST] == group and rows[LEASE][WHY] == dict.fromkeys(group, DELETED)
    assert frozen.wakes and frozen.wakes[-1].get('wake_key') == 'token'  # The next seed runs on the post-park wake.
    # The next pass seeds past the head and places the recording behind it. The head is untouched and still owed.
    assert await service.reconcile('u') == 'committed'
    assert frozen.passes == [(['c'], ['dc'])]
    assert rows[C + 'c']['v3_pending'] is False and rows[C + 'a']['v3_pending'] is True
    assert {key: rows[key] for key in before} == before
    assert rows[LEASE]['v3_blocked_reason'] is None and rows[LEASE][LIST] == group
    assert all(rows[C + rid]['v3_pending'] for rid in group)


@pytest.fixture
def budget_group(frozen, switched_on, monkeypatch):
    """Firestore's source revisions for both the peer scan and the transaction's masked BatchGet."""
    late_copy(frozen.rows)
    revision = AT + timedelta(hours=2)
    current = {'a': revision, 'b': revision}
    query_get = MemoryQuery.get
    document_get = StrictFirestoreDocument.get

    def query(self, **options):
        snapshot = query_get(self, **options)
        snapshot.update_time = current.get(snapshot.id, revision)
        return snapshot

    def document(self, *args, **kwargs):
        snapshot = document_get(self, *args, **kwargs)
        snapshot.update_time = current.get(self.id, revision)
        return snapshot

    monkeypatch.setattr(MemoryQuery, 'get', query)
    monkeypatch.setattr(StrictFirestoreDocument, 'get', document)
    return current


@pytest.mark.asyncio
async def test_completed_copy_inside_a_derived_budget_head_no_longer_blocks_unrelated_work(frozen, budget_group):
    rows = frozen.rows
    before = {k: dict(v) for k, v in rows.items() if k.startswith((C + 'a', C + 'b'))}
    assert await frozen.run(PASSES - 1) == ['blocked'] * (PASSES - 1)
    assert LIST not in rows[LEASE]
    ripen(rows[LEASE])
    assert await frozen.run(1) == ['blocked']
    assert rows[LEASE][LIST] == ['a', 'b']
    assert rows[LEASE][WHY] == dict.fromkeys('ab', BUDGET)
    assert frozen.wakes[-1].get('wake_key') == 'token'
    assert await service.reconcile('u') == 'committed'
    assert frozen.passes == [(['c'], ['dc'])]
    assert rows[C + 'c']['v3_pending'] is False
    assert {k: rows[k] for k in before} == before
    assert all(rows[C + rid]['v3_pending'] for rid in 'ab')
    rows[LEASE].update(hold('a', 'b', ago=store.SIZE_QUARANTINE_HOLD))
    assert store.size_quarantined('u') == frozenset()


@pytest.mark.asyncio
async def test_a_lapsed_full_card_hold_does_not_keep_the_group_from_being_held(frozen, budget_group):
    held = frozen.rows[LEASE]
    held.update(hold('a', ago=2 * store.SIZE_QUARANTINE_HOLD), **{WHY: {'a': store.FULL_CARD}})
    assert await frozen.run(PASSES - 1) == ['blocked'] * (PASSES - 1)
    ripen(held)
    assert await frozen.run(2) == ['blocked', 'committed']
    assert held[LIST] == ['a', 'b'] and held[WHY] == dict.fromkeys('ab', BUDGET)


def test_all_contained_peers_must_fit_together_before_any_is_held(frozen, budget_group, monkeypatch):
    late_copy(frozen.rows, 'd', seconds=10)
    held = frozen.rows[LEASE]
    monkeypatch.setattr(store, 'HEAD_SET_ASIDE_MAX', 2)
    run_out(held)
    assert LIST not in held
    monkeypatch.setattr(store, 'HEAD_SET_ASIDE_MAX', 3)
    park()
    assert store.size_quarantined('u') == {'a', 'b', 'd'}
    assert held[WHY] == dict.fromkeys('abd', BUDGET)


@pytest.mark.parametrize('member', ['a', 'b'])
def test_late_edit_to_either_member_vetoes_the_whole_group(frozen, budget_group, monkeypatch, member):
    get_all = frozen.strict.get_all
    checks = []

    def edit(refs, *, field_paths=None, transaction=None):
        if transaction is not None:
            checks.append((len(refs), field_paths))
            budget_group[member] += timedelta(seconds=1)
        return get_all(refs, field_paths=field_paths, transaction=transaction)

    monkeypatch.setattr(frozen.strict, 'get_all', edit)
    run_out(frozen.rows[LEASE])
    assert checks == [(2, ['v3_pending'])]
    assert LIST not in frozen.rows[LEASE] and store.backoff_state('u')[0] is not None


@pytest.mark.parametrize(
    'case',
    [
        'truncated',
        'open',
        'partial',
        'claims',
        'new',
        'settling',
        'late',
        'outside',
        'full',
        'source',
        'pulled',
        'held',
    ],
)
def test_derived_budget_group_is_bounded_complete_and_never_renews_a_live_peer(frozen, budget_group, monkeypatch, case):
    held = frozen.rows[LEASE]
    peer = frozen.rows[C + 'b']
    if case == 'truncated':
        monkeypatch.setattr(store, 'HEAD_PEERS_LIMIT', 0)
    if case == 'open':
        peer['status'] = 'in_progress'
    if case == 'partial':
        late_copy(frozen.rows, 'd')
        frozen.rows[C + 'd']['data_protection_level'] = 'private'
    if case == 'claims':
        peer['claims'] = [claim('dc', AT, 10)]
    if case == 'new':
        peer['v3_pending_since'] = datetime.now(timezone.utc)
    if case == 'settling':
        peer['v3_settle_until'] = datetime.now(timezone.utc) + timedelta(hours=1)
    if case == 'late':
        budget_group['b'] = datetime.now(timezone.utc)
    if case == 'outside':
        late_copy(frozen.rows, seconds=25)
    if case == 'full':
        monkeypatch.setattr(store, 'HEAD_SET_ASIDE_MAX', 1)
    if case in ('pulled', 'held'):
        held.update({**hold('b', ago=timedelta(hours=2)), WHY: {'b': BUDGET if case == 'held' else store.PULLED_BACK}})
    before = dict(held.get(store.SIZE_QUARANTINE_AT_FIELD, {}))
    run_out(held, reason=SOURCES if case == 'source' else BUDGET)
    assert 'a' not in held.get(LIST, [])
    assert store.backoff_state('u')[0] is not None
    assert held.get(store.SIZE_QUARANTINE_AT_FIELD, {}) == before


def test_size_rejection_cannot_borrow_a_derived_budget_run_or_hold_a_group(frozen, budget_group):
    held = frozen.rows[LEASE]
    park(times=PASSES - 1)
    ripen(held)
    for attempt in range(PASSES):
        if attempt == PASSES - 1:
            ripen(held)
        assert store.record_blocked('u', 'token', 'document_too_large', size_head='a')
        assert held[RUN]['passes'] == attempt + 1
        assert held[RUN]['reason'] == 'document_too_large'
        assert not held.get(LIST)
    assert all(frozen.rows[C + rid]['v3_pending'] for rid in 'ab')


def test_size_failure_does_not_release_a_derived_budget_group(frozen, budget_group):
    held = frozen.rows[LEASE]
    run_out(held)
    assert held[WHY] == dict.fromkeys('ab', BUDGET)
    assert store.record_blocked('u', 'token', 'document_too_large', pulled=('a', 'b'))
    assert held[LIST] == ['a', 'b']
    assert held[WHY] == dict.fromkeys('ab', BUDGET)


@pytest.mark.parametrize('member', ['a', 'b'])
def test_derived_budget_cannot_take_over_a_size_hold(frozen, budget_group, member):
    held = frozen.rows[LEASE]
    held.update({**hold(member, ago=timedelta(hours=2)), WHY: {member: 'document_too_large'}})
    before = dict(held[store.SIZE_QUARANTINE_AT_FIELD])
    run_out(held)
    assert held[LIST] == [member]
    assert held[WHY] == {member: 'document_too_large'}
    assert held[store.SIZE_QUARANTINE_AT_FIELD] == before


@pytest.fixture
def extended_group(frozen, budget_group, monkeypatch):
    assert rollout_cohorts.COHORT_ENVS['v3-budget-groups']() == ''
    monkeypatch.setattr(
        rollout_cohorts, '_membership_resolver', lambda uid, name, **kw: uid == 'u' and name == 'v3-budget-groups'
    )
    # a ends at +30. b ends at +35. d meets only b, with the ten-second duplicate fence.
    late_copy(frozen.rows, seconds=25)
    late_copy(frozen.rows, 'd', seconds=44)
    return budget_group


@pytest.mark.asyncio
@pytest.mark.parametrize('reason,deleted', [(BUDGET, False), (SOURCES, False), (BUDGET, True)])
async def test_extended_budget_group_admits_only_an_independent_live_card(
    frozen, extended_group, monkeypatch, reason, deleted
):
    rows = frozen.rows
    if reason == SOURCES:
        rows[C + 'a']['claims'] = [claim('a0', AT, 10)]
        rows[C + 'a0']['v3_recording_ids'] = ['a', 'x', 'y']
        for rid in 'xy':
            rows[C + rid] = source(rid, v3_pending=False)
        for rid in ('a1', 'a2'):
            del rows[C + rid]
        monkeypatch.setattr(store, 'SOURCE_LIMIT', 2)
    del rows[C + 'dc']
    rows[C + 'c']['claims'] = []
    before = {k: deepcopy(v) for k, v in rows.items() if k not in (LEASE, C + 'c')}
    # Commit the real plan on the same strict in-memory rows as the lease.
    monkeypatch.setattr(store, 'encrypt', lambda value, uid: value)
    monkeypatch.setattr(store.conversations, '_prepare_conversation_for_write', lambda row, *a, **kw: deepcopy(row))
    monkeypatch.setattr(
        store,
        'decode_row',
        lambda uid, snap: {**snap.to_dict(), '_v3_revision': snap.update_time} if snap.exists else None,
    )

    def commit(uid, token, recordings, existing, planned, cache, **kw):
        if deleted:
            cid = planned[0]['id']
            rows['/users/u/deleted_conversations/' + cid] = {'sync_merged_into': 'moved'}
        return store.commit_projection(
            uid, token, recordings, existing, planned, cache, firestore_client=frozen.strict, **kw
        )

    monkeypatch.setattr(service, '_commit', commit)
    assert await frozen.run(PASSES - 1) == ['blocked'] * (PASSES - 1)
    assert LIST not in rows[LEASE]
    ripen(rows[LEASE])
    assert await frozen.run(1) == ['blocked']
    assert rows[LEASE][WHY] == dict.fromkeys('abd', reason)
    if deleted:
        assert await service.reconcile('u') == 'blocked'
        assert rows[LEASE]['v3_blocked_reason'] == DELETED
    else:
        assert await service.reconcile('u') == 'committed'
        await service.reconcile('u')  # A duplicate wake cannot publish a second copy.
    assert rows[C + 'c']['v3_pending'] is deleted
    cards = [v for k, v in rows.items() if k.startswith(C) and k not in before and v.get('v3_derived')]
    assert [card['v3_recording_ids'] for card in cards] == ([] if deleted else [['c']])
    assert {k: rows[k] for k in before} == before
    assert all(rows[C + rid]['v3_pending'] for rid in 'abd')


@pytest.mark.parametrize(
    'case',
    ['claims', 'open', 'unreadable', 'recent', 'overshoot', 'truncated', 'wrong_owner', 'left', 'off', 'denied'],
)
def test_extended_budget_group_rejects_an_unproven_tail(frozen, extended_group, monkeypatch, case):
    tail = frozen.rows[C + 'd']
    if case == 'claims':
        tail['claims'] = [claim('missing', tail['started_at'], 10)]
    elif case == 'open':
        tail['status'] = 'in_progress'
    elif case == 'unreadable':
        tail['data_protection_level'] = 'private'
    elif case == 'recent':
        extended_group['d'] = datetime.now(timezone.utc)
    elif case == 'overshoot':
        tail['finished_at'] += store.HEAD_PEERS_REACH
    elif case == 'truncated':
        monkeypatch.setattr(store, 'HEAD_PEERS_LIMIT', 1)
    elif case == 'wrong_owner':
        monkeypatch.setattr(rollout_cohorts, '_membership_resolver', lambda uid, name, **kw: uid == 'other')
    elif case == 'left':
        late_copy(frozen.rows, 'e', seconds=-5)
    elif case == 'off':
        monkeypatch.setattr(rollout_cohorts, '_membership_resolver', None)
    elif case == 'denied':
        monkeypatch.setattr(rollout_cohorts, '_membership_resolver', lambda *a, **kw: False)
    run_out(frozen.rows[LEASE])
    assert LIST not in frozen.rows[LEASE]
    assert store.backoff_state('u')[0] is not None


def test_extended_budget_group_rechecks_the_indirect_peer_in_the_lease(frozen, extended_group, monkeypatch):
    get_all = frozen.strict.get_all
    checked = []

    def edit_tail(refs, *, field_paths=None, transaction=None):
        if transaction is not None:
            checked.append(({ref.id for ref in refs}, field_paths))
            extended_group['d'] = AT + timedelta(hours=3)
        return get_all(refs, field_paths=field_paths, transaction=transaction)

    monkeypatch.setattr(frozen.strict, 'get_all', edit_tail)
    run_out(frozen.rows[LEASE])
    assert checked == [(set('abd'), ['v3_pending'])]
    assert LIST not in frozen.rows[LEASE]


@pytest.mark.asyncio
@pytest.mark.parametrize('arrival', ['time', 'claim'])
async def test_late_dependency_pulls_the_entire_budget_group_back_before_planning(frozen, extended_group, arrival):
    rows = frozen.rows
    run_out(rows[LEASE])
    assert rows[LEASE][LIST] == ['a', 'b', 'd']
    if arrival == 'time':
        late_copy(rows, 'e', seconds=63)  # meets only the last member
    else:
        rows[C + 'dc']['v3_recording_ids'].append('d')  # a stored link despite the six-hour gap
    # A pass can overflow before it follows the next link. Each retry then seeds the
    # member pulled back in the previous pass. No pass may publish the copy alone.
    assert await frozen.run(3) == ['blocked'] * 3
    assert frozen.passes == []
    assert all(rows[C + rid]['v3_pending'] for rid in 'abcd')
    assert rows[LEASE][WHY] == dict.fromkeys('abd', store.PULLED_BACK)


def test_extended_budget_group_closes_at_the_first_proven_gap(frozen, extended_group, monkeypatch):
    monkeypatch.setattr(store, 'HEAD_PEERS_LIMIT', 2)
    # c is the overflow document. It proves closure and is never itself held.
    run_out(frozen.rows[LEASE])
    assert frozen.rows[LEASE][LIST] == ['a', 'b', 'd']
