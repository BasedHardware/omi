"""After one crowded pass an owner's waiting recordings must not be handled one at a time until the backlog is gone.

The size that fits is remembered on the builder lease; after a wait one pass tries the next larger size. These tests
run the real loader, planner, commit and lease on synthetic rows, pass after pass.
"""

from datetime import timedelta

import pytest

from database import conversations_v3 as store
from database import conversations_v3_leases as leases
from database import conversations_v3_page as page
from utils.conversations.v3 import Conflict
from tests.unit.test_conversations_v3_claim_growth import strict, owners_import, UID  # noqa: F401
from tests.unit.test_conversations_v3_full_card import LEASE, HOUR, T0, world  # noqa: F401

MINUTE = timedelta(minutes=1)
SOON, LATER = page.GROWS_AFTER - 2 * MINUTE, page.GROWS_AFTER + 2 * MINUTE


class Backlog:
    """``count`` separate talks, all owed. ``fits``: a pass that seeds more recordings than this overflows."""

    def __init__(self, world, count=60, size=None, stamped=True):
        self.world, self.fits, self.at, self.tried = world, 32, 'load', []
        self.error: Exception = Conflict('document_too_large')
        self.lines = [line for i in range(count) for line in world.add(f'w{i}', T0 + (i + 5) * 2 * HOUR)]
        world.now = T0 + (count + 9) * 2 * HOUR
        world.rows.setdefault(LEASE, {})
        if size:
            world.rows[LEASE][page.SIZE] = size
            if stamped:
                world.rows[LEASE][page.SIZE_AT] = world.now
        load = world.load

        def loading(*args, pending_limit=32, **kwargs):
            self.tried.append(pending_limit)
            if self.at == 'load' and pending_limit > self.fits:
                raise Conflict('v3_derived_budget')
            return load(*args, pending_limit=pending_limit, **kwargs)

        def committing():
            if self.at == 'commit' and self.tried[-1] > self.fits:
                raise self.error

        world.load, world.before_commit = loading, committing

    @property
    def owed(self):
        return sum(bool(row.get('v3_pending')) for row in self.world.rows.values())

    @property
    def size(self):
        return self.world.lease.get(page.SIZE)

    async def wake(self, after=MINUTE):
        """One delivered wake: what it answered, how many recordings it settled, and the sizes it tried."""
        owed, self.tried = self.owed, []
        answer = await self.world.go(after)
        return answer, owed - self.owed, self.tried


@pytest.mark.asyncio
async def test_a_remembered_single_recording_page_grows_step_by_step_to_the_full_page(world):
    backlog = Backlog(world, size=1)
    assert await backlog.wake() == ('committed', 3, [1, 1, 1])
    _, settled, tried = await backlog.wake(page.GROWS_AFTER)
    assert tried == [8, 8, 8] and settled == 24 and backlog.size == 8
    assert (await backlog.wake())[2] == [8, 8, 8]
    _, _, tried = await backlog.wake(page.GROWS_AFTER)
    assert tried[0] == 32 and backlog.size is None and world.lease.get(page.SIZE_AT) is None
    assert backlog.owed == 0 and len(world.once(backlog.lines)) == 60


@pytest.mark.asyncio
async def test_a_larger_page_that_does_not_load_falls_back_in_the_same_pass_and_waits_again(world):
    backlog = Backlog(world, size=1)
    backlog.fits = 1
    assert await backlog.wake(LATER) == ('committed', 3, [8, 1, 1, 1])
    assert await backlog.wake(SOON) == ('committed', 3, [1, 1, 1])
    assert await backlog.wake(LATER - SOON) == ('committed', 3, [8, 1, 1, 1])
    assert backlog.size == 1


@pytest.mark.asyncio
async def test_a_larger_page_that_cannot_be_saved_costs_one_short_stop(world):
    backlog = Backlog(world, size=1)
    backlog.fits, backlog.at = 1, 'commit'
    assert await backlog.wake(LATER) == ('blocked', 0, [8])
    assert await backlog.wake(6 * MINUTE) == ('committed', 3, [1, 1, 1])
    assert await backlog.wake(SOON - 6 * MINUTE) == ('committed', 3, [1, 1, 1])
    assert (await backlog.wake(LATER - SOON))[2] == [8]


