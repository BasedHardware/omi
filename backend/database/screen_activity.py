from datetime import datetime, timezone
from typing import List, Dict, Any, Optional, Tuple, Union, cast

from google.cloud import firestore

from models.screen_activity import ScreenActivityCoverage, ScreenDeviceCoverage

from ._client import data_plane_db as db
import logging

logger = logging.getLogger(__name__)

SCREEN_ACTIVITY_COLLECTION = 'screen_activity'
USERS_COLLECTION = 'users'
SCREEN_ACTIVITY_SUMMARY_ROW_LIMIT = 5000

# Date inputs may arrive as datetime or as pre-formatted 'YYYY-MM-DD HH:MM:SS.mmm' strings.
DateInput = Union[datetime, str]


def normalize_screen_activity_timestamp(value: DateInput, *, end_of_second: bool = False) -> str:
    """Return the one lexicographically sortable timestamp representation stored in Firestore."""
    if isinstance(value, datetime):
        parsed = value
    else:
        raw = str(value).strip()
        try:
            parsed = datetime.fromisoformat(raw.replace('Z', '+00:00'))
        except ValueError as exc:
            raise ValueError('screen activity timestamp must be ISO-8601 compatible') from exc

    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    milliseconds = 999 if end_of_second and parsed.microsecond == 0 else parsed.microsecond // 1000
    return f"{parsed.strftime('%Y-%m-%d %H:%M:%S')}.{milliseconds:03d}"


def get_screen_activity_ids(uid: str) -> List[str]:
    """Return all screen activity document IDs for a user (IDs-only projection).

    Used for bulk operations like account deletion (e.g. to purge derived Pinecone vectors)."""
    if not uid or not str(uid).strip():
        return []
    coll = db.collection(USERS_COLLECTION).document(uid.strip()).collection(SCREEN_ACTIVITY_COLLECTION)
    return [str(doc.id) for doc in coll.select([]).stream()]


def upsert_screen_activity(uid: str, rows: List[Dict[str, Any]]) -> int:
    """Batch write screen activity rows to Firestore users/{uid}/screen_activity/{id}."""
    if not uid or not str(uid).strip():
        raise ValueError('uid must not be empty')
    if not rows:
        return 0

    collection_ref = db.collection(USERS_COLLECTION).document(uid.strip()).collection(SCREEN_ACTIVITY_COLLECTION)
    written = 0

    # Deduplicate rows by document ID preserving the latest row state,
    # preventing Firestore "400 Multiple operations on document in a single commit" errors.
    deduped_rows: List[Tuple[str, Dict[str, Any]]] = []
    seen_ids: set[str] = set()
    for row in reversed(rows):
        raw_row: Any = row
        if not isinstance(raw_row, dict):
            continue
        raw_id = row.get('storageId') or row.get('id')
        if raw_id is None:
            continue
        doc_id = str(raw_id).strip()
        if not doc_id or '/' in doc_id or doc_id in seen_ids:
            continue
        seen_ids.add(doc_id)
        deduped_rows.append((doc_id, row))
    deduped_rows.reverse()

    if not deduped_rows:
        return 0

    # Firestore batch limit is 500; cap chunks at 499 operations to avoid boundary overflow
    for i in range(0, len(deduped_rows), 499):
        chunk = deduped_rows[i : i + 499]
        stored = _stored_rows(collection_ref, [doc_id for doc_id, _ in chunk])
        batch = db.batch()
        pending = 0
        for doc_id, row in chunk:
            doc_data: Dict[str, Any] = {
                'timestamp': str(row.get('timestamp') or ''),
                'appName': str(row.get('appName') or ''),
                'windowTitle': str(row.get('windowTitle') or ''),
                'ocrText': (str(row.get('ocrText') or ''))[:1000],
                # The Firestore/vector ID is device-qualified, while the desktop
                # frame database is addressed by this original numeric ID.
                'localScreenshotId': str(row.get('id') or doc_id),
                # The desktop only creates sync rows from captures admitted by
                # Rewind's local exclusion policy; persist that attestation so
                # automatic selection remains fail closed.
                'captureEligible': row.get('captureEligible') is True,
            }
            if row.get('deviceName'):
                doc_data['deviceName'] = row['deviceName']
            if row.get('clientDeviceId'):
                doc_data['clientDeviceId'] = row['clientDeviceId']
            doc_data['accountGeneration'] = max(0, int(row.get('accountGeneration') or 0))
            retention = row.get('deviceRetentionSeconds')
            if isinstance(retention, int) and retention > 0:
                doc_data['deviceRetentionSeconds'] = retention
            written += 1
            if _same_row(stored.get(doc_id), doc_data):
                continue  # A re-sent row: the replace would bill a write that changes nothing.
            batch.set(collection_ref.document(doc_id), doc_data)
            pending += 1
        if pending:
            batch.commit()

    return written


