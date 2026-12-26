"""Memory routing seam — surfaces route reads/writes/search through MemoryService (WS-L)."""

from contextvars import ContextVar

import hashlib
import json
import logging
import os
import re
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from functools import wraps
from typing import (
    Any,
    Callable,
    Collection,
    Dict,
    Generator,
    Iterator,
    List,
    Literal,
    NoReturn,
    Optional,
    Set,
    Tuple,
    cast,
)
from uuid import UUID

from models.pre_pairing_quarantine import QUARANTINE_FIELD, QUARANTINE_REASON, is_pre_pairing_quarantined

from fastapi import HTTPException
from google.cloud.firestore_v1 import FieldFilter, transactional
from pydantic import ValidationError

import database.memories as memories_db
from database import memory_source_index, rpc_deadline
from database.conversation_markers import ConversationMarkersUnavailable, has_markers
from database.conversation_sources import memory_conversation_ids, visible_records
from database.pinecone_query_metrics import HISTORICAL_KEYWORD_SEARCHES
import database.vector_db as vector_db
from utils.mcp_memory_reads import collect_filtered_mcp_memories
from utils.memory.index_window import (
    MemoryIndexWindowLimit,
    position_cursor,
    validate_window_cursors,
    window_sort_key,
    peek_index_window,
)
from config import firestore_read_levers
from database._client import db as default_db_client
from database.conversation_effect_fence import (
    ConversationEffectFenced,
    ConversationEffectSource,
    require_active_account,
)
from database.memory_collections import MemoryCollections
from database.released_memory_projection import projected_stream_list
from database.memory_apply_store import EvidenceIdentityConflict, privacy_deletion_receipt_id
from database.memory_ledger import purge_source_replacement_receipts_for_memories
from database.legal_holds import (
    DestructiveGateTakeover,
    assert_account_deletion_permitted,
    assert_destructive_gate_still_ours,
    assert_no_destructive_operation_transaction,
    current_destructive_operation_token,
    DestructiveOperationInProgress,
    LegalHoldAuthorityUnavailable,
    destructive_operation_gate,
)
from database.review_queue import purge_stale_review_conflicts_for_memories
from database.vector_db import delete_memory_vector
from models.memories import MemoryDB
from models.knowledge_ledger_search import (
    LedgerSearchSurface as LedgerSearchSurface,
    is_ledger_row_admissible as is_ledger_row_admissible,
    ledger_row_is_rejected,
)
from models.product_memory import (
    MemoryAccessPolicy,
    MemoryConsumer,
    MemoryItem,
    MemoryItemStatus,
    MemoryKind,
    MemorySubjectScope,
    LedgerWriteReason,
    MemoryTier,
    ProcessingState,
    RESTRICTED_SENSITIVITY_LABELS,
    SourceState,
)
from utils.executors import cleanup_executor, submit_with_context
from utils.log_sanitizer import sanitize, sanitize_validation_error
from utils.other.account_gate_http import account_gate_busy_http_exception
from utils.other.list_budget import (
    ListReadBudget,
    ListReadBudgetExhausted,
    budgeted_document_get,
    budgeted_get_all,
    budgeted_stream_list,
    LIST_READ_MIN_RPC_SECONDS,
    canonical_scan_window_size,
    indexed_list_reads_enabled,
)
from utils.other.portability_read import check_portability_read
from utils.memory.canonical_visibility_filter import batch_canonical_expiry_observations
from utils.memory.canonical_memory_adapter import (
    CanonicalBatchMutationLimitError,
    CanonicalMemoryNotFoundError,
    CanonicalScanCursor,
    CanonicalVisibilityRetryError,
    CanonicalVisibilityTimeout,
    visibility_mutation_budget,
    visibility_write_deadline,
    canonical_memory_lineage_ids,
    delete_default_canonical_memories,
    delete_all_canonical_memories,
    delete_canonical_memory,
    delete_canonical_memories_batch,
    invalidate_kg_for_memory_retraction,
    memory_item_to_memorydb,
    purge_canonical_memory_projections,
    defer_conversation_privacy_finalization,
    read_canonical_memory_item,
    read_canonical_memories,
    read_canonical_scan_page,
    refine_canonical_memory,
    replace_conversation_sourced_memories,
    retract_conversation_sourced_memories,
    apply_canonical_user_mutation,
    search_canonical_memories,
    search_result_to_memorydb,
    update_canonical_memory_content,
    update_canonical_memory_visibility,
    update_canonical_memory_product_fields,
    update_canonical_memory_review,
    write_canonical_external_memory,
)
from utils.memory.product_memory_read_service import (
    iter_authoritative_product_memory_items,
    iter_authoritative_product_memory_items_newest_first,
)
from utils.memory.knowledge_ledger import (
    LEDGER_SCHEMA_VERSION,
    LedgerProvenance,
    amend_user_fact as amend_fact,
    evidence_id_for_ledger_provenance,
    reopen_standalone_fact,
)
from utils.memory.legacy_backfill import legacy_backfill_memory_id
from utils.memory.ledger_history_policy import is_ledger_history_item
from utils.memory.category_reads import read_category_window
from utils.memory.compatibility_reads import CompatibilityReadState, memory_sort_key, next_historical_scan_limit
from utils.memory.read_resilience import (
    MemoryBackingStoreStream,
    MemoryBackingStoreUnavailable,
    memory_store_read,
    resilient_memory_read,
)
from utils.memory.rejected_memory_feedback import clear_rejected_memory_feedback_cache
from utils.memory_search_coverage import mark_search_incomplete
from utils.memory.required_promotion import required_processing_payload
from utils.memory.required_intake import capture_budget as required_intake_capture_budget
from config.memory_rollout import MemoryRolloutMode, rollout_mode_env_value
from utils.client_device import DeviceScopeRequest
from utils.memory.device_scope_filter import memory_matches_device
from utils.memory.memory_system import MemorySystem
from utils.memory.memory_api_contract import MemoryApiExposure, memory_api_payload, memory_provenance_timestamps
from utils.memory.universal_list_cursor import (
    StreamKeyset,
    UniversalListCursorError,
    UniversalListCursorState,
    cursor_secret,
    decode_universal_list_cursor,
    encode_universal_list_cursor,
)
from utils.metrics import (
    MEMORY_HISTORICAL_MATERIALIZATION_TOTAL,
    MEMORY_HISTORICAL_SUPPRESSION_TOTAL,
    MEMORY_UNIVERSAL_READ_ORIGIN_TOTAL,
)
from utils.observability.fallback import record_fallback
from utils.observability.reasons import FallbackReason, HistoricalKeywordSearchOutcome, ReasonFamily, reason_label

logger = logging.getLogger(__name__)


MemoryPayload = Dict[str, Any]
McpSearchPayload = Dict[str, Any]

MAX_LEDGER_HISTORY_PROVIDER_WINDOW = 500
MAX_LEDGER_REVERT_CHAIN_LENGTH = 64
_LEDGER_QUERY_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9']{1,63}")


# REST dispatches through the same registry as MCP tools. Keep its deadline
# out of tool arguments and out of canonical read admission/retries.
mcp_keyword_budget: ContextVar[Optional[ListReadBudget]] = ContextVar("mcp_keyword_budget", default=None)

_EXPLICIT_DELETION_ACTIVE: ContextVar[bool] = ContextVar("memory_service_explicit_deletion", default=False)


def _revalidate_explicit_deletion(uid: str, *, db_client: Any) -> None:
    if _EXPLICIT_DELETION_ACTIVE.get():
        assert_destructive_gate_still_ours(uid, "explicit_memory_deletion", firestore_client=db_client)


def _revalidate_detach(uid: str, *, db_client: Any) -> None:
    """Refuse the next erase step once the gate is lost or a legal hold has landed."""
    _revalidate_explicit_deletion(uid, db_client=db_client)
    assert_account_deletion_permitted(uid, firestore_client=db_client)


def _legal_hold_gated_deletion(method: Callable[..., Any]) -> Callable[..., Any]:
    """Hold one server-owned deletion gate across legacy and canonical layers."""

    @wraps(method)
    def wrapped(self: Any, uid: str, *args: Any, **kwargs: Any) -> Any:
        # Sync-bridge donor retraction is bounded per-conversation cleanup of
        # derived data for a row the assignment transaction already tombstoned.
        # It must not take the exclusive account gate reserved for genuinely
        # destructive work; callers pass claim_destructive_gate=False.
        try:
            if not kwargs.get("claim_destructive_gate", True):
                return method(self, uid, *args, **kwargs)
            with destructive_operation_gate(
                uid,
                kind="explicit_memory_deletion",
                firestore_client=self.db_client,
            ):
                reset = _EXPLICIT_DELETION_ACTIVE.set(True)
                try:
                    return method(self, uid, *args, **kwargs)
                finally:
                    _EXPLICIT_DELETION_ACTIVE.reset(reset)
        except (DestructiveGateTakeover, DestructiveOperationInProgress, LegalHoldAuthorityUnavailable) as exc:
            raise account_gate_busy_http_exception() from exc

    return wrapped


def _returned_lineage_ids(result: object, fallback: List[str]) -> List[str]:
    """Normalize the internal canonical deletion receipt for legacy test seams."""

    if isinstance(result, list):
        ids = [memory_id for memory_id in result if isinstance(memory_id, str) and memory_id]
        if ids:
            return list(dict.fromkeys(ids))
    return list(dict.fromkeys(fallback))


def _purge_required_canonical_projections(
    uid: str,
    memory_ids: List[str],
    *,
    db_client: Any,
    reason: str,
    preserve_source_replacement_receipts: bool = False,
) -> None:
    """Map provider failures to the released fail-closed deletion contract."""

    try:
        purge_canonical_memory_projections(
            uid,
            memory_ids,
            db_client=db_client,
            reason=reason,
            include_review_queue=False,
            revalidate_gate=_EXPLICIT_DELETION_ACTIVE.get(),
            preserve_source_replacement_receipts=preserve_source_replacement_receipts,
        )
    except (DestructiveGateTakeover, DestructiveOperationInProgress, LegalHoldAuthorityUnavailable) as exc:
        raise account_gate_busy_http_exception() from exc
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail="Canonical memory projection privacy cleanup unavailable",
        ) from exc


def _delete_historical_privacy_overrides(uid: str, memory_ids: List[str], *, db_client: Any) -> None:
    """Remove content-derived override paths after physical legacy cleanup."""

    client = db_client if db_client is not None else default_db_client
    collections = MemoryCollections(uid=uid)
    for memory_id in dict.fromkeys(memory_id for memory_id in memory_ids if memory_id):
        _revalidate_explicit_deletion(uid, db_client=client)
        client.document(f"{collections.memory_historical_overrides}/{memory_id}").delete()


class DeviceScopeNotSupportedError(ValueError):
    """device_scope filtering is only supported on the canonical memory backend."""


@dataclass(frozen=True)
class ExternalMemoryWriteContext:
    """Released compatibility context for universal external memory mutations."""

    memory_system: MemorySystem
    legacy_write_allowed: bool = True
    legacy_write_status_code: int = 200
    legacy_write_detail: Any = None


@dataclass(frozen=True)
class UniversalMemoryListPage:
    """A mixed page; budget-truncated pages have no cursor because consumed
    scan positions cannot all be proven."""

    memories: List[MemoryDB]
    next_cursor: Optional[str]
    truncated: bool = False


def _checkable_memory_prefix(page: List[MemoryDB], budget: Optional[ListReadBudget]) -> List[MemoryDB]:
    """Bound source checks after merging and hydrating both memory stores."""
    if budget is None:
        return page
    available = budget.remaining_documents if budget.exhaustion_reason is None else 0
    if budget.available_scan_rows is not None:
        available = min(available, budget.available_scan_rows)
    ids: Set[str] = set()
    for index, memory in enumerate(page):
        ids.update(key for key in memory_conversation_ids(memory) if isinstance(key, str) and key)
        # deleted_ids can also probe before point reads when documents remain.
        probe = len(ids) >= 10 and budget.remaining_documents > len(ids)
        if len(ids) + int(probe) > available:
            budget.mark_partial()
            return page[:index]
    return page


def resolve_external_memory_write_context(
    uid: str,
    *,
    db_client: Any,
    memory_system: MemorySystem,
    consumer: str,
    operation: str,
) -> ExternalMemoryWriteContext:
    del uid, db_client, memory_system, consumer, operation
    return ExternalMemoryWriteContext(memory_system=MemorySystem.CANONICAL, legacy_write_allowed=False)


def raise_if_legacy_write_blocked(context: ExternalMemoryWriteContext) -> None:
    del context


def _truncate_locked_preview_text(content: str) -> str:
    if len(content) > 70:
        return content[:70] + "..."
    return content


def truncate_locked_memory_preview(memory: MemoryDB) -> MemoryDB:
    """Truncate locked-memory content to the legacy 70-char preview."""
    if not getattr(memory, 'is_locked', False) or not memory.content:
        return memory
    truncated = _truncate_locked_preview_text(memory.content)
    if truncated == memory.content:
        return memory
    return memory.model_copy(update={"content": truncated})


def _legacy_memorydb(value: MemoryDB | Dict[str, Any]) -> MemoryDB:
    """Normalize one legacy memory object so direct route serialization stays untiered."""
    if isinstance(value, MemoryDB):
        return value.model_copy(update={"memory_tier": None})
    payload = memory_api_payload(value, MemoryApiExposure.LEGACY)
    memory = MemoryDB.model_validate(payload)
    return memory.model_copy(update={"memory_tier": None})


def visibility_retry_http_exception(error: CanonicalVisibilityRetryError) -> HTTPException:
    return HTTPException(
        status_code=503 if isinstance(error, CanonicalVisibilityTimeout) else 409,
        detail="Memory visibility update temporarily unavailable",
        headers={"Retry-After": "1"},
    )


def fetch_memory_dict(uid: str, memory_id: str, *, db_client: Any) -> MemoryPayload:
    """Fetch through the universal repository, retaining the released dict shape."""
    return MemoryService(db_client=db_client).fetch(uid, memory_id).model_dump(mode="python")


def _reject_legacy_device_scope(
    device_scope_request: Optional[DeviceScopeRequest],
) -> None:
    scope = device_scope_request.device_scope if device_scope_request else "all"
    if scope and scope != "all":
        raise DeviceScopeNotSupportedError("device_scope filtering is unavailable for this request")


@dataclass(frozen=True)
class MemorySearchMatch:
    memory: MemoryDB
    score: float


@dataclass(frozen=True)
class LedgerHistoryPage:
    """Bounded canonical ledger history with an honest provider-window signal."""

    memories: Tuple[MemoryDB, ...]
    truncated: bool
    scanned_count: int
    # Raw provider keyset to resume after: the last row before the sentinel,
    # or the last returned row when ``limit`` stopped the page inside the
    # window.  The router signs this value into its continuation token; it is
    # deliberately separate from the filtered row offset so rejected/non-history
    # rows cannot stall paging.
    next_start_after: Optional[Tuple[datetime, str]] = None


@dataclass(frozen=True)
class LedgerHistorySearchPage:
    """Historical query results plus whether the canonical provider window ended."""

    matches: Tuple[MemorySearchMatch, ...]
    truncated: bool
    scanned_count: int
    next_offset: Optional[int] = None


@dataclass(frozen=True)
class LedgerRevertIdentity:
    """Canonical fact identity that every row in a revert chain must share."""

    kind: MemoryKind
    slot: Optional[str]
    subject_scope: Optional[MemorySubjectScope]
    subject_entity_id: Optional[str]


def _validate_memory_list(memories: List[MemoryPayload]) -> List[MemoryDB]:
    valid_memories: List[MemoryDB] = []
    for memory in memories:
        memory = memory_api_payload(memory, MemoryApiExposure.LEGACY)
        if memory.get("is_locked", False):
            content = memory.get("content", "")
            memory = dict(memory)
            memory["content"] = _truncate_locked_preview_text(content)
        try:
            valid_memories.append(_legacy_memorydb(memory))
        except ValidationError as exc:
            missing_fields = [err["loc"][0] for err in exc.errors() if err.get("loc")]
            logger.warning(
                "Skipping invalid memory doc %s: missing/invalid fields %s",
                memory.get("id", "unknown"),
                missing_fields,
            )
    return valid_memories


def _legacy_read_memories(uid: str, *, limit: int = 100, offset: int = 0) -> List[MemoryDB]:
    # Bound list reads; do not expand first page to 5000 (prod GET 504s).
    effective_limit = max(1, min(limit if limit else 100, 500))
    memories = memories_db.get_memories(uid, effective_limit, offset)
    return _validate_memory_list(memories)


def _memory_ids_and_scores(
    matches: List[MemoryPayload],
) -> tuple[List[str], Dict[str, float]]:
    memory_ids: List[str] = []
    scores_by_id: Dict[str, float] = {}
    for match in matches:
        memory_id = match.get("memory_id")
        if not isinstance(memory_id, str) or not memory_id:
            continue
        memory_ids.append(memory_id)
        scores_by_id[memory_id] = float(match.get("score") or 0)
    return memory_ids, scores_by_id


def _legacy_search_memories(uid: str, query: str, *, limit: int = 5) -> List[MemorySearchMatch]:
    capped_limit = max(1, min(limit, 20))
    matches = vector_db.find_similar_memories(uid, query, threshold=0.0, limit=capped_limit)
    if not matches:
        return []

    memory_ids, scores_by_id = _memory_ids_and_scores(matches)
    if not memory_ids:
        return []

    memories_data = memory_store_read(memories_db.get_memories_by_ids, uid, memory_ids)
    memories_data = [
        memory_api_payload(memory, MemoryApiExposure.LEGACY)
        for memory in memories_data
        if not memory.get("is_locked", False)
    ]

    results: List[MemorySearchMatch] = []
    for memory_data in memories_data:
        memory_id = memory_data.get("id")
        if not isinstance(memory_id, str):
            continue
        try:
            memory_obj = _legacy_memorydb(memory_data)
        except ValidationError:
            continue
        results.append(MemorySearchMatch(memory=memory_obj, score=scores_by_id.get(memory_id, 0.0)))
    return results


class LegacyMemoryBackend:
    def read(
        self,
        uid: str,
        *,
        limit: int = 100,
        offset: int = 0,
        device_scope_request: Optional[DeviceScopeRequest] = None,
        include_pending_processing: bool = False,
        include_archive: bool = False,
        now: Optional[datetime] = None,
    ) -> List[MemoryDB]:
        _reject_legacy_device_scope(device_scope_request)
        del include_pending_processing, include_archive, now
        return _legacy_read_memories(uid, limit=limit, offset=offset)

    def search(
        self,
        uid: str,
        query: str,
        *,
        limit: int = 5,
        device_scope_request: Optional[DeviceScopeRequest] = None,
    ) -> List[MemorySearchMatch]:
        _reject_legacy_device_scope(device_scope_request)
        return _legacy_search_memories(uid, query, limit=limit)

    def write(self, uid: str, data: Dict[str, Any]) -> str:
        del uid, data
        raise RuntimeError("historical memory adapter is read-only; use canonical apply")

    def review(self, uid: str, memory_id: str, value: bool) -> None:
        del uid, memory_id, value
        raise RuntimeError("historical memory adapter is read-only; use canonical apply")

    def update_product_fields(
        self,
        uid: str,
        memory_id: str,
        *,
        tags: Optional[List[str]] = None,
        category: Optional[str] = None,
        is_baseline: Optional[bool] = None,
        is_read: Optional[bool] = None,
        is_dismissed: Optional[bool] = None,
    ) -> MemoryDB:
        del uid, memory_id, tags, category, is_baseline, is_read, is_dismissed
        raise RuntimeError("historical memory adapter is read-only; use canonical apply")

    def write_batch(self, uid: str, items: List[Dict[str, Any]]) -> List[str]:
        del uid, items
        raise RuntimeError("historical memory adapter is read-only; use canonical apply")

    def update_content(self, uid: str, memory_id: str, content: str) -> MemoryDB:
        del uid, memory_id, content
        raise RuntimeError("historical memory adapter is read-only; use canonical apply")

    def update_visibility(self, uid: str, memory_id: str, visibility: str) -> None:
        del uid, memory_id, visibility
        raise RuntimeError("historical memory adapter is read-only; use canonical apply")

    def delete(self, uid: str, memory_id: str) -> None:
        del uid, memory_id
        raise RuntimeError("historical memory adapter is read-only; use canonical apply")

    def delete_all(self, uid: str) -> None:
        del uid
        raise RuntimeError("historical memory adapter is read-only; use canonical apply")

    def delete_default(self, uid: str) -> None:
        del uid
        raise RuntimeError("historical memory adapter is read-only; use canonical apply")


