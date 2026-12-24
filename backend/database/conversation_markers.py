"""Live, owner-scoped conversation visibility checks."""

from collections.abc import Iterable

from google.cloud.firestore_v1 import FieldFilter

BATCH_READ_SECONDS = 2.0


class ConversationMarkersUnavailable(RuntimeError):
    """The requested set of conversations could not be checked completely."""


def has_markers(uid: str, *, client=None, budget=None, timeout_limit: float = 2.0) -> bool:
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
        timeout = timeout_limit if budget is None else min(timeout_limit, budget.remaining_seconds / 2)
        if timeout <= 0:
            raise ConversationMarkersUnavailable()
        return bool(list(markers.select([]).limit(1).stream(retry=FIRESTORE_NO_RETRY, timeout=timeout)))
    except Exception as exc:
        raise ConversationMarkersUnavailable('Conversation visibility unavailable') from exc


def deleted_ids(
    uid: str,
    ids: Iterable[object],
    *,
    client=None,
    budget=None,
    batch_get: bool = False,
    read_deadline=None,
    export_context=None,
) -> set[str]:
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
    # A wall timeout during verification must not look like an empty page.
    if budget is not None:
        budget.visibility_pending = True
    markers = client.collection('users').document(uid).collection('deleted_conversations')
    # For larger batches a fresh, empty collection
    # proves absence for the whole batch without billing every missing key.
    probe = not batch_get and len(keys) >= 10 and (budget is None or budget.remaining_documents > len(keys))
    # For a full Home page with historical deletions, point misses would
    # double billed reads. Query document IDs in groups of at most 30.
    grouped = not batch_get and budget is not None and len(keys) >= 10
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
            if export_context is not None:
                from database.transcript_multipart import ReadDeadline

                # Each RPC is capped at five seconds. Only failed
                # attempts draw down the shared export recovery allowance.
                read_deadline = ReadDeadline.start(export_context.marker_seconds_remaining)
                limit = min(5.0, read_deadline.remaining())
            else:
                limit = BATCH_READ_SECONDS
                if read_deadline is not None:
                    limit = min(limit, read_deadline.remaining())
            try:
                timeout = limit if budget is None else min(limit, budget.remaining_seconds / 2)
                if budget is not None and standard_tail:
                    timeout = min(limit, BATCH_READ_SECONDS, budget.remaining_seconds)
                if timeout <= 0:
                    raise ConversationMarkersUnavailable()
                if probe:
                    if not has_markers(uid, client=client, budget=budget, timeout_limit=limit):
                        if budget is not None:
                            budget.visibility_pending = False
                        return set()
                    probe = False
                    if read_deadline is not None:
                        timeout = min(timeout, read_deadline.remaining())
                    if budget is not None:
                        timeout = min(timeout, budget.remaining_seconds / 2)
                        if timeout <= 0:
                            raise ConversationMarkersUnavailable()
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
                if export_context is not None:
                    export_context.marker_seconds_remaining = read_deadline.remaining()
                elif read_deadline is not None:
                    read_deadline.remaining()
                if attempt:
                    raise ConversationMarkersUnavailable('Conversation visibility unavailable') from exc
    if budget is not None:
        budget.visibility_pending = False
    return deleted