def _stored_rows(collection_ref: Any, doc_ids: List[str]) -> Dict[str, Dict[str, Any]]:
    """Current documents for one chunk, in one batched read.

    Desktop sync re-sends rows it already uploaded: about 89% of these replaces changed
    nothing (``omi_firestore_noop_writes_by_caller_total``, 24 h to 2026-12-17T21:52Z).
    One read costs a sixth of one write, so the read pays for itself above a 17% no-op rate.
    """
    refs = [collection_ref.document(doc_id) for doc_id in doc_ids]
    stored: Dict[str, Dict[str, Any]] = {}
    for snapshot in db.get_all(refs):
        if getattr(snapshot, 'exists', False):
            stored[str(snapshot.id)] = snapshot.to_dict() or {}
    return stored


def _same_row(stored: Optional[Dict[str, Any]], doc_data: Dict[str, Any]) -> bool:
    """Whether replacing ``stored`` with ``doc_data`` changes nothing: same keys, same scalar values and types."""
    if stored is None or stored.keys() != doc_data.keys():
        return False
    return all(
        type(value) in (str, int, bool, float) and type(stored[key]) is type(value) and stored[key] == value
        for key, value in doc_data.items()
    )


def get_screen_activity(
    uid: str,
    start_date: Optional[DateInput] = None,
    end_date: Optional[DateInput] = None,
    app_filter: Optional[str] = None,
    limit: int = 500,
) -> List[Dict[str, Any]]:
    """Query screen activity by date range with optional app filter."""
    if not uid or not str(uid).strip():
        return []
    collection_ref = db.collection(USERS_COLLECTION).document(uid.strip()).collection(SCREEN_ACTIVITY_COLLECTION)

    query = collection_ref.order_by('timestamp', direction=firestore.Query.ASCENDING)

    if start_date:
        ts = normalize_screen_activity_timestamp(start_date)
        query = query.where(filter=firestore.FieldFilter('timestamp', '>=', ts))
    if end_date:
        ts = normalize_screen_activity_timestamp(end_date, end_of_second=True)
        query = query.where(filter=firestore.FieldFilter('timestamp', '<=', ts))
    if app_filter:
        query = query.where(filter=firestore.FieldFilter('appName', '==', app_filter))

    query = query.limit(limit)

    results: List[Dict[str, Any]] = []
    for doc in query.stream():
        raw: object = doc.to_dict()
        data: Dict[str, Any] = cast(Dict[str, Any], raw) if isinstance(raw, dict) else {}
        data['id'] = doc.id
        results.append(data)

    return results


def get_screen_activity_page(
    uid: str,
    *,
    start_date: Optional[DateInput] = None,
    end_date: Optional[DateInput] = None,
    app_filter: Optional[str] = None,
    limit: int = 500,
    after: Optional[Tuple[str, str]] = None,
) -> Tuple[List[Dict[str, Any]], bool]:
    """Keyset-paginated screen activity ordered by (timestamp, doc id) ascending.

    ``after`` is the ``(timestamp, doc_id)`` pair of the last row from the
    prior page; ordering by ``__name__`` makes resume positions stable even
    when many rows share one timestamp. The app-filtered shape is served by
    the existing ``screen_activity_app_timestamp`` composite index, and the
    unfiltered shape by the automatic single-field timestamp index — both
    index families store ``__name__`` as their final key.

    Fetches ``limit + 1`` rows and returns ``(rows[:limit], has_more)`` so the
    caller can emit a next_cursor only when another row actually exists.
    """
    if not uid or not str(uid).strip():
        return [], False
    collection_ref = db.collection(USERS_COLLECTION).document(uid.strip()).collection(SCREEN_ACTIVITY_COLLECTION)

    query = collection_ref.order_by('timestamp', direction=firestore.Query.ASCENDING).order_by('__name__')

    if start_date:
        ts = normalize_screen_activity_timestamp(start_date)
        query = query.where(filter=firestore.FieldFilter('timestamp', '>=', ts))
    if end_date:
        ts = normalize_screen_activity_timestamp(end_date, end_of_second=True)
        query = query.where(filter=firestore.FieldFilter('timestamp', '<=', ts))
    if app_filter:
        query = query.where(filter=firestore.FieldFilter('appName', '==', app_filter))
    if after is not None:
        timestamp, doc_id = after
        if not doc_id.strip() or '/' in doc_id:
            raise ValueError('screen activity cursor doc id is invalid')
        query = query.start_after({'timestamp': timestamp, '__name__': collection_ref.document(doc_id)})

    query = query.limit(limit + 1)

    results: List[Dict[str, Any]] = []
    for doc in query.stream():
        raw: object = doc.to_dict()
        data: Dict[str, Any] = cast(Dict[str, Any], raw) if isinstance(raw, dict) else {}
        data['id'] = doc.id
        results.append(data)

    return results[:limit], len(results) > limit


