"""Keep what a person wrote or edited when the conversation it came from is deleted.

Deleting a conversation erases every memory that cites it. Text the person wrote or edited is
theirs, so it is detached first: the conversation's evidence, and every stored trace of the text
the conversation produced, goes away, and the person's own edit becomes the source.
"""

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Iterable, List, Optional

from database import memory_apply_store as store
from database.legal_holds import assert_legal_hold_inactive_transaction
from database.memory_collections import MemoryCollections
from database.read_boundary import parse_payload_strict
from models.memory_apply import (
    ApplyResult,
    ApplyStatus,
    MemoryControlState,
    MemoryWriterClass,
    memory_content_hash,
    memory_item_outbox_events,
    require_writer_admitted,
)
from models.memory_contracts import deterministic_contract_id
from models.memory_evidence import ArtifactPreservationState, MemoryEvidence, SourceState
from models.memory_operations import MemoryOperation, MemoryOperationType
from models.memory_promotion import PromotionGraphPlan, build_memory_graph_assertion
from models.product_memory import MemoryItem, MemoryItemStatus, MemoryKind
from utils.metrics import MEMORY_KEPT_ON_CONVERSATION_DELETION_TOTAL
from utils.observability.queue_flow_transaction import track_queue_transaction

# Audit fields that can repeat or fingerprint the text the conversation produced.
_SOURCE_TEXT_FIELDS = frozenset(
    {
        'processing_history',
        'submission_history',
        'review_correction',
        'review_resolution_id',
        'admission_receipt',
        'reconciliation',
        'basis_for_memory',
        'rationale',
    }
)


def person_wrote(item: MemoryItem, *, merged_ids: set[str] | None = None) -> bool:
    """Whether the visible text is the person's own, not only confirmed or rejected by them."""
    promotion = item.promotion or {}
    merged = item.status == MemoryItemStatus.superseded and merged_ids and item.superseded_by in merged_ids
    if (item.status != MemoryItemStatus.active and not merged) or promotion.get('user_review') is False:
        return False
    if promotion.get('person_edited') is True:
        return True
    if (promotion.get('submission') or {}).get('source_surface') == 'memory_edit':
        return True
    # Accepting a suggestion, or correcting only its details, sets the same mark,
    # but the words are still the conversation's.
    reason, correction = promotion.get('reason'), promotion.get('review_correction') or {}
    accepted = promotion.get('review_decision') == 'accept' or reason == 'canonical_review_accept'
    if accepted or 'person_edited' in promotion:
        return False
    if reason == 'manual_review_refinement':
        return 'content' in correction
    return item.user_asserted and not correction.get('arg_changes')


def _cites(evidence: MemoryEvidence, conversation_id: str) -> bool:
    return conversation_id in (evidence.source_id, evidence.conversation_id)


