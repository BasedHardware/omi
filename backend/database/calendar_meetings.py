import logging
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, cast

from google.api_core.exceptions import DeadlineExceeded
from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

from ._client import db
from database.document_ids import calendar_meeting_doc_id
from database.firestore_transaction_retry import run_with_transaction_contention_retry
from database.id_sanitizer import clean_id

logger = logging.getLogger(__name__)

_UPSERT_ATTEMPTS = 3
_UPSERT_TIMEOUT_SECONDS = 5.0
_ROLLBACK_TIMEOUT_SECONDS = 0.25


def _get_meetings_collection(uid: str) -> Any:
    """Get user's meetings collection reference"""
    safe_uid = clean_id(uid, "uid")
    return db.collection('users').document(safe_uid).collection('meetings')


def _upsert_meeting_transaction(
    transaction: Any, doc_ref: Any, meeting_data: Dict[str, Any], now: datetime, deadline: float
) -> None:
    """Upsert a natural-key meeting while preserving first-created metadata."""
    client = transaction._client
    api = client._firestore_api
    base_request = {'database': client._database_string}
    metadata = client._rpc_metadata

    def remaining() -> float:
        seconds = deadline - time.monotonic()
        if seconds <= 0:
            raise DeadlineExceeded('Calendar meeting transaction deadline exhausted')
        return seconds

    # Firestore 2.20.0's lifecycle methods use default RPC timeouts and retries.
    # Use the same client API with a shared deadline and retain SDK write encoding.
    response = api.begin_transaction(
        request={**base_request, 'options': transaction._options_protobuf(retry_id=None)},
        metadata=metadata,
        retry=None,
        timeout=remaining(),
    )
    transaction._id = response.transaction
    txn_request = {**base_request, 'transaction': transaction.id}
    try:
        snapshot = doc_ref.get(transaction=transaction, retry=None, timeout=remaining())
        payload = dict(meeting_data)
        payload['synced_at'] = now
        if not snapshot.exists:
            payload['created_at'] = now
        transaction.set(doc_ref, payload, merge=True)
        api.commit(
            request={**txn_request, 'writes': transaction._write_pbs},
            metadata=metadata,
            retry=None,
            timeout=remaining(),
        )
    except Exception:
        rollback_timeout = min(deadline - time.monotonic(), _ROLLBACK_TIMEOUT_SECONDS)
        if transaction.in_progress and rollback_timeout > 0:
            try:
                api.rollback(request=txn_request, metadata=metadata, retry=None, timeout=rollback_timeout)
            except Exception as cleanup_error:
                logger.warning('Calendar meeting transaction rollback failed: %s', type(cleanup_error).__name__)
        raise
    finally:
        transaction._clean_up()


def create_meeting(uid: str, meeting_data: Dict[str, Any]) -> str:
    """
    Create or idempotently upsert a calendar meeting in Firestore.
    Returns the deterministic Firestore document ID.

    NOTE: Times should already be in UTC before calling this function.
    """
    # The natural key needs both fields — meeting_data['x'] raises KeyError
    # on a payload missing either, before the doc-path is even built.
    try:
        calendar_source = meeting_data['calendar_source']
        calendar_event_id = meeting_data['calendar_event_id']
    except KeyError as exc:
        raise ValueError(f'meeting_data missing required field: {exc}') from exc
    # A present-but-None (or otherwise non-string) value must fail loudly
    # naming the field — str(None) == 'None' would otherwise be stored.
    if not isinstance(calendar_source, str):
        raise ValueError(f'calendar_source must be a string, got {type(calendar_source).__name__}')
    if not isinstance(calendar_event_id, str):
        raise ValueError(f'calendar_event_id must be a string, got {type(calendar_event_id).__name__}')
    if not calendar_source.strip():
        raise ValueError('calendar_source must be a non-empty string')
    if not calendar_event_id.strip():
        raise ValueError('calendar_event_id must be a non-empty string')
    safe_uid = clean_id(uid, "uid")
    source = calendar_source.strip()
    event_id = calendar_event_id.strip()
    meeting_id = calendar_meeting_doc_id(safe_uid, source, event_id)
    doc_ref = _get_meetings_collection(safe_uid).document(meeting_id)
    now = datetime.now(timezone.utc)

    # The stored fields must equal the natural-key values: a padded event id
    # otherwise lands in Firestore with whitespace while the lookup queries
    # the stripped value and never matches, so a re-store never hits update.
    payload = dict(meeting_data)
    payload['calendar_source'] = source
    payload['calendar_event_id'] = event_id

    deadline = time.monotonic() + _UPSERT_TIMEOUT_SECONDS

    def upsert(transaction: Any) -> None:
        _upsert_meeting_transaction(transaction, doc_ref, payload, now, deadline)

    run_with_transaction_contention_retry(
        db.transaction,
        upsert,
        operation_name='calendar_meeting_create',
        max_attempts=_UPSERT_ATTEMPTS,
        deadline=deadline,
        reserve_retry_time=False,
    )
    return meeting_id


def update_meeting(uid: str, meeting_id: str, meeting_data: Dict[str, Any]) -> None:
    """
    Update an existing calendar meeting.

    NOTE: Times should already be in UTC before calling this function.
    """
    safe_uid = clean_id(uid, "uid")
    safe_meeting_id = clean_id(meeting_id, "meeting_id")

    payload = dict(meeting_data)
    payload['synced_at'] = datetime.now(timezone.utc)

    # Update document (let write exceptions propagate so caller knows status)
    _get_meetings_collection(safe_uid).document(safe_meeting_id).update(payload)


