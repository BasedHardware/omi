"""Follow-up desync: per-process discovery offset, bounded backoff, kill switch, slots."""

import asyncio
import hashlib
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from config import reliability_experiments
from config.batch_pipeline import projection_followup_backoff_seconds, projection_followup_slots
from database.batch_pipeline_store import FirestoreStore, PROJECTION_FINISH_STATES, projection_page
from utils.batch_pipeline import projection_followup
from utils.batch_pipeline.projection_followup import BACKOFF_BASE_SECONDS, MAX_FOLLOWUPS, ProjectionFollowups

KNOB = 'BATCH_PIPELINE_PROJECTION_FOLLOWUP_BACKOFF_SECONDS'


class ResultQuery:
    """Keyset query fake with both cursor forms the real page uses."""

    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    def collection(self, _):
        return self

    def where(self, field, op, values):
        assert (field, op) == ('projection_state', 'in')
        self.states, self.after, self.inclusive = values, None, False
        return self

    def order_by(self, _):
        return self

    def start_after(self, cursor):
        self.after, self.inclusive = (cursor['committed_at'], cursor['__name__']), False
        return self

    def start_at(self, cursor):
        assert set(cursor) == {'committed_at'}
        self.after, self.inclusive = (cursor['committed_at'],), True
        return self

    def document(self, key):
        return key

    def limit(self, size):
        self.size = size
        return self

    def stream(self):
        def keep(entry):
            if self.after is None:
                return True
            return entry[:1] >= self.after if self.inclusive else entry > self.after

        rows = sorted(
            (row['committed_at'], key) for key, row in self.rows.items() if row['projection_state'] in self.states
        )
        page = [entry for entry in rows if keep(entry)][: self.size]
        self.calls.append((self.after, self.size))
        return [SimpleNamespace(id=key, to_dict=lambda key=key: dict(self.rows[key])) for _, key in page]


def runner(rows, monkeypatch, *, fraction=0.0, now=None):
    # Isolate the pre-existing follow-up offset/backoff switch from global striping.
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_STRIPING_ENABLED', 'off')
    query = ResultQuery(rows)
    store = Mock()
    store.projection_page.side_effect = lambda **kw: projection_page(query, 'batch_pipeline_dev', **kw)
    projector = Mock()
    projector.store.store = store
    monkeypatch.setattr(projection_followup, 'instance_fraction', lambda: fraction)
    projector.clock = (lambda: now) if now is not None else (lambda: 1e12)
    followups = ProjectionFollowups(projector)
    followups.discovery.states = PROJECTION_FINISH_STATES
    return followups, query


def backlog(count):
    return {f'r{i:03d}': {'projection_state': 'persisted', 'committed_at': 1000.0 + i} for i in range(count)}


def test_offset_starts_mid_backlog_and_one_cycle_still_visits_every_row(monkeypatch):
    rows = backlog(250)
    followups, query = runner(rows, monkeypatch, fraction=0.5, now=1250.0)
    pages = [followups.discovered() for _ in range(4)]
    # Seed: one 1-row head read, then the first page starts at 1000 + 0.5 * 250.
    assert query.calls[0] == (None, 1)
    assert pages[0][0] == 'r125' and pages[0][-1] == 'r224'
    assert pages[1] == [f'r{i:03d}' for i in range(225, 250)]  # end of the log: wrap
    assert pages[2][0] == 'r000'
    assert set().union(*pages) == set(rows)


@pytest.mark.parametrize('fraction', [0.0, 0.37, 0.999999])
def test_every_offset_covers_every_row_within_one_wrap(monkeypatch, fraction):
    rows = backlog(333)
    followups, _ = runner(rows, monkeypatch, fraction=fraction, now=1333.0)
    seen, wrapped = set(), 0
    for _ in range(20):
        page = followups.discovered()
        seen.update(page)
        wrapped += followups.discovery.after is None
        if wrapped >= 2:
            break
    assert seen == set(rows)


def test_seed_runs_once_and_fails_open(monkeypatch):
    rows = backlog(10)
    followups, query = runner(rows, monkeypatch, now=1010.0)
    followups.discovered()
    followups.discovered()
    assert [call for call in query.calls if call[1] == 1] == [(None, 1)]

    broken, _ = runner(rows, monkeypatch, now=1010.0)
    broken.projector.store.store.projection_page.side_effect = [RuntimeError('index'), (['r000'], None)]
    assert broken.discovered() == ['r000']  # head-first, as before
    assert broken.seeded


