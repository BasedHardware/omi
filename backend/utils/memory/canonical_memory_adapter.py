"""Thin adapter over canonical apply/read services for the universal MemoryService."""

from __future__ import annotations
from database.dream_dirty import after_write

import copy
import hashlib
import json
import logging
import secrets
import time
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Collection, Dict, Iterator, List, Optional, Sequence, Tuple, TypedDict, cast, overload

from google.api_core.exceptions import RetryError
from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

from config import firestore_read_levers
from config.llm_spend import pinecone_enabled
from database._client import db as default_db_client
from database import knowledge_graph as kg_db
from database import rpc_deadline
from database.firestore_transaction_retry import equal_jitter_delay, is_transaction_retry_failure
from database.released_memory_projection import projected_stream_list
from database.firestore_index_registry import (
    UNIVERSAL_CANONICAL_LIST_SCAN_QUERY,
    UNIVERSAL_CANONICAL_RELEASED_PROCESSED_QUERY,
    UNIVERSAL_CANONICAL_RELEASED_PENDING_QUERY,
)
from database.review_queue import purge_stale_review_conflicts_for_memories
from database.person_memories import detach_person_memory, person_wrote, require_detach_admitted
from utils.client_device import DeviceScopeRequest
from utils.memory.device_scope_filter import filter_items_by_device_scope
from utils.memory.canonical_lineage import (
    canonical_lineage_root,
    canonical_lineage_survivor_sort_key,
    collapse_canonical_lineages,
)
from utils.memory.canonical_visibility_filter import filter_canonical_default_visible_items
from utils.memory.decision_path_telemetry import classify_model_about
from database.document_ids import document_id_from_seed
from database.memory_collections import MemoryCollections
from database.conversation_effect_fence import ConversationEffectSource
from database.conversation_sources import visible_records
from database.memory_apply_store import (
    CanonicalApplyWrite,
    CanonicalMemoryTombstoneConflict,
    CanonicalMemoryTombstoneLimitError,
    CanonicalReviewResolution,
    CanonicalReviewResolutionConflict,
    ConversationSourceReplacementConflict,
    EvidenceIdentityConflict,
    apply_direct_user_long_term_patch_firestore,
    apply_long_term_patch_firestore,
    replace_conversation_source_firestore,
    retracted_lineage_target_ids,
    tombstone_memory_items_firestore,
    privacy_deletion_receipt_id,
)
from database.legal_holds import (
    assert_destructive_gate_still_ours,
    DestructiveOperationInProgress,
    LegalHoldAuthorityUnavailable,
    assert_account_deletion_permitted,
    current_destructive_operation_token,
    destructive_operation_gate,
)
from database.memory_vector_repair_outbox import build_vector_repair_purge_outbox_records
from database.memory_vector_metadata import canonical_memory_provider_id
from database.account_deletion_projection_fence import read_account_deletion_projection_fence
from utils.other.account_gate_http import account_gate_busy_http_exception
from utils.other.list_budget import (
    ListReadBudget,
    ListReadBudgetExhausted,
    budgeted_document_get,
    indexed_list_reads_enabled,
)
from models.memory_domain import (
    MemoryLayer as DomainMemoryLayer,
    MemoryProcessingState,
    assert_legal_state,
    physical_status_to_record_status,
)
from models.memory_admission import valid_required_processing_receipt
from models.memory_evidence import (
    ArtifactRef,
    ArtifactPreservationState,
    EVIDENCE_IDENTITY_FIELDS,
    MemoryEvidence,
    RedactionStatus,
    SourceState,
)
from models.knowledge_ledger_policy import is_prompt_memory_visible
from types import SimpleNamespace
from models.memories import Evidence, MemoryDB, MemoryCategory, SubjectAttribution, decide_initial_memory_tier
from models.owner_only_memory import OwnerOnlyMemoryDB
from models.memory_apply import (
    ApplyResult,
    ApplyStatus,
    MemoryControlState,
    MemoryWriterClass,
    apply_long_term_patch_transaction,
    build_patch_mutation_identity,
    WriterAdmissionError,
    require_writer_admitted,
)
from models.memory_contracts import DurablePatchDecision, LifecycleState, deterministic_contract_id
from models.memory_operations import (
    MemoryLedgerReopenReceipt,
    MemoryOperation,
    MemoryOperationStatus,
    MemoryOperationType,
)
from models.memory_source_replacement import ConversationSourceReplacementReceipt
from models.product_memory import (
    undecided_visible,
    visible_memory_tier,
    LedgerWriteReason,
    MAX_MEMORY_ARGUMENTS_JSON_BYTES,
    MemoryAccessPolicy,
    MemoryItemStatus,
    MemoryKind,
    MemoryLayer,
    MemorySubjectScope,
    ProcessingState,
    MemoryItem,
    has_restricted_sensitivity,
    is_archive_access_eligible,
    sensitivity_allows,
)
from utils.memory.short_term_lifecycle import default_short_term_expiry
from utils.memory.required_promotion import (
    REQUIRED_PROCESSING_STATUS_PENDING,
    REQUIRED_PROCESSING_STATUS_REJECTED,
    REQUIRED_PROCESSOR_ID,
    REQUIRED_PROCESSOR_VERSION,
    REQUIRED_PROMOTION_STATUS_PENDING,
)
from utils.memory.required_intake import after_capture as process_required_after_capture
from utils.memory.memory_system import ensure_canonical_apply_control_state
from utils.memory.read_resilience import transient_store_error
from utils.retrieval.hybrid import rrf_rerank
from utils.memory.canonical_vector_sync import delete_canonical_memory_vector
from utils.memory.product_memory_read_service import (
    fetch_authoritative_product_memory_items,
    fetch_authoritative_product_memory_items_by_ids,
    fetch_authoritative_product_memory_items_for_source,
    fetch_authoritative_superseded_memory_items_for_targets,
)
from utils.memory.v3.account_generation_source import read_memory_v3_trusted_account_generation

logger = logging.getLogger(__name__)


def _usable_evidence(evidence: Any) -> bool:
    """Hide source evidence that is inactive or has been redacted."""
    return (
        evidence.source_state == SourceState.active
        and evidence.redaction_status == RedactionStatus.active
        and evidence.encryption_or_redaction_status == RedactionStatus.active
    )


# Canonical item identity remains ``memory_id``. Shared external providers use
# a user-scoped opaque projection id so one account can never overwrite another.

_ALLOWED_MEMORY_VISIBILITIES = {"private", "public", "shared"}
_VISIBILITY_MUTATION_BUDGET_SECONDS = 8.0
_VISIBILITY_MUTATION_MAX_ATTEMPTS = 5
_VISIBILITY_RECEIPT_SECONDS = 1.0
_visibility_deadline: ContextVar[float | None] = ContextVar("visibility_mutation_deadline", default=None)
Payload = Dict[str, Any]
SortKey = tuple[int, datetime | int]
UserMutationPatchBuilder = Callable[[MemoryItem, datetime], Optional[Tuple[Payload, Payload]]]
_LEDGER_WRITE_AUTHORITY = object()
_DIRECT_USER_LEDGER_WRITE_AUTHORITY = object()
_DIRECT_USER_LEDGER_EVIDENCE_TYPES = {
    "explicit_user_statement",
    "explicit_user_correction",
    "explicit_user_reopen",
    "explicit_user_revert",
}


def mint_direct_user_write_authority() -> object:
    """Mint the in-process capability held by authenticated user routes.
    The returned object carries no user data and is intentionally checked by
    identity.  Internal integration and extraction callers cannot opt into
    the direct-user ledger seam by setting a payload field.
    """

    return _DIRECT_USER_LEDGER_WRITE_AUTHORITY


def is_direct_user_write_authority(value: object | None) -> bool:
    """Return whether ``value`` is the route-minted direct-user capability."""

    return value is _DIRECT_USER_LEDGER_WRITE_AUTHORITY


# ``knowledge_ledger`` imports this adapter, so the wire discriminator cannot
# be imported back without a cycle. Keep this private copy contract-tested.
_LEDGER_SCHEMA_VERSION = "knowledge_ledger.v1"

# Concurrent same-account canonical writes race the account-global control
# CAS inside the conversation source replacement. Retraction — the delete and
# merge path — converges across those races instead of failing (#11726).
_RETRACT_CONFLICT_ATTEMPTS = 5
_RETRACT_CONFLICT_BACKOFF_SECONDS = (0.05, 0.1, 0.25, 0.5)
# Extraction races the same control CAS but runs inside conversation processing,
# which has no outer convergence loop: an immediate retry re-reads the control a
# peer just advanced, so same-account writers keep losing in lockstep and the
# whole enrichment fails. Back the replacement's own rounds off by default.
_REPLACEMENT_CONFLICT_BACKOFF_SECONDS = (0.05, 0.1, 0.25, 0.5)
# Retraction already wraps this call in the converging loop above; keeping its
# inner rounds immediate stops the delete path's latency budget being multiplied.
_IMMEDIATE_REPLACEMENT_RETRY_BACKOFF = (0.0, 0.0)
_SETTLED_PROMOTION_FIELDS = frozenset(
    {
        "route",
        "reconciliation",
        "target_memory_id",
        "relationship_to_user",
        "aboutness",
        "basis_for_memory",
        "confidence",
        "rationale",
        "processed_at",
        "processed_by",
        "from_tier",
        "to_tier",
        "promoted_at",
        "graph_plan",
        "admission_receipt",
    }
)


class CanonicalBatchMutationLimitError(ValueError):
    """Raised before commit when a canonical batch cannot fit one transaction."""


class CanonicalMemoryNotFoundError(ValueError):
    """Raised when an item is absent or already tombstoned during an atomic batch read."""


class CanonicalVisibilityRetryError(RuntimeError):
    """The visibility mutation exhausted its bounded conflict retries."""


class CanonicalVisibilityTimeout(CanonicalVisibilityRetryError):
    """Firestore did not confirm the visibility update before its deadline."""


def _visibility_store_unavailable(error: Exception) -> bool:
    return (
        isinstance(error, (rpc_deadline.RpcDeadlineExceeded, RetryError))
        or isinstance(error.__cause__, (rpc_deadline.RpcDeadlineExceeded, RetryError))
        or transient_store_error(error)
    )


@contextmanager
def visibility_mutation_budget(db_client: Any = None) -> Iterator[float]:
    """Share the deadline across the visibility handler and its Firestore calls."""
    active = _visibility_deadline.get()
    if active is not None:
        yield active
        return

    client = db_client if db_client is not None else default_db_client
    rpc_deadline.bind_firestore_client(client)
    with rpc_deadline.rpc_deadline(time.monotonic() + _VISIBILITY_MUTATION_BUDGET_SECONDS):
        deadline = rpc_deadline.current()
        assert deadline is not None
        token = _visibility_deadline.set(deadline)
        try:
            yield deadline
        except CanonicalVisibilityRetryError:
            raise
        except Exception as exc:
            if not _visibility_store_unavailable(exc):
                raise
            raise CanonicalVisibilityTimeout("Canonical visibility storage temporarily unavailable") from exc
        finally:
            _visibility_deadline.reset(token)


def _visibility_retry_wait(attempt: int, deadline: float) -> bool:
    if attempt >= _VISIBILITY_MUTATION_MAX_ATTEMPTS:
        return False
    delay = equal_jitter_delay(attempt)
    if time.monotonic() + delay >= deadline:
        return False
    time.sleep(delay)
    return True


def _visibility_contention_exhausted(phase: str, attempt: int, reason: str) -> CanonicalVisibilityRetryError:
    logger.warning("memory_visibility_contention_exhausted phase=%s attempts=%d reason=%s", phase, attempt, reason)
    return CanonicalVisibilityRetryError("Canonical visibility update is busy")


def visibility_write_deadline(deadline: float) -> float:
    """Leave room for transaction rollback and the commit receipt read."""
    return deadline - _VISIBILITY_RECEIPT_SECONDS - rpc_deadline.ROLLBACK_GRACE_SECONDS


def _confirm_visibility_commit(uid: str, memory_id: str, operation: MemoryOperation, *, db_client: Any) -> bool:
    """Resolve an uncertain Commit using the specific operation's atomic receipt."""
    path = f"{MemoryCollections(uid=uid).memory_operations}/{operation.operation_id}"
    try:
        with rpc_deadline.rpc_deadline(time.monotonic() + _VISIBILITY_RECEIPT_SECONDS):
            snapshot = db_client.document(path).get()
            if not getattr(snapshot, "exists", False):
                return False
            receipt = MemoryOperation.model_validate(_snapshot_payload(snapshot))
            return (
                receipt.status == MemoryOperationStatus.committed
                and receipt.uid == uid
                and receipt.operation_id == operation.operation_id
                and receipt.logical_payload_digest == operation.logical_payload_digest
                and memory_id in receipt.committed_memory_item_ids
            )
    except Exception as exc:
        if isinstance(exc, ValueError) or _visibility_store_unavailable(exc):
            return False
        raise


class ConversationReplacementConflictError(RuntimeError):
    """Conversation source replacement exhausted its bounded conflict retries.
    Subclasses :class:`RuntimeError` so pre-existing callers keep their
    ``except RuntimeError`` contract. Callers that can retry the operation —
    cascade delete, merge — get a typed signal instead of an opaque 500
    (#11726).
    """


def _payload_or_empty(value: object) -> Payload:
    return cast(Payload, value) if isinstance(value, dict) else {}


def _bounded_memory_arguments(value: object) -> Dict[str, Any]:
    """Project only JSON-safe proposition arguments within the graph bound.

    ``MemoryItem.arguments`` is typed as a JSON-shaped mapping, but the
    historical model predates a serialized-size validator on that field. Keep
    the released MemoryDB projection bounded and fail closed for malformed or
    oversized nested values rather than emitting an unbounded payload.
    """

    if not isinstance(value, dict):
        return {}
    try:
        encoded = json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        )
        if len(encoded.encode("utf-8")) > MAX_MEMORY_ARGUMENTS_JSON_BYTES:
            return {}
        return copy.deepcopy(value)
    except (TypeError, ValueError, OverflowError, RecursionError):
        return {}


def _snapshot_payload(snapshot: Any) -> Payload:
    return _payload_or_empty(snapshot.to_dict() if getattr(snapshot, "exists", False) else {})


def _clear_settled_promotion_route(promotion: Payload) -> Payload:
    """Return pending metadata without a stale terminal consolidation decision."""
    for field in _SETTLED_PROMOTION_FIELDS:
        promotion.pop(field, None)
    return promotion


def invalidate_kg_for_memory_retraction(uid: str, memory_ids: List[str], *, db_client: Any = None) -> None:
    """Prune retracted/superseded memory citations from the user's KG."""
    if not memory_ids:
        return
    client = db_client if db_client is not None else default_db_client
    pruned = kg_db.prune_memory_citations_from_kg(uid, memory_ids, db_client=client)
    logger.info(
        "kg_citations_pruned uid=%s retracted_memory_count=%d pruned_entities=%d",
        uid,
        len(memory_ids),
        pruned,
    )


def extraction_memory_id(
    *,
    uid: str,
    source_id: str,
    content: str,
    subject_entity_id: Optional[str] = None,
) -> str:
    """Hash-derived neutral memory id, partitioned by non-default subject."""
    identity = {"uid": uid, "source_id": source_id, "content": (content or "").strip()}
    normalized_subject = (subject_entity_id or "").strip()
    if normalized_subject and normalized_subject != "user":
        identity["subject_entity_id"] = normalized_subject
    return (
        "mem_"
        + deterministic_contract_id(
            "canonical-extraction-memory",
            identity,
        )[:32]
    )


def search_result_to_memorydb(uid: str, item: Dict[str, Any], *, owner_summary: bool = False) -> MemoryDB:
    updated_at = item.get("date") or item.get("updated_at")
    if isinstance(updated_at, str):
        updated_at = datetime.fromisoformat(updated_at.replace("Z", "+00:00"))
    if not isinstance(updated_at, datetime):
        updated_at = datetime.now(timezone.utc)
    tier_value = item.get("tier") or MemoryLayer.short_term.value
    tier = tier_value if isinstance(tier_value, MemoryLayer) else MemoryLayer(tier_value)
    return MemoryDB(
        id=item["memory_id"],
        uid=uid,
        content=item.get("content") or "",
        category=(item.get("category") or MemoryCategory.interesting) if owner_summary else MemoryCategory.interesting,
        tags=[],
        created_at=updated_at,
        updated_at=updated_at,
        manually_added=False,
        reviewed=False,
        is_locked=bool(item.get("is_locked", False)),
        visibility=item.get("visibility") or "private",
        memory_tier=tier,
        valid_at=updated_at,
        invalid_at=item.get("invalid_at") if owner_summary else None,
        subject_attribution=(
            (item.get("subject_attribution") or SubjectAttribution.unknown)
            if owner_summary
            else SubjectAttribution.unknown
        ),
        ledger_schema_version=item.get("ledger_schema_version"),
        kind=item.get("kind"),
        subject_scope=item.get("subject_scope"),
        slot=item.get("slot"),
        curation_weight=int(item.get("curation_weight") or 0),
        intent_backed=bool(item.get("intent_backed", False)),
        write_reason=item.get("write_reason"),
    )


def memory_item_to_memorydb(item: MemoryItem, *, owner_only: bool = False) -> MemoryDB:
    """Map the released chat view. Owner-summary search preserves attribution separately.
    ``owner_only`` marks a restricted row and withholds source quotes and arguments, whose text nothing checked.
    Owner ruling 2026-11-15 permits account-owned background without changing self-profile slot admission.
    """
    conversation_id = None
    evidence_payload: List[Payload] = []
    promotion = item.promotion or {}
    raw_receipt = promotion.get("processing_receipt")
    receipt: Payload = cast(Payload, raw_receipt) if isinstance(raw_receipt, dict) else {}
    for evidence in item.evidence:
        source_usable = _usable_evidence(evidence)
        artifact_ref = evidence.artifact_refs[0].model_dump(mode="json") if evidence.artifact_refs else {}
        evidence_payload.append(
            {
                "evidence_id": evidence.evidence_id,
                "source_id": evidence.source_id,
                "source_type": evidence.source_type,
                "source_signal": evidence.source_signal or ("manual" if item.user_asserted else "unknown"),
                "extractor_id": evidence.extractor_id or receipt.get("processor_id") or "unknown",
                "extractor_version": evidence.extractor_version or receipt.get("processor_version") or "unknown",
                "artifact_ref": artifact_ref,
                "capture_confidence": evidence.capture_confidence if evidence.capture_confidence is not None else 0.5,
                "independence_group": evidence.independence_group or evidence.lineage_id or "unknown",
                "redaction_status": evidence.redaction_status.value,
                "created_at": evidence.captured_at or item.captured_at,
                "source_usable": source_usable,
                "captured_at": evidence.captured_at if source_usable else None,
                "client_device_id": evidence.client_device_id,
                "source_version": evidence.source_version,
                "lineage_id": evidence.lineage_id,
                "attribution": evidence.attribution,
                "quote_refs": [] if owner_only else evidence.quote_refs,
            }
        )
        if evidence.source_type == "conversation" and evidence.source_id:
            conversation_id = evidence.source_id

    category_raw = promotion.get("category", MemoryCategory.interesting.value)
    try:
        category = MemoryCategory(category_raw)
    except ValueError:
        category = MemoryCategory.interesting
    tags = list(promotion.get("tags") or [])
    reviewed = bool(promotion.get("reviewed", False))
    is_baseline = bool(promotion.get("is_baseline", False))
    is_locked = bool(promotion.get("is_locked", False))
    is_read = bool(promotion.get("is_read", False))
    is_dismissed = bool(promotion.get("is_dismissed", False))
    user_review = promotion.get("user_review")
    source_attribution = _payload_or_empty(promotion.get("source_attribution"))
    raw_subject_attribution = source_attribution.get("subject_attribution", SubjectAttribution.unknown.value)
    try:
        subject_attribution = SubjectAttribution(raw_subject_attribution)
    except (TypeError, ValueError):
        subject_attribution = SubjectAttribution.unknown

    model = OwnerOnlyMemoryDB if owner_only else MemoryDB
    return model(
        id=item.memory_id,
        uid=item.uid,
        content=item.content or "",
        category=category,
        tags=tags,
        created_at=item.captured_at,
        updated_at=item.updated_at,
        conversation_id=conversation_id,
        manually_added=item.user_asserted,
        reviewed=reviewed,
        is_baseline=is_baseline,
        is_locked=is_locked,
        is_read=is_read,
        is_dismissed=is_dismissed,
        user_review=user_review,
        visibility=item.visibility,
        evidence=cast(List[Evidence], evidence_payload),
        memory_tier=visible_memory_tier(item),
        primary_capture_device=item.primary_capture_device,
        capture_device_ids=item.capture_device_ids or [],
        subject_entity_id=item.subject_entity_id,
        subject_attribution=subject_attribution,
        ledger_schema_version=item.ledger_schema_version,
        kind=item.kind if item.ledger_schema_version else None,
        subject_scope=item.subject_scope if item.ledger_schema_version else None,
        slot=item.slot,
        body=item.body,
        valid_at=item.valid_from or item.captured_at,
        invalid_at=item.valid_to,
        superseded_by=item.superseded_by,
        canonical_memory_id=item.canonical_memory_id,
        ledger_status=item.status if item.ledger_schema_version else None,
        curation_weight=item.curation_weight,
        trigger_condition=item.trigger_condition,
        # MemoryItem validates this as a JSON object; preserve the canonical
        # proposition arguments for ledger mirrors instead of silently
        # degrading entity/alias context to content-only text.
        arguments={} if owner_only else _bounded_memory_arguments(item.arguments),
        intent_backed=item.intent_backed,
        write_reason=item.write_reason,
    )


