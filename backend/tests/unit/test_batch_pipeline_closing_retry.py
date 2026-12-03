"""A failed owed or targeted closing attempt is tried again by its own process (rule ``commit_wake``).

Two layers. ``ClosingRetries`` alone, with its sleep held by the test: which attempts get another try,
how long each waits, the bounds, and that nothing starts after close. Then the real
``ProjectionFollowups`` scheduler with the rule off and on for the row's owner: the retry runs through
the ordinary queue (same slots, same segment claim), learns the owner without a read of its own, and
leaves a row it cannot retry to the discovery read exactly as before.
"""

import asyncio
from unittest.mock import Mock

import pytest

from config import reliability_experiments
from tests.unit.test_batch_pipeline_projection_followup import followup, owner_claim  # noqa: F401 (fixtures)
from utils.batch_pipeline import projection_closing_retry as closing
from utils.batch_pipeline import projection_followup
from utils.batch_pipeline.projection_closing_retry import RETRIED, RETRY_DELAYS, ClosingRetries, OwnerHints
from utils.batch_pipeline.scheduler import owner_key

WAKE = reliability_experiments.COMMIT_WAKE_FLAG_KEY


@pytest.fixture(autouse=True)
def admitted(monkeypatch):
    """Rule commit_wake as the flag store answers it: on for the accounts in the returned set only."""
    accounts: set[str] = set()
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    monkeypatch.setattr(reliability_experiments, '_resolver', lambda name, uid: name == WAKE and uid in accounts)
    monkeypatch.setattr(reliability_experiments, '_warmer', None)
    monkeypatch.setattr(reliability_experiments, '_rule_warmer', None)
    return accounts


def counted(event):
    return int(closing.RETRIES.labels(event)._value.get())


def by_source(outcome, source):
    return int(projection_followup.OUTCOMES_BY_SOURCE.labels(outcome, source)._value.get())


async def settled(condition, *, seconds=20.0):
    """Wait for ``condition``. By the clock, not by loop turns: an attempt's steps hop through worker
    threads, and on a loaded runner one hop can outlast any fixed number of turns."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + seconds
    while not condition():
        if loop.time() >= deadline:
            raise AssertionError('the scheduler did not settle')
        await asyncio.sleep(0.001)


# --- the retry table alone ---------------------------------------------------------------------


class Table:
    """``ClosingRetries`` with its timers held until ``wake`` and its relaunches recorded."""

    def __init__(self, **options):
        self.relaunched: list[str] = []
        self.cancelled = 0
        self.closed = False
        self.accepts = True
        self.slept: list[float] = []
        self.gate = asyncio.Event()
        self.retries = ClosingRetries(
            self.relaunch,
            lambda: self.closed,
            self.on_cancel,
            asyncio.ensure_future,
            sleep=self.sleep,
            **{'jitter': lambda: 0.0, **options},
        )

    async def sleep(self, delay):
        self.slept.append(delay)
        await self.gate.wait()

    def relaunch(self, segment):
        self.relaunched.append(segment)
        return self.accepts

    def on_cancel(self):
        self.cancelled += 1

    async def wake(self):
        """Let every sleeping timer run out."""
        self.gate.set()
        await settled(lambda: not self.retries.timers)
        self.gate = asyncio.Event()

    async def fail(self, segment='row', outcome='retry', source='owed', owner='owner'):
        """An attempt ended; returns whether a retry is waiting once its timer has read the rule."""
        asleep = len(self.slept)
        if not self.retries.settle(segment, outcome, source, owner):
            return False
        timer = self.retries.timers.get(segment)
        await settled(lambda: len(self.slept) > asleep or timer is None or timer.done())
        return segment in self.retries.rows


async def test_with_the_rule_off_a_failed_attempt_sets_no_retry():
    table = Table()
    before, scheduled = counted('rule_off'), counted('scheduled')
    assert await table.fail() is False
    assert not table.retries.timers and not table.retries.rows and table.slept == []
    assert (counted('rule_off'), counted('scheduled')) == (before + 1, scheduled)
    await table.wake()
    assert table.relaunched == []


def test_settling_an_attempt_never_waits_on_the_rule():
    """The attempt's own task ends as before: the rule is read by the timer, not by ``settle``."""

    async def run():
        asked = []

        async def admits(owner):
            asked.append(owner)
            return True

        table = Table(admits=admits)
        assert table.retries.settle('row', 'retry', 'owed', 'owner') is True
        assert asked == []  # nothing has run yet: settle only set the timer
        table.retries.close()

    asyncio.run(run())


