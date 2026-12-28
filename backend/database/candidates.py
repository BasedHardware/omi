"""Canonical Candidate persistence and atomic task resolution."""

import hashlib
import json
from database.action_item_fence import fenced_action_item_commit
from dataclasses import dataclass
from database.dream_dirty import after_write
from database.s5_candidates_cache import invalidate_after_write
from datetime import datetime, timedelta, timezone
from typing import Any, Optional, cast
from uuid import uuid4

from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

import database.action_items as action_items_db
from database._client import db, get_firestore_client
from database.action_items_cache import bump_action_items_list_version
from database.conversation_effect_fence import require_conversation_not_tombstoned
from database.firestore_index_registry import CANDIDATES_COMPATIBILITY_QUERY
from database.firestore_transaction_retry import run_with_transaction_contention_retry
from utils.observability.queue_flow_transaction import stage_queue_rows, track_queue_transaction
from database.read_boundary import parse_snapshot_or_none, parse_snapshot_strict, parse_snapshots
from database.summary_task_links import read_summary_task_row, SummaryTaskConflictError, SummaryTaskNotFoundError
from utils.other.list_budget import ListReadBudget, budgeted_document_get
from models.action_item import EvidenceRef, TaskChangePayload, TaskCreatePayload, TaskOwner, TaskPriority, TaskStatus
from models.candidate import (
    CandidateAction,
    CandidateCompatibilityMetadata,
    CandidateCreate,
    CandidateRecord,
    CandidateResolutionReceipt,
    CandidateStatus,
    CandidateSubjectKind,
    SummaryTaskReference,
)
from models.task_intelligence import TaskWorkflowControl

CANDIDATES_COLLECTION = 'candidates'
ACTION_ITEMS_COLLECTION = 'action_items'
CANDIDATE_INTEGRATION_OUTBOX_COLLECTION = 'candidate_integration_outbox'
CANDIDATE_IDEMPOTENCY_ALIASES_COLLECTION = 'candidate_idempotency_aliases'
CANDIDATE_PENDING_CLAIMS_COLLECTION = 'candidate_pending_claims'
CANDIDATE_RESOLUTION_CLAIMS_COLLECTION = 'candidate_resolution_claims'
TASK_INTELLIGENCE_CONTROL_COLLECTION = 'task_intelligence_control'
TASK_INTELLIGENCE_CONTROL_DOCUMENT = 'state'
PENDING_CANDIDATE_SEMANTIC_VERSION = 'task-create.v1'
WORKSTREAM_CANDIDATE_SEMANTIC_VERSION = 'workstream-create.v1'
MAX_CANDIDATE_EVIDENCE_REFS = 20
# A suggestion the user does not act on expires and is gone. This is a real
# stored deadline, not a display filter: every read treats a lapsed pending
# Candidate as expired.
#
# Storage is not reclaimed yet. A Firestore TTL policy on `expires_at` would do
# it, but `firebase_index_manifest` can only express `ttl: false` indexing
# exemptions, so a TTL policy cannot be declared through the generated manifest
# today — and enabling auto-deletion on a live collection group is not a change
# to smuggle in through a generated file. Expired Candidates therefore remain
# stored but unreadable until that is addressed separately.
SUGGESTION_TTL = timedelta(days=2)
TASK_PRIORITY_RANK = {
    TaskPriority.low: 0,
    TaskPriority.medium: 1,
    TaskPriority.high: 2,
}


def _max_optional_confidence(*values: Optional[float]) -> Optional[float]:
    return max((value for value in values if value is not None), default=None)


def _strongest_task_priority(*values: Optional[TaskPriority]) -> Optional[TaskPriority]:
    return max(
        (value for value in values if value is not None),
        key=TASK_PRIORITY_RANK.__getitem__,
        default=None,
    )


class CandidateStoreError(RuntimeError):
    pass


class CandidateNotFoundError(CandidateStoreError):
    pass


class CandidateConflictError(CandidateStoreError):
    pass


class CandidateGenerationMismatchError(CandidateStoreError):
    pass


class WorkstreamCandidateResolverUnavailableError(CandidateStoreError):
    pass


@dataclass(frozen=True)
class LegacyPromotionReservation:
    task_id: str
    kind: str


def _stable_contract_id(prefix: str, *parts: object) -> str:
    encoded = '\x1f'.join(str(part) for part in parts).encode('utf-8')
    return f'{prefix}_{hashlib.sha256(encoded).hexdigest()[:32]}'


def candidate_id_for_idempotency(uid: str, account_generation: int, idempotency_key: str) -> str:
    return _stable_contract_id('cand', uid, account_generation, idempotency_key)


def task_id_for_candidate(uid: str, account_generation: int, candidate_id: str) -> str:
    return _stable_contract_id('task', uid, account_generation, candidate_id)


def task_id_for_conversation_item(
    uid: str,
    account_generation: int,
    conversation_id: str,
    semantic_key: str,
    occurrence: int,
) -> str:
    return _stable_contract_id(
        'task',
        uid,
        account_generation,
        'conversation',
        conversation_id,
        semantic_key,
        occurrence,
    )


def _candidate_ref(uid: str, candidate_id: str):
    return db.collection('users').document(uid).collection(CANDIDATES_COLLECTION).document(candidate_id)


def _task_ref(uid: str, task_id: str):
    return db.collection('users').document(uid).collection(ACTION_ITEMS_COLLECTION).document(task_id)


def _integration_outbox_ref(uid: str, candidate_id: str):
    return (
        db.collection('users').document(uid).collection(CANDIDATE_INTEGRATION_OUTBOX_COLLECTION).document(candidate_id)
    )


def _candidate_idempotency_alias_ref(uid: str, key_hash: str):
    return db.collection('users').document(uid).collection(CANDIDATE_IDEMPOTENCY_ALIASES_COLLECTION).document(key_hash)


def _candidate_pending_claim_ref(uid: str, semantic_claim_id: str):
    return (
        db.collection('users').document(uid).collection(CANDIDATE_PENDING_CLAIMS_COLLECTION).document(semantic_claim_id)
    )


def _candidate_resolution_claim_ref(uid: str, candidate_id: str):
    return (
        db.collection('users').document(uid).collection(CANDIDATE_RESOLUTION_CLAIMS_COLLECTION).document(candidate_id)
    )


def _task_control_ref(uid: str):
    return (
        db.collection('users')
        .document(uid)
        .collection(TASK_INTELLIGENCE_CONTROL_COLLECTION)
        .document(TASK_INTELLIGENCE_CONTROL_DOCUMENT)
    )


def _validate_write_control(snapshot: Any, *, uid: str, account_generation: int) -> None:
    control = TaskWorkflowControl()
    if snapshot.exists:
        control = parse_snapshot_strict(TaskWorkflowControl, snapshot)
    if control.account_generation != account_generation:
        raise CandidateGenerationMismatchError('account generation mismatch')


def _snapshot_dict(snapshot: Any) -> dict[str, Any]:
    payload = snapshot.to_dict()
    return cast(dict[str, Any], payload) if isinstance(payload, dict) else {}


def _claim_owner_is_active(claim: dict[str, Any], *, now: datetime) -> bool:
    lease_expires_at = claim.get('lease_expires_at')
    return claim.get('status') == 'active' and isinstance(lease_expires_at, datetime) and lease_expires_at > now


def _claim_blocks_resolution(claim: dict[str, Any], *, now: datetime) -> bool:
    if claim.get('status') != 'active':
        return False
    if claim.get('phase') == 'mutation_started':
        return True
    return _claim_owner_is_active(claim, now=now)


