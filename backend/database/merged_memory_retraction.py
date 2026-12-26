"""Read the Review records of a merge before withdrawing its combined wording."""

from typing import Any

from google.cloud.firestore_v1 import FieldFilter

from database import review_store
from models.product_memory import LedgerWriteReason, MemoryItem, MemoryKind


def review_fact(item: MemoryItem) -> bool:
    return (
        item.ledger_schema_version == "knowledge_ledger.v1"
        and item.kind == MemoryKind.fact
        and item.write_reason in {LedgerWriteReason.daily_reconciliation, LedgerWriteReason.agent_reusable_conclusion}
    )


def withdrawal_journals(transaction: Any, owner: Any, uid: str, memory_id: str, accounted_for: set[str]) -> list[Any]:
    """Find both journal formats and verify the original branches before any write."""
    from database.memory_apply_store import ConversationSourceReplacementConflict

    changes = owner.collection("review_changes")
    backups: dict[str, set[str]] = {}
    # Duplicate-fact Review stores the new id on the journal itself.
    duplicates = changes.where(filter=FieldFilter("active_memory_ids", "array_contains", memory_id))
    for doc in duplicates.stream(transaction=transaction):
        raw = doc.to_dict()
        if raw.get("memory_merge"):
            data = review_store.require_doc(uid, raw)
            backups[doc.id] = {row["memory_id"] for row in data["before"]}
            if len(backups[doc.id]) != 2:
                raise ConversationSourceReplacementConflict("duplicate merge backup is incomplete")

    # Dream's change id is in the ledger operation, even without a citation.
    operations = owner.collection("memory_operations").where(
        filter=FieldFilter("committed_memory_item_ids", "array_contains", memory_id)
    )
    for doc in operations.stream(transaction=transaction):
        operation = doc.to_dict()
        packet = operation.get("source_packet_id") or ""
        if operation.get("operation_type") != "ledger_mutation" or not packet.startswith("review:"):
            continue
        key = review_store.safe_id(packet.split(":")[1])
        raw = changes.document(key).get(transaction=transaction).to_dict() or {}
        if not raw.get("memory_hygiene"):
            continue
        journal = review_store.require_doc(uid, raw)["memory_hygiene"]
        before = journal["before"]
        if memory_id in before and before[memory_id] is None:
            backups[key] = {original for original, row in before.items() if row is not None}
            if journal["edit"]["kind"] == "merge_memories" and len(backups[key]) != 2:
                raise ConversationSourceReplacementConflict("Review merge backup is incomplete")

    for originals in backups.values():
        for original in originals - accounted_for:
            row = owner.collection("memory_items").document(original).get(transaction=transaction).to_dict()
            if not row or row.get("status") not in {"hidden", "tombstoned"}:
                raise ConversationSourceReplacementConflict("Review original unavailable for restoration")
    return [changes.document(key) for key in backups]
