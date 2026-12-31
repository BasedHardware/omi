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


def reversed_merges(owner: Any, transaction: Any, uid: str) -> list[dict[str, Any]]:
    """Undo replaces active_memory_ids, so the creation ID is no longer indexed."""
    from google.cloud.firestore_v1 import FieldFilter
    from database import review_store

    query = owner.collection("review_changes").where(filter=FieldFilter("memory_merge", "==", True))
    docs = query.stream(transaction=transaction) if transaction is not None else query.stream()
    return [review_store.require_doc(uid, doc.to_dict()) for doc in docs if doc.to_dict().get("revision")]


def _second_copy(
    uid: str, source: str, target: str, evidence_id: str | None, reversals: list[dict[str, Any]]
) -> tuple[str, str] | None:
    """Review Undo appends two rows. Only the first has a forward link from the merge."""
    from utils.memory.knowledge_ledger import (
        LedgerProvenance,
        LedgerWrite,
        evidence_id_for_ledger_provenance,
        row_id_for_ledger_write,
    )

    for record in reversals:
        for revision in range(1, record["revision"] + 1, 2):
            action = f"review:{record['change']['change_id']}:{revision}:undo"
            first = LedgerProvenance(source_id=source, source_type="explicit_user_revert", action_id=action + ":first")
            if evidence_id is None:
                # A removed first copy can no longer supply its evidence. Verify
                # its deterministic row ID against the source and journal instead.
                original = record["before"][0]
                expected = LedgerWrite(
                    provenance=first,
                    kind=MemoryKind.fact,
                    content=original["content"],
                    slot=original.get("slot"),
                    subject_scope=original["subject_scope"],
                    subject_entity_id=original.get("subject_entity_id"),
                    supersedes=[source],
                    write_reason=LedgerWriteReason.direct_user_statement,
                )
                if row_id_for_ledger_write(uid, expected) != target:
                    continue
            elif evidence_id_for_ledger_provenance(uid, first) != evidence_id:
                continue
            original = record["before"][1]
            second = LedgerProvenance(
                source_id=original["memory_id"], source_type="explicit_user_statement", action_id=action + ":second"
            )
            write = LedgerWrite(
                provenance=second,
                kind=MemoryKind.fact,
                content=original["content"],
                slot=original.get("slot"),
                subject_scope=original["subject_scope"],
                subject_entity_id=original.get("subject_entity_id"),
                write_reason=LedgerWriteReason.direct_user_statement,
                user_asserted=True,
            )
            return row_id_for_ledger_write(uid, write), evidence_id_for_ledger_provenance(uid, second)
    return None


def independent_undo_copies(
    uid: str, conversation_id: str, records: list[dict[str, Any]], lookup: Callable[[str], MemoryItem | None]
) -> dict[str, MemoryItem]:
    """The first Undo row can be erased together with both merge predecessors."""
    from database import review_store
    from database.memory_apply_store import ConversationSourceReplacementConflict

    copies = {}
    for record in records:
        ids = record.get("active_memory_ids", [])
        if len(ids) != 2 or not record["change"].get("undone") or record["phase"] != "applied":
            continue
        original = record["before"][1]
        if not any(conversation_id in (e.get("source_id"), e.get("conversation_id")) for e in original["evidence"]):
            continue
        if lookup(ids[0]) or lookup(original["memory_id"]):
            continue
        copy = lookup(ids[1])
        if not copy or copy.status == MemoryItemStatus.tombstoned:
            continue
        pair = _second_copy(uid, record["source"][0]["memory_id"], ids[0], None, [record])
        if not pair or pair[0] != copy.memory_id or len(copy.evidence) != 1 or copy.evidence[0].evidence_id != pair[1]:
            raise ConversationSourceReplacementConflict("Review copy unavailable")
        copies[review_store.safe_id(record["change"]["change_id"])] = copy
    return copies


