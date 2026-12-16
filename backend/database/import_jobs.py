from typing import Any, Dict, List, Optional, cast

from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

from ._client import db, get_firestore_client, run_transactional

# ImportJobStatus.cancelled; the database layer does not import the API models.
_CANCELLED = 'cancelled'
# The counters a worker reports: all that a progress-only write may change.
IMPORT_JOB_PROGRESS_FIELDS = frozenset({'processed_files', 'conversations_created', 'conversations_skipped'})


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