@pytest.mark.parametrize('outcome', ['retry', 'claim_busy', 'timeout'])
@pytest.mark.parametrize('source', ['owed', 'targeted'])
async def test_with_the_rule_on_each_retryable_failure_is_tried_again(admitted, outcome, source):
    admitted.add('owner')
    table = Table()
    scheduled, fired = counted('scheduled'), counted('fired')
    assert await table.fail(outcome=outcome, source=source) is True
    assert table.slept == [RETRY_DELAYS[-1] if outcome == 'timeout' else RETRY_DELAYS[0]] and table.relaunched == []
    await table.wake()
    assert table.relaunched == ['row']
    assert (counted('scheduled'), counted('fired')) == (scheduled + 1, fired + 1)


@pytest.mark.parametrize(
    'outcome, source',
    [
        ('blocked', 'owed'),  # a fence that refuses again
        ('incomplete', 'owed'),  # other units outstanding: the last unit's own attempt closes the upload
        ('completed', 'owed'),
        ('source_deleted', 'targeted'),
        ('sync_owned', 'targeted'),
        ('retry', 'discovered'),  # the discovery read repeats its own rows
        ('claim_busy', 'discovered'),
        ('timeout', 'requeued'),
        ('retry', 'outbox'),  # the outbox redelivers its own
    ],
)
async def test_other_outcomes_and_discovered_rows_are_not_retried(admitted, outcome, source):
    admitted.add('owner')
    table = Table()
    assert await table.fail(outcome=outcome, source=source) is False
    assert not table.retries.timers and not table.retries.rows


async def test_the_delays_grow_and_after_the_last_try_the_row_is_left_alone(admitted):
    admitted.add('owner')
    table = Table()
    exhausted = counted('exhausted')
    assert await table.fail(source='targeted') is True
    for _ in RETRY_DELAYS[1:]:
        await table.wake()
        assert await table.fail(source=RETRIED) is True
    await table.wake()
    assert table.slept == list(RETRY_DELAYS) == sorted(RETRY_DELAYS)
    assert table.relaunched == ['row'] * len(RETRY_DELAYS)
    # The last retry failed too: nothing more is set and the table holds nothing for the row.
    assert await table.fail(source=RETRIED) is False
    assert not table.retries.rows and not table.retries.timers
    assert counted('exhausted') == exhausted + 1


async def test_a_timeout_gets_one_further_try_after_the_longest_delay(admitted):
    admitted.add('owner')
    table = Table()
    exhausted = counted('exhausted')
    assert await table.fail(outcome='timeout') is True
    await table.wake()
    assert table.slept == [RETRY_DELAYS[-1]] and table.relaunched == ['row']
    assert await table.fail(outcome='timeout', source=RETRIED) is False
    assert counted('exhausted') == exhausted + 1 and not table.retries.rows
    # A retry that times out after an ordinary failure also takes the last delay, then stops.
    assert await table.fail('other') is True
    await table.wake()
    assert await table.fail('other', outcome='timeout', source=RETRIED) is True
    await table.wake()
    assert table.slept[1:] == [RETRY_DELAYS[0], RETRY_DELAYS[-1]]
    assert await table.fail('other', source=RETRIED) is False


async def test_each_delay_is_stretched_by_its_jitter_and_never_shortened(admitted):
    admitted.add('owner')
    stretched = Table(jitter=lambda: closing.RETRY_JITTER)
    await stretched.fail()
    assert stretched.slept == [RETRY_DELAYS[0] * (1 + closing.RETRY_JITTER)]
    early = Table(jitter=lambda: -0.9)
    await early.fail()
    assert early.slept == [RETRY_DELAYS[0]]
    for table in (stretched, early):
        table.retries.close()


