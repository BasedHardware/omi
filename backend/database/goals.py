"""Canonical goal persistence with explicit focus and relationship lifecycle."""

from __future__ import annotations

import hashlib
import json
import logging
from database.ports.goals import (
    GoalStoreError,
    GoalNotFoundError,
    GoalConflictError,
    GoalValidationError,
    GoalEntity,
    GoalCreate,
    GoalUpdate,
    GoalProgressEventEntity,
)
from contextlib import nullcontext
from copy import deepcopy
from database.action_item_fence import fenced_action_item_commit
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, cast, overload
from uuid import uuid4
from zoneinfo import ZoneInfo

from google.cloud import firestore

from google.cloud.firestore_v1 import FieldFilter
from pydantic import ValidationError

from database import _client
from database.action_items_cache import bump_action_items_list_version
from database.conversation_effect_fence import ConversationEffectSource, require_active_account
from database.account_deletion_policy import account_deletion_blocks_access, normalize_account_deletion_status
from database.read_boundary import parse_payload_strict, parse_snapshot_strict, parse_snapshots
from models.goal import (
    GoalMetric,
    GoalProgressEvent,
    GoalProgressEventCreate,
    GoalProgressEventKind,
    GoalRelationshipDisposition,
    GoalSource,
    GoalStatus,
    GoalType,
)
from models.task_intelligence import TaskWorkflowControl
from models.memory_apply import MemoryControlState

logger = logging.getLogger(__name__)

goals_collection = 'goals'
goal_history_collection = 'goal_history'
goal_events_collection = 'events'


def _history_date_str(uid: str, now: datetime, *, firestore_client: Any = None) -> str:
    """The goal-history document id: the user's own calendar day, not UTC's.

    ``goal_history`` is keyed one document per day (``write_transaction.set``/
    ``.set(merge=True)`` on ``document(<date>)``), so bucketing by UTC date splits
    or merges a user's day at the wrong boundary for anyone not on UTC — the same
    class of bug already fixed for the proactive-notification cap, which resolves
    the zone via ``database.notifications.resolve_user_timezone``.

    Reads ``time_zone`` directly through ``_get_db(firestore_client)`` (the same
    seam every other read in this module goes through) rather than calling into
    ``database.notifications``: that function has no ``firestore_client`` seam of
    its own, so it always hit the real client — invisible in this module's own
    tests, which inject a fake client, but it broke a *different* module's tests
    that exercise ``goals.py`` through ``firestore_client=fake_db`` and don't know
    to fake out `database.notifications` too. Any failure (missing field, bad
    zone, a transient read error) falls back to UTC rather than raising, matching
    the fail-soft posture the rest of this codebase uses for non-critical reads.
    """
    try:
        snapshot = _get_db(firestore_client).collection(users_collection).document(uid).get()
        payload = snapshot.to_dict() if getattr(snapshot, 'exists', False) else None
        tz = payload.get('time_zone') if isinstance(payload, dict) else None
        if not tz:
            return now.strftime('%Y-%m-%d')
        return now.astimezone(ZoneInfo(str(tz))).strftime('%Y-%m-%d')
    except Exception:
        return now.strftime('%Y-%m-%d')


users_collection = 'users'
DEFAULT_FOCUS_CAP = 5
TASK_INTELLIGENCE_CONTROL_COLLECTION = 'task_intelligence_control'
TASK_INTELLIGENCE_CONTROL_DOCUMENT = 'state'
MUTATION_RECEIPTS_COLLECTION = 'workflow_mutation_receipts'
# Legacy test/call-site compatibility only; new persistence paths use _get_db().
db = _client.db


def _get_db(firestore_client: Any = None) -> Any:
    if firestore_client is not None:
        return firestore_client
    getter = getattr(_client, 'get_firestore_client', None)
    return getter() if getter is not None else _client.db


def _goal_ref(uid: str, goal_id: str, *, firestore_client: Any = None):
    return (
        _get_db(firestore_client)
        .collection(users_collection)
        .document(uid)
        .collection(goals_collection)
        .document(goal_id)
    )


def goal_document_ref(uid: str, goal_id: str, *, firestore_client: Any = None):
    """Shared transaction seam for workflow relationship validation."""

    return _goal_ref(uid, goal_id, firestore_client=firestore_client)


def _goal_control_ref(uid: str, *, firestore_client: Any):
    return (
        _get_db(firestore_client)
        .collection(users_collection)
        .document(uid)
        .collection(TASK_INTELLIGENCE_CONTROL_COLLECTION)
        .document(TASK_INTELLIGENCE_CONTROL_DOCUMENT)
    )


def _validate_write_control(snapshot: Any, *, uid: str, account_generation: int) -> None:
    """Validate only the persisted generation fence for a task mutation."""

    control = TaskWorkflowControl()
    if snapshot.exists:
        control = parse_snapshot_strict(TaskWorkflowControl, snapshot)
    if control.account_generation != account_generation:
        raise GoalConflictError('account generation mismatch')


def validate_first_open_authority(
    write_transaction: Any,
    *,
    uid: str,
    account_generation: int,
    source_generation: int,
    firestore_client: Any,
) -> None:
    """Fence internal goal mutation against deletion and account recreation."""
    client = _get_db(firestore_client)
    user_ref = client.collection(users_collection).document(uid)
    user_snapshot = user_ref.get(transaction=write_transaction)
    deletion_snapshot = client.collection('account_deletions').document(uid).get(transaction=write_transaction)
    control_snapshot = user_ref.collection('memory_state').document('apply_control').get(transaction=write_transaction)
    deletion_payload = deletion_snapshot.to_dict() if deletion_snapshot.exists else None
    status = normalize_account_deletion_status(
        marker_exists=deletion_snapshot.exists,
        raw_status=deletion_payload.get('wipe_status') if isinstance(deletion_payload, dict) else None,
    )
    if not user_snapshot.exists or account_deletion_blocks_access(status) or not control_snapshot.exists:
        raise GoalConflictError('first-open account authority unavailable')
    try:
        control = parse_snapshot_strict(MemoryControlState, control_snapshot)
    except Exception as exc:
        raise GoalConflictError('first-open account authority malformed') from exc
    if (
        control.uid != uid
        or control.account_generation != account_generation
        or control.source_generation != source_generation
    ):
        raise GoalConflictError('first-open account/source generation mismatch')


def _goal_mutation_receipt_ref(
    uid: str,
    *,
    operation: str,
    idempotency_key: str,
    account_generation: int,
    firestore_client: Any,
):
    raw = f'{uid}\x1f{account_generation}\x1f{operation}\x1f{idempotency_key}'.encode('utf-8')
    receipt_id = f'mutation_{hashlib.sha256(raw).hexdigest()[:32]}'
    return (
        _get_db(firestore_client)
        .collection(users_collection)
        .document(uid)
        .collection(MUTATION_RECEIPTS_COLLECTION)
        .document(receipt_id)
    )


