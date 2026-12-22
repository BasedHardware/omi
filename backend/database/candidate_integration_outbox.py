"""Candidate integration outbox: claim, complete, list, redrive, and malformed dead-letter."""

from database.action_item_fence import ActionItemCommitFence
from datetime import datetime, timedelta, timezone
from typing import Any, Optional, cast
from uuid import uuid4

from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

from config.explicit_reminders import POLICY_REVISION, enabled as reminders_enabled
from database import dream_dirty
from database._client import db, get_firestore_client
from database.account_deletion_marker import account_deletion_document
from database.account_deletion_policy import (
    account_deletion_blocks_access,
    account_deletion_restorable,
    normalize_account_deletion_status,
)
from database.action_items_cache import bump_action_items_list_version
from database.candidates import (
    TASK_INTELLIGENCE_CONTROL_COLLECTION,
    TASK_INTELLIGENCE_CONTROL_DOCUMENT,
)
from database.durable_queue import ProcessOutcome, QueuePolicy, decide_attempt, redrive_patch
from utils.observability.queue_flow_transaction import stage_queue_rows, track_queue_transaction
from database.read_boundary import parse_snapshot_strict
from models.task_intelligence import TaskWorkflowControl

CANDIDATE_INTEGRATION_OUTBOX_COLLECTION = 'candidate_integration_outbox'
CANDIDATE_INTEGRATION_POLICY = QueuePolicy(max_attempts=5, base_backoff_seconds=30, max_backoff_seconds=1800)
# Claim protocol only. The sweeper does not reclaim a processing row on this
# timer; see candidate_integration_sweeper.SWEEP_RECLAIM_AFTER.
CANDIDATE_INTEGRATION_LEASE_SECONDS = 300
# Closed provider-attempt outcomes. The sweeper retries only the retry-safe pair.
# ``in_doubt`` means a create may already exist at the provider. Absent on a failed
# or reclaimed processing row is the legacy unclassified case and is treated the same.
PROVIDER_ATTEMPT_NOT_SENT = 'not_sent'
PROVIDER_ATTEMPT_DEFINITE_ERROR = 'definite_error'
PROVIDER_ATTEMPT_IN_DOUBT = 'in_doubt'
PROVIDER_ATTEMPT_ACCEPTED = 'accepted'
PROVIDER_ATTEMPT_RETRY_SAFE = frozenset({PROVIDER_ATTEMPT_NOT_SENT, PROVIDER_ATTEMPT_DEFINITE_ERROR})
# One document, read and replaced once per sweep. Not a collection-group scan.
SWEEP_CURSOR_COLLECTION = 'candidate_integration_sweep_state'
SWEEP_CURSOR_DOCUMENT = 'cursor'
# Equality-only collection-group scan. Metadata fields only; uid comes from the path.
SWEEP_METADATA_FIELDS = (
    'account_generation',
    'attempt_count',
    'available_at',
    'candidate_id',
    'claimed_at',
    'created_at',
    'export_platform',
    'external_task_id',
    'provider_attempt_outcome',
    'redriven_at',
    'status',
    'task_id',
)
ABANDON_REASONS = frozenset({'stale_abandoned', 'generation_mismatch', 'missing_created_at', 'in_doubt'})
# Same collection ``database.action_items`` writes. Kept here so a claim recovery
# can mark the existing task in the outbox transaction without importing that module.
_ACTION_ITEMS_COLLECTION = 'action_items'


def _firestore(firestore_client: Any = None) -> Any:
    if firestore_client is not None:
        return firestore_client
    return get_firestore_client()


def _integration_outbox_ref(uid: str, candidate_id: str):
    return (
        db.collection('users').document(uid).collection(CANDIDATE_INTEGRATION_OUTBOX_COLLECTION).document(candidate_id)
    )


def _outbox_ref(uid: str, candidate_id: str, *, firestore_client: Any = None):
    return (
        _firestore(firestore_client)
        .collection('users')
        .document(uid)
        .collection(CANDIDATE_INTEGRATION_OUTBOX_COLLECTION)
        .document(candidate_id)
    )


def _control_ref(uid: str, *, firestore_client: Any = None):
    return (
        _firestore(firestore_client)
        .collection('users')
        .document(uid)
        .collection(TASK_INTELLIGENCE_CONTROL_COLLECTION)
        .document(TASK_INTELLIGENCE_CONTROL_DOCUMENT)
    )


