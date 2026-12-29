"""Cooperative deadline for a Cloud Tasks reconcile delivery."""

import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from time import monotonic

from utils.other.request_deadline import RequestDeadlineExceeded

PASS_SECONDS = 120


@dataclass
class _Budget:
    deadline: float
    started_expensive_work: bool = False
    summary_extended: bool = False
    # A conversation's owed summary settled in this delivery (``settled``).
    progressed: bool = False
    # Yielded while draining background (non-manual) work after any user-ended rows settled.
    background_continuation: bool = False


_budget: ContextVar[_Budget | None] = ContextVar('v3_pass_budget', default=None)


class PassBudgetSpent(RequestDeadlineExceeded):
    """Yield at a boundary where the remaining work is still durable."""


@contextmanager
def limit():
    budget = _Budget(monotonic() + PASS_SECONDS)
    token = _budget.set(budget)
    try:
        yield budget
    finally:
        _budget.reset(token)


def settled():
    """A conversation's owed summary settled in this delivery, so a later yield made progress."""
    budget = _budget.get()
    if budget is not None:
        budget.progressed = True


def set_background_continuation(value: bool) -> None:
    """Mark whether a budget yield from here is draining background (non-manual) work."""
    budget = _budget.get()
    if budget is not None:
        budget.background_continuation = value


def active() -> bool:
    return _budget.get() is not None


def deadline() -> float | None:
    """The pass's absolute monotonic deadline, or ``None`` outside a pass."""
    budget = _budget.get()
    return None if budget is None else budget.deadline


def extend_for_summary():
    """One extra 42s per delivery, only for a still-admissible background summary.

    Keep the original deadline anchored to pass start. Never renew it on a
    retry or another row, or rescue a pass too short for 12s Flex + 42s Standard.
    """
    budget = _budget.get()
    if budget is not None and not budget.summary_extended:
        budget.deadline += 42
        budget.summary_extended = True


def checkpoint():
    budget = _budget.get()
    if budget is not None and monotonic() >= budget.deadline:
        raise PassBudgetSpent


def admit_expensive_work(reserve_seconds):
    """Give the first unit a chance to make progress; pace subsequent units."""
    budget = _budget.get()
    if budget is None:
        return
    remaining = budget.deadline - monotonic()
    if remaining <= 0 or (budget.started_expensive_work and remaining < reserve_seconds):
        raise PassBudgetSpent
    budget.started_expensive_work = True


async def bound_provider(invoke):
    """Limit cancellable model I/O while its caller still owns the lease."""
    budget = _budget.get()
    if budget is None:
        return await invoke()
    checkpoint()
    timeout = asyncio.timeout(budget.deadline - monotonic())
    try:
        async with timeout:
            return await invoke()
    except TimeoutError as error:
        if not timeout.expired():
            raise
        raise PassBudgetSpent from error
