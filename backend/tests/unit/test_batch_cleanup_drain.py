"""SCA-8001: cleanup deletes receipt and object together, at a set pace, from a moving lower bound."""

from concurrent.futures import Future
from datetime import datetime, timedelta, timezone
import json
import threading
from types import SimpleNamespace

import pytest

from config import reliability_experiments
from utils.batch_pipeline import retention
from utils.batch_pipeline.leader import ARTIFACT_CLEANUP, LeaderLease

NOW = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)
OWNER = 'synthetic'
DEFAULT_READ_LEGAL_HOLDS = retention._read_legal_holds  # before any test stubs it


class Table:
    """Due receipts in (cleanup_after, id) order; a delete removes the row, as Firestore does."""

    def __init__(self, count=0, *, start=NOW - timedelta(days=30), step=timedelta(seconds=1)):
        self.live = {}
        self.calls = []
        self.events = []
        self.late_owners = []  # owner ids on the late privacy sweep queue
        self.kept = {}  # receipts rewritten into 45-day receipts
        self.waited = {}  # rows re-dated until an owner read can decide
        self.legal_holds = []  # legal_holds documents: {'uid': ..., 'active': ...}
        self.legal_held = {}  # rows re-dated because their owner is under a legal hold
        for n in range(count):
            self.add(f'row-{n:05}', start + n * step)

    def add(self, key, due, **values):
        data = {
            'owner_id': OWNER,
            'owner_key': retention.privacy_owner_key(OWNER),
            'segment_id': key,
            'uri': f'gs://synthetic/{key}#1',
            'kind': 'audio' if len(self.live) % 2 else 'results',
            'capture_at': (NOW - timedelta(days=40)).timestamp(),
            'duration_seconds': 60,
            'cleanup_after': due,
            **values,
        }
        self.live[key] = SimpleNamespace(
            id=key,
            to_dict=lambda data=data: dict(data),
            reference=Reference(self, key),
            update_time=NOW - timedelta(days=1),
            exists=True,
        )
        return self.live[key]

    def due(self, _client, _namespace, now, limit, after=None, floor=None):
        self.calls.append({'after': after, 'floor': floor, 'limit': limit})
        rows = sorted(self.live.values(), key=lambda a: (a.to_dict()['cleanup_after'], a.id))
        return [
            a
            for a in rows
            if a.to_dict()['cleanup_after'] <= now
            and (after is None or (a.to_dict()['cleanup_after'], a.id) > tuple(after))
            and (floor is None or a.to_dict()['cleanup_after'] >= floor)
        ][:limit]


class Reference:
    def __init__(self, table, key):
        self.table, self.key = table, key
        self.fail_deletes = 0

    def delete(self, timeout=None, retry=None):
        if self.fail_deletes:
            self.fail_deletes -= 1
            raise RuntimeError('row delete unavailable')
        self.table.live.pop(self.key, None)

    def update(self, changes, option=None, timeout=None, retry=None):
        if changes.get('cleanup_hold') == 'legal_hold':
            assert option is not None, 'a re-date is conditional on the row as read'
            self.table.legal_held[self.key] = changes
            self.table.live.pop(self.key, None)  # out of the due scan until the recheck
            return
        if set(changes) == {'cleanup_after'}:  # a row waiting for a later owner read, re-dated
            assert option is not None, 'a re-date is conditional on the row as read'
            row = self.table.live[self.key]
            data = {**row.to_dict(), **changes}
            row.to_dict = lambda data=data: dict(data)
            self.table.waited[self.key] = changes['cleanup_after']
            return
        assert option is None and 'expires_at' in changes, 'only a kept receipt is rewritten'
        self.table.kept[self.key] = changes
        self.table.live.pop(self.key, None)  # out of the due scan


class Batch:
    def __init__(self, client):
        self.client, self.refs = client, []

    def delete(self, reference):
        self.refs.append(reference)

    def commit(self, timeout=None, retry=None):
        if self.client.fail_batches:
            self.client.fail_batches -= 1
            raise RuntimeError('batch unavailable')
        self.client.table.events.append(('rows', [ref.key for ref in self.refs]))
        for ref in self.refs:
            ref.table.live.pop(ref.key, None)


class Client:
    def __init__(self, table):
        self.table, self.fail_batches = table, 0

    def batch(self):
        return Batch(self)

    def collection(self, _name):
        return SimpleNamespace(document=lambda key: key)

    def get_all(self, keys):
        for key in keys:
            yield self.table.live.get(key) or SimpleNamespace(id=key, exists=False, to_dict=lambda: None)


class Store:
    """A store with transactions: the scan's checkpoint lives in its ``control`` table."""

    def __init__(self, table):
        self.client, self.namespace, self.control = Client(table), 'batch_pipeline_prod', {}

    def run(self, body):
        store = self

        class Tx:
            def get(self, table, key):
                return dict(store.control.get((table, key), {}))

            def put(self, table, key, value):
                store.control[(table, key)] = dict(value)

        return body(Tx())