class _DocumentPath:
    def __init__(self, path: str):
        self.path = path


def _processing_lease_is_current(payload: dict[str, Any], now: datetime) -> bool:
    if payload.get('status') != 'processing':
        return False
    claimed_at = payload.get('claimed_at')
    if not isinstance(claimed_at, datetime):
        return False
    if claimed_at.tzinfo is None or claimed_at.utcoffset() is None:
        claimed_at = claimed_at.replace(tzinfo=timezone.utc)
    return claimed_at + timedelta(seconds=CANDIDATE_INTEGRATION_LEASE_SECONDS) > now


def _snapshot_dict(snapshot: Any) -> dict[str, Any]:
    payload = snapshot.to_dict()
    return cast(dict[str, Any], payload) if isinstance(payload, dict) else {}


def _recorded_external_task_id(payload: dict[str, Any]) -> Optional[str]:
    external_id = payload.get('external_task_id')
    if isinstance(external_id, str) and external_id:
        return external_id
    return None


def _recorded_export_platform(payload: dict[str, Any]) -> Optional[str]:
    platform = payload.get('export_platform')
    if isinstance(platform, str) and platform:
        return platform
    return None


def recorded_export_action_fields(
    *,
    now: datetime,
    external_task_id: str,
    export_platform: Any = None,
) -> dict[str, Any]:
    """Action-item fields a successful cloud create writes, without ``updated_at``.

    ``update_action_item`` stamps ``updated_at`` itself. A transaction that writes
    the task directly must add that timestamp to the returned dict.
    """
    patch: dict[str, Any] = {
        'exported': True,
        'export_date': now,
        'external_task_id': external_task_id,
    }
    platform = export_platform if isinstance(export_platform, str) and export_platform else None
    if platform is not None:
        patch['export_platform'] = platform
    return patch


class _ClaimApply:
    def __init__(self, lease_token: Optional[str] = None, exported_task_id: Optional[str] = None) -> None:
        self.lease_token = lease_token
        self.exported_task_id = exported_task_id


def _in_doubt_dead_letter_patch(now: datetime) -> dict[str, Any]:
    """Same terminal patch as ``abandon`` for reason ``in_doubt``. Does not clear a recorded id."""
    return {
        'status': 'dead_letter',
        'lease_token': None,
        'updated_at': now,
        'last_error_text': None,
        'dead_letter_reason': 'in_doubt',
        'provider_attempt_outcome': PROVIDER_ATTEMPT_IN_DOUBT,
    }


def _update_outbox(tx, ref, previous, patch):
    tx.update(ref, patch)
    state = patch.get('status')
    old = previous.get('status')
    if old in ('completed', 'suppressed', 'dead_letter'):
        if old == 'dead_letter' and state == 'pending':
            stage_queue_rows(tx, 'candidate_integration_outbox', 'released')
    elif state == 'dead_letter':
        stage_queue_rows(tx, 'candidate_integration_outbox', 'parked')
    elif state in ('completed', 'suppressed'):
        stage_queue_rows(
            tx,
            'candidate_integration_outbox',
            'done',
            accepted_at=previous.get('redriven_at') or previous.get('created_at'),
            disposition='retired' if state == 'suppressed' else 'done',
        )
    elif state == 'failed':
        stage_queue_rows(tx, 'candidate_integration_outbox', 'noop')


