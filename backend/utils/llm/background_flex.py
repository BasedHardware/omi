"""Declare Flex budget only at a durable background caller, before model dispatch."""

from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from time import monotonic

from config.llm_spend import background_flex_retry_enabled

BUDGET_HEADER = 'X-Omi-Background-Flex-Budget-Ms'
SUMMARY_BUDGET_HEADER = 'X-Omi-Background-Summary-Flex-Budget-Ms'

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


@contextmanager
def background_flex(
    closed_at: datetime | None,
    *,
    features: frozenset[str],
    max_seconds: float = MAX_WORKER_SECONDS,
    after_deadline: bool = False,
):
    """Scope a Flex budget of at most ``max_seconds`` that keeps close + 2h publishable.

    With ``after_deadline``, a conversation already past close + 2h has no publication deadline left to
    protect, so only ``max_seconds`` bounds its budget; without it, that conversation gets no Flex.
    """
    deadline = None
    if background_flex_retry_enabled() and isinstance(closed_at, datetime) and closed_at.tzinfo is not None:
        seconds = max_seconds
        remaining = (closed_at + timedelta(hours=2) - datetime.now(timezone.utc)).total_seconds()
        if remaining > 0 or not after_deadline:
            seconds = min(seconds, remaining - _PUBLICATION_RESERVE_SECONDS)
        deadline = (monotonic() + seconds, features)
    token = _deadline.set(deadline)
    try:
        yield
    finally:
        _deadline.reset(token)


@contextmanager
def cleared():
    """No Flex budget inside: for work queued from a scope that is not part of it (copied contexts inherit it)."""
    token = _deadline.set(None)
    try:
        yield
    finally:
        _deadline.reset(token)


def budget_ms(feature: str) -> int:
    scope = _deadline.get()
    if scope is None or feature not in scope[1]:
        return 0
    remaining = max(0, int((scope[0] - monotonic()) * 1000))
    return remaining if remaining >= _MIN_BUDGET_MS.get(feature, 0) else 0
