"""Firestore state for account-deletion monitoring.

Owns the overdue-deletion count and the T+0 / T+7 post-deletion verification fields on
``account_deletions/{uid}``. Constraint: single-field queries only (no composite index), no user
content, and no raw account id in any log line.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import logging
from typing import Any, TypeGuard

from google.cloud import firestore

from database._client import get_data_plane_firestore_client, run_transactional
from database.account_deletion_policy import (
    ACCOUNT_DELETION_GRACE_STATUS,
    ACCOUNT_DELETION_HOLD_BLOCKED_STATUS,
    wipe_blocked_by_legal_hold,
)
from database.go_queue_erase import ARMED_AT

logger = logging.getLogger(__name__)

# A grace deletion waits up to 14 days for its due time, so the short limit runs from the due time.
STUCK_DELETION_AFTER = timedelta(hours=72)
OVERDUE_DELETION_AFTER = timedelta(days=20)
# A blocked wipe waits for an operator, a billing failure for its last few queue retries and then for a person.
_PARKED_STATUSES = {ACCOUNT_DELETION_HOLD_BLOCKED_STATUS: 'blocked', 'billing_failed': 'billing_failed'}
UNFINISHED_DELETION_STATUSES = (
    ACCOUNT_DELETION_GRACE_STATUS,
    'pending',
    'running',
    'failed',
    'deleting_auth',
    'retrying',
    'billing_failed',
    ACCOUNT_DELETION_HOLD_BLOCKED_STATUS,
)
_FALLBACK_REQUEST_TIME_FIELDS = ('wipe_queued_at', 'wipe_running_at', 'wipe_failed_at', 'created_at')

POST_DELETE_RECHECK_DELAY = timedelta(days=7)
RECHECK_RETRY_DELAY = timedelta(hours=6)
RECHECK_SKIP_DELAY = timedelta(minutes=15)
RECHECK_MAX_PROBE_ATTEMPTS = 5
RECHECK_STATUS_PENDING = 'pending'
RECHECK_STATUS_CLEAN = 'clean'
RECHECK_STATUS_EXPIRING = 'retained_expiring'
RECHECK_STATUS_TTL_OFF = 'retained_ttl_off'
RECHECK_STATUS_RESIDUAL = 'residual_found'
RECHECK_STATUS_ERROR = 'probe_error'

LEDGER_CURSOR_RESET = {
    'gateway_ledger_wipe_cursor': firestore.DELETE_FIELD,
    'post_delete_t7_ledger_cursor': firestore.DELETE_FIELD,
}
LEDGER_OPT_OUT = {'gateway_ledger_wipe_job_id': firestore.DELETE_FIELD, **LEDGER_CURSOR_RESET}


def is_aware_datetime(value: Any) -> TypeGuard[datetime]:
    return isinstance(value, datetime) and value.tzinfo is not None and value.utcoffset() is not None


@dataclass
class OverdueDeletions:
    """Unfinished deletions that are stuck. Each failure class is counted apart so one cannot hide the others."""

    active: int = 0
    blocked: int = 0
    billing_failed: int = 0
    undated: int = 0
    oldest_age_days: dict[str, int] = field(default_factory=dict)


def _collection(firestore_client: Any = None) -> Any:
    client = firestore_client if firestore_client is not None else get_data_plane_firestore_client()
    return client.collection('account_deletions')


def _handed_back_at(data: dict[str, Any]) -> datetime | None:
    """When a finished wipe became open again: the T+7 check that found leftovers, else its completion."""
    completed_at = data.get('wipe_completed_at')
    if not is_aware_datetime(completed_at):
        return None
    check = data.get('post_delete_t7_check')
    checked_at = check.get('checked_at') if isinstance(check, dict) else None
    return max(completed_at, checked_at) if is_aware_datetime(checked_at) else completed_at


def _last_start(data: dict[str, Any], requested_at: datetime) -> datetime:
    """When the wipe last became free to run: the request, its due time, a hold release or a T+7 re-wipe."""
    completed_at = data.get('grace_actions_completed_at')
    # An immediate request after a restore keeps the due time of the cancelled one, up to 14 days ahead.
    owns_due_time = (
        data.get('wipe_status') == ACCOUNT_DELETION_GRACE_STATUS
        or data.get('wipe_requested_erase_now') is True
        or data.get(ARMED_AT) is not None
        or (is_aware_datetime(completed_at) and completed_at > requested_at)
    )
    due_at = data.get('wipe_due_at') if owns_due_time else None
    times = (due_at, data.get('wipe_blocked_at'), _handed_back_at(data))
    return max([requested_at, *(value for value in times if is_aware_datetime(value))])


def scan_overdue_deletions(*, firestore_client: Any = None, now: datetime | None = None) -> OverdueDeletions:
    """Count parked deletions, those ``STUCK_DELETION_AFTER`` past due, and any older than ``OVERDUE_DELETION_AFTER``."""
    ts = now or datetime.now(timezone.utc)
    found = OverdueDeletions()
    query = _collection(firestore_client).where('wipe_status', 'in', list(UNFINISHED_DELETION_STATUSES))
    for doc in query.stream():
        data = doc.to_dict() or {}
        intent_at = data.get('wipe_intent_at')
        if is_aware_datetime(intent_at):
            requested_at = intent_at
        else:
            fallbacks = [value for name in _FALLBACK_REQUEST_TIME_FIELDS if is_aware_datetime(value := data.get(name))]
            if not fallbacks:
                found.undated += 1
                continue
            requested_at = min(fallbacks)
        # A wipe that finished and was handed back starts a new age.
        age = ts - max(requested_at, _handed_back_at(data) or requested_at)
        kind = (
            'blocked'
            if wipe_blocked_by_legal_hold(data)
            else _PARKED_STATUSES.get(str(data.get('wipe_status')), 'active')
        )
        waited = ts - _last_start(data, requested_at)
        if kind == 'active' and age <= OVERDUE_DELETION_AFTER and waited <= STUCK_DELETION_AFTER:
            continue
        setattr(found, kind, getattr(found, kind) + 1)
        found.oldest_age_days[kind] = max(found.oldest_age_days.get(kind, 0), age.days)
    return found


def record_t0_recheck(
    uid: str, check_result: dict[str, Any], *, firestore_client: Any = None, now: datetime | None = None
) -> bool:
    """Persist the T+0 result on a completed deletion marker, arming T+7 only if completion did not already arm it."""
    client = firestore_client if firestore_client is not None else get_data_plane_firestore_client()
    doc_ref = client.collection('account_deletions').document(uid)
    due_at = (now or datetime.now(timezone.utc)) + POST_DELETE_RECHECK_DELAY

    @firestore.transactional
    def _write(transaction) -> bool:
        snap = doc_ref.get(transaction=transaction)
        if not snap.exists:
            return False
        data = snap.to_dict() or {}
        if data.get('wipe_status') != 'completed':
            return False
        patch: dict[str, Any] = {'post_delete_t0_check': check_result}
        if data.get('post_delete_t7_status') is None:
            patch.update(
                {
                    'post_delete_t7_status': RECHECK_STATUS_PENDING,
                    'post_delete_t7_due_at': due_at,
                    'post_delete_t7_attempts': 0,
                    'post_delete_t7_ledger_cursor': firestore.DELETE_FIELD,
                    'post_delete_t7_pending_residual_since': firestore.DELETE_FIELD,
                }
            )
        transaction.update(doc_ref, patch)
        return True

    return bool(run_transactional(client, _write, transient=True))


def defer_t7_recheck(
    uid: str, *, retry_at: datetime, residual_seen_at: datetime | None = None, firestore_client: Any = None
) -> bool:
    """Push a pending T+7 check back so an unconfigured service does not starve newer rows."""
    client = firestore_client if firestore_client is not None else get_data_plane_firestore_client()
    doc_ref = client.collection('account_deletions').document(uid)

    @firestore.transactional
    def _write(transaction) -> bool:
        snap = doc_ref.get(transaction=transaction)
        if not snap.exists:
            return False
        data = snap.to_dict() or {}
        if data.get('wipe_status') != 'completed' or data.get('post_delete_t7_status') != RECHECK_STATUS_PENDING:
            transaction.update(doc_ref, {'post_delete_t7_due_at': firestore.DELETE_FIELD})
            return False
        current_due = data.get('post_delete_t7_due_at')
        patch: dict[str, Any] = {}
        if not is_aware_datetime(current_due) or current_due < retry_at:
            patch['post_delete_t7_due_at'] = retry_at
        # A concurrent deferral may already have pushed the retry out. Keep the first observation
        # for this wipe without moving a later retry forward or carrying it into a new wipe.
        completed = data.get('wipe_completed_at')
        first = data.get('post_delete_t7_pending_residual_since')
        if (
            residual_seen_at is not None
            and (not is_aware_datetime(completed) or completed <= residual_seen_at)
            and (not is_aware_datetime(first) or residual_seen_at < first)
        ):
            patch['post_delete_t7_pending_residual_since'] = residual_seen_at
        if not patch:
            return False
        transaction.update(doc_ref, patch)
        return True

    return bool(run_transactional(client, _write, transient=True))


def list_due_t7_rechecks(
    limit: int = 25, *, firestore_client: Any = None, now: datetime | None = None
) -> list[dict[str, Any]]:
    """Return the longest-due T+7 rechecks; a finished recheck drops ``post_delete_t7_due_at`` and leaves this query."""
    if limit <= 0:
        return []
    query = (
        _collection(firestore_client)
        .where('post_delete_t7_due_at', '<=', now or datetime.now(timezone.utc))
        .order_by('post_delete_t7_due_at')
        .limit(limit)
    )
    return [(doc.to_dict() or {}) | {'uid': doc.id} for doc in query.stream()]


def is_ledger_wipe_job(data: dict[str, Any]) -> bool:
    """An older writer may merge a new job over a cancelled job's opt-in."""
    job_id = data.get('wipe_job_id')
    return isinstance(job_id, str) and bool(job_id.strip()) and data.get('gateway_ledger_wipe_job_id') == job_id


