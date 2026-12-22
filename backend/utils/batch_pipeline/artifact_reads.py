"""Invocation-scoped limits shared by staged objects and manifest source reads."""

from dataclasses import dataclass, field
import threading
import time


class ArtifactReadLimit(RuntimeError):
    pass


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
            raise ArtifactReadLimit('artifact read deadline')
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
