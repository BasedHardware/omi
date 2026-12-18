"""Durable intents to release a newly paid owner's parked Go chunks.

A row is armed after the paid plan is saved and deleted once workerd answers. The
backend's Go notice reconciler retries the rest (``utils.batch_pipeline.go_paid_release``).
"""

import hashlib
from datetime import datetime, timezone

from google.api_core.exceptions import AlreadyExists, FailedPrecondition, NotFound
from google.cloud import firestore

from database._client import get_firestore_client

COLLECTION = 'go_paid_releases'
_TIMEOUT = 3


def intent_id(uid: str, key: str) -> str:
    return hashlib.sha256(f'go-paid-release\x00{uid}\x00{key}'.encode()).hexdigest()


def _at(seconds: float) -> datetime:
    return datetime.fromtimestamp(seconds, tz=timezone.utc)


def arm(uid: str, key: str, *, now: float, due_at: float, firestore_client=None) -> None:
    """Record the owed release. A repeated arm for the same key keeps the first row and its schedule."""
    client = firestore_client or get_firestore_client()
    try:
        client.collection(COLLECTION).document(intent_id(uid, key)).create(
            {'uid': uid, 'key': key, 'armed_at': _at(now), 'due_at': _at(due_at), 'attempts': 0},
            timeout=_TIMEOUT,
            retry=None,
        )
    except AlreadyExists:
        pass


def settle(uid: str, key: str, *, firestore_client=None) -> None:
    client = firestore_client or get_firestore_client()
    client.collection(COLLECTION).document(intent_id(uid, key)).delete(timeout=_TIMEOUT, retry=None)


def due(now: float, limit: int, *, firestore_client=None) -> list:
    client = firestore_client or get_firestore_client()
    query = (
        client.collection(COLLECTION)
        .where(filter=firestore.FieldFilter('due_at', '<=', _at(now)))
        .order_by('due_at')
        .limit(limit)
    )
    return list(query.stream(timeout=_TIMEOUT, retry=None))


def finish(snapshot, *, firestore_client=None) -> None:
    """Delete a row unless a newer arm replaced it while workerd was answering."""
    client = firestore_client or get_firestore_client()
    try:
        snapshot.reference.delete(
            option=client.write_option(last_update_time=snapshot.update_time), timeout=_TIMEOUT, retry=None
        )
    except (FailedPrecondition, NotFound):
        pass


def defer(snapshot, *, due_at: float, attempts: int, firestore_client=None) -> None:
    client = firestore_client or get_firestore_client()
    try:
        snapshot.reference.update(
            {'due_at': _at(due_at), 'attempts': attempts},
            option=client.write_option(last_update_time=snapshot.update_time),
            timeout=_TIMEOUT,
            retry=None,
        )
    except (FailedPrecondition, NotFound):
        pass