@pytest.fixture
def table(monkeypatch):
    monkeypatch.setattr(retention, 'mirror_refresh', lambda *args: None)
    monkeypatch.delenv('AUDIO_CLEANUP_HOLD_ENABLED', raising=False)
    monkeypatch.delenv('AUDIO_CLEANUP_HOLD_WINDOWS', raising=False)
    monkeypatch.delenv('OMI_GUARDED_SCAN_LEGACY', raising=False)
    retention.CLEANUP.reset()
    table = Table()
    monkeypatch.setattr(retention.queries, 'due_artifacts', table.due)
    monkeypatch.setattr(retention.queries, 'late_sweep_owners', lambda _client, _limit: list(table.late_owners))
    monkeypatch.setattr(retention, '_read_legal_holds', lambda _limit: [dict(hold) for hold in table.legal_holds])
    yield table
    retention.CLEANUP.reset()


def deleter(table, gone=()):
    def delete(owner, uri):
        assert owner == OWNER
        key = uri.split('/')[-1].split('#')[0]
        table.events.append(('object', key))
        return key not in gone

    return delete


def test_object_is_deleted_before_its_row_and_no_receipt_is_kept(table):
    rows = [table.add(f'k{n}', NOW - timedelta(hours=n + 1)) for n in range(3)]
    store = Store(table)
    assert retention.cleanup_completed_artifacts(store, NOW, delete_uri=deleter(table)) == 3
    assert table.live == {}
    objects = [key for kind, key in table.events if kind == 'object']
    assert sorted(objects) == sorted(row.id for row in rows)
    assert table.events[-1][0] == 'rows' and sorted(table.events[-1][1]) == sorted(objects)


def test_a_failed_row_delete_is_read_again_by_id_and_tolerates_the_gone_object(table):
    row = table.add('kept', NOW - timedelta(hours=2))
    store = Store(table)
    store.client.fail_batches = 1
    row.reference.fail_deletes = 1
    assert retention.cleanup_completed_artifacts(store, NOW, delete_uri=deleter(table)) == 0
    assert 'kept' in table.live and retention.CLEANUP.retry == ['kept']
    assert store.control[('control', retention.CLEANUP_CHECKPOINT)]['retry'] == ['kept']
    gone = retention.CLEANUP_OBJECTS.labels(outcome='gone')._value.get()
    # The next pass (here a new process, from the checkpoint) reads it by id; the object is already gone.
    retention.CLEANUP.reset()
    assert retention.cleanup_completed_artifacts(store, NOW, delete_uri=deleter(table, gone={'kept'})) == 1
    assert table.live == {} and retention.CLEANUP.retry == []
    assert retention.CLEANUP_OBJECTS.labels(outcome='gone')._value.get() == gone + 1


def test_pace_zero_stops_cleanup_without_a_read(table, monkeypatch):
    table.add('due', NOW - timedelta(hours=2))
    monkeypatch.setattr(
        reliability_experiments, 'payload_for_everyone', lambda _key: json.dumps({'rows_per_second': 0})
    )
    store = Store(table)
    assert retention.cleanup_completed_artifacts(store, NOW, delete_uri=deleter(table)) == 0
    assert table.calls == [] and 'due' in table.live and table.events == []


def test_a_pass_reads_several_pages_and_never_steps_back_over_rows_it_deleted(monkeypatch):
    table = Table(1200)
    monkeypatch.setattr(retention.queries, 'due_artifacts', table.due)
    monkeypatch.setattr(retention.queries, 'late_sweep_owners', lambda *a: [])
    monkeypatch.setattr(retention, '_read_legal_holds', lambda _limit: [])
    monkeypatch.setattr(retention, 'mirror_refresh', lambda *args: None)
    retention.CLEANUP.reset()
    store = Store(table)
    # 100 rows a second over the first 20 s window: a budget of 2,000 rows, pages of 500.
    assert retention.cleanup_completed_artifacts(store, NOW, delete_uri=deleter(table), pace=100) == 1200
    assert [call['limit'] for call in table.calls] == [500, 500, 500]
    first, second, third = table.calls
    assert first['after'] is None and first['floor'] is None  # A new scan with no checkpoint: the head.
    assert second['after'] == (NOW - timedelta(days=30) + timedelta(seconds=499), 'row-00499')
    assert third['after'] == (NOW - timedelta(days=30) + timedelta(seconds=999), 'row-00999')
    # The last page was short: the next pass starts two minutes before the last row, not at the head.
    last = NOW - timedelta(days=30) + timedelta(seconds=1199)
    floor = last - retention.CLEANUP_REWIND
    assert retention.CLEANUP.floor == floor and retention.CLEANUP.after is None
    assert store.control[('control', retention.CLEANUP_CHECKPOINT)]['floor'] == floor.timestamp()
    table.calls.clear()
    table.add('late', last + timedelta(seconds=1))
    retention.CLEANUP.last_started = None  # A full window again, whatever this test's own wall time.
    assert retention.cleanup_completed_artifacts(store, NOW, delete_uri=deleter(table), pace=100) == 1
    assert table.calls[0] == {'after': None, 'floor': floor, 'limit': 500}
    # A restarted process resumes from the checkpoint, not from the head.
    retention.CLEANUP.reset()
    table.calls.clear()
    retention.cleanup_completed_artifacts(store, NOW, delete_uri=deleter(table), pace=100)
    assert table.calls[0]['floor'] == last + timedelta(seconds=1) - retention.CLEANUP_REWIND  # After 'late'.