class CanonicalMemoryBackend:
    def __init__(self, *, db_client: Any = None):
        self._db_client = db_client

    def read(
        self,
        uid: str,
        *,
        limit: int = 100,
        offset: int = 0,
        device_scope_request: Optional[DeviceScopeRequest] = None,
        include_pending_processing: bool = False,
        include_archive: bool = False,
        now: Optional[datetime] = None,
        budget: Optional[ListReadBudget] = None,
        view: str = 'released',
        as_of: Optional[datetime] = None,
    ) -> List[MemoryDB]:
        # Offset and other list reads walk the same indexed keyset as the first
        # page. They must not stream ``users/{uid}/memory_items`` through
        # ``fetch_authoritative_product_memory_items``.
        return self._read_keyset_window(
            uid,
            limit=limit,
            offset=offset,
            device_scope_request=device_scope_request,
            include_pending_processing=include_pending_processing,
            include_archive=include_archive,
            now=now,
            budget=budget,
            as_of=as_of,
        )

    def read_authoritative(
        self,
        uid: str,
        *,
        limit: int = 100,
        offset: int = 0,
        device_scope_request: Optional[DeviceScopeRequest] = None,
        include_pending_processing: bool = False,
        include_archive: bool = False,
        now: Optional[datetime] = None,
        budget: Optional[ListReadBudget] = None,
        view: str = 'released',
        as_of: Optional[datetime] = None,
    ) -> List[MemoryDB]:
        """Full-collection canonical read kept for the released search seam.

        List reads use :meth:`read`. Chat and product search still call this
        so a text query is not silently cut to a keyset prefix.
        """
        read_kwargs: Dict[str, Any] = {
            "limit": limit,
            "offset": offset,
            "db_client": self._db_client,
            "device_scope_request": device_scope_request,
            "include_pending_processing": include_pending_processing,
            "include_archive": include_archive,
            "now": now,
            "budget": budget,
        }
        if as_of is not None:
            read_kwargs["as_of"] = as_of
        return [truncate_locked_memory_preview(memory) for memory in read_canonical_memories(uid, **read_kwargs)]

    def _read_keyset_window(
        self,
        uid: str,
        *,
        limit: int,
        offset: int,
        device_scope_request: Optional[DeviceScopeRequest],
        include_pending_processing: bool,
        include_archive: bool,
        now: Optional[datetime],
        budget: Optional[ListReadBudget],
        as_of: Optional[datetime],
    ) -> List[MemoryDB]:
        """Fill one offset window from bounded canonical keyset pages.

        Stops when the window is full, the collection is exhausted, the request
        budget dies, or the raw-row cap is hit. A short stop marks the request
        budget truncated so the route can set ``X-Omi-List-Truncated``.
        """
        bounded_limit = max(1, int(limit or 100))
        bounded_offset = max(0, int(offset or 0))
        needed = bounded_offset + bounded_limit
        raw_cap = max(needed, MEMORY_LIST_SCAN_ROW_BUDGET)
        if raw_cap > HistoricalMemoryAdapter.MAX_COMPATIBILITY_WINDOW:
            raw_cap = HistoricalMemoryAdapter.MAX_COMPATIBILITY_WINDOW
        collected: List[MemoryDB] = []
        start_after: Optional[CanonicalScanCursor] = None
        scanned = 0
        stopped_early = False
        with batch_canonical_expiry_observations():
            while len(collected) < needed and scanned < raw_cap:
                scan_kwargs: Dict[str, Any] = {
                    "limit": canonical_scan_window_size(
                        min(needed - len(collected), raw_cap - scanned),
                        MEMORY_LIST_SCAN_CHUNK_SIZE,
                        indexed=indexed_list_reads_enabled(),
                        filtered=scanned > len(collected),
                    ),
                    "start_after": start_after,
                    "db_client": self._db_client,
                    "device_scope_request": device_scope_request,
                    "include_pending_processing": include_pending_processing,
                    "include_archive": include_archive,
                    "now": now,
                    "budget": budget,
                }
                if as_of is not None:
                    scan_kwargs["as_of"] = as_of
                try:
                    slots, exhausted = memory_store_read(read_canonical_scan_page, uid, **scan_kwargs)
                except ListReadBudgetExhausted:
                    stopped_early = True
                    break
                except Exception as exc:
                    # A later chunk failed after this window already accepted
                    # rows. Keep that prefix and tell the route it is partial.
                    # An empty walk still raises so the caller cannot turn a
                    # total canonical outage into a successful empty page.
                    if not collected:
                        raise
                    logger.warning(
                        "canonical keyset window stopped after a walked prefix: %s: %s",
                        type(exc).__name__,
                        exc,
                    )
                    stopped_early = True
                    break
                if not slots:
                    break
                scanned += len(slots)
                previous = start_after
                for memory, cursor in slots:
                    start_after = cursor
                    if memory is None:
                        continue
                    collected.append(memory)
                    if len(collected) >= needed:
                        break
                if exhausted or start_after == previous:
                    break
            if scanned >= raw_cap and len(collected) < needed:
                stopped_early = True
        if stopped_early and budget is not None and not budget.truncated:
            budget.mark_exhausted('documents')
        page = collected[bounded_offset : bounded_offset + bounded_limit]
        return [truncate_locked_memory_preview(memory) for memory in page]

    def search(
        self,
        uid: str,
        query: str,
        *,
        limit: int = 5,
        device_scope_request: Optional[DeviceScopeRequest] = None,
        item_filter: Optional[Callable[[MemoryItem], bool]] = None,
        ledger_kinds: Optional[Collection[str]] = None,
        view: str = 'released',
        as_of: Optional[datetime] = None,
        vector_only: bool = False,
        budget: Optional[ListReadBudget] = None,
        owner_summary: bool = False,
        similarity_ranked: bool = False,
    ) -> List[MemorySearchMatch]:
        search_kwargs: Dict[str, Any] = {
            "limit": limit,
            "db_client": self._db_client,
            "device_scope_request": device_scope_request,
            "item_filter": item_filter,
        }
        if owner_summary:
            search_kwargs["owner_summary"] = True
        if similarity_ranked:
            search_kwargs["similarity_ranked"] = True
        if vector_only:
            search_kwargs.update(vector_only=True, budget=budget)
        if ledger_kinds is not None:
            search_kwargs["ledger_kinds"] = ledger_kinds
        if as_of is not None:
            search_kwargs["as_of"] = as_of
        # Empty ledger queries return without provider IO and are not probe
        # evidence. All other canonical searches perform a backing read.
        search = memory_store_read if (query or '').strip() or ledger_kinds is None else lambda fn, *a, **k: fn(*a, **k)
        items = search(
            search_canonical_memories,
            uid,
            query,
            **search_kwargs,
        )
        results: List[MemorySearchMatch] = []
        for rank, item in enumerate(items):
            if not item.get("memory_id"):
                continue
            memory_obj = search_result_to_memorydb(uid, item, **({'owner_summary': True} if owner_summary else {}))
            if memory_obj.is_locked or memory_obj.user_review is False or memory_obj.invalid_at is not None:
                continue
            # A similarity-ranked hit scores on the historical cosine scale, not the rank placeholder.
            raw_score = item.get("vector_score", item.get("score") or item.get("relevance_score"))
            try:
                score = float(raw_score) if raw_score is not None else 1.0 - rank * 0.0001
            except (TypeError, ValueError):
                score = 1.0 - rank * 0.0001
            results.append(MemorySearchMatch(memory=memory_obj, score=score))
        return results

    def write(self, uid: str, data: Dict[str, Any]) -> str:
        return write_canonical_external_memory(uid, data, db_client=self._db_client)

    def review(self, uid: str, memory_id: str, value: bool) -> None:
        update_canonical_memory_review(uid, memory_id, value, db_client=self._db_client)

    def update_product_fields(
        self,
        uid: str,
        memory_id: str,
        *,
        tags: Optional[List[str]] = None,
        category: Optional[str] = None,
        is_baseline: Optional[bool] = None,
        is_read: Optional[bool] = None,
        is_dismissed: Optional[bool] = None,
    ) -> MemoryDB:
        item = update_canonical_memory_product_fields(
            uid,
            memory_id,
            tags=tags,
            category=category,
            is_baseline=is_baseline,
            is_read=is_read,
            is_dismissed=is_dismissed,
            db_client=self._db_client,
        )
        return memory_item_to_memorydb(item)

    def write_batch(self, uid: str, items: List[Dict[str, Any]]) -> List[str]:
        with required_intake_capture_budget():
            return [self.write(uid, item) for item in items]

    def update_content(self, uid: str, memory_id: str, content: str) -> MemoryDB:
        item = update_canonical_memory_content(uid, memory_id, content, db_client=self._db_client)
        return memory_item_to_memorydb(item)

    def update_visibility(self, uid: str, memory_id: str, visibility: str) -> None:
        update_canonical_memory_visibility(uid, memory_id, visibility, db_client=self._db_client)

    def delete(self, uid: str, memory_id: str) -> List[str]:
        return delete_canonical_memory(uid, memory_id, db_client=self._db_client)

    def delete_batch(self, uid: str, memory_ids: List[str]) -> List[str]:
        """Atomically tombstone a bounded set of canonical identities."""
        return delete_canonical_memories_batch(uid, memory_ids, db_client=self._db_client)

    def delete_all(self, uid: str) -> None:
        delete_all_canonical_memories(uid, db_client=self._db_client)

    def delete_default(self, uid: str) -> None:
        delete_default_canonical_memories(uid, db_client=self._db_client)


@dataclass(frozen=True)
class MemoryLocator:
    """Origin-qualified physical location for a released public memory id."""

    uid: str
    origin: str
    physical_id: str


@dataclass(frozen=True)
class HistoricalMemoryRecord:
    """Read-only adaptation of one ``users/{uid}/memories`` document."""

    memory: MemoryDB
    locator: MemoryLocator
    lifecycle: str = "grandfathered_long_term"
    # False when the row is an index stub (id + sort timestamps only). Merge
    # and suppression use stubs; the mixed list hydrates only the emitted page.
    hydrated: bool = True


def _memory_word_matcher(query: str) -> Optional[Callable[[str], bool]]:
    words = {token.lower() for token in (query or "").replace(".", " ").replace(",", " ").split()}
    tokens = {word for word in words if len(word) > 2} or words
    return (lambda lower: any(token in lower for token in tokens)) if tokens else None


class HistoricalMemoryAdapter:
    """Bounded, protected, read-only reader for historical memory documents.

    This class deliberately has no create/update/delete methods.  Physical
    deletion is exposed only through ``cleanup`` and is called after a
    canonical mutation has committed.
    """

    MAX_PAGE_SIZE = 500
    MAX_COMPATIBILITY_WINDOW = 5000

    def __init__(self, *, db_client: Any = None):
        self._db_client = db_client

    def _firestore_kwargs(self) -> Dict[str, Any]:
        return {"firestore_client": self._db_client} if self._db_client is not None else {}

    @staticmethod
    def _timestamp(memory: MemoryDB) -> datetime:
        value = memory.updated_at or memory.created_at
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value

    @staticmethod
    def _historical_memory(
        raw: MemoryPayload,
        *,
        include_locked_content: bool = False,
        uid: Optional[str] = None,
    ) -> MemoryDB:
        # Missing visibility is a compatibility case.  Public is the released
        # legacy default and is therefore retained for old documents.
        payload = memory_api_payload(raw, MemoryApiExposure.LEGACY)
        payload.setdefault("visibility", "public")
        # Historical rows live under ``users/{uid}/memories/{id}`` and a legacy
        # cohort never stored the redundant ``uid`` field, which ``MemoryDB``
        # requires.  The owning path is the authority for it, so fall back to
        # it instead of dropping the row during Pydantic validation.
        if uid is not None:
            payload.setdefault("uid", uid)
        # A few early historical documents predate ``updated_at``.  Keep those
        # rows readable and let every sort surface use the same creation-time
        # fallback instead of dropping the row during Pydantic validation.
        if payload.get("updated_at") is None and payload.get("created_at") is not None:
            payload["updated_at"] = payload["created_at"]
        if not include_locked_content and payload.get("is_locked") and isinstance(payload.get("content"), str):
            payload["content"] = _truncate_locked_preview_text(payload["content"])
        memory = MemoryDB.model_validate(payload)
        # Historical rows are logically grandfathered Long-term records.  This
        # adapter classification is deliberately not a fabricated promotion
        # receipt; it only preserves the released lifecycle response shape.
        return memory.model_copy(update={"memory_tier": MemoryTier.long_term})

    @classmethod
    def _adapt(
        cls,
        uid: str,
        raw: MemoryPayload,
        *,
        include_locked_content: bool = False,
    ) -> Optional[HistoricalMemoryRecord]:
        memory_id = raw.get("id")
        if not isinstance(memory_id, str) or not memory_id.strip():
            return None
        if is_pre_pairing_quarantined(raw) or raw.get("hidden") is True or raw.get("suppressed") is True:
            return None
        try:
            memory = cls._historical_memory(raw, include_locked_content=include_locked_content, uid=uid)
        except ValidationError as exc:
            # Never log ValidationError.__str__ — it embeds input_value (memory content).
            logger.warning(
                "Skipping malformed historical memory uid=%s memory_id=%s: %s",
                uid,
                memory_id,
                sanitize_validation_error(exc),
            )
            return None
        except (TypeError, ValueError):
            logger.warning(
                "Skipping malformed historical memory uid=%s memory_id=%s type=adapt_error",
                uid,
                memory_id,
            )
            return None
        if memory.visibility not in {"private", "public", "shared"}:
            logger.warning(
                "Skipping historical memory with unknown visibility uid=%s memory_id=%s",
                uid,
                memory_id,
            )
            return None
        return HistoricalMemoryRecord(
            memory=memory,
            locator=MemoryLocator(uid=uid, origin="legacy", physical_id=memory.id),
        )

    @staticmethod
    def matches_device(record: HistoricalMemoryRecord, request: Optional[DeviceScopeRequest]) -> bool:
        if request is None or request.device_scope == "all":
            return True
        if not request.client_device_id:
            return False
        # A historical record has no capture-device provenance.  It is
        # device-neutral and remains visible under a scoped request.  Records
        # that do carry provenance use the same matcher as canonical rows.
        memory = record.memory
        known_devices = set(memory.capture_device_ids or [])
        known_devices.update(
            client_device_id
            for evidence in memory.evidence
            if (client_device_id := evidence.client_device_id) is not None
        )
        return not known_devices or request.client_device_id in known_devices

    def _stub_from_index(self, uid: str, raw: Dict[str, Any]) -> Optional[HistoricalMemoryRecord]:
        memory_id = raw.get("id")
        if not isinstance(memory_id, str) or not memory_id.strip():
            return None
        if is_pre_pairing_quarantined(raw) or raw.get("hidden") is True or raw.get("suppressed") is True:
            return None

        def _as_datetime(value: Any) -> Optional[datetime]:
            if isinstance(value, datetime):
                return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
            if isinstance(value, str):
                try:
                    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
                except ValueError:
                    return None
                return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)
            return None

        created_at = _as_datetime(raw.get("created_at"))
        updated_at = _as_datetime(raw.get("updated_at")) or created_at
        if created_at is None and updated_at is None:
            return None
        created_value = created_at or updated_at
        updated_value = updated_at or created_value
        assert created_value is not None and updated_value is not None
        visibility = raw.get("visibility")
        if visibility is None or visibility == "":
            # Missing visibility is the released legacy default, same as _adapt.
            visibility = "public"
        elif visibility not in {"private", "public", "shared"}:
            return None
        capture_ids = raw.get("capture_device_ids") or []
        if not isinstance(capture_ids, list):
            capture_ids = []
        capture_ids = [device_id for device_id in capture_ids if isinstance(device_id, str) and device_id]
        try:
            memory = MemoryDB.model_validate(
                {
                    "id": memory_id,
                    "uid": uid,
                    "content": "",
                    "category": "interesting",
                    "created_at": created_value,
                    "updated_at": updated_value,
                    "visibility": visibility,
                    "capture_device_ids": capture_ids,
                }
            )
        except (ValidationError, TypeError, ValueError):
            return None
        memory = memory.model_copy(update={"memory_tier": MemoryTier.long_term})
        return HistoricalMemoryRecord(
            memory=memory,
            locator=MemoryLocator(uid=uid, origin="legacy", physical_id=memory.id),
            hydrated=False,
        )

    def hydrate_records(
        self,
        uid: str,
        records: List[HistoricalMemoryRecord],
        *,
        budget: Optional[ListReadBudget] = None,
    ) -> List[HistoricalMemoryRecord]:
        memory_ids = [record.memory.id for record in records if not record.hydrated]
        if not memory_ids:
            return records
        try:
            raw_rows = memory_store_read(
                memories_db.get_memories_by_ids, uid, memory_ids, budget=budget, **self._firestore_kwargs()
            )
        except ListReadBudgetExhausted as exc:
            # A charge that dies after the documents were fetched still carries
            # those rows. Ship them; the budget is already truncated.
            raw_rows = getattr(exc, 'partial_memories', None)
            if not raw_rows:
                raise
        except Exception as exc:
            raise MemoryBackingStoreUnavailable("Historical memory unavailable", stream="historical") from exc
        adapted: Dict[str, HistoricalMemoryRecord] = {}
        for raw in raw_rows:
            record = self._adapt(uid, raw)
            if record is None:
                continue
            adapted[record.memory.id] = record
        hydrated: List[HistoricalMemoryRecord] = []
        for record in records:
            if record.hydrated:
                hydrated.append(record)
                continue
            replacement = adapted.get(record.memory.id)
            if replacement is not None:
                hydrated.append(replacement)
        return hydrated

    def read(
        self,
        uid: str,
        *,
        limit: int = 100,
        offset: int = 0,
        device_scope_request: Optional[DeviceScopeRequest] = None,
        hydrate: bool = True,
        budget: Optional[ListReadBudget] = None,
        index_state: Optional[memories_db.MemoryListIndexState] = None,
    ) -> List[HistoricalMemoryRecord]:
        bounded_limit = max(1, min(int(limit or 100), self.MAX_COMPATIBILITY_WINDOW))
        bounded_offset = max(0, int(offset or 0))
        needed = bounded_offset + bounded_limit
        if needed > self.MAX_COMPATIBILITY_WINDOW:
            raise HTTPException(status_code=413, detail="Historical memory pagination window exceeded")
        # Index the whole prefix in one dual-window metadata query, then hydrate
        # only the returned page. ``updated_or_created_desc`` has no single index,
        # so the helper streams two candidate windows of ``limit + offset``
        # documents. Hydrating that prefix (and decrypting it) is what took
        # GET /v3/memories past the 30s edge timeout on 2026-08-18 once first
        # pages fell back here. Mixed-list expansion needs prefix ids and
        # timestamps, not content — pass hydrate=False for that caller.
        # Grow the indexed prefix when adapt/device filters skip rows so a page
        # of N valid memories is not silently shortened by malformed documents.
        # With a ``budget`` both windows of every expansion round charge their
        # fetched rows and each stream runs under the per-RPC timeout (#11831).
        index_limit = needed
        records: List[HistoricalMemoryRecord] = []
        try:
            while True:
                index_rows = memory_store_read(
                    memories_db.list_memory_updated_or_created_index,
                    uid,
                    index_limit,
                    0,
                    budget=budget,
                    **({"index_state": index_state} if index_state is not None else {}),
                    **self._firestore_kwargs(),
                )
                records = []
                for raw in index_rows:
                    record = self._stub_from_index(uid, raw)
                    if record is None or not self.matches_device(record, device_scope_request):
                        continue
                    records.append(record)
                    if len(records) >= needed:
                        break
                if len(records) >= needed or len(index_rows) < index_limit:
                    break
                if index_limit >= self.MAX_COMPATIBILITY_WINDOW:
                    break
                index_limit = min(
                    self.MAX_COMPATIBILITY_WINDOW,
                    max(index_limit + bounded_limit, index_limit * 2),
                )
        except ListReadBudgetExhausted:
            # The request budget ended this read: return the rows already known
            # so the caller can serve an explicitly truncated prefix instead of
            # converting the typed exhaustion into a 503.
            records.sort(
                key=lambda record: (
                    -self._timestamp(record.memory).timestamp(),
                    record.memory.id,
                )
            )
            return records[bounded_offset : bounded_offset + bounded_limit]
        except Exception as exc:
            raise MemoryBackingStoreUnavailable("Historical memory unavailable", stream="historical") from exc
        records.sort(
            key=lambda record: (
                -self._timestamp(record.memory).timestamp(),
                record.memory.id,
            )
        )
        page = records[bounded_offset : bounded_offset + bounded_limit]
        if not hydrate or not page:
            return page
        return self.hydrate_records(uid, page, budget=budget)

    def read_scan_page(
        self,
        uid: str,
        *,
        limit: int = 100,
        scan_offset: int = 0,
        device_scope_request: Optional[DeviceScopeRequest] = None,
    ) -> NoReturn:
        """Retired offset scan — cursor paging must use dual keyset streams.

        Kept only so accidental callers fail loudly instead of silently
        reintroducing the 5000/source-window offset race.
        """
        del uid, limit, scan_offset, device_scope_request
        raise RuntimeError("historical offset scan is retired; use read_updated_scan_page / read_created_scan_page")

    def adapt_scan_payloads(
        self,
        uid: str,
        payloads: List[Dict[str, Any]],
        cursors: List[Tuple[datetime, str]],
        *,
        device_scope_request: Optional[DeviceScopeRequest],
        drop_updated_at_present: bool = False,
        include_locked_content: bool = False,
    ) -> List[Tuple[Optional[HistoricalMemoryRecord], Tuple[datetime, str]]]:
        slots: List[Tuple[Optional[HistoricalMemoryRecord], Tuple[datetime, str]]] = []
        for raw, scan_cursor in zip(payloads, cursors):
            check_portability_read()
            if drop_updated_at_present and raw.get('updated_at') is not None:
                # Owned by the updated_at stream — advance created cursor only.
                slots.append((None, scan_cursor))
                continue
            if raw.get('user_review') is False or raw.get('invalid_at') is not None:
                slots.append((None, scan_cursor))
                continue
            decrypted = memories_db.prepare_memory_for_read(raw, uid) or raw
            decrypted = dict(decrypted)
            decrypted['id'] = raw.get('id')
            record = self._adapt(uid, decrypted, include_locked_content=include_locked_content)
            if record is None or not self.matches_device(record, device_scope_request):
                slots.append((None, scan_cursor))
            else:
                slots.append((record, scan_cursor))
        return slots

    def read_index_window_scan_page(
        self,
        uid: str,
        *,
        kind: str,
        limit: int,
        cursor: str,
        budget: Optional[ListReadBudget],
        device_scope_request: Optional[DeviceScopeRequest],
    ) -> Tuple[List[Tuple[Optional[HistoricalMemoryRecord], Tuple[datetime, str]]], bool]:
        payloads, cursors, exhausted = memory_store_read(
            memories_db.scan_memory_list_index_window,
            uid,
            order_field='updated_at' if kind == 'updated' else 'created_at',
            limit=limit,
            cursor=cursor,
            budget=budget,
            **self._firestore_kwargs(),
        )
        return (
            self.adapt_scan_payloads(
                uid,
                payloads,
                cursors,
                device_scope_request=device_scope_request,
                drop_updated_at_present=kind == 'created',
            ),
            exhausted,
        )

    def read_updated_scan_page(
        self,
        uid: str,
        *,
        limit: int = 100,
        start_after: Optional[Tuple[datetime, str]] = None,
        device_scope_request: Optional[DeviceScopeRequest] = None,
        include_locked_content: bool = False,
        budget: Optional[ListReadBudget] = None,
    ) -> Tuple[List[Tuple[Optional[HistoricalMemoryRecord], Tuple[datetime, str]]], bool]:
        """Bounded updated_at-present historical keyset page."""
        bounded_limit = max(1, min(int(limit or 100), self.MAX_PAGE_SIZE))
        try:
            payloads, cursors, exhausted = memory_store_read(
                memories_db.scan_memories_updated_at_page,
                uid,
                limit=bounded_limit,
                start_after=start_after,
                budget=budget,
                **self._firestore_kwargs(),
            )
        except (HTTPException, ListReadBudgetExhausted):
            raise
        except Exception as exc:
            raise MemoryBackingStoreUnavailable("Historical memory unavailable", stream="historical") from exc
        slots = self.adapt_scan_payloads(
            uid,
            payloads,
            cursors,
            device_scope_request=device_scope_request,
            drop_updated_at_present=False,
            include_locked_content=include_locked_content,
        )
        return slots, exhausted

    def read_created_scan_page(
        self,
        uid: str,
        *,
        limit: int = 100,
        start_after: Optional[Tuple[datetime, str]] = None,
        device_scope_request: Optional[DeviceScopeRequest] = None,
        include_locked_content: bool = False,
        budget: Optional[ListReadBudget] = None,
    ) -> Tuple[List[Tuple[Optional[HistoricalMemoryRecord], Tuple[datetime, str]]], bool]:
        """Bounded created_at historical keyset page with updated_at-present filtered out."""
        bounded_limit = max(1, min(int(limit or 100), self.MAX_PAGE_SIZE))
        try:
            payloads, cursors, exhausted = memory_store_read(
                memories_db.scan_memories_created_at_page,
                uid,
                limit=bounded_limit,
                start_after=start_after,
                budget=budget,
                **self._firestore_kwargs(),
            )
        except (HTTPException, ListReadBudgetExhausted):
            raise
        except Exception as exc:
            raise MemoryBackingStoreUnavailable("Historical memory unavailable", stream="historical") from exc
        slots = self.adapt_scan_payloads(
            uid,
            payloads,
            cursors,
            device_scope_request=device_scope_request,
            drop_updated_at_present=True,
            include_locked_content=include_locked_content,
        )
        return slots, exhausted

    def get(
        self, uid: str, memory_id: str, *, budget: Optional[ListReadBudget] = None
    ) -> Optional[HistoricalMemoryRecord]:
        try:
            kwargs = self._firestore_kwargs()
            if budget is not None:
                kwargs['budget'] = budget
            raw = memories_db.get_memory(uid, memory_id, **kwargs)
        except ListReadBudgetExhausted:
            raise
        except Exception as exc:
            raise MemoryBackingStoreUnavailable("Historical memory unavailable", stream="historical") from exc
        if not raw:
            return None
        return self._adapt(uid, raw)

    def searchable_record(
        self, uid: str, raw: MemoryPayload, device_scope_request: Optional[DeviceScopeRequest], *, check_deleted: bool
    ) -> Optional[HistoricalMemoryRecord]:
        if check_deleted and (
            any(raw.get(k) for k in ('deleted', 'is_deleted', 'deleted_at'))
            or raw.get('status') in {'tombstoned', 'deleted', 'purged', 'superseded'}
            or raw.get('source_state') in {'tombstoned', 'purged'}
        ):
            return None
        record = self._adapt(uid, raw)
        if record is None or not self.matches_device(record, device_scope_request):
            return None
        if record.memory.is_locked or record.memory.user_review is False or record.memory.invalid_at is not None:
            return None
        return record

    def search(
        self,
        uid: str,
        query: str,
        *,
        limit: int = 5,
        device_scope_request: Optional[DeviceScopeRequest] = None,
        budget: Optional[ListReadBudget] = None,
        owner_summary: bool = False,
    ) -> List[MemorySearchMatch]:
        capped = max(1, min(int(limit or 5), 20))
        try:
            if budget is not None:
                budget.check()
            if budget is not None:
                matches = vector_db.find_similar_memories(
                    uid,
                    query,
                    threshold=0.0,
                    limit=min(capped * 3, 60),
                    timeout_seconds=budget.rpc_timeout(),
                    owner_summary=owner_summary,
                )
            else:
                matches = vector_db.find_similar_memories(uid, query, threshold=0.0, limit=min(capped * 3, 60))
        except Exception as exc:
            raise HTTPException(status_code=503, detail="Historical memory search unavailable") from exc
        if budget is not None:
            budget.check()
        ids, scores = _memory_ids_and_scores(matches or [])
        if not ids:
            return []
        try:
            rows = memory_store_read(
                memories_db.get_memories_by_ids,
                uid,
                ids,
                **self._firestore_kwargs(),
                **({'budget': budget} if budget is not None else {}),
            )
        except Exception as exc:
            raise MemoryBackingStoreUnavailable("Historical memory unavailable", stream="historical") from exc
        by_id: Dict[str, HistoricalMemoryRecord] = {}
        for raw in rows:
            record = self.searchable_record(uid, raw, device_scope_request, check_deleted=budget is not None)
            if record is None:
                continue
            by_id.setdefault(record.memory.id, record)
        return [
            MemorySearchMatch(memory=by_id[memory_id].memory, score=scores.get(memory_id, 0.0))
            for memory_id in ids
            if memory_id in by_id
        ][:capped]

    @staticmethod
    def cleanup(
        uid: str,
        memory_id: str,
        *,
        delete_vector: bool = True,
        db_client: Any = None,
        required: bool = False,
    ) -> None:
        """Physically clean one historical row after canonical authority commits.

        Explicit privacy deletion sets ``required``. It deletes the rebuildable
        vector first so a later Firestore failure leaves the content row (and
        therefore its retry identity) intact. Suppression/tombstones prevent
        resurrection while the caller retries the failed request.
        """
        _revalidate_explicit_deletion(uid, db_client=db_client)
        failures: List[str] = []
        if delete_vector:
            # The legacy vector helper no-ops when no vector store is
            # configured; a configured store that fails still records a
            # failure below. Deletion must stay available on deployments
            # that never had a vector store (#10446 regression class).
            try:
                delete_memory_vector(uid, memory_id)
            except Exception:
                failures.append("vector")
                logger.exception(
                    "historical vector cleanup failed uid=%s memory_id=%s",
                    uid,
                    memory_id,
                )
        if required and failures:
            # Keep the content row as a durable retry identity until its vector
            # has definitely been removed.
            raise HTTPException(status_code=503, detail="Historical memory privacy cleanup incomplete")
        try:
            kwargs = {"firestore_client": db_client} if db_client is not None else {}
            _revalidate_explicit_deletion(uid, db_client=db_client)
            memories_db.delete_memory(uid, memory_id, **kwargs)
        except (DestructiveGateTakeover, LegalHoldAuthorityUnavailable):
            raise
        except Exception:
            failures.append("content")
            logger.exception("historical memory cleanup failed uid=%s memory_id=%s", uid, memory_id)
        if required and failures:
            raise HTTPException(status_code=503, detail="Historical memory privacy cleanup incomplete")

    def iter_all_live(
        self,
        uid: str,
        *,
        page_size: int = 500,
        device_scope_request: Optional[DeviceScopeRequest] = None,
        include_locked_content: bool = True,
    ) -> Iterator[HistoricalMemoryRecord]:
        """Stream every historical live row through stable dual-keyset scans."""
        page_size = max(1, min(int(page_size or 500), self.MAX_PAGE_SIZE))

        def records(kind: str) -> Generator[HistoricalMemoryRecord, None, None]:
            cursor: Optional[Tuple[datetime, str]] = None
            exhausted = False
            while not exhausted:
                check_portability_read()
                reader = self.read_updated_scan_page if kind == "updated" else self.read_created_scan_page
                slots, exhausted = reader(
                    uid,
                    limit=page_size,
                    start_after=cursor,
                    device_scope_request=device_scope_request,
                    include_locked_content=include_locked_content,
                )
                if not slots and not exhausted:
                    raise HTTPException(status_code=503, detail="Historical memory scan made no progress")
                for record, cursor in slots:
                    check_portability_read()
                    if record is None:
                        continue
                    yield record

        updated = records("updated")
        created = records("created")
        try:
            updated_record = next(updated, None)
            created_record = next(created, None)
            while updated_record is not None or created_record is not None:
                take_updated = created_record is None or (
                    updated_record is not None
                    and self._timestamp(updated_record.memory) >= self._timestamp(created_record.memory)
                )
                if take_updated:
                    assert updated_record is not None
                    yield updated_record
                    updated_record = next(updated, None)
                else:
                    assert created_record is not None
                    yield created_record
                    created_record = next(created, None)
        finally:
            updated.close()
            created.close()

    def all_live(self, uid: str, *, page_size: int = 500) -> List[HistoricalMemoryRecord]:
        """Enumerate historical live rows in bounded pages for explicit export only."""
        records = list(self.iter_all_live(uid, page_size=page_size))
        records.sort(
            key=lambda record: (
                -self._timestamp(record.memory).timestamp(),
                record.memory.id,
            )
        )
        return records

    @staticmethod
    def ids(uid: str, *, limit: Optional[int] = None, offset: int = 0, db_client: Any = None) -> List[str]:
        """Return physical IDs without decrypting historical content.

        Ordinary reads never call this seam. Explicit privacy operations may
        request the complete ID inventory so delete-all/account deletion cannot
        silently stop at an arbitrary compatibility cap.
        """
        try:
            ids = memories_db.get_memory_ids(
                uid,
                **({"firestore_client": db_client} if db_client is not None else {}),
            )
        except Exception as exc:
            raise MemoryBackingStoreUnavailable("Historical memory unavailable", stream="historical") from exc
        start = max(0, offset)
        selected = ids[start:] if limit is None else ids[start : start + max(1, limit)]
        return [memory_id for memory_id in selected if memory_id]

    @classmethod
    def cleanup_all(cls, uid: str, *, db_client: Any = None, required: bool = False) -> None:
        """Physically clean all historical rows after a canonical delete-all."""
        try:
            ids = cls.ids(uid, db_client=db_client)
        except Exception as exc:
            logger.exception("historical delete-all id scan failed uid=%s", uid)
            if required:
                if isinstance(exc, HTTPException):
                    raise
                raise HTTPException(status_code=503, detail="Historical memory privacy cleanup unavailable") from exc
            return
        for memory_id in ids:
            cls.cleanup(uid, memory_id, db_client=db_client, required=required)


