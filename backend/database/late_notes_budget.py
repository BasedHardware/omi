"""One fleet counter per UTC day for extra notes runs that Go's late words ask for.

The same shape as ``summary_auto_retry``'s global budget: one document per day, read and raised in the
transaction that claims the run, so a claim that does not commit takes nothing.
"""

import logging
from datetime import datetime, timezone
from typing import Any

from google.cloud import firestore

from database._client import run_transactional
from database.firestore_transaction_retry import is_transaction_retry_failure

logger = logging.getLogger(__name__)
COLLECTION = 'go_late_notes_budget'


def take(client: Any, transaction: Any, *, limit: int, now: float) -> str | None:
    """Take one of the day's runs and return None, or say why not: ``limit`` or ``unreadable``.

    Call it after the transaction's other reads. Contention propagates, so the caller's transaction runs again.
    Without a transaction it uses its own; a caller that then fails has wasted one run, never gained one.
    """
    if transaction is None:

        @firestore.transactional
        def alone(own: Any) -> str | None:
            return take(client, own, limit=limit, now=now)

        try:
            return run_transactional(client, alone)
        except Exception as error:
            if is_transaction_retry_failure(error):
                raise  # The row stays as it is, and its task runs again.
            return _unreadable(error)
    day = datetime.fromtimestamp(now, timezone.utc)
    ref = client.collection(COLLECTION).document(day.strftime('%Y-%m-%d'))
    try:
        snapshot = ref.get(transaction=transaction)
        count = (snapshot.to_dict() or {}).get('count') if snapshot.exists else 0
        if type(count) is not int or count < 0:
            raise ValueError('malformed late notes budget')
    except Exception as error:
        if is_transaction_retry_failure(error):
            raise
        return _unreadable(error)
    if count >= limit:
        return 'limit'
    transaction.set(ref, {'count': count + 1, 'updated_at': day})
    return None


def _unreadable(error: Exception) -> str:
    logger.warning('event=late_notes_budget outcome=unreadable exception_type=%s', type(error).__name__)
    return 'unreadable'
