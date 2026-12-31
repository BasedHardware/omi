from database import conversation_markers
from database.conversation_sources import memory_conversation_ids
import copy
import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set, cast

from fastapi import HTTPException
from google.cloud.firestore_v1 import FieldFilter, LastUpdateOption, Query

from config.memory_confidence import CONFIDENCE_BANDS
from database.legal_holds import assert_destructive_gate_still_ours
from database import memory_ledger
from database.firestore_index_registry import (
    REVIEW_QUEUE_BY_CONFLICT_QUERY,
    REVIEW_QUEUE_BY_FACT_QUERY,
    REVIEW_QUEUE_BY_STATUS_QUERY,
    REVIEW_QUEUE_BY_STATUS_ID_QUERY,
    REVIEW_QUEUE_ORDERED_QUERY,
)
from database import short_term_memories as short_term_db
from database.memory_non_active_routes import (
    NonActiveRoute,
    NonActiveRouteOutcome,
    persist_non_active_route_outcome,
)
from database.read_boundary import parse_snapshot_or_none, parse_snapshot_strict
from models.memory_review import is_review_target
from models.product_memory import MAX_MEMORY_ARGUMENTS_JSON_BYTES, MemoryItem, MemoryItemStatus
from ._client import db, get_firestore_client

users_collection = 'users'
review_queue_collection = 'memory_review_queue'
review_queue_state_collection = 'memory_state'
corrections_collection = 'memory_corrections'
REVIEW_PURGE_ARRAY_CONTAINS_ANY_CHUNK_SIZE = 30
REVIEW_PURGE_PAGE_SIZE = 100
REVIEW_LIST_PAGE_SIZE = 100
REVIEW_LIST_STALE_PAGE_ALLOWANCE = 2
REVIEW_LIST_MAX_LIMIT = 500
REVIEW_LIST_LEGACY_SCAN_LIMIT = 100
REVIEW_LIST_LEGACY_CURSOR_SCHEMA_VERSION = 'memory_review_legacy_scan_cursor.v1'
REVIEW_LIST_LEGACY_CREATED_AT_SENTINEL = datetime.min.replace(tzinfo=timezone.utc)
REVIEW_EXPIRE_PAGE_SIZE = 100
REVIEW_EXPIRE_REASON = 'review_queue_expired_by_owner'
_UNREAD_SOURCE_SNAPSHOT = object()

ACTION_POLICY: Dict[str, Set[str]] = {
    'accepted': {'answers', 'actions'},
    'pending': {'answers_with_disclaimer'},
    'pending_review': {'answers_with_disclaimer'},
    'contradicted': {'uncertainty_history'},
    'rejected': {'audit_debug'},
    'dropped': set(),
    'expired': set(),
    'tombstoned': set(),
    'source_tombstoned': set(),
}


def permitted_uses(status: str) -> Set[str]:
    return ACTION_POLICY.get(status, set())


def can_use_for_action(status: str, action_kind: str) -> bool:
    if action_kind == 'irreversible':
        return 'actions' in permitted_uses(status)
    return bool(permitted_uses(status))


def expire_review_conflicts(
    uid: str,
    *,
    created_before: datetime,
    dry_run: bool = True,
    firestore_client: Any = None,
) -> Dict[str, Dict[str, int]]:
    """Retire old pending reviews without invoking any memory resolution authority.

    Counts cover eligible rows only, grouped by resulting status and authority.
    Scan document IDs so sparse historical rows need no new composite index.
    A concurrent update fails the precondition instead of overwriting a decision;
    rerunning is safe, including after a partially completed pass.
    """
    if created_before.tzinfo is None or created_before.utcoffset() is None:
        raise ValueError('created_before must be timezone-aware')
    client = firestore_client if firestore_client is not None else get_firestore_client()
    queue_ref = client.collection(users_collection).document(uid).collection(review_queue_collection)
    query = queue_ref.select(['status', 'authority', 'created_at']).order_by('__name__')
    counts: Dict[str, Dict[str, int]] = {}
    cursor: Any = None
    while True:
        page_query = query.start_after(cursor) if cursor is not None else query
        documents = list(page_query.limit(REVIEW_EXPIRE_PAGE_SIZE).stream())
        if not documents:
            break
        for document in documents:
            item = document.to_dict() or {}
            status = item.get('status')
            created_at = item.get('created_at')
            if status not in {'pending', 'pending_review'}:
                continue
            if (
                not isinstance(created_at, datetime)
                or created_at.tzinfo is None
                or created_at.utcoffset() is None
                or created_at >= created_before
            ):
                continue
            authority = item.get('authority')
            authority = (
                'canonical_memory' if authority == 'canonical_memory' else 'legacy' if not authority else 'other'
            )
            if not dry_run:
                now = datetime.now(timezone.utc)
                document.reference.update(
                    {
                        'status': 'expired',
                        'resolved_at': now,
                        'updated_at': now,
                        'reason': REVIEW_EXPIRE_REASON,
                        'permitted_uses': [],
                    },
                    option=LastUpdateOption(document.update_time),
                )
                status = 'expired'
            status_counts = counts.setdefault(status, {})
            status_counts[authority] = status_counts.get(authority, 0) + 1
        if len(documents) < REVIEW_EXPIRE_PAGE_SIZE:
            break
        cursor = documents[-1]
    return counts