def test_empty_or_future_head_keeps_head_first(monkeypatch):
    followups, _ = runner({}, monkeypatch, now=1000.0)
    assert followups.discovered() == []
    assert followups.discovery.after is None


class Clock:
    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(projection_followup, '_monotonic', clock.monotonic)
    return clock


def test_backoff_is_bounded_doubles_and_clears_on_progress(monkeypatch, clock):
    monkeypatch.setenv(KNOB, '900')
    followups, _ = runner(backlog(1), monkeypatch)
    delays = []
    for _ in range(7):
        followups.note('r000', 'blocked')
        delays.append(followups.backoff['r000'][1])
    assert delays == [60.0, 120.0, 240.0, 480.0, 900.0, 900.0, 900.0]
    assert followups.backed_off('r000')
    clock.now += 899.9
    assert followups.backed_off('r000')
    clock.now += 0.2
    assert not followups.backed_off('r000')
    assert followups.discovered() == ['r000']
    followups.note('r000', 'completed')
    assert 'r000' not in followups.backoff


@pytest.mark.parametrize('outcome', ['blocked', 'retry', 'timeout', 'incomplete'])
def test_failed_outcomes_back_off_one_base_step(monkeypatch, clock, outcome):
    followups, _ = runner(backlog(2), monkeypatch)
    followups.note('r000', outcome)
    assert followups.discovered() == ['r001']
    clock.now += BACKOFF_BASE_SECONDS
    assert followups.discovered() == ['r000', 'r001']


def test_claimed_elsewhere_waits_one_step_without_escalating(monkeypatch, clock):
    followups, _ = runner(backlog(1), monkeypatch)
    for _ in range(5):
        followups.note('r000', 'claim_busy')
    assert followups.backoff['r000'][1] == BACKOFF_BASE_SECONDS


def test_backoff_memory_is_bounded(monkeypatch, clock):
    monkeypatch.setattr(projection_followup, 'MAX_BACKOFF_ROWS', 3)
    followups, _ = runner(backlog(1), monkeypatch)
    for i in range(10):
        followups.note(f's{i}', 'blocked')
    assert len(followups.backoff) <= 3


def test_kill_switch_restores_head_first_and_immediate_retry(monkeypatch, clock):
    monkeypatch.setenv(KNOB, '0')
    followups, query = runner(backlog(5), monkeypatch, now=1005.0)
    assert followups.discovered()[0] == 'r000'
    assert query.calls == [(None, 100)]  # no seed read
    followups.note('r000', 'blocked')
    assert followups.backoff == {}
    assert followups.discovered()[0] == 'r000'


@pytest.mark.asyncio
async def test_targeted_wake_bypasses_this_process_backoff(monkeypatch, clock):
    followups, _ = runner(backlog(1), monkeypatch)
    followups.note('r000', 'blocked')
    followups.run = AsyncMock(return_value=None)
    await followups.schedule(['r000'], discover=False)
    await asyncio.gather(*list(followups.tasks.values()))
    followups.run.assert_awaited_once_with('r000', source='targeted')


@pytest.mark.asyncio
async def test_run_records_the_outcome_and_timeout(monkeypatch, clock):
    followups, _ = runner(backlog(1), monkeypatch)
    followups._run = AsyncMock(return_value='claim_busy')
    await followups.run('r000')
    assert followups.backoff['r000'][1] == BACKOFF_BASE_SECONDS

    async def expired(_):
        raise TimeoutError  # what asyncio.timeout raises at the deadline; no real-clock budget

    followups._run = expired
    await followups.run('r001')
    assert 'r001' in followups.backoff


@pytest.mark.asyncio
async def test_claim_not_acquired_is_reported_as_claim_busy(monkeypatch):
    from contextlib import contextmanager

    @contextmanager
    def busy(namespace, key):
        yield False

    monkeypatch.setattr(projection_followup, 'projection_claim', busy)
    followups, _ = runner(backlog(1), monkeypatch)
    followups.projector.store.store.namespace = 'batch_pipeline_dev'
    assert await followups._run('r000') == 'claim_busy'


@pytest.mark.parametrize(
    ('raw', 'expected'), [(None, MAX_FOLLOWUPS), ('8', 8), ('16', 16), ('0', 4), ('17', 4), ('x', 4), (' ', 4)]
)
def test_slots_are_env_tunable_and_malformed_keeps_default(monkeypatch, raw, expected):
    if raw is None:
        monkeypatch.delenv('BATCH_PIPELINE_PROJECTION_FOLLOWUP_SLOTS', raising=False)
    else:
        monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_FOLLOWUP_SLOTS', raw)
    assert projection_followup_slots(4) == expected