def claim_candidate_integration_dispatch(
    uid: str,
    candidate_id: str,
    *,
    account_generation: int,
    now: Optional[datetime] = None,
    lease_seconds: int = CANDIDATE_INTEGRATION_LEASE_SECONDS,
    firestore_client: Any = None,
) -> Optional[str]:
    """Claim a durable accepted-task integration side effect for delivery.

    A row whose outcome is ``in_doubt``, or that already has an external task id,
    is not claimed and is not sent to the provider. An external id marks the
    existing action item exported (including ``export_platform`` when the outbox
    recorded one) and completes the row. ``in_doubt`` without an id is
    dead-lettered in this transaction, the same disposition the sweeper uses.
    A live processing lease is left untouched. Fresh rows and rows whose outcome
    is ``not_sent`` or ``definite_error`` claim as before.
    """

    claim_time = now or datetime.now(timezone.utc)
    client = _firestore(firestore_client)
    outbox_ref = _outbox_ref(uid, candidate_id, firestore_client=client)
    control_ref = _control_ref(uid, firestore_client=client)
    transaction = client.transaction()
    fence = ActionItemCommitFence(uid)

    @track_queue_transaction(firestore.transactional)
    def apply(write_transaction) -> _ClaimApply:
        snapshot = outbox_ref.get(transaction=write_transaction)
        if not snapshot.exists:
            return _ClaimApply()
        payload = _snapshot_dict(snapshot)
        control_snapshot = control_ref.get(transaction=write_transaction)
        control = TaskWorkflowControl()
        if control_snapshot.exists:
            control = parse_snapshot_strict(TaskWorkflowControl, control_snapshot)
        generation_mismatch = (
            payload.get('account_generation') != account_generation or control.account_generation != account_generation
        )
        status = payload.get('status')
        external_id = _recorded_external_task_id(payload)
        task_id = payload.get('task_id')
        live_lease = False
        if status == 'processing':
            claimed_at = payload.get('claimed_at')
            if isinstance(claimed_at, datetime) and claimed_at + timedelta(seconds=lease_seconds) > claim_time:
                live_lease = True
        terminal = status in {'completed', 'suppressed', 'dead_letter'}
        action_ref = None
        action_snapshot = None
        if (
            not generation_mismatch
            and not terminal
            and not live_lease
            and external_id is not None
            and isinstance(task_id, str)
            and task_id
        ):
            action_ref = client.collection('users').document(uid).collection(_ACTION_ITEMS_COLLECTION).document(task_id)
            action_snapshot = action_ref.get(transaction=write_transaction)
        if generation_mismatch:
            _update_outbox(
                write_transaction,
                outbox_ref,
                payload,
                {
                    'status': 'suppressed',
                    'resolution_reason': 'account_generation_mismatch',
                    'updated_at': claim_time,
                },
            )
            return _ClaimApply()
        if terminal or live_lease:
            if live_lease:
                stage_queue_rows(write_transaction, 'candidate_integration_outbox', 'noop')
            return _ClaimApply()
        if (
            payload.get('policy_revision') == POLICY_REVISION
            and not reminders_enabled()
            and external_id is None
            and payload.get('provider_attempt_outcome', 'not_sent') == 'not_sent'
        ):
            _update_outbox(
                write_transaction,
                outbox_ref,
                payload,
                {'status': 'suppressed', 'resolution_reason': 'reminder_policy_disabled', 'updated_at': claim_time},
            )
            return _ClaimApply()
        if external_id is not None:
            if action_ref is not None and action_snapshot is not None and action_snapshot.exists:
                marker = recorded_export_action_fields(
                    now=claim_time,
                    external_task_id=external_id,
                    export_platform=_recorded_export_platform(payload),
                )
                marker['updated_at'] = claim_time
                write_transaction.update(action_ref, marker)
                _update_outbox(
                    write_transaction,
                    outbox_ref,
                    payload,
                    {
                        'status': 'completed',
                        'completed_at': claim_time,
                        'lease_token': None,
                        'updated_at': claim_time,
                        'last_error_text': None,
                        'dead_letter_reason': None,
                        'provider_attempt_outcome': PROVIDER_ATTEMPT_ACCEPTED,
                        'external_task_id': external_id,
                    },
                )
                # The task and outbox writes are now staged; acquire only for
                # this committing branch. Keep the ticket across SDK retries.
                fence.before_commit()
                return _ClaimApply(exported_task_id=task_id if isinstance(task_id, str) else None)
            _update_outbox(write_transaction, outbox_ref, payload, _in_doubt_dead_letter_patch(claim_time))
            return _ClaimApply()
        # Every dispatch path (accept, drain, sweep) claims here, so retry policy lives here.
        # Only a pristine row or a recorded pre-accept failure may reach the provider again;
        # a legacy row with no outcome may already have created the task.
        attempts = int(payload.get('attempt_count', 0) or 0)
        pristine = attempts == 0 and payload.get('status') == 'pending'
        if not pristine and payload.get('provider_attempt_outcome') not in PROVIDER_ATTEMPT_RETRY_SAFE:
            _update_outbox(write_transaction, outbox_ref, payload, _in_doubt_dead_letter_patch(claim_time))
            return _ClaimApply()
        if attempts >= CANDIDATE_INTEGRATION_POLICY.max_attempts:
            patch = _in_doubt_dead_letter_patch(claim_time)
            patch.update(
                {
                    'dead_letter_reason': 'attempt_budget_exhausted',
                    'provider_attempt_outcome': payload.get('provider_attempt_outcome'),
                }
            )
            _update_outbox(write_transaction, outbox_ref, payload, patch)
            return _ClaimApply()
        lease_token = uuid4().hex
        _update_outbox(
            write_transaction,
            outbox_ref,
            payload,
            {
                'status': 'processing',
                'attempt_count': int(payload.get('attempt_count', 0)) + 1,
                'lease_token': lease_token,
                'claimed_at': claim_time,
                'updated_at': claim_time,
                'provider_attempt_outcome': PROVIDER_ATTEMPT_NOT_SENT,
                'external_task_id': None,
            },
        )
        return _ClaimApply(lease_token=lease_token)

    committed = False
    try:
        applied = apply(transaction)
        committed = True
    finally:
        fence.after_commit(committed)
    if applied.exported_task_id is not None:
        bump_action_items_list_version(uid)
        dream_dirty.notify(uid, [('action_items', applied.exported_task_id)])
    return applied.lease_token


