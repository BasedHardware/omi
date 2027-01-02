"""
Calendar event linking for conversations.

Detects and links conversations to Google Calendar events when they overlap in time.
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import database.conversations as conversations_db
import database.users as users_db
from models.conversation import CalendarEventLink
from utils.conversations import calendar_specificity
from utils.conversations.calendar_utils import extract_attendees, parse_event_times
from utils.retrieval.tools.calendar_tools import (
    get_google_calendar_events,
    get_google_calendar_event,
    update_google_calendar_event,
)
from utils.retrieval.tools.google_utils import refresh_google_token
from utils.executors import run_blocking, db_executor
from utils.integration_telemetry import (
    GOOGLE_CALENDAR,
    IntegrationTelemetryContext,
    emit_sync_attempted,
    emit_sync_failed,
    emit_sync_succeeded,
)
from utils.share_links import build_share_url

logger = logging.getLogger(__name__)

# Minimum overlap duration in seconds to consider a match (10 seconds)
MIN_OVERLAP_SECONDS = 10

# Minimum overlap percentage of event duration to consider a match (50%)
MIN_OVERLAP_PERCENTAGE = 0.50

# Capture-gap ceiling: events longer than this (all-day blocks, travel days)
# are never reported as "not captured" — nobody records a 9h block end to end.
MAX_CAPTURE_GAP_EVENT_SECONDS = 8 * 60 * 60


def _event_title(event: Dict[str, Any]) -> str:
    """The event's title, or the missing-field fallback when the summary is unusable.

    Google omits ``summary`` for untitled events, but some provider rows carry a
    null, empty or whitespace-only value instead; the ``get`` default never fires
    for those and ``str(None)`` would surface the literal ``None`` (blanks render
    empty) where these helpers already have an ``Untitled Event`` fallback.
    """
    summary = event.get('summary')
    if isinstance(summary, str) and summary.strip():
        return summary
    return 'Untitled Event'


def _as_utc(value) -> Optional[datetime]:
    if not isinstance(value, datetime):
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def event_attendance_excluded(event: Dict[str, Any]) -> bool:
    """True when the event is cancelled, or the authorized user declined it.

    Google Calendar keeps cancelled instances and events the user answered "No"
    to in the primary feed; neither proves the user was in a meeting, so neither
    may keep a discarded conversation or surface as a capture gap.
    """
    if str(event.get('status', '')).strip().lower() == 'cancelled':
        return True
    attendees_raw = event.get('attendees')
    if not isinstance(attendees_raw, list):
        return False
    for attendee in attendees_raw:
        if not isinstance(attendee, dict):
            continue
        if attendee.get('self') and str(attendee.get('responseStatus', '')).strip().lower() == 'declined':
            return True
    return False


def select_overlapping_calendar_event(
    events: List[Dict[str, Any]],
    conversation_start: datetime,
    conversation_end: datetime,
    *,
    require_accepted: bool = False,
    conversation: Any = None,
) -> Optional[Dict[str, Any]]:
    """Pick the Google Calendar event that best overlaps the conversation window.

    Pure on the raw Google event payloads so the matching rules are testable
    without a live provider. An overlap must be at least ``MIN_OVERLAP_SECONDS``
    long and cover ``MIN_OVERLAP_PERCENTAGE`` of either the event or the
    conversation — the OR is deliberate: a short recording wholly inside a long
    meeting matches through conversation coverage. With ``require_accepted`` the
    same rules apply but cancelled events and events the user declined are
    skipped (the discard-override path); the auto-link path keeps its current
    behavior of matching any overlapping event. Given the ``conversation`` being
    linked, the specificity rules of ``calendar_specificity`` choose among them.
    """
    best_match: Optional[Dict[str, Any]] = None
    best_overlap_seconds = 0.0
    specific = conversation is not None and calendar_specificity.enabled()

    conversation_duration = (conversation_end - conversation_start).total_seconds()

    for event in events:
        if require_accepted and event_attendance_excluded(event):
            continue
        start_raw = event.get('start')
        if not isinstance(start_raw, dict) or start_raw.get('dateTime') is None:
            continue

        event_start, event_end = parse_event_times(event)
        if event_start is None or event_end is None:
            continue

        overlap_start = max(event_start, conversation_start)
        overlap_end = min(event_end, conversation_end)
        overlap_duration = (overlap_end - overlap_start).total_seconds()

        if overlap_duration <= 0:
            continue

        event_duration = (event_end - event_start).total_seconds()
        overlap_pct_of_event = overlap_duration / event_duration if event_duration > 0 else 0
        overlap_pct_of_conversation = overlap_duration / conversation_duration if conversation_duration > 0 else 0

        # Must meet the absolute time threshold AND cover a meaningful portion
        # of either the event or the conversation — prevents a short recording
        # from spuriously linking to a multi-hour all-day block.
        meets_time_criteria = overlap_duration >= MIN_OVERLAP_SECONDS
        meets_percentage_criteria = (
            overlap_pct_of_event >= MIN_OVERLAP_PERCENTAGE or overlap_pct_of_conversation >= MIN_OVERLAP_PERCENTAGE
        )

        if not (meets_time_criteria and meets_percentage_criteria):
            continue
        score = overlap_duration
        if specific:
            names, emails = extract_attendees(event)
            reason = calendar_specificity.rejection(
                conversation,
                overlap_seconds=overlap_duration,
                event_start=event_start,
                event_end=event_end,
                remote=bool(event.get('hangoutLink') or event.get('conferenceData'))
                or calendar_specificity.is_remote_text(event.get('location'), event.get('description')),
                keywords=calendar_specificity.event_keywords(event.get('summary'), [*names, *emails]),
            )
            if reason is not None:
                calendar_specificity.reject('google', reason, conversation)
                continue
            score = calendar_specificity.specificity(overlap_duration, event_duration, conversation_duration)
        if score > best_overlap_seconds:
            best_overlap_seconds = score
            best_match = event

    return best_match


def select_capture_gaps(
    events: List[Dict[str, Any]],
    conversations: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Confirmed, timed calendar events with no overlapping kept conversation.

    The capture-gap surface (SCA-381): honesty about what was booked but never
    recorded, without minting conversation documents. An event qualifies when it
    is confirmed (not cancelled, not tentative, not declined by the user), has
    timed bounds no longer than ``MAX_CAPTURE_GAP_EVENT_SECONDS`` (all-day
    blocks parse to midnight bounds and exceed the ceiling), and no
    non-discarded conversation overlaps it by at least ``MIN_OVERLAP_SECONDS``
    — the same floor the linker applies, so a sub-10s blip is not "capture".
    """
    conversation_windows: List[tuple[datetime, datetime]] = []
    for conversation in conversations:
        if conversation.get('discarded'):
            continue
        start = _as_utc(conversation.get('started_at'))
        end = _as_utc(conversation.get('finished_at'))
        if start is None or end is None or end <= start:
            continue
        conversation_windows.append((start, end))

    rows: List[Dict[str, Any]] = []
    for event in events:
        if event_attendance_excluded(event):
            continue
        if str(event.get('status', 'confirmed')).strip().lower() != 'confirmed':
            continue
        event_start, event_end = parse_event_times(event)
        if event_start is None or event_end is None:
            continue
        event_duration = (event_end - event_start).total_seconds()
        if event_duration <= 0 or event_duration > MAX_CAPTURE_GAP_EVENT_SECONDS:
            continue
        covered = any(
            (min(event_end, window_end) - max(event_start, window_start)).total_seconds() >= MIN_OVERLAP_SECONDS
            for window_start, window_end in conversation_windows
        )
        if covered:
            continue
        rows.append(
            {
                'event_id': str(event.get('id', '')),
                'title': _event_title(event),
                'start_time': event_start,
                'end_time': event_end,
                'status': str(event.get('status', 'confirmed')),
                'coverage': 'not_captured',
            }
        )
    return rows


