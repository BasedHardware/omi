"""Paged daily-summary tick (SCA-6618).

The legacy tick re-read a cohort partition's whole recipient list every 15 minutes and served it
in barrier batches of eight. The 03:00Z New York partition (~22.9k) then spent each tick on the
read and served almost nobody. These cases run the real job through the module's seams with a
fake recipient store (uid-ordered pages, a per-document read cost) and a fake recap worker.
"""

import asyncio
import copy
import selectors
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import pytest

import database.notifications as notifications_db
from tests.unit.test_daily_summary_job_resilience import FakeClock, _fixed_clock, _loaded_job, _schedule
from utils.other import daily_summary_paged as paged

START = datetime(2026, 12, 16, 3, 0, tzinfo=timezone.utc)
ENGINE_ENV = paged.DAILY_SUMMARY_PAGED_COHORTS_ENV


class FakeRecipients:
    """Recipient store at the database seam. Counts documents read, like the Firestore bill."""

    def __init__(self, by_hour: Dict[int, List[str]], doc_seconds: float = 0.0) -> None:
        self.by_hour = {hour: sorted(uids) for hour, uids in by_hour.items()}
        self.doc_seconds = doc_seconds
        self.docs_read = 0
        self.full_reads = 0
        self.owed_seconds = 0.0  # read time the virtual-time harness charges to the awaiting caller
        self.page_starts: List[Tuple[int, Optional[str]]] = []

    def _rows(self, uids: List[str]) -> List[Tuple[str, List[str], str]]:
        self.docs_read += len(uids)
        self.owed_seconds += self.doc_seconds * len(uids)
        return [(uid, [], 'America/New_York') for uid in uids]

    def page(self, zones: List[str], hour: int, start: Optional[str], limit: int):
        self.page_starts.append((hour, start))
        uids = [uid for uid in self.by_hour.get(hour, []) if not start or uid >= start][: limit + 1]
        rows = self._rows(uids)
        return rows[:limit], (uids[limit] if len(uids) > limit else None)

    def by_uid(self, uids: List[str], zones: List[str], hour: int):
        return self._rows([uid for uid in self.by_hour.get(hour, []) if uid in uids])

    def full(self, zones: List[str], hour: int):
        self.full_reads += 1
        return self._rows(self.by_hour.get(hour, []))

    def install(self, db: Any) -> None:
        db.get_daily_summary_recipients_page = self.page
        db.get_daily_summary_recipients_by_uid = self.by_uid
        db.get_users_for_daily_summary_indexed = self.full


def _uids(prefix: str, count: int) -> List[str]:
    return [f'{prefix}{i:05d}' for i in range(count)]


def _saved_cohorts(n: Any, cohorts: List[Any]) -> None:
    # admitted_utc == now: this tick admits nothing new, it only serves the saved queue.
    cursor = n.summary_budget.schedule_cursor(START, cohorts)
    n.summary_budget.write_job_cursor(n.summary_budget.job_cursor_key(), cursor)


def _cohort(n: Any, at: datetime, hour: int, zone: str, uid: str = '') -> Any:
    budget = n.summary_budget
    return budget.DueCohort(at, [budget.RecipientPartition(hour, [zone], uid=uid)])


# ------------------------------------------------------------------- resume from the cursor


def test_each_tick_resumes_from_the_saved_frontier_one_page_at_a_time(monkeypatch):
    monkeypatch.delenv(ENGINE_ENV, raising=False)
    monkeypatch.setattr(paged, 'PAGE_SIZE', 5)
    with _loaded_job() as (n, db, _redis, _fallbacks):
        wall = _fixed_clock(n, START)
        clock = FakeClock()
        n.monotonic = clock
        n.DAILY_SUMMARY_JOB_BUDGET_SECONDS = 12
        n._get_timezones_grouped_by_hour = lambda at: {22: ['America/New_York']}
        store = FakeRecipients({22: _uids('u', 23)})
        store.install(db)
        served: List[Tuple[int, str]] = []
        tick = 0

        def send(user):
            served.append((tick, user[0]))
            clock.advance(1)

        n._send_summary_notification = send
        frontiers = []
        for tick in range(8):
            wall['now'] = START + timedelta(minutes=15 * tick)
            calls_before = len(store.page_starts)
            asyncio.run(n.send_daily_summary_notification())
            if tick:
                # The first read of a resumed tick starts at the frontier the last tick saved.
                assert store.page_starts[calls_before] == (22, frontiers[-1] or None)
                assert all(uid >= frontiers[-1] for t, uid in served if t == tick), 'a resumed tick never rewinds'
            cohorts = _schedule(n)['cohorts']
            if not cohorts:
                break
            frontiers.append(cohorts[0]['parts'][0]['uid'])

        assert sorted(uid for _, uid in served) == _uids('u', 23), 'every recipient exactly once'
        assert len(frontiers) >= 1, 'the cohort needed more than one tick'
        assert store.full_reads == 0
        # Each page reads PAGE_SIZE + 1 documents at most. A resumed tick re-reads only what the last
        # one held unserved at its deadline: one cached page plus the sends that never began.
        assert store.docs_read <= 23 + len(store.page_starts) + len(frontiers) * (paged.PAGE_SIZE + paged.CONCURRENCY)


