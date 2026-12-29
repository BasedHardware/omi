"""Durable requests to converge one conversation's search-index entry.

One row per conversation, so repeated failures collapse into one pending retry. A row carries no
content or intended operation: the worker (``utils.conversations.search_index_retry``) reads the
current conversation and makes the index match it. The row shape is the one Go writes in
``backend-go/internal/adapters/conversationwritestore``; Go rows carry no ``attempts``.
"""

from datetime import datetime, timezone
from hashlib import sha256
from typing import Any
from uuid import uuid4

from google.api_core.exceptions import FailedPrecondition, NotFound
from google.cloud import firestore

import database._client as firestore_client_module

COLLECTION = 'conversation_search_index_jobs'
_TIMEOUT = 3


def _at(seconds: float) -> datetime:
    return datetime.fromtimestamp(seconds, tz=timezone.utc)


def job_id(uid: str, conversation_id: str) -> str:
    return sha256(f'search-index\0{uid}\0{conversation_id}'.encode()).hexdigest()[:40]


def enqueue(uid: str, conversation_id: str, *, due_at: float, firestore_client: Any = None) -> None:
    """Request a retry. Merging keeps the attempt count of a row that is already pending."""
    client = firestore_client or firestore_client_module.get_firestore_client()
    client.collection(COLLECTION).document(job_id(uid, conversation_id)).set(
        {
            'uid': uid,
            'conversation_id': conversation_id,
            'requested_revision': uuid4().hex,
            'requested_at': firestore.SERVER_TIMESTAMP,
            'due_at': _at(due_at),
        },
        merge=True,
        timeout=_TIMEOUT,
        retry=None,
    )


def due(now: float, limit: int, *, firestore_client: Any = None) -> list:
    client = firestore_client or firestore_client_module.get_firestore_client()
    query = (
        client.collection(COLLECTION)
        .where(filter=firestore.FieldFilter('due_at', '<=', _at(now)))
        .order_by('due_at')
        .limit(limit)
    )
    return list(query.stream(timeout=_TIMEOUT, retry=None))


def _update_if_unchanged(reference: Any, version: Any, fields: dict, firestore_client: Any) -> Any | None:
    """Write only if the row is still at ``version``. Returns the new version, or None when it moved on."""
    client = firestore_client or firestore_client_module.get_firestore_client()
    try:
        result = reference.update(
            fields, option=client.write_option(last_update_time=version), timeout=_TIMEOUT, retry=None
        )
    except (FailedPrecondition, NotFound):
        return None
    return result.update_time


def claim(snapshot: Any, *, attempts: int, lease_until: float, firestore_client: Any = None) -> Any | None:
    """Take a due row by moving its due time forward. A worker that dies leaves it due again at ``lease_until``."""
    return _update_if_unchanged(
        snapshot.reference,
        snapshot.update_time,
        {'due_at': _at(lease_until), 'attempts': attempts},
        firestore_client,
    )


def defer(snapshot: Any, version: Any, *, due_at: float, firestore_client: Any = None) -> None:
    _update_if_unchanged(snapshot.reference, version, {'due_at': _at(due_at)}, firestore_client)


def finish(snapshot: Any, version: Any, *, firestore_client: Any = None) -> None:
    """Delete a row unless a newer request arrived while it was being answered."""
    client = firestore_client or firestore_client_module.get_firestore_client()
    try:
        snapshot.reference.delete(option=client.write_option(last_update_time=version), timeout=_TIMEOUT, retry=None)
    except (FailedPrecondition, NotFound):
        pass
