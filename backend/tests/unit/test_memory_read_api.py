from datetime import datetime, timedelta, timezone

from models.memory_evidence import ArtifactPreservationState, MemoryEvidence, SourceState, SourceStateReason
from models.product_memory import MemoryAccessPolicy, MemoryItemStatus, MemoryTier, ProcessingState, MemoryItem
from utils.memory.memory_read_api import (
    query_archive_product_memory_items,
    query_default_product_memory_items,
)

NOW = datetime(2026, 6, 19, 12, 0, tzinfo=timezone.utc)


def _evidence(source_state=SourceState.active):
    source_state_reason = SourceStateReason.deleted_by_user if source_state != SourceState.active else None
    return MemoryEvidence(
        evidence_id="ev_product",
        source_id="src_product",
        source_type="conversation",
        source_version="v1",
        quote_refs=[{"text": "User prefers automatic capture."}],
        content_hash="hash_product",
        source_state=source_state,
        source_state_reason=source_state_reason,
        artifact_preservation=ArtifactPreservationState.preserved,
    )


def _product_item(memory_id: str, content: str, **overrides) -> MemoryItem:
    base = {
        "memory_id": memory_id,
        "uid": "user_1",
        "version": 1,
        "tier": MemoryTier.short_term,
        "status": MemoryItemStatus.active,
        "processing_state": ProcessingState.pending,
        "content": content,
        "evidence": [_evidence()],
        "source_state": SourceState.active,
        "sensitivity_labels": [],
        "visibility": "private",
        "user_asserted": False,
        "captured_at": NOW - timedelta(days=1),
        "updated_at": NOW - timedelta(hours=1),
        "expires_at": NOW + timedelta(days=29),
    }
    base.update(overrides)
    if base["source_state"] != SourceState.active:
        base["evidence"] = [_evidence(base["source_state"])]
    return MemoryItem(**base)


def test_query_default_product_memory_items_applies_product_filter_before_matching():
    fresh_short = _product_item("fresh-short", "User prefers automatic capture.")
    stale_short = _product_item(
        "stale-short",
        "User likes stale automatic capture.",
        captured_at=NOW - timedelta(days=45),
        updated_at=NOW - timedelta(days=2),
        expires_at=NOW - timedelta(seconds=1),
    )
    long_term = _product_item(
        "long-term",
        "User prefers automatic long-term memory.",
        tier=MemoryTier.long_term,
        processing_state=ProcessingState.processed,
        expires_at=None,
        ledger_commit_id="commit1",
        ledger_sequence=1,
    )
    archive = _product_item(
        "archive",
        "User archived automatic context.",
        tier=MemoryTier.archive,
        processing_state=ProcessingState.processed,
        expires_at=None,
    )

    results = query_default_product_memory_items(
        "automatic", [stale_short, archive, fresh_short, long_term], policy=MemoryAccessPolicy.for_omi_chat(), now=NOW
    )

    assert [result["memory_id"] for result in results] == ["long-term"]
    assert {result["tier"] for result in results} == {"long_term"}
    assert results[0]["memory_layer"] == "product_memory"
    assert results[0]["agent_use"] == "default_access_memory"


def test_query_default_product_memory_items_excludes_pending_raw_text():
    pending = _product_item("pending-short", "Unprocessed plugin text must not reach chat.")

    results = query_default_product_memory_items("plugin", [pending], policy=MemoryAccessPolicy.for_omi_chat(), now=NOW)

    assert results == []


def test_query_default_product_memory_items_keeps_processed_short_term_visible():
    processed_short = _product_item(
        "processed-short",
        "User prefers processed short-term capture.",
        processing_state=ProcessingState.processed,
        ledger_commit_id="commit1",
        ledger_sequence=1,
        source_commit_id="commit1",
        source_commit_sequence=1,
        content_hash="hash_processed",
    )

    results = query_default_product_memory_items(
        "processed", [processed_short], policy=MemoryAccessPolicy.for_omi_chat(), now=NOW
    )

    assert [result["memory_id"] for result in results] == ["processed-short"]
    assert results[0]["access_reason"] == "default_memory_allowed"
    assert results[0]["processing_state"] == "processed"


def test_query_default_product_memory_items_collapses_alias_to_canonical_survivor():
    survivor = _product_item(
        "canonical-survivor",
        "Project Beacon uses weekly planning.",
        canonical_memory_id="canonical-survivor",
        tier=MemoryTier.long_term,
        processing_state=ProcessingState.processed,
        expires_at=None,
        ledger_commit_id="commit-survivor",
        ledger_sequence=1,
        captured_at=NOW - timedelta(days=3),
        updated_at=NOW - timedelta(days=2),
    )
    alias = _product_item(
        "duplicate-short-term",
        "Fresh duplicate: Project Beacon uses weekly planning.",
        canonical_memory_id=survivor.memory_id,
        processing_state=ProcessingState.processed,
        updated_at=NOW - timedelta(hours=1),
    )

    results = query_default_product_memory_items(
        "Project Beacon",
        [alias, survivor],
        policy=MemoryAccessPolicy.for_omi_chat(),
        now=NOW,
    )

    assert [result["memory_id"] for result in results] == [survivor.memory_id]
    assert results[0]["tier"] == MemoryTier.long_term.value