def _canonical_request_value(value: Any) -> Any:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise ValueError('Candidate request datetime must be timezone-aware')
        return value.astimezone(timezone.utc).isoformat()
    if isinstance(value, dict):
        return {key: _canonical_request_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_canonical_request_value(item) for item in value]
    return value


def _proposal_request_hash(uid: str, account_generation: int, proposal: CandidateCreate) -> str:
    payload = proposal.model_dump(mode='python')
    if payload.get('reminder_origin') is None:
        payload.pop('reminder_origin', None)
    for change in (payload.get('task_change'), (payload.get('workstream_proposal') or {}).get('anchor_task')):
        if isinstance(change, dict) and change.get('due') is None:
            change.pop('due', None)
    origin = payload.get('reminder_origin')
    if origin:
        # Processing time is an observation, not retry identity.
        origin.pop('extracted_at', None)
    canonical = _canonical_request_value(payload)
    encoded = json.dumps(canonical, sort_keys=True, separators=(',', ':'))
    return _stable_contract_id('request', uid, account_generation, encoded)


def _semantic_due_value(value: Any) -> str:
    if value is None:
        return ''
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValueError('semantic due date must be timezone-aware')
    return value.astimezone(timezone.utc).isoformat()


def _task_create_semantic_payload(
    task_change: TaskCreatePayload,
    *,
    goal_id: Optional[str],
    workstream_id: Optional[str],
) -> dict[str, str]:
    return {
        'description': action_items_db.normalize_action_item_description(task_change.description),
        'owner': task_change.owner.value,
        'due_at': _semantic_due_value(task_change.due_at),
        'recurrence_rule': task_change.recurrence_rule or '',
        'recurrence_parent_id': task_change.recurrence_parent_id or '',
        'goal_id': goal_id or '',
        'workstream_id': workstream_id or '',
    }


def pending_candidate_semantic_identity(proposal: CandidateCreate) -> Optional[str]:
    """Return an exact, privacy-safe identity for task-create Candidates only.

    Evidence, source, confidence, due-confidence, and priority are deliberately
    annotations rather than task identity. The conservative identity keeps owner,
    exact due instant, recurrence, and canonical links so distinct work cannot be
    over-merged.
    """

    if proposal.subject_kind != CandidateSubjectKind.task or proposal.proposed_action != CandidateAction.create:
        return None
    task_change = proposal.task_change
    if not isinstance(task_change, TaskCreatePayload):
        return None
    semantic_payload = _task_create_semantic_payload(
        task_change,
        goal_id=proposal.goal_id,
        workstream_id=proposal.workstream_id,
    )
    encoded = json.dumps(semantic_payload, sort_keys=True, separators=(',', ':'))
    if proposal.reminder_origin is not None:
        # Equal wording on unrelated days is not the same reminder. An event/alias
        # authority can later supply cross-device identity; never guess one here.
        scope = sorted(ref.id for ref in proposal.evidence_refs if ref.kind.value == 'conversation')
        due = task_change.due
        precision = (
            (due.kind, due.date, due.timezone, due.expression if due.kind == 'unresolved' else None) if due else None
        )
        encoded = json.dumps([semantic_payload, scope, precision], sort_keys=True, separators=(',', ':'))
    return _stable_contract_id('semantic', PENDING_CANDIDATE_SEMANTIC_VERSION, encoded)


def suggested_candidate_semantic_identity(proposal: CandidateCreate) -> Optional[str]:
    """Return the exact user-facing create identity for Suggested deduplication."""

    task_identity = pending_candidate_semantic_identity(proposal)
    if task_identity is not None:
        return task_identity
    if proposal.subject_kind != CandidateSubjectKind.workstream or proposal.proposed_action != CandidateAction.create:
        return None
    workstream = proposal.workstream_proposal
    if workstream is None:
        return None
    semantic_payload = {
        'title': action_items_db.normalize_action_item_description(workstream.title),
        'objective': action_items_db.normalize_action_item_description(workstream.objective),
        'anchor_task': _task_create_semantic_payload(
            workstream.anchor_task,
            goal_id=proposal.goal_id,
            workstream_id=proposal.workstream_id,
        ),
        'goal_id': proposal.goal_id or '',
        'workstream_id': proposal.workstream_id or '',
    }
    encoded = json.dumps(semantic_payload, sort_keys=True, separators=(',', ':'))
    return _stable_contract_id('semantic', WORKSTREAM_CANDIDATE_SEMANTIC_VERSION, encoded)


def _pending_semantic_claim_id(
    uid: str,
    account_generation: int,
    proposal: CandidateCreate,
) -> Optional[str]:
    semantic_identity = pending_candidate_semantic_identity(proposal)
    if semantic_identity is None:
        return None
    return _stable_contract_id(
        'pending',
        uid,
        account_generation,
        semantic_identity,
    )


def _merge_candidate_annotations(existing: CandidateRecord, proposal: CandidateCreate) -> CandidateRecord:
    evidence: list[EvidenceRef] = []
    seen: set[str] = set()
    for evidence_ref in [*existing.evidence_refs, *proposal.evidence_refs]:
        identity = json.dumps(
            evidence_ref.model_dump(mode='json', exclude_none=True),
            sort_keys=True,
            separators=(',', ':'),
        )
        if identity in seen:
            continue
        seen.add(identity)
        evidence.append(evidence_ref)
        if len(evidence) == MAX_CANDIDATE_EVIDENCE_REFS:
            break
    compatibility = existing.compatibility
    if proposal.compatibility is not None:
        current = compatibility or CandidateCompatibilityMetadata()
        compatibility = current.model_copy(
            update={
                field: value
                for field in ('metadata', 'category', 'relevance_score')
                if (value := getattr(proposal.compatibility, field)) is not None
            }
        )
    task_change = existing.task_change
    proposal_task_change = proposal.task_change
    if isinstance(task_change, TaskCreatePayload) and isinstance(proposal_task_change, TaskCreatePayload):
        task_change = task_change.model_copy(
            update={
                'due_confidence': _max_optional_confidence(
                    task_change.due_confidence, proposal_task_change.due_confidence
                ),
                'priority': _strongest_task_priority(task_change.priority, proposal_task_change.priority),
            }
        )
    payload = existing.model_dump(mode='python')
    payload.update(
        {
            'capture_confidence': max(existing.capture_confidence, proposal.capture_confidence),
            'ownership_confidence': max(existing.ownership_confidence, proposal.ownership_confidence),
            'evidence_refs': evidence,
            'compatibility': compatibility,
            'task_change': task_change,
        }
    )
    return CandidateRecord.model_validate(payload)


def _merge_task_provenance(current_task: dict[str, Any], evidence_refs: list[EvidenceRef]) -> list[dict[str, Any]]:
    provenance: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw_ref in list(current_task.get('provenance') or []) + [
        ref.model_dump(mode='json', exclude_none=True, exclude_defaults=True) for ref in evidence_refs
    ]:
        if not isinstance(raw_ref, dict):
            continue
        try:
            normalized_ref = EvidenceRef.model_validate(raw_ref).model_dump(
                mode='json', exclude_none=True, exclude_defaults=True
            )
        except ValueError:
            normalized_ref = raw_ref
        identity = json.dumps(normalized_ref, sort_keys=True, default=str)
        if identity in seen:
            continue
        seen.add(identity)
        provenance.append(normalized_ref)
    return provenance