async def get_overlapping_calendar_event(
    uid: str,
    conversation_start: datetime,
    conversation_end: datetime,
    *,
    require_accepted: bool = False,
    conversation: Any = None,
) -> Optional[CalendarEventLink]:
    """
    Find a Google Calendar event that overlaps with the conversation timeframe.

    Args:
        uid: User ID
        conversation_start: When the conversation started
        conversation_end: When the conversation ended
        require_accepted: Skip cancelled events and events the user declined
            (used by the discard override; auto-link keeps matching any event)
        conversation: The conversation being linked automatically; applies the
            specificity rules (``calendar_specificity``)

    Returns:
        CalendarEventLink if a matching event is found, None otherwise
    (disconnected calendar, missing token, and provider errors all return None)
    """
    integration_raw = await run_blocking(db_executor, users_db.get_integration, uid, 'google_calendar')
    integration: Optional[Dict[str, Any]] = integration_raw
    if not integration or not integration.get('connected'):
        return None

    access_token = integration.get('access_token')
    if not access_token:
        return None

    if conversation_start.tzinfo is None:
        conversation_start = conversation_start.replace(tzinfo=timezone.utc)
    if conversation_end.tzinfo is None:
        conversation_end = conversation_end.replace(tzinfo=timezone.utc)

    search_start = conversation_start - timedelta(minutes=30)
    search_end = conversation_end + timedelta(minutes=30)
    telemetry_context = IntegrationTelemetryContext(
        integration_name=GOOGLE_CALENDAR,
        operation='fetch_events_for_auto_link',
        uid=uid,
    )
    emit_sync_attempted(telemetry_context)

    events: List[Dict[str, Any]] = []
    try:
        events = await get_google_calendar_events(
            uid=uid,
            access_token=str(access_token),
            time_min=search_start,
            time_max=search_end,
            max_results=20,
        )
    except Exception as e:
        error_msg = str(e)
        if "error 401" in error_msg.lower() or "authentication failed" in error_msg.lower():
            new_token: Optional[str] = await refresh_google_token(uid, integration)
            if new_token:
                try:
                    events = await get_google_calendar_events(
                        uid=uid,
                        access_token=new_token,
                        time_min=search_start,
                        time_max=search_end,
                        max_results=20,
                    )
                except Exception as retry_error:
                    emit_sync_failed(telemetry_context, retry_error)
                    return None
            else:
                emit_sync_failed(telemetry_context, e)
                return None
        else:
            emit_sync_failed(telemetry_context, e)
            return None
    emit_sync_succeeded(telemetry_context, item_count=len(events))

    if not events:
        return None

    best_match = select_overlapping_calendar_event(
        events,
        conversation_start,
        conversation_end,
        require_accepted=require_accepted,
        conversation=conversation,
    )

    if best_match is None:
        return None

    event_start, event_end = parse_event_times(best_match)
    attendee_names, attendee_emails = extract_attendees(best_match)

    # best_match was selected only when parse_event_times returned valid datetimes
    # (the loop body continues on None), but re-parse for the model. Guard anyway.
    if event_start is None or event_end is None:
        return None

    return CalendarEventLink(
        event_id=str(best_match.get('id', '')),
        title=_event_title(best_match),
        attendees=attendee_names,
        attendee_emails=attendee_emails,
        start_time=event_start,
        end_time=event_end,
        html_link=best_match.get('htmlLink'),
    )


