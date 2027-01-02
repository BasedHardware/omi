"""Live, owner-scoped conversation visibility checks."""

from collections.abc import Iterable, Mapping
from typing import Any, TypeGuard

from google.api_core.exceptions import Aborted, DeadlineExceeded, GoogleAPICallError, InvalidArgument, RetryError
from google.cloud.firestore_v1 import FieldFilter

from models.pre_pairing_quarantine import is_pre_pairing_quarantined
from utils.observability.fallback import record_fallback
from utils.other.list_budget import LIST_READ_MIN_RPC_SECONDS, ListReadBudget, ListReadBudgetExhausted

BATCH_READ_SECONDS = 2.0


class ConversationMarkersUnavailable(RuntimeError):
    """The requested set of conversations could not be checked completely."""

    operation = 'visibility'

    @property
    def budget_or_timeout(self) -> bool:
        return isinstance(self.__cause__, (ListReadBudgetExhausted, DeadlineExceeded, TimeoutError))


def _marker_timeout(budget: ListReadBudget | None, *, standard_tail: bool = False) -> float:
    if budget is None:
        return 2.0
    # Recompute before each RPC, including after a nonempty probe. Allow
    # slow reads past 2 s while leaving time for a retry and row preparation.
    # Standard deadline queries skip the probe and can use the remaining time.
    remaining = budget.remaining_seconds
    timeout = min(BATCH_READ_SECONDS, remaining) if standard_tail else remaining / 2
    if timeout < LIST_READ_MIN_RPC_SECONDS:
        raise ListReadBudgetExhausted('deadline')
    return timeout


class InvalidConversationReference(ConversationMarkersUnavailable):
    """A stored reference cannot name a conversation. Asking again gives the same answer."""


class MarkerReadUnavailable(ConversationMarkersUnavailable):
    """A deletion-marker lookup failed, as distinct from an unreadable source."""

    operation = 'unknown'
    attempt: int | None = None
    first_timeout_operation: str | None = None
    missing_id: str | None = None
    in_disclosure = False


class PartialMarkerCheck(MarkerReadUnavailable):
    """Only IDs in fully checked batches have a known deletion status."""

    def __init__(self, checked: set[str], deleted: set[str]):
        super().__init__('Conversation visibility unavailable')
        self.checked = checked
        self.deleted = deleted


def changes_protection_level(row: Mapping[str, Any]) -> bool:
    """Whether a protection-level change covers this conversation. A shared one keeps its level; a deleted
    one, or one with the pre-pairing mark, is answered as missing."""
    return not (row.get('deleted') or row.get('visibility') in ('public', 'shared') or is_pre_pairing_quarantined(row))


def marker_ids(conversation_id: str, stored_id: object = None) -> list[str]:
    """The ids a deletion marker can have: the document id, and the stored id if it can name a document."""
    if isinstance(stored_id, str) and stored_id and stored_id != conversation_id and '/' not in stored_id:
        return [conversation_id, stored_id]
    return [conversation_id]


MERGE_FIELDS = ('kept_by_merge', 'sync_merged_into')


def _kept_by_merge(snapshot):
    data = snapshot.to_dict() if hasattr(snapshot, 'to_dict') else None
    return isinstance(data, dict) and any(data.get(field) for field in MERGE_FIELDS)


def valid_marker_id(key: object) -> TypeGuard[str]:
    return isinstance(key, str) and bool(key) and '/' not in key


def deleted_in(
    transaction, user_ref, conversation_id: str, stored_id: object = None, *, merged: set[str] | None = None
) -> bool:
    """Whether a marker exists, under the document id or the stored id, in a transaction before it writes."""
    if not valid_marker_id(conversation_id):
        raise InvalidConversationReference('Invalid conversation reference')
    markers = user_ref.collection('deleted_conversations')
    try:
        found = False
        for marker_id in marker_ids(conversation_id, stored_id):
            snapshot = markers.document(marker_id).get(transaction=transaction)
            exists = snapshot.exists
            if type(exists) is not bool:
                raise MarkerReadUnavailable('Conversation visibility unavailable')
            if exists:
                if merged is None:
                    return True
                found = True
                if not _kept_by_merge(snapshot):
                    return True
        if found and merged is not None:
            merged.add(conversation_id)
        return found
    except (Aborted, InvalidArgument):
        raise  # A contended or expired transaction is run again by its caller.
    except (GoogleAPICallError, RetryError) as exc:
        raise ConversationMarkersUnavailable('Conversation visibility unavailable') from exc


