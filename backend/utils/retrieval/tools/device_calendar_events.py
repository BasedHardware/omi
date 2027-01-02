"""Calendar events the phone app synced from its device calendars, shaped for the chat calendar tool.

The iOS and Android apps upsert EventKit / CalendarContract events into the user's
``meetings`` collection (``POST /v1/calendar/meetings`` with ``calendar_source``
``ios_calendar`` or ``android_calendar``). Meeting notes already read that collection;
this module lets ``get_calendar_events_tool`` read it too, as Google Calendar-shaped
event dicts so the shared renderer formats both sources the same way.

All functions are blocking (Firestore) and must be called through ``run_blocking``.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

import database.calendar_meetings as calendar_db
import database.users as users_db
from utils.conversations.datetime_utils import coerce_utc_datetime

logger = logging.getLogger(__name__)

DEVICE_CALENDAR_KEY = 'device_calendar'
DEVICE_CALENDAR_SOURCES = frozenset({'ios_calendar', 'android_calendar'})
# Bound reads even when removed or unrelated meetings fill entire pages.
DEVICE_MEETING_SCAN_LIMIT = 200
DEVICE_MEETING_MAX_PAGES = 10


@dataclass
class DeviceCalendarResult:
    events: List[Dict[str, Any]]
    truncated: bool
    more_may_exist: bool = False


def device_calendar_connected(uid: str) -> bool:
    integration = users_db.get_integration(uid, DEVICE_CALENDAR_KEY)
    return isinstance(integration, dict) and integration.get('connected') is True


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ''


def _matches(meeting: Dict[str, Any], query: str) -> bool:
    needle = query.casefold().strip()
    if not needle:
        return True
    haystack: List[str] = [_text(meeting.get('title')), _text(meeting.get('notes'))]
    participants = meeting.get('participants')
    if isinstance(participants, list):
        for participant in participants:
            if isinstance(participant, dict):
                haystack.append(_text(participant.get('name')))
                haystack.append(_text(participant.get('email')))
    return any(needle in item.casefold() for item in haystack if item)


def meeting_to_event(meeting: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """A stored meeting as a Google Calendar-shaped event, or None when it has no usable start."""
    start = coerce_utc_datetime(meeting.get('start_time'))
    if start is None:
        return None
    end = coerce_utc_datetime(meeting.get('end_time'))
    if end is None or end <= start:
        duration = meeting.get('duration_minutes')
        minutes = duration if isinstance(duration, int) and duration > 0 else 30
        end = start + timedelta(minutes=minutes)

    attendees: List[Dict[str, str]] = []
    participants = meeting.get('participants')
    if isinstance(participants, list):
        for participant in participants:
            if not isinstance(participant, dict):
                continue
            entry: Dict[str, str] = {}
            name, email = _text(participant.get('name')), _text(participant.get('email'))
            if name:
                entry['displayName'] = name
            if email:
                entry['email'] = email
            if entry:
                attendees.append(entry)

    event: Dict[str, Any] = {
        'id': str(meeting.get('id') or meeting.get('calendar_event_id') or ''),
        'summary': _text(meeting.get('title')) or 'No title',
        'start': {'dateTime': start.isoformat()},  # not-model-facing: payload; rendered via format_span
        'end': {'dateTime': end.isoformat()},  # not-model-facing: payload; rendered via format_span
    }
    if attendees:
        event['attendees'] = attendees
    link = _text(meeting.get('meeting_link'))
    if link:
        event['location'] = link
    notes = _text(meeting.get('notes'))
    if notes:
        event['description'] = notes
    return event


def event_start(event: Dict[str, Any]) -> datetime:
    start = event.get('start') or {}
    parsed = coerce_utc_datetime(start.get('dateTime') or start.get('date'))
    return parsed or datetime.min.replace(tzinfo=timezone.utc)


def _matching_events(
    meetings: Iterable[Dict[str, Any]], search_query: Optional[str], device_only: bool
) -> Iterable[Dict[str, Any]]:
    for meeting in meetings:
        if meeting.get('removed_at'):
            continue
        if device_only and meeting.get('calendar_source') not in DEVICE_CALENDAR_SOURCES:
            continue
        if search_query and not _matches(meeting, search_query):
            continue
        event = meeting_to_event(meeting)
        if event is not None:
            yield event


def read_device_events(
    uid: str,
    time_min: datetime,
    time_max: datetime,
    search_query: Optional[str] = None,
    *,
    google_events: Optional[List[Dict[str, Any]]],
    newest_first: bool,
    max_results: int,
) -> Optional[DeviceCalendarResult]:
    """Events and scan truncation status, or None when the device calendar is not connected.

    When Google is connected, only add meetings the phone synced. Otherwise
    every stored meeting counts.
    """
    if not device_calendar_connected(uid):
        return None
    ongoing = calendar_db.get_meetings_in_time_range(uid, time_min, time_min)
    events: List[Dict[str, Any]] = list(_matching_events(ongoing, search_query, google_events is not None))
    seen: set = set()
    # Read in display order so later pages cannot displace a full result.
    # Mixed Google keyword searches keep their existing newest-first scan.
    descending = newest_first or bool(search_query)
    for _ in range(DEVICE_MEETING_MAX_PAGES):
        page = calendar_db.list_meetings(
            uid, start_date=time_min, end_date=time_max, limit=DEVICE_MEETING_SCAN_LIMIT, newest_first=descending
        )
        fresh = [meeting for meeting in page if meeting.get('id') not in seen]
        seen.update(meeting.get('id') for meeting in fresh)
        events.extend(_matching_events(fresh, search_query, google_events is not None))
        if len(page) < DEVICE_MEETING_SCAN_LIMIT:
            return DeviceCalendarResult(events, truncated=False)
        boundary = coerce_utc_datetime(page[-1].get('start_time'))
        if boundary is not None and descending == newest_first:
            # Count only distinct results that the next device page cannot displace.
            candidates = merge_events(google_events, events) if google_events is not None else events
            if newest_first:
                complete = sum(event_start(e) >= boundary for e in candidates)
            else:
                complete = sum(event_start(e) <= boundary for e in candidates)
            if complete >= max_results:
                return DeviceCalendarResult(events, truncated=False, more_may_exist=True)
        if not fresh or boundary is None:
            # A full page with no progress can still hide rows at the same timestamp.
            return DeviceCalendarResult(events, truncated=True)
        # Inclusive boundary: re-read ties and skip previously seen ids.
        if descending:
            time_max = boundary
        else:
            time_min = boundary
    logger.info('device calendar search stopped at %d pages', DEVICE_MEETING_MAX_PAGES)
    return DeviceCalendarResult(events, truncated=True)


def _identity(event: Dict[str, Any]) -> Tuple[str, datetime]:
    start = event_start(event).replace(second=0, microsecond=0)
    return (str(event.get('summary') or '').casefold().strip(), start)


def merge_events(primary: Iterable[Dict[str, Any]], extra: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """``primary`` plus every ``extra`` event not already present by title and start minute.

    A phone often carries the same Google account as a device calendar, so the same meeting
    arrives from both sources.
    """
    merged = list(primary)
    seen = {_identity(event) for event in merged}
    for event in extra:
        key = _identity(event)
        if key in seen:
            continue
        seen.add(key)
        merged.append(event)
    return merged