def _accepted_task_is_active(task: Optional[dict[str, Any]], *, account_generation: int) -> bool:
    if task is None:
        return False
    raw_generation = task.get('account_generation', 0)
    if not isinstance(raw_generation, int) or isinstance(raw_generation, bool):
        return False
    task_generation = raw_generation
    if task_generation not in {0, account_generation}:
        return False
    status = task.get('status')
    if status is None:
        status = TaskStatus.completed.value if task.get('completed') else TaskStatus.active.value
    hidden = action_items_db._is_hidden_action_item(task)  # pyright: ignore[reportPrivateUsage]
    return status == TaskStatus.active.value and not task.get('completed', False) and not hidden


def _accepted_task_matches_semantic_claim(task: dict[str, Any], candidate: CandidateRecord) -> bool:
    if not isinstance(candidate.task_change, TaskCreatePayload):
        return False
    raw_owner = task.get('owner')
    owner = raw_owner.value if isinstance(raw_owner, TaskOwner) else raw_owner
    description = task.get('description')
    if not isinstance(description, str) or not isinstance(owner, str):
        return False
    try:
        current_payload = {
            'description': action_items_db.normalize_action_item_description(description),
            'owner': owner,
            'due_at': _semantic_due_value(task.get('due_at')),
            'recurrence_rule': task.get('recurrence_rule') or '',
            'recurrence_parent_id': task.get('recurrence_parent_id') or '',
            'goal_id': task.get('goal_id') or '',
            'workstream_id': task.get('workstream_id') or '',
        }
        expected_payload = _task_create_semantic_payload(
            candidate.task_change,
            goal_id=candidate.goal_id,
            workstream_id=candidate.workstream_id,
        )
    except (TypeError, ValueError):
        return False
    return current_payload == expected_payload


def _stored_confidence(value: Any) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return 0.0


def _stored_optional_confidence(value: Any) -> Optional[float]:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None


def _stored_task_priority(value: Any) -> Optional[TaskPriority]:
    try:
        return TaskPriority(value)
    except (TypeError, ValueError):
        return None


def _as_utc(value: Any) -> Optional[datetime]:
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _suggestion_window_has_closed(
    *,
    status: str,
    created_at: Optional[datetime],
    expires_at: Optional[datetime],
    now: datetime,
) -> bool:
    if status != CandidateStatus.pending.value:
        return False
    # Candidates written before suggestions had a deadline carry no `expires_at`.
    # Derive one from creation so the pre-existing backlog ages out too, with no
    # backfill.
    deadline = expires_at or (created_at + SUGGESTION_TTL if created_at is not None else None)
    if deadline is None:
        return False
    return deadline <= now


def candidate_has_lapsed(candidate: CandidateRecord, *, now: datetime) -> bool:
    """Whether a pending Candidate's suggestion window has closed.

    Storage reclamation is asynchronous, so a lapsed Candidate can still be
    readable. Every read path must ask this rather than trusting `status`.
    """

    return _suggestion_window_has_closed(
        status=candidate.status.value,
        created_at=candidate.created_at,
        expires_at=candidate.expires_at,
        now=now,
    )


def stored_candidate_has_lapsed(candidate: dict[str, Any], *, now: datetime) -> bool:
    """`candidate_has_lapsed` for a stored document that was never parsed into a record.

    The recommendation reader loads canonical state as raw documents, so it cannot
    ask the record-shaped question. It must still ask the same one: a deadline that
    only one reader enforces is a deadline the other readers repeal.
    """

    stored_status = candidate.get('status')
    status = getattr(stored_status, 'value', stored_status)
    return _suggestion_window_has_closed(
        status=str(status) if status else CandidateStatus.pending.value,
        created_at=_as_utc(candidate.get('created_at')),
        expires_at=_as_utc(candidate.get('expires_at')),
        now=now,
    )