async def write_conversation_link_to_calendar_event(
    uid: str,
    event_id: str,
    conversation_id: str,
) -> None:
    """
    Write the conversation link into the Google Calendar event description.

    Appends a share URL for the conversation to the event description.
    Silently no-ops on any error — linking the conversation to the event is the primary
    action; failing to write the description link should not block the caller.
    """
    try:
        conversation = await run_blocking(
            db_executor,
            conversations_db.get_conversation_raw_snapshot,
            uid,
            conversation_id,
            field_paths=['visibility', 'deleted'],
        )
        if (
            not conversation
            or conversation.get('deleted')
            or conversation.get('visibility') not in ('shared', 'public')
        ):
            return
        integration = await run_blocking(db_executor, users_db.get_integration, uid, 'google_calendar')
        await _edit_calendar_link(uid, event_id, conversation_id, integration, remove=False)
    except Exception as error:
        logger.warning('Calendar link write failed (%s)', type(error).__name__)


async def remove_conversation_link_from_calendar_event(uid: str, event_id: str, conversation_id: str) -> None:
    """Remove a previously appended link even if the conversation is now private."""
    try:
        integration = await run_blocking(db_executor, users_db.get_integration, uid, 'google_calendar')
        await _edit_calendar_link(uid, event_id, conversation_id, integration, remove=True)
    except Exception as error:
        logger.warning('Calendar link removal failed (%s)', type(error).__name__)


