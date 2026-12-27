from google.api_core.exceptions import NotFound

"""
Daily Summaries database module

Structure:
users/{uid}/daily_summaries/{summary_id}
    ├── id: str
    ├── date: str (YYYY-MM-DD)
    ├── created_at: timestamp
    ├── headline: str
    ├── overview: str
    ├── day_emoji: str
    ├── highlights: List[TopicHighlight]
    ├── action_items: List[ActionItemSummary]
    ├── people_mentioned: List[PersonMentioned]
    ├── memorable_moments: List[MemorabeMoment]
    ├── stats: DayStats
    ├── tomorrow_focus: str
    ├── overall_sentiment: str
    └── notification_delivery_completed: bool (push handling acknowledged, including tokenless skip)

users/{uid}/desktop_daily_usage/{date}__{client_device_id}
    ├── date/timezone/client_device_id
    ├── watching_seconds/listening_seconds
    ├── proactive_cards_shown/proactive_cards_acted/ptt_turns
    └── updated_at
"""

from datetime import datetime, timedelta, timezone
from collections.abc import Mapping
from typing import Any, Callable, Dict, List, Optional, cast

from google.cloud.firestore_v1.base_query import FieldFilter
from google.cloud import firestore
from google.api_core.exceptions import FailedPrecondition, GoogleAPICallError, RetryError
from utils.observability.fallback import record_fallback
from utils.other.list_budget import ListReadBudget, budgeted_document_get, budgeted_stream_iter
from database.firestore_retry import FIRESTORE_NO_RETRY
from database.firestore_index_registry import MCP_DAILY_RECORDINGS_QUERY
from database.conversation_markers import (
    BATCH_READ_SECONDS,
    MERGE_FIELDS,
    ConversationMarkersUnavailable,
    UnclearMerge,
    as_deleted,
    merge_is_unclear,
)
from database.conversation_sources import earlier_recaps_readable, shared_summary_source_gone, visible_records
from database.recap_sources import (
    OUTSIDE,
    OWNER,
    later_deletion,
    one_page,
    ready_to_store,
    summary_conversation_ids,
    visible_summaries,
)
from database.live_account_writes import set_for_account
from models.pre_pairing_quarantine import QUARANTINE_FIELD, QUARANTINE_REASON, is_pre_pairing_quarantined, utc_datetime
import logging
from ._client import db, get_firestore_client
from . import redis_db

DAILY_SUMMARIES_COLLECTION = 'daily_summaries'
DESKTOP_DAILY_USAGE_COLLECTION = 'desktop_daily_usage'
# ``created_at`` is stamped when a recap is finished; its conversations were read a little earlier.
_RECAP_WRITING_TIME = timedelta(hours=1)
_MAX_DELETION_RECORDS = 500
_DELETIONS_SECONDS = 2.0


def _is_hidden_daily_summary(row: Mapping[str, Any]) -> bool:
    return is_pre_pairing_quarantined(row) or row.get('hidden') is True


def _shown(uid: str, rows: List[Dict[str, Any]], reader: Optional[str], budget: Any, page: Any) -> List[Dict[str, Any]]:
    """The recaps for this reader, ``OWNER`` or ``OUTSIDE``.

    Without a reader: for the job that writes recaps. It gets whole ones only, and none that names a deleted source.
    """
    if reader is None:
        return visible_records(uid, rows, client=db, budget=budget, summaries=True)
    deleted_later = lambda some: _may_have_lost_words(uid, some, client=db, budget=budget)
    shown = visible_summaries(uid, rows, reader, client=db, budget=budget, page=page, deleted_later=deleted_later)
    return without_deleted_days(uid, shown, budget=budget) if reader == OUTSIDE else shown


DESKTOP_DAILY_USAGE_COUNTER_FIELDS = (
    'watching_seconds',
    'listening_seconds',
    'proactive_cards_shown',
    'proactive_cards_acted',
    'ptt_turns',
)


