"""Caller intent and one shared Flex window for conversation notes."""

from contextlib import contextmanager
from contextvars import ContextVar
from time import monotonic

from prometheus_client import Counter

from config import demand_processing
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.llm import background_flex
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
def notes_scope(uid, closed_at, trigger, *, outbox: bool, waited: bool, single_dispatch: bool = False):
    """Start at the notes seam, after speaker resolution and other pre-model work."""
    capture = trigger is ProcessingTrigger.CAPTURE_END and _background_close.get()
    sync = trigger is ProcessingTrigger.SYNC_UPDATE and outbox
    # The demand scheduler consumes its promotion record before processing.
    # Keep those owners realtime, including open/chat wakes.
    if (
        not (capture or sync)
        or single_dispatch
        or waited
        or request_deadline_absolute() is not None
        or demand_processing.enabled(uid)
    ):
        yield
        return
    token = _source.set('close' if capture else 'sync')
    try:
        with background_flex.background_flex(
            closed_at, features=frozenset({FEATURE}), max_seconds=MAX_SECONDS, after_deadline=True
        ):
            yield
    finally:
        _source.reset(token)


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
    return budget