@pytest.mark.asyncio
async def test_slots_bound_concurrent_followups(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_FOLLOWUP_SLOTS', '2')
    followups, _ = runner(backlog(1), monkeypatch)
    release = asyncio.Event()

    async def wait(_):
        await release.wait()

    followups.run = AsyncMock(side_effect=wait)
    followups.pending.extend(['a', 'b', 'c'])
    followups.launch()
    assert sorted(followups.tasks) == ['a', 'b']
    release.set()
    while followups.tasks:
        await asyncio.gather(*list(followups.tasks.values()))


@pytest.mark.parametrize(
    ('raw', 'expected'), [(None, 900.0), ('0', 0.0), ('120', 120.0), ('3600', 3600.0), ('-1', 900.0), ('nan', 900.0)]
)
def test_backoff_knob_parsing(monkeypatch, raw, expected):
    if raw is None:
        monkeypatch.delenv(KNOB, raising=False)
    else:
        monkeypatch.setenv(KNOB, raw)
    assert projection_followup_backoff_seconds() == expected


def test_seed_past_the_newest_row_wraps_to_the_head_in_the_same_pass(monkeypatch):
    rows = backlog(10)
    followups, _ = runner(rows, monkeypatch, fraction=0.5, now=1e12)  # projector clock ahead of commit stamps
    assert followups.discovered() == [f'r{i:03d}' for i in range(10)]


def test_seed_never_moves_a_cursor_discovery_already_holds(monkeypatch):
    rows = backlog(10)
    followups, query = runner(rows, monkeypatch, fraction=0.5, now=1010.0)
    followups.discovery.after = (1007.0, 'r007')
    assert followups.discovered() == ['r008', 'r009']
    assert [call for call in query.calls if call[1] == 1] == []


def test_arrivals_that_keep_every_page_full_cannot_starve_rows_older_than_the_seed(monkeypatch):
    rows = backlog(200)  # committed 1000..1199
    followups, _ = runner(rows, monkeypatch, fraction=0.5, now=1200.0)  # seed at 1100, high-water 1200
    seen = set()
    for n in range(12):
        seen.update(followups.discovered())
        # 150 new rows land after every page: the tail never runs short of a full page.
        for i in range(150):
            rows[f'n{n:02d}-{i:03d}'] = {'projection_state': 'persisted', 'committed_at': 1200.0 + n * 150 + i}
        if {f'r{i:03d}' for i in range(100)} <= seen:
            break
    assert {f'r{i:03d}' for i in range(100)} <= seen  # rows older than the seed were reached


def test_every_cycle_is_bounded_so_a_backed_off_row_is_revisited_under_a_full_tail(monkeypatch, clock):
    monkeypatch.setenv(KNOB, '900')  # never inherit a kill-switch environment
    rows = backlog(150)  # committed 1000..1149
    now = [1150.0]
    followups, _ = runner(rows, monkeypatch, fraction=0.0, now=None)
    followups.projector.clock = lambda: now[0]
    for _ in range(3):
        followups.note('r010', 'blocked')  # 240 s: still skipped on the first two head passes
    revisited, n = False, 0
    while n < 40 and not revisited:
        page = followups.discovered()
        clock.now += 30.0  # 30 s per pass: the backoff expires after ~8 passes
        revisited = 'r010' in page
        # 150 new rows per pass keep every page full forever.
        for i in range(150):
            rows[f'n{n:02d}-{i:03d}'] = {'projection_state': 'persisted', 'committed_at': now[0] + i * 0.01}
        now[0] += 10.0
        n += 1
    assert revisited


def test_a_pass_without_a_seed_mark_is_still_bounded(monkeypatch, clock):
    monkeypatch.setenv(KNOB, '900')
    rows = backlog(150)
    now = [1150.0]
    followups, _ = runner(rows, monkeypatch, fraction=0.0, now=None)
    followups.projector.clock = lambda: now[0]
    followups.discovery.after = (1005.0, 'r005')  # a held cursor: the seed is skipped, so no mark from seeding
    for _ in range(3):
        followups.note('r002', 'blocked')
    revisited = False
    for n in range(40):
        page = followups.discovered()
        clock.now += 30.0
        revisited = revisited or 'r002' in page
        for i in range(150):
            rows[f'n{n:02d}-{i:03d}'] = {'projection_state': 'persisted', 'committed_at': now[0] + i * 0.01}
        now[0] += 10.0
        if revisited:
            break
    assert revisited


def test_a_tie_group_at_the_mark_is_never_cut_mid_group(monkeypatch, clock):
    monkeypatch.setenv(KNOB, '900')
    rows = {f't{i:03d}': {'projection_state': 'persisted', 'committed_at': 2000.0} for i in range(250)}
    rows['old'] = {'projection_state': 'persisted', 'committed_at': 1999.0}  # seeds; the mark lands on the tie
    followups, _ = runner(rows, monkeypatch, fraction=0.0, now=2000.0)
    seen = set()
    for _ in range(6):
        seen.update(followups.discovered())
    assert seen == set(rows)


@pytest.mark.parametrize('seed', range(12))
def test_invariant_every_row_committed_by_a_pass_mark_is_offered_within_that_pass(monkeypatch, clock, seed):
    """Property: with a full tail, tie groups, backoff and overflow resets, each pass offers
    every row committed at or before its mark (backed-off rows count as offered: they were
    reached), and a backed-off row is offered again once its backoff expires."""
    import random

    rng = random.Random(seed)
    monkeypatch.setenv(KNOB, '900')
    now = [1000.0]
    rows = {}

    def commit(count, tie=False):
        stamp = now[0]
        for _ in range(count):
            key = f'k{len(rows):05d}'
            rows[key] = {'projection_state': 'persisted', 'committed_at': stamp if tie else stamp + rng.random()}
        now[0] += 1.0

    commit(rng.randrange(50, 400))
    commit(rng.randrange(100, 260), tie=True)  # a tie group larger than a page
    followups, _ = runner(rows, monkeypatch, fraction=rng.random(), now=None)
    followups.projector.clock = lambda: now[0]
    seeded_at = []
    real_seed = followups.seed_offset

    def spy():
        real_seed()
        seeded_at.append(followups.discovery.after)

    followups.seed_offset = spy
    blocked = {key for key in rows if rng.random() < 0.05}
    reached, retried = set(), set()
    owed, passes = None, 0
    for step in range(400):
        before_mark = followups.wrap_at
        page_from_head = followups.discovery.after is None
        page = followups.discovered()
        if followups.wrap_at != before_mark or (page_from_head and step):
            # A pass began on this page. The pass that just ended must have reached every row it owed.
            if owed is not None:
                owed &= set(rows) | reached  # rows completed by peers simply left
                assert owed <= reached, sorted(owed - reached)[:5]
                passes += 1
            mark = followups.wrap_at
            # A seeded first pass owes only rows from its seed onward; the next pass starts at the head.
            start = seeded_at[0] if step == 0 and seeded_at and seeded_at[0] else None
            owed = {
                k
                for k, r in rows.items()
                if mark is not None and r['committed_at'] <= mark and (start is None or (r['committed_at'], k) > start)
            }
            reached = set()
        reached.update(page)
        # Rows in backoff were reached too (filtered at the offer); count them.
        reached.update(k for k in followups.backoff if followups.backoff[k][0] > clock.now)
        for key in page:
            if key in blocked:
                if key in followups.backoff:
                    retried.add(key)
                followups.note(key, 'blocked')
            else:
                followups.note(key, 'completed')
                del rows[key]  # completion leaves persisted/ready
        clock.now += 20.0
        # A tail that keeps every page full: one page of arrivals per page read.
        commit(100, tie=rng.random() < 0.2)
        if rng.random() < 0.03:
            followups.discovery.after = None  # schedule() overflow restart: this pass is cut short
            owed = None  # its rows are owed by the next pass, which starts at the head
    assert passes >= 3, passes
    assert retried, 'a backed-off row was never offered again'


def test_pagination_kill_switch_keeps_the_legacy_head_first_path(monkeypatch, clock):
    monkeypatch.setenv(KNOB, '900')
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_PAGINATION_ENABLED', 'false')
    followups, query = runner(backlog(5), monkeypatch, fraction=0.5, now=1005.0)
    assert not followups.desync
    assert followups.discovered()[0] == 'r000'
    assert [call for call in query.calls if call[1] == 1] == []  # no seed read
    followups.note('r000', 'blocked')
    assert followups.backoff == {} and followups.discovered()[0] == 'r000'  # immediate retry, as before


def test_a_failing_projector_clock_still_bounds_the_pass(monkeypatch, clock):
    monkeypatch.setenv(KNOB, '900')
    rows = backlog(150)
    wall = [1150.0]
    followups, _ = runner(rows, monkeypatch, fraction=0.0, now=None)

    def broken():
        raise RuntimeError('clock')

    followups.projector.clock = broken
    monkeypatch.setattr(projection_followup, '_wall', lambda: wall[0])
    followups.discovery.after = (1005.0, 'r005')  # held cursor; no seed
    for _ in range(3):
        followups.note('r002', 'blocked')
    revisited = False
    for n in range(40):
        page = followups.discovered()
        clock.now += 30.0
        revisited = revisited or 'r002' in page
        for i in range(150):
            rows[f'n{n:02d}-{i:03d}'] = {'projection_state': 'persisted', 'committed_at': wall[0] + i * 0.01}
        wall[0] += 10.0
        if revisited:
            break
    assert revisited


@pytest.mark.parametrize('backoff', ['0', '900', 'junk', None])
@pytest.mark.parametrize('pagination', ['true', 'false'])
@pytest.mark.parametrize('page', ['true', 'false'])
def test_config_matrix_takes_the_bounded_path_or_exactly_the_legacy_path(monkeypatch, clock, backoff, pagination, page):
    if backoff is None:
        monkeypatch.delenv(KNOB, raising=False)
    else:
        monkeypatch.setenv(KNOB, backoff)
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_PAGINATION_ENABLED', pagination)
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_FOLLOWUP_PAGE_ENABLED', page)
    rows = backlog(250)
    followups, query = runner(rows, monkeypatch, fraction=0.5, now=1250.0)
    bounded = backoff != '0' and pagination == 'true'  # 'junk' and unset keep the 900 default
    assert followups.desync is bounded
    first = followups.discovered()
    followups.note(first[0], 'blocked')
    second = followups.discovered()
    seed_reads = [call for call in query.calls if call[1] == 1]
    if bounded:
        assert seed_reads == [(None, 1)] and first[0] == 'r125'  # seeded mid-backlog
        assert followups.wrap_at is not None and first[0] in followups.backoff
    else:
        # Legacy: head-first, no seed read, no backoff, no pass mark, immediate retry.
        assert seed_reads == [] and first[0] == 'r000'
        assert followups.backoff == {} and followups.wrap_at is None
        if pagination == 'false':
            assert second[0] == 'r000'  # every page is the head, as before


INTERVAL_KNOB = 'BATCH_PIPELINE_PROJECTION_FOLLOWUP_DISCOVERY_INTERVAL_SECONDS'


@pytest.mark.parametrize(
    ('raw', 'expected'),
    [(None, 0.0), ('0', 0.0), ('120', 120.0), ('900', 900.0), ('901', 0.0), ('-1', 0.0), ('x', 0.0), ('nan', 0.0)],
)
def test_discovery_interval_knob_parsing(monkeypatch, raw, expected):
    from config.batch_pipeline import projection_followup_discovery_interval_seconds

    if raw is None:
        monkeypatch.delenv(INTERVAL_KNOB, raising=False)
    else:
        monkeypatch.setenv(INTERVAL_KNOB, raw)
    assert projection_followup_discovery_interval_seconds() == expected


def pace_300(monkeypatch, how):
    """A follow-up read paced at 300 s: by the team's setting, or by rule batch_scan_pace (every account)."""
    if how == 'setting':
        monkeypatch.setenv(INTERVAL_KNOB, '300')
    else:
        monkeypatch.delenv(INTERVAL_KNOB, raising=False)
        key = reliability_experiments.BATCH_SCAN_PACE_FLAG_KEY
        monkeypatch.setattr(reliability_experiments, '_everyone', lambda name: name == key)


def _paced_runner(monkeypatch, clock_box):
    followups, _ = runner(backlog(5), monkeypatch)
    reads = []

    def candidates(hints=None):
        reads.append(clock_box[0])
        return []

    followups.candidates = candidates
    monkeypatch.setattr(projection_followup, '_monotonic', lambda: clock_box[0])
    return followups, reads


@pytest.mark.asyncio
async def test_discovery_interval_paces_only_the_periodic_sweep(monkeypatch):
    monkeypatch.setenv(INTERVAL_KNOB, '120')
    clock_box = [1000.0]
    followups, reads = _paced_runner(monkeypatch, clock_box)
    await followups.schedule()
    assert reads == [1000.0]
    clock_box[0] = 1100.0
    await followups.schedule()  # inside the interval: no discovery read
    assert reads == [1000.0]
    clock_box[0] = 1120.0
    await followups.schedule()
    assert reads == [1000.0, 1120.0]


def _owed_runner(monkeypatch, clock_box, discovered=()):
    """Paced runner whose discovery read returns ``discovered`` once, and whose attempts wait for a release."""
    followups, reads = _paced_runner(monkeypatch, clock_box)
    pages = [list(discovered)]

    def candidates(hints=None):
        reads.append(clock_box[0])
        return pages.pop(0) if pages else []

    followups.candidates = candidates
    started, release = [], asyncio.Event()

    async def run(segment, *, source='discovered'):
        started.append((segment, source))
        await release.wait()

    followups.run = run
    return followups, reads, started, release


@pytest.mark.asyncio
@pytest.mark.parametrize('how', ['setting', 'rule'])
async def test_the_read_is_paced_at_300_s_by_the_setting_or_by_the_rule(monkeypatch, how):
    pace_300(monkeypatch, how)
    clock_box = [1000.0]
    followups, reads = _paced_runner(monkeypatch, clock_box)
    await followups.schedule()
    clock_box[0] = 1299.0
    await followups.schedule()
    assert reads == [1000.0]
    clock_box[0] = 1300.0
    await followups.schedule()
    assert reads == [1000.0, 1300.0]


@pytest.mark.asyncio
async def test_the_per_account_rule_does_not_pace_the_read(monkeypatch):
    monkeypatch.delenv(INTERVAL_KNOB, raising=False)
    key = reliability_experiments.BATCH_FOLLOWUP_PUSH_FLAG_KEY
    monkeypatch.setattr(reliability_experiments, '_everyone', lambda name: name == key)
    monkeypatch.setattr(reliability_experiments, '_resolver', lambda name, uid: True)
    clock_box = [1000.0]
    followups, reads = _paced_runner(monkeypatch, clock_box)
    await followups.schedule()
    clock_box[0] = 1001.0
    await followups.schedule()
    assert reads == [1000.0, 1001.0]


@pytest.mark.asyncio
@pytest.mark.parametrize('how', ['setting', 'rule'])
async def test_a_paced_pass_launches_owed_rows_without_a_discovery_read(monkeypatch, how):
    pace_300(monkeypatch, how)
    clock_box = [1000.0]
    followups, reads, started, release = _owed_runner(monkeypatch, clock_box)
    await followups.schedule()
    assert reads == [1000.0]
    clock_box[0] = 1005.0
    await followups.schedule(tail=['owed-a', 'owed-b'])  # the walk just wrote these rows
    await asyncio.sleep(0)
    assert reads == [1000.0]  # inside the interval: still no read
    assert started == [('owed-a', 'owed'), ('owed-b', 'owed')] and followups.owed == {}
    release.set()
    await asyncio.gather(*list(followups.tasks.values()))


@pytest.mark.asyncio
async def test_without_pacing_owed_rows_still_join_behind_the_discovered_page(monkeypatch):
    monkeypatch.setenv(INTERVAL_KNOB, '0')
    clock_box = [1000.0]
    followups, reads, started, release = _owed_runner(monkeypatch, clock_box, discovered=['found'])
    await followups.schedule(tail=['owed-a'])
    await asyncio.sleep(0)
    assert reads == [1000.0]
    assert started == [('found', 'discovered'), ('owed-a', 'owed')]
    release.set()
    await asyncio.gather(*list(followups.tasks.values()))


@pytest.mark.asyncio
@pytest.mark.parametrize('how', ['setting', 'rule'])
async def test_queued_owed_rows_do_not_postpone_a_due_discovery_read(monkeypatch, how):
    pace_300(monkeypatch, how)
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_FOLLOWUP_SLOTS', '1')
    clock_box = [1000.0]
    followups, reads, started, release = _owed_runner(monkeypatch, clock_box)
    await followups.schedule()
    clock_box[0] = 1010.0
    await followups.schedule(tail=['owed-a', 'owed-b', 'owed-c'])  # one slot: two stay queued
    await asyncio.sleep(0)
    assert started == [('owed-a', 'owed')] and list(followups.pending) == ['owed-b', 'owed-c']
    clock_box[0] = 1200.0
    await followups.schedule()
    assert reads == [1000.0]  # not due yet, queue untouched
    clock_box[0] = 1300.0
    await followups.schedule()
    assert reads == [1000.0, 1300.0]  # due: the read runs although owed rows are still queued
    assert list(followups.pending) == ['owed-b', 'owed-c']
    release.set()
    for _ in range(4):
        await asyncio.gather(*list(followups.tasks.values()))
    assert [segment for segment, _ in started] == ['owed-a', 'owed-b', 'owed-c']


@pytest.mark.asyncio
async def test_queued_discovered_rows_still_postpone_the_next_read(monkeypatch):
    monkeypatch.setenv(INTERVAL_KNOB, '300')
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_FOLLOWUP_SLOTS', '1')
    clock_box = [1000.0]
    followups, reads, started, release = _owed_runner(monkeypatch, clock_box, discovered=['d1', 'd2', 'd3'])
    await followups.schedule()
    await asyncio.sleep(0)
    assert started == [('d1', 'discovered')] and list(followups.pending) == ['d2', 'd3']
    clock_box[0] = 1400.0
    await followups.schedule(tail=['owed-a'])
    assert reads == [1000.0]  # the earlier page is still queued: no new read, as before
    assert 'owed-a' in followups.owed
    release.set()
    for _ in range(4):
        await asyncio.gather(*list(followups.tasks.values()))


@pytest.mark.asyncio
async def test_discovery_interval_never_delays_targeted_wakes(monkeypatch):
    monkeypatch.setenv(INTERVAL_KNOB, '120')
    clock_box = [1000.0]
    followups, reads = _paced_runner(monkeypatch, clock_box)
    started = []

    async def run(segment, *, source):
        assert source == 'targeted'
        started.append(segment)

    followups.run = AsyncMock(side_effect=run)
    await followups.schedule()
    clock_box[0] = 1001.0
    await followups.schedule(['wake'], discover=False)
    await followups.schedule(['wake2'])
    await asyncio.gather(*list(followups.tasks.values()))
    assert started == ['wake', 'wake2']
    assert reads == [1000.0]


@pytest.mark.asyncio
async def test_discovery_interval_zero_keeps_every_pass(monkeypatch):
    monkeypatch.setenv(INTERVAL_KNOB, '0')
    clock_box = [1000.0]
    followups, reads = _paced_runner(monkeypatch, clock_box)
    for step in range(3):
        clock_box[0] = 1000.0 + step
        await followups.schedule()
    assert reads == [1000.0, 1001.0, 1002.0]


@pytest.mark.asyncio
async def test_targeted_wake_to_start_latency_is_observed_at_attempt_entry(monkeypatch):
    clock_box = [500.0]
    followups, _ = _paced_runner(monkeypatch, clock_box)
    observed = []
    monkeypatch.setattr(projection_followup.TARGETED_START_SECONDS, 'observe', observed.append)
    shared = asyncio.Semaphore(1)
    followups.projector.outbox_followup_slots = shared
    entered = []

    async def attempt(segment, *, track_backoff, source):
        assert source == 'targeted'
        entered.append(segment)

    followups.run_attempt = attempt
    await shared.acquire()  # the shared effect budget is busy
    await followups.schedule(['waits'], discover=False)
    for _ in range(3):
        await asyncio.sleep(0)
    assert observed == [] and entered == []  # launched, but still waiting for the shared slot
    clock_box[0] = 507.0
    shared.release()
    await asyncio.gather(*list(followups.tasks.values()))
    assert entered == ['waits']
    assert observed == [7.0]
    assert followups.wake_marks == {}


@pytest.mark.asyncio
async def test_targeted_wake_cancelled_before_entry_is_not_counted(monkeypatch):
    clock_box = [500.0]
    followups, _ = _paced_runner(monkeypatch, clock_box)
    observed = []
    monkeypatch.setattr(projection_followup.TARGETED_START_SECONDS, 'observe', observed.append)
    shared = asyncio.Semaphore(0)
    followups.projector.outbox_followup_slots = shared
    followups.run_attempt = AsyncMock()
    await followups.schedule(['gone'], discover=False)
    task = followups.tasks['gone']
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0)
    assert observed == []
    assert followups.wake_marks == {}


