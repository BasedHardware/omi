"""The follow-up scan split by age: the leader's read of recently committed rows.

Rule ``batch_followup_recent_read`` is one switch for every account. Off, the scheduler makes no
extra read and awaits nothing new. On, only a process whose last periodic pass really held the
maintenance lease, and still holds it, reads the rows committed 90 s to 15 minutes ago on its periodic
pass, offers each once, and starts them ahead of the rows the old-row cursor found, unless a row a
wake, a walk or a retry named is queued.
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
        self.row_reads = []

        def ref(table, row):
            if table == 'results':
                self.row_reads.append(row)
                return SimpleNamespace(get=lambda: SimpleNamespace(to_dict=lambda: dict(self.rows[row])))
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
            # As the real attempt wrapper does: every attempt's end reaches the read, whatever queue ran it.
            read.settle(segment, self.outcomes.get(segment, 'incomplete'))

        self.followups.run = run

    def tick(self, seconds=RECENT_READ_SPACING_SECONDS):
        self.now[0] += seconds
        self.mono[0] += seconds
        self.lead.note(self.lead._leads)

    async def pass_(self, *args, **kwargs):
        """A periodic serving pass unless the test says otherwise (``recent=False``: any other caller)."""
        kwargs.setdefault('recent', True)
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
async def test_only_a_broken_attempt_is_offered_again_and_only_up_to_the_offer_limit(monkeypatch):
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
    back half a lease later, again a whole lease after its first offer, once more as a spare, and then stops."""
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
    assert RECENT_OFFERS_PER_ROW == 4  # the offer past the lease, and one spare behind it


@pytest.mark.asyncio
async def test_a_row_another_queue_ran_is_offered_again_when_that_attempt_met_a_claim(monkeypatch):
    """Found by the whole-chain study (leader killed inside an attempt, pushes on): the read met the row
    while a pushed attempt of this process held it, that attempt met the dead process's claim, and the
    read, which had marked the row offered, never came back. The attempt wrapper is the real one."""
    rule(monkeypatch)
    rig = Rig(monkeypatch, rows_aged(100))
    del rig.followups.run  # the real attempt wrapper, with the row's own run stubbed below
    gate, ended = asyncio.Event(), ['claim_busy', 'incomplete']

    async def attempt(segment):
        await gate.wait()
        return ended.pop(0)

    rig.followups._run = attempt
    by_source = lambda outcome, source: counted(projection_followup.OUTCOMES_BY_SOURCE, outcome, source)
    busy, closed = by_source('claim_busy', 'targeted'), by_source('incomplete', RECENT)
    queued = counted(recent.ROWS, 'queued')
    await rig.pass_(['age00100'], discover=False, recent=False)  # a push names the row; its attempt starts
    await rig.pass_()  # the read meets the row while that attempt holds it
    assert counted(recent.ROWS, 'queued') == queued + 1 and not rig.followups.recent_pending
    gate.set()
    for _ in range(int(CLAIM_BUSY_REOFFER_SECONDS / RECENT_READ_SPACING_SECONDS) + 3):
        for _ in range(20):
            await asyncio.sleep(0)
        if by_source('incomplete', RECENT) > closed:
            break
        rig.tick()
        await rig.pass_()
    assert by_source('claim_busy', 'targeted') == busy + 1
    assert by_source('incomplete', RECENT) == closed + 1  # the read came back for it, half a lease later
    assert rig.mono[0] - 5_000.0 >= CLAIM_BUSY_REOFFER_SECONDS