async def test_the_table_is_bounded_and_a_refused_row_is_left_to_discovery(admitted):
    admitted.add('owner')
    table = Table(max_rows=2)
    dropped = counted('dropped_full')
    assert await table.fail('a') is True
    assert await table.fail('b') is True
    assert await table.fail('c') is False
    assert set(table.retries.rows) == {'a', 'b'} and counted('dropped_full') == dropped + 1
    await table.wake()
    # Their retries closed the uploads: the rows leave the table and the next failed row fits.
    for segment in ('a', 'b'):
        assert table.retries.settle(segment, 'completed', RETRIED, 'owner') is False
    assert await table.fail('c') is True
    table.retries.close()


async def test_a_row_whose_owner_nothing_told_is_not_retried(admitted):
    admitted.add('owner')
    table = Table()
    unknown = counted('owner_unknown')
    assert await table.fail(owner=None) is False
    assert await table.fail(owner='') is False
    assert not table.retries.timers and counted('owner_unknown') == unknown + 2


async def test_a_series_remembers_its_owner_for_a_later_try_that_read_nothing(admitted):
    """A retry that ends ``claim_busy`` has read nothing; the series still knows whose row it is."""
    admitted.add('owner')
    table = Table()
    assert await table.fail() is True
    await table.wake()
    assert await table.fail(outcome='claim_busy', source=RETRIED, owner=None) is True
    await table.wake()
    assert table.relaunched == ['row', 'row']


async def test_a_rule_read_that_fails_is_off():
    async def broken(owner):
        raise RuntimeError('flag store unavailable')

    table = Table(admits=broken)
    assert await table.fail() is False and not table.retries.timers and not table.retries.rows


async def test_a_rule_read_slower_than_its_bound_is_off(monkeypatch):
    async def slow(owner):
        await asyncio.sleep(60)
        return True

    monkeypatch.setattr(closing, 'ADMIT_TIMEOUT_SECONDS', 0.5)
    table = Table(admits=slow)
    table.retries.settle('row', 'retry', 'owed', 'owner')
    await settled(lambda: not table.retries.timers)
    assert not table.retries.timers and not table.retries.rows and table.slept == []


async def test_a_rule_switched_off_between_tries_ends_the_series(admitted):
    admitted.add('owner')
    table = Table()
    assert await table.fail() is True
    await table.wake()
    admitted.discard('owner')
    assert await table.fail(source=RETRIED) is False
    assert table.relaunched == ['row'] and not table.retries.rows


async def test_close_cancels_every_timer_and_nothing_is_relaunched(admitted):
    admitted.add('owner')
    table = Table()
    await table.fail('a')
    await table.fail('b')
    timers = list(table.retries.timers.values())
    assert len(table.slept) == 2
    table.retries.close()
    await asyncio.gather(*timers, return_exceptions=True)
    assert all(timer.cancelled() for timer in timers)
    assert table.relaunched == [] and not table.retries.timers and not table.retries.rows
    assert table.cancelled == 0  # its own close is not a shutdown signal back to the scheduler
    assert await table.fail('c') is False


@pytest.mark.parametrize('phase', ['reading the rule', 'asleep'])
async def test_a_timer_cancelled_by_shutdown_closes_the_scheduler(admitted, phase):
    admitted.add('owner')
    reading = asyncio.Event()

    async def held(owner):
        await reading.wait()
        return True

    table = Table(**({'admits': held} if phase == 'reading the rule' else {}))
    if phase == 'asleep':
        await table.fail()
    else:
        table.retries.settle('row', 'retry', 'owed', 'owner')
        await asyncio.sleep(0)
    timer = table.retries.timers['row']
    timer.cancel()
    await asyncio.gather(timer, return_exceptions=True)
    assert timer.cancelled() and table.cancelled == 1 and table.relaunched == [] and not table.retries.timers


async def test_nothing_is_relaunched_once_the_scheduler_has_closed(admitted):
    admitted.add('owner')
    table = Table()
    await table.fail()
    table.closed = True
    await table.wake()
    assert table.relaunched == []
    assert await table.fail('later') is False


async def test_a_row_settled_while_its_timer_sleeps_is_not_tried_again(admitted):
    admitted.add('owner')
    table = Table()
    await table.fail()
    # Another attempt (a discovery read's, another walk's) closed the upload meanwhile.
    assert table.retries.settle('row', 'completed', 'discovered', 'owner') is False
    await table.wake()
    assert table.relaunched == []


