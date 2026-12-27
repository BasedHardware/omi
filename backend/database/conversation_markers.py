"""Live, owner-scoped conversation visibility checks."""

import re
from collections.abc import Iterable, Mapping
from typing import Any

from google.api_core.exceptions import Aborted, DeadlineExceeded, GoogleAPICallError, InvalidArgument, RetryError
from google.cloud.firestore_v1 import FieldFilter

from models.pre_pairing_quarantine import is_pre_pairing_quarantined
from utils.observability.fallback import record_fallback
from utils.other.list_budget import LIST_READ_MIN_RPC_SECONDS, ListReadBudget, ListReadBudgetExhausted

BATCH_READ_SECONDS = 2.0


class ConversationMarkersUnavailable(RuntimeError):
    """The requested set of conversations could not be checked completely."""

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


class UnclearMerge(MarkerReadUnavailable):
    """A deletion marker doesn't say what became of the words. Asking again gives the same answer."""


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


# Only the owner's delete of a conversation sets one of these. It can come after a merge that left a marker.
_BY_THE_OWNER = ('owner_deleted', 'deleted', 'erases_voice_samples', 'erasure_armed', 'legal_hold_deferred')
_BY_A_MERGE = ('sync_merged_into', 'kept_by_merge')
MERGE_FIELDS = ['conversation_id', *_BY_A_MERGE, *_BY_THE_OWNER]


def names_a_document(key: str) -> bool:
    """Firestore refuses to look up any other id, so it names no conversation."""
    refused = re.fullmatch(r'\.\.?|__.*__|.*[/\ud800-\udfff].*', key, re.S)
    return not refused and 0 < len(key.encode()) <= 1500


def as_deleted(marker: Mapping[str, Any]) -> dict[str, Any]:
    """The marker as readers have to take it: if its owner deleted the conversation, no merge kept its words.

    That holds for a broken marker too, so nothing is left that ``merge_is_unclear`` could complain about.

    The caller reads ``MERGE_FIELDS``. The Go readers have the same rule (ownerDeleted, public_sources.go).
    """
    if marker.get('kept_by_merge') is not False and not any(marker.get(field) for field in _BY_THE_OWNER):
        return dict(marker)
    return {field: value for field, value in marker.items() if field not in ('conversation_id', *_BY_A_MERGE)}


def merge_is_unclear(marker: Mapping[str, Any], conversation_id: str) -> bool:
    """Whether a marker, taken by ``as_deleted``, doesn't say for sure if a merge kept the words, or where.

    The Go readers have the same rule (unclearMerge, public_sources.go).
    """
    into = marker.get('sync_merged_into')
    return (
        marker.get('conversation_id') not in (None, conversation_id)
        or marker.get('kept_by_merge') not in (None, True, False)
        or into is not None
        and not (isinstance(into, str) and names_a_document(into))
    )


def marker_ids(conversation_id: str, stored_id: object = None) -> list[str]:
    """The ids a deletion marker can have: the document id, and the stored id if it can name a document."""
    if isinstance(stored_id, str) and stored_id and stored_id != conversation_id and '/' not in stored_id:
        return [conversation_id, stored_id]
    return [conversation_id]


def deleted_in(transaction, user_ref, conversation_id: str, stored_id: object = None) -> bool:
    """Whether a marker exists, under the document id or the stored id, in a transaction before it writes."""
    markers = user_ref.collection('deleted_conversations')
    try:
        return any(
            markers.document(marker_id).get(transaction=transaction).exists
            for marker_id in marker_ids(conversation_id, stored_id)
        )
    except (Aborted, InvalidArgument):
        raise  # A contended or expired transaction is run again by its caller.
    except (GoogleAPICallError, RetryError) as exc:
        raise ConversationMarkersUnavailable('Conversation visibility unavailable') from exc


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
        raise MarkerReadUnavailable('Conversation visibility unavailable') from exc


def deleted_ids(
    uid: str,
    ids: Iterable[object],
    *,
    client=None,
    budget=None,
    batch_get: bool = False,
    read_deadline=None,
    timeout_limit: float = 2.0,
) -> set[str]:
    from database._client import db
    from database.firestore_retry import FIRESTORE_NO_RETRY
    from utils.observability.home_reads import marker_retry

    unique: dict[str, None] = {}
    for key in ids:
        if not uid or not isinstance(key, str) or not key or '/' in key:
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
    probe = not batch_get and len(keys) >= 10 and (budget is None or budget.remaining_documents > len(keys))
    # For a full Home page with historical deletions, point misses would
    # double billed reads. Query document IDs in groups of at most 30.
    grouped = not batch_get and budget is not None and len(keys) >= 10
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
    deleted: set[str] = set()
    start = 0
    while start < len(keys):
        for attempt in range(2):
            # An expired transcript parent cannot authorize even a retry.
            limit = min(timeout_limit, read_deadline.remaining()) if read_deadline is not None else timeout_limit
            try:
                retry_batch = attempt and not probe
                if probe:
                    timeout = min(limit, _marker_timeout(budget))
                    if attempt:
                        marker_retry()
                    if not has_markers(uid, client=client, budget=budget, timeout_limit=timeout):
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
                timeout = min(limit, _marker_timeout(budget, standard_tail=standard_tail))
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
                        raise MarkerReadUnavailable()
                    deleted.update(found)
                else:
                    snapshots = client.get_all(refs, field_paths=['id'], retry=FIRESTORE_NO_RETRY, timeout=timeout)
                    seen = {}
                    for snapshot in snapshots:
                        if snapshot.id in seen or type(snapshot.exists) is not bool:
                            raise MarkerReadUnavailable()
                        seen[snapshot.id] = snapshot.exists
                    if seen.keys() != set(batch):
                        raise MarkerReadUnavailable()
                    deleted.update(key for key, exists in seen.items() if exists)
                start += len(batch)
                break
            except Exception as exc:
                if read_deadline is not None:
                    read_deadline.remaining()
                if attempt or isinstance(exc, ListReadBudgetExhausted):
                    if start and budget is not None:
                        raise PartialMarkerCheck(set(keys[:start]), deleted) from exc
                    if isinstance(exc, ConversationMarkersUnavailable):
                        # Preserve the probe's timeout cause for verified-prefix recovery.
                        raise
                    raise MarkerReadUnavailable('Conversation visibility unavailable') from exc
                timed_out = isinstance(exc, (DeadlineExceeded, TimeoutError)) or (
                    isinstance(exc, ConversationMarkersUnavailable) and exc.budget_or_timeout
                )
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
