"""Caller intent and one shared Flex window for conversation notes."""

from contextlib import contextmanager
from contextvars import ContextVar
from time import monotonic

from prometheus_client import Counter

from config import demand_processing
from config.llm_spend import background_flex_retry_enabled
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.llm import background_flex, flex_skip
from utils.observability.reasons import FlexSkipReason
from utils.other.request_deadline import request_deadline_absolute

FEATURE = 'conv_structure'
MAX_SECONDS = 110
TRANSPORT_SECONDS = 5
# Gateway requires 40s Standard plus a useful 12s Flex attempt.
MIN_BUDGET_MS = 52_000
REQUESTS = Counter(
    'omi_structure_flex_requests_total',
    'Managed structure payloads by caller, tool use and presence of a scoped Flex budget',
    ['source', 'kind', 'budget'],
)
_source = ContextVar('structure_flex_source', default='unscoped')
# Why notes outside the scoped window stay on Standard. A call no notes step scoped is somebody waiting.
_skip: ContextVar[FlexSkipReason] = ContextVar('structure_flex_skip', default=FlexSkipReason.WAITED)
_background_close = ContextVar('background_close', default=False)
_agent_deadline: ContextVar[float | None] = ContextVar('notes_flex_deadline', default=None)


@contextmanager
def background_close(eligible: bool):
    token = _background_close.set(eligible)
    try:
        yield
    finally:
        _background_close.reset(token)


@contextmanager
def notes_scope(uid, closed_at, trigger, *, outbox: bool, waited: bool):
    """Start at the notes seam, after speaker resolution and other pre-model work.

    A keyed finalization notes operation qualifies like any other background close: the gateway runs its
    Flex attempt and its one Standard fallback inside the single claimed operation.
    """
    capture = trigger is ProcessingTrigger.CAPTURE_END and _background_close.get()
    sync = trigger is ProcessingTrigger.SYNC_UPDATE and outbox
    # The demand scheduler consumes its promotion record before processing.
    # Keep those owners realtime, including open/chat wakes.
    skip = None
    if not (capture or sync) or waited:
        skip = FlexSkipReason.WAITED
    elif request_deadline_absolute() is not None:
        skip = FlexSkipReason.REQUEST_DEADLINE
    elif demand_processing.enabled(uid):
        skip = FlexSkipReason.WAITED
    if skip is not None:
        skip_token = _skip.set(skip)
        try:
            yield
        finally:
            _skip.reset(skip_token)
        return
    skip_token = _skip.set(FlexSkipReason.PASS_BUDGET_LOW)
    token = _source.set('close' if capture else 'sync')
    try:
        with background_flex.background_flex(
            closed_at, features=frozenset({FEATURE}), max_seconds=MAX_SECONDS, after_deadline=True
        ):
            yield
    finally:
        _source.reset(token)
        _skip.reset(skip_token)


@contextmanager
def agent_window(force_submit_after_seconds: float):
    """Keep the forced submit interval available even if an investigative turn stalls."""
    token = _agent_deadline.set(monotonic() + force_submit_after_seconds - TRANSPORT_SECONDS)
    try:
        yield
    finally:
        _agent_deadline.reset(token)


def budget_ms() -> int:
    remaining = background_flex.budget_ms(FEATURE)
    deadline = _agent_deadline.get()
    if deadline is not None:
        remaining = min(remaining, int((deadline - monotonic()) * 1000))
    # A short header would truncate the Standard turn, including the one-shot fallback.
    return remaining if remaining >= MIN_BUDGET_MS else 0


def request_budget_ms(*, tools: bool) -> int:
    budget = budget_ms()
    REQUESTS.labels(_source.get(), 'tools' if tools else 'one_shot', 'sent' if budget else 'absent').inc()
    if not budget and background_flex_retry_enabled():
        reason = _skip.get()
        # The scope still had room: the agent's forced-submit interval is what closed the window.
        if tools and background_flex.budget_ms(FEATURE) >= MIN_BUDGET_MS:
            reason = FlexSkipReason.TOOL_TURN
        flex_skip.record_feature(FEATURE, reason)
    return budget
