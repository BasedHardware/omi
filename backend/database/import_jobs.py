from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, cast

from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

from ._client import db, get_firestore_client, run_transactional

# ImportJobStatus.cancelled; the database layer does not import the API models.
_CANCELLED = 'cancelled'
# The counters and cursor/heartbeat fields a worker reports: all that a progress-only write may change.
IMPORT_JOB_PROGRESS_FIELDS = frozenset(
    {
        'processed_files',
        'conversations_created',
        'conversations_skipped',
        'heartbeat_at',
        'cursor_index',
        'error_count',
        'first_error',
    }
)
STALE_IMPORT_JOB_SECONDS = 1800
STALE_IMPORT_JOB_ERROR = (
    'Import was interrupted before completion. Please re-upload your export to continue; '
    'already imported conversations will be skipped.'
)


def _ensure_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def parse_job_timestamp(value: Any) -> Optional[datetime]:
    """Parse a stored ISO-8601 string or datetime into a tz-aware UTC datetime."""
    if isinstance(value, datetime):
        return _ensure_utc(value)
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        if raw.endswith('Z'):
            raw = raw[:-1] + '+00:00'
        try:
            return _ensure_utc(datetime.fromisoformat(raw))
        except ValueError:
            return None
    return None


_parse_job_timestamp = parse_job_timestamp


def create_import_job(job_data: Dict[str, Any]) -> str:
    """Create a new import job in Firestore."""
    job_id = job_data['id']
    job_ref = db.collection('import_jobs').document(job_id)
    job_ref.set(job_data)
    return job_id


def update_import_job(job_id: str, updates: Dict[str, Any]) -> None:
    """Update an existing import job."""
    job_ref = db.collection('import_jobs').document(job_id)
    job_ref.update(updates)


def update_import_job_unless_cancelled(
    job_id: str, updates: Dict[str, Any], *, worker_id: Optional[str] = None
) -> bool:
    """Apply ``updates`` unless the job was cancelled or deleted; whether they were applied.

    The status is read and the update written in one transaction, so a cancel the
    user makes while a worker writes cannot be overwritten by it.
    """
    job_ref = db.collection('import_jobs').document(job_id)

    @firestore.transactional
    def apply(transaction: Any) -> bool:
        snapshot = job_ref.get(transaction=transaction)
        current: object = snapshot.to_dict() if getattr(snapshot, 'exists', False) else None
        if not isinstance(current, dict) or current.get('status') == _CANCELLED:
            return False
        if worker_id is not None and current.get('worker_id') != worker_id:
            return False
        # Only one worker may claim a pending job. A delayed/duplicate invocation
        # must not restart it or acknowledge another worker's cancellation.
        if updates.get('status') == 'processing' and current.get('status') != 'pending':
            return False
        transaction.update(job_ref, updates)
        return True

    return bool(run_transactional(db, apply))


