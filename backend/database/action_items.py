"""Action-item document persistence: generation-fenced creation, completion
state, chat-edit compare-and-swap updates, and paged reads for list/sync.

Task edits carry an expected chat state so a whole-object edit, duplicate tap or
sync replay cannot clobber a concurrent change, writes mark Dream dirty, and
this store owns documents only -- list-shaping policy lives at the callers
(backend/database/ARCHITECTURE.md).
"""

from __future__ import annotations

from copy import deepcopy
from config.action_item_reminder_policy import task_day_bounds
from config.action_item_reminder_policy import effective_due_at
from time import time_ns
from config.action_item_identity import action_item_refresh_preserve_enabled
from database import action_item_refresh_policy as policy
from config.action_item_similarity import sketch
from database.action_item_fence import ActionItemCommitFence, fenced_action_item_commit
import base64
import json
from typing import Iterator
from database.ports.action_items import (
    ActionItemDraft,
    ActionItemTransactionLimitError,
    ActionItemEntity,
    TaskRelationshipRule,
    TaskRelationshipConflictError,
    TaskSourceValidationError,
)
from database.ports.base import Page

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import logging
import os
from typing import Any, Dict, Iterable, List, Optional, Protocol, Tuple, cast, overload
from database import chat_edits
from database.dream_dirty import after_write
from google.api_core.exceptions import (
    DeadlineExceeded as FirestoreDeadlineExceeded,
    GoogleAPICallError,
    FailedPrecondition,
    InvalidArgument,
    NotFound,
)
from google.api_core.datetime_helpers import DatetimeWithNanoseconds
from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

from database.action_items_cache import bump_action_items_list_version
from database.conversations_v3_undo_removals import removal_ref
from models.pre_pairing_quarantine import PAIRING_READ_FIELDS, is_pre_pairing_quarantined
from database.action_item_codec import (
    prepare_action_item_for_read,
    prepare_action_item_for_write as _prepare_action_item_for_write,
)
from database.firestore_transaction_retry import run_with_transaction_contention_retry
from database.firestore_read_metrics import FirestoreReadFamily, FirestoreReadMode, record_firestore_read
from database.firestore_retry import FIRESTORE_NO_RETRY
from database.firestore_index_registry import (
    ACTION_ITEMS_CANONICAL_COMPLETION_COUNT_QUERY,
    ACTION_ITEMS_COMPLETION_ID_SCAN_QUERY,
)
from ._client import db, get_firestore_client, is_document_size_limit_error, run_in_transaction
from utils.action_item_visibility import TASK_SOURCE_FIELDS
from utils.observability.fallback import record_fallback
from utils.observability.external_lists import observe_action_items_rows
from utils.observability.firestore_request_reads import ReadComponent, read_component
from utils.other.list_budget import ListReadBudget, ListReadBudgetExhausted, budgeted_document_get, budgeted_stream_iter

logger = logging.getLogger(__name__)


# Collection name
action_items_collection = 'action_items'
TASK_INTELLIGENCE_CONTROL_COLLECTION = 'task_intelligence_control'
TASK_INTELLIGENCE_CONTROL_DOCUMENT = 'state'
_ACTION_ITEM_SCAN_PAGE_SIZE = 500


def _check_undo_removals(
    user_ref: firestore.DocumentReference, items: Iterable[Dict[str, Any]], transaction: firestore.Transaction
) -> None:
    """Fence the task association with removal of its conversation in another transaction."""
    checked: set[str] = set()
    for item in items:
        cid = item.get('conversation_id')
        if not isinstance(cid, str) or cid in checked:
            continue
        checked.add(cid)
        if not removal_ref(user_ref, cid).get(transaction=transaction).exists:
            continue
        # A later derive can legitimately reuse a deterministic card ID.
        snapshot = (
            user_ref.collection('conversations')
            .document(cid)
            .get(field_paths=['deleted', 'recording'], transaction=transaction)
        )
        row = snapshot.to_dict() or {}
        if not snapshot.exists or row.get('deleted') or row.get('recording'):
            raise TaskSourceValidationError('Task source conversation is unavailable.')


def validate_task_relationship_in_transaction(
    uid: str,
    *,
    goal_id: Optional[str],
    workstream_id: Optional[str],
    transaction: Any,
    firestore_client: Any = None,
    allow_ended_goal: bool = False,
    account_generation: Optional[int] = None,
) -> None:
    FirestoreActionItems(
        uid, firestore_client=firestore_client if firestore_client is not None else db, transaction=transaction
    ).validate_task_relationship(
        TaskRelationshipRule(
            goal_id=goal_id,
            workstream_id=workstream_id,
            allow_ended_goal=allow_ended_goal,
            account_generation=account_generation,
        )
    )


def typed_doc(doc: Any) -> Dict[str, Any]:
    """Typed adapter for a Firestore DocumentSnapshot.to_dict() result.
    Returns an empty dict when the document has no fields (None payload),
    so callers can safely mutate the result without None checks.
    """
    raw: object = doc.to_dict()
    return cast(Dict[str, Any], raw) if isinstance(raw, dict) else {}


class _BatchUpdateEntry(Protocol):
    """Structural type for batch update entries (matches BatchUpdateActionItemEntry)."""

    id: str
    sort_order: Optional[int]
    indent_level: Optional[int]


@dataclass
class BatchMutationResult:
    """Outcome for partial batch mutations where missing ids must be explicit."""

    updated_ids: List[str] = field(default_factory=list[str])
    missing_ids: List[str] = field(default_factory=list[str])
    noop_ids: List[str] = field(default_factory=list[str])

    @property
    def updated_count(self) -> int:
        return len(self.updated_ids)

    def model(self) -> Dict[str, Any]:
        return {
            'updated_count': len(self.updated_ids),
            'updated_ids': self.updated_ids,
            'missing_ids': self.missing_ids,
            'noop_ids': self.noop_ids,
        }


def _iter_query_pages(
    query: Any,
    *,
    page_size: int = _ACTION_ITEM_SCAN_PAGE_SIZE,
    budget: Optional[ListReadBudget] = None,
    transaction: Any = None,
) -> Iterable[Any]:
    """Yield a complete query result through bounded snapshot-cursor pages.

    With ``transaction``, every page is read inside that transaction instead of under ``budget``.
    """
    cursor = None
    while True:
        page_query = query.limit(page_size)
        if cursor is not None:
            page_query = page_query.start_after(cursor)
        page = []
        rows = (
            budgeted_stream_iter(page_query, budget)
            if transaction is None
            else page_query.stream(transaction=transaction)
        )
        try:
            for doc in rows:
                page.append(doc)
                yield doc
        except ListReadBudgetExhausted:
            return
        if len(page) < page_size:
            return
        cursor = page[-1]


def get_action_item_ids(
    uid: str, *, firestore_client: Any = None, budget: Optional[ListReadBudget] = None, product: bool = False
) -> List[str]:
    """Return all action item document IDs for a user, soft-deleted rows included.

    Used for bulk operations like account deletion (e.g. to purge derived Pinecone vectors). ``product`` is
    the census a client reconciles with: it leaves out the rows with the pre-pairing mark."""
    client = firestore_client or get_firestore_client()
    coll = client.collection('users').document(uid).collection(action_items_collection)
    query = coll.select(list(PAIRING_READ_FIELDS) if product else []).order_by('__name__')
    return [
        doc.id
        for doc in _iter_query_pages(query, budget=budget)
        if not (product and is_pre_pairing_quarantined(typed_doc(doc)))
    ]


def _is_hidden_action_item(data: Dict[str, Any]) -> bool:
    return (
        bool(data.get('deleted'))
        or is_pre_pairing_quarantined(data)
        or data.get('hidden') is True
        or data.get('suppressed') is True
    )


def _of_marked_recording(uid: str, conversation_id: Optional[str], budget: Optional[ListReadBudget]) -> bool:
    """Whether a list asks for the tasks of a recording that every route answers as missing."""
    if not isinstance(conversation_id, str) or not conversation_id or '/' in conversation_id:
        return False
    reference = db.collection('users').document(uid).collection('conversations').document(conversation_id)
    try:
        snapshot = budgeted_document_get(reference, budget, field_paths=list(PAIRING_READ_FIELDS))
    except ListReadBudgetExhausted:
        return True  # The budget reports the page as partial, and an unchecked page must not name tasks.
    return snapshot.exists and is_pre_pairing_quarantined(typed_doc(snapshot))


def hidden_action_item_ids(
    uid: str, action_item_ids: Iterable[str], *, firestore_client: Any = None
) -> Tuple[set[str], bool]:
    """Which of these tasks are hidden, and whether another one is locked. A write by id answers a hidden
    task like an unknown id, so its lock does not count."""
    client = db if firestore_client is None else firestore_client
    tasks = client.collection('users').document(uid).collection(action_items_collection)
    refs = [tasks.document(item_id) for item_id in dict.fromkeys(action_item_ids)]
    fields = ['deleted', 'hidden', 'suppressed', 'is_locked', *PAIRING_READ_FIELDS]
    hidden: set[str] = set()
    locked = False
    for start in range(0, len(refs), 500):
        for row in client.get_all(refs[start : start + 500], field_paths=fields):
            data = typed_doc(row) if row.exists else {}
            if _is_hidden_action_item({**data, 'deleted': False}):
                hidden.add(row.id)
            elif data.get('is_locked') and not data.get('deleted'):
                locked = True
    return hidden, locked


def iter_all_action_items(uid: str, *, firestore_client: Any = None) -> Iterable[Dict[str, Any]]:
    """Stream every non-deleted action item, including fields the list reader omits.

    Account export must not page ``get_action_items``. That reader caps at
    ``_ACTION_ITEMS_LIST_HARD_MAX`` and its projection leaves ``provenance`` out.
    """
    client = firestore_client or get_firestore_client()
    query = client.collection('users').document(uid).collection(action_items_collection).order_by('__name__')
    for doc in _iter_query_pages(query):
        data = typed_doc(doc)
        if _is_hidden_action_item(data):
            continue
        data['id'] = doc.id
        yield prepare_action_item_for_read(data)


def get_visible_action_item_refs(
    uid: str,
    *,
    completed: bool,
    firestore_client: Any = None,
    budget: Optional[ListReadBudget] = None,
    extra_fields: tuple[str, ...] = (),
) -> List[Dict[str, Any]]:
    """Return task and source conversation IDs for one bucket. Callers must drop deleted sources.

    The account-wide ID census intentionally includes every document for reconciliation
    and account deletion. UI Select All needs a narrower contract: exclude soft-deleted
    rows and include only rows that the explicit ``completed`` list filter can render.

    The ``completed`` filter is pushed server-side via ``FieldFilter`` so Firestore only
    streams (and bills) documents in the requested bucket, instead of the whole collection.
    Firestore equality does not match documents where the field is absent and does not
    conflate 1/0 with booleans, so this is equivalent to the old Python identity check
    (``completed_value is completed``) for every doc the query now returns.

    ``deleted`` is deliberately NOT pushed into the query as
    ``.where('deleted', '==', False)``: Firestore equality filters never match documents
    where the field is absent, and most rows have no ``deleted`` field at all (it is only
    set on soft-deleted rows). A server-side filter on it would silently drop every
    undeleted row. Keep this check in Python instead.
    """
    client = firestore_client or get_firestore_client()
    coll = client.collection('users').document(uid).collection(action_items_collection)
    query = ACTION_ITEMS_COMPLETION_ID_SCAN_QUERY.build(
        coll.select(
            ['completed', 'deleted', 'conversation_id', 'hidden', 'suppressed', *PAIRING_READ_FIELDS, *extra_fields]
        ),
        {'completed': completed},
        field_filter_factory=FieldFilter,
    ).order_by('__name__')
    refs: List[Dict[str, Any]] = []
    doc_count = 0
    for doc in _iter_query_pages(query, budget=budget):
        doc_count += 1
        data = typed_doc(doc)
        if _is_hidden_action_item(data):
            continue
        sources = {field: data.get(field) for field in ('conversation_id', *extra_fields)}
        refs.append({'id': doc.id, **sources})
    record_firestore_read(
        FirestoreReadFamily.ACTION_ITEMS_VISIBLE_IDS,
        FirestoreReadMode.BOUNDED,
        doc_count,
    )
    return refs