def observed_device_coverage(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Observed bounds are not acknowledgements of complete capture or sync."""
    devices: Dict[str, Dict[str, Any]] = {}
    moments: Dict[str, Tuple[str, str]] = {}
    for row in rows:
        device = str(row.get('clientDeviceId') or row.get('deviceName') or 'unknown')
        stamp = row.get('timestamp')
        if not isinstance(stamp, str) or not stamp:
            continue
        try:
            stamp_key = normalize_screen_activity_timestamp(stamp)
        except ValueError:
            continue
        bounds = devices.setdefault(
            device,
            {
                'device_id': device,
                'first_observed_at': stamp,
                'last_observed_at': stamp,
                'synced_through': None,
            },
        )
        first, last = moments.setdefault(device, (stamp_key, stamp_key))
        if stamp_key < first:
            bounds['first_observed_at'] = stamp
        if stamp_key > last:
            bounds['last_observed_at'] = stamp
        moments[device] = (min(first, stamp_key), max(last, stamp_key))
    return [devices[key] for key in sorted(devices)]


def get_screen_activity_summary(
    uid: str,
    start_date: Optional[DateInput] = None,
    end_date: Optional[DateInput] = None,
) -> Dict[str, Any]:
    """Summarize the earliest synced observations, with explicit query coverage.

    OCR gating, deduplication and sync compaction make counts unsuitable for
    estimating elapsed usage. One lookahead row detects a truncated query;
    it never contributes to the aggregate or its observation bounds.
    """
    if not uid or not str(uid).strip():
        return {
            'apps': {},
            'total_screenshots': 0,
            'coverage': ScreenActivityCoverage(
                row_limit=SCREEN_ACTIVITY_SUMMARY_ROW_LIMIT,
                truncated=False,
                first_observed_at=None,
                last_observed_at=None,
            ).model_dump(),
        }
    rows = get_screen_activity(
        uid, start_date=start_date, end_date=end_date, limit=SCREEN_ACTIVITY_SUMMARY_ROW_LIMIT + 1
    )
    truncated = len(rows) > SCREEN_ACTIVITY_SUMMARY_ROW_LIMIT
    rows = rows[:SCREEN_ACTIVITY_SUMMARY_ROW_LIMIT]
    coverage = ScreenActivityCoverage(
        row_limit=SCREEN_ACTIVITY_SUMMARY_ROW_LIMIT,
        truncated=truncated,
        first_observed_at=rows[0].get('timestamp') if rows else None,
        last_observed_at=rows[-1].get('timestamp') if rows else None,
    )

    coverage.devices = [
        ScreenDeviceCoverage(
            device_id=device['device_id'],
            first_observed_at=device['first_observed_at'],
            last_observed_at=device['last_observed_at'],
            synced_through=None,
        )
        for device in observed_device_coverage(rows)
    ]

    apps: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        app_name = row.get('appName') or 'Unknown'
        if app_name not in apps:
            apps[app_name] = {
                'count': 0,
                'first_seen': row.get('timestamp'),
                'last_seen': row.get('timestamp'),
                'window_titles': set[Any](),
            }
        apps[app_name]['count'] += 1
        apps[app_name]['last_seen'] = row.get('timestamp')
        title = row.get('windowTitle', '')
        if title:
            titles: set[Any] = apps[app_name]['window_titles']
            titles.add(title)

    # Convert sets to lists for serialization
    for app_name in apps:
        titles = apps[app_name]['window_titles']
        apps[app_name]['window_titles'] = list(titles)[:10]  # Top 10 titles

    return {
        'apps': apps,
        'total_screenshots': len(rows),
        'coverage': coverage.model_dump(),
    }
