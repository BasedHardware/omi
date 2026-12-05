"""The follow-up scan split by age: the leader's read of recently committed rows.

Rule ``batch_followup_recent_read`` is one switch for every account. Off, the scheduler makes no
extra read and awaits nothing new. On, only a process whose last periodic pass really held the
maintenance lease reads the rows committed 90 s to 15 minutes ago, offers each once, and starts them
behind every other queue it has.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from config import reliability_experiments
from config.policy import ProjectionPolicy
from tests.unit.test_batch_pipeline_followup_desync import runner
from tests.unit.test_batch_pipeline_scheduler import MemoryStore
from utils.batch_pipeline import projection_followup
from utils.batch_pipeline import projection_followup_recent as recent
from database.batch_pipeline_projection_claim import LEASE_SECONDS
from utils.batch_pipeline.projection_followup_recent import (
    CLAIM_BUSY_REOFFER_SECONDS,
    RECENT,
    RECENT_MAX_AGE_SECONDS,
    RECENT_MIN_AGE_SECONDS,
    RECENT_OFFERS_PER_ROW,
    RECENT_PAGE_ROWS,
    RECENT_PAGES_PER_PASS,
    RECENT_READ_SPACING_SECONDS,
    RecentLead,
)
from utils.batch_pipeline.serving import Serving

RULE = reliability_experiments.BATCH_FOLLOWUP_RECENT_READ_FLAG_KEY
NOW = 100_000.0


def rule(monkeypatch, on=True):
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    monkeypatch.setattr(reliability_experiments, '_everyone', lambda name: on and name == RULE)


def rows_aged(*ages, state='persisted'):
    """One row per age in seconds before NOW, named by its age so order in the log is oldest first."""
    return {f'age{int(age):05d}': {'projection_state': state, 'committed_at': NOW - age} for age in ages}


class Rig:
    """A scheduler over a fake result log, with its clocks, lead flag and attempts in the test's hands."""

    def __init__(self, monkeypatch, rows, *, leads=True, sync_owned=()):
        self.rows = rows
        self.now = [NOW]
        self.mono = [5_000.0]
        self.followups, self.query = runner(rows, monkeypatch, now=None)
        projector = self.followups.projector
        projector.clock = lambda: self.now[0]
        self.lead = RecentLead(monotonic=lambda: self.mono[0])
        self.lead.note(leads)
        read = self.followups.recent
        read.lead, read._monotonic = self.lead, lambda: self.mono[0]
        self.job_reads = []

        def ref(table, row):
            self.job_reads.append(row)
            policy = ProjectionPolicy(async_projection=row not in sync_owned).to_dict()
            return SimpleNamespace(
                get=lambda: SimpleNamespace(to_dict=lambda: {'policy_parts': {'projection': policy}})
            )

        projector.store.ref = ref
        # The old-row cursor reads nothing in these tests: every row here belongs to the recent read.
        self.followups.candidates = lambda hints=None: []
        monkeypatch.setattr(projection_followup, '_monotonic', lambda: self.mono[0])
        self.started, self.release = [], asyncio.Event()
        self.outcomes: dict[str, str] = {}

        async def run(segment, *, source='discovered'):
            self.started.append((segment, source))
            await self.release.wait()
            if source == RECENT:
                read.settle(segment, self.outcomes.get(segment, 'incomplete'))

        self.followups.run = run

    def tick(self, seconds=RECENT_READ_SPACING_SECONDS):
        self.now[0] += seconds
        self.mono[0] += seconds
        self.lead.note(self.lead._leads)

    async def pass_(self, *args, **kwargs):
        await self.followups.schedule(*args, **kwargs)
        for _ in range(5):  # started attempts run up to their gate
            await asyncio.sleep(0)

    def recent_started(self):
        return [row for row, source in self.started if source == RECENT]

    async def drain(self):
        """Let every started attempt end and every queued recent row start and end."""
        self.release.set()
        for _ in range(200):
            await asyncio.sleep(0)
            if not self.followups.tasks and not self.followups.recent_pending:
                break
        self.release = asyncio.Event()

    def pages_read(self):
        return [call for call in self.query.calls if call[1] == RECENT_PAGE_ROWS and call[0] is not None]


def counted(counter, *labels):
    return int(counter.labels(*labels)._value.get())