async def test_a_row_that_fails_again_after_being_settled_keeps_the_sleeping_timer_as_its_retry(admitted):
    admitted.add('owner')
    table = Table()
    await table.fail()
    assert table.retries.settle('row', 'incomplete', 'discovered', 'owner') is False
    assert table.retries.settle('row', 'retry', 'owed', 'owner') is True  # no second timer
    assert len(table.retries.timers) == 1 and len(table.slept) == 1
    await table.wake()
    assert table.relaunched == ['row']


async def test_a_retry_that_finds_the_row_already_queued_gives_way_and_the_series_goes_on(admitted):
    admitted.add('owner')
    table = Table()
    table.accepts = False
    superseded = counted('superseded')
    await table.fail()
    await table.wake()
    assert table.relaunched == ['row'] and counted('superseded') == superseded + 1
    # The copy that owned the row was a discovered one and failed too: the series takes its next
    # delay instead of ending silently, and it does not start over.
    table.accepts = True
    assert await table.fail(source='discovered', owner=None) is True
    assert table.slept == list(RETRY_DELAYS[:2])
    await table.wake()
    # Had that copy closed the upload, the series would have ended there.
    assert table.retries.settle('row', 'completed', 'discovered', None) is False
    assert not table.retries.rows


async def test_a_second_failure_of_the_row_while_a_timer_sleeps_sets_no_second_timer(admitted):
    admitted.add('owner')
    table = Table()
    assert await table.fail() is True
    assert table.retries.settle('row', 'retry', 'targeted', 'owner') is True
    assert table.retries.settle('row', 'retry', 'discovered', 'owner') is True  # the timer is still its retry
    assert len(table.retries.timers) == 1
    await table.wake()
    assert table.relaunched == ['row']


def test_owner_hints_are_bounded_and_forgettable():
    hints = OwnerHints(limit=3)
    hints.note('a', ['s1', 's2'])
    hints.note('', ['nobody'])
    assert hints.get('s1') == 'a' and hints.get('nobody') is None
    hints.note('b', ['s3', 's4'])
    assert len(hints) == 3 and hints.get('s1') is None and hints.get('s4') == 'b'  # the oldest left first
    hints.note('c', ['s2'])  # named again: newest
    hints.note('d', ['s5'])
    assert hints.get('s2') == 'c' and hints.get('s3') is None
    hints.forget('s2')
    assert hints.get('s2') is None
    hints.clear()
    assert len(hints) == 0


# --- the real scheduler ------------------------------------------------------------------------


def no_wait(runner):
    """Retry timers that end at once, recording what they would have slept."""
    slept: list[float] = []

    async def sleep(delay):
        slept.append(delay)
        await asyncio.sleep(0)

    runner.retries._sleep = sleep
    return slept


async def idle(runner):
    await settled(lambda: not runner.tasks and not runner.retries.timers and not runner.pending)


async def start_owed(runner, *segments):
    """Hand rows over the way the owner drain does: owed, launched with no discovery read."""
    await runner.schedule(tail=list(segments), discover=False)
    runner.launch_owed()


def scripted(runner, *outcomes):
    """``_run`` answers the next of ``outcomes`` per call (the last one from then on); returns the calls."""
    calls: list[str] = []

    async def run(segment):
        calls.append(segment)
        return outcomes[min(len(calls), len(outcomes)) - 1]

    runner._run = run
    return calls


@pytest.mark.parametrize('on', [False, True])
@pytest.mark.parametrize('outcome', ['retry', 'timeout', 'claim_busy'])
async def test_a_failed_owed_attempt_is_retried_only_for_an_admitted_owner(followup, admitted, on, outcome):
    f = followup
    if on:
        admitted.add('owner')
    slept = no_wait(f.runner)
    calls = scripted(f.runner, outcome, 'completed')
    f.projector.followup_owners.note('owner', ['head'])  # what the walk that wrote the row told
    failed, closed = by_source(outcome, 'owed'), by_source('completed', RETRIED)
    await start_owed(f.runner, 'head')
    await idle(f.runner)
    assert calls == (['head', 'head'] if on else ['head'])
    assert by_source(outcome, 'owed') == failed + 1
    assert by_source('completed', RETRIED) == closed + (1 if on else 0)
    first = RETRY_DELAYS[-1] if outcome == 'timeout' else RETRY_DELAYS[0]
    assert len(slept) == (1 if on else 0) and all(first <= delay <= first * 1.5 for delay in slept)
    # Settled either way: nothing about the row stays in memory.
    assert not f.runner.retries.rows and len(f.runner.owner_hints) == 0