def test_a_pass_stops_at_its_row_budget_and_resumes_after_its_last_row(table):
    for n in range(500):
        table.add(f'row-{n:03}', NOW - timedelta(hours=10) + timedelta(seconds=n))
    store = Store(table)
    # 5 rows a second over the first 20 s window: 100 rows.
    assert retention.cleanup_completed_artifacts(store, NOW, delete_uri=deleter(table), pace=5) == 100
    assert table.calls == [{'after': None, 'floor': None, 'limit': 100}]
    assert retention.CLEANUP.after == (NOW - timedelta(hours=10) + timedelta(seconds=99), 'row-099')
    assert len(table.live) == 400


def test_the_tick_deadline_stops_handing_rows(table, monkeypatch):
    for n in range(50):
        table.add(f'row-{n:03}', NOW - timedelta(hours=10) + timedelta(seconds=n))
    ticks = [0.0]

    class OneSecondARow:
        def submit(self, fn, *args):
            future = Future()
            future.set_result(fn(*args))
            ticks[0] += 1
            return future

    monkeypatch.setattr(retention, 'storage_executor', OneSecondARow())
    store = Store(table)
    deleted = retention.cleanup_completed_artifacts(
        store, NOW, delete_uri=deleter(table), pace=100, clock=lambda: ticks[0]
    )
    assert deleted == int(retention.CLEANUP_TICK_SECONDS)  # rows started at 0..19 s
    assert retention.CLEANUP.after[1] == f'row-{deleted - 1:03}'
    assert len(table.live) == 50 - deleted


def test_rows_left_due_past_the_retry_bound_keep_the_scan_before_them(table, monkeypatch):
    monkeypatch.setattr(retention, 'CLEANUP_RETRY_MAX', 3)

    def changed(*_args, **_kwargs):
        raise retention.FailedPrecondition('changed')

    for n in range(5):
        stuck = table.add(f'a-stuck-{n}', NOW - timedelta(hours=2) + timedelta(seconds=n), uri=None)
        stuck.reference.update = changed
    table.add('b-good', NOW - timedelta(hours=1))
    overflow = retention.CLEANUP_ROWS.labels(outcome='overflow')._value.get()
    store = Store(table)
    assert retention.cleanup_completed_artifacts(store, NOW, delete_uri=deleter(table)) == 1
    assert retention.CLEANUP.retry == ['a-stuck-0', 'a-stuck-1', 'a-stuck-2']
    assert retention.CLEANUP_ROWS.labels(outcome='overflow')._value.get() == overflow + 2
    # The bound stays just before the first row the list could not take, so the next pass reads it again.
    assert retention.CLEANUP.after == (NOW - timedelta(hours=2) + timedelta(seconds=2), 'a-stuck-2')
    assert store.control[('control', retention.CLEANUP_CHECKPOINT)]['floor'] == retention.CLEANUP.after[0].timestamp()
    table.calls.clear()
    retention.CLEANUP.last_started = None
    retention.cleanup_completed_artifacts(store, NOW, delete_uri=deleter(table))
    assert table.calls[0]['after'] == (NOW - timedelta(hours=2) + timedelta(seconds=2), 'a-stuck-2')


class Wall:
    """The lease's wall clock, moved by hand."""

    def __init__(self):
        self.now = 1_800_000_000.0

    def __call__(self):
        return self.now


def lease(store, wall, holder):
    return LeaderLease(
        store, ARTIFACT_CLEANUP, ttl_seconds=retention.CLEANUP_LEASE_TTL_SECONDS, holder=holder, clock=wall
    )


def test_a_pass_without_the_cleanup_lease_reads_and_deletes_nothing(table):
    table.add('due', NOW - timedelta(hours=2))
    store, wall = Store(table), Wall()
    assert lease(store, wall, 'other').acquire()
    mine = lease(store, wall, 'mine')
    assert not mine.acquire()
    assert retention.cleanup_completed_artifacts(store, NOW, delete_uri=deleter(table), lease=mine) == 0
    assert table.calls == [] and 'due' in table.live


def test_the_lease_covers_every_delete_a_pass_starts():
    margin = retention.CLEANUP_LEASE_MARGIN_SECONDS
    # An object delete in flight, the row commit and one fallback row delete end inside the margin.
    assert margin >= retention.CLEANUP_OBJECT_TIMEOUT_SECONDS + 2 * retention.CLEANUP_COMMIT_TIMEOUT_SECONDS
    # A new holder can start only after the lease lapses, at least the margin after the old holder's last
    # object delete started; its first pass counts no more than that gap, so the two never exceed the pace.
    assert margin >= retention.CLEANUP_FIRST_WINDOW_SECONDS
    # The holder renews whenever less than half the TTL is left, so every pass has time to start rows.
    assert retention.CLEANUP_LEASE_TTL_SECONDS / 2 > margin