def linked_deleted_in(transaction, user_ref, key, *, merged=None):
    if not valid_marker_id(key):
        return True
    doc = user_ref.collection('conversations').document(key).get(transaction=transaction, field_paths=['id'])
    return deleted_in(transaction, user_ref, key, (doc.to_dict() or {}).get('id'), merged=merged)


def list_visibility(uid: str, ids: Iterable[str], **options) -> tuple[set[str], set[str]]:
    """Return removed and unchecked IDs separately for partial responses."""
    keys = list(dict.fromkeys(ids))
    invalid = {key for key in keys if not valid_marker_id(key)}
    keys = [key for key in keys if key not in invalid]
    if not keys:
        return invalid, set()
    try:
        return invalid | deleted_ids(uid, keys, compact=True, **options), set()
    except PartialMarkerCheck as error:
        return invalid | error.deleted, set(keys).difference(error.checked)
    except ConversationMarkersUnavailable:
        return invalid, set(keys)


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
            raise MarkerReadUnavailable()
        return bool(list(markers.select([]).limit(1).stream(retry=FIRESTORE_NO_RETRY, timeout=timeout)))
    except Exception as exc:
        failure = MarkerReadUnavailable('Conversation visibility unavailable')
        failure.operation = 'probe'
        failure.attempt = 1
        raise failure from exc


