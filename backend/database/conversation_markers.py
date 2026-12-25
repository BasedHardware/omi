"""Live, owner-scoped conversation visibility checks."""

from collections.abc import Iterable

from google.cloud.firestore_v1 import FieldFilter

from utils.other.list_budget import LIST_READ_MIN_RPC_SECONDS, ListReadBudget, ListReadBudgetExhausted

MARKER_READ_SECONDS = 2.0


class ConversationMarkersUnavailable(RuntimeError):
    """The requested set of conversations could not be checked completely."""


def _marker_timeout(budget: ListReadBudget | None) -> float:
    if budget is None:
        return MARKER_READ_SECONDS
    # Recompute before each RPC, including after a nonempty probe, and leave
    # time for a retry and row preparation.
    timeout = min(MARKER_READ_SECONDS, budget.remaining_seconds / 2)
    if timeout < LIST_READ_MIN_RPC_SECONDS:
        raise ListReadBudgetExhausted('deadline')
    return timeout


def has_markers(uid: str, *, client=None, budget=None) -> bool:
    """Probe before reusing responses that no longer carry source references."""
    from database._client import db
    from database.firestore_retry import FIRESTORE_NO_RETRY

    if not uid:
        raise ConversationMarkersUnavailable('Invalid owner')
    client = db if client is None else client
    try:
        markers = client.collection('users').document(uid).collection('deleted_conversations')
        if budget is not None:
            budget.charge()
        timeout = _marker_timeout(budget)
        return bool(list(markers.select([]).limit(1).stream(retry=FIRESTORE_NO_RETRY, timeout=timeout)))
    except Exception as exc:
        raise ConversationMarkersUnavailable('Conversation visibility unavailable') from exc


def deleted_ids(uid: str, ids: Iterable[object], *, client=None, budget=None) -> set[str]:
    """The ids whose conversation was deleted, for callers that hold a reference and not the row.

    A deleted row is hidden in the same write as its marker, so a reader that
    has the row decides from the row and does not come here.
    """
    from database._client import db
    from database.firestore_retry import FIRESTORE_NO_RETRY

    unique: dict[str, None] = {}
    for key in ids:
        if not uid or not isinstance(key, str) or not key or '/' in key:
            raise ConversationMarkersUnavailable('Invalid conversation reference')
        unique[key] = None
    if not unique:
        return set()
    keys = list(unique)
    client = db if client is None else client
    markers = client.collection('users').document(uid).collection('deleted_conversations')
    # For larger batches a fresh, empty collection
    # proves absence for the whole batch without billing every missing key.
    probe = len(keys) >= 10 and (budget is None or budget.remaining_documents > len(keys))
    # Point misses are billed. Query document IDs in groups of at most 30.
    grouped = budget is not None and len(keys) >= 10
    size = 30 if grouped else 100
    deleted = set()
    for start in range(0, len(keys), size):
        batch = keys[start : start + size]
        refs = [markers.document(key) for key in batch]
        for attempt in range(2):
            try:
                if probe:
                    if not has_markers(uid, client=client, budget=budget):
                        return set()
                    probe = False
                timeout = _marker_timeout(budget)
                if budget is not None:
                    # Reserve the worst case including retries before issuing the query.
                    budget.charge(len(refs))
                if grouped:
                    query = markers.where(filter=FieldFilter('__name__', 'in', refs)).select([])
                    hits = list(query.stream(retry=FIRESTORE_NO_RETRY, timeout=timeout))
                    found = {hit.id for hit in hits}
                    if len(found) != len(hits) or not found.issubset(batch):
                        raise ConversationMarkersUnavailable()
                    deleted.update(found)
                    break
                snapshots = client.get_all(refs, field_paths=['id'], retry=FIRESTORE_NO_RETRY, timeout=timeout)
                seen = {}
                for snapshot in snapshots:
                    if snapshot.id in seen or type(snapshot.exists) is not bool:
                        raise ConversationMarkersUnavailable()
                    seen[snapshot.id] = snapshot.exists
                if seen.keys() != set(batch):
                    raise ConversationMarkersUnavailable()
                deleted.update(key for key, exists in seen.items() if exists)
                break
            except Exception as exc:
                if attempt or isinstance(exc, ListReadBudgetExhausted):
                    raise ConversationMarkersUnavailable('Conversation visibility unavailable') from exc
    return deleted