def upsert_desktop_daily_usage(
    uid: object,
    date: str,
    timezone_name: str,
    client_device_id: str,
    counters: Mapping[str, object],
) -> None:
    """Atomically merge one device's running daily counters by maximum value."""
    # An empty uid/date/client_device_id makes a malformed doc path/id; the
    # counters dict may legitimately omit a counter field. Reject the path
    # inputs and read each counter with a default so neither crashes.
    if not isinstance(uid, str) or not uid.strip():
        raise ValueError('uid must be a non-empty string')
    if not date or not client_device_id:
        raise ValueError('date and client_device_id are required')
    counters = counters or {}
    user_ref = db.collection('users').document(uid)
    usage_ref = user_ref.collection(DESKTOP_DAILY_USAGE_COLLECTION).document(f'{date}__{client_device_id}')
    transaction = db.transaction()

    @firestore.transactional
    def merge_running_totals(write_transaction: Any) -> None:
        snapshot = usage_ref.get(transaction=write_transaction)
        existing_raw = snapshot.to_dict() if getattr(snapshot, 'exists', False) else {}
        existing = existing_raw if isinstance(existing_raw, dict) else {}
        payload: Dict[str, Any] = {
            'date': date,
            'timezone': timezone_name,
            'client_device_id': client_device_id,
            'updated_at': datetime.now(timezone.utc),
        }
        for field in DESKTOP_DAILY_USAGE_COUNTER_FIELDS:
            previous = existing.get(field, 0)
            previous_value = previous if isinstance(previous, int) and not isinstance(previous, bool) else 0
            current = counters.get(field, 0)
            current_value = current if isinstance(current, int) and not isinstance(current, bool) else 0
            payload[field] = max(previous_value, current_value)
        write_transaction.set(usage_ref, payload)

    merge_running_totals(transaction)


def get_desktop_daily_usage(uid: str, date: str) -> Dict[str, int]:
    """Sum every device's counters for one local calendar date.

    A date with no usage documents returns every counter as zero.
    """
    user_ref = db.collection('users').document(uid)
    query = user_ref.collection(DESKTOP_DAILY_USAGE_COLLECTION).where(filter=FieldFilter('date', '==', date))
    totals = {field: 0 for field in DESKTOP_DAILY_USAGE_COUNTER_FIELDS}
    for doc in query.stream():
        raw = doc.to_dict()
        if not isinstance(raw, dict):
            continue
        for field in DESKTOP_DAILY_USAGE_COUNTER_FIELDS:
            value = raw.get(field)
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                totals[field] += value
    return totals


def create_daily_summary(uid: str, summary_data: Dict[str, Any]) -> str:
    """
    Create a new daily summary document. Raises ``ConversationMarkersUnavailable`` if a conversation it was written
    from is gone by now.

    Args:
        uid: User ID
        summary_data: Dictionary containing the summary data

    Returns:
        The summary ID
    """
    user_ref = db.collection('users').document(uid)
    summary_ref = user_ref.collection(DAILY_SUMMARIES_COLLECTION).document(summary_data['id'])
    nothing_deleted_since = ready_to_store(uid, summary_data, client=db)

    def read_first(transaction: Any) -> Dict[str, Any]:
        nothing_deleted_since(transaction)
        return {}

    set_for_account(uid, summary_ref, summary_data, client=db, during_grace=True, read_first=read_first)
    return summary_data['id']


def was_sent(uid: str, date: str) -> bool:
    """Whether a recap of this day reached its owner, also one that is hidden by now. Raises if that can't be read."""
    recaps = db.collection('users').document(uid).collection(DAILY_SUMMARIES_COLLECTION)
    query = recaps.where(filter=FieldFilter('date', '==', date)).select(['notification_delivery_completed'])
    try:
        found = list(query.limit(100).stream(timeout=BATCH_READ_SECONDS, retry=FIRESTORE_NO_RETRY))
    except (GoogleAPICallError, RetryError, TimeoutError) as exc:
        raise ConversationMarkersUnavailable('Recap delivery unavailable') from exc
    return any((doc.to_dict() or {}).get('notification_delivery_completed') for doc in found)


def get_daily_summary(
    uid: str, summary_id: str, *, for_delete: bool = False, public: bool = False, reader: Optional[str] = None
) -> Optional[Dict[str, Any]]:
    """
    Get a single daily summary by ID.

    Args:
        uid: User ID
        summary_id: Summary document ID
        public: For the link that anyone can open. Also None if the recap is not shared, or a source conversation
            is hidden or no longer stored
        reader: Who gets to see it, see ``_shown``

    Returns:
        Summary data dict or None if not found
    """
    user_ref = db.collection('users').document(uid)
    summary_ref = user_ref.collection(DAILY_SUMMARIES_COLLECTION).document(summary_id)
    doc = summary_ref.get()

    if getattr(doc, "exists", False):
        raw: object = doc.to_dict()
        if isinstance(raw, dict) and not _is_hidden_daily_summary(raw):
            if public:
                return raw if raw.get('visibility') == 'shared' and _may_be_public(uid, raw) else None
            if for_delete:
                return cast(Dict[str, Any], raw)
            return next(iter(_shown(uid, [raw], reader, None, None)), None)
    return None