@pytest.mark.asyncio
async def test_a_row_that_left_the_recent_queue_for_a_wake_is_offered_again_only_if_the_wake_broke(monkeypatch):
    rule(monkeypatch)
    rig = Rig(monkeypatch, rows_aged(*range(100, 108)))
    await rig.pass_()  # four start, four wait in the recent queue
    busy, fine = list(rig.followups.recent_pending)[:2]
    rig.outcomes[busy] = 'claim_busy'
    await rig.pass_([busy, fine], discover=False, recent=False)  # a wake names two of the waiting rows
    await rig.drain()
    assert dict(rig.started)[busy] == 'targeted' and dict(rig.started)[fine] == 'targeted'
    rig.outcomes.clear()
    for _ in range(int(CLAIM_BUSY_REOFFER_SECONDS / RECENT_READ_SPACING_SECONDS) + 3):
        rig.tick()
        await rig.pass_()
        await rig.drain()
    assert rig.recent_started().count(busy) == 1 and fine not in rig.recent_started()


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
async def test_recent_rows_start_ahead_of_discovered_rows_and_behind_a_wake(monkeypatch):
    monkeypatch.setenv(
        'BATCH_PIPELINE_PROJECTION_FOLLOWUP_DISCOVERY_INTERVAL_SECONDS', '0'
    )  # both passes read the cursor
    rule(monkeypatch)
    rig = Rig(monkeypatch, rows_aged(500, 400, 300))
    await rig.pass_()  # three recent rows take three of the four slots
    assert rig.recent_started() == ['age00500', 'age00400', 'age00300']
    rig.rows.update(rows_aged(250, 240, 230, 220))
    rig.tick()
    # The old-row cursor's page of this pass and a new page of recent rows.
    rig.followups.candidates = lambda hints=None: ['old1', 'old2', 'old3']
    await rig.pass_()
    rig.followups.candidates = lambda hints=None: []
    started = [row for row, _ in rig.started]
    assert len(started) == 4 and 'age00250' not in started  # one slot was free: old1 took it
    await rig.pass_(['wake'], discover=False, recent=False)
    await rig.drain()
    order = [row for row, _ in rig.started]
    sources = dict(rig.started)
    assert sources['wake'] == 'targeted' and sources['age00250'] == RECENT
    recent_rows = [order.index(row) for row in ('age00250', 'age00240', 'age00230', 'age00220')]
    # The wake first, then every recent row, then what is left of the cursor's page.
    assert order.index('wake') < min(recent_rows)
    assert max(recent_rows) < order.index('old2') < order.index('old3')
    assert order.count('old1') == 1


@pytest.mark.asyncio
async def test_a_named_row_anywhere_in_the_queue_is_never_made_to_wait_for_a_recent_row(monkeypatch):
    monkeypatch.setenv(
        'BATCH_PIPELINE_PROJECTION_FOLLOWUP_DISCOVERY_INTERVAL_SECONDS', '0'
    )  # both passes read the cursor
    rule(monkeypatch)
    rig = Rig(monkeypatch, rows_aged(500, 400, 300))
    await rig.pass_()
    rig.rows.update(rows_aged(250, 240))
    rig.tick()
    # Owed rows join behind the cursor's page, as they always have. While they are queued the
    # queue runs in its own order, so the recent rows follow the owed ones and not only the head.
    rig.followups.candidates = lambda hints=None: ['old1', 'old2']
    await rig.pass_(tail=['owed1', 'owed2'])
    rig.followups.candidates = lambda hints=None: []
    assert list(rig.followups.recent_pending) == ['age00250', 'age00240']
    await rig.drain()
    order = [row for row, _ in rig.started]
    sources = dict(rig.started)
    assert sources['owed1'] == 'owed' and sources['age00250'] == RECENT
    assert order.index('old2') < order.index('owed1') < order.index('owed2') < order.index('age00250')
    assert order.index('age00250') < order.index('age00240')


@pytest.mark.asyncio
async def test_a_retried_row_behind_discovered_rows_keeps_the_recent_rows_waiting(monkeypatch):
    rule(monkeypatch)
    rig = Rig(monkeypatch, rows_aged(*range(100, 105)))
    await rig.pass_()  # four recent rows hold the slots, one waits
    followups = rig.followups
    assert list(followups.recent_pending) == ['age00100']
    followups.pending.extend(['old1', 'old2'])
    assert followups.recent_goes_first() is True  # only the cursor's rows are queued
    assert followups.relaunch('again') is True  # joins behind everything queued
    assert list(followups.pending) == ['old1', 'old2', 'again']
    assert followups.recent_goes_first() is False
    followups.pending.remove('again')
    followups.pending_sources.pop('again')
    assert followups.recent_goes_first() is True