# --------------------------------------------------------------------- virtual time
#
# Throughput and fairness are properties of time, and wall-clock assertions flake on a loaded
# runner. These cases run the real tick on an event loop whose clock only moves when every task
# is waiting on a timer: reads cost 20 ms per recipient (user document plus deletion marker) and
# recaps cost 4 s, or 30 s for one recipient in eight, all charged as asyncio sleeps. The numbers
# are production's (480 s tick budget), not scaled.


class VirtualTime:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _run_virtual(coro: Any, clock: VirtualTime) -> Any:
    class Selector(selectors.DefaultSelector):
        def select(self, timeout=None):
            assert timeout is not None, 'the tick waited on something other than a timer'
            clock.now += timeout
            return super().select(0)

    loop = asyncio.SelectorEventLoop(Selector())
    loop.time = clock  # type: ignore[method-assign]
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _recap_seconds(uid: str) -> float:
    return 30.0 if int(uid[-5:]) % 8 == 7 else 4.0


def _virtual_tick(
    monkeypatch, n: Any, store: FakeRecipients, budget: float = 480.0, worker_seconds: Any = None
) -> List[str]:
    """One tick of the real coordinator; only the store, the recap and the clock are fakes.

    With ``worker_seconds`` the real per-user send runs too (``_send_bulk_summary_notification``
    and ``_send_summary_notification``): each recap waits its seconds, then does its work.
    """
    clock = VirtualTime()
    served: List[str] = []

    async def run_blocking(_executor, fn, *args, **kwargs):
        if worker_seconds is not None and fn is n._send_summary_notification:
            served.append(args[0][0])
            await asyncio.sleep(worker_seconds(args[0][0]))
            return fn(*args, **kwargs)
        result = fn(*args, **kwargs)
        owed, store.owed_seconds = store.owed_seconds, 0.0
        if owed:
            await asyncio.sleep(owed)
        return result

    async def send(users, *, deadline=None, stats=None, target_hour=None):
        # The legacy coordinator hands over a batch of eight and waits for all of them.
        if deadline is not None and clock() >= deadline:
            return False
        stats.attempted += len(users)
        served.extend(user[0] for user in users)  # dispatch order; every started recap finishes
        await asyncio.gather(*(asyncio.sleep(_recap_seconds(user[0])) for user in users))
        stats.succeeded += len(users)
        return True

    monkeypatch.setattr(paged, 'run_blocking', run_blocking)
    n.run_blocking = run_blocking
    n.monotonic = clock
    if worker_seconds is None:
        n._send_bulk_summary_notification = send
    n.DAILY_SUMMARY_JOB_BUDGET_SECONDS = budget
    _run_virtual(n.send_daily_summary_notification(), clock)
    return served


def _new_york_tick(monkeypatch) -> Tuple[List[str], FakeRecipients]:
    """The 03:00Z partition: 22.9k recipients, resumed from a cursor at its start."""
    with _loaded_job() as (n, db, _redis, _fallbacks):
        _fixed_clock(n, START)
        store = FakeRecipients({22: _uids('u', 22_900)}, doc_seconds=0.020)
        store.install(db)
        _saved_cohorts(n, [_cohort(n, START - timedelta(minutes=30), 22, 'America/New_York')])
        served = _virtual_tick(monkeypatch, n, store)
        store.saved = _schedule(n)['cohorts']  # type: ignore[attr-defined]
    return served, store