def test_a_pass_starts_no_delete_it_could_not_finish_inside_the_lease(table):
    table.add('due', NOW - timedelta(hours=2))
    store, wall = Store(table), Wall()
    mine = lease(store, wall, 'mine')
    assert mine.acquire()
    wall.now += retention.CLEANUP_LEASE_TTL_SECONDS - retention.CLEANUP_LEASE_MARGIN_SECONDS + 1
    assert retention.cleanup_completed_artifacts(store, NOW, delete_uri=deleter(table), lease=mine) == 0
    assert table.calls == [] and 'due' in table.live
    assert mine.acquire()  # renewed: the next tick's pass runs
    assert retention.cleanup_completed_artifacts(store, NOW, delete_uri=deleter(table), lease=mine) == 1


def test_a_stale_pass_publishes_neither_its_bound_nor_its_retry_list(table):
    for n in range(3):
        table.add(f'a-{n}', NOW - timedelta(hours=3) + timedelta(seconds=n))
    store, wall = Store(table), Wall()
    old, new = lease(store, wall, 'old'), lease(store, wall, 'new')
    assert old.acquire()
    assert retention.cleanup_completed_artifacts(store, NOW, delete_uri=deleter(table), lease=old) == 3
    published = dict(store.control[('control', retention.CLEANUP_CHECKPOINT)])

    for n in range(3):
        table.add(f'b-{n}', NOW - timedelta(hours=2) + timedelta(seconds=n))
    stalled = threading.Lock()
    clean = deleter(table)

    def stall(owner, uri):
        if uri.endswith('b-1#1'):
            raise RuntimeError('object delete unavailable')  # stays due: the stale pass lists it for retry
        with stalled:
            if not new.is_current_holder():
                wall.now += retention.CLEANUP_LEASE_TTL_SECONDS + 1  # the process stalls past its lease
                assert new.acquire()  # and another holder takes over
        return clean(owner, uri)

    retention.CLEANUP.last_started = None
    retention.cleanup_completed_artifacts(store, NOW, delete_uri=stall, lease=old)
    assert store.control[('control', retention.CLEANUP_CHECKPOINT)] == published
    assert not retention.CLEANUP.loaded and retention.CLEANUP.retry == []

    # The new holder resumes from the published checkpoint, not from the stale pass's memory.
    table.calls.clear()
    retention.CLEANUP.last_started = None
    retention.cleanup_completed_artifacts(store, NOW, delete_uri=deleter(table), lease=new)
    assert table.calls[0]['after'] is None
    assert table.calls[0]['floor'] == datetime.fromtimestamp(published['floor'], timezone.utc)


def test_a_process_that_leads_again_reloads_the_checkpoint_first(table):
    table.add('a', NOW - timedelta(hours=3))
    store, wall = Store(table), Wall()
    mine = lease(store, wall, 'mine')
    assert mine.acquire()
    assert retention.cleanup_completed_artifacts(store, NOW, delete_uri=deleter(table), lease=mine) == 1
    # Meanwhile another holder led and moved the checkpoint.
    wall.now += retention.CLEANUP_LEASE_TTL_SECONDS + 1
    assert lease(store, wall, 'other').acquire()
    moved = (NOW - timedelta(minutes=30)).timestamp()
    store.control[('control', retention.CLEANUP_CHECKPOINT)] = {'floor': moved, 'retry': [], 'updated_at': 0}
    wall.now += retention.CLEANUP_LEASE_TTL_SECONDS + 1
    assert mine.acquire()  # a new term, with a new token
    table.calls.clear()
    retention.CLEANUP.last_started = None
    retention.cleanup_completed_artifacts(store, NOW, delete_uri=deleter(table), lease=mine)
    assert table.calls[0] == {'after': None, 'floor': datetime.fromtimestamp(moved, timezone.utc), 'limit': 500}


def test_rows_a_busy_executor_reaches_after_the_start_deadline_are_read_again(table, monkeypatch):
    for n in range(4):
        table.add(f'row-{n}', NOW - timedelta(hours=3) + timedelta(seconds=n))
    ticks = [0.0]

    class Busy:
        def submit(self, fn, *args):
            ticks[0] += 6  # each row waits 6 s for a worker
            future = Future()
            future.set_result(fn(*args))
            return future

    monkeypatch.setattr(retention, 'storage_executor', Busy())
    store = Store(table)
    clock = lambda: ticks[0]
    # Start deadline 20 s: rows submitted at 0, 6 and 12 run; the row submitted at 18 reaches a worker at 24.
    assert retention.cleanup_completed_artifacts(store, NOW, delete_uri=deleter(table), clock=clock) == 3
    assert set(table.live) == {'row-3'} and retention.CLEANUP.retry == []
    assert retention.cleanup_completed_artifacts(store, NOW, delete_uri=deleter(table), clock=clock) == 1
    assert table.calls[-1]['after'][1] == 'row-2'


