"""Detection bound of the ``on`` socket, measured from the authoritative row change (SCA-6366).

A discrete-time timeline drives real writer bumps (``bump_conversation_epoch`` against
fakeredis) and the socket's real serve decision (``conversation_epoch.tick`` then
``lifecycle_epoch.reread_reason``/``bound``) every ``POLL_SECONDS``. The row is the
authority: a writer's commit changes it, and a change is detected at the first socket
Firestore read at or after that commit. The bump times play no part in the measurement.

Bounds (design OK on SCA-6366, comment 01a239e8-68d1):
- ``POLL_SECONDS`` (5 s) whenever the writer's bumps land, including a delayed or lost post-bump
  while the pre-bump's pending mark is live, and with a second writer overlapping;
- ``FALLBACK_SECONDS + POLL_SECONDS`` (35 s) when the bumps are lost.
"""

import heapq
import itertools
from datetime import datetime, timedelta, timezone

import fakeredis
import pytest
import redis

from config import listen_lifecycle_epoch as config
from database import conversation_epoch as epoch
from routers.listen import lifecycle_epoch

UID, CID = 'uid-1', 'conv-1'
T0 = datetime(2026, 12, 3, 1, 0, tzinfo=timezone.utc)
READ_LAG = 0.01  # the socket's Firestore read follows its epoch read; detection is that read
POLL = config.POLL_SECONDS + READ_LAG
LOST_BOUND = config.FALLBACK_SECONDS + config.POLL_SECONDS
PENDING_SECONDS = config.PENDING_MILLISECONDS / 1000
HORIZON = 300.0


class _Redis:
    """fakeredis whose bump script raises while ``lost`` is set."""

    def __init__(self) -> None:
        self.inner = fakeredis.FakeRedis(server=fakeredis.FakeServer())
        self.lost = False
        self._script = self.inner.register_script(epoch._BUMP_SCRIPT)

    def script(self, keys, args):
        if self.lost:
            raise redis.exceptions.ConnectionError('bump lost')
        return self._script(keys=keys, args=args)

    def set(self, *args, **kwargs):
        return self.inner.set(*args, **kwargs)

    def pipeline(self, transaction=False):
        return self.inner.pipeline(transaction=transaction)


@pytest.fixture
def fake(monkeypatch):
    client = _Redis()
    monkeypatch.setattr(epoch, '_redis', lambda: client)
    monkeypatch.setattr(epoch, '_bump_script', lambda: client.script)
    monkeypatch.setenv(config.LISTEN_LIFECYCLE_EPOCH_ENV, 'on')
    epoch.POD_PROBE.reset()
    yield client
    epoch.POD_PROBE.reset()


