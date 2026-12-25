"""Finish to Home on a virtual clock: which waits the product's timers add, and what is left for the models.

    python -m testing.pipeline_lab.finish_latency [--json]

The path is a pendant conversation ended in the app: sealed phone audio, one GPU unit, a user-lane builder pass,
Home. ``STAGES`` holds each stage's range with its basis: ``timer`` is a constant in the source, ``measured`` a
production figure, ``assumed`` a stated guess for a healthy, uncontended call. The delivery step is not a number: the
real ``summary_wake.wait``, ``summary_wake.publish`` and ``finish_push.events`` run over an in-memory pub/sub.

Three deliveries (``poll``: the 5 s page poll; ``wait``: today's held requests; ``push``: one held stream) cross two
servers (``today``: the timers as shipped; ``direct``: the same work with those timers replaced by a call). This is a
budget, not a forecast. It leaves out queues, retries and a busy account lock, which production has.
See docs/architecture/2026-12-22-finish-to-home-5s-physics-budget.md.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import selectors
import sys
from contextlib import ExitStack
from statistics import median, quantiles
from types import SimpleNamespace
from typing import Any, NamedTuple, Sequence
from unittest import mock

from database import redis_db
from utils.conversations.v3 import finish_push, summary_wake

UID, CID = 'lab-owner', 'lab-conversation'


class Stage(NamedTuple):
    name: str
    basis: str
    today: tuple[float, float]  # seconds, uniform
    direct: tuple[float, float]


STAGES = (
    Stage('phone cut, disk snapshot', 'assumed', (0.05, 0.30), (0.05, 0.30)),
    Stage('last sealed audio upload', 'assumed', (0.20, 0.60), (0.20, 0.60)),
    Stage('intake and record admission', 'assumed', (0.10, 0.30), (0.10, 0.30)),
    Stage('idle GPU lane poll', 'timer', (0.0, 10.0), (0.0, 0.0)),
    Stage('GPU transcription', 'measured', (0.41, 0.41), (0.41, 0.41)),
    Stage('commit wake settle', 'timer', (0.5, 0.5), (0.0, 0.0)),
    Stage('project text into the recording', 'assumed', (0.10, 0.30), (0.10, 0.30)),
    Stage('builder task dispatch', 'assumed', (0.10, 0.40), (0.10, 0.40)),
    Stage('builder load and plan', 'assumed', (0.20, 0.50), (0.20, 0.50)),
    Stage('outline model call', 'assumed', (0.80, 2.00), (0.80, 2.00)),
    Stage('commit the titled card', 'assumed', (0.10, 0.30), (0.10, 0.30)),
)
NOTES = Stage('notes model call and summary write', 'assumed', (3.0, 8.0), (3.0, 8.0))
LANE_POLL = next(stage for stage in STAGES if stage.name == 'idle GPU lane poll')
MODEL_STAGES = ('outline model call', 'notes model call and summary write')
ONE_WAY = 0.04  # assumed mobile one-way trip
READ = 0.05  # assumed detail or list read at the server
PAINT = 0.03  # two frames
PAGE_POLL = 5.0  # app/lib/pages/episodes/finished_capture_page.dart pollInterval
DELIVERIES = ('poll', 'wait', 'push')


# ---- a clock that jumps to the next timer -------------------------------------------------------------------


class _JumpingSelector(selectors.DefaultSelector):
    now = 0.0

    def select(self, timeout=None):
        if timeout is None:
            raise RuntimeError('nothing scheduled: the simulation is stuck')
        self.now += max(0.0, timeout)
        return super().select(0)


def run_virtual(main):
    """``asyncio.run`` where waiting costs no real time. ``main`` takes the loop's clock."""
    selector = _JumpingSelector()
    loop = asyncio.SelectorEventLoop(selector)
    loop.time = lambda: selector.now  # type: ignore[method-assign]
    try:
        return loop.run_until_complete(main(loop.time))
    finally:
        loop.close()


class _Bus:
    """The one channel these modules use, in memory."""

    def __init__(self):
        self.queues: list[asyncio.Queue] = []

    def publish(self, channel, data):
        for queue in self.queues:
            queue.put_nowait({'type': 'message', 'data': data})

    def pubsub(self):
        queue: asyncio.Queue = asyncio.Queue()
        self.queues.append(queue)

        class Subscription:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def subscribe(self, channel):
                pass

            async def get_message(self, ignore_subscribe_messages=False, timeout=None):
                if not ignore_subscribe_messages:
                    return {'type': 'subscribe'}
                try:
                    return await asyncio.wait_for(queue.get(), timeout)
                except asyncio.TimeoutError:
                    return None

        return Subscription()


# ---- the three clients --------------------------------------------------------------------------------------


async def _connected():
    return False


async def _poll(clock, read, phase, seen):
    """FinishedCapturePage: read on a timer, whatever the server did in between."""
    await asyncio.sleep(phase)
    while 'summary' not in seen:
        await asyncio.sleep(ONE_WAY + READ)
        row = await read()
        await asyncio.sleep(ONE_WAY)
        _show(row, clock, seen)
        await asyncio.sleep(PAGE_POLL - 2 * ONE_WAY - READ)


async def _wait(clock, read, phase, seen):
    """SummaryWaitAfterEnd: one held request for the outline, then one for the summary."""
    for until in ('outline', 'summary'):
        state = 'timeout'
        while state == 'timeout' or (until == 'summary' and state != 'ready'):
            await asyncio.sleep(ONE_WAY)
            row, state = await summary_wake.wait(UID, CID, read, _connected, until=until)
            await asyncio.sleep(READ + ONE_WAY)
        _show(row, clock, seen)