def review_lineage(
    items: Iterable[MemoryItem],
    lookup: Callable[[str], MemoryItem | None],
    reversals: Callable[[], list[dict[str, Any]]],
) -> list[MemoryItem]:
    """Follow only forward links corroborated by the next row's provenance."""
    from database.person_memories import person_wrote
    from database.memory_apply_store import ConversationSourceReplacementConflict

    rows = list(items)
    seen = {row.memory_id for row in rows}
    history = None
    for row in rows:
        target = row.canonical_memory_id or row.superseded_by
        if not target or target in seen:
            continue
        successor = lookup(target)
        missing = not successor or successor.status == MemoryItemStatus.tombstoned
        if successor and not missing and review_fact(successor):
            if person_wrote(successor, merged_ids={successor.superseded_by} if successor.superseded_by else None):
                continue
            # Both merge writers inherit the evidence from both parents. Only
            # one parent may be named by the new conclusion itself.
            inherited = {e.evidence_id for e in row.evidence}
            if not any(
                e.evidence_id in inherited or (e.source_type == "agent_conclusion" and e.source_id == row.memory_id)
                for e in successor.evidence
            ):
                continue
        elif missing or (
            successor and len(successor.evidence) == 1 and successor.evidence[0].source_type == "explicit_user_revert"
        ):
            evidence = successor.evidence[0] if successor and not missing else None
            if evidence and evidence.source_id != row.memory_id:
                continue
            if missing and not review_fact(row):
                continue
            if history is None:
                history = reversals()
            pair = _second_copy(row.uid, row.memory_id, target, evidence.evidence_id if evidence else None, history)
            if pair and pair[0] not in seen:
                sibling = lookup(pair[0])
                if sibling and sibling.status != MemoryItemStatus.tombstoned:
                    if len(sibling.evidence) != 1 or sibling.evidence[0].evidence_id != pair[1]:
                        raise ConversationSourceReplacementConflict("Review copy changed")
                    seen.add(sibling.memory_id)
                    rows.append(sibling)
        else:
            continue
        if successor and not missing:
            seen.add(target)
            rows.append(successor)
    return rows


def _live_original(transaction: Any, owner: Any, uid: str, row: dict[str, Any], *, allow_review: bool = False) -> bool:
    """Verify the current successor of a restored original or a corrected copy."""
    from database.memory_apply_store import privacy_deletion_receipt_id

    seen: set[str] = set()
    while row.get("status") == "superseded":
        target = row.get("superseded_by")
        if not target or target in seen:
            return False
        seen.add(target)
        successor: dict[str, Any] = (
            owner.collection("memory_items").document(target).get(transaction=transaction).to_dict() or {}
        )
        receipt = owner.collection("memory_deletion_receipts").document(privacy_deletion_receipt_id(uid, target))
        correction = successor.get("user_asserted") and any(
            e.get("source_type") == "explicit_user_correction" and e.get("source_id") == row["memory_id"]
            for e in successor.get("evidence", [])
        )
        # An earlier Dream Undo may itself precede another Review revision.
        # That later history has independent authority and is left in place.
        reviewed = False
        if allow_review and successor and not correction:
            from database.read_boundary import parse_payload_strict

            item = parse_payload_strict(MemoryItem, successor, document_path=f"users/{uid}/memory_items/{target}")
            inherited = {e["evidence_id"] for e in row.get("evidence", [])}
            reviewed = review_fact(item) and any(
                e.evidence_id in inherited or (e.source_type == "agent_conclusion" and e.source_id == row["memory_id"])
                for e in item.evidence
            )
        if not (
            successor.get("memory_id") == target
            and successor.get("uid") == uid
            and successor.get("source_state") == "active"
            and (correction or reviewed)
            and not receipt.get(transaction=transaction).exists
        ):
            return False
        row = successor
    return row.get("status") == "active"


def corrected_undo_originals(
    transaction: Any, owner: Any, uid: str, records: list[dict[str, Any]], withdrawn: dict[str, MemoryItem]
) -> tuple[set[str], dict[str, str]]:
    """Carry a decision on a published Undo copy back to its original."""
    from database.memory_apply_store import ConversationSourceReplacementConflict, privacy_deletion_receipt_id

    corrected: set[str] = set()
    erased: dict[str, str] = {}
    for record in records:
        active = record.get("active_memory_ids", [])
        if not record["change"].get("undone") or not withdrawn.keys() & set(active):
            continue
        for original, copy_id in zip(record["before"], active):
            copy = withdrawn.get(copy_id)
            if not copy:
                receipt = owner.collection("memory_deletion_receipts").document(
                    privacy_deletion_receipt_id(uid, copy_id)
                )
                if receipt.get(transaction=transaction).exists:
                    erased[original["memory_id"]] = original["content_hash"]
                else:
                    # A published copy may outlive its short-lived deletion receipt.
                    # Do not reopen the backup on absence alone.
                    corrected.add(original["memory_id"])
                continue
            if (copy.promotion or {}).get("user_review") is False:
                corrected.add(original["memory_id"])
                continue
            if not copy.superseded_by or copy.superseded_by in withdrawn:
                continue
            if not _live_original(transaction, owner, uid, copy.model_dump(mode="python")):
                raise ConversationSourceReplacementConflict("Review correction unavailable")
            corrected.add(original["memory_id"])
    return corrected, erased


