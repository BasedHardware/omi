"""Settle the search-index looks that deletes, merges and restores owe (``database.search_index_retry``)."""

import logging
import time
from datetime import timedelta

from database import search_index_retry
from database._client import get_firestore_client
from database.legal_holds import LegalHoldActive, assert_account_deletion_permitted
from utils.conversations import typesense_index

logger = logging.getLogger(__name__)

# Far above the busiest hour seen, 1,641 deletes. The pass is bounded by time as well.
MAX_PER_PASS = 200
PASS_SECONDS = 20.0
# Typesense or Firestore is down: leave the rest due instead of waiting out a timeout for each.
MAX_FAILURES_IN_A_ROW = 3
HOLD_WAIT = timedelta(hours=1)


def reconcile(limit: int = MAX_PER_PASS) -> dict[str, int]:
    """One bounded pass. A row leaves only after both stores answered for it."""
    if not typesense_index.typesense_configured():
        return {}
    client = get_firestore_client()
    try:
        typesense_index.CONVERSATION_TYPESENSE_INDEX_WAITING.set(search_index_retry.waiting(firestore_client=client))
    except Exception as error:  # noqa: BLE001 - a failed count must not stop the pass
        logger.warning('event=search_index_retry outcome=uncounted exception_type=%s', type(error).__name__)
    counts = {'settled': 0, 'held': 0, 'failed': 0}
    deadline = time.monotonic() + PASS_SECONDS
    failures = 0
    for snapshot in search_index_retry.due(limit, firestore_client=client):
        if failures >= MAX_FAILURES_IN_A_ROW or time.monotonic() >= deadline:
            break
        row = snapshot.to_dict() or {}
        try:
            typesense_index.converge_conversation_index(
                row[search_index_retry.OWNER_FIELD],
                row['conversation_id'],
                permit_removal=assert_account_deletion_permitted,
                firestore_client=client,
            )
        except LegalHoldActive:
            # The hold keeps the conversation's data, its entry included. Search never shows it meanwhile.
            search_index_retry.postpone(snapshot, HOLD_WAIT, firestore_client=client)
            outcome = 'held'
            failures = 0
        except Exception as error:  # noqa: BLE001 - nothing was settled; the row stays owed
            logger.warning('event=search_index_retry outcome=failed exception_type=%s', type(error).__name__)
            search_index_retry.postpone(snapshot, firestore_client=client)
            outcome = 'failed'
            failures += 1
        else:
            search_index_retry.settle(snapshot, firestore_client=client)
            outcome = 'settled'
            failures = 0
        counts[outcome] += 1
        typesense_index.CONVERSATION_TYPESENSE_INDEX_EVENTS.labels(event=f'retry_{outcome}').inc()
    return counts
