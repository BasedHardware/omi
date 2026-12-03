"""Declare Flex budget only at a durable background caller, before model dispatch."""

from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from time import monotonic

from prometheus_client import Counter

from config.llm_spend import background_flex_retry_enabled

BUDGET_HEADER = 'X-Omi-Background-Flex-Budget-Ms'
FINALIZATION_FEATURES = frozenset({'conv_structure', 'memory_l1'})
SCOPED_FEATURES = FINALIZATION_FEATURES | {'conversation_v3_summary'}
ARM_HEADER = 'X-Omi-Live-Close-Flex-Arm'
BACKEND_BUDGET_TOTAL = Counter(
    'omi_background_flex_budget_total',
    'Finalization gateway payloads by caller path and budget disposition',
    ['feature', 'path', 'attempt', 'arm', 'outcome'],
)
_call: ContextVar[tuple[str, str, str] | None] = ContextVar('background_flex_call', default=None)
_worker_deadline: ContextVar[float | None] = ContextVar('background_flex_worker_deadline', default=None)
_background_only: ContextVar[Callable[[], bool] | None] = ContextVar('background_flex_background_only', default=None)


@contextmanager
def finalization_call(
    path: str,
    *,
    retry: bool,
    arm: str | None = None,
    worker_deadline: float | None = None,
    background_only: Callable[[], bool] | None = None,
):
    arm_label = arm if arm in ('control', 'treatment') else 'none'
    call_token = _call.set((path, 'retry' if retry else 'first', arm_label))
    worker_token = _worker_deadline.set(worker_deadline)
    guard_token = _background_only.set(background_only)
    try:
        yield
    finally:
        _background_only.reset(guard_token)
        _worker_deadline.reset(worker_token)
        _call.reset(call_token)


# These sync call sites borrow a shared worker. Stay inside its existing 60s
# limit, leave 3s for gateway transport, and share one deadline across calls.
_MAX_WORKER_SECONDS = 57
_PUBLICATION_RESERVE_SECONDS = 15
_deadline: ContextVar[tuple[float, frozenset[str]] | None] = ContextVar('background_flex_deadline', default=None)


@contextmanager
def background_flex(closed_at: datetime | None, *, features: frozenset[str]):
    deadline = None
    if background_flex_retry_enabled() and isinstance(closed_at, datetime) and closed_at.tzinfo is not None:
        remaining = (closed_at + timedelta(hours=2) - datetime.now(timezone.utc)).total_seconds()
        now = monotonic()
        expires = now + min(remaining - _PUBLICATION_RESERVE_SECONDS, _MAX_WORKER_SECONDS)
        worker_deadline = _worker_deadline.get()
        if worker_deadline is not None:
            expires = min(expires, worker_deadline - _PUBLICATION_RESERVE_SECONDS)
        deadline = (expires, features)
    token = _deadline.set(deadline)
    try:
        yield
    finally:
        _deadline.reset(token)


def _budget(feature: str) -> tuple[int, str]:
    scope = _deadline.get()
    if scope is None or feature not in scope[1]:
        return 0, 'no_scope'
    guard = _background_only.get()
    if guard is not None and not guard():
        return 0, 'foreground_or_unavailable'
    remaining = max(0, int((scope[0] - monotonic()) * 1000))
    return remaining, 'sent' if remaining else 'exhausted'


def budget_ms(feature: str) -> int:
    return _budget(feature)[0]


def gateway_headers(feature: str) -> dict[str, str]:
    budget, outcome = _budget(feature)
    headers = {BUDGET_HEADER: str(budget)} if budget else {}
    if feature in FINALIZATION_FEATURES:
        path, attempt, arm = _call.get() or ('other', 'unknown', 'none')
        BACKEND_BUDGET_TOTAL.labels(feature, path, attempt, arm, outcome).inc()
        if arm != 'none':
            headers[ARM_HEADER] = arm
    return headers
