"""
Database operations for Wrapped (yearly recap) stored in users/{uid}/wrapped/{year}.
"""

from datetime import datetime, timezone
from typing import Any, Dict, Optional, cast
import uuid

from google.api_core.exceptions import NotFound

from ._client import db, run_in_transaction

# Collection name under user document
WRAPPED_COLLECTION = 'wrapped'


class WrappedStatus:
    NOT_GENERATED = 'not_generated'
    PROCESSING = 'processing'
    DONE = 'done'
    ERROR = 'error'


def _typed_doc(doc: Any) -> Dict[str, Any]:
    raw: object = doc.to_dict()
    return cast(Dict[str, Any], raw) if isinstance(raw, dict) else {}


def _wrapped_doc_ref(uid: object, year: object):
    """users/{uid}/wrapped/{year} — a valid doc path needs a safe uid and a
    sane 4-digit year. An empty uid makes users//wrapped/2025 (a collection
    path, not a doc); a '/'/'\\'/traversal/control-char uid splits into a
    subcollection path or reads an unintended location; an arbitrary year
    makes a malformed doc id. Reject all before they reach Firestore."""
    if (
        not isinstance(uid, str)
        or not uid.strip()
        or len(uid) > 128
        or any(c in uid for c in ('/', '\\', '\x00', '\r', '\n'))
        or '..' in uid
    ):
        raise ValueError('uid must be a safe document id')
    if not isinstance(year, int) or isinstance(year, bool) or year < 2000 or year > 2100:
        raise ValueError('year must be a valid 4-digit year')
    return db.collection('users').document(uid).collection(WRAPPED_COLLECTION).document(str(year))


def _coerce_timestamp(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)
    if hasattr(value, 'timestamp'):
        return datetime.fromtimestamp(value.timestamp(), tz=timezone.utc)
    return None


def get_wrapped(uid: str, year: int) -> Optional[Dict[str, Any]]:
    """
    Get the wrapped document for a user and year.

    Args:
        uid: User ID
        year: Year (e.g., 2025)

    Returns:
        Wrapped document data or None if not found
    """
    wrapped_ref = _wrapped_doc_ref(uid, year)
    doc = wrapped_ref.get()

    if not getattr(doc, "exists", False):
        return None

    data = _typed_doc(doc)

    # Convert Firestore timestamps to datetime objects
    for field in ['started_at', 'completed_at', 'updated_at']:
        if field in data and data[field]:
            coerced = _coerce_timestamp(data[field])
            if coerced is not None:
                data[field] = coerced

    return data


def create_wrapped(uid: str, year: int) -> Dict[str, Any]:
    """
    Create a new wrapped document with status=processing.

    Args:
        uid: User ID
        year: Year (e.g., 2025)

    Returns:
        The created wrapped document data
    """
    now = datetime.now(timezone.utc)
    wrapped_data: Dict[str, Any] = {
        'year': year,
        'status': WrappedStatus.PROCESSING,
        'started_at': now,
        'updated_at': now,
        'completed_at': None,
        'result': None,
        'error': None,
        'schema_version': 1,
    }

    wrapped_ref = _wrapped_doc_ref(uid, year)
    wrapped_ref.set(wrapped_data)

    return wrapped_data


def claim_wrapped_generation(uid: str, year: int) -> tuple[Dict[str, Any], bool, Optional[str]]:
    """
    Atomically claim the right to generate a wrapped document.

    A done document, or a processing one with a live heartbeat, is left alone. A missing, errored or
    stuck document is reset to processing under a new generation_id, which fences out any earlier worker.

    Returns:
        (wrapped document data, whether this call claimed it, the new generation_id when claimed)
    """
    wrapped_ref = _wrapped_doc_ref(uid, year)

    def claim(transaction: Any) -> tuple[Dict[str, Any], bool, Optional[str]]:
        doc = wrapped_ref.get(transaction=transaction)
        if doc.exists:
            existing = _typed_doc(doc)
            status = existing.get('status')
            if status == WrappedStatus.DONE or (status == WrappedStatus.PROCESSING and not is_wrapped_stuck(existing)):
                return existing, False, None

        now = datetime.now(timezone.utc)
        generation_id = str(uuid.uuid4())
        wrapped_data: Dict[str, Any] = {
            'year': year,
            'status': WrappedStatus.PROCESSING,
            'generation_id': generation_id,
            'started_at': now,
            'updated_at': now,
            'completed_at': None,
            'result': None,
            'error': None,
            'progress': None,
            'schema_version': 1,
        }
        transaction.set(wrapped_ref, wrapped_data)
        return wrapped_data, True, generation_id

    return run_in_transaction(db, claim)