def purge_stale_review_conflicts_for_memories(
    uid: str,
    memory_ids: List[str],
    *,
    reason: str = "source_memory_deleted",
    db_client: Any = None,
    include_legacy_commits: bool = False,
    preserve_source_replacement_receipts: bool = False,
    revalidate_gate: bool = False,
    gate_kind: str = "explicit_memory_deletion",
    keep_live: bool = False,
    pending_merges: Optional[set[str]] = None,
) -> List[str]:
    """Purge every review-derived record that references removed memories.

    ``keep_live`` is for a delivery that may be older than the memory: it deletes only what the
    stored memories, read after the reviews, show to be stale. A deletion never passes it.
    """
    target_ids = sorted({memory_id for memory_id in memory_ids if memory_id})
    if not target_ids:
        return []

    purged: Set[str] = set()
    seen_documents: Set[str] = set()
    client = db_client if db_client is not None else db
    users_ref = client.collection(users_collection)
    if hasattr(users_ref, 'document'):
        queue_ref = users_ref.document(uid).collection(review_queue_collection)
    else:
        queue_ref = client.collection(f'{users_collection}/{uid}/{review_queue_collection}')

    for offset in range(0, len(target_ids), REVIEW_PURGE_ARRAY_CONTAINS_ANY_CHUNK_SIZE):
        target_chunk = target_ids[offset : offset + REVIEW_PURGE_ARRAY_CONTAINS_ANY_CHUNK_SIZE]
        query_specs = (
            (
                REVIEW_QUEUE_BY_FACT_QUERY,
                {'fact_ids': target_chunk},
            ),
            (
                REVIEW_QUEUE_BY_CONFLICT_QUERY,
                {'conflict_ids': target_chunk},
            ),
        )
        for query_spec, query_values in query_specs:
            query = query_spec.build(
                queue_ref,
                query_values,
                field_filter_factory=FieldFilter,
            ).order_by('__name__')
            cursor: Any = None
            while True:
                page_query = query.start_after(cursor) if cursor is not None else query
                page = list(page_query.limit(REVIEW_PURGE_PAGE_SIZE).stream())
                if not page:
                    break
                live = _live_review_ids(uid, page, set(target_chunk), db_client=client) if keep_live else set()
                for doc in page:
                    if doc.id in live:
                        continue
                    document_path = str(getattr(doc.reference, 'path', '') or f'{uid}:{doc.id}')
                    if document_path in seen_documents:
                        continue

                    raw: object = doc.to_dict()
                    item: Dict[str, Any] = cast(Dict[str, Any], raw) if isinstance(raw, dict) else {}
                    referenced = _review_referenced_memory_ids(item)
                    if not referenced.intersection(target_chunk):
                        continue
                    seen_documents.add(document_path)

                    # Review IDs are deterministic hashes of candidate/source
                    # material, so even a redacted row is a dictionary oracle.
                    # The server-keyed deletion receipt is the only surviving
                    # audit fence; remove this derived document whole.
                    if revalidate_gate:
                        assert_destructive_gate_still_ours(uid, gate_kind, firestore_client=client)
                    memory_ledger.erase_memory_history(uid, client, doc.reference)
                    purged.add(str(item.get('review_id') or doc.id))

                if len(page) < REVIEW_PURGE_PAGE_SIZE:
                    break
                cursor = page[-1]
    if keep_live:
        # Correction history of a memory that still exists is its owner's audit trail.
        stored = _read_memory_items(uid, target_ids, db_client=client)
        target_ids = [memory_id for memory_id in target_ids if _memory_is_gone(stored.get(memory_id))]
    _purge_correction_history_for_memories(
        uid,
        target_ids,
        revalidate_gate=revalidate_gate,
        gate_kind=gate_kind,
        reason=reason,
        db_client=client,
    )
    if include_legacy_commits:
        memory_ledger.purge_canonical_privacy_history_for_memories(
            uid,
            target_ids,
            firestore_client=client,
            preserve_source_replacement_receipts=preserve_source_replacement_receipts,
            pending_merges=pending_merges,
            revalidate_gate=revalidate_gate,
            gate_kind=gate_kind,
        )
    return sorted(purged)


def _read_memory_items(uid: str, memory_ids: List[str], *, db_client: Any) -> Dict[str, MemoryItem]:
    """Stored memories by id. A malformed one raises, so a caller cannot take it for a deleted one."""
    path = f'{users_collection}/{uid}/memory_items'
    refs = [db_client.document(f'{path}/{memory_id}') for memory_id in memory_ids]
    found = (snapshot for snapshot in db_client.get_all(refs) if snapshot.exists) if refs else ()
    return {snapshot.id: parse_snapshot_strict(MemoryItem, snapshot) for snapshot in found}


def _memory_is_gone(item: Optional[MemoryItem]) -> bool:
    return item is None or item.status == MemoryItemStatus.tombstoned


def _live_review_ids(uid: str, page: List[Any], target_ids: Set[str], *, db_client: Any) -> Set[str]:
    """Pending reviews on this page that still ask about their memory's current revision.

    Canonical apply writes a memory and its review in one transaction, and the memories are read
    here after the reviews. So a review that does not match has been overtaken for good, and one
    that does match is newer than the delivery asking for the purge.
    """
    reviews = {doc.id: cast(Dict[str, Any], doc.to_dict() or {}) for doc in page}
    needed = {
        review_id: {str(review.get('fact_id') or '')} | (_review_referenced_memory_ids(review) & target_ids)
        for review_id, review in reviews.items()
        if _is_canonical_review_item(review) and review.get('status') in {'pending', 'pending_review'}
    }
    memory_ids = sorted({memory_id for ids in needed.values() for memory_id in ids if memory_id})
    stored = _read_memory_items(uid, memory_ids, db_client=db_client)
    return {
        review_id
        for review_id, ids in needed.items()
        if not any(_memory_is_gone(stored.get(memory_id)) for memory_id in ids)
        and _review_matches_source(reviews[review_id], stored[reviews[review_id]['fact_id']])
    }


def _contains_deleted_memory_identity(value: Any, target_ids: Set[str]) -> bool:
    """Find exact legacy memory identities in arbitrarily shaped correction audit data."""

    if isinstance(value, str):
        return value in target_ids
    if isinstance(value, dict):
        return any(_contains_deleted_memory_identity(child, target_ids) for child in value.values())
    if isinstance(value, (list, tuple, set)):
        return any(_contains_deleted_memory_identity(child, target_ids) for child in value)
    return False