def test_legacy_switch_returns_to_one_hundred_rows_a_pass(table, monkeypatch):
    monkeypatch.setenv('OMI_GUARDED_SCAN_LEGACY', 'artifact_cleanup')
    for n in range(300):
        table.add(f'row-{n:03}', NOW - timedelta(hours=10) + timedelta(seconds=n))
    store = Store(table)
    retention.CLEANUP.floor = NOW - timedelta(hours=1)  # A drained scan's bound does not apply.
    retention.CLEANUP.loaded = True
    assert retention.cleanup_completed_artifacts(store, NOW, delete_uri=deleter(table), pace=400) == 100
    assert table.calls == [{'after': None, 'floor': None, 'limit': 100}]
    assert store.control == {}


def test_a_concurrent_pass_in_the_same_process_does_nothing(table):
    table.add('due', NOW - timedelta(hours=2))
    with retention.CLEANUP.lock:
        assert retention.cleanup_completed_artifacts(Store(table), NOW, delete_uri=deleter(table)) == 0
    assert table.calls == []


def test_an_owner_with_a_pending_late_privacy_sweep_keeps_the_45_day_receipt(table):
    """The late sweep erases the owner's Postgres copy only when it finds the receipt (SCA-8001)."""
    table.add(
        'swept', NOW - timedelta(hours=3), owner_id='swept-owner', owner_key=retention.privacy_owner_key('swept-owner')
    )
    table.add('other', NOW - timedelta(hours=2))
    table.late_owners = ['swept-owner']
    erased = []

    def delete(owner, uri):
        erased.append(owner)
        return True

    assert retention.cleanup_completed_artifacts(Store(table), NOW, delete_uri=delete) == 1
    assert sorted(erased) == sorted([OWNER, 'swept-owner'])  # both objects go
    assert set(table.kept) == {'swept'} and not table.live
    kept = table.kept['swept']
    assert kept['expires_at'] == NOW + retention.RECEIPT_RETENTION
    assert {'uri', 'cleanup_after', 'cleanup_hold'} <= set(kept)


def test_an_unreadable_or_oversized_sweep_queue_keeps_every_receipt(table, monkeypatch):
    table.add('a', NOW - timedelta(hours=3))

    def unreadable(_client, _limit):
        raise RuntimeError('queue unavailable')

    monkeypatch.setattr(retention.queries, 'late_sweep_owners', unreadable)
    assert retention.cleanup_completed_artifacts(Store(table), NOW, delete_uri=deleter(table)) == 0
    assert set(table.kept) == {'a'}

    table.add('b', NOW - timedelta(hours=2))
    monkeypatch.setattr(retention.queries, 'late_sweep_owners', lambda _c, limit: ['x'] * limit)  # more than the cap
    retention.CLEANUP.late_read_at = None
    assert retention.cleanup_completed_artifacts(Store(table), NOW, delete_uri=deleter(table)) == 0
    assert set(table.kept) == {'a', 'b'}


def test_the_sweep_queue_is_read_at_most_every_ten_minutes(table, monkeypatch):
    reads = []
    monkeypatch.setattr(retention.queries, 'late_sweep_owners', lambda _c, limit: reads.append(limit) or [])
    ticks = [0.0]
    store = Store(table)
    for _ in range(3):
        retention.cleanup_completed_artifacts(store, NOW, delete_uri=deleter(table), clock=lambda: ticks[0])
        ticks[0] += 20
    assert reads == [retention.CLEANUP_LATE_OWNERS_CAP + 1]
    ticks[0] += retention.CLEANUP_LATE_OWNERS_SECONDS
    retention.cleanup_completed_artifacts(store, NOW, delete_uri=deleter(table), clock=lambda: ticks[0])
    assert len(reads) == 2


@pytest.mark.parametrize('window', ['write_pending_until', 'late_erasure_pending_until'])
@pytest.mark.parametrize('sweep', [True, False])
def test_a_sweep_queued_after_the_owner_read_never_loses_its_receipt(table, window, sweep):
    """Sol's custody race: the owner read is warm and misses an owner whose sweep is queued after it. The receipt's
    window was still open at that read, so the miss decides nothing: the row and its object wait until the read in
    use started after the window closed. That read keeps the receipt for a queued sweep and lets it go otherwise. A
    receipt whose window closed before the warm read cannot be matched by any sweep the read missed, so it goes."""
    ticks = [0.0]
    store = Store(table)
    # Warm the owner read with an empty queue; nothing is due yet.
    assert retention.cleanup_completed_artifacts(store, NOW, delete_uri=deleter(table), clock=lambda: ticks[0]) == 0
    assert retention.CLEANUP.late_owners == frozenset()
    # An owner purge keeps a pending upload's receipt, due when its window closes; then the policy commit queues
    # a late sweep for that owner, which the warm read does not show.
    closes = NOW + timedelta(minutes=5)
    table.add('pending', closes, erasure_requested=True, **{window: closes})
    table.add('closed', NOW + timedelta(minutes=4), **{window: NOW - timedelta(minutes=2)})
    table.late_owners = [OWNER] if sweep else []
    ticks[0] += 360  # before the ten-minute refresh
    later = closes + timedelta(minutes=1)
    assert retention.cleanup_completed_artifacts(store, later, delete_uri=deleter(table), clock=lambda: ticks[0]) == 1
    assert retention.CLEANUP.late_owners == frozenset()  # still the warm read
    assert set(table.live) == {'pending'} and not table.kept
    assert table.waited == {'pending': later + retention.CLEANUP_LATE_OWNERS_WAIT}
    assert ('object', 'pending') not in table.events  # the object waits with its row

    # The recheck runs on the next owner read, which started after the window closed.
    recheck = table.waited['pending']
    ticks[0] += retention.CLEANUP_LATE_OWNERS_SECONDS
    deleted = retention.cleanup_completed_artifacts(store, recheck, delete_uri=deleter(table), clock=lambda: ticks[0])
    assert retention.CLEANUP.late_owners == frozenset(table.late_owners)
    assert ('object', 'pending') in table.events and not table.live
    if sweep:
        assert deleted == 0 and table.kept['pending']['expires_at'] == recheck + retention.RECEIPT_RETENTION
    else:
        assert deleted == 1 and not table.kept