@after_write('candidates')
@invalidate_after_write
def create_candidate(
    uid: str,
    proposal: CandidateCreate,
    *,
    idempotency_key: str,
    account_generation: int,
    now: Optional[datetime] = None,
    source_conversation_id: Optional[str] = None,
) -> CandidateRecord:
    """Create one Candidate per request, coalescing exact pending or still-active accepted task creates.

    Refused with ``ConversationEffectFenced`` once ``source_conversation_id`` was deleted.
    """

    if not idempotency_key.strip():
        raise ValueError('idempotency_key is required')
    if account_generation < 0:
        raise ValueError('account_generation must be nonnegative')
    now_value = now or datetime.now(timezone.utc)
    key_hash = _stable_contract_id('idem', uid, account_generation, idempotency_key)
    request_hash = _proposal_request_hash(uid, account_generation, proposal)
    candidate_id = candidate_id_for_idempotency(uid, account_generation, idempotency_key)
    semantic_claim_id = _pending_semantic_claim_id(uid, account_generation, proposal)
    record = CandidateRecord(
        **proposal.model_dump(mode='python'),
        candidate_id=candidate_id,
        account_generation=account_generation,
        idempotency_key=key_hash,
        created_at=now_value,
        expires_at=now_value + SUGGESTION_TTL,
    )
    ref = _candidate_ref(uid, candidate_id)
    alias_ref = _candidate_idempotency_alias_ref(uid, key_hash)
    semantic_claim_ref = _candidate_pending_claim_ref(uid, semantic_claim_id) if semantic_claim_id is not None else None

    @firestore.transactional
    def apply(write_transaction):
        control_snapshot = _task_control_ref(uid).get(transaction=write_transaction)
        _validate_write_control(control_snapshot, uid=uid, account_generation=account_generation)
        if source_conversation_id is not None:
            require_conversation_not_tombstoned(write_transaction, db, uid, source_conversation_id)

        alias_snapshot = alias_ref.get(transaction=write_transaction)
        if alias_snapshot.exists:
            alias = _snapshot_dict(alias_snapshot)
            if alias.get('account_generation') != account_generation or alias.get('request_hash') != request_hash:
                raise CandidateConflictError('idempotency key was already used for a different proposal')
            aliased_candidate_id = alias.get('candidate_id')
            if not isinstance(aliased_candidate_id, str) or not aliased_candidate_id:
                raise CandidateConflictError('candidate idempotency alias is malformed')
            aliased_snapshot = _candidate_ref(uid, aliased_candidate_id).get(transaction=write_transaction)
            if not aliased_snapshot.exists:
                raise CandidateConflictError('candidate idempotency alias target is missing')
            aliased = parse_snapshot_strict(CandidateRecord, aliased_snapshot)
            if aliased.account_generation != account_generation:
                raise CandidateConflictError('candidate idempotency alias generation mismatch')
            return aliased

        snapshot = ref.get(transaction=write_transaction)
        if snapshot.exists:
            existing = parse_snapshot_strict(CandidateRecord, snapshot)
            if existing.account_generation != account_generation or existing.idempotency_key != key_hash:
                raise CandidateConflictError('candidate idempotency collision')
            existing_proposal = existing.as_proposal()
            if existing_proposal != proposal:
                raise CandidateConflictError('idempotency key was already used for a different proposal')
            write_transaction.set(
                alias_ref,
                {
                    'candidate_id': existing.candidate_id,
                    'request_hash': request_hash,
                    'account_generation': account_generation,
                    'created_at': now_value,
                },
            )
            return existing

        claimed_candidate: Optional[CandidateRecord] = None
        claimed_ref = None
        claimed_task_ref = None
        claimed_task: Optional[dict[str, Any]] = None
        if semantic_claim_ref is not None:
            claim_snapshot = semantic_claim_ref.get(transaction=write_transaction)
            if claim_snapshot.exists:
                claim = _snapshot_dict(claim_snapshot)
                claimed_candidate_id = claim.get('candidate_id')
                if claim.get('account_generation') == account_generation and isinstance(claimed_candidate_id, str):
                    claimed_ref = _candidate_ref(uid, claimed_candidate_id)
                    claimed_snapshot = claimed_ref.get(transaction=write_transaction)
                    # An unreadable row counts as missing, so the same words get a new Candidate.
                    candidate = parse_snapshot_or_none(CandidateRecord, claimed_snapshot)
                    if candidate is not None and candidate.account_generation == account_generation:
                        claimed_candidate = candidate
                        if candidate.status == CandidateStatus.accepted and candidate.result_task_id:
                            claimed_task_ref = _task_ref(uid, candidate.result_task_id)
                            claimed_task_snapshot = claimed_task_ref.get(transaction=write_transaction)
                            if claimed_task_snapshot.exists:
                                claimed_task = _snapshot_dict(claimed_task_snapshot)

        alias_payload = {
            'candidate_id': candidate_id,
            'request_hash': request_hash,
            'account_generation': account_generation,
            'created_at': now_value,
        }
        reusable_active_accept = (
            claimed_candidate is not None
            and claimed_candidate.status == CandidateStatus.accepted
            and claimed_task_ref is not None
            and _accepted_task_is_active(claimed_task, account_generation=account_generation)
            and claimed_task is not None
            and _accepted_task_matches_semantic_claim(claimed_task, claimed_candidate)
        )
        reusable_pending = (
            claimed_candidate is not None
            and claimed_candidate.status == CandidateStatus.pending
            and claimed_candidate.created_at.tzinfo is not None
            # Reuse is bounded by the suggestion's own life, not by a separate
            # window: a lapsed pending Candidate is unreadable, so merging a new
            # capture into it would store a proposal the user can never see.
            and not candidate_has_lapsed(claimed_candidate, now=now_value)
        )
        if (
            proposal.reminder_origin is not None
            and claimed_candidate is not None
            and claimed_candidate.status in {CandidateStatus.accepted, CandidateStatus.rejected}
        ):
            # A replay must not reopen completed/deleted/edited/rejected human work.
            merged = _merge_candidate_annotations(claimed_candidate, proposal)
            # Keep each supporting source revision intact, including after a human
            # completes/edits the task. Creation history and task state stay immutable.
            evidence_patch = [ref.model_dump(mode='python', exclude_none=True) for ref in merged.evidence_refs]
            write_transaction.update(claimed_ref, {'evidence_refs': evidence_patch})
            alias_payload['candidate_id'] = claimed_candidate.candidate_id
            write_transaction.set(alias_ref, alias_payload)
            return claimed_candidate.model_copy(update={'evidence_refs': merged.evidence_refs})
        if (
            claimed_candidate is not None
            and (reusable_pending or reusable_active_accept)
            and claimed_ref is not None
            and semantic_claim_ref is not None
        ):
            merged = _merge_candidate_annotations(claimed_candidate, proposal)
            alias_payload['candidate_id'] = merged.candidate_id
            write_transaction.update(
                claimed_ref,
                {
                    'capture_confidence': merged.capture_confidence,
                    'ownership_confidence': merged.ownership_confidence,
                    'evidence_refs': [
                        evidence_ref.model_dump(mode='python', exclude_none=True)
                        for evidence_ref in merged.evidence_refs
                    ],
                    'compatibility': (
                        merged.compatibility.model_dump(mode='python', exclude_none=True)
                        if merged.compatibility is not None
                        else None
                    ),
                    'task_change': (
                        merged.task_change.model_dump(mode='python', exclude_none=True)
                        if merged.task_change is not None
                        else None
                    ),
                },
            )
            if reusable_active_accept and claimed_task_ref is not None and claimed_task is not None:
                task_annotation_patch: dict[str, Any] = {}
                if isinstance(merged.task_change, TaskCreatePayload):
                    due_confidence = _max_optional_confidence(
                        _stored_optional_confidence(claimed_task.get('due_confidence')),
                        merged.task_change.due_confidence,
                    )
                    if due_confidence is not None:
                        task_annotation_patch['due_confidence'] = due_confidence
                    priority = _strongest_task_priority(
                        _stored_task_priority(claimed_task.get('priority')), merged.task_change.priority
                    )
                    if priority is not None:
                        task_annotation_patch['priority'] = priority.value
                write_transaction.update(
                    claimed_task_ref,
                    {
                        'capture_confidence': max(
                            _stored_confidence(claimed_task.get('capture_confidence')), merged.capture_confidence
                        ),
                        'ownership_confidence': max(
                            _stored_confidence(claimed_task.get('ownership_confidence')), merged.ownership_confidence
                        ),
                        'provenance': _merge_task_provenance(claimed_task, merged.evidence_refs),
                        'updated_at': now_value,
                        **task_annotation_patch,
                    },
                )
            write_transaction.set(alias_ref, alias_payload)
            write_transaction.set(
                semantic_claim_ref,
                {
                    'candidate_id': merged.candidate_id,
                    'account_generation': account_generation,
                    'semantic_version': PENDING_CANDIDATE_SEMANTIC_VERSION,
                    'last_seen_at': now_value,
                },
            )
            return merged

        write_transaction.set(ref, record.model_dump(mode='python', exclude_none=True))
        write_transaction.set(alias_ref, alias_payload)
        if semantic_claim_ref is not None:
            write_transaction.set(
                semantic_claim_ref,
                {
                    'candidate_id': record.candidate_id,
                    'account_generation': account_generation,
                    'semantic_version': PENDING_CANDIDATE_SEMANTIC_VERSION,
                    'last_seen_at': now_value,
                },
            )
        return record

    return run_with_transaction_contention_retry(db.transaction, apply, operation_name='candidate_create')


def get_candidate(uid: str, candidate_id: str, *, budget: Optional[ListReadBudget] = None) -> Optional[CandidateRecord]:
    snapshot = budgeted_document_get(_candidate_ref(uid, candidate_id), budget)
    if not snapshot.exists:
        return None
    return parse_snapshot_or_none(CandidateRecord, snapshot)


def is_staged_compatibility_candidate(candidate: CandidateRecord) -> bool:
    return (
        candidate.subject_kind == CandidateSubjectKind.task
        and candidate.proposed_action == CandidateAction.create
        and (
            candidate.source_surface == 'legacy_staged'
            or any(
                evidence.kind.value == 'external' and evidence.id.startswith('legacy-staged-')
                for evidence in candidate.evidence_refs
            )
        )
    )


@invalidate_after_write
def update_staged_scores(
    uid: str, scores: dict[str, int], *, account_generation: int, firestore_client=None
) -> set[str]:
    """Return recognized public IDs, including immutable terminal Candidates.

    BatchGet has no ordering guarantee. Read control and records in the same
    transaction and consume the stream before issuing any writes.
    """
    client = firestore_client if firestore_client is not None else get_firestore_client()
    user = client.collection('users').document(uid)
    control = user.collection(TASK_INTELLIGENCE_CONTROL_COLLECTION).document(TASK_INTELLIGENCE_CONTROL_DOCUMENT)
    collection = user.collection(CANDIDATES_COLLECTION)
    refs = [control, *(collection.document(key) for key in scores)]

    @firestore.transactional
    def apply(transaction):
        snapshots = {snap.reference.path: snap for snap in client.get_all(refs, transaction=transaction)}
        _validate_write_control(snapshots[control.path], uid=uid, account_generation=account_generation)
        matched = set()
        for ref in refs[1:]:
            candidate = parse_snapshot_or_none(CandidateRecord, snapshots[ref.path])
            if candidate is None or candidate.account_generation != account_generation:
                continue
            if not is_staged_compatibility_candidate(candidate):
                continue
            matched.add(ref.id)
            if candidate.status == CandidateStatus.pending:
                metadata = candidate.compatibility or CandidateCompatibilityMetadata()
                updated = metadata.model_copy(update={'relevance_score': scores[ref.id]})
                transaction.update(ref, {'compatibility': updated.model_dump(mode='python')})
        return matched

    return apply(client.transaction())