def get_daily_summary_by_date(
    uid: str, date: str, *, read_budget: Optional[ListReadBudget] = None, reader: Optional[str] = None, page: Any = None
) -> Optional[Dict[str, Any]]:
    """
    Get a daily summary by date (YYYY-MM-DD format).

    Args:
        uid: User ID
        date: Date string in YYYY-MM-DD format
        read_budget: Shared allowance for the date query and source verification.
        reader: Who gets to see it, see ``_shown``. If the day has no finished whole recap, one without the parts
            that are gone
        page: From ``one_page`` when a caller reads several days

    Returns:
        Summary data dict or None if not found
    """
    user_ref = db.collection('users').document(uid)
    query = user_ref.collection(DAILY_SUMMARIES_COLLECTION).where(filter=FieldFilter('date', '==', date))
    if reader is not None:
        stored = [doc.to_dict() for doc in budgeted_stream_iter(query.limit(25), read_budget)]
        rows = [row for row in stored if isinstance(row, dict) and not _is_hidden_daily_summary(row)]
        shown = _shown(uid, rows, reader, read_budget, page)
        # A part is there only if the day has no finished whole recap.
        parts = [row for row in shown if not any(row is stored_row for stored_row in rows)]
        return next(iter(parts + shown), None)

    for doc in budgeted_stream_iter(query.limit(5), read_budget):
        raw: object = doc.to_dict()
        if isinstance(raw, dict) and not _is_hidden_daily_summary(raw):
            if _shown(uid, [raw], None, read_budget, None):
                return cast(Dict[str, Any], raw)
    return None


