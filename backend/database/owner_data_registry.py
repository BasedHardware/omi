"""Account data outside ``users/{uid}``, as declared in ``config/storage_retention_registry.yaml``.

The account wipe erases these and its verifier looks for them, from one list. CI requires an
``owner`` for every root collection the backend opens (check_storage_retention_registry.py).
A store with ``keep`` (ratings) is unlinked, not just erased: in one commit each row is replaced
by a new one holding only those fields, which no later wipe can match. ``keep: ["*"]`` (cost rows)
leaves the row in place and removes only the account field.
"""

from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

import yaml
from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

REGISTRY = Path(__file__).resolve().parents[1] / 'config' / 'storage_retention_registry.yaml'
_PAGE = 200  # an unlinked row costs two of a batch's 500 writes
_WHOLE_ROW = ('*',)  # keep everything but the account field


@lru_cache(maxsize=1)
def owner_stores() -> tuple[tuple[str, str | None, tuple[str, ...]], ...]:
    """``(collection, field, keep)`` for each declared store; ``field`` is None when the document id is the account."""
    collections = yaml.safe_load(REGISTRY.read_text(encoding='utf-8'))['firestore_collections']
    stores: list[tuple[str, str | None, tuple[str, ...]]] = []
    for name, meta in sorted(collections.items()):
        owner = str(meta.get('owner') or '')
        if owner == 'doc_id':
            stores.append((name, None, ()))
        elif owner.startswith('field:'):
            stores.append((name, owner.removeprefix('field:'), tuple(meta.get('keep') or ())))
    return tuple(stores)


def _matches(client: Any, collection: str, field: str, uid: str, limit: int, keep: tuple[str, ...] = ()) -> list:
    query = (
        client.collection(collection)
        .where(filter=FieldFilter(field, '==', uid))
        .select([] if keep == _WHOLE_ROW else list(keep))
        .limit(limit)
    )
    return list(query.stream())


def _unlinked(row: dict) -> dict:
    """The kept fields of one row. The exact time could be matched against request logs, so only the day stays."""
    created = row.get('created_at')
    if isinstance(created, datetime):
        # A plain datetime: Firestore's own subclass cannot be written back after ``replace``.
        return {**row, 'created_at': datetime(created.year, created.month, created.day, tzinfo=created.tzinfo)}
    return row


def erase_owner_records(uid: str, client: Any, delete_collection: Callable) -> None:
    for collection, field, keep in owner_stores():
        if field is None:
            reference = client.collection(collection).document(uid)
            for subcollection in reference.collections():
                delete_collection(subcollection, client=client)
            reference.delete()
            continue
        # The copy and the delete commit together, and only while the original still exists,
        # so an interrupted, repeated or concurrent wipe writes each kept row exactly once.
        while page := _matches(client, collection, field, uid, _PAGE, keep):
            batch = client.batch()
            for row in page:
                if keep == _WHOLE_ROW:
                    batch.update(row.reference, {field: firestore.DELETE_FIELD})
                elif keep:
                    batch.set(client.collection(collection).document(), _unlinked(row.to_dict() or {}))
                    batch.delete(row.reference, option=client.write_option(exists=True))
                else:
                    batch.delete(row.reference)
            batch.commit()


def remaining_owner_records(uid: str, client: Any) -> list[str]:
    """Declared stores that still hold something for this account."""
    remaining = []
    for collection, field, _ in owner_stores():
        if field is None:
            reference = client.collection(collection).document(uid)
            found = reference.get().exists or next(iter(reference.collections()), None) is not None
        else:
            found = bool(_matches(client, collection, field, uid, 1))
        if found:
            remaining.append(collection)
    return remaining
