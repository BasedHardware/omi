"""Counts exclude tombstones, duplicate-capture links and unexpired live-bridge holds."""

from typing import Any, Mapping, Optional, List
from datetime import datetime
from itertools import combinations
from time import monotonic

from google.api_core.exceptions import DeadlineExceeded
from google.api_core.retry import Retry
from google.cloud.firestore_v1 import FieldFilter
from fastapi import HTTPException

from config.refactor_modes import default_on
from models.pre_pairing_quarantine import QUARANTINE_FIELD, QUARANTINE_REASON, is_pre_pairing_quarantined
from utils.sync import bridge_pending

_HOME_AGGREGATE_ENV = 'CONVERSATION_COUNT_AGGREGATE_ENABLED'

# Leave room for the base aggregation and HTTP response within the 30s GET timeout.
_FILTERED_SECONDS = 24.0
_FILTERED_ROWS = 20_000
_BUDGET_ERROR = 'Filtered conversation count exceeds scan budget'
# The sync Firestore stream also consults this predicate on mid-stream failures.
_NO_RETRY = Retry(predicate=lambda exc: False)

HIDDEN_LAYER_FIELDS = (
    'discarded',
    'status',
    'source',
    'structured.category',
    'folder_id',
    'starred',
    'created_at',
    'recording',
    'home_hidden',
    'home_hidden_reason',
    'pre_pairing_quarantined',
)
PENDING_LAYER_FIELDS = HIDDEN_LAYER_FIELDS + (
    'sync_bridge_pending',
    'sync_relevance_user_kept',
    'has_photos',
    'photos',
    'user_title',
    'folder_user_set',
)


def count_revision(uid: str, *, firestore_client=None) -> Optional[tuple[str, datetime]]:
    """The Home commit hook rotates this token atomically with deletions and tombstones."""
    from database._client import get_firestore_client
    from database.home_feed_writer import CONTROL

    client = firestore_client if firestore_client is not None else get_firestore_client()
    control = client.collection('users').document(uid).collection('episode_links').document(CONTROL)
    snapshot = control.get(field_paths=['generation'], retry=_NO_RETRY, timeout=1.0)
    generation = (snapshot.to_dict() or {}).get('generation')
    # A retried Commit can reuse an earlier token. Include the server revision of this write.
    if not isinstance(generation, str) or not generation or not isinstance(snapshot.update_time, datetime):
        return None
    return generation, snapshot.update_time


def matches_list_predicates(
    data: Mapping[str, Any],
    *,
    include_discarded: bool,
    statuses: Optional[List[str]] = None,
    sources: Optional[List[str]] = None,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
    categories: Optional[List[str]] = None,
    folder_id: Optional[str] = None,
    starred: Optional[bool] = None,
    date_field: str = 'created_at',
) -> bool:
    if not include_discarded and data.get('discarded') is not False:
        return False
    if statuses and data.get('status') not in statuses:
        return False
    if sources and data.get('source') not in sources:
        return False
    if categories:
        structured = data.get('structured') if isinstance(data.get('structured'), dict) else {}
        if (structured or {}).get('category') not in categories:
            return False
    if folder_id is not None and data.get('folder_id') != folder_id:
        return False
    if starred is not None and bool(data.get('starred')) != starred:
        return False
    stamp = data.get(date_field)
    if start_date is not None and (stamp is None or stamp < start_date):
        return False
    if end_date is not None and (stamp is None or stamp > end_date):
        return False
    return True


