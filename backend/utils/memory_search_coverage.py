"""Whether one memory or task search looked at everything it was meant to.

A search that ran out of budget, or lost its index, returns the same empty list as a
search of an account with no such memory. The readers under ``MemoryService.search``
and the task search report the difference here, so a tool can say it could not look
instead of reporting absence. Outside :func:`track_search_coverage` reporting is a no-op.

:func:`newest_rows_only` keeps the same searches to their first page of rows, for callers that
run far more often than a person asks a question.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Iterator, Optional


@dataclass
class SearchCoverage:
    complete: bool = True


_coverage: ContextVar[Optional[SearchCoverage]] = ContextVar('memory_search_coverage', default=None)


@contextmanager
def track_search_coverage() -> Iterator[SearchCoverage]:
    coverage = SearchCoverage()
    token = _coverage.set(coverage)
    try:
        yield coverage
    finally:
        _coverage.reset(token)


@dataclass
class SearchObservations:
    """One hosted call, across canonical, historical and keyword checks. No row data."""

    incomplete: bool = False
    hidden: bool = False


_observed: ContextVar[Optional[SearchObservations]] = ContextVar('observed_memory_search', default=None)


@contextmanager
def observe_memory_search() -> Iterator[SearchObservations]:
    observations = SearchObservations()
    token = _observed.set(observations)
    try:
        yield observations
    finally:
        _observed.reset(token)


def search_observations() -> Optional[SearchObservations]:
    return _observed.get()


def mark_search_incomplete() -> None:
    coverage = _coverage.get()
    if coverage is not None:
        coverage.complete = False
    if (observed := _observed.get()) is not None:
        observed.incomplete = True


_newest_rows_only: ContextVar[bool] = ContextVar('memory_search_newest_rows_only', default=False)


@contextmanager
def newest_rows_only() -> Iterator[None]:
    """Conversation summaries search on every conversation, so they never use the wider scans."""
    token = _newest_rows_only.set(True)
    try:
        yield
    finally:
        _newest_rows_only.reset(token)


def searches_newest_rows_only() -> bool:
    return _newest_rows_only.get()


def incomplete_empty_message(query: str) -> str:
    """The empty answer of a search that could not finish: never a claim of absence."""
    return (
        f"Couldn't look at everything: the memory search for '{query}' did not reach all saved memories. "
        'This is not evidence that none exist. Say the search was incomplete, and try again with '
        'different words or list the memories.'
    )


INCOMPLETE_RESULTS_NOTE = (
    "\n\n[Couldn't look at everything: not all saved memories were searched, so a better match may exist.]"
)
