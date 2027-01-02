"""When to ask PostHog to erase a deleted account, kept on its ``account_deletions/{uid}`` row.

A finished wipe arms the first request in the same write that completes it, a day ahead, so that a legal
hold can still be placed. Constraint: a deletion that had finished before this shipped is never armed, also
when its wipe runs again. An app can send events late, and PostHog then creates the person again: the
request repeats every week for 90 days, and after that until one finds nobody.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from google.cloud import firestore

from database._client import run_transactional
from database.account_deletion_marker import account_deletion_collection, account_deletion_firestore_client

ANALYTICS_ERASE_FIRST_AFTER = timedelta(days=1)
ANALYTICS_ERASE_REPEAT_AFTER = timedelta(days=7)
ANALYTICS_ERASE_WATCH_PERIOD = timedelta(days=90)
ANALYTICS_ERASE_HELD_RETRY_AFTER = timedelta(days=1)
ANALYTICS_ERASE_NOT_OPEN_RETRY_AFTER = timedelta(hours=6)
_RETRY_BASE_DELAY = timedelta(minutes=5)
_RETRY_MAX_DELAY = timedelta(hours=6)


def armed_analytics_erase(previous: dict[str, Any], now: datetime) -> dict[str, Any]:
    """Fields the completing write adds: the first request is due a day later.

    ``previous`` is the row before that write. It is an older deletion when it had already completed
    without a request, or when it carries no accepted deletion request at all; those add nothing.
    """
    first_completion = 'wipe_intent_at' in previous and 'wipe_completed_at' not in previous
    if not first_completion and 'analytics_erase_requests' not in previous:
        return {}
    return {
        'analytics_erase_due_at': now + ANALYTICS_ERASE_FIRST_AFTER,
        'analytics_erase_requests': 0,
        'analytics_erase_failures': 0,
    }


def list_due_analytics_erases(
    limit: int, *, after: datetime | None = None, firestore_client: Any = None, now: datetime | None = None
) -> list[dict[str, Any]]:
    """The longest-due rows; a finished or stopped erase drops ``analytics_erase_due_at`` and leaves this query."""
    query = (
        account_deletion_collection(firestore_client=firestore_client)
        .where('analytics_erase_due_at', '<=', now or datetime.now(timezone.utc))
        .order_by('analytics_erase_due_at')
    )
    if after is not None:
        query = query.start_after({'analytics_erase_due_at': after})
    return [(doc.to_dict() or {}) | {'uid': doc.id} for doc in query.limit(limit).stream()]


def _settle(row: dict[str, Any], patch: dict[str, Any], firestore_client: Any) -> bool:
    """Write the outcome unless the row was armed again since it was read."""
    client = account_deletion_firestore_client(firestore_client=firestore_client)
    doc_ref = account_deletion_collection(firestore_client=client).document(row['uid'])

    @firestore.transactional
    def _write(transaction) -> bool:
        snapshot = doc_ref.get(transaction=transaction)
        data = snapshot.to_dict() or {}
        if data.get('analytics_erase_due_at') != row['analytics_erase_due_at']:
            return False
        transaction.update(doc_ref, patch)
        return True

    return bool(run_transactional(client, _write, transient=True))


def record_analytics_erase(
    row: dict[str, Any], persons_found: int, *, firestore_client: Any = None, now: datetime | None = None
) -> bool:
    """PostHog accepted the request. True when this was the last one."""
    ts = now or datetime.now(timezone.utc)
    requests = int(row.get('analytics_erase_requests') or 0) + 1
    # An empty answer early on proves little: another device can still open the app under the old id, and
    # the retry after a lost answer finds nobody.
    finished = (
        persons_found == 0
        and not row.get('analytics_erase_failures')
        and ts >= row['wipe_completed_at'] + ANALYTICS_ERASE_WATCH_PERIOD
    )
    patch = {
        'analytics_erase_requests': requests,
        'analytics_erase_failures': 0,
        'analytics_erase_last_at': ts,
        'analytics_erase_due_at': firestore.DELETE_FIELD if finished else ts + ANALYTICS_ERASE_REPEAT_AFTER,
    }
    if analytics_person_returned(row, persons_found):
        patch['analytics_erase_returned_at'] = ts
    return _settle(row, patch, firestore_client) and finished


def analytics_person_returned(row: dict[str, Any], persons_found: int) -> bool:
    """PostHog knows the person again after an accepted request. The row is marked for a look by hand."""
    return persons_found > 0 and 'analytics_erase_last_at' in row


def record_analytics_erase_failure(
    row: dict[str, Any], *, firestore_client: Any = None, now: datetime | None = None
) -> int:
    """Retry later, 5 minutes at first and at most 6 hours apart. Returns the failures in a row."""
    failures = int(row.get('analytics_erase_failures') or 0) + 1
    delay = min(_RETRY_BASE_DELAY * 2 ** min(failures - 1, 10), _RETRY_MAX_DELAY)
    _settle(
        row,
        {
            'analytics_erase_failures': failures,
            'analytics_erase_due_at': (now or datetime.now(timezone.utc)) + delay,
        },
        firestore_client,
    )
    return failures


def postpone_analytics_erase(
    row: dict[str, Any],
    delay: timedelta,
    *,
    linked_account: bool = False,
    firestore_client: Any = None,
    now: datetime | None = None,
) -> None:
    """Nothing may be sent now (not open, a hold, a sign-in, a live account on the same person): look later."""
    ts = now or datetime.now(timezone.utc)
    patch = {'analytics_erase_due_at': ts + delay}
    if linked_account:
        patch['analytics_erase_linked_at'] = ts
    _settle(row, patch, firestore_client)


def stop_analytics_erase(row: dict[str, Any], *, firestore_client: Any = None) -> None:
    """The wipe is not complete any more. Its next completion arms the request again."""
    _settle(row, {'analytics_erase_due_at': firestore.DELETE_FIELD}, firestore_client)
