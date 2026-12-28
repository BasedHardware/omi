"""Single-field, bounded query builders for batch privacy and retention."""

from typing import Any
from google.cloud.firestore_v1 import FieldFilter
from google.cloud.firestore_v1.base_query import Or


def owner_documents(
    client: Any,
    namespace: str,
    table: str,
    key: str,
    *,
    after: Any = None,
    existence_only: bool = False,
    transaction: Any = None,
) -> list:
    query = client.collection(f'{namespace}_{table}').where(filter=FieldFilter('owner_key', '==', key))
    if after is not None:
        query = query.start_after(after)
    if existence_only:
        return list(query.select(()).limit(1).stream(transaction=transaction))
    return list(query.limit(100).stream())


def artifacts_by_owner_id(client: Any, namespace: str, uid: str, *, after: Any = None) -> list:
    """Privacy fallback for receipts whose denormalized owner key is corrupt."""
    query = client.collection(f'{namespace}_artifacts').where(filter=FieldFilter('owner_id', '==', uid))
    if after is not None:
        query = query.start_after(after)
    return list(query.limit(100).stream())


def owner_artifacts(client: Any, namespace: str, key: str, uid: str, *, after: Any = None) -> list:
    """One page of artifacts matching the owner key OR the owner id, each document returned (and billed) once.

    The union of ``owner_documents(..., 'artifacts', key)`` and ``artifacts_by_owner_id``.
    Each disjunct is a single-field equality served by its automatic index; no composite index.
    """
    query = client.collection(f'{namespace}_artifacts').where(
        filter=Or([FieldFilter('owner_key', '==', key), FieldFilter('owner_id', '==', uid)])
    )
    if after is not None:
        query = query.start_after(after)
    return list(query.limit(100).stream())


def predecessor_documents(client: Any, namespace: str, segment_id: str | list[str], transaction: Any) -> list:
    # Popped jobs retain old next pointers, so only ready jobs can be predecessors.
    # An extra row lets a group reject a fork rather than silently dropping an edge.
    group = isinstance(segment_id, list)
    return list(
        client.collection(f'{namespace}_jobs')
        .where(filter=FieldFilter('next', 'in' if group else '==', segment_id))
        .where(filter=FieldFilter('state', '==', 'ready'))
        .limit(len(segment_id) + 1 if group else 1)
        .stream(transaction=transaction)
    )


def segment_artifacts(client: Any, namespace: str, segment_id: str, transaction: Any) -> list:
    return list(
        client.collection(f'{namespace}_artifacts')
        .where(filter=FieldFilter('segment_id', '==', segment_id))
        .limit(256)
        .stream(transaction=transaction)
    )


DUE_ARTIFACTS_PAGE_MAX = 500


def late_sweep_owners(client: Any, limit: int) -> list:
    """Owner ids on every late privacy sweep still queued or dead-lettered, at most ``limit`` rows (SCA-8001).

    Completed sweeps are deleted, so the queue is small (1,081 rows on ro-prod 2026-12-11T14:33Z); the projection
    reads only ``uid``."""
    # batch_privacy_late_intents.COLLECTION, named here so the collection read budget sees it.
    rows = client.collection('batch_privacy_late_sweeps').select(['uid']).limit(max(1, limit)).stream()
    return [(row.to_dict() or {}).get('uid') for row in rows]


def artifacts_by_id(client: Any, namespace: str, ids: list) -> list:
    """Artifact receipts by document id in one batched get (the cleanup retry list, SCA-8001)."""
    collection = client.collection(f'{namespace}_artifacts')
    return list(client.get_all([collection.document(key) for key in ids]))


def due_artifacts(
    client: Any, namespace: str, now: Any, limit: int = 100, after: Any = None, floor: Any = None
) -> list:
    """Receipts whose cleanup is due, oldest first, at most ``DUE_ARTIFACTS_PAGE_MAX`` a page.

    ``after`` is the last row's ``(cleanup_after, id)``. ``floor`` instead starts the page at that
    ``cleanup_after`` (SCA-8001): cleanup deletes the rows it reads, and Firestore keeps their index entries
    for the version retention window, so a scan from the head would step over every row it deleted."""
    query = client.collection(f'{namespace}_artifacts').where(filter=FieldFilter('cleanup_after', '<=', now))
    if floor is not None and after is None:
        # A range on the same field as the due bound: the same single-field index.
        query = query.where(filter=FieldFilter('cleanup_after', '>=', floor))
    if after is not None:
        # The implicit order of a single inequality, made explicit for the cursor: no new index.
        query = (
            query.order_by('cleanup_after')
            .order_by('__name__')
            .start_after({'cleanup_after': after[0], '__name__': after[1]})
        )
    return list(query.limit(max(1, min(DUE_ARTIFACTS_PAGE_MAX, limit))).stream())