@pytest.mark.asyncio
async def test_off_no_process_reads_and_the_pass_is_what_it_was(monkeypatch):
    rule(monkeypatch, on=False)
    rig = Rig(monkeypatch, rows_aged(600, 300, 120))
    reads = counted(recent.READS, 'read')
    await rig.pass_()
    rig.tick()
    await rig.pass_()
    assert rig.query.calls == [] and rig.started == [] and rig.job_reads == []
    assert not rig.followups.recent_pending and counted(recent.READS, 'read') == reads


@pytest.mark.asyncio
async def test_on_a_process_that_does_not_lead_reads_nothing(monkeypatch):
    rule(monkeypatch)
    rig = Rig(monkeypatch, rows_aged(600, 300, 120), leads=False)
    followers = counted(recent.READS, 'follower')
    await rig.pass_()
    assert rig.query.calls == [] and rig.started == []
    assert counted(recent.READS, 'follower') == followers + 1


@pytest.mark.asyncio
async def test_the_leader_offers_each_row_of_the_window_once(monkeypatch):
    rule(monkeypatch)
    # 1000 s: older than the window. 30 s: younger than the 90 s the push path has.
    rig = Rig(monkeypatch, rows_aged(1000, 800, 400, 91, 30))
    offered = counted(recent.ROWS, 'offered')
    await rig.pass_()
    assert rig.pages_read() == [((NOW - RECENT_MAX_AGE_SECONDS,), RECENT_PAGE_ROWS)]
    await rig.drain()
    assert rig.recent_started() == ['age00800', 'age00400', 'age00091']
    assert counted(recent.ROWS, 'offered') == offered + 3
    # Every attempt answered incomplete: no later pass offers the rows again.
    known = counted(recent.ROWS, 'known')
    for _ in range(3):
        rig.tick()
        await rig.pass_()
        await rig.drain()
    assert rig.recent_started() == ['age00800', 'age00400', 'age00091']
    assert counted(recent.ROWS, 'known') >= known + 3
    assert sorted(rig.job_reads) == ['age00091', 'age00400', 'age00800']  # one policy read per row, ever


@pytest.mark.asyncio
async def test_a_row_is_offered_once_it_is_ninety_seconds_old(monkeypatch):
    rule(monkeypatch)
    rig = Rig(monkeypatch, rows_aged(60))
    await rig.pass_()
    await rig.drain()
    assert rig.recent_started() == []
    rig.tick(RECENT_MIN_AGE_SECONDS - 60)
    await rig.pass_()
    await rig.drain()
    assert rig.recent_started() == ['age00060']


@pytest.mark.asyncio
async def test_the_read_is_spaced_and_waits_for_its_own_queue(monkeypatch):
    rule(monkeypatch)
    rig = Rig(monkeypatch, rows_aged(*range(100, 100 + 12)))
    await rig.pass_()
    assert len(rig.pages_read()) == 1
    # Four slots: four attempts running, eight rows still queued. No read while they wait.
    assert len(rig.started) == 4 and len(rig.followups.recent_pending) == 8
    await rig.pass_()
    assert len(rig.pages_read()) == 1
    await rig.drain()
    # Queue empty, but the last read is under the spacing: still no read.
    rig.mono[0] += RECENT_READ_SPACING_SECONDS - 1
    rig.lead.note(True)
    await rig.pass_()
    assert len(rig.pages_read()) == 1
    rig.mono[0] += 1
    await rig.pass_()
    assert len(rig.pages_read()) == 2


@pytest.mark.asyncio
async def test_a_lap_longer_than_a_pass_resumes_and_then_starts_again(monkeypatch):
    rule(monkeypatch)
    count = RECENT_PAGE_ROWS * RECENT_PAGES_PER_PASS + 50
    ages = [100 + 2 * i for i in range(count)]  # 100 s .. about 600 s, all inside the window
    rig = Rig(monkeypatch, rows_aged(*ages))
    laps = counted(recent.READS, 'lap')
    await rig.pass_()
    assert len(rig.pages_read()) == RECENT_PAGES_PER_PASS
    assert rig.followups.recent.cursor is not None and counted(recent.READS, 'lap') == laps
    await rig.drain()
    assert len(rig.recent_started()) == RECENT_PAGE_ROWS * RECENT_PAGES_PER_PASS
    rig.tick()
    await rig.pass_()
    await rig.drain()
    # The second pass resumed at the cursor, read the last 50 rows and ended the lap.
    assert len(rig.pages_read()) == RECENT_PAGES_PER_PASS + 1
    assert rig.pages_read()[-1][0][0] > NOW - RECENT_MAX_AGE_SECONDS
    assert len(set(rig.recent_started())) == count and len(rig.recent_started()) == count
    assert rig.followups.recent.cursor is None and counted(recent.READS, 'lap') == laps + 1
    # The next lap starts at the old edge again and finds a row whose text was written late.
    rig.rows['late'] = {'projection_state': 'persisted', 'committed_at': rig.now[0] - 500}
    rig.tick()
    await rig.pass_()
    rig.tick()
    await rig.pass_()
    await rig.drain()
    assert rig.recent_started().count('late') == 1 and len(rig.recent_started()) == count + 1