def count_hidden(
    collection: Any,
    *,
    include_discarded: bool,
    statuses: Optional[List[str]] = None,
    sources: Optional[List[str]] = None,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
    categories: Optional[List[str]] = None,
    folder_id: Optional[str] = None,
    starred: Optional[bool] = None,
    hide_home: bool = False,
    include_recordings: bool = False,
) -> int:
    """Count hidden rows that would otherwise match the list query.

    Equality on `deleted` only matches documents that have the field, so
    pre-#15193 conversations (no `deleted` field) are not subtracted.
    Pending holds use a single-field deadline range and are
    deduplicated against tombstones/duplicate links, without a new composite index.
    """
    matching = 0
    now = bridge_pending.current_time()

    filtered = bool(
        statuses or sources or categories or start_date or end_date or folder_id is not None or starred is not None
    )
    deadline = monotonic() + _FILTERED_SECONDS
    remaining = _FILTERED_ROWS

    def time_left():
        seconds = deadline - monotonic()
        if seconds <= 0:
            raise HTTPException(503, _BUDGET_ERROR)
        return seconds

    def scan(query, *, limit=None, probe=False):
        nonlocal remaining
        if not filtered:
            yield from (query.limit(1) if probe else query).stream()
            return
        # Charge every snapshot, including the probe and overlaps. One extra
        # row distinguishes exact exhaustion from a truncated (wrong) count.
        allowed = min(remaining, limit) if limit is not None else remaining
        try:
            for doc in query.limit(1 if probe else allowed + 1).stream(timeout=time_left(), retry=_NO_RETRY):
                if allowed == 0 or monotonic() >= deadline:
                    raise HTTPException(503, _BUDGET_ERROR)
                remaining -= 1
                allowed -= 1
                yield doc
        except DeadlineExceeded as exc:
            raise HTTPException(503, _BUDGET_ERROR) from exc
        if monotonic() >= deadline:
            raise HTTPException(503, _BUDGET_ERROR)

    # Four hidden predicates plus the base expand per status. Long lists
    # stay on the bounded path to avoid Firestore disjunction limits.
    if (
        statuses
        and len(statuses) <= 10
        and not (
            include_discarded
            or hide_home
            or sources
            or categories
            or start_date
            or end_date
            or folder_id is not None
            or starred is not None
        )
        and default_on(_HOME_AGGREGATE_ENV)
    ):
        # Home's status-only count. Inclusion-exclusion counts the union even
        # for legacy rows missing some flags. Never require deleted == False.
        base = collection.where(filter=FieldFilter('discarded', '==', False))
        base = base.where(filter=FieldFilter('status', 'in', statuses))
        layers = [
            FieldFilter('deleted', '==', True),
            FieldFilter('pre_pairing_quarantined', '==', True),
            FieldFilter('dream_duplicate_of', '>', ''),
        ]
        if not include_recordings:
            layers.append(FieldFilter('recording', '==', True))
        for size in range(1, len(layers) + 1):
            for intersection in combinations(layers, size):
                query = base
                for predicate in intersection:
                    query = query.where(filter=predicate)
                try:
                    result = query.count().get(timeout=time_left(), retry=_NO_RETRY)
                except DeadlineExceeded as exc:
                    raise HTTPException(503, _BUDGET_ERROR) from exc
                count = int(result[0][0].value)
                matching += count if size % 2 else -count

        # Only live holds require the Python user-curation predicate. Exclude
        # rows already in the union without retaining a history-sized ID set.
        pending = collection.where(filter=FieldFilter('sync_bridge_pending.expires_at', '>', now))
        for doc in scan(pending.select(PENDING_LAYER_FIELDS + ('deleted', 'dream_duplicate_of'))):
            data = doc.to_dict() or {}
            if (
                data.get('discarded') is False
                and data.get('status') in statuses
                and data.get('deleted') is not True
                and data.get('pre_pairing_quarantined') is not True
                and not data.get('dream_duplicate_of')
                and (include_recordings or data.get('recording') is not True)
                and bridge_pending.hidden(data, now=now)
            ):
                matching += 1
        return matching

    def count_layer(*fields):
        query = collection
        for field in fields:
            query = query.where(filter=FieldFilter(field, '==', True))
        if not include_discarded:
            query = query.where(filter=FieldFilter('discarded', '==', False))
        if filtered:
            snapshots = scan(
                query.select(
                    ['discarded', 'status', 'source', 'structured.category', 'folder_id', 'starred', 'created_at']
                ),
                limit=10_000,
            )
            return sum(
                (starred is None or (doc.to_dict() or {}).get('starred') is starred)
                and matches_list_predicates(
                    doc.to_dict() or {},
                    include_discarded=include_discarded,
                    statuses=statuses,
                    sources=sources,
                    start_date=start_date,
                    end_date=end_date,
                    categories=categories,
                    folder_id=folder_id,
                    starred=starred,
                )
                for doc in snapshots
            )
        return int(query.count().get()[0][0].value)

    if not include_recordings:
        matching += count_layer('recording')
    if hide_home:
        matching += count_layer('home_hidden')
        if not include_recordings:
            matching -= count_layer('recording', 'home_hidden')
    deleted = collection.where(filter=FieldFilter('deleted', '==', True))
    if not include_discarded:
        # Match the base count and skip donor redirects before streaming.
        deleted = deleted.where(filter=FieldFilter('discarded', '==', False))
    queries = [(deleted.select(HIDDEN_LAYER_FIELDS), False)]
    if not hide_home:
        quarantined = collection.where(filter=FieldFilter('pre_pairing_quarantined', '==', True))
        queries.append((quarantined.select(HIDDEN_LAYER_FIELDS), False))
    if not include_discarded:
        duplicates = collection.where(filter=FieldFilter('dream_duplicate_of', '>', ''))
        queries.append((duplicates.select(HIDDEN_LAYER_FIELDS), False))
    # Most users have no active bridge holds. Pay one bounded probe
    # rather than opening a second full document stream on every count call.
    if not include_discarded:
        pending = collection.where(filter=FieldFilter('sync_bridge_pending.expires_at', '>', now))
        if next(scan(pending, probe=True), None) is not None:
            queries.append((pending.select(PENDING_LAYER_FIELDS), True))
    seen = set()
    for query, pending_only in queries:
        for doc in scan(query):
            data = doc.to_dict() or {}
            identity = doc.id
            if identity in seen:
                continue
            if pending_only and not bridge_pending.hidden(data, now=now):
                continue
            seen.add(identity)
            if (
                (not include_recordings and data.get('recording'))
                or (hide_home and data.get('home_hidden'))
                or (hide_home and is_pre_pairing_quarantined(data))
            ):
                continue
            if matches_list_predicates(
                data,
                include_discarded=include_discarded,
                statuses=statuses,
                sources=sources,
                start_date=start_date,
                end_date=end_date,
                categories=categories,
                folder_id=folder_id,
                starred=starred,
            ):
                matching += 1
    return matching


def count_early_with_geolocation(collection: Any) -> int:
    """Conversations with the pre-pairing mark that a geolocation count would include."""
    found = set()
    for field, value in ((QUARANTINE_FIELD, True), ('home_hidden_reason', QUARANTINE_REASON)):
        query = collection.where(filter=FieldFilter(field, '==', value)).select(['recording', 'geolocation.latitude'])
        for doc in query.stream():
            data = doc.to_dict() or {}
            if data.get('recording') is not True and (data.get('geolocation') or {}).get('latitude') is not None:
                found.add(doc.id)
    return len(found)
