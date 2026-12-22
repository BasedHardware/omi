"""Queue lanes of the conversations-v3 builder.

A builder task groups an account, titles it, writes every owed summary and extracts memories in one Cloud
Tasks slot. A wake that carries a user's End travels on ``conversations-v3-user`` so it does not wait behind
automatic work. Memory extraction owed outside a summary pass (a speaker-label rerun) goes to
``conversations-v3-memory``. Queue names are the builder queue's name (``CONVERSATIONS_V3_TASKS_QUEUE``) plus a
suffix (``triggers.queue``), so no deployment needs a new setting.
"""

import logging

from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

BACKGROUND, USER = 'background', 'user'
SUMMARY, MEMORY = 'summary', 'memory'

SUFFIXES = {MEMORY: '-memory', USER: '-user'}


def wake_lane(*, user_end) -> str:
    """The lane a builder wake travels on: ``USER`` for a user's End, ``BACKGROUND`` otherwise."""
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