class _Timeline:
    def __init__(self, client: _Redis) -> None:
        self.client = client
        self.row = {'id': CID, 'status': 'in_progress', 'listen_batch_producer': {'token': 't0'}}
        self.queue: list = []
        self.seq = itertools.count()
        self.state = None
        self.reads: list[float] = []
        self.commits: dict[str, float] = {}
        self.pre_landed_at: float | None = None
        for k in range(int(HORIZON // config.POLL_SECONDS) + 1):
            self._at(k * config.POLL_SECONDS, self._tick)

    def _at(self, t, fn, *args):
        heapq.heappush(self.queue, (t, next(self.seq), fn, args))

    def writer(self, name, *, pre, commit, post=None, change, lose=()):
        """One writer: pre-bump, commit (the authoritative change), post-bump at ``post``."""
        post = commit if post is None else post
        assert pre <= commit <= post
        handle = epoch.bump_conversation_epoch(UID, CID, writer=epoch.EpochWriter.STATUS_TRANSITION)
        self._at(pre, self._bump, handle.__enter__, 'pre' in lose)
        self._at(commit, self._commit, name, change)
        self._at(post, self._bump, lambda: handle.__exit__(None, None, None), 'post' in lose)

    def _bump(self, now, step, lost):
        self.client.lost = lost
        try:
            step()
        finally:
            self.client.lost = False
        if step.__name__ == '__enter__' and not lost:
            self.pre_landed_at = now  # each landed pre-bump refreshes the pending set's PX

    def _commit(self, now, name, change):
        change(self.row)
        self.commits[name] = now

    def _expire_pending(self, now):
        # fakeredis expires on wall time; the timeline applies the pending set's PX on its own clock.
        if self.pre_landed_at is not None and now - self.pre_landed_at >= PENDING_SECONDS:
            self.client.inner.delete(epoch.pending_key(UID, CID))
            self.pre_landed_at = None

    def _tick(self, now):
        self._expire_pending(now)
        observation = epoch.tick(UID, CID)
        at = T0 + timedelta(seconds=now)
        if lifecycle_epoch.reread_reason(self.state, CID, observation, at) is not None:
            self._at(now + READ_LAG, self._read, observation, at)

    def _read(self, now, observation, at):
        self.reads.append(now)
        self.state = lifecycle_epoch.bound(CID, observation, at, dict(self.row))

    def run(self) -> dict[str, float]:
        while self.queue:
            now, _, fn, args = heapq.heappop(self.queue)
            fn(now, *args)
        return {name: min(r for r in self.reads if r >= at) - at for name, at in self.commits.items()}


def _finalize(row):
    row['status'] = 'processing'


def _takeover(row):
    row['listen_batch_producer'] = {'token': 'other-socket'}


def _interleavings():
    """Every order of A's and B's pre < commit < post: C(6, 3) = 20."""
    for slots in itertools.combinations(range(6), 3):
        yield tuple('A' if i in slots else 'B' for i in range(6))


def _schedule(timeline, order, start, gap, lose_a=()):
    times: dict[str, list[float]] = {'A': [], 'B': []}
    for i, who in enumerate(order):
        times[who].append(start + i * gap)
    (a_pre, a_commit, a_post), (b_pre, b_commit, b_post) = times['A'], times['B']
    timeline.writer('A', pre=a_pre, commit=a_commit, post=a_post, change=_finalize, lose=lose_a)
    timeline.writer('B', pre=b_pre, commit=b_commit, post=b_post, change=_takeover)


# start: just after a tick's epoch read (before its Firestore read), mid-interval, just before a tick.
# gap 0.003 puts all six steps inside one epoch-read-to-row-read window; 4.3 spreads them over 22 s.
_STARTS = (10.004, 12.5, 14.999)
_GAPS = (0.003, 1.7, 4.3)


@pytest.mark.parametrize('order', list(_interleavings()), ids='-'.join)
def test_overlapping_writers_with_delivered_bumps_are_detected_within_the_poll(fake, order):
    for start, gap in itertools.product(_STARTS, _GAPS):
        fake.inner.flushall()
        epoch.POD_PROBE.reset()
        delays = _Timeline(fake)
        _schedule(delays, order, start, gap)
        result = delays.run()
        assert result['A'] <= POLL and result['B'] <= POLL, (start, gap, result)


@pytest.mark.parametrize('lose_a', [('pre',), ('post',), ('pre', 'post')], ids='+'.join)
@pytest.mark.parametrize('order', list(_interleavings()), ids='-'.join)
def test_a_writer_losing_bumps_never_delays_an_overlapping_writer(fake, order, lose_a):
    """A's lost pre-bump must not let A's post-bump release B's pending mark (B stays at 5 s)."""
    for start, gap in itertools.product(_STARTS, _GAPS):
        fake.inner.flushall()
        epoch.POD_PROBE.reset()
        timeline = _Timeline(fake)
        _schedule(timeline, order, start, gap, lose_a=lose_a)
        result = timeline.run()
        assert result['B'] <= POLL, (start, gap, result)
        a_bound = POLL if 'pre' not in lose_a else LOST_BOUND
        assert result['A'] <= a_bound, (start, gap, result)


@pytest.mark.parametrize('delay', [0, 0.5, 4.99, 5, 12.3, 29, 44, 58, 75])
def test_delayed_post_bump_is_detected_within_the_poll_from_the_commit(fake, delay):
    timeline = _Timeline(fake)
    timeline.writer('A', pre=6.0, commit=7.0, post=7.0 + delay, change=_finalize)
    assert timeline.run()['A'] <= POLL


def test_lost_post_bump_is_detected_within_the_poll_while_pending_is_live(fake):
    timeline = _Timeline(fake)
    timeline.writer('A', pre=6.0, commit=7.0, change=_finalize, lose=('post',))
    assert timeline.run()['A'] <= POLL


@pytest.mark.parametrize('delay', [0, 3, 12.3, 29, 44, None])
def test_lost_pre_bump_is_bounded_by_the_post_or_the_fallback(fake, delay):
    timeline = _Timeline(fake)
    lose = ('pre',) if delay is not None else ('pre', 'post')
    timeline.writer('A', pre=6.0, commit=7.0, post=7.0 + (delay or 0), change=_finalize, lose=lose)
    detected = timeline.run()['A']
    bound = LOST_BOUND if delay is None else min(delay + POLL, LOST_BOUND)
    assert detected <= bound


@pytest.mark.parametrize('commit_at', [6.01, 8.0, 9.99, 10.009, 10.011, 13.0, 30.02, 34.99])
def test_both_bumps_lost_is_detected_by_the_fallback_within_35_seconds(fake, commit_at):
    timeline = _Timeline(fake)
    timeline.writer('A', pre=6.0, commit=commit_at, change=_finalize, lose=('pre', 'post'))
    detected = timeline.run()['A']
    assert POLL < detected <= LOST_BOUND


@pytest.mark.parametrize('delay', [0, 10, 40, None])
def test_commit_slower_than_the_pending_ttl_is_bounded_by_the_fallback(fake, delay):
    timeline = _Timeline(fake)
    lose = ('post',) if delay is None else ()
    commit = 6.0 + PENDING_SECONDS + 10
    timeline.writer('A', pre=6.0, commit=commit, post=commit + (delay or 0), change=_finalize, lose=lose)
    detected = timeline.run()['A']
    assert detected <= (LOST_BOUND if delay is None else min(delay + POLL, LOST_BOUND))


def test_a_stale_writer_past_the_pending_ttl_does_not_release_a_live_writer(fake):
    """A's pending mark expired before its commit; B pre-bumps, then A's post must not clear B."""
    timeline = _Timeline(fake)
    timeline.writer('A', pre=6.0, commit=75.0, post=75.5, change=_takeover)
    timeline.writer('B', pre=70.0, commit=81.0, post=100.0, change=_finalize)
    result = timeline.run()
    assert result['B'] <= POLL
    assert result['A'] <= POLL  # its post-bump changes the counter