async def _push(clock, read, phase, seen):
    """One stream for both steps."""

    async def body():
        await asyncio.sleep(READ)
        return json.dumps(await read())

    await asyncio.sleep(ONE_WAY)
    async for frame in finish_push.events(UID, CID, read, body, _connected):
        if frame.startswith(('event: outline', 'event: summary')):
            _show(json.loads(frame.split('data: ', 1)[1]), clock, seen, late=ONE_WAY)


def _show(row, clock, seen, late=0.0):
    at = clock() + late + PAINT
    if row['tile_state'] in ('writing', 'done'):
        seen.setdefault('title', at)
    if row['tile_state'] == 'done':
        seen.setdefault('summary', at)


CLIENTS = {'poll': _poll, 'wait': _wait, 'push': _push}


# ---- one Finish ---------------------------------------------------------------------------------------------


def finish(delivery: str, server: str, seed: int, lanes: int = 1) -> dict[str, float]:
    """Seconds from the tap to the titled card and to the stored summary, as the client shows them.

    ``lanes`` idle GPU lanes poll independently and the first to wake takes the work."""
    rng = random.Random(seed)
    spans = {stage.name: rng.uniform(*getattr(stage, server)) for stage in (*STAGES, NOTES)}
    phase = rng.uniform(0, PAGE_POLL)
    others = [rng.uniform(*getattr(LANE_POLL, server)) for _ in range(lanes - 1)]
    spans[LANE_POLL.name] = min([spans[LANE_POLL.name], *others])
    seen: dict[str, float] = {}

    async def main(clock):
        bus = _Bus()
        row: dict[str, Any] = {'id': CID, 'v3_derived': True, 'tile_state': 'live', 'structured': {}}

        async def read():
            return json.loads(json.dumps(row))

        async def server_side():
            await asyncio.sleep(sum(spans[stage.name] for stage in STAGES))
            before = await read()
            row.update(tile_state='writing', structured={'title': 'Garden planning'})
            seen['title_stored'] = clock()
            summary_wake.publish_committed(UID, [row], {CID: before})
            await asyncio.sleep(spans[NOTES.name])
            row.update(tile_state='done')
            seen['summary_stored'] = clock()
            summary_wake.publish(UID, CID)

        async def redis():
            return bus

        with ExitStack() as patches:
            patches.enter_context(mock.patch.object(redis_db, 'r', bus))
            patches.enter_context(mock.patch.object(redis_db, 'get_async_redis_client', redis))
            for module in (summary_wake, finish_push):
                patches.enter_context(mock.patch.object(module, 'time', SimpleNamespace(monotonic=clock)))
            await asyncio.gather(server_side(), CLIENTS[delivery](clock, read, phase, seen))
        return seen

    env = {'OMI_ENV_STAGE': 'local'}
    with mock.patch.dict(os.environ, env), mock.patch.object(summary_wake, 'enabled', lambda uid: True):
        return run_virtual(main)


def _summary(values: Sequence[float]) -> dict[str, float]:
    return {'p50': round(median(values), 2), 'p95': round(quantiles(values, n=20)[-1], 2)}


def benchmark(samples: int = 400, lanes: int = 1) -> dict[str, Any]:
    """Every delivery on every server, over the same draws. One lane is the worst case for its poll."""
    result: dict[str, Any] = {}
    for server in ('today', 'direct'):
        for delivery in DELIVERIES:
            runs = [finish(delivery, server, seed, lanes) for seed in range(samples)]
            result[f'{server}/{delivery}'] = {
                'title': _summary([run['title'] for run in runs]),
                'summary': _summary([run['summary'] for run in runs]),
                'title_delivery': _summary([run['title'] - run['title_stored'] for run in runs]),
                'summary_delivery': _summary([run['summary'] - run['summary_stored'] for run in runs]),
            }
    return result


def model_budget(server: str, target: float = 5.0) -> float:
    """Median seconds a target leaves for model calls once every other stage and the push are paid."""
    other = sum(sum(getattr(stage, server)) / 2 for stage in STAGES if stage.name not in MODEL_STAGES)
    return round(target - other - READ - ONE_WAY - PAINT, 2)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or '').split('\n')[0])
    parser.add_argument('--json', action='store_true')
    parser.add_argument('--samples', type=int, default=400)
    parser.add_argument('--lanes', type=int, default=1, help='idle GPU lanes polling independently')
    args = parser.parse_args(argv)
    result = benchmark(args.samples, args.lanes)
    budgets = {server: model_budget(server) for server in ('today', 'direct')}
    if args.json:
        print(json.dumps({'arms': result, 'model_budget_s': budgets}, indent=2))
        return 0
    print('| server / delivery | titled card p50 / p95 | stored summary p50 / p95 | title delivery p50 / p95 |')
    print('|---|---:|---:|---:|')
    for arm, row in result.items():
        cells = [f"{row[key]['p50']} / {row[key]['p95']} s" for key in ('title', 'summary', 'title_delivery')]
        print(f'| {arm} | ' + ' | '.join(cells) + ' |')
    print(f"\nLeft for model calls inside 5 s at the median: today {budgets['today']} s, direct {budgets['direct']} s")
    return 0


if __name__ == '__main__':
    sys.exit(main())
