"""The first scan's reads of old stock can be paced; its read of the newest commits cannot.

Rule ``batch_scan_pace`` (one switch for every account, ``utils.batch_pipeline.push_pace``) spaces
the main cursor and the finish page of ``Projector.sweep``. These run the real sweep and discovery cursors on the
``ResultLog`` contract model and check, pass by pass, which pages were read and that a freshly
committed row is written by a paced pass exactly as by an unpaced one.
"""

from contextlib import contextmanager
import logging
from unittest.mock import Mock

import pytest

from config import reliability_experiments
from database.batch_pipeline_store import projection_page
from tests.unit.test_batch_pipeline_followup_desync import ResultQuery
from tests.unit.test_batch_pipeline_owner_chain_projection import ResultLog, projector_for
from tests.unit.test_batch_pipeline_sweep_owner_chain import Recording
from utils.batch_pipeline import commit_to_text, projection, projection_discovery, projection_followup, push_pace
from utils.batch_pipeline.metrics import PROJECTION_STOCK_PASSES
from utils.batch_pipeline.projection_discovery import ProjectionDiscovery

PACE = reliability_experiments.BATCH_SCAN_PACE_FLAG_KEY
WAKE = reliability_experiments.COMMIT_WAKE_FLAG_KEY
WINDOW = 'BATCH_PIPELINE_PROJECTION_RECENT_DISCOVERY_SECONDS'
NOW = 10_000.0


