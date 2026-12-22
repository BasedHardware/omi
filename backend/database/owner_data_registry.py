"""Account data outside ``users/{uid}``, as declared in ``config/storage_retention_registry.yaml``.

The account wipe erases these and its verifier looks for them, from one list. CI requires an
``owner`` for every root collection the backend opens (check_storage_retention_registry.py).
"""

from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

import yaml
from google.cloud.firestore_v1.base_query import FieldFilter

REGISTRY = Path(__file__).resolve().parents[1] / 'config' / 'storage_retention_registry.yaml'
_PAGE = 450


@lru_cache(maxsize=1)
def owner_stores() -> tuple[tuple[str, str | None], ...]:
    """``(collection, field)`` for each declared store; ``field`` is None when the document id is the account."""
    collections = yaml.safe_load(REGISTRY.read_text(encoding='utf-8'))['firestore_collections']
    stores: list[tuple[str, str | None]] = []
    for name, meta in sorted(collections.items()):
        owner = str(meta.get('owner') or '')
        if owner == 'doc_id':
            stores.append((name, None))
        elif owner.startswith('field:'):
            stores.append((name, owner.removeprefix('field:')))
    return tuple(stores)


def _matches(client: Any, collection: str, field: str, uid: str, limit: int) -> list:
    query = client.collection(collection).where(filter=FieldFilter(field, '==', uid)).select([]).limit(limit)
    return list(query.stream())


def erase_owner_records(uid: str, client: Any, delete_collection: Callable) -> None:
    for collection, field in owner_stores():
        if field is None:
            reference = client.collection(collection).document(uid)
            for subcollection in reference.collections():
                delete_collection(subcollection, client=client)
            reference.delete()
            continue
        while page := _matches(client, collection, field, uid, _PAGE):
            batch = client.batch()
            for row in page:
                batch.delete(row.reference)
            batch.commit()


def remaining_owner_records(uid: str, client: Any) -> list[str]:
    """Declared stores that still hold something for this account."""
    remaining = []
    for collection, field in owner_stores():
        if field is None:
            reference = client.collection(collection).document(uid)
            found = reference.get().exists or next(iter(reference.collections()), None) is not None
        else:
            found = bool(_matches(client, collection, field, uid, 1))
        if found:
            remaining.append(collection)
    return remaining