def _canonical_lineage_root(item: MemoryItem, *, items_by_id: Dict[str, MemoryItem]) -> str:
    """Resolve one item to its authoritative alias target without trusting cycles."""
    return canonical_lineage_root(item, items_by_id=items_by_id)


def _lineage_survivor_sort_key(item: MemoryItem, *, lineage_root: str) -> tuple[int, int, float, str]:
    """Prefer the Long-term canonical survivor, then the newest deterministic row."""
    return canonical_lineage_survivor_sort_key(item, lineage_root=lineage_root)


def _deduplicate_canonical_items(
    items: List[MemoryItem],
    *,
    lineage_context: Optional[List[MemoryItem]] = None,
) -> List[MemoryItem]:
    """Collapse default-read aliases without moving a lineage behind its freshest evidence."""
    return collapse_canonical_lineages(
        items,
        lineage_context=lineage_context,
        survivor_context=items,
    )


def _deduplicate_canonical_search_candidates(
    candidates: List[Payload],
    *,
    lineage_items_by_id: Dict[str, MemoryItem],
    survivor_items_by_id: Dict[str, MemoryItem],
) -> List[Payload]:
    """Collapse alias lineages while preserving the best query position for each."""
    grouped: Dict[str, List[tuple[int, Payload]]] = {}
    for position, candidate in enumerate(candidates):
        item = cast(MemoryItem, candidate["item"])
        lineage_root = _canonical_lineage_root(item, items_by_id=lineage_items_by_id)
        grouped.setdefault(lineage_root, []).append((position, candidate))

    deduplicated: List[tuple[int, Payload]] = []
    for lineage_root, entries in grouped.items():
        candidate_items = {cast(MemoryItem, candidate["item"]).memory_id: candidate for _, candidate in entries}
        canonical_item = survivor_items_by_id.get(lineage_root)
        if canonical_item is not None:
            candidate_items.setdefault(
                canonical_item.memory_id,
                {
                    "id": canonical_item.memory_id,
                    "content": canonical_item.content or "",
                    "category": "interesting",
                    "vector_score": 0.0,
                    "item": canonical_item,
                },
            )
        survivor = min(
            (cast(MemoryItem, candidate["item"]) for candidate in candidate_items.values()),
            key=lambda item: _lineage_survivor_sort_key(item, lineage_root=lineage_root),
        )
        selected = dict(candidate_items[survivor.memory_id])
        selected["vector_score"] = max(float(candidate.get("vector_score", 0.0)) for _, candidate in entries)
        deduplicated.append((min(position for position, _ in entries), selected))

    deduplicated.sort(key=lambda entry: (entry[0], cast(MemoryItem, entry[1]["item"]).memory_id))
    return [candidate for _, candidate in deduplicated]


def _canonical_search_result_sort_key(candidate: Payload) -> tuple[float, float, float, str]:
    """Make hybrid-score ties stable while allowing fresh unique Short-term evidence."""
    item = cast(MemoryItem, candidate["item"])
    return (
        -float(candidate.get("_hybrid_score", 0.0)),
        -float(candidate.get("vector_score", 0.0)),
        -item.updated_at.timestamp(),
        item.memory_id,
    )


def read_canonical_memories(
    uid: str,
    *,
    limit: int = 100,
    offset: int = 0,
    db_client: Any = None,
    device_scope_request: Optional[DeviceScopeRequest] = None,
    include_pending_processing: bool = False,
    include_archive: bool = False,
    now: Optional[datetime] = None,
    budget: Optional[ListReadBudget] = None,
    as_of: Optional[datetime] = None,
    check_search_sources: bool = False,
) -> List[MemoryDB]:
    """Read canonical items, optionally exposing explicit pending submissions.

    Pending text is withheld by default so agent/chat consumers cannot use raw
    submissions. Dedicated memory-list APIs opt in and display those records as
    Short-term while processing is underway.

    Archive rows stay excluded unless ``include_archive`` is an explicit owner
    opt-in. That flag is the only way this default list gains
    ``archive_capability``; chat/MCP archive routes keep their own grants.
    With a ``budget`` the authoritative item stream runs under the request's
    per-RPC timeout and charges every fetched row (#11831).
    """
    client = db_client if db_client is not None else default_db_client
    device_scope = device_scope_request.device_scope if device_scope_request else "all"
    client_device_id = device_scope_request.client_device_id if device_scope_request else None
    items = fetch_authoritative_product_memory_items(uid=uid, db_client=client, budget=budget)
    current_time = as_of or now or datetime.now(timezone.utc)
    archive_explicit = bool(include_archive)
    policy = MemoryAccessPolicy.for_omi_chat(archive_capability=archive_explicit)
    visible = filter_canonical_default_visible_items(items, policy=policy, now=current_time)
    visible_by_id = {item.memory_id: item for item in visible}
    if archive_explicit:
        for item in items:
            # MemoryLayer.archive is visible only with archive_capability + explicit opt-in.
            if is_archive_access_eligible(item, policy, now=current_time).allowed:
                visible_by_id.setdefault(item.memory_id, item)
    if include_pending_processing:
        for item in items:
            promotion = item.promotion or {}
            if (
                item.tier == MemoryLayer.short_term
                and item.status == MemoryItemStatus.active
                and item.processing_state == ProcessingState.pending
                and item.source_state == SourceState.active
                and promotion.get("required") is True
                and promotion.get("user_review") is not False
            ):
                visible_by_id[item.memory_id] = item
        visible = sorted(visible_by_id.values(), key=lambda item: (-item.updated_at.timestamp(), item.memory_id))
    else:
        visible = [
            item
            for item in sorted(visible_by_id.values(), key=lambda item: (-item.updated_at.timestamp(), item.memory_id))
            if item.processing_state == ProcessingState.processed
        ]
    visible = filter_items_by_device_scope(
        visible,
        device_scope=device_scope if device_scope in ("current", "all", "explicit") else "all",
        client_device_id=client_device_id,
    )
    visible = sorted(visible, key=lambda item: (-item.updated_at.timestamp(), item.memory_id))
    visible = _deduplicate_canonical_items(visible, lineage_context=items)
    paged = visible[offset : offset + limit]
    if check_search_sources:
        paged = visible_records(uid, paged, client=client, budget=budget)
    return [memory_item_to_memorydb(item) for item in paged]


_CANONICAL_SCAN_PAGE_MAX = 500
_CANONICAL_SCAN_LINEAGE_MAX_HOPS = 12
_LEDGER_SEARCH_MAX_PROVIDER_CANDIDATES = 60
CanonicalScanCursor = tuple[datetime, str]
CanonicalScanSlot = tuple[Optional[MemoryDB], CanonicalScanCursor]


@dataclass(frozen=True)
class BoundedLedgerSearchHydration:
    """Named result for bounded provider-candidate and lineage hydration."""

    candidate_items: Tuple[MemoryItem, ...]
    lineage_items_by_id: Dict[str, MemoryItem]
    survivor_items_by_id: Dict[str, MemoryItem]