def test_a_large_cohort_drains_318_per_tick_without_rereading_the_cohort(monkeypatch):
    # 22,900 recipients over 72 ticks (18 h at 64800) needs 318 a tick. This tick serves 532 with
    # a mean recap of 7.25 s (eight in flight); production's per-tick count is 8 x 480 / its mean
    # recap seconds, so Release's readback measures it rather than trusting this number.
    monkeypatch.delenv(ENGINE_ENV, raising=False)
    served, store = _new_york_tick(monkeypatch)

    assert len(served) >= 318, f'served {len(served)} in one 480 s tick'
    assert len(set(served)) == len(served), 'each recipient at most once a tick'
    assert store.full_reads == 0
    assert store.docs_read <= len(served) + 2 * (paged.PAGE_SIZE + 1), 'reads track recipients served'
    assert store.saved[0]['parts'][0]['uid'] > max(served), 'the frontier is past everyone served'


def test_the_legacy_tick_rereads_the_cohort_and_serves_one_batch(monkeypatch):
    # The same tick on the kill switch's legacy path: production's 8 recaps per tick at 64800.
    monkeypatch.setenv(ENGINE_ENV, 'false')
    served, store = _new_york_tick(monkeypatch)

    assert store.full_reads == 1 and store.docs_read == 22_900
    assert len(served) == 8


def test_an_old_backlog_does_not_starve_a_newer_cohort(monkeypatch):
    monkeypatch.delenv(ENGINE_ENV, raising=False)
    with _loaded_job() as (n, db, _redis, _fallbacks):
        _fixed_clock(n, START)
        store = FakeRecipients({22: _uids('old', 20_000), 23: _uids('new', 40)}, doc_seconds=0.020)
        store.install(db)
        old_at = START - timedelta(hours=1)
        _saved_cohorts(
            n,
            [_cohort(n, old_at, 22, 'America/New_York', 'old05000'), _cohort(n, START, 23, 'America/Chicago')],
        )
        served = _virtual_tick(monkeypatch, n, store)
        cohorts = _schedule(n)['cohorts']

    new = [i for i, uid in enumerate(served) if uid.startswith('new')]
    assert len(new) == 40, 'the newer cohort is fully served in the same tick'
    assert new[-1] < 2 * len(new) + 2, 'round-robin: the backlog takes half the slots until the newer cohort drains'
    assert [c['cohort_utc'] for c in cohorts] == [old_at.isoformat()], 'only the backlog remains queued'
    old = [uid for uid in served if uid.startswith('old')]
    assert len(old) >= 300, 'then the backlog gets every slot'
    assert min(old) == 'old05000' and cohorts[0]['parts'][0]['uid'] > max(old)


def test_a_page_read_cut_off_by_the_budget_is_deferred_not_failed(monkeypatch, caplog):
    monkeypatch.delenv(ENGINE_ENV, raising=False)
    monkeypatch.setattr(paged, 'PAGE_SIZE', 5)
    with _loaded_job() as (n, db, _redis, _fallbacks):
        _fixed_clock(n, START)
        store = FakeRecipients({22: _uids('u', 12)})
        store.install(db)
        first_page = store.page

        def slow_after_first_page(zones, hour, start, limit):
            if start:
                store.owed_seconds += 600.0  # outlasts the tick
            return first_page(zones, hour, start, limit)

        db.get_daily_summary_recipients_page = slow_after_first_page
        _saved_cohorts(n, [_cohort(n, START, 22, 'America/New_York')])
        served = _virtual_tick(monkeypatch, n, store, budget=60.0)
        saved = _schedule(n)['cohorts'][0]['parts'][0]

    assert sorted(served) == _uids('u', 5)
    assert 'daily_summary_group_failed' not in caplog.text, 'a budget cut is not a query failure'
    assert (saved['uid'], saved['retry_only']) == ('u00005', False), 'the next tick resumes at the unread page'