def _purge_correction_history_for_memories(
    uid: str,
    memory_ids: List[str],
    *,
    reason: str,
    db_client: Any,
    revalidate_gate: bool = False,
    gate_kind: str = "explicit_memory_deletion",
) -> List[str]:
    """Exhaustively scrub legacy and current correction rows for deleted IDs.

    Older rows predate ``fact_id``/``referenced_memory_ids`` fields and can hold
    content in nested mutation structures.  A bounded page scan is therefore
    required for privacy completeness; it is deliberately not a silent indexed
    prefix lookup.
    """

    target_ids = {memory_id for memory_id in memory_ids if memory_id}
    if not target_ids:
        return []
    users_ref = db_client.collection(users_collection)
    if hasattr(users_ref, 'document'):
        corrections_ref = users_ref.document(uid).collection(corrections_collection)
    else:
        corrections_ref = db_client.collection(f'{users_collection}/{uid}/{corrections_collection}')
    query = corrections_ref.order_by('__name__')
    cursor: Any = None
    scrubbed: List[str] = []
    while True:
        page_query = query.start_after(cursor) if cursor is not None else query
        page = list(page_query.limit(REVIEW_PURGE_PAGE_SIZE).stream())
        if not page:
            break
        for doc in page:
            raw = doc.to_dict()
            item = cast(Dict[str, Any], raw) if isinstance(raw, dict) else {}
            if not _contains_deleted_memory_identity(item, target_ids):
                continue
            # Legacy correction document IDs embed review/fact identities, so
            # payload redaction alone cannot meet source-identifier deletion.
            # The canonical deletion receipt is the bounded audit authority;
            # derived correction history is removed completely.
            if revalidate_gate:
                assert_destructive_gate_still_ours(uid, gate_kind, firestore_client=db_client)
            memory_ledger.erase_memory_history(uid, db_client, doc.reference)
            scrubbed.append(str(item.get('correction_id') or doc.id))
        if len(page) < REVIEW_PURGE_PAGE_SIZE:
            break
        cursor = page[-1]
    return sorted(scrubbed)


def _review_referenced_memory_ids(item: Dict[str, Any]) -> Set[str]:
    referenced: Set[str] = set()
    fact_id = item.get('fact_id')
    if isinstance(fact_id, str) and fact_id:
        referenced.add(fact_id)
    candidate_raw: object = item.get('candidate')
    candidate = cast(Dict[str, Any], candidate_raw) if isinstance(candidate_raw, dict) else {}
    candidate_id = candidate.get('id')
    if isinstance(candidate_id, str) and candidate_id:
        referenced.add(candidate_id)
    for field_name in ('conflict_with', 'referenced_memory_ids'):
        values_raw: object = item.get(field_name)
        if isinstance(values_raw, list):
            referenced.update(value for value in cast(List[Any], values_raw) if isinstance(value, str) and value)
    return referenced


def _review_conflict_sort_key(item: Dict[str, Any]) -> tuple[float, datetime]:
    impact_value: float = cast(float, item.get('impact') or 0.0)
    # Use a tz-aware sentinel: stored created_at is tz-aware, and on an impact tie the sort compares
    # the datetimes, so a naive datetime.min would raise "can't compare naive and aware" -> 500.
    created_value: datetime = cast(datetime, item.get('created_at') or REVIEW_LIST_LEGACY_CREATED_AT_SENTINEL)
    return (impact_value, created_value)


def _review_matches_source(item: Dict[str, Any], source: MemoryItem) -> bool:
    """Whether a canonical review was written for exactly this revision of its memory."""
    return (
        source.status == MemoryItemStatus.active
        and source.ledger_commit_id == item.get('source_commit_id')
        and source.item_revision == item.get('source_item_revision')
        and source.content_hash == item.get('source_content_hash')
        and (source.promotion or {}).get('route') == 'review'
    )


def _authoritative_canonical_review_projection(
    uid: str,
    item: Dict[str, Any],
    *,
    source_snapshot: Any = _UNREAD_SOURCE_SNAPSHOT,
) -> Dict[str, Any]:
    """Fail closed when a derived canonical review no longer owns its source item."""
    if not _is_canonical_review_item(item):
        return item
    memory_id = str(item.get('fact_id') or '').strip()
    candidate_raw: object = item.get('candidate')
    candidate = cast(Dict[str, Any], candidate_raw) if isinstance(candidate_raw, dict) else {}
    candidate_id = memory_id or str(candidate.get('id') or '').strip()
    redacted = {
        **item,
        'candidate': {'id': candidate_id} if candidate_id else {},
        'permitted_uses': [],
    }
    if item.get('status') not in {'pending', 'pending_review'}:
        return redacted
    if not memory_id:
        return {**redacted, 'status': 'tombstoned', 'reason': 'canonical_review_identity_missing'}
    snapshot = source_snapshot
    if snapshot is _UNREAD_SOURCE_SNAPSHOT:
        snapshot = db.collection(users_collection).document(uid).collection('memory_items').document(memory_id).get()
    if not getattr(snapshot, 'exists', False):
        return {**redacted, 'status': 'tombstoned', 'reason': 'canonical_review_source_missing'}
    source = parse_snapshot_or_none(MemoryItem, snapshot)
    if source is None:
        return {**redacted, 'status': 'tombstoned', 'reason': 'canonical_review_source_invalid'}
    if not _review_matches_source(item, source):
        return {**redacted, 'status': 'tombstoned', 'reason': 'canonical_review_source_stale'}
    return item