@invalidate_after_write
def update_candidate_compatibility_score(
    uid: str,
    candidate_id: str,
    *,
    relevance_score: int,
    account_generation: int,
) -> CandidateRecord:
    """Update the released staged-task score on the canonical Candidate envelope."""
    if not 0 <= relevance_score <= 1000:
        raise ValueError('relevance_score must be between 0 and 1000')
    candidate_ref = _candidate_ref(uid, candidate_id)
    transaction = db.transaction()

    @firestore.transactional
    def apply(write_transaction):
        control_snapshot = _task_control_ref(uid).get(transaction=write_transaction)
        _validate_write_control(control_snapshot, uid=uid, account_generation=account_generation)
        snapshot = candidate_ref.get(transaction=write_transaction)
        if not snapshot.exists:
            raise CandidateNotFoundError(candidate_id)
        candidate = parse_snapshot_strict(CandidateRecord, snapshot)
        if candidate.account_generation != account_generation:
            raise CandidateGenerationMismatchError(candidate_id)
        if candidate.status != CandidateStatus.pending or not is_staged_compatibility_candidate(candidate):
            raise CandidateConflictError('Candidate is not an active staged-task compatibility proposal')
        existing = candidate.compatibility or CandidateCompatibilityMetadata()
        compatibility = existing.model_copy(update={'relevance_score': relevance_score})
        write_transaction.update(candidate_ref, {'compatibility': compatibility.model_dump(mode='python')})
        return candidate.model_copy(update={'compatibility': compatibility})

    return apply(transaction)


def list_candidates(
    uid: str,
    *,
    status: Optional[CandidateStatus] = None,
    account_generation: Optional[int] = None,
    limit: int = 100,
    offset: int = 0,
) -> list[CandidateRecord]:
    query = db.collection('users').document(uid).collection(CANDIDATES_COLLECTION)
    if status is not None:
        query = query.where(filter=FieldFilter('status', '==', status.value))
    if account_generation is not None:
        query = query.where(filter=FieldFilter('account_generation', '==', account_generation))
    query = query.order_by('created_at', direction=firestore.Query.DESCENDING)
    if offset:
        query = query.offset(offset)
    query = query.limit(limit)
    return parse_snapshots(CandidateRecord, query.stream())


def list_candidates_compatibility_page(
    uid: str,
    *,
    account_generation: int,
    limit: int = 500,
    cursor: Any | None = None,
) -> tuple[list[CandidateRecord], int, Any | None]:
    """Return valid records, raw page size, and a snapshot cursor.

    ``parse_snapshots`` deliberately skips malformed rows. Compatibility
    callers need the unparsed count as their pagination authority so one bad
    document cannot make a non-final page look exhausted and hide later data.
    The cursor is the last raw snapshot for the same reason. Using it with
    ``start_after`` keeps exhaustive compatibility scans linear in billed
    document reads; Firestore offsets re-read every skipped prefix.
    """

    collection = db.collection('users').document(uid).collection(CANDIDATES_COLLECTION)
    query = CANDIDATES_COMPATIBILITY_QUERY.build(
        collection,
        {'account_generation': account_generation},
        field_filter_factory=FieldFilter,
    ).order_by(
        'created_at',
        direction=firestore.Query.DESCENDING,
    )
    if cursor is not None:
        query = query.start_after(cursor)
    snapshots = list(query.limit(limit).stream())
    next_cursor = snapshots[-1] if snapshots else None
    return parse_snapshots(CandidateRecord, snapshots), len(snapshots), next_cursor


def _task_create_storage(candidate: CandidateRecord, *, task_id: str, now: datetime) -> dict[str, Any]:
    if not isinstance(candidate.task_change, TaskCreatePayload):
        raise CandidateConflictError('task create Candidate has invalid payload')
    task = candidate.task_change.model_dump(mode='python', exclude_none=True)
    if candidate.task_change.due is not None and candidate.task_change.due.kind != 'instant':
        # Released no-deadline readers distinguish an explicit null from a missing field.
        task['due_at'] = None
    if candidate.reminder_origin is not None:
        task['reminder_origin'] = candidate.reminder_origin.model_dump(mode='python')
        task['conversation_id'] = next(
            (ref.id for ref in candidate.evidence_refs if ref.kind.value == 'conversation'), None
        )
        if candidate.reminder_origin.review_reason == 'owner_unresolved':
            # Acceptance is an explicit user confirmation, never a capture gesture.
            task['owner'] = TaskOwner.user.value
    task.update(
        {
            'id': task_id,
            'task_id': task_id,
            'status': TaskStatus.active.value,
            'completed': False,
            'goal_id': candidate.goal_id,
            'workstream_id': candidate.workstream_id,
            'source': candidate.source_surface,
            'provenance': [ref.model_dump(mode='python') for ref in candidate.evidence_refs],
            'capture_confidence': candidate.capture_confidence,
            'ownership_confidence': candidate.ownership_confidence,
            'candidate_id': candidate.candidate_id,
            'account_generation': candidate.account_generation,
            'idempotency_key': candidate.idempotency_key,
            'sort_order': 0,
            'indent_level': 0,
            'created_at': now,
            'updated_at': now,
        }
    )
    return task


def _task_update_storage(candidate: CandidateRecord, *, current_task: dict[str, Any], now: datetime) -> dict[str, Any]:
    if not isinstance(candidate.task_change, TaskChangePayload):
        raise CandidateConflictError('task mutation Candidate has invalid payload')
    patch = candidate.task_change.model_dump(mode='python', exclude_unset=True)
    if candidate.task_change.due is not None:
        patch['due_at'] = candidate.task_change.due.instant
    elif 'due_at' in patch and 'due' not in patch:
        patch['due'] = None
    if candidate.goal_id is not None:
        patch['goal_id'] = candidate.goal_id
    if candidate.workstream_id is not None:
        patch['workstream_id'] = candidate.workstream_id
    patch['provenance'] = _merge_task_provenance(current_task, candidate.evidence_refs)
    if candidate.proposed_action == CandidateAction.complete:
        patch.update(status=TaskStatus.completed.value, completed=True, completed_at=now)
    elif candidate.proposed_action == CandidateAction.cancel:
        patch.update(status=TaskStatus.cancelled.value, completed=False, completed_at=None)
    elif candidate.proposed_action == CandidateAction.supersede:
        patch.update(status=TaskStatus.superseded.value, completed=False, completed_at=None)
    elif 'status' in patch:
        status = TaskStatus(patch['status'])
        patch['status'] = status.value
        patch['completed'] = status == TaskStatus.completed
        patch['completed_at'] = now if status == TaskStatus.completed else None
    patch['updated_at'] = now
    return patch


