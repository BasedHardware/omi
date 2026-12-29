"""Durable intents to release a newly covered owner's parked Go chunks.

A row is written in the transaction that stores the plan or grant, so neither a crash nor
another writer can separate the two. The backend's Go notice reconciler asks workerd and
deletes it (``utils.batch_pipeline.go_paid_release``).
"""

from datetime import datetime, timezone
import time
from typing import Any
from uuid import uuid4

from google.api_core.exceptions import FailedPrecondition, NotFound
from google.cloud import firestore

import database._client as firestore_client_module

COLLECTION = 'go_paid_releases'
_TIMEOUT = 3


def _at(seconds: float) -> datetime:
    return datetime.fromtimestamp(seconds, tz=timezone.utc)


def new_key() -> str:
    return f'cover-release:{uuid4().hex}'


def owe(transaction, client, uid: str) -> None:
    """Record the owed release in the transaction that stores the owner's new cover."""
    key = new_key()
    now = _at(time.time())
    transaction.set(
        client.collection(COLLECTION).document(key),
        {'uid': uid, 'key': key, 'armed_at': now, 'due_at': now, 'attempts': 0},
    )


def above_free(saved: dict) -> bool:
    return _plain(saved.get('plan')) not in (None, 'basic', 'free')


def owe_if_plan_changed(transaction, client, uid: str, stored: Any, saved: dict) -> None:
    """Owe a release when a save changes a plan above Free. The allowance resolver decides if it covers audio."""
    before = stored if isinstance(stored, dict) else {}
    fields = ('plan', 'status', 'current_period_end')
    if above_free(saved) and any(_plain(before.get(f)) != _plain(saved.get(f)) for f in fields):
        owe(transaction, client, uid)


def _plain(value: Any) -> Any:
    return getattr(value, 'value', value)


def due(now: float, limit: int, *, firestore_client=None) -> list:
    client = firestore_client or firestore_client_module.get_firestore_client()
    query = (
        client.collection(COLLECTION)
        .where(filter=firestore.FieldFilter('due_at', '<=', _at(now)))
        .order_by('due_at')
        .limit(limit)
    )
    return list(query.stream(timeout=_TIMEOUT, retry=None))


def finish(snapshot, *, firestore_client=None) -> None:
    """Delete a row unless a newer arm replaced it while workerd was answering."""
    client = firestore_client or firestore_client_module.get_firestore_client()
    try:
        snapshot.reference.delete(
            option=client.write_option(last_update_time=snapshot.update_time), timeout=_TIMEOUT, retry=None
        )
    except (FailedPrecondition, NotFound):
        pass


def defer(snapshot, *, due_at: float, attempts: int, key: str | None = None, firestore_client=None) -> None:
    """Ask again later. A new key asks workerd for more audio; the same key repeats the last call."""
    client = firestore_client or firestore_client_module.get_firestore_client()
    try:
        snapshot.reference.update(
            {'due_at': _at(due_at), 'attempts': attempts, **({'key': key} if key else {})},
            option=client.write_option(last_update_time=snapshot.update_time),
            timeout=_TIMEOUT,
            retry=None,
        )
    except (FailedPrecondition, NotFound):
        pass