def _detached(
    item: MemoryItem, conversation_id: str, *, commit_id: str, control: MemoryControlState, now: datetime
) -> tuple[MemoryItem, Optional[MemoryEvidence], List[Any]]:
    """The same memory without the conversation, its new evidence, and its graph assertion if it has one."""
    revision = item.item_revision + 1
    evidence = [entry for entry in item.evidence if not _cites(entry, conversation_id)]
    own: Optional[MemoryEvidence] = None
    if not any(entry.source_state == SourceState.active for entry in evidence):
        own = MemoryEvidence(
            evidence_id='ev_'
            + deterministic_contract_id(
                'person-memory-evidence', {'uid': item.uid, 'memory_id': item.memory_id, 'item_revision': revision}
            )[:32],
            source_type='explicit_user_correction',
            source_id=item.memory_id,
            source_version=f'item_revision:{item.item_revision}',
            artifact_preservation=ArtifactPreservationState.not_applicable,
        )
        evidence.append(own)
    path = f'{MemoryCollections(uid=item.uid).memory_items}/{item.memory_id}'
    evidence_ids = [entry.evidence_id for entry in evidence]
    content_hash = memory_content_hash(content=item.content, evidence_ids=evidence_ids)
    promotion = {
        key: value
        for key, value in (item.promotion or {}).items()
        if key not in _SOURCE_TEXT_FIELDS and conversation_id not in json.dumps(value, default=str)
    }
    if item.promotion is not None:
        promotion['person_edited'] = True
    # The receipt stays: it hashes the person's text and admits it to long-term memory.
    if isinstance(promotion.get('processing_receipt'), dict):
        promotion['processing_receipt'] = {**promotion['processing_receipt'], 'rationale': ''}
    elif (
        isinstance(submission := promotion.get('submission'), dict)
        and submission.get('source_surface') != 'memory_edit'
    ):
        # Rewording in review leaves the submission alone, so its hash can still be that of the earlier text.
        if submission.get('content_hash') != hashlib.sha256((item.content or '').strip().encode('utf-8')).hexdigest():
            del promotion['submission']
    updates: dict[str, Any] = {
        'evidence': evidence,
        'content_hash': content_hash,
        'updated_at': max(now, item.updated_at),
        'version': item.version + 1,
        'item_revision': revision,
        'ledger_commit_id': commit_id,
        'ledger_sequence': control.commit_sequence,
        'source_commit_id': commit_id,
        'source_commit_sequence': control.commit_sequence,
    }
    if promotion.get('required') and 'processing_receipt' not in promotion:
        # Until the edit is processed these can only describe the earlier wording.
        updates.update(subject_entity_id=None, predicate=None, arguments={})
    if own is not None:
        updates.update(capture_device_ids=[], primary_capture_device=None)
        if item.kind != MemoryKind.fact:
            # Only the line is the person's; a document's body or a trigger's condition is not.
            updates.update(kind=MemoryKind.fact, body=None, trigger_condition={})
    assertions: List[Any] = []
    if item.graph_ready and isinstance(promotion.get('graph_plan'), dict):
        assertion = build_memory_graph_assertion(
            uid=item.uid,
            memory_id=item.memory_id,
            item_revision=revision,
            content_hash=content_hash,
            evidence_ids=evidence_ids,
            graph_plan=parse_payload_strict(PromotionGraphPlan, promotion['graph_plan'], document_path=path),
            commit_id=commit_id,
            commit_sequence=control.commit_sequence,
            created_at=now,
        )
        assertions.append(assertion)
        updates.update(graph_assertion_id=assertion.assertion_id, graph_plan_hash=assertion.graph_plan_hash)
    elif item.graph_ready:
        updates.update(graph_ready=False, kg_extracted=False, graph_assertion_id=None, graph_plan_hash=None)
    updates['promotion'] = promotion if item.promotion is not None else None
    detached = parse_payload_strict(
        MemoryItem, item.model_copy(update=updates).model_dump(mode='python'), document_path=path
    )
    return detached, own, assertions


def _require_admitted(control: MemoryControlState, item: MemoryItem) -> None:
    ledger = item.ledger_schema_version == 'knowledge_ledger.v1'
    require_writer_admitted(control, MemoryWriterClass.ledger if ledger else MemoryWriterClass.compatibility)


def require_detach_admitted(uid: str, items: Iterable[MemoryItem], *, db_client: Any) -> None:
    """Refuse before anything is erased while the account moves between writers."""
    ref = db_client.document(MemoryCollections(uid=uid).memory_apply_control_state)
    control = store.read_model(ref=ref, transaction=None, model=MemoryControlState, label='memory control')
    for item in items:
        _require_admitted(control, item)