def _coerce_scan_updated_at(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _canonical_scan_item_visible(
    item: MemoryItem,
    *,
    policy: MemoryAccessPolicy,
    now: datetime,
    include_pending_processing: bool,
    include_archive: bool,
    device_scope: str,
    client_device_id: Optional[str],
) -> bool:
    """Apply list visibility predicates to one raw scan row without full-set loads."""
    default_visible = filter_canonical_default_visible_items([item], policy=policy, now=now)
    visible = bool(default_visible)
    if include_archive and is_archive_access_eligible(item, policy, now=now).allowed:
        visible = True
    if include_pending_processing:
        promotion = item.promotion or {}
        if (
            item.tier == MemoryLayer.short_term
            and item.status == MemoryItemStatus.active
            and item.processing_state == ProcessingState.pending
            and item.source_state == SourceState.active
            and promotion.get("required") is True
            and promotion.get("user_review") is not False
            and sensitivity_allows(item, policy)
        ):
            visible = True
    elif item.processing_state != ProcessingState.processed:
        visible = False
    if not visible:
        return False
    scoped = filter_items_by_device_scope(
        [item],
        device_scope=device_scope if device_scope in ("current", "all", "explicit") else "all",
        client_device_id=client_device_id,
    )
    return bool(scoped)


def _read_canonical_memory_item_for_lineage(
    uid: str,
    memory_id: str,
    *,
    db_client: Any,
    budget: Optional[ListReadBudget] = None,
) -> Optional[MemoryItem]:
    """Read one canonical document for lineage traversal without status filtering.

    Snapshot/document id is the sole identity authority. Payload ``memory_id`` or
    ``uid`` mismatches fail closed. Non-active (superseded/hidden/tombstoned)
    rows are returned so callers can traverse restricted intermediates.
    """
    requested_id = (memory_id or "").strip()
    if not requested_id:
        return None
    path = f"{MemoryCollections(uid=uid).memory_items}/{requested_id}"
    snapshot = budgeted_document_get(db_client.document(path), budget)
    if not getattr(snapshot, "exists", False):
        return None
    doc_id = getattr(snapshot, "id", None)
    if not isinstance(doc_id, str) or not doc_id.strip():
        raise ValueError(f"canonical lineage target missing document id: requested {requested_id}")
    if doc_id != requested_id:
        raise ValueError(f"canonical lineage document id mismatch: requested {requested_id}, found {doc_id}")
    raw_payload: object = snapshot.to_dict()
    payload = cast(Dict[str, Any], raw_payload) if isinstance(raw_payload, dict) else {}
    item = MemoryItem.model_validate(payload)
    if item.memory_id != doc_id:
        raise ValueError(f"canonical memory id mismatch: requested {requested_id}, found {item.memory_id}")
    if item.uid != uid:
        raise ValueError(f"canonical memory uid mismatch: expected {uid}, got {item.uid}")
    return item


def _hydrate_bounded_ledger_search_items(
    uid: str,
    candidate_ids: Sequence[str],
    *,
    db_client: Any,
    policy: MemoryAccessPolicy,
    now: datetime,
    device_scope: str,
    client_device_id: Optional[str],
    budget: Optional[ListReadBudget] = None,
    owner_summary: bool = False,
) -> BoundedLedgerSearchHydration:
    """Hydrate provider candidates plus a bounded canonical lineage closure.

    Ledger search must never turn a provider candidate into an account-wide
    canonical collection scan. Candidate rows are read in one bounded batch;
    each of at most twelve lineage hops reads only the next ids referenced by
    that batch. Every point is checked against both the owning path and the
    Firestore document id by the read-service seam.
    """

    requested_ids = list(dict.fromkeys(memory_id for memory_id in candidate_ids if memory_id))[
        :_LEDGER_SEARCH_MAX_PROVIDER_CANDIDATES
    ]
    if not requested_ids:
        return BoundedLedgerSearchHydration(
            candidate_items=(),
            lineage_items_by_id={},
            survivor_items_by_id={},
        )

    hydrated_by_id: Dict[str, MemoryItem] = {}
    read_options = {'budget': budget} if budget is not None else {}
    frontier = fetch_authoritative_product_memory_items_by_ids(uid, requested_ids, db_client=db_client, **read_options)
    for item in frontier:
        hydrated_by_id[item.memory_id] = item

    seen_ids = set(requested_ids)
    for _ in range(_CANONICAL_SCAN_LINEAGE_MAX_HOPS):
        next_ids = [
            target_id
            for item in frontier
            if (target_id := (item.canonical_memory_id or item.superseded_by or "").strip())
            and target_id not in seen_ids
        ]
        next_ids = list(dict.fromkeys(next_ids))[:_LEDGER_SEARCH_MAX_PROVIDER_CANDIDATES]
        if not next_ids:
            break
        seen_ids.update(next_ids)
        frontier = fetch_authoritative_product_memory_items_by_ids(uid, next_ids, db_client=db_client, **read_options)
        for item in frontier:
            hydrated_by_id[item.memory_id] = item

    all_items = list(hydrated_by_id.values())
    if owner_summary:
        # Owner ruling 2026-11-15: tier, sensitivity and attribution are context,
        # not restrictions inside the owner's own summary. Authority stays here.
        visible_items = [
            item
            for item in all_items
            if item.uid == uid
            and item.status.value not in {'tombstoned', 'superseded'}
            and item.source_state.value not in {'tombstoned', 'purged'}
            and not (item.promotion or {}).get('chat_deleted')
            and is_prompt_memory_visible(
                SimpleNamespace(
                    is_locked=bool((item.promotion or {}).get('is_locked')),
                    user_review=(item.promotion or {}).get('user_review'),
                    invalid_at=item.valid_to,
                )
            )
        ]
    else:
        visible_items = filter_canonical_default_visible_items(all_items, policy=policy, now=now)
    scoped_items = filter_items_by_device_scope(
        visible_items,
        device_scope=device_scope if device_scope in ("current", "all", "explicit") else "all",
        client_device_id=client_device_id,
    )
    return BoundedLedgerSearchHydration(
        candidate_items=tuple(hydrated_by_id[memory_id] for memory_id in requested_ids if memory_id in hydrated_by_id),
        lineage_items_by_id=hydrated_by_id,
        survivor_items_by_id={item.memory_id: item for item in scoped_items},
    )


def _ledger_search_lineage_is_complete(item: MemoryItem, *, lineage_items_by_id: Dict[str, MemoryItem]) -> bool:
    """Require a candidate's canonical lineage to terminate in bounded data."""

    current = item
    visited: set[str] = set()
    for _ in range(_CANONICAL_SCAN_LINEAGE_MAX_HOPS + 1):
        if current.memory_id in visited:
            return True
        visited.add(current.memory_id)
        target_id = (current.canonical_memory_id or current.superseded_by or "").strip()
        if not target_id or target_id == current.memory_id:
            return True
        target = lineage_items_by_id.get(target_id)
        if target is None:
            return False
        current = target
    # The closure was bounded before a terminating root was observed.
    return False


def _canonical_scan_lineage_suppressed(
    item: MemoryItem,
    *,
    uid: str,
    db_client: Any,
    policy: MemoryAccessPolicy,
    now: datetime,
    include_pending_processing: bool,
    include_archive: bool,
    device_scope: str,
    client_device_id: Optional[str],
    budget: Optional[ListReadBudget] = None,
) -> bool:
    """Suppress a visible alias when a visible authoritative survivor wins.

    Bounded identity-checked point-follow of ``canonical_memory_id`` /
    ``superseded_by`` (max ``_CANONICAL_SCAN_LINEAGE_MAX_HOPS``). Non-visible
    superseded/hidden/tombstoned nodes are traversal-only. Never reloads the
    full canonical set. Cycles stop the walk; payload id/uid mismatches fail
    closed without inventing a survivor.
    """
    outbound = (item.canonical_memory_id or item.superseded_by or "").strip()
    if not outbound or outbound == item.memory_id:
        return False

    closure_by_id: Dict[str, MemoryItem] = {item.memory_id: item}
    path: List[str] = [item.memory_id]
    position_by_id: Dict[str, int] = {item.memory_id: 0}
    current = item
    lineage_root = item.memory_id

    for _ in range(_CANONICAL_SCAN_LINEAGE_MAX_HOPS):
        next_id = (current.canonical_memory_id or current.superseded_by or "").strip()
        if not next_id or next_id == current.memory_id:
            lineage_root = current.memory_id
            break
        cycle_start = position_by_id.get(next_id)
        if cycle_start is not None:
            lineage_root = min(path[cycle_start:])
            break
        try:
            target = _read_canonical_memory_item_for_lineage(uid, next_id, db_client=db_client, budget=budget)
        except ValueError:
            # Payload/id/uid mismatch fail-closed for that hop: stop walking and
            # only evaluate identity-checked nodes already in the closure.
            break
        if target is None:
            # Unresolved pointer: treat the missing id as the chain end/root.
            lineage_root = next_id
            break
        closure_by_id[target.memory_id] = target
        position_by_id[target.memory_id] = len(path)
        path.append(target.memory_id)
        current = target
        lineage_root = current.memory_id
    else:
        lineage_root = current.memory_id

    visible_candidates = [
        candidate
        for candidate in closure_by_id.values()
        if candidate.memory_id != item.memory_id
        and _canonical_scan_item_visible(
            candidate,
            policy=policy,
            now=now,
            include_pending_processing=include_pending_processing,
            include_archive=include_archive,
            device_scope=device_scope,
            client_device_id=client_device_id,
        )
    ]
    if not visible_candidates:
        return False
    item_key = canonical_lineage_survivor_sort_key(item, lineage_root=lineage_root)
    return any(
        canonical_lineage_survivor_sort_key(candidate, lineage_root=lineage_root) < item_key
        for candidate in visible_candidates
    )


def read_canonical_scan_page(
    uid: str,
    *,
    limit: int = 100,
    start_after: Optional[CanonicalScanCursor] = None,
    db_client: Any = None,
    device_scope_request: Optional[DeviceScopeRequest] = None,
    include_pending_processing: bool = False,
    include_archive: bool = False,
    now: Optional[datetime] = None,
    budget: Optional[ListReadBudget] = None,
    as_of: Optional[datetime] = None,
    item_filter: Optional[Callable[[MemoryItem], bool]] = None,
    candidate_snapshots: Optional[List[Any]] = None,
    include_own_sensitive: bool = False,
) -> Tuple[List[CanonicalScanSlot], bool]:
    """Read a bounded canonical keyset, or apply its policy to supplied candidates.

    Normal order is ``updated_at DESC, __name__ ASC``. Ineligible rows yield
    None slots so callers advance the scan; payload/document ID mismatches fail
    closed. Supplied candidate snapshots retain all access/device/archive/lineage
    checks. Callers refill filtered pages; the canonical set is never reloaded.
    ``include_own_sensitive`` is only for the signed-in owner's own list.
    """
    client = db_client if db_client is not None else default_db_client
    bounded_limit = max(1, min(int(limit or 100), _CANONICAL_SCAN_PAGE_MAX))
    device_scope = device_scope_request.device_scope if device_scope_request else "all"
    client_device_id = device_scope_request.client_device_id if device_scope_request else None
    current_time = as_of or now or datetime.now(timezone.utc)
    archive_explicit = bool(include_archive)
    policy = MemoryAccessPolicy.for_omi_chat(archive_capability=archive_explicit, own_sensitive=include_own_sensitive)

    items_ref = client.collection(MemoryCollections(uid=uid).memory_items)
    queries = []
    if not archive_explicit and indexed_list_reads_enabled():
        # Necessary conditions over fields required by MemoryItem. Keep the
        # policy checks below authoritative. Expired *processed* Short-term is
        # still visible, so expires_at must never be a query exclusion.
        values: Dict[str, Any] = {
            'status': 'active',
            'source_state': 'active',
            'source_states': ['active', 'missing'],
            'processing_state': 'processed',
            # Historical Review archives are projected as Short-term while the
            # mitigation is on. The policy below still rejects other archives.
            'tiers': ['short_term', 'long_term', 'archive'] if undecided_visible() else ['short_term', 'long_term'],
        }
        if include_pending_processing:
            # Usually empty: prove the pending branch first so a subsequent
            # interrupted processed stream can retain its verified prefix.
            queries.append(
                UNIVERSAL_CANONICAL_RELEASED_PENDING_QUERY.build(
                    items_ref,
                    {**values, 'processing_state': 'pending', 'tier': 'short_term', 'required': True},
                    field_filter_factory=FieldFilter,
                )
            )
        queries.append(
            UNIVERSAL_CANONICAL_RELEASED_PROCESSED_QUERY.build(
                items_ref,
                values,
                field_filter_factory=FieldFilter,
            )
        )
    else:
        # Explicit Archive can admit pending Archive rows without required
        # processing, so keep that rarer policy on the raw query.
        queries.append(UNIVERSAL_CANONICAL_LIST_SCAN_QUERY.build(items_ref, {}, field_filter_factory=FieldFilter))

    def snapshot_key(snapshot: Any) -> Tuple[int, int, str]:
        stamp = (snapshot.to_dict() or {}).get('updated_at')
        if not isinstance(stamp, datetime) or stamp.tzinfo is None or stamp.utcoffset() is None:
            return (0, 0, snapshot.id)
        # Firestore timestamps have nanosecond precision. Float timestamps can
        # collapse adjacent revisions and reorder equal-microsecond rows by id.
        delta = stamp - datetime(1970, 1, 1, tzinfo=timezone.utc)
        seconds = delta.days * 86400 + delta.seconds
        nanos = getattr(stamp, 'nanosecond', stamp.microsecond * 1000)
        return (-seconds, -nanos, snapshot.id)

    interrupted = False
    snapshots: List[Any] = []
    incomplete_boundaries: List[Optional[Tuple[int, int, str]]] = []
    for query in ([] if candidate_snapshots is not None else queries):
        query = query.order_by('updated_at', direction=firestore.Query.DESCENDING).order_by('__name__')
        if start_after is not None:
            cursor_time, cursor_memory_id = start_after
            if not cursor_memory_id.strip():
                raise ValueError('canonical scan cursor memory_id must not be blank')
            query = query.start_after(
                {
                    'updated_at': _coerce_scan_updated_at(cursor_time),
                    '__name__': items_ref.document(cursor_memory_id),
                }
            )
        try:
            branch = projected_stream_list(query.limit(bounded_limit), budget, surface='canonical_scan')
        except ListReadBudgetExhausted as exc:
            branch = getattr(exc, 'partial_snapshots', [])
            interrupted = True
            incomplete_boundaries.append(snapshot_key(branch[-1]) if branch else None)
        snapshots.extend(branch)
    if candidate_snapshots is not None:
        snapshots = list(candidate_snapshots)
    if candidate_snapshots is None and len(queries) > 1:
        snapshots = list({snapshot.id: snapshot for snapshot in snapshots}.values())
        snapshots.sort(key=snapshot_key)
    # Only emit a newest-first prefix proven by *both* branch frontiers.
    # An unread branch has no frontier, so a total outage cannot invent one.
    if any(boundary is None for boundary in incomplete_boundaries):
        snapshots = []
    elif incomplete_boundaries:
        boundary = min(value for value in incomplete_boundaries if value is not None)
        snapshots = [snapshot for snapshot in snapshots if snapshot_key(snapshot) <= boundary]
    snapshots = snapshots[:bounded_limit]
    slots: List[CanonicalScanSlot] = []
    for snapshot in snapshots:
        doc_id = getattr(snapshot, 'id', None)
        if not isinstance(doc_id, str) or not doc_id.strip():
            continue
        raw_payload = cast(object, snapshot.to_dict())
        payload = cast(Dict[str, Any], raw_payload) if isinstance(raw_payload, dict) else {}
        updated_raw = payload.get('updated_at')
        if isinstance(updated_raw, datetime):
            scan_updated_at = _coerce_scan_updated_at(updated_raw)
        else:
            scan_updated_at = datetime.fromtimestamp(0, tz=timezone.utc)
        scan_cursor = (scan_updated_at, doc_id)
        try:
            item = MemoryItem.model_validate(payload)
        except Exception:
            # Malformed docs still consume scan position via snapshot identity.
            slots.append((None, scan_cursor))
            continue
        if item.uid != uid:
            raise ValueError(f'memory item uid mismatch: expected {uid}, got {item.uid}')
        if item.memory_id != doc_id:
            # Fail closed: payload identity must match document __name__.
            slots.append((None, scan_cursor))
            continue
        if item_filter is not None and not item_filter(item):
            slots.append((None, scan_cursor))
            continue
        if not _canonical_scan_item_visible(
            item,
            policy=policy,
            now=current_time,
            include_pending_processing=include_pending_processing,
            include_archive=archive_explicit,
            device_scope=device_scope,
            client_device_id=client_device_id,
        ):
            slots.append((None, scan_cursor))
            continue
        try:
            suppressed = _canonical_scan_lineage_suppressed(
                item,
                uid=uid,
                db_client=client,
                policy=policy,
                now=current_time,
                include_pending_processing=include_pending_processing,
                include_archive=archive_explicit,
                device_scope=device_scope,
                client_device_id=client_device_id,
                budget=budget,
            )
        except ListReadBudgetExhausted:
            # An unresolved alias cannot bypass lineage policy. Keep the
            # earlier verified prefix and mark the stream incomplete.
            interrupted = True
            break
        if suppressed:
            slots.append((None, scan_cursor))
            continue
        owner_only = include_own_sensitive and has_restricted_sensitivity(item)
        slots.append((memory_item_to_memorydb(item, owner_only=owner_only), scan_cursor))
    exhausted = not interrupted and len(snapshots) < bounded_limit
    return slots, exhausted


class _VectorBudgetOptions(TypedDict, total=False):
    timeout_seconds: float
    owner_summary: bool


def search_canonical_memories(
    uid: str,
    query: str,
    *,
    limit: int = 5,
    db_client: Any = None,
    vector_query: Any = None,
    device_scope_request: Optional[DeviceScopeRequest] = None,
    item_filter: Optional[Callable[[MemoryItem], bool]] = None,
    ledger_kinds: Optional[Collection[str]] = None,
    view: str = 'released',
    as_of: Optional[datetime] = None,
    vector_only: bool = False,
    budget: Optional[ListReadBudget] = None,
    owner_summary: bool = False,
    similarity_ranked: bool = False,
    marker_budget: Optional[ListReadBudget] = None,
) -> List[Dict[str, Any]]:
    """Hybrid search over default-visible Short-term and Long-term memories.

    ``similarity_ranked`` orders hits by query cosine, returned as ``vector_score`` (0.0 if keyword-only).
    """
    assessment_now = datetime.now(timezone.utc)
    temporal_clock = as_of or assessment_now
    client = db_client if db_client is not None else default_db_client
    device_scope = device_scope_request.device_scope if device_scope_request else "all"
    client_device_id = device_scope_request.client_device_id if device_scope_request else None
    capped_limit = max(1, min(limit, 20))
    fetch_limit = min(capped_limit * 3, 60)
    normalized_query = (query or "").strip()

    if not normalized_query:
        if ledger_kinds is not None:
            return []
        memories = read_canonical_memories(
            uid,
            limit=capped_limit,
            offset=0,
            db_client=client,
            device_scope_request=device_scope_request,
            as_of=as_of,
            check_search_sources=True,
            budget=marker_budget or budget,
        )
        return [
            {
                "memory_id": memory.id,
                "content": memory.content,
                "tier": memory.memory_tier.value if memory.memory_tier is not None else MemoryLayer.short_term.value,
                "date": memory.updated_at.isoformat(),
                "visibility": memory.visibility,
                "is_locked": memory.is_locked,
            }
            for memory in memories[:capped_limit]
        ]

    from utils.memory.atom_keyword_index import (
        keyword_search_ledger_memory_ids,
        keyword_search_memory_ids,
        merge_memory_search_ids,
        require_typesense_projection_ready,
        score_candidates_by_words,
    )

    if budget is not None:
        budget.check()
    # Pinecone Exit: a vector-only caller gets the keyword index instead of an empty answer.
    if vector_only and pinecone_enabled():
        keyword_ids = []
    elif ledger_kinds is None:
        keyword_ids = keyword_search_memory_ids(uid, normalized_query, limit=fetch_limit, db_client=client)
    else:
        require_typesense_projection_ready(uid)
        keyword_ids = keyword_search_ledger_memory_ids(
            uid,
            normalized_query,
            kinds=ledger_kinds,
            limit=fetch_limit,
            db_client=client,
        )
    if vector_query is None:
        from database.vector_db import query_memory_vector_candidates

        vector_query_fn = query_memory_vector_candidates
    else:
        vector_query_fn = vector_query
    vector_options: _VectorBudgetOptions = {'timeout_seconds': budget.rpc_timeout()} if budget is not None else {}
    if owner_summary:
        vector_options['owner_summary'] = True
    if ledger_kinds is None:
        vector_result = vector_query_fn(uid, normalized_query, limit=fetch_limit, **vector_options)
    else:
        vector_result = vector_query_fn(
            uid,
            normalized_query,
            limit=fetch_limit,
            ledger_kinds=sorted(ledger_kinds),
            **vector_options,
        )
    vector_ids = [hit.memory_id for hit in vector_result.hits if hit.memory_id]
    if ledger_kinds is None and not vector_only and not owner_summary:
        from utils.memory.recent_word_candidates import recent_word_memory_ids

        recent_ids = recent_word_memory_ids(
            uid, normalized_query, capped_limit, client, device_scope_request, budget, as_of
        )
        keyword_ids = merge_memory_search_ids(keyword_ids, recent_ids)
    merged_ids = merge_memory_search_ids(keyword_ids, vector_ids)
    if not merged_ids:
        return []

    policy = MemoryAccessPolicy.for_omi_chat(archive_capability=False)
    hydration = _hydrate_bounded_ledger_search_items(
        uid,
        merged_ids,
        db_client=client,
        policy=policy,
        now=temporal_clock,
        device_scope=device_scope,
        client_device_id=client_device_id,
        budget=budget,
        owner_summary=owner_summary,
    )
    lineage_items_by_id = hydration.lineage_items_by_id
    survivor_items_by_id = hydration.survivor_items_by_id
    if ledger_kinds is None:
        candidate_ids = merged_ids
    else:
        candidate_items = [
            item
            for item in hydration.candidate_items
            if _ledger_search_lineage_is_complete(item, lineage_items_by_id=lineage_items_by_id)
        ]
        candidate_ids = [item.memory_id for item in candidate_items]
    vector_scores = {hit.memory_id: float(hit.score or 0.0) for hit in vector_result.hits}

    candidates: List[Payload] = []
    for memory_id in candidate_ids:
        item = survivor_items_by_id.get(memory_id)
        if item is None or (item_filter is not None and not item_filter(item)):
            continue
        if (item.promotion or {}).get('user_review') is False:
            continue
        if ledger_kinds is not None and (
            item.ledger_schema_version != 'knowledge_ledger.v1' or item.kind.value not in ledger_kinds
        ):
            continue
        candidates.append(
            {
                "id": item.memory_id,
                "content": item.content or "",
                "category": "interesting",
                "vector_score": vector_scores.get(memory_id, 0.0),
                "item": item,
            }
        )

    deduplicated = _deduplicate_canonical_search_candidates(
        candidates,
        lineage_items_by_id=lineage_items_by_id,
        survivor_items_by_id=survivor_items_by_id,
    )
    reranked = rrf_rerank(normalized_query, deduplicated, len(deduplicated))
    reranked.sort(key=_canonical_search_result_sort_key)
    if similarity_ranked:  # Keyword ids lead hybrid order, so a shared name outranks the closest memory.
        if not vector_scores:
            score_candidates_by_words(normalized_query, reranked)
        reranked.sort(key=lambda candidate: -float(candidate.get("vector_score", 0.0)))
    reranked = reranked[:capped_limit]
    # Check every evidence reference while we still have the authoritative
    # items. The public search projection deliberately omits these links.
    page = [cast(MemoryItem, candidate["item"]) for candidate in reranked]
    visible = {item.memory_id for item in visible_records(uid, page, client=client, budget=marker_budget or budget)}
    results: List[Dict[str, Any]] = []
    for candidate in reranked:
        item = cast(MemoryItem, candidate["item"])
        if item.memory_id not in visible:
            continue
        results.append(
            {
                "memory_id": item.memory_id,
                "content": item.content or "",
                "tier": item.tier.value,
                "date": item.updated_at.isoformat(),
                "visibility": item.visibility,
                "is_locked": bool((item.promotion or {}).get("is_locked", False)),
                "ledger_schema_version": item.ledger_schema_version,
                "kind": item.kind.value if item.ledger_schema_version else None,
                "subject_scope": item.subject_scope.value if item.ledger_schema_version else None,
                "slot": item.slot,
                "curation_weight": item.curation_weight,
                "intent_backed": item.intent_backed,
                "write_reason": item.write_reason.value if item.write_reason else None,
                **({"vector_score": float(candidate.get("vector_score", 0.0))} if similarity_ranked else {}),
                **(
                    {
                        "category": (item.promotion or {}).get('category') or 'interesting',
                        "kind": item.kind.value if 'kind' in item.model_fields_set else None,
                        "subject_scope": item.subject_scope.value if 'subject_scope' in item.model_fields_set else None,
                        "subject_attribution": ((item.promotion or {}).get('source_attribution') or {}).get(
                            'subject_attribution'
                        ),
                        "invalid_at": item.valid_to,
                    }
                    if owner_summary
                    else {}
                ),
            }
        )
    return results


def _ensure_control_state(uid: str, *, db_client: Any) -> MemoryControlState:
    return ensure_canonical_apply_control_state(uid, db_client=db_client)


def _ordered_capture_devices_from_evidence(raw_evidence: List[Payload]) -> tuple[List[str], Optional[str]]:
    """Unique capture device ids ordered by earliest evidence created_at, then list order."""
    keyed: list[tuple[SortKey, str]] = []
    for index, raw in enumerate(raw_evidence or []):
        device_id = raw.get("client_device_id")
        if not device_id:
            artifact_ref = _payload_or_empty(raw.get("artifact_ref"))
            device_id = artifact_ref.get("client_device_id")
        if not isinstance(device_id, str) or not device_id:
            continue
        created_at = raw.get("created_at")
        if isinstance(created_at, datetime):
            sort_key = (0, created_at)
        elif isinstance(created_at, str) and created_at.strip():
            try:
                sort_key = (0, datetime.fromisoformat(created_at.replace("Z", "+00:00")))
            except ValueError:
                sort_key = (1, index)
        else:
            sort_key = (1, index)
        keyed.append((sort_key, device_id))

    keyed.sort(key=lambda item: item[0])
    device_ids: List[str] = []
    seen: set[str] = set()
    for _, device_id in keyed:
        if device_id in seen:
            continue
        seen.add(device_id)
        device_ids.append(device_id)
    return device_ids, (device_ids[0] if device_ids else None)


def _legacy_evidence_to_memory(evidence_data: Dict[str, Any], *, conversation_id: Optional[str]) -> MemoryEvidence:
    source_id = (
        evidence_data.get("source_id")
        or conversation_id
        or (f"external:{evidence_data['evidence_id']}" if evidence_data.get("evidence_id") else None)
    )
    client_device_id = evidence_data.get("client_device_id")
    if not client_device_id:
        artifact_ref = _payload_or_empty(evidence_data.get("artifact_ref"))
        client_device_id = artifact_ref.get("client_device_id")
    if not isinstance(client_device_id, str):
        client_device_id = None
    raw_source_version = evidence_data.get("source_version")
    source_version = (
        raw_source_version.strip() if isinstance(raw_source_version, str) and raw_source_version.strip() else "v1"
    )
    raw_quote_refs = evidence_data.get("quote_refs")
    quote_refs: List[Dict[str, Any]] = []
    if isinstance(raw_quote_refs, list):
        for raw_quote_ref in cast(List[object], raw_quote_refs):
            if isinstance(raw_quote_ref, dict):
                quote_refs.append(dict(cast(Dict[str, Any], raw_quote_ref)))
    raw_artifacts = evidence_data.get("artifact_refs")
    if not isinstance(raw_artifacts, list):
        raw_artifact = evidence_data.get("artifact_ref")
        raw_artifacts = [raw_artifact] if isinstance(raw_artifact, dict) and raw_artifact else []
    artifact_refs: List[ArtifactRef] = []
    for raw_artifact in cast(List[object], raw_artifacts):
        if not isinstance(raw_artifact, dict):
            continue
        artifact_payload = dict(cast(Dict[str, Any], raw_artifact))
        artifact_payload.setdefault("preservation", ArtifactPreservationState.preserved.value)
        artifact_refs.append(ArtifactRef(**artifact_payload))
    return MemoryEvidence(
        evidence_id=evidence_data["evidence_id"],
        source_type=evidence_data.get("source_type") or "conversation",
        source_id=source_id,
        source_version=source_version,
        conversation_id=(
            conversation_id if (evidence_data.get("source_type") or "conversation") == "conversation" else None
        ),
        artifact_preservation=ArtifactPreservationState.preserved,
        artifact_refs=artifact_refs,
        quote_refs=quote_refs,
        client_device_id=client_device_id,
        lineage_id=evidence_data.get("lineage_id"),
        content_hash=evidence_data.get("content_hash"),
        captured_at=evidence_data.get("captured_at"),
        source_signal=evidence_data.get("source_signal"),
        extractor_id=evidence_data.get("extractor_id"),
        extractor_version=evidence_data.get("extractor_version"),
        capture_confidence=evidence_data.get("capture_confidence"),
        independence_group=evidence_data.get("independence_group"),
        attribution=evidence_data.get("attribution"),
    )


def _resolve_initial_tier_value(data: Dict[str, Any]) -> str:
    if data.get("ledger_schema_version") == "knowledge_ledger.v1":
        # ``tier`` is retained only as a released-client projection. Ledger
        # rows are durable at creation and never enter the ST elevation loop.
        return MemoryLayer.long_term.value
    raw_tier = data.get("memory_tier")
    if raw_tier is not None:
        if hasattr(raw_tier, "value"):
            raw_tier = raw_tier.value
        # Product/API callers may express durability intent, but only the
        # canonical admission pipeline may create Long-term rows. All ordinary
        # adapter writes enter through Short-term first.
        if str(raw_tier) == MemoryLayer.long_term.value:
            return MemoryLayer.short_term.value
        return str(raw_tier)
    durability = data.get("durability")
    if (durability or "").lower() == MemoryLayer.long_term.value:
        return MemoryLayer.short_term.value
    if _user_asserted_from_payload(data):
        return MemoryLayer.short_term.value
    return decide_initial_memory_tier(False, durability).value


def _visibility_from_payload(data: Dict[str, Any]) -> str:
    visibility = (data.get("visibility") or "private").strip()
    return visibility if visibility in _ALLOWED_MEMORY_VISIBILITIES else "private"


def _user_asserted_from_payload(data: Dict[str, Any]) -> bool:
    if "manually_added" in data:
        return bool(data.get("manually_added"))
    return bool(data.get("user_asserted"))


def _conversation_extracted_claim(data: Dict[str, Any]) -> bool:
    """True only for conversation capture. Manual/API/integration writes skip the classifier."""
    if _user_asserted_from_payload(data):
        return False
    if data.get("conversation_id"):
        return True
    for raw in data.get("evidence") or []:
        if isinstance(raw, dict) and (raw.get("source_type") or "") == "conversation":
            return True
        if getattr(raw, "source_type", None) == "conversation":
            return True
    return False


_SUBJECT_SCOPE_ALIASES = {"media_screen": MemorySubjectScope.third_party.value}
_SUBJECT_SCOPE_VALUES = {scope.value for scope in MemorySubjectScope}


def _subject_scope_from_payload(data: Dict[str, Any]) -> str:
    """Keep source ownership attribution independent from the retired belief model."""
    raw_scope = data.get("subject_scope")
    scope = str(getattr(raw_scope, "value", raw_scope) or "").strip().lower()
    scope = _SUBJECT_SCOPE_ALIASES.get(scope, scope)
    if scope in _SUBJECT_SCOPE_VALUES:
        return scope

    if _user_asserted_from_payload(data):
        return MemorySubjectScope.primary_user.value

    raw_attribution = data.get("subject_attribution")
    attribution = str(getattr(raw_attribution, "value", raw_attribution) or "").strip().lower()
    if _conversation_extracted_claim(data):
        about = data.get("about")
        user_name = data.get("user_name")
        speaker_label = data.get("speaker_label")
        if (
            classify_model_about(
                about if isinstance(about, str) else None,
                user_name=user_name if isinstance(user_name, str) else None,
                speaker_label=speaker_label if isinstance(speaker_label, str) else None,
            )
            == "primary_user"
        ):
            return MemorySubjectScope.primary_user.value
    if attribution == SubjectAttribution.user.value:
        return MemorySubjectScope.primary_user.value
    return MemorySubjectScope.third_party.value


def _product_metadata_from_payload(data: Dict[str, Any]) -> Dict[str, Any]:
    metadata: Dict[str, Any] = {}
    category = data.get("category")
    if category is not None:
        metadata["category"] = category.value if hasattr(category, "value") else str(category)
    tags = data.get("tags")
    if tags:
        metadata["tags"] = list(tags)
    if "is_locked" in data:
        metadata["is_locked"] = bool(data.get("is_locked"))
    raw_attribution = data.get("subject_attribution")
    attribution = (
        raw_attribution.value if isinstance(raw_attribution, SubjectAttribution) else str(raw_attribution or "")
    )
    if attribution not in {value.value for value in SubjectAttribution}:
        attribution = SubjectAttribution.unknown.value
    subject_entity_id = data.get("subject_entity_id")
    source_attribution: Dict[str, Any] = {
        "subject_attribution": attribution,
        "subject_entity_id": (
            subject_entity_id.strip() if isinstance(subject_entity_id, str) and subject_entity_id.strip() else None
        ),
    }
    raw_subject_kind = data.get("subject_kind")
    subject_kind = str(raw_subject_kind or "").strip().lower()
    if subject_kind in {"user", "speaker", "person", "entity", "unknown"}:
        source_attribution["subject_kind"] = subject_kind
    override = _attribution_override_from_payload(data)
    if override:
        # Audit/revert record for a capture-time re-attribution; the planner
        # reads only the three subject fields above (canonical_consolidation).
        source_attribution["override"] = override
    metadata["source_attribution"] = source_attribution
    return metadata


_ATTRIBUTION_OVERRIDE_KEYS = (
    "source",
    "question_version",
    "model",
    "p_user",
    "threshold",
    "pipeline_subject_attribution",
    "pipeline_subject_entity_id",
    "pipeline_subject_kind",
)


def _attribution_override_from_payload(data: Dict[str, Any]) -> Dict[str, Any]:
    """Read bounded legacy provenance for rows written before the owner-flip retirement."""
    raw = data.get("attribution_override")
    if not isinstance(raw, dict) or raw.get("source") != "jev":
        return {}
    override = cast(Dict[str, Any], raw)
    return {key: override[key] for key in _ATTRIBUTION_OVERRIDE_KEYS if key in override}


def _relationship_to_user_from_payload(data: Dict[str, Any]) -> str:
    raw_attribution = data.get("subject_attribution")
    attribution = (
        raw_attribution.value if isinstance(raw_attribution, SubjectAttribution) else str(raw_attribution or "")
    )
    if attribution == SubjectAttribution.user.value:
        return "self"
    return "unclear"


def _validate_memory_item_for_write(item: MemoryItem) -> MemoryItem:
    item = MemoryItem.model_validate(item.model_dump(mode="python"))
    if item.visibility not in _ALLOWED_MEMORY_VISIBILITIES:
        raise ValueError("visibility must be private, public, or shared")
    return item


def _persist_memory_item(  # pyright: ignore[reportUnusedFunction]  # intercepted by write-path contract tests
    uid: str, item: MemoryItem, *, db_client: Any
) -> None:
    item = _validate_memory_item_for_write(item)
    path = f"{MemoryCollections(uid=uid).memory_items}/{item.memory_id}"
    db_client.document(path).set(item.model_dump(mode="json"))


def _evidence_items_from_payload(data: Dict[str, Any]) -> List[MemoryEvidence]:
    conversation_id = data.get("conversation_id")
    evidence_items: List[MemoryEvidence] = []
    raw_evidence: object = data.get("evidence") or []
    for raw in cast(List[object], raw_evidence):
        raw_payload = _payload_or_empty(raw)
        if raw_payload.get("evidence_id"):
            evidence_items.append(_legacy_evidence_to_memory(raw_payload, conversation_id=conversation_id))
    if evidence_items:
        return evidence_items

    memory_id = data.get("id") or "pending"
    source_id = conversation_id or data.get("app_id") or f"external:{memory_id}"
    manually_added = bool(data.get("manually_added"))
    if conversation_id:
        source_type = "conversation"
    elif data.get("app_id"):
        source_type = f"integration:{data['app_id']}"
    else:
        source_type = "api"
    source_signal = "manual" if manually_added else "api"
    evidence = Evidence.from_source(
        source_id=source_id,
        source_type=source_type,
        source_signal=source_signal,
        extractor_id=data.get("extractor_id") or ("manual_note" if manually_added else "external_write"),
        extractor_version="v1",
        artifact_ref=data.get("artifact_ref") or {},
        independence_group=source_id,
    )
    return [_legacy_evidence_to_memory(evidence.model_dump(), conversation_id=conversation_id)]


def _read_canonical_memory_item(
    uid: str, memory_id: str, *, db_client: Any, include_inactive: bool = False, budget: Optional[ListReadBudget] = None
) -> Optional[MemoryItem]:
    path = f"{MemoryCollections(uid=uid).memory_items}/{memory_id}"
    snapshot = budgeted_document_get(db_client.document(path), budget)
    if not getattr(snapshot, "exists", False):
        return None
    item = MemoryItem(**_snapshot_payload(snapshot))
    if not include_inactive and item.status != MemoryItemStatus.active:
        return None
    if item.memory_id != memory_id:
        raise ValueError(f"canonical memory id mismatch: requested {memory_id}, found {item.memory_id}")
    if item.uid != uid:
        raise ValueError(f"canonical memory uid mismatch: expected {uid}, got {item.uid}")
    return item


def read_canonical_memory_item(
    uid: str,
    memory_id: str,
    *,
    db_client: Any = None,
    include_inactive: bool = False,
    budget: Optional[ListReadBudget] = None,
) -> Optional[MemoryItem]:
    """Read an active owner item; Review may inspect inactive rows to classify exclusion.

    With a request ``budget`` the one document read takes its per-RPC timeout
    and no retry; a deadline is :class:`ListReadBudgetExhausted`, never a 503.
    """
    client = db_client if db_client is not None else default_db_client
    return _read_canonical_memory_item(
        uid, memory_id, db_client=client, include_inactive=include_inactive, budget=budget
    )


def _canonical_extraction_apply_write(
    uid: str,
    data: Dict[str, Any],
    *,
    control: MemoryControlState,
    evidence_items: Optional[List[MemoryEvidence]] = None,
) -> tuple[CanonicalApplyWrite, str]:
    content = (data.get("content") or "").strip()
    if not content:
        raise ValueError("canonical write requires non-empty content")

    conversation_id = data.get("conversation_id")
    source_id = conversation_id or data.get("id") or "unknown"
    subject_entity_id = str(data.get("subject_entity_id") or "").strip() or None
    memory_id = data.get("id") or extraction_memory_id(
        uid=uid,
        source_id=source_id,
        content=content,
        subject_entity_id=subject_entity_id,
    )
    idempotency_identity = {"uid": uid, "source_id": source_id, "content": content}
    if data.get("ledger_schema_version") == "knowledge_ledger.v1":
        # Ledger row identity includes the intent-serving action. Two distinct
        # actions may validly derive the same text from one source; collapsing
        # them at the older extraction idempotency key would commit the wrong
        # row id and lose provenance.
        idempotency_identity["ledger_memory_id"] = memory_id
    if subject_entity_id and subject_entity_id != "user":
        idempotency_identity["subject_entity_id"] = subject_entity_id
    idempotency_key = deterministic_contract_id(
        "canonical-extraction-idempotency",
        idempotency_identity,
    )

    if evidence_items is None:
        evidence_items = _evidence_items_from_payload(data)
    raw_evidence = [
        cast(Payload, raw) for raw in cast(List[object], data.get("evidence") or []) if isinstance(raw, dict)
    ]
    device_ids, primary_device = _ordered_capture_devices_from_evidence(raw_evidence)
    promotion_metadata = dict(data["promotion"]) if isinstance(data.get("promotion"), dict) else {}
    promotion_metadata.update(_product_metadata_from_payload(data))

    ledger_schema_version = data.get("ledger_schema_version")
    patch_payload = {
        "patch_id": f"patch_{idempotency_key[:24]}",
        "packet_id": source_id,
        "run_id": f"extract_{source_id}",
        "observed_head_commit_id": control.head_commit_id,
        "idempotency_key": idempotency_key,
        "decision": DurablePatchDecision.add.value,
        "result_status": LifecycleState.active.value,
        "evidence_ids": [item.evidence_id for item in evidence_items],
        "new_memory_id": memory_id,
        "memory_text": content,
        "confidence": "medium",
        "relationship_to_user": _relationship_to_user_from_payload(data),
        "initial_tier": _resolve_initial_tier_value(data),
        "visibility": _visibility_from_payload(data),
        "user_asserted": _user_asserted_from_payload(data),
        "subject_scope": _subject_scope_from_payload(data),
    }
    for ledger_key in (
        "ledger_schema_version",
        "kind",
        "slot",
        "body",
        "valid_from",
        "valid_to",
        "curation_weight",
        "trigger_condition",
        "intent_backed",
        "write_reason",
    ):
        if ledger_key in data and data[ledger_key] is not None:
            patch_payload[ledger_key] = data[ledger_key]
    if "valid_to" not in patch_payload and data.get("invalid_at") is not None:
        patch_payload["valid_to"] = data["invalid_at"]
    # Legacy belief-model fields may still exist on stored rows, but new writes
    # follow the released memory contract and never create those fields.
    supersedes = [str(value).strip() for value in (data.get("supersedes") or []) if str(value).strip()]
    if supersedes:
        patch_payload["supersedes"] = sorted(set(supersedes))
    if promotion_metadata:
        patch_payload["promotion"] = promotion_metadata
    if data.get("subject_entity_id"):
        patch_payload["subject_entity_id"] = data["subject_entity_id"]
    if data.get("predicate"):
        patch_payload["predicate"] = data["predicate"]
    if data.get("arguments"):
        patch_payload["arguments"] = data["arguments"]
    if data.get("sensitivity_labels"):
        patch_payload["sensitivity_labels"] = data["sensitivity_labels"]
    if device_ids:
        patch_payload["capture_device_ids"] = device_ids
        patch_payload["primary_capture_device"] = primary_device

    mutation_identity = build_patch_mutation_identity(patch_payload)
    patch_payload["mutation_metadata"] = mutation_identity
    logical_payload = {
        "decision": "add",
        "memory_text": content,
        "result_status": LifecycleState.active.value,
        "subject_entity_id": data.get("subject_entity_id"),
        "predicate": data.get("predicate"),
        "arguments": data.get("arguments") or {},
        "supersedes": patch_payload.get("supersedes") or [],
        "mutation_metadata": mutation_identity,
    }
    operation = MemoryOperation.new(
        uid=uid,
        operation_type=(
            MemoryOperationType.ledger_mutation
            if ledger_schema_version == "knowledge_ledger.v1"
            else MemoryOperationType.source_candidate
        ),
        source_packet_id=source_id,
        target_memory_id=None,
        evidence_ids=[item.evidence_id for item in evidence_items],
        logical_payload=logical_payload,
        account_generation=control.account_generation,
        source_generation=control.source_generation,
        observed_head_commit_id=control.head_commit_id,
    )
    return (
        CanonicalApplyWrite(
            operation=operation,
            patch_payload=patch_payload,
            evidence=evidence_items,
        ),
        memory_id,
    )


_DUPLICATE_ADD_ROW_REASON = "add patch new_memory_id already exists"


def _existing_identical_add_row(
    uid: str,
    *,
    result: ApplyResult,
    memory_id: str,
    data: Dict[str, Any],
    db_client: Any,
) -> Optional[MemoryItem]:
    """Resolve an add collision against an already-committed identical row.

    Operation identity folds the observed head commit into the operation id, so
    a duplicate submission is only replay-idempotent while the account head has
    not moved. Re-sending the same memory after any other ledger write proposes
    a fresh operation whose add then collides with the deterministically derived
    row id. The requested row already exists with the same content, so the write
    is complete rather than failed. A collision with different content — a
    client-supplied id reused for new text — is still an error, and a row that
    is no longer active keeps failing so a resurrected id can never masquerade
    as a fresh create.
    """
    if result.status != ApplyStatus.invalid_patch or result.reason != _DUPLICATE_ADD_ROW_REASON:
        return None
    snapshot = db_client.document(f"{MemoryCollections(uid=uid).memory_items}/{memory_id}").get()
    if not getattr(snapshot, "exists", False):
        return None
    item = MemoryItem(**_snapshot_payload(snapshot))
    if not _is_live_identical_row(item, data.get("content")):
        return None
    return item


def _is_live_identical_row(item: MemoryItem, content: Any) -> bool:
    """Whether a resend of ``content`` is already satisfied by ``item``."""
    if item.status != MemoryItemStatus.active:
        return False
    if (item.promotion or {}).get("user_review") is False:
        # A rejected row remains active for audit/history, but it is not a
        # successful retry target.  Reusing it would silently resurrect a
        # user-rejected statement under the old content-derived identity.
        return False
    submitted = str(content or "").strip()
    if (item.content or "").strip() == submitted:
        return True
    promotion = item.promotion or {}
    receipt = promotion.get('processing_receipt') or {}
    # Inline normalization changes text before the create response returns.
    # A retry of that same raw submission must not mint a second memory merely
    # because the first one has already been normalized. Current lineage-bound
    # receipts cannot match a later owner edit or a rejected/tombstoned row.
    return (
        valid_required_processing_receipt(
            content=item.content or '', item_revision=item.item_revision, promotion=promotion
        )
        and receipt.get('input_hash') == hashlib.sha256(submitted.encode('utf-8')).hexdigest()
    )


_DUPLICATE_ADD_SNAPSHOT_RETRY_DELAYS: tuple[float, ...] = (0.05, 0.15, 0.3)


def _resolve_duplicate_add_row(
    uid: str,
    *,
    result: ApplyResult,
    memory_id: str,
    data: Dict[str, Any],
    db_client: Any,
) -> Optional[MemoryItem]:
    """Resolve an add collision, retrying briefly while the row is not readable yet.

    The apply transaction observed the colliding row inside its own snapshot, but
    a concurrent identical submission can return ``invalid_patch`` while the
    winning write is still landing for a plain read — the exact residue behind
    the 2026-09-11 ``canonical write failed`` family on chat/extraction writes.
    Re-read briefly before failing so an identical resubmission resolves to the
    existing row instead of surfacing a 500. Definitive conflicts — a row that
    is not active, user-rejected, or carrying different content — return None on
    every re-read and stay fail-closed.
    """
    # Only the duplicate-add collision shape can ever be resolved by a re-read;
    # any other failure (admission, inactive-source, payload mismatch,
    # exhausted-head-retry) pays nothing here and fails immediately.
    if result.status != ApplyStatus.invalid_patch or result.reason != _DUPLICATE_ADD_ROW_REASON:
        return None
    duplicate = _existing_identical_add_row(uid, result=result, memory_id=memory_id, data=data, db_client=db_client)
    if duplicate is not None:
        return duplicate
    for delay in _DUPLICATE_ADD_SNAPSHOT_RETRY_DELAYS:
        time.sleep(delay)
        snapshot = db_client.document(f"{MemoryCollections(uid=uid).memory_items}/{memory_id}").get()
        if not getattr(snapshot, "exists", False):
            continue
        return _existing_identical_add_row(uid, result=result, memory_id=memory_id, data=data, db_client=db_client)
    return None


@after_write('memory_items')
def write_canonical_extraction_memory(
    uid: str,
    data: Dict[str, Any],
    *,
    db_client: Any = None,
    evidence_items: Optional[List[MemoryEvidence]] = None,
    _ledger_authority: object | None = None,
    _direct_user_authority: object | None = None,
    required_source_item: Optional[MemoryItem] = None,
    ledger_reopen_receipt: Optional[MemoryLedgerReopenReceipt] = None,
    review_resolution: Optional[CanonicalReviewResolution] = None,
    admit_neighbors: bool = True,
) -> str:
    """Persist one memory to memory_items + ledger (extraction or external/manual writes)."""
    if data.get("ledger_schema_version") is not None and _ledger_authority is not _LEDGER_WRITE_AUTHORITY:
        raise ValueError("knowledge ledger writes require the dedicated ledger authority")
    client = db_client if db_client is not None else default_db_client
    direct_user_authorized = _direct_user_authority is _DIRECT_USER_LEDGER_WRITE_AUTHORITY
    visibility_deadline = (
        rpc_deadline.current() if direct_user_authorized and _visibility_deadline.get() is not None else None
    )
    writer_class = (
        MemoryWriterClass.user
        if direct_user_authorized
        else (
            MemoryWriterClass.ledger
            if data.get("ledger_schema_version") == _LEDGER_SCHEMA_VERSION
            else MemoryWriterClass.compatibility
        )
    )

    def plan() -> tuple[CanonicalApplyWrite, str]:
        control = _ensure_control_state(uid, db_client=client)
        require_writer_admitted(control, writer_class)
        return _canonical_extraction_apply_write(uid, data, control=control, evidence_items=evidence_items)

    write, memory_id = plan()
    result = None
    apply_patch = (
        apply_direct_user_long_term_patch_firestore if direct_user_authorized else apply_long_term_patch_firestore
    )
    max_attempts = _VISIBILITY_MUTATION_MAX_ATTEMPTS if visibility_deadline is not None else 3
    for attempt in range(1, max_attempts + 1):
        abort = None
        try:
            result = apply_patch(
                uid=uid,
                operation_id=write.operation.operation_id,
                patch_payload=write.patch_payload,
                proposed_operation=write.operation,
                proposed_evidence=write.evidence,
                review_resolution=review_resolution,
                required_source_item=required_source_item,
                ledger_reopen_receipt=ledger_reopen_receipt,
                allow_ledger_migration=False,
                db_client=client,
                single_transaction_attempt=visibility_deadline is not None,
            )
        except DestructiveOperationInProgress as exc:
            raise account_gate_busy_http_exception() from exc
        except Exception as exc:
            if visibility_deadline is None or not is_transaction_retry_failure(exc):
                raise
            abort = exc
        else:
            if result.status != ApplyStatus.retryable_head_mismatch:
                break
        if visibility_deadline is not None:
            if not _visibility_retry_wait(attempt, visibility_deadline):
                reason = "firestore_abort" if abort is not None else "head_mismatch"
                raise _visibility_contention_exhausted("materialize", attempt, reason) from abort
            write, memory_id = plan()
    assert result is not None
    if result.status not in {ApplyStatus.committed, ApplyStatus.idempotent_skip}:
        duplicate_row = _resolve_duplicate_add_row(
            uid,
            result=result,
            memory_id=memory_id,
            data=data,
            db_client=client,
        )
        if duplicate_row is None:
            raise RuntimeError(f"canonical write failed: {result.status} ({result.reason})")
        logger.info(
            "canonical duplicate add resolved to existing row uid=%s memory_id=%s",
            uid,
            duplicate_row.memory_id,
        )
        assert_legal_state(
            DomainMemoryLayer(duplicate_row.tier.value),
            physical_status_to_record_status(duplicate_row.status.value),
            MemoryProcessingState(duplicate_row.processing_state.value),
        )
        return duplicate_row.memory_id

    committed_id = memory_id
    if result.memory_items:
        committed_id = result.memory_items[0].memory_id
    elif result.operation.committed_memory_item_ids:
        committed_id = result.operation.committed_memory_item_ids[0]

    item = result.memory_items[0] if result.memory_items else None
    if item is None and result.status == ApplyStatus.idempotent_skip:
        snapshot = client.document(f"{MemoryCollections(uid=uid).memory_items}/{committed_id}").get()
        if getattr(snapshot, "exists", False):
            item = MemoryItem(**_snapshot_payload(snapshot))

    if item is not None:
        assert_legal_state(
            DomainMemoryLayer(item.tier.value),
            physical_status_to_record_status(item.status.value),
            MemoryProcessingState(item.processing_state.value),
        )
        process_required_after_capture(uid, item, db_client=client)

    return committed_id


_EXTERNAL_EVIDENCE_REISSUE_LIMIT = 25
_EXTERNAL_MEMORY_ID_REISSUE_LIMIT = 25
_EXTERNAL_WRITE_CONFLICT_ATTEMPTS = 3


def _is_content_derived_memory_id(memory_id: Any, content: Any) -> bool:
    # Only an id derived from this exact text may move. A caller-supplied id
    # reused for different text is a genuine conflict and keeps failing.
    text = str(content or "")
    return bool(memory_id) and memory_id in {document_id_from_seed(text), document_id_from_seed(text.strip())}


def _available_external_memory_id(uid: str, memory_id: str, content: Any, *, db_client: Any) -> str:
    """Return the row id an external create should write, given rows that already hold its identity.

    External memory ids are derived from the submitted text, but a row keeps its
    id when it is edited, superseded, or rejected. A resend of the original text
    would then collide with a row that no longer holds it and fail the add on
    every retry (#17296). The user does not have that text any more, so the
    resend is a new memory and gets a fresh identity, as a re-add after delete
    does. The reissued id is deterministic, so retrying the same resend still
    lands on one row, and a row that does hold the text is reused.
    """
    collections = MemoryCollections(uid=uid)
    candidate = memory_id
    for attempt in range(1, _EXTERNAL_MEMORY_ID_REISSUE_LIMIT + 1):
        snapshot = db_client.document(f"{collections.memory_items}/{candidate}").get()
        if not getattr(snapshot, "exists", False):
            return candidate
        if _is_live_identical_row(MemoryItem(**_snapshot_payload(snapshot)), content):
            return candidate
        candidate = (
            "mem_"
            + deterministic_contract_id(
                "canonical-external-memory-occupied-reissue",
                {"uid": uid, "memory_id": memory_id, "attempt": attempt},
            )[:32]
        )
    raise RuntimeError("canonical external write exhausted memory identity reissues")


_EXTERNAL_EVIDENCE_SOURCE_IDENTITY_FIELDS = set(EVIDENCE_IDENTITY_FIELDS) - {"evidence_id"}


def _external_evidence_source_identity(evidence: MemoryEvidence) -> Dict[str, Any]:
    """Immutable identity fields that name the source an evidence id stands for."""
    return evidence.model_dump(mode="json", include=_EXTERNAL_EVIDENCE_SOURCE_IDENTITY_FIELDS)


def _reissued_external_evidence(
    uid: str,
    evidence_items: List[MemoryEvidence],
    *,
    db_client: Any,
) -> List[MemoryEvidence]:
    """Mint a fresh evidence identity when an external submission reuses a taken one.

    External evidence ids are derived from the submitted content, and evidence
    source_state is monotonic per identity. Deleting a memory tombstones its
    evidence, so re-adding the same text would otherwise reuse the tombstoned
    identity and fail the apply source gate on every retry. The new submission is
    a new source artifact and gets its own identity; the tombstone stays retired.
    Conversation-sourced evidence keeps the retired identity: a deleted
    conversation is a deleted source, not a fresh one.
    """
    collections = MemoryCollections(uid=uid)
    reissued: List[MemoryEvidence] = []
    for item in evidence_items:
        if item.conversation_id or item.source_type == "conversation":
            reissued.append(item)
            continue
        proposed_identity = _external_evidence_source_identity(item)
        evidence_id = item.evidence_id
        for attempt in range(1, _EXTERNAL_EVIDENCE_REISSUE_LIMIT + 1):
            snapshot = db_client.document(f"{collections.memory_evidence}/{evidence_id}").get()
            if not getattr(snapshot, "exists", False):
                break
            stored = _snapshot_payload(snapshot)
            if SourceState(stored.get("source_state") or SourceState.active.value) == SourceState.active:
                if _external_evidence_source_identity(MemoryEvidence(**stored)) == proposed_identity:
                    break
            evidence_id = (
                "ev_"
                + deterministic_contract_id(
                    "canonical-external-evidence-reissue",
                    {
                        "evidence_id": item.evidence_id,
                        "identity": proposed_identity,
                        "attempt": attempt,
                    },
                )[:32]
            )
        else:
            raise RuntimeError("canonical external write exhausted evidence identity reissues")
        reissued.append(
            item if evidence_id == item.evidence_id else item.model_copy(update={"evidence_id": evidence_id})
        )
    return reissued


def write_canonical_external_memory(
    uid: str,
    data: Dict[str, Any],
    *,
    db_client: Any = None,
    review_resolution: Optional[CanonicalReviewResolution] = None,
) -> str:
    """Persist a manual/API/integration memory via the canonical apply path.

    After writer-mode cutover these creates stay admitted as user writes so
    POST /v3/memories and desktop create_memory do not 503 in ledger mode.
    """
    if data.get("ledger_schema_version") is not None:
        raise ValueError("knowledge ledger writes require the dedicated ledger authority")
    client = db_client if db_client is not None else default_db_client
    original_evidence = _evidence_items_from_payload(data)
    original_memory_id = str(data.get("id") or "").strip()
    was_privacy_deleted = False
    if original_memory_id:
        receipt = client.document(
            f"{MemoryCollections(uid=uid).memory_deletion_receipts}/"
            f"{privacy_deletion_receipt_id(uid, original_memory_id)}"
        ).get()
        was_privacy_deleted = bool(getattr(receipt, "exists", False))
    has_conversation_evidence = any(
        item.conversation_id or item.source_type == "conversation" for item in original_evidence
    )
    is_content_derived = _is_content_derived_memory_id(original_memory_id, data.get("content"))
    last_conflict: Optional[EvidenceIdentityConflict] = None
    memory_id: Optional[str] = None
    for _conflict_attempt in range(_EXTERNAL_WRITE_CONFLICT_ATTEMPTS):
        if not was_privacy_deleted and is_content_derived:
            snapshot = client.document(f"{MemoryCollections(uid=uid).memory_items}/{original_memory_id}").get()
            if getattr(snapshot, "exists", False) and _is_live_identical_row(
                MemoryItem(**_snapshot_payload(snapshot)), data.get("content")
            ):
                return original_memory_id
        payload = dict(data)
        reissued_evidence = _reissued_external_evidence(uid, original_evidence, db_client=client)
        if was_privacy_deleted and not has_conversation_evidence:
            reissued_evidence = [
                item.model_copy(update={"evidence_id": f"ev_{secrets.token_hex(16)}"}) for item in original_evidence
            ]
            payload["id"] = f"mem_{secrets.token_hex(16)}"
        if _is_content_derived_memory_id(payload.get("id"), payload.get("content")):
            payload["id"] = _available_external_memory_id(
                uid, str(payload["id"]), payload.get("content"), db_client=client
            )
        try:
            memory_id = write_canonical_extraction_memory(
                uid,
                payload,
                db_client=client,
                evidence_items=reissued_evidence,
                review_resolution=review_resolution,
                _direct_user_authority=_DIRECT_USER_LEDGER_WRITE_AUTHORITY,
                admit_neighbors=False,
            )
        except EvidenceIdentityConflict as exc:
            if was_privacy_deleted or has_conversation_evidence or not is_content_derived:
                raise
            last_conflict = exc
            continue
        break
    if memory_id is None:
        assert last_conflict is not None
        raise last_conflict
    return memory_id


def write_canonical_knowledge_ledger_memory(
    uid: str,
    data: Dict[str, Any],
    *,
    db_client: Any = None,
    required_source_item: Optional[MemoryItem] = None,
    ledger_reopen_receipt: Optional[MemoryLedgerReopenReceipt] = None,
) -> str:
    """Dedicated canonical boundary for exactly ``knowledge_ledger.v1`` rows."""
    if data.get("ledger_schema_version") != "knowledge_ledger.v1":
        raise ValueError("dedicated ledger writes require knowledge_ledger.v1")
    client = db_client if db_client is not None else default_db_client
    reopen_evidence = (
        _evidence_items_from_payload(data)
        if ledger_reopen_receipt is not None
        else _reissued_external_evidence(
            uid,
            _evidence_items_from_payload(data),
            db_client=client,
        )
    )
    return write_canonical_extraction_memory(
        uid,
        data,
        db_client=client,
        _ledger_authority=_LEDGER_WRITE_AUTHORITY,
        required_source_item=required_source_item,
        ledger_reopen_receipt=ledger_reopen_receipt,
        evidence_items=reopen_evidence,
    )


def write_canonical_direct_user_knowledge_ledger_memory(
    uid: str,
    data: Dict[str, Any],
    *,
    db_client: Any = None,
    required_source_item: Optional[MemoryItem] = None,
    ledger_reopen_receipt: Optional[MemoryLedgerReopenReceipt] = None,
) -> str:
    """Dedicated boundary for an explicit user fact or correction append."""

    evidence = _evidence_items_from_payload(data)
    is_initial_user_fact = (
        data.get("ledger_schema_version") == _LEDGER_SCHEMA_VERSION
        and data.get("write_reason") == LedgerWriteReason.direct_user_statement.value
        and data.get("user_asserted") is True
        and not data.get("supersedes")
        and ledger_reopen_receipt is None
        and any(item.source_type == "explicit_user_statement" for item in evidence)
    )
    is_user_amendment = (
        data.get("ledger_schema_version") == _LEDGER_SCHEMA_VERSION
        and data.get("write_reason") == LedgerWriteReason.direct_user_statement.value
        and data.get("user_asserted") is True
        and (bool(data.get("supersedes")) or ledger_reopen_receipt is not None)
        and any(
            item.source_type in {"explicit_user_correction", "explicit_user_reopen", "explicit_user_revert"}
            for item in evidence
        )
    )
    if not (is_initial_user_fact or is_user_amendment):
        raise ValueError("direct user ledger writes require an explicit user fact or append authority")
    client = db_client if db_client is not None else default_db_client
    evidence_items = (
        evidence if ledger_reopen_receipt is not None else _reissued_external_evidence(uid, evidence, db_client=client)
    )
    return write_canonical_extraction_memory(
        uid,
        data,
        db_client=client,
        _ledger_authority=_LEDGER_WRITE_AUTHORITY,
        _direct_user_authority=_DIRECT_USER_LEDGER_WRITE_AUTHORITY,
        required_source_item=required_source_item,
        ledger_reopen_receipt=ledger_reopen_receipt,
        evidence_items=evidence_items,
    )


def close_canonical_ledger_item(
    uid: str,
    memory_id: str,
    *,
    valid_to: Optional[datetime] = None,
    db_client: Any = None,
) -> MemoryItem:
    """Close one ledger row while preserving it as searchable history."""
    client = db_client if db_client is not None else default_db_client

    def already_closed() -> Optional[MemoryItem]:
        existing = _read_canonical_memory_item_for_lineage(uid, memory_id, db_client=client)
        if existing is None or existing.ledger_schema_version != "knowledge_ledger.v1":
            return None
        if existing.status != MemoryItemStatus.superseded or existing.valid_to is None:
            return None
        if valid_to is not None and existing.valid_to != valid_to:
            raise ValueError("ledger row was already closed at a different valid_to")
        return existing

    closed = already_closed()
    if closed is not None:
        return closed

    def build_patch(item: MemoryItem, now: datetime) -> Tuple[Payload, Payload]:
        if item.ledger_schema_version != "knowledge_ledger.v1":
            raise ValueError("only knowledge ledger rows may be closed with this operation")
        closed_at = valid_to or now
        if closed_at.tzinfo is None or closed_at.utcoffset() is None:
            raise ValueError("valid_to must be timezone-aware")
        if closed_at < (item.valid_from or item.captured_at):
            raise ValueError("valid_to must not precede valid_from")
        return (
            {"result_status": LifecycleState.superseded.value},
            {"valid_to": closed_at},
        )

    try:
        _, updated = _apply_canonical_user_mutation(
            uid,
            memory_id,
            mutation_kind="ledger_close",
            build_patch=build_patch,
            operation_type=MemoryOperationType.ledger_mutation,
            db_client=client,
        )
    except ValueError as exc:
        # A concurrent close may win after our initial active read. Re-read
        # non-active history and accept only the identical terminal outcome.
        closed = already_closed()
        if closed is None:
            raise exc
        return closed
    return updated


def close_canonical_legacy_generated_history(
    uid: str,
    memory_id: str,
    *,
    expected_item_revision: int,
    expected_tier: MemoryLayer,
    valid_to: Optional[datetime] = None,
    db_client: Any = None,
) -> MemoryItem:
    """Idempotently close one surviving legacy Short-term row as history."""
    client = db_client if db_client is not None else default_db_client

    def already_closed() -> Optional[MemoryItem]:
        item = _read_canonical_memory_item_for_lineage(uid, memory_id, db_client=client)
        if (
            item is not None
            and item.status == MemoryItemStatus.superseded
            and item.arguments.get("history_class") == "legacy_generated"
            and item.valid_to is not None
        ):
            return item
        return None

    if closed := already_closed():
        return closed

    def build_patch(item: MemoryItem, now: datetime) -> Tuple[Payload, Payload]:
        if item.item_revision != expected_item_revision:
            raise ValueError("legacy Short-term adjudication source revision changed")
        if (
            item.tier != expected_tier
            or item.status != MemoryItemStatus.active
            or item.ledger_schema_version is not None
        ):
            raise ValueError("only active pre-ledger Short-term rows may be adjudicated")
        closed_at = valid_to or now
        if closed_at.tzinfo is None or closed_at.utcoffset() is None:
            raise ValueError("legacy Short-term adjudication valid_to must be timezone-aware")
        subject_scope = (
            MemorySubjectScope.third_party
            if item.subject_entity_id and item.subject_entity_id != "user"
            else MemorySubjectScope.primary_user
        )
        # This is not merely an inactive pre-ledger row. Give the preserved
        # record the canonical ledger shape and exact migration provenance so
        # the explicit historical-fact tool can retrieve it while every
        # current/default prompt path continues to exclude it.
        return (
            {"result_status": LifecycleState.superseded.value},
            {
                "valid_to": max(closed_at, item.captured_at),
                "arguments": {**item.arguments, "history_class": "legacy_generated"},
                "ledger_schema_version": _LEDGER_SCHEMA_VERSION,
                "kind": MemoryKind.fact.value,
                "subject_scope": subject_scope.value,
                "intent_backed": False,
                "write_reason": LedgerWriteReason.legacy_migration.value,
            },
        )

    try:
        _, updated = _apply_canonical_user_mutation(
            uid,
            memory_id,
            mutation_kind=f"legacy_short_term_adjudication:r{expected_item_revision}",
            build_patch=build_patch,
            operation_type=MemoryOperationType.ledger_mutation,
            allow_ledger_migration=True,
            db_client=client,
        )
    except ValueError as exc:
        if closed := already_closed():
            return closed
        raise exc
    return updated


def _read_replacement_control(uid: str, *, db_client: Any) -> MemoryControlState:
    return ensure_canonical_apply_control_state(uid, db_client=db_client)


def _replacement_memory_id(uid: str, conversation_id: str, data: Dict[str, Any]) -> str:
    return data.get("id") or extraction_memory_id(
        uid=uid,
        source_id=conversation_id,
        content=str(data.get("content") or "").strip(),
        subject_entity_id=str(data.get("subject_entity_id") or "").strip() or None,
    )


def _conversation_replacement_payload(
    uid: str,
    conversation_id: str,
    data: Dict[str, Any],
    *,
    source_generation: int,
) -> Dict[str, Any]:
    payload = copy.deepcopy(data)
    content = str(payload.get("content") or "").strip()
    if not content:
        raise ValueError("canonical conversation replacement requires non-empty content")
    memory_id = _replacement_memory_id(uid, conversation_id, payload)
    payload["id"] = memory_id
    payload["conversation_id"] = conversation_id
    source_version = f"source_generation:{source_generation}"
    raw_evidence = payload.get("evidence")
    if not isinstance(raw_evidence, list) or not raw_evidence:
        raise ValueError("canonical conversation replacement requires source evidence")
    for index, raw in enumerate(cast(List[object], raw_evidence)):
        if not isinstance(raw, dict):
            raise ValueError("canonical conversation replacement evidence must be an object")
        evidence = cast(Payload, raw)
        evidence_id = (
            "ev_"
            + deterministic_contract_id(
                "canonical-conversation-evidence",
                {
                    "uid": uid,
                    "source_id": conversation_id,
                    "source_version": source_version,
                    "memory_id": memory_id,
                    "index": index,
                },
            )[:32]
        )
        evidence.update(
            {
                "evidence_id": evidence_id,
                "source_id": conversation_id,
                "source_type": "conversation",
                "source_version": source_version,
            }
        )
        quote_refs = evidence.get("quote_refs")
        if isinstance(quote_refs, list):
            for raw_quote in cast(List[object], quote_refs):
                if isinstance(raw_quote, dict):
                    cast(Payload, raw_quote).update(
                        {
                            "source_id": conversation_id,
                            "source_version": source_version,
                        }
                    )
    return payload


def _conversation_replacement_digest(
    uid: str,
    conversation_id: str,
    items: List[Dict[str, Any]],
) -> str:
    semantic_items: List[Dict[str, Any]] = []
    for item in items:
        evidence_payloads: List[Dict[str, Any]] = []
        raw_evidence = item.get("evidence")
        if isinstance(raw_evidence, list):
            for raw in cast(List[object], raw_evidence):
                if not isinstance(raw, dict):
                    continue
                evidence = cast(Payload, raw)
                evidence_payloads.append(
                    {
                        "source_type": evidence.get("source_type"),
                        "source_signal": evidence.get("source_signal"),
                        "extractor_id": evidence.get("extractor_id"),
                        "extractor_version": evidence.get("extractor_version"),
                        "artifact_ref": evidence.get("artifact_ref") or {},
                        "client_device_id": evidence.get("client_device_id"),
                        "quote_refs": evidence.get("quote_refs") or [],
                        "lineage_id": evidence.get("lineage_id"),
                        "independence_group": evidence.get("independence_group"),
                        "attribution": evidence.get("attribution"),
                    }
                )
        semantic_items.append(
            {
                "id": item.get("id"),
                "content": item.get("content"),
                "category": item.get("category"),
                "tags": item.get("tags") or [],
                "visibility": item.get("visibility"),
                "subject_entity_id": item.get("subject_entity_id"),
                "subject_attribution": item.get("subject_attribution"),
                "subject_kind": item.get("subject_kind"),
                "sensitivity_labels": item.get("sensitivity_labels") or [],
                "evidence": evidence_payloads,
            }
        )
    semantic_items.sort(key=lambda item: (str(item.get("id") or ""), str(item.get("content") or "")))
    return deterministic_contract_id(
        "canonical-conversation-source-replacement",
        {
            "uid": uid,
            "conversation_id": conversation_id,
            "items": semantic_items,
        },
    )


def _backoff_before_replacement_retry(attempt: int, schedule: Sequence[float]) -> None:
    """Pause between conversation-replacement conflict rounds.

    A zero or missing entry keeps the round immediate, which is what callers
    that own an outer converging loop pass.
    """
    if attempt >= len(schedule):
        return
    delay = schedule[attempt]
    if delay > 0:
        time.sleep(delay)


def _content_key(content: Any) -> str:
    return " ".join(str(content or "").split()).casefold()


def _user_kept_source_items(source_items: List[MemoryItem]) -> List[MemoryItem]:
    """Rows the user wrote, corrected, approved or rejected, with the rows already merged into them."""
    kept = {
        item.memory_id: item
        for item in source_items
        if item.user_asserted or (item.promotion or {}).get("user_review") is not None
    }
    found = bool(kept)
    while found:
        merged = {
            item.memory_id: item
            for item in source_items
            if item.memory_id not in kept and (item.canonical_memory_id or item.superseded_by or "").strip() in kept
        }
        kept.update(merged)
        found = bool(merged)
    return list(kept.values())


def _skipped_candidate_ids(
    uid: str,
    conversation_id: str,
    items: List[Dict[str, Any]],
    *,
    source_items: List[MemoryItem],
    kept_items: List[MemoryItem],
    db_client: Any,
) -> set[str]:
    """Extracted ids that repeat a row the user decided on, or a memory the user deleted."""
    source_ids = {item.memory_id for item in source_items}
    kept_ids = {item.memory_id for item in kept_items}
    kept_content = {_content_key(item.content) for item in kept_items if item.content}
    receipts = MemoryCollections(uid=uid).memory_deletion_receipts
    skipped: set[str] = set()
    for item in items:
        memory_id = _replacement_memory_id(uid, conversation_id, item)
        if memory_id in kept_ids or _content_key(item.get("content")) in kept_content:
            skipped.add(memory_id)
        elif memory_id not in source_ids:
            receipt = db_client.document(f"{receipts}/{privacy_deletion_receipt_id(uid, memory_id)}").get()
            if getattr(receipt, "exists", False):
                skipped.add(memory_id)
    return skipped


def replace_conversation_sourced_memories(
    uid: str,
    conversation_id: str,
    items: List[Dict[str, Any]],
    *,
    db_client: Any = None,
    conflict_backoff_seconds: Sequence[float] = _REPLACEMENT_CONFLICT_BACKOFF_SECONDS,
    empty_set_intent: str = "retraction",
    claim_destructive_gate: bool = True,
    effect_source: ConversationEffectSource | None = None,
) -> Dict[str, Any]:
    """Atomically replace one conversation's complete canonical memory set.

    Every same-account canonical write races the account-global control CAS, so
    a conflicted round must re-plan against the control the peer left behind.
    ``conflict_backoff_seconds`` bounds those rounds: one entry per retry, and
    the number of attempts is ``len(...) + 1``.

    ``empty_set_intent`` states what an empty ``items`` means for this caller
    (FC-destructive-gate-keyed-on-proxy-for-intent: emptiness alone cannot
    carry intent). ``"retraction"`` — the default, and the only meaning before
    this parameter existed — treats it as "remove this conversation's rows",
    which demands ``explicit_memory_deletion`` authority whenever rows exist.
    ``"extraction"`` declares the empty set an extraction outcome: when the
    conversation already has rows and no deletion gate is held, the existing
    rows are kept and the call resolves as a no-op instead of failing —
    extraction variance is not permission to destroy knowledge.

    ``claim_destructive_gate`` is True for account-scale privacy deletion.
    Sync-bridge donor retraction passes False: it still retracts rows, but
    fences against a live wipe instead of taking the exclusive account lock.
    """
    if empty_set_intent not in {"retraction", "extraction"}:
        raise ValueError(f"unknown empty_set_intent: {empty_set_intent!r}")
    client = db_client if db_client is not None else default_db_client
    extracted_items = items
    last_conflict: Optional[ConversationSourceReplacementConflict] = None
    for _attempt in range(len(conflict_backoff_seconds) + 1):
        observed_control = _read_replacement_control(uid, db_client=client)
        expected_source_items = [
            item
            for item in fetch_authoritative_product_memory_items_for_source(
                uid,
                conversation_id,
                db_client=client,
            )
            if item.status != MemoryItemStatus.tombstoned and _item_sourced_from_conversation(item, conversation_id)
        ]
        skipped_ids: set[str] = set()
        if extracted_items:
            # New extraction never outranks the user. A deliberate retraction (no items) removes every row.
            kept_items = _user_kept_source_items(expected_source_items)
            skipped_ids = _skipped_candidate_ids(
                uid,
                conversation_id,
                extracted_items,
                source_items=expected_source_items,
                kept_items=kept_items,
                db_client=client,
            )
            kept_ids = {item.memory_id for item in kept_items}
            expected_source_items = [item for item in expected_source_items if item.memory_id not in kept_ids]
            items = [
                item
                for item in extracted_items
                if _replacement_memory_id(uid, conversation_id, item) not in skipped_ids
            ]
            if not items:
                # Same outcome as an extraction that found nothing: existing rows stay.
                return {
                    "retracted_memory_ids": [],
                    "committed_memory_ids": [],
                    "reactivated_memory_ids": [],
                    "vector_delete_ids": [],
                    "tombstoned_evidence_ids": [],
                    "source_generation": observed_control.source_generation,
                    "skipped_memory_ids": sorted(skipped_ids),
                }
        replacement_digest = _conversation_replacement_digest(uid, conversation_id, items)
        replacement_id = f"replace_{replacement_digest[:32]}"
        if not items:
            # On deletion, walk the full superseded predecessor tree below every
            # source item so merged facts and multi-hop chains are visible inside
            # the transaction (a superseded intermediate row may also need to be
            # tombstoned or reactivated).
            seen_ids = {item.memory_id for item in expected_source_items}
            frontier = sorted(seen_ids)
            expected_reactivation_items: List[MemoryItem] = []
            for _hop in range(16):
                if not frontier:
                    break
                next_frontier: List[str] = []
                for item in fetch_authoritative_superseded_memory_items_for_targets(
                    uid,
                    frontier,
                    db_client=client,
                ):
                    if item.memory_id in seen_ids:
                        continue
                    seen_ids.add(item.memory_id)
                    if item.source_state == SourceState.active and not _item_sourced_from_conversation(
                        item, conversation_id
                    ):
                        expected_reactivation_items.append(item)
                        next_frontier.append(item.memory_id)
                frontier = sorted(next_frontier)
        else:
            terminal_source_ids = sorted(
                retracted_lineage_target_ids({item.memory_id: item for item in expected_source_items})
            )
            expected_reactivation_items = [
                item
                for item in fetch_authoritative_superseded_memory_items_for_targets(
                    uid,
                    terminal_source_ids,
                    db_client=client,
                )
                if item.source_state == SourceState.active
                and not _item_sourced_from_conversation(item, conversation_id)
            ]
        if not items and not expected_source_items:
            # Nothing extracted, and nothing of this conversation's already in
            # the ledger. Falling through sends an empty write set into
            # ``replace_conversation_source_firestore``, whose empty-replacement
            # branch demands an ``explicit_memory_deletion`` token -- a
            # deliberate rule, because emptying a conversation normally
            # *retracts* its rows.
            #
            # Emptiness alone cannot tell the two callers apart. An explicit
            # retraction that happens to remove nothing must still be recorded,
            # advancing the source generation (WS-J delete-privacy contract).
            # Conversation finalization that simply extracted nothing is an
            # ordinary outcome owing no record, and holds no gate -- so it died
            # here with LegalHoldAuthorityUnavailable.
            #
            # The gate itself is what distinguishes them, so ask it without
            # letting the answer be fatal. Holding it means a deliberate
            # deletion: fall through and record. Not holding it means there is
            # provably nothing to do and no authority is required.
            #
            # This never relaxes the rule: an empty replacement that would
            # genuinely retract rows has a non-empty ``expected_source_items``,
            # never reaches here, and is still refused without authority.
            # ``expected_reactivation_items`` derives from
            # ``terminal_source_ids``, itself derived from
            # ``expected_source_items``, so it is necessarily empty here too.
            if not claim_destructive_gate:
                return {
                    "retracted_memory_ids": [],
                    "committed_memory_ids": [],
                    "reactivated_memory_ids": [],
                    "vector_delete_ids": [],
                    "tombstoned_evidence_ids": [],
                    "source_generation": observed_control.source_generation,
                }
            try:
                current_destructive_operation_token(uid, kind="explicit_memory_deletion")
            except LegalHoldAuthorityUnavailable:
                return {
                    "retracted_memory_ids": [],
                    "committed_memory_ids": [],
                    "reactivated_memory_ids": [],
                    "vector_delete_ids": [],
                    "tombstoned_evidence_ids": [],
                    "source_generation": observed_control.source_generation,
                }
        if not items and expected_source_items and empty_set_intent == "extraction":
            # An extraction that produced nothing over a conversation that
            # already has canonical rows. Falling through would retract those
            # rows, and the retraction branch rightly demands an
            # ``explicit_memory_deletion`` token the extraction path never
            # holds — the residual LegalHoldAuthorityUnavailable 500s on
            # conversation reprocess after #12410. Extraction emptiness is
            # model variance, not deletion intent: keep the rows and resolve
            # as a no-op. A caller that genuinely holds the deletion gate is
            # performing a deliberate deletion and still falls through so the
            # retraction is recorded.
            try:
                current_destructive_operation_token(uid, kind="explicit_memory_deletion")
            except LegalHoldAuthorityUnavailable:
                logger.info(
                    "conversation extraction was empty; keeping %d existing canonical rows uid=%s conversation_id=%s",
                    len(expected_source_items),
                    uid,
                    conversation_id,
                )
                return {
                    "retracted_memory_ids": [],
                    "committed_memory_ids": [],
                    "reactivated_memory_ids": [],
                    "vector_delete_ids": [],
                    "tombstoned_evidence_ids": [],
                    "source_generation": observed_control.source_generation,
                }
        confirmed_control = _read_replacement_control(uid, db_client=client)
        if (
            observed_control.head_commit_id != confirmed_control.head_commit_id
            or observed_control.account_generation != confirmed_control.account_generation
            or observed_control.source_generation != confirmed_control.source_generation
            or observed_control.commit_sequence != confirmed_control.commit_sequence
        ):
            last_conflict = ConversationSourceReplacementConflict(
                "memory control changed during conversation source scan"
            )
            _backoff_before_replacement_retry(_attempt, conflict_backoff_seconds)
            continue
        observed_control = confirmed_control
        next_generation = observed_control.source_generation + 1
        prepared_payloads = [
            _conversation_replacement_payload(
                uid,
                conversation_id,
                item,
                source_generation=next_generation,
            )
            for item in items
        ]
        planning_control = observed_control.model_copy(
            update={
                "source_generation": next_generation,
                "updated_at": datetime.now(timezone.utc),
            }
        )
        replacement_operation = MemoryOperation.new(
            uid=uid,
            operation_type=MemoryOperationType.source_replacement,
            source_packet_id=conversation_id,
            target_memory_id=None,
            evidence_ids=[],
            logical_payload={
                "decision": "source_replace",
                "replacement_id": replacement_id,
                "replacement_digest": replacement_digest,
                "conversation_id": conversation_id,
                "new_memory_ids": sorted(str(payload.get("id") or "") for payload in prepared_payloads),
            },
            account_generation=planning_control.account_generation,
            source_generation=planning_control.source_generation,
            observed_head_commit_id=planning_control.head_commit_id,
        )
        replacement_commit_id = planning_control.next_commit_id(replacement_operation.operation_id)
        planning_control = planning_control.advance_head(replacement_commit_id)
        writes: List[CanonicalApplyWrite] = []
        for payload in prepared_payloads:
            write, _ = _canonical_extraction_apply_write(uid, payload, control=planning_control)
            preview_payload = dict(write.patch_payload)
            preview_payload["evidence"] = write.evidence
            preview = apply_long_term_patch_transaction(
                control_state=planning_control,
                operation=write.operation,
                patch_payload=preview_payload,
            )
            if preview.status != ApplyStatus.committed:
                raise RuntimeError(
                    f"canonical conversation replacement planning failed: " f"{preview.status.value} ({preview.reason})"
                )
            writes.append(write)
            planning_control = preview.control_state
        try:
            preserved_evidence_ids: set[str] = set()
            if not items:
                expected_source_ids = {item.memory_id for item in expected_source_items}
                candidate_by_source: dict[str, set[str]] = {}
                for item in expected_source_items:
                    for ev in item.evidence:
                        if ev.source_type == "agent_conclusion" and ev.source_id and ev.source_id != conversation_id:
                            candidate_by_source.setdefault(ev.source_id, set()).add(ev.evidence_id)
                for source_id, candidate_ids in sorted(candidate_by_source.items()):
                    for other_item in fetch_authoritative_product_memory_items_for_source(
                        uid,
                        source_id,
                        db_client=client,
                    ):
                        if (
                            other_item.status == MemoryItemStatus.tombstoned
                            or other_item.memory_id in expected_source_ids
                        ):
                            continue
                        for ev in other_item.evidence:
                            if ev.evidence_id in candidate_ids:
                                preserved_evidence_ids.add(ev.evidence_id)
            result = replace_conversation_source_firestore(
                uid=uid,
                conversation_id=conversation_id,
                replacement_id=replacement_id,
                replacement_digest=replacement_digest,
                replacement_operation=replacement_operation,
                observed_control=observed_control,
                expected_source_items=expected_source_items,
                expected_reactivation_items=expected_reactivation_items,
                writes=writes,
                deletion_gate_token=(
                    current_destructive_operation_token(uid, kind="explicit_memory_deletion")
                    if not items and claim_destructive_gate
                    else None
                ),
                require_deletion_gate=bool(not items and claim_destructive_gate),
                effect_source=effect_source,
                preserved_evidence_ids=sorted(preserved_evidence_ids),
                db_client=client,
            )
            break
        except DestructiveOperationInProgress as exc:
            raise account_gate_busy_http_exception() from exc
        except ConversationSourceReplacementConflict as exc:
            last_conflict = exc
            _backoff_before_replacement_retry(_attempt, conflict_backoff_seconds)
    else:
        raise ConversationReplacementConflictError(
            "canonical conversation replacement conflicted repeatedly"
        ) from last_conflict

    committed_ids = set(result.committed_memory_ids)
    cleanup_ids = [memory_id for memory_id in result.retracted_memory_ids if memory_id not in committed_ids]
    purge_canonical_memory_projections(
        uid,
        cleanup_ids,
        db_client=client,
        reason="conversation_reprocess_retract",
        preserve_source_replacement_receipts=True,
        revalidate_gate=bool(not items and claim_destructive_gate),
    )
    return {
        "retracted_memory_ids": result.retracted_memory_ids,
        "committed_memory_ids": result.committed_memory_ids,
        "reactivated_memory_ids": result.reactivated_memory_ids,
        "vector_delete_ids": result.retracted_memory_ids,
        "tombstoned_evidence_ids": result.tombstoned_evidence_ids,
        "source_generation": result.control_state.source_generation,
        "skipped_memory_ids": sorted(skipped_ids),
    }


@overload
def _apply_canonical_user_mutation(
    uid: str,
    memory_id: str,
    *,
    mutation_kind: str,
    build_patch: UserMutationPatchBuilder,
    operation_type: MemoryOperationType = MemoryOperationType.user_mutation,
    allow_ledger_migration: bool = False,
    review_resolution: Optional[CanonicalReviewResolution] = None,
    required_source_item: Optional[MemoryItem] = None,
    automated: bool = False,
    db_client: Any,
    retry_deadline: None = None,
) -> Tuple[MemoryItem, MemoryItem]: ...


@overload
def _apply_canonical_user_mutation(
    uid: str,
    memory_id: str,
    *,
    mutation_kind: str,
    build_patch: UserMutationPatchBuilder,
    db_client: Any,
    retry_deadline: float,
) -> Tuple[MemoryItem, MemoryItem | None]: ...


def _apply_canonical_user_mutation(
    uid: str,
    memory_id: str,
    *,
    mutation_kind: str,
    build_patch: UserMutationPatchBuilder,
    operation_type: MemoryOperationType = MemoryOperationType.user_mutation,
    allow_ledger_migration: bool = False,
    review_resolution: Optional[CanonicalReviewResolution] = None,
    required_source_item: Optional[MemoryItem] = None,
    automated: bool = False,
    db_client: Any,
    retry_deadline: float | None = None,
) -> Tuple[MemoryItem, MemoryItem | None]:
    """Apply one ordinary user mutation through the canonical transaction boundary."""
    write_deadline = visibility_write_deadline(retry_deadline) if retry_deadline is not None else None
    max_attempts = _VISIBILITY_MUTATION_MAX_ATTEMPTS if retry_deadline is not None else 3
    last_abort: Exception | None = None
    attempts_started = 0
    final_reason = "deadline"
    for attempt in range(1, max_attempts + 1):
        if write_deadline is not None and time.monotonic() >= write_deadline:
            break
        attempts_started = attempt
        item = _read_canonical_memory_item(uid, memory_id, db_client=db_client)
        if item is None:
            raise ValueError(f"canonical memory not found: {memory_id}")
        control = _ensure_control_state(uid, db_client=db_client)
        writer_class = (
            MemoryWriterClass.ledger
            if allow_ledger_migration or (automated and item.ledger_schema_version == "knowledge_ledger.v1")
            else MemoryWriterClass.compatibility if automated else MemoryWriterClass.user
        )
        require_writer_admitted(
            control,
            writer_class,
            allow_ledger_migration=allow_ledger_migration,
        )
        now = max(datetime.now(timezone.utc), item.captured_at, item.updated_at)
        built = build_patch(item, now)
        if built is None:
            return item, item
        logical_updates, patch_updates = built
        logical_payload: Payload = {
            "decision": DurablePatchDecision.update.value,
            "target_memory_id": memory_id,
            "result_status": LifecycleState.active.value,
            **logical_updates,
        }
        evidence_ids = sorted(
            set(patch_updates.get("evidence_ids") or [evidence.evidence_id for evidence in item.evidence])
        )
        mutation_identity = build_patch_mutation_identity(
            {
                **logical_payload,
                "evidence_ids": evidence_ids,
                "expected_item_revision": item.item_revision,
                "expected_content_hash": item.content_hash,
                **patch_updates,
            }
        )
        logical_payload["mutation_metadata"] = mutation_identity
        idempotency_key = deterministic_contract_id(
            "canonical-memory-user-mutation",
            {
                "uid": uid,
                "memory_id": memory_id,
                "item_revision": item.item_revision,
                "mutation_kind": mutation_kind,
                "logical_payload": logical_payload,
            },
        )
        operation = MemoryOperation.new(
            uid=uid,
            operation_type=operation_type,
            source_packet_id=(
                f"user_mutation:{mutation_kind}:{memory_id}:r{item.item_revision}:" f"{idempotency_key[:16]}"
            ),
            target_memory_id=memory_id,
            evidence_ids=evidence_ids,
            logical_payload=logical_payload,
            account_generation=control.account_generation,
            source_generation=control.source_generation,
            observed_head_commit_id=control.head_commit_id,
        )
        patch_payload: Payload = {
            "patch_id": f"patch_user_{idempotency_key[:24]}",
            "packet_id": f"user_mutation:{mutation_kind}:{memory_id}",
            "run_id": f"user_mutation:{mutation_kind}:{memory_id}",
            "observed_head_commit_id": control.head_commit_id,
            "idempotency_key": idempotency_key,
            **logical_payload,
            "evidence_ids": evidence_ids,
            "expected_item_revision": item.item_revision,
            "expected_content_hash": item.content_hash,
            **patch_updates,
        }
        patch_payload["mutation_metadata"] = mutation_identity
        apply_patch = (
            apply_long_term_patch_firestore
            if allow_ledger_migration or automated
            else apply_direct_user_long_term_patch_firestore
        )
        source_fence: Dict[str, Any] = (
            {"required_source_item": required_source_item} if required_source_item is not None else {}
        )
        if retry_deadline is not None:
            # The adapter owns replay so each attempt gets a fresh plan and transaction.
            source_fence["single_transaction_attempt"] = True
        try:
            with rpc_deadline.rpc_deadline(write_deadline) if write_deadline is not None else nullcontext():
                result = apply_patch(
                    uid=uid,
                    operation_id=operation.operation_id,
                    patch_payload=patch_payload,
                    proposed_operation=operation,
                    review_resolution=review_resolution,
                    allow_ledger_migration=allow_ledger_migration,
                    db_client=db_client,
                    **source_fence,
                )
        except DestructiveOperationInProgress as exc:
            raise account_gate_busy_http_exception() from exc
        except Exception as exc:
            if write_deadline is None:
                raise
            if is_transaction_retry_failure(exc):
                last_abort = exc
                final_reason = "firestore_abort"
            elif _visibility_store_unavailable(exc):
                if _confirm_visibility_commit(uid, memory_id, operation, db_client=db_client):
                    # The receipt proves the write even if the item is unreadable or was superseded.
                    return item, None
                raise
            else:
                raise
        else:
            if result.status in {ApplyStatus.committed, ApplyStatus.idempotent_skip}:
                if retry_deadline is not None and not result.memory_items:
                    return item, None
                updated = (
                    result.memory_items[0]
                    if result.memory_items
                    else _read_canonical_memory_item(uid, memory_id, db_client=db_client)
                )
                if updated is None:
                    raise RuntimeError("canonical user mutation committed without an active memory item")
                return item, updated
            if result.status != ApplyStatus.retryable_head_mismatch and not (
                result.status == ApplyStatus.invalid_patch and "expected_" in (result.reason or "")
            ):
                raise RuntimeError(f"canonical user mutation failed: {result.status} ({result.reason})")
            last_abort = None
            final_reason = "head_or_item_mismatch"

        if write_deadline is not None and not _visibility_retry_wait(attempt, write_deadline):
            break

    if write_deadline is not None:
        if attempts_started == 0:
            raise CanonicalVisibilityTimeout("Visibility deadline expired before the canonical write")
        raise _visibility_contention_exhausted("apply", attempts_started, final_reason) from last_abort
    raise RuntimeError("canonical user mutation conflicted repeatedly")


apply_canonical_user_mutation = _apply_canonical_user_mutation


def adapt_canonical_memory_to_knowledge_ledger(
    uid: str,
    memory_id: str,
    *,
    expected_item_revision: int,
    updates: Dict[str, Any],
    db_client: Any = None,
) -> MemoryItem:
    """Idempotently adapt one active Long-term row in place to ledger metadata.

    This is a migration primitive, not a scanner or rollout switch. Callers
    must authorize and bound the cohort separately, then write the per-user
    completion marker only after every blocking row is adjudicated.
    """
    client = db_client if db_client is not None else default_db_client
    expected_updates = dict(updates)
    if expected_updates.get("ledger_schema_version") != "knowledge_ledger.v1":
        raise ValueError("ledger migration requires knowledge_ledger.v1 updates")

    def matches_existing(item: MemoryItem) -> bool:
        for key, expected in expected_updates.items():
            actual = getattr(item, key)
            if hasattr(actual, "value"):
                actual = actual.value
            if hasattr(expected, "value"):
                expected = expected.value
            if actual != expected:
                return False
        return True

    existing = _read_canonical_memory_item_for_lineage(uid, memory_id, db_client=client)
    if existing is None:
        raise ValueError(f"canonical memory not found: {memory_id}")
    if existing.ledger_schema_version == "knowledge_ledger.v1":
        if not matches_existing(existing):
            raise ValueError("existing ledger migration metadata conflicts with the requested plan")
        return existing

    def build_patch(item: MemoryItem, _now: datetime) -> Tuple[Payload, Payload]:
        if item.item_revision != expected_item_revision:
            raise ValueError("ledger migration source revision changed")
        if item.tier != MemoryLayer.long_term or item.status != MemoryItemStatus.active:
            raise ValueError("ledger migration only adapts active Long-term rows")
        if item.ledger_schema_version is not None:
            raise ValueError("canonical row already belongs to another ledger schema")
        return ({"result_status": LifecycleState.active.value}, expected_updates)

    _, updated = _apply_canonical_user_mutation(
        uid,
        memory_id,
        mutation_kind=f"knowledge_ledger_migration:r{expected_item_revision}",
        build_patch=build_patch,
        operation_type=MemoryOperationType.ledger_mutation,
        allow_ledger_migration=True,
        db_client=client,
    )
    return updated


def update_canonical_memory_content(uid: str, memory_id: str, content: str, *, db_client: Any = None) -> MemoryItem:
    client = db_client if db_client is not None else default_db_client
    trimmed = (content or "").strip()
    if not trimmed:
        raise ValueError("canonical update requires non-empty content")

    def build_patch(item: MemoryItem, now: datetime) -> Tuple[Payload, Payload]:
        promotion = _clear_settled_promotion_route(dict(item.promotion or {}))
        prior_receipt = promotion.pop("processing_receipt", None)
        processing_history = list(promotion.get("processing_history") or [])
        if isinstance(prior_receipt, dict):
            processing_history.append(prior_receipt)
        prior_submission = promotion.get("submission")
        submission_history = list(promotion.get("submission_history") or [])
        if isinstance(prior_submission, dict):
            submission_history.append(prior_submission)
        promotion.update(
            {
                "required": True,
                "status": REQUIRED_PROMOTION_STATUS_PENDING,
                "processing_status": REQUIRED_PROCESSING_STATUS_PENDING,
                "processor_id": REQUIRED_PROCESSOR_ID,
                "processor_version": REQUIRED_PROCESSOR_VERSION,
                "reason": "manual_user_correction",
                "source_surface": "memory_edit",
                "attempt_count": 0,
                "reviewed": True,
                "user_review": True,
                "processing_history": processing_history[-10:],
                "submission_history": submission_history[-10:],
                "submission": {
                    "submission_id": f"{memory_id}:revision:{item.item_revision + 1}",
                    "source_surface": "memory_edit",
                    "source_type": "manual_edit",
                    "source_id": memory_id,
                    "content_hash": hashlib.sha256(trimmed.encode("utf-8")).hexdigest(),
                    "submitted_at": now.isoformat(),
                },
            }
        )
        return (
            {
                "memory_text": trimmed,
                "target_tier": MemoryLayer.short_term.value,
                "target_user_asserted": True,
                "clear_graph_assertion": True,
            },
            {
                "promotion_audit": promotion,
                "expires_at": default_short_term_expiry(now),
                "kg_extracted": False,
            },
        )

    previous, updated = _apply_canonical_user_mutation(
        uid,
        memory_id,
        mutation_kind="content_edit",
        build_patch=build_patch,
        db_client=client,
    )
    if previous.tier == MemoryLayer.long_term or previous.graph_ready or previous.kg_extracted:
        invalidate_kg_for_memory_retraction(uid, [memory_id], db_client=client)
    return updated


def refine_canonical_memory(
    uid: str,
    memory_id: str,
    arg_changes: Dict[str, Any],
    *,
    db_client: Any = None,
    review_resolution: Optional[CanonicalReviewResolution] = None,
) -> MemoryItem:
    """Apply a released review-queue correction through canonical state.

    Historical review records can carry structured argument changes in addition
    to replacement content. One canonical patch preserves those changes and
    returns the item to required Short-term processing; no historical writer is
    involved.
    """

    if not arg_changes:
        raise ValueError("canonical refinement requires argument changes")
    client = db_client if db_client is not None else default_db_client

    def build_patch(item: MemoryItem, now: datetime) -> Tuple[Payload, Payload]:
        replacement_content = item.content or ""
        arguments = dict(item.arguments or {})
        for key, raw_change in arg_changes.items():
            value = raw_change.get("to") if isinstance(raw_change, dict) and "to" in raw_change else raw_change
            if key == "content":
                if not isinstance(value, str) or not value.strip():
                    raise ValueError("canonical refinement content must be non-empty")
                replacement_content = value.strip()
            elif key != "edited":
                arguments[key] = value

        promotion = _clear_settled_promotion_route(dict(item.promotion or {}))
        prior_receipt = promotion.pop("processing_receipt", None)
        processing_history = list(promotion.get("processing_history") or [])
        if isinstance(prior_receipt, dict):
            processing_history.append(prior_receipt)
        promotion.update(
            {
                "required": True,
                "status": REQUIRED_PROMOTION_STATUS_PENDING,
                "processing_status": REQUIRED_PROCESSING_STATUS_PENDING,
                "processor_id": REQUIRED_PROCESSOR_ID,
                "processor_version": REQUIRED_PROCESSOR_VERSION,
                "reason": "manual_review_refinement",
                "source_surface": "memory_review_queue",
                "attempt_count": 0,
                "reviewed": True,
                "user_review": True,
                "processing_history": processing_history[-10:],
                "review_correction": copy.deepcopy(arg_changes),
                "person_edited": replacement_content != (item.content or "") or person_wrote(item),
            }
        )
        return (
            {
                "memory_text": replacement_content,
                "arguments": arguments,
                "target_tier": MemoryLayer.short_term.value,
                "target_user_asserted": True,
                "clear_graph_assertion": True,
            },
            {
                "promotion_audit": promotion,
                "expires_at": default_short_term_expiry(now),
                "kg_extracted": False,
            },
        )

    previous, updated = _apply_canonical_user_mutation(
        uid,
        memory_id,
        mutation_kind="review_refinement",
        build_patch=build_patch,
        review_resolution=review_resolution,
        db_client=client,
    )
    if previous.tier == MemoryLayer.long_term or previous.graph_ready or previous.kg_extracted:
        invalidate_kg_for_memory_retraction(uid, [memory_id], db_client=client)
    return updated


def update_canonical_memory_visibility(
    uid: str, memory_id: str, visibility: str, *, db_client: Any = None
) -> MemoryItem | None:
    """Apply visibility, returning an item only when the successful apply supplies one."""
    client = db_client if db_client is not None else default_db_client
    if visibility not in _ALLOWED_MEMORY_VISIBILITIES:
        raise ValueError("visibility must be private, public, or shared")

    def build_patch(_item: MemoryItem, _now: datetime) -> Tuple[Payload, Payload]:
        return {"target_visibility": visibility}, {}

    with visibility_mutation_budget(client) as deadline:
        _, updated = _apply_canonical_user_mutation(
            uid,
            memory_id,
            mutation_kind="visibility",
            build_patch=build_patch,
            db_client=client,
            retry_deadline=deadline,
        )
    return updated


def update_canonical_memory_review(uid: str, memory_id: str, value: bool, *, db_client: Any = None) -> MemoryItem:
    client = db_client if db_client is not None else default_db_client

    def build_patch(item: MemoryItem, now: datetime) -> Optional[Tuple[Payload, Payload]]:
        promotion = dict(item.promotion or {})
        if promotion.get("reviewed") is True and promotion.get("user_review") is value:
            return None
        promotion["reviewed"] = True
        promotion["user_review"] = value
        if promotion.get("required") is True and item.processing_state == ProcessingState.pending:
            if value and promotion.get("processing_status") == REQUIRED_PROCESSING_STATUS_REJECTED:
                promotion["processing_status"] = REQUIRED_PROCESSING_STATUS_PENDING
            elif not value:
                promotion["processing_status"] = REQUIRED_PROCESSING_STATUS_REJECTED
        patch_updates: Payload = {"promotion_audit": promotion}
        if not value:
            patch_updates["kg_extracted"] = False
        return {}, patch_updates

    previous, updated = _apply_canonical_user_mutation(
        uid,
        memory_id,
        mutation_kind=f"review:{value}",
        build_patch=build_patch,
        db_client=client,
    )
    if not value and (previous.tier == MemoryLayer.long_term or previous.graph_ready or previous.kg_extracted):
        invalidate_kg_for_memory_retraction(uid, [memory_id], db_client=client)
    return updated


def resolve_canonical_memory_review(
    uid: str,
    memory_id: str,
    *,
    review_id: str,
    decision: str,
    correction: Optional[Dict[str, Any]] = None,
    reason: str = "",
    db_client: Any = None,
) -> Dict[str, Any]:
    """Resolve a canonical review without creating legacy memory authority.

    Accepted and corrected candidates return to pending Short-term so the
    canonical consolidation route remains the only Long-term admission owner.
    Rejected and dropped candidates are privacy-tombstoned through the same
    ledger transaction used by product deletion.
    """
    if decision not in {"accept", "correct", "reject", "drop"}:
        raise ValueError(f"unsupported canonical review decision: {decision}")
    client = db_client if db_client is not None else default_db_client
    item_path = f"{MemoryCollections(uid=uid).memory_items}/{memory_id}"
    item_snapshot = client.document(item_path).get()
    if not getattr(item_snapshot, "exists", False):
        raise CanonicalMemoryNotFoundError(f"canonical memory not found: {memory_id}")
    item = MemoryItem(**_snapshot_payload(item_snapshot))
    if item.uid != uid or item.memory_id != memory_id:
        raise CanonicalMemoryNotFoundError(f"canonical memory identity mismatch: {memory_id}")

    correction_payload = correction if isinstance(correction, dict) else {}
    if decision == "correct":
        correction_text = correction_payload.get("memory_text") or correction_payload.get("content")
        correction_args = correction_payload.get("arg_changes")
        if not (
            isinstance(correction_text, str)
            and correction_text.strip()
            or isinstance(correction_args, dict)
            and bool(correction_args)
        ):
            raise ValueError("canonical correct review resolution requires a non-empty correction")
    elif correction:
        raise ValueError(f"canonical {decision} review resolution does not accept correction data")

    review_resolution = CanonicalReviewResolution(
        review_id=review_id,
        memory_id=memory_id,
        decision=decision,
        reason=reason,
    )

    if decision in {"reject", "drop"}:
        with destructive_operation_gate(
            uid,
            kind="explicit_memory_deletion",
            firestore_client=client,
        ):
            try:
                tombstoned = _tombstone_memory_items_transaction(
                    uid,
                    [memory_id],
                    db_client=client,
                    reason=f"canonical_review_{decision}",
                    review_resolution=review_resolution,
                )
            except CanonicalReviewResolutionConflict as exc:
                prior_decision = (exc.review_item or {}).get("decision")
                if exc.status == "already_resolved" and prior_decision == decision:
                    # Older resolved rows may predate transactional review
                    # redaction. Replay is successful only after every
                    # review/correction projection has also been scrubbed.
                    purge_stale_review_conflicts_for_memories(
                        uid,
                        [memory_id],
                        revalidate_gate=True,
                        reason=f"canonical_review_{decision}_replay",
                        db_client=client,
                        include_legacy_commits=True,
                    )
                    return {
                        "commit": {"commit_id": (exc.review_item or {}).get("resolution_commit_id")},
                        "memory_id": memory_id,
                        "decision": decision,
                        "idempotent": True,
                    }
                raise
            # This is required privacy work, not a best-effort latency
            # optimization. Keep the legal-hold gate until it succeeds so the
            # operation cannot report completion with plaintext derived rows.
            purge_stale_review_conflicts_for_memories(
                uid,
                [memory_id],
                revalidate_gate=True,
                reason=f"canonical_review_{decision}",
                db_client=client,
                include_legacy_commits=True,
            )
            purge_canonical_memory_projections(
                uid,
                [memory_id],
                db_client=client,
                reason=f"canonical_review_{decision}",
                include_review_queue=False,
                revalidate_gate=True,
            )
            resolved = tombstoned[0]
            return {
                "commit": {"commit_id": resolved.ledger_commit_id},
                "memory_id": memory_id,
                "decision": decision,
            }

    replacement_content = (
        correction_payload.get("memory_text") or correction_payload.get("content")
        if decision == "correct"
        else item.content
    )
    if not isinstance(replacement_content, str) or not replacement_content.strip():
        replacement_content = item.content or ""
    replacement_content = replacement_content.strip()
    if not replacement_content:
        raise ValueError("canonical review resolution requires memory content")
    arg_changes_raw: object = correction_payload.get("arg_changes")
    arg_changes = (
        cast(Dict[str, Any], arg_changes_raw) if decision == "correct" and isinstance(arg_changes_raw, dict) else {}
    )

    def build_patch(current: MemoryItem, now: datetime) -> Tuple[Payload, Payload]:
        next_promotion = _clear_settled_promotion_route(dict(current.promotion or {}))
        prior_receipt = next_promotion.pop("processing_receipt", None)
        processing_history = list(next_promotion.get("processing_history") or [])
        if isinstance(prior_receipt, dict):
            processing_history.append(prior_receipt)
        correction_audit: Payload = {}
        if arg_changes:
            correction_audit["arg_changes"] = copy.deepcopy(arg_changes)
        target_fact_id = correction_payload.get("target_fact_id")
        if isinstance(target_fact_id, str) and target_fact_id.strip():
            correction_audit["target_fact_id"] = target_fact_id.strip()
        if decision == "correct":
            correction_audit["corrected_content_hash"] = hashlib.sha256(replacement_content.encode("utf-8")).hexdigest()
        next_promotion.update(
            {
                "required": True,
                "status": REQUIRED_PROMOTION_STATUS_PENDING,
                "processing_status": REQUIRED_PROCESSING_STATUS_PENDING,
                "processor_id": REQUIRED_PROCESSOR_ID,
                "processor_version": REQUIRED_PROCESSOR_VERSION,
                "reason": f"canonical_review_{decision}",
                "source_surface": "memory_review_queue",
                "attempt_count": 0,
                "processing_history": processing_history[-10:],
                "reviewed": True,
                "user_review": True,
                "review_resolution_id": review_id,
                "review_decision": decision,
                "review_correction": correction_audit if decision == "correct" else None,
                "person_edited": replacement_content != (current.content or "").strip() or person_wrote(current),
            }
        )
        logical: Payload = {
            "memory_text": replacement_content,
            "target_tier": MemoryLayer.short_term.value,
            "target_user_asserted": True,
            "clear_graph_assertion": current.graph_ready or current.kg_extracted,
        }
        if arg_changes:
            logical["arguments"] = {**current.arguments, **arg_changes}
        return (
            logical,
            {
                "promotion_audit": next_promotion,
                "expires_at": default_short_term_expiry(now),
                "kg_extracted": False,
            },
        )

    try:
        previous, updated = _apply_canonical_user_mutation(
            uid,
            memory_id,
            mutation_kind=f"review_resolution:{review_id}:{decision}",
            build_patch=build_patch,
            review_resolution=review_resolution,
            db_client=client,
        )
    except CanonicalReviewResolutionConflict as exc:
        prior_decision = (exc.review_item or {}).get("decision")
        if exc.status == "already_resolved" and prior_decision == decision:
            return {
                "commit": {"commit_id": (exc.review_item or {}).get("resolution_commit_id")},
                "memory_id": memory_id,
                "decision": decision,
                "idempotent": True,
            }
        raise
    if previous.graph_ready or previous.kg_extracted:
        invalidate_kg_for_memory_retraction(uid, [memory_id], db_client=client)
    return {
        "commit": {"commit_id": updated.ledger_commit_id},
        "memory_id": memory_id,
        "decision": decision,
    }


def update_canonical_memory_product_fields(
    uid: str,
    memory_id: str,
    *,
    tags: Optional[List[str]] = None,
    category: Optional[str] = None,
    is_baseline: Optional[bool] = None,
    is_read: Optional[bool] = None,
    is_dismissed: Optional[bool] = None,
    db_client: Any = None,
) -> MemoryItem:
    client = db_client if db_client is not None else default_db_client
    metadata: Dict[str, Any] = {}
    if tags is not None:
        metadata["tags"] = list(tags)
    if category is not None:
        metadata["category"] = category
    if is_baseline is not None:
        metadata["is_baseline"] = is_baseline
    if is_read is not None:
        metadata["is_read"] = bool(is_read)
    if is_dismissed is not None:
        metadata["is_dismissed"] = bool(is_dismissed)
    if not metadata:
        item = _read_canonical_memory_item(uid, memory_id, db_client=client)
        if item is None:
            raise ValueError(f"canonical memory not found: {memory_id}")
        return item

    def build_patch(item: MemoryItem, _now: datetime) -> Tuple[Payload, Payload]:
        promotion = dict(item.promotion or {})
        promotion.update(metadata)
        return {}, {"promotion_audit": promotion}

    _, updated = _apply_canonical_user_mutation(
        uid,
        memory_id,
        mutation_kind="product_metadata",
        build_patch=build_patch,
        db_client=client,
    )
    return updated


def _item_sourced_from_conversation(item: MemoryItem, conversation_id: str) -> bool:
    for evidence in item.evidence:
        if evidence.source_id == conversation_id:
            return True
        if evidence.conversation_id == conversation_id:
            return True
    return False


def _tombstone_memory_items_transaction(
    uid: str,
    memory_ids: List[str],
    *,
    db_client: Any,
    reason: str,
    expand_lineages: bool = False,
    not_found_error: type[ValueError] = CanonicalMemoryNotFoundError,
    authoritative_items: Optional[List[MemoryItem]] = None,
    review_resolution: Optional[CanonicalReviewResolution] = None,
) -> List[MemoryItem]:
    """Hold legal-hold authority across planning, commit, and privacy cleanup."""

    with destructive_operation_gate(
        uid,
        kind="explicit_memory_deletion",
        firestore_client=db_client,
    ):
        return _tombstone_memory_items_under_gate(
            uid,
            memory_ids,
            db_client=db_client,
            reason=reason,
            expand_lineages=expand_lineages,
            not_found_error=not_found_error,
            authoritative_items=authoritative_items,
            review_resolution=review_resolution,
        )


def _tombstone_memory_items_under_gate(
    uid: str,
    memory_ids: List[str],
    *,
    db_client: Any,
    reason: str,
    expand_lineages: bool = False,
    not_found_error: type[ValueError] = CanonicalMemoryNotFoundError,
    authoritative_items: Optional[List[MemoryItem]] = None,
    review_resolution: Optional[CanonicalReviewResolution] = None,
) -> List[MemoryItem]:
    """Plan under a control fence, then journal one atomic privacy commit."""
    if not memory_ids:
        return []

    requested_ids = list(dict.fromkeys(memory_ids))
    last_conflict: Optional[CanonicalMemoryTombstoneConflict] = None
    planned_items = authoritative_items
    for _attempt in range(3):
        assert_destructive_gate_still_ours(uid, "explicit_memory_deletion", firestore_client=db_client)
        observed_control = _read_replacement_control(uid, db_client=db_client)
        all_items = (
            planned_items
            if planned_items is not None
            else fetch_authoritative_product_memory_items(
                uid=uid,
                db_client=db_client,
            )
        )
        items_by_id = {item.memory_id: item for item in all_items}
        selected_ids = requested_ids
        if expand_lineages:
            selected_ids = _non_tombstoned_lineage_memory_ids(
                uid,
                requested_ids,
                db_client=db_client,
                not_found_error=not_found_error,
                items=all_items,
            )
        selected_items: List[MemoryItem] = []
        for memory_id in selected_ids:
            item = items_by_id.get(memory_id)
            if item is None or item.status == MemoryItemStatus.tombstoned:
                raise not_found_error(f"canonical memory not found: {memory_id}")
            selected_items.append(item)
        selected_id_set = set(selected_ids)
        preserved_evidence_ids = {
            evidence.evidence_id
            for item in all_items
            if item.status != MemoryItemStatus.tombstoned and item.memory_id not in selected_id_set
            for evidence in item.evidence
        }

        confirmed_control = _read_replacement_control(uid, db_client=db_client)
        if (
            observed_control.head_commit_id != confirmed_control.head_commit_id
            or observed_control.account_generation != confirmed_control.account_generation
            or observed_control.source_generation != confirmed_control.source_generation
            or observed_control.commit_sequence != confirmed_control.commit_sequence
        ):
            last_conflict = CanonicalMemoryTombstoneConflict("memory control changed during privacy source scan")
            continue
        assert_destructive_gate_still_ours(uid, "explicit_memory_deletion", firestore_client=db_client)
        try:
            result = tombstone_memory_items_firestore(
                uid=uid,
                reason=reason,
                observed_control=confirmed_control,
                expected_items=selected_items,
                preserved_evidence_ids=preserved_evidence_ids,
                deletion_gate_token=current_destructive_operation_token(uid, kind="explicit_memory_deletion"),
                review_resolution=review_resolution,
                db_client=db_client,
            )
        except CanonicalMemoryTombstoneLimitError as exc:
            raise CanonicalBatchMutationLimitError(str(exc)) from exc
        except CanonicalMemoryTombstoneConflict as exc:
            last_conflict = exc
            planned_items = None
            continue
        return result.memory_items
    raise RuntimeError("canonical privacy tombstone conflicted repeatedly") from last_conflict


def _privacy_tombstone_batches(items: List[MemoryItem]) -> List[List[MemoryItem]]:
    """Pack delete-all work under Firestore's exact transaction mutation cap."""
    batches: List[List[MemoryItem]] = []
    current: List[MemoryItem] = []
    current_evidence_ids: set[str] = set()
    for item in items:
        candidate_evidence_ids = current_evidence_ids.union(evidence.evidence_id for evidence in item.evidence)
        candidate_mutations = 4 + (4 * (len(current) + 1)) + len(candidate_evidence_ids)
        if current and candidate_mutations > 500:
            batches.append(current)
            current = []
            current_evidence_ids = set()
            candidate_evidence_ids = {evidence.evidence_id for evidence in item.evidence}
            candidate_mutations = 8 + len(candidate_evidence_ids)
        if candidate_mutations > 500:
            raise CanonicalBatchMutationLimitError(
                f"canonical memory {item.memory_id} alone exceeds Firestore's 500-mutation transaction limit"
            )
        current.append(item)
        current_evidence_ids = candidate_evidence_ids
    if current:
        batches.append(current)
    return batches


def _run_immediate_privacy_cleanup(
    uid: str,
    memory_id: str,
    *,
    db_client: Any,
    reason: str,
    include_review_queue: bool = True,
    preserve_source_replacement_receipts: bool = False,
) -> None:
    """Synchronously prove content-bearing derived copies are absent.

    The projection outbox remains crash/retry authority, but an explicit
    privacy operation must not acknowledge success while a provider still
    retains plaintext or source identifiers.
    """

    def _delete_keyword_projection() -> bool:
        from utils.memory.atom_keyword_index import delete_atom_keyword_doc

        return delete_atom_keyword_doc(uid, memory_id, db_client=db_client)

    if not delete_canonical_memory_vector(uid, memory_id):
        raise RuntimeError("canonical vector privacy cleanup unavailable")
    kg_db.delete_memory_graph_assertion(uid, memory_id, db_client=db_client)
    if not _delete_keyword_projection():
        raise RuntimeError("canonical keyword privacy cleanup unavailable")
    if include_review_queue:
        purge_stale_review_conflicts_for_memories(
            uid,
            [memory_id],
            reason=reason,
            db_client=db_client,
            include_legacy_commits=True,
            preserve_source_replacement_receipts=preserve_source_replacement_receipts,
        )


@dataclass
class _DeferredCanonicalPrivacyFinalization:
    uid: str
    db_client: Any
    memory_ids: List[str]


_DEFERRED_CANONICAL_PRIVACY_FINALIZATION: ContextVar[Optional[_DeferredCanonicalPrivacyFinalization]] = ContextVar(
    "deferred_canonical_privacy_finalization", default=None
)


@contextmanager
def defer_conversation_privacy_finalization(uid: str, *, db_client: Any) -> Iterator[List[str]]:
    """Keep retry tombstones until MemoryService purges the complete task set.

    Only provider-proven IDs are collected; no history read is cached. Bind
    the scope to both the user and client so nested work cannot enlist a
    different account or database in this task's finalization. The
    caller must run the mandatory final projection purge after this scope and
    before removing source-replacement receipts. On failure, both the durable
    tombstones and receipts remain available to reconstruct cleanup on retry.
    """
    client = db_client if db_client is not None else default_db_client
    pending = _DeferredCanonicalPrivacyFinalization(uid, client, [])
    token = _DEFERRED_CANONICAL_PRIVACY_FINALIZATION.set(pending)
    try:
        yield pending.memory_ids
    finally:
        _DEFERRED_CANONICAL_PRIVACY_FINALIZATION.reset(token)


def purge_canonical_memory_projections(
    uid: str,
    memory_ids: List[str],
    *,
    db_client: Any,
    reason: str,
    include_review_queue: bool = True,
    revalidate_gate: bool = False,
    gate_kind: str = "explicit_memory_deletion",
    preserve_source_replacement_receipts: bool = False,
) -> None:
    """Fail closed until every content-bearing canonical projection is gone."""

    coalesce = firestore_read_levers.lever_enabled('ledger_purge_coalesce', uid)
    unique_ids = list(dict.fromkeys(memory_id for memory_id in memory_ids if memory_id))
    for memory_id in unique_ids:
        if revalidate_gate:
            assert_destructive_gate_still_ours(uid, gate_kind, firestore_client=db_client)
        _run_immediate_privacy_cleanup(
            uid,
            memory_id,
            db_client=db_client,
            reason=reason,
            include_review_queue=False,
            preserve_source_replacement_receipts=preserve_source_replacement_receipts,
        )
    if revalidate_gate:
        assert_destructive_gate_still_ours(uid, gate_kind, firestore_client=db_client)
    if include_review_queue and unique_ids:
        purge_stale_review_conflicts_for_memories(
            uid,
            unique_ids,
            revalidate_gate=revalidate_gate,
            gate_kind=gate_kind,
            reason=reason,
            db_client=db_client,
            # Review/correction cleanup stays live. Only its redundant history
            # walk is omitted; the mandatory finalizer performs a fresh purge.
            include_legacy_commits=not coalesce,
            preserve_source_replacement_receipts=preserve_source_replacement_receipts,
        )
    if revalidate_gate:
        assert_destructive_gate_still_ours(uid, gate_kind, firestore_client=db_client)
    invalidate_kg_for_memory_retraction(uid, unique_ids, db_client=db_client)
    from database.memory_ledger import finalize_canonical_privacy_tombstones

    if revalidate_gate:
        assert_destructive_gate_still_ours(uid, gate_kind, firestore_client=db_client)
    pending = _DEFERRED_CANONICAL_PRIVACY_FINALIZATION.get() if coalesce else None
    if (
        pending is not None
        and pending.uid == uid
        and pending.db_client is (db_client if db_client is not None else default_db_client)
        and gate_kind == "explicit_memory_deletion"
        and preserve_source_replacement_receipts
    ):
        pending.memory_ids[:] = list(dict.fromkeys(pending.memory_ids + unique_ids))
        return
    finalize_canonical_privacy_tombstones(
        uid,
        unique_ids,
        revalidate_gate=revalidate_gate,
        gate_kind=gate_kind,
        firestore_client=db_client,
        preserve_source_replacement_receipts=preserve_source_replacement_receipts,
    )


def _non_tombstoned_lineage_memory_ids(
    uid: str,
    requested_memory_ids: List[str],
    *,
    db_client: Any,
    not_found_error: type[ValueError],
    items: Optional[List[MemoryItem]] = None,
) -> List[str]:
    """Expand requested items to every non-tombstoned member of their lineages."""

    authoritative_items = (
        items if items is not None else fetch_authoritative_product_memory_items(uid=uid, db_client=db_client)
    )
    items_by_id = {item.memory_id: item for item in authoritative_items}
    lineage_roots: set[str] = set()
    for memory_id in dict.fromkeys(requested_memory_ids):
        item = items_by_id.get(memory_id)
        if item is None or item.status == MemoryItemStatus.tombstoned:
            raise not_found_error(f"canonical memory not found: {memory_id}")
        lineage_roots.add(_canonical_lineage_root(item, items_by_id=items_by_id))

    return sorted(
        item.memory_id
        for item in authoritative_items
        if item.status != MemoryItemStatus.tombstoned
        and _canonical_lineage_root(item, items_by_id=items_by_id) in lineage_roots
    )


def canonical_memory_lineage_ids(
    uid: str,
    requested_memory_ids: List[str],
    *,
    db_client: Any = None,
) -> List[str]:
    """Return the complete canonical lineage, including privacy tombstones.

    Explicit-deletion retries use this after the authoritative transaction has
    already tombstoned the requested row. Retained canonical alias pointers are
    content-free and keep the physical legacy cleanup set reconstructible.
    """

    client = db_client if db_client is not None else default_db_client
    items = fetch_authoritative_product_memory_items(uid=uid, db_client=client)
    items_by_id = {item.memory_id: item for item in items}
    roots: set[str] = set()
    for memory_id in dict.fromkeys(requested_memory_ids):
        item = items_by_id.get(memory_id)
        if item is None:
            raise CanonicalMemoryNotFoundError(f"canonical memory not found: {memory_id}")
        roots.add(_canonical_lineage_root(item, items_by_id=items_by_id))
    return sorted(item.memory_id for item in items if _canonical_lineage_root(item, items_by_id=items_by_id) in roots)


def _retracted_source_completion_control(
    uid: str,
    conversation_id: str,
    *,
    db_client: Any,
) -> Optional[MemoryControlState]:
    """Control state proving this source has nothing left to retract.

    Mirrors the double-read fence the replacement loop itself uses: the cohort
    scan only counts when the account-global control did not move while it
    ran. ``None`` means completion is unproven — callers must keep retrying
    the real replacement instead of treating the source as retracted.
    """
    before = _read_replacement_control(uid, db_client=db_client)
    live_source_items = [
        item
        for item in fetch_authoritative_product_memory_items_for_source(
            uid,
            conversation_id,
            db_client=db_client,
        )
        if item.status != MemoryItemStatus.tombstoned and _item_sourced_from_conversation(item, conversation_id)
    ]
    if live_source_items:
        return None
    after = _read_replacement_control(uid, db_client=db_client)
    if (
        before.head_commit_id != after.head_commit_id
        or before.account_generation != after.account_generation
        or before.source_generation != after.source_generation
        or before.commit_sequence != after.commit_sequence
    ):
        return None
    return after


def _already_retracted_result(
    uid: str,
    conversation_id: str,
    control: MemoryControlState,
    *,
    db_client: Any,
) -> Dict[str, Any]:
    """Recover the committed empty replacement, including cleanup identities.

    A canonical retraction may commit and then fail required derived-data
    cleanup. On retry the live source scan is empty, so the durable replacement
    receipt is the only complete, content-free inventory of IDs that must be
    scrubbed before success can be reported.
    """

    replacement_digest = _conversation_replacement_digest(uid, conversation_id, [])
    replacement_id = f"replace_{replacement_digest[:32]}"
    snapshot = db_client.document(f"{MemoryCollections(uid=uid).memory_source_replacements}/{replacement_id}").get()
    if not getattr(snapshot, "exists", False):
        # Successful cleanup removes the receipt last. A later idempotent retry
        # has already proven the source is empty under a stable control read, so
        # no remaining cleanup identities need recovery.
        return {
            "retracted_memory_ids": [],
            "committed_memory_ids": [],
            "reactivated_memory_ids": [],
            "vector_delete_ids": [],
            "tombstoned_evidence_ids": [],
            "source_generation": control.source_generation,
        }
    receipt = ConversationSourceReplacementReceipt.model_validate(_snapshot_payload(snapshot))
    if (
        receipt.uid != uid
        or receipt.conversation_id != conversation_id
        or receipt.replacement_id != replacement_id
        or receipt.replacement_digest != replacement_digest
        or receipt.control_state.account_generation != control.account_generation
        or receipt.committed_memory_ids
    ):
        raise ConversationReplacementConflictError("committed empty replacement receipt is invalid")
    return {
        "retracted_memory_ids": list(receipt.retracted_memory_ids),
        "committed_memory_ids": [],
        "reactivated_memory_ids": list(receipt.reactivated_memory_ids),
        "vector_delete_ids": list(receipt.retracted_memory_ids),
        "tombstoned_evidence_ids": list(receipt.tombstoned_evidence_ids),
        "source_generation": control.source_generation,
    }


def _keep_person_memories(uid: str, conversation_id: str, *, db_client: Any, claim_destructive_gate: bool) -> None:
    """Detach what the person wrote or edited, so the retraction below cannot reach it."""
    if claim_destructive_gate:
        assert_destructive_gate_still_ours(uid, "explicit_memory_deletion", firestore_client=db_client)
    cohort = [
        item
        for item in fetch_authoritative_product_memory_items_for_source(uid, conversation_id, db_client=db_client)
        if item.status != MemoryItemStatus.tombstoned and _item_sourced_from_conversation(item, conversation_id)
    ]
    kept = [item for item in cohort if person_wrote(item)]
    if not kept:
        return
    gate_token = (
        current_destructive_operation_token(uid, kind="explicit_memory_deletion") if claim_destructive_gate else None
    )
    remaining = {item.memory_id: item for item in cohort}
    try:
        require_detach_admitted(uid, kept, db_client=db_client)
        # Before the detach commits: these records hold the text the person replaced, and the
        # detach writes the search update that must survive.
        purge_stale_review_conflicts_for_memories(
            uid,
            [item.memory_id for item in kept],
            revalidate_gate=claim_destructive_gate,
            reason="person_memory_kept",
            db_client=db_client,
            include_legacy_commits=True,
        )
        for item in kept:
            remaining.pop(item.memory_id)
            detach_person_memory(
                uid,
                item.memory_id,
                conversation_id,
                still_cited={evidence.evidence_id for other in remaining.values() for evidence in other.evidence},
                gate_token=gate_token,
                db_client=db_client,
            )
    except WriterAdmissionError as exc:
        raise ConversationReplacementConflictError("memory writer is changing during deletion") from exc
    except DestructiveOperationInProgress as exc:
        raise account_gate_busy_http_exception() from exc


def _retract_conversation_sourced_memories_under_gate(
    uid: str,
    conversation_id: str,
    *,
    db_client: Any = None,
    claim_destructive_gate: bool = True,
) -> Dict[str, Any]:
    """Atomically replace one conversation's complete source set with nothing.

    Concurrent same-account canonical writes — parallel cascade deletes,
    extractions, merges — all race the account-global control CAS inside
    :func:`replace_conversation_sourced_memories`, whose three immediate
    attempts exhaust under sustained contention (#11726). A retraction
    converges instead of failing: after each conflict round it re-checks,
    under the same double-read control fence, whether the source is already
    empty. That covers both a peer worker that committed this retraction and
    a repeat delete whose committed receipt went stale after another
    conversation's replacement advanced the generation. A source that still
    has live items after every bounded round keeps raising, so callers fail
    closed with the conversation and its memories intact.
    """
    client = db_client if db_client is not None else default_db_client
    _keep_person_memories(uid, conversation_id, db_client=client, claim_destructive_gate=claim_destructive_gate)
    last_conflict: Optional[ConversationReplacementConflictError] = None
    for attempt in range(_RETRACT_CONFLICT_ATTEMPTS):
        if claim_destructive_gate:
            assert_destructive_gate_still_ours(uid, "explicit_memory_deletion", firestore_client=client)
        try:
            return replace_conversation_sourced_memories(
                uid,
                conversation_id,
                [],
                db_client=client,
                conflict_backoff_seconds=_IMMEDIATE_REPLACEMENT_RETRY_BACKOFF,
                claim_destructive_gate=claim_destructive_gate,
            )
        except ConversationReplacementConflictError as exc:
            last_conflict = exc
            try:
                completed_control = _retracted_source_completion_control(uid, conversation_id, db_client=client)
            except Exception:
                # A rescue-check read failure must not reintroduce the 500
                # storm this loop exists to end — keep converging instead.
                logger.exception(
                    "canonical retraction completion check failed uid=%s conversation_id=%s",
                    uid,
                    conversation_id,
                )
                completed_control = None
            if completed_control is not None:
                return _already_retracted_result(
                    uid,
                    conversation_id,
                    completed_control,
                    db_client=client,
                )
            if attempt + 1 < _RETRACT_CONFLICT_ATTEMPTS:
                time.sleep(_RETRACT_CONFLICT_BACKOFF_SECONDS[min(attempt, len(_RETRACT_CONFLICT_BACKOFF_SECONDS) - 1)])
    raise ConversationReplacementConflictError(
        "canonical conversation retraction conflicted repeatedly"
    ) from last_conflict


def retract_conversation_sourced_memories(
    uid: str,
    conversation_id: str,
    *,
    db_client: Any = None,
    claim_destructive_gate: bool = True,
) -> Dict[str, Any]:
    client = db_client if db_client is not None else default_db_client
    if not claim_destructive_gate:
        # Sync-bridge derived cleanup: refuse under an active legal hold or
        # account wipe, but do not take the exclusive per-account lock.
        assert_account_deletion_permitted(uid, firestore_client=client)
        return _retract_conversation_sourced_memories_under_gate(
            uid,
            conversation_id,
            db_client=client,
            claim_destructive_gate=False,
        )
    with destructive_operation_gate(
        uid,
        kind="explicit_memory_deletion",
        firestore_client=client,
    ):
        return _retract_conversation_sourced_memories_under_gate(
            uid,
            conversation_id,
            db_client=client,
        )


def delete_canonical_memory(uid: str, memory_id: str, *, db_client: Any = None) -> List[str]:
    client = db_client if db_client is not None else default_db_client
    with destructive_operation_gate(
        uid,
        kind="explicit_memory_deletion",
        firestore_client=client,
    ):
        return _delete_canonical_memory_under_gate(uid, memory_id, db_client=client)


def _delete_canonical_memory_under_gate(uid: str, memory_id: str, *, db_client: Any) -> List[str]:
    client = db_client
    tombstoned_items = _tombstone_memory_items_transaction(
        uid,
        [memory_id],
        db_client=client,
        reason="canonical_memory_delete",
        expand_lineages=True,
        not_found_error=ValueError,
    )
    lineage_ids = [item.memory_id for item in tombstoned_items]
    purge_canonical_memory_projections(
        uid,
        lineage_ids,
        db_client=client,
        reason="canonical_memory_delete",
        revalidate_gate=True,
    )
    return lineage_ids


def delete_canonical_memories_batch(uid: str, memory_ids: List[str], *, db_client: Any = None) -> List[str]:
    """Atomically tombstone a bounded set of complete canonical lineages.

    Firestore transactions retry when any read document changes, so a concurrent
    delete between validation and commit cannot leave a partially applied batch.
    Derived-index cleanup runs after the authoritative transaction commits.
    Search/vector/KG cleanup remains outbox-backed best effort, while review
    rows are synchronously scrubbed because they may contain plaintext.
    """
    if not memory_ids:
        return []

    client = db_client if db_client is not None else default_db_client
    with destructive_operation_gate(
        uid,
        kind="explicit_memory_deletion",
        firestore_client=client,
    ):
        return _delete_canonical_memories_batch_under_gate(uid, memory_ids, db_client=client)


def _delete_canonical_memories_batch_under_gate(
    uid: str,
    memory_ids: List[str],
    *,
    db_client: Any,
) -> List[str]:
    client = db_client
    tombstoned_items = _tombstone_memory_items_transaction(
        uid,
        memory_ids,
        db_client=client,
        reason="canonical_memory_delete_batch",
        expand_lineages=True,
        not_found_error=CanonicalMemoryNotFoundError,
    )
    lineage_ids = [item.memory_id for item in tombstoned_items]

    purge_canonical_memory_projections(
        uid,
        lineage_ids,
        db_client=client,
        reason="canonical_memory_delete_batch",
        revalidate_gate=True,
    )
    return lineage_ids


def _delete_canonical_memories_matching(
    uid: str,
    *,
    db_client: Any = None,
    should_delete: Callable[[MemoryItem], bool],
    should_cleanup: Callable[[MemoryItem], bool],
    reason: str,
) -> None:
    client = db_client if db_client is not None else default_db_client
    cleanup_ids: set[str] = set()
    completed = False
    for _round in range(5):
        observed_control = _read_replacement_control(uid, db_client=client)
        items = fetch_authoritative_product_memory_items(uid=uid, db_client=client)
        confirmed_control = _read_replacement_control(uid, db_client=client)
        if (
            observed_control.head_commit_id != confirmed_control.head_commit_id
            or observed_control.account_generation != confirmed_control.account_generation
            or observed_control.source_generation != confirmed_control.source_generation
            or observed_control.commit_sequence != confirmed_control.commit_sequence
        ):
            continue
        candidates = [item for item in items if should_delete(item)]
        cleanup_ids.update(item.memory_id for item in items if should_cleanup(item))
        if not candidates:
            completed = True
            break

        current_by_id = {item.memory_id: item for item in items}
        for batch in _privacy_tombstone_batches(candidates):
            tombstoned = _tombstone_memory_items_transaction(
                uid,
                [item.memory_id for item in batch],
                db_client=client,
                reason=reason,
                authoritative_items=list(current_by_id.values()),
            )
            for item in tombstoned:
                current_by_id[item.memory_id] = item
                cleanup_ids.add(item.memory_id)
    if not completed:
        raise RuntimeError("canonical delete-all conflicted with repeated concurrent writes")

    if cleanup_ids:
        purge_canonical_memory_projections(
            uid,
            sorted(cleanup_ids),
            db_client=client,
            reason=reason,
            revalidate_gate=True,
        )


def delete_all_canonical_memories(uid: str, *, db_client: Any = None) -> None:
    client = db_client if db_client is not None else default_db_client
    with destructive_operation_gate(
        uid,
        kind="explicit_memory_deletion",
        firestore_client=client,
    ):
        _delete_canonical_memories_matching(
            uid,
            db_client=client,
            should_delete=lambda item: item.status != MemoryItemStatus.tombstoned,
            should_cleanup=lambda item: True,
            reason="canonical_memory_delete_all",
        )


def delete_default_canonical_memories(uid: str, *, db_client: Any = None) -> None:
    """Privacy-delete default-access tiers while leaving Archive untouched (not_archive)."""
    client = db_client if db_client is not None else default_db_client
    with destructive_operation_gate(
        uid,
        kind="explicit_memory_deletion",
        firestore_client=client,
    ):
        _delete_canonical_memories_matching(
            uid,
            db_client=client,
            # not_archive: explicit default-tier privacy deletion scope.
            should_delete=lambda item: item.status != MemoryItemStatus.tombstoned and item.tier != MemoryLayer.archive,
            # not_archive: completed tombstones in the same deletion scope.
            should_cleanup=lambda item: item.tier != MemoryLayer.archive,
            reason="canonical_memory_delete_default",
        )


def purge_canonical_derived_user_data(uid: str, *, db_client: Any = None) -> Dict[str, Any]:
    """Purge every user-fenced memory projection during account deletion.

    Provider cleanup cannot depend on Firestore item enumeration: a prior
    partial wipe may have removed the authoritative documents while leaving
    old bare-ID or current user-scoped projections behind.
    """
    client = db_client if db_client is not None else default_db_client
    deletion_fence = read_account_deletion_projection_fence(uid, db_client=client)
    if not deletion_fence.blocks_projection_writes:
        raise RuntimeError("canonical provider purge requires an active account-deletion fence")
    processing_query = (
        client.collection(MemoryCollections(uid=uid).memory_outbox)
        .where(filter=FieldFilter("status", "==", "processing"))
        .limit(1)
    )
    if list(processing_query.stream()):
        raise RuntimeError("canonical provider purge deferred until leased projection work drains")

    items = fetch_authoritative_product_memory_items(uid=uid, db_client=client)
    memory_ids = [item.memory_id for item in items]
    vector_ids = [canonical_memory_provider_id(uid, memory_id) for memory_id in memory_ids]

    from database.vector_db import delete_canonical_memory_vectors

    if not delete_canonical_memory_vectors(uid):
        raise RuntimeError("canonical vector purge could not reach the provider")

    from utils.memory.atom_keyword_index import purge_user_atom_keyword_index

    keyword_deleted = purge_user_atom_keyword_index(uid, db_client=client, force=True, raise_on_failure=True)
    kg_db.delete_knowledge_graph(uid, db_client=client)

    trusted = read_memory_v3_trusted_account_generation(uid=uid, db_client=client)
    account_generation = trusted.account_generation if trusted.read_error_reason is None else 1
    projection_commit_id = trusted.head_commit_id or "head0"
    for item in items:
        purge_candidates = [
            {
                "vector_id": canonical_memory_provider_id(uid, item.memory_id),
                "memory_id": item.memory_id,
                "reason": "account_delete_canonical_purge",
                "required_projection_commit_id": projection_commit_id,
                "required_account_generation": account_generation,
                "authoritative_account_generation": account_generation,
            }
        ]
        for record in build_vector_repair_purge_outbox_records(uid=uid, candidates=purge_candidates):
            client.document(record["outbox_path"]).set(record)

    return {
        "purged": True,
        "reason": "user_scoped_provider_purge",
        "vector_ids": vector_ids,
        "memory_ids": memory_ids,
        "keyword_docs_deleted": keyword_deleted,
    }
