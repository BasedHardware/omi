"""One pending recording that trips a closure budget on every pass must not freeze the owner's backlog (#27655)."""

from datetime import datetime, timedelta, timezone

import pytest

from database import conversations_v3 as store
from database.conversations_v3_row_codec import HARD_DOCUMENT_LIMIT
from utils.conversations.v3 import Conflict, UnlockedPage, metrics, service
from utils.firestore_document_size import estimate_firestore_document_bytes
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestoreDocument
from tests.unit.test_conversations_v3_derived_budget import claim, derived
from tests.unit.test_conversations_v3_review import AT, MemoryQuery, source
from tests.unit.test_conversations_v3_size_quarantine import C, LEASE, hold, lease, owner, pending  # noqa: F401

BUDGET = 'v3_derived_budget'
PASSES = store.HEAD_SET_ASIDE_PASSES


@pytest.fixture
def switched_on(monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_HEAD_SET_ASIDE', 'on')


def park(head='a', reason=BUDGET, times=1):
    for _ in range(times):
        assert store.record_blocked('u', 'token', reason, head=head)


def counted(reason, outcome):
    return metrics.SET_ASIDE.labels(reason, outcome)._value.get()


def test_the_pass_count_is_the_first_park_at_the_backoff_ceiling():
    # Parks one to four wait 5, 10, 20 and 40 minutes; the fifth is the first to wait the full hour, after which
    # the owner is retried hourly for good. A head that fails that whole ladder the same way is not transient.
    delays = [timedelta(minutes=5) * (2 ** min(count - 1, 6)) for count in range(1, PASSES + 1)]
    assert all(delay < store.BLOCKED_BACKOFF_MAX for delay in delays[:-1])
    assert delays[-1] >= store.BLOCKED_BACKOFF_MAX


def test_a_head_is_set_aside_after_the_same_budget_park_repeats_and_the_next_seed_skips_the_backoff(lease, switched_on):
    pending(lease, 'a', 'b')
    held = lease.rows[LEASE]
    before = counted(BUDGET, 'set_aside')
    park(times=PASSES - 1)
    # Not yet: the head is on record, nothing is skipped and the owner waits out the usual backoff.
    assert store.SIZE_QUARANTINE_FIELD not in held
    assert held[store.BLOCKED_HEAD_FIELD] == {'id': 'a', 'reason': BUDGET, 'passes': PASSES - 1, 'count': PASSES - 1}
    assert store.backoff_state('u')[0] is not None and store.size_quarantined('u') == frozenset()
    park()
    assert held[store.SIZE_QUARANTINE_FIELD] == ['a']
    assert held[store.SET_ASIDE_REASON_FIELD] == {'a': BUDGET}
    assert held[store.BLOCKED_HEAD_FIELD] is None
    assert store.size_quarantined('u') == {'a'} and store.held_quarantine('u') == {'a'}
    # The backlog behind the head is not blocked: the next seed runs without the backoff.
    assert store.backoff_state('u') == (None, BUDGET)
    assert counted(BUDGET, 'set_aside') == before + 1


def test_the_count_restarts_when_the_head_the_reason_or_the_streak_changes(lease, switched_on):
    pending(lease, 'a', 'b')
    held = lease.rows[LEASE]
    park(times=PASSES - 1)
    park(head='b')  # Another head: its own count.
    assert held[store.BLOCKED_HEAD_FIELD]['id'] == 'b' and held[store.BLOCKED_HEAD_FIELD]['passes'] == 1
    park(head='b', reason='v3_source_closure_budget')  # The same head failing differently.
    assert held[store.BLOCKED_HEAD_FIELD]['passes'] == 1
    park(head='b', reason='v3_source_closure_budget')
    assert held[store.BLOCKED_HEAD_FIELD]['passes'] == 2
    held['v3_blocked_count'] = 0  # A commit landed in between (commit_projection clears the park).
    park(head='b', reason='v3_source_closure_budget')
    assert held[store.BLOCKED_HEAD_FIELD]['passes'] == 1
    # A park no head answers for (the load without it overflows too) breaks the streak.
    assert store.record_blocked('u', 'token', 'v3_source_closure_budget')
    assert held[store.BLOCKED_HEAD_FIELD] is None
    park(head='b', reason='v3_source_closure_budget', times=PASSES - 1)
    assert store.SIZE_QUARANTINE_FIELD not in held


@pytest.mark.parametrize('reason', ['account_deletion', 'target_exists', 'target_deleted', 'document_too_large'])
def test_only_the_closure_budgets_set_a_head_aside(lease, switched_on, reason):
    pending(lease, 'a', 'b')
    park(reason=reason, times=PASSES + 2)
    held = lease.rows[LEASE]
    assert not held.get(store.SIZE_QUARANTINE_FIELD) and not held.get(store.BLOCKED_HEAD_FIELD)
    assert store.backoff_state('u')[0] is not None


def test_with_the_switch_off_a_budget_park_is_todays_and_reads_only_its_lease(lease, monkeypatch):
    pending(lease, 'a', 'b')
    reads = []
    document_get = StrictFirestoreDocument.get

    def recorded(self, transaction=None, **kw):
        reads.append((self.path[-1], transaction is not None))
        return document_get(self, transaction, **kw)

    monkeypatch.setattr(StrictFirestoreDocument, 'get', recorded)
    park(times=PASSES + 2)
    held = lease.rows[LEASE]
    assert reads == [('builder', True)] * (PASSES + 2)
    assert store.SIZE_QUARANTINE_FIELD not in held and store.BLOCKED_HEAD_FIELD not in held
    assert store.SET_ASIDE_REASON_FIELD not in held
    assert held['v3_blocked_count'] == PASSES + 2 and store.backoff_state('u')[0] is not None


def test_switching_off_stops_skipping_head_ids_at_once_and_keeps_the_size_ones(lease, monkeypatch):
    pending(lease, 's', 'h')
    lease.rows[LEASE].update(hold('s', 'h'))
    lease.rows[LEASE][store.SET_ASIDE_REASON_FIELD] = {'h': BUDGET}
    assert store.size_quarantined('u') == {'s'} and store.held_quarantine('u') == {'s'}
    monkeypatch.setenv('CONVERSATIONS_V3_HEAD_SET_ASIDE', 'on')
    assert store.size_quarantined('u') == {'s', 'h'}
    # The size switch is the skip machinery itself: off, nothing is skipped.
    monkeypatch.setenv('CONVERSATIONS_V3_SIZE_QUARANTINE', 'off')
    assert store.size_quarantined('u') == frozenset()


def test_a_lapsed_head_that_fails_the_same_way_is_set_aside_again_on_that_attempt(lease, switched_on):
    pending(lease, 'a', 'b')
    held = lease.rows[LEASE]
    park(times=PASSES)
    held[store.SIZE_QUARANTINE_AT_FIELD]['a'] -= store.SIZE_QUARANTINE_HOLD
    held['v3_blocked_count'] = 0  # The backlog behind it committed meanwhile.
    assert store.size_quarantined('u') == frozenset()  # Seeded again once the hold lapses.
    park()
    assert held[store.SIZE_QUARANTINE_FIELD] == ['a'] and store.size_quarantined('u') == {'a'}
    assert datetime.now(timezone.utc) - held[store.SIZE_QUARANTINE_AT_FIELD]['a'] < timedelta(minutes=1)
    assert store.backoff_state('u') == (None, BUDGET)
    # A repaired head that landed leaves the list on the next park that prunes.
    pending(lease, 'a', value=False)
    park(head='b')
    assert held[store.SIZE_QUARANTINE_FIELD] == [] and held[store.SET_ASIDE_REASON_FIELD] == {}


def test_the_list_is_shared_with_the_size_quarantine_and_stays_bounded(lease, switched_on, monkeypatch):
    calls = []
    monkeypatch.setattr(store, 'record_fallback', lambda **kw: calls.append((kw['to_mode'], kw['outcome'])))
    monkeypatch.setattr(store, 'SIZE_QUARANTINE_MAX', 1)
    pending(lease, 's', 'a')
    lease.rows[LEASE].update(hold('s'))
    full = counted(BUDGET, 'full')
    park(times=PASSES)
    held = lease.rows[LEASE]
    # No room: the head is not set aside, the owner backs off as today and the full list is reported.
    assert held[store.SIZE_QUARANTINE_FIELD] == ['s']
    assert store.backoff_state('u')[0] is not None
    assert calls == [('head_set_aside', 'exhausted')] and counted(BUDGET, 'full') == full + 1
    monkeypatch.setattr(store, 'SIZE_QUARANTINE_MAX', 2)
    park(times=PASSES)
    assert held[store.SIZE_QUARANTINE_FIELD] == ['s', 'a'] and held[store.SET_ASIDE_REASON_FIELD] == {'a': BUDGET}
    assert calls[-1] == ('head_set_aside', 'degraded')


def test_a_full_list_keeps_the_builder_lease_inside_the_room_its_outline_cache_leaves():
    # outline_cache_storage.fit leaves 16 KiB of the lease document for the fields written between passes (#27339).
    ids = [f'{i:08d}-0000-4000-8000-000000000000' for i in range(store.SIZE_QUARANTINE_MAX)]
    now = datetime.now(timezone.utc)
    fields = {
        store.SIZE_QUARANTINE_FIELD: ids,
        store.SIZE_QUARANTINE_AT_FIELD: {rid: now for rid in ids},
        store.SET_ASIDE_REASON_FIELD: {rid: 'v3_source_closure_budget' for rid in ids},
        store.BLOCKED_HEAD_FIELD: {'id': ids[0], 'reason': 'v3_source_closure_budget', 'passes': 4, 'count': 999},
    }
    path = 'users/' + 'u' * 28 + '/conversation_v3_leases/builder'
    assert estimate_firestore_document_bytes(fields, path) < 16 * 1024 < HARD_DOCUMENT_LIMIT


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


async def overflow(monkeypatch, rows, minute, limit=2):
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
    with pytest.raises(Conflict, match=BUDGET) as caught:
        await service._load_live_batch('u', 'token', None, UnlockedPage())
    return caught.value


@pytest.mark.asyncio
@pytest.mark.parametrize('minute', [0, 1])
@pytest.mark.parametrize('window', [None, 'light'])
async def test_a_budget_overflow_names_the_head_when_the_same_load_without_it_fits(monkeypatch, minute, window):
    rows = {}
    heavy_head(rows)
    healthy(rows)
    if window:
        open_window(rows, heavy=False)
    error = await overflow(monkeypatch, rows, minute, limit=3 if window else 2)
    assert error.head == 'a'
    assert service._quarantine_park(error, None, UnlockedPage()) == {}  # Switched off: the park is today's.
    monkeypatch.setenv('CONVERSATIONS_V3_HEAD_SET_ASIDE', 'on')
    assert service._quarantine_park(error, None, UnlockedPage()) == {'head': 'a'}
    monkeypatch.setenv('CONVERSATIONS_V3_BOUNDED_PENDING', 'off')  # Nothing seeds past a held id then.
    assert service._quarantine_park(error, None, UnlockedPage()) == {}


@pytest.mark.asyncio
@pytest.mark.parametrize('minute', [0, 1])
async def test_an_overflow_the_open_window_causes_alone_is_never_charged_to_the_head(monkeypatch, minute):
    rows = {}
    healthy(rows, 'a', hours=0)
    open_window(rows, heavy=True)
    error = await overflow(monkeypatch, rows, minute)
    # Every pass loads the open window: setting heads aside would only walk healthy ones into the same overflow.
    assert error.head is None
    monkeypatch.setenv('CONVERSATIONS_V3_HEAD_SET_ASIDE', 'on')
    assert service._quarantine_park(error, None, UnlockedPage()) == {}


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
    # The head fails the same way on every pass; until it has done so PASSES times nothing changes.
    assert await frozen.run(PASSES - 1) == ['blocked'] * (PASSES - 1)
    assert store.SIZE_QUARANTINE_FIELD not in rows[LEASE] and rows[C + 'c']['v3_pending'] is True
    assert await frozen.run(1) == ['blocked']
    assert rows[LEASE][store.SIZE_QUARANTINE_FIELD] == ['a']
    assert frozen.wakes and frozen.wakes[-1].get('wake_key') == 'token'  # The next seed runs on the post-park wake.
    # The next pass seeds past the head and places the recording behind it.
    assert await service.reconcile('u') == 'committed'
    assert frozen.passes == [(['c'], ['dc'])]
    assert rows[C + 'c']['v3_pending'] is False
    # The head is untouched and still owed; the lease names it after the park cleared.
    assert {key: rows[key] for key in before} == before
    assert rows[C + 'a']['v3_pending'] is True
    assert rows[LEASE]['v3_blocked_reason'] is None and rows[LEASE][store.SIZE_QUARANTINE_FIELD] == ['a']
    assert len(frozen.passes) == 1  # The set-aside head does not chain another pass.


@pytest.mark.asyncio
async def test_with_the_switch_off_the_head_keeps_the_owner_parked(frozen):
    rows = frozen.rows
    assert await frozen.run(PASSES + 2) == ['blocked'] * (PASSES + 2)
    assert store.SIZE_QUARANTINE_FIELD not in rows[LEASE] and store.BLOCKED_HEAD_FIELD not in rows[LEASE]
    assert rows[C + 'c']['v3_pending'] is True and frozen.passes == []


@pytest.mark.asyncio
async def test_a_pending_account_deletion_keeps_blocking_all_work(frozen, switched_on, monkeypatch):
    rows = frozen.rows
    monkeypatch.setattr(store, 'account_deletion_blocks_user_work', lambda *a, **kw: True)
    assert await frozen.run(PASSES + 2) == ['blocked'] * (PASSES + 2)
    assert rows[LEASE]['v3_blocked_reason'] == 'account_deletion'
    assert not rows[LEASE].get(store.SIZE_QUARANTINE_FIELD) and not rows[LEASE].get(store.BLOCKED_HEAD_FIELD)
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
    assert not rows[LEASE].get(store.SIZE_QUARANTINE_FIELD) and not rows[LEASE].get(store.BLOCKED_HEAD_FIELD)
    assert {key: row for key, row in rows.items() if key != LEASE} == before