# *****************************


@after_write('action_items')
def create_action_item(
    uid: str,
    action_item_data: Dict[str, Any],
    idempotency_key: Optional[str] = None,
    *,
    document_id: Optional[str] = None,
    reuse_finished: bool = True,
    check_undo_removals: bool = False,
) -> str:
    """
    Create a new action item for a user.

    Args:
        uid: User ID
        action_item_data: Action item data including description, dates, etc.
        idempotency_key: Optional opaque key. When supplied, the function looks
            for an existing action_item with the same key (any state) and returns
            its id without creating a new document. This makes the call safe to
            retry on flaky networks or duplicate event delivery — the previous
            behaviour silently allocated a fresh Firestore id on every call,
            producing user-visible duplicates. The key is stored on the
            document so future calls can find it. Pass a per-attempt client
            key (for example an ``Idempotency-Key`` header), not a hash of
            the description: task titles are not unique.
        document_id: Optional caller-reserved Firestore document id. Reusing
            the id returns the existing document without rewriting it, making
            a crash-retried create deterministic.
        reuse_finished: False skips completed, cancelled and superseded matches. Pass it when
            the key is derived from the task text: later tasks with the same title share that
            key, so a finished match is an earlier task, not a retry.

    Returns:
        The ID of the created (or pre-existing, when idempotency_key matches)
        action item.
    """
    return FirestoreActionItems(uid, firestore_client=db).create_document(
        action_item_data,
        idempotency_key,
        document_id=document_id,
        reuse_finished=reuse_finished,
        check_undo_removals=check_undo_removals,
    )


@after_write('action_items')
def create_action_items_batch(
    uid: str,
    action_items_data: List[Dict[str, Any]],
    *,
    document_ids: Optional[List[Optional[str]]] = None,
    check_undo_removals: bool = False,
) -> List[str]:
    """
    Create multiple action items in a batch operation.

    Args:
        uid: User ID
        action_items_data: List of action item data dictionaries
        document_ids: Optional per-item ids; a None entry gets a fresh Firestore id

    Returns:
        List of created action item IDs
    """
    return FirestoreActionItems(uid, firestore_client=db).create_documents(
        action_items_data, document_ids=document_ids, check_undo_removals=check_undo_removals
    )


# *****************************
# ********** READ *************
# *****************************


def get_action_item(
    uid: str, action_item_id: str, *, budget: Optional[ListReadBudget] = None
) -> Optional[Dict[str, Any]]:
    """
    Get a single action item by ID.

    Args:
        uid: User ID
        action_item_id: Action item ID
        budget: request read budget; the read then takes its per-RPC timeout

    Returns:
        Action item data or None if not found
    """
    user_ref = db.collection('users').document(uid)
    action_item_ref = user_ref.collection(action_items_collection).document(action_item_id)
    doc = budgeted_document_get(action_item_ref, budget)

    if not doc.exists:
        return None

    data: Dict[str, Any] = typed_doc(doc)
    if _is_hidden_action_item(data):
        return None
    data['id'] = doc.id
    return prepare_action_item_for_read(data)


# Hard safety caps for list reads. Unbounded streams + in-process sort caused prod GET
# /v1/action-items to hit HTTP_GET_TIMEOUT (30s) → 504 on large accounts.
_ACTION_ITEMS_LIST_HARD_MAX = 2000
# Slack so a handful of soft-deleted rows in a Firestore prefix still fill the page.
_ACTION_ITEMS_LIST_DELETED_SLACK = 32
# Lean projection for GET /v1/action-items. Omit `provenance` (evidence arrays dominate
# payload on large accounts; ActionItemResponse defaults it to []). Do not add
# `order_by due_at` here: missing `due_at` is excluded from that index and would
# drop undated tasks. Existing `action_items_completed_due` stays for due-range reads.
ACTION_ITEMS_LIST_SELECT_FIELDS = (
    'description',
    'status',
    'completed',
    'deleted',
    'goal_id',
    'workstream_id',
    'owner',
    'due_at',
    'due',
    'due_confidence',
    'source',
    'priority',
    'sort_order',
    'indent_level',
    'recurrence_rule',
    'recurrence_parent_id',
    'created_at',
    'updated_at',
    'completed_at',
    'superseded_by',
    'conversation_id',
    'is_locked',
    'exported',
    'export_date',
    'export_platform',
    'apple_reminder_id',
    'sync_requested',
    'pre_pairing_quarantined',
    'home_hidden_reason',
    'hidden',
    'suppressed',
)


def _list_scan_budget(row_budget: int) -> int:
    """Docs to pull for one due-ordered or completed page: the page itself plus deleted slack, never 2× the page."""
    if row_budget <= 0:
        return 0
    return min(_ACTION_ITEMS_LIST_HARD_MAX, int(row_budget) + _ACTION_ITEMS_LIST_DELETED_SLACK)


@overload
def _coerce_item_datetime(val: Any, default: datetime) -> datetime: ...


@overload
def _coerce_item_datetime(val: Any, default: None) -> Optional[datetime]: ...


def _coerce_item_datetime(val: Any, default: Optional[datetime]) -> Optional[datetime]:
    if val is None:
        return default
    if isinstance(val, datetime):
        return val if val.tzinfo is not None else val.replace(tzinfo=timezone.utc)
    if isinstance(val, str):
        try:
            dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
            return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
        except Exception:
            return default
    return default


def _action_item_list_sort_key(item: Dict[str, Any]) -> tuple:
    """Active-first product order (see get_action_items)."""
    instant = effective_due_at(item.get('due_at'), item.get('due'))
    due = _coerce_item_datetime(instant, datetime.max.replace(tzinfo=timezone.utc))
    created = _coerce_item_datetime(item.get('created_at'), datetime.min.replace(tzinfo=timezone.utc))
    return (
        bool(item.get('completed')),
        instant is None,
        due,
        -(created.timestamp()),
    )


def _stream_action_items_bounded(
    query: Any,
    *,
    max_docs: int,
    budget: Optional[ListReadBudget] = None,
    extra_fields: tuple[str, ...] = (),
    preserve_missing_owner: bool = False,
) -> tuple[List[Dict[str, Any]], int]:
    """Stream at most max_docs Firestore documents; skip soft-deleted rows.

    Applies a field projection and a Firestore ``limit`` so the backend process
    never downloads full documents past the page budget (Python ``break`` alone
    still lets the client library buffer the rest of the stream). With a
    request ``budget`` the stream runs under its per-RPC timeout and charges
    every fetched document; budget exhaustion stops the read and the partial
    bucket is returned so the route can answer truncated (#11831).
    """
    action_items: List[Dict[str, Any]] = []
    document_count = 0
    if max_docs <= 0:
        return action_items, 0
    query = query.select([*ACTION_ITEMS_LIST_SELECT_FIELDS, *extra_fields]).limit(max_docs)
    try:
        for doc in budgeted_stream_iter(query, budget):
            document_count += 1
            data: Dict[str, Any] = typed_doc(doc)
            if _is_hidden_action_item(data):
                if (
                    data.get('deleted')
                    and budget is not None
                    and getattr(budget, 'route', '') == 'developer-action-items'
                ):
                    observe_action_items_rows('deleted')
                if document_count >= max_docs:
                    break
                continue
            data['id'] = doc.id
            if preserve_missing_owner:
                data.setdefault("owner", None)
            action_items.append(prepare_action_item_for_read(data))
            if document_count >= max_docs:
                break
    except ListReadBudgetExhausted:
        # Deadline/allowance ended mid-stream: keep the rows already fetched.
        # The budget stays flagged truncated so the route marks the response.
        return action_items, document_count
    except FirestoreDeadlineExceeded:
        # The per-RPC timeout derived from the budget cut a blocked stream.
        if budget is not None:
            budget.mark_exhausted('deadline')
        return action_items, document_count
    return action_items, document_count


def _apply_action_item_date_filters(
    query: Any,
    *,
    start_date: Optional[datetime],
    end_date: Optional[datetime],
    due_start_date: Optional[datetime],
    due_end_date: Optional[datetime],
) -> Any:
    due_at_filtering = due_start_date is not None or due_end_date is not None
    if due_at_filtering:
        if due_start_date is not None:
            query = query.where(filter=FieldFilter('due_at', '>=', due_start_date))
        if due_end_date is not None:
            query = query.where(filter=FieldFilter('due_at', '<=', due_end_date))
        # Soonest-due first so a bounded prefix matches product sort on due_at.
        query = query.order_by('due_at', direction=firestore.Query.ASCENDING)
        return query
    if start_date is not None:
        query = query.where(filter=FieldFilter('created_at', '>=', start_date))
    if end_date is not None:
        query = query.where(filter=FieldFilter('created_at', '<=', end_date))
    if start_date is not None or end_date is not None:
        query = query.order_by('created_at', direction=firestore.Query.DESCENDING)
    return query


@dataclass(frozen=True)
class _LegacyCompletionProbe:
    has_legacy_rows: bool
    billed_reads: int


@dataclass
class _LegacyCompletionProbeLedger:
    billed_reads: int = 0