def refresh_candidate_integration_lease(
    uid: str,
    candidate_id: str,
    *,
    lease_token: str,
    now: Optional[datetime] = None,
    firestore_client: Any = None,
) -> bool:
    """Re-stamp ``claimed_at`` iff this token still owns a processing row.

    Call this when a worker is about to invoke the provider, including an inline
    accept job that has been queued since the original claim. A False result
    means ownership was lost; the caller must not call the provider. This does
    not increment ``attempt_count`` or mint a new token.
    """
    refresh_time = now or datetime.now(timezone.utc)
    client = _firestore(firestore_client)
    outbox_ref = _outbox_ref(uid, candidate_id, firestore_client=client)
    transaction = client.transaction()

    @firestore.transactional
    def apply(write_transaction):
        snapshot = outbox_ref.get(transaction=write_transaction)
        if not snapshot.exists:
            return False
        payload = _snapshot_dict(snapshot)
        if payload.get('status') != 'processing' or payload.get('lease_token') != lease_token:
            return False
        write_transaction.update(
            outbox_ref,
            {
                'claimed_at': refresh_time,
                'updated_at': refresh_time,
            },
        )
        return True

    return apply(transaction)


def note_candidate_integration_provider_attempt(
    uid: str,
    candidate_id: str,
    *,
    lease_token: str,
    outcome: str,
    now: Optional[datetime] = None,
    firestore_client: Any = None,
    export_platform: Optional[str] = None,
) -> bool:
    """Record the provider attempt before the create is issued.

    A crash after this write and before ``complete`` leaves ``in_doubt``, so the
    sweeper will not send the create again. ``export_platform`` is the app key
    of the create about to be sent, restored onto the action item if that create
    is later recovered from a recorded external id.
    """
    if outcome not in {
        PROVIDER_ATTEMPT_NOT_SENT,
        PROVIDER_ATTEMPT_DEFINITE_ERROR,
        PROVIDER_ATTEMPT_IN_DOUBT,
        PROVIDER_ATTEMPT_ACCEPTED,
    }:
        raise ValueError('unsupported provider attempt outcome')
    noted_at = now or datetime.now(timezone.utc)
    client = _firestore(firestore_client)
    outbox_ref = _outbox_ref(uid, candidate_id, firestore_client=client)
    transaction = client.transaction()

    @firestore.transactional
    def apply(write_transaction):
        snapshot = outbox_ref.get(transaction=write_transaction)
        if not snapshot.exists:
            return False
        payload = _snapshot_dict(snapshot)
        if payload.get('status') != 'processing' or payload.get('lease_token') != lease_token:
            return False
        if (
            payload.get('policy_revision') == POLICY_REVISION
            and not reminders_enabled()
            and payload.get('provider_attempt_outcome', 'not_sent') == 'not_sent'
            and not _recorded_external_task_id(payload)
        ):
            write_transaction.update(
                outbox_ref,
                {'status': 'suppressed', 'resolution_reason': 'reminder_policy_disabled', 'updated_at': noted_at},
            )
            return False
        patch: dict[str, Any] = {
            'provider_attempt_outcome': outcome,
            'updated_at': noted_at,
        }
        if export_platform:
            patch['export_platform'] = export_platform
        write_transaction.update(outbox_ref, patch)
        return True

    return apply(transaction)