def test_a_waiting_row_is_decided_by_the_read_in_use_at_its_recheck():
    """CLEANUP_LATE_OWNERS_WAIT: at the recheck the cached read is under ten minutes old, so it started more than a
    clock margin after the window closed."""
    end = NOW
    recheck = end + retention.CLEANUP_LATE_OWNERS_WAIT
    oldest_read = recheck - timedelta(seconds=retention.CLEANUP_LATE_OWNERS_SECONDS)
    as_of = oldest_read - retention.CLEANUP_LATE_OWNERS_SKEW
    assert as_of > end
    assert retention._receipt_needed(frozenset(), as_of, {'owner_id': OWNER, 'write_pending_until': end}) is False


@pytest.mark.parametrize(
    'values, needed',
    [
        ({}, False),  # no window: no late sweep can match
        ({'write_pending_until': None}, False),
        ({'write_pending_until': NOW - timedelta(minutes=2)}, False),
        ({'late_erasure_pending_until': NOW - timedelta(minutes=2)}, False),
        ({'write_pending_until': NOW - timedelta(seconds=30)}, None),  # inside the clock margin: wait
        ({'write_pending_until': NOW + timedelta(minutes=5)}, None),
        ({'write_pending_until': None, 'late_erasure_pending_until': NOW + timedelta(minutes=5)}, None),
        ({'write_pending_until': 'unparsed'}, True),
        ({'write_pending_until': (NOW - timedelta(minutes=2)).replace(tzinfo=None)}, True),
    ],
)
def test_only_a_read_after_the_window_closed_lets_a_receipt_go(values, needed):
    as_of = NOW - retention.CLEANUP_LATE_OWNERS_SKEW
    data = {'owner_id': OWNER, **values}
    assert retention._receipt_needed(frozenset(), as_of, data) is needed
    assert retention._receipt_needed(frozenset({OWNER}), as_of, data) is True  # a hit always keeps
    assert retention._receipt_needed(None, as_of, data) is True  # an unknown queue keeps every receipt
    assert retention._receipt_needed(frozenset(), None, data) is True


def test_cleanup_counts_its_reads_by_source(table):
    from prometheus_client import REGISTRY

    def reads(source):
        return REGISTRY.get_sample_value('omi_batch_pipeline_cleanup_reads_total', {'source': source}) or 0.0

    before = {source: reads(source) for source in ('rows', 'late_sweeps', 'checkpoint')}
    for n in range(3):
        table.add(f'r{n}', NOW - timedelta(hours=n + 1))
    table.late_owners = ['a', 'b']
    assert retention.cleanup_completed_artifacts(Store(table), NOW, delete_uri=deleter(table)) == 3
    assert reads('rows') - before['rows'] == 3  # one short page ends the scan
    table.late_owners = []
    retention.cleanup_completed_artifacts(Store(table), NOW, delete_uri=deleter(table))
    assert reads('rows') - before['rows'] == 3 + 1  # an empty page is billed one read
    assert reads('late_sweeps') - before['late_sweeps'] == 2
    assert reads('checkpoint') - before['checkpoint'] == 1  # the load; no lease guard, so no lease read


def _stuck(table, key, due):
    """A row cleanup leaves due as read: no uri, and the flag write loses its precondition."""

    def changed(*_args, **_kwargs):
        raise retention.FailedPrecondition('changed')

    row = table.add(key, due, uri=None)
    row.reference.update = changed
    return row