def get_meeting(uid: str, meeting_id: str) -> Optional[Dict[str, Any]]:
    """Get a calendar meeting by its Firestore document ID"""
    safe_uid = clean_id(uid, "uid")
    safe_meeting_id = clean_id(meeting_id, "meeting_id")

    doc = _get_meetings_collection(safe_uid).document(safe_meeting_id).get()

    if not getattr(doc, "exists", False):
        return None

    raw: object = doc.to_dict()
    data: Dict[str, Any] = cast(Dict[str, Any], raw) if isinstance(raw, dict) else {}
    data['id'] = doc.id
    return data


def get_meeting_id_by_calendar_event(uid: str, calendar_event_id: str, calendar_source: str) -> Optional[str]:
    """
    Find a meeting by its external calendar event ID and source.
    Returns the Firestore document ID if found, None otherwise.
    """
    safe_uid = clean_id(uid, "uid")
    if not calendar_event_id.strip() or not calendar_source.strip():
        return None

    query = (
        _get_meetings_collection(safe_uid)
        .where(filter=FieldFilter('calendar_event_id', '==', calendar_event_id.strip()))
        .where(filter=FieldFilter('calendar_source', '==', calendar_source.strip()))
        .limit(1)
    )

    docs = list(query.stream())
    if docs:
        return str(docs[0].id)

    return None


def _to_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def list_meetings(
    uid: str,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
    limit: int = 50,
    *,
    newest_first: bool = True,
) -> List[Dict[str, Any]]:
    """List calendar meetings, optionally filtered by date range, sorted by start_time (newest first by default)."""
    safe_uid = clean_id(uid, "uid")

    query: Any = _get_meetings_collection(safe_uid)
    if start_date:
        query = query.where(filter=FieldFilter('start_time', '>=', _to_utc(start_date)))
    if end_date:
        query = query.where(filter=FieldFilter('start_time', '<=', _to_utc(end_date)))
    direction = firestore.Query.DESCENDING if newest_first else firestore.Query.ASCENDING
    query = query.order_by('start_time', direction=direction).limit(limit)

    meetings: List[Dict[str, Any]] = []
    for doc in query.stream():
        raw: object = doc.to_dict()
        data: Dict[str, Any] = cast(Dict[str, Any], raw) if isinstance(raw, dict) else {}
        data['id'] = doc.id
        meetings.append(data)

    return meetings


def mark_device_meetings_removed(
    uid: str,
    calendar_source: str,
    start_date: datetime,
    end_date: datetime,
    live_event_ids: set[str],
    now: datetime,
    scan_limit: int = 500,
) -> int:
    """Tombstone ``calendar_source`` meetings starting in the window whose event the device no longer has.

    Sets ``removed_at`` (never deletes); a later upsert of the same event clears it. Returns the count marked.
    """
    page_size = min(scan_limit, 500)
    query = (
        _get_meetings_collection(uid)
        .where(filter=FieldFilter('start_time', '>=', _to_utc(start_date)))
        .where(filter=FieldFilter('start_time', '<=', _to_utc(end_date)))
        .order_by('start_time')
        .order_by('__name__')
        .limit(page_size)
    )
    marked = 0
    page_query = query
    while page := list(page_query.stream()):
        batch = db.batch()
        page_marked = 0
        for doc in page:
            raw: object = doc.to_dict()
            data: Dict[str, Any] = cast(Dict[str, Any], raw) if isinstance(raw, dict) else {}
            if data.get('calendar_source') != calendar_source or data.get('removed_at'):
                continue
            if str(data.get('calendar_event_id') or '') in live_event_ids:
                continue
            batch.update(doc.reference, {'removed_at': now})
            page_marked += 1
        if page_marked:
            batch.commit()
            marked += page_marked
        if len(page) < page_size:
            break
        page_query = query.start_after(page[-1])
    return marked


def delete_meeting(uid: str, meeting_id: str) -> None:
    """Delete a calendar meeting"""
    safe_uid = clean_id(uid, "uid")
    safe_meeting_id = clean_id(meeting_id, "meeting_id")
    _get_meetings_collection(safe_uid).document(safe_meeting_id).delete()


def delete_old_meetings(uid: str, before_date: datetime) -> int:
    """Delete meetings that ended before a certain date. Returns the number of meetings deleted."""
    safe_uid = clean_id(uid, "uid")
    query = _get_meetings_collection(safe_uid).where(filter=FieldFilter('end_time', '<', _to_utc(before_date)))

    deleted_count = 0
    batch = db.batch()
    batch_size = 0

    for doc in query.stream():
        batch.delete(doc.reference)
        batch_size += 1
        deleted_count += 1
        if batch_size >= 500:
            batch.commit()
            batch = db.batch()
            batch_size = 0

    if batch_size > 0:
        batch.commit()

    return deleted_count


def get_meetings_in_time_range(uid: str, start_time: datetime, end_time: datetime) -> List[Dict[str, Any]]:
    """Find meetings that overlap with the given time range, sorted by start_time ascending."""
    safe_uid = clean_id(uid, "uid")
    query = (
        _get_meetings_collection(safe_uid)
        .where(filter=FieldFilter('start_time', '<', _to_utc(end_time)))
        .where(filter=FieldFilter('end_time', '>', _to_utc(start_time)))
        .order_by('start_time', direction=firestore.Query.ASCENDING)
        .limit(10)
    )

    meetings: List[Dict[str, Any]] = []
    for doc in query.stream():
        raw: object = doc.to_dict()
        data: Dict[str, Any] = cast(Dict[str, Any], raw) if isinstance(raw, dict) else {}
        if data.get('removed_at'):
            continue
        data['id'] = doc.id
        meetings.append(data)

    return meetings