def complete_candidate_integration_dispatch(
    uid: str,
    candidate_id: str,
    *,
    account_generation: int,
    lease_token: str,
    succeeded: bool,
    now: Optional[datetime] = None,
    error_text: Optional[str] = None,
    provider_attempt_outcome: Optional[str] = None,
    external_task_id: Optional[str] = None,
    firestore_client: Any = None,
) -> bool:
    completion_time = now or datetime.now(timezone.utc)
    client = _firestore(firestore_client)
    outbox_ref = _outbox_ref(uid, candidate_id, firestore_client=client)
    control_ref = _control_ref(uid, firestore_client=client)
    transaction = client.transaction()

    @track_queue_transaction(firestore.transactional)
    def apply(write_transaction):
        snapshot = outbox_ref.get(transaction=write_transaction)
        if not snapshot.exists:
            return False
        payload = _snapshot_dict(snapshot)
        control_snapshot = control_ref.get(transaction=write_transaction)
        control = TaskWorkflowControl()
        if control_snapshot.exists:
            control = parse_snapshot_strict(TaskWorkflowControl, control_snapshot)
        if payload.get('account_generation') != account_generation or control.account_generation != account_generation:
            _update_outbox(
                write_transaction,
                outbox_ref,
                payload,
                {
                    'status': 'suppressed',
                    'resolution_reason': 'account_generation_mismatch',
                    'updated_at': completion_time,
                },
            )
            return False
        if payload.get('status') != 'processing' or payload.get('lease_token') != lease_token:
            return False

        def _stamp_attempt(patch: dict[str, Any]) -> dict[str, Any]:
            if provider_attempt_outcome is not None:
                patch['provider_attempt_outcome'] = provider_attempt_outcome
            if external_task_id is not None:
                patch['external_task_id'] = external_task_id
            return patch

        if succeeded:
            _update_outbox(
                write_transaction,
                outbox_ref,
                payload,
                _stamp_attempt(
                    {
                        'status': 'completed',
                        'completed_at': completion_time,
                        'lease_token': None,
                        'updated_at': completion_time,
                        'last_error_text': None,
                        'dead_letter_reason': None,
                    }
                ),
            )
            return True
        decision = decide_attempt(
            attempt_count=max(int(payload.get('attempt_count') or 0), 1),
            outcome=ProcessOutcome.retry(error_text or 'integration_failed', reason='integration_failed'),
            policy=CANDIDATE_INTEGRATION_POLICY,
            now=completion_time,
        )
        patch = {
            'status': 'dead_letter' if decision.terminal else 'failed',
            'completed_at': None,
            'lease_token': None,
            'updated_at': completion_time,
            'last_error_text': decision.error_text,
            'dead_letter_reason': decision.reason if decision.terminal else None,
        }
        if decision.available_at is not None:
            patch['available_at'] = decision.available_at
        _update_outbox(write_transaction, outbox_ref, payload, _stamp_attempt(patch))
        return True

    return apply(transaction)


def redrive_candidate_integration_dead_letter(
    uid: str,
    candidate_id: str,
    *,
    account_generation: int,
    now: Optional[datetime] = None,
) -> bool:
    """Move a dead-lettered integration item back to ready by identity."""
    completion_time = now or datetime.now(timezone.utc)
    outbox_ref = _integration_outbox_ref(uid, candidate_id)
    transaction = db.transaction()

    @track_queue_transaction(firestore.transactional)
    def apply(write_transaction):
        snapshot = outbox_ref.get(transaction=write_transaction)
        if not snapshot.exists:
            return False
        payload = _snapshot_dict(snapshot)
        if payload.get('account_generation') != account_generation:
            return False
        if payload.get('status') != 'dead_letter':
            return False
        _update_outbox(write_transaction, outbox_ref, payload, redrive_patch(now=completion_time))
        return True

    return apply(transaction)