@pytest.mark.asyncio
async def test_a_row_a_wake_or_a_walk_names_leaves_the_recent_queue(monkeypatch):
    rule(monkeypatch)
    rig = Rig(monkeypatch, rows_aged(*range(100, 108)))
    await rig.pass_()  # four start, four wait in the recent queue
    waiting = list(rig.followups.recent_pending)
    assert len(waiting) == 4
    queued = counted(recent.ROWS, 'queued')
    await rig.pass_([waiting[0]], discover=False, recent=False)  # a targeted wake names one of them
    await rig.pass_(tail=[waiting[1]], discover=False, recent=False)  # a walk owes another
    assert rig.followups.relaunch(waiting[2]) is True  # a retry names a third
    assert list(rig.followups.recent_pending) == waiting[3:]
    assert counted(recent.ROWS, 'queued') == queued + 3
    await rig.drain()
    await rig.pass_(recent=False)  # the owed row joins the queue on the next pass, as owed rows do
    await rig.drain()
    # One attempt each, from the queue that named it.
    for row in waiting:
        assert [name for name, _ in rig.started].count(row) == 1
    sources = dict(rig.started)
    assert sources[waiting[0]] == 'targeted' and sources[waiting[3]] == RECENT
    assert sources[waiting[1]] == 'owed'
    assert sources[waiting[2]] == projection_followup.RETRIED


@pytest.mark.asyncio
async def test_recent_rows_start_when_targeted_attempts_that_held_every_slot_end(monkeypatch):
    rule(monkeypatch)
    monkeypatch.setattr(projection_followup.push_pace, 'followup_interval_seconds', lambda: 300.0)
    rig = Rig(monkeypatch, {})
    await rig.pass_(['w1', 'w2', 'w3', 'w4'], discover=False, recent=False)  # wakes take all four slots
    assert [source for _, source in rig.started] == ['targeted'] * 4
    rig.rows.update(rows_aged(500, 400))
    await rig.pass_()  # the read offers two rows; no slot is free
    assert list(rig.followups.recent_pending) == ['age00500', 'age00400']
    await rig.drain()  # a targeted attempt's end refills only the targeted queue, and now this one
    assert rig.recent_started() == ['age00500', 'age00400']


@pytest.mark.asyncio
async def test_a_pass_that_queues_nothing_else_still_starts_waiting_recent_rows(monkeypatch):
    rule(monkeypatch)
    monkeypatch.setattr(projection_followup.push_pace, 'followup_interval_seconds', lambda: 300.0)
    rig = Rig(monkeypatch, rows_aged(500))
    await rig.pass_()  # the first pass makes the old-row read; the recent row starts
    await rig.drain()
    rig.followups.recent_pending.append('age00400')  # a row left waiting with every slot now free
    rig.tick()
    await rig.pass_(recent=False)  # a paced pass with nothing owed: it used to start nothing
    assert ('age00400', RECENT) in rig.started


@pytest.mark.asyncio
async def test_only_a_periodic_pass_makes_the_read(monkeypatch):
    rule(monkeypatch)
    rig = Rig(monkeypatch, rows_aged(600, 300))
    await rig.pass_(recent=False)  # POST /reconcile, a walk, the pump: any caller that is not the periodic pass
    await rig.pass_(['wake'], recent=False)
    assert rig.pages_read() == [] and rig.recent_started() == [] and not rig.followups.recent_pending
    rig.tick()
    await rig.pass_()
    assert rig.recent_started() == ['age00600', 'age00300']


@pytest.mark.asyncio
async def test_a_store_whose_page_carries_no_snapshots_is_asked_for_each_rows_commit_time(monkeypatch):
    rule(monkeypatch)
    rig = Rig(monkeypatch, rows_aged(600, 300, 60))
    store = rig.followups.recent.pages.store
    page = store.projection_page.side_effect
    # The Postgres job store returns ids and a cursor and never fills ``snapshots``.
    store.projection_page.side_effect = lambda **kw: page(**{k: v for k, v in kw.items() if k != 'snapshots'})
    unstamped = counted(recent.ROWS, 'unstamped')
    await rig.pass_()
    await rig.drain()
    # A short page has no cursor to bound it: each row's own commit time decides, young edge included.
    assert rig.recent_started() == ['age00600', 'age00300']
    assert rig.row_reads == ['age00600', 'age00300', 'age00060']
    assert counted(recent.ROWS, 'unstamped') == unstamped