def get_daily_summaries(
    uid: str,
    limit: int = 30,
    offset: int = 0,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    *,
    record_filter: Optional[Callable[[Dict[str, Any]], bool]] = None,
    read_budget: Optional[ListReadBudget] = None,
    reader: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """
    Get list of daily summaries for a user, ordered by date descending.

    Args:
        uid: User ID
        limit: Maximum number of summaries to return
        offset: Number of summaries to skip
        start_date: Filter summaries from this date (YYYY-MM-DD)
        end_date: Filter summaries until this date (YYYY-MM-DD)
        record_filter: Optional response predicate, applied before the returned-row offset/limit.
        read_budget: Bounds the filtered scan's time and total documents, including skipped rows.
        reader: Who gets to see them, see ``_shown``

    Returns:
        List of summary data dicts
    """
    if limit <= 0:
        return []
    offset = max(0, offset)
    user_ref = db.collection('users').document(uid)
    query = user_ref.collection(DAILY_SUMMARIES_COLLECTION)

    if start_date:
        query = query.where(filter=FieldFilter('date', '>=', start_date))
    if end_date:
        query = query.where(filter=FieldFilter('date', '<=', end_date))

    query = query.order_by('date', direction=firestore.Query.DESCENDING)

    summaries: List[Dict[str, Any]] = []
    stream = budgeted_stream_iter(query, read_budget)
    skipped = 0
    pending: List[Dict[str, Any]] = []
    page = one_page()

    def append_visible() -> None:
        nonlocal skipped
        for item in _shown(uid, pending, reader, read_budget, page):
            if skipped < offset:
                skipped += 1
            elif len(summaries) < limit:
                summaries.append(item)
        pending.clear()

    def page_read() -> bool:
        return len(pending) >= min(25, offset - skipped + limit - len(summaries))

    def lost_parts() -> bool:
        """Whether the last day has only a recap without some of its parts so far. A whole one may follow."""
        shown = _shown(uid, pending, reader, read_budget, page)
        parts = [item for item in shown if not any(item is row for row in pending)]
        return any(item.get('date') == pending[-1].get('date') for item in parts)

    rest_of_the_day = False
    try:
        for doc in stream:
            raw: object = doc.to_dict()
            if not isinstance(raw, dict):
                continue
            row = cast(Dict[str, Any], raw)
            if _is_hidden_daily_summary(row):
                continue
            if record_filter is not None and not record_filter(row):
                continue
            if rest_of_the_day and row.get('date') != pending[-1].get('date'):
                rest_of_the_day = False
                append_visible()
                if len(summaries) >= limit:
                    break
            pending.append(row)
            if rest_of_the_day or not page_read():
                continue
            if reader == OWNER and lost_parts():
                rest_of_the_day = True
                continue
            append_visible()
            if len(summaries) >= limit:
                break
        if pending:
            append_visible()
    finally:
        # Stop the ordered stream as soon as the requested visible page is full;
        # it does not reissue growing offset queries or retain skipped documents in memory.
        close = getattr(stream, 'close', None)
        if close is not None:
            close()
    return summaries


def without_deleted_days(
    uid: str, summaries: List[Dict[str, Any]], *, client: Any = None, budget: Any = None, transaction: Any = None
) -> List[Dict[str, Any]]:
    """Leave out recaps that don't list their conversations when one of that day was deleted later.

    A recap with ``conversation_refs`` is checked against its own list by ``visible_summaries``.
    An older one names only some of its conversations or none, so the day decides.
    A failed read raises: the caller must not use the recaps unchecked. The Go link check has the same rule
    (deletedDay, recap_sources.go).
    """
    unlisted = [row for row in summaries if not row.get('conversation_refs')]
    if not unlisted:
        return summaries
    lost = _may_have_lost_words(uid, unlisted, client=client, budget=budget, transaction=transaction)
    return [row for row in summaries if not any(row is one for one in lost)]


def _may_have_lost_words(
    uid: str, summaries: List[Dict[str, Any]], *, client: Any = None, budget: Any = None, transaction: Any = None
) -> List[Dict[str, Any]]:
    """Those of these recaps that can hold words of a conversation that was deleted after they were written."""
    client = client if client is not None else db
    written = [utc_datetime(row.get('created_at')) for row in summaries]
    query = client.collection('users').document(uid).collection('deleted_conversations')
    if all(written):
        query = query.where(filter=FieldFilter('deleted_at', '>=', min(filter(None, written)) - _RECAP_WRITING_TIME))
    query = query.select(['deleted_at', 'started_at', 'created_at', 'has_merged_sources', *MERGE_FIELDS])
    seconds = _DELETIONS_SECONDS if budget is None else min(_DELETIONS_SECONDS, budget.rpc_timeout())
    try:
        found = query.limit(_MAX_DELETION_RECORDS).stream(
            transaction=transaction, retry=FIRESTORE_NO_RETRY, timeout=seconds
        )
        records = {doc.id: as_deleted(doc.to_dict() or {}) for doc in found}
    except (GoogleAPICallError, RetryError, TimeoutError) as exc:
        raise ConversationMarkersUnavailable('Conversation visibility unavailable') from exc
    if budget is not None:
        budget.charge(max(1, len(records)))
    if len(records) == _MAX_DELETION_RECORDS:
        return summaries
    # A merge keeps the words in another conversation. A marker that doesn't say for sure where counts as a deletion.
    records = [
        record for key, record in records.items() if not record.get('sync_merged_into') or merge_is_unclear(record, key)
    ]
    return [row for row in summaries if any(_may_have_covered(row, record) for record in records)]


def _may_have_covered(summary: Mapping[str, Any], record: Mapping[str, Any]) -> bool:
    """Whether the recap can hold words of the deleted conversation. Unknown times count as yes."""
    written, deleted = utc_datetime(summary.get('created_at')), utc_datetime(record.get('deleted_at'))
    if written and deleted and deleted < written - _RECAP_WRITING_TIME:
        return False
    started = utc_datetime(record.get('started_at'))
    # Records before Dec 23 2026 have no start and don't say that the conversation holds others.
    if started is None or record.get('has_merged_sources'):
        return True
    if not earlier_recaps_readable(summary):
        return True  # it was written from recaps of other days, and nobody can say which
    try:
        day = datetime.strptime(str(summary.get('date')), '%Y-%m-%d').replace(tzinfo=timezone.utc)
    except ValueError:
        return True
    # The recap doesn't store its time zone: take the day from UTC+14 to UTC-12.
    # Recaps before June 23 2026 chose their conversations by ``created_at``.
    first, end = day - timedelta(hours=14), day + timedelta(hours=36)
    return any(time and first <= time < end for time in (started, utc_datetime(record.get('created_at'))))


def _may_be_public(uid: str, raw: Dict[str, Any], known: Optional[Dict[str, Any]] = None) -> bool:
    gone = shared_summary_source_gone(uid, raw, client=db, known=known)
    return not gone and bool(without_deleted_days(uid, [raw]))


def may_be_shared(uid: str, summary_id: str) -> bool:
    """Whether the link would open. A closed one must not be handed out."""
    stored = get_daily_summary(uid, summary_id, for_delete=True)
    return bool(stored) and _may_be_public(uid, stored)


def update_daily_summary(uid: str, summary_id: str, summary_data: Dict[str, Any]) -> None:
    """
    Overwrite an existing daily summary in place, preserving the original id.

    Used by the regenerate flow so that re-running generation replaces the
    contents of the summary the user is looking at instead of spawning a
    duplicate doc for the same date.

    A new text does not send the recap again, and it does not open its link: sharing stays as it is stored, but a
    link that a gone source closed stays closed until the next tap on Share.
    Raises ``ConversationMarkersUnavailable`` if a conversation the new text was written from is gone by now, and
    ``NotFound`` if the recap is: a deleted one does not come back.
    """
    user_ref = db.collection('users').document(uid)
    summary_ref = user_ref.collection(DAILY_SUMMARIES_COLLECTION).document(summary_id)
    # Force id back to the existing doc id: the generator always allocates a
    # fresh UUID, and we don't want that leaking into the stored payload
    # where readers key off summary['id'].
    payload: Dict[str, Any] = {**summary_data, 'id': summary_id}
    old = get_daily_summary(uid, summary_id, for_delete=True) or {}
    known: Dict[str, Any] = {}
    try:
        link_opens = old.get('visibility') == 'shared' and _may_be_public(uid, old, known)
    except UnclearMerge:
        link_opens = False  # a broken marker stays broken, and the link with it
    old_source_deleted_since = later_deletion(uid, known, client=db)
    nothing_deleted_since = ready_to_store(uid, payload, client=db)

    def still_opens(stored: Dict[str, Any], transaction: Any) -> bool:
        same = summary_conversation_ids(stored) == summary_conversation_ids(old)
        if not link_opens or not same or old_source_deleted_since(transaction):
            return False
        return bool(without_deleted_days(uid, [stored], transaction=transaction))

    def read_first(transaction: Any) -> Dict[str, Any]:
        nothing_deleted_since(transaction)
        snapshot = summary_ref.get(transaction=transaction)
        if not snapshot.exists:
            raise NotFound('The recap was deleted')
        stored = snapshot.to_dict() or {}
        kept = {key: stored[key] for key in ('visibility', 'notification_delivery_completed') if key in stored}
        if kept.get('visibility') == 'shared' and not still_opens(stored, transaction):
            kept['visibility'] = 'private'
        return kept

    set_for_account(uid, summary_ref, payload, client=db, during_grace=True, read_first=read_first)


def mark_daily_summary_delivery_completed(uid: str, summary_id: str, *, firestore_client: Any = None) -> bool:
    """Record completed push handling independently of backfill/webhook work.

    Patch only delivery metadata, preserving concurrent edits to the recap.
    A tokenless recap also completes push handling without sending anything.
    """
    client = firestore_client if firestore_client is not None else get_firestore_client()
    summary_ref = client.collection('users').document(uid).collection(DAILY_SUMMARIES_COLLECTION).document(summary_id)
    try:
        summary_ref.update({'notification_delivery_completed': True})
        return True
    except NotFound:
        return False


def delete_daily_summary(uid: str, summary_id: str) -> bool:
    """
    Delete a daily summary.

    Args:
        uid: User ID
        summary_id: Summary document ID

    Returns:
        True if deleted successfully
    """
    user_ref = db.collection('users').document(uid)
    summary_ref = user_ref.collection(DAILY_SUMMARIES_COLLECTION).document(summary_id)
    summary_ref.delete()
    redis_db.remove_daily_summary_to_uid(summary_id)
    return True


def set_daily_summary_visibility(uid: str, summary_id: str, visibility: str, *, firestore_client: Any = None) -> bool:
    client = firestore_client if firestore_client is not None else get_firestore_client()
    user_ref = client.collection('users').document(uid)
    summary_ref = user_ref.collection(DAILY_SUMMARIES_COLLECTION).document(summary_id)
    try:
        summary_ref.update({'visibility': visibility})
        return True
    except NotFound:
        return False


def get_summaries_count(uid: str) -> int:
    """
    Get total count of visible daily summaries for a user (excluding hidden/quarantined rows).

    Args:
        uid: User ID

    Returns:
        Count of summaries
    """
    user_ref = db.collection('users').document(uid)
    collection = user_ref.collection(DAILY_SUMMARIES_COLLECTION)
    count_query = collection.count()
    result = count_query.get()
    total = int(result[0][0].value or 0)
    if total <= 0:
        return 0
    hidden_ids: set[str] = set()
    for field in (QUARANTINE_FIELD, 'hidden'):
        for doc in collection.where(filter=FieldFilter(field, '==', True)).select([]).stream():
            hidden_ids.add(doc.id)
    return max(0, total - len(hidden_ids))


def _count_quarantined_day_recordings(
    collection: Any, start: datetime, end: datetime, *, read_budget: Optional[ListReadBudget] = None
) -> int:
    """Count non-discarded, non-recording quarantined conversations in ``[start, end]`` via single-field index."""
    start_utc = utc_datetime(start)
    end_utc = utc_datetime(end)
    if start_utc is None or end_utc is None:
        return 0
    counted: set[str] = set()
    # Either mark alone hides a row, and one row can carry both.
    for field, value in ((QUARANTINE_FIELD, True), ('home_hidden_reason', QUARANTINE_REASON)):
        query = collection.where(filter=FieldFilter(field, '==', value)).select(
            ['started_at', 'discarded', 'recording']
        )
        for snapshot in budgeted_stream_iter(query, read_budget):
            row = snapshot.to_dict() or {}
            if row.get('discarded') is not False or row.get('recording'):
                continue
            started_utc = utc_datetime(row.get('started_at'))
            if started_utc is not None and start_utc <= started_utc <= end_utc:
                counted.add(snapshot.id)
    return len(counted)


def get_day_recording_count(
    uid: str,
    start: datetime,
    end: datetime,
    *,
    firestore_client: Any = None,
    read_budget: Optional[ListReadBudget] = None,
) -> int:
    """Aggregate all non-discarded, non-quarantined recordings by started_at, independent of list caps."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    collection = client.collection('users').document(uid).collection('conversations')
    query = MCP_DAILY_RECORDINGS_QUERY.build(
        collection, {'start': start, 'end': end, 'discarded': False}, field_filter_factory=FieldFilter
    )

    def count_rows(source: Any) -> int:
        aggregation = source.count()
        if read_budget is None:
            rows = aggregation.get()
        else:
            rows = aggregation.get(timeout=read_budget.rpc_timeout(), retry=FIRESTORE_NO_RETRY)
            read_budget.charge()
        return int(rows[0][0].value or 0)

    try:
        total = count_rows(query)
        recordings = count_rows(query.where(filter=FieldFilter('recording', '==', True)))
        quarantined = (
            _count_quarantined_day_recordings(collection, start, end, read_budget=read_budget)
            if total > recordings
            else 0
        )
        return max(0, total - recordings - quarantined)
    except FailedPrecondition:
        record_fallback(
            component='daily_summary',
            from_mode='indexed',
            to_mode='scan',
            reason='other',
            outcome='degraded',
            log=logging.getLogger(__name__),
        )
        # Single-field fallback works during index rollout. Never turn a capped
        # scan into a count: fail explicitly if this fallback cannot finish.
        fallback = (
            collection.where(filter=FieldFilter('started_at', '>=', start))
            .where(filter=FieldFilter('started_at', '<=', end))
            .select(['discarded', 'recording', QUARANTINE_FIELD, 'home_hidden_reason'])
            .limit(10001)
        )
        snapshots = list(budgeted_stream_iter(fallback, read_budget))
        if len(snapshots) > 10000:
            raise RuntimeError('daily_recording_count_incomplete: required index is not ready')
        return sum(
            1
            for snapshot in snapshots
            if (row := (snapshot.to_dict() or {})).get('discarded') is False
            and not row.get('recording')
            and not is_pre_pairing_quarantined(row)
        )


def get_daily_summary_generation_status(
    uid: str, date: str, *, firestore_client: Any = None, read_budget: Optional[ListReadBudget] = None
) -> Optional[dict]:
    client = firestore_client if firestore_client is not None else get_firestore_client()
    reference = client.collection('users').document(uid).collection('daily_summary_generation').document(date)
    snapshot = budgeted_document_get(reference, read_budget)
    return snapshot.to_dict() if snapshot.exists else None


def set_daily_summary_generation_status(uid: str, date: str, status: str, *, firestore_client: Any = None) -> None:
    client = firestore_client if firestore_client is not None else get_firestore_client()
    status_ref = client.collection('users').document(uid).collection('daily_summary_generation').document(date)
    fields = {'status': status, 'updated_at': datetime.now(timezone.utc), 'generated_at': None}
    set_for_account(uid, status_ref, fields, client=client, during_grace=True)
