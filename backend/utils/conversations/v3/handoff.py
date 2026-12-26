"""Where the next stage of an account's conversation work runs.

A builder task used to do everything for an account in one Cloud Tasks slot: grouping with the outline
and title, then every owed summary with its derived effects, memory extraction included. The work is
three stages, each one function (``service.reconcile`` up to its commit, ``service.summarise``,
``memory.extract``). This module is the one place that decides, after a stage, whether the next one runs
now in the same task or is enqueued to its own queue:

    lane         summary                              memory
    background   enqueue conversations-v3-summary     enqueue conversations-v3-memory
    user         run now, in the same task            enqueue conversations-v3-memory

The ``user`` lane is a wake that carries a user's End; it travels on ``conversations-v3-user`` regardless of
``stage_queues`` so it does not wait behind automatic work. Which queue an enqueued summary takes is
``summary_queue``: a user-ended conversation's goes to the user queue, the rewrite of an automatic conversation's
summary (late speech joined a conversation that already had one) to the lowest-priority queue,
``conversations-v3-memory``, and a first summary to ``conversations-v3-summary``. Queue names are the builder
queue's name (``CONVERSATIONS_V3_TASKS_QUEUE``) plus a suffix (``triggers.queue``), so no deployment needs a new
setting.

Rollout switch ``stage_queues`` (config/reliability_experiments.py), per account. It is read here and
nowhere else. Off, every cell of the table is "run now", which is the behaviour before the split. The task
handlers never read it: they do whatever a conversation owes, so an account can be switched either way
with work in flight. An enqueue that fails, a queue that does not exist yet included, runs the stage now
and is counted (``omi_fallback_total{component="conversations_v3",from_mode="stage_queue"}``).
"""

import logging

from config import reliability_experiments
from utils.conversations.v3 import metrics
from utils.executors import db_executor, run_blocking
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

FLAG = reliability_experiments.STAGE_QUEUES_FLAG_KEY

BACKGROUND, USER = 'background', 'user'
SUMMARY, MEMORY = 'summary', 'memory'
RUN, ENQUEUE = 'run', 'enqueue'

INLINE = {
    (BACKGROUND, SUMMARY): RUN,
    (BACKGROUND, MEMORY): RUN,
    (USER, SUMMARY): RUN,
    (USER, MEMORY): RUN,
}
STAGED = {
    (BACKGROUND, SUMMARY): ENQUEUE,
    (BACKGROUND, MEMORY): ENQUEUE,
    (USER, SUMMARY): RUN,
    (USER, MEMORY): ENQUEUE,
}

# What each queue carries: first summaries, the work nobody waits for (memory extraction and rewrites of
# automatic conversations' summaries), and the user lane (builder wakes that carry an End, and user-ended
# conversations' summaries). The suffix is added to the builder queue's name (triggers.queue), so staging's
# prefixed queues and a renamed builder queue follow.
SUFFIXES = {SUMMARY: '-summary', MEMORY: '-memory', USER: '-user'}


def staged(uid) -> bool:
    """Whether this account's stages run on their own queues. The only read of the rollout switch."""
    return reliability_experiments.enabled(FLAG, uid)


def step(uid, lane, stage) -> str:
    """``RUN`` or ``ENQUEUE`` for the stage that follows on this lane."""
    return (STAGED if staged(uid) else INLINE)[(lane, stage)]


def summary_queue(*, user_ended, rewrite) -> str:
    """Which queue (a ``SUFFIXES`` key) carries one conversation's summary task.

    A user is waiting for a conversation they ended, first summary or rewrite. Nobody waits for the
    rewrite of an automatic conversation: it already shows a summary, so it yields to first summaries and
    shares the queue of the other work nobody waits for.
    """
    if user_ended:
        return USER
    return MEMORY if rewrite else SUMMARY


def wake_lane(uid, *, user_end) -> str:
    """The lane a builder wake travels on: ``USER`` for a user's End, ``BACKGROUND`` otherwise."""
    del uid
    return USER if user_end else BACKGROUND


def fell_back(what, error) -> None:
    """An enqueue failed and the work stays where it was: count it, never raise."""
    logger.warning('event=v3_stage_handoff stage=%s outcome=inline exception_type=%s', what, type(error).__name__)
    record_fallback(
        component='conversations_v3',
        from_mode='stage_queue',
        to_mode='inline',
        reason='enqueue_failed',
        outcome='recovered',
    )


async def hand_off(uid, lane, stage, *, enqueue, run) -> str:
    """Start the next stage: enqueue it when the table says so, else run it in this task.

    ``enqueue`` is a blocking callable that creates the stage's named task (a refused duplicate name
    counts as enqueued: a task for exactly this work exists). ``run`` is a coroutine function that does
    the stage. Returns ``ENQUEUE``, or what ``run`` returned.
    """
    mode = RUN
    if step(uid, lane, stage) == ENQUEUE:
        try:
            await run_blocking(db_executor, enqueue)
            metrics.safe_metric(lambda: metrics.STAGE_HANDOFFS.labels(stage, ENQUEUE).inc())
            return ENQUEUE
        except Exception as error:
            fell_back(stage, error)
            mode = 'run_after_refused_enqueue'
    metrics.safe_metric(lambda: metrics.STAGE_HANDOFFS.labels(stage, mode).inc())
    return await run()