def matches_ledger_wipe(
    data: dict[str, Any], expected: tuple[str, datetime] | None, expected_cursor: dict[str, Any] | None = None
) -> bool:
    """A T+7 probe cannot finish or reopen a different job or a later completion of the same job."""
    if expected is None:
        return not is_ledger_wipe_job(data)
    job_id, completed_at = expected
    return (
        is_ledger_wipe_job(data)
        and data.get('wipe_job_id') == job_id
        and data.get('post_delete_t7_ledger_cursor') == expected_cursor
        and data.get('wipe_completed_at') == completed_at
        and data.get('post_delete_t7_status') == RECHECK_STATUS_PENDING
    )


def record_t7_recheck(
    uid: str,
    check_result: dict[str, Any],
    *,
    firestore_client: Any = None,
    now: datetime | None = None,
    expected_ledger_wipe: tuple[str, datetime] | None = None,
    expected_ledger_cursor: dict[str, Any] | None = None,
    ledger_progress: dict[str, Any] | None = None,
) -> str:
    """Persist the T+7 result. An unreadable store is retried later; leftovers re-run the wipe (the service)."""
    client = firestore_client if firestore_client is not None else get_data_plane_firestore_client()
    doc_ref = client.collection('account_deletions').document(uid)
    ts = now or datetime.now(timezone.utc)
    residual = bool(check_result.get('residual'))
    probe_failed = bool(check_result.get('probe_errors'))

    @firestore.transactional
    def _write(transaction) -> str:
        snap = doc_ref.get(transaction=transaction)
        if not snap.exists:
            return 'missing'
        data = snap.to_dict() or {}
        if data.get('wipe_status') != 'completed' or data.get('post_delete_t7_status') != RECHECK_STATUS_PENDING:
            # A stale ledger worker must not write into the next generation, even to clear its schedule.
            if expected_ledger_wipe is None:
                transaction.update(doc_ref, {'post_delete_t7_due_at': firestore.DELETE_FIELD})
            return 'skipped'
        if not matches_ledger_wipe(data, expected_ledger_wipe, expected_ledger_cursor):
            return 'skipped'
        if ledger_progress is not None and not residual and not probe_failed:
            current_due = data.get('post_delete_t7_due_at')
            if expected_ledger_wipe is None or (is_aware_datetime(current_due) and current_due > ts):
                return 'skipped'
            job_id, completed_at = expected_ledger_wipe
            transaction.update(
                doc_ref,
                {
                    'post_delete_t7_ledger_cursor': {**ledger_progress, 'job_id': job_id, 'completed_at': completed_at},
                    'post_delete_t7_due_at': ts + RECHECK_SKIP_DELAY,
                },
            )
            return RECHECK_STATUS_PENDING
        attempts = int(data.get('post_delete_t7_attempts') or 0) + 1
        if residual:
            status = RECHECK_STATUS_RESIDUAL
        elif not probe_failed:
            status = check_result.get('gateway_ledger_retention', RECHECK_STATUS_CLEAN)
        elif attempts >= RECHECK_MAX_PROBE_ATTEMPTS:
            status = RECHECK_STATUS_ERROR
        else:
            status = RECHECK_STATUS_PENDING
        patch: dict[str, Any] = {
            'post_delete_t7_check': check_result,
            'post_delete_t7_ledger_cursor': firestore.DELETE_FIELD,
            'post_delete_t7_status': status,
            'post_delete_t7_attempts': attempts,
            'post_delete_t7_due_at': (
                ts + RECHECK_RETRY_DELAY if status == RECHECK_STATUS_PENDING else firestore.DELETE_FIELD
            ),
        }
        if status != RECHECK_STATUS_PENDING:
            patch['post_delete_t7_pending_residual_since'] = firestore.DELETE_FIELD
        transaction.update(doc_ref, patch)
        return status

    return str(run_transactional(client, _write, transient=True))
