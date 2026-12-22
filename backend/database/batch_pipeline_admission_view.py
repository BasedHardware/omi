"""Read current batch admission evidence for the authenticated conversation APIs."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from database.batch_pipeline_allowance_hold import OWNERS, STATE
from database.firestore_retry import FIRESTORE_NO_RETRY

if TYPE_CHECKING:
    from database.batch_pipeline_store import FirestoreStore


def read_jobs(
    store: FirestoreStore,
    uid: str,
    conversation_ids: list[str],
    *,
    limit: int,
    timeout: float,
    state: str | None = None,
) -> list[dict[str, Any]]:
    """Query the primary's owner-scoped evidence; the sampled mirror cannot prove the current state."""
    query = (
        store.client.collection(f'{store.namespace}_jobs')
        .where('owner_id', '==', uid)
        .where('conversation_id', 'in', conversation_ids)
    )
    if state is not None:
        query = query.where('state', '==', state)
    docs = (
        query.select(
            (
                'owner_id',
                'conversation_id',
                'state',
                'compute_decision',
                'recovery_state',
                'available_at',
                'lease_until',
                'ready_at',
                # Process now (SCA-6157) orders and sizes one conversation's held units.
                'owner_key',
                'segment_id',
                'capture_at',
                'duration_seconds',
            )
        )
        .limit(limit)
        .stream(timeout=timeout, retry=FIRESTORE_NO_RETRY)
    )
    return [doc.to_dict() for doc in docs]


def read_held_unit_count(store: FirestoreStore, owner_key: str, *, timeout: float) -> int:
    """Units the allowance controller holds for this owner; 0 for an owner that was never held."""
    row = (
        store.client.collection(f'{store.namespace}_{OWNERS}')
        .document(owner_key)
        .get(timeout=timeout, retry=FIRESTORE_NO_RETRY)
    )
    count = (row.to_dict() or {}).get('held_count') if row.exists else 0
    return count if isinstance(count, int) and not isinstance(count, bool) and count > 0 else 0


def read_held_units(
    store: FirestoreStore,
    owner_key: str,
    *,
    limit: int,
    timeout: float,
    after: tuple[float, str] | None = None,
) -> list[dict[str, Any]]:
    """One cursor-ordered page of the owner's allowance-held units via the existing composite index."""
    query = (
        store.client.collection(f'{store.namespace}_jobs')
        .where('state', '==', STATE)
        .where('owner_key', '==', owner_key)
        .order_by('capture_at')
        .order_by('segment_id')
        .select(('capture_at', 'duration_seconds', 'segment_id'))
    )
    if after is not None:
        query = query.start_after({'capture_at': after[0], 'segment_id': after[1]})
    docs = query.limit(limit).stream(timeout=timeout, retry=FIRESTORE_NO_RETRY)
    return [doc.to_dict() for doc in docs]