def _update_wrapped(wrapped_ref: Any, update_data: Dict[str, Any], generation_id: Optional[str]) -> bool:
    """Update an existing document. With a generation_id, only while that generation still owns it."""
    if generation_id is not None:

        def write(transaction: Any) -> bool:
            doc = wrapped_ref.get(transaction=transaction)
            if not doc.exists or _typed_doc(doc).get('generation_id') != generation_id:
                return False
            transaction.update(wrapped_ref, update_data)
            return True

        return run_in_transaction(db, write)

    if not getattr(wrapped_ref.get(), "exists", False):
        return False
    try:
        wrapped_ref.update(update_data)
        return True
    except NotFound:
        return False


def update_wrapped_status(
    uid: str,
    year: int,
    status: str,
    result: Optional[Dict[str, Any]] = None,
    error: Optional[str] = None,
    generation_id: Optional[str] = None,
) -> bool:
    """
    Update the status of a wrapped document.

    Args:
        uid: User ID
        year: Year (e.g., 2025)
        status: New status (processing, done, error)
        result: Result payload (only when status=done)
        error: Error message (only when status=error)
        generation_id: When given, write only if this generation still owns the document

    Returns:
        True if updated successfully, False if the document is gone or another generation owns it
    """
    wrapped_ref = _wrapped_doc_ref(uid, year)
    now = datetime.now(timezone.utc)
    update_data: Dict[str, Any] = {
        'status': status,
        'updated_at': now,
    }

    if status == WrappedStatus.DONE:
        update_data['completed_at'] = now
        update_data['result'] = result
        update_data['error'] = None
    elif status == WrappedStatus.ERROR:
        update_data['error'] = error
        update_data['result'] = None

    return _update_wrapped(wrapped_ref, update_data, generation_id)


def update_wrapped_progress(uid: str, year: int, progress: Dict[str, Any], generation_id: Optional[str] = None) -> bool:
    """
    Update the progress of a wrapped generation (heartbeat).

    Args:
        uid: User ID
        year: Year (e.g., 2025)
        progress: Progress info (e.g., {"step": "computing_stats", "pct": 0.5})
        generation_id: When given, write only if this generation still owns the document

    Returns:
        True if updated successfully, False if the document is gone or another generation owns it
    """
    return _update_wrapped(
        _wrapped_doc_ref(uid, year),
        {'progress': progress, 'updated_at': datetime.now(timezone.utc)},
        generation_id,
    )


def reset_wrapped_for_regeneration(uid: str, year: int) -> Dict[str, Any]:
    """
    Reset a stuck or errored wrapped document for regeneration.

    Args:
        uid: User ID
        year: Year (e.g., 2025)

    Returns:
        The updated wrapped document data
    """
    now = datetime.now(timezone.utc)
    wrapped_data: Dict[str, Any] = {
        'year': year,
        'status': WrappedStatus.PROCESSING,
        'started_at': now,
        'updated_at': now,
        'completed_at': None,
        'result': None,
        'error': None,
        'progress': None,
        'schema_version': 1,
    }

    wrapped_ref = _wrapped_doc_ref(uid, year)
    wrapped_ref.set(wrapped_data)

    return wrapped_data


def is_wrapped_stuck(wrapped_data: Dict[str, Any], stale_minutes: int = 15) -> bool:
    """
    Check if a wrapped generation is stuck (no heartbeat for stale_minutes).

    Args:
        wrapped_data: The wrapped document data
        stale_minutes: Minutes after which a processing job is considered stuck

    Returns:
        True if the job appears stuck
    """
    if wrapped_data.get('status') != WrappedStatus.PROCESSING:
        return False

    updated_at_raw = wrapped_data.get('updated_at')
    if not updated_at_raw:
        return True

    updated_at = _coerce_timestamp(updated_at_raw)
    if updated_at is None:
        return True

    now = datetime.now(timezone.utc)
    elapsed = (now - updated_at).total_seconds() / 60

    return elapsed > stale_minutes
