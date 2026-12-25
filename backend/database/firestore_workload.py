"""Bounded workload labels shared by the Firestore caller probes."""

from contextlib import contextmanager
from contextvars import ContextVar
from enum import Enum


class Workload(Enum):
    OTHER = ('other', 'other')
    PYTHON_ORDINARY_SYNC = ('python', 'ordinary_sync')
    GO_ORDINARY_SYNC = ('go', 'ordinary_sync')


_current = ContextVar[Workload | None]('firestore_workload', default=Workload.OTHER)


def current_workload() -> Workload:
    return _current.get() or Workload.OTHER


@contextmanager
def firestore_workload(workload: Workload | None):
    """Bind caller labels for this scope. None starts an unclassified sync attempt."""
    token = _current.set(workload)
    try:
        yield
    finally:
        _current.reset(token)


def classify_python_sync_workload() -> None:
    """Bind a callback attempt once its existing source read proves eligibility."""
    if _current.get() is None:
        _current.set(Workload.PYTHON_ORDINARY_SYNC)
