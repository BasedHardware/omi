"""Live, owner-scoped conversation visibility checks."""

from collections.abc import Iterable

from google.cloud.firestore_v1 import FieldFilter

BATCH_READ_SECONDS = 2.0


class ConversationMarkersUnavailable(RuntimeError):
    """The requested set of conversations could not be checked completely."""


def deleted_ids(uid: str, ids: Iterable[object], *, client=None, budget=None) -> set[str]:
    from database._client import db
    from database.firestore_retry import FIRESTORE_NO_RETRY
    from utils.observability.home_reads import marker_retry

    unique: dict[str, None] = {}
    for key in ids:
        if not uid or not isinstance(key, str) or not key or '/' in key:
            raise ConversationMarkersUnavailable('Invalid conversation reference')
        unique[key] = None
    if not unique:
        return set()
    keys = list(unique)
    client = db if client is None else client
    # A wall timeout during verification must not look like an empty page.
    if budget is not None:
        budget.visibility_pending = True
    markers = client.collection('users').document(uid).collection('deleted_conversations')
    # For larger batches a fresh, empty collection
    # proves absence for the whole batch without billing every missing key.
    probe = len(keys) >= 10 and (budget is None or budget.remaining_documents > len(keys))
    # For a full Home page with historical deletions, point misses would
    # double billed reads. Query document IDs in groups of at most 30.
    grouped = budget is not None and len(keys) >= 10
    if budget is not None and budget.large_conversation_page and budget.remaining_seconds <= BATCH_READ_SECONDS:
        # Near the deadline use one BatchGet for up to 100 keys. Charge every
        # point read and require an explicit result even for missing keys.
        probe = grouped = False
    standard_tail = (
        budget is not None and budget.standard_conversation_page and budget.remaining_seconds <= BATCH_READ_SECONDS
    )
    if budget is not None and standard_tail:
        budget.used_deadline_queries = True
        # A standard page needs at most two queries for its usual 50 IDs.
        # Skip the extra probe, without switching to a slower point-read stream.
        probe = False
        grouped = True
    size = 30 if grouped else 100
    deleted = set()
    for start in range(0, len(keys), size):
        batch = keys[start : start + size]
        refs = [markers.document(key) for key in batch]
        for attempt in range(2):
            try:
                timeout = 2.0 if budget is None else min(2.0, budget.remaining_seconds / 2)
                if budget is not None and standard_tail:
                    # The retry shares the deadline. Never reserve time beyond it.
                    timeout = min(BATCH_READ_SECONDS, budget.remaining_seconds)
                if timeout <= 0:
                    raise ConversationMarkersUnavailable()
                retry_batch = attempt and not probe
                if probe:
                    if budget is not None:
                        budget.charge()
                    if attempt:
                        marker_retry()
                    exists = list(markers.select([]).limit(1).stream(retry=FIRESTORE_NO_RETRY, timeout=timeout))
                    if not exists:
                        if budget is not None:
                            budget.visibility_pending = False
                        return set()
                    probe = False
                if budget is not None:
                    # Reserve the worst case including retries before issuing the query.
                    budget.charge(len(refs))
                if retry_batch:
                    marker_retry()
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
                if attempt:
                    raise ConversationMarkersUnavailable('Conversation visibility unavailable') from exc
    if budget is not None:
        budget.visibility_pending = False
    return deleted