def _authoritative_canonical_review_page(uid: str, items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Batch canonical source reads so each bounded queue page costs one source round trip."""
    canonical_memory_ids = sorted(
        {
            str(item.get('fact_id') or '').strip()
            for item in items
            if _is_canonical_review_item(item)
            and item.get('status') in {'pending', 'pending_review'}
            and str(item.get('fact_id') or '').strip()
        }
    )
    source_snapshots: Dict[str, Any] = {memory_id: None for memory_id in canonical_memory_ids}
    if canonical_memory_ids:
        source_collection = db.collection(users_collection).document(uid).collection('memory_items')
        source_refs = [source_collection.document(memory_id) for memory_id in canonical_memory_ids]
        for snapshot in db.get_all(source_refs):
            source_id = str(getattr(snapshot, 'id', '') or '').strip()
            if source_id in source_snapshots:
                source_snapshots[source_id] = snapshot

    sources = []
    for item in items:
        snapshot = source_snapshots.get(str(item.get('fact_id') or '').strip())
        source = snapshot.to_dict() if snapshot is not None and snapshot.exists else {}
        sources.append([key for row in (item, source) for key in memory_conversation_ids(row) if key])
    invalid = {key for group in sources for key in group if '/' in key}
    removed = invalid | (
        conversation_markers.deleted_ids(
            uid, (key for group in sources for key in group if key not in invalid), client=db, compact=True
        )
        if any(sources)
        else set()
    )
    projected: List[Dict[str, Any]] = []
    for item, keys in zip(items, sources):
        if not removed.isdisjoint(keys):
            projected.append({})
            continue
        if _is_canonical_review_item(item):
            memory_id = str(item.get('fact_id') or '').strip()
            projected.append(
                _authoritative_canonical_review_projection(
                    uid,
                    item,
                    source_snapshot=source_snapshots.get(memory_id),
                )
            )
        else:
            projected.append(item)
    return projected


def _stale_review_self_heal_update(
    item: Dict[str, Any],
    projected: Dict[str, Any],
    *,
    now: datetime,
) -> Optional[Dict[str, Any]]:
    """Build the idempotent redaction that removes one stale row from pending scans."""
    if (
        not _is_canonical_review_item(item)
        or item.get('status') not in {'pending', 'pending_review'}
        or projected.get('status') != 'tombstoned'
    ):
        return None
    return {
        'status': 'tombstoned',
        'previous_status': item.get('previous_status', item.get('status')),
        'reason': projected.get('reason') or 'canonical_review_source_stale',
        'candidate': projected.get('candidate') or {},
        'permitted_uses': [],
        'resolved_at': item.get('resolved_at') or now,
        'updated_at': now,
    }


def _repair_scanned_review_documents(
    documents: List[Any],
    original_items: List[Dict[str, Any]],
    projected_items: List[Dict[str, Any]],
    *,
    backfill_rank_fields: bool = False,
) -> None:
    """Redact stale rows and drain sparse rows into the normal ranked query."""
    now = datetime.now(timezone.utc)
    for document, item, projected in zip(documents, original_items, projected_items):
        update = _stale_review_self_heal_update(item, projected, now=now) or {}
        if backfill_rank_fields:
            if 'impact' not in item:
                update['impact'] = 0.0
            if 'created_at' not in item:
                update['created_at'] = REVIEW_LIST_LEGACY_CREATED_AT_SENTINEL
        if not update:
            continue
        reference = getattr(document, 'reference', None)
        if reference is None:
            raise RuntimeError('review queue snapshot is missing its document reference')
        update_time = getattr(document, 'update_time', None)
        if update_time is None:
            # Without a snapshot version this repair cannot protect a concurrent resolution.
            continue
        reference.update(update, option=LastUpdateOption(update_time))


def _legacy_scan_cursor_ref(uid: str, status: str) -> Any:
    status_digest = hashlib.sha256(status.encode('utf-8')).hexdigest()[:16]
    return (
        db.collection(users_collection)
        .document(uid)
        .collection(review_queue_state_collection)
        .document(f'review_queue_legacy_scan_{status_digest}')
    )


def _read_legacy_scan_cursor(uid: str, status: str) -> Optional[str]:
    cursor_ref = _legacy_scan_cursor_ref(uid, status)
    snapshot = cursor_ref.get()
    if not getattr(snapshot, 'exists', False):
        return None
    raw: object = snapshot.to_dict()
    payload = cast(Dict[str, Any], raw) if isinstance(raw, dict) else {}
    cursor_id = payload.get('last_review_id')
    if (
        payload.get('schema_version') == REVIEW_LIST_LEGACY_CURSOR_SCHEMA_VERSION
        and payload.get('uid') == uid
        and payload.get('status') == status
        and isinstance(cursor_id, str)
        and cursor_id
    ):
        return cursor_id
    # A malformed operational cursor must not pin the compatibility lane.
    cursor_ref.delete()
    return None


def _advance_legacy_scan_cursor(
    uid: str,
    status: str,
    *,
    prior_cursor_id: Optional[str],
    documents: List[Any],
) -> None:
    cursor_ref = _legacy_scan_cursor_ref(uid, status)
    if len(documents) >= REVIEW_LIST_LEGACY_SCAN_LIMIT:
        cursor_ref.set(
            {
                'schema_version': REVIEW_LIST_LEGACY_CURSOR_SCHEMA_VERSION,
                'uid': uid,
                'status': status,
                'last_review_id': documents[-1].id,
                'updated_at': datetime.now(timezone.utc),
            }
        )
    elif prior_cursor_id is not None:
        # The scan reached the tail. Wrap on the next request so newly created
        # sparse rows cannot remain behind an old cursor forever.
        cursor_ref.delete()


def list_review_conflicts(uid: str, status: str = 'pending', limit: int = 100) -> List[Dict[str, Any]]:
    queue_ref = db.collection(users_collection).document(uid).collection(review_queue_collection)
    effective_limit = max(0, min(int(limit), REVIEW_LIST_MAX_LIMIT))
    if effective_limit == 0:
        return []
    if status:
        query = REVIEW_QUEUE_BY_STATUS_QUERY.build(
            queue_ref,
            {'status': status},
            field_filter_factory=FieldFilter,
        )
    else:
        query = REVIEW_QUEUE_ORDERED_QUERY.build(queue_ref, {}, field_filter_factory=FieldFilter)
    query = (
        query.order_by('impact', direction=Query.DESCENDING)
        .order_by('created_at', direction=Query.DESCENDING)
        .order_by('__name__', direction=Query.DESCENDING)
    )

    page_size = min(effective_limit, REVIEW_LIST_PAGE_SIZE)
    required_pages = (effective_limit + page_size - 1) // page_size
    max_pages = required_pages + REVIEW_LIST_STALE_PAGE_ALLOWANCE
    items: List[Dict[str, Any]] = []
    review_ids: Set[str] = set()
    stale_documents: List[Any] = []
    stale_original_items: List[Dict[str, Any]] = []
    stale_projected_items: List[Dict[str, Any]] = []
    cursor: Any = None
    for _page_number in range(max_pages):
        page_query = query.start_after(cursor) if cursor is not None else query
        documents = list(page_query.limit(page_size).stream())
        if not documents:
            break
        page_items: List[Dict[str, Any]] = []
        for document in documents:
            raw: object = document.to_dict()
            item: Dict[str, Any] = cast(Dict[str, Any], raw) if isinstance(raw, dict) else {}
            item.setdefault('review_id', document.id)
            page_items.append(item)
        projected_page = _authoritative_canonical_review_page(uid, page_items)
        if status:
            stale_documents.extend(documents)
            stale_original_items.extend(page_items)
            stale_projected_items.extend(projected_page)
        for item in projected_page:
            if not item:
                continue
            if status and item.get('status') != status:
                continue
            review_id = str(item.get('review_id') or '').strip()
            if review_id in review_ids:
                continue
            if review_id:
                review_ids.add(review_id)
            items.append(item)
            if len(items) >= effective_limit:
                break
        if len(items) >= effective_limit:
            break
        if len(documents) < page_size:
            break
        cursor = documents[-1]

    if status:
        _repair_scanned_review_documents(
            stale_documents,
            stale_original_items,
            stale_projected_items,
        )

    # Historical queue records predate the ranked-query fields. Firestore
    # order_by excludes documents that do not contain every ordered field, so
    # keep an explicitly bounded, durably rotating document-id lane until
    # those rows drain.
    if status:
        legacy_query = REVIEW_QUEUE_BY_STATUS_ID_QUERY.build(
            queue_ref,
            {'status': status},
            field_filter_factory=FieldFilter,
        ).order_by('__name__', direction=Query.DESCENDING)
    else:
        legacy_query = queue_ref.order_by('__name__', direction=Query.DESCENDING)
    legacy_cursor_id = _read_legacy_scan_cursor(uid, status)
    if legacy_cursor_id is not None:
        legacy_query = legacy_query.start_after({'__name__': queue_ref.document(legacy_cursor_id)})
    legacy_documents = list(legacy_query.limit(REVIEW_LIST_LEGACY_SCAN_LIMIT).stream())
    legacy_items: List[Dict[str, Any]] = []
    for document in legacy_documents:
        raw: object = document.to_dict()
        item = cast(Dict[str, Any], raw) if isinstance(raw, dict) else {}
        if 'impact' in item and 'created_at' in item:
            continue
        item.setdefault('review_id', document.id)
        legacy_items.append(item)
    projected_legacy_items = _authoritative_canonical_review_page(uid, legacy_items)
    if status:
        legacy_documents_by_id = {document.id: document for document in legacy_documents}
        _repair_scanned_review_documents(
            [legacy_documents_by_id[str(item.get('review_id') or '')] for item in legacy_items],
            legacy_items,
            projected_legacy_items,
            backfill_rank_fields=True,
        )
    _advance_legacy_scan_cursor(
        uid,
        status,
        prior_cursor_id=legacy_cursor_id,
        documents=legacy_documents,
    )
    for item in projected_legacy_items:
        if not item:
            continue
        if status and item.get('status') != status:
            continue
        review_id = str(item.get('review_id') or '').strip()
        if review_id in review_ids:
            continue
        if review_id:
            review_ids.add(review_id)
        items.append(item)

    items.sort(
        key=lambda item: (
            *_review_conflict_sort_key(item),
            str(item.get('review_id') or ''),
        ),
        reverse=True,
    )
    return items[:effective_limit]


def get_review_conflict(uid: str, review_id: str) -> Optional[Dict[str, Any]]:
    doc = db.collection(users_collection).document(uid).collection(review_queue_collection).document(review_id).get()
    if not doc.exists:
        return None
    raw: object = doc.to_dict()
    item: Dict[str, Any] = cast(Dict[str, Any], raw) if isinstance(raw, dict) else {}
    item.setdefault('review_id', review_id)
    return _authoritative_canonical_review_page(uid, [item])[0] or None


def timeout_decision(item: Dict[str, Any], current_veracity: float) -> str:
    if current_veracity >= CONFIDENCE_BANDS['high']:
        return 'accept'
    return 'drop'


def accepted_fact(candidate: Dict[str, Any]) -> Dict[str, Any]:
    fact = copy.deepcopy(candidate)
    fact['status'] = 'accepted'
    fact.pop('review_conflict', None)
    qualifiers = fact.setdefault('qualifiers', {})
    qualifiers['status'] = 'accepted'
    qualifiers['epistemic_status'] = 'accepted'
    return fact


def _is_canonical_review_item(item: Dict[str, Any]) -> bool:
    return item.get("authority") == "canonical_memory"


def _append_canonical_resolution_commit(
    uid: str,
    item: Dict[str, Any],
    decision: str,
    correction: Optional[Dict[str, Any]],
    reason: str,
) -> Optional[Dict[str, Any]]:
    """Resolve a canonical review through its sole mutation authority."""
    from utils.memory.canonical_memory_adapter import resolve_canonical_memory_review

    review_id = str(item.get("review_id") or "")
    memory_id = str(item.get("fact_id") or "")
    if not review_id or not memory_id:
        raise ValueError("canonical review item is missing its identity")
    return resolve_canonical_memory_review(
        uid,
        memory_id,
        review_id=review_id,
        decision=decision,
        correction=correction,
        reason=reason,
        db_client=db,
    )


def resolution_mutations(
    item: Dict[str, Any], decision: str, correction: Optional[Dict[str, Any]] = None
) -> List[Dict[str, Any]]:
    fact_id: Any = item.get('fact_id')
    candidate_raw: object = item.get('candidate')
    candidate: Dict[str, Any] = cast(Dict[str, Any], candidate_raw) if isinstance(candidate_raw, dict) else {}
    conflict_with_raw: object = item.get('conflict_with')
    conflict_with: List[str] = cast(List[str], conflict_with_raw) if isinstance(conflict_with_raw, list) else []
    if decision == 'accept':
        return [memory_ledger.add_fact(accepted_fact(candidate))] + [
            memory_ledger.supersede_fact(existing_id, by=fact_id, kind='contradict') for existing_id in conflict_with
        ]
    if decision == 'reject':
        return [memory_ledger.retract_fact(fact_id, reason='review_rejected')]
    if decision == 'correct':
        correction_dict: Dict[str, Any] = correction if correction is not None else {}
        target_id: Any = correction_dict.get('target_fact_id') or fact_id
        arg_changes_raw: object = correction_dict.get('arg_changes')
        arg_changes: Dict[str, Any] = cast(Dict[str, Any], arg_changes_raw) if isinstance(arg_changes_raw, dict) else {}
        return [memory_ledger.refine_fact(target_id, arg_changes)]
    return []


def _build_correction_record(
    uid: str,
    *,
    item: Dict[str, Any],
    decision: str,
    prior_head_diff: List[Dict[str, Any]],
    final_correction: Optional[Dict[str, Any]] = None,
    reason: str = '',
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    created_at = now or datetime.now(timezone.utc)
    raw_review_id = str(item.get('review_id') or '')
    correction_id = (
        f"correction:{hashlib.sha256(f'{uid}:{raw_review_id}:{decision}'.encode()).hexdigest()}"
        if decision in {'accept', 'reject'}
        else f"correction:{raw_review_id}:{decision}"
    )
    candidate_raw: object = item.get('candidate')
    candidate: Dict[str, Any] = cast(Dict[str, Any], candidate_raw) if isinstance(candidate_raw, dict) else {}
    final: Dict[str, Any] = final_correction if final_correction is not None else {}
    fact_id = item.get('fact_id') or candidate.get('id')
    raw_conflict_ids = item.get('conflict_with')
    conflict_ids = raw_conflict_ids if isinstance(raw_conflict_ids, list) else []
    referenced_memory_ids = sorted({value for value in [fact_id, *conflict_ids] if isinstance(value, str) and value})
    # Accept does not alter the candidate, so retaining a second plaintext copy
    # in correction history adds no user value and creates a post-commit race:
    # explicit deletion could scrub the review, then a delayed resolver could
    # recreate the content here. Keep accept/reject as opaque, content-free
    # decision audit; only an actual correction retains the corrected history.
    privacy_redacted = decision in {'accept', 'reject'}
    record: Dict[str, Any] = {
        'correction_id': correction_id,
        'review_id': None if privacy_redacted else item.get('review_id'),
        'fact_id': None if privacy_redacted else fact_id,
        'candidate': {} if privacy_redacted else item.get('candidate'),
        'evidence_set': [] if privacy_redacted else candidate.get('evidence', []),
        'prior_head_state': [] if privacy_redacted else prior_head_diff,
        'final_correction': {} if privacy_redacted else final,
        'referenced_memory_ids': [] if privacy_redacted else referenced_memory_ids,
        'decision': decision,
        'reason': f'review_queue_{decision}' if privacy_redacted else reason,
        'status': (
            'privacy_scrubbed' if decision == 'reject' else 'content_free_audit' if decision == 'accept' else 'recorded'
        ),
        'created_at': created_at,
    }
    return record


def record_correction(
    uid: str,
    *,
    item: Dict[str, Any],
    decision: str,
    prior_head_diff: List[Dict[str, Any]],
    final_correction: Optional[Dict[str, Any]] = None,
    reason: str = '',
) -> Dict[str, Any]:
    record = _build_correction_record(
        uid,
        item=item,
        decision=decision,
        prior_head_diff=prior_head_diff,
        final_correction=final_correction,
        reason=reason,
    )
    correction_id = str(record['correction_id'])
    db.collection(users_collection).document(uid).collection(corrections_collection).document(correction_id).set(record)
    return record


def _validate_correction_value(value: object, depth: int = 0) -> None:
    if isinstance(value, str):
        if len(value) > 2048 or len(value.encode("utf-8")) > 2048:
            raise ValueError
    elif isinstance(value, dict):
        fields = cast(Dict[str, Any], value)
        if depth >= 4 or len(fields) > 16:
            raise ValueError
        for key, child in fields.items():
            _validate_correction_value(key)
            _validate_correction_value(child, depth + 1)
    elif isinstance(value, list):
        elements = cast(List[Any], value)
        if depth >= 4 or len(elements) > 32768:
            raise ValueError
        for element in elements:
            _validate_correction_value(element, depth + 1)


def _validated_correction(item: Dict[str, Any], correction: Dict[str, Any]) -> Dict[str, Any]:
    # Check the entire audit payload, including extension fields. Match the
    # compact ASCII encoding used by the canonical arguments read projection.
    try:
        _validate_correction_value(correction)
        target = correction.get("target_fact_id", item.get("fact_id"))
        changes = correction.get("arg_changes", {})
        if not is_review_target(item, target) or not isinstance(changes, dict):
            raise ValueError
        encoder = json.JSONEncoder(separators=(",", ":"), allow_nan=False)
        for payload, remaining in (
            (cast(Dict[str, Any], changes), MAX_MEMORY_ARGUMENTS_JSON_BYTES),
            (correction, 32 * 1024),
        ):
            for part in encoder.iterencode(payload):
                remaining -= len(part)
                if remaining < 0:
                    raise ValueError
    except (ValueError, TypeError, OverflowError) as exc:
        raise HTTPException(status_code=400, detail="Invalid review correction") from exc
    return copy.deepcopy(correction)


def resolve_review_conflict(
    uid: str,
    review_id: str,
    decision: str,
    *,
    correction: Optional[Dict[str, Any]] = None,
    reason: str = '',
    current_veracity: Optional[float] = None,
) -> Dict[str, Any]:
    item = get_review_conflict(uid, review_id)
    if item is None:
        return {'status': 'not_found', 'commit': None, 'correction': None}
    if item.get('status') not in ('pending', 'pending_review'):
        stale_canonical = _is_canonical_review_item(item) and str(item.get('reason') or '').startswith(
            'canonical_review_source_'
        )
        return {
            'status': 'stale_review' if stale_canonical else 'already_resolved',
            'commit': None,
            'correction': None,
            'item': item,
        }

    effective_decision = decision
    if decision == 'timeout':
        effective_decision = timeout_decision(
            item, current_veracity if current_veracity is not None else item.get('veracity') or 0.0
        )

    if correction is not None:
        correction = _validated_correction(item, correction)

    canonical_review = _is_canonical_review_item(item)
    mutations: List[Dict[str, Any]] = []
    if canonical_review:
        from database.memory_apply_store import CanonicalReviewResolutionConflict

        try:
            commit_result = _append_canonical_resolution_commit(
                uid,
                item,
                effective_decision,
                correction,
                reason,
            )
        except CanonicalReviewResolutionConflict as exc:
            return {
                'status': exc.status,
                'decision': (exc.review_item or {}).get('decision'),
                'commit': None,
                'correction': None,
                'item': exc.review_item or item,
            }
        resolved_item = get_review_conflict(uid, review_id)
        commit_result_dict: Dict[str, Any] = commit_result if commit_result is not None else {}
        canonical_status_by_decision = {
            'accept': 'accepted',
            'correct': 'accepted',
            'reject': 'rejected',
            'drop': 'dropped',
        }
        return {
            'status': 'resolved',
            'decision': effective_decision,
            'commit': commit_result_dict.get('commit'),
            'correction': None,
            'item': resolved_item
            or {
                **item,
                'status': canonical_status_by_decision[effective_decision],
                'decision': effective_decision,
                'candidate': {'id': item.get('fact_id')},
                'permitted_uses': [],
            },
        }

    mutations = [] if effective_decision == 'drop' else resolution_mutations(item, effective_decision, correction)
    commit_result = append_resolution_commit(uid, item, effective_decision, correction, mutations)
    _persist_non_active_review_resolution(uid, item, effective_decision, reason, commit_result)

    now = datetime.now(timezone.utc)
    status_by_decision = {
        'accept': 'accepted',
        'reject': 'rejected',
        'correct': 'accepted',
        'drop': 'dropped',
    }
    commit_result_dict: Dict[str, Any] = commit_result if commit_result is not None else {}
    commit_raw: object = commit_result_dict.get('commit')
    commit_obj: Dict[str, Any] = cast(Dict[str, Any], commit_raw) if isinstance(commit_raw, dict) else {}
    update: Dict[str, Any] = {
        'status': status_by_decision.get(effective_decision, effective_decision),
        'decision': effective_decision,
        'reason': reason,
        'resolved_at': now,
        'updated_at': now,
        'resolution_commit_id': commit_obj.get('commit_id'),
    }
    if effective_decision == 'drop':
        # Drop has no canonical mutation to carry the review resolution. Scrub
        # the selected derived row directly and retain only a fixed,
        # content-free decision audit.
        db.collection(users_collection).document(uid).collection(review_queue_collection).document(review_id).update(
            {
                **update,
                'reason': 'review_queue_drop',
                'candidate': {},
                'source_commit_id': None,
                'source_short_term_id': None,
                'source_item_revision': None,
                'source_content_hash': None,
                'veracity': None,
                'impact': None,
                'permitted_uses': [],
            }
        )
    if item.get('source_short_term_id'):
        short_term_db.mark_consolidated(uid, item['source_short_term_id'], update.get('resolution_commit_id'))

    correction_record_raw = commit_result_dict.get('correction')
    correction_record: Optional[Dict[str, Any]] = (
        cast(Dict[str, Any], correction_record_raw) if isinstance(correction_record_raw, dict) else None
    )
    if effective_decision == 'reject':
        correction_record = record_correction(
            uid,
            item=item,
            decision=effective_decision,
            prior_head_diff=mutations,
            final_correction=correction,
            reason=reason,
        )

    resolved_projection = {
        **item,
        **update,
        'candidate': {},
        'source_commit_id': None,
        'source_short_term_id': None,
        'source_item_revision': None,
        'source_content_hash': None,
        'veracity': None,
        'impact': None,
        'permitted_uses': [],
    }
    return {
        'status': 'resolved',
        'decision': effective_decision,
        'commit': commit_result_dict.get('commit'),
        'correction': correction_record,
        'item': resolved_projection,
    }


def _persist_non_active_review_resolution(
    uid: str,
    item: Dict[str, Any],
    decision: str,
    reason: str,
    commit_result: Optional[Dict[str, Any]],
) -> None:
    route_by_decision = {
        'reject': NonActiveRoute.reject,
        'drop': NonActiveRoute.skip,
    }
    route = route_by_decision.get(decision)
    if route is None:
        return

    review_id = item.get('review_id') or item.get('fact_id') or 'unknown_review'
    commit_result_dict: Dict[str, Any] = commit_result if commit_result is not None else {}
    commit_raw: object = commit_result_dict.get('commit')
    commit_obj: Dict[str, Any] = cast(Dict[str, Any], commit_raw) if isinstance(commit_raw, dict) else {}
    resolution_commit_id: Any = commit_obj.get('commit_id')
    opaque_review_id = hashlib.sha256(f"{uid}:{review_id}".encode()).hexdigest()
    persist_non_active_route_outcome(
        NonActiveRouteOutcome(
            uid=uid,
            route=route,
            idempotency_key=f"review_queue:{opaque_review_id}:{decision}",
            source_ids=[hashlib.sha256(f"{uid}:{review_id}:{decision}".encode()).hexdigest()],
            reason=f"review_queue_{decision}",
            run_id=f"review_queue:{opaque_review_id}",
            patch_id=None,
            audit_metadata={
                'route_store_source': 'review_queue',
                'decision': decision,
                'resolution_commit_id': resolution_commit_id,
            },
        )
    )


def append_resolution_commit(
    uid: str,
    item: Dict[str, Any],
    decision: str,
    correction: Optional[Dict[str, Any]],
    mutations: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    if decision == "drop" or not mutations:
        return None
    # Historical review rows remain readable, but their resolution may not
    # mutate the protected historical memory collection.  Import lazily to
    # avoid the canonical adapter -> review queue module cycle; the operation
    # itself still runs only after this module is fully initialized.
    from database.memory_apply_store import CanonicalReviewResolution
    from utils.memory.canonical_memory_adapter import refine_canonical_memory, write_canonical_external_memory
    from utils.memory.memory_service import MemoryService

    memory_service = MemoryService(db_client=db)
    atomic_correction_record: Optional[Dict[str, Any]] = None
    candidate_raw: object = item.get("candidate")
    candidate: Dict[str, Any] = cast(Dict[str, Any], candidate_raw) if isinstance(candidate_raw, dict) else {}
    if decision == "accept":
        conflict_with_raw: object = item.get("conflict_with")
        conflict_with: List[str] = cast(List[str], conflict_with_raw) if isinstance(conflict_with_raw, list) else []
        review_id = str(item.get("review_id") or "").strip()
        fact_id = str(item.get("fact_id") or candidate.get("id") or "").strip()
        if not review_id or not fact_id:
            raise ValueError("legacy review acceptance is missing its identity")
        # The review row is read and resolved inside the same Firestore
        # transaction that admits the canonical memory. Explicit deletion
        # scrubs this row while holding the account destructive gate, so a
        # stale in-memory candidate cannot be reissued after deletion wins.
        atomic_correction_record = _build_correction_record(
            uid,
            item=item,
            decision=decision,
            prior_head_diff=mutations,
            final_correction=correction,
            reason="review_queue_accept",
        )
        write_canonical_external_memory(
            uid,
            accepted_fact(candidate),
            db_client=db,
            review_resolution=CanonicalReviewResolution(
                review_id=review_id,
                memory_id=fact_id,
                decision="accept",
                reason="review_queue_accept",
                authority=item.get("authority"),
                expected_candidate=copy.deepcopy(candidate),
                correction_record=atomic_correction_record,
            ),
        )
        _delete_review_conflicts_idempotently(memory_service, uid, conflict_with)
    if decision == "correct":
        correction_dict: Dict[str, Any] = correction if correction is not None else {}
        target_id: Any = correction_dict.get("target_fact_id") or item.get("fact_id")
        arg_changes_raw: object = correction_dict.get("arg_changes")
        arg_changes: Dict[str, Any] = cast(Dict[str, Any], arg_changes_raw) if isinstance(arg_changes_raw, dict) else {}
        if arg_changes:
            target_memory_id = str(target_id)
            memory_service._ensure_canonical_target(uid, target_memory_id)  # pyright: ignore[reportPrivateUsage]
            atomic_correction_record = _build_correction_record(
                uid,
                item=item,
                decision=decision,
                prior_head_diff=mutations,
                final_correction=correction,
                reason="review_queue_correct",
            )
            refine_canonical_memory(
                uid,
                target_memory_id,
                arg_changes,
                db_client=db,
                review_resolution=CanonicalReviewResolution(
                    review_id=str(item.get("review_id") or ""),
                    memory_id=str(item.get("fact_id") or candidate.get("id") or ""),
                    decision="correct",
                    reason="review_queue_correct",
                    authority=item.get("authority"),
                    expected_candidate=copy.deepcopy(candidate),
                    mutation_target_memory_id=target_memory_id,
                    correction_record=atomic_correction_record,
                ),
            )
    if decision == 'reject':
        fact_id: Any = item.get('fact_id')
        _delete_review_conflicts_idempotently(memory_service, uid, [str(fact_id)])
    if atomic_correction_record is not None:
        return {"commit": None, "correction": atomic_correction_record}
    return {"commit": None}


def _delete_review_conflicts_idempotently(memory_service: Any, uid: str, memory_ids: List[str]) -> None:
    """Tombstone review conflicts as one bounded canonical operation.

    The legacy review ledger is written after canonical mutations for wire
    compatibility.  A retry can therefore observe conflicts already
    tombstoned if the ledger write failed; filter those identities before the
    batch operation and treat a fully tombstoned 404 as success.  Active or
    unknown identities still fail closed instead of silently dropping a
    conflict.
    """
    normalized = list(dict.fromkeys(memory_id for memory_id in memory_ids if memory_id))
    if not normalized:
        return
    status_reader = getattr(memory_service, '_canonical_status', None)
    pending: List[str] = []
    if callable(status_reader):
        for memory_id in normalized:
            status = status_reader(uid, memory_id)
            if status != MemoryItemStatus.tombstoned:
                pending.append(memory_id)
    else:
        pending = normalized
    if not pending:
        return
    try:
        memory_service.delete_batch(uid, pending)
    except HTTPException as exc:
        if exc.status_code != 404 or not callable(status_reader):
            raise
        remaining = [memory_id for memory_id in pending if status_reader(uid, memory_id) != MemoryItemStatus.tombstoned]
        if remaining:
            raise


def resolve_expired_review_conflicts(
    uid: str,
    *,
    now: Optional[datetime] = None,
    current_veracity_by_fact: Optional[Dict[str, float]] = None,
    limit: int = 100,
) -> List[Dict[str, Any]]:
    now = now or datetime.now(timezone.utc)
    veracity_map: Dict[str, float] = current_veracity_by_fact if current_veracity_by_fact is not None else {}
    resolved: List[Dict[str, Any]] = []
    for item in list_review_conflicts(uid, status='pending', limit=limit):
        expires_at = item.get('expires_at')
        if expires_at and expires_at > now:
            continue
        fact_id: str = cast(str, item.get('fact_id'))
        veracity_default: float = cast(float, item.get('veracity') or 0.0)
        current_veracity: float = veracity_map.get(fact_id, veracity_default)
        resolved.append(
            resolve_review_conflict(
                uid,
                cast(str, item.get('review_id')),
                'timeout',
                current_veracity=current_veracity,
                reason='review_timeout',
            )
        )
    return resolved