@pytest.mark.parametrize('uri', ['present', 'missing'])
def test_an_erasure_requested_receipt_stays_for_a_pending_late_sweep(table, uri):
    """Panel F1: an owner purge keeps a pending upload's receipt (erasure_requested); a queued late sweep needs it
    to erase the owner's Postgres copy, so cleanup keeps it as the 45-day receipt the sweep deletes."""
    other = 'other-owner'
    table.add('purged', NOW - timedelta(hours=3), erasure_requested=True, **({'uri': None} if uri == 'missing' else {}))
    table.add(
        'unswept',
        NOW - timedelta(hours=2),
        owner_id=other,
        owner_key=retention.privacy_owner_key(other),
        erasure_requested=True,
    )
    table.late_owners = [OWNER]
    erased = []

    def delete(owner, _uri):
        erased.append(owner)
        return False  # the purge already erased the objects

    assert retention.cleanup_completed_artifacts(Store(table), NOW, delete_uri=delete) == 1
    assert set(table.kept) == {'purged'} and not table.live  # the owner without a sweep loses the row
    assert sorted(erased) == sorted([OWNER, other] if uri == 'present' else [other])
    assert table.kept['purged']['expires_at'] == NOW + retention.RECEIPT_RETENTION


def test_a_full_retry_list_with_a_late_row_loses_no_receipt_across_a_reload(table, monkeypatch):
    """Panel F2: ids a pass takes from the retry list and does not reach go back, within the list's bound."""
    monkeypatch.setattr(retention, 'CLEANUP_RETRY_MAX', 3)
    _stuck(table, 'r0', NOW - timedelta(hours=3))
    table.add('r1', NOW - timedelta(hours=3) + timedelta(seconds=1))
    table.add('r2', NOW - timedelta(hours=3) + timedelta(seconds=2))
    state = retention.CLEANUP
    state.loaded, state.retry, state.floor = True, ['r0', 'r1', 'r2'], NOW - timedelta(hours=1)
    ticks = [0.0]

    class Busy:
        def submit(self, fn, *args):
            ticks[0] += 15  # r0 reaches a worker at 15 s, r1 at 30 s: after the 20 s start deadline
            future = Future()
            future.set_result(fn(*args))
            return future

    monkeypatch.setattr(retention, 'storage_executor', Busy())
    overflow = retention.CLEANUP_ROWS.labels(outcome='overflow')._value.get()
    store = Store(table)
    assert retention.cleanup_completed_artifacts(store, NOW, delete_uri=deleter(table), clock=lambda: ticks[0]) == 0
    assert len(state.retry) <= 3 and set(state.retry) == {'r0', 'r1', 'r2'}
    assert retention.CLEANUP_ROWS.labels(outcome='overflow')._value.get() == overflow
    state.loaded = False  # a new term reloads the checkpoint
    retention._load_checkpoint(store, state)
    assert set(state.retry) == {'r0', 'r1', 'r2'}


def test_rows_the_retry_list_cannot_take_move_the_bound_back_to_them():
    state = retention._CleanupState()
    state.after = (NOW, 'x')
    behind = SimpleNamespace(to_dict=lambda: {'cleanup_after': NOW - timedelta(hours=1)})
    retention._rewind_before(state, [behind])
    assert state.after is None and state.floor == NOW - timedelta(hours=1)
    head = retention._CleanupState()  # a scan at the head already reads them: no floor that would skip rows
    retention._rewind_before(head, [behind])
    assert head.after is None and head.floor is None


def test_a_slow_pass_never_enlarges_the_next(table, monkeypatch):
    """Panel F3: each pass counts at most one tick of pace, however long the previous one took."""
    budgets = []
    monkeypatch.setattr(retention.CLEANUP_SCAN, 'export', lambda result, **_: budgets.append(result.extra['budget']))
    ticks = [0.0]
    store = Store(table)
    retention.cleanup_completed_artifacts(store, NOW, delete_uri=deleter(table), pace=100, clock=lambda: ticks[0])
    ticks[0] += 50  # a slow pass, or a late tick
    retention.cleanup_completed_artifacts(store, NOW, delete_uri=deleter(table), pace=100, clock=lambda: ticks[0])
    assert budgets == [int(100 * retention.CLEANUP_TICK_SECONDS)] * 2


def test_the_pace_is_charged_for_every_row_started_not_the_resume_prefix(table, monkeypatch):
    """Panel F4: rows past an overflow row are cleaned too, so they count against the pass's budget."""
    monkeypatch.setattr(retention, 'CLEANUP_RETRY_MAX', 1)
    rows = [
        _stuck(table, 's0', NOW - timedelta(hours=4)),
        _stuck(table, 's1', NOW - timedelta(hours=3)),
        table.add('d2', NOW - timedelta(hours=2)),
        table.add('d3', NOW - timedelta(hours=1)),
    ]
    result = retention.ScanPass('artifact_cleanup')
    resume, started = retention._clean_rows(
        Store(table),
        rows,
        NOW,
        deleter(table),
        result,
        [],
        retention.CLEANUP,
        float('inf'),
        lambda: 0.0,
        lambda _uid: False,
    )
    assert (resume, started) == (1, 4)  # the bound stays before s1; four rows' cleanup started
    assert set(table.live) == {'s0', 's1'}


