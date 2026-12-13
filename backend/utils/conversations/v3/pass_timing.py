"""Where one builder pass chain spends its wall-clock time. Measurement only: nothing reads it back.

``measured`` wraps ``service.reconcile``. The outermost call starts a clock, the pass calls ``mark`` as each
stage ends, and the wrapper observes the seconds of every stage that ran plus the whole chain. A follow-up
pass of the same chain (``_pass``, ``_seed_ceiling``) adds to the same clock, so a stage's value is the sum
over the chain, like ``omi_conversations_v3_reconcile_billed_writes``.

Stages, in order: ``lease`` (experiment warm-up, back-off read, lease claim), ``load`` (recordings and
stored conversations), ``stretch`` (owner End cuts, grouping into stretches), ``outline`` (the outline
model calls and their stored copies), ``plan`` (rows planned, existing ids adopted), ``commit``,
``after`` (wakes, settlement, the live title call), ``summaries`` (owed summaries written or handed off in
this task) and ``tail`` (the lease release, the pending check, the next wake; the pass marks it before a
follow-up pass starts, and the wrapper adds whatever follows the last mark). A stage a pass never reached is
not observed.

A chain of ``SLOW_SECONDS`` or longer also writes one log line with every stage, so a slow pass can be
explained from the logs; the account appears only as its hashed tag.
"""

import logging
import time
from contextvars import ContextVar
from functools import wraps

from utils.conversations.v3 import handoff, metrics

logger = logging.getLogger(__name__)

SLOW_SECONDS = 10.0
STAGES = ('lease', 'load', 'stretch', 'outline', 'plan', 'commit', 'after', 'summaries', 'tail')

_clock: ContextVar = ContextVar('conversations_v3_pass_clock', default=None)


class _Clock:
    def __init__(self):
        self.started = self.last = time.monotonic()
        self.stages = {}
        self.passes = 0

    def mark(self, stage):
        now = time.monotonic()
        self.stages[stage] = self.stages.get(stage, 0.0) + now - self.last
        self.last = now


def mark(stage):
    """The stage that just ended. A no-op outside a measured pass; never raises into the pass."""
    clock = _clock.get()
    if clock is not None:
        metrics.safe_metric(lambda: clock.mark(stage))


def caller_of(kwargs):
    if kwargs.get('derive'):
        return 'backfill'
    if kwargs.get('on_open'):
        return 'on_open'
    return 'user' if kwargs.get('lane') == handoff.USER else 'builder'


def _finish(clock, caller, outcome, uid):
    clock.mark('tail')
    total = clock.last - clock.started
    for stage, seconds in clock.stages.items():
        metrics.PASS_STAGE_SECONDS.labels(caller, stage).observe(seconds)
    metrics.PASS_STAGE_SECONDS.labels(caller, 'total').observe(total)
    if total >= SLOW_SECONDS:
        logger.info(
            'event=v3_pass_timing caller=%s outcome=%s owner=%s passes=%d total_ms=%d %s',
            caller,
            outcome,
            metrics.owner_tag(uid),
            clock.passes,
            total * 1000,
            ' '.join(f'{stage}_ms={int(clock.stages[stage] * 1000)}' for stage in STAGES if stage in clock.stages),
        )


def measured(run):
    @wraps(run)
    async def timed(uid, *args, **kwargs):
        clock = _clock.get()
        if clock is not None:  # A follow-up pass of the chain the outer call is timing.
            clock.passes += 1
            return await run(uid, *args, **kwargs)
        clock = _Clock()
        clock.passes = 1
        reset = _clock.set(clock)
        outcome = 'raised'
        try:
            outcome = await run(uid, *args, **kwargs)
            return outcome
        finally:
            _clock.reset(reset)
            metrics.safe_metric(lambda: _finish(clock, caller_of(kwargs), outcome, uid))

    return timed