@invalidate_after_write
def resolve_task_candidate(
    uid: str,
    candidate_id: str,
    *,
    account_generation: int,
    expected_task_links: Optional[tuple[Optional[str], Optional[str]]] = None,
    now: Optional[datetime] = None,
    summary_item: Optional[SummaryTaskReference] = None,
    review_edits: Optional[dict] = None,
) -> CandidateResolutionReceipt:
    """Atomically accept a task Candidate and create/update exactly one task."""

    candidate_ref = _candidate_ref(uid, candidate_id)

    @track_queue_transaction(firestore.transactional)
    def apply(write_transaction):
        tasks = action_items_db.FirestoreActionItems(uid, firestore_client=db, transaction=write_transaction)
        control_snapshot = _task_control_ref(uid).get(transaction=write_transaction)
        _validate_write_control(control_snapshot, uid=uid, account_generation=account_generation)
        snapshot = candidate_ref.get(transaction=write_transaction)
        if not snapshot.exists:
            raise CandidateNotFoundError(candidate_id)
        candidate = parse_snapshot_strict(CandidateRecord, snapshot)
        if candidate.account_generation != account_generation:
            raise CandidateGenerationMismatchError(candidate_id)
        summary_row = None
        if summary_item is not None:
            if (
                candidate.subject_kind != CandidateSubjectKind.task
                or candidate.proposed_action != CandidateAction.create
            ):
                raise CandidateConflictError('Summary promotion requires a task-create Candidate')
            try:
                summary_row = read_summary_task_row(uid, summary_item, transaction=write_transaction)
            except SummaryTaskNotFoundError as exc:
                raise CandidateNotFoundError('Summary action item not found') from exc
            except SummaryTaskConflictError as exc:
                raise CandidateConflictError(str(exc)) from exc
            if pending_candidate_semantic_identity(summary_row.proposal()) != pending_candidate_semantic_identity(
                candidate.as_proposal()
            ):
                raise CandidateConflictError('Summary action item changed; refresh the conversation')
            expected_task_id = candidate.result_task_id or task_id_for_candidate(uid, account_generation, candidate_id)
            if summary_row.item.target_task_id not in {None, expected_task_id}:
                raise CandidateConflictError('Summary action item is linked to another task')
        if candidate.status == CandidateStatus.accepted:
            if summary_row is not None:
                task_snapshot = tasks.read_snapshot(cast(str, candidate.result_task_id))
                if not task_snapshot.exists:
                    raise CandidateNotFoundError('Linked task not found')
                existing_task = _snapshot_dict(task_snapshot)
                if existing_task.get('account_generation', 0) not in {0, account_generation}:
                    raise CandidateGenerationMismatchError('task account generation mismatch')
                if not existing_task.get('conversation_id'):
                    tasks.stage_write(
                        'update',
                        cast(str, candidate.result_task_id),
                        {
                            'conversation_id': summary_row.conversation_id,
                            'updated_at': now or datetime.now(timezone.utc),
                        },
                    )
                if summary_row.item.target_task_id is None:
                    write_transaction.update(
                        summary_row.reference, summary_row.linked_patch(cast(str, candidate.result_task_id))
                    )
            return CandidateResolutionReceipt(
                candidate_id=candidate_id,
                status=CandidateStatus.accepted,
                receipt_id=_stable_contract_id('receipt', candidate_id, account_generation, 'accepted'),
                task_id=candidate.result_task_id,
                workstream_id=candidate.result_workstream_id,
                newly_resolved=False,
                resolved_at=cast(datetime, candidate.resolved_at),
            )
        if candidate.status != CandidateStatus.pending:
            raise CandidateConflictError(f'Candidate already {candidate.status.value}')
        resolved_at = now or datetime.now(timezone.utc)
        if candidate_has_lapsed(candidate, now=resolved_at):
            raise CandidateConflictError('Candidate suggestion has expired')
        claim_snapshot = _candidate_resolution_claim_ref(uid, candidate_id).get(transaction=write_transaction)
        if claim_snapshot.exists and _claim_blocks_resolution(_snapshot_dict(claim_snapshot), now=resolved_at):
            raise CandidateConflictError('Candidate resolution is already claimed')
        if candidate.subject_kind == CandidateSubjectKind.workstream:
            raise WorkstreamCandidateResolverUnavailableError('Ticket 04 workstream resolver is not registered')

        if review_edits is not None:
            from utils.review_candidate_edits import edited_candidate

            candidate = edited_candidate(candidate, review_edits)

        if candidate.proposed_action == CandidateAction.create:
            task_id = task_id_for_candidate(uid, account_generation, candidate_id)
            task_ref = _task_ref(uid, task_id)
            task_snapshot = tasks.read_snapshot(task_ref.id)
            task_data = _task_create_storage(candidate, task_id=task_id, now=resolved_at)
            if summary_row is not None:
                task_data['conversation_id'] = summary_row.conversation_id
            try:
                action_items_db.validate_task_relationship_in_transaction(
                    uid,
                    goal_id=candidate.goal_id,
                    workstream_id=candidate.workstream_id,
                    transaction=write_transaction,
                    firestore_client=db,
                    account_generation=account_generation,
                )
            except action_items_db.TaskRelationshipConflictError as exc:
                raise CandidateConflictError(str(exc)) from exc
            if task_snapshot.exists:
                existing_task = _snapshot_dict(task_snapshot)
                if existing_task.get('candidate_id') != candidate_id:
                    raise CandidateConflictError('deterministic task id collision')
            else:
                tasks.stage_write('set', task_ref.id, task_data)
        else:
            task_id = cast(str, candidate.task_id)
            task_ref = _task_ref(uid, task_id)
            task_snapshot = tasks.read_snapshot(task_ref.id)
            if not task_snapshot.exists:
                raise CandidateNotFoundError(f'task:{task_id}')
            current_task = _snapshot_dict(task_snapshot)
            current_task_generation = int(current_task.get('account_generation', 0))
            if current_task_generation not in {0, account_generation}:
                raise CandidateGenerationMismatchError('task account generation mismatch')
            if action_items_db._is_hidden_action_item(current_task):  # pyright: ignore[reportPrivateUsage]
                raise CandidateNotFoundError(f'task:{task_id}')
            if current_task.get('is_locked', False):
                raise CandidateConflictError('Action item is locked')
            if expected_task_links is not None:
                current_links = (current_task.get('goal_id'), current_task.get('workstream_id'))
                if current_links != expected_task_links:
                    raise CandidateConflictError('task links changed while resolving Candidate')
            task_patch = _task_update_storage(candidate, current_task=current_task, now=resolved_at)
            task_patch['account_generation'] = account_generation
            final_goal_id = task_patch.get('goal_id', current_task.get('goal_id'))
            final_workstream_id = task_patch.get('workstream_id', current_task.get('workstream_id'))
            try:
                action_items_db.validate_task_relationship_in_transaction(
                    uid,
                    goal_id=cast(Optional[str], final_goal_id),
                    workstream_id=cast(Optional[str], final_workstream_id),
                    transaction=write_transaction,
                    firestore_client=db,
                    allow_ended_goal=(final_goal_id, final_workstream_id)
                    == (current_task.get('goal_id'), current_task.get('workstream_id')),
                    account_generation=account_generation,
                )
            except action_items_db.TaskRelationshipConflictError as exc:
                raise CandidateConflictError(str(exc)) from exc
            tasks.stage_write('update', task_ref.id, task_patch)

        if summary_row is not None:
            write_transaction.update(summary_row.reference, summary_row.linked_patch(task_id))

        creation_receipt = None
        if candidate.proposed_action == CandidateAction.create and candidate.reminder_origin is not None:
            creation_receipt = {
                'receipt_id': _stable_contract_id('task-create', task_id, account_generation),
                'task_id': task_id,
                'revision': 1,
                'operation': 'create',
                'after_status': 'active',
                'source_channel': 'conversation',
                'actor_kind': 'authenticated_owner',
                'actor_id': uid,
                'event_at': resolved_at,
                'evidence_refs': [ref.model_dump(mode='python', exclude_none=True) for ref in candidate.evidence_refs],
                'idempotency_key': candidate.idempotency_key,
                'history_coverage': 'reminder_creation_only',
            }
            tasks.stage_write('update', task_ref.id, {'creation_receipt': creation_receipt})
        candidate_patch: dict[str, Any] = {
            'status': CandidateStatus.accepted.value,
            'resolution_reason': 'accepted',
            'result_task_id': task_id,
            'resolved_at': resolved_at,
            'expires_at': None,
        }
        if creation_receipt is not None:
            candidate_patch['creation_receipt'] = creation_receipt
        write_transaction.update(candidate_ref, candidate_patch)
        if candidate.proposed_action == CandidateAction.create:
            stage_queue_rows(write_transaction, 'candidate_integration_outbox', 'in')
            write_transaction.set(
                _integration_outbox_ref(uid, candidate_id),
                {
                    'outbox_id': candidate_id,
                    'candidate_id': candidate_id,
                    'task_id': task_id,
                    'account_generation': account_generation,
                    'status': 'pending',
                    **(
                        {'policy_revision': candidate.reminder_origin.policy_revision}
                        if candidate.reminder_origin
                        else {}
                    ),
                    'attempt_count': 0,
                    'created_at': resolved_at,
                    'updated_at': resolved_at,
                },
            )
        return CandidateResolutionReceipt(
            candidate_id=candidate_id,
            status=CandidateStatus.accepted,
            receipt_id=_stable_contract_id('receipt', candidate_id, account_generation, 'accepted'),
            task_id=task_id,
            newly_resolved=True,
            resolved_at=resolved_at,
        )

    with fenced_action_item_commit(uid):
        receipt = run_with_transaction_contention_retry(db.transaction, apply, operation_name='candidate_accept')
    # Accepting creates or updates the task directly (not through database.action_items),
    # so invalidate the cached GET /v1/action-items pages here too.
    bump_action_items_list_version(uid)
    return receipt