@pytest.mark.parametrize('stall', ['page', 'retries'])
def test_a_stalled_read_in_one_cohort_does_not_hold_another(monkeypatch, caplog, stall):
    # SCA-6618 DESIGN change 1: an old cohort's page or retry lookup that outlasts the whole tick
    # used to hold the dispatcher, so a healthy newer cohort behind it served nobody.
    monkeypatch.delenv(ENGINE_ENV, raising=False)
    with _loaded_job() as (n, db, _redis, _fallbacks):
        _fixed_clock(n, START)
        store = FakeRecipients({22: _uids('old', 1000), 23: _uids('new', 40)}, doc_seconds=0.020)
        store.install(db)
        page, by_uid = store.page, store.by_uid

        def slow_page(zones, hour, start, limit):
            if hour == 22 and stall == 'page':
                store.owed_seconds += 10_000.0  # outlasts the tick
            return page(zones, hour, start, limit)

        def slow_retries(uids, zones, hour):
            if hour == 22 and stall == 'retries':
                store.owed_seconds += 10_000.0
            return by_uid(uids, zones, hour)

        db.get_daily_summary_recipients_page = slow_page
        db.get_daily_summary_recipients_by_uid = slow_retries
        old_at = START - timedelta(hours=1)
        old = _cohort(n, old_at, 22, 'America/New_York', 'old00100')
        old.parts[0].retry_recipients = {'old00007': True}
        _saved_cohorts(n, [old, _cohort(n, START, 23, 'America/Chicago')])
        with caplog.at_level('INFO'):
            served = _virtual_tick(monkeypatch, n, store)
        cohorts = _schedule(n)['cohorts']

    assert sorted(uid for uid in served if uid.startswith('new')) == _uids('new', 40), 'the newer cohort advances'
    assert [c['cohort_utc'] for c in cohorts] == [old_at.isoformat()]
    (part,) = cohorts[0]['parts']
    assert (part['uid'], part['retry_only']) == ('old00100', False), 'the stalled cohort keeps its frontier'
    if stall == 'retries':
        assert part['retry_recipients'] == {'old00007': True}, 'and its owed retries'
        assert not [uid for uid in served if uid.startswith('old')]
    else:
        assert [uid for uid in served if uid.startswith('old')] == ['old00007'], 'only the by-id retry was read'
    assert 'daily_summary_group_failed' not in caplog.text, 'a budget cut is not a query failure'
    lines = {
        line.split('cohort_utc=')[1].split()[0]: line
        for line in caplog.text.splitlines()
        if 'daily_summary_job_summary' in line
    }
    assert 'reads_deferred=1' in lines[old_at.isoformat()] and 'complete=False' in lines[old_at.isoformat()]
    assert 'dispatched_new=40' in lines[START.isoformat()] and 'complete=True' in lines[START.isoformat()]
    assert 'daily_summary_recipient_read_deferred hour=22 reason=budget' in caplog.text