def deleted_ids(
    uid: str,
    ids: Iterable[object],
    *,
    client=None,
    budget=None,
    merged: set[str] | None = None,
    batch_get: bool = False,
    compact: bool = False,
    reserve=None,
    read_deadline=None,
    export_context=None,
    timeout_limit: float = 2.0,
    query_retry_timeout_limit: float | None = None,
) -> set[str]:
    from database._client import db
    from database.firestore_retry import FIRESTORE_NO_RETRY
    from utils.observability.home_reads import marker_retry

    fields = list(MERGE_FIELDS) if merged is not None else []
    unique: dict[str, None] = {}
    for key in ids:
        if not uid or not valid_marker_id(key):
            raise InvalidConversationReference('Invalid conversation reference')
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
    probe = (
        not batch_get
        and len(keys) >= (2 if compact else 10)
        and (budget is None or budget.remaining_documents > len(keys))
    )
    # For a full Home page with historical deletions, point misses would
    # double billed reads. Query document IDs in groups of at most 30.
    grouped = not batch_get and ((compact and len(keys) > 1) or (budget is not None and len(keys) >= 10))
    large_page_budget = budget if budget is not None and budget.large_conversation_page else None
    if large_page_budget is not None and large_page_budget.remaining_seconds <= BATCH_READ_SECONDS:
        probe = False
    standard_tail = (
        budget is not None and budget.standard_conversation_page and budget.remaining_seconds <= BATCH_READ_SECONDS
    )
    if budget is not None and standard_tail:
        budget.used_deadline_queries = True
        # A standard page needs at most two queries for its usual 50 IDs.
        # Skip the extra probe, without switching to a slower point-read stream.
        probe = False
        grouped = True
    # A small marker history can answer the whole batch. Bound the probe by
    # the number of ID queries it would replace and leave room for those queries.
    marker_window = 0
    if probe and isinstance(budget, ListReadBudget) and budget.route in {'daily_summaries', 'action-item-ids'}:
        marker_window = min(31, (len(keys) + 29) // 30, budget.remaining_documents - len(keys))
    deleted: set[str] = set()
    start = 0
    while start < len(keys):
        first_timeout_operation = None
        attempt_limit = timeout_limit
        for attempt in range(1 if reserve else 2):
            if export_context is not None:
                from database.transcript_multipart import ReadDeadline

                # Only failed attempts spend the export's shared recovery allowance.
                read_deadline = ReadDeadline.start(export_context.marker_seconds_remaining)
            # An expired transcript parent cannot authorize even a retry.
            limit = min(attempt_limit, read_deadline.remaining()) if read_deadline is not None else attempt_limit
            try:
                retry_batch = attempt and not probe
                if probe:
                    timeout = (
                        limit
                        if export_context is not None
                        else min(limit, reserve(1) if reserve else _marker_timeout(budget))
                    )
                    if attempt:
                        marker_retry()
                    if marker_window > 1 and budget is not None:
                        budget.charge(marker_window)
                        hits = list(
                            markers.select(fields)
                            .limit(marker_window)
                            .stream(retry=FIRESTORE_NO_RETRY, timeout=timeout)
                        )
                        budget.check()
                        # A full window proves nothing about the remaining markers.
                        if len(hits) < marker_window:
                            if merged is not None:
                                merged.update(hit.id for hit in hits if hit.id in unique and _kept_by_merge(hit))
                            budget.visibility_pending = False
                            return unique.keys() & {hit.id for hit in hits}
                    elif not has_markers(uid, client=client, budget=budget, timeout_limit=timeout):
                        if budget is not None:
                            budget.visibility_pending = False
                        return set()
                    probe = False
                    if read_deadline is not None:
                        limit = min(limit, read_deadline.remaining())
                # A slow probe or earlier group can leave too little time for
                # sequential queries. Batch only the still-unverified suffix.
                if large_page_budget is not None and large_page_budget.remaining_seconds <= BATCH_READ_SECONDS:
                    probe = grouped = False
                size = 30 if grouped else 100
                batch = keys[start : start + size]
                refs = [markers.document(key) for key in batch]
                timeout = (
                    limit
                    if export_context is not None
                    else min(
                        limit, reserve(len(refs)) if reserve else _marker_timeout(budget, standard_tail=standard_tail)
                    )
                )
                if budget is not None:
                    # Reserve the worst case including retries before issuing the query.
                    budget.charge(len(refs))
                if retry_batch:
                    marker_retry()
                if grouped:
                    from database.firestore_read_scope import request_read_budget

                    query = markers.where(filter=FieldFilter('__name__', 'in', refs)).select(fields)
                    # At most one match per key. Nested SDK budgets require the bound on the query itself.
                    nested = request_read_budget.get()
                    if nested is not None and nested.require_bounded_queries:
                        query = query.limit(len(refs))
                    hits = list(query.stream(retry=FIRESTORE_NO_RETRY, timeout=timeout))
                    found = {hit.id for hit in hits}
                    if len(found) != len(hits) or not found.issubset(batch):
                        raise MarkerReadUnavailable()
                    if merged is not None:
                        merged.update(hit.id for hit in hits if _kept_by_merge(hit))
                    deleted.update(found)
                else:
                    snapshots = client.get_all(
                        refs, field_paths=['id', *fields], retry=FIRESTORE_NO_RETRY, timeout=timeout
                    )
                    seen = {}
                    for snapshot in snapshots:
                        if snapshot.id in seen or type(snapshot.exists) is not bool:
                            raise MarkerReadUnavailable()
                        seen[snapshot.id] = snapshot.exists
                        if merged is not None and snapshot.exists and _kept_by_merge(snapshot):
                            merged.add(snapshot.id)
                    if seen.keys() != set(batch):
                        missing = MarkerReadUnavailable()
                        missing.missing_id = min(set(batch) - seen.keys(), default=None)
                        raise missing
                    deleted.update(key for key, exists in seen.items() if exists)
                start += len(batch)
                break
            except Exception as exc:
                if read_deadline is not None:
                    remaining = read_deadline.remaining()
                    if export_context is not None:
                        export_context.marker_seconds_remaining = remaining
                operation = 'probe' if probe else 'query' if grouped else 'batch_get'
                if reserve or attempt or isinstance(exc, ListReadBudgetExhausted):
                    failure: MarkerReadUnavailable
                    if start and (budget is not None or compact):
                        failure = PartialMarkerCheck(set(keys[:start]), deleted)
                    elif isinstance(exc, MarkerReadUnavailable):
                        failure = exc
                    elif isinstance(exc, ConversationMarkersUnavailable):
                        raise
                    else:
                        failure = MarkerReadUnavailable('Conversation visibility unavailable')
                    failure.operation = operation
                    failure.attempt = attempt + 1
                    failure.first_timeout_operation = first_timeout_operation
                    if failure is exc:
                        raise  # Preserve the probe's timeout cause for verified-prefix recovery.
                    raise failure from exc
                timed_out = isinstance(exc, (DeadlineExceeded, TimeoutError)) or (
                    isinstance(exc, ConversationMarkersUnavailable) and exc.budget_or_timeout
                )
                if timed_out:
                    first_timeout_operation = operation
                if operation == 'query' and isinstance(exc, DeadlineExceeded) and query_retry_timeout_limit is not None:
                    # Only this batch's retry gets more time. Recheck the remaining budget before the RPC.
                    attempt_limit = query_retry_timeout_limit
                if large_page_budget is not None and grouped and timed_out:
                    # Spend the existing retry on an independent BatchGet.
                    # A timeout never proves that any of these keys is absent.
                    probe = grouped = False
                    record_fallback(
                        component='firestore_read',
                        from_mode='marker_query',
                        to_mode='batch_get',
                        reason='timeout',
                        outcome='degraded',
                    )
    if budget is not None:
        budget.visibility_pending = False
    return deleted