async def test_a_failed_targeted_attempt_is_retried_until_it_closes(followup, admitted):
    f = followup
    admitted.add('owner')
    slept = no_wait(f.runner)
    calls = scripted(f.runner, 'retry', 'claim_busy', 'timeout', 'completed')
    f.projector.followup_owners.note('owner', ['head'])
    await f.runner.schedule(priority=['head'], discover=False)
    await idle(f.runner)
    assert calls == ['head'] * 4 and len(slept) == 3
    assert [round(delay / base, 1) >= 1.0 for delay, base in zip(slept, RETRY_DELAYS)] == [True] * 3
    assert slept == sorted(slept)


async def test_after_the_last_retry_the_row_is_left_as_it_always_was(followup, admitted):
    f = followup
    admitted.add('owner')
    no_wait(f.runner)
    calls = scripted(f.runner, 'retry')
    f.projector.followup_owners.note('owner', ['head'])
    exhausted = counted('exhausted')
    await start_owed(f.runner, 'head')
    await idle(f.runner)
    assert calls == ['head'] * (1 + len(RETRY_DELAYS))
    assert counted('exhausted') == exhausted + 1
    assert not f.runner.retries.rows and len(f.runner.owner_hints) == 0


async def test_a_fault_while_setting_the_retry_never_changes_the_attempts_outcome(followup, admitted):
    f = followup
    admitted.add('owner')
    scripted(f.runner, 'retry')

    def broken(*args):
        raise RuntimeError('synthetic')

    f.runner.retries.settle = broken
    f.projector.followup_owners.note('owner', ['head'])
    assert await f.runner.run('head', source='owed') == 'retry'
    assert len(f.runner.owner_hints) == 0


@pytest.mark.parametrize('outcome', ['blocked', 'incomplete'])
async def test_blocked_and_incomplete_attempts_are_never_retried(followup, admitted, outcome):
    f = followup
    admitted.add('owner')
    no_wait(f.runner)
    calls = scripted(f.runner, outcome)
    f.projector.followup_owners.note('owner', ['head'])
    await start_owed(f.runner, 'head')
    await idle(f.runner)
    assert calls == ['head']


async def test_a_retry_that_ends_incomplete_or_blocked_stops_there(followup, admitted):
    f = followup
    admitted.add('owner')
    no_wait(f.runner)
    calls = scripted(f.runner, 'retry', 'incomplete')
    f.projector.followup_owners.note('owner', ['head'])
    await start_owed(f.runner, 'head')
    await idle(f.runner)
    assert calls == ['head', 'head'] and not f.runner.retries.rows


async def test_a_discovered_row_that_fails_is_not_retried(followup, admitted):
    f = followup
    admitted.add('owner')
    no_wait(f.runner)
    calls = scripted(f.runner, 'retry')
    f.projector.followup_owners.note('owner', ['head', 'later'])
    await f.runner.schedule()  # the discovery read offers both rows
    await idle(f.runner)
    assert sorted(calls) == ['head', 'later']