@invalidate_after_write
def resolve_candidate_without_mutation(
    uid: str,
    candidate_id: str,
    *,
    status: CandidateStatus,
    reason: Optional[str],
    account_generation: int,
    now: Optional[datetime] = None,
) -> CandidateResolutionReceipt:
    if status not in {CandidateStatus.rejected, CandidateStatus.expired}:
        raise ValueError('status must be rejected or expired')
    candidate_ref = _candidate_ref(uid, candidate_id)
    resolved_at = now or datetime.now(timezone.utc)
    transaction = db.transaction()

    @firestore.transactional
    def apply(write_transaction):
        control_snapshot = _task_control_ref(uid).get(transaction=write_transaction)
        _validate_write_control(control_snapshot, uid=uid, account_generation=account_generation)
        snapshot = candidate_ref.get(transaction=write_transaction)
        if not snapshot.exists:
            raise CandidateNotFoundError(candidate_id)
        candidate = parse_snapshot_strict(CandidateRecord, snapshot)
        if candidate.account_generation != account_generation:
            raise CandidateGenerationMismatchError(candidate_id)
        if candidate.status == status:
            return CandidateResolutionReceipt(
                candidate_id=candidate_id,
                status=status,
                receipt_id=_stable_contract_id('receipt', candidate_id, account_generation, status.value),
                newly_resolved=False,
                resolved_at=cast(datetime, candidate.resolved_at),
            )
        if candidate.status != CandidateStatus.pending:
            raise CandidateConflictError(f'Candidate already {candidate.status.value}')
        claim_snapshot = _candidate_resolution_claim_ref(uid, candidate_id).get(transaction=write_transaction)
        if claim_snapshot.exists and _claim_blocks_resolution(_snapshot_dict(claim_snapshot), now=resolved_at):
            raise CandidateConflictError('Candidate resolution is already claimed')
        write_transaction.update(
            candidate_ref,
            {
                'status': status.value,
                'resolution_reason': reason or status.value,
                'resolved_at': resolved_at,
                'expires_at': None,
            },
        )
        return CandidateResolutionReceipt(
            candidate_id=candidate_id,
            status=status,
            receipt_id=_stable_contract_id('receipt', candidate_id, account_generation, status.value),
            newly_resolved=True,
            resolved_at=resolved_at,
        )

    return apply(transaction)


@invalidate_after_write
def reconcile_migrated_candidate(
    uid: str,
    candidate_id: str,
    *,
    status: CandidateStatus,
    account_generation: int,
    result_task_id: Optional[str] = None,
    reason: Optional[str] = None,
    resolved_at: Optional[datetime] = None,
    claim_token: Optional[str] = None,
) -> CandidateRecord:
    """Import legacy terminal history without replaying task mutations or side effects."""

    if status == CandidateStatus.pending:
        raise ValueError('migration reconciliation requires terminal status')
    if status == CandidateStatus.accepted and not result_task_id:
        raise ValueError('accepted migration requires result_task_id')
    candidate_ref = _candidate_ref(uid, candidate_id)
    resolution_time = resolved_at or datetime.now(timezone.utc)
    transaction = db.transaction()

    @firestore.transactional
    def apply(write_transaction):
        control_snapshot = _task_control_ref(uid).get(transaction=write_transaction)
        _validate_write_control(control_snapshot, uid=uid, account_generation=account_generation)
        snapshot = candidate_ref.get(transaction=write_transaction)
        if not snapshot.exists:
            raise CandidateNotFoundError(candidate_id)
        candidate = parse_snapshot_strict(CandidateRecord, snapshot)
        if candidate.account_generation != account_generation:
            raise CandidateGenerationMismatchError(candidate_id)
        if candidate.status == status:
            return candidate
        if candidate.status != CandidateStatus.pending:
            raise CandidateConflictError(f'Candidate already {candidate.status.value}')
        claim_ref = _candidate_resolution_claim_ref(uid, candidate_id)
        claim_snapshot = claim_ref.get(transaction=write_transaction)
        active_claim = _snapshot_dict(claim_snapshot) if claim_snapshot.exists else {}
        if _claim_blocks_resolution(active_claim, now=resolution_time):
            if claim_token is None or active_claim.get('claim_token') != claim_token:
                raise CandidateConflictError('Candidate resolution is claimed by another operation')
            if not _claim_owner_is_active(active_claim, now=resolution_time):
                raise CandidateConflictError('Candidate resolution claim lease expired')
            if active_claim.get('phase') != 'mutation_started':
                raise CandidateConflictError('Candidate legacy mutation has not started')
            if status != CandidateStatus.accepted or active_claim.get('result_task_id') != result_task_id:
                raise CandidateConflictError('Candidate resolution does not match the claimed legacy mutation')
        elif claim_token is not None:
            raise CandidateConflictError('Candidate resolution claim is missing')
        patch = {
            'status': status.value,
            'resolution_reason': reason or f'legacy_{status.value}',
            'resolved_at': resolution_time,
            'expires_at': None,
        }
        if result_task_id:
            patch['result_task_id'] = result_task_id
        write_transaction.update(candidate_ref, patch)
        if claim_token is not None:
            write_transaction.update(
                claim_ref,
                {
                    'status': 'consumed',
                    'consumed_at': resolution_time,
                    'updated_at': resolution_time,
                },
            )
        return CandidateRecord.from_storage({**candidate.model_dump(mode='python'), **patch})

    return apply(transaction)


