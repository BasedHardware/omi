"""Owe the search index one more look at a conversation, in the commit that deletes, merges or restores it.

The direct index calls after a commit are best effort: a crash or a Typesense error loses them, and
several writers never made one. This row survives both. ``utils.conversations.search_index_retry``
reads Firestore again when it falls due, so the row only says "look", never "delete".

It lives in the purge-job collection like the Go notice (``go_conversation_purge.arm``): it has none of
the fields the purge dispatchers and coalescers query, so they can neither run nor complete it.
"""

import hashlib
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

from google.api_core.exceptions import FailedPrecondition, NotFound
from google.cloud import firestore

COLLECTION = 'conversation_batch_purge_jobs'
DUE_FIELD = 'search_index_due_at'
OWNER_FIELD = 'search_index_owner'
ATTEMPTS_FIELD = 'search_index_attempts'
# An index write that read the conversation just before the commit has landed by then, so this look is the last word.
SETTLE = timedelta(minutes=2)
MAX_BACKOFF = timedelta(hours=1)


def _ref(client: Any, uid: str, conversation_id: str) -> Any:
    key = hashlib.sha256(f'search-index\x00{uid}\x00{conversation_id}'.encode()).hexdigest()
    return client.collection(COLLECTION).document(key)


def arm(writer: Any, client: Any, uid: str, conversation_ids: Iterable[str]) -> None:
    """Stage the rows on the caller's transaction or batch. Blind writes: no read is added to it."""
    due = datetime.now(timezone.utc) + SETTLE
    for conversation_id in dict.fromkeys(conversation_ids):
        writer.set(
            _ref(client, uid, conversation_id),
            {OWNER_FIELD: uid, 'conversation_id': conversation_id, DUE_FIELD: due},
        )


def due(limit: int, *, firestore_client: Any) -> list[Any]:
    """Rows to look at now, oldest first (automatic single-field index)."""
    query = (
        firestore_client.collection(COLLECTION)
        .where(filter=firestore.FieldFilter(DUE_FIELD, '<=', datetime.now(timezone.utc)))
        .order_by(DUE_FIELD)
        .limit(limit)
    )
    return list(query.stream(timeout=5, retry=None))


def waiting(*, firestore_client: Any) -> int:
    """How many rows are still owed, the ones not due yet included."""
    return int(
        firestore_client.collection(COLLECTION).order_by(DUE_FIELD).count().get(timeout=5, retry=None)[0][0].value
    )


def settle(snapshot: Any, *, firestore_client: Any) -> bool:
    """Remove a finished row. One that a later commit armed again is still owed."""
    try:
        snapshot.reference.delete(option=firestore_client.write_option(last_update_time=snapshot.update_time))
    except (FailedPrecondition, NotFound):
        return False
    return True


def postpone(snapshot: Any, wait: timedelta | None = None, *, firestore_client: Any) -> None:
    """Look again after ``wait``, or after a delay that doubles with every failure."""
    attempts = int((snapshot.to_dict() or {}).get(ATTEMPTS_FIELD) or 0) + 1
    delay = wait if wait is not None else min(SETTLE * 2 ** min(attempts - 1, 10), MAX_BACKOFF)
    try:
        snapshot.reference.update(
            {DUE_FIELD: datetime.now(timezone.utc) + delay, ATTEMPTS_FIELD: attempts},
            option=firestore_client.write_option(last_update_time=snapshot.update_time),
        )
    except (FailedPrecondition, NotFound):
        pass  # Armed again or finished by another pass.