async def test_a_busy_segment_claim_is_retried_on_the_owner_the_walk_named(followup, admitted):
    """``claim_busy`` ends before the attempt reads anything, so only the walk's hint names the owner."""
    f = followup
    admitted.add('owner')
    no_wait(f.runner)
    claim = ('synthetic:followup', owner_key('head'))
    f.owner_claim.add(claim)
    real = f.runner._run

    async def release_then_run(segment):
        outcome = await real(segment)
        f.owner_claim.discard(claim)  # the other holder finishes while the retry waits
        return outcome

    f.runner._run = release_then_run
    f.projector.followup_owners.note('owner', ['head'])
    busy, unknown = by_source('claim_busy', 'owed'), counted('owner_unknown')
    await start_owed(f.runner, 'head')
    await idle(f.runner)
    assert by_source('claim_busy', 'owed') == busy + 1
    f.projector.complete_content.assert_called_once_with('head', f.binding, silence=False)
    # Without the hint the same failure cannot be gated per account and is left to discovery.
    f.owner_claim.add(claim)
    f.runner._run = real
    f.projector.complete_content.reset_mock()
    await start_owed(f.runner, 'head')
    await idle(f.runner)
    f.projector.complete_content.assert_not_called()
    assert counted('owner_unknown') == unknown + 1


async def test_an_attempt_that_read_its_row_knows_the_owner_without_a_hint(followup, admitted):
    f = followup
    admitted.add('owner')
    no_wait(f.runner)
    f.projector.store.mark_enrichment.side_effect = [RuntimeError('synthetic contention'), None, None]
    reads = f.projector.store.read.call_count
    await f.runner.schedule(priority=['head'], discover=False)
    await idle(f.runner)
    # The failed attempt and its retry: each read the row once, and no read was made for the gate.
    assert f.projector.store.read.call_count == reads + 2
    assert f.projector.store.mark_enrichment.call_count == 2
    f.projector.complete_content.assert_called_once_with('head', f.binding, silence=False)


async def test_a_timed_out_attempt_is_retried(followup, admitted, monkeypatch):
    f = followup
    admitted.add('owner')
    no_wait(f.runner)
    monkeypatch.setattr(projection_followup, 'FOLLOWUP_TIMEOUT_SECONDS', 0.5)
    calls: list[str] = []

    async def run(segment):
        calls.append(segment)
        if len(calls) == 1:
            await asyncio.sleep(60)
        return 'completed'

    f.runner._run = run
    f.projector.followup_owners.note('owner', ['head'])
    timed_out = by_source('timeout', 'owed')
    await start_owed(f.runner, 'head')
    await settled(lambda: not f.runner.tasks and not f.runner.retries.timers and len(calls) == 2)
    assert calls == ['head', 'head'] and by_source('timeout', 'owed') == timed_out + 1


async def test_a_retry_waits_for_a_slot_like_any_attempt(followup, admitted, monkeypatch):
    f = followup
    admitted.add('owner')
    no_wait(f.runner)
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_FOLLOWUP_SLOTS', '1')
    release = asyncio.Event()
    calls: list[str] = []

    async def run(segment):
        calls.append(segment)
        if segment == 'later':
            await release.wait()
            return 'completed'
        return 'retry' if calls.count('head') == 1 else 'completed'

    f.runner._run = run
    f.projector.followup_owners.note('owner', ['head', 'later'])
    await start_owed(f.runner, 'head', 'later')
    # ``head`` failed, ``later`` holds the only slot: the retry is queued behind it, not started.
    await settled(lambda: 'head' in f.runner.pending and not f.runner.retries.timers)
    assert f.runner.pending_sources['head'] == RETRIED and list(f.runner.tasks) == ['later']
    assert calls == ['head', 'later']
    release.set()
    await idle(f.runner)
    assert calls == ['head', 'later', 'head']


async def test_a_retry_gives_way_to_a_copy_of_the_row_already_queued(followup, admitted):
    f = followup
    admitted.add('owner')
    gate = asyncio.Event()

    async def sleep(delay):
        await gate.wait()

    f.runner.retries._sleep = sleep
    calls = scripted(f.runner, 'retry', 'completed')
    f.projector.followup_owners.note('owner', ['head'])
    superseded = counted('superseded')
    await start_owed(f.runner, 'head')
    await settled(lambda: 'head' in f.runner.retries.timers and not f.runner.tasks)
    # A walk hands the row over again while the retry sleeps: that attempt owns the segment.
    f.runner.targeted_pending.append('head')
    gate.set()
    await settled(lambda: not f.runner.retries.timers)
    assert counted('superseded') == superseded + 1 and calls == ['head']
    f.runner.launch_targeted()
    await idle(f.runner)
    assert calls == ['head', 'head']


