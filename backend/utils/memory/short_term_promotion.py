"""Retention, bounded intake decisions and canonical outbox delivery.

Dream owns retrospective semantic cleanup. This worker completes explicit,
receipted submissions and retries ordinary observation intake independently of
Dream's cleanup eligibility, while preserving canonical disposition fences.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional

from database import knowledge_graph as kg_db
from database._client import db as default_db_client
from database.account_deletion_policy import account_deletion_restorable
from database.account_deletion_projection_fence import read_account_deletion_projection_fence
from database.memory_collections import MemoryCollections
from database.memory_outbox_worker import (
    CanonicalMemoryOutboxSideEffects,
    CanonicalMemoryOutboxWorkerConfig,
    ExactCandidate,
    run_canonical_memory_outbox_worker_tick,
)
from database.review_queue import purge_stale_review_conflicts_for_memories
from jobs.short_term_lifecycle_worker import (
    FirestoreShortTermLifecycleTransitionStore,
    fetch_expired_short_term_memory_items_firestore,
    process_short_term_lifecycle_item,
)
from models.product_memory import (
    MemoryItem,
    MemoryItemStatus,
    MemoryLayer,
    ProcessingState,
    awaiting_memory_decision,
    undecided_visible,
)
from utils.memory.atom_keyword_index import (
    delete_atom_keyword_doc,
    sync_atom_keyword_index_for_item,
    typesense_configured,
)
from models.memory_apply import MemoryControlState, WriterMode
from utils.memory.canonical_consolidation import (
    ConsolidationAgentDecision,
    RequiredIntakeCompletion,
    ObservationIntakeCompletion,
    complete_pending_observation_intake,
    complete_pending_observation_intake_sync,
    apply_consolidation_decision,
    complete_required_intake,
)

from utils.memory.canonical_required_processing import (
    REQUIRED_PROCESSING_ATTEMPT_LEASE_SECONDS,
    RequiredMemoryProcessingReport,
    RequiredMemoryProcessor,
    run_required_memory_processing,
    run_required_memory_processing_async,
)
from utils.memory.canonical_vector_sync import delete_canonical_memory_vector, sync_canonical_memory_vector
from utils.memory.memory_system import (
    MemorySystem as MemorySystem,  # compatibility export for legacy test doubles
    ensure_canonical_apply_control_state,
    resolve_memory_system as resolve_memory_system,  # compatibility export; universal routing does not call it
)
from utils.memory.short_term_lifecycle import ShortTermDisposition, effective_short_term_expiry

from utils.executors import db_executor, run_blocking

logger = logging.getLogger(__name__)


def _coerce_aware_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamps must be timezone-aware")
    return value.astimezone(timezone.utc)


@dataclass
class CanonicalShortTermLifecycleReport:
    uid: str
    skipped_reason: Optional[str] = None
    lifecycle_created_count: int = 0
    lifecycle_existing_count: int = 0
    lifecycle_terminal_count: int = 0


@dataclass
class CanonicalShortTermMaintenanceReport:
    uid: str
    skipped_reason: Optional[str] = None
    required_processing: Optional[RequiredMemoryProcessingReport] = None
    required_intake: Optional[RequiredIntakeCompletion] = None
    observations: Optional[ObservationIntakeCompletion] = None
    lifecycle: Optional[CanonicalShortTermLifecycleReport] = None
    outbox: Optional[Dict[str, Any]] = None

    @property
    def promoted_count(self) -> int:
        return (len(self.required_intake.promoted_memory_ids) if self.required_intake is not None else 0) + (
            len(self.observations.promoted_memory_ids) if self.observations is not None else 0
        )

    @property
    def routed_count(self) -> int:
        return (
            (len(self.required_intake.promoted_memory_ids) + len(self.required_intake.failed_memory_ids))
            if self.required_intake is not None
            else 0
        ) + (len(self.observations.decided_memory_ids) if self.observations is not None else 0)


def _delete_atom_projection_and_citations(uid: str, memory_id: str, *, db_client: Any) -> bool:
    """Delete derived projections; canonical apply owns graph assertions.

    A newer promotion can commit its assertion after this delivery selected an
    older non-indexable revision. Projection repair must never delete that
    canonical assertion: the upsert adapter cannot reconstruct it on retry.
    """
    if not delete_atom_keyword_doc(uid, memory_id, db_client=db_client):
        return False
    kg_db.prune_memory_citations_from_kg(uid, [memory_id], db_client=db_client)
    item_path = f"{MemoryCollections(uid=uid).memory_items}/{memory_id}"
    snapshot = db_client.document(item_path).get()
    authoritative_item: Optional[MemoryItem] = None
    if getattr(snapshot, "exists", False):
        raw_item: object = snapshot.to_dict()
        if not isinstance(raw_item, dict):
            raise ValueError("authoritative memory item payload is invalid")
        authoritative_item = MemoryItem.model_validate(raw_item)
    preserve_pending_review = (
        authoritative_item is not None
        and authoritative_item.status == MemoryItemStatus.active
        # explicit_archive_memory: review outcomes are intentionally retained outside default reads.
        and authoritative_item.tier == MemoryLayer.archive
        and (authoritative_item.promotion or {}).get("route") == "review"
    )
    if not preserve_pending_review:
        purge_stale_review_conflicts_for_memories(
            uid,
            [memory_id],
            reason="memory_outbox_projection_deleted",
            db_client=db_client,
        )
    return True


def _canonical_outbox_side_effects(*, db_client: Any) -> CanonicalMemoryOutboxSideEffects:
    def projection_upsert(item: MemoryItem, account_generation: int) -> bool:
        del account_generation
        return sync_atom_keyword_index_for_item(item, db_client=db_client)

    def projection_delete(uid: str, memory_id: str, account_generation: int) -> bool:
        del account_generation
        deletion = read_account_deletion_projection_fence(uid, db_client=db_client)
        if account_deletion_restorable(deletion.status):
            return False
        if deletion.provider_cleanup_authorized:
            # The worker may be compensating for its own late provider call.
            # A runtime without Typesense cannot prove that call was erased.
            return typesense_configured() and delete_atom_keyword_doc(uid, memory_id, db_client=db_client)
        return _delete_atom_projection_and_citations(uid, memory_id, db_client=db_client)

    def vector_upsert(item: MemoryItem, commit_id: str) -> bool:
        return sync_canonical_memory_vector(item, projection_commit_id=commit_id, db_client=db_client)

    return CanonicalMemoryOutboxSideEffects(
        projection_upsert=projection_upsert,
        projection_delete=projection_delete,
        vector_upsert=vector_upsert,
        vector_delete=delete_canonical_memory_vector,
    )


def _canonical_outbox_worker_config(*, run_id: str, event_limit: int = 100) -> CanonicalMemoryOutboxWorkerConfig:
    return CanonicalMemoryOutboxWorkerConfig(
        worker_id=f"canonical-maintenance:{run_id}"[:200],
        limit=event_limit,
        scan_limit=500,
        lease_seconds=300,
        max_attempts=5,
        base_backoff_seconds=30,
        max_backoff_seconds=1800,
    )


def drain_canonical_outbox_candidate(
    uid: str, *, db_client: Any, run_id: str, candidate: ExactCandidate
) -> Dict[str, Any]:
    """Deliver a single authorized event using its reservation guard and clock."""
    return _drain_canonical_outbox(
        uid,
        db_client=db_client,
        run_id=run_id,
        now=candidate.clock(),
        candidate=candidate,
        job_budget_guard=candidate.guard,
    )


def _drain_canonical_outbox(
    uid: str,
    *,
    db_client: Any,
    run_id: str,
    now: datetime,
    max_ticks: int = 5,
    candidate: Optional[ExactCandidate] = None,
    job_budget_guard: Optional[Callable[[], None]] = None,
) -> Dict[str, Any]:
    """Drain a bounded pass, not just one page, so one maintenance run projects its own commits."""
    # When the job clock is bound, one tick is one event so the clock is
    # checked between vector deletes instead of after a 100-event page.
    event_limit = 1 if job_budget_guard is not None else 100
    tick_limit = 500 if job_budget_guard is not None else max_ticks
    if candidate is not None:
        event_limit = tick_limit = 1
    config = _canonical_outbox_worker_config(run_id=run_id, event_limit=event_limit)
    aggregate: Dict[str, Any] = {
        "uid": uid,
        "worker_id": config.worker_id,
        "ticks": 0,
        "leased_count": 0,
        "delivered_count": 0,
        "stale_settled_count": 0,
        "barrier_count": 0,
        "retryable_failure_count": 0,
        "dead_letter_count": 0,
        "ack_failed_count": 0,
        "actions": [],
        "errors": [],
    }
    side_effects = _canonical_outbox_side_effects(db_client=db_client)
    for _tick in range(tick_limit):
        if job_budget_guard is not None:
            job_budget_guard()
        summary = run_canonical_memory_outbox_worker_tick(
            db_client=db_client,
            uid=uid,
            config=config,
            side_effects=side_effects,
            now=now,
            candidate=candidate,
        )
        aggregate["ticks"] += 1
        for key in (
            "leased_count",
            "delivered_count",
            "stale_settled_count",
            "barrier_count",
            "retryable_failure_count",
            "dead_letter_count",
            "ack_failed_count",
        ):
            aggregate[key] += int(summary.get(key) or 0)
        aggregate["actions"].extend(summary.get("actions") or [])
        aggregate["errors"].extend(summary.get("errors") or [])
        if int(summary.get("leased_count") or 0) < config.limit:
            break
    return aggregate


def _merge_canonical_outbox_summaries(*summaries: Dict[str, Any]) -> Dict[str, Any]:
    """Combine independently bounded outbox passes into one maintenance report."""
    if not summaries:
        raise ValueError("at least one outbox summary is required")
    merged: Dict[str, Any] = {
        "uid": summaries[0]["uid"],
        "worker_id": summaries[0]["worker_id"],
        "ticks": 0,
        "leased_count": 0,
        "delivered_count": 0,
        "stale_settled_count": 0,
        "barrier_count": 0,
        "retryable_failure_count": 0,
        "dead_letter_count": 0,
        "ack_failed_count": 0,
        "actions": [],
        "errors": [],
    }
    for summary in summaries:
        for key in (
            "ticks",
            "leased_count",
            "delivered_count",
            "stale_settled_count",
            "barrier_count",
            "retryable_failure_count",
            "dead_letter_count",
            "ack_failed_count",
        ):
            merged[key] += int(summary.get(key) or 0)
        merged["actions"].extend(summary.get("actions") or [])
        merged["errors"].extend(summary.get("errors") or [])
    return merged


async def _drain_canonical_outbox_async(uid, *, db_client, run_id, now, job_budget_guard=None):
    """Borrow a DB worker for one delivery tick, never for an entire drain."""
    config = await run_blocking(db_executor, _canonical_outbox_worker_config, run_id=run_id, event_limit=1)
    effects = await run_blocking(db_executor, _canonical_outbox_side_effects, db_client=db_client)
    result = _merge_canonical_outbox_summaries({'uid': uid, 'worker_id': config.worker_id})
    for _ in range(500):
        if job_budget_guard is not None:
            job_budget_guard()
        tick = await run_blocking(
            db_executor,
            run_canonical_memory_outbox_worker_tick,
            db_client=db_client,
            uid=uid,
            config=config,
            side_effects=effects,
            now=now,
        )
        result = _merge_canonical_outbox_summaries(
            result, {'uid': uid, 'worker_id': config.worker_id, 'ticks': 1, **tick}
        )
        if int(tick.get('leased_count') or 0) < config.limit:
            break
    return result


def run_canonical_short_term_ttl_lifecycle(
    uid: str,
    *,
    db_client: Any = None,
    now: Optional[datetime] = None,
    run_id: str,
    limit: Optional[int] = None,
    job_budget_guard: Optional[Callable[[], None]] = None,
) -> CanonicalShortTermLifecycleReport:
    """Audit expiry and settle indexed Short-term items through canonical L2 apply."""
    client: Any = db_client if db_client is not None else default_db_client
    current_time = _coerce_aware_utc(now or datetime.now(timezone.utc))

    # Universal accounts lazily receive the apply ledger.  Integrity failures
    # propagate and fail this UID closed; they never select a legacy lifecycle.
    ensure_canonical_apply_control_state(uid, db_client=client)

    items = fetch_expired_short_term_memory_items_firestore(
        uid=uid,
        db_client=client,
        now=current_time,
        limit=limit,
    )
    store = FirestoreShortTermLifecycleTransitionStore(db_client=client, now=current_time)
    created = 0
    existing = 0
    terminal = 0
    for item in items:
        if job_budget_guard is not None:
            job_budget_guard()
        if undecided_visible() and awaiting_memory_decision(item):
            # Age is not a routing decision. Do not irreversibly hide owed intake
            # or Review while the decision worker is unavailable.
            continue
        disposition = None
        expired = item.tier == MemoryLayer.short_term and effective_short_term_expiry(item) <= current_time
        if expired:
            disposition = ShortTermDisposition.reject_or_hide
        record, was_created = process_short_term_lifecycle_item(
            item,
            store=store,
            now=current_time,
            run_id=run_id,
            disposition=disposition,
        )
        if record is None:
            continue
        if was_created:
            created += 1
            logger.warning(
                "canonical_short_term_ttl_lifecycle: expired_without_recorded_disposition "
                "uid=%s memory_id=%s run_id=%s",
                uid,
                item.memory_id,
                run_id,
            )
        else:
            existing += 1
            logger.info(
                "canonical_short_term_ttl_lifecycle: expired_with_recorded_disposition "
                "uid=%s memory_id=%s run_id=%s",
                uid,
                item.memory_id,
                run_id,
            )
        if (
            disposition == ShortTermDisposition.reject_or_hide
            and item.status == MemoryItemStatus.active
            and item.processing_state == ProcessingState.processed
        ):
            control_snapshot = client.document(MemoryCollections(uid=uid).memory_apply_control_state).get()
            if not getattr(control_snapshot, "exists", False):
                raise RuntimeError("canonical memory control state is missing")
            raw_control = control_snapshot.to_dict()
            if not isinstance(raw_control, dict):
                raise RuntimeError("canonical memory control state is invalid")
            apply_consolidation_decision(
                uid,
                decision=ConsolidationAgentDecision(
                    source_memory_id=item.memory_id,
                    route="reject",
                    reconciliation="create",
                    relationship_to_user="unclear",
                    aboutness="unclear",
                    basis_for_memory="weak_or_none",
                    confidence="high",
                    rationale="Short-term TTL expired before durable admission.",
                ),
                pending_by_id={item.memory_id: item},
                control=MemoryControlState.model_validate(raw_control),
                run_id=f"{run_id}:ttl",
                now=current_time,
                db_client=client,
            )
            terminal += 1
            logger.info(
                "canonical_short_term_ttl_lifecycle: expired_terminal_disposition_applied "
                "uid=%s memory_id=%s disposition=%s run_id=%s",
                uid,
                item.memory_id,
                disposition.value,
                run_id,
            )

    return CanonicalShortTermLifecycleReport(
        uid=uid,
        lifecycle_created_count=created,
        lifecycle_existing_count=existing,
        lifecycle_terminal_count=terminal,
    )


def run_canonical_short_term_maintenance(
    uid: str,
    *,
    db_client: Any = None,
    now: Optional[datetime] = None,
    run_id: str,
    required_processor: Optional[RequiredMemoryProcessor] = None,
    required_processing_attempt_lease_seconds: int = REQUIRED_PROCESSING_ATTEMPT_LEASE_SECONDS,
    required_processing_result_guard: Optional[Callable[[], None]] = None,
    required_processing_limit: int = 0,
    job_budget_guard: Optional[Callable[[], None]] = None,
) -> CanonicalShortTermMaintenanceReport:
    """Drain prior projections, run maintenance phases, then project their commits."""
    client: Any = db_client if db_client is not None else default_db_client
    control = ensure_canonical_apply_control_state(uid, db_client=client)

    current_time = _coerce_aware_utc(now or datetime.now(timezone.utc))
    # Settle already-committed invalidations before reading Short-term rows.
    # A malformed row must not starve an unrelated privacy/delete projection.
    pre_outbox_now = current_time if now is not None else datetime.now(timezone.utc)
    pre_outbox = _drain_canonical_outbox(
        uid,
        db_client=client,
        run_id=run_id,
        now=pre_outbox_now,
        job_budget_guard=job_budget_guard,
    )
    if job_budget_guard is not None:
        job_budget_guard()
    compatibility_intake = control.writer_mode == WriterMode.compatibility
    if required_processing_limit > 0 and compatibility_intake:
        required_processing = run_required_memory_processing(
            uid,
            db_client=client,
            processor=required_processor,
            now=current_time,
            attempt_lease_seconds=required_processing_attempt_lease_seconds,
            result_guard=required_processing_result_guard,
            limit=required_processing_limit,
        )
    else:
        required_processing = RequiredMemoryProcessingReport(uid=uid)
    if compatibility_intake:
        lifecycle = run_canonical_short_term_ttl_lifecycle(
            uid,
            db_client=client,
            now=current_time,
            run_id=run_id,
            job_budget_guard=job_budget_guard,
        )
        if job_budget_guard is not None:
            job_budget_guard()
        required_intake = complete_required_intake(
            uid,
            db_client=client,
            now=current_time,
            run_id=run_id,
            job_budget_guard=job_budget_guard,
        )
    else:
        # Ledger accounts retain their existing daily-sweep lifecycle/formation
        # owner. Previously the entire host was skipped, including its outbox.
        lifecycle = CanonicalShortTermLifecycleReport(uid=uid, skipped_reason='daily_sweep_lifecycle_owner')
        required_intake = RequiredIntakeCompletion(uid=uid)
    observations = None
    if compatibility_intake:
        if job_budget_guard is not None:
            job_budget_guard()
        observations = complete_pending_observation_intake_sync(
            uid,
            db_client=client,
            now=current_time,
            run_id=run_id,
        )
    # In production, use a post-commit timestamp so events created during this
    # pass are immediately due. Explicit test/replay clocks remain deterministic.
    if job_budget_guard is not None:
        job_budget_guard()
    outbox_now = current_time if now is not None else datetime.now(timezone.utc)
    post_outbox = _drain_canonical_outbox(
        uid,
        db_client=client,
        run_id=run_id,
        now=outbox_now,
        job_budget_guard=job_budget_guard,
    )
    outbox = _merge_canonical_outbox_summaries(pre_outbox, post_outbox)
    return CanonicalShortTermMaintenanceReport(
        uid=uid,
        required_processing=required_processing,
        required_intake=required_intake,
        observations=observations,
        lifecycle=lifecycle,
        outbox=outbox,
    )


async def run_canonical_short_term_maintenance_async(
    uid: str,
    *,
    db_client: Any = None,
    now: Optional[datetime] = None,
    run_id: str,
    required_processor: Optional[RequiredMemoryProcessor] = None,
    observation_planner=None,
    required_processing_attempt_lease_seconds: int = REQUIRED_PROCESSING_ATTEMPT_LEASE_SECONDS,
    required_processing_result_guard: Optional[Callable[[], None]] = None,
    required_processing_limit: int = 0,
    job_budget_guard: Optional[Callable[[], None]] = None,
) -> CanonicalShortTermMaintenanceReport:
    """Drain prior projections, run maintenance phases, then project their commits."""
    client: Any = db_client if db_client is not None else default_db_client
    control = await run_blocking(db_executor, ensure_canonical_apply_control_state, uid, db_client=client)

    current_time = _coerce_aware_utc(now or datetime.now(timezone.utc))
    # Settle already-committed invalidations before reading Short-term rows.
    # A malformed row must not starve an unrelated privacy/delete projection.
    pre_outbox_now = current_time if now is not None else datetime.now(timezone.utc)
    pre_outbox = await _drain_canonical_outbox_async(
        uid,
        db_client=client,
        run_id=run_id,
        now=pre_outbox_now,
        job_budget_guard=job_budget_guard,
    )
    if job_budget_guard is not None:
        job_budget_guard()
    compatibility_intake = control.writer_mode == WriterMode.compatibility
    if required_processing_limit > 0 and compatibility_intake:
        required_processing = await run_required_memory_processing_async(
            uid,
            db_client=client,
            processor=required_processor,
            now=current_time,
            attempt_lease_seconds=required_processing_attempt_lease_seconds,
            result_guard=required_processing_result_guard,
            limit=required_processing_limit,
            job_budget_guard=job_budget_guard,
        )
    else:
        required_processing = RequiredMemoryProcessingReport(uid=uid)
    if compatibility_intake:
        lifecycle = await run_blocking(
            db_executor,
            run_canonical_short_term_ttl_lifecycle,
            uid,
            limit=25,
            db_client=client,
            now=current_time,
            run_id=run_id,
            job_budget_guard=job_budget_guard,
        )
        if job_budget_guard is not None:
            job_budget_guard()
        required_intake = await run_blocking(
            db_executor,
            complete_required_intake,
            uid,
            db_client=client,
            now=current_time,
            run_id=run_id,
            job_budget_guard=job_budget_guard,
        )
    else:
        # Ledger accounts retain their existing daily-sweep lifecycle/formation
        # owner. Previously the entire host was skipped, including its outbox.
        lifecycle = CanonicalShortTermLifecycleReport(uid=uid, skipped_reason='daily_sweep_lifecycle_owner')
        required_intake = RequiredIntakeCompletion(uid=uid)
    observations = None
    if compatibility_intake:
        observations = await complete_pending_observation_intake(
            uid,
            db_client=client,
            now=current_time,
            run_id=run_id,
            job_budget_guard=job_budget_guard,
            planner=observation_planner,
        )
    # In production, use a post-commit timestamp so events created during this
    # pass are immediately due. Explicit test/replay clocks remain deterministic.
    if job_budget_guard is not None:
        job_budget_guard()
    outbox_now = current_time if now is not None else datetime.now(timezone.utc)
    post_outbox = await _drain_canonical_outbox_async(
        uid,
        db_client=client,
        run_id=run_id,
        now=outbox_now,
        job_budget_guard=job_budget_guard,
    )
    outbox = _merge_canonical_outbox_summaries(pre_outbox, post_outbox)
    return CanonicalShortTermMaintenanceReport(
        uid=uid,
        required_processing=required_processing,
        required_intake=required_intake,
        observations=observations,
        lifecycle=lifecycle,
        outbox=outbox,
    )


__all__ = [
    "CanonicalShortTermLifecycleReport",
    "CanonicalShortTermMaintenanceReport",
    "run_canonical_short_term_maintenance",
    "run_canonical_short_term_ttl_lifecycle",
]