# A page walks past rows it must not emit (canonical-suppressed historical rows,
# lineage-filtered canonical rows) before it can fill `limit`. That walk is
# proportional to the account's skipped prefix, not to the page size: an account
# whose whole historical set is suppressed by canonical scans every historical
# document for a `limit=8` first page. In prod on 2026-08-18 that walk ran past
# the 30s edge timeout and GET /v3/memories 504'd (~100/h, first pages only,
# offset=0) once the `memories` composite indexes went READY and the keyset scans
# actually started serving. Bound the skipped work per request so a page either
# lands or fails fast into the route's offset-read fallback.
MEMORY_LIST_SCAN_ROW_BUDGET = 4000
# The row budget alone does not bound the wall clock: 4000 skipped rows is ~80
# sequential Firestore round trips, which at prod latency still lands near the
# 30s edge timeout — and the offset-read fallback the budget exists to reach
# then has no time left to answer. First pages kept 504ing after the row budget
# shipped (~40/h on 2026-08-18T08:09Z+, offset=0 only) for exactly that reason.
# Bound the skipped walk in seconds too. Exhaustion returns the prefix already
# walked as a truncated page; it must not restart through a full-collection read.
MEMORY_LIST_SCAN_DEADLINE_SECONDS = 6.0
MEMORY_LIST_SCAN_BUDGET_DETAIL = "Memory scan budget exceeded"
# First-page 504s on 2026-08-18 still spent 17s+ inside ``read_page`` before
# ``get_memories`` ran: ``max(page_limit, 50)`` fetched 500-doc chunks and
# decrypted them before ``charge()`` could see the 6s deadline. Cap each
# keyset fetch so the deadline is checked between small pages.
MEMORY_LIST_SCAN_CHUNK_SIZE = 50


class _ScanRowBudget:
    """Bounds the rows and the seconds one ``read_page`` call may skip without emitting.

    With a request ``parent`` (:class:`ListReadBudget`, #11831) every charged
    row also charges the request budget and the walk sub-deadline never extends
    past the request deadline. Sub-budget exhaustion still raises 503
    ``MEMORY_LIST_SCAN_BUDGET_DETAIL``. ``read_page`` catches that and returns
    the prefix already walked with ``truncated=True`` — it does not fall
    through to a full-collection read. Parent exhaustion raises
    ``ListReadBudgetExhausted``, which maps to the same truncated prefix.
    """

    def __init__(
        self,
        limit: Optional[int] = None,
        *,
        deadline_seconds: Optional[float] = None,
        clock: Callable[[], float] = time.monotonic,
        parent: Optional[ListReadBudget] = None,
    ) -> None:
        # Read the module constants at construction, not as default arguments,
        # so the bounds stay tunable in one place.
        self._parent = parent
        if parent is not None:
            rows = MEMORY_LIST_SCAN_ROW_BUDGET if limit is None else limit
            self._remaining = max(1, min(int(rows), parent.remaining_documents))
            seconds = MEMORY_LIST_SCAN_DEADLINE_SECONDS if deadline_seconds is None else deadline_seconds
            # The walk sub-deadline starts now but must stop at the request deadline.
            self._deadline = min(clock() + max(0.0, float(seconds)), clock() + max(0.0, parent.remaining_seconds))
        else:
            self._remaining = max(1, int(MEMORY_LIST_SCAN_ROW_BUDGET if limit is None else limit))
            seconds = MEMORY_LIST_SCAN_DEADLINE_SECONDS if deadline_seconds is None else deadline_seconds
            self._deadline = clock() + max(0.0, float(seconds))
        self._clock = clock

    def check(self, stream: MemoryBackingStoreStream = "historical") -> None:
        # Parent exhaustion is checked first and wins: a request out of time
        # must truncate, not fall back into another read.
        if self._parent is not None:
            self._parent.check()
        if self._remaining < 0 or self._clock() >= self._deadline:
            raise MemoryBackingStoreUnavailable(MEMORY_LIST_SCAN_BUDGET_DETAIL, stream=stream)

    def charge(self, stream: MemoryBackingStoreStream = "historical") -> None:
        self._remaining -= 1
        if self._parent is not None:
            # Rows the scan walks past still crossed the wire for this request.
            self._parent.charge(1)
        self.check(stream=stream)


class _HistoricalRawStream:
    """Peekable keyset stream over one historical Firestore order field."""

    def __init__(
        self,
        *,
        service: "MemoryService",
        uid: str,
        kind: str,
        scan: Optional[StreamKeyset],
        exhausted: bool,
        device_scope_request: Optional[DeviceScopeRequest],
        page_limit: int,
        budget: Optional[_ScanRowBudget] = None,
        rpc_budget: Optional[ListReadBudget] = None,
    ) -> None:
        self._service = service
        self._uid = uid
        self._kind = kind
        self.window_scope = {'uid': uid, 'order': 'updated_at' if kind == 'updated' else 'created_at'}
        self.index_window_enabled = firestore_read_levers.lever_enabled('memory_list_index_window', uid)
        self._window_fetched = False
        self.scan_keyset = scan
        self.exhausted = bool(exhausted)
        self._budget = budget or _ScanRowBudget()
        self._rpc_budget = rpc_budget
        self._device_scope_request = device_scope_request
        self._page_limit = max(1, int(page_limit or 100))
        self._peek: Optional[MemoryDB] = None
        self._peek_keyset: Optional[StreamKeyset] = None
        self._peek_scan: Optional[StreamKeyset] = None
        self._slots: List[Tuple[Optional[HistoricalMemoryRecord], StreamKeyset]] = []
        self._slot_index = 0
        self._slots_exhausted = self.exhausted
        self._chunk_statuses: Dict[str, MemoryItemStatus] = {}
        self.identity_suppressed = 0
        self.state_suppressed = 0

    def _ensure_slots(self) -> None:
        if self._slot_index < len(self._slots) or self.exhausted:
            return
        self._budget.check()
        if self.index_window_enabled and self._window_fetched:
            raise MemoryIndexWindowLimit()
        start_after: Optional[Tuple[datetime, str]] = None
        if self.scan_keyset is not None:
            start_after = self._service.stream_keyset_to_scan_cursor(self.scan_keyset)
        reader = (
            self._service.history.read_updated_scan_page
            if self._kind == "updated"
            else self._service.history.read_created_scan_page
        )
        try:
            if self.index_window_enabled:
                token = self.scan_keyset.index_window_cursor if self.scan_keyset is not None else None
                raw_slots, stream_exhausted = self._service.history.read_index_window_scan_page(
                    self._uid,
                    kind=self._kind,
                    limit=self._page_limit,
                    cursor=token or '',
                    budget=self._rpc_budget,
                    device_scope_request=self._device_scope_request,
                )
                self._window_fetched = True
            else:
                raw_slots, stream_exhausted = reader(
                    self._uid,
                    limit=MEMORY_LIST_SCAN_CHUNK_SIZE,
                    start_after=start_after,
                    device_scope_request=self._device_scope_request,
                    budget=self._rpc_budget,
                )
            self._slots = [
                (
                    record,
                    (
                        StreamKeyset(
                            updated_at_us=self._service.scan_cursor_to_stream_keyset(scan_cursor).updated_at_us,
                            memory_id=scan_cursor[1],
                            index_window_cursor=position_cursor(self._uid, self._kind, scan_cursor),
                        )
                        if self.index_window_enabled
                        else self._service.scan_cursor_to_stream_keyset(scan_cursor)
                    ),
                )
                for record, scan_cursor in raw_slots
            ]
        except (HTTPException, ListReadBudgetExhausted):
            raise
        except Exception as exc:
            raise MemoryBackingStoreUnavailable("Historical memory unavailable", stream="historical") from exc
        self._slot_index = 0
        self._slots_exhausted = stream_exhausted
        # Batch canonical status suppression once per chunk, never per row.
        visible_ids = [record.memory.id for record, _ in self._slots if record is not None]
        self._chunk_statuses = (
            self._service.canonical_statuses(self._uid, visible_ids, budget=self._rpc_budget) if visible_ids else {}
        )
        if not self._slots:
            self.exhausted = True

    def peek(self) -> Optional[MemoryDB]:
        if self._peek is not None:
            return self._peek
        while True:
            self._ensure_slots()
            if self._slot_index >= len(self._slots):
                self.exhausted = True
                return None
            record, scan_keyset = self._slots[self._slot_index]
            if record is None:
                self._budget.charge()
                self.scan_keyset = scan_keyset
                self._advance_raw_slot()
                continue
            memory = truncate_locked_memory_preview(record.memory)
            reason = self._service.historical_suppression_reason(
                memory.id,
                statuses=self._chunk_statuses,
            )
            if reason == "canonical_identity":
                self.identity_suppressed += 1
                self._budget.charge()
                self.scan_keyset = scan_keyset
                self._advance_raw_slot()
                continue
            if reason == "canonical_state":
                self.state_suppressed += 1
                self._budget.charge()
                self.scan_keyset = scan_keyset
                self._advance_raw_slot()
                continue
            self._peek = memory
            self._peek_keyset = self._service.memory_keyset(memory)
            self._peek_scan = scan_keyset
            return memory

    def _advance_raw_slot(self) -> None:
        self._slot_index += 1
        if self._slot_index >= len(self._slots):
            self.exhausted = self._slots_exhausted
            self._slots = []
            self._slot_index = 0
            self._chunk_statuses = {}

    def consume(self) -> None:
        if self._peek is None or self._peek_keyset is None or self._peek_scan is None:
            raise RuntimeError("historical raw stream consume without peek")
        self.scan_keyset = self._peek_scan
        self._peek = None
        self._peek_keyset = None
        self._peek_scan = None
        self._advance_raw_slot()

    @property
    def peek_keyset(self) -> Optional[StreamKeyset]:
        return self._peek_keyset


class _HistoricalCursorStream:
    """Merge updated_at-present and created_at-only historical keyset streams."""

    def __init__(
        self,
        *,
        service: "MemoryService",
        uid: str,
        after: Optional[StreamKeyset],
        updated_scan: Optional[StreamKeyset],
        created_scan: Optional[StreamKeyset],
        updated_exhausted: bool,
        created_exhausted: bool,
        device_scope_request: Optional[DeviceScopeRequest],
        page_limit: int,
        budget: Optional[_ScanRowBudget] = None,
        rpc_budget: Optional[ListReadBudget] = None,
    ) -> None:
        self._service = service
        self.consumed_keyset = after
        budget = budget or _ScanRowBudget()
        self._updated = _HistoricalRawStream(
            service=service,
            uid=uid,
            kind="updated",
            scan=updated_scan,
            exhausted=updated_exhausted,
            device_scope_request=device_scope_request,
            page_limit=page_limit,
            budget=budget,
            rpc_budget=rpc_budget,
        )
        self._created = _HistoricalRawStream(
            service=service,
            uid=uid,
            kind="created",
            scan=created_scan,
            exhausted=created_exhausted,
            device_scope_request=device_scope_request,
            page_limit=page_limit,
            budget=budget,
            rpc_budget=rpc_budget,
        )
        self._peek_source: Optional[str] = None

    @property
    def updated_scan_keyset(self) -> Optional[StreamKeyset]:
        return self._updated.scan_keyset

    @property
    def created_scan_keyset(self) -> Optional[StreamKeyset]:
        return self._created.scan_keyset

    @property
    def updated_exhausted(self) -> bool:
        if self._updated.index_window_enabled:
            return self._updated.exhausted
        return self._updated.exhausted and self._updated.peek() is None

    @property
    def created_exhausted(self) -> bool:
        if self._created.index_window_enabled:
            return self._created.exhausted
        return self._created.exhausted and self._created.peek() is None

    @property
    def exhausted(self) -> bool:
        return self.updated_exhausted and self.created_exhausted

    @property
    def identity_suppressed(self) -> int:
        return self._updated.identity_suppressed + self._created.identity_suppressed

    @property
    def state_suppressed(self) -> int:
        return self._updated.state_suppressed + self._created.state_suppressed

    def peek(self) -> Optional[MemoryDB]:
        if self._updated.index_window_enabled:
            updated_memory, updated_bound = peek_index_window(self._updated)
            created_memory, created_bound = peek_index_window(self._created)
            bounds = [bound for bound in (updated_bound, created_bound) if bound is not None]
            if updated_bound is not None and (
                created_memory is None or window_sort_key(created_memory) > updated_bound
            ):
                raise MemoryIndexWindowLimit(lower_bound=min(bounds))
            if created_bound is not None and (
                updated_memory is None or window_sort_key(updated_memory) > created_bound
            ):
                raise MemoryIndexWindowLimit(lower_bound=min(bounds))
        else:
            updated_memory = self._updated.peek()
            created_memory = self._created.peek()
        if updated_memory is None and created_memory is None:
            self._peek_source = None
            return None
        sort_key = window_sort_key if self._updated.index_window_enabled else self._service.memory_cursor_sort_key
        take_updated = created_memory is None or (
            updated_memory is not None and sort_key(updated_memory) <= sort_key(created_memory)
        )
        if take_updated:
            self._peek_source = "updated"
            return updated_memory
        self._peek_source = "created"
        return created_memory

    def consume(self) -> None:
        if self._peek_source == "updated":
            memory = self._updated.peek()
            if memory is not None:
                self.consumed_keyset = self._service.memory_keyset(memory)
            self._updated.consume()
        elif self._peek_source == "created":
            memory = self._created.peek()
            if memory is not None:
                self.consumed_keyset = self._service.memory_keyset(memory)
            self._created.consume()
        else:
            raise RuntimeError("historical cursor stream consume without peek")
        self._peek_source = None


class _CanonicalCursorStream:
    """Peekable canonical stream over bounded Firestore keyset scan pages."""

    def __init__(
        self,
        *,
        service: "MemoryService",
        uid: str,
        emitted: Optional[StreamKeyset],
        scan: Optional[StreamKeyset],
        exhausted: bool,
        device_scope_request: Optional[DeviceScopeRequest],
        include_pending_processing: bool,
        include_archive: bool,
        now: Optional[datetime],
        page_limit: int,
        view: str = 'released',
        as_of: Optional[datetime] = None,
        budget: Optional[_ScanRowBudget] = None,
        rpc_budget: Optional[ListReadBudget] = None,
    ) -> None:
        self._service = service
        self._uid = uid
        self.emitted_keyset = emitted
        self.scan_keyset = scan
        self.exhausted = bool(exhausted)
        self._budget = budget or _ScanRowBudget()
        self._rpc_budget = rpc_budget
        self._device_scope_request = device_scope_request
        self._include_pending_processing = include_pending_processing
        self._include_archive = include_archive
        self._now = now
        self._view = view
        self._as_of = as_of
        self._page_limit = max(1, int(page_limit or 100))
        self._consumed_count = 0
        self._filtered_slots = False
        self._peek: Optional[MemoryDB] = None
        self._peek_keyset: Optional[StreamKeyset] = None
        self._peek_scan: Optional[StreamKeyset] = None
        self._slots: List[Tuple[Optional[MemoryDB], StreamKeyset]] = []
        self._slot_index = 0
        self._slots_exhausted = self.exhausted

    def _ensure_slots(self) -> None:
        if self._slot_index < len(self._slots) or self.exhausted:
            return
        self._budget.check(stream="canonical")
        start_after: Optional[CanonicalScanCursor] = None
        if self.scan_keyset is not None:
            start_after = self._service.stream_keyset_to_scan_cursor(self.scan_keyset)
        try:
            scan_kwargs: dict[str, Any] = {
                "limit": canonical_scan_window_size(
                    max(1, self._page_limit + 1 - self._consumed_count),
                    MEMORY_LIST_SCAN_CHUNK_SIZE,
                    indexed=indexed_list_reads_enabled(),
                    filtered=self._filtered_slots,
                ),
                "start_after": start_after,
                "db_client": self._service.db_client,
                "device_scope_request": self._device_scope_request,
                "include_pending_processing": self._include_pending_processing,
                "include_archive": self._include_archive,
                "now": self._now,
                "budget": self._rpc_budget,
            }
            # Keep the released call shape byte-for-byte compatible with
            # existing adapters/fakes. Temporal arguments are meaningful only
            # on the beta policy path and are added at that boundary.
            if self._view != "released":
                scan_kwargs["view"] = self._view
            if self._as_of is not None:
                scan_kwargs["as_of"] = self._as_of
            raw_slots, stream_exhausted = memory_store_read(read_canonical_scan_page, self._uid, **scan_kwargs)
        except (HTTPException, ListReadBudgetExhausted):
            raise
        except Exception as exc:
            # Surface the underlying failure class/message so a Firestore
            # FAILED_PRECONDITION (missing composite) is distinguishable from a
            # uid/cursor ValueError in logs. No uid or memory content here.
            logger.exception(
                "canonical list scan page failed: %s: %s",
                type(exc).__name__,
                exc,
            )
            raise MemoryBackingStoreUnavailable("Canonical memory unavailable", stream="canonical") from exc
        self._slots = [
            (
                truncate_locked_memory_preview(memory) if memory is not None else None,
                self._service.scan_cursor_to_stream_keyset(scan_cursor),
            )
            for memory, scan_cursor in raw_slots
        ]
        self._slot_index = 0
        self._slots_exhausted = stream_exhausted
        if not self._slots:
            self.exhausted = True

    def peek(self) -> Optional[MemoryDB]:
        if self._peek is not None:
            return self._peek
        while True:
            self._ensure_slots()
            if self._slot_index >= len(self._slots):
                self.exhausted = True
                return None
            memory, scan_keyset = self._slots[self._slot_index]
            # Raw scan position advances for filtered rows too.
            if memory is None:
                self._filtered_slots = True
                self._budget.charge(stream="canonical")
                self.scan_keyset = scan_keyset
                self._advance_raw_slot()
                continue
            if self.emitted_keyset is not None and self._service.memory_cursor_sort_key(memory) <= (
                self._service.keyset_sort_key(self.emitted_keyset)
            ):
                self._filtered_slots = True
                self._budget.charge(stream="canonical")
                self.scan_keyset = scan_keyset
                self._advance_raw_slot()
                continue
            self._peek = memory
            self._peek_keyset = self._service.memory_keyset(memory)
            self._peek_scan = scan_keyset
            return memory

    def _advance_raw_slot(self) -> None:
        self._slot_index += 1
        if self._slot_index >= len(self._slots):
            self.exhausted = self._slots_exhausted
            self._slots = []
            self._slot_index = 0

    def consume(self) -> None:
        if self._peek is None or self._peek_keyset is None or self._peek_scan is None:
            raise RuntimeError("canonical cursor stream consume without peek")
        self._consumed_count += 1
        self.emitted_keyset = self._peek_keyset
        self.scan_keyset = self._peek_scan
        self._peek = None
        self._peek_keyset = None
        self._peek_scan = None
        self._advance_raw_slot()


def _evidence_identity_conflict_http() -> HTTPException:
    # The caller reused a source identity for a different source. That is a
    # client-visible conflict, not a server fault (#17296).
    return HTTPException(status_code=409, detail="Memory source conflicts with an existing memory source")