def _verify_originals(
    transaction: Any, owner: Any, uid: str, originals: dict[str, dict[str, Any]], accounted_for: set[str]
) -> None:
    from database.memory_apply_store import ConversationSourceReplacementConflict, privacy_deletion_receipt_id

    for original in originals.keys() - accounted_for:
        row = owner.collection("memory_items").document(original).get(transaction=transaction).to_dict()
        if row and row.get("status") in {"hidden", "tombstoned"}:
            continue
        # Detaching an edit replaces the evidence and therefore its hash.
        detached = (
            row
            and (row.get("promotion") or {}).get("person_edited")
            and any(
                e.get("source_type") == "explicit_user_correction" and e.get("source_id") == original
                for e in row.get("evidence", [])
            )
        )
        receipt = owner.collection("memory_deletion_receipts").document(privacy_deletion_receipt_id(uid, original))
        if not (
            row
            and row.get("uid") == uid
            and row.get("memory_id") == original
            and _live_original(transaction, owner, uid, row, allow_review=True)
            and row.get("source_state") == "active"
            and (
                detached
                or (
                    row.get("content") == originals[original]["content"]
                    and row.get("content_hash") == originals[original]["content_hash"]
                )
            )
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
            e.evidence_id: e.source_id
            for e in item.evidence
            if e.source_type == "agent_conclusion"
            and e.source_id
            and not e.conversation_id
            and e.evidence_id not in inherited
        }
        keys, verified = withdrawal_journals(transaction, owner, uid, item.memory_id, accounted_for, own_citations)
        # Without a creation journal, both branches must point to this merge
        # and account for all the original evidence.
        if item.memory_id in mixed_source_ids and not verified:
            successor = withdrawn.get(item.superseded_by or "")
            if own_citations and successor and any(e.source_type == "explicit_user_revert" for e in successor.evidence):
                raise ConversationSourceReplacementConflict("Review reversal cannot be verified")
            if len(originals) != 2 or any(
                e.source_type != "agent_conclusion" and e.evidence_id not in inherited for e in item.evidence
            ):
                raise ConversationSourceReplacementConflict("combined fact has incomplete lineage")
        journals.update(keys)
    return journals


def withdrawal_journals(
    transaction: Any, owner: Any, uid: str, memory_id: str, accounted_for: set[str], agent_evidence_ids: dict[str, str]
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
        ("memory_merge", "==", True),
    ):
        if field == "memory_merge" and (not agent_evidence_ids or backups):
            continue
        for doc in changes.where(filter=FieldFilter(field, op, value)).stream(transaction=transaction):
            raw = doc.to_dict()
            if not raw.get("memory_edit") or (field == "memory_merge" and not raw.get("revision")):
                continue
            data = review_store.require_doc(uid, raw)
            if field == "phase" and memory_id in (
                data["memory_edit"]["memory_id"],
                data["memory_edit"].get("duplicate_memory_id"),
            ):
                keys.add(doc.id)
                continue
            if field in {"phase", "memory_merge"}:
                from utils.memory.knowledge_ledger import LedgerProvenance, evidence_id_for_ledger_provenance

                action = "review:" + data["change"]["change_id"]
                # Redo derives its conclusion from that revision's first copy.
                actions = [action] + [f"{action}:{n}:redo" for n in range(2, data.get("revision", 0) + 1, 2)]
                if not any(
                    evidence_id_for_ledger_provenance(
                        uid, LedgerProvenance(source_id=source, source_type="agent_conclusion", action_id=key)
                    )
                    == citation
                    for citation, source in agent_evidence_ids.items()
                    for key in actions
                ):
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
