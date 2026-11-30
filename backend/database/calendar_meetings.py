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

logger = logging.getLogger(__name__)

_UPSERT_ATTEMPTS = 3
_UPSERT_TIMEOUT_SECONDS = 5.0
_ROLLBACK_TIMEOUT_SECONDS = 0.25


def _clean_path_id(val: Any, field_name: str) -> str:
    """Validate and normalize document path segments (uid, meeting_id)."""
    if not isinstance(val, str):
        raise ValueError(f"{field_name} must be a string, got {type(val).__name__}")
    cleaned = val.strip()
    if not cleaned:
        raise ValueError(f"{field_name} cannot be empty or whitespace-only")
    if '/' in cleaned or '\\' in cleaned or '\x00' in cleaned:
        raise ValueError(f"{field_name} cannot contain path separator characters")
    return cleaned


def _clean_identifier(val: Any, field_name: str) -> str:
    """Validate and normalize external identifiers (calendar_event_id, calendar_source).

    Does not restrict slashes, as external provider event IDs (e.g. Outlook / Microsoft Graph)
    are frequently base64-derived and legitimately contain slashes.
    """
    if not isinstance(val, str):
        raise ValueError(f"{field_name} must be a string, got {type(val).__name__}")
    cleaned = val.strip()
    if not cleaned:
        raise ValueError(f"{field_name} cannot be empty or whitespace-only")
    return cleaned


def _require_dict(val: object, field_name: str) -> None:
    if not isinstance(val, dict):
        raise ValueError(f"{field_name} must be a dictionary")


def _clamp_limit(val: object) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        raise ValueError(f"limit must be an integer, got {type(val).__name__}")
    return max(1, min(val, 500))


# Backward-compatible alias for path segment cleaning
_clean_id = _clean_path_id


def _get_meetings_collection(uid: str, client: Any | None = None) -> Any:
    """Get user's meetings collection reference"""
    clean_uid = _clean_path_id(uid, "uid")
    firestore_client = client or db
    return firestore_client.collection('users').document(clean_uid).collection('meetings')


def _resolve_meetings_col(uid: str, client: Any | None = None) -> Any:
    if client is not None:
        return _get_meetings_collection(uid, client)
    return _get_meetings_collection(uid)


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


def create_meeting(uid: str, meeting_data: Dict[str, Any], db_client: Any | None = None) -> str:
    """
    Create or idempotently upsert a calendar meeting in Firestore.
    Returns the deterministic Firestore document ID.

    NOTE: Times should already be in UTC before calling this function.
    """
    clean_uid = _clean_path_id(uid, "uid")
    _require_dict(meeting_data, "meeting_data")

    # The natural key needs both fields — meeting_data['x'] raises KeyError
    # on a payload missing either, before the doc-path is even built.
    try:
        calendar_source = meeting_data['calendar_source']
        calendar_event_id = meeting_data['calendar_event_id']
    except KeyError as exc:
        raise ValueError(f'meeting_data missing required field: {exc}') from exc

    clean_source = _clean_identifier(calendar_source, "calendar_source")
    clean_event_id = _clean_identifier(calendar_event_id, "calendar_event_id")

    meeting_id = calendar_meeting_doc_id(clean_uid, clean_source, clean_event_id)
    doc_ref = _resolve_meetings_col(clean_uid, client=db_client).document(meeting_id)
    now = datetime.now(timezone.utc)
    client = db_client or db

    deadline = time.monotonic() + _UPSERT_TIMEOUT_SECONDS

    def upsert(transaction: Any) -> None:
        _upsert_meeting_transaction(transaction, doc_ref, meeting_data, now, deadline)

    run_with_transaction_contention_retry(
        client.transaction,
        upsert,
        operation_name='calendar_meeting_create',
        max_attempts=_UPSERT_ATTEMPTS,
        deadline=deadline,
        reserve_retry_time=False,
    )
    return meeting_id


def update_meeting(uid: str, meeting_id: str, meeting_data: Dict[str, Any], db_client: Any | None = None) -> None:
    """
    Update an existing calendar meeting.

    NOTE: Times should already be in UTC before calling this function.
    """
    clean_uid = _clean_path_id(uid, "uid")
    clean_meeting_id = _clean_path_id(meeting_id, "meeting_id")
    _require_dict(meeting_data, "meeting_data")

    # Update synced_at timestamp (always in UTC for consistent querying)
    meeting_data['synced_at'] = datetime.now(timezone.utc)

    # Fail closed if missing (NotFound propagates instead of creating partial doc via merge-upsert)
    _resolve_meetings_col(clean_uid, client=db_client).document(clean_meeting_id).update(meeting_data)