@pytest.mark.asyncio
async def test_a_page_with_snapshots_costs_no_row_read_and_an_unreadable_row_is_unstamped(monkeypatch):
    rule(monkeypatch)
    rig = Rig(monkeypatch, rows_aged(600, 300))
    await rig.pass_()
    assert rig.row_reads == []
    assert rig.followups.recent.stored_stamp('missing') is None  # the row read fails: no guess is made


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


def test_a_lead_ends_the_moment_its_lease_is_no_longer_held(monkeypatch):
    monkeypatch.delenv('BATCH_PIPELINE_LEADER_LEASE_ENABLED', raising=False)
    held = [True]
    lease_ = SimpleNamespace(is_current_holder=lambda: held[0])
    lead = RecentLead(monotonic=lambda: 0.0)
    lead.note(True, lease_)
    assert lead.current() is True
    held[0] = False  # the lease ran out after the pass; another process may hold it now
    assert lead.current() is False
    held[0] = True  # regained without a pass saying so: nothing reads until a pass leads again
    assert lead.current() is False
    lead.note(True, lease_)
    assert lead.current() is True
    lead.note(False, lease_)
    assert lead.current() is False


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
    if expected:
        assert projector.start_followups.await_args.kwargs == {'recent': True}


@pytest.mark.asyncio
async def test_a_request_pass_on_the_leader_never_asks_for_the_read(monkeypatch):
    rule(monkeypatch)
    monkeypatch.delenv('BATCH_PIPELINE_LEADER_LEASE_ENABLED', raising=False)
    projector = Mock()
    projector.has_async_followups = True
    projector.owes_followups = projector.owes_drains = projector.owes_index = False
    projector.start_followups = AsyncMock()
    held = lease(True)
    service = Serving(MemoryStore(), projector=projector, leader=held, legacy_metrics_leader=held)
    await service.reconcile_async(periodic=True, run_held_expiry=False)  # this process leads
    assert projector.start_followups.await_args.kwargs == {'recent': True}
    await service.reconcile_async(run_held_expiry=False)  # POST /reconcile: the scheduler runs, the read does not
    assert projector.start_followups.await_count == 2
    assert projector.start_followups.await_args.kwargs == {}


def test_slow_reconcile_refreshes_recent_lead_at_end_when_lease_still_held(monkeypatch):
    monkeypatch.delenv('BATCH_PIPELINE_LEADER_LEASE_ENABLED', raising=False)
    clock = [100.0]
    held = [True]
    lease_ = SimpleNamespace(is_current_holder=lambda: held[0], acquire=lambda: held[0])
    projector = Mock()

    def slow_sweep():
        # Maintenance + sweep took longer than LEAD_FRESH_SECONDS while sibling loops kept the lease alive.
        clock[0] += recent.LEAD_FRESH_SECONDS + 100.0

    projector.sweep = Mock(side_effect=slow_sweep)
    service = Serving(MemoryStore(), projector=projector, leader=lease_, legacy_metrics_leader=lease_)
    service.recent_lead._monotonic = lambda: clock[0]

    service.reconcile(periodic=True, run_held_expiry=False)
    assert service.recent_lead.current() is True

    # If the lease lapsed before reconcile finished, the end-of-pass note clears leadership.
    def lapse_during_sweep():
        clock[0] += recent.LEAD_FRESH_SECONDS + 10.0
        held[0] = False

    projector.sweep = Mock(side_effect=lapse_during_sweep)
    held[0] = True
    service.reconcile(periodic=True, run_held_expiry=False)
    assert service.recent_lead.current() is False