@pytest.mark.asyncio
async def test_duplicate_queue_entry_keeps_the_first_wake_until_attempt_entry(monkeypatch):
    clock_box = [500.0]
    followups, _ = _paced_runner(monkeypatch, clock_box)
    observed = []
    monkeypatch.setattr(projection_followup.TARGETED_START_SECONDS, 'observe', observed.append)
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_FOLLOWUP_SLOTS', '1')
    shared = asyncio.Semaphore(1)
    followups.projector.outbox_followup_slots = shared
    entered = []
    release_busy = asyncio.Event()

    async def attempt(segment, *, track_backoff, source):
        assert source == 'targeted'
        entered.append(segment)
        if segment == 'busy':
            await release_busy.wait()

    followups.run_attempt = attempt
    await followups.schedule(['busy'], discover=False)  # occupies the only local slot
    await asyncio.sleep(0)
    await followups.schedule(['dup'], discover=False)  # wake at t=500, queued in targeted_pending
    await followups.schedule(['dup'])  # the same segment again, via priority with discovery on
    assert entered == ['busy']  # 'busy' holds the local slot and the only shared permit
    hog = asyncio.ensure_future(shared.acquire())  # another shared-budget user queues first
    await asyncio.sleep(0)
    clock_box[0] = 504.0
    release_busy.set()
    await asyncio.wait_for(followups.tasks['busy'], 5)
    await asyncio.wait_for(hog, 5)  # the freed permit goes to the hog, so 'dup' must wait for it
    assert 'dup' in followups.tasks and 'dup' in followups.pending  # launched from targeted, still queued
    # A freed local slot lets the ordinary queue reach its duplicate copy of 'dup'
    # while the running copy still waits for the shared slot.
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_FOLLOWUP_SLOTS', '2')
    followups.launch()
    for _ in range(3):
        await asyncio.sleep(0)
    assert 'dup' in followups.tasks and 'dup' not in entered
    assert 'dup' in followups.wake_marks
    clock_box[0] = 509.0
    shared.release()
    await asyncio.wait_for(asyncio.gather(*list(followups.tasks.values())), 5)
    assert entered.count('dup') == 1
    # 'busy' started at once (0 s); 'dup' has one sample, from its first wake through the shared-slot wait.
    assert observed == [0.0, 9.0]
    assert followups.wake_marks == {}


