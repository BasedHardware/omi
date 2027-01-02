"""Declare Flex budget only at a durable background caller, before model dispatch."""

import os
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from time import monotonic

from config.llm_spend import background_flex_retry_enabled, background_outline_flex_enabled
from utils.llm import flex_skip
from utils.observability.reasons import FlexSkipReason
from utils.other.request_deadline import request_deadline_absolute

BUDGET_HEADER = 'X-Omi-Background-Flex-Budget-Ms'
SUMMARY_BUDGET_HEADER = 'X-Omi-Background-Summary-Flex-Budget-Ms'
# Kill switch for Flex on async jobs with no conversation deadline (desktop extraction and
# maintenance, the daily recap cron). off/false/0/no sends those calls Standard again.
ASYNC_JOB_FLEX_SWITCH = 'OMI_ASYNC_JOB_FLEX'

# These sync call sites borrow a shared worker. Stay inside its existing 60s
# limit, leave 3s for gateway transport, and share one deadline across calls.
MAX_WORKER_SECONDS = 57
_PUBLICATION_RESERVE_SECONDS = 15
# Memory extraction's model calls (L1, external-text extraction, observation intake) share one scope.
MEMORY_FEATURES = frozenset({'memory_l1', 'memories', 'memory_l2'})
# A later call in a shared scope gets no budget below its gateway Standard reserve: the gateway would cut
# its Standard call at the remaining budget instead of the call's own timeout (llm_gateway executor reserves).
_MIN_BUDGET_MS = {'memory_l1': 24_000, 'memories': 20_000, 'memory_l2': 20_000}
_deadline: ContextVar[tuple[float, frozenset[str]] | None] = ContextVar('background_flex_deadline', default=None)
# Why the current scope opened without a budget, for the Flex skip counter.
_declined: ContextVar[tuple[FlexSkipReason, frozenset[str]] | None] = ContextVar(
    'background_flex_declined', default=None
)
_job_budget: ContextVar[tuple[int, frozenset[str]] | None] = ContextVar('background_flex_job_budget', default=None)


@contextmanager
def background_flex(
    closed_at: datetime | None,
    *,
    features: frozenset[str],
    max_seconds: float = MAX_WORKER_SECONDS,
    after_deadline: bool = False,
    declined: FlexSkipReason = FlexSkipReason.WAITED,
):
    """Scope a Flex budget of at most ``max_seconds`` that keeps close + 2h publishable.

    With ``after_deadline``, a conversation already past close + 2h has no publication deadline left to
    protect, so only ``max_seconds`` bounds its budget; without it, that conversation gets no Flex.
    ``declined`` is the skip reason recorded for calls in a scope opened without a ``closed_at``.
    """
    deadline = None
    if background_flex_retry_enabled() and isinstance(closed_at, datetime) and closed_at.tzinfo is not None:
        seconds = max_seconds
        remaining = (closed_at + timedelta(hours=2) - datetime.now(timezone.utc)).total_seconds()
        if remaining > 0 or not after_deadline:
            seconds = min(seconds, remaining - _PUBLICATION_RESERVE_SECONDS)
        deadline = (monotonic() + seconds, features)
    token = _deadline.set(deadline)
    declined_token = _declined.set((declined, features) if deadline is None else None)
    try:
        yield
    finally:
        _declined.reset(declined_token)
        _deadline.reset(token)


@contextmanager
def cleared():
    """Keep queued work outside the shared deadline when the worker copies the caller's context."""
    token = _deadline.set(None)
    try:
        yield
    finally:
        _deadline.reset(token)


def async_job_flex_enabled() -> bool:
    return background_flex_retry_enabled() and os.getenv(ASYNC_JOB_FLEX_SWITCH, 'on').strip().lower() not in {
        'off',
        'false',
        '0',
        'no',
    }


@contextmanager
def job_flex(*, features: frozenset[str], max_seconds: float):
    """Give each matching request a fresh ``max_seconds`` Flex budget, counted from when it is built.

    Durable jobs have no publication deadline, so slow preparation before the model call must not
    shrink the gateway deadline below the lane's Standard reserve.
    """
    scope = (int(max_seconds * 1000), features) if async_job_flex_enabled() else None
    token = _job_budget.set(scope)
    try:
        yield
    finally:
        _job_budget.reset(token)


# The cron daily recap's one daily_summary call: under the feature's 60s client timeout, so
# Flex gets what is left after the gateway lane's Standard reserve.
DAILY_RECAP_FLEX_SECONDS = 55.0
DAILY_RECAP_FLEX_FEATURES = frozenset({'daily_summary'})


def daily_recap_flex():
    return job_flex(features=DAILY_RECAP_FLEX_FEATURES, max_seconds=DAILY_RECAP_FLEX_SECONDS)


def budget_ms(feature: str) -> int:
    job = _job_budget.get()
    if job is not None and feature in job[1]:
        return job[0]
    scope = _deadline.get()
    if scope is None or feature not in scope[1]:
        return 0
    remaining = max(0, int((scope[0] - monotonic()) * 1000))
    if feature in {'conv_action_items', 'conv_app_result'}:
        if request_deadline_absolute() is not None or not background_outline_flex_enabled():
            return 0
        # Leave 3s for transport inside 30s/60s callers. Do not send a short header
        # that could shrink an ordinary Standard call without room for a Flex try.
        minimum, cap = (26_000, 27_000) if feature == 'conv_action_items' else (52_000, 57_000)
        return min(remaining, cap) if remaining > minimum else 0
    return remaining if remaining >= _MIN_BUDGET_MS.get(feature, 0) else 0


def _skip_reason(feature: str) -> FlexSkipReason:
    bounded = request_deadline_absolute() is not None
    scope = _deadline.get()
    if scope is not None and feature in scope[1]:
        if bounded and feature in {'conv_action_items', 'conv_app_result'}:
            return FlexSkipReason.REQUEST_DEADLINE
        return FlexSkipReason.PASS_BUDGET_LOW
    declined = _declined.get()
    if declined is not None and feature in declined[1]:
        return declined[0]
    # No background owner declared a window: somebody is waiting for this call.
    return FlexSkipReason.REQUEST_DEADLINE if bounded else FlexSkipReason.WAITED


def request_budget_ms(feature: str) -> int:
    """The budget for one outgoing request, counting why an eligible lane gets none."""
    budget = budget_ms(feature)
    # Builder outlines carry their own header and are counted at the route decision (v3.metrics.outline_routed).
    if not budget and feature != 'conversation_v3_outline' and background_flex_retry_enabled():
        flex_skip.record_feature(feature, _skip_reason(feature))
    return budget
