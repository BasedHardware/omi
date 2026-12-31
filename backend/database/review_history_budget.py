"""Fleet-wide UTC-day allowance for Review erasure reads. Counters contain no owner data."""

from datetime import datetime, timedelta, timezone
from random import sample

from google.cloud import firestore

from database.firestore_retry import FIRESTORE_NO_RETRY
from database.firestore_transaction_retry import is_transaction_retry_failure, transaction_with_safe_rollback

DAILY_SCAN_READS = 3_000_000
SHARDS = 16
BLOCK = 64


class Exhausted(Exception):
    def __init__(self, tomorrow: datetime):
        self.tomorrow = tomorrow


class ReservationBusy(Exception):
    """Retry on the job's ordinary schedule, without parking it until tomorrow."""


@firestore.transactional
def _reserve(transaction, ref, needed):
    """Prepay blocks up to this shard's share. Never refund an abandoned or ambiguous reservation."""
    snapshot = ref.get(transaction=transaction, retry=FIRESTORE_NO_RETRY)
    day = snapshot.read_time.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    row = snapshot.to_dict() or {}
    used = row['reserved'] if row.get('day') == day else 0
    tomorrow = day + timedelta(days=1)
    available = DAILY_SCAN_READS // SHARDS - used
    if available < needed:
        raise Exhausted(tomorrow)
    count = min(available, ((needed + BLOCK - 1) // BLOCK) * BLOCK)
    transaction.set(ref, {'day': day, 'reserved': used + count})
    return tomorrow, count


def _allocate(client, needed):
    busy = False
    tomorrow = None
    for shard in sample(range(SHARDS), 2):
        ref = client.collection('analytics').document(f'review_history_reads_s{shard}')
        try:
            return _reserve(transaction_with_safe_rollback(client.transaction(max_attempts=1)), ref, needed)
        except Exhausted as limit:
            tomorrow = limit.tomorrow
        except Exception as error:
            if not is_transaction_retry_failure(error):
                raise
            busy = True
    if busy or tomorrow is None:
        raise ReservationBusy
    raise Exhausted(tomorrow)


class Allowance:
    def __init__(self, client):
        self.client = client
        self.remaining = 0
        self.until = None

    def take(self, count: int) -> None:
        if self.until is not None and datetime.now(timezone.utc) >= self.until:
            self.remaining = 0
        if count > self.remaining:
            self.until, reserved = _allocate(self.client, count - self.remaining)
            self.remaining += reserved
        self.remaining -= count
