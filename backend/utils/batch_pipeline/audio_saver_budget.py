"""What the playback saver may spend. It meters its own Google Cloud use and waits until that is paid for."""

from datetime import datetime, timezone
from time import monotonic, time
from urllib.parse import urlsplit

from prometheus_client import Counter
from requests.adapters import HTTPAdapter

SPENT = Counter(
    'omi_go_audio_saver_spent_usd', 'Estimated Google Cloud cost of playback saves, at list prices.', ['kind']
)

# David, 2026-12-24: up to $30 a day all-in through January 11, while the paused days are caught up, then $20.
CATCH_UP_USD, DAILY_USD = 30.0, 20.0
CATCH_UP_ENDS = datetime(2027, 1, 12, tzinfo=timezone.utc).timestamp()
# List prices of the multi-region bucket the audio is stored in.
CLASS_A, CLASS_B = 1e-5, 4e-7
STORED_BYTE = (0.026 + 0.02) / 1e9  # The first month, and the copy to a second region.
SAVE = 2e-5  # Firestore reads and writes of one save.
HANDED_BACK = 1e-4  # Cloud Run lists the recording: two listings, its own reads and writes, and its CPU.
# A restarted pod waits this long before its first save, so a crash loop spends little.
START_SECONDS = 60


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
    """One pod's equal share of the daily limit, as a steady rate.

    There is no allowance to save up, and a pod starts in debt. So whatever restarts, a day costs at most the limit and
    one save per pod.
    """

    def __init__(self, replicas: int, stop_usd: float | None = None):
        if replicas < 1:
            raise ValueError('replicas must be positive')
        self.replicas, self.stop_usd = replicas, stop_usd
        self.total, self.requests, self.seen = 0.0, 0, monotonic()
        self.debt = self.rate() * START_SECONDS

    def rate(self) -> float:
        return (CATCH_UP_USD if time() < CATCH_UP_ENDS else DAILY_USD) / 86400 / self.replicas

    def charge(self, kind: str, usd: float) -> None:
        self.debt += usd
        self.total += usd
        SPENT.labels(kind).inc(usd)

    def wait_seconds(self) -> float:
        """How long until everything charged so far is paid for."""
        now = monotonic()
        rate = self.rate()
        self.debt, self.seen = max(0.0, self.debt - (now - self.seen) * rate), now
        return self.debt / rate

    def exhausted(self) -> bool:
        return self.stop_usd is not None and self.total >= self.stop_usd

    def meter_storage(self) -> None:
        """Charge every request this process sends to Cloud Storage, with retries, pages and refused writes."""
        send = HTTPAdapter.send

        def metered(adapter, request, *args, **kwargs):
            if cost := storage_cost(request.method, request.url, int(request.headers.get('Content-Length') or 0)):
                self.requests += 1
                self.charge(*cost)
            return send(adapter, request, *args, **kwargs)

        setattr(HTTPAdapter, 'send', metered)