async def test_shutdown_drops_sleeping_retries_and_starts_nothing(followup, admitted):
    f = followup
    admitted.add('owner')
    gate = asyncio.Event()

    async def sleep(delay):
        await gate.wait()

    f.runner.retries._sleep = sleep
    calls = scripted(f.runner, 'retry')
    f.projector.followup_owners.note('owner', ['head', 'later'])
    await start_owed(f.runner, 'head', 'later')
    await settled(lambda: len(f.runner.retries.timers) == 2 and not f.runner.tasks)
    timers = list(f.runner.retries.timers.values())
    timers[0].cancel()  # what cancelling every background task at shutdown does
    await asyncio.gather(*timers, return_exceptions=True)
    assert f.runner.closed and all(timer.cancelled() for timer in timers)
    assert not f.runner.retries.timers and not f.runner.retries.rows
    gate.set()
    await asyncio.sleep(0)
    assert calls == ['head', 'later'] and not f.runner.tasks and not f.runner.pending
    # Closed for good: a later failure sets nothing either.
    assert f.runner.retries.settle('head', 'retry', 'owed', 'owner') is False
    assert f.runner.relaunch('head') is False


async def test_a_cancelled_followup_also_cancels_the_sleeping_retries(followup, admitted):
    f = followup
    admitted.add('owner')
    gate = asyncio.Event()

    async def sleep(delay):
        await gate.wait()

    f.runner.retries._sleep = sleep
    stuck = asyncio.Event()

    async def run(segment):
        if segment == 'later':
            await stuck.wait()
        return 'retry'

    f.runner._run = run
    f.projector.followup_owners.note('owner', ['head', 'later'])
    await start_owed(f.runner, 'head', 'later')
    await settled(lambda: 'head' in f.runner.retries.timers)
    timer = f.runner.retries.timers['head']
    f.runner.tasks['later'].cancel()
    await settled(lambda: f.runner.closed)
    await asyncio.gather(timer, return_exceptions=True)
    assert timer.cancelled() and not f.runner.retries.timers


async def test_a_queued_retry_taken_over_by_a_targeted_wake_leaves_no_mark_behind(followup, admitted, monkeypatch):
    f = followup
    admitted.add('owner')
    no_wait(f.runner)
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_FOLLOWUP_SLOTS', '1')
    release = asyncio.Event()
    calls: list[str] = []

    async def run(segment):
        calls.append(segment)
        if segment == 'later':
            await release.wait()
            return 'completed'
        return 'retry' if calls.count('head') == 1 else 'completed'

    f.runner._run = run
    f.projector.followup_owners.note('owner', ['head', 'later'])
    await start_owed(f.runner, 'head', 'later')
    await settled(lambda: 'head' in f.runner.pending and not f.runner.retries.timers)
    assert 'head' in f.runner.prioritized
    # A wake's walk hands the same row over while its retry waits for a slot: one copy, in the
    # targeted queue, and the ordinary queue's out-of-order mark goes with it.
    await f.runner.schedule(priority=['head'], discover=False)
    assert 'head' not in f.runner.pending and list(f.runner.targeted_pending) == ['head']
    assert 'head' not in f.runner.prioritized
    release.set()
    await idle(f.runner)
    assert calls == ['head', 'later', 'head'] and not f.runner.prioritized and not f.runner.retries.rows


async def test_an_outbox_delivery_beside_a_scheduler_attempt_does_not_take_its_read(followup):
    """What an attempt read of its row belongs to that attempt, also when another runs for the same row."""
    f = followup
    f.projector.clock = lambda: 5_000.0
    f.receipts['head']['persisted_at'] = 4_990.0
    f.projector.complete_content = Mock(return_value={'total_segments': 1})
    owed, other = closed_samples('owed'), closed_samples('other')
    outcomes = await asyncio.gather(
        f.runner.run('head', source='owed'), f.runner.run('head', track_backoff=False, source='outbox')
    )
    # One of the two held the segment claim; whichever closed the upload observed it under its own label.
    assert sorted(outcomes) == ['claim_busy', 'completed']
    assert (closed_samples('owed')[1] - owed[1]) + (closed_samples('other')[1] - other[1]) == 1


