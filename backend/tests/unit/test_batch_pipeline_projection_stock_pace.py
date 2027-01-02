"""The first scan's reads of old stock are paced; its read of the newest commits is not.

``utils.batch_pipeline.push_pace`` spaces the main cursor and the finish page of ``Projector.sweep``. These run the real sweep and discovery cursors on the
``ResultLog`` contract model and check, pass by pass, which pages were read and that a freshly
committed row is written by a paced pass.
"""

from contextlib import contextmanager
from unittest.mock import Mock

import pytest

from database.batch_pipeline_store import projection_page
from tests.unit.test_batch_pipeline_followup_desync import ResultQuery
from tests.unit.test_batch_pipeline_owner_chain_projection import ResultLog, projector_for
from tests.unit.test_batch_pipeline_sweep_owner_chain import Recording
from utils.batch_pipeline import commit_to_text, projection, projection_discovery, projection_followup, push_pace
from utils.batch_pipeline.metrics import PROJECTION_STOCK_PASSES
from utils.batch_pipeline.projection_discovery import ProjectionDiscovery

FOLLOWUP_INTERVAL = 'BATCH_PIPELINE_PROJECTION_FOLLOWUP_DISCOVERY_INTERVAL_SECONDS'
WINDOW = 'BATCH_PIPELINE_PROJECTION_RECENT_DISCOVERY_SECONDS'
NOW = 10_000.0