@track_queue_transaction(store.transactional)
def _detach_transaction(
    transaction: Any,
    db_client: Any,
    uid: str,
    memory_id: str,
    conversation_id: str,
    still_cited: frozenset[str],
    merged_ids: set[str],
    gate_token: Optional[str],
) -> bool:
    collections = MemoryCollections(uid=uid)
    store.require_active_account(transaction, db_client, uid)
    if gate_token is None:
        assert_legal_hold_inactive_transaction(transaction, db_client, uid=uid)
        store.assert_no_destructive_operation_transaction(transaction, db_client, uid=uid)
    else:
        store.assert_destructive_operation_transaction(
            transaction, db_client, uid=uid, kind='explicit_memory_deletion', token=gate_token
        )
    control = store.read_model(
        ref=db_client.document(collections.memory_apply_control_state),
        transaction=transaction,
        model=MemoryControlState,
        label='memory control',
    )
    item = store.read_model(
        ref=db_client.document(f'{collections.memory_items}/{memory_id}'),
        transaction=transaction,
        model=MemoryItem,
        label='memory item',
    )
    removed = [entry.evidence_id for entry in item.evidence if _cites(entry, conversation_id)]
    if item.uid != uid or not removed or not person_wrote(item, merged_ids=merged_ids):
        return False
    _require_admitted(control, item)
    # The old head digests content; keeping it would let a guess be checked after the deletion.
    parent = control if gate_token is None else control.model_copy(update={'head_commit_id': ''})
    operation = MemoryOperation.new(
        uid=uid,
        operation_type=MemoryOperationType.user_mutation,
        source_packet_id=f'person_memory_kept:{memory_id}:r{item.item_revision}',
        target_memory_id=memory_id,
        evidence_ids=[],
        logical_payload={'decision': 'update', 'target_memory_id': memory_id},
        account_generation=control.account_generation,
        source_generation=control.source_generation,
        observed_head_commit_id=parent.head_commit_id or None,
    )
    commit_id = (
        control.next_commit_id(operation.operation_id)
        if gate_token is None
        else store.privacy_epoch_commit_id(uid=uid, control=control, deletion_gate_token=gate_token)
    )
    advanced = control.advance_head(commit_id)
    detached, own, assertions = _detached(
        item, conversation_id, commit_id=commit_id, control=advanced, now=datetime.now(timezone.utc)
    )
    events = memory_item_outbox_events([detached], operation, parent, advanced, commit_id)
    store.write_apply_result(
        transaction=transaction,
        db_client=db_client,
        collections=collections,
        operation_ref=db_client.document(f'{collections.memory_operations}/{operation.operation_id}'),
        result=ApplyResult(
            status=ApplyStatus.committed,
            control_state=advanced,
            operation=operation.mark_committed(
                commit_id,
                committed_sequence=advanced.commit_sequence,
                committed_memory_item_ids=[memory_id],
                committed_outbox_event_ids=[event.event_id for event in events],
            ),
            memory_items=[detached],
            graph_assertions=assertions,
            outbox_events=events,
        ),
    )
    if own is not None:
        transaction.set(
            db_client.document(f'{collections.memory_evidence}/{own.evidence_id}'), store.firestore_data(own)
        )
    for evidence_id in removed:
        # A record another memory of this conversation still cites goes away with that memory.
        if evidence_id not in still_cited:
            transaction.delete(db_client.document(f'{collections.memory_evidence}/{evidence_id}'))
    return True


def detach_person_memory(
    uid: str,
    memory_id: str,
    conversation_id: str,
    *,
    still_cited: Iterable[str],
    merged_ids: set[str],
    gate_token: Optional[str],
    db_client: Any,
) -> bool:
    """Move one person-written memory off a conversation that is being deleted. Safe to repeat."""
    store.require_canonical_intake_enabled()
    detached = _detach_transaction(
        db_client.transaction(),
        db_client,
        uid,
        memory_id,
        conversation_id,
        frozenset(still_cited),
        merged_ids,
        gate_token,
    )
    if detached:
        MEMORY_KEPT_ON_CONVERSATION_DELETION_TOTAL.inc()
    return detached