def test_a_failed_retry_leaves_the_rows_discovery_backoff_as_the_first_failure_set_it(followup, monkeypatch):
    runner = followup.runner
    runner.desync, runner.backoff_ceiling = True, 900.0
    monkeypatch.setattr(projection_followup, '_monotonic', lambda: 1000.0)
    runner.note('head', 'retry')
    first = runner.backoff['head']
    assert first == (1000.0 + projection_followup.BACKOFF_BASE_SECONDS, projection_followup.BACKOFF_BASE_SECONDS)
    for outcome in ('retry', 'claim_busy', 'timeout'):
        runner.note('head', outcome, retried=True)
        assert runner.backoff['head'] == first
    # An attempt that is not a retry escalates as before, and a closed row leaves the table as before.
    runner.note('head', 'retry')
    assert runner.backoff['head'][1] == 2 * projection_followup.BACKOFF_BASE_SECONDS
    runner.note('head', 'completed', retried=True)
    assert 'head' not in runner.backoff


# --- text written to upload closed -------------------------------------------------------------


def closed_samples(source):
    histogram = projection_followup.TEXT_TO_CLOSED_SECONDS.labels(source)
    return histogram._sum.get(), sum(bucket.get() for bucket in histogram._buckets)


@pytest.mark.parametrize(
    'source, label',
    [
        ('owed', 'owed'),
        ('targeted', 'targeted'),
        (RETRIED, RETRIED),
        (None, 'discovered'),
        ('requeued', 'discovered'),  # a sibling of a discovered page
        ('outbox', 'other'),
    ],
)
async def test_a_closing_attempt_records_text_written_to_closed_by_what_started_it(followup, source, label):
    f = followup
    f.projector.clock = lambda: 5_000.0
    f.receipts['head']['persisted_at'] = 4_940.0
    f.projector.complete_content = Mock(return_value={'total_segments': 1})
    seconds, count = closed_samples(label)
    options = {} if source is None else {'source': source}
    assert await f.runner.run('head', **options) == 'completed'
    assert closed_samples(label) == (seconds + 60.0, count + 1)


async def test_an_attempt_that_does_not_close_the_upload_records_nothing(followup):
    f = followup
    f.projector.clock = lambda: 5_000.0
    f.receipts['head']['persisted_at'] = 4_940.0
    f.projector.complete_content = Mock(return_value=None)
    before = closed_samples('owed')
    assert await f.runner.run('head', source='owed') == 'incomplete'
    f.projector.store.mark_enrichment.side_effect = RuntimeError('synthetic')
    f.receipts['head']['state'] = 'persisted'
    assert await f.runner.run('head', source='owed') == 'retry'
    assert closed_samples('owed') == before


async def test_a_row_without_a_written_stamp_closes_unobserved(followup):
    f = followup
    f.projector.complete_content = Mock(return_value={'total_segments': 1})
    before = closed_samples('owed')
    assert await f.runner.run('head', source='owed') == 'completed'
    assert closed_samples('owed') == before


def test_the_closed_histogram_reaches_an_hour_and_has_no_account_label():
    histogram = projection_followup.TEXT_TO_CLOSED_SECONDS
    assert histogram._labelnames == ('source',)
    assert max(histogram._kwargs['buckets']) == 3600
    assert histogram._name.startswith('omi_batch_pipeline_')
    assert closing.RETRIES._name.startswith('omi_batch_pipeline_') and closing.RETRIES._labelnames == ('outcome',)


@pytest.mark.parametrize(
    'entry, expected',
    [
        ({'projection': {'persisted_at': 10.0}}, 10.0),
        ({'projection': {'persisted_at': 10}, 'projection_parts': {'0': {'persisted_at': 12.5}, '1': {}}}, 12.5),
        ({'projection': {}}, None),
        ({}, None),
        ({'projection': {'persisted_at': 'soon'}}, None),
        ({'projection': {'persisted_at': True}}, None),
        ({'projection': {'persisted_at': float('nan')}}, None),
        ({'projection': None, 'projection_parts': {'0': 'broken'}}, None),
    ],
)
def test_text_written_at_takes_the_latest_valid_stamp(entry, expected):
    assert projection_followup.text_written_at(entry) == expected