@pytest.mark.asyncio
async def test_only_a_broken_attempt_is_offered_again_and_at_most_three_times(monkeypatch):
    rule(monkeypatch)
    rig = Rig(monkeypatch, rows_aged(500, 400, 200))
    rig.outcomes.update(age00500='retry', age00400='timeout', age00200='blocked')
    reoffered = counted(recent.ROWS, 'reoffered')
    for _ in range(RECENT_OFFERS_PER_ROW + 2):
        await rig.pass_()
        await rig.drain()
        rig.tick()
    started = rig.recent_started()
    assert started.count('age00500') == RECENT_OFFERS_PER_ROW and started.count('age00400') == RECENT_OFFERS_PER_ROW
    assert started.count('age00200') == 1
    assert counted(recent.ROWS, 'reoffered') == reoffered + 2 * (RECENT_OFFERS_PER_ROW - 1)


@pytest.mark.asyncio
async def test_a_row_another_process_holds_is_offered_again_once_a_dead_holders_claim_has_expired(monkeypatch):
    """A process killed inside an attempt leaves its claim behind for up to the lease. The read comes
    back half a lease later and again a whole lease after its first offer, and then stops."""
    rule(monkeypatch)
    rig = Rig(monkeypatch, rows_aged(100))
    rig.outcomes['age00100'] = 'claim_busy'
    offered_at = []
    for _ in range(int(2.5 * LEASE_SECONDS / RECENT_READ_SPACING_SECONDS)):
        before = len(rig.recent_started())
        await rig.pass_()
        await rig.drain()
        if len(rig.recent_started()) > before:
            offered_at.append(rig.mono[0])
        rig.tick()
    assert len(offered_at) == RECENT_OFFERS_PER_ROW
    assert offered_at[1] - offered_at[0] >= CLAIM_BUSY_REOFFER_SECONDS
    assert offered_at[2] - offered_at[0] >= LEASE_SECONDS  # past any claim that was held at the first offer
    assert offered_at[2] - offered_at[0] < LEASE_SECONDS + 3 * RECENT_READ_SPACING_SECONDS


@pytest.mark.asyncio
async def test_a_row_the_synchronous_sweep_owns_is_never_handed_over(monkeypatch):
    rule(monkeypatch)
    rig = Rig(monkeypatch, rows_aged(500, 400), sync_owned={'age00500'})
    skipped = counted(recent.ROWS, 'sync_owned')
    for _ in range(3):
        await rig.pass_()
        await rig.drain()
        rig.tick()
    assert rig.recent_started() == ['age00400']
    assert counted(recent.ROWS, 'sync_owned') == skipped + 1 and rig.job_reads.count('age00500') == 1


@pytest.mark.asyncio
async def test_a_new_leader_starts_from_the_old_edge_with_an_empty_memory(monkeypatch):
    rule(monkeypatch)
    rows = rows_aged(700, 300)
    first = Rig(monkeypatch, rows)
    await first.pass_()
    await first.drain()
    assert first.recent_started() == ['age00700', 'age00300']
    # The leader dies; another process takes the lease a minute later.
    second = Rig(monkeypatch, rows)
    second.now[0] = NOW + 60
    await second.pass_()
    await second.drain()
    assert second.pages_read() == [((NOW + 60 - RECENT_MAX_AGE_SECONDS,), RECENT_PAGE_ROWS)]
    assert second.recent_started() == ['age00700', 'age00300']  # offered twice: harmless


@pytest.mark.asyncio
async def test_a_process_that_loses_and_regains_the_lease_reads_the_window_again(monkeypatch):
    rule(monkeypatch)
    rig = Rig(monkeypatch, rows_aged(700, 300))
    await rig.pass_()
    await rig.drain()
    rig.lead.note(False)
    rig.mono[0] += RECENT_READ_SPACING_SECONDS
    await rig.pass_()
    assert rig.followups.recent.offered == {} and len(rig.pages_read()) == 1
    rig.lead.note(True)
    await rig.pass_()
    await rig.drain()
    assert rig.recent_started() == ['age00700', 'age00300'] * 2