def _begin_goal_mutation(
    write_transaction: Any,
    *,
    uid: str,
    operation: str,
    idempotency_key: str,
    account_generation: int,
    request_payload: dict[str, Any],
    firestore_client: Any,
) -> tuple[Any, Optional[dict[str, Any]], str]:
    control_snapshot = _goal_control_ref(uid, firestore_client=firestore_client).get(transaction=write_transaction)
    _validate_write_control(control_snapshot, uid=uid, account_generation=account_generation)
    receipt_ref = _goal_mutation_receipt_ref(
        uid,
        operation=operation,
        idempotency_key=idempotency_key,
        account_generation=account_generation,
        firestore_client=firestore_client,
    )
    request_hash = hashlib.sha256(
        json.dumps(request_payload, sort_keys=True, separators=(',', ':'), default=str).encode('utf-8')
    ).hexdigest()
    snapshot = receipt_ref.get(transaction=write_transaction)
    if not snapshot.exists:
        return receipt_ref, None, request_hash
    receipt = _snapshot_dict(snapshot)
    if receipt.get('request_hash') != request_hash:
        raise GoalConflictError('idempotency key was reused with different content')
    result = receipt.get('result')
    if not isinstance(result, dict):
        raise GoalConflictError('idempotent goal mutation receipt is incomplete')
    return receipt_ref, cast(dict[str, Any], result), request_hash


def _finish_goal_mutation(
    write_transaction: Any,
    receipt_ref: Any,
    *,
    request_hash: str,
    result: dict[str, Any],
    now: datetime,
) -> None:
    write_transaction.create(
        receipt_ref,
        {'request_hash': request_hash, 'result': result, 'created_at': now},
    )


def _goal_dict(doc: Any) -> Dict[str, Any]:
    raw: object = doc.to_dict()
    data: Dict[str, Any] = cast(Dict[str, Any], raw) if isinstance(raw, dict) else {}
    if not data.get('id'):
        data['id'] = doc.id
    data.setdefault('goal_id', doc.id)
    return data


def _snapshot_dict(doc: Any) -> Dict[str, Any]:
    raw: object = doc.to_dict()
    return cast(Dict[str, Any], raw) if isinstance(raw, dict) else {}


