"""Fleet-wide UTC-day allowance for Review erasure reads. The counter contains no owner data."""

from datetime import datetime, timedelta, timezone

from google.cloud import firestore

from database.firestore_retry import FIRESTORE_NO_RETRY

DAILY_SCAN_READS = 3_000_000
BLOCK = 64


class Exhausted(Exception):
    def __init__(self, tomorrow: datetime):
        self.tomorrow = tomorrow


@firestore.transactional
def _reserve(transaction, ref, count):
    """Prepay whole blocks. A worker that stops or loses a reply never spends them twice."""
    snapshot = ref.get(transaction=transaction, retry=FIRESTORE_NO_RETRY)
    day = snapshot.read_time.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    row = snapshot.to_dict() or {}
    used = row['reserved'] if row.get('day') == day else 0
    tomorrow = day + timedelta(days=1)
    if used + count > DAILY_SCAN_READS:
        raise Exhausted(tomorrow)
    transaction.set(ref, {'day': day, 'reserved': used + count})
    return tomorrow


class Allowance:
    def __init__(self, client):
        self.client = client
        self.remaining = 0
        self.until = None

    def take(self, count: int) -> None:
        if self.until is not None and datetime.now(timezone.utc) >= self.until:
            self.remaining = 0
        if count > self.remaining:
            blocks = (count - self.remaining + BLOCK - 1) // BLOCK
            ref = self.client.collection('analytics').document('review_history_reads')
            self.until = _reserve(self.client.transaction(max_attempts=2), ref, blocks * BLOCK)
            self.remaining += blocks * BLOCK
        self.remaining -= count