@pytest.mark.parametrize('lock_survives', [True, False], ids=['day_lock', 'by_date_guard_and_receipt'])
def test_a_restart_from_a_stalled_frontier_replays_finished_rows_without_sending_twice(monkeypatch, lock_survives):
    # SCA-6618 DESIGN change 2: recipient A is still in flight when B through H (and more) finish,
    # so every save holds the frontier at A. The process dies there; the restart re-dispatches the
    # finished rows. The real per-user send dedupes them, and the owed retries survive.
    monkeypatch.delenv(ENGINE_ENV, raising=False)
    uids = _uids('u', 30)
    stalled, failing, owed = 'u00000', 'u00003', 'u00029'
    world: Dict[str, Any] = {'locks': set(), 'summaries': {}, 'delivered': []}
    with _loaded_job() as (n, db, redis, _fallbacks):
        wall = _fixed_clock(n, START)
        store = FakeRecipients({22: uids})
        store.install(db)
        cohort = _cohort(n, START, 22, 'America/New_York')
        cohort.parts[0].retry_recipients = {owed: False}  # a generation failure from an earlier tick
        _saved_cohorts(n, [cohort])
        failures = {failing: 1}

        def generate(uid, date_str, *_args, **_kwargs):
            # The day lock, then the by-date guard, as _legacy_generate_and_store_daily_summary orders them.
            if (uid, date_str) in world['locks']:
                return None, False, n._DECLINE_LOCKED
            world['locks'].add((uid, date_str))
            if uid in world['summaries']:
                return world['summaries'][uid], False, None
            world['summaries'][uid] = {'id': uid}
            return world['summaries'][uid], True, None

        def deliver(uid, _date_str, _summary, _tokens):
            if failures.get(uid):
                failures[uid] -= 1
                raise RuntimeError('fcm unavailable')
            world['delivered'].append(uid)

        def receipt(uid, _summary_id):
            world['summaries'][uid]['notification_delivery_completed'] = True

        n._generate_and_store_daily_summary = generate
        n.release_daily_summary_lock = lambda uid, date_str: world['locks'].discard((uid, date_str))
        n._deliver_current_day_summary = deliver
        n.daily_summaries_db.mark_daily_summary_delivery_completed = receipt
        n._backfill_recent_daily_summaries = lambda *_args: None
        n._deliver_day_summary_webhook = lambda *_args: None
        n._start_open_loops_passes = lambda *_args: []

        crash: Dict[str, Any] = {}
        write = n.summary_budget.write_job_cursor

        def write_then_maybe_crash(key, cursor):
            write(key, cursor)
            parts = _schedule(n)['cohorts'][0]['parts'] if _schedule(n)['cohorts'] else []
            finished = [uid for uid in world['summaries'] if uid > stalled]
            if not crash and parts and parts[0]['uid'] == stalled and len(finished) >= 7:
                # What a process killed right after this write leaves behind: the cursor, and the
                # durable recaps, receipts and pushes. Redis day locks too, unless Redis lost them.
                crash['redis'] = copy.deepcopy(redis.store)
                crash['world'] = copy.deepcopy(world)

        monkeypatch.setattr(n.summary_budget, 'write_job_cursor', write_then_maybe_crash)
        _virtual_tick(monkeypatch, n, store, worker_seconds=lambda uid: 60.0 if uid in (stalled, owed) else 4.0)
        assert crash, 'A stayed in flight while later rows finished'

        redis.store = crash['redis']
        world.clear()
        world.update(crash['world'])
        if not lock_survives:
            world['locks'].clear()
        checkpoint = _schedule(n)['cohorts'][0]['parts'][0]
        assert checkpoint['uid'] == stalled
        assert checkpoint['retry_recipients'] == {owed: False, failing: True}, 'owed retries are in the checkpoint'
        finished_before_crash = {uid for uid in world['summaries'] if uid > stalled} - {failing}
        delivered_before_crash = list(world['delivered'])

        wall['now'] = START + timedelta(minutes=15)
        restart = _virtual_tick(monkeypatch, n, store, worker_seconds=lambda uid: 4.0)
        assert _schedule(n)['cohorts'] == [], 'the cohort finishes'

    assert finished_before_crash <= set(restart), 'the restart replays rows finished behind the stalled frontier'
    assert sorted(world['delivered']) == uids, 'every recipient gets exactly one push'
    assert set(delivered_before_crash).isdisjoint(world['delivered'][len(delivered_before_crash) :])
    assert restart.count(failing) == 1 and restart.count(owed) == 1, 'each owed retry is served once'


# ----------------------------------------------------------------------- kill switch


@pytest.mark.parametrize('value', ['false', '0', 'off', 'no', 'FALSE'])
def test_kill_switch_off_restores_the_full_partition_read(monkeypatch, value):
    monkeypatch.setenv(ENGINE_ENV, value)
    with _loaded_job() as (n, db, _redis, _fallbacks):
        _fixed_clock(n, START)
        store = FakeRecipients({22: _uids('u', 3)})
        store.install(db)
        _saved_cohorts(n, [_cohort(n, START, 22, 'America/New_York')])
        served: List[str] = []
        n._send_summary_notification = lambda user: served.append(user[0])
        assert asyncio.run(n.send_daily_summary_notification()).complete

    assert store.full_reads == 1 and store.page_starts == []
    assert served == _uids('u', 3)


@pytest.mark.parametrize('value', [None, '', 'true', 'on'])
def test_paged_engine_is_on_by_default(monkeypatch, value):
    if value is None:
        monkeypatch.delenv(ENGINE_ENV, raising=False)
    else:
        monkeypatch.setenv(ENGINE_ENV, value)
    with _loaded_job() as (n, db, _redis, _fallbacks):
        _fixed_clock(n, START)
        store = FakeRecipients({22: _uids('u', 3)})
        store.install(db)
        _saved_cohorts(n, [_cohort(n, START, 22, 'America/New_York')])
        served: List[str] = []
        n._send_summary_notification = lambda user: served.append(user[0])
        assert asyncio.run(n.send_daily_summary_notification()).complete

    assert store.full_reads == 0 and store.page_starts == [(22, None)]
    assert sorted(served) == _uids('u', 3)


def test_a_legacy_rotated_cursor_keeps_the_legacy_engine(monkeypatch):
    monkeypatch.delenv(ENGINE_ENV, raising=False)
    with _loaded_job() as (n, _db, _redis, _fallbacks):
        budget = n.summary_budget
        plain = _cohort(n, START, 22, 'UTC')
        assert paged.eligible([plain])
        assert not paged.eligible([budget.DueCohort(START, plain.parts, legacy={'hour': 22, 'uid': 'u1'})])