class MemoryService:
    """Universal memory authority for every authenticated UID.

    ``memory_system`` arguments remain on compatibility methods because released
    callers still send them, but they are intentionally ignored.  Canonical
    apply is the sole write authority; historical documents are a bounded,
    protected read adapter and only a cleanup target after canonical commit.
    """

    def _invalidate_prompt_cache(self, uid: str) -> None:
        clear_rejected_memory_feedback_cache(uid)
        try:
            from utils.llms.memory import clear_prompt_data_cache
        except ImportError:
            return
        clear_prompt_data_cache(uid)

    def __init__(self, *, db_client: Any = None):
        self.db_client = db_client
        self.history = HistoricalMemoryAdapter(db_client=db_client)
        # Keep these attributes for callers/tests that inspect the old seam.
        self._legacy = self.history
        self._canonical = CanonicalMemoryBackend(db_client=db_client)

    def ensure_canonical_mutation_ready(self, uid: str) -> None:
        """Enforce the deployment-wide intake fence without selecting users.

        Reads and privacy deletes remain universal in every mode. ``off`` and
        ``shadow`` stop product-visible writes so operators can deploy the
        dual-format reader to every instance before enabling canonical intake.
        """
        if not uid:
            raise HTTPException(status_code=401, detail="Authenticated user required")
        try:
            mode = MemoryRolloutMode(rollout_mode_env_value())
        except ValueError as exc:
            raise HTTPException(status_code=503, detail="Memory write control is invalid") from exc
        if mode not in {MemoryRolloutMode.write, MemoryRolloutMode.read}:
            raise HTTPException(status_code=503, detail="Memory writes are globally paused")

    def _present_item_status(self, snapshot: Any) -> MemoryItemStatus:
        """Parse a present canonical item. Unparseable present docs are 503, never override."""
        status = self._status_from_snapshot(snapshot)
        if status is not None:
            return status
        payload = snapshot.to_dict() if snapshot is not None else None
        if isinstance(payload, dict):
            try:
                return MemoryItem.model_validate(payload).status
            except Exception:
                pass
        raise HTTPException(status_code=503, detail="Canonical memory unavailable")

    def _present_override_status(self, snapshot: Any) -> MemoryItemStatus:
        """Parse a present historical override. Unparseable present docs are 503."""
        status = self._status_from_snapshot(snapshot)
        if status is not None:
            return status
        raise HTTPException(status_code=503, detail="Canonical memory unavailable")

    @staticmethod
    def _is_deletion_receipt(snapshot: Any, uid: str, receipt_id: str) -> bool:
        payload = snapshot.to_dict() if getattr(snapshot, "exists", False) is True else None
        return (
            isinstance(payload, dict)
            and payload.get("schema_version") == "memory_deletion_receipt.v2"
            and payload.get("uid") == uid
            and payload.get("receipt_id") == receipt_id
        )

    def _canonical_status(
        self, uid: str, memory_id: str, *, budget: Optional[ListReadBudget] = None, canonical_absent: bool = False
    ) -> Optional[MemoryItemStatus]:
        """Read one canonical status to suppress historical identity collisions.

        A present item with a valid status is authority: do not read the override.
        A present but unparseable item or override is 503 (historical is never
        admitted). Both docs absent admits the historical row.

        ``canonical_absent`` says the caller already observed the item document
        absent under the same request budget, so this call skips the duplicate
        read and resolves the receipt/override frontier directly.
        """
        client = self.db_client if self.db_client is not None else default_db_client
        try:
            if not canonical_absent:
                snapshot = budgeted_document_get(
                    client.document(f"{MemoryCollections(uid=uid).memory_items}/{memory_id}"), budget
                )
                if getattr(snapshot, "exists", False) is True:
                    return self._present_item_status(snapshot)
            receipt_id = privacy_deletion_receipt_id(uid, memory_id)
            receipt = budgeted_document_get(
                client.document(f"{MemoryCollections(uid=uid).memory_deletion_receipts}/{receipt_id}"), budget
            )
            if self._is_deletion_receipt(receipt, uid, receipt_id):
                return MemoryItemStatus.tombstoned
            override = budgeted_document_get(
                client.document(f"{MemoryCollections(uid=uid).memory_historical_overrides}/{memory_id}"), budget
            )
            if getattr(override, "exists", False) is True:
                return self._present_override_status(override)
            return None
        except HTTPException:
            raise
        except ListReadBudgetExhausted:
            raise
        except Exception as exc:
            raise HTTPException(status_code=503, detail="Canonical memory unavailable") from exc

    def _canonical_item_for_lineage(self, uid: str, memory_id: str) -> Optional[MemoryItem]:
        """Read one identity-checked canonical row, including closed history."""
        client = self.db_client if self.db_client is not None else default_db_client
        try:
            snapshot = client.document(f"{MemoryCollections(uid=uid).memory_items}/{memory_id}").get()
            if getattr(snapshot, "exists", False) is not True:
                return None
            payload = snapshot.to_dict()
            if not isinstance(payload, dict):
                raise ValueError("canonical memory payload is malformed")
            item = MemoryItem.model_validate(payload)
            if item.uid != uid or item.memory_id != memory_id or str(getattr(snapshot, "id", memory_id)) != memory_id:
                raise ValueError("canonical memory identity mismatch")
            return item
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=503, detail="Canonical memory unavailable") from exc

    @staticmethod
    def _ledger_correction_action_id(item: MemoryItem, content: str) -> str:
        identity = f"{item.memory_id}\0{item.item_revision}\0{content}".encode("utf-8")
        return f"memory_ui_correction:{hashlib.sha256(identity).hexdigest()}"

    def _retry_ledger_fact_correction(
        self,
        uid: str,
        prior: MemoryItem,
        content: str,
    ) -> Optional[MemoryDB]:
        """Return the exact prior correction on an HTTP retry, without rewriting history."""
        replacement_id = (prior.superseded_by or "").strip()
        if prior.status != MemoryItemStatus.superseded or not replacement_id:
            return None
        replacement = self._canonical_item_for_lineage(uid, replacement_id)
        if replacement is None:
            return None
        if not self._is_exact_ledger_fact_correction(prior, replacement, content):
            return None
        return memory_item_to_memorydb(replacement)

    @staticmethod
    def _is_exact_ledger_fact_correction(prior: MemoryItem, replacement: MemoryItem, content: str) -> bool:
        # The atomic supersession commit advances the closed source row by one
        # revision.  Its correction evidence intentionally names the revision
        # that was active when the user edited it, which remains the current
        # revision on immediate readback and is ``closed_revision - 1`` on an
        # HTTP retry after the commit succeeded.
        source_revision = prior.item_revision
        if prior.status == MemoryItemStatus.superseded:
            source_revision -= 1
        if source_revision < 1:
            return False
        expected_source_version = f"item_revision:{source_revision}"
        has_correction_evidence = any(
            evidence.source_type == "explicit_user_correction"
            and evidence.source_id == prior.memory_id
            and evidence.source_version == expected_source_version
            for evidence in replacement.evidence
        )
        return not (
            replacement.status != MemoryItemStatus.active
            or replacement.ledger_schema_version != LEDGER_SCHEMA_VERSION
            or replacement.kind != MemoryKind.fact
            or replacement.valid_to is not None
            or bool((replacement.superseded_by or "").strip())
            or not replacement.intent_backed
            or replacement.write_reason != LedgerWriteReason.direct_user_statement
            or not replacement.user_asserted
            or (replacement.content or "").strip() != content
            or replacement.slot != prior.slot
            or replacement.subject_scope != prior.subject_scope
            or replacement.subject_entity_id != prior.subject_entity_id
            or replacement.curation_weight != prior.curation_weight
            or replacement.visibility != prior.visibility
            or not has_correction_evidence
        )

    def _correct_ledger_fact(self, uid: str, prior: MemoryItem, content: str) -> MemoryDB:
        normalized = (content or "").strip()
        if not normalized:
            raise HTTPException(status_code=422, detail="Memory correction must not be blank")
        if prior.ledger_schema_version != LEDGER_SCHEMA_VERSION or prior.kind != MemoryKind.fact:
            raise HTTPException(status_code=409, detail="Only knowledge ledger facts may be corrected")
        if memory_item_to_memorydb(prior).is_locked:
            raise HTTPException(status_code=402, detail="A paid plan is required to access this memory.")
        if prior.visibility not in {"private", "public", "shared"}:
            raise HTTPException(status_code=503, detail="Canonical memory unavailable")
        if prior.status != MemoryItemStatus.active or prior.valid_to is not None or prior.superseded_by:
            retried = self._retry_ledger_fact_correction(uid, prior, normalized)
            if retried is not None:
                self._invalidate_prompt_cache(uid)
                return retried
            raise HTTPException(status_code=409, detail="Historical knowledge ledger rows are read-only")

        provenance = LedgerProvenance(
            source_id=prior.memory_id,
            source_type="explicit_user_correction",
            source_version=f"item_revision:{prior.item_revision}",
            action_id=self._ledger_correction_action_id(prior, normalized),
            artifact_ref={"surface": "memory_edit_api"},
        )
        try:
            replacement_id = amend_fact(
                uid,
                prior.memory_id,
                normalized,
                provenance=provenance,
                write_reason=LedgerWriteReason.direct_user_statement,
                slot=prior.slot,
                subject_scope=prior.subject_scope or MemorySubjectScope.primary_user,
                subject_entity_id=prior.subject_entity_id,
                curation_weight=prior.curation_weight,
                visibility=cast(Literal["private", "public", "shared"], prior.visibility),
                db_client=self.db_client,
            )
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=409, detail="Knowledge ledger correction conflicted") from exc
        # The append/supersede transaction is already durable once amend_fact
        # returns. Invalidate before readback so a transient readback failure
        # cannot leave a successfully corrected fact in a stale prompt cache.
        self._invalidate_prompt_cache(uid)
        replacement = self._canonical_item_for_lineage(uid, replacement_id)
        if replacement is None or not self._is_exact_ledger_fact_correction(prior, replacement, normalized):
            raise HTTPException(status_code=503, detail="Knowledge ledger correction readback unavailable")
        return memory_item_to_memorydb(replacement)

    @staticmethod
    def _normalized_revert_operation_id(operation_id: str) -> str:
        try:
            normalized = str(UUID(str(operation_id or "").strip()))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail="Invalid memory revert operation id") from exc
        return normalized

    @staticmethod
    def _ledger_revert_identity(
        item: MemoryItem,
    ) -> LedgerRevertIdentity:
        return LedgerRevertIdentity(
            kind=item.kind,
            slot=item.slot,
            subject_scope=item.subject_scope,
            subject_entity_id=item.subject_entity_id,
        )

    @staticmethod
    def _validate_ledger_revert_item(item: MemoryItem, *, identity: LedgerRevertIdentity) -> None:
        if (
            item.ledger_schema_version != LEDGER_SCHEMA_VERSION
            or item.kind != MemoryKind.fact
            or not item.intent_backed
            or item.processing_state != ProcessingState.processed
            or item.source_state != SourceState.active
            or set(item.sensitivity_labels).intersection(RESTRICTED_SENSITIVITY_LABELS)
            or MemoryService._ledger_revert_identity(item) != identity
        ):
            raise HTTPException(status_code=409, detail="Knowledge ledger history cannot be restored")

    @staticmethod
    def _is_standalone_closed_ledger_fact(item: MemoryItem) -> bool:
        return (
            item.ledger_schema_version == LEDGER_SCHEMA_VERSION
            and item.kind == MemoryKind.fact
            and item.intent_backed
            and item.status == MemoryItemStatus.superseded
            and item.valid_to is not None
            and not (item.superseded_by or "").strip()
            and not (item.canonical_memory_id or "").strip()
        )

    @staticmethod
    def _is_exact_standalone_ledger_reopen(
        selected: MemoryItem,
        replacement: MemoryItem,
        *,
        evidence_id: str,
    ) -> bool:
        has_reopen_evidence = any(
            evidence.evidence_id == evidence_id
            and evidence.source_type == "explicit_user_reopen"
            and evidence.source_id == selected.memory_id
            and evidence.source_version == f"item_revision:{selected.item_revision}"
            for evidence in replacement.evidence
        )
        return not (
            replacement.uid != selected.uid
            or replacement.status != MemoryItemStatus.active
            or replacement.valid_to is not None
            or (replacement.superseded_by or "").strip()
            or (replacement.canonical_memory_id or "").strip()
            or replacement.ledger_schema_version != LEDGER_SCHEMA_VERSION
            or replacement.kind != MemoryKind.fact
            or not replacement.intent_backed
            or replacement.write_reason != LedgerWriteReason.direct_user_statement
            or not replacement.user_asserted
            or replacement.processing_state != ProcessingState.processed
            or replacement.source_state != SourceState.active
            or (replacement.content or "").strip() != (selected.content or "").strip()
            or replacement.visibility != selected.visibility
            or replacement.slot != selected.slot
            or replacement.subject_scope != selected.subject_scope
            or replacement.subject_entity_id != selected.subject_entity_id
            or replacement.curation_weight != selected.curation_weight
            or replacement.predicate != selected.predicate
            or replacement.arguments != selected.arguments
            or replacement.sensitivity_labels != selected.sensitivity_labels
            or memory_item_to_memorydb(replacement).user_review is False
            or not has_reopen_evidence
        )

    def reopen_standalone_closed_ledger_fact(
        self,
        uid: str,
        memory_id: str,
        operation_id: str,
    ) -> MemoryDB:
        """Append one current tail from a standalone closed ledger fact."""

        self.ensure_canonical_mutation_ready(uid)
        normalized_operation_id = self._normalized_revert_operation_id(operation_id)
        selected = self._canonical_item_for_lineage(uid, memory_id)
        if selected is None:
            raise HTTPException(status_code=404, detail="Memory not found")
        if not self._is_standalone_closed_ledger_fact(selected):
            raise HTTPException(status_code=409, detail="Only standalone closed knowledge ledger facts may be reopened")
        if (
            selected.source_state != SourceState.active
            or selected.processing_state != ProcessingState.processed
            or set(selected.sensitivity_labels).intersection(RESTRICTED_SENSITIVITY_LABELS)
            or memory_item_to_memorydb(selected).user_review is False
        ):
            raise HTTPException(status_code=409, detail="Knowledge ledger history cannot be reopened")
        if memory_item_to_memorydb(selected).is_locked:
            raise HTTPException(status_code=402, detail="A paid plan is required to access this memory.")
        if not (selected.content or "").strip() or selected.visibility not in {"private", "public", "shared"}:
            raise HTTPException(status_code=409, detail="Knowledge ledger history cannot be reopened")

        provenance = LedgerProvenance(
            source_id=selected.memory_id,
            source_type="explicit_user_reopen",
            source_version=f"item_revision:{selected.item_revision}",
            action_id=f"memory_ui_reopen:{normalized_operation_id}",
            artifact_ref={
                "artifact_id": f"memory-history-reopen:{normalized_operation_id}",
                "preservation": "preserved",
            },
        )
        expected_evidence_id = evidence_id_for_ledger_provenance(uid, provenance)
        try:
            replacement_id = reopen_standalone_fact(
                uid,
                selected,
                operation_id=normalized_operation_id,
                provenance=provenance,
                db_client=self.db_client,
            )
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=409, detail="Knowledge ledger reopen conflicted") from exc

        replacement = self._canonical_item_for_lineage(uid, replacement_id)
        if replacement is None or not self._is_exact_standalone_ledger_reopen(
            selected,
            replacement,
            evidence_id=expected_evidence_id,
        ):
            raise HTTPException(status_code=503, detail="Knowledge ledger reopen readback unavailable")
        self._invalidate_prompt_cache(uid)
        return memory_item_to_memorydb(replacement)

    @staticmethod
    def _is_exact_ledger_fact_revert(
        selected: MemoryItem,
        prior_tail: MemoryItem,
        replacement: MemoryItem,
        *,
        evidence_id: str,
    ) -> bool:
        expected_source_version = f"item_revision:{selected.item_revision}"
        has_revert_evidence = any(
            evidence.evidence_id == evidence_id
            and evidence.source_type == "explicit_user_revert"
            and evidence.source_id == selected.memory_id
            and evidence.source_version == expected_source_version
            for evidence in replacement.evidence
        )
        return not (
            replacement.ledger_schema_version != LEDGER_SCHEMA_VERSION
            or replacement.kind != MemoryKind.fact
            or not replacement.intent_backed
            or replacement.write_reason != LedgerWriteReason.direct_user_statement
            or not replacement.user_asserted
            or (replacement.content or "").strip() != (selected.content or "").strip()
            or replacement.slot != selected.slot
            or replacement.subject_scope != selected.subject_scope
            or replacement.subject_entity_id != selected.subject_entity_id
            or replacement.curation_weight != selected.curation_weight
            or replacement.visibility != prior_tail.visibility
            or not has_revert_evidence
        )

    def revert_superseded_ledger_fact(
        self,
        uid: str,
        memory_id: str,
        operation_id: str,
    ) -> MemoryDB:
        """Restore a superseded fact by appending a fresh authoritative tail.

        Historical rows remain immutable. The selected row must lead through a
        single well-formed v1 fact chain to one current tail. A retry with the
        same operation id returns its still-current append; it never creates a
        second restore.
        """

        self.ensure_canonical_mutation_ready(uid)
        normalized_operation_id = self._normalized_revert_operation_id(operation_id)
        selected = self._canonical_item_for_lineage(uid, memory_id)
        if selected is None:
            raise HTTPException(status_code=404, detail="Memory not found")
        if self._is_standalone_closed_ledger_fact(selected):
            return self.reopen_standalone_closed_ledger_fact(uid, memory_id, normalized_operation_id)
        identity = self._ledger_revert_identity(selected)
        self._validate_ledger_revert_item(selected, identity=identity)
        if (
            selected.status != MemoryItemStatus.superseded
            or selected.valid_to is None
            or not (selected.superseded_by or "").strip()
        ):
            raise HTTPException(status_code=409, detail="Only superseded knowledge ledger facts may be restored")
        if memory_item_to_memorydb(selected).is_locked:
            raise HTTPException(status_code=402, detail="A paid plan is required to access this memory.")
        if not (selected.content or "").strip():
            raise HTTPException(status_code=409, detail="Knowledge ledger history cannot be restored")

        provenance = LedgerProvenance(
            source_id=selected.memory_id,
            source_type="explicit_user_revert",
            source_version=f"item_revision:{selected.item_revision}",
            action_id=f"memory_ui_revert:{normalized_operation_id}",
            artifact_ref={
                "artifact_id": f"memory-history-revert:{normalized_operation_id}",
                "preservation": "preserved",
            },
        )
        expected_evidence_id = evidence_id_for_ledger_provenance(uid, provenance)

        seen = {selected.memory_id}
        prior = selected
        for _ in range(MAX_LEDGER_REVERT_CHAIN_LENGTH):
            successor_id = (prior.superseded_by or "").strip()
            if not successor_id:
                break
            if (
                prior.status != MemoryItemStatus.superseded
                or prior.valid_to is None
                or (prior.canonical_memory_id or "").strip() != successor_id
                or successor_id in seen
            ):
                raise HTTPException(status_code=409, detail="Knowledge ledger history cannot be restored")
            successor = self._canonical_item_for_lineage(uid, successor_id)
            if successor is None:
                raise HTTPException(status_code=409, detail="Knowledge ledger history cannot be restored")
            self._validate_ledger_revert_item(successor, identity=identity)
            if any(evidence.evidence_id == expected_evidence_id for evidence in successor.evidence):
                if (
                    successor.status == MemoryItemStatus.active
                    and successor.valid_to is None
                    and not (successor.superseded_by or "").strip()
                    and not (successor.canonical_memory_id or "").strip()
                    and self._is_exact_ledger_fact_revert(
                        selected,
                        prior,
                        successor,
                        evidence_id=expected_evidence_id,
                    )
                ):
                    if memory_item_to_memorydb(successor).is_locked:
                        raise HTTPException(status_code=402, detail="A paid plan is required to access this memory.")
                    self._invalidate_prompt_cache(uid)
                    return memory_item_to_memorydb(successor)
                raise HTTPException(status_code=409, detail="Memory revert operation is no longer current")
            seen.add(successor_id)
            prior = successor
        else:
            raise HTTPException(status_code=409, detail="Knowledge ledger history chain is too long")

        tail = prior
        if (
            tail.status != MemoryItemStatus.active
            or tail.valid_to is not None
            or tail.superseded_by
            or tail.canonical_memory_id
        ):
            raise HTTPException(status_code=409, detail="Knowledge ledger history has no current fact")
        if memory_item_to_memorydb(tail).is_locked:
            raise HTTPException(status_code=402, detail="A paid plan is required to access this memory.")
        if tail.visibility not in {"private", "public", "shared"}:
            raise HTTPException(status_code=503, detail="Canonical memory unavailable")
        if (tail.content or "").strip() == (selected.content or "").strip():
            raise HTTPException(status_code=409, detail="Knowledge ledger fact is already current")

        try:
            replacement_id = amend_fact(
                uid,
                tail.memory_id,
                (selected.content or "").strip(),
                provenance=provenance,
                write_reason=LedgerWriteReason.direct_user_statement,
                slot=selected.slot,
                subject_scope=selected.subject_scope or MemorySubjectScope.primary_user,
                subject_entity_id=selected.subject_entity_id,
                curation_weight=selected.curation_weight,
                visibility=cast(Literal["private", "public", "shared"], tail.visibility),
                db_client=self.db_client,
                required_source_item=selected,
            )
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=409, detail="Knowledge ledger restore conflicted") from exc

        self._invalidate_prompt_cache(uid)
        replacement = self._canonical_item_for_lineage(uid, replacement_id)
        closed_tail = self._canonical_item_for_lineage(uid, tail.memory_id)
        if (
            replacement is None
            or closed_tail is None
            or closed_tail.status != MemoryItemStatus.superseded
            or closed_tail.superseded_by != replacement_id
            or not self._is_exact_ledger_fact_revert(
                selected,
                tail,
                replacement,
                evidence_id=expected_evidence_id,
            )
            or replacement.status != MemoryItemStatus.active
            or replacement.valid_to is not None
            or replacement.superseded_by
        ):
            raise HTTPException(status_code=503, detail="Knowledge ledger restore readback unavailable")
        return memory_item_to_memorydb(replacement)

    @staticmethod
    def _status_from_snapshot(snapshot: Any) -> Optional[MemoryItemStatus]:
        if getattr(snapshot, "exists", False) is not True:
            return None
        payload = snapshot.to_dict()
        if not isinstance(payload, dict):
            return None
        raw_status = payload.get("status") or payload.get("suppression")
        if isinstance(raw_status, MemoryItemStatus):
            return raw_status
        if isinstance(raw_status, str):
            try:
                return MemoryItemStatus(raw_status)
            except ValueError:
                return None
        return None

    def canonical_statuses(
        self,
        uid: str,
        memory_ids: List[str],
        *,
        budget: Optional[ListReadBudget] = None,
    ) -> Dict[str, MemoryItemStatus]:
        """Read canonical identity/suppression status in bounded batches.

        Firestore's ``get_all`` gives mixed reads a bounded read surface instead
        of one document RPC per historical row.  Small injected fakes used by
        unit tests (and older Firestore clients without ``get_all``) retain the
        single-ID fallback through ``_canonical_status``.
        """
        normalized_ids = list(dict.fromkeys(memory_id for memory_id in memory_ids if memory_id))
        if not normalized_ids:
            return {}
        client = self.db_client if self.db_client is not None else default_db_client
        get_all = getattr(client, "get_all", None)
        if callable(get_all):
            if firestore_read_levers.lever_enabled('canonical_statuses_dedupe', uid) and callable(
                getattr(client, 'collection', None)
            ):
                return self._canonical_statuses_by_query(uid, normalized_ids, budget=budget)
            collections = MemoryCollections(uid=uid)
            statuses: Dict[str, MemoryItemStatus] = {}
            # Item batch first. Override get_all runs only for the missing-item
            # subset so a present canonical item is not paired with a billed miss.
            for start in range(0, len(normalized_ids), 100):
                chunk = normalized_ids[start : start + 100]
                item_refs = [client.document(f"{collections.memory_items}/{memory_id}") for memory_id in chunk]
                try:
                    item_snapshots = budgeted_get_all(client, item_refs, budget)
                except ListReadBudgetExhausted:
                    raise
                except Exception as exc:
                    raise HTTPException(status_code=503, detail="Canonical memory unavailable") from exc
                item_by_path = self._snapshots_by_reference_path(item_snapshots)
                if item_snapshots and item_by_path is None:
                    return {
                        memory_id: status
                        for memory_id in normalized_ids
                        if (status := self._canonical_status(uid, memory_id, budget=budget))
                    }
                missing_ids: List[str] = []
                for index, memory_id in enumerate(chunk):
                    item_snapshot = (item_by_path or {}).get(item_refs[index].path)
                    if getattr(item_snapshot, "exists", False) is True:
                        statuses[memory_id] = self._present_item_status(item_snapshot)
                    else:
                        missing_ids.append(memory_id)
                if not missing_ids:
                    continue
                override_refs = [
                    client.document(f"{collections.memory_historical_overrides}/{memory_id}")
                    for memory_id in missing_ids
                ]
                try:
                    override_snapshots = budgeted_get_all(client, override_refs, budget)
                except ListReadBudgetExhausted:
                    raise
                except Exception as exc:
                    raise HTTPException(status_code=503, detail="Canonical memory unavailable") from exc
                override_by_path = self._snapshots_by_reference_path(override_snapshots)
                if override_snapshots and override_by_path is None:
                    return {
                        memory_id: status
                        for memory_id in normalized_ids
                        if (status := self._canonical_status(uid, memory_id, budget=budget))
                    }
                for index, memory_id in enumerate(missing_ids):
                    override_snapshot = (override_by_path or {}).get(override_refs[index].path)
                    if getattr(override_snapshot, "exists", False) is True:
                        statuses[memory_id] = self._present_override_status(override_snapshot)
            return statuses
        return {
            memory_id: status
            for memory_id in normalized_ids
            if (status := self._canonical_status(uid, memory_id, budget=budget))
        }

    def _canonical_statuses_by_query(
        self,
        uid: str,
        memory_ids: List[str],
        *,
        budget: Optional[ListReadBudget] = None,
        search_receipts: bool = False,
    ) -> Dict[str, MemoryItemStatus]:
        """Amortize missing-document charges without retaining negative results.

        Each document-name IN query has at most 30 alternatives (Firestore's
        disjunction limit). An empty query bills one read for the whole batch,
        instead of one NOT_FOUND read per ID. Both collections remain authority:
        a missing item must still consult its historical suppression override.
        No result survives this call, so mutations need no cache invalidation.
        """
        client = self.db_client if self.db_client is not None else default_db_client
        collections = MemoryCollections(uid=uid)
        statuses: Dict[str, MemoryItemStatus] = {}
        for start in range(0, len(memory_ids), 30):
            missing_ids = memory_ids[start : start + 30]
            for collection, parse_status in (
                (collections.memory_items, self._present_item_status),
                (collections.memory_historical_overrides, self._present_override_status),
            ):
                if not missing_ids:
                    break
                refs = [client.document(f'{collection}/{memory_id}') for memory_id in missing_ids]
                try:
                    query = client.collection(collection).where(filter=FieldFilter('__name__', 'in', refs))
                    snapshots = (
                        budgeted_stream_list(query, budget)
                        if search_receipts
                        else projected_stream_list(query, budget, surface='status_pairs')
                    )
                    if not snapshots and budget is not None and not (search_receipts and budget.strict_documents):
                        budget.charge(1)  # Empty-query billing floor.
                except ListReadBudgetExhausted:
                    raise
                except Exception as exc:
                    raise HTTPException(status_code=503, detail="Canonical memory unavailable") from exc
                by_path = self._snapshots_by_reference_path(snapshots)
                expected_paths = {ref.path for ref in refs}
                if by_path is None or not set(by_path).issubset(expected_paths):
                    raise HTTPException(status_code=503, detail="Canonical memory unavailable")
                next_missing_ids: List[str] = []
                for memory_id, ref in zip(missing_ids, refs):
                    snapshot = by_path.get(ref.path)
                    if getattr(snapshot, 'exists', False) is True:
                        statuses[memory_id] = parse_status(snapshot)
                    else:
                        next_missing_ids.append(memory_id)
                missing_ids = next_missing_ids
            if search_receipts and missing_ids:
                receipts = {privacy_deletion_receipt_id(uid, key): key for key in missing_ids}
                refs = [client.document(f'{collections.memory_deletion_receipts}/{key}') for key in receipts]
                for snapshot in budgeted_get_all(client, refs, budget):
                    if self._is_deletion_receipt(snapshot, uid, snapshot.id):
                        statuses[receipts[snapshot.id]] = MemoryItemStatus.tombstoned
        return statuses

    @staticmethod
    def _snapshots_by_reference_path(snapshots: Any) -> Optional[Dict[str, Any]]:
        """Map get_all results by document path. None means the client omitted identity."""
        snapshots_by_path: Dict[str, Any] = {}
        for snapshot in snapshots:
            snapshot_path = getattr(getattr(snapshot, "reference", None), "path", None)
            if not isinstance(snapshot_path, str) or snapshot_path in snapshots_by_path:
                # Firestore does not promise result ordering and may omit missing
                # documents. A client that also omits reference identity cannot
                # be mapped safely.
                return None
            snapshots_by_path[snapshot_path] = snapshot
        return snapshots_by_path

    @staticmethod
    def _historical_override_payload(uid: str, memory_id: str, status: MemoryItemStatus) -> dict:
        return {
            "uid": uid,
            "memory_id": memory_id,
            "public_id": memory_id,
            "origin": "legacy",
            "status": status.value,
            "updated_at": datetime.now(timezone.utc),
        }

    def _write_historical_override(self, uid: str, memory_id: str, status: MemoryItemStatus) -> None:
        """Persist one idempotent canonical suppression/ownership record."""
        client = self.db_client if self.db_client is not None else default_db_client
        path = f"{MemoryCollections(uid=uid).memory_historical_overrides}/{memory_id}"
        payload = self._historical_override_payload(uid, memory_id, status)
        try:
            ref = client.document(path)
            try:
                _revalidate_explicit_deletion(uid, db_client=client)
                ref.set(payload, merge=True)
            except TypeError:
                ref.set(payload)
        except (DestructiveGateTakeover, LegalHoldAuthorityUnavailable):
            raise
        except Exception as exc:
            raise HTTPException(status_code=503, detail="Canonical memory suppression unavailable") from exc

    def _write_historical_overrides(
        self,
        uid: str,
        memory_ids: List[str],
        status: MemoryItemStatus,
        *,
        batch_size: int = 100,
        effect_source: ConversationEffectSource | None = None,
    ) -> None:
        """Commit bounded idempotent override batches before legacy cleanup."""
        normalized = list(dict.fromkeys(memory_id for memory_id in memory_ids if memory_id))
        bounded_batch_size = max(1, min(int(batch_size or 100), 500))
        client = self.db_client if self.db_client is not None else default_db_client
        for start in range(0, len(normalized), bounded_batch_size):
            chunk = normalized[start : start + bounded_batch_size]
            if effect_source is not None:
                self._write_fenced_historical_overrides(client, uid, chunk, status, effect_source)
                continue
            batch_factory = getattr(client, "batch", None)
            if not callable(batch_factory):
                for memory_id in chunk:
                    self._write_historical_override(uid, memory_id, status)
                continue
            try:
                batch = cast(Any, batch_factory())
                for memory_id in chunk:
                    path = f"{MemoryCollections(uid=uid).memory_historical_overrides}/{memory_id}"
                    payload = self._historical_override_payload(uid, memory_id, status)
                    ref = client.document(path)
                    try:
                        batch.set(ref, payload, merge=True)
                    except TypeError:
                        batch.set(ref, payload)
                _revalidate_explicit_deletion(uid, db_client=client)
                batch.commit()
            except (DestructiveGateTakeover, LegalHoldAuthorityUnavailable):
                raise
            except Exception as exc:
                raise HTTPException(status_code=503, detail="Canonical memory suppression unavailable") from exc

    def _write_fenced_historical_overrides(
        self,
        client: Any,
        uid: str,
        memory_ids: list[str],
        status: MemoryItemStatus,
        effect_source: ConversationEffectSource,
    ) -> None:
        collection = MemoryCollections(uid=uid).memory_historical_overrides

        @transactional
        def apply(transaction):
            require_active_account(transaction, client, uid)
            effect_source.validate(transaction, client, uid)
            assert_no_destructive_operation_transaction(transaction, client, uid=uid)
            for memory_id in memory_ids:
                transaction.set(
                    client.document(f"{collection}/{memory_id}"),
                    self._historical_override_payload(uid, memory_id, status),
                    merge=True,
                )

        _revalidate_explicit_deletion(uid, db_client=client)
        try:
            apply(client.transaction())
        except (
            ConversationEffectFenced,
            DestructiveGateTakeover,
            DestructiveOperationInProgress,
            LegalHoldAuthorityUnavailable,
        ):
            raise
        except Exception as exc:
            raise HTTPException(status_code=503, detail="Canonical memory suppression unavailable") from exc

    def _canonical_read(
        self,
        uid: str,
        *,
        limit: int,
        offset: int,
        device_scope_request: Optional[DeviceScopeRequest],
        include_pending_processing: bool,
        include_archive: bool,
        now: Optional[datetime],
        budget: Optional[ListReadBudget] = None,
        view: str = 'released',
        as_of: Optional[datetime] = None,
        authoritative: bool = False,
    ) -> List[MemoryDB]:
        try:
            window = limit + offset
            if window > HistoricalMemoryAdapter.MAX_COMPATIBILITY_WINDOW:
                raise HTTPException(status_code=413, detail="Memory pagination window exceeded")
            read_kwargs: Dict[str, Any] = {
                "limit": max(1, window),
                "offset": 0,
                "device_scope_request": device_scope_request,
                "include_pending_processing": include_pending_processing,
                "include_archive": include_archive,
                "now": now,
                "budget": budget,
            }
            if as_of is not None:
                read_kwargs["as_of"] = as_of
            reader = self._canonical.read_authoritative if authoritative else self._canonical.read
            return reader(uid, **read_kwargs)
        except (HTTPException, ListReadBudgetExhausted):
            raise
        except Exception as exc:
            raise HTTPException(status_code=503, detail="Canonical memory unavailable") from exc

    _memory_sort_key = staticmethod(memory_sort_key)

    @classmethod
    def _sort_memories(cls, memories: List[MemoryDB]) -> None:
        memories.sort(key=cls._memory_sort_key)

    @staticmethod
    def _next_historical_scan_limit(current: int, *, step: int) -> int:
        return next_historical_scan_limit(
            current,
            step=step,
            max_window=HistoricalMemoryAdapter.MAX_COMPATIBILITY_WINDOW,
        )

    @resilient_memory_read
    def read(
        self,
        uid: str,
        *,
        limit: int = 100,
        offset: int = 0,
        device_scope_request: Optional[DeviceScopeRequest] = None,
        include_pending_processing: bool = False,
        include_archive: bool = False,
        now: Optional[datetime] = None,
        budget: Optional[ListReadBudget] = None,
        max_scan_rows: Optional[int] = None,
        view: str = 'released',
        as_of: Optional[datetime] = None,
        authoritative: bool = False,
        category_filter: Optional[Set[str]] = None,
        reuse_compatibility_reads: bool = False,
    ) -> List[MemoryDB]:
        kwargs: Dict[str, Any] = dict(
            device_scope_request=device_scope_request,
            include_pending_processing=include_pending_processing,
            include_archive=include_archive,
            now=now,
            budget=budget,
            view=view,
            as_of=as_of,
            authoritative=authoritative,
        )
        if budget is not None and max_scan_rows is not None:
            budget.enable_scan_cap(max_scan_rows)
        if reuse_compatibility_reads:
            # Allocated inside the resilience attempt: a whole-operation retry
            # gets fresh evidence and every call drops it on return.
            kwargs["read_state"] = CompatibilityReadState(uid)
        if category_filter is None:
            return self._read_compatibility_window(uid, limit=limit, offset=offset, **kwargs)
        # One admission owns all internal windows and their shared budget.
        return read_category_window(
            self._read_compatibility_window,
            uid,
            limit=limit,
            offset=offset,
            category_filter=category_filter,
            max_window=HistoricalMemoryAdapter.MAX_COMPATIBILITY_WINDOW,
            **kwargs,
        )

    def _read_compatibility_window(
        self, uid: str, *, limit: int, offset: int, budget: Optional[ListReadBudget] = None, **options: Any
    ) -> List[MemoryDB]:
        """Count only source-checked memories toward both the offset and lookahead."""
        maximum = HistoricalMemoryAdapter.MAX_COMPATIBILITY_WINDOW
        offset = max(0, int(offset or 0))
        target = offset + max(1, min(int(limit or 100), maximum))
        if target > maximum:
            raise HTTPException(status_code=413, detail="Memory pagination window exceeded")

        developer_budget = budget if budget is not None and budget.route == 'developer-memories' else None
        visible: List[MemoryDB] = []
        scanned = 0
        end = target
        while True:
            take = end - scanned
            prefix = []
            try:
                rows = self._read_merged_window(
                    uid,
                    limit=take,
                    offset=scanned,
                    skip_content=max(0, offset - len(visible)),
                    budget=budget,
                    **options,
                )
                # The merge can finish after its last budget check. With no RPC
                # headroom the checkable prefix ends at the first linked row.
                if developer_budget is not None and developer_budget.remaining_seconds <= LIST_READ_MIN_RPC_SECONDS:
                    developer_budget.mark_exhausted('deadline')
                prefix = _checkable_memory_prefix(rows, budget)
                visible.extend(visible_records(uid, prefix, client=self.db_client, budget=budget))
            except ConversationMarkersUnavailable:
                if developer_budget is None:
                    raise
                # The verifier already owns retries. Never replay the scan or
                # advance past the first row with unknown visibility.
                developer_budget.mark_partial()
                for memory in prefix:
                    if any(memory_conversation_ids(memory)):
                        break
                    visible.append(memory)
                if len(visible) <= offset:
                    raise
                break
            if developer_budget is not None and len(prefix) < len(rows) and len(visible) <= offset:
                raise ConversationMarkersUnavailable()
            if len(visible) >= target or len(rows) < take or (budget is not None and budget.truncated):
                break
            if end == maximum:
                if budget is not None:
                    budget.mark_partial()
                break
            scanned = end
            end = self._next_historical_scan_limit(end, step=target - len(visible))
        return visible[offset:target]

    def _read_merged_window(
        self,
        uid: str,
        *,
        limit: int = 100,
        offset: int = 0,
        skip_content: int = 0,
        device_scope_request: Optional[DeviceScopeRequest] = None,
        include_pending_processing: bool = False,
        include_archive: bool = False,
        now: Optional[datetime] = None,
        budget: Optional[ListReadBudget] = None,
        view: str = 'released',
        as_of: Optional[datetime] = None,
        authoritative: bool = False,
        read_state: Optional[CompatibilityReadState] = None,
    ) -> List[MemoryDB]:
        bounded_limit = max(1, min(int(limit or 100), HistoricalMemoryAdapter.MAX_COMPATIBILITY_WINDOW))
        bounded_offset = max(0, int(offset or 0))
        window = bounded_offset + bounded_limit
        if window > HistoricalMemoryAdapter.MAX_COMPATIBILITY_WINDOW:
            raise HTTPException(status_code=413, detail="Memory pagination window exceeded")
        truncated = False
        # Set only when the canonical leg failed and this read continued with
        # historical rows. An empty continuation must re-raise instead of
        # looking like a complete empty account.
        canonical_unavailable: Optional[Exception] = None
        try:
            canonical_kwargs: Dict[str, Any] = {
                "limit": window,
                "offset": 0,
                "device_scope_request": device_scope_request,
                "include_pending_processing": include_pending_processing,
                "include_archive": include_archive,
                "now": now,
                "budget": budget,
            }
            if as_of is not None:
                canonical_kwargs["as_of"] = as_of
            if authoritative and budget is not None and budget.scan_cap_enabled:
                # The collection scan can otherwise spend all rows before
                # visibility checks. Keep one per candidate plus probe room.
                remaining = budget.remaining_scan_rows or 0
                budget.reserve_scan_rows(remaining - max(1, (remaining - 1) // 2))
                try:
                    canonical = self._canonical_read(uid, authoritative=True, **canonical_kwargs)
                finally:
                    budget.reserve_scan_rows(0)
            else:
                canonical = self._canonical_read(uid, authoritative=authoritative, **canonical_kwargs)
        except ListReadBudgetExhausted:
            if authoritative:
                raise
            # The canonical keyset stopped on the shared request budget. Keep
            # merging historical rows through its own budgeted reader; that
            # reader stops on the same budget instead of streaming the canonical
            # collection.
            canonical = []
        except MemoryBackingStoreUnavailable as exc:
            if authoritative or exc.stream != "canonical":
                raise
            logger.warning(
                "canonical list keyset unavailable; merging historical rows only detail=%s",
                exc.detail,
            )
            canonical_unavailable = exc
            canonical = []
        except HTTPException as exc:
            if authoritative or exc.status_code != 503 or exc.detail != "Canonical memory unavailable":
                raise
            logger.warning("canonical list keyset unavailable; merging historical rows only")
            canonical_unavailable = exc
            canonical = []
        if authoritative and budget is not None and budget.scan_cap_enabled and budget.truncated:
            MEMORY_UNIVERSAL_READ_ORIGIN_TOTAL.labels(origin="canonical").inc(len(canonical))
            return canonical[bounded_offset : bounded_offset + bounded_limit]
        canonical_ids = {memory.id for memory in canonical}
        # Adaptive historical scan: a suppressed newest-first prefix must not
        # hide later visible historical rows that belong in this merged page.
        historical_limit = window
        historical: List[HistoricalMemoryRecord] = []
        merged: List[MemoryDB] = list(canonical)
        identity_suppressed = 0
        state_suppressed = 0
        historical_kept = 0
        # Each expansion round rescans the same newest-first prefix with a
        # larger limit, so an uncached status lookup pays for every earlier
        # round again: a fully suppressed account at window=500 issued 275
        # batch gets over 55,000 documents for one page and took the request
        # past the 30s edge timeout. Canonical status is a stable read within
        # one request, so ask for each memory id exactly once.
        statuses: Dict[str, MemoryItemStatus] = read_state.statuses if read_state is not None else {}
        status_ids_read: Set[str] = read_state.status_ids_read if read_state is not None else set()
        kept_stub_ids: Set[str] = set()
        try:
            while True:
                if authoritative and budget is not None and budget.scan_cap_enabled:
                    remaining_scan_rows = budget.remaining_scan_rows or 0
                    # The historical index has two ordered windows. Reserve
                    # three reads per candidate for status (item + override)
                    # and later hydration, then let the index spend the rest.
                    # This keeps both windows complete for pages that fit
                    # under the aggregate cap without a fixed stage fraction.
                    candidate_capacity = min(bounded_limit, remaining_scan_rows // 5)
                    index_allowance = min(remaining_scan_rows, candidate_capacity * 2)
                    budget.reserve_scan_rows(remaining_scan_rows - index_allowance)
                try:
                    historical = self.history.read(
                        uid,
                        limit=historical_limit,
                        offset=0,
                        device_scope_request=device_scope_request,
                        hydrate=False,
                        budget=budget,
                        **({"index_state": read_state.index} if read_state is not None else {}),
                    )
                finally:
                    if budget is not None and budget.scan_cap_enabled:
                        budget.reserve_scan_rows(0)
                if authoritative and budget is not None and budget.scan_cap_reached:
                    merged = list(canonical)
                    truncated = True
                    break
                if authoritative and budget is not None:
                    budget.check()
                merged = list(canonical)
                identity_suppressed = 0
                state_suppressed = 0
                historical_kept = 0
                kept_stub_ids = set()
                unread_ids = [
                    record.memory.id
                    for record in historical
                    if record.memory.id and record.memory.id not in status_ids_read
                ]
                status_read_ids = unread_ids
                if authoritative and budget is not None and budget.scan_cap_enabled:
                    # The supported get_all path checks each id in at most two
                    # collections (canonical item, then override when missing).
                    # Spend the actual post-index allowance on those checks;
                    # hydration uses whatever remains after status verification.
                    status_allowance = budget.available_scan_rows or 0
                    status_read_ids = unread_ids[: status_allowance // 2]
                    if len(status_read_ids) < len(unread_ids):
                        budget.mark_scan_truncated()
                try:
                    if status_read_ids:
                        statuses.update(self.canonical_statuses(uid, status_read_ids, budget=budget))
                        status_ids_read.update(status_read_ids)
                finally:
                    if budget is not None and budget.scan_cap_enabled:
                        budget.reserve_scan_rows(0)
                if authoritative and budget is not None and budget.scan_cap_reached:
                    merged = list(canonical)
                    truncated = True
                    break
                for record in historical:
                    if record.memory.id in canonical_ids:
                        identity_suppressed += 1
                        continue
                    if record.memory.id not in status_ids_read:
                        continue
                    if statuses.get(record.memory.id) in {
                        MemoryItemStatus.active,
                        MemoryItemStatus.tombstoned,
                        MemoryItemStatus.hidden,
                        MemoryItemStatus.superseded,
                    }:
                        state_suppressed += 1
                        continue
                    merged.append(record.memory)
                    historical_kept += 1
                    if not record.hydrated:
                        kept_stub_ids.add(record.memory.id)
                self._sort_memories(merged)

                historical_exhausted = len(historical) < historical_limit
                at_max_window = historical_limit >= HistoricalMemoryAdapter.MAX_COMPATIBILITY_WINDOW
                if historical_exhausted or at_max_window:
                    break

                if len(merged) < window:
                    missing = window - len(merged)
                    historical_limit = self._next_historical_scan_limit(
                        historical_limit,
                        step=max(missing, bounded_limit),
                    )
                    continue

                # Page is full, but the oldest scanned historical row may still be
                # newer than the cutoff. Further visible rows could then belong in
                # the page, so keep expanding within the compatibility window.
                cutoff = merged[window - 1]
                oldest_scanned = historical[-1].memory
                if self._memory_sort_key(oldest_scanned) >= self._memory_sort_key(cutoff):
                    break
                historical_limit = self._next_historical_scan_limit(
                    historical_limit,
                    step=max(bounded_limit, window),
                )
        except ListReadBudgetExhausted as exc:
            if authoritative and exc.reason != 'scan_cap':
                raise
            # Keep only rows whose authority was fully established. In an
            # authoritative search, an exhausted scan cap may interrupt a
            # status lookup, so legacy rows without a completed status check
            # cannot join the page.
            if authoritative:
                merged = list(canonical)
            truncated = True

        if canonical_unavailable is not None and historical_kept == 0 and not canonical:
            # No historical rows and no canonical prefix. A bare [] here is a
            # false-complete empty account (#11831 follow-up).
            raise canonical_unavailable

        # Emit telemetry once for the final scan only — retries must not
        # double-count origin or suppression counters.
        MEMORY_UNIVERSAL_READ_ORIGIN_TOTAL.labels(origin="canonical").inc(len(canonical))
        MEMORY_UNIVERSAL_READ_ORIGIN_TOTAL.labels(origin="historical").inc(historical_kept)
        if identity_suppressed:
            MEMORY_HISTORICAL_SUPPRESSION_TOTAL.labels(reason="canonical_identity").inc(identity_suppressed)
        if state_suppressed:
            MEMORY_HISTORICAL_SUPPRESSION_TOTAL.labels(reason="canonical_state").inc(state_suppressed)
        page = merged[bounded_offset : bounded_offset + bounded_limit]
        if truncated and canonical_unavailable is None:
            # The request budget died before content was known. Do not ship
            # empty stubs as if they were a finished page.
            page = [memory for memory in page if memory.id not in kept_stub_ids]
        elif kept_stub_ids:
            # Hydrate while the budget can still be charged. Marking it
            # exhausted first makes the next charge raise even when documents
            # and time remain, and the route then 500s instead of returning
            # this page.
            try:
                # The index omits sources. Only skip content reads for the
                # offset when a fresh probe proves no sources are removed.
                skipped_stubs = {row.id for row in page[:skip_content]} & kept_stub_ids
                if skipped_stubs and not has_markers(uid, client=self.db_client, budget=budget):
                    kept_stub_ids -= skipped_stubs
                page = self._hydrate_merged_historical_stubs(uid, page, kept_stub_ids, budget=budget)
            except ListReadBudgetExhausted:
                # Nothing fetched survived. Drop the empty stubs. Rows already
                # on the page stay, and the budget flag below keeps the page
                # truncated rather than raising after content exists.
                page = [memory for memory in page if memory.id not in kept_stub_ids]
        if canonical_unavailable is not None and budget is not None and not budget.truncated:
            # Canonical is missing, so the route must not present this page as
            # a complete account. Hydration has already run.
            budget.mark_exhausted('documents')
        return page

    def _hydrate_merged_historical_stubs(
        self,
        uid: str,
        page: List[MemoryDB],
        stub_ids: Set[str],
        budget: Optional[ListReadBudget] = None,
    ) -> List[MemoryDB]:
        """Replace mixed-list historical stubs with decrypted documents.

        ``stub_ids`` must be ids that were actually appended from historical,
        not the suppressed prefix. Migrated memories share ids across stores;
        hydrating every historical stub id would replace (or drop) the
        canonical row that already won identity suppression.
        """
        page_stub_ids = [memory.id for memory in page if memory.id in stub_ids]
        if not page_stub_ids:
            return page
        hydrated_records = self.history.hydrate_records(
            uid,
            [
                HistoricalMemoryRecord(
                    memory=memory,
                    locator=MemoryLocator(uid=uid, origin="legacy", physical_id=memory.id),
                    hydrated=False,
                )
                for memory in page
                if memory.id in stub_ids
            ],
            budget=budget,
        )
        by_id = {record.memory.id: record.memory for record in hydrated_records}
        hydrated_page: List[MemoryDB] = []
        for memory in page:
            if memory.id not in stub_ids:
                hydrated_page.append(memory)
                continue
            replacement = by_id.get(memory.id)
            if replacement is not None:
                hydrated_page.append(replacement)
        return hydrated_page

    @classmethod
    def _datetime_to_us(cls, value: datetime) -> int:
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        else:
            value = value.astimezone(timezone.utc)
        # Exact UTC microsecond key — avoid float timestamp truncation.
        epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
        delta = value - epoch
        return delta.days * 86_400_000_000 + delta.seconds * 1_000_000 + delta.microseconds

    @classmethod
    def _us_to_datetime(cls, updated_at_us: int) -> datetime:
        seconds, micro = divmod(max(0, int(updated_at_us)), 1_000_000)
        return datetime.fromtimestamp(seconds, tz=timezone.utc).replace(microsecond=micro)

    @classmethod
    def memory_keyset(cls, memory: MemoryDB) -> StreamKeyset:
        value = getattr(memory, "updated_at", None) or getattr(memory, "created_at", None)
        if value is None:
            updated_at_us = 0
        else:
            updated_at_us = max(0, cls._datetime_to_us(value))
        return StreamKeyset(updated_at_us=updated_at_us, memory_id=memory.id)

    @classmethod
    def scan_cursor_to_stream_keyset(cls, scan_cursor: CanonicalScanCursor) -> StreamKeyset:
        updated_at, memory_id = scan_cursor
        return StreamKeyset(
            updated_at_us=max(0, cls._datetime_to_us(updated_at)),
            memory_id=memory_id,
        )

    @classmethod
    def stream_keyset_to_scan_cursor(cls, keyset: StreamKeyset) -> CanonicalScanCursor:
        return (
            cls._us_to_datetime(keyset.updated_at_us),
            keyset.memory_id,
        )

    @classmethod
    def keyset_sort_key(cls, keyset: StreamKeyset) -> Tuple[int, str]:
        # Newest-first public order mirrored as (-updated_at_us, memory_id).
        return (-keyset.updated_at_us, keyset.memory_id)

    @classmethod
    def memory_cursor_sort_key(cls, memory: MemoryDB) -> Tuple[int, str]:
        return cls.keyset_sort_key(cls.memory_keyset(memory))

    def historical_suppression_reason(
        self,
        memory_id: str,
        *,
        statuses: Dict[str, MemoryItemStatus],
    ) -> Optional[str]:
        """Classify historical suppression from batched canonical status alone.

        Active canonical authority is ``canonical_identity``; terminal/hidden
        ownership states are ``canonical_state``. A full visible-ID set is not
        required — ``canonical_statuses`` already distinguishes identity.
        """
        status = statuses.get(memory_id)
        if status == MemoryItemStatus.active:
            return "canonical_identity"
        if status in {
            MemoryItemStatus.tombstoned,
            MemoryItemStatus.hidden,
            MemoryItemStatus.superseded,
        }:
            return "canonical_state"
        return None

    @resilient_memory_read
    def read_mcp_filtered(
        self, uid: str, *, filters: Dict[str, Any], budget: Optional[ListReadBudget] = None, max_candidates: int = 5000
    ) -> Tuple[List[Dict[str, Any]], int]:
        """Complete bounded MCP candidate read under the universal row policies."""
        rows, count = collect_filtered_mcp_memories(
            self, uid, filters=filters, budget=budget, max_candidates=max_candidates
        )
        return visible_records(uid, rows, client=self.db_client, budget=budget), count

    @resilient_memory_read
    def read_page(
        self,
        uid: str,
        *,
        limit: int = 100,
        cursor: Optional[str] = None,
        device_scope_request: Optional[DeviceScopeRequest] = None,
        include_pending_processing: bool = False,
        include_archive: bool = False,
        now: Optional[datetime] = None,
        request_budget: Optional[ListReadBudget] = None,
        view: str = 'released',
        as_of: Optional[datetime] = None,
    ) -> UniversalMemoryListPage:
        """Merge bounded canonical/historical keysets under signed scope/archive claims.
        Suppressed rows advance without emission; legacy offset paging stays on read.
        Canonical continuation never reloads the full set.
        """
        sort_key = (
            window_sort_key
            if firestore_read_levers.lever_enabled('memory_list_index_window', uid)
            else self.memory_cursor_sort_key
        )
        bounded_limit = max(1, min(int(limit or 100), HistoricalMemoryAdapter.MAX_PAGE_SIZE))
        temporal_view = 'released'
        # ``as_of`` is an explicit traversal anchor.  ``now`` remains the
        # evaluation clock for callers that do not opt into a stable snapshot;
        # it is intentionally not smuggled into a cursor clients cannot echo.
        temporal_as_of = as_of
        temporal_as_of_iso = temporal_as_of.isoformat() if temporal_as_of is not None else None
        temporal_clock = temporal_as_of or now or datetime.now(timezone.utc)
        device_scope = device_scope_request.device_scope if device_scope_request is not None else "all"
        client_device_id = device_scope_request.client_device_id if device_scope_request is not None else None
        if cursor:
            cursor_parts = cursor.split('.')
            if len(cursor_parts) != 3 or cursor_parts[0] != 'uml':
                raise HTTPException(status_code=400, detail="invalid_or_stale_cursor:malformed_cursor")
        try:
            secret = cursor_secret()
        except UniversalListCursorError as exc:
            raise MemoryBackingStoreUnavailable("Memory cursor unavailable", stream="cursor") from exc

        if cursor:
            try:
                claims = decode_universal_list_cursor(
                    cursor,
                    uid=uid,
                    include_archive=include_archive,
                    include_pending_processing=include_pending_processing,
                    device_scope=device_scope,
                    client_device_id=client_device_id,
                    secret=secret,
                    view=temporal_view,
                    as_of=temporal_as_of_iso,
                )
            except UniversalListCursorError as exc:
                raise HTTPException(status_code=400, detail=f"invalid_or_stale_cursor:{exc.reason}") from exc
            state = claims.state
            if firestore_read_levers.lever_enabled('memory_list_index_window', uid):
                try:
                    validate_window_cursors(state, uid)
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail='invalid_or_stale_cursor:index_window') from exc
            if temporal_as_of is None and state.as_of:
                try:
                    temporal_as_of = datetime.fromisoformat(state.as_of)
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail="invalid_or_stale_cursor:malformed_cursor") from exc
                temporal_as_of_iso = temporal_as_of.isoformat()
                temporal_clock = temporal_as_of
        else:
            state = UniversalListCursorState(
                uid=uid,
                include_archive=bool(include_archive),
                include_pending_processing=bool(include_pending_processing),
                device_scope=device_scope,
                client_device_id=client_device_id,
                canonical=None,
                canonical_scan=None,
                historical=None,
                historical_updated_scan=None,
                historical_created_scan=None,
                canonical_exhausted=False,
                historical_updated_exhausted=False,
                historical_created_exhausted=False,
                view=temporal_view,
                as_of=temporal_as_of_iso,
            )
        # One budget per request, shared by both streams: the cost that has to
        # stay bounded is the total skipped-row walk behind a single page. When
        # the route shares a request ListReadBudget (#11831), the walk charges
        # that budget too, every chunk RPC runs under its per-RPC timeout, and
        # parent exhaustion truncates the page instead of 503-ing.
        budget = _ScanRowBudget(parent=request_budget)
        canonical = _CanonicalCursorStream(
            service=self,
            uid=uid,
            emitted=state.canonical,
            scan=state.canonical_scan,
            exhausted=state.canonical_exhausted,
            device_scope_request=device_scope_request,
            include_pending_processing=include_pending_processing,
            include_archive=include_archive,
            now=temporal_clock,
            view=temporal_view,
            as_of=temporal_as_of,
            page_limit=bounded_limit,
            budget=budget,
            rpc_budget=request_budget,
        )
        historical = _HistoricalCursorStream(
            service=self,
            uid=uid,
            after=state.historical,
            updated_scan=state.historical_updated_scan,
            created_scan=state.historical_created_scan,
            updated_exhausted=state.historical_updated_exhausted,
            created_exhausted=state.historical_created_exhausted,
            device_scope_request=device_scope_request,
            page_limit=bounded_limit,
            budget=budget,
            rpc_budget=request_budget,
        )

        page: List[MemoryDB] = []
        canonical_kept = 0
        historical_kept = 0
        truncated = False
        window_limited = False
        canonical_error: Optional[MemoryBackingStoreUnavailable] = None

        with batch_canonical_expiry_observations():
            try:
                while len(page) < bounded_limit:
                    canonical_memory = None
                    if canonical_error is None:
                        try:
                            canonical_memory = canonical.peek()
                        except ListReadBudgetExhausted:
                            truncated = True
                            break
                        except MemoryBackingStoreUnavailable as exc:
                            if exc.detail == MEMORY_LIST_SCAN_BUDGET_DETAIL:
                                # Serve the prefix already walked. Restarting
                                # through the offset reader streams the whole
                                # canonical collection and returns an empty 200.
                                truncated = True
                                break
                            if exc.stream != "canonical":
                                raise
                            canonical_error = exc
                            logger.warning(
                                "canonical list keyset unavailable during page merge; "
                                "continuing with historical keyset detail=%s",
                                exc.detail,
                            )
                    try:
                        historical_memory = historical.peek()
                    except MemoryIndexWindowLimit as exc:
                        # Canonical heads newer than every unseen historical
                        # row remain safe after this request's raw windows end.
                        if (
                            canonical_memory is None
                            or exc.lower_bound is None
                            or window_sort_key(canonical_memory) > exc.lower_bound
                        ):
                            window_limited = True
                            break
                        historical_memory = None
                    except ListReadBudgetExhausted:
                        truncated = True
                        break
                    except MemoryBackingStoreUnavailable as exc:
                        if exc.detail == MEMORY_LIST_SCAN_BUDGET_DETAIL:
                            truncated = True
                            break
                        # Historical keyset failure still propagates so the
                        # route can serve the budgeted historical index. That
                        # fallback must not full-scan canonical rows.
                        raise
                    if canonical_memory is None and historical_memory is None:
                        break
                    take_canonical = historical_memory is None or (
                        canonical_memory is not None and sort_key(canonical_memory) <= sort_key(historical_memory)
                    )
                    if take_canonical:
                        assert canonical_memory is not None
                        accepted = True
                        if accepted:
                            page.append(canonical_memory)
                        canonical.consume()
                        if accepted:
                            canonical_kept += 1
                        continue
                    assert historical_memory is not None
                    accepted = True
                    if accepted:
                        page.append(historical_memory)
                    historical.consume()
                    if accepted:
                        historical_kept += 1
            except ListReadBudgetExhausted:
                # The request budget ended the scan mid-merge. Items already
                # merged are an honest newest-first prefix, but the cursor
                # state does not cover every consumed scan position — no
                # continuation cursor.
                truncated = True

        if canonical_error is not None and not page:
            raise canonical_error
        if canonical_error is not None:
            truncated = True

        MEMORY_UNIVERSAL_READ_ORIGIN_TOTAL.labels(origin="canonical").inc(canonical_kept)
        MEMORY_UNIVERSAL_READ_ORIGIN_TOTAL.labels(origin="historical").inc(historical_kept)
        if historical.identity_suppressed:
            MEMORY_HISTORICAL_SUPPRESSION_TOTAL.labels(reason="canonical_identity").inc(historical.identity_suppressed)
        if historical.state_suppressed:
            MEMORY_HISTORICAL_SUPPRESSION_TOTAL.labels(reason="canonical_state").inc(historical.state_suppressed)

        # Continuation lookahead and cursor-state reads fetch the next chunk.
        # Budget exhaustion there must keep the rows already accepted instead
        # of raising into the route, which would replace them with an empty
        # truncated response.
        next_cursor = None
        if not truncated:
            try:
                try:
                    has_more = window_limited or canonical.peek() is not None or historical.peek() is not None
                except MemoryIndexWindowLimit:
                    has_more = True
                if has_more:
                    next_state = UniversalListCursorState(
                        uid=uid,
                        include_archive=bool(include_archive),
                        include_pending_processing=bool(include_pending_processing),
                        device_scope=device_scope,
                        client_device_id=client_device_id,
                        canonical=canonical.emitted_keyset,
                        canonical_scan=canonical.scan_keyset,
                        historical=historical.consumed_keyset,
                        historical_updated_scan=historical.updated_scan_keyset,
                        historical_created_scan=historical.created_scan_keyset,
                        canonical_exhausted=canonical.exhausted and canonical.peek() is None,
                        historical_updated_exhausted=historical.updated_exhausted,
                        historical_created_exhausted=historical.created_exhausted,
                        view=temporal_view,
                        as_of=temporal_as_of_iso,
                    )
                    next_cursor = encode_universal_list_cursor(next_state, secret=secret)
            except ListReadBudgetExhausted:
                truncated = True
                next_cursor = None
            except MemoryBackingStoreUnavailable as exc:
                if exc.detail != MEMORY_LIST_SCAN_BUDGET_DETAIL:
                    raise
                truncated = True
                next_cursor = None
        prefix = _checkable_memory_prefix(page, request_budget)
        if len(prefix) < len(page):
            # The merged cursor includes rows we could not check.
            next_cursor = None
            truncated = True
        page = visible_records(uid, prefix, client=self.db_client, budget=request_budget)
        return UniversalMemoryListPage(memories=page, next_cursor=next_cursor, truncated=truncated)

    def read_pinned(
        self,
        uid: str,
        memory_system: MemorySystem,
        limit: int = 100,
        offset: int = 0,
        *,
        device_scope_request: Optional[DeviceScopeRequest] = None,
        include_pending_processing: bool = False,
        include_archive: bool = False,
        now: Optional[datetime] = None,
    ) -> List[MemoryDB]:
        # The pin is a released compatibility argument, never a product selector.
        del memory_system
        return self.read(
            uid,
            limit=limit,
            offset=offset,
            device_scope_request=device_scope_request,
            include_pending_processing=include_pending_processing,
            include_archive=include_archive,
            now=now,
        )

    def fetch(
        self,
        uid: str,
        memory_id: str,
        *,
        device_scope_request: Optional[DeviceScopeRequest] = None,
        budget: Optional[ListReadBudget] = None,
        canonical_absent: bool = False,
    ) -> MemoryDB:
        budget_kwargs: Dict[str, Any] = {"budget": budget} if budget is not None else {}
        item = None
        if not canonical_absent:
            try:
                item = read_canonical_memory_item(uid, memory_id, db_client=self.db_client, **budget_kwargs)
            except ListReadBudgetExhausted:
                raise
            except Exception as exc:
                raise HTTPException(status_code=503, detail="Canonical memory unavailable") from exc
        if item is not None:
            if (
                device_scope_request is not None
                and device_scope_request.device_scope in {"current", "explicit"}
                and not memory_matches_device(item, device_scope_request.client_device_id or "")
            ):
                raise HTTPException(status_code=404, detail="Memory not found")
            memory = memory_item_to_memorydb(item)
            if not visible_records(uid, [memory], client=self.db_client, budget=budget):
                raise HTTPException(status_code=404, detail="Memory not found")
            if memory.is_locked:
                raise HTTPException(status_code=402, detail="A paid plan is required to access this memory.")
            return memory
        status = self._canonical_status(uid, memory_id, canonical_absent=canonical_absent, **budget_kwargs)
        if status is not None:
            raise HTTPException(status_code=404, detail="Memory not found")
        record = self.history.get(uid, memory_id, **budget_kwargs)
        if record is None or not visible_records(uid, [record.memory], client=self.db_client, budget=budget):
            raise HTTPException(status_code=404, detail="Memory not found")
        if record.memory.is_locked:
            raise HTTPException(status_code=402, detail="A paid plan is required to access this memory.")
        if not HistoricalMemoryAdapter.matches_device(record, device_scope_request):
            raise HTTPException(status_code=404, detail="Memory not found")
        return record.memory

    @resilient_memory_read
    def search(
        self,
        uid: str,
        query: str,
        *,
        limit: int = 5,
        candidate_limit: Optional[int] = None,
        device_scope_request: Optional[DeviceScopeRequest] = None,
        canonical_item_filter: Optional[Callable[[MemoryItem], bool]] = None,
        result_filter: Optional[Callable[[MemoryDB], bool]] = None,
        ledger_kinds: Optional[Collection[str]] = None,
        view: str = 'released',
        as_of: Optional[datetime] = None,
        vector_only: bool = False,
        budget: Optional[ListReadBudget] = None,
        single_attempt: bool = False,
        owner_summary: bool = False,
        similarity_ranked: bool = False,
    ) -> List[MemorySearchMatch]:
        capped = max(1, min(int(limit or 5), 20))
        # Default 3× oversample so dedup/canonical suppression still yields `limit` hits.
        # Callers that already over-fetch (e.g. timeframe-scoped chat) pass candidate_limit.
        candidate_cap = max(
            capped,
            min(int(candidate_limit if candidate_limit is not None else capped * 3), 60),
        )
        try:
            canonical_kwargs: Dict[str, Any] = {
                "limit": candidate_cap,
                "device_scope_request": device_scope_request,
                "item_filter": canonical_item_filter,
            }
            if budget is not None:
                budget.check()
            if owner_summary:
                canonical_kwargs["owner_summary"] = True
            if similarity_ranked:
                canonical_kwargs["similarity_ranked"] = True
            if vector_only:
                canonical_kwargs.update(vector_only=True, budget=budget)
            if ledger_kinds is not None:
                canonical_kwargs["ledger_kinds"] = ledger_kinds
            canonical = self._canonical.search(
                uid,
                query,
                **canonical_kwargs,
            )
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=503, detail="Canonical memory search unavailable") from exc
        vector_history = os.getenv("MEMORY_HISTORICAL_SEARCH_ENABLED", "").strip().lower() == "on"
        history_eligible = ledger_kinds is None and (not vector_only or owner_summary)
        historical: List[MemorySearchMatch] = []
        if history_eligible and vector_history:
            historical_options: Dict[str, Any] = {}
            if owner_summary and budget is not None:
                historical_options.update(budget=budget, owner_summary=True)
            historical = self.history.search(
                uid, query, limit=candidate_cap, device_scope_request=device_scope_request, **historical_options
            )
        by_id: Dict[str, MemorySearchMatch] = {}
        for match in canonical:
            by_id[match.memory.id] = match
        historical_ids = [match.memory.id for match in historical if match.memory.id not in by_id]
        historical_statuses = (
            self.canonical_statuses(
                uid, historical_ids, **({'budget': budget} if owner_summary and budget is not None else {})
            )
            if historical_ids
            else {}
        )
        if budget is not None:
            budget.check()
        for match in historical:
            if match.memory.id in by_id:
                continue
            if historical_statuses.get(match.memory.id) is not None:
                continue
            by_id[match.memory.id] = match

        results = [match for match in by_id.values() if result_filter is None or result_filter(match.memory)]

        def timestamp(match: MemorySearchMatch) -> float:
            value = getattr(match.memory, "updated_at", None) or getattr(match.memory, "created_at", None)
            if value is None:
                return float("-inf")
            if value.tzinfo is None:
                value = value.replace(tzinfo=timezone.utc)
            return value.timestamp()

        results.sort(key=lambda match: (-float(match.score), -timestamp(match), match.memory.id))
        results = visible_records(
            uid, results[:capped], client=self.db_client, budget=budget or mcp_keyword_budget.get()
        )
        matcher = _memory_word_matcher(query) if history_eligible and not vector_history else None
        budget = budget or mcp_keyword_budget.get()
        if matcher is None:
            return results
        if budget is not None and budget.remaining_seconds <= 4 * LIST_READ_MIN_RPC_SECONDS:
            mark_search_incomplete()
            return results
        budget = budget or ListReadBudget.for_request(None, route='historical-search')
        outcome, window = HistoricalKeywordSearchOutcome.ERROR, 'unknown'
        source_allowance = (
            budget.remaining_documents if budget.strict_documents else memories_db.HISTORICAL_SEARCH_WINDOW
        )
        read_before = budget.docs_scanned
        try:
            rows = memory_store_read(
                memories_db.recent_search_memories, uid, budget=budget, firestore_client=self.db_client
            )
            if len(rows) < source_allowance or source_allowance >= memories_db.HISTORICAL_SEARCH_WINDOW:
                window = str(len(rows) == memories_db.HISTORICAL_SEARCH_WINDOW).lower()
            # Count documents, not rows: hidden ones fill the window without being returned.
            if budget.docs_scanned - read_before >= min(source_allowance, memories_db.HISTORICAL_SEARCH_WINDOW):
                mark_search_incomplete()
            candidates = []
            phrase = query.strip().lower()
            for raw in rows:
                # archive_requires_explicit_query: owner summaries may search all tiers.
                if not owner_summary and any(
                    raw.get(key) == MemoryTier.archive for key in ('memory_tier', 'tier', 'layer')
                ):
                    continue
                record = self.history.searchable_record(uid, raw, device_scope_request, check_deleted=True)
                if record is None or record.memory.id in by_id or (result_filter and not result_filter(record.memory)):
                    continue
                content = record.memory.content.lower()
                if matcher(content):
                    candidates.append(MemorySearchMatch(record.memory, float(phrase in content)))
            candidates = sorted(candidates, key=lambda match: -match.score)[:10]
            ids = [match.memory.id for match in candidates]
            pairs = {key: legacy_backfill_memory_id(uid=uid, legacy_memory_id=key) for key in ids}
            statuses = self._canonical_statuses_by_query(
                uid, list(dict.fromkeys((*pairs, *pairs.values()))), budget=budget, search_receipts=True
            )
            masked = set(statuses).union(by_id)
            hits = [m for m in candidates if m.memory.id not in masked and pairs[m.memory.id] not in masked]
            canonical_count = len(results)
            if hits and hits[0].score and canonical_count == capped:
                canonical_count -= 1
            returned = visible_records(uid, hits[: capped - canonical_count], client=self.db_client, budget=budget)
            outcome = (
                HistoricalKeywordSearchOutcome.MATCH
                if returned
                else HistoricalKeywordSearchOutcome.NO_MATCH if rows else HistoricalKeywordSearchOutcome.EMPTY
            )
            return results[:canonical_count] + returned
        except Exception:
            # Keep the canonical page. A failed scan cannot authorize historical hits.
            mark_search_incomplete()
            record_fallback(
                component='firestore_read',
                from_mode='historical_keyword_search',
                to_mode='canonical_search',
                reason=FallbackReason.UNAVAILABLE,
                outcome='degraded',
                log=logger,
            )
            return results
        finally:
            HISTORICAL_KEYWORD_SEARCHES.labels(
                outcome=reason_label(ReasonFamily.HISTORICAL_KEYWORD_SEARCH, outcome, HistoricalKeywordSearchOutcome),
                window_full=window,
            ).inc()

    @staticmethod
    def _is_ledger_history_item(item: MemoryItem, row: MemoryDB) -> bool:
        """Compatibility wrapper for callers that patch the legacy seam."""

        return is_ledger_history_item(item, row)

    def read_ledger_history_page(
        self,
        uid: str,
        *,
        limit: int = 100,
        offset: int = 0,
        start_after: Optional[Tuple[datetime, str]] = None,
        budget: Optional[ListReadBudget] = None,
    ) -> LedgerHistoryPage:
        """Read a bounded canonical history window with truncation truth.

        This is deliberately separate from ``read``: default product reads
        must continue to hide rejected and closed facts.  The history seam is
        for a user's review/history surfaces and admits only canonical ledger
        rows that are explicitly rejected, no longer current, or preserved
        with ``legacy_migration`` provenance. It never exposes arbitrary
        passive rows, tombstoned/hidden rows, or the legacy
        ``users/{uid}/memories`` collection.
        """

        bounded_limit = max(1, min(int(limit or 100), 500))
        bounded_offset = max(0, int(offset or 0))
        window = bounded_offset + bounded_limit
        if window > HistoricalMemoryAdapter.MAX_COMPATIBILITY_WINDOW:
            raise HTTPException(status_code=413, detail="Ledger history pagination window exceeded")
        projected_items: List[Tuple[MemoryItem, MemoryDB]] = []
        scanned_count = 0
        truncated = False
        scan_limit = MAX_LEDGER_HISTORY_PROVIDER_WINDOW + 1
        last_scanned: Optional[Tuple[datetime, str]] = None
        try:
            provider_kwargs: Dict[str, Any] = {
                'db_client': self.db_client,
                'limit': scan_limit,
                'budget': budget,
            }
            if start_after is not None:
                provider_kwargs['start_after'] = start_after
            for item in iter_authoritative_product_memory_items_newest_first(uid, **provider_kwargs):
                scanned_count += 1
                # The final provider row is a sentinel proving that another
                # bounded page exists; it is not emitted in this page. The
                # continuation key must stay BEFORE the sentinel so the next
                # keyset page rescans it — a cursor after the sentinel would
                # silently skip that row forever.
                if scanned_count >= scan_limit:
                    break
                last_scanned = (item.updated_at, item.memory_id)
                row = memory_item_to_memorydb(item)
                if self._is_ledger_history_item(item, row):
                    projected_items.append((item, row))
        except ListReadBudgetExhausted:
            truncated = True
        except Exception as exc:
            raise HTTPException(status_code=503, detail="Canonical memory unavailable") from exc

        # The extra provider row is a sentinel. A full window is conservatively
        # partial even when it happens to contain exactly 501 rows.
        truncated = truncated or scanned_count >= scan_limit
        projected_items.sort(key=lambda pair: (-pair[0].updated_at.timestamp(), pair[0].memory_id))
        page_items = projected_items[bounded_offset:window]
        next_start_after = last_scanned if truncated else None
        if len(projected_items) > window:
            # ``limit`` stopped this page inside the provider window, so more
            # history follows it. Resume after the last returned row; resuming
            # after the window would skip the window's remaining history rows.
            last_item = page_items[-1][0]
            next_start_after = (last_item.updated_at, last_item.memory_id)
            truncated = True
        return LedgerHistoryPage(
            memories=tuple(visible_records(uid, [row for _, row in page_items], client=self.db_client, budget=budget)),
            truncated=truncated,
            scanned_count=scanned_count,
            next_start_after=next_start_after,
        )

    def read_ledger_history(
        self,
        uid: str,
        *,
        limit: int = 100,
        offset: int = 0,
        budget: Optional[ListReadBudget] = None,
    ) -> List[MemoryDB]:
        """Compatibility list wrapper over :meth:`read_ledger_history_page`."""

        return list(self.read_ledger_history_page(uid, limit=limit, offset=offset, budget=budget).memories)

    def search_ledger_history_page(
        self,
        uid: str,
        query: str,
        *,
        limit: int = 20,
        offset: int = 0,
        include_rejected: bool = False,
        budget: Optional[ListReadBudget] = None,
    ) -> LedgerHistorySearchPage:
        """Search one bounded canonical history provider window.

        This is intentionally a deterministic local ranking over the
        authoritative canonical window. It does not consult legacy vectors or
        claim exhaustive historical retrieval; callers must surface
        ``truncated`` when the provider window or request budget is incomplete.
        Offset pagination is deterministic for one live provider snapshot, but
        concurrent history changes may shift later offsets and must be disclosed
        by interactive callers.
        """

        normalized_query = " ".join((query or "").split()).casefold()
        terms = tuple(dict.fromkeys(_LEDGER_QUERY_TOKEN_RE.findall(normalized_query)))
        if not terms:
            raise ValueError("historical ledger query must contain a searchable token")
        bounded_limit = max(1, min(int(limit or 20), 20))
        bounded_offset = max(0, int(offset or 0))
        if bounded_offset + bounded_limit > MAX_LEDGER_HISTORY_PROVIDER_WINDOW:
            raise HTTPException(status_code=413, detail="Ledger history search pagination window exceeded")
        page = self.read_ledger_history_page(
            uid,
            limit=MAX_LEDGER_HISTORY_PROVIDER_WINDOW,
            offset=0,
            budget=budget,
        )
        matches: List[MemorySearchMatch] = []
        for memory in page.memories:
            if memory.kind != MemoryKind.fact:
                continue
            if memory.user_review is False and not include_rejected:
                continue
            try:
                arguments_text = json.dumps(memory.arguments, sort_keys=True, default=str)[:4000]
            except (TypeError, ValueError):
                arguments_text = ""
            searchable = " ".join(
                value
                for value in (memory.content, memory.body, memory.slot, memory.subject_entity_id, arguments_text)
                if isinstance(value, str) and value.strip()
            ).casefold()
            tokens = set(_LEDGER_QUERY_TOKEN_RE.findall(searchable))
            matched = sum(term in tokens for term in terms)
            if not matched:
                continue
            matches.append(MemorySearchMatch(memory=memory, score=matched / len(terms)))

        def sort_key(match: MemorySearchMatch) -> Tuple[float, float, str]:
            value = match.memory.updated_at or match.memory.created_at
            if value.tzinfo is None:
                value = value.replace(tzinfo=timezone.utc)
            return (-match.score, -value.timestamp(), match.memory.id)

        matches.sort(key=sort_key)
        page_end = bounded_offset + bounded_limit
        selected = matches[bounded_offset:page_end]
        next_offset = page_end if page_end < len(matches) else None
        return LedgerHistorySearchPage(
            matches=tuple(selected),
            truncated=page.truncated or next_offset is not None,
            scanned_count=page.scanned_count,
            next_offset=next_offset,
        )

    def search_mcp(
        self,
        uid: str,
        query: str,
        *,
        limit: int = 5,
        project_fields: Callable[[Dict[str, Any]], Dict[str, Any]] = memory_provenance_timestamps,
    ) -> List[McpSearchPayload]:
        return [
            {
                "id": match.memory.id,
                "content": match.memory.content,
                "category": match.memory.category.value,
                "relevance_score": round(float(match.score), 4),
                **project_fields(match.memory.model_dump()),
            }
            # relevance_score is the query's cosine in both stores, so they rank on one scale.
            for match in self.search(uid, query, limit=limit, similarity_ranked=True)
        ]

    def default_product_search(
        self,
        uid: str,
        query: str,
        *,
        policy: MemoryAccessPolicy,
        now: Optional[datetime] = None,
        limit: int = 100,
        offset: int = 0,
        view: str = 'released',
        as_of: Optional[datetime] = None,
        budget: Optional[ListReadBudget] = None,
        max_scan_rows: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Return one default-memory product view across both physical origins.

        This is the shared chat/developer/MCP read boundary.  Historical rows
        are adapted in memory only; the read performs no materialization,
        embedding, graph admission, or legacy mutation.  Canonical visibility,
        lifecycle, processing, lineage, and tombstone rules are applied by
        :meth:`read` before historical rows can join the result.
        """
        bounded_limit = max(1, min(int(limit or 100), 500))
        bounded_offset = max(0, int(offset or 0))
        if (
            policy.consumer
            in {
                MemoryConsumer.third_party,
                MemoryConsumer.developer_api,
                MemoryConsumer.mcp,
            }
            and not policy.app_has_default_memory_grant
        ):
            return self._default_product_search_response(uid, query, [], limit=bounded_limit, offset=bounded_offset)

        # Read one bounded merged window. Calling ``read`` once avoids the
        # previous page-by-page prefix reread, which grew to O(N²) Firestore
        # reads as the compatibility offset advanced.
        read_kwargs: Dict[str, Any] = {
            "limit": HistoricalMemoryAdapter.MAX_COMPATIBILITY_WINDOW,
            "offset": 0,
            "include_pending_processing": False,
            # Preserve the released adapter's historical ``now=None`` call
            # shape; current reads retain the caller's original clock semantics.
            "now": now,
        }
        if as_of is not None:
            read_kwargs["as_of"] = as_of
        if budget is not None:
            budget.check()
            read_kwargs["budget"] = budget
        if max_scan_rows is not None:
            read_kwargs["max_scan_rows"] = max_scan_rows
        # Search keeps the authoritative collection read. List reads are the
        # path that must not stream ``memory_items``.
        rows = self.read(uid, authoritative=True, **read_kwargs)

        matcher = _memory_word_matcher(query)
        items: List[Dict[str, Any]] = []
        for memory in rows:
            if budget is not None:
                budget.check()
            # archive_requires_explicit_query: this default product search never
            # admits Archive, regardless of physical origin.
            if memory.is_locked:
                continue
            if memory.memory_tier == MemoryTier.archive:
                continue
            if memory.invalid_at is not None or memory.user_review is False:
                continue
            content = memory.content or ""
            if (query or "").strip() and (matcher is None or not matcher(content.lower())):
                continue
            tier = memory.memory_tier or MemoryTier.long_term
            source = memory.evidence[0].source_id if memory.evidence else None
            items.append(
                {
                    "memory_id": memory.id,
                    "memory_layer": "product_memory",
                    "tier": tier.value,
                    "content": content,
                    "lifecycle_status": "active",
                    "processing_state": "processed",
                    "confidence": None,
                    "visibility": memory.visibility,
                    "visibility_source": "universal_memory_service",
                    "source": source,
                    "date": (memory.updated_at or memory.created_at).isoformat(),
                    "evidence": [evidence.model_dump(mode="json") for evidence in memory.evidence],
                    "agent_use": "default_access_memory",
                    "access_reason": "default_memory_allowed",
                    "superseded_by": None,
                }
            )

        if budget is not None:
            budget.check()
        total_count = len(items)
        paged = items[bounded_offset : bounded_offset + bounded_limit]
        return self._default_product_search_response(
            uid,
            query,
            paged,
            limit=bounded_limit,
            offset=bounded_offset,
            total_count=total_count,
        )

    @staticmethod
    def _default_product_search_response(
        uid: str,
        query: str,
        items: List[Dict[str, Any]],
        *,
        limit: int,
        offset: int,
        total_count: Optional[int] = None,
    ) -> Dict[str, Any]:
        return {
            "uid": uid,
            "query": query,
            "items": items,
            "total_count": len(items) if total_count is None else total_count,
            "returned_count": len(items),
            "limit": limit,
            "offset": offset,
            "archive_default_visible": False,
        }

    def iter_export_memories(
        self,
        uid: str,
        *,
        include_archive: bool = True,
        page_size: int = 500,
        budget: Optional[ListReadBudget] = None,
    ) -> Iterator[MemoryDB]:
        """Stream each live logical memory once for compatibility consumers.

        Yields without building one giant merged list. Canonical active rows are
        emitted first; historical pages follow with per-page suppression checks.
        No export read performs materialization, LLM work, embedding, or graph
        admission.
        """
        yield from self._iter_export_memories(
            uid,
            include_archive=include_archive,
            page_size=page_size,
            include_ledger_history=False,
            budget=budget,
        )

    def iter_portability_export_memories(
        self,
        uid: str,
        *,
        include_archive: bool = True,
        page_size: int = 500,
        budget: Optional[ListReadBudget] = None,
    ) -> Iterator[MemoryDB]:
        """Stream owner-portable memories, including representable ledger history.

        Compatibility readers and migration planning intentionally consume only
        live rows through :meth:`iter_export_memories`. A user's data export has
        a stronger preservation contract: superseded ledger rows and closed
        ``legacy_migration`` history and explicitly rejected/hidden audit rows
        remain portable without becoming current prompt authority. Privacy
        tombstones and source-purged content stay excluded, while owner-visible
        locked or sensitive history is preserved.
        """
        yield from self._iter_export_memories(
            uid,
            include_archive=include_archive,
            page_size=page_size,
            include_ledger_history=True,
            budget=budget,
        )

    @staticmethod
    def _is_portability_ledger_history(item: MemoryItem, row: MemoryDB) -> bool:
        if item.ledger_schema_version != LEDGER_SCHEMA_VERSION:
            return False
        if item.status not in {MemoryItemStatus.superseded, MemoryItemStatus.hidden}:
            return False
        if item.source_state in {SourceState.tombstoned, SourceState.purged}:
            return False
        # MemoryDB has no generic physical-status field. Admit only closure
        # states represented honestly on the released wire shape.
        return item.status == MemoryItemStatus.hidden or row.invalid_at is not None or row.superseded_by is not None

    @staticmethod
    def _is_quarantined_or_suppressed_item(item: MemoryItem) -> bool:
        promotion = getattr(item, 'promotion', None) or {}
        return (
            promotion.get(QUARANTINE_FIELD) is True
            or promotion.get('home_hidden_reason') == QUARANTINE_REASON
            or promotion.get('suppressed') is True
            or promotion.get('hidden') is True
        )

    @staticmethod
    def _is_quarantined_or_suppressed_memory(row: Any) -> bool:
        if is_pre_pairing_quarantined(row):
            return True
        if getattr(row, 'suppressed', None) is True or getattr(row, 'hidden', None) is True:
            return True
        extra = getattr(row, 'model_extra', None)
        if isinstance(extra, dict):
            return is_pre_pairing_quarantined(extra) or extra.get('suppressed') is True or extra.get('hidden') is True
        return False

    def _iter_export_memories(
        self,
        uid: str,
        *,
        include_archive: bool,
        page_size: int,
        include_ledger_history: bool,
        budget: Optional[ListReadBudget] = None,
    ) -> Iterator[MemoryDB]:
        archive_explicit = include_archive
        page_size = max(1, min(int(page_size or 500), 500))
        client = self.db_client if self.db_client is not None else default_db_client
        try:
            canonical_items = iter_authoritative_product_memory_items(uid=uid, db_client=client, budget=budget)
        except Exception as exc:
            raise HTTPException(status_code=503, detail="Canonical memory unavailable") from exc

        canonical_ids: set[str] = set()
        historical_items: Optional[Iterator[HistoricalMemoryRecord]] = None
        try:
            while True:
                check_portability_read()
                try:
                    item = next(canonical_items)
                except StopIteration:
                    break
                except Exception as exc:
                    raise HTTPException(status_code=503, detail="Canonical memory unavailable") from exc
                canonical_ids.add(item.memory_id)
                if item.source_state in {SourceState.tombstoned, SourceState.purged}:
                    continue
                if self._is_quarantined_or_suppressed_item(item):
                    continue
                if item.tier == MemoryTier.archive and not archive_explicit:
                    continue
                row = memory_item_to_memorydb(item)
                if self._is_quarantined_or_suppressed_memory(row):
                    continue
                if item.status == MemoryItemStatus.active:
                    if not include_ledger_history and ledger_row_is_rejected(item):
                        continue
                    yield row
                    continue
                if include_ledger_history and self._is_portability_ledger_history(item, row):
                    yield row

            pending_historical: List[HistoricalMemoryRecord] = []
            historical_items = self.history.iter_all_live(uid, page_size=page_size)
            for record in historical_items:
                check_portability_read()
                if record.memory.id in canonical_ids:
                    continue
                pending_historical.append(record)
                if len(pending_historical) < page_size:
                    continue
                yield from self._export_unsuppressed_historical(uid, pending_historical, budget=budget)
                pending_historical = []
            if pending_historical:
                yield from self._export_unsuppressed_historical(uid, pending_historical, budget=budget)
        finally:
            for source in (canonical_items, historical_items):
                close = getattr(source, 'close', None)
                if callable(close):
                    close()

    def _export_unsuppressed_historical(
        self,
        uid: str,
        records: List[HistoricalMemoryRecord],
        *,
        budget: Optional[ListReadBudget] = None,
    ) -> Iterator[MemoryDB]:
        historical_statuses = self.canonical_statuses(uid, [record.memory.id for record in records], budget=budget)
        for record in records:
            # Suppression overrides are canonical authority even when the
            # canonical item itself has already been physically cleaned up.
            if historical_statuses.get(record.memory.id) is not None:
                MEMORY_HISTORICAL_SUPPRESSION_TOTAL.labels(reason="canonical_state").inc()
                continue
            if self._is_quarantined_or_suppressed_memory(record.memory):
                continue
            yield record.memory

    def export_memories(
        self,
        uid: str,
        *,
        include_archive: bool = True,
        page_size: int = 500,
    ) -> List[MemoryDB]:
        """Return each live logical memory once for account export.

        Prefer ``iter_export_memories`` for large accounts so the response path
        can stream. This list helper remains for callers that need a snapshot.
        """
        merged = list(self.iter_export_memories(uid, include_archive=include_archive, page_size=page_size))
        self._sort_memories(merged)
        return merged

    def list_historical_memory_ids(self, uid: str, *, limit: Optional[int] = None, offset: int = 0) -> List[str]:
        """IDs-only compatibility seam for complete privacy operations."""
        return self.history.ids(uid, limit=limit, offset=offset, db_client=self.db_client)

    def _canonical_write(self, uid: str, data: Dict[str, Any], *, source_surface: str) -> MemoryDB:
        self.ensure_canonical_mutation_ready(uid)
        payload = required_processing_payload(data, source_surface=source_surface)
        committed_id = self._canonical.write(uid, payload)
        item = read_canonical_memory_item(uid, committed_id or str(data.get("id") or ""), db_client=self.db_client)
        if item is None:
            raise HTTPException(status_code=503, detail="Canonical memory write readback unavailable")
        result = memory_item_to_memorydb(item)
        from utils.memory.required_intake import register_capture_view

        register_capture_view(uid, item, result, self._invalidate_prompt_cache)
        return result

    def write(self, uid: str, data: Dict[str, Any]) -> str:
        self.ensure_canonical_mutation_ready(uid)
        result = self._canonical.write(uid, data)
        self._invalidate_prompt_cache(uid)
        return result

    def write_batch(self, uid: str, items: List[Dict[str, Any]]) -> List[str]:
        self.ensure_canonical_mutation_ready(uid)
        result = self._canonical.write_batch(uid, items)
        self._invalidate_prompt_cache(uid)
        return result

    def _materialize_legacy(self, uid: str, memory_id: str) -> MemoryDB:
        status = self._canonical_status(uid, memory_id)
        if status is not None:
            raise HTTPException(status_code=404, detail="Memory not found")
        record = self.history.get(uid, memory_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Memory not found")
        # Closed historical rows are read-only history, never migration input.
        # Without this guard, the compatibility mutation path could turn an
        # invalidated or superseded legacy row back into an active canonical
        # item (and the superseded_by marker is not part of the legacy write
        # payload).  Current canonical rows are still reviewable, including
        # an explicit re-accept of a previously rejected active row.
        if record.memory.invalid_at is not None or (record.memory.superseded_by or "").strip():
            raise HTTPException(status_code=404, detail="Memory not found")
        if record.memory.is_locked:
            raise HTTPException(status_code=402, detail="A paid plan is required to access this memory.")
        payload = memory_api_payload(record.memory, MemoryApiExposure.LEGACY)
        payload.update(
            {
                "id": memory_id,
                "uid": uid,
                "promotion": {
                    "historical_materialization": True,
                    "lifecycle": "grandfathered_long_term",
                    # Extraction and an edit look alike in the new row without this.
                    "person_edited": record.memory.edited or record.memory.manually_added,
                },
                "manually_added": bool(payload.get("manually_added")),
                "user_asserted": bool(payload.get("manually_added")),
            }
        )
        # Both writes are canonical authority: apply first, then the durable
        # historical suppression record.  If either fails, no legacy writer or
        # mirror is attempted.
        self._canonical.write(uid, payload)
        self._write_historical_override(uid, memory_id, MemoryItemStatus.active)
        return record.memory

    def _ensure_canonical_target(self, uid: str, memory_id: str) -> bool:
        try:
            canonical_item = read_canonical_memory_item(uid, memory_id, db_client=self.db_client)
            if canonical_item is not None:
                if memory_item_to_memorydb(canonical_item).is_locked:
                    raise HTTPException(
                        status_code=402,
                        detail="A paid plan is required to access this memory.",
                    )
                MEMORY_HISTORICAL_MATERIALIZATION_TOTAL.labels(outcome="not_needed").inc()
                return False
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=503, detail="Canonical memory unavailable") from exc
        self._materialize_legacy(uid, memory_id)
        MEMORY_HISTORICAL_MATERIALIZATION_TOTAL.labels(outcome="committed").inc()
        return True

    def materialize_legacy_for_ledger_migration(self, uid: str, memory_id: str) -> MemoryItem:
        """Adopt one live historical row through the existing canonical seam.

        The physical legacy row is preserved. A canonical active ownership
        record suppresses it from default compatibility reads while explicit
        historical export/query remains available; the migration sweep then
        adapts that canonical item in place to the ledger schema.
        """
        self.ensure_canonical_mutation_ready(uid)
        self._ensure_canonical_target(uid, memory_id)
        item = read_canonical_memory_item(uid, memory_id, db_client=self.db_client)
        if item is None:
            raise RuntimeError("legacy materialization did not produce canonical authority")
        return item

    def update_content(self, uid: str, memory_id: str, content: str) -> MemoryDB:
        self.ensure_canonical_mutation_ready(uid)
        canonical_item = self._canonical_item_for_lineage(uid, memory_id)
        if canonical_item is not None and canonical_item.ledger_schema_version == LEDGER_SCHEMA_VERSION:
            return self._correct_ledger_fact(uid, canonical_item, content)
        materialized = self._ensure_canonical_target(uid, memory_id)
        try:
            updated = self._canonical.update_content(uid, memory_id, content)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="Memory not found") from exc
        if materialized:
            HistoricalMemoryAdapter.cleanup(uid, memory_id, db_client=self.db_client)
        self._invalidate_prompt_cache(uid)
        return updated

    def refine(self, uid: str, memory_id: str, arg_changes: Dict[str, Any]) -> MemoryDB:
        self.ensure_canonical_mutation_ready(uid)
        materialized = self._ensure_canonical_target(uid, memory_id)
        try:
            updated = refine_canonical_memory(uid, memory_id, arg_changes, db_client=self.db_client)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="Memory not found") from exc
        if materialized:
            HistoricalMemoryAdapter.cleanup(uid, memory_id, db_client=self.db_client)
        self._invalidate_prompt_cache(uid)
        return memory_item_to_memorydb(updated)

    def _cleanup_visibility_history(self, uid: str, memory_id: str) -> None:
        remaining = rpc_deadline.remaining()
        if remaining is not None and remaining <= 0:
            logger.warning("visibility_historical_cleanup_deadline_expired")
            return
        HistoricalMemoryAdapter.cleanup(uid, memory_id, db_client=self.db_client)

    def update_visibility(self, uid: str, memory_id: str, visibility: str) -> None:
        self.ensure_canonical_mutation_ready(uid)
        with visibility_mutation_budget(self.db_client) as deadline:
            with rpc_deadline.rpc_deadline(visibility_write_deadline(deadline)):
                materialized = self._ensure_canonical_target(uid, memory_id)
            self._canonical.update_visibility(uid, memory_id, visibility)
            if materialized:
                # The durable override already suppresses the old row. Best-effort physical
                # cleanup inherits the deadline but cannot delay or fail the committed request.
                try:
                    submit_with_context(cleanup_executor, self._cleanup_visibility_history, uid, memory_id)
                except RuntimeError as exc:
                    logger.warning("visibility_historical_cleanup_not_queued error_type=%s", type(exc).__name__)
        self._invalidate_prompt_cache(uid)

    def review(self, uid: str, memory_id: str, value: bool) -> None:
        self.ensure_canonical_mutation_ready(uid)
        materialized = self._ensure_canonical_target(uid, memory_id)
        self._canonical.review(uid, memory_id, value)
        if materialized:
            HistoricalMemoryAdapter.cleanup(uid, memory_id, db_client=self.db_client)
        self._invalidate_prompt_cache(uid)

    def update_product_fields(
        self,
        uid: str,
        memory_id: str,
        *,
        tags: Optional[List[str]] = None,
        category: Optional[str] = None,
        is_baseline: Optional[bool] = None,
        is_read: Optional[bool] = None,
        is_dismissed: Optional[bool] = None,
    ) -> MemoryDB:
        self.ensure_canonical_mutation_ready(uid)
        materialized = self._ensure_canonical_target(uid, memory_id)
        updated = self._canonical.update_product_fields(
            uid,
            memory_id,
            tags=tags,
            category=category,
            is_baseline=is_baseline,
            is_read=is_read,
            is_dismissed=is_dismissed,
        )
        if materialized:
            HistoricalMemoryAdapter.cleanup(uid, memory_id, db_client=self.db_client)
        self._invalidate_prompt_cache(uid)
        return updated

    def update_read_status(
        self,
        uid: str,
        memory_id: str,
        *,
        is_read: Optional[bool] = None,
        is_dismissed: Optional[bool] = None,
    ) -> MemoryDB:
        """Persist durable UI read/dismiss state through canonical product metadata."""

        if is_read is None and is_dismissed is None:
            raise HTTPException(status_code=422, detail="Missing memory read mutation value")
        return self.update_product_fields(uid, memory_id, is_read=is_read, is_dismissed=is_dismissed)

    def update_baseline(self, uid: str, memory_id: str, value: bool) -> MemoryDB:
        """Preserve the released baseline mutation through canonical metadata."""

        return self.update_product_fields(uid, memory_id, is_baseline=value)

    @_legal_hold_gated_deletion
    def delete(self, uid: str, memory_id: str) -> None:
        try:
            canonical_item = read_canonical_memory_item(uid, memory_id, db_client=self.db_client)
        except Exception as exc:
            raise HTTPException(status_code=503, detail="Canonical memory unavailable") from exc
        if canonical_item is not None:
            if getattr(canonical_item, "status", None) == MemoryItemStatus.tombstoned:
                try:
                    lineage_ids = canonical_memory_lineage_ids(
                        uid,
                        [memory_id],
                        db_client=self.db_client,
                    )
                except Exception as exc:
                    raise HTTPException(status_code=503, detail="Canonical memory privacy cleanup unavailable") from exc
                self._write_historical_override(uid, memory_id, MemoryItemStatus.tombstoned)
                _purge_required_canonical_projections(
                    uid,
                    lineage_ids,
                    db_client=self.db_client,
                    reason="canonical_memory_delete_retry",
                )
                try:
                    purge_stale_review_conflicts_for_memories(
                        uid,
                        lineage_ids,
                        revalidate_gate=_EXPLICIT_DELETION_ACTIVE.get(),
                        reason="canonical_memory_delete_retry",
                        db_client=self.db_client,
                        include_legacy_commits=True,
                    )
                except (DestructiveGateTakeover, DestructiveOperationInProgress, LegalHoldAuthorityUnavailable) as exc:
                    raise account_gate_busy_http_exception() from exc
                except Exception as exc:
                    raise HTTPException(
                        status_code=503,
                        detail="Canonical memory review privacy cleanup unavailable",
                    ) from exc
                for lineage_memory_id in lineage_ids:
                    HistoricalMemoryAdapter.cleanup(
                        uid,
                        lineage_memory_id,
                        db_client=self.db_client,
                        required=True,
                    )
                _delete_historical_privacy_overrides(uid, lineage_ids, db_client=self.db_client)
                self._invalidate_prompt_cache(uid)
                return
            if memory_item_to_memorydb(canonical_item).is_locked:
                raise HTTPException(
                    status_code=402,
                    detail="A paid plan is required to access this memory.",
                )
            # Write the historical suppression first. Tombstones are privacy
            # operations, not intake, so this path stays available while the
            # global write fence is paused and a cleanup failure cannot expose
            # the old physical row again.
            self._write_historical_override(uid, memory_id, MemoryItemStatus.tombstoned)
            lineage_ids = _returned_lineage_ids(self._canonical.delete(uid, memory_id), [memory_id])
        else:
            status = self._canonical_status(uid, memory_id)
            if status == MemoryItemStatus.tombstoned:
                lineage_ids = [memory_id]
            elif status is not None:
                raise HTTPException(status_code=404, detail="Memory not found")
            else:
                record = self.history.get(uid, memory_id)
                if record is None:
                    raise HTTPException(status_code=404, detail="Memory not found")
                if record.memory.is_locked:
                    raise HTTPException(
                        status_code=402,
                        detail="A paid plan is required to access this memory.",
                    )
                # A historical-only deletion does not need to manufacture an
                # active canonical item.  The durable canonical suppression record
                # is the authoritative privacy tombstone.
                lineage_ids = [memory_id]
        self._write_historical_override(uid, memory_id, MemoryItemStatus.tombstoned)
        try:
            purge_stale_review_conflicts_for_memories(
                uid,
                lineage_ids,
                revalidate_gate=_EXPLICIT_DELETION_ACTIVE.get(),
                reason="explicit_memory_delete",
                db_client=self.db_client,
                include_legacy_commits=True,
            )
        except (DestructiveGateTakeover, DestructiveOperationInProgress, LegalHoldAuthorityUnavailable) as exc:
            raise account_gate_busy_http_exception() from exc
        except Exception as exc:
            raise HTTPException(
                status_code=503,
                detail="Memory review privacy cleanup unavailable",
            ) from exc
        for lineage_memory_id in lineage_ids:
            HistoricalMemoryAdapter.cleanup(
                uid,
                lineage_memory_id,
                db_client=self.db_client,
                required=True,
            )
        _delete_historical_privacy_overrides(uid, lineage_ids, db_client=self.db_client)
        self._invalidate_prompt_cache(uid)

    @_legal_hold_gated_deletion
    def delete_batch(self, uid: str, memory_ids: List[str]) -> None:
        """Delete canonical and historical memories with all-or-nothing validation.

        Every requested identity is resolved and its paid/locked state is checked
        before any canonical write. Canonical rows are tombstoned transactionally;
        historical-only rows receive durable canonical suppression records without
        first creating active canonical items. Physical cleanup happens last.
        """
        requested = list(dict.fromkeys(memory_id for memory_id in memory_ids if memory_id))
        if not requested:
            return

        canonical_ids: List[str] = []
        historical_ids: List[str] = []
        # Validation is intentionally a complete read-only pass.  In particular,
        # do not materialize the first historical ID before checking later IDs.
        for memory_id in requested:
            try:
                canonical_item = read_canonical_memory_item(uid, memory_id, db_client=self.db_client)
            except Exception as exc:
                raise HTTPException(status_code=503, detail="Canonical memory unavailable") from exc
            if canonical_item is not None:
                if getattr(canonical_item, "status", None) == MemoryItemStatus.tombstoned:
                    try:
                        historical_ids.extend(canonical_memory_lineage_ids(uid, [memory_id], db_client=self.db_client))
                    except (
                        DestructiveGateTakeover,
                        DestructiveOperationInProgress,
                        LegalHoldAuthorityUnavailable,
                    ) as exc:
                        raise account_gate_busy_http_exception() from exc
                    except Exception as exc:
                        raise HTTPException(
                            status_code=503,
                            detail="Canonical memory privacy cleanup unavailable",
                        ) from exc
                    continue
                if memory_item_to_memorydb(canonical_item).is_locked:
                    raise HTTPException(
                        status_code=402,
                        detail="A paid plan is required to access this memory.",
                    )
                canonical_ids.append(memory_id)
                continue

            status = self._canonical_status(uid, memory_id)
            if status == MemoryItemStatus.tombstoned:
                # A previous attempt may have committed the canonical tombstone
                # and completed its opaque finalization. The keyed receipt
                # proves this requested identity remains suppressed; raw alias
                # IDs have already been scrubbed and must not be reconstructed.
                historical_ids.append(memory_id)
                continue
            if status is not None:
                raise HTTPException(status_code=404, detail="Memory not found")
            record = self.history.get(uid, memory_id)
            if record is None:
                raise HTTPException(status_code=404, detail="Memory not found")
            if record.memory.is_locked:
                raise HTTPException(
                    status_code=402,
                    detail="A paid plan is required to access this memory.",
                )
            historical_ids.append(memory_id)

        # Suppression is committed before the canonical tombstone and cleanup so
        # a partial attempt cannot resurrect a historical row. Canonical rows
        # also receive an override; this keeps the identity ledger explicit for
        # export and account purge, and is safe to replay.
        self._write_historical_overrides(uid, requested, MemoryItemStatus.tombstoned)

        try:
            canonical_lineage_ids = (
                _returned_lineage_ids(self._canonical.delete_batch(uid, canonical_ids), canonical_ids)
                if canonical_ids
                else []
            )
        except HTTPException:
            raise
        except CanonicalBatchMutationLimitError as exc:
            logger.error(
                "Canonical memory batch delete exceeded the transaction limit: %s",
                sanitize(str(exc)),
                exc_info=True,
            )
            raise HTTPException(
                status_code=413,
                detail="Memory batch exceeds the supported size limit",
            ) from exc
        except CanonicalMemoryNotFoundError as exc:
            # A concurrent canonical change can invalidate the prevalidation;
            # expose the same released not-found contract without per-ID fallback.
            raise HTTPException(status_code=404, detail="Memory not found") from exc

        cleanup_ids = list(dict.fromkeys(canonical_lineage_ids + historical_ids))
        _purge_required_canonical_projections(
            uid,
            cleanup_ids,
            db_client=self.db_client,
            reason="canonical_memory_delete_batch_retry",
        )
        try:
            purge_stale_review_conflicts_for_memories(
                uid,
                cleanup_ids,
                revalidate_gate=_EXPLICIT_DELETION_ACTIVE.get(),
                reason="canonical_memory_delete_batch_retry",
                db_client=self.db_client,
                include_legacy_commits=True,
            )
        except (DestructiveGateTakeover, DestructiveOperationInProgress, LegalHoldAuthorityUnavailable) as exc:
            raise account_gate_busy_http_exception() from exc
        except Exception as exc:
            raise HTTPException(
                status_code=503,
                detail="Canonical memory review privacy cleanup unavailable",
            ) from exc

        for memory_id in cleanup_ids:
            HistoricalMemoryAdapter.cleanup(uid, memory_id, db_client=self.db_client, required=True)

        _delete_historical_privacy_overrides(uid, cleanup_ids, db_client=self.db_client)

        self._invalidate_prompt_cache(uid)

    @_legal_hold_gated_deletion
    def delete_all(self, uid: str) -> None:
        historical_ids = self.history.ids(uid, db_client=self.db_client)
        try:
            canonical_ids = [
                item.memory_id for item in iter_authoritative_product_memory_items(uid, db_client=self.db_client)
            ]
        except Exception as exc:
            raise HTTPException(status_code=503, detail="Canonical memory unavailable") from exc
        # Commit the historical privacy fence before canonical cleanup. A retry
        # can safely repeat this idempotent batch if canonical deletion fails.
        self._write_historical_overrides(uid, historical_ids, MemoryItemStatus.tombstoned)
        self._canonical.delete_all(uid)
        try:
            purge_stale_review_conflicts_for_memories(
                uid,
                list(dict.fromkeys(canonical_ids + historical_ids)),
                revalidate_gate=_EXPLICIT_DELETION_ACTIVE.get(),
                reason="canonical_memory_delete_all_retry",
                db_client=self.db_client,
                include_legacy_commits=True,
            )
        except (DestructiveGateTakeover, DestructiveOperationInProgress, LegalHoldAuthorityUnavailable) as exc:
            raise account_gate_busy_http_exception() from exc
        except Exception as exc:
            raise HTTPException(
                status_code=503,
                detail="Canonical memory review privacy cleanup unavailable",
            ) from exc
        self.history.cleanup_all(uid, db_client=self.db_client, required=True)
        _delete_historical_privacy_overrides(
            uid,
            list(dict.fromkeys(canonical_ids + historical_ids)),
            db_client=self.db_client,
        )
        self._invalidate_prompt_cache(uid)

    @_legal_hold_gated_deletion
    def delete_default(self, uid: str) -> None:
        historical_ids = self.history.ids(uid, db_client=self.db_client)
        try:
            canonical_ids = [
                item.memory_id
                for item in iter_authoritative_product_memory_items(uid, db_client=self.db_client)
                # not_archive: this is explicit default-tier deletion scope,
                # not a released default-read visibility predicate.
                if item.tier != MemoryTier.archive
            ]
        except Exception as exc:
            raise HTTPException(status_code=503, detail="Canonical memory unavailable") from exc
        self._write_historical_overrides(uid, historical_ids, MemoryItemStatus.tombstoned)
        self._canonical.delete_default(uid)
        try:
            purge_stale_review_conflicts_for_memories(
                uid,
                list(dict.fromkeys(canonical_ids + historical_ids)),
                revalidate_gate=_EXPLICIT_DELETION_ACTIVE.get(),
                reason="canonical_memory_delete_default_retry",
                db_client=self.db_client,
                include_legacy_commits=True,
            )
        except (DestructiveGateTakeover, DestructiveOperationInProgress, LegalHoldAuthorityUnavailable) as exc:
            raise account_gate_busy_http_exception() from exc
        except Exception as exc:
            raise HTTPException(
                status_code=503,
                detail="Canonical memory review privacy cleanup unavailable",
            ) from exc
        self.history.cleanup_all(uid, db_client=self.db_client, required=True)
        _delete_historical_privacy_overrides(
            uid,
            list(dict.fromkeys(canonical_ids + historical_ids)),
            db_client=self.db_client,
        )
        self._invalidate_prompt_cache(uid)

    def _keep_person_history(
        self, uid: str, conversation_id: str, records: List[HistoricalMemoryRecord]
    ) -> List[HistoricalMemoryRecord]:
        """Detach old-storage rows the person wrote or edited from a conversation being deleted."""
        current: List[HistoricalMemoryRecord] = []
        for record in records:
            memory = record.memory
            if (
                not (memory.edited or memory.manually_added)
                or memory.user_review is False
                or not memory_source_index.names(record, conversation_id)
                # Once the new storage knows the id, this row is only a leftover copy.
                or self._canonical_status(uid, memory.id) is not None
            ):
                current.append(record)
                continue
            gated = _EXPLICIT_DELETION_ACTIVE.get()
            gate_token = current_destructive_operation_token(uid, kind="explicit_memory_deletion") if gated else None
            _revalidate_detach(uid, db_client=self.db_client)
            purge_stale_review_conflicts_for_memories(
                uid,
                [memory.id],
                revalidate_gate=gated,
                reason="person_memory_kept",
                db_client=self.db_client,
                include_legacy_commits=True,
            )
            _revalidate_detach(uid, db_client=self.db_client)
            invalidate_kg_for_memory_retraction(uid, [memory.id], db_client=self.db_client)
            memories_db.detach_conversation(
                uid, memory.id, conversation_id, gate_token=gate_token, firestore_client=self.db_client
            )
            evidence = [entry for entry in memory.evidence if entry.source_id != conversation_id]
            current.append(
                replace(record, memory=memory.model_copy(update={"conversation_id": None, "evidence": evidence}))
            )
        return current

    @_legal_hold_gated_deletion
    def retract_conversation_memories(
        self,
        uid: str,
        conversation_id: str,
        *,
        on_authoritative_commit: Optional[Callable[[], None]] = None,
        claim_destructive_gate: bool = True,
    ) -> Optional[Dict[str, Any]]:
        coalesce = firestore_read_levers.lever_enabled('ledger_purge_coalesce', uid)
        deferred_ids: List[str] = []
        if coalesce:
            # Retain the canonical tombstones and source receipt until the
            # outer, complete canonical + historical ID set is ready to purge.
            with defer_conversation_privacy_finalization(uid, db_client=self.db_client) as deferred_ids:
                result = retract_conversation_sourced_memories(
                    uid,
                    conversation_id,
                    db_client=self.db_client,
                    claim_destructive_gate=claim_destructive_gate,
                )
        else:
            result = retract_conversation_sourced_memories(
                uid,
                conversation_id,
                db_client=self.db_client,
                claim_destructive_gate=claim_destructive_gate,
            )
        # Canonical retraction is irreversible even if the historical scan or
        # suppression write below fails. Advance the merge compensation fence
        # immediately so failure handling preserves the already-built merged
        # target instead of deleting both source and target memories.
        if on_authoritative_commit is not None:
            on_authoritative_commit()
        # The source index skips the full legacy scan for a donor no live row names.
        historical_ids = memory_source_index.retraction_historical_ids(
            uid,
            conversation_id,
            scan=lambda: self._keep_person_history(uid, conversation_id, self.history.all_live(uid)),
            fresh_pages=memories_db.historical_scan_memo_suspended,
            firestore_client=self.db_client,
        )
        # The old copy of a new-storage row that stays is erased, but must not suppress that row.
        old_copies = {
            memory_id
            for memory_id in historical_ids
            if read_canonical_memory_item(uid, memory_id, db_client=self.db_client) is not None
        }
        retracted_ids = list(dict.fromkeys(list(result.get("retracted_memory_ids") or []) if result else []))
        all_ids = list(
            dict.fromkeys(retracted_ids + [memory_id for memory_id in historical_ids if memory_id not in old_copies])
        )
        if coalesce:
            all_ids = list(dict.fromkeys(all_ids + deferred_ids))
        if all_ids:
            # Historical suppression must commit before the authoritative fence
            # advances. A suppression failure leaves the callback unfired so
            # merge source-deletion does not proceed on a partial retract.
            self._write_historical_overrides(uid, all_ids, MemoryItemStatus.tombstoned)
            if not coalesce:
                _purge_required_canonical_projections(
                    uid,
                    all_ids,
                    db_client=self.db_client,
                    reason="conversation_memory_retraction",
                    preserve_source_replacement_receipts=True,
                )
            try:
                purge_stale_review_conflicts_for_memories(
                    uid,
                    all_ids,
                    revalidate_gate=_EXPLICIT_DELETION_ACTIVE.get(),
                    reason="conversation_memory_retraction",
                    db_client=self.db_client,
                    include_legacy_commits=not coalesce,
                    preserve_source_replacement_receipts=True,
                )
            except (DestructiveGateTakeover, DestructiveOperationInProgress, LegalHoldAuthorityUnavailable) as exc:
                raise account_gate_busy_http_exception() from exc
            except Exception as exc:
                raise HTTPException(
                    status_code=503,
                    detail="Conversation memory review privacy cleanup unavailable",
                ) from exc
            if coalesce:
                # All review cleanup precedes the one fresh task-wide history
                # purge. Provider absence and gate ownership are re-proven by
                # this call before tombstones can be physically finalized.
                _purge_required_canonical_projections(
                    uid,
                    all_ids,
                    db_client=self.db_client,
                    reason="conversation_memory_retraction",
                    preserve_source_replacement_receipts=True,
                )
        for memory_id in historical_ids:
            HistoricalMemoryAdapter.cleanup(uid, memory_id, db_client=self.db_client, required=True)
        _delete_historical_privacy_overrides(uid, all_ids, db_client=self.db_client)
        if retracted_ids:
            try:
                purge_source_replacement_receipts_for_memories(
                    uid,
                    retracted_ids,
                    revalidate_gate=_EXPLICIT_DELETION_ACTIVE.get(),
                    firestore_client=self.db_client,
                )
            except (DestructiveGateTakeover, DestructiveOperationInProgress, LegalHoldAuthorityUnavailable) as exc:
                raise account_gate_busy_http_exception() from exc
            except Exception as exc:
                raise HTTPException(
                    status_code=503,
                    detail="Conversation memory replacement receipt cleanup unavailable",
                ) from exc
        return result

    def replace_conversation_memories(
        self,
        uid: str,
        conversation_id: str,
        items: List[Dict[str, Any]],
        *,
        effect_source: ConversationEffectSource | None = None,
    ) -> Dict[str, Any]:
        self.ensure_canonical_mutation_ready(uid)
        # This wrapper is the conversation-extraction entry (finalize and
        # reprocess). An empty extraction here is model variance, not deletion
        # intent, so it keeps any existing rows instead of demanding the
        # destructive gate the extraction path never holds.
        result = replace_conversation_sourced_memories(
            uid,
            conversation_id,
            items,
            db_client=self.db_client,
            empty_set_intent="extraction",
            effect_source=effect_source,
        )
        retracted = list(result.get("retracted_memory_ids") or [])
        if retracted:
            if effect_source is None:
                self._write_historical_overrides(uid, retracted, MemoryItemStatus.tombstoned)
            else:
                self._write_historical_overrides(
                    uid, retracted, MemoryItemStatus.tombstoned, effect_source=effect_source
                )
        return result

    def create_external_memory(
        self,
        uid: str,
        memory_db: MemoryDB,
        *,
        memory_system: MemorySystem,
        consumer: str,
        operation: str,
        upsert_vector: bool = True,
        require_canonical_promotion: bool = True,
    ) -> MemoryDB:
        del memory_system, operation, upsert_vector, require_canonical_promotion
        try:
            result = self._canonical_write(uid, memory_db.model_dump(mode="python"), source_surface=consumer)
        except EvidenceIdentityConflict as exc:
            raise _evidence_identity_conflict_http() from exc
        self._invalidate_prompt_cache(uid)
        return result

    def create_external_memory_batch(
        self,
        uid: str,
        memory_dbs: List[MemoryDB],
        *,
        memory_system: MemorySystem,
        consumer: str,
        operation: str,
        upsert_vectors: bool = True,
        require_canonical_promotion: bool = True,
    ) -> List[MemoryDB]:
        del memory_system, operation, upsert_vectors, require_canonical_promotion
        self.ensure_canonical_mutation_ready(uid)
        payloads = [
            required_processing_payload(memory.model_dump(mode="python"), source_surface=consumer)
            for memory in memory_dbs
        ]
        try:
            ids = self._canonical.write_batch(uid, payloads)
        except EvidenceIdentityConflict as exc:
            raise _evidence_identity_conflict_http() from exc
        results: List[MemoryDB] = []
        for memory_id in ids:
            item = read_canonical_memory_item(uid, memory_id, db_client=self.db_client)
            if item is None:
                raise HTTPException(
                    status_code=503,
                    detail="Canonical memory write readback unavailable",
                )
            result = memory_item_to_memorydb(item)
            from utils.memory.required_intake import register_capture_view

            register_capture_view(uid, item, result, self._invalidate_prompt_cache)
            results.append(result)
        self._write_historical_overrides(uid, ids, MemoryItemStatus.active)
        self._invalidate_prompt_cache(uid)
        return results

    def remove_chat_memory(self, uid: str, memory_id: str) -> MemoryItem:
        """Reversible owner-requested removal, distinct from privacy erasure.

        Retains canonical history for undo and hides the item through the common
        access policy. Existing privacy-purge deletion APIs remain destructive.
        """
        self.ensure_canonical_mutation_ready(uid)
        self._ensure_canonical_target(uid, memory_id)

        def build_patch(item, now):
            if item.uid != uid or item.status != MemoryItemStatus.active:
                raise HTTPException(status_code=404, detail='Memory not found')
            metadata = dict(item.promotion or {})
            if memory_item_to_memorydb(item).is_locked:
                raise HTTPException(status_code=402, detail='A paid plan is required to access this memory')
            metadata['chat_deleted'] = True
            return {}, {'promotion_audit': metadata}

        _, updated = apply_canonical_user_mutation(
            uid, memory_id, mutation_kind='chat_remove', build_patch=build_patch, db_client=self.db_client
        )
        self._invalidate_prompt_cache(uid)
        return updated

    def restore_chat_memory_removal(
        self, uid: str, memory_id: str, before: Dict[str, Any], expected: Dict[str, Any]
    ) -> MemoryItem:
        """Restore exact product metadata through a new canonical audit revision."""
        self.ensure_canonical_mutation_ready(uid)

        def build_patch(item, now):
            if item.model_dump(mode='json') != expected or item.uid != uid:
                raise HTTPException(status_code=409, detail='Memory changed after removal')
            return {}, {'promotion_audit': before.get('promotion')}

        _, updated = apply_canonical_user_mutation(
            uid, memory_id, mutation_kind='chat_remove_undo', build_patch=build_patch, db_client=self.db_client
        )
        self._invalidate_prompt_cache(uid)
        return updated

    @_legal_hold_gated_deletion
    def delete_external_memory(
        self,
        uid: str,
        memory_id: str,
        *,
        memory_system: MemorySystem,
        consumer: str,
        operation: str,
        delete_vector: bool = True,
    ) -> None:
        # External callers do not get a weaker privacy mode. The legacy
        # ``delete_vector`` argument is accepted for wire compatibility only;
        # explicit deletion always purges canonical and legacy vectors/content.
        del memory_system, consumer, operation, delete_vector
        self.delete(uid, memory_id)

    def update_external_memory_content(
        self,
        uid: str,
        memory_id: str,
        content: str,
        *,
        memory_system: MemorySystem,
        consumer: str,
        operation: str,
        upsert_vector: bool = True,
    ) -> MemoryDB:
        del memory_system, consumer, operation, upsert_vector
        # Route through ``update_content`` so ledger-schema memories are
        # corrected through the ledger path rather than a blind canonical
        # content overwrite; it performs the same readiness/materialization and
        # historical cleanup internally.
        return self.update_content(uid, memory_id, content)