@pytest.fixture(autouse=True)
def settings(monkeypatch):
    @contextmanager
    def claim(namespace, key):
        yield True

    monkeypatch.setattr(projection, 'projection_claim', claim)
    monkeypatch.setattr(projection_followup, 'projection_claim', claim)
    for name in (
        FOLLOWUP_INTERVAL,
        WINDOW,
        'BATCH_PIPELINE_SWEEP_OWNER_CHAIN_ENABLED',
        'BATCH_PIPELINE_PROJECTION_PENDING_PAGE_ENABLED',
        'BATCH_PIPELINE_OWNER_CHAIN_PROJECTION_ENABLED',
        'BATCH_PIPELINE_PROJECTION_PAGINATION_ENABLED',
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_STRIPING_ENABLED', 'off')
    monkeypatch.setenv('BATCH_PIPELINE_OWNER_DRAIN_ENABLED', 'false')
    monkeypatch.setattr(projection_discovery.time, 'time', lambda: NOW)


def passes(outcome):
    return int(PROJECTION_STOCK_PASSES.labels(outcome)._value.get())


class Rig:
    """A projector over old stock (outside the newest-commits window) with a settable clock."""

    def __init__(self, monkeypatch, *, old_pending=150, old_persisted=150):
        self.log = ResultLog()
        for n in range(old_pending):
            # Blocked for good: the owner's watermark names a head that is not in the log.
            self.log.commit('stuck', 'z', f'old-{n:03d}', ['z'])
        self.log.owners[projection.owner_key('stuck')] = {'projection_watermark': 'never'}
        for n in range(old_persisted):
            self.log.commit(f'done-owner-{n}', f'd{n}', f'done-{n:03d}', [f'done-{n:03d}'], state='persisted')
        self.log.clock = NOW - 30.0  # rows committed from here on fall inside the window
        self.recorder = Recording(self.log)
        self.projector = projector_for(self.log)
        self.projector.store = self.recorder
        for discovery in (
            self.projector.discovery,
            self.projector.assignment_discovery,
            self.projector.finish_discovery,
        ):
            discovery.store = self.recorder
            discovery.random = lambda: 0.0
        self.clock = 1_000.0
        self.projector.stock_pace.monotonic = lambda: self.clock

    def commit_new(self, name, owner=None):
        self.log.commit(owner or f'owner-{name}', f'c-{name}', name, [name])

    def sweep(self):
        """One pass; returns the (states, limit) of each page query it made."""
        before = len(self.recorder.calls)
        self.projector.sweep()
        return [
            (dict(call[2]).get('states'), dict(call[2]).get('limit'))
            for call in self.recorder.calls[before:]
            if call[0] == 'projection_page'
        ]

    def state(self, name):
        return self.log.results[name]['projection_state']


NEWEST = (('pending',), 50)
MAIN = (('pending',), 100)
FINISH = (('persisted', 'ready'), 100)


def test_a_paced_pass_reads_only_the_newest_commits_until_the_interval_ends(monkeypatch):
    rig = Rig(monkeypatch)
    paced, read = passes('paced'), passes('read')
    assert rig.sweep() == [NEWEST, MAIN, FINISH]  # a new process reads the stock at once
    rig.clock += 60
    assert rig.sweep() == [NEWEST]
    rig.clock += 839
    assert rig.sweep() == [NEWEST]
    rig.clock += 1
    assert rig.sweep() == [NEWEST, MAIN, FINISH]
    rig.clock += 1
    assert rig.sweep() == [NEWEST]
    assert (passes('paced') - paced, passes('read') - read) == (3, 2)


def test_a_paced_pass_writes_a_freshly_committed_row(monkeypatch):
    rig = Rig(monkeypatch)
    rig.sweep()
    rig.clock += 20
    rig.commit_new('fresh-a')
    rig.commit_new('fresh-b')
    assert rig.sweep() == [NEWEST]
    assert rig.state('fresh-a') != 'pending' and rig.state('fresh-b') != 'pending'


def test_the_main_cursor_keeps_its_place_across_paced_passes(monkeypatch):
    rig = Rig(monkeypatch)
    rig.sweep()
    place = rig.projector.assignment_discovery.after
    assert place is not None  # 150 old rows, 100 read: the cursor stands mid-log
    rig.clock += 60
    rig.sweep()
    assert rig.projector.assignment_discovery.after == place
    rig.clock += 900
    rig.sweep()
    assert rig.projector.assignment_discovery.after is None  # the next stock read took the last 50 and wrapped


def test_a_paced_pass_keeps_follow_ups_scheduled_as_the_last_stock_read_left_them(monkeypatch):
    rig = Rig(monkeypatch, old_pending=0)
    rig.sweep()
    assert rig.projector.has_async_followups  # the finish page saw async receipts
    rig.clock += 60
    assert rig.sweep() == [NEWEST]
    assert rig.projector.has_async_followups
    quiet = Rig(monkeypatch, old_pending=0, old_persisted=0)
    quiet.sweep()
    quiet.clock += 60
    quiet.sweep()
    assert not quiet.projector.has_async_followups


def test_a_failed_newest_read_makes_the_paced_pass_read_a_whole_page(monkeypatch):
    rig = Rig(monkeypatch)
    rig.sweep()
    rig.clock += 60
    rig.commit_new('fresh')
    real = rig.log.projection_page
    failed = []

    def flaky(*args, **kwargs):
        if kwargs.get('limit') == 50 and not failed:
            failed.append(kwargs)
            raise RuntimeError('query unavailable')
        return real(*args, **kwargs)

    monkeypatch.setattr(rig.log, 'projection_page', flaky)
    monkeypatch.setattr(projection_discovery, 'record_fallback', lambda **labels: None)
    pages = rig.sweep()
    # The failed newest read, then the whole page of a stock pass (its own newest read included).
    assert pages == [NEWEST, NEWEST, (('pending',), 99), FINISH]  # the fresh row took one slot
    assert rig.state('fresh') != 'pending'


def test_the_pace_is_ignored_where_the_newest_read_is_off(monkeypatch):
    monkeypatch.setenv(WINDOW, '0')
    rig = Rig(monkeypatch)
    rig.sweep()
    rig.clock += 60
    assert rig.sweep() == [MAIN, FINISH]


def test_the_pace_is_ignored_on_the_mixed_page(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_PENDING_PAGE_ENABLED', 'false')
    rig = Rig(monkeypatch)
    first = rig.sweep()
    rig.clock += 60
    assert rig.sweep() == first and len(first) == 1  # one mixed page, every pass


# --- the newest-only read of the cursor ---------------------------------------------------------


def scanner(monkeypatch, *, window='900', recent=True, old=400, new=6):
    monkeypatch.setenv(WINDOW, window)
    rows = {f'old{i:03d}': {'committed_at': 100.0 + i, 'projection_state': 'pending'} for i in range(old)}
    rows.update(
        {f'new{i:03d}': {'committed_at': NOW - 60.0 + i / 4, 'projection_state': 'pending'} for i in range(new)}
    )
    query = ResultQuery(rows)
    store = Mock()
    store.projection_page.side_effect = lambda **kw: projection_page(query, 'synthetic', **kw)
    scan = ProjectionDiscovery(store, states=('pending',), recent=recent)
    scan.random = lambda: 0.0
    return scan


def test_newest_returns_only_new_commits_and_offers_each_once(monkeypatch):
    scan = scanner(monkeypatch)
    assert scan.newest(100) == [f'new{i:03d}' for i in range(6)]
    assert scan.after is None and scan.seeded is False  # the main cursor was not touched
    assert scan.newest(100) == []
    # The next whole page does not repeat them and walks the backlog from its head.
    page = scan.next(100)
    assert page[0] == 'old000' and not [name for name in page if name.startswith('new')]


@pytest.mark.parametrize(
    'window, recent, pagination',
    [('0', True, None), ('900', False, None), ('900', True, 'false')],
)
def test_newest_is_none_where_the_newest_read_is_off(monkeypatch, window, recent, pagination):
    if pagination is not None:
        monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_PAGINATION_ENABLED', pagination)
    scan = scanner(monkeypatch, window=window, recent=recent)
    assert scan.newest(100) is None
    assert scan.store.projection_page.call_count == 0


def test_newest_is_none_for_a_page_too_small_to_hold_a_newest_read(monkeypatch):
    # A paced pass must fall back to a whole page then, never read nothing.
    scan = scanner(monkeypatch)
    assert scan.newest(1) is None and scan.store.projection_page.call_count == 0
    assert scan.newest(2) is not None


def test_newest_is_none_when_its_query_fails_and_recovers_on_the_next_pass(monkeypatch):
    scan = scanner(monkeypatch)
    real = scan.store.projection_page.side_effect
    scan.store.projection_page.side_effect = RuntimeError('query unavailable')
    monkeypatch.setattr(projection_discovery, 'record_fallback', lambda **labels: None)
    assert scan.newest(100) is None and scan.offered == {}
    scan.store.projection_page.side_effect = real
    assert len(scan.newest(100)) == 6


def test_both_scans_are_paced_at_900_s():
    assert push_pace.stock_interval_seconds() == push_pace.followup_interval_seconds() == 900


@pytest.mark.parametrize(
    'value, seconds',
    [('60', 60), ('0', 0), ('0.0', 0), ('not-a-number', 0), ('901', 0), (' ', 900)],
)
def test_the_follow_up_setting_wins_where_it_is_set(monkeypatch, value, seconds):
    """An explicit 0 still reads every pass; a set value that does not parse reads as 0, as it always
    has; blank is unset. The sweep has no setting."""
    monkeypatch.setenv(FOLLOWUP_INTERVAL, value)
    assert push_pace.followup_interval_seconds() == seconds
    assert push_pace.stock_interval_seconds() == 900


# --- which read found a row the sweep wrote -----------------------------------------------------


def sweep_writes():
    return {
        (read, step): int(commit_to_text.SWEEP_WRITES.labels(read, step)._value.get())
        for read in commit_to_text.READS
        for step in commit_to_text.STEPS
    }


def written_since(before):
    return {key: value - before[key] for key, value in sweep_writes().items() if value != before[key]}


class Written(list):
    """The contract model's list of persisted rows, observing each write where the projector does."""

    def append(self, segment):
        super().append(segment)
        commit_to_text.observe({'committed_at': NOW - 1.0}, {}, NOW)


def test_the_sweep_names_the_read_that_found_each_row_it_writes(monkeypatch):
    rig = Rig(monkeypatch, old_pending=0, old_persisted=0)
    rig.log.persist_order = Written()
    rig.log.clock = 100.0  # old stock: outside the newest-commits window, so only the main cursor reads it
    rig.commit_new('old-a')
    rig.commit_new('old-b')
    rig.log.clock = NOW - 30.0
    rig.commit_new('fresh-a')
    before = sweep_writes()
    rig.sweep()
    assert rig.log.persist_order == ['fresh-a', 'old-a', 'old-b']
    assert written_since(before) == {('newest', 'page'): 1, ('main', 'page'): 2}


def test_rows_the_sweep_writes_walking_an_owners_chain_keep_the_read_and_are_marked_chain(monkeypatch):
    rig = Rig(monkeypatch, old_pending=0, old_persisted=0)
    rig.log.persist_order = Written()
    rig.log.clock = 100.0
    old = [f'old-{n}' for n in range(3)]
    for name in old:
        rig.log.commit('old-owner', 'old-content', name, old)
    rig.log.clock = NOW - 30.0
    new = [f'new-{n}' for n in range(3)]
    for name in new:
        rig.log.commit('new-owner', 'new-content', name, new)
    before = sweep_writes()
    rig.sweep()
    assert sorted(rig.log.persist_order) == sorted(old + new)
    # One page row per owner; the walk wrote the other two of each, found through the same read.
    assert written_since(before) == {
        ('newest', 'page'): 1,
        ('newest', 'chain'): 2,
        ('main', 'page'): 1,
        ('main', 'chain'): 2,
    }


def test_a_paced_pass_writes_only_rows_the_newest_read_found(monkeypatch):
    rig = Rig(monkeypatch, old_pending=0, old_persisted=0)
    rig.log.persist_order = Written()
    rig.sweep()
    rig.clock += 60
    rig.commit_new('fresh')
    before = sweep_writes()
    assert rig.sweep() == [NEWEST]
    assert written_since(before) == {('newest', 'page'): 1}


def test_a_page_read_without_pagination_forgets_the_last_newest_rows(monkeypatch):
    """A flip of the pagination setting between passes must not leave rows labelled ``newest``."""
    scan = scanner(monkeypatch)
    page = scan.next(100)
    assert scan.newest_rows == frozenset(name for name in page if name.startswith('new')) != frozenset()
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_PAGINATION_ENABLED', 'false')
    head = scan.next(100)
    # The unpaginated read is the head of the log every time: none of its rows came from a newest read.
    assert head[0] == 'old000' and scan.newest_rows == frozenset()


def test_a_write_is_counted_only_inside_a_sweep_and_the_label_ends_with_it():
    before = sweep_writes()
    row = ({'committed_at': NOW - 1.0}, {}, NOW)
    commit_to_text.found_by('main')  # outside any walk: nothing is on path sweep
    commit_to_text.observe(*row)
    with commit_to_text.walk_origin('drain'):
        commit_to_text.found_by('main')
        commit_to_text.observe(*row)
    with commit_to_text.walk_origin('sweep'):
        commit_to_text.observe(*row)  # a sweep that named no read yet
        commit_to_text.found_by('finish')
        commit_to_text.observe(*row)
        commit_to_text.found_by(step='chain')
        commit_to_text.observe(*row)
        commit_to_text.found_by('no-such-read')
        commit_to_text.observe(*row)
    with commit_to_text.walk_origin('sweep'):
        commit_to_text.observe(*row)  # the last sweep's label did not carry over
    assert written_since(before) == {('finish', 'page'): 1, ('finish', 'chain'): 1}
    assert commit_to_text.SWEEP_WRITES._labelnames == ('read', 'step')
    assert commit_to_text.SWEEP_WRITES._name == 'omi_batch_pipeline_sweep_writes'