def dead_letter_malformed_candidate_integration(
    uid: str,
    candidate_id: str,
    *,
    account_generation: int,
    error_text: str,
    now: Optional[datetime] = None,
) -> bool:
    """Park a malformed outbox row to dead_letter instead of retrying it forever."""
    completion_time = now or datetime.now(timezone.utc)
    outbox_ref = _integration_outbox_ref(uid, candidate_id)
    transaction = db.transaction()

    @track_queue_transaction(firestore.transactional)
    def apply(write_transaction):
        snapshot = outbox_ref.get(transaction=write_transaction)
        if not snapshot.exists:
            return False
        payload = _snapshot_dict(snapshot)
        if payload.get('account_generation') != account_generation:
            return False
        if payload.get('status') in {'completed', 'suppressed', 'dead_letter'}:
            return False
        _update_outbox(
            write_transaction,
            outbox_ref,
            payload,
            {
                'status': 'dead_letter',
                'lease_token': None,
                'updated_at': completion_time,
                'last_error_text': error_text[:2000],
                'dead_letter_reason': 'malformed',
            },
        )
        return True

    return apply(transaction)


def current_task_account_generation(uid: str, *, firestore_client: Any = None) -> int:
    """Current task-workflow generation. A missing control document is generation 0."""
    snapshot = _control_ref(uid, firestore_client=firestore_client).get()
    if not snapshot.exists:
        return TaskWorkflowControl().account_generation
    return parse_snapshot_strict(TaskWorkflowControl, snapshot).account_generation


SWEEP_STATUSES = ('failed', 'processing', 'pending')


def _cursor_owner(path: Any) -> Optional[str]:
    if not isinstance(path, str):
        return None
    parts = path.split('/')
    if len(parts) != 4 or parts[0] != 'users' or parts[2] != CANDIDATE_INTEGRATION_OUTBOX_COLLECTION:
        return None
    return parts[1] if parts[1] and parts[3] else None


def purge_candidate_integration_sweep_cursors(uid: str, *, firestore_client: Any) -> None:
    """Remove only this owner's positions. A competing advance must retry the wipe."""
    ref = firestore_client.collection(SWEEP_CURSOR_COLLECTION).document(SWEEP_CURSOR_DOCUMENT)
    snapshot = ref.get()
    if not snapshot.exists:
        return
    removed = {
        status: firestore.DELETE_FIELD
        for status, path in _snapshot_dict(snapshot).items()
        if _cursor_owner(path) == uid
    }
    if removed:
        ref.update(removed, option=firestore_client.write_option(last_update_time=snapshot.update_time))


def read_candidate_integration_sweep_cursors(*, firestore_client: Any = None) -> dict[str, str]:
    """Last document path visited per status. Missing document means start at the beginning."""
    client = _firestore(firestore_client)
    snapshot = client.collection(SWEEP_CURSOR_COLLECTION).document(SWEEP_CURSOR_DOCUMENT).get()
    if not snapshot.exists:
        return {}
    payload = _snapshot_dict(snapshot)
    cursors: dict[str, str] = {}
    for status, path in payload.items():
        if status in SWEEP_STATUSES and _cursor_owner(path):
            cursors[status] = path
    return cursors


def write_candidate_integration_sweep_cursors(
    cursors: dict[str, str],
    *,
    firestore_client: Any = None,
) -> None:
    """Replace the sweep cursor. One document write per pass."""
    client = _firestore(firestore_client)
    ref = client.collection(SWEEP_CURSOR_COLLECTION).document(SWEEP_CURSOR_DOCUMENT)
    transaction = client.transaction()

    @firestore.transactional
    def apply(write_transaction):
        # Rebuild on each retry, including positions untouched by this pass.
        payload = {}
        for status in SWEEP_STATUSES:
            path = cursors.get(status)
            uid = _cursor_owner(path)
            if not uid or not path:
                continue
            if not client.document(path).get(transaction=write_transaction, field_paths=['status']).exists:
                continue
            marker = account_deletion_document(uid, firestore_client=client).get(transaction=write_transaction)
            wipe_status = normalize_account_deletion_status(
                marker_exists=marker.exists, raw_status=_snapshot_dict(marker).get('wipe_status')
            )
            # A restorable account still owns its rows. Retain scan progress
            # through grace without changing provider dispatch eligibility.
            if account_deletion_restorable(wipe_status) or not account_deletion_blocks_access(wipe_status):
                payload[status] = path
        write_transaction.set(ref, payload)
        return True

    apply(transaction)


