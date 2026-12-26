"""Identify Review descendants and verify their originals before withdrawal."""

from typing import Any, Callable, Iterable

from models.product_memory import LedgerWriteReason, MemoryItem, MemoryItemStatus, MemoryKind


def review_fact(item: MemoryItem) -> bool:
    # Even a merge may have just one citation when a manual original has none.
    return (
        item.ledger_schema_version == "knowledge_ledger.v1"
        and item.kind == MemoryKind.fact
        and item.write_reason in {LedgerWriteReason.daily_reconciliation, LedgerWriteReason.agent_reusable_conclusion}
    )


def review_lineage(items: Iterable[MemoryItem], lookup: Callable[[str], MemoryItem | None]) -> list[MemoryItem]:
    """An agent rewrite can cite only its predecessor. Require both directions of the link."""
    from database.person_memories import person_wrote

    rows = list(items)
    seen = {row.memory_id for row in rows}
    # Each appended descendant is itself visited once, including chains of edits.
    for row in rows:
        target = row.canonical_memory_id or row.superseded_by
        if not target or target in seen:
            continue
        successor = lookup(target)
        if not successor or successor.status == MemoryItemStatus.tombstoned or not review_fact(successor):
            continue
        if person_wrote(successor, merged_ids={successor.superseded_by} if successor.superseded_by else None):
            continue
        if any(e.source_type == "agent_conclusion" and e.source_id == row.memory_id for e in successor.evidence):
            seen.add(target)
            rows.append(successor)
    return rows


def _verify_originals(
    transaction: Any, owner: Any, uid: str, originals: dict[str, dict[str, Any]], accounted_for: set[str]
) -> None:
    from database.memory_apply_store import ConversationSourceReplacementConflict, privacy_deletion_receipt_id

    for original in originals.keys() - accounted_for:
        row = owner.collection("memory_items").document(original).get(transaction=transaction).to_dict()
        if row and row.get("status") in {"hidden", "tombstoned"}:
            continue
        # Undo may already have restored the exact original. Leave it untouched.
        receipt = owner.collection("memory_deletion_receipts").document(privacy_deletion_receipt_id(uid, original))
        if not (
            row
            and row.get("uid") == uid
            and row.get("memory_id") == original
            and row.get("status") == "active"
            and row.get("source_state") == "active"
            and row.get("content") == originals[original]["content"]
            and row.get("content_hash") == originals[original]["content_hash"]
            and not receipt.get(transaction=transaction).exists
        ):
            raise ConversationSourceReplacementConflict("Review original unavailable for restoration")


def verified_journal_keys(
    transaction: Any,
    owner: Any,
    uid: str,
    withdrawn: dict[str, MemoryItem],
    restored: list[MemoryItem],
    mixed_source_ids: set[str],
) -> set[str]:
    from database.memory_apply_store import ConversationSourceReplacementConflict

    parents: dict[str, list[MemoryItem]] = {}
    for row in [*withdrawn.values(), *restored]:
        target = row.canonical_memory_id or row.superseded_by
        if target:
            parents.setdefault(target, []).append(row)
    accounted_for = set(withdrawn).union(row.memory_id for row in restored)
    journals: set[str] = set()
    for item in withdrawn.values():
        if not review_fact(item):
            continue
        originals = parents.get(item.memory_id, [])
        inherited = {e.evidence_id for row in originals for e in row.evidence}
        own_citations = {
            e.evidence_id
            for e in item.evidence
            if e.source_type == "agent_conclusion" and not e.conversation_id and e.evidence_id not in inherited
        }
        keys, verified = withdrawal_journals(transaction, owner, uid, item.memory_id, accounted_for, own_citations)
        # Without a creation journal, both branches must point to this merge
        # and account for all the original evidence.
        if item.memory_id in mixed_source_ids and not verified:
            if len(originals) != 2 or any(
                e.source_type != "agent_conclusion" and e.evidence_id not in inherited for e in item.evidence
            ):
                raise ConversationSourceReplacementConflict("combined fact has incomplete lineage")
        journals.update(keys)
    return journals


def withdrawal_journals(
    transaction: Any, owner: Any, uid: str, memory_id: str, accounted_for: set[str], agent_evidence_ids: set[str]
) -> tuple[set[str], bool]:
    """Find creation and subsequent history in both formats, before any write."""
    from google.cloud.firestore_v1 import FieldFilter
    from database import review_store
    from database.memory_apply_store import ConversationSourceReplacementConflict

    changes = owner.collection("review_changes")
    keys: set[str] = set()
    backups: list[dict[str, dict[str, Any]]] = []
    # Review publishes these indexes after the ledger commits. Recover a gap
    # using the same deterministic provenance identity as the writer.
    for field, op, value in (
        ("active_memory_ids", "array_contains", memory_id),
        ("after_memory_id", "==", memory_id),
        ("phase", "==", "applying"),
    ):
        if field == "phase" and (not agent_evidence_ids or keys):
            continue
        for doc in changes.where(filter=FieldFilter(field, op, value)).stream(transaction=transaction):
            raw = doc.to_dict()
            if not raw.get("memory_edit"):
                continue
            data = review_store.require_doc(uid, raw)
            if field == "phase":
                from utils.memory.knowledge_ledger import LedgerProvenance, evidence_id_for_ledger_provenance

                provenance = LedgerProvenance(
                    source_id=data["memory_edit"]["memory_id"],
                    source_type="agent_conclusion",
                    action_id="review:" + data["change"]["change_id"],
                )
                if evidence_id_for_ledger_provenance(uid, provenance) not in agent_evidence_ids:
                    continue
            keys.add(doc.id)
            if data.get("memory_merge"):
                originals = {row["memory_id"]: row for row in data["before"]}
                if len(originals) != 2:
                    raise ConversationSourceReplacementConflict("duplicate merge backup is incomplete")
                backups.append(originals)
            else:
                backups.append({data["before"]["memory_id"]: data["before"]})

    # Dream records both creation and later changes (e.g. retirement) in
    # operations. A later change copies the old wording into its before-image.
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
        if memory_id not in before:
            continue
        keys.add(key)
        if before[memory_id] is None:
            originals = {key: row for key, row in before.items() if row is not None}
            if journal["edit"]["kind"] == "merge_memories" and len(originals) != 2:
                raise ConversationSourceReplacementConflict("Review merge backup is incomplete")
            backups.append(originals)

    for originals in backups:
        _verify_originals(transaction, owner, uid, originals, accounted_for)
    return keys, bool(backups)