class KeyedQuery(ResultQuery):
    """Also serves the key-ordered random-row read, and refuses it when ``broken``."""

    broken = False

    def where(self, field, op, values):
        self.by_key = None
        return super().where(field, op, values)

    def start_at(self, cursor):
        if set(cursor) != {'__name__'}:
            return super().start_at(cursor)
        self.by_key = cursor['__name__']
        return self

    def stream(self):
        if self.by_key is None:
            return super().stream()
        if self.broken:
            raise RuntimeError('index')
        keys = sorted(
            key for key, row in self.rows.items() if row['projection_state'] in self.states and key >= self.by_key
        )
        return [SimpleNamespace(id=key, to_dict=lambda key=key: dict(self.rows[key])) for key in keys[: self.size]]


def firestore_runner(rows, monkeypatch, *, now):
    followups, _ = runner(rows, monkeypatch, fraction=0.5, now=now)
    query = KeyedQuery(rows)
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    followups.discovery.store = FirestoreStore('batch_pipeline_dev', firestore_client=query)
    return followups, query


def test_short_lived_processes_reach_a_burst_day_as_often_as_a_quiet_one(monkeypatch):
    """Prod 2026-12-22: 256k open rows from one day, ~10k from the others, ~320 rows read per process life.
    Rows of the burst day got a twentieth of the attempts, so finished uploads there never closed."""
    day, rows, bursts = 86400.0, {}, set()
    for d in range(20):
        for i in range(2000 if d == 10 else 80):
            key = hashlib.sha256(f'{d}-{i}'.encode()).hexdigest()
            rows[key] = {'projection_state': 'persisted', 'committed_at': (d + i / 2000) * day}
            if d == 10:
                bursts.add(key)
    keys = iter(hashlib.sha256(f'process-{n}'.encode()).hexdigest() for n in range(1000))
    monkeypatch.setattr('database.batch_pipeline_projection_followup_clock.secrets.token_hex', lambda _: next(keys))
    seen = []
    for _ in range(200):
        followups, _ = firestore_runner(rows, monkeypatch, now=20 * day)
        seen.extend(followups.discovered())  # One page, then the process is replaced.
    burst = sum(key in bursts for key in seen) / len(bursts)
    quiet = sum(key not in bursts for key in seen) / (len(rows) - len(bursts))
    assert burst > quiet / 2, (burst, quiet)
    assert len(bursts & set(seen)) > 0.9 * len(bursts)


def test_no_row_past_the_random_key_keeps_the_time_offset(monkeypatch):
    followups, _ = firestore_runner(backlog(250), monkeypatch, now=1250.0)
    monkeypatch.setattr('database.batch_pipeline_projection_followup_clock.secrets.token_hex', lambda _: 'z' * 64)
    assert followups.discovered()[0] == 'r125'


def test_failed_random_row_read_starts_at_the_head(monkeypatch):
    followups, query = firestore_runner(backlog(10), monkeypatch, now=1010.0)
    query.broken = True
    assert followups.discovered()[0] == 'r000'