def claim_candidate_for_legacy_promotion(
    uid: str,
    candidate_id: str,
    *,
    account_generation: int,
    now: Optional[datetime] = None,
    lease_seconds: int = 60,
    resume_active_claim: bool = False,
) -> str:
    """Fence a pending Candidate before its legacy staged projection mutates task state."""

    candidate_ref = _candidate_ref(uid, candidate_id)
    claim_ref = _candidate_resolution_claim_ref(uid, candidate_id)
    claim_time = now or datetime.now(timezone.utc)
    claim_token = uuid4().hex
    lease_expires_at = claim_time + timedelta(seconds=lease_seconds)
    transaction = db.transaction()

    @firestore.transactional
    def apply(write_transaction):
        control_snapshot = _task_control_ref(uid).get(transaction=write_transaction)
        _validate_write_control(control_snapshot, uid=uid, account_generation=account_generation)
        candidate_snapshot = candidate_ref.get(transaction=write_transaction)
        if not candidate_snapshot.exists:
            raise CandidateNotFoundError(candidate_id)
        candidate = parse_snapshot_strict(CandidateRecord, candidate_snapshot)
        if candidate.account_generation != account_generation:
            raise CandidateGenerationMismatchError(candidate_id)
        if candidate.status != CandidateStatus.pending:
            raise CandidateConflictError(f'Candidate already {candidate.status.value}')
        claim_snapshot = claim_ref.get(transaction=write_transaction)
        if claim_snapshot.exists:
            claim = _snapshot_dict(claim_snapshot)
            if _claim_owner_is_active(claim, now=claim_time):
                if resume_active_claim and isinstance(claim.get('claim_token'), str):
                    return cast(str, claim['claim_token'])
                raise CandidateConflictError('Candidate has an active resolution claim')
            if claim.get('status') == 'active' and claim.get('phase') == 'mutation_started':
                result_task_id = claim.get('result_task_id')
                if not isinstance(result_task_id, str) or not result_task_id:
                    raise CandidateConflictError('Candidate mutation claim has no reserved task')
                write_transaction.update(
                    claim_ref,
                    {
                        'claim_token': claim_token,
                        'lease_expires_at': lease_expires_at,
                        'reclaimed_at': claim_time,
                        'updated_at': claim_time,
                    },
                )
                return claim_token
        write_transaction.set(
            claim_ref,
            {
                'candidate_id': candidate_id,
                'claim_kind': 'legacy_promotion',
                'claim_token': claim_token,
                'account_generation': account_generation,
                'status': 'active',
                'phase': 'pre_mutation',
                'lease_expires_at': lease_expires_at,
                'created_at': claim_time,
                'updated_at': claim_time,
            },
        )
        return claim_token

    return apply(transaction)


def begin_candidate_legacy_promotion(
    uid: str,
    candidate_id: str,
    *,
    account_generation: int,
    claim_token: str,
    result_task_id: str,
    preferred_existing_task_id: Optional[str] = None,
    legacy_mutation_already_committed: bool = False,
    now: Optional[datetime] = None,
    lease_seconds: int = 60,
) -> LegacyPromotionReservation:
    """Persist the non-expiring resolution fence immediately before a legacy task write."""

    if not result_task_id:
        raise ValueError('result_task_id is required')
    candidate_ref = _candidate_ref(uid, candidate_id)
    claim_ref = _candidate_resolution_claim_ref(uid, candidate_id)
    mutation_time = now or datetime.now(timezone.utc)
    lease_expires_at = mutation_time + timedelta(seconds=lease_seconds)
    transaction = db.transaction()

    @firestore.transactional
    def apply(write_transaction):
        control_snapshot = _task_control_ref(uid).get(transaction=write_transaction)
        _validate_write_control(control_snapshot, uid=uid, account_generation=account_generation)
        candidate_snapshot = candidate_ref.get(transaction=write_transaction)
        if not candidate_snapshot.exists:
            raise CandidateNotFoundError(candidate_id)
        candidate = parse_snapshot_strict(CandidateRecord, candidate_snapshot)
        if candidate.account_generation != account_generation:
            raise CandidateGenerationMismatchError(candidate_id)
        if candidate.status != CandidateStatus.pending:
            raise CandidateConflictError(f'Candidate already {candidate.status.value}')

        claim_snapshot = claim_ref.get(transaction=write_transaction)
        if not claim_snapshot.exists:
            raise CandidateConflictError('Candidate resolution claim is missing')
        claim = _snapshot_dict(claim_snapshot)
        if claim.get('status') != 'active' or claim.get('claim_token') != claim_token:
            raise CandidateConflictError('Candidate resolution is claimed by another operation')
        if not _claim_owner_is_active(claim, now=mutation_time):
            raise CandidateConflictError('Candidate resolution claim lease expired')
        if claim.get('phase') == 'mutation_started':
            reserved_task_id = claim.get('result_task_id')
            if not isinstance(reserved_task_id, str) or not reserved_task_id:
                raise CandidateConflictError('Candidate mutation claim has no reserved task')
            reservation_kind = claim.get('reservation_kind')
            if reservation_kind not in {'create', 'existing', 'committed'}:
                raise CandidateConflictError('Candidate mutation claim has no reservation kind')
            return LegacyPromotionReservation(task_id=reserved_task_id, kind=cast(str, reservation_kind))
        if claim.get('phase', 'pre_mutation') != 'pre_mutation':
            raise CandidateConflictError('Candidate resolution claim has an invalid phase')

        reserved_task_id = result_task_id
        reservation_kind = 'committed' if legacy_mutation_already_committed else 'create'
        if preferred_existing_task_id is not None and not legacy_mutation_already_committed:
            preferred_snapshot = _task_ref(uid, preferred_existing_task_id).get(transaction=write_transaction)
            preferred_task = _snapshot_dict(preferred_snapshot) if preferred_snapshot.exists else {}
            preferred_is_active = (
                preferred_snapshot.exists
                and preferred_task.get('completed') is False
                and not preferred_task.get('deleted', False)
                and preferred_task.get('status', TaskStatus.active.value) == TaskStatus.active.value
            )
            if preferred_is_active:
                reserved_task_id = preferred_existing_task_id
                reservation_kind = 'existing'

        write_transaction.update(
            claim_ref,
            {
                'phase': 'mutation_started',
                'result_task_id': reserved_task_id,
                'reservation_kind': reservation_kind,
                'mutation_started_at': mutation_time,
                'lease_expires_at': lease_expires_at,
                'updated_at': mutation_time,
            },
        )
        return LegacyPromotionReservation(task_id=reserved_task_id, kind=reservation_kind)

    return apply(transaction)


__all__ = [
    'CandidateConflictError',
    'CandidateGenerationMismatchError',
    'CandidateNotFoundError',
    'CandidateStoreError',
    'LegacyPromotionReservation',
    'WorkstreamCandidateResolverUnavailableError',
    'candidate_id_for_idempotency',
    'begin_candidate_legacy_promotion',
    'claim_candidate_for_legacy_promotion',
    'create_candidate',
    'get_candidate',
    'update_candidate_compatibility_score',
    'list_candidates',
    'pending_candidate_semantic_identity',
    'reconcile_migrated_candidate',
    'candidate_has_lapsed',
    'stored_candidate_has_lapsed',
    'resolve_candidate_without_mutation',
    'resolve_task_candidate',
    'task_id_for_candidate',
]