def cancel_import_job_if_active(job_id: str, *, firestore_client: Any = None) -> bool:
    """Cancel only a pending or processing job, in the transaction that reads its status."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    job_ref = client.collection('import_jobs').document(job_id)

    @firestore.transactional
    def apply(transaction: Any) -> bool:
        snapshot = job_ref.get(transaction=transaction)
        current = snapshot.to_dict() if getattr(snapshot, 'exists', False) else None
        if not current or current.get('status') not in ('pending', 'processing'):
            return False
        transaction.update(
            job_ref,
            {
                'status': _CANCELLED,
                'error': 'Cancelled by user',
                'cancellation_pending': current['status'] == 'processing',
            },
        )
        return True

    return bool(run_transactional(client, apply))


def update_import_job_progress(job_id: str, progress: Dict[str, Any]) -> bool:
    """Write progress counters to a job that still exists, whatever its status; whether they were written.

    For a worker that stops on a cancel: it records the counts it reached, while
    ``status`` and every other field stay as the cancel left them. Only
    ``IMPORT_JOB_PROGRESS_FIELDS`` may be written, and a deleted job is not recreated.
    """
    unexpected = set(progress) - IMPORT_JOB_PROGRESS_FIELDS
    if unexpected:
        raise ValueError(f'not import job progress fields: {sorted(unexpected)}')
    job_ref = db.collection('import_jobs').document(job_id)

    @firestore.transactional
    def apply(transaction: Any) -> bool:
        if not getattr(job_ref.get(transaction=transaction), 'exists', False):
            return False
        transaction.update(job_ref, progress)
        return True

    return bool(run_transactional(db, apply))


def settle_import_job_cancellation(job_id: str, worker_id: str, progress: Dict[str, Any]) -> bool:
    """Acknowledge this worker stopped, atomically with its final counters.

    Only the worker that claimed this still-cancelled job can settle it. Failed
    acknowledgement leaves the cancellation pending rather than inventing counts.
    """
    unexpected = set(progress) - IMPORT_JOB_PROGRESS_FIELDS
    if unexpected:
        raise ValueError(f'not import job progress fields: {sorted(unexpected)}')
    job_ref = db.collection('import_jobs').document(job_id)

    @firestore.transactional
    def apply(transaction: Any) -> bool:
        snapshot = job_ref.get(transaction=transaction)
        current = snapshot.to_dict() if getattr(snapshot, 'exists', False) else None
        if not current or current.get('status') != _CANCELLED or current.get('worker_id') != worker_id:
            return False
        if not current.get('cancellation_pending', False):
            return False
        transaction.update(job_ref, {**progress, 'cancellation_pending': False})
        return True

    return bool(run_transactional(db, apply))


def settle_expired_cancelled_import_job(
    job_id: str,
    *,
    now: Optional[datetime] = None,
    firestore_client: Any = None,
) -> Optional[Dict[str, Any]]:
    """Settle a cancelled job whose active lease already expired (e.g. cancelled between chunks).

    Returns the settled job dict (so the caller can clean up any staged remote archive),
    or ``None`` when the job is not waiting on cancellation settlement with an expired lease.
    """
    client = firestore_client if firestore_client is not None else get_firestore_client()
    job_ref = client.collection('import_jobs').document(job_id)
    current_time = _ensure_utc(now) if now is not None else datetime.now(timezone.utc)
    now_iso = current_time.isoformat()

    @firestore.transactional
    def apply(transaction: Any) -> Optional[Dict[str, Any]]:
        snapshot = job_ref.get(transaction=transaction)
        current: object = snapshot.to_dict() if getattr(snapshot, 'exists', False) else None
        if not isinstance(current, dict):
            return None
        if current.get('status') != _CANCELLED or not current.get('cancellation_pending', False):
            return None
        lease_expires_at = parse_job_timestamp(current.get('lease_expires_at'))
        if lease_expires_at is None or current_time < lease_expires_at:
            return None
        updates = {'cancellation_pending': False, 'heartbeat_at': now_iso}
        transaction.update(job_ref, updates)
        settled = {**current, **updates}
        settled.setdefault('id', job_id)
        return settled

    return cast(Optional[Dict[str, Any]], run_transactional(client, apply))


def release_import_job_lease(
    job_id: str,
    worker_id: str,
    *,
    now: Optional[datetime] = None,
    firestore_client: Any = None,
) -> bool:
    """Expire this worker's active processing lease so a Cloud Tasks retry can take over immediately."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    job_ref = client.collection('import_jobs').document(job_id)
    current_time = _ensure_utc(now) if now is not None else datetime.now(timezone.utc)
    now_iso = current_time.isoformat()

    @firestore.transactional
    def apply(transaction: Any) -> bool:
        snapshot = job_ref.get(transaction=transaction)
        current: object = snapshot.to_dict() if getattr(snapshot, 'exists', False) else None
        if not isinstance(current, dict):
            return False
        if current.get('status') != 'processing' or current.get('worker_id') != worker_id:
            return False
        transaction.update(job_ref, {'lease_expires_at': now_iso, 'heartbeat_at': now_iso})
        return True

    return bool(run_transactional(client, apply))


def get_import_job(job_id: str) -> Optional[Dict[str, Any]]:
    """Get a single import job by ID."""
    job_ref = db.collection('import_jobs').document(job_id)
    job_doc = job_ref.get()
    if getattr(job_doc, "exists", False):
        raw: object = job_doc.to_dict()
        return cast(Dict[str, Any], raw) if isinstance(raw, dict) else None
    return None


def get_import_jobs(uid: str, limit: int = 50) -> List[Dict[str, Any]]:
    """Get all import jobs for a user, ordered by created_at descending."""
    query = (
        db.collection('import_jobs')
        .where(filter=FieldFilter('uid', '==', uid))
        .order_by('created_at', direction='DESCENDING')
        .limit(limit)
    )
    jobs: List[Dict[str, Any]] = []
    for doc in query.stream():
        raw: object = doc.to_dict()
        if isinstance(raw, dict):
            jobs.append(cast(Dict[str, Any], raw))
    return jobs


def delete_import_job(job_id: str) -> None:
    """Delete an import job."""
    job_ref = db.collection('import_jobs').document(job_id)
    job_ref.delete()


def unclaimed_import_upload_can_be_released(job_id: str) -> bool:
    """Only a settled pre-start cancellation has no worker that may need its upload.

    Missing or unavailable state is not proof of ownership. A rejected duplicate
    must leave an active (including cancellation-pending) worker's file alone.
    """
    try:
        job = get_import_job(job_id)
        return bool(
            job
            and job.get('status') == _CANCELLED
            and not job.get('worker_id')
            and not job.get('cancellation_pending', False)
        )
    except Exception:
        return False