@pytest.fixture(autouse=True)
def settings(monkeypatch):
    @contextmanager
    def claim(namespace, key):
        yield True

    monkeypatch.setattr(projection, 'projection_claim', claim)
    monkeypatch.setattr(projection_followup, 'projection_claim', claim)
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    monkeypatch.setattr(reliability_experiments, '_resolver', None)
    monkeypatch.setattr(reliability_experiments, '_everyone', None)
    monkeypatch.setattr(reliability_experiments, '_everyone_payload', None)
    monkeypatch.setattr(push_pace, '_reported', [None])
    for name in (
        'BATCH_PIPELINE_PROJECTION_FOLLOWUP_DISCOVERY_INTERVAL_SECONDS',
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


def pace_on(monkeypatch, payload=None):
    """Rule batch_scan_pace on for every account, as the flag store answers it at 100 %, with its payload."""
    monkeypatch.setattr(reliability_experiments, '_everyone', lambda name: name == PACE)
    monkeypatch.setattr(reliability_experiments, '_everyone_payload', lambda name: payload if name == PACE else None)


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


def test_with_the_rule_off_every_pass_reads_all_three_pages(monkeypatch):
    rig = Rig(monkeypatch)
    paced, read = passes('paced'), passes('read')
    for _ in range(3):
        assert rig.sweep() == [NEWEST, MAIN, FINISH]
    # The counter only moves while the pace is set, so an unset fleet adds no series.
    assert (passes('paced'), passes('read')) == (paced, read)


def test_a_paced_pass_reads_only_the_newest_commits_until_the_interval_ends(monkeypatch):
    pace_on(monkeypatch)
    rig = Rig(monkeypatch)
    paced, read = passes('paced'), passes('read')
    assert rig.sweep() == [NEWEST, MAIN, FINISH]  # a new process reads the stock at once
    rig.clock += 60
    assert rig.sweep() == [NEWEST]
    rig.clock += 239
    assert rig.sweep() == [NEWEST]
    rig.clock += 1
    assert rig.sweep() == [NEWEST, MAIN, FINISH]
    rig.clock += 1
    assert rig.sweep() == [NEWEST]
    assert (passes('paced') - paced, passes('read') - read) == (3, 2)


def test_a_paced_pass_writes_a_freshly_committed_row_like_an_unpaced_one(monkeypatch):
    pace_on(monkeypatch)
    rig = Rig(monkeypatch)
    rig.sweep()
    rig.clock += 20
    rig.commit_new('fresh-a')
    rig.commit_new('fresh-b')
    assert rig.sweep() == [NEWEST]
    assert rig.state('fresh-a') != 'pending' and rig.state('fresh-b') != 'pending'


def test_the_main_cursor_keeps_its_place_across_paced_passes(monkeypatch):
    pace_on(monkeypatch)
    rig = Rig(monkeypatch)
    rig.sweep()
    place = rig.projector.assignment_discovery.after
    assert place is not None  # 150 old rows, 100 read: the cursor stands mid-log
    rig.clock += 60
    rig.sweep()
    assert rig.projector.assignment_discovery.after == place
    rig.clock += 300
    rig.sweep()
    assert rig.projector.assignment_discovery.after is None  # the next stock read took the last 50 and wrapped


def test_a_paced_pass_keeps_follow_ups_scheduled_as_the_last_stock_read_left_them(monkeypatch):
    pace_on(monkeypatch)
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
    pace_on(monkeypatch)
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
    # The failed newest read, then the whole page of an unpaced pass (its own newest read included).
    assert pages == [NEWEST, NEWEST, (('pending',), 99), FINISH]  # the fresh row took one slot
    assert rig.state('fresh') != 'pending'


def test_the_pace_is_ignored_where_the_newest_read_is_off(monkeypatch):
    pace_on(monkeypatch)
    monkeypatch.setenv(WINDOW, '0')
    rig = Rig(monkeypatch)
    rig.sweep()
    rig.clock += 60
    assert rig.sweep() == [MAIN, FINISH]


def test_the_pace_is_ignored_on_the_mixed_page(monkeypatch):
    pace_on(monkeypatch)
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


def test_the_pace_follows_its_own_rule_and_only_when_it_admits_everyone(monkeypatch):
    assert push_pace.stock_interval_seconds() == 0 and push_pace.followup_interval_seconds() == 0
    # The per-account rule, even for every account, paces nothing: the scans have their own switch.
    monkeypatch.setattr(reliability_experiments, '_everyone', lambda name: name == WAKE)
    monkeypatch.setattr(reliability_experiments, '_resolver', lambda name, uid: True)
    assert push_pace.stock_interval_seconds() == 0 and push_pace.followup_interval_seconds() == 0
    pace_on(monkeypatch)
    assert push_pace.stock_interval_seconds() == push_pace.SCAN_PACE_SECONDS == 300
    assert push_pace.followup_interval_seconds() == 300
    # A read that fails is off, like every other switch.
    monkeypatch.setattr(reliability_experiments, '_everyone', lambda name: 1 / 0)
    assert push_pace.stock_interval_seconds() == 0


def test_the_follow_up_setting_keeps_its_meaning_where_it_is_set(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_FOLLOWUP_DISCOVERY_INTERVAL_SECONDS', '60')
    assert push_pace.followup_interval_seconds() == 60 and push_pace.stock_interval_seconds() == 0
    pace_on(monkeypatch)
    assert push_pace.followup_interval_seconds() == 60 and push_pace.stock_interval_seconds() == 300


@pytest.mark.parametrize('explicit', ['0', '0.0', 'not-a-number', '901'])
def test_an_explicit_zero_for_the_follow_up_setting_wins_over_the_rule(monkeypatch, explicit):
    """The setting's own rollback ("set it to 0") must still read every pass with the rule on; a set value
    that does not parse reads as 0, as it always has."""
    pace_on(monkeypatch)
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_FOLLOWUP_DISCOVERY_INTERVAL_SECONDS', explicit)
    assert push_pace.followup_interval_seconds() == 0
    assert push_pace.stock_interval_seconds() == 300  # the sweep has no setting: the rule alone
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_FOLLOWUP_DISCOVERY_INTERVAL_SECONDS', ' ')
    assert push_pace.followup_interval_seconds() == 300  # blank is unset


def test_the_local_override_switches_the_pace_too(monkeypatch):
    monkeypatch.setenv(reliability_experiments.ENV, PACE)
    assert push_pace.stock_interval_seconds() == 300
    monkeypatch.setenv(reliability_experiments.ENV, WAKE)
    assert push_pace.stock_interval_seconds() == 0


# --- the interval on the rule's payload ---------------------------------------------------------


def interval(seconds):
    return '{"interval_seconds": %s}' % seconds


@pytest.mark.parametrize(
    'payload, seconds',
    [
        (None, 300),
        (interval(120), 120),
        (interval(10), 10),
        (interval(900), 900),
        (interval(120.5), 120.5),
        ('{"interval_seconds": 60, "note": "first step"}', 60),
        # Outside the bounds, or not a number at all: the default, never 0 and never longer.
        (interval(9.9), 300),
        (interval(901), 300),
        (interval(0), 300),
        (interval(-120), 300),
        (interval('"120"'), 300),
        (interval('true'), 300),
        (interval('null'), 300),
        (interval('NaN'), 300),
        (interval('Infinity'), 300),
        (interval('1e400'), 300),
        ('{}', 300),
        ('120', 300),
        ('[120]', 300),
        ('"120"', 300),
        ('not json', 300),
        ('{"interval": 120}', 300),
    ],
)
def test_the_rule_payload_carries_the_interval_within_its_bounds(monkeypatch, payload, seconds):
    assert (push_pace.SCAN_PACE_MIN_SECONDS, push_pace.SCAN_PACE_MAX_SECONDS) == (10, 900)
    pace_on(monkeypatch, payload)
    assert push_pace.stock_interval_seconds() == seconds
    assert push_pace.followup_interval_seconds() == seconds


@pytest.mark.parametrize(
    'payload',
    ['{"interval_seconds": ' + '9' * 400 + '}', '[' * 100_000, '{"interval_seconds": {"deep": [1, 2, 3]}}'],
    ids=['a number too large to compare', 'nested past the parser', 'an object for a number'],
)
def test_no_payload_text_can_raise_into_the_scan_that_asks(monkeypatch, payload):
    pace_on(monkeypatch, payload)
    assert push_pace.stock_interval_seconds() == 300 and push_pace.followup_interval_seconds() == 300


def test_a_payload_changes_nothing_while_the_rule_is_off(monkeypatch):
    monkeypatch.setattr(reliability_experiments, '_everyone', lambda name: False)
    monkeypatch.setattr(reliability_experiments, '_everyone_payload', lambda name: interval(120))
    assert push_pace.stock_interval_seconds() == 0 and push_pace.followup_interval_seconds() == 0


def test_the_follow_up_setting_still_wins_over_a_payload(monkeypatch):
    pace_on(monkeypatch, interval(120))
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_FOLLOWUP_DISCOVERY_INTERVAL_SECONDS', '60')
    assert push_pace.followup_interval_seconds() == 60 and push_pace.stock_interval_seconds() == 120
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_FOLLOWUP_DISCOVERY_INTERVAL_SECONDS', '0')
    assert push_pace.followup_interval_seconds() == 0 and push_pace.stock_interval_seconds() == 120


def test_a_payload_read_that_fails_keeps_the_default(monkeypatch):
    pace_on(monkeypatch)
    monkeypatch.setattr(reliability_experiments, '_everyone_payload', lambda name: 1 / 0)
    assert push_pace.stock_interval_seconds() == 300


def test_the_local_override_paces_at_the_default(monkeypatch):
    monkeypatch.setenv(reliability_experiments.ENV, PACE)
    assert push_pace.stock_interval_seconds() == 300
    # Also where a flag store with a payload is reachable: the override never takes it.
    monkeypatch.setattr(reliability_experiments, '_everyone_payload', lambda name: interval(120))
    assert push_pace.stock_interval_seconds() == 300
    monkeypatch.setenv(reliability_experiments.ENV, 'all')
    assert push_pace.stock_interval_seconds() == 300


def test_the_sweep_is_paced_at_the_payloads_interval(monkeypatch):
    pace_on(monkeypatch, interval(120))
    rig = Rig(monkeypatch)
    assert rig.sweep() == [NEWEST, MAIN, FINISH]
    rig.clock += 119
    assert rig.sweep() == [NEWEST]
    rig.clock += 1
    assert rig.sweep() == [NEWEST, MAIN, FINISH]
    # The rule is edited while the process runs: the next pass already follows it.
    pace_on(monkeypatch, interval(30))
    rig.clock += 29
    assert rig.sweep() == [NEWEST]
    rig.clock += 1
    assert rig.sweep() == [NEWEST, MAIN, FINISH]


def test_a_payload_is_reported_once_per_edit_and_never_echoed(monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger=push_pace.__name__)
    pace_on(monkeypatch, interval(120))
    for _ in range(3):
        push_pace.stock_interval_seconds()
    pace_on(monkeypatch, '{"interval_seconds": 5, "secret": "do-not-log"}')
    for _ in range(3):
        push_pace.stock_interval_seconds()
    pace_on(monkeypatch, interval(120.5))
    push_pace.stock_interval_seconds()
    # The payload is taken off the rule: the return to the default is reported like an edit.
    pace_on(monkeypatch)
    for _ in range(3):
        assert push_pace.stock_interval_seconds() == 300
    lines = [(record.levelno, record.getMessage()) for record in caplog.records]
    assert lines == [
        (logging.INFO, 'event=batch_scan_pace outcome=payload interval_seconds=120'),
        (logging.WARNING, 'event=batch_scan_pace outcome=payload_ignored interval_seconds=300'),
        (logging.INFO, 'event=batch_scan_pace outcome=payload interval_seconds=120.5'),
        (logging.INFO, 'event=batch_scan_pace outcome=default interval_seconds=300'),
    ]


def test_a_process_that_never_saw_a_payload_reports_nothing(monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger=push_pace.__name__)
    pace_on(monkeypatch)
    for _ in range(3):
        push_pace.stock_interval_seconds()
    assert caplog.records == []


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
        commit_to_text.observe({'committed_at': NOW - 1.0}, {}, 'owner', NOW)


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
    pace_on(monkeypatch)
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
    row = ({'committed_at': NOW - 1.0}, {}, 'owner', NOW)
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
