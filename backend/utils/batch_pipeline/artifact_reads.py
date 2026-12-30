"""Invocation-scoped limits shared by staged objects and manifest source reads."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
import os
import threading
import time


class ArtifactReadLimit(RuntimeError):
    pass


class ArtifactReadDeadline(ArtifactReadLimit):
    """The time budget expired, distinct from an object, byte or read count limit."""


@dataclass
class ArtifactReadBudget:
    deadline: float
    max_bytes: int
    max_objects: int
    downloaded_bytes: int = 0
    objects: int = 0
    # Reservations can include a failed transfer. Count completed response
    # bodies separately; partial bytes from a failed SDK call are unknowable.
    received_bytes: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False, compare=False)

    def timeout(self, ceiling):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise read_deadline_error()
        return min(ceiling, remaining)

    def begin(self):
        self.timeout(30)
        with self._lock:
            if self.objects >= self.max_objects:
                raise ArtifactReadLimit('artifact object limit')
            self.objects += 1

    def reserve(self, size):
        self.timeout(60)
        with self._lock:
            if self.downloaded_bytes + size > self.max_bytes:
                raise ArtifactReadLimit('artifact byte limit')
            self.downloaded_bytes += size

    def record_received(self, size: int) -> None:
        with self._lock:
            self.received_bytes += size

    def release_reserved(self, size: int) -> None:
        with self._lock:
            self.downloaded_bytes -= size


def make_status_read_budget(start: float | None) -> ArtifactReadBudget | None:
    # ops_kill: 0 restores the SDK defaults. Keep configuration below the 30s GET cutoff.
    try:
        seconds = float(os.getenv('SYNC_STATUS_READ_DEADLINE_SECONDS', '8'))
    except ValueError:
        seconds = 8
    if seconds == 0:
        return None
    if not 0 < seconds < 30:
        seconds = 8
    return ArtifactReadBudget((start if start is not None else time.monotonic()) + seconds, 0, 0)


# One HTTP poll can cross several transactions (duplicate witness, coalesced
# members, WAL receipts). Only the Python GET handler installs this budget.
status_read_budget: ContextVar[ArtifactReadBudget | None] = ContextVar('status_read_budget', default=None)


@contextmanager
def status_read_scope(budget: ArtifactReadBudget | None):
    token = status_read_budget.set(budget)
    try:
        yield
    finally:
        status_read_budget.reset(token)


def read_deadline_error() -> ArtifactReadLimit:
    # Only polls distinguish timeouts. Other readers report ArtifactReadLimit by class name.
    error = ArtifactReadDeadline if status_read_budget.get() is not None else ArtifactReadLimit
    return error('artifact read deadline')