def _coerce_created_at(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return datetime.min.replace(tzinfo=timezone.utc)


def _goal_created_at_sort_key(goal: Dict[str, Any]) -> datetime:
    return _coerce_created_at(goal.get('created_at'))


def _safe_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _safe_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _metric_from_storage(data: dict[str, Any]) -> Optional[GoalMetric]:
    metric = data.get('metric')
    if isinstance(metric, dict):
        try:
            return GoalMetric.model_validate(metric)
        except ValidationError:
            return None
    if data.get('target_value') is None and data.get('goal_type') is None:
        return None
    # A drifted legacy row can carry a null/non-numeric current/target/min/max, a bad goal_type, or an
    # inconsistent min/max pair. Coerce each field defensively (the sibling min/max already None-guard) and
    # guard goal_type by set membership like status/source below; the ValidationError backstop degrades a
    # still-inconsistent metric to absent instead of 500ing every goal read.
    goal_type = data.get('goal_type', GoalType.scale.value)
    if goal_type not in {member.value for member in GoalType}:
        goal_type = GoalType.scale.value
    try:
        return GoalMetric(
            type=GoalType(goal_type),
            current=_safe_float(data.get('current_value'), 0.0),
            target=_safe_float(data.get('target_value'), 0.0),
            min=_safe_float(data.get('min_value'), 0.0) if data.get('min_value') is not None else None,
            max=_safe_float(data.get('max_value'), 10.0) if data.get('max_value') is not None else None,
            unit=data.get('unit'),
        )
    except ValidationError:
        return None


def _metric_aliases(metric: Optional[GoalMetric]) -> dict[str, Any]:
    """Released numeric aliases for metric-backed goals only.

    Qualitative goals omit tracker aliases so clients rely on ``metric=null``
    and canonical text fields instead of a fake 0-10 scale projection.
    """
    if metric is None:
        return {}
    return {
        'goal_type': metric.type.value,
        'current_value': metric.current,
        'target_value': metric.target,
        'min_value': metric.min if metric.min is not None else 0.0,
        'max_value': metric.max if metric.max is not None else max(metric.target, 10.0),
        'unit': metric.unit,
    }


def ensure_released_goal_aliases(goal: dict[str, Any]) -> dict[str, Any]:
    """Fill non-null released-client aliases for API responses without rewriting storage.

    Qualitative goals still expose inert numeric placeholders so older clients that
    require non-null ``goal_type`` / bounds keep decoding. New clients should prefer
    ``metric is None`` plus canonical text fields.
    """
    projected = dict(goal)
    metric = _metric_from_storage(projected)
    if metric is not None:
        projected.update(_metric_aliases(metric))
        return projected
    projected.setdefault('goal_type', 'scale')
    projected.setdefault('target_value', 0.0)
    projected.setdefault('current_value', 0.0)
    projected.setdefault('min_value', 0.0)
    projected.setdefault('max_value', 10.0)
    projected.setdefault('unit', None)
    return projected


def normalize_goal_storage(data: dict[str, Any], *, goal_id: Optional[str] = None) -> dict[str, Any]:
    """Project legacy rows into the canonical goal shape without changing authority."""

    normalized = dict(data)
    resolved_id = str(goal_id or normalized.get('goal_id') or normalized.get('id') or '')
    status_value = normalized.get('status')
    if status_value not in {status.value for status in GoalStatus}:
        status_value = GoalStatus.background.value if normalized.get('is_active', True) else GoalStatus.abandoned.value
    metric = _metric_from_storage(normalized)
    success_criteria = normalized.get('success_criteria')
    if success_criteria is None:
        success_criteria = []
    elif not isinstance(success_criteria, list):
        raise ValueError('success_criteria must be a list')
    normalized.update(
        {
            'id': resolved_id,
            'goal_id': resolved_id,
            'title': str(normalized.get('title') or ''),
            'desired_outcome': str(normalized.get('desired_outcome') or normalized.get('title') or ''),
            'why_it_matters': normalized.get('why_it_matters'),
            'success_criteria': list(success_criteria),
            'status': status_value,
            'focus_rank': normalized.get('focus_rank') if status_value == GoalStatus.focused.value else None,
            'metric': metric.model_dump(mode='python') if metric is not None else None,
            'source': (
                normalized.get('source')
                if normalized.get('source') in {source.value for source in GoalSource}
                else GoalSource.imported.value
            ),
            'latest_progress_sequence': _safe_int(normalized.get('latest_progress_sequence', 0), 0),
            'is_active': status_value not in {GoalStatus.achieved.value, GoalStatus.abandoned.value},
        }
    )
    normalized.update(_metric_aliases(metric))
    return normalized


def get_goal_by_id(uid: str, goal_id: str, *, firestore_client: Any = None) -> Optional[Dict[str, Any]]:
    snapshot = _goal_ref(uid, goal_id, firestore_client=firestore_client).get()
    if not snapshot.exists:
        return None
    return normalize_goal_storage(_goal_dict(snapshot), goal_id=goal_id)


def _normalize_goal_documents(documents: Any) -> List[Dict[str, Any]]:
    """Normalize streamed goal snapshots independently so one corrupt row cannot hide peers.

    Snapshot conversion and stream iteration stay outside the per-row error boundary. A Firestore
    read failure therefore still propagates to callers; only invalid stored goal payloads are
    skipped, with a diagnostic that contains no row contents.
    """
    goals = []
    for doc in documents:
        data = _goal_dict(doc)
        try:
            goals.append(normalize_goal_storage(data, goal_id=doc.id))
        except (AttributeError, TypeError, ValueError) as exc:
            logger.warning(
                'Skipping malformed goal during list projection error_type=%s',
                type(exc).__name__,
            )
    return goals


def get_user_goal(uid: str, *, firestore_client: Any = None) -> Optional[Dict[str, Any]]:
    """Released compatibility projection: focused first, otherwise oldest non-terminal goal."""

    goals = get_user_goals(uid, limit=100, firestore_client=firestore_client)
    if not goals:
        return None
    goals.sort(
        key=lambda goal: (
            0 if goal.get('status') == GoalStatus.focused.value else 1,
            goal.get('focus_rank') if goal.get('focus_rank') is not None else DEFAULT_FOCUS_CAP,
            _goal_created_at_sort_key(goal),
        )
    )
    return goals[0]


def get_user_goals(uid: str, limit: int = 3, *, firestore_client: Any = None) -> List[Dict[str, Any]]:
    if limit <= 0:
        return []
    collection = _get_db(firestore_client).collection(users_collection).document(uid).collection(goals_collection)
    # Apply the bound only after the ended-goal filter and oldest-first sort in Python:
    # pushing .limit(limit) into the unordered Firestore query truncates in document-id
    # order, dropping active goals behind ended rows or later document ids.
    query = collection.where(filter=FieldFilter('is_active', '==', True))
    goals = _normalize_goal_documents(query.stream())
    goals = [goal for goal in goals if goal['status'] not in {GoalStatus.achieved.value, GoalStatus.abandoned.value}]
    goals.sort(key=_goal_created_at_sort_key)
    return goals[:limit]


def get_all_goals(
    uid: str,
    include_inactive: bool = False,
    *,
    limit: Optional[int] = None,
    firestore_client: Any = None,
) -> List[Dict[str, Any]]:
    """Fetch a user's goals, newest first.

    ``limit`` bounds the returned page after the in-Python newest-first sort. It is opt-in:
    every existing caller omits it and keeps the full-list behaviour they rely on.

    The bound is deliberately NOT pushed into the Firestore query: ``order_by('created_at')``
    excludes documents that lack the field entirely, and legacy or manually created goals can
    lack ``created_at`` — a query-level order+limit would silently drop them. Instead the full
    stream is sorted here (goals without ``created_at`` coerce to ``datetime.min`` and sort
    last) and the page is sliced, so the bound caps the response payload while dateless legacy
    goals still appear once dated goals run out.
    """
    collection = _get_db(firestore_client).collection(users_collection).document(uid).collection(goals_collection)
    query = collection if include_inactive else collection.where(filter=FieldFilter('is_active', '==', True))
    goals = _normalize_goal_documents(query.stream())
    if not include_inactive:
        goals = [goal for goal in goals if goal['is_active']]
    goals.sort(key=_goal_created_at_sort_key, reverse=True)
    return goals if limit is None else goals[:limit]


def create_goal(
    uid: str,
    goal_data: Dict[str, Any],
    max_goals: int = DEFAULT_FOCUS_CAP,
    *,
    firestore_client: Any = None,
) -> Dict[str, Any]:
    """Create a goal without implicitly changing any other goal's lifecycle."""
    return FirestoreGoals(uid, firestore_client=firestore_client).create_document(goal_data, max_goals)


def _new_goal_payload(
    goal_data: Dict[str, Any], *, goal_id: str, now: datetime, account_generation: int = 0
) -> dict[str, Any]:
    metric = _metric_from_storage(goal_data)
    status = GoalStatus(goal_data.get('status', GoalStatus.background.value))
    if status == GoalStatus.focused:
        raise GoalConflictError('use explicit focus management after creating a goal')
    payload = {
        'id': goal_id,
        'goal_id': goal_id,
        'title': str(goal_data.get('title') or '').strip(),
        'desired_outcome': str(goal_data.get('desired_outcome') or goal_data.get('title') or '').strip(),
        'why_it_matters': goal_data.get('why_it_matters'),
        'success_criteria': list(goal_data.get('success_criteria') or []),
        'horizon_at': goal_data.get('horizon_at'),
        'status': status.value,
        'focus_rank': None,
        'metric': metric.model_dump(mode='python') if metric is not None else None,
        'source': goal_data.get('source', GoalSource.user.value),
        'latest_progress_sequence': 0,
        'is_active': status not in {GoalStatus.achieved, GoalStatus.abandoned},
        'created_at': now,
        'updated_at': now,
        'account_generation': account_generation,
    }
    if not payload['title'] or not payload['desired_outcome']:
        raise ValueError('goal title and desired_outcome are required')
    payload.update(_metric_aliases(metric))
    return payload


def create_goal_idempotent(
    uid: str,
    goal_data: Dict[str, Any],
    *,
    idempotency_key: str,
    account_generation: int,
    firestore_client: Any = None,
) -> Dict[str, Any]:
    """Create one canonical goal for a generation-scoped UI occurrence."""
    return FirestoreGoals(uid, firestore_client=firestore_client).create_idempotent_document(
        goal_data, idempotency_key=idempotency_key, account_generation=account_generation
    )


def _metric_validation_message(exc: ValidationError) -> str:
    """Client-facing detail for a metric contradiction raised at the merge."""
    errors = exc.errors()
    if errors:
        msg = errors[0].get('msg') or ''
        # Pydantic prefixes custom ValueError messages with 'Value error, '.
        if msg.startswith('Value error, '):
            msg = msg[len('Value error, ') :]
        if msg:
            return msg
    return 'Invalid goal metric'


def update_goal(
    uid: str, goal_id: str, updates: Dict[str, Any], *, firestore_client: Any = None
) -> Optional[Dict[str, Any]]:
    return FirestoreGoals(uid, firestore_client=firestore_client).update_document(goal_id, updates)


def focus_goal(
    uid: str,
    goal_id: str,
    *,
    idempotency_key: str,
    account_generation: int,
    replacement_goal_id: Optional[str] = None,
    focus_rank: Optional[int] = None,
    focus_cap: int = DEFAULT_FOCUS_CAP,
    firestore_client: Any = None,
) -> Dict[str, Any]:
    return FirestoreGoals(uid, firestore_client=firestore_client).focus_document(
        goal_id,
        idempotency_key=idempotency_key,
        account_generation=account_generation,
        replacement_goal_id=replacement_goal_id,
        focus_rank=focus_rank,
        focus_cap=focus_cap,
    )


def unfocus_goal(
    uid: str,
    goal_id: str,
    *,
    idempotency_key: str,
    account_generation: int,
    firestore_client: Any = None,
) -> Dict[str, Any]:
    return FirestoreGoals(uid, firestore_client=firestore_client).unfocus_document(
        goal_id, idempotency_key=idempotency_key, account_generation=account_generation
    )


def transition_goal_lifecycle(
    uid: str,
    goal_id: str,
    *,
    status: GoalStatus,
    relationship_disposition: GoalRelationshipDisposition,
    idempotency_key: str,
    account_generation: int,
    firestore_client: Any = None,
) -> Dict[str, Any]:
    return FirestoreGoals(uid, firestore_client=firestore_client).transition_lifecycle_document(
        goal_id,
        status=status,
        relationship_disposition=relationship_disposition,
        idempotency_key=idempotency_key,
        account_generation=account_generation,
    )


def _append_goal_progress_event(
    uid: str,
    goal_id: str,
    event: GoalProgressEventCreate,
    *,
    idempotency_key: Optional[str],
    account_generation: Optional[int],
    authority_account_generation: Optional[int] = None,
    authority_source_generation: Optional[int] = None,
    first_write_wins: bool = False,
    firestore_client: Any = None,
) -> GoalProgressEvent:
    return cast(
        GoalProgressEvent,
        FirestoreGoals(uid, firestore_client=firestore_client).append_progress_document(
            goal_id,
            event,
            idempotency_key=idempotency_key,
            account_generation=account_generation,
            authority_account_generation=authority_account_generation,
            authority_source_generation=authority_source_generation,
            first_write_wins=first_write_wins,
        ),
    )


def append_goal_progress_event(
    uid: str,
    goal_id: str,
    event: GoalProgressEventCreate,
    *,
    idempotency_key: str,
    account_generation: int,
    firestore_client: Any = None,
) -> GoalProgressEvent:
    return _append_goal_progress_event(
        uid,
        goal_id,
        event,
        idempotency_key=idempotency_key,
        account_generation=account_generation,
        firestore_client=firestore_client,
    )


def list_goal_progress_events(
    uid: str,
    goal_id: str,
    *,
    limit: int = 100,
    firestore_client: Any = None,
) -> list[GoalProgressEvent]:
    query = (
        _goal_ref(uid, goal_id, firestore_client=firestore_client)
        .collection(goal_events_collection)
        .order_by('sequence', direction=firestore.Query.DESCENDING)
        .limit(limit)
    )
    return parse_snapshots(GoalProgressEvent, query.stream())


def _coerce_utc(value: Any) -> Optional[datetime]:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def update_goal_progress(
    uid: str,
    goal_id: str,
    current_value: float,
    *,
    idempotency_key: Optional[str] = None,
    account_generation: Optional[int] = None,
    authority_account_generation: Optional[int] = None,
    authority_source_generation: Optional[int] = None,
    firestore_client: Any = None,
    effect_source: ConversationEffectSource | None = None,
    allow_decrease: bool = True,
    source_time: Optional[datetime] = None,
) -> Optional[Dict[str, Any]]:
    if effect_source is not None and firestore_client is None:
        firestore_client = _client.get_data_plane_firestore_client()
    return FirestoreGoals(uid, firestore_client=firestore_client).update_progress_document(
        goal_id,
        current_value,
        idempotency_key=idempotency_key,
        account_generation=account_generation,
        authority_account_generation=authority_account_generation,
        authority_source_generation=authority_source_generation,
        effect_source=effect_source,
        allow_decrease=allow_decrease,
        source_time=source_time,
    )


def get_task_workflow_account_generation(uid: str, *, firestore_client: Any = None) -> int:
    """Read the generation fence needed by internal idempotent goal events."""
    client = _get_db(firestore_client)
    snapshot = _goal_control_ref(uid, firestore_client=client).get()
    if not snapshot.exists:
        return 0
    return int(parse_snapshot_strict(TaskWorkflowControl, snapshot).account_generation)


def get_goal_history(
    uid: str,
    goal_id: str,
    days: int = 30,
    *,
    firestore_client: Any = None,
) -> List[Dict[str, Any]]:
    query = (
        _goal_ref(uid, goal_id, firestore_client=firestore_client)
        .collection(goal_history_collection)
        .order_by('date', direction=firestore.Query.DESCENDING)
        .limit(days)
    )
    return [
        cast(Dict[str, Any], snapshot.to_dict()) for snapshot in query.stream() if isinstance(snapshot.to_dict(), dict)
    ]


def delete_goal(uid: str, goal_id: str, *, firestore_client: Any = None) -> bool:
    """Released DELETE compatibility: soft-abandon and retain relationships."""
    return FirestoreGoals(uid, firestore_client=firestore_client).delete_document(goal_id)


__all__ = [
    'DEFAULT_FOCUS_CAP',
    'GoalConflictError',
    'GoalNotFoundError',
    'GoalStoreError',
    'append_goal_progress_event',
    'create_goal',
    'delete_goal',
    'ensure_released_goal_aliases',
    'focus_goal',
    'get_all_goals',
    'get_goal_by_id',
    'get_goal_history',
    'get_user_goal',
    'get_user_goals',
    'goal_document_ref',
    'list_goal_progress_events',
    'normalize_goal_storage',
    'transition_goal_lifecycle',
    'unfocus_goal',
    'update_goal',
    'update_goal_progress',
]


class FirestoreGoals:

    def __init__(self, space_id: str, *, firestore_client: Any = None, transaction: Any = None):
        self.space_id = space_id
        self.client = _get_db(firestore_client)
        self.transaction = transaction
        self.commit_context: Any = None

    def _read(self, ref):
        return ref.get(transaction=self.transaction) if self.transaction is not None else ref.get()

    def _post_commit(self, callback):
        if self.commit_context is not None:
            self.commit_context.after_commit(callback)
        elif self.transaction is None:
            callback()
        else:
            raise RuntimeError('task post-commit effects require a SpaceStore commit context')

    def _transaction_write(self, transaction, operation, ref, *args, **kwargs):
        self._touch()
        return getattr(transaction, operation)(ref, *args, **kwargs)

    def _document_write(self, ref, operation, *args, **kwargs):
        if self.transaction is not None:
            return self._transaction_write(self.transaction, operation, ref, *args, **kwargs)
        with self._fence():
            return getattr(ref, operation)(*args, **kwargs)

    def _apply_transaction(self, fn, transaction, *, task_writes=False):
        if self.transaction is not None:
            if task_writes and self.commit_context is None:
                raise RuntimeError('task writes require a SpaceStore commit context')
            return getattr(fn, 'to_wrap', fn)(self.transaction)
        with self._fence() if task_writes else nullcontext():
            return fn(transaction)

    def _touch(self):
        pass

    def _fence(self):
        return fenced_action_item_commit(self.space_id)

    def create_document(
        self, goal_data: Dict[str, Any], max_goals: int = DEFAULT_FOCUS_CAP, *, firestore_client: Any = None
    ) -> Dict[str, Any]:
        uid = self.space_id
        "Create a goal without implicitly changing any other goal's lifecycle."
        del max_goals
        client = self.client
        now = datetime.now(timezone.utc)
        goal_id = str(goal_data.get('goal_id') or goal_data.get('id') or f'goal_{uuid4().hex[:12]}')
        user_ref = client.collection(users_collection).document(uid)
        goal_ref = user_ref.collection(goals_collection).document(goal_id)
        transaction = client.transaction()

        @firestore.transactional
        def create_in_generation(write_transaction):
            control_snapshot = (
                user_ref.collection(TASK_INTELLIGENCE_CONTROL_COLLECTION)
                .document(TASK_INTELLIGENCE_CONTROL_DOCUMENT)
                .get(transaction=write_transaction)
            )
            account_generation = (
                parse_snapshot_strict(TaskWorkflowControl, control_snapshot).account_generation
                if control_snapshot.exists
                else 0
            )
            payload = _new_goal_payload(goal_data, goal_id=goal_id, now=now, account_generation=account_generation)
            self._transaction_write(write_transaction, 'create', goal_ref, payload)
            return normalize_goal_storage(payload, goal_id=goal_id)

        return self._apply_transaction(create_in_generation, transaction)

    def create_idempotent_document(
        self, goal_data: Dict[str, Any], *, idempotency_key: str, account_generation: int, firestore_client: Any = None
    ) -> Dict[str, Any]:
        uid = self.space_id
        'Create one canonical goal for a generation-scoped UI occurrence.'
        client = self.client
        transaction = client.transaction()
        now = datetime.now(timezone.utc)
        raw_goal_id = f'{uid}\x1f{account_generation}\x1fgoal-create\x1f{idempotency_key}'.encode('utf-8')
        goal_id = f'goal_{hashlib.sha256(raw_goal_id).hexdigest()[:12]}'

        @firestore.transactional
        def apply(write_transaction):
            receipt_ref, stored_result, request_hash = _begin_goal_mutation(
                write_transaction,
                uid=uid,
                operation='goal-create',
                idempotency_key=idempotency_key,
                account_generation=account_generation,
                request_payload=goal_data,
                firestore_client=client,
            )
            if stored_result is not None:
                return normalize_goal_storage(stored_result, goal_id=goal_id)
            payload = _new_goal_payload(goal_data, goal_id=goal_id, now=now, account_generation=account_generation)
            goal_ref = _goal_ref(uid, goal_id, firestore_client=client)
            self._transaction_write(write_transaction, 'create', goal_ref, payload)
            result = normalize_goal_storage(payload, goal_id=goal_id)
            _finish_goal_mutation(write_transaction, receipt_ref, request_hash=request_hash, result=result, now=now)
            return result

        return self._apply_transaction(apply, transaction)

    def update_document(
        self, goal_id: str, updates: Dict[str, Any], *, firestore_client: Any = None
    ) -> Optional[Dict[str, Any]]:
        uid = self.space_id
        firestore_client = self.client
        if self.transaction is None:
            # Read-modify-write in one transaction so concurrent progress events are not overwritten.
            @firestore.transactional
            def apply(write_transaction):
                return FirestoreGoals(
                    uid, firestore_client=firestore_client, transaction=write_transaction
                ).update_document(goal_id, updates)

            if apply(firestore_client.transaction()) is None:
                return None
            return get_goal_by_id(uid, goal_id, firestore_client=firestore_client)
        ref = _goal_ref(uid, goal_id, firestore_client=firestore_client)
        snapshot = self._read(ref)
        if not snapshot.exists:
            return None
        current = normalize_goal_storage(_goal_dict(snapshot), goal_id=goal_id)
        if current['status'] == GoalStatus.abandoned.value:
            raise GoalConflictError('abandoned goals cannot be updated')
        patch = dict(updates)
        patch.pop('status', None)
        patch.pop('focus_rank', None)
        clear_metric = bool(patch.pop('clear_metric', False))
        legacy_metric_keys = {'goal_type', 'current_value', 'target_value', 'min_value', 'max_value', 'unit'}
        if not clear_metric and patch.get('metric', True) is not None:
            for k in legacy_metric_keys:
                if k in patch and patch[k] is None:
                    patch.pop(k)
        if clear_metric:
            metric = None
        elif 'metric' in patch:
            metric_value = patch['metric']
            metric = GoalMetric.model_validate(metric_value) if metric_value is not None else None
        elif any((key in patch for key in legacy_metric_keys)):
            current_metric = _metric_from_storage(current) or GoalMetric(type=GoalType.scale, current=0, target=0)
            try:
                metric = GoalMetric(
                    type=GoalType(patch.get('goal_type', current_metric.type.value)),
                    current=float(patch.get('current_value', current_metric.current)),
                    target=float(patch.get('target_value', current_metric.target)),
                    min=patch.get('min_value', current_metric.min),
                    max=patch.get('max_value', current_metric.max),
                    unit=patch.get('unit', current_metric.unit),
                )
            except ValidationError as exc:
                raise GoalValidationError(_metric_validation_message(exc)) from exc
        else:
            metric = _metric_from_storage(current)
        if 'metric' in patch or clear_metric or any((key in patch for key in legacy_metric_keys)):
            patch['metric'] = metric.model_dump(mode='python') if metric is not None else None
            if metric is None:
                for key in legacy_metric_keys:
                    patch[key] = None
            else:
                patch.update(_metric_aliases(metric))
        patch['updated_at'] = datetime.now(timezone.utc)
        self._document_write(ref, 'update', patch)
        return normalize_goal_storage({**current, **patch}, goal_id=goal_id)

    def focus_document(
        self,
        goal_id: str,
        *,
        idempotency_key: str,
        account_generation: int,
        replacement_goal_id: Optional[str] = None,
        focus_rank: Optional[int] = None,
        focus_cap: int = DEFAULT_FOCUS_CAP,
        firestore_client: Any = None,
    ) -> Dict[str, Any]:
        uid = self.space_id
        client = self.client
        target_ref = _goal_ref(uid, goal_id, firestore_client=client)
        collection = client.collection(users_collection).document(uid).collection(goals_collection)
        transaction = client.transaction()
        now = datetime.now(timezone.utc)

        @firestore.transactional
        def apply(write_transaction):
            receipt_ref, stored_result, request_hash = _begin_goal_mutation(
                write_transaction,
                uid=uid,
                operation=f'goal-focus:{goal_id}',
                idempotency_key=idempotency_key,
                account_generation=account_generation,
                request_payload={'replacement_goal_id': replacement_goal_id, 'focus_rank': focus_rank},
                firestore_client=client,
            )
            if stored_result is not None:
                return normalize_goal_storage(stored_result, goal_id=goal_id)
            target_snapshot = target_ref.get(transaction=write_transaction)
            if not target_snapshot.exists:
                raise GoalNotFoundError(goal_id)
            target = normalize_goal_storage(_goal_dict(target_snapshot), goal_id=goal_id)
            if target['status'] in {GoalStatus.achieved.value, GoalStatus.abandoned.value}:
                raise GoalConflictError('ended goals cannot be focused')
            focused_snapshots = list(
                collection.where(filter=FieldFilter('status', '==', GoalStatus.focused.value)).stream(
                    transaction=write_transaction
                )
            )
            focused = [snapshot for snapshot in focused_snapshots if snapshot.id != goal_id]
            occupied = {
                rank
                for snapshot in focused
                for rank in [_goal_dict(snapshot).get('focus_rank')]
                if isinstance(rank, int)
            }
            if target['status'] == GoalStatus.focused.value and focus_rank in {None, target.get('focus_rank')}:
                _finish_goal_mutation(write_transaction, receipt_ref, request_hash=request_hash, result=target, now=now)
                return target
            if len(focused) >= focus_cap:
                if replacement_goal_id is None:
                    raise GoalConflictError('focus set is full; replacement_goal_id is required')
                replacement = next((snapshot for snapshot in focused if snapshot.id == replacement_goal_id), None)
                if replacement is None:
                    raise GoalConflictError('replacement_goal_id must name a focused goal')
                previous_rank = _goal_dict(replacement).get('focus_rank')
                self._transaction_write(
                    write_transaction,
                    'update',
                    replacement.reference,
                    {'status': GoalStatus.background.value, 'focus_rank': None, 'updated_at': now},
                )
                occupied.discard(int(previous_rank)) if isinstance(previous_rank, int) else None
            requested_rank = focus_rank
            if requested_rank is None:
                requested_rank = next((rank for rank in range(focus_cap) if rank not in occupied), 0)
            if requested_rank in occupied:
                raise GoalConflictError('focus_rank is already occupied')
            patch = {
                'status': GoalStatus.focused.value,
                'focus_rank': requested_rank,
                'is_active': True,
                'updated_at': now,
            }
            self._transaction_write(write_transaction, 'update', target_ref, patch)
            result = normalize_goal_storage({**target, **patch}, goal_id=goal_id)
            _finish_goal_mutation(write_transaction, receipt_ref, request_hash=request_hash, result=result, now=now)
            return result

        return self._apply_transaction(apply, transaction)

    def unfocus_document(
        self, goal_id: str, *, idempotency_key: str, account_generation: int, firestore_client: Any = None
    ) -> Dict[str, Any]:
        uid = self.space_id
        client = self.client
        goal_ref = _goal_ref(uid, goal_id, firestore_client=client)
        transaction = client.transaction()
        now = datetime.now(timezone.utc)

        @firestore.transactional
        def apply(write_transaction):
            receipt_ref, stored_result, request_hash = _begin_goal_mutation(
                write_transaction,
                uid=uid,
                operation=f'goal-unfocus:{goal_id}',
                idempotency_key=idempotency_key,
                account_generation=account_generation,
                request_payload={},
                firestore_client=client,
            )
            if stored_result is not None:
                return normalize_goal_storage(stored_result, goal_id=goal_id)
            snapshot = goal_ref.get(transaction=write_transaction)
            if not snapshot.exists:
                raise GoalNotFoundError(goal_id)
            goal = normalize_goal_storage(_goal_dict(snapshot), goal_id=goal_id)
            if goal['status'] == GoalStatus.focused.value:
                patch = {'status': GoalStatus.background.value, 'focus_rank': None, 'updated_at': now}
                self._transaction_write(write_transaction, 'update', goal_ref, patch)
                goal = normalize_goal_storage({**goal, **patch}, goal_id=goal_id)
            _finish_goal_mutation(write_transaction, receipt_ref, request_hash=request_hash, result=goal, now=now)
            return goal

        return self._apply_transaction(apply, transaction)

    def transition_lifecycle_document(
        self,
        goal_id: str,
        *,
        status: GoalStatus,
        relationship_disposition: GoalRelationshipDisposition,
        idempotency_key: str,
        account_generation: int,
        firestore_client: Any = None,
    ) -> Dict[str, Any]:
        uid = self.space_id
        if status not in {GoalStatus.paused, GoalStatus.achieved, GoalStatus.abandoned}:
            raise ValueError('invalid goal lifecycle target')
        client = self.client
        goal_ref = _goal_ref(uid, goal_id, firestore_client=client)
        transaction = client.transaction()
        now = datetime.now(timezone.utc)

        @firestore.transactional
        def apply(write_transaction):
            receipt_ref, stored_result, request_hash = _begin_goal_mutation(
                write_transaction,
                uid=uid,
                operation=f'goal-lifecycle:{goal_id}',
                idempotency_key=idempotency_key,
                account_generation=account_generation,
                request_payload={'status': status.value, 'relationship_disposition': relationship_disposition.value},
                firestore_client=client,
            )
            if stored_result is not None:
                return normalize_goal_storage(stored_result, goal_id=goal_id)
            goal_snapshot = goal_ref.get(transaction=write_transaction)
            if not goal_snapshot.exists:
                raise GoalNotFoundError(goal_id)
            if relationship_disposition == GoalRelationshipDisposition.detach:
                user_ref = client.collection(users_collection).document(uid)
                task_snapshots = list(
                    user_ref.collection('action_items')
                    .where(filter=FieldFilter('goal_id', '==', goal_id))
                    .limit(450)
                    .stream(transaction=write_transaction)
                )
                workstream_snapshots = list(
                    user_ref.collection('workstreams')
                    .where(filter=FieldFilter('goal_id', '==', goal_id))
                    .limit(450)
                    .stream(transaction=write_transaction)
                )
                if len(task_snapshots) + len(workstream_snapshots) >= 450:
                    raise GoalConflictError('too many relationships to detach atomically')
                for snapshot in task_snapshots:
                    self._task_write(
                        write_transaction, 'update', snapshot.reference, {'goal_id': None, 'updated_at': now}
                    )
                for snapshot in workstream_snapshots:
                    self._transaction_write(
                        write_transaction, 'update', snapshot.reference, {'goal_id': None, 'updated_at': now}
                    )
            patch = {
                'status': status.value,
                'focus_rank': None,
                'is_active': status not in {GoalStatus.achieved, GoalStatus.abandoned},
                'relationship_disposition': relationship_disposition.value,
                'updated_at': now,
                'ended_at': now if status in {GoalStatus.achieved, GoalStatus.abandoned} else None,
            }
            self._transaction_write(write_transaction, 'update', goal_ref, patch)
            result = normalize_goal_storage({**_goal_dict(goal_snapshot), **patch}, goal_id=goal_id)
            _finish_goal_mutation(write_transaction, receipt_ref, request_hash=request_hash, result=result, now=now)
            return result

        lifecycle_result = self._apply_transaction(
            apply, transaction, task_writes=relationship_disposition == GoalRelationshipDisposition.detach
        )
        self._post_commit(lambda: bump_action_items_list_version(uid))
        return lifecycle_result

    def append_progress_document(
        self,
        goal_id: str,
        event: GoalProgressEventCreate,
        *,
        idempotency_key: Optional[str],
        account_generation: Optional[int],
        authority_account_generation: Optional[int] = None,
        authority_source_generation: Optional[int] = None,
        first_write_wins: bool = False,
        firestore_client: Any = None,
        effect_source: ConversationEffectSource | None = None,
        allow_decrease: bool = True,
        source_time: Optional[datetime] = None,
    ) -> Optional[GoalProgressEvent]:
        uid = self.space_id
        client = self.client
        goal_ref = _goal_ref(uid, goal_id, firestore_client=client)
        transaction = client.transaction()
        now = datetime.now(timezone.utc)
        source_at = _coerce_utc(source_time)
        history_date = _history_date_str(uid, now, firestore_client=client)
        event_id = (
            f"gpe_{hashlib.sha256(f'{uid}:{account_generation}:{goal_id}:{idempotency_key}'.encode()).hexdigest()[:32]}"
            if idempotency_key is not None and account_generation is not None
            else f'gpe_{uuid4().hex}'
        )
        event_ref = goal_ref.collection(goal_events_collection).document(event_id)

        @firestore.transactional
        def apply(write_transaction):
            if effect_source is not None:
                require_active_account(write_transaction, client, uid)
                effect_source.validate(write_transaction, client, uid)
            if authority_account_generation is not None and authority_source_generation is not None:
                validate_first_open_authority(
                    write_transaction,
                    uid=uid,
                    account_generation=authority_account_generation,
                    source_generation=authority_source_generation,
                    firestore_client=client,
                )
            if account_generation is not None:
                control_snapshot = _goal_control_ref(uid, firestore_client=client).get(transaction=write_transaction)
                _validate_write_control(control_snapshot, uid=uid, account_generation=account_generation)
            goal_snapshot = goal_ref.get(transaction=write_transaction)
            if not goal_snapshot.exists:
                raise GoalNotFoundError(goal_id)
            existing = event_ref.get(transaction=write_transaction)
            if existing.exists:
                record = parse_snapshot_strict(GoalProgressEvent, existing)
                stored_proposal = GoalProgressEventCreate(
                    kind=record.kind, summary=record.summary, evidence_refs=record.evidence_refs, metric=record.metric
                )
                if stored_proposal != event and (not first_write_wins):
                    raise GoalConflictError('progress event idempotency key was reused with different content')
                return record
            goal = normalize_goal_storage(_goal_dict(goal_snapshot), goal_id=goal_id)
            raw_goal = _goal_dict(goal_snapshot)
            if not allow_decrease and event.metric is not None:
                stored_metric = _metric_from_storage(goal)
                if stored_metric is not None and event.metric.current < stored_metric.current:
                    last_source = _coerce_utc(raw_goal.get('progress_source_at') or goal.get('updated_at'))
                    if source_at is None or last_source is None or source_at <= last_source:
                        return None
            sequence = int(goal.get('latest_progress_sequence', 0)) + 1
            record = GoalProgressEvent(
                event_id=event_id,
                goal_id=goal_id,
                sequence=sequence,
                kind=event.kind,
                summary=event.summary,
                evidence_refs=event.evidence_refs,
                metric=event.metric,
                created_at=now,
            )
            self._transaction_write(
                write_transaction, 'create', event_ref, record.model_dump(mode='python', exclude_none=True)
            )
            goal_patch: dict[str, Any] = {'latest_progress_sequence': sequence, 'updated_at': now}
            if source_at is not None:
                existing_source = _coerce_utc(raw_goal.get('progress_source_at'))
                goal_patch['progress_source_at'] = (
                    source_at if existing_source is None or source_at > existing_source else existing_source
                )
            if event.metric is not None:
                goal_patch['metric'] = event.metric.model_dump(mode='python')
                goal_patch.update(_metric_aliases(event.metric))
            self._transaction_write(write_transaction, 'update', goal_ref, goal_patch)
            if record.metric is not None:
                history_ref = goal_ref.collection(goal_history_collection).document(history_date)
                self._transaction_write(
                    write_transaction,
                    'set',
                    history_ref,
                    {'date': history_date, 'value': record.metric.current, 'recorded_at': now},
                )
            return record

        return self._apply_transaction(apply, transaction)

    def update_progress_document(
        self,
        goal_id: str,
        current_value: float,
        *,
        idempotency_key: Optional[str] = None,
        account_generation: Optional[int] = None,
        authority_account_generation: Optional[int] = None,
        authority_source_generation: Optional[int] = None,
        firestore_client: Any = None,
        effect_source: ConversationEffectSource | None = None,
        allow_decrease: bool = True,
        source_time: Optional[datetime] = None,
    ) -> Optional[Dict[str, Any]]:
        uid = self.space_id
        firestore_client = self.client
        entity = self.get(goal_id)
        goal = (
            normalize_goal_storage(entity.model_dump(exclude_unset=True), goal_id=goal_id)
            if entity is not None
            else None
        )
        if goal is None:
            return None
        metric = _metric_from_storage(goal) or GoalMetric(type=GoalType.numeric, current=0, target=0)
        metric = metric.model_copy(update={'current': current_value})
        record = self.append_progress_document(
            goal_id,
            GoalProgressEventCreate(kind=GoalProgressEventKind.metric_update, summary='Metric updated', metric=metric),
            idempotency_key=idempotency_key,
            account_generation=account_generation,
            authority_account_generation=authority_account_generation,
            authority_source_generation=authority_source_generation,
            first_write_wins=idempotency_key is not None,
            firestore_client=firestore_client,
            effect_source=effect_source,
            allow_decrease=allow_decrease,
            source_time=source_time,
        )
        if record is None:
            return None
        return (
            normalize_goal_storage(
                {**goal, 'metric': metric.model_dump(mode='python'), **_metric_aliases(metric)}, goal_id=goal_id
            )
            if self.transaction is not None
            else get_goal_by_id(uid, goal_id, firestore_client=self.client)
        )

    def delete_document(self, goal_id: str, *, firestore_client: Any = None) -> bool:
        uid = self.space_id
        firestore_client = self.client
        'Released DELETE compatibility: soft-abandon and retain relationships.'
        if self.transaction is None:

            @firestore.transactional
            def apply(write_transaction):
                return FirestoreGoals(
                    uid, firestore_client=firestore_client, transaction=write_transaction
                ).delete_document(goal_id)

            return apply(firestore_client.transaction())
        ref = _goal_ref(uid, goal_id, firestore_client=firestore_client)
        if not self._read(ref).exists:
            return False
        now = datetime.now(timezone.utc)
        self._document_write(
            ref,
            'update',
            {
                'status': GoalStatus.abandoned.value,
                'focus_rank': None,
                'is_active': False,
                'relationship_disposition': GoalRelationshipDisposition.retain.value,
                'updated_at': now,
                'ended_at': now,
            },
        )
        return True

    @overload
    def _entity(self, data: dict[str, Any]) -> GoalEntity: ...

    @overload
    def _entity(self, data: None) -> None: ...

    def _entity(self, data: dict[str, Any] | None) -> GoalEntity | None:
        return GoalEntity.model_construct(**deepcopy(data)) if data is not None else None

    def get(self, goal_id: str) -> GoalEntity | None:
        snapshot = self._read(_goal_ref(self.space_id, goal_id, firestore_client=self.client))
        if not snapshot.exists:
            return None
        # The point lookup fixes document identity; preserve the raw storage fields.
        data = _snapshot_dict(snapshot)
        data.setdefault('goal_id', goal_id)
        return self._entity({**data, 'id': goal_id})

    def create(self, draft: GoalCreate, *, mutation_id: str | None = None) -> GoalEntity:
        if mutation_id is not None:
            return self.create_idempotent(
                draft,
                idempotency_key=mutation_id,
                account_generation=int(self.read_control().get('account_generation', 0)),
            )
        return self._entity(self.create_document(draft.data))

    def create_idempotent(self, draft: GoalCreate, *, idempotency_key: str, account_generation: int) -> GoalEntity:
        return self._entity(
            self.create_idempotent_document(
                draft.data, idempotency_key=idempotency_key, account_generation=account_generation
            )
        )

    def get_user_goal(self) -> GoalEntity | None:
        return self._entity(get_user_goal(self.space_id, firestore_client=self.client))

    def get_user_goals(self, limit: int = 3) -> list[GoalEntity]:
        return [self._entity(row) for row in get_user_goals(self.space_id, limit, firestore_client=self.client)]

    def get_all(self, *, include_inactive: bool = False, limit: int | None = None) -> list[GoalEntity]:
        return [
            self._entity(row)
            for row in get_all_goals(self.space_id, include_inactive, limit=limit, firestore_client=self.client)
        ]

    def update(
        self, goal_id: str, patch: GoalUpdate, *, expected_revision: int | None = None, mutation_id: str | None = None
    ) -> GoalEntity | None:
        from database.folders import check_port_revision, port_mutation_digest, read_port_mutation, write_port_mutation

        if self.transaction is None:

            @firestore.transactional
            def apply(transaction):
                return FirestoreGoals(self.space_id, firestore_client=self.client, transaction=transaction).update(
                    goal_id, patch, expected_revision=expected_revision, mutation_id=mutation_id
                )

            return apply(self.client.transaction())
        owner = self.client.collection('users').document(self.space_id)
        digest = port_mutation_digest('goals', 'update', [goal_id, patch.data, expected_revision])
        receipt = read_port_mutation(owner, self.transaction, mutation_id, digest)
        current = self.get(goal_id)
        if receipt is not None:
            return self._entity(receipt['result'])
        if current is None:
            return None
        raw = current.model_dump(exclude_unset=True)
        revision = check_port_revision(self.space_id, 'goals', goal_id, raw, expected_revision)
        result = self.update_document(goal_id, patch.data)
        if result is None:
            return None
        self.transaction.update(
            _goal_ref(self.space_id, goal_id, firestore_client=self.client),
            {'revision': firestore.Increment((1 if 'revision' in raw else 2) if expected_revision is not None else 2)},
        )
        result['revision'] = revision + 1 if expected_revision is not None else raw.get('revision', 0) + 2
        write_port_mutation(owner, self.transaction, mutation_id, digest, 'goals', goal_id, result=result)
        return self._entity(result)

    def focus(
        self,
        goal_id: str,
        *,
        idempotency_key: str,
        account_generation: int,
        replacement_goal_id: str | None = None,
        focus_rank: int | None = None,
        focus_cap: int = 5,
    ) -> GoalEntity:
        return self._entity(
            self.focus_document(
                goal_id,
                idempotency_key=idempotency_key,
                account_generation=account_generation,
                replacement_goal_id=replacement_goal_id,
                focus_rank=focus_rank,
                focus_cap=focus_cap,
            )
        )

    def unfocus(self, goal_id: str, *, idempotency_key: str, account_generation: int) -> GoalEntity:
        return self._entity(
            self.unfocus_document(goal_id, idempotency_key=idempotency_key, account_generation=account_generation)
        )

    def transition_lifecycle(
        self, goal_id: str, *, status: str, relationship_disposition: str, idempotency_key: str, account_generation: int
    ) -> GoalEntity:
        return self._entity(
            self.transition_lifecycle_document(
                goal_id,
                status=GoalStatus(status),
                relationship_disposition=GoalRelationshipDisposition(relationship_disposition),
                idempotency_key=idempotency_key,
                account_generation=account_generation,
            )
        )

    def append_progress_event(
        self, goal_id: str, event: dict[str, Any], *, idempotency_key: str, account_generation: int
    ) -> GoalProgressEventEntity:
        result = cast(
            GoalProgressEvent,
            self.append_progress_document(
                goal_id,
                parse_payload_strict(
                    GoalProgressEventCreate,
                    event,
                    document_path=f'users/{self.space_id}/goals/{goal_id}/events/<input>',
                ),
                idempotency_key=idempotency_key,
                account_generation=account_generation,
            ),
        )
        return GoalProgressEventEntity.model_construct(**result.model_dump(mode='python'))

    def list_progress_events(self, goal_id: str, *, limit: int = 100) -> list[GoalProgressEventEntity]:
        return [
            GoalProgressEventEntity.model_construct(**row.model_dump(mode='python'))
            for row in list_goal_progress_events(self.space_id, goal_id, limit=limit, firestore_client=self.client)
        ]

    def update_progress(
        self,
        goal_id: str,
        current_value: float,
        *,
        idempotency_key: str | None = None,
        account_generation: int | None = None,
    ) -> GoalEntity | None:
        return self._entity(
            self.update_progress_document(
                goal_id, current_value, idempotency_key=idempotency_key, account_generation=account_generation
            )
        )

    def get_history(self, goal_id: str, *, days: int = 30) -> list[dict[str, Any]]:
        return get_goal_history(self.space_id, goal_id, days, firestore_client=self.client)

    def delete(self, goal_id: str) -> bool:
        return self.delete_document(goal_id)

    def read_control(self) -> dict[str, Any]:
        snapshot = self._read(_goal_control_ref(self.space_id, firestore_client=self.client))
        return _snapshot_dict(snapshot) if snapshot.exists else {}

    def write_control(self, patch: dict[str, Any]) -> None:
        self._document_write(
            _goal_control_ref(self.space_id, firestore_client=self.client), 'set', deepcopy(patch), merge=True
        )

    def begin_mutation(
        self, *, operation: str, idempotency_key: str, account_generation: int, request: dict[str, Any]
    ) -> dict[str, Any] | None:
        if self.transaction is None:
            raise ValueError('mutation receipts require a unit of work')
        _, result, _ = _begin_goal_mutation(
            self.transaction,
            uid=self.space_id,
            operation=operation,
            idempotency_key=idempotency_key,
            account_generation=account_generation,
            request_payload=request,
            firestore_client=self.client,
        )
        return result

    def finish_mutation(
        self,
        *,
        operation: str,
        idempotency_key: str,
        account_generation: int,
        request: dict[str, Any],
        result: dict[str, Any],
    ) -> None:
        if self.transaction is None:
            raise ValueError('mutation receipts require a unit of work')
        ref = _goal_mutation_receipt_ref(
            self.space_id,
            operation=operation,
            idempotency_key=idempotency_key,
            account_generation=account_generation,
            firestore_client=self.client,
        )
        request_hash = hashlib.sha256(
            json.dumps(request, sort_keys=True, default=str, separators=(',', ':')).encode()
        ).hexdigest()
        _finish_goal_mutation(
            self.transaction, ref, request_hash=request_hash, result=result, now=datetime.now(timezone.utc)
        )

    def purge(self, space_id: str) -> int:
        if space_id != self.space_id:
            raise ValueError('purge must belong to this space')
        owner = self.client.collection('users').document(space_id)
        count = 0
        for collection in ('goals', 'task_intelligence_control', 'workflow_mutation_receipts', 'port_mutations'):
            for doc in owner.collection(collection).stream():
                data = doc.to_dict() or {}
                if collection == 'port_mutations' and data.get('entity') != 'goals':
                    continue
                if collection == 'workflow_mutation_receipts' and 'desired_outcome' not in data.get('result', {}):
                    continue
                count += 1
                self.client.recursive_delete(doc.reference)
        return count

    def _task_write(self, transaction, operation, ref, payload):
        from database import action_items as action_items_db

        repo = action_items_db.FirestoreActionItems(
            self.space_id, firestore_client=self.client, transaction=transaction
        )
        repo.commit_context = self.commit_context
        return repo.stage_write(operation, ref.id, payload)