def _sweep_row(snapshot: Any) -> Optional[dict[str, Any]]:
    payload = _snapshot_dict(snapshot)
    reference = getattr(snapshot, 'reference', None)
    path = getattr(reference, 'path', '') if reference is not None else ''
    parts = [part for part in str(path).split('/') if part]
    if len(parts) != 4 or parts[0] != 'users' or parts[2] != CANDIDATE_INTEGRATION_OUTBOX_COLLECTION:
        return None
    row = {field: payload.get(field) for field in SWEEP_METADATA_FIELDS}
    row['uid'] = parts[1]
    row['candidate_id'] = parts[3]
    return row


def list_candidate_integration_sweep_rows(
    status: str,
    *,
    limit: int = 200,
    firestore_client: Any = None,
    start_after_path: Optional[str] = None,
) -> tuple[list[dict[str, Any]], bool]:
    """One ordered page of outbox metadata. No task text and no provider call.

    ``status ==`` plus document-name order stays on
    ``candidate_integration_outbox_status_group_ascending`` because ``__name__``
    is the index suffix. ``start_after_path`` continues past rows that stay in
    this status. Do not add a range or a second equality: that would need a
    composite index.

    The bool is True when this page reached the end of the status.
    """
    if limit <= 0:
        return [], True
    client = _firestore(firestore_client)
    query = (
        client.collection_group(CANDIDATE_INTEGRATION_OUTBOX_COLLECTION)
        .where(filter=FieldFilter('status', '==', status))
        .order_by('__name__')
        .select(list(SWEEP_METADATA_FIELDS))
        .limit(limit)
    )
    if start_after_path:
        snapshot = client.document(start_after_path).get()
        if getattr(snapshot, 'exists', False):
            if getattr(snapshot, 'reference', None) is None:
                snapshot.reference = _DocumentPath(start_after_path)
            query = query.start_after(snapshot)
    snapshots = list(query.stream())
    reached_end = len(snapshots) < limit
    rows: list[dict[str, Any]] = []
    for snapshot in snapshots:
        try:
            row = _sweep_row(snapshot)
        except Exception:
            continue
        if row is not None:
            rows.append(row)
    return rows, reached_end


def abandon_candidate_integration_dispatch(
    uid: str,
    candidate_id: str,
    *,
    reason: str,
    now: Optional[datetime] = None,
    firestore_client: Any = None,
) -> bool:
    """Terminal metadata write. Does not read the task or call a provider.

    A live 300s processing lease is left alone so this cannot clobber an in-flight attempt.
    """
    if reason not in ABANDON_REASONS:
        raise ValueError('unsupported dead-letter reason')
    completion_time = now or datetime.now(timezone.utc)
    client = _firestore(firestore_client)
    outbox_ref = _outbox_ref(uid, candidate_id, firestore_client=client)
    transaction = client.transaction()

    @track_queue_transaction(firestore.transactional)
    def apply(write_transaction):
        snapshot = outbox_ref.get(transaction=write_transaction)
        if not snapshot.exists:
            return False
        payload = _snapshot_dict(snapshot)
        if payload.get('status') in {'completed', 'suppressed', 'dead_letter'}:
            return False
        if _processing_lease_is_current(payload, completion_time):
            return False
        patch = {
            'status': 'dead_letter',
            'lease_token': None,
            'updated_at': completion_time,
            'last_error_text': None,
            'dead_letter_reason': reason,
        }
        # Keep an unclassified failure from looking like a fresh pending attempt after redrive.
        if reason == 'in_doubt':
            patch['provider_attempt_outcome'] = PROVIDER_ATTEMPT_IN_DOUBT
        _update_outbox(write_transaction, outbox_ref, payload, patch)
        return True

    return apply(transaction)