@pytest.mark.asyncio
async def test_recent_rows_start_behind_wakes_and_owed_rows_and_ahead_of_discovered_ones(monkeypatch):
    rule(monkeypatch)
    rig = Rig(monkeypatch, rows_aged(500, 400, 300))
    await rig.pass_()  # three recent rows take three of the four slots
    assert rig.recent_started() == ['age00500', 'age00400', 'age00300']
    rig.rows.update(rows_aged(250, 240, 230, 220))
    rig.tick()
    # The old-row cursor's page of this pass, the rows a walk owes, and a new page of recent rows.
    rig.followups.candidates = lambda hints=None: ['old1', 'old2']
    await rig.pass_(tail=['owed1', 'owed2'])
    rig.followups.candidates = lambda hints=None: []
    started = [row for row, _ in rig.started]
    assert len(started) == 4 and 'age00250' not in started  # one slot was free
    await rig.pass_(['wake'], discover=False)
    await rig.drain()
    order = [row for row, _ in rig.started]
    sources = dict(rig.started)
    assert sources['wake'] == 'targeted' and sources['age00250'] == RECENT and sources['owed1'] == 'owed'
    recent_rows = [order.index(row) for row in ('age00250', 'age00240', 'age00230', 'age00220')]
    # The wake first. Discovered rows wait for every recent row. Owed rows sit behind the discovered
    # page in the ordinary queue, as they always have.
    assert order.index('wake') < min(recent_rows)
    assert max(recent_rows) < order.index('old2') < order.index('owed1')
    assert order.count('old1') == 1 and order.count('owed2') == 1


@pytest.mark.asyncio
async def test_an_owed_row_at_the_head_of_the_queue_starts_before_a_waiting_recent_row(monkeypatch):
    rule(monkeypatch)
    monkeypatch.setattr(projection_followup.push_pace, 'followup_interval_seconds', lambda: 300.0)
    rig = Rig(monkeypatch, rows_aged(500, 400, 300, 250, 240))
    await rig.pass_()  # the first pass reads the (empty) old-row page; four recent rows start
    assert len(rig.recent_started()) == 4 and list(rig.followups.recent_pending) == ['age00240']
    rig.tick()
    await rig.pass_(tail=['owed1'])  # a paced pass queues the owed row with no discovery read
    await rig.drain()
    order = [row for row, _ in rig.started]
    assert order.index('owed1') < order.index('age00240')


@pytest.mark.asyncio
async def test_the_read_runs_on_a_pass_whose_old_row_read_is_paced(monkeypatch):
    rule(monkeypatch)
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_FOLLOWUP_DISCOVERY_INTERVAL_SECONDS', '300')
    rig = Rig(monkeypatch, rows_aged(500))
    old_reads = []
    rig.followups.candidates = lambda hints=None: old_reads.append(rig.mono[0]) or []
    await rig.pass_()
    rig.rows.update(rows_aged(200))
    rig.tick()
    await rig.pass_()  # 10 s later: the old-row read is paced, the recent read is not
    await rig.drain()
    assert len(old_reads) == 1 and rig.recent_started() == ['age00500', 'age00200']


@pytest.mark.asyncio
async def test_a_failed_read_leaves_the_pass_as_it_was_and_the_rows_to_the_next_lap(monkeypatch):
    rule(monkeypatch)
    rig = Rig(monkeypatch, rows_aged(500, 400))
    good = rig.followups.projector.store.ref
    rig.followups.projector.store.ref = Mock(side_effect=TimeoutError('synthetic policy read failure'))
    errors = counted(recent.READS, 'error')
    await rig.pass_()
    assert rig.started == [] and counted(recent.READS, 'error') == errors + 1
    rig.followups.projector.store.ref = good
    rig.tick()
    await rig.pass_()
    await rig.drain()
    assert rig.recent_started() == ['age00500', 'age00400']


@pytest.mark.asyncio
async def test_close_drops_the_recent_queue(monkeypatch):
    rule(monkeypatch)
    rig = Rig(monkeypatch, rows_aged(*range(100, 110)))
    await rig.pass_()
    assert rig.followups.recent_pending
    rig.followups.close()
    assert not rig.followups.recent_pending
    await rig.drain()
    assert len(rig.started) == 4  # nothing started after close