def claim_import_job_for_processing(
    job_id: str,
    worker_id: str,
    *,
    now: Optional[datetime] = None,
    lease_seconds: int = 300,
    allow_lease_takeover: bool = False,
    firestore_client: Any = None,
) -> Optional[Dict[str, Any]]:
    """Transactionally claim a pending job or take over an expired processing lease."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    job_ref = client.collection('import_jobs').document(job_id)
    current_time = _ensure_utc(now) if now is not None else datetime.now(timezone.utc)
    now_iso = current_time.isoformat()
    lease_expires_iso = (current_time + timedelta(seconds=lease_seconds)).isoformat()

    @firestore.transactional
    def apply(transaction: Any) -> Optional[Dict[str, Any]]:
        snapshot = job_ref.get(transaction=transaction)
        current: object = snapshot.to_dict() if getattr(snapshot, 'exists', False) else None
        if not isinstance(current, dict):
            return None
        status = current.get('status')
        if status == 'pending':
            pass
        elif status == 'processing' and allow_lease_takeover:
            lease_expires_at = _parse_job_timestamp(current.get('lease_expires_at'))
            if lease_expires_at is None or current_time < lease_expires_at:
                return None
        else:
            return None
        updates: Dict[str, Any] = {
            'status': 'processing',
            'worker_id': worker_id,
            'heartbeat_at': now_iso,
            'lease_expires_at': lease_expires_iso,
        }
        if not current.get('started_at'):
            updates['started_at'] = now_iso
        transaction.update(job_ref, updates)
        claimed = {**current, **updates}
        claimed.setdefault('id', job_id)
        return claimed

    return cast(Optional[Dict[str, Any]], run_transactional(client, apply))


def is_import_job_stale(
    job: Any,
    *,
    now: Optional[datetime] = None,
    stale_after_seconds: int = STALE_IMPORT_JOB_SECONDS,
) -> bool:
    """Return True when an active import job has no fresh lease or heartbeat within ``stale_after_seconds``."""
    if not isinstance(job, dict) or job.get('status') not in ('pending', 'processing'):
        return False
    current_time = _ensure_utc(now) if now is not None else datetime.now(timezone.utc)
    lease_expires_at = parse_job_timestamp(job.get('lease_expires_at'))
    if lease_expires_at is not None and lease_expires_at > current_time:
        return False
    timestamps = [
        ts
        for field in ('lease_expires_at', 'heartbeat_at', 'started_at', 'created_at')
        if (ts := parse_job_timestamp(job.get(field))) is not None
    ]
    if not timestamps:
        return False
    return max(timestamps) < current_time - timedelta(seconds=stale_after_seconds)


def reap_stale_import_job_if_stale(
    job_id: str,
    *,
    now: Optional[datetime] = None,
    stale_after_seconds: int = STALE_IMPORT_JOB_SECONDS,
    firestore_client: Any = None,
) -> Optional[Dict[str, Any]]:
    """Transactionally fail a stale pending/processing import job; return updated dict or None."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    job_ref = client.collection('import_jobs').document(job_id)
    current_time = _ensure_utc(now) if now is not None else datetime.now(timezone.utc)
    now_iso = current_time.isoformat()

    @firestore.transactional
    def apply(transaction: Any) -> Optional[Dict[str, Any]]:
        snapshot = job_ref.get(transaction=transaction)
        current: object = snapshot.to_dict() if getattr(snapshot, 'exists', False) else None
        if not isinstance(current, dict):
            return None
        if current.get('status') not in ('pending', 'processing'):
            return None
        if not is_import_job_stale(current, now=current_time, stale_after_seconds=stale_after_seconds):
            return None
        updates = {
            'status': 'failed',
            'error': STALE_IMPORT_JOB_ERROR,
            'completed_at': now_iso,
            'cancellation_pending': False,
        }
        transaction.update(job_ref, updates)
        reaped = {**current, **updates}
        reaped.setdefault('id', job_id)
        return reaped

    return cast(Optional[Dict[str, Any]], run_transactional(client, apply))


def list_active_import_jobs(limit: int = 500, *, firestore_client: Any = None) -> List[Dict[str, Any]]:
    """List pending or processing import jobs using the single-field status index."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    bounded_limit = max(1, int(limit))
    query = (
        client.collection('import_jobs')
        .where(filter=FieldFilter('status', 'in', ['pending', 'processing']))
        .limit(bounded_limit)
    )
    jobs: List[Dict[str, Any]] = []
    for doc in query.stream():
        raw: object = doc.to_dict()
        if isinstance(raw, dict):
            job = cast(Dict[str, Any], dict(raw))
            job.setdefault('id', doc.id)
            jobs.append(job)
    return jobs
