"""Cooperative stops for large owner file walks within a running wipe."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
import logging
from threading import Event

logger = logging.getLogger(__name__)
_check: ContextVar[Callable[[], None] | None] = ContextVar('account_file_budget', default=None)
_delivery: ContextVar[str | None] = ContextVar('account_wipe_delivery', default=None)
_progress: ContextVar[Event | None] = ContextVar('account_wipe_progress', default=None)


class ContinueWipe(RuntimeError):
    """Leave the remaining source rows and objects available for the next delivery."""


class WipeRevoked(RuntimeError):
    """Another request owns the marker, or the account deletion was cancelled."""


@contextmanager
def delivery(job_id: str | None) -> Iterator[None]:
    token = _delivery.set(job_id)
    try:
        yield
    finally:
        _delivery.reset(token)


@contextmanager
def file_walks(check: Callable[[], None], *, job_id: str | None = None) -> Iterator[None]:
    token = _check.set(check)
    progress = _progress.set(Event())
    try:
        with delivery(job_id):
            yield
    finally:
        _progress.reset(progress)
        _check.reset(token)


def note_deletion() -> None:
    """Only a confirmed delete counts. A listing, heartbeat or missing object does not."""
    if (progress := _progress.get()) is not None:
        progress.set()


def made_progress() -> bool:
    progress = _progress.get()
    return progress is not None and progress.is_set()


def check_remaining() -> None:
    if (check := _check.get()) is not None:
        check()


def before_file(step: str, completed: int) -> None:
    check = _check.get()
    if check is not None:
        check()
        if completed % 100 == 0:
            logger.info('delete_account step=%s inspected=%d', step, completed)


def delivery_job_id() -> str | None:
    return _delivery.get()


def matches_delivery(marker: dict) -> bool:
    expected = delivery_job_id()
    return expected is None or marker.get('wipe_job_id') == expected