# ---------------------------------------------------------------- Firestore page reads


class _Doc:
    def __init__(self, uid: str, data: Optional[Dict[str, Any]] = None) -> None:
        self.id = uid
        self.exists = data is not None
        self._data = data or {}

    def to_dict(self) -> Dict[str, Any]:
        return dict(self._data)


class _Query:
    def __init__(self, docs: List[_Doc]) -> None:
        self.docs = docs
        self.ops: List[Tuple[str, Any]] = []
        self.start = ''
        self.count = 0

    def where(self, *, filter):
        self.ops.append(('where', filter.field_path))
        return self

    def order_by(self, field):
        self.ops.append(('order_by', field))
        return self

    def start_at(self, values):
        self.ops.append(('start_at', values))
        self.start = values['__name__']
        return self

    def limit(self, count):
        self.ops.append(('limit', count))
        self.count = count
        return self

    def stream(self):
        return [doc for doc in self.docs if doc.id >= self.start][: self.count]


class _Client:
    def __init__(self, docs: List[_Doc]) -> None:
        self.query = _Query(docs)
        self.by_id = {doc.id: doc for doc in docs}

    def collection(self, name):
        assert name == 'users'
        return self

    def where(self, *, filter):
        return self.query.where(filter=filter)

    def document(self, uid):
        return uid

    def get_all(self, refs):
        return [self.by_id.get(uid, _Doc(uid)) for uid in refs]


def test_page_reads_one_extra_document_to_find_the_next_page(monkeypatch):
    monkeypatch.setattr(notifications_db, 'account_deletion_blocks_user_work', lambda uid: uid == 'u2')
    client = _Client([_Doc(f'u{i}', {'fcm_token': f't{i}', 'time_zone': 'UTC'}) for i in range(6)])

    rows, next_uid = notifications_db.get_daily_summary_recipients_page(['UTC'], 22, 'u1', 3, firestore_client=client)

    assert [row[0] for row in rows] == ['u1', 'u3'], 'a deleting account is skipped, not counted as served'
    assert rows[0][1].legacy_token == 't1' and rows[0][2] == 'UTC'
    assert next_uid == 'u4'
    assert client.query.ops[-3:] == [('order_by', '__name__'), ('start_at', {'__name__': 'u1'}), ('limit', 4)]
    assert [op for op in client.query.ops if op[0] == 'where'] == [
        ('where', 'daily_summary_enabled'),
        ('where', 'daily_summary_hour_local'),
        ('where', 'time_zone'),
    ]


def test_last_page_has_no_next_uid_and_a_first_page_has_no_cursor(monkeypatch):
    monkeypatch.setattr(notifications_db, 'account_deletion_blocks_user_work', lambda _uid: False)
    client = _Client([_Doc('u0', {}), _Doc('u1', {})])

    rows, next_uid = notifications_db.get_daily_summary_recipients_page(['UTC'], 22, None, 5, firestore_client=client)

    assert [row[0] for row in rows] == ['u0', 'u1'] and next_uid is None
    assert not [op for op in client.query.ops if op[0] == 'start_at']
    with pytest.raises(ValueError):
        notifications_db.get_daily_summary_recipients_page([f'z{i}' for i in range(31)], 22, None, 5)


def test_owed_retries_are_read_by_id_and_rechecked_against_the_partition(monkeypatch):
    monkeypatch.setattr(notifications_db, 'account_deletion_blocks_user_work', lambda uid: uid == 'deleting')
    due = {'daily_summary_enabled': True, 'daily_summary_hour_local': 22, 'time_zone': 'UTC'}
    client = _Client(
        [
            _Doc('due', due),
            _Doc('opted_out', {**due, 'daily_summary_enabled': False}),
            _Doc('moved', {**due, 'time_zone': 'Asia/Tokyo'}),
            _Doc('rescheduled', {**due, 'daily_summary_hour_local': 21}),
            _Doc('deleting', due),
        ]
    )
    uids = ['moved', 'due', 'opted_out', 'rescheduled', 'deleting', 'missing']

    rows = notifications_db.get_daily_summary_recipients_by_uid(uids, ['UTC'], 22, firestore_client=client)

    assert [row[0] for row in rows] == ['due']