def test_query_default_product_memory_items_collapses_tail_entering_alias_cycle():
    tail = _product_item(
        "mem-a",
        "Project Beacon tail",
        canonical_memory_id="mem-b",
        processing_state=ProcessingState.processed,
    )
    cycle_b = _product_item(
        "mem-b",
        "Project Beacon cycle B",
        canonical_memory_id="mem-c",
        processing_state=ProcessingState.processed,
    )
    cycle_c = _product_item(
        "mem-c",
        "Project Beacon cycle C",
        canonical_memory_id="mem-b",
        processing_state=ProcessingState.processed,
    )

    results = query_default_product_memory_items(
        "Project Beacon",
        [tail, cycle_b, cycle_c],
        policy=MemoryAccessPolicy.for_omi_chat(),
        now=NOW,
    )

    assert [result["memory_id"] for result in results] == ["mem-b"]


def test_query_default_product_memory_items_traverses_ineligible_alias_intermediate():
    alias = _product_item(
        "mem-a",
        "Project Beacon recent alias",
        canonical_memory_id="mem-b",
        processing_state=ProcessingState.processed,
    )
    restricted_intermediate = _product_item(
        "mem-b",
        "Restricted intermediate must not be returned",
        canonical_memory_id="mem-c",
        processing_state=ProcessingState.processed,
        sensitivity_labels=["financial"],
    )
    survivor = _product_item(
        "mem-c",
        "Project Beacon canonical survivor",
        canonical_memory_id="mem-c",
        tier=MemoryTier.long_term,
        processing_state=ProcessingState.processed,
        expires_at=None,
        ledger_commit_id="commit-survivor",
        ledger_sequence=2,
    )

    results = query_default_product_memory_items(
        "Project Beacon",
        [alias, restricted_intermediate, survivor],
        policy=MemoryAccessPolicy.for_omi_chat(),
        now=NOW,
    )

    assert [result["memory_id"] for result in results] == [survivor.memory_id]
    assert all(result["memory_id"] != restricted_intermediate.memory_id for result in results)


def test_query_default_product_memory_items_excludes_tombstoned_and_restricted_sensitivity():
    tombstoned = _product_item(
        "tombstoned-short",
        "User tombstoned short-term memory.",
        source_state=SourceState.tombstoned,
    )
    restricted = _product_item(
        "restricted-short",
        "User restricted sensitivity memory.",
        processing_state=ProcessingState.processed,
        sensitivity_labels=["credential"],
        ledger_commit_id="commit1",
        ledger_sequence=1,
        source_commit_id="commit1",
        source_commit_sequence=1,
        content_hash="hash_restricted",
    )

    results = query_default_product_memory_items(
        "User",
        [tombstoned, restricted],
        policy=MemoryAccessPolicy.for_omi_chat(),
        now=NOW,
    )

    assert results == []


def test_query_archive_product_memory_items_is_explicit_and_capability_gated():
    archive = _product_item(
        "archive",
        "User archived Rust fog context.",
        tier=MemoryTier.archive,
        processing_state=ProcessingState.processed,
        expires_at=None,
    )
    fresh_short = _product_item(
        "fresh-short",
        "User prefers Rust settings.",
        processing_state=ProcessingState.processed,
    )

    default_results = query_default_product_memory_items(
        "Rust", [archive, fresh_short], policy=MemoryAccessPolicy.for_omi_chat(), now=NOW
    )
    denied_archive_results = query_archive_product_memory_items(
        "Rust", [archive, fresh_short], policy=MemoryAccessPolicy.for_omi_chat(), now=NOW
    )
    allowed_archive_results = query_archive_product_memory_items(
        "Rust", [archive, fresh_short], policy=MemoryAccessPolicy.for_omi_chat(archive_capability=True), now=NOW
    )

    assert [result["memory_id"] for result in default_results] == ["fresh-short"]
    assert denied_archive_results == []
    assert [result["memory_id"] for result in allowed_archive_results] == ["archive"]
    assert allowed_archive_results[0]["agent_use"] == "explicit_archive_memory"


def test_query_archive_product_memory_items_filters_queries_made_only_of_short_words():
    records = [
        _product_item(
            memory_id,
            content,
            tier=MemoryTier.archive,
            processing_state=ProcessingState.processed,
            expires_at=None,
        )
        for memory_id, content in (("ai", "Works on AI agents"), ("chinese", "正在学习中文"))
    ]
    policy = MemoryAccessPolicy.for_omi_chat(archive_capability=True)

    def matched_ids(query):
        return [
            result["memory_id"] for result in query_archive_product_memory_items(query, records, policy=policy, now=NOW)
        ]

    # Only a blank query lists every memory; short words still filter and a query
    # with no searchable word matches nothing.
    assert matched_ids("AI") == ["ai"]
    assert matched_ids("中文") == ["chinese"]
    assert matched_ids("...") == []
    assert matched_ids("") == ["ai", "chinese"]