def get_meeting(uid: str, meeting_id: str, db_client: Any | None = None) -> Optional[Dict[str, Any]]:
    """Get a calendar meeting by its Firestore document ID"""
    clean_uid = _clean_path_id(uid, "uid")
    clean_meeting_id = _clean_path_id(meeting_id, "meeting_id")
    doc = _resolve_meetings_col(clean_uid, client=db_client).document(clean_meeting_id).get()

    if not getattr(doc, "exists", False):
        return None

    raw: object = doc.to_dict()
    data: Dict[str, Any] = cast(Dict[str, Any], raw) if isinstance(raw, dict) else {}
    data['id'] = doc.id
    return data


def get_meeting_id_by_calendar_event(
    uid: str, calendar_event_id: str, calendar_source: str, db_client: Any | None = None
) -> Optional[str]:
    """
    Find a meeting by its external calendar event ID and source.
    Returns the Firestore document ID if found, None otherwise.
    """
    clean_uid = _clean_path_id(uid, "uid")
    clean_event_id = _clean_identifier(calendar_event_id, "calendar_event_id")
    clean_source = _clean_identifier(calendar_source, "calendar_source")

    query = (
        _resolve_meetings_col(clean_uid, client=db_client)
        .where(filter=FieldFilter('calendar_event_id', '==', clean_event_id))
        .where(filter=FieldFilter('calendar_source', '==', clean_source))
        .limit(1)
    )

    docs = list(query.stream())
    if docs:
        return str(docs[0].id)

    return None


def _to_utc(dt: Any) -> datetime:
    """Strictly convert a datetime to UTC."""
    if not isinstance(dt, datetime):
        raise ValueError(f"Expected datetime instance, got {type(dt).__name__}")
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def list_meetings(
    uid: str,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
    limit: int = 50,
    db_client: Any | None = None,
) -> List[Dict[str, Any]]:
    """List calendar meetings, optionally filtered by date range, sorted by start_time descending."""
    clean_uid = _clean_path_id(uid, "uid")
    clamped_limit = _clamp_limit(limit)

    query: Any = _resolve_meetings_col(clean_uid, client=db_client)
    if start_date:
        query = query.where(filter=FieldFilter('start_time', '>=', _to_utc(start_date)))
    if end_date:
        query = query.where(filter=FieldFilter('start_time', '<=', _to_utc(end_date)))
    query = query.order_by('start_time', direction=firestore.Query.DESCENDING).limit(clamped_limit)

    meetings: List[Dict[str, Any]] = []
    for doc in query.stream():
        raw: object = doc.to_dict()
        data: Dict[str, Any] = cast(Dict[str, Any], raw) if isinstance(raw, dict) else {}
        data['id'] = doc.id
        meetings.append(data)

    return meetings


def delete_meeting(uid: str, meeting_id: str, db_client: Any | None = None) -> None:
    """Delete a calendar meeting"""
    clean_uid = _clean_path_id(uid, "uid")
    clean_meeting_id = _clean_path_id(meeting_id, "meeting_id")
    _resolve_meetings_col(clean_uid, client=db_client).document(clean_meeting_id).delete()


def delete_old_meetings(uid: str, before_date: datetime, db_client: Any | None = None) -> int:
    """Delete meetings that ended before a certain date. Returns the number of meetings deleted."""
    clean_uid = _clean_path_id(uid, "uid")
    utc_before = _to_utc(before_date)
    query = _resolve_meetings_col(clean_uid, client=db_client).where(filter=FieldFilter('end_time', '<', utc_before))

    deleted_count = 0
    client = db_client or db
    batch = client.batch()
    batch_size = 0

    for doc in query.stream():
        batch.delete(doc.reference)
        batch_size += 1
        deleted_count += 1
        if batch_size >= 500:
            batch.commit()
            batch = client.batch()
            batch_size = 0

    if batch_size > 0:
        batch.commit()

    return deleted_count


def get_meetings_in_time_range(
    uid: str, start_time: datetime, end_time: datetime, db_client: Any | None = None
) -> List[Dict[str, Any]]:
    """Find meetings that overlap with the given time range, sorted by start_time ascending."""
    clean_uid = _clean_path_id(uid, "uid")
    start_utc = _to_utc(start_time)
    end_utc = _to_utc(end_time)

    query = (
        _resolve_meetings_col(clean_uid, client=db_client)
        .where(filter=FieldFilter('start_time', '<', end_utc))
        .where(filter=FieldFilter('end_time', '>', start_utc))
        .order_by('start_time', direction=firestore.Query.ASCENDING)
        .limit(10)
    )

    meetings: List[Dict[str, Any]] = []
    for doc in query.stream():
        raw: object = doc.to_dict()
        data: Dict[str, Any] = cast(Dict[str, Any], raw) if isinstance(raw, dict) else {}
        data['id'] = doc.id
        meetings.append(data)

    return meetings