def dead_letter_candidate_integration_generation_mismatch(
    uid: str,
    candidate_id: str,
    *,
    now: Optional[datetime] = None,
    firestore_client: Any = None,
) -> str:
    """Dead-letter only when the row is still on an older generation.

    The control document is read in this transaction, not from a sweep cache.
    Returns ``dead_letter``, ``current``, or ``skipped``.
    """
    completion_time = now or datetime.now(timezone.utc)
    client = _firestore(firestore_client)
    outbox_ref = _outbox_ref(uid, candidate_id, firestore_client=client)
    control_ref = _control_ref(uid, firestore_client=client)
    transaction = client.transaction()

    @track_queue_transaction(firestore.transactional)
    def apply(write_transaction):
        snapshot = outbox_ref.get(transaction=write_transaction)
        if not snapshot.exists:
            return 'skipped'
        payload = _snapshot_dict(snapshot)
        if payload.get('status') in {'completed', 'suppressed', 'dead_letter'}:
            return 'skipped'
        if _processing_lease_is_current(payload, completion_time):
            return 'skipped'
        control_snapshot = control_ref.get(transaction=write_transaction)
        control = TaskWorkflowControl()
        if control_snapshot.exists:
            control = parse_snapshot_strict(TaskWorkflowControl, control_snapshot)
        if payload.get('account_generation') == control.account_generation:
            return 'current'
        _update_outbox(
            write_transaction,
            outbox_ref,
            payload,
            {
                'status': 'dead_letter',
                'lease_token': None,
                'updated_at': completion_time,
                'last_error_text': None,
                'dead_letter_reason': 'generation_mismatch',
            },
        )
        return 'dead_letter'

    return apply(transaction)


def complete_candidate_integration_recorded_export(
    uid: str,
    candidate_id: str,
    *,
    external_task_id: str,
    now: Optional[datetime] = None,
    firestore_client: Any = None,
) -> bool:
    """Complete a row whose provider id was already recorded. Does not call the provider."""
    completion_time = now or datetime.now(timezone.utc)
    client = _firestore(firestore_client)
    outbox_ref = _outbox_ref(uid, candidate_id, firestore_client=client)
    transaction = client.transaction()

    @track_queue_transaction(firestore.transactional)
    def apply(write_transaction):
        snapshot = outbox_ref.get(transaction=write_transaction)
        if not snapshot.exists:
            return False
        payload = _snapshot_dict(snapshot)
        if payload.get('status') in {'completed', 'suppressed', 'dead_letter'}:
            return False
        if payload.get('external_task_id') != external_task_id:
            return False
        if _processing_lease_is_current(payload, completion_time):
            return False
        _update_outbox(
            write_transaction,
            outbox_ref,
            payload,
            {
                'status': 'completed',
                'completed_at': completion_time,
                'lease_token': None,
                'updated_at': completion_time,
                'last_error_text': None,
                'dead_letter_reason': None,
                'provider_attempt_outcome': PROVIDER_ATTEMPT_ACCEPTED,
                'external_task_id': external_task_id,
            },
        )
        return True

    return apply(transaction)


def list_candidate_integration_dispatches(
    uid: str,
    *,
    account_generation: int,
    limit: int = 100,
) -> list[dict[str, Any]]:
    query = (
        db.collection('users')
        .document(uid)
        .collection(CANDIDATE_INTEGRATION_OUTBOX_COLLECTION)
        .where(filter=FieldFilter('account_generation', '==', account_generation))
        .where(filter=FieldFilter('status', 'in', ['pending', 'failed', 'processing']))
        .limit(limit)
    )
    rows = [_snapshot_dict(snapshot) for snapshot in query.stream()]
    now = datetime.now(timezone.utc)
    ready: list[dict[str, Any]] = []
    for row in rows:
        available_at = row.get('available_at')
        if isinstance(available_at, datetime) and available_at > now:
            continue
        ready.append(row)
    return ready


__all__ = [
    'ABANDON_REASONS',
    'CANDIDATE_INTEGRATION_LEASE_SECONDS',
    'CANDIDATE_INTEGRATION_POLICY',
    'PROVIDER_ATTEMPT_RETRY_SAFE',
    'SWEEP_METADATA_FIELDS',
    'abandon_candidate_integration_dispatch',
    'claim_candidate_integration_dispatch',
    'complete_candidate_integration_dispatch',
    'complete_candidate_integration_recorded_export',
    'recorded_export_action_fields',
    'current_task_account_generation',
    'dead_letter_candidate_integration_generation_mismatch',
    'dead_letter_malformed_candidate_integration',
    'list_candidate_integration_dispatches',
    'list_candidate_integration_sweep_rows',
    'note_candidate_integration_provider_attempt',
    'read_candidate_integration_sweep_cursors',
    'redrive_candidate_integration_dead_letter',
    'refresh_candidate_integration_lease',
    'write_candidate_integration_sweep_cursors',
]
