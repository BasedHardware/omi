"""The lanes and queues of the conversations v3 builder's tasks.

A builder task groups an account, then writes the summaries it owes with their derived effects, memory
extraction included, in the same task. A wake that carries a user's End travels on ``conversations-v3-user``
so it does not wait behind automatic work; every other wake travels on the builder queue.

Two stages also have tasks of their own. A deferred summary that a person opened goes to ``summary_queue``
(``triggers.enqueue_summary``), and memory extraction owed again after a speaker relabel goes to
``conversations-v3-memory`` (``triggers.enqueue_memory``). Queue names are the builder queue's name
(``CONVERSATIONS_V3_TASKS_QUEUE``) plus a suffix (``triggers.queue``), so no deployment needs a new setting.
"""

import logging

from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

BACKGROUND, USER = 'background', 'user'
SUMMARY, MEMORY = 'summary', 'memory'

# What each queue carries: first summaries, the work nobody waits for (memory extraction and rewrites of
# automatic conversations' summaries), and the user lane (builder wakes that carry an End, and user-ended
# conversations' summaries). The suffix is added to the builder queue's name (triggers.queue), so staging's
# prefixed queues and a renamed builder queue follow.
SUFFIXES = {SUMMARY: '-summary', MEMORY: '-memory', USER: '-user'}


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