def test_a_legally_held_owner_keeps_its_rows_and_objects_and_counts_held(table):
    """SCA-8001: GCS answered Forbidden for a held account's objects (temporary hold), counted as failed deletes,
    and objects staged after the placement had no GCS hold. Cleanup now reads the holds and sends no delete."""
    held = 'held-owner'
    table.add('h1', NOW - timedelta(hours=3), owner_id=held, owner_key=retention.privacy_owner_key(held))
    table.add(
        'h2',
        NOW - timedelta(hours=2),
        owner_id=held,
        owner_key=retention.privacy_owner_key(held),
        erasure_requested=True,
    )
    table.add('free', NOW - timedelta(hours=1))
    table.legal_holds = [{'uid': held, 'active': True}, {'uid': OWNER, 'active': False}]  # a released hold is no hold
    erased = []

    def delete(owner, uri):
        erased.append(owner)
        return True

    before = {name: retention.CLEANUP_ROWS.labels(outcome=name)._value.get() for name in ('held', 'deleted')}
    failed = retention.CLEANUP_OBJECTS.labels(outcome='failed')._value.get()
    assert retention.cleanup_completed_artifacts(Store(table), NOW, delete_uri=delete) == 1
    assert erased == [OWNER]  # no object delete is sent for the held owner
    assert set(table.legal_held) == {'h1', 'h2'} and not table.live
    for changes in table.legal_held.values():
        assert changes['cleanup_after'] == NOW + retention.CLEANUP_LEGAL_HOLD_RECHECK
        assert changes['expires_at'] is retention.firestore.DELETE_FIELD  # the receipt outlives its TTL
    assert retention.CLEANUP_ROWS.labels(outcome='held')._value.get() - before['held'] == 2
    assert retention.CLEANUP_ROWS.labels(outcome='deleted')._value.get() - before['deleted'] == 1
    assert retention.CLEANUP_OBJECTS.labels(outcome='failed')._value.get() == failed


@pytest.mark.parametrize('holds', ['unreadable', 'over_cap'])
def test_a_pass_that_cannot_read_the_legal_holds_deletes_nothing(table, monkeypatch, holds):
    table.add('due', NOW - timedelta(hours=2))
    if holds == 'unreadable':

        def read(_limit):
            raise RuntimeError('holds unavailable')

    else:

        def read(limit):
            return [{'uid': f'u{n}', 'active': True} for n in range(limit)]

    monkeypatch.setattr(retention, '_read_legal_holds', read)
    assert retention.cleanup_completed_artifacts(Store(table), NOW, delete_uri=deleter(table)) == 0
    assert 'due' in table.live and table.events == []  # the page was read, nothing of it handed
    assert retention.CLEANUP.after is None  # the bound stays before it


def test_a_hold_placed_between_pages_stops_its_owners_deletes_from_the_next_page(table, monkeypatch):
    """Panel F1: the holds are read after each page is read and before any of its deletes start, not cached."""
    for n in range(1200):
        table.add(f'row-{n:05}', NOW - timedelta(days=30) + n * timedelta(seconds=1))
    reads = []

    def read(_limit):
        reads.append(1)
        return [] if len(reads) == 1 else [{'uid': OWNER, 'active': True}]  # placed after the first page

    monkeypatch.setattr(retention, '_read_legal_holds', read)
    # 100 rows a second over the first 20 s window: a budget of 2,000 rows, pages of 500.
    assert retention.cleanup_completed_artifacts(Store(table), NOW, delete_uri=deleter(table), pace=100) == 500
    assert len(reads) == 3  # one read per page with rows
    assert len(table.legal_held) == 700 and not table.live
    assert sum(1 for kind, _key in table.events if kind == 'object') == 500


def test_a_failed_hold_read_mid_pass_hands_no_row_of_that_page(table, monkeypatch):
    for n in range(700):
        table.add(f'row-{n:05}', NOW - timedelta(days=30) + n * timedelta(seconds=1))
    reads = []

    def read(_limit):
        reads.append(1)
        if len(reads) > 1:
            raise RuntimeError('holds unavailable')
        return []

    monkeypatch.setattr(retention, '_read_legal_holds', read)
    assert retention.cleanup_completed_artifacts(Store(table), NOW, delete_uri=deleter(table), pace=100) == 500
    assert len(table.live) == 200  # the second page waits; the next pass reads it again
    assert retention.CLEANUP.after[1] == 'row-00499'


def test_a_caller_without_a_legal_hold_reader_deletes_nothing(table, monkeypatch):
    """Only serving passes a reader (serving._read_legal_holds); any other caller fails closed."""
    table.add('due', NOW - timedelta(hours=2))
    monkeypatch.setattr(retention, '_read_legal_holds', DEFAULT_READ_LEGAL_HOLDS)
    assert retention.cleanup_completed_artifacts(Store(table), NOW, delete_uri=deleter(table)) == 0
    assert 'due' in table.live and table.events == []
    held = []
    reader = lambda limit: held.append(limit) or []
    assert (
        retention.cleanup_completed_artifacts(Store(table), NOW, delete_uri=deleter(table), read_legal_holds=reader)
        == 1
    )
    assert held == [retention.CLEANUP_LEGAL_HOLDS_CAP + 1]