def _strip_calendar_link(description: str, link: str) -> Optional[str]:
    """Remove standalone occurrences of ``link`` while preserving surrounding paragraphs."""
    lines = description.splitlines(keepends=True)
    matches = [i for i, line in enumerate(lines) if line.strip() == link]
    if not matches:
        return None

    for i in reversed(matches):
        del lines[i]
        # Collapse blank lines directly adjacent to the removed link line.
        before = i
        while before > 0 and not lines[before - 1].strip():
            before -= 1
        after = i
        while after < len(lines) and not lines[after].strip():
            after += 1

        has_prev = before > 0
        has_next = after < len(lines)
        if has_prev and has_next:
            # Keep a single blank line separating the two surrounding paragraphs.
            lines[before:after] = ['\n']
        elif has_prev:
            # Link was at the end: remove the separator blank lines we added and the preceding line break.
            del lines[before:after]
            if lines and before < after:
                lines[-1] = lines[-1].rstrip('\r\n')
        else:
            # Link was at the start (or alone): drop leading blank lines after it.
            del lines[before:after]

    return ''.join(lines)


def _is_precondition_failed(error: Exception) -> bool:
    if getattr(error, 'status_code', None) == 412:
        return True
    message = str(error).lower()
    return '412' in message or 'precondition' in message


async def _edit_calendar_link(
    uid: str, event_id: str, conversation_id: str, integration: Optional[Dict[str, Any]], *, remove: bool
) -> None:
    if not integration or not integration.get('connected') or not integration.get('access_token'):
        return

    link = build_share_url(f'/conversations/{conversation_id}')
    context = IntegrationTelemetryContext(
        integration_name=GOOGLE_CALENDAR,
        operation='remove_conversation_link' if remove else 'write_conversation_link',
        uid=uid,
    )

    async def edit(token: str) -> None:
        for attempt in range(2):
            existing = await get_google_calendar_event(token, event_id)
            description = str(existing.get('description') or '')
            if remove:
                updated = _strip_calendar_link(description, link)
                if updated is None:
                    return
            else:
                if link in description:
                    return
                updated = f"{description}\n\n{link}" if description else link

            etag = existing.get('etag')
            kwargs: Dict[str, Any] = {'access_token': token, 'event_id': event_id, 'description': updated}
            if isinstance(etag, str) and etag:
                kwargs['if_match'] = etag
            try:
                await update_google_calendar_event(**kwargs)
                return
            except Exception as error:
                if attempt == 0 and isinstance(etag, str) and etag and _is_precondition_failed(error):
                    continue
                raise

    emit_sync_attempted(context)
    try:
        try:
            await edit(integration['access_token'])
        except Exception as error:
            message = str(error).lower()
            if 'error 401' not in message and 'authentication failed' not in message:
                raise
            token = await refresh_google_token(uid, integration)
            if not token:
                raise
            await edit(token)
    except Exception as error:
        emit_sync_failed(context, error)
        raise
    emit_sync_succeeded(context, item_count=1)