def _count_query(
    query: Any,
    *,
    budget: Optional[ListReadBudget],
    ledger: Optional[_LegacyCompletionProbeLedger] = None,
) -> tuple[int, int]:
    """Return an aggregation count and its Firestore read charge.

    Firestore bills count aggregations at one document read per batch of up to
    1,000 matching index entries, with a one-read minimum. The request budget
    and the existing family metric must include those reads even though no
    document snapshot crosses the wire.
    """
    aggregation = query.count()
    with read_component(ReadComponent.COUNT):
        if budget is None:
            rows = aggregation.get()
        else:
            rows = aggregation.get(timeout=budget.rpc_timeout(), retry=FIRESTORE_NO_RETRY)
    count = int(rows[0][0].value)
    billed_reads = max(1, (count + 999) // 1000)
    if ledger is not None:
        # Record the known Firestore charge before the request budget can raise.
        # The caller must still attribute this successful aggregation if a later
        # count fails or this charge exhausts the request allowance.
        ledger.billed_reads += billed_reads
    if budget is not None:
        budget.charge(billed_reads)
    return count, billed_reads


def _probe_legacy_completion_rows(
    query: Any,
    *,
    budget: Optional[ListReadBudget],
    ledger: Optional[_LegacyCompletionProbeLedger] = None,
) -> _LegacyCompletionProbe:
    """Cheaply determine whether the default list needs its compatibility scan.

    Current writers stamp ``completed`` as a concrete bool. Legacy/partial rows
    may omit it or store null, and Firestore equality filters exclude both. A
    broad compatibility scan used to run whenever the active bucket did not
    fill the requested page, even when every row was canonical.

    Count the bool-valued index entries first, then the whole collection. If the
    counts differ, the old scan remains authoritative. Canonical-first ordering
    is deliberate: a concurrent insert between the counts can only cause an
    unnecessary scan, not suppress a pre-existing legacy row.
    """
    canonical_query = ACTION_ITEMS_CANONICAL_COMPLETION_COUNT_QUERY.build(
        query,
        {'canonical_values': [False, True]},
        field_filter_factory=FieldFilter,
    )
    probe_ledger = ledger or _LegacyCompletionProbeLedger()
    canonical_count, canonical_reads = _count_query(canonical_query, budget=budget, ledger=probe_ledger)
    total_count, total_reads = _count_query(query, budget=budget, ledger=probe_ledger)
    return _LegacyCompletionProbe(
        has_legacy_rows=canonical_count != total_count,
        billed_reads=canonical_reads + total_reads,
    )


def _harvest_legacy_docs(
    base_query_fn,
    budget,
    need,
    seen,
    active,
    can_probe_legacy,
    probe_query_fn=None,
    preserve_missing_owner=False,
    extra_fields=(),
):
    should_scan_legacy = True
    total_docs = 0

    if can_probe_legacy:
        probe_ledger = _LegacyCompletionProbeLedger()
        try:
            legacy_probe = _probe_legacy_completion_rows(
                (probe_query_fn or base_query_fn)(),
                budget=budget,
                ledger=probe_ledger,
            )
            should_scan_legacy = legacy_probe.has_legacy_rows
        except ListReadBudgetExhausted:
            should_scan_legacy = False
        except FirestoreDeadlineExceeded:
            if budget is not None:
                budget.mark_exhausted('deadline')
                should_scan_legacy = False
            else:
                record_fallback(
                    component='firestore_read',
                    from_mode='legacy_completion_probe',
                    to_mode='bounded_legacy_scan',
                    reason='timeout',
                    outcome='recovered',
                    log=logger,
                )
        except (AttributeError, GoogleAPICallError, IndexError, TypeError, ValueError):
            record_fallback(
                component='firestore_read',
                from_mode='legacy_completion_probe',
                to_mode='bounded_legacy_scan',
                reason='other',
                outcome='recovered',
                log=logger,
            )
        finally:
            total_docs += probe_ledger.billed_reads

    if should_scan_legacy and (budget is None or not budget.truncated):
        legacy_scan = min(_ACTION_ITEMS_LIST_HARD_MAX, max(need * 8, 128))
        with read_component(ReadComponent.LEGACY):
            raw_legacy, docs = _stream_action_items_bounded(
                base_query_fn(),
                max_docs=legacy_scan,
                budget=budget,
                extra_fields=extra_fields,
                preserve_missing_owner=preserve_missing_owner,
            )
        total_docs += docs
        for item in raw_legacy:
            if item['id'] in seen:
                continue
            if item.get('completed'):
                continue
            active.append(item)
            seen.add(item['id'])

    active.sort(key=_action_item_list_sort_key)
    active = active[:need]
    return active, total_docs


def get_action_items(
    uid: str,
    conversation_id: Optional[str] = None,
    completed: Optional[bool] = None,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
    due_start_date: Optional[datetime] = None,
    due_end_date: Optional[datetime] = None,
    limit: Optional[int] = None,
    offset: int = 0,
    budget: Optional[ListReadBudget] = None,
    extra_fields: tuple[str, ...] = (),
    probe_filtered_legacy: bool = False,
    preserve_missing_owner: bool = False,
    fill_with_completed: bool = True,
    check_recording: bool = True,
) -> List[Dict[str, Any]]:
    """
    Page live rows in product order, active before completed. The bounded
    legacy scan includes missing/null completed rows. Apply offset after
    filtering deleted rows so Windows can advance by the returned count.
    All buckets share the request budget and per-RPC timeout (#11831).
    MCP preserves missing owners as null instead of the app default.
    ``fill_with_completed=False`` is a search read: only open rows, and never more documents than a
    page of the newest needs, where a list ranks the whole open set first.
    ``check_recording=False`` also reads the tasks of a marked recording: for work that follows the recording
    itself, such as deleting it, and for callers that already checked it.
    """
    if check_recording and _of_marked_recording(uid, conversation_id, budget):
        return []
    if getattr(budget, 'route', '') == 'action-items':
        # The app list checks every source, then leaves them out of its response.
        extra_fields = (*extra_fields, *TASK_SOURCE_FIELDS)
    offset = max(0, int(offset or 0))
    if limit is None or limit <= 0:
        effective_limit = _ACTION_ITEMS_LIST_HARD_MAX
    else:
        effective_limit = min(int(limit), _ACTION_ITEMS_LIST_HARD_MAX)

    need = min(offset + effective_limit, _ACTION_ITEMS_LIST_HARD_MAX)
    total_docs = 0
    active_bucket_exhausted = False
    due_ordered = due_start_date is not None or due_end_date is not None

    def _base_query() -> Any:
        user_ref = db.collection('users').document(uid)
        q = user_ref.collection(action_items_collection)
        if conversation_id is not None:
            q = q.where(filter=FieldFilter('conversation_id', '==', conversation_id))
        return _apply_action_item_date_filters(
            q,
            start_date=start_date,
            end_date=end_date,
            due_start_date=due_start_date,
            due_end_date=due_end_date,
        )

    def _out_of_budget() -> bool:
        return budget is not None and budget.truncated

    def _fetch_filtered(completed_filter: Optional[bool], row_budget: int) -> List[Dict[str, Any]]:
        nonlocal total_docs, active_bucket_exhausted
        if row_budget <= 0 or _out_of_budget():
            return []
        q = _base_query()
        if completed_filter is not None:
            q = q.where(filter=FieldFilter('completed', '==', completed_filter))
        component = ReadComponent.COMPLETED if completed_filter else ReadComponent.INCOMPLETE
        scan_budget = _list_scan_budget(row_budget)
        if completed_filter is False and not due_ordered and fill_with_completed:
            # Only a due range streams in list order. Any other prefix is cut by document id or
            # creation date: ranking it hides urgent tasks and makes pages overlap and skip.
            # Rank the whole open set, then cut the page.
            scan_budget = _ACTION_ITEMS_LIST_HARD_MAX
        with read_component(component):
            items, docs = _stream_action_items_bounded(
                q,
                max_docs=scan_budget,
                budget=budget,
                extra_fields=extra_fields,
                preserve_missing_owner=preserve_missing_owner,
            )
        total_docs += docs
        if completed_filter is False:
            active_bucket_exhausted = docs < scan_budget
        items.sort(key=_action_item_list_sort_key)
        if budget is not None and getattr(budget, 'route', '') == 'developer-action-items':
            observe_action_items_rows('slack', max(0, len(items) - row_budget))
        return items[:row_budget]

    if completed is not None:
        action_items = _fetch_filtered(completed, need)
    else:
        # Explicit incomplete first (server-side equality — excludes missing-field legacy docs).
        active = _fetch_filtered(False, need)
        seen = {item['id'] for item in active}
        # Legacy/partial docs: completed missing or null. Equality filters exclude them; harvest
        # with a bounded unfiltered scan and keep only those that prepare to active and are new.
        if len(active) < need and not _out_of_budget():
            unfiltered = (
                conversation_id is None
                and start_date is None
                and end_date is None
                and due_start_date is None
                and due_end_date is None
            )

            # Absence across the whole owner collection proves absence in every
            # filtered subset. Reuse the existing single-field count shapes;
            # do not compose `in` with date/conversation filters or add indexes.
            # A legacy row elsewhere may cause an unnecessary scan, never a
            # dropped matching legacy row. There is no migrated marker/cache.
            def _owner_query():
                return db.collection('users').document(uid).collection(action_items_collection)

            active, docs_billed = _harvest_legacy_docs(
                _base_query,
                budget,
                need,
                seen,
                active,
                # The historical scan also refills canonical active rows when
                # >32 deleted rows saturate the first prefix. Keep that path.
                unfiltered or (probe_filtered_legacy and active_bucket_exhausted),
                preserve_missing_owner=preserve_missing_owner,
                extra_fields=extra_fields,
                probe_query_fn=_owner_query if probe_filtered_legacy and not unfiltered else None,
            )
            total_docs += docs_billed

        if len(active) >= need or not fill_with_completed or _out_of_budget():
            action_items = active
        else:
            done = _fetch_filtered(True, need - len(active))
            # Drop any ids already present from legacy harvest
            done = [item for item in done if item['id'] not in seen]
            action_items = active + done

    if due_ordered and not _out_of_budget():
        # Equality-only filters use Firestore index merging. Rank both precisions before slicing.
        dates = db.collection('users').document(uid).collection(action_items_collection)
        dates = dates.where(filter=FieldFilter('due.kind', '==', 'date'))
        if conversation_id is not None:
            dates = dates.where(filter=FieldFilter('conversation_id', '==', conversation_id))
        if completed is not None:
            dates = dates.where(filter=FieldFilter('completed', '==', completed))
        rows, docs = _stream_action_items_bounded(
            dates,
            max_docs=_ACTION_ITEMS_LIST_HARD_MAX,
            budget=budget,
            extra_fields=extra_fields,
            preserve_missing_owner=preserve_missing_owner,
        )
        total_docs += docs
        lower = _coerce_item_datetime(due_start_date, None)
        upper = _coerce_item_datetime(due_end_date, None)
        created_lower = _coerce_item_datetime(start_date, None)
        created_upper = _coerce_item_datetime(end_date, None)
        seen_ids = {row.get('id') for row in action_items if row.get('id') is not None}
        for row in rows:
            row_id = row.get('id')
            if row_id is not None and row_id in seen_ids:
                continue
            bounds = task_day_bounds(row.get('due'))
            if not bounds or (completed is None and not fill_with_completed and row.get('completed')):
                continue
            if created_lower is not None or created_upper is not None:
                created_at = _coerce_item_datetime(row.get('created_at'), None)
                if created_at is None:
                    continue
                if created_lower is not None and created_at < created_lower:
                    continue
                if created_upper is not None and created_at > created_upper:
                    continue
            if (lower is None or bounds[1] > lower) and (upper is None or bounds[0] <= upper):
                action_items.append(row)
                if row_id is not None:
                    seen_ids.add(row_id)
        action_items.sort(key=_action_item_list_sort_key)

    record_firestore_read(
        FirestoreReadFamily.ACTION_ITEMS_LIST,
        FirestoreReadMode.BOUNDED,
        total_docs,
    )

    if offset > 0:
        if budget is not None and getattr(budget, 'route', '') == 'developer-action-items':
            observe_action_items_rows('offset', min(offset, len(action_items)))
        action_items = action_items[offset:]
    return action_items[:effective_limit]


def _normalize_description(desc: Optional[str]) -> str:
    """Normalize a task description for case-insensitive duplicate matching.

    Strips whitespace + the legacy ``[screen]`` prefix/suffix marker that the
    AI promotion pipeline used to add to AI-generated tasks (still appears in
    historical data and on tasks that round-tripped through ``migrate_ai_tasks``).
    """
    if not desc:
        return ''
    s = desc.strip()
    if s.startswith('[screen] '):
        s = s[len('[screen] ') :]
    if s.endswith(' [screen]'):
        s = s[: -len(' [screen]')]
    return s.strip().lower()


def normalize_action_item_description(description: str) -> str:
    """Public normalization seam for cross-source idempotency keys."""
    return _normalize_description(description)


def get_active_action_item_by_description(uid: str, description: str) -> Optional[Dict[str, Any]]:
    """Find an active (not completed, not deleted) action_item with a matching
    description for the given user, or return None.

    Match is case-insensitive and ignores ``[screen]`` markers and surrounding
    whitespace, mirroring ``database.staged_tasks.create_staged_task``'s
    dedup logic so that the staged → action_item promotion path can avoid
    creating semantic duplicates.

    Streams active items (typically a small bounded set per user) rather than
    relying on a Firestore equality filter, because Firestore cannot do
    case-insensitive matching natively without a normalized companion field.
    """
    target = _normalize_description(description)
    if not target:
        return None

    user_ref = db.collection('users').document(uid)
    query = ACTION_ITEMS_COMPLETION_ID_SCAN_QUERY.build(
        user_ref.collection(action_items_collection),
        {'completed': False},
        field_filter_factory=FieldFilter,
    ).order_by('__name__')

    for doc in _iter_query_pages(query):
        data: Dict[str, Any] = typed_doc(doc)
        if _is_hidden_action_item(data):
            continue
        if _normalize_description(data.get('description')) == target:
            data['id'] = doc.id
            return prepare_action_item_for_read(data)

    return None


def get_action_items_by_conversation(
    uid: str, conversation_id: str, *, extra_fields: tuple[str, ...] = ()
) -> List[Dict[str, Any]]:
    """A conversation's live action items; ``extra_fields`` widens the projection of its bucket reads.

    Legacy rows harvested for a missing ``completed`` keep the plain list projection."""
    return get_action_items(uid, conversation_id=conversation_id, extra_fields=extra_fields, check_recording=False)


def has_completed_action_item(uid: str) -> bool:
    """Whether the owner ever completed a task: one limit-1 read on the single-field ``completed`` index."""
    query = db.collection('users').document(uid).collection(action_items_collection)
    return bool(query.where(filter=FieldFilter('completed', '==', True)).select([]).limit(1).get())


def get_action_items_count_by_conversation(uid: str, conversation_id: str) -> Dict[str, int]:
    """Return total / completed / incomplete action-item counts for one conversation.

    Counts what get_action_items_by_conversation can list, so a client can render a
    task-progress badge (e.g. 2 of 3 done) without paging the items: soft-retired
    (``deleted: true``) and hidden items are left out.
    """
    tasks = db.collection('users').document(uid).collection(action_items_collection)
    query = tasks.where(filter=FieldFilter('conversation_id', '==', conversation_id))
    rows = query.select(['completed', 'deleted', 'hidden', 'suppressed', *PAIRING_READ_FIELDS]).stream()
    done = [bool(row.get('completed')) for row in map(typed_doc, rows) if not _is_hidden_action_item(row)]
    return {'total': len(done), 'completed': sum(done), 'incomplete': len(done) - sum(done)}


def get_action_items_by_ids(uid: str, action_item_ids: List[str]) -> List[Dict[str, Any]]:
    """
    Get multiple action items by their IDs in a single batch operation.

    Args:
        uid: User ID
        action_item_ids: List of action item IDs

    Returns:
        List of action items (only those that exist), in the same order as the input IDs
    """
    if not action_item_ids:
        return []

    user_ref = db.collection('users').document(uid)
    action_items_ref = user_ref.collection(action_items_collection)

    # Firestore batch get operation
    doc_refs = [action_items_ref.document(item_id) for item_id in action_item_ids]
    docs = db.get_all(doc_refs)

    # Create a map to preserve order
    action_items_map: Dict[str, Dict[str, Any]] = {}
    for doc in docs:
        if doc.exists:
            data: Dict[str, Any] = typed_doc(doc)
            if _is_hidden_action_item(data):
                continue
            data['id'] = doc.id
            action_item = prepare_action_item_for_read(data)
            action_items_map[doc.id] = action_item

    # Return in the same order as input IDs
    action_items: List[Dict[str, Any]] = []
    for item_id in action_item_ids:
        if item_id in action_items_map:
            action_items.append(action_items_map[item_id])

    return action_items


# *****************************
# ********** UPDATE ***********
# *****************************


def _unchanged_action_item_patch(current: Dict[str, Any], patch: Dict[str, Any]) -> bool:
    """Use only an already-required read; absent fields still need a write.

    Structured values, untrusted subclasses, explicit timestamp touches,
    transforms and conditional chat edits keep the ordinary write path. Python
    collection equality can conflate nested bool/int values; do not trust it.
    Only a current-derived SDK completion timestamp may match by identity.
    SDK invalidation remains mandatory for every commit.
    """
    if os.getenv('OMI_DEV_ACTION_ITEMS_SKIP_NOOP_WRITES_ENABLED', '').strip().lower() == 'false':
        return False
    if 'updated_at' in patch:
        return False
    return all(
        key in current
        and type(current[key]) is type(value)
        and (
            (key == 'completed_at' and type(value) is DatetimeWithNanoseconds and value is current[key])
            or (type(value) in (type(None), bool, int, float, str, datetime) and current[key] == value)
        )
        for key, value in patch.items()
    )


EXPORT_CLAIM_TTL = timedelta(minutes=15)


def claim_action_item_export(uid: str, item_id: str) -> str:
    """Reserve a direct cloud create before contacting the provider.

    Claims carry a bounded lease (``EXPORT_CLAIM_TTL``) so concurrent retries do
    not double-create while a crashed worker or transient 5xx cannot wedge an
    action item permanently.
    """
    ref = db.collection('users').document(uid).collection(action_items_collection).document(item_id)

    def claim(transaction: firestore.Transaction) -> str:
        snapshot = ref.get(transaction=transaction)
        if not snapshot.exists:
            return 'missing'
        data = typed_doc(snapshot)
        if data.get('exported') is True:
            return 'already_exported'
        now = datetime.now(timezone.utc)
        if data.get('export_claim') == 'creating':
            claimed_at = data.get('export_claim_at')
            if isinstance(claimed_at, datetime):
                if claimed_at.tzinfo is None:
                    claimed_at = claimed_at.replace(tzinfo=timezone.utc)
                if now - claimed_at < EXPORT_CLAIM_TTL:
                    return 'in_progress'
        transaction.update(ref, {'export_claim': 'creating', 'export_claim_at': now})
        return 'claimed'

    return run_in_transaction(db, claim)


def release_action_item_export_claim(uid: str, item_id: str) -> None:
    """Allow retry only after a known non-create. Never recreate a deleted item."""
    ref = db.collection('users').document(uid).collection(action_items_collection).document(item_id)
    try:
        ref.update({'export_claim': firestore.DELETE_FIELD, 'export_claim_at': firestore.DELETE_FIELD})
    except NotFound:
        pass


@after_write('action_items')
def update_action_item(
    uid: str, action_item_id: str, update_data: Dict[str, Any], *, expected_chat_state: Optional[Dict[str, Any]] = None
) -> bool:
    """
    Update an action item.

    Args:
        uid: User ID
        action_item_id: Action item ID
        update_data: Fields to update

    Returns:
        True if updated successfully, False otherwise
    """
    return FirestoreActionItems(uid, firestore_client=db).update_document(
        action_item_id, update_data, expected_chat_state=expected_chat_state
    )


def mirror_completion_to_conversation(
    uid: str, action_item_id: str, completed: Any, task: Optional[Dict[str, Any]] = None
) -> None:
    """A task ticked anywhere (the Tasks page, chat, a reminder sync) is the same commitment its
    conversation lists in its own copy: keep that copy in step, or the conversation goes on showing
    it open. Called after a write that changed the task (the store's writes, a chat edit's undo), with
    the row already read where there is one. The task's own write has landed and never fails because of this."""
    if type(completed) is not bool:
        return
    try:
        from database import conversations as conversations_db

        task = task or get_action_item(uid, action_item_id) or {}
        conversation_id = task.get('conversation_id')
        if conversation_id:
            conversations_db.set_task_completion_on_action_items(
                uid, conversation_id, action_item_id, task.get('description'), completed
            )
    except Exception as exc:
        logger.error(f'Failed to mirror task completion to its conversation: {exc}')


@after_write('action_items')
def restore_channel_write(
    uid: str, action_item_id: str, expected: Dict[str, Any], before: Optional[Dict[str, Any]]
) -> bool:
    """Undo a channel task write only if the complete observed row is unchanged."""
    return FirestoreActionItems(uid, firestore_client=db).restore_channel_document(action_item_id, expected, before)


def batch_update_action_items(uid: str, items: Iterable[_BatchUpdateEntry]) -> BatchMutationResult:
    """

    Missing IDs are returned explicitly. Each document update is applied
    independently so a concurrent delete cannot make Firestore reject an entire
    mutation after an earlier existence pre-read succeeded.
    """
    return FirestoreActionItems(uid, firestore_client=db).update_documents(items)


def mark_action_item_completed(uid: str, action_item_id: str, completed: bool = True) -> bool:
    """
    Mark an action item as completed or uncompleted.

    Args:
        uid: User ID
        action_item_id: Action item ID
        completed: Completion status

    Returns:
        True if updated successfully, False otherwise
    """
    update_data: Dict[str, Any] = {
        'completed': completed,
        'completed_at': datetime.now(timezone.utc) if completed else None,
    }
    return update_action_item(uid, action_item_id, update_data)


# *****************************
# ********** DELETE ***********
# *****************************


def _purge_proactivity_source(uid: str, item_id: str) -> None:
    from database.proactivity import purge_source_items

    purge_source_items(uid=uid, source_kind='action_item', source_id=item_id, firestore_client=db)


def delete_action_item(uid: str, action_item_id: str) -> bool:
    """
    Delete an action item.

    Args:
        uid: User ID
        action_item_id: Action item ID

    Returns:
        True if deleted successfully, False otherwise
    """
    if not action_item_refresh_preserve_enabled():
        return FirestoreActionItems(uid, firestore_client=db).delete_document(action_item_id)
    return bool(_remove(uid, [action_item_id]))


def delete_action_items_batch(uid: str, action_item_ids: List[str]) -> List[str]:
    """Missing ids are successful no-ops, including for downstream vector and reminder cleanup."""
    if not action_item_refresh_preserve_enabled():
        return FirestoreActionItems(uid, firestore_client=db).delete_documents(action_item_ids)
    # Leave room for both task deletes and conversation receipts in a 500-write commit.
    for start in range(0, len(action_item_ids), 250):
        _remove(uid, action_item_ids[start : start + 250])
    return action_item_ids


def _remove(uid: str, ids: list[str]) -> int:
    """Record a person's intent atomically with deletion when the conversation has room."""
    user = db.collection('users').document(uid)
    refs = [user.collection('action_items').document(i) for i in ids]

    count = 0

    def write(tx, *, side_receipts=False):
        nonlocal count
        rows = {snap.id: typed_doc(snap) for snap in db.get_all(refs, transaction=tx) if snap.exists}
        # A commit whose reply was lost can leave a retry with no rows.
        count = max(count, len(rows))
        grouped: dict[str, dict] = {}
        for task_id, row in rows.items():
            if cid := row.get('conversation_id'):
                grouped.setdefault(cid, {})[task_id] = row
        conversations = [user.collection('conversations').document(cid) for cid in grouped]
        snapshots = (
            list(db.get_all(conversations, field_paths=[policy.RECEIPT, 'deleted'], transaction=tx))
            if conversations
            else []
        )
        control = user.collection(TASK_INTELLIGENCE_CONTROL_COLLECTION).document(TASK_INTELLIGENCE_CONTROL_DOCUMENT)
        generation = typed_doc(control.get(transaction=tx)).get('account_generation', 0) if snapshots else 0
        if side_receipts:
            for task_id, row in rows.items():
                tx.set(
                    user.collection('action_item_deletions').document(task_id),
                    {
                        'description_key': policy.key(row.get('description')),
                        'conversation_id': row.get('conversation_id'),
                        'generation': row.get('account_generation', 0),
                    },
                )
            snapshots = []
        for snap in snapshots:
            if not snap.exists or typed_doc(snap).get('deleted'):
                continue
            prior = typed_doc(snap).get(policy.RECEIPT) or {}
            tasks = grouped[snap.id]
            if prior.get('generation', generation) != generation:
                prior = {}
            tasks = {i: row for i, row in tasks.items() if row.get('account_generation', 0) == generation}
            if not tasks or prior.get('full'):
                continue
            ledger = deepcopy(prior.get('keys') or {})
            policy.enroll(ledger, tasks)
            receipt = policy.remember(prior, generation, ledger)
            removed = dict(prior.get('removed') or {})
            for i, row in tasks.items():
                removed[i] = dict(
                    lines=sorted(policy.lines(row)), sketch=sketch(row.get('description'), i), at=time_ns()
                )
            receipt['removed'] = policy.newest(removed)
            tx.update(snap.reference, {policy.RECEIPT: receipt})
        for ref in refs:
            tx.delete(ref)

    try:
        with fenced_action_item_commit(uid):
            run_in_transaction(db, write)
    except InvalidArgument as error:
        if not is_document_size_limit_error(error):
            raise
        record_fallback(
            component='conversation_notes',
            from_mode='task_delete_with_receipt',
            to_mode='task_delete_side_receipt',
            reason='other',
            outcome='degraded',
        )
        try:
            with fenced_action_item_commit(uid):
                run_in_transaction(db, lambda tx: write(tx, side_receipts=True))
        except Exception as exc:
            logger.warning('action_item_delete_receipt_failed type=%s', type(exc).__name__)
            return 0
    for i in ids:
        _purge_proactivity_source(uid, i)
    if count:
        bump_action_items_list_version(uid)
    return count


def delete_action_items_for_conversation(uid: str, conversation_id: str) -> int:
    """
    Delete all action items for a specific conversation.

    Args:
        uid: User ID
        conversation_id: Conversation ID

    Returns:
        Number of deleted items
    """
    return FirestoreActionItems(uid, firestore_client=db).delete_conversation_documents(conversation_id)


def retire_action_items_for_conversation(
    uid: str,
    conversation_id: str,
    *,
    active_ids: List[str],
    replacements: Optional[Dict[str, str]] = None,
) -> int:
    """Soft-retire removed write-mode projections so accepted Candidate receipts keep a target."""
    return FirestoreActionItems(uid, firestore_client=db).retire_conversation_documents(
        conversation_id, active_ids=active_ids, replacements=replacements
    )


# *****************************
# ****** REMINDERS SYNC *******
# *****************************


def batch_set_sync_requested(uid: str, item_ids: List[str], *, requested: bool = True) -> None:
    """Set sync_requested on multiple action items in a single batch write."""
    return FirestoreActionItems(uid, firestore_client=db).request_sync_documents(item_ids, requested=requested)


def get_pending_apple_reminders_sync(uid: str) -> Dict[str, Any]:
    """
    Get items needing Apple Reminders sync:
    - pending_export: sync_requested=True but not yet exported (FCM missed items)
    - synced_items: exported to apple_reminders with apple_reminder_id (for bidirectional sync)
    """
    user_ref = db.collection('users').document(uid)
    items_ref = user_ref.collection(action_items_collection)

    # Pending export: sync_requested=True, filter exported!=True in Python
    # (avoids composite index + handles missing 'exported' field)
    pending_query = items_ref.where(filter=FieldFilter('sync_requested', '==', True)).limit(50)
    pending_export: List[Dict[str, Any]] = []
    for doc in pending_query.stream():
        data: Dict[str, Any] = typed_doc(doc)
        if _is_hidden_action_item(data) or data.get('exported') is True:
            continue
        data['id'] = doc.id
        pending_export.append(prepare_action_item_for_read(data))

    # Synced items: exported to apple_reminders (for bidirectional sync)
    # Uses only equality filters to avoid composite index requirement
    synced_query = (
        items_ref.where(filter=FieldFilter('export_platform', '==', 'apple_reminders'))
        .where(filter=FieldFilter('exported', '==', True))
        .limit(100)
    )
    synced_items: List[Dict[str, Any]] = []
    for doc in synced_query.stream():
        data = typed_doc(doc)
        if not _is_hidden_action_item(data):
            data['id'] = doc.id
            synced_items.append(prepare_action_item_for_read(data))
    # Sort by updated_at desc in Python instead of Firestore (avoids composite index)
    synced_items.sort(
        key=lambda x: _coerce_item_datetime(x.get('updated_at'), datetime.min.replace(tzinfo=timezone.utc)),
        reverse=True,
    )

    return {"pending_export": pending_export, "synced_items": synced_items}


def batch_sync_update_action_items(uid: str, updates: List[Dict[str, Any]]) -> BatchMutationResult:
    """
    Batch update action items during reminders sync.

    Missing IDs are returned explicitly; each document update is applied
    independently so a concurrent delete cannot fail the whole request after an
    existence pre-read. Callers should use only updated_ids for downstream
    vector/cache work.
    """
    return FirestoreActionItems(uid, firestore_client=db).sync_update_documents(updates)


def unlock_all_action_items(uid: str, *, limit: Optional[int] = None) -> int:
    """Unlock all locked rows, or one bounded page when limit is supplied."""
    action_items_ref = db.collection('users').document(uid).collection(action_items_collection)
    locked_items_query = action_items_ref.where(filter=FieldFilter('is_locked', '==', True))

    from database.locked_content import unlock_query_rows
    from database.legal_holds import external_write_fence

    with external_write_fence(uid), fenced_action_item_commit(uid):
        total = unlock_query_rows(
            db,
            locked_items_query,
            {'is_locked': False, 'updated_at': datetime.now(timezone.utc)},
            limit=limit,
        )
        # An empty locked query is a duplicate unlock. Bumping would only
        # invalidate the list cache; no row was rewritten.
        if total:
            bump_action_items_list_version(uid)
        logger.info(f"Unlocked all action items for user {uid}")
        return total


def _record_followup_completion(uid: str, task_id: str) -> None:
    from database.proactivity_producers import record_task_completion

    try:
        record_task_completion(uid, task_id, firestore_client=db)
    except Exception:
        logger.info('commitment_followup outcome_unavailable')


class FirestoreActionItems:

    def __init__(self, space_id: str, *, firestore_client: Any = None, transaction: Any = None):
        self.space_id = space_id
        self.client = firestore_client if firestore_client is not None else get_firestore_client()
        self.transaction = transaction
        self.commit_context: Any = None
        # Only an internally owned runner may collect and drain effects.
        self._effects: list | None = None

    def _read(self, ref):
        return ref.get(transaction=self.transaction) if self.transaction is not None else ref.get()

    def _stream(self, query):
        return query.stream(transaction=self.transaction) if self.transaction is not None else query.stream()

    def _post_commit(self, callback):
        if self.commit_context is not None:
            self.commit_context.after_commit(callback)
        elif self.transaction is None:
            callback()
        elif self._effects is not None:
            self._effects.append(callback)
        else:
            raise RuntimeError('task post-commit effects require a SpaceStore commit context')

    def _check_bulk_transaction_budget(self, count: int) -> None:
        if self.transaction is not None:
            staged = len(getattr(self.transaction, '_write_pbs', ()))
            if staged + count > 500:
                raise ActionItemTransactionLimitError(
                    f'atomic task operation needs {count} writes with {staged} already staged (limit 500)'
                )

    def _transaction_write(self, transaction, operation, ref, *args, **kwargs):
        self._touch()
        return getattr(transaction, operation)(ref, *args, **kwargs)

    def _document_write(self, ref, operation, *args, **kwargs):
        if self.transaction is not None:
            return self._transaction_write(self.transaction, operation, ref, *args, **kwargs)
        with self._fence():
            return getattr(ref, operation)(*args, **kwargs)

    def _batch(self):
        return self.transaction if self.transaction is not None else self.client.batch()

    def _commit_batch(self, batch):
        if self.transaction is None:
            with self._fence():
                return batch.commit()

    def _run_contention(self, factory, fn, *, operation_name):
        if self.transaction is not None:
            return getattr(fn, 'to_wrap', fn)(self.transaction)
        with self._fence():
            return run_with_transaction_contention_retry(factory, fn, operation_name=operation_name)

    def _touch(self):
        if self.commit_context is not None:
            self.commit_context.register_commit_fence(ActionItemCommitFence(self.space_id))

    def _fence(self):
        return fenced_action_item_commit(self.space_id)

    def create_document(
        self,
        action_item_data: Dict[str, Any],
        idempotency_key: Optional[str] = None,
        *,
        document_id: Optional[str] = None,
        reuse_finished: bool = True,
        check_undo_removals: bool = False,
    ) -> str:
        uid = self.space_id
        '\n        Create a new action item for a user.\n\n        Args:\n            uid: User ID\n            action_item_data: Action item data including description, dates, etc.\n            idempotency_key: Optional opaque key. When supplied, the function looks\n                for an existing action_item with the same key (any state) and returns\n                its id without creating a new document. This makes the call safe to\n                retry on flaky networks or duplicate event delivery — the previous\n                behaviour silently allocated a fresh Firestore id on every call,\n                producing user-visible duplicates. The key is stored on the\n                document so future calls can find it. Pass a per-attempt client\n                key (for example an ``Idempotency-Key`` header), not a hash of\n                the description: task titles are not unique.\n            document_id: Optional caller-reserved Firestore document id. Reusing\n                the id returns the existing document without rewriting it, making\n                a crash-retried create deterministic.\n            reuse_finished: False skips completed, cancelled and superseded matches. Pass it when\n                the key is derived from the task text: later tasks with the same title share that\n                key, so a finished match is an earlier task, not a retry.\n\n        Returns:\n            The ID of the created (or pre-existing, when idempotency_key matches)\n            action item.\n        '
        action_item_data = _prepare_action_item_for_write(action_item_data)
        user_ref = self.client.collection('users').document(uid)
        action_items_ref = user_ref.collection(action_items_collection)
        if not action_item_data.get('created_at'):
            action_item_data['created_at'] = datetime.now(timezone.utc)
        if not action_item_data.get('updated_at'):
            action_item_data['updated_at'] = datetime.now(timezone.utc)
        if action_item_data.get('completed', False) and (not action_item_data.get('completed_at')):
            action_item_data['completed_at'] = datetime.now(timezone.utc)
        if idempotency_key:
            action_item_data['idempotency_key'] = idempotency_key
        goal_id = action_item_data.get('goal_id')
        workstream_id = action_item_data.get('workstream_id')
        if document_id is not None and (not document_id):
            raise ValueError('document_id must not be empty')
        doc_ref = action_items_ref.document(document_id) if document_id is not None else action_items_ref.document()

        @firestore.transactional
        def create_in_generation(write_transaction):
            control_snapshot = (
                user_ref.collection(TASK_INTELLIGENCE_CONTROL_COLLECTION)
                .document(TASK_INTELLIGENCE_CONTROL_DOCUMENT)
                .get(transaction=write_transaction)
            )
            control = typed_doc(control_snapshot) if control_snapshot.exists else {}
            account_generation = int(control.get('account_generation', 0))
            if idempotency_key:
                existing_query = action_items_ref.where(filter=FieldFilter('idempotency_key', '==', idempotency_key))
                if account_generation > 0:
                    existing_query = existing_query.where(
                        filter=FieldFilter('account_generation', '==', account_generation)
                    )
                for existing in _iter_query_pages(existing_query, page_size=5, transaction=write_transaction):
                    data = typed_doc(existing)
                    if account_generation == 0 and int(data.get('account_generation', 0)) != 0:
                        continue
                    if not reuse_finished and (data.get('completed') or (data.get('status') or 'active') != 'active'):
                        continue
                    if not _is_hidden_action_item(data):
                        return existing.id
            if document_id is not None:
                existing_document = doc_ref.get(transaction=write_transaction)
                if existing_document.exists:
                    existing_generation = int(typed_doc(existing_document).get('account_generation', 0))
                    if existing_generation != account_generation:
                        raise TaskRelationshipConflictError('document id belongs to another account generation')
                    return document_id
            if goal_id is not None or workstream_id is not None:
                validate_task_relationship_in_transaction(
                    uid,
                    goal_id=cast(Optional[str], goal_id),
                    workstream_id=cast(Optional[str], workstream_id),
                    transaction=write_transaction,
                    firestore_client=self.client,
                    account_generation=account_generation,
                )
            if check_undo_removals:
                _check_undo_removals(user_ref, (action_item_data,), write_transaction)
            payload = dict(action_item_data)
            payload['account_generation'] = account_generation
            self._transaction_write(write_transaction, 'set', doc_ref, payload)
            return doc_ref.id

        created_id = cast(
            str,
            self._run_contention(self.client.transaction, create_in_generation, operation_name='action_item_create'),
        )
        self._post_commit(lambda: bump_action_items_list_version(uid))
        return created_id

    def create_documents(
        self,
        action_items_data: List[Dict[str, Any]],
        *,
        document_ids: Optional[List[Optional[str]]] = None,
        check_undo_removals: bool = False,
    ) -> List[str]:
        uid = self.space_id
        '\n        Create multiple action items in a batch operation.\n\n        Args:\n            uid: User ID\n            action_items_data: List of action item data dictionaries\n            document_ids: Optional per-item ids; a None entry gets a fresh Firestore id\n\n        Returns:\n            List of created action item IDs\n        '
        if not action_items_data:
            return []
        if document_ids is not None and len(document_ids) != len(action_items_data):
            raise ValueError('document_ids must match action_items_data length')
        user_ref = self.client.collection('users').document(uid)
        action_items_ref = user_ref.collection(action_items_collection)
        doc_refs: List[str] = []
        prepared_items: List[Dict[str, Any]] = []
        document_refs: List[Any] = []
        for index, action_item_data in enumerate(action_items_data):
            action_item_data = _prepare_action_item_for_write(action_item_data)
            if not action_item_data.get('created_at'):
                action_item_data['created_at'] = datetime.now(timezone.utc)
            if not action_item_data.get('updated_at'):
                action_item_data['updated_at'] = datetime.now(timezone.utc)
            if action_item_data.get('completed', False) and (not action_item_data.get('completed_at')):
                action_item_data['completed_at'] = datetime.now(timezone.utc)
            reserved_id = document_ids[index] if document_ids is not None else None
            doc_ref = action_items_ref.document(reserved_id) if reserved_id is not None else action_items_ref.document()
            prepared_items.append(action_item_data)
            document_refs.append(doc_ref)
            doc_refs.append(doc_ref.id)
        if len(prepared_items) > 400:
            raise ValueError('action-item batches are limited to 400 items')

        @firestore.transactional
        def create_batch_in_generation(write_transaction):
            control_snapshot = (
                user_ref.collection(TASK_INTELLIGENCE_CONTROL_COLLECTION)
                .document(TASK_INTELLIGENCE_CONTROL_DOCUMENT)
                .get(transaction=write_transaction)
            )
            control = typed_doc(control_snapshot) if control_snapshot.exists else {}
            account_generation = int(control.get('account_generation', 0))
            if any(
                (item.get('goal_id') is not None or item.get('workstream_id') is not None for item in prepared_items)
            ):
                for item in prepared_items:
                    validate_task_relationship_in_transaction(
                        uid,
                        goal_id=cast(Optional[str], item.get('goal_id')),
                        workstream_id=cast(Optional[str], item.get('workstream_id')),
                        transaction=write_transaction,
                        firestore_client=self.client,
                        account_generation=account_generation,
                    )
            if check_undo_removals:
                _check_undo_removals(user_ref, prepared_items, write_transaction)
            for doc_ref, item in zip(document_refs, prepared_items):
                self._transaction_write(
                    write_transaction, 'set', doc_ref, {**item, 'account_generation': account_generation}
                )
            return doc_refs

        created_ids = cast(
            List[str],
            self._run_contention(
                self.client.transaction, create_batch_in_generation, operation_name='action_item_batch_create'
            ),
        )
        self._post_commit(lambda: bump_action_items_list_version(uid))
        return created_ids

    def update_document(
        self, action_item_id: str, update_data: Dict[str, Any], *, expected_chat_state: Optional[Dict[str, Any]] = None
    ) -> bool:
        uid = self.space_id
        '\n        Update an action item.\n\n        Args:\n            uid: User ID\n            action_item_id: Action item ID\n            update_data: Fields to update\n\n        Returns:\n            True if updated successfully, False otherwise\n        '
        update_data = _prepare_action_item_for_write(update_data, partial=True)
        user_ref = self.client.collection('users').document(uid)
        action_item_ref = user_ref.collection(action_items_collection).document(action_item_id)
        if 'goal_id' in update_data or 'workstream_id' in update_data:
            now = datetime.now(timezone.utc)

            @firestore.transactional
            def update_linked(write_transaction):
                snapshot = action_item_ref.get(transaction=write_transaction)
                if not snapshot.exists:
                    return (False, False)
                current = typed_doc(snapshot)
                goal_id = update_data.get('goal_id') if 'goal_id' in update_data else current.get('goal_id')
                workstream_id = (
                    update_data.get('workstream_id') if 'workstream_id' in update_data else current.get('workstream_id')
                )
                validate_task_relationship_in_transaction(
                    uid,
                    goal_id=cast(Optional[str], goal_id),
                    workstream_id=cast(Optional[str], workstream_id),
                    transaction=write_transaction,
                    firestore_client=self.client,
                    allow_ended_goal=(goal_id, workstream_id) == (current.get('goal_id'), current.get('workstream_id')),
                )
                payload = dict(update_data)
                if payload.get('exported') is True:
                    payload['sync_requested'] = False
                if payload.get('completed') is True and current.get('completed') is True:
                    payload['completed_at'] = current.get('completed_at')
                if expected_chat_state is None and _unchanged_action_item_patch(current, payload):
                    return (False, True)
                self._transaction_write(write_transaction, 'update', action_item_ref, {**payload, 'updated_at': now})
                return (True, True)

            changed, updated = self._run_contention(
                self.client.transaction, update_linked, operation_name='action_item_linked_update'
            )
            if updated:
                if changed:
                    self._post_commit(lambda: bump_action_items_list_version(uid))
                    self._post_commit(
                        lambda: mirror_completion_to_conversation(uid, action_item_id, update_data.get('completed'))
                    )
                if update_data.get('completed') is True:
                    self._post_commit(lambda: _record_followup_completion(uid, action_item_id))
            return updated
        existing = self._read(action_item_ref)
        if not existing.exists:
            return False
        existing_data = typed_doc(existing)
        if update_data.get('exported') is True:
            update_data['sync_requested'] = False
        if update_data.get('completed') is True and existing_data.get('completed') is True:
            update_data['completed_at'] = existing_data.get('completed_at')
        if expected_chat_state is None and _unchanged_action_item_patch(existing_data, update_data):
            if update_data.get('completed') is True:
                self._post_commit(lambda: _record_followup_completion(uid, action_item_id))
            return True
        update_data['updated_at'] = datetime.now(timezone.utc)
        if expected_chat_state is not None:
            expected_chat_state['after'] = chat_edits.apply_update(
                uid, 'task', action_item_id, expected_chat_state['before'], update_data, firestore_client=self.client
            )
        else:
            self._document_write(action_item_ref, 'update', update_data)
        if update_data.get('completed') is True:
            self._post_commit(lambda: _record_followup_completion(uid, action_item_id))
        self._post_commit(lambda: bump_action_items_list_version(uid))
        self._post_commit(
            lambda: mirror_completion_to_conversation(
                uid, action_item_id, update_data.get('completed'), {**existing_data, 'id': action_item_id}
            )
        )
        return True

    def restore_channel_document(
        self, action_item_id: str, expected: Dict[str, Any], before: Optional[Dict[str, Any]]
    ) -> bool:
        uid = self.space_id
        'Undo a channel task write only if the complete observed row is unchanged.'
        import json

        ref = self.client.collection('users').document(uid).collection(action_items_collection).document(action_item_id)

        @firestore.transactional
        def apply(tx):
            snapshot = ref.get(transaction=tx)
            if not snapshot.exists:
                return False
            current = typed_doc(snapshot)
            current['id'] = snapshot.id
            current = prepare_action_item_for_read(current)
            if json.dumps(current, sort_keys=True, default=str) != json.dumps(expected, sort_keys=True, default=str):
                return False
            if before is None:
                self._transaction_write(tx, 'delete', ref)
            else:
                data = {field: before.get(field) for field in ('description', 'completed', 'completed_at', 'due_at')}
                for field in ('due_at', 'completed_at'):
                    value = data[field]
                    if isinstance(value, str):
                        data[field] = datetime.fromisoformat(value)
                data['updated_at'] = datetime.now(timezone.utc)
                self._transaction_write(tx, 'update', ref, _prepare_action_item_for_write(data, partial=True))
            return True

        changed = self._run_contention(self.client.transaction, apply, operation_name='channel_task_undo')
        if changed:
            self._post_commit(lambda: bump_action_items_list_version(uid))
            if before is None:
                self._post_commit(lambda: _purge_proactivity_source(uid, action_item_id))
        return changed

    def update_documents(self, items: Iterable[_BatchUpdateEntry]) -> BatchMutationResult:
        uid = self.space_id
        '\n\n        Missing IDs are returned explicitly. Each document update is applied\n        independently so a concurrent delete cannot make Firestore reject an entire\n        mutation after an earlier existence pre-read succeeded.\n        '
        result = BatchMutationResult()
        if not items:
            return result
        user_ref = self.client.collection('users').document(uid)
        action_items_ref = user_ref.collection(action_items_collection)
        now = datetime.now(timezone.utc)
        items = list(items)
        moved = [item.id for item in items if item.sort_order is not None or item.indent_level is not None]
        hidden, _ = hidden_action_item_ids(uid, moved, firestore_client=self.client)
        for item in items:
            doc_ref = action_items_ref.document(item.id)
            update_data: Dict[str, Any] = {'updated_at': now}
            if item.sort_order is not None:
                update_data['sort_order'] = item.sort_order
            if item.indent_level is not None:
                update_data['indent_level'] = item.indent_level
            if len(update_data) == 1:
                result.noop_ids.append(item.id)
                continue
            if item.id in hidden:
                result.missing_ids.append(item.id)
                continue
            try:
                self._document_write(doc_ref, 'update', update_data)
            except NotFound:
                result.missing_ids.append(item.id)
                continue
            result.updated_ids.append(item.id)
        if result.updated_ids:
            self._post_commit(lambda: bump_action_items_list_version(uid))
        return result

    def delete_document(self, action_item_id: str) -> bool:
        uid = self.space_id
        '\n        Delete an action item.\n\n        Args:\n            uid: User ID\n            action_item_id: Action item ID\n\n        Returns:\n            True if deleted successfully, False otherwise\n        '
        user_ref = self.client.collection('users').document(uid)
        action_item_ref = user_ref.collection(action_items_collection).document(action_item_id)
        if not self._read(action_item_ref).exists:
            self._post_commit(lambda: _purge_proactivity_source(uid, action_item_id))
            return False
        self._document_write(action_item_ref, 'delete')
        self._post_commit(lambda: _purge_proactivity_source(uid, action_item_id))
        self._post_commit(lambda: bump_action_items_list_version(uid))
        return True

    def delete_documents(self, action_item_ids: List[str]) -> List[str]:
        uid = self.space_id
        '\n        Delete multiple action items by id, chunking into 500-op Firestore batches.\n\n        Skips per-id existence reads: batch.delete() is a no-op for missing\n        docs, and downstream vector + FCM cleanup are both idempotent for\n        unknown ids.\n        '
        if not action_item_ids:
            return []
        self._check_bulk_transaction_budget(len(action_item_ids))
        user_ref = self.client.collection('users').document(uid)
        action_items_ref = user_ref.collection(action_items_collection)
        batch = self._batch()
        count = 0
        for item_id in action_item_ids:
            self._transaction_write(batch, 'delete', action_items_ref.document(item_id))
            count += 1
            if count >= 499:
                self._commit_batch(batch)
                batch = self._batch()
                count = 0
        if count > 0:
            self._commit_batch(batch)
        for item_id in action_item_ids:
            self._post_commit(lambda item_id=item_id: _purge_proactivity_source(uid, item_id))
        self._post_commit(lambda: bump_action_items_list_version(uid))
        return list(action_item_ids)

    def delete_conversation_documents(self, conversation_id: str) -> int:
        uid = self.space_id
        '\n        Delete all action items for a specific conversation.\n\n        Args:\n            uid: User ID\n            conversation_id: Conversation ID\n\n        Returns:\n            Number of deleted items\n        '
        user_ref = self.client.collection('users').document(uid)
        query = user_ref.collection(action_items_collection).where(
            filter=FieldFilter('conversation_id', '==', conversation_id)
        )
        docs = self._stream(query)
        if self.transaction is not None:
            docs = list(docs)
            self._check_bulk_transaction_budget(len(docs))
        batch = self._batch()
        count = 0
        total = 0
        removed_ids = []
        for doc in docs:
            self._transaction_write(batch, 'delete', doc.reference)
            removed_ids.append(doc.id)
            count += 1
            total += 1
            if count >= 499:
                self._commit_batch(batch)
                batch = self._batch()
                count = 0
        if count > 0:
            self._commit_batch(batch)
        for item_id in removed_ids:
            self._post_commit(lambda item_id=item_id: _purge_proactivity_source(uid, item_id))
        if total > 0:
            self._post_commit(lambda: bump_action_items_list_version(uid))
        return total

    def retire_conversation_documents(
        self, conversation_id: str, *, active_ids: List[str], replacements: Optional[Dict[str, str]] = None
    ) -> int:
        uid = self.space_id
        'Soft-retire removed write-mode projections so accepted Candidate receipts keep a target.'
        active_id_set = set(active_ids)
        replacement_map = replacements or {}
        query = (
            self.client.collection('users')
            .document(uid)
            .collection(action_items_collection)
            .where(filter=FieldFilter('conversation_id', '==', conversation_id))
        )
        batch = self._batch()
        count = 0
        total = 0
        removed_ids = []
        now = datetime.now(timezone.utc)
        for doc in self._stream(query):
            if doc.id in active_id_set:
                continue
            replacement_id = replacement_map.get(doc.id)
            self._transaction_write(
                batch,
                'update',
                doc.reference,
                {
                    'deleted': True,
                    'status': 'superseded' if replacement_id else 'cancelled',
                    'completed': False,
                    'completed_at': None,
                    'superseded_by': replacement_id,
                    'updated_at': now,
                },
            )
            removed_ids.append(doc.id)
            count += 1
            total += 1
            if count >= 499:
                self._commit_batch(batch)
                batch = self._batch()
                count = 0
        if count > 0:
            self._commit_batch(batch)
        for item_id in removed_ids:
            self._post_commit(lambda item_id=item_id: _purge_proactivity_source(uid, item_id))
        if total > 0:
            self._post_commit(lambda: bump_action_items_list_version(uid))
        return total

    def request_sync_documents(self, item_ids: List[str], *, requested: bool = True) -> None:
        uid = self.space_id
        'Set sync_requested on multiple action items in a single batch write.'
        if not item_ids:
            return
        user_ref = self.client.collection('users').document(uid)
        action_items_ref = user_ref.collection(action_items_collection)
        now = datetime.now(timezone.utc)
        batch = self._batch()
        count = 0
        for item_id in item_ids:
            doc_ref = action_items_ref.document(item_id)
            self._transaction_write(batch, 'update', doc_ref, {'sync_requested': requested, 'updated_at': now})
            count += 1
            if count >= 499:
                self._commit_batch(batch)
                batch = self._batch()
                count = 0
        if count > 0:
            self._commit_batch(batch)
        self._post_commit(lambda: bump_action_items_list_version(uid))

    def sync_update_documents(self, updates: List[Dict[str, Any]]) -> BatchMutationResult:
        uid = self.space_id
        '\n        Batch update action items during reminders sync.\n\n        Missing IDs are returned explicitly; each document update is applied\n        independently so a concurrent delete cannot fail the whole request after an\n        existence pre-read. Callers should use only updated_ids for downstream\n        vector/cache work.\n        '
        result = BatchMutationResult()
        if not updates:
            return result
        user_ref = self.client.collection('users').document(uid)
        action_items_ref = user_ref.collection(action_items_collection)
        now = datetime.now(timezone.utc)
        for entry in updates:
            doc_ref = action_items_ref.document(entry['id'])
            existing = self._read(doc_ref)
            if not existing.exists:
                result.missing_ids.append(entry['id'])
                continue
            existing_data = typed_doc(existing)
            base = entry.get('base_updated_at')
            update_data = _prepare_action_item_for_write(entry['data'], partial=True)
            if update_data.get('exported') is True:
                update_data['sync_requested'] = False
            if update_data.get('completed') is True and existing_data.get('completed') is True:
                update_data['completed_at'] = existing_data.get('completed_at')
            if (base is not None and base != existing_data.get('updated_at')) or _unchanged_action_item_patch(
                existing_data, update_data
            ):
                result.noop_ids.append(entry['id'])
                continue
            update_data['updated_at'] = now
            # Close the race between comparing the application timestamp and committing the patch.
            options = (
                {'option': self.client.write_option(last_update_time=existing.update_time)} if base is not None else {}
            )
            try:
                self._document_write(doc_ref, 'update', update_data, **options)
            except FailedPrecondition:
                if base is None:
                    raise
                result.noop_ids.append(entry['id'])
                continue
            except NotFound:
                result.missing_ids.append(entry['id'])
                continue
            result.updated_ids.append(entry['id'])
            if update_data.get('completed') is True:
                self._post_commit(lambda item_id=entry['id']: _record_followup_completion(uid, item_id))
            self._post_commit(
                lambda item_id=entry['id'], done=update_data.get('completed'): mirror_completion_to_conversation(
                    uid, item_id, done
                )
            )
        if result.updated_ids:
            self._post_commit(lambda: bump_action_items_list_version(uid))
        return result

    def read_control(self) -> dict[str, Any]:
        ref = (
            self.client.collection('users')
            .document(self.space_id)
            .collection(TASK_INTELLIGENCE_CONTROL_COLLECTION)
            .document(TASK_INTELLIGENCE_CONTROL_DOCUMENT)
        )
        snapshot = self._read(ref)
        return typed_doc(snapshot) if snapshot.exists else {}

    def validate_task_relationship(self, rule: TaskRelationshipRule) -> None:
        if rule.goal_id is None and rule.workstream_id is None:
            return
        from database import goals as goals_db, workstreams as workstreams_db

        goals = (
            self.commit_context.goals
            if self.commit_context is not None
            else goals_db.FirestoreGoals(self.space_id, firestore_client=self.client, transaction=self.transaction)
        )
        workstreams = (
            self.commit_context.workstreams
            if self.commit_context is not None
            else workstreams_db.FirestoreWorkstreams(
                self.space_id, firestore_client=self.client, transaction=self.transaction
            )
        )
        if rule.goal_id is not None:
            goal = goals.get(rule.goal_id)
            if goal is None:
                raise TaskRelationshipConflictError('goal does not exist')
            if rule.account_generation is not None and goal.account_generation != rule.account_generation:
                raise TaskRelationshipConflictError('goal account generation mismatch')
            if not rule.allow_ended_goal and (
                goal.status in {'achieved', 'abandoned'}
                or (goal.status is None and (goal.model_extra or {}).get('is_active') is False)
            ):
                raise TaskRelationshipConflictError('ended goal cannot receive new task links')
        if rule.workstream_id is not None:
            workstream = workstreams.get(rule.workstream_id)
            if workstream is None:
                raise TaskRelationshipConflictError('workstream does not exist')
            if rule.account_generation is not None and workstream.account_generation != rule.account_generation:
                raise TaskRelationshipConflictError('workstream account generation mismatch')
            if workstream.goal_id != rule.goal_id:
                raise TaskRelationshipConflictError('task goal_id must match workstream goal_id')

    def _mutation(self, method, operation, payload, mutation_id, *args, **kwargs):
        from database.folders import port_mutation_digest, read_port_mutation

        if self.transaction is None:

            @firestore.transactional
            def apply(transaction):
                repo = FirestoreActionItems(self.space_id, firestore_client=self.client, transaction=transaction)
                repo._effects = []
                result = repo._mutation(
                    getattr(repo, method.__name__), operation, payload, mutation_id, *args, **kwargs
                )
                return result, repo._effects

            with self._fence():
                result, effects = run_with_transaction_contention_retry(
                    self.client.transaction, apply, operation_name='action_item_port_mutation'
                )
            for effect in effects:
                effect()
            return result
        owner = self.client.collection('users').document(self.space_id)
        digest = port_mutation_digest('action_items', operation, payload)
        prior = read_port_mutation(owner, self.transaction, mutation_id, digest)
        if prior is not None:
            return prior['result']
        result = method(*args, **kwargs)
        self._save_receipt(owner, mutation_id, digest, result)
        return result

    def create(
        self,
        draft: ActionItemDraft,
        *,
        idempotency_key: str | None = None,
        document_id: str | None = None,
        reuse_finished: bool = True,
        mutation_id: str | None = None,
    ) -> str:
        if mutation_id is not None:
            return self._mutation(
                self.create_document,
                'create',
                [draft.data, idempotency_key, document_id, reuse_finished],
                mutation_id,
                draft.data,
                idempotency_key,
                document_id=document_id,
                reuse_finished=reuse_finished,
            )
        return self.create_document(draft.data, idempotency_key, document_id=document_id, reuse_finished=reuse_finished)

    def create_batch(self, drafts: List[ActionItemDraft], *, document_ids: List[str | None] | None = None) -> List[str]:
        return self.create_documents([draft.data for draft in drafts], document_ids=document_ids)

    def update(
        self,
        action_item_id: str,
        patch: dict[str, Any],
        *,
        expected_chat_state: dict[str, Any] | None = None,
        expected_revision: int | None = None,
        mutation_id: str | None = None,
    ) -> bool:
        from database.folders import check_port_revision, port_mutation_digest, read_port_mutation

        if self.transaction is None:

            @firestore.transactional
            def apply(transaction):
                repo = FirestoreActionItems(self.space_id, firestore_client=self.client, transaction=transaction)
                repo._effects = []
                result = repo.update(
                    action_item_id,
                    patch,
                    expected_chat_state=expected_chat_state,
                    expected_revision=expected_revision,
                    mutation_id=mutation_id,
                )
                return result, repo._effects

            with self._fence():
                changed, effects = run_with_transaction_contention_retry(
                    self.client.transaction, apply, operation_name='action_item_port_cas'
                )
            for effect in effects:
                effect()
            return changed
        owner = self.client.collection('users').document(self.space_id)
        digest = port_mutation_digest('action_items', 'update', [action_item_id, patch, expected_revision])
        prior = read_port_mutation(owner, self.transaction, mutation_id, digest)
        ref = owner.collection(action_items_collection).document(action_item_id)
        snapshot = ref.get(transaction=self.transaction)
        if prior is not None:
            return prior['result']
        if not snapshot.exists:
            return False
        current = typed_doc(snapshot)
        check_port_revision(self.space_id, 'action_items', action_item_id, current, expected_revision)
        payload = _prepare_action_item_for_write(patch, partial=True)
        if 'goal_id' in payload or 'workstream_id' in payload:
            self.validate_task_relationship(
                TaskRelationshipRule(
                    goal_id=payload.get('goal_id', current.get('goal_id')),
                    workstream_id=payload.get('workstream_id', current.get('workstream_id')),
                    allow_ended_goal=(
                        payload.get('goal_id', current.get('goal_id')),
                        payload.get('workstream_id', current.get('workstream_id')),
                    )
                    == (current.get('goal_id'), current.get('workstream_id')),
                )
            )
        if payload.get('exported') is True:
            payload['sync_requested'] = False
        if payload.get('completed') is True and current.get('completed') is True:
            payload['completed_at'] = current.get('completed_at')
        if expected_chat_state is not None:
            prior_chat = {key: current[key] for key in chat_edits.FIELDS['task'] if key in current}
            if chat_edits.encode(prior_chat) != expected_chat_state['before']:
                raise PermissionError('Edit target changed before write')
            expected_chat_state['after'] = chat_edits.encode({**prior_chat, **payload})
        elif _unchanged_action_item_patch(current, payload):
            self._save_receipt(owner, mutation_id, digest, True)
            return True
        payload.update(
            updated_at=datetime.now(timezone.utc),
            revision=firestore.Increment((1 if 'revision' in current else 2) if expected_revision is not None else 2),
        )
        self._transaction_write(self.transaction, 'update', ref, payload)
        self._save_receipt(owner, mutation_id, digest, True)
        self._post_commit(lambda: bump_action_items_list_version(self.space_id))
        self._post_commit(
            lambda: mirror_completion_to_conversation(
                self.space_id, action_item_id, payload.get('completed'), {**current, 'id': action_item_id}
            )
        )
        if payload.get('completed') is True:
            self._post_commit(lambda: _record_followup_completion(self.space_id, action_item_id))
        return True

    def delete(self, action_item_id: str) -> bool:
        return self.delete_document(action_item_id)

    def delete_batch(self, ids: List[str]) -> List[str]:
        return self.delete_documents(ids)

    def retire_for_conversation(
        self, conversation_id: str, *, active_ids: List[str], replacements: dict[str, str] | None = None
    ) -> int:
        return self.retire_conversation_documents(conversation_id, active_ids=active_ids, replacements=replacements)

    def get(self, action_item_id: str) -> ActionItemEntity | None:
        snapshot = self._read(
            self.client.collection('users')
            .document(self.space_id)
            .collection(action_items_collection)
            .document(action_item_id)
        )
        if not snapshot.exists:
            return None
        data = prepare_action_item_for_read({**typed_doc(snapshot), 'id': snapshot.id})
        return ActionItemEntity.model_construct(**deepcopy(data))

    def get_by_ids(self, ids: List[str]) -> List[ActionItemEntity]:
        return [row for row in (self.get(entity_id) for entity_id in ids) if row is not None]

    def iter_all(self) -> Iterator[ActionItemEntity]:
        for data in iter_all_action_items(self.space_id, firestore_client=self.client):
            yield ActionItemEntity.model_construct(**deepcopy(data))

    def list(
        self,
        *,
        conversation_id: str | None = None,
        completed: bool | None = None,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
        due_start_date: datetime | None = None,
        due_end_date: datetime | None = None,
        limit: int | None = None,
        cursor: str | None = None,
    ) -> Page[ActionItemEntity]:
        if limit is not None and limit <= 0:
            raise ValueError('limit must be positive')
        # Portable keyset view; serving callers retain the bounded, budgeted
        # get_action_items reader and its exact query inventory.
        rows = [
            row
            for row in self.iter_all()
            if (conversation_id is None or row.conversation_id == conversation_id)
            and (completed is None or bool(row.completed) == completed)
        ]

        def in_range(row, field, lower, upper):
            value = _coerce_item_datetime(getattr(row, field), None)
            return (lower is None or (value is not None and value >= lower)) and (
                upper is None or (value is not None and value <= upper)
            )

        for field, lower, upper in [('created_at', start_date, end_date), ('due_at', due_start_date, due_end_date)]:
            rows = [row for row in rows if in_range(row, field, lower, upper)]

        def key(row):
            sort = _action_item_list_sort_key(row.model_dump())
            return (sort[0], sort[1], sort[2].timestamp(), sort[3], row.id)

        rows.sort(key=key)
        if cursor is not None:
            prior = json.loads(base64.urlsafe_b64decode(cursor))
            rows = [row for row in rows if list(key(row)) > prior]
        items = rows if limit is None else rows[:limit]
        next_cursor = (
            base64.urlsafe_b64encode(json.dumps(list(key(items[-1]))).encode()).decode()
            if items and len(items) < len(rows)
            else None
        )
        return Page(items, next_cursor)

    def find_active_by_description(self, description: str) -> ActionItemEntity | None:
        target = _normalize_description(description)
        if not target:
            return None
        return next(
            (row for row in self.list(completed=False).items if _normalize_description(row.description) == target), None
        )

    def list_ids(self, *, completed: bool | None = None) -> List[str]:
        if completed is None:
            return get_action_item_ids(self.space_id, firestore_client=self.client)
        return [row.id for row in self.list(completed=completed).items]

    def purge(self, space_id: str) -> int:
        if space_id != self.space_id:
            raise ValueError('purge must belong to this space')
        owner = self.client.collection('users').document(space_id)
        refs = list(owner.collection(action_items_collection).stream())
        self.delete_documents([row.id for row in refs])
        count = len(refs)
        for receipt in owner.collection('port_mutations').stream():
            if (receipt.to_dict() or {}).get('entity') == 'action_items':
                receipt.reference.delete()
                count += 1
        control = owner.collection(TASK_INTELLIGENCE_CONTROL_COLLECTION).document(TASK_INTELLIGENCE_CONTROL_DOCUMENT)
        if control.get().exists:
            control.delete()
            count += 1
        return count

    def _save_receipt(self, owner, mutation_id, digest, result):
        if mutation_id is not None:
            self.transaction.set(
                owner.collection('port_mutations').document(mutation_id),
                {'result_digest': digest, 'entity': 'action_items', 'entity_id': str(result), 'result': result},
            )

    def stage_write(self, operation: str, action_item_id: str, payload: dict[str, Any] | None = None) -> None:
        """Stage an already-read, validated task in an externally owned transaction.

        Candidates/refresh/workstream coordinators own all reads before writes;
        performing another control read here would violate SDK ordering.
        """
        if self.transaction is None:
            raise ValueError('stage_write requires an externally owned transaction')
        if operation not in ('create', 'set', 'update', 'delete'):
            raise ValueError('invalid task write operation')
        ref = (
            self.client.collection('users')
            .document(self.space_id)
            .collection(action_items_collection)
            .document(action_item_id)
        )
        if operation == 'delete':
            self._transaction_write(self.transaction, operation, ref)
            self._post_commit(lambda: _purge_proactivity_source(self.space_id, action_item_id))
            return
        self._transaction_write(
            self.transaction,
            operation,
            ref,
            _prepare_action_item_for_write(payload or {}, partial=operation == 'update'),
        )

    def read_snapshot(self, action_item_id: str):
        return self._read(
            self.client.collection('users')
            .document(self.space_id)
            .collection(action_items_collection)
            .document(action_item_id)
        )

    def sync_page(
        self, *, updated_since: datetime | None = None, limit: int = 100, cursor: str | None = None
    ) -> Page[ActionItemEntity]:
        if limit <= 0:
            raise ValueError('limit must be positive')
        # Portable view of the serving sync query. Keep the raw SDK timestamp in
        # the cursor: normalizing it to datetime/float loses nanosecond key edges.
        collection = self.client.collection('users').document(self.space_id).collection(action_items_collection)
        query = (
            collection.where(filter=FieldFilter('updated_at', '>=', updated_since))
            if updated_since is not None
            else collection
        )
        query = query.order_by('updated_at').order_by('__name__')
        if cursor is not None:
            timestamp, entity_id = json.loads(base64.urlsafe_b64decode(cursor))
            query = query.start_after(
                {
                    'updated_at': DatetimeWithNanoseconds.from_rfc3339(timestamp),
                    '__name__': collection.document(entity_id),
                }
            )
        docs = list(query.limit(limit + 1).stream())
        items = [
            ActionItemEntity.model_construct(**deepcopy(prepare_action_item_for_read({**typed_doc(doc), 'id': doc.id})))
            for doc in docs[:limit]
        ]
        next_cursor = None
        if items and len(docs) > limit:
            raw = typed_doc(docs[limit - 1])['updated_at']
            timestamp = raw.rfc3339() if isinstance(raw, DatetimeWithNanoseconds) else raw.isoformat()
            next_cursor = base64.urlsafe_b64encode(json.dumps([timestamp, docs[limit - 1].id]).encode()).decode()
        return Page(items, next_cursor)