@pytest.mark.asyncio
@pytest.mark.parametrize('saved, larger', [(1, 8), (8, 32)])
@pytest.mark.parametrize(
    'error',
    [
        Conflict('request_too_large'),
        Conflict('v3_multipart_budget'),
        Conflict('v3_derived_budget'),
        Conflict('source_changed'),
        Conflict('lease_lost'),
        TimeoutError(),
    ],
    ids=str,
)
async def test_whatever_stops_a_larger_page_the_next_passes_use_the_size_that_worked(world, error, saved, larger):
    backlog = Backlog(world, size=saved)
    backlog.fits, backlog.at, backlog.error = saved, 'commit', error
    try:
        _, settled, tried = await backlog.wake(LATER)
    except TimeoutError:
        settled, tried = 0, backlog.tried
    assert settled == 0 and set(tried) == {larger}
    for _ in range(2):  # past the first backoff step; the next larger try waits its full time
        assert await backlog.wake(6 * MINUTE) == ('committed', 3 * saved, [saved] * 3)


@pytest.mark.asyncio
async def test_a_size_saved_before_the_time_was_kept_starts_its_wait_at_the_next_commit(world):
    backlog = Backlog(world, size=1, stamped=False)
    assert (await backlog.wake())[2] == [1, 1, 1]
    assert (await backlog.wake(SOON))[2] == [1, 1, 1]
    assert (await backlog.wake(LATER - SOON))[2] == [8, 8, 8]


@pytest.mark.asyncio
async def test_a_first_overflow_remembers_the_size_and_when(world):
    backlog = Backlog(world)
    backlog.fits = 8
    assert (await backlog.wake())[2] == [32, 8, 8, 8]
    assert backlog.size == 8 and world.lease[page.SIZE_AT] == world.now


@pytest.mark.asyncio
async def test_the_wait_starts_at_the_change_of_size_not_at_an_older_time(world):
    """A larger page fits, a later one overflows again: the smaller size waits its full time."""
    backlog = Backlog(world, size=1)
    assert (await backlog.wake(LATER))[2] == [8, 8, 8]
    backlog.fits = 1
    assert (await backlog.wake(SOON))[2] == [8, 1, 1, 1]
    assert backlog.size == 1 and world.lease[page.SIZE_AT] == world.now
    assert (await backlog.wake(SOON))[2] == [1, 1, 1]


def test_only_what_still_waits_counts_against_the_size(world, strict):
    """Deleted recordings on the page are cleared and do not keep the small size."""
    world.add('left', T0 + 10 * HOUR), world.add('gone', T0 + 20 * HOUR, discarded=True)
    world.rows[LEASE] = {page.SIZE: 2, page.SIZE_AT: store.datetime.now(store.timezone.utc)}
    world.monkeypatch.setattr(page, 'LARGER', {2: 8})
    token = leases.acquire(UID, 'builder', firestore_client=strict)
    assert store.clear_terminal_pending(UID, token, firestore_client=strict) is None


@pytest.mark.parametrize('waiting, expected', [(0, None), (7, None), (8, 8), (50, 8)])
def test_a_size_that_holds_the_whole_backlog_is_not_used(waiting, expected):
    assert page.to_try({page.SIZE: 8, page.SIZE_AT: T0}, waiting, T0) == (expected, False)


@pytest.mark.parametrize(
    'waited, expected', [(page.GROWS_AFTER - timedelta(seconds=1), (1, False)), (page.GROWS_AFTER, (8, True))]
)
def test_the_wait_is_thirty_minutes(waited, expected):
    assert page.to_try({page.SIZE: 1, page.SIZE_AT: T0}, 50, T0 + waited) == expected


def test_both_ways_to_ask_for_the_size_agree(world, strict):
    backlog = Backlog(world, size=1)
    token = leases.acquire(UID, 'builder', firestore_client=strict)
    for stamp, expected in ((store.datetime.now(store.timezone.utc), 1), (T0, 8)):
        world.rows[LEASE][page.SIZE_AT] = stamp
        size, seen = store.clear_terminal_pending(
            UID, token, lease_row=dict(world.rows[LEASE]), firestore_client=strict
        )
        started = world.rows[LEASE][page.SIZE_AT]
        world.rows[LEASE][page.SIZE_AT] = stamp
        assert size == expected == store.clear_terminal_pending(UID, token, firestore_client=strict)
        assert len(seen.snapshots) == 50
        # Both start the wait of a larger try, and only of one.
        assert all((at != stamp) is (expected == 8) for at in (started, world.rows[LEASE][page.SIZE_AT]))
    assert backlog.owed == 60
