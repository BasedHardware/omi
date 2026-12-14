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
from database.account_deletion_policy import ACCOUNT_DELETION_GRACE_STATUS, ACCOUNT_DELETION_HOLD_BLOCKED_STATUS

logger = logging.getLogger(__name__)

OVERDUE_DELETION_AFTER = timedelta(days=20)
UNFINISHED_DELETION_STATUSES = (
    ACCOUNT_DELETION_GRACE_STATUS,
    'pending',
    'running',
    'failed',
    'deleting_auth',
    'retrying',
    ACCOUNT_DELETION_HOLD_BLOCKED_STATUS,
)
_REQUEST_TIME_FIELDS = ('wipe_intent_at', 'wipe_queued_at', 'wipe_running_at', 'wipe_failed_at', 'created_at')

POST_DELETE_RECHECK_DELAY = timedelta(days=7)
RECHECK_RETRY_DELAY = timedelta(hours=6)
RECHECK_MAX_PROBE_ATTEMPTS = 5
RECHECK_STATUS_PENDING = 'pending'
RECHECK_STATUS_CLEAN = 'clean'
RECHECK_STATUS_RESIDUAL = 'residual_found'
RECHECK_STATUS_ERROR = 'probe_error'


def _is_aware_datetime(value: Any) -> TypeGuard[datetime]:
    return isinstance(value, datetime) and value.tzinfo is not None and value.utcoffset() is not None


@dataclass
class OverdueDeletions:
    """Unfinished deletions past the limit. Blocked ones are counted apart so they cannot hide the others."""

    active: int = 0
    blocked: int = 0
    undated: int = 0
    oldest_age_days: dict[str, int] = field(default_factory=dict)


def _collection(firestore_client: Any = None) -> Any:
    client = firestore_client if firestore_client is not None else get_data_plane_firestore_client()
    return client.collection('account_deletions')


def scan_overdue_deletions(*, firestore_client: Any = None, now: datetime | None = None) -> OverdueDeletions:
    """Count every unfinished deletion requested more than ``OVERDUE_DELETION_AFTER`` ago."""
    ts = now or datetime.now(timezone.utc)
    found = OverdueDeletions()
    query = _collection(firestore_client).where('wipe_status', 'in', list(UNFINISHED_DELETION_STATUSES))
    for doc in query.stream():
        data = doc.to_dict() or {}
        requested = [value for name in _REQUEST_TIME_FIELDS if _is_aware_datetime(value := data.get(name))]
        if not requested:
            found.undated += 1
            continue
        age = ts - min(requested)
        if age <= OVERDUE_DELETION_AFTER:
            continue
        kind = 'blocked' if data.get('wipe_status') == ACCOUNT_DELETION_HOLD_BLOCKED_STATUS else 'active'
        setattr(found, kind, getattr(found, kind) + 1)
        found.oldest_age_days[kind] = max(found.oldest_age_days.get(kind, 0), age.days)
    return found


def record_t0_recheck(
    uid: str, check_result: dict[str, Any], *, firestore_client: Any = None, now: datetime | None = None
) -> bool:
    """Persist the T+0 result and arm the T+7 recheck on a completed deletion marker."""
    client = firestore_client if firestore_client is not None else get_data_plane_firestore_client()
    doc_ref = client.collection('account_deletions').document(uid)
    due_at = (now or datetime.now(timezone.utc)) + POST_DELETE_RECHECK_DELAY

    @firestore.transactional
    def _write(transaction) -> bool:
        snap = doc_ref.get(transaction=transaction)
        if not snap.exists or (snap.to_dict() or {}).get('wipe_status') != 'completed':
            return False
        transaction.update(
            doc_ref,
            {
                'post_delete_t0_check': check_result,
                'post_delete_t7_status': RECHECK_STATUS_PENDING,
                'post_delete_t7_due_at': due_at,
                'post_delete_t7_attempts': 0,
            },
        )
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


def record_t7_recheck(
    uid: str, check_result: dict[str, Any], *, firestore_client: Any = None, now: datetime | None = None
) -> str:
    """Persist the T+7 result. An unreadable store is retried later; every other outcome is final."""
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
            # The deletion was reopened: its next completion arms a fresh recheck.
            transaction.update(doc_ref, {'post_delete_t7_due_at': firestore.DELETE_FIELD})
            return 'skipped'
        attempts = int(data.get('post_delete_t7_attempts') or 0) + 1
        if residual:
            status = RECHECK_STATUS_RESIDUAL
        elif not probe_failed:
            status = RECHECK_STATUS_CLEAN
        elif attempts >= RECHECK_MAX_PROBE_ATTEMPTS:
            status = RECHECK_STATUS_ERROR
        else:
            status = RECHECK_STATUS_PENDING
        transaction.update(
            doc_ref,
            {
                'post_delete_t7_check': check_result,
                'post_delete_t7_status': status,
                'post_delete_t7_attempts': attempts,
                'post_delete_t7_due_at': (
                    ts + RECHECK_RETRY_DELAY if status == RECHECK_STATUS_PENDING else firestore.DELETE_FIELD
                ),
            },
        )
        return status

    return str(run_transactional(client, _write, transient=True))
