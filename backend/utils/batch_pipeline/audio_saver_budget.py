"""What the playback saver may spend. It meters its own Google Cloud use and waits until that is paid for."""

from collections.abc import Callable
from datetime import datetime, timezone
from math import ceil
from threading import Lock, local
from time import monotonic, time
from urllib.parse import urlsplit

from requests.adapters import HTTPAdapter

from utils.batch_pipeline.go_transport import GoAdmissionUnavailable

# David, 2026-12-24: up to $30 a day all-in through January 11, while the paused days are caught up, then $20.
CATCH_UP_USD, DAILY_USD = 30.0, 20.0
CATCH_UP_ENDS = datetime(2027, 1, 12, tzinfo=timezone.utc).timestamp()
# List prices of the multi-region bucket the audio is stored in.
CLASS_A, CLASS_B = 1e-5, 4e-7
STORED_BYTE = (0.026 + 0.02) / 1e9  # The first month, and the copy to a second region.
SAVE = 2e-5  # Firestore reads and writes of one save.
ALLOW = 4e-6  # Six more Firestore reads: the account, the holds and both rows, right before an upload.
HANDED_BACK = 1e-4  # Cloud Run lists the recording: two listings, its own reads and writes, and its CPU.
# A restarted pod waits this long before its first save, so a crash loop spends little.
START_SECONDS = 60
# Planning allowance for a pod capped at 2 vCPUs on existing Batch nodes, including idle time.
# Workerd reserves six full pod-days at this rate before issuing any request credit.
POD_HOUR_USD = 0.04
NANOS = 10**9
GRANT_NANOS = 10**6  # One nonrefundable milli-dollar from workerd.


class DailyStop(GoAdmissionUnavailable):
    """No paid operation can start without unexpired credit."""


def storage_cost(method: str, url: str, sent: int) -> tuple[str, float] | None:
    """The kind and price of one request, None if it is free or not for Cloud Storage."""
    target = urlsplit(url)
    if not (target.hostname or '').startswith('storage.') or method == 'DELETE':
        return None
    if method == 'GET' and '/o/' in target.path:
        return 'read', CLASS_B
    if method == 'GET':
        return 'list', CLASS_A
    return 'write', CLASS_A + sent * STORED_BYTE


class Budget:
    """Local steady pacing plus prepaid fleet credit. A crash forfeits unused credit."""

    def __init__(
        self,
        replicas: int,
        stop_usd: float | None = None,
        spent: Callable[[str, float], None] = lambda *_: None,
        *,
        reserve: Callable[[], int] | None = None,
    ):
        if replicas < 1:
            raise ValueError('replicas must be positive')
        self.replicas, self.stop_usd, self.spent = replicas, stop_usd, spent
        self.lock, self.thread = Lock(), local()
        self.reserve = reserve
        self.requests = 0
        self.credit = self.until = 0
        self.total, self.seen = 0.0, monotonic()
        self.debt = self.rate() * START_SECONDS

    @property
    def writes(self) -> int:
        # Neither a read nor a sibling's write can satisfy the writer's metering invariant.
        return getattr(self.thread, 'writes', 0)

    def record_request(self, kind: str, usd: float):
        self.charge(kind, usd)
        with self.lock:
            self.requests += 1
        if kind == 'write':
            self.thread.writes = self.writes + 1

    def rate(self) -> float:
        return (CATCH_UP_USD if time() < CATCH_UP_ENDS else DAILY_USD) / 86400 / self.replicas - POD_HOUR_USD / 3600

    def _fund(self, nanos: int):
        if self.reserve is None:
            return
        if monotonic() >= self.until:
            self.credit = 0
        while self.credit < nanos:
            start = monotonic()
            seconds = self.reserve()
            if start + seconds <= monotonic():
                raise DailyStop('audio credit unavailable')
            if start >= self.until:
                self.credit = 0
                self.until = start + seconds
            else:
                self.until = min(self.until, start + seconds)
            self.credit += GRANT_NANOS
            if monotonic() >= self.until:
                raise DailyStop('audio credit expired')

    def ensure_credit(self):
        with self.lock:
            self._fund(ceil(SAVE * NANOS))

    def charge(self, kind: str, usd: float) -> None:
        with self.lock:
            if self.reserve is not None:
                nanos = ceil(usd * NANOS)
                self._fund(nanos)
                self.credit -= nanos
            self.debt += usd
            self.total += usd
            self.spent(kind, usd)

    def wait_seconds(self) -> float:
        """Compute runs even while waiting. Only the remaining rate pays for requests."""
        with self.lock:
            now = monotonic()
            elapsed = now - self.seen
            compute = elapsed * POD_HOUR_USD / 3600
            self.total += compute
            self.spent('compute', compute)
            rate = self.rate()
            self.debt, self.seen = max(0.0, self.debt - elapsed * rate), now
            return self.debt / rate if rate > 0 else 60

    def exhausted(self) -> bool:
        with self.lock:
            return self.stop_usd is not None and self.total >= self.stop_usd

    def meter_storage(self) -> None:
        """Charge every request this process sends to Cloud Storage, with retries, pages and refused writes."""
        send = HTTPAdapter.send

        def metered(adapter, request, *args, **kwargs):
            if cost := storage_cost(request.method, request.url, int(request.headers.get('Content-Length') or 0)):
                self.record_request(*cost)
            return send(adapter, request, *args, **kwargs)

        setattr(HTTPAdapter, 'send', metered)