def test_recent_is_a_source_of_both_by_source_series():
    assert RECENT in projection_followup.TEXT_TO_CLOSED_SOURCES
    labels = {sample.labels['source'] for sample in projection_followup.TEXT_TO_CLOSED_SECONDS.collect()[0].samples}
    assert RECENT in labels


@pytest.mark.asyncio
async def test_a_recent_attempt_is_counted_under_its_own_source(monkeypatch):
    rule(monkeypatch)
    rig = Rig(monkeypatch, rows_aged(500))
    del rig.followups.run  # the real attempt wrapper, with the row's own run stubbed below
    rig.followups._run = AsyncMock(return_value='incomplete')
    before = counted(projection_followup.OUTCOMES_BY_SOURCE, 'incomplete', RECENT)
    await rig.pass_()
    for _ in range(50):
        await asyncio.sleep(0)
        if not rig.followups.tasks:
            break
    assert counted(projection_followup.OUTCOMES_BY_SOURCE, 'incomplete', RECENT) == before + 1
    assert rig.followups.recent.broken == {}


# --- who runs it --------------------------------------------------------------------------------


def lease(holder=True):
    return SimpleNamespace(is_current_holder=lambda: holder, acquire=lambda: holder)


def test_only_a_really_held_lease_counts_as_leading(monkeypatch):
    monkeypatch.delenv('BATCH_PIPELINE_LEADER_LEASE_ENABLED', raising=False)
    assert recent.elected(lease(True)) is True
    assert recent.elected(lease(False)) is False
    assert recent.elected(None) is False  # no lease: every process would "lead"
    broken = SimpleNamespace(is_current_holder=Mock(side_effect=TimeoutError('synthetic lease failure')))
    assert recent.elected(broken) is False
    monkeypatch.setenv('BATCH_PIPELINE_LEADER_LEASE_ENABLED', 'false')
    assert recent.elected(lease(True)) is False  # leases off: is_current_holder answers True for everyone


def test_a_lead_goes_stale_without_a_new_pass():
    clock = [0.0]
    lead = RecentLead(monotonic=lambda: clock[0])
    assert lead.current() is False
    lead.note(True)
    assert lead.current() is True
    clock[0] = recent.LEAD_FRESH_SECONDS
    assert lead.current() is False
    lead.note(False)
    assert lead.current() is False


def test_the_serving_pass_notes_its_lead_on_periodic_passes_only(monkeypatch):
    monkeypatch.delenv('BATCH_PIPELINE_LEADER_LEASE_ENABLED', raising=False)
    projector = Mock()
    held = lease(True)
    service = Serving(MemoryStore(), projector=projector, leader=held, legacy_metrics_leader=held)
    assert projector.followup_recent_lead is service.recent_lead
    service.reconcile()  # an explicit pass: runs maintenance, says nothing about the lease
    assert service.recent_lead.current() is False
    service.reconcile(periodic=True, run_held_expiry=False)
    assert service.recent_lead.current() is True
    follower = lease(False)
    other = Serving(MemoryStore(), projector=Mock(), leader=follower, legacy_metrics_leader=follower)
    other.reconcile(periodic=True, run_held_expiry=False)
    assert other.recent_lead.current() is False
    # No lease at all: the pass leads its maintenance (fail open) but not the recent read.
    alone = Serving(MemoryStore(), projector=Mock())
    alone.reconcile(periodic=True)
    assert alone.recent_lead.current() is False


@pytest.mark.asyncio
@pytest.mark.parametrize(('on', 'leads', 'expected'), [(False, True, 0), (True, False, 0), (True, True, 1)])
async def test_the_leader_runs_the_scheduler_even_when_the_sweep_saw_no_async_row(monkeypatch, on, leads, expected):
    rule(monkeypatch, on=on)
    monkeypatch.delenv('BATCH_PIPELINE_LEADER_LEASE_ENABLED', raising=False)
    projector = Mock()
    projector.has_async_followups = False
    projector.owes_followups = projector.owes_drains = projector.owes_index = False
    projector.start_followups = AsyncMock()
    held = lease(leads)
    service = Serving(MemoryStore(), projector=projector, leader=held, legacy_metrics_leader=held)
    await service.reconcile_async(periodic=True, run_held_expiry=False)
    assert projector.start_followups.await_count == expected