def test_fresh_guard_and_allowance_hold_ticks_keep_recent_lead_fresh(monkeypatch):
    monkeypatch.delenv('BATCH_PIPELINE_LEADER_LEASE_ENABLED', raising=False)
    clock = [50.0]
    held = [True]
    lease_ = SimpleNamespace(is_current_holder=lambda: held[0], acquire=lambda: held[0])
    metrics = SimpleNamespace(fresh_guard=SimpleNamespace(refresh=Mock(), deactivate=Mock()))
    service = Serving(MemoryStore(), metrics=metrics, projector=Mock(), leader=lease_, legacy_metrics_leader=lease_)
    service.recent_lead._monotonic = lambda: clock[0]

    assert service.refresh_serving_fresh_guard() is True
    assert service.recent_lead.current() is True

    clock[0] += recent.LEAD_FRESH_SECONDS + 5.0
    assert service.recent_lead.current() is False
    # Next fresh-guard tick refreshes recent_lead without waiting for reconcile().
    assert service.refresh_serving_fresh_guard() is True
    assert service.recent_lead.current() is True

    # Losing leadership on fresh-guard tick clears recent_lead immediately.
    held[0] = False
    assert service.refresh_serving_fresh_guard() is False
    assert service.recent_lead.current() is False

    # Allowance-hold tick also updates recent_lead on the same lease.
    held[0] = True
    service.allowance_hold_due = float('inf')  # skip Firestore owner batch; test lease refresh only
    assert service.tick_allowance_holds() == 0
    assert service.recent_lead.current() is True


@pytest.mark.asyncio
async def test_tick_followup_recent_runs_on_leader_and_counts_follower_without_reconcile(monkeypatch):
    monkeypatch.delenv('BATCH_PIPELINE_LEADER_LEASE_ENABLED', raising=False)
    rule(monkeypatch, on=False)
    rig = Rig(monkeypatch, rows_aged(300), leads=False)
    rig.followups.projector.followups = rig.followups
    held = [False]
    lease_ = SimpleNamespace(is_current_holder=lambda: held[0], acquire=lambda: held[0])
    service = Serving(MemoryStore(), projector=rig.followups.projector, leader=lease_, legacy_metrics_leader=lease_)
    service.recent_lead = rig.lead
    rig.followups.recent.lead = rig.lead

    # Rule off: does nothing, counts neither read nor follower.
    reads_before = counted(recent.READS, 'read')
    followers_before = counted(recent.READS, 'follower')
    await service.tick_followup_recent()
    assert counted(recent.READS, 'read') == reads_before
    assert counted(recent.READS, 'follower') == followers_before

    # Rule on, follower: counts follower and makes zero Firestore reads.
    rule(monkeypatch, on=True)
    await service.tick_followup_recent()
    assert counted(recent.READS, 'follower') == followers_before + 1
    assert counted(recent.READS, 'read') == reads_before
    assert rig.pages_read() == []

    # Rule on, leader (via held lease even without reconcile running): reads recent window.
    held[0] = True
    await service.tick_followup_recent()
    for _ in range(5):
        await asyncio.sleep(0)
    assert counted(recent.READS, 'read') == reads_before + 1
    assert rig.recent_started() == ['age00300']
    await rig.drain()

    # Turning the rule back off resets the leader's in-memory recent state.
    assert rig.followups.recent.led is True
    rule(monkeypatch, on=False)
    await service.tick_followup_recent()
    assert rig.followups.recent.led is False


@pytest.mark.asyncio
async def test_concurrent_offer_recent_calls_do_not_overlap_reads(monkeypatch):
    rule(monkeypatch, on=True)
    rig = Rig(monkeypatch, rows_aged(300))
    entered = asyncio.Event()
    proceed = asyncio.Event()
    calls = 0

    async def slow_read(blocking):
        nonlocal calls
        calls += 1
        entered.set()
        await proceed.wait()
        return ['age00300']

    rig.followups.recent.read = slow_read
    # Even if enough time elapsed for due() to return True again, the in-flight guard blocks overlap.
    rig.followups.recent.due = lambda: True
    first = asyncio.create_task(rig.followups.offer_recent(True))
    await entered.wait()
    await rig.followups.offer_recent(True)
    assert calls == 1
    proceed.set()
    await first
    assert calls == 1
    await rig.drain()


@pytest.mark.asyncio
async def test_supervise_followup_recent_ticks_and_stops_cleanly(monkeypatch):
    from utils.batch_pipeline import serving

    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    stop = asyncio.Event()
    ticked = asyncio.Event()

    async def tick():
        ticked.set()
        stop.set()

    service = SimpleNamespace(tick_followup_recent=tick)
    monkeypatch.setattr(serving, 'serving_for_stage', lambda _: service)
    monkeypatch.setattr(serving, 'serving_tick_seconds', lambda: 0.01)
    await asyncio.wait_for(serving._supervise_followup_recent(stop), timeout=5)
    assert ticked.is_set()
