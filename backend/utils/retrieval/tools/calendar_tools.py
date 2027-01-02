"""
Tools for accessing Google Calendar events.
"""

import asyncio
import traceback
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, cast
from urllib.parse import quote
from uuid import uuid4

import httpx
from langchain_core.tools import tool  # type: ignore[reportUnknownVariableType]  # langchain @tool decorator partially typed
from langchain_core.runnables import RunnableConfig

from utils.model_text import (
    UNTRUSTED_LEGEND,
    count_header,
    format_date,
    format_span,
    sign_in_failed,
    truncation_note,
)
from utils.observability.fallback import record_fallback
from utils.user_clock import clock_for_config
from models.calendar_mutation import (
    CalendarMutationResult,
    event_title as calendar_event_title,
    format_deleted_calendar_events,
)
from utils.conversations.datetime_utils import coerce_utc_datetime
from utils.executors import db_executor, run_blocking
from utils.http_client import get_auth_client
from utils.retrieval.tools.integration_base import (
    ensure_capped,
    parse_iso_with_tz,
    prepare_access,
)
from utils.integration_telemetry import (
    GOOGLE_CALENDAR,
    IntegrationTelemetryContext,
    emit_sync_attempted,
    emit_sync_failed,
    emit_sync_succeeded,
)
from utils.retrieval.tools.google_utils import google_api_request, GoogleAPIError

# Import shared Google utilities
from utils.retrieval.tools.google_utils import refresh_google_token

from utils.log_sanitizer import sanitize, sanitize_pii, sanitize_provider_error
import logging

from utils.retrieval.tools.calendar_render import (
    readable_range,
    render_calendar_event,
    render_event_choices,
    searched_window,
)
from utils.tool_outcome import report_outcome
from utils.retrieval.tools import device_calendar_events
from utils.retrieval.google_calendar_selection import event_path, event_reference, read_ids
from utils.retrieval import google_calendar_catalog_cache
from utils.retrieval.turn_refs import register_record_ref

logger = logging.getLogger(__name__)


SIGN_IN_EXPIRED = "Google Calendar authentication expired. Please reconnect your Google Calendar from settings."
EVENT_GONE = (
    "That event is no longer on the calendar, so there is nothing left to change or delete. "
    "Trying again will not help."
)
CREATE_UNCONFIRMED = (
    "Error: Google Calendar did not confirm the new event, so it may or may not be on the calendar. Do not say it "
    "was created or that it failed; check the calendar at that time before creating it again."
)
UPDATE_UNCONFIRMED = (
    "Error: Google Calendar did not confirm the change, so it may or may not have been made. Do not say the event was "
    "updated or that it failed; check the event before changing it again."
)
DELETE_UNCONFIRMED = (
    "Error: Google Calendar did not confirm the deletion, so the event may already be gone. Do not say it was deleted "
    "or that it failed; check the calendar before deleting it again."
)
DELETE_SEARCH_LIMIT = 50
DELETE_LIMIT_NOTE = (
    f"Only the first {DELETE_SEARCH_LIMIT} events found were checked, so more may remain. "
    "Tell the user and offer to delete the rest."
)


def _is_gone(error: BaseException) -> bool:
    return isinstance(error, GoogleAPIError) and error.status_code in (404, 410)


def _earlier_attempt_lost(error: BaseException) -> bool:
    """The transport repeats an unanswered request; a refusal of the repeat says nothing about the first one."""
    return isinstance(error, GoogleAPIError) and error.__cause__ is not None


def _may_have_happened(error: BaseException) -> bool:
    """Only a refusal or no connection proves the calendar is unchanged; a lost answer or a server error does not."""
    if isinstance(error, GoogleAPIError):
        return error.status_code >= 500 or _earlier_attempt_lost(error)
    return isinstance(error, httpx.HTTPError) and not isinstance(error, httpx.ConnectError)


def _unconfirmed(text: str) -> str:
    report_outcome('unconfirmed')
    return text


def _create_failed_text(error: BaseException) -> str:
    if isinstance(error, httpx.ConnectError):
        return "Unable to reach Google Calendar right now. Please try again in a moment."
    if isinstance(error, GoogleAPIError) and not _may_have_happened(error):
        return f"Error creating calendar event (Google Calendar status {error.status_code}). Please try again."
    return _unconfirmed(CREATE_UNCONFIRMED)


def _note_delete_failure(result: CalendarMutationResult, title: str, error: BaseException) -> None:
    if _may_have_happened(error):
        result.unconfirmed.append(title)
    else:
        reason = "already gone from the calendar" if _is_gone(error) else "could not delete this event"
        result.failed.append((title, reason))


def _deleted_text(result: CalendarMutationResult, events_read: int) -> str:
    if result.succeeded and result.failed:
        report_outcome('partly_done')
    elif result.unconfirmed:
        report_outcome('unconfirmed')
    elif result.succeeded:
        report_outcome('done')
    text = format_deleted_calendar_events(result)
    if result.succeeded and events_read >= DELETE_SEARCH_LIMIT:
        text += f"\n\n{DELETE_LIMIT_NOTE}"
    return text


def _log_failure(context: str, error: BaseException) -> None:
    """Log a failure without its message or traceback, which can carry provider or user text."""
    frames = traceback.extract_tb(error.__traceback__)
    filename = frames[-1].filename.replace('\\', '/').rsplit('/', 1)[-1] if frames else ''
    where = f" at {filename}:{frames[-1].lineno} in {frames[-1].name}" if frames else ""
    logger.error("%s: %s%s", context, sanitize_provider_error(error), where)


async def search_google_contacts(access_token: str, query: str) -> Optional[str]:
    """
    Search Google Contacts (People API) for a contact by name and return email address.
    Searches both "My Contacts" and "Other Contacts" (auto-created from emails, calendar, etc.).

    Args:
        access_token: Google access token (can be from Calendar or Contacts)
        query: Name to search for (e.g., "Riddhi Gupta")

    Returns:
        Email address if found, None otherwise
    """
    client = get_auth_client()

    # First, search in "My Contacts"
    try:
        response = await client.get(
            'https://people.googleapis.com/v1/people:searchContacts',
            headers={'Authorization': f'Bearer {access_token}'},
            params={
                'query': query,
                'readMask': 'emailAddresses,names',
                'pageSize': 10,
            },
        )

        if response.status_code == 200:
            data = response.json()
            results = data.get('results', [])

            if results:
                # Get the first result's email
                person = results[0].get('person', {})
                email_addresses = person.get('emailAddresses', [])

                if email_addresses:
                    email = email_addresses[0].get('value')
                    return email
        elif response.status_code == 401:
            logger.warning(f"❌ Google Contacts API 401 - token expired")
            return None
        elif response.status_code == 403:
            # Will try Other Contacts
            pass
        else:
            error_body = response.text[:200] if response.text else "No error body"
            logger.error(f"⚠️ Google Contacts API error {response.status_code}: {sanitize(error_body)}")
    except httpx.HTTPError as e:
        _log_failure("Network error searching My Contacts", e)
    except Exception as e:
        _log_failure("Error searching My Contacts", e)

    # If not found in My Contacts, search in "Other Contacts"
    try:
        # First, warm up the cache with an empty query (recommended by Google)
        try:
            warmup_response = await client.get(
                'https://people.googleapis.com/v1/otherContacts:search',
                headers={'Authorization': f'Bearer {access_token}'},
                params={
                    'query': '',
                    'readMask': 'names,emailAddresses',
                },
            )
            logger.info(f"📇 Other Contacts warm-up response status: {warmup_response.status_code}")
            # Wait a moment for cache to update (not strictly necessary but recommended)
            await asyncio.sleep(0.5)
        except Exception as warmup_error:
            _log_failure("Other Contacts warm-up failed (non-critical)", warmup_error)

        # Now perform the actual search
        response = await client.get(
            'https://people.googleapis.com/v1/otherContacts:search',
            headers={'Authorization': f'Bearer {access_token}'},
            params={
                'query': query,
                'readMask': 'names,emailAddresses',
            },
        )

        logger.info(f"📇 Google Contacts API (Other Contacts) response status: {response.status_code}")

        if response.status_code == 200:
            data = response.json()
            results = data.get('results', [])

            if results:
                # Get the first result's email
                person = results[0].get('person', {})
                email_addresses = person.get('emailAddresses', [])

                if email_addresses:
                    email = email_addresses[0].get('value')
                    names: List[Dict[str, Any]] = person.get('names') or [{}]
                    name = names[0].get('displayName', query)
                    logger.info(f"✅ Found contact in Other Contacts: {sanitize_pii(name)} -> {sanitize_pii(email)}")
                    return email
                else:
                    logger.info(f"⚠️ Found contact '{sanitize_pii(query)}' in Other Contacts but no email address")
            else:
                logger.info(f"⚠️ No contacts found in Other Contacts for: {sanitize_pii(query)}")
        elif response.status_code == 401:
            logger.warning(f"❌ Google Contacts API 401 - token expired")
            return None
        elif response.status_code == 403:
            logger.info(f"❌ Google Contacts API 403 - insufficient permissions (Other Contacts access required)")
            return None
        else:
            error_body = response.text[:200] if response.text else "No error body"
            logger.error(
                f"⚠️ Google Contacts API (Other Contacts) error {response.status_code}: {sanitize(error_body)}"
            )
    except httpx.HTTPError as e:
        _log_failure("Network error searching Other Contacts", e)
    except Exception as e:
        _log_failure("Error searching Other Contacts", e)

    logger.info(f"⚠️ No contacts found in My Contacts or Other Contacts for: {sanitize_pii(query)}")
    return None


async def resolve_attendee_to_email(access_token: str, attendee: str) -> Optional[str]:
    """
    Resolve an attendee string to an email address.
    If it's already an email, return it. If it's a name, search Google Contacts.

    Args:
        access_token: Google access token
        attendee: Either an email address or a name

    Returns:
        Email address or None if not found
    """
    # Check if it's already an email address (simple check)
    if '@' in attendee and '.' in attendee.split('@')[1]:
        # Looks like an email, return as-is
        logger.info(f"📧 '{sanitize_pii(attendee)}' appears to be an email address")
        return attendee

    # It's a name, search Google Contacts
    logger.info(f"👤 '{sanitize_pii(attendee)}' appears to be a name, searching Google Contacts...")
    return await search_google_contacts(access_token, attendee)


async def create_google_calendar_event(
    access_token: str,
    event_id: str,
    summary: str,
    start_time: datetime,
    end_time: datetime,
    description: Optional[str] = None,
    location: Optional[str] = None,
    attendees: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Create a new event in Google Calendar.

    Args:
        access_token: Google Calendar access token
        event_id: Our own id for the new event, the same for every attempt, so that a repeat cannot add a second one
        summary: Event title/summary
        start_time: Event start time (datetime with timezone)
        end_time: Event end time (datetime with timezone)
        description: Optional event description
        location: Optional event location
        attendees: Optional list of attendee email addresses

    Returns:
        Created event data
    """
    # Convert to UTC if timezone-aware, otherwise assume UTC
    if start_time.tzinfo is not None:
        start_time_utc = start_time.astimezone(timezone.utc)
    else:
        start_time_utc = start_time.replace(tzinfo=timezone.utc)

    if end_time.tzinfo is not None:
        end_time_utc = end_time.astimezone(timezone.utc)
    else:
        end_time_utc = end_time.replace(tzinfo=timezone.utc)

    # Format times in RFC3339 format (UTC)
    start_time_str = start_time_utc.strftime('%Y-%m-%dT%H:%M:%SZ')  # not-model-facing: Google Calendar API parameter
    end_time_str = end_time_utc.strftime('%Y-%m-%dT%H:%M:%SZ')  # not-model-facing: Google Calendar API parameter

    # Build event body
    event_body: Dict[str, Any] = {
        'id': event_id,
        'summary': summary,
        'start': {
            'dateTime': start_time_str,
            'timeZone': 'UTC',
        },
        'end': {
            'dateTime': end_time_str,
            'timeZone': 'UTC',
        },
    }

    if description:
        event_body['description'] = description

    if location:
        event_body['location'] = location

    if attendees:
        event_body['attendees'] = [{'email': email} for email in attendees]

    logger.info(f"📅 Creating Google Calendar event from {start_time_str} to {end_time_str}")

    try:
        return await google_api_request(
            "POST",
            'https://www.googleapis.com/calendar/v3/calendars/primary/events',
            access_token,
            body=event_body,
        )
    except GoogleAPIError as error:
        if error.status_code != 409:
            raise
    # An earlier attempt was saved and only its answer was lost. The read adds no more than the link to the event.
    try:
        return await get_google_calendar_event(access_token, event_id)
    except (GoogleAPIError, httpx.HTTPError) as error:
        _log_failure("Created event could not be read back", error)
        return event_body


async def get_google_calendar_event(access_token: str, event_id: str) -> Dict[str, Any]:
    """
    Get a single calendar event by event ID.

    Args:
        access_token: Google Calendar access token
        event_id: Event ID to retrieve

    Returns:
        Event data
    """
    logger.info(f"📅 Getting Google Calendar event: {event_id}")

    event_data = await google_api_request(
        "GET",
        event_path(event_id),
        access_token,
    )
    event_data['id'] = event_id
    return event_data


async def update_google_calendar_event(
    access_token: str,
    event_id: str,
    summary: Optional[str] = None,
    start_time: Optional[datetime] = None,
    end_time: Optional[datetime] = None,
    description: Optional[str] = None,
    location: Optional[str] = None,
    attendees: Optional[List[Dict[str, Any]]] = None,
    if_match: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Update an existing calendar event.

    Args:
        access_token: Google Calendar access token
        event_id: Event ID to update
        summary: Optional new event title/summary
        start_time: Optional new start time (datetime with timezone)
        end_time: Optional new end time (datetime with timezone)
        description: Optional new description
        location: Optional new location
        attendees: Optional new guest entries. Google replaces the whole list, so pass existing guests'
            entries unchanged to keep their replies.

    Returns:
        Updated event data
    """
    logger.info(f"📅 Updating Google Calendar event: {event_id}")

    # Build update body with only provided fields
    event_body: Dict[str, Any] = {}

    if summary is not None:
        event_body['summary'] = summary

    if start_time is not None:
        if start_time.tzinfo is not None:
            start_time_utc = start_time.astimezone(timezone.utc)
        else:
            start_time_utc = start_time.replace(tzinfo=timezone.utc)
        start_time_str = start_time_utc.strftime(  # not-model-facing: Google Calendar API parameter
            '%Y-%m-%dT%H:%M:%SZ'
        )
        event_body['start'] = {
            'dateTime': start_time_str,
            'timeZone': 'UTC',
        }

    if end_time is not None:
        if end_time.tzinfo is not None:
            end_time_utc = end_time.astimezone(timezone.utc)
        else:
            end_time_utc = end_time.replace(tzinfo=timezone.utc)
        end_time_str = end_time_utc.strftime('%Y-%m-%dT%H:%M:%SZ')  # not-model-facing: Google Calendar API parameter
        event_body['end'] = {
            'dateTime': end_time_str,
            'timeZone': 'UTC',
        }

    if description is not None:
        event_body['description'] = description

    if location is not None:
        event_body['location'] = location

    if attendees is not None:
        event_body['attendees'] = attendees

    if not event_body:
        raise Exception("No fields provided to update")

    logger.info(f"📅 Updating event with fields: {list(event_body.keys())}")

    extra_kwargs: Dict[str, Any] = {"headers": {"If-Match": if_match}} if if_match else {}
    updated = await google_api_request(
        "PATCH",
        event_path(event_id),
        access_token,
        body=event_body,
        **extra_kwargs,
    )
    updated['id'] = event_id
    return updated


async def delete_google_calendar_event(access_token: str, event_id: str) -> bool:
    """
    Delete a calendar event by event ID.

    Args:
        access_token: Google Calendar access token
        event_id: Event ID to delete

    Returns:
        True if deleted successfully, False otherwise
    """
    logger.info(f"🗑️ Deleting Google Calendar event: {event_id}")

    await google_api_request(
        "DELETE",
        event_path(event_id),
        access_token,
        allow_204=True,
    )
    return True


async def get_google_calendar_events(
    access_token: str,
    time_min: Optional[datetime] = None,
    time_max: Optional[datetime] = None,
    max_results: int = 10,
    search_query: Optional[str] = None,
    *,
    uid: Optional[str] = None,
    selections: Optional[Dict[str, Any]] = None,
    on_degraded: Optional[Callable[[], None]] = None,
    truncation_out: Optional[dict] = None,
) -> List[Dict[str, Any]]:
    try:
        async with asyncio.timeout(20):
            return await _get_selected_calendar_events(
                access_token,
                time_min,
                time_max,
                max_results,
                search_query,
                uid=uid,
                selections=selections,
                on_degraded=on_degraded,
                truncation_out=truncation_out,
            )
    except GoogleAPIError:
        if uid:
            google_calendar_catalog_cache.invalidate(uid)
        raise


async def _get_selected_calendar_events(
    access_token: str,
    time_min: Optional[datetime] = None,
    time_max: Optional[datetime] = None,
    max_results: int = 10,
    search_query: Optional[str] = None,
    *,
    uid: Optional[str] = None,
    selections: Optional[Dict[str, Any]] = None,
    on_degraded: Optional[Callable[[], None]] = None,
    truncation_out: Optional[dict] = None,
) -> List[Dict[str, Any]]:
    """Read only the owner's selected calendars, globally ordered and bounded.

    Each calendar has its own pagination cursor. Calendar-qualified references
    preserve identity through linking, import dedupe and later event mutations.
    Callers without an Omi owner retain the legacy primary-only helper contract.
    """
    now = datetime.now(timezone.utc)
    time_min = (time_min or now).astimezone(timezone.utc)
    time_max = (time_max or (time_min + timedelta(days=7))).astimezone(timezone.utc)

    def degraded():
        if truncation_out is not None:
            truncation_out['truncated'] = True
        if on_degraded is not None:
            on_degraded()

    calendars = await read_ids(uid, access_token, selections, degraded) if uid else ['primary']
    collected: List[Dict[str, Any]] = []
    for calendar_id in calendars:
        params: Dict[str, Any] = {
            'timeMin': time_min.strftime('%Y-%m-%dT%H:%M:%SZ'),  # not-model-facing: Google API
            'timeMax': time_max.strftime('%Y-%m-%dT%H:%M:%SZ'),  # not-model-facing: Google API
            'singleEvents': 'true',
            'orderBy': 'startTime',
            'maxResults': min(max(max_results, 1), 2500),
        }
        if search_query:
            params['q'] = search_query
        events: List[Dict[str, Any]] = []
        seen_pages: set[str] = set()
        seen_ids: set[str] = set()
        for _ in range(100):
            try:
                data = await google_api_request(
                    'GET',
                    f'https://www.googleapis.com/calendar/v3/calendars/{quote(calendar_id, safe="")}/events',
                    access_token,
                    params=params,
                )
            except GoogleAPIError as error:
                # A 403 is also how Google reports quota exhaustion, which is
                # transient and not a lost grant. Dropping the calendar there
                # would return a partial read as a successful one.
                if calendar_id != 'primary' and error.status_code in {403, 404, 410} and not error.is_quota_error:
                    if uid:
                        google_calendar_catalog_cache.invalidate(uid)
                    # The read still returns the remaining calendars, so the
                    # caller reports success. Record the degradation, otherwise
                    # sync-success telemetry cannot be distinguished from a
                    # complete read that is missing a selected calendar.
                    record_fallback(
                        component='calendar_read',
                        from_mode='selected_calendars',
                        to_mode='reachable_selected_calendars',
                        reason='not_authorized' if error.status_code == 403 else 'unavailable',
                        outcome='degraded',
                        log=logger,
                    )
                    degraded()
                    # Access can disappear after catalog enumeration. Keep other
                    # selected calendars; never substitute an unselected primary.
                    break
                raise
            for row in data.get('items', []):
                if not isinstance(row, dict):
                    continue
                provider_id = row.get('id')
                if isinstance(provider_id, str):
                    if provider_id in seen_ids:
                        continue
                    seen_ids.add(provider_id)
                event = dict(row)
                if calendar_id != 'primary' and isinstance(provider_id, str):
                    event['id'] = event_reference(calendar_id, provider_id)
                events.append(event)
            page = data.get('nextPageToken')
            if len(events) >= max_results and truncation_out is not None:
                truncation_out['truncated'] = True
                if page or len(events) > max_results:
                    truncation_out['more_pages'] = True
            if len(events) >= max_results or not page:
                break
            if not isinstance(page, str) or page in seen_pages:
                raise ValueError('invalid_calendar_event_pagination')
            seen_pages.add(page)
            params['pageToken'] = page
        else:
            raise ValueError('calendar_event_page_limit_exceeded')
        collected.extend(events[:max_results])
    if len(calendars) > 1:

        def starts_at(event: Dict[str, Any]) -> datetime:
            start = event.get('start') or {}
            return coerce_utc_datetime(start.get('dateTime') or start.get('date')) or datetime.max.replace(
                tzinfo=timezone.utc
            )

        collected.sort(key=starts_at)
    if truncation_out is not None and len(collected) >= max_results:
        truncation_out['truncated'] = True
        if len(collected) > max_results:
            truncation_out['more_pages'] = True
    return collected[:max_results]


async def _newest_past_events(
    uid: str,
    access_token: str,
    time_min: datetime,
    time_max: datetime,
    max_results: int,
    on_degraded: Optional[Callable[[], None]] = None,
) -> tuple[List[Dict[str, Any]], bool]:
    """Return the newest past events and whether the walk stopped short of the requested start."""
    all_events: List[Dict[str, Any]] = []
    seen_ids: set[str] = set()
    search_end = time_max
    range_partial = False
    months_back = 0
    max_months = 6  # Don't search more than 6 months back

    while months_back < max_months and len(all_events) < max_results:
        search_start = max(search_end - timedelta(days=30), time_min)

        logger.info("📅 Searching calendar window %s", months_back + 1)

        # Google lists a window oldest first, so read it whole: cutting here would drop the newest events
        completeness: dict = {}
        window = await get_google_calendar_events(
            uid=uid,
            access_token=access_token,
            time_min=search_start,
            time_max=search_end,
            max_results=2500,
            on_degraded=on_degraded,
            truncation_out=completeness,
        )
        range_partial |= completeness.get('more_pages', False)
        for event in window:
            event_id = event.get('id')
            if event_id in seen_ids:
                continue  # an event running across the border is in both windows
            if event_id:
                seen_ids.add(event_id)
            all_events.append(event)

        search_end = search_start
        months_back += 1
        if search_end <= time_min:
            break

    # Timestamps come back as naive (floating-time/ICS-imported) or aware strings;
    # coerce_utc_datetime normalizes both so the sort below never compares
    # offset-naive against offset-aware datetimes.
    def starts_at(event: Dict[str, Any]) -> datetime:
        start = event.get('start') or {}
        return coerce_utc_datetime(start.get('dateTime') or start.get('date')) or datetime.min.replace(
            tzinfo=timezone.utc
        )

    events = sorted(all_events, key=starts_at, reverse=True)[:max_results]
    logger.info(
        f"📅 Found {len(events)} most recent events from {len(all_events)} total across {months_back} search windows"
    )
    return events, range_partial or search_end > time_min


DEVICE_CALENDAR_SOURCE_NOTE = "Source: calendars synced from the user's phone."
UNREADABLE_CALENDAR_NOTE = (
    "One of the user's selected calendars could not be read, so events may be missing. Say so; do not tell the "
    "user they are free or have nothing else."
)
DEVICE_CALENDAR_PARTIAL_NOTE = "Device calendar search is partial. Some matching device events may have been omitted."


async def _read_device_events(
    uid: str,
    time_min: datetime,
    time_max: datetime,
    search_query: Optional[str],
    *,
    google_events: Optional[List[Dict[str, Any]]],
    newest_first: bool,
    max_results: int,
) -> "Optional[device_calendar_events.DeviceCalendarResult]":
    """Synced phone-calendar events, or None when not connected or unreadable (never raises)."""
    try:
        return await run_blocking(
            db_executor,
            device_calendar_events.read_device_events,
            uid,
            time_min,
            time_max,
            search_query,
            google_events=google_events,
            newest_first=newest_first,
            max_results=max_results,
        )
    except Exception as e:
        _log_failure("Error reading device calendar events", e)
        return None


async def _device_calendar_events_response(
    uid: str,
    config: Optional[RunnableConfig],
    start_date: Optional[str],
    end_date: Optional[str],
    max_results: int,
    search_query: Optional[str],
) -> Optional[str]:
    """Answer from phone-synced meetings when Google Calendar is not connected.

    Returns None when the device calendar is not connected either, so the caller keeps
    its "not connected" message.
    """
    time_min, err = parse_iso_with_tz(
        'start_date', start_date, "in format YYYY-MM-DDTHH:MM:SS+HH:MM (e.g., '2024-01-20T00:00:00-08:00')"
    )
    if err:
        return err
    time_max, err = parse_iso_with_tz(
        'end_date', end_date, "in format YYYY-MM-DDTHH:MM:SS+HH:MM (e.g., '2024-01-27T23:59:59-08:00')"
    )
    if err:
        return err
    now = datetime.now(timezone.utc)
    if search_query and time_min is None and time_max is None:
        time_min, time_max = now - timedelta(days=365), now + timedelta(days=30)
    if time_min is None:
        time_min = now if time_max is None else time_max - timedelta(days=7)
    if time_max is None:
        time_max = time_min + timedelta(days=7)

    max_results = ensure_capped(max_results, 50, "⚠️ get_calendar_events_tool - max_results capped from {} to {}")
    newest_first = bool(search_query)
    device_result = await _read_device_events(
        uid, time_min, time_max, search_query, google_events=None, newest_first=newest_first, max_results=max_results
    )
    if device_result is None:
        return None
    events = device_result.events
    partial_note = f"\n{DEVICE_CALENDAR_PARTIAL_NOTE}" if device_result.truncated else ""
    clock = clock_for_config(config, uid)
    events.sort(key=device_calendar_events.event_start, reverse=newest_first)
    shown = events[:max_results]
    if not shown:
        scope = " in the scanned portion of the range" if device_result.truncated else ""
        report_outcome('partly_read' if device_result.truncated else 'empty')
        return (
            f"No calendar events found{scope} between {format_date(time_min, clock)} and {format_date(time_max, clock)}."
            f"\n{DEVICE_CALENDAR_SOURCE_NOTE}{partial_note}"
        )
    result = (
        count_header(
            "Calendar Events",
            shown=len(shown),
            order="newest first" if newest_first else "soonest first",
            more_may_exist=device_result.more_may_exist or len(events) > len(shown),
        )
        + "\n"
        + DEVICE_CALENDAR_SOURCE_NOTE
        + partial_note
        + "\n\n"
    )
    for i, event in enumerate(shown, 1):
        result += render_calendar_event(event, i, clock)
        register_record_ref((config or {}).get('configurable'), 'calendar_events', event.get('id'))
    result += "\n" + UNTRUSTED_LEGEND
    report_outcome('found')
    return result.strip()


@tool
async def get_calendar_events_tool(
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    max_results: int = 10,
    search_query: Optional[str] = None,
    config: RunnableConfig = None,  # type: ignore[reportAssignmentType]  # langchain injects at runtime; None default for direct calls
) -> str:
    """
    Retrieve calendar events from the user's Google Calendar.

    Use this tool when:
    - User asks "what's on my calendar?" or "show me my events"
    - User asks about upcoming meetings or appointments
    - User wants to know what they have scheduled for a specific day/week
    - User asks "do I have anything scheduled?" or "what's coming up?"
    - User mentions checking their calendar or schedule
    - **ALWAYS use this tool when the user asks about their calendar or events**
    - **When user asks about a specific person (e.g., "when did I meet with Andy?") or topic, use search_query parameter**

    Date formatting:
    - Dates should be in ISO format with timezone: YYYY-MM-DDTHH:MM:SS+HH:MM
    - Example: "2024-01-20T00:00:00-08:00" for January 20, 2024 at midnight in PST
    - If start_date is not provided, defaults to now
    - If end_date is not provided, defaults to 7 days from start_date

    Search query:
    - Use search_query when user asks about a specific person, company, or topic
    - Examples: "Andy", "Deepgram", "project review", "team meeting"
    - Searches in event title, description, and attendees
    - For person names, use just the first name or full name (e.g., "Andy" or "Andy Smith")

    Args:
        start_date: Start date/time for events in ISO format with timezone (YYYY-MM-DDTHH:MM:SS+HH:MM, e.g. "2024-01-20T00:00:00-08:00"). Defaults to now if not provided.
        end_date: End date/time for events in ISO format with timezone (YYYY-MM-DDTHH:MM:SS+HH:MM, e.g. "2024-01-27T23:59:59-08:00"). Defaults to 7 days from start_date if not provided.
        max_results: Maximum number of events to return (default: 10, max: 50)
        search_query: Optional search term to filter events (e.g., person name like "Andy", company name like "Deepgram", or topic). Searches in event title, description, and attendees.

    Returns:
        Formatted list of calendar events with their details.
    """
    telemetry_context = None

    try:
        uid, integration, access_token, access_err = await run_blocking(
            db_executor,
            prepare_access,
            cast(Optional[Dict[str, Any]], config),
            'google_calendar',
            'Google Calendar',
            'Google Calendar is not connected. Please connect your Google Calendar from settings to view your events.',
            'Google Calendar access token not found. Please reconnect your Google Calendar from settings.',
            'Error checking Google Calendar connection',
        )
        if access_err:
            if uid is not None and integration is None:
                # Google Calendar is not connected: answer from calendars synced from the phone.
                device_result = await _device_calendar_events_response(
                    uid, config, start_date, end_date, max_results, search_query
                )
                if device_result is not None:
                    return device_result
            return access_err
        if uid is None or integration is None or access_token is None:
            return "Google Calendar access token not found."
        clock = clock_for_config(config, uid)

        max_results = ensure_capped(max_results, 50, "⚠️ get_calendar_events_tool - max_results capped from {} to {}")

        # Parse dates if provided
        time_min = None
        time_max = None

        time_min, err = parse_iso_with_tz(
            'start_date',
            start_date,
            "in format YYYY-MM-DDTHH:MM:SS+HH:MM (e.g., '2024-01-20T00:00:00-08:00')",
        )
        if err:
            return err
        time_max, err = parse_iso_with_tz(
            'end_date',
            end_date,
            "in format YYYY-MM-DDTHH:MM:SS+HH:MM (e.g., '2024-01-27T23:59:59-08:00')",
        )
        if err:
            return err

        requested_time_min = time_min
        requested_time_max = time_max
        unreadable: List[bool] = []

        def note_unreadable() -> None:
            unreadable.append(True)

        range_widened = False
        defaulted_search_range = False
        search_range_label = ""

        if not search_query:  # a search widens its own range below
            time_min, err = readable_range(time_min, time_max)
            if err:
                return err

        # If search_query is provided, expand date range to ensure we don't miss events
        # Default to searching back 1 year if no dates provided, or expand range if dates are too narrow
        if search_query:
            now = datetime.now(timezone.utc)
            if time_max is None:
                # Like the non-search default, run at least 7 days past start_date and never end before now:
                # a future start_date ("upcoming meetings with Andy") must not get an end in its own past.
                time_max = max(now, time_min + timedelta(days=7)) if time_min else now
            if time_min is None:
                # Default to 1 year back when searching
                time_min = time_max - timedelta(days=365)
                defaulted_search_range = requested_time_min is None and requested_time_max is None
                range_widened = not defaulted_search_range
                logger.info("📅 search_query provided, defaulting to 1 year range")
            else:
                # If dates are provided but range is less than 6 months, expand to at least 6 months
                days_range = (time_max - time_min).days
                if days_range < 180:  # Less than 6 months
                    # Expand backwards from time_max to ensure at least 6 months
                    time_min = time_max - timedelta(days=180)
                    range_widened = True
                    logger.info("📅 search_query provided, expanding date range to 6 months")
                elif days_range < 365:  # Less than 1 year, expand to 1 year
                    time_min = time_max - timedelta(days=365)
                    range_widened = True
                    logger.info("📅 search_query provided, expanding date range to 1 year")

            search_range_label = f"Searched {format_date(time_min, clock)} – {format_date(time_max, clock)}"
            if range_widened:
                search_range_label += " (widened from the requested range to find matches)"
            elif defaulted_search_range:
                search_range_label += " (defaulted to a one-year range for search_query)"
            elif requested_time_min is None or requested_time_max is None:
                search_range_label += " (the missing bound was set to the current time)"

        telemetry_context = IntegrationTelemetryContext(
            integration_name=GOOGLE_CALENDAR,
            operation='fetch_events_tool',
            uid=uid,
        )
        emit_sync_attempted(telemetry_context)

        days_range = (time_max - time_min).days if time_min and time_max else 0
        # Most-recent-first only suits a range that has already ended. A range reaching into the
        # future ("next two months") takes the plain read below, so its soonest events come first.
        newest_first = bool(
            not search_query and days_range > 30 and time_max and time_max <= datetime.now(timezone.utc)
        )
        range_partial = False
        order = "newest first" if newest_first else "soonest first"
        try:
            if search_query:
                logger.info(f"📅 search_query provided, using single API call for {days_range} day range")
                events = await get_google_calendar_events(
                    uid=uid,
                    access_token=access_token,
                    time_min=time_min,
                    time_max=time_max,
                    max_results=max_results,
                    search_query=search_query,
                    on_degraded=note_unreadable,
                )
            elif newest_first:
                logger.info(
                    f"📅 Large date range ({days_range} days), using iterative search starting from most recent"
                )

                assert time_min is not None
                assert time_max is not None

                events, range_partial = await _newest_past_events(
                    uid, access_token, time_min, time_max, max_results, on_degraded=note_unreadable
                )
            else:
                logger.info(f"📅 Fetching calendar events with time_min={time_min}, time_max={time_max}")
                events = await get_google_calendar_events(
                    uid=uid,
                    access_token=access_token,
                    time_min=time_min,
                    time_max=time_max,
                    max_results=max_results,
                    search_query=search_query,
                    on_degraded=note_unreadable,
                )
        except GoogleAPIError as e:
            _log_failure("Google API error fetching calendar events", e)

            if e.is_auth_error:
                logger.info(f"🔄 Attempting to refresh Google Calendar token...")
                new_token = await refresh_google_token(uid, integration)
                if new_token:
                    try:
                        if newest_first:
                            assert time_min is not None
                            assert time_max is not None
                            events, range_partial = await _newest_past_events(
                                uid, new_token, time_min, time_max, max_results, on_degraded=note_unreadable
                            )
                        else:
                            events = await get_google_calendar_events(
                                uid=uid,
                                access_token=new_token,
                                time_min=time_min,
                                time_max=time_max,
                                max_results=max_results,
                                search_query=search_query,
                                on_degraded=note_unreadable,
                            )
                    except Exception as retry_error:
                        _log_failure("Error after token refresh", retry_error)
                        emit_sync_failed(telemetry_context, retry_error)
                        return "Error fetching calendar events. Please try again."
                else:
                    logger.error(f"❌ Token refresh failed")
                    emit_sync_failed(telemetry_context, e)
                    return sign_in_failed(SIGN_IN_EXPIRED, must_reconnect=bool(integration.get('reauth_required')))
            elif e.is_permission_error:
                emit_sync_failed(telemetry_context, e)
                return "Google Calendar access denied. Please reconnect your Google Calendar from settings with proper permissions."
            else:
                emit_sync_failed(telemetry_context, e)
                return f"Error fetching calendar events (Google Calendar status {e.status_code}). Please try again."
        except (httpx.TimeoutException, httpx.ConnectError) as e:
            _log_failure("Network error fetching calendar events", e)
            emit_sync_failed(telemetry_context, e)
            return "Unable to reach Google Calendar right now. Please try again in a moment."
        except Exception as e:
            _log_failure("Unexpected error fetching calendar events", e)
            emit_sync_failed(telemetry_context, e)
            return "Error fetching calendar events. Please try again."

        # Phone calendars connected alongside Google add the events Google does not have.
        device_window_start = time_min or datetime.now(timezone.utc)
        device_result = await _read_device_events(
            uid,
            device_window_start,
            time_max or device_window_start + timedelta(days=7),
            search_query,
            google_events=events,
            newest_first=newest_first,
            max_results=max_results,
        )
        device_search_partial = device_result is not None and device_result.truncated
        partial_note = f"\n{DEVICE_CALENDAR_PARTIAL_NOTE}" if device_search_partial else ""
        if unreadable:
            partial_note += f"\n{UNREADABLE_CALENDAR_NOTE}"
        if device_result is not None and device_result.events:
            events = device_calendar_events.merge_events(events, device_result.events)
            events.sort(key=device_calendar_events.event_start, reverse=order == "newest first")
            events = events[:max_results]

        if not events:
            date_info = ""
            if time_min and time_max:
                date_info = f" between {format_date(time_min, clock)} and {format_date(time_max, clock)}"
            elif time_min:
                date_info = f" after {format_date(time_min, clock)}"
            elif time_max:
                date_info = f" before {format_date(time_max, clock)}"

            emit_sync_succeeded(telemetry_context, item_count=0)
            searched_range = f"\n{search_range_label}" if search_range_label else ""
            scope = " in the scanned portion of the range" if device_search_partial or range_partial else ""
            if unreadable:
                scope = " in the calendars that could be read" + scope
            report_outcome('partly_read' if partial_note or range_partial else 'empty')
            return f"No calendar events found{scope}{date_info}.{searched_range}{partial_note}"

        # Format events
        # Render event times in the turn's clock so the chat model sees the same zone as the prompt.
        result = (
            count_header(
                "Calendar Events",
                shown=len(events),
                order=order,
                more_may_exist=range_partial or len(events) >= max_results,
            )
            + "\n"
        )
        if search_range_label:
            result += search_range_label + "\n"
        if partial_note:
            result += partial_note.strip() + "\n"
        result += "\n"
        for i, event in enumerate(events, 1):
            result += render_calendar_event(event, i, clock)
            register_record_ref((config or {}).get('configurable'), 'calendar_events', event.get('id'))

        if range_partial or len(events) >= max_results:
            result += "\n" + truncation_note(
                shown=len(events),
                total=None,
                cut=True,
                unit="calendar events",
                how_to_get_more="Narrow the date range or use a more specific search query for additional events.",
            )
        result += "\n" + UNTRUSTED_LEGEND
        emit_sync_succeeded(telemetry_context, item_count=len(events))
        report_outcome('found')
        return result.strip()
    except Exception as e:
        _log_failure("Unexpected error in get_calendar_events_tool", e)
        if telemetry_context:
            emit_sync_failed(telemetry_context, e)
        return "An unexpected error occurred while fetching calendar events. Please try again later."


@tool
async def create_calendar_event_tool(
    title: str,
    start_time: str,
    end_time: str,
    description: Optional[str] = None,
    location: Optional[str] = None,
    attendees: Optional[str] = None,
    config: RunnableConfig = None,  # type: ignore[reportAssignmentType]  # langchain injects at runtime; None default for direct calls
) -> str:
    """
    Create a new calendar event in the user's Google Calendar.

    Use this tool when:
    - User asks to "create a calendar event" or "schedule a meeting"
    - User says "add to my calendar" or "put this on my calendar"
    - User wants to "book a meeting" or "set up an appointment"
    - User mentions creating an event, meeting, or appointment
    - **ALWAYS use this tool when the user wants to create or schedule a calendar event**

    Date/time formatting:
    - Times should be in ISO format with timezone: YYYY-MM-DDTHH:MM:SS+HH:MM
    - Example: "2024-01-20T14:00:00-08:00" for January 20, 2024 at 2:00 PM PST
    - Both start_time and end_time are required

    Attendees:
    - Attendees can be provided as email addresses OR names (e.g., "john@example.com" or "John Smith")
    - If names are provided, the system will automatically search Google Contacts to find their email addresses
    - Multiple attendees should be comma-separated: "email1@example.com,John Smith,email2@example.com"
    - If no attendees, leave as None or empty string

    Args:
        title: Event title/summary (required)
        start_time: Event start time in ISO format with timezone (YYYY-MM-DDTHH:MM:SS+HH:MM, e.g. "2024-01-20T14:00:00-08:00")
        end_time: Event end time in ISO format with timezone (YYYY-MM-DDTHH:MM:SS+HH:MM, e.g. "2024-01-20T15:00:00-08:00")
        description: Optional event description
        location: Optional event location (address or venue name)
        attendees: Optional comma-separated list of attendee names or email addresses (e.g., "user1@example.com,John Smith,Riddhi Gupta")

    Returns:
        Confirmation message with event details if successful, or error message if failed.
    """
    logger.info(
        f"🔧 create_calendar_event_tool called - start_time: {start_time}, end_time: {end_time}, "
        f"has_location: {bool(location)}, has_attendees: {bool(attendees)}"
    )

    try:
        uid, integration, access_token, access_err = await run_blocking(
            db_executor,
            prepare_access,
            cast(Optional[Dict[str, Any]], config),
            'google_calendar',
            'Google Calendar',
            'Google Calendar is not connected. Please connect your Google Calendar from settings to create events.',
            'Google Calendar access token not found. Please reconnect your Google Calendar from settings.',
            'Error checking Google Calendar connection',
        )
        if access_err:
            return access_err
        if uid is None or integration is None or access_token is None:
            return "Google Calendar access token not found."
        clock = clock_for_config(config, uid)

        # Parse start and end times
        try:
            start_dt = datetime.fromisoformat(start_time.replace('Z', '+00:00'))
            if start_dt.tzinfo is None:
                return f"Error: start_time must include timezone in format YYYY-MM-DDTHH:MM:SS+HH:MM (e.g., '2024-01-20T14:00:00-08:00'): {start_time}"
            logger.info("Parsed calendar start_time")
        except ValueError:
            return f"Error: Invalid start_time format. Expected YYYY-MM-DDTHH:MM:SS+HH:MM: {start_time}"

        try:
            end_dt = datetime.fromisoformat(end_time.replace('Z', '+00:00'))
            if end_dt.tzinfo is None:
                return f"Error: end_time must include timezone in format YYYY-MM-DDTHH:MM:SS+HH:MM (e.g., '2024-01-20T15:00:00-08:00'): {end_time}"
            logger.info("Parsed calendar end_time")
        except ValueError:
            return f"Error: Invalid end_time format. Expected YYYY-MM-DDTHH:MM:SS+HH:MM: {end_time}"

        # Validate that end_time is after start_time
        if end_dt <= start_dt:
            return f"Error: end_time must be after start_time. Requested span: {format_span(start_dt, end_dt, clock)}"

        # Parse and resolve attendees if provided
        attendee_list: Optional[List[str]] = None
        if attendees:
            attendee_strings = [a.strip() for a in attendees.split(',') if a.strip()]
            logger.info(f"📅 Parsed {len(attendee_strings)} attendee(s)")

            # Resolve each attendee (name or email) to an email address
            resolved_emails: List[str] = []
            unresolved_attendees: List[str] = []

            for attendee in attendee_strings:
                email = await resolve_attendee_to_email(access_token, attendee)
                if email:
                    resolved_emails.append(email)
                else:
                    unresolved_attendees.append(attendee)

            if unresolved_attendees:
                return f"Error: Could not find email addresses for the following attendees: {', '.join(unresolved_attendees)}. Please provide email addresses directly (e.g., 'name@example.com') or ensure these contacts exist in your Google Contacts. If you recently connected Google Calendar, you may need to reconnect it to enable contact lookup."

            if resolved_emails:
                attendee_list = resolved_emails

        # Create the event
        new_event_id = uuid4().hex
        try:
            event = await create_google_calendar_event(
                access_token=access_token,
                event_id=new_event_id,
                summary=title,
                start_time=start_dt,
                end_time=end_dt,
                description=description,
                location=location,
                attendees=attendee_list,
            )

            report_outcome('done')
            event_link = event.get('htmlLink', '')

            result = f"✅ Successfully created calendar event: {title}\n"
            result += f"   When: {format_span(start_dt, end_dt, clock)}\n"

            if location:
                result += f"   Location: {location}\n"

            if attendee_list:
                result += f"   Attendees: {', '.join(attendee_list)}\n"

            if event_link:
                result += f"   View event: {event_link}"

            return result.strip()

        except GoogleAPIError as e:
            _log_failure("Google API error creating calendar event", e)

            if e.is_auth_error:
                logger.info(f"🔄 Attempting to refresh Google Calendar token...")
                new_token = await refresh_google_token(uid, integration)
                if new_token:
                    try:
                        event = await create_google_calendar_event(
                            access_token=new_token,
                            event_id=new_event_id,
                            summary=title,
                            start_time=start_dt,
                            end_time=end_dt,
                            description=description,
                            location=location,
                            attendees=attendee_list,
                        )

                        report_outcome('done')
                        event_link = event.get('htmlLink', '')

                        result = f"✅ Successfully created calendar event: {title}\n"
                        result += f"   When: {format_span(start_dt, end_dt, clock)}\n"

                        if location:
                            result += f"   Location: {location}\n"

                        if attendee_list:
                            result += f"   Attendees: {', '.join(attendee_list)}\n"

                        if event_link:
                            result += f"   View event: {event_link}"

                        return result.strip()
                    except Exception as retry_error:
                        _log_failure("Error after token refresh", retry_error)
                        if _earlier_attempt_lost(e):
                            return _unconfirmed(CREATE_UNCONFIRMED)
                        return _create_failed_text(retry_error)
                elif _earlier_attempt_lost(e):
                    return _unconfirmed(CREATE_UNCONFIRMED)
                else:
                    logger.error(f"❌ Token refresh failed")
                    return sign_in_failed(SIGN_IN_EXPIRED, must_reconnect=bool(integration.get('reauth_required')))
            elif e.is_permission_error and not _earlier_attempt_lost(e):
                return "Google Calendar write access is not available. Please reconnect your Google Calendar from settings with proper permissions."
            else:
                return _create_failed_text(e)
        except Exception as e:
            _log_failure("Network error creating calendar event", e)
            return _create_failed_text(e)

    except Exception as e:
        _log_failure("Unexpected error in create_calendar_event_tool", e)
        return "An unexpected error occurred while creating the calendar event. Please try again later."


@tool
async def delete_calendar_event_tool(
    event_title: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    event_id: Optional[str] = None,
    config: RunnableConfig = None,  # type: ignore[reportAssignmentType]  # langchain injects at runtime; None default for direct calls
) -> str:
    """
    Delete calendar events from the user's Google Calendar.

    Use this tool when:
    - User asks to "delete" or "remove" a calendar event
    - User says "cancel" a meeting or event
    - User wants to "clear" events from their calendar
    - User mentions deleting or removing something from their schedule
    - **ALWAYS use this tool when the user wants to delete calendar events**

    You can delete events by:
    1. Event ID (if you have it from a previous search)
    2. Event title and date range (searches for matching events and deletes them)
    3. Date range only (deletes all events in that range - use carefully)

    Date/time formatting:
    - Dates should be in ISO format with timezone: YYYY-MM-DDTHH:MM:SS+HH:MM
    - Example: "2024-01-20T18:00:00-08:00" for January 20, 2024 at 6:00 PM PST
    - If searching by date, provide both start_date and end_date to narrow the search

    Args:
        event_title: Optional event title to search for (e.g., "business meeting")
        start_date: Optional start date/time for search range in ISO format with timezone (YYYY-MM-DDTHH:MM:SS+HH:MM)
        end_date: Optional end date/time for search range in ISO format with timezone (YYYY-MM-DDTHH:MM:SS+HH:MM)
        event_id: Optional specific event ID to delete (if known from previous search)

    Returns:
        Confirmation message with details of deleted events, or error message if failed.
    """
    logger.info(
        f"🔧 delete_calendar_event_tool called - has_event_title: {bool(event_title)}, "
        f"start_date: {start_date}, end_date: {end_date}, event_id: {event_id}"
    )

    try:
        uid, integration, access_token, access_err = await run_blocking(
            db_executor,
            prepare_access,
            cast(Optional[Dict[str, Any]], config),
            'google_calendar',
            'Google Calendar',
            'Google Calendar is not connected. Please connect your Google Calendar from settings to delete events.',
            'Google Calendar access token not found. Please reconnect your Google Calendar from settings.',
            'Error checking Google Calendar connection',
        )
        if access_err:
            return access_err
        if uid is None or integration is None or access_token is None:
            return "Google Calendar access token not found."
        clock = clock_for_config(config, uid)
        # If event_id is provided, delete directly
        if event_id:
            try:
                await delete_google_calendar_event(access_token, event_id)
                report_outcome('done')
                return f"✅ Successfully deleted calendar event (ID: {event_id})"
            except GoogleAPIError as e:
                _log_failure("Google API error deleting event by ID", e)

                lost = _may_have_happened(e)
                if lost and not e.is_auth_error:
                    return _unconfirmed(DELETE_UNCONFIRMED)
                if _is_gone(e):
                    return EVENT_GONE
                if e.is_auth_error:
                    logger.info(f"🔄 Attempting to refresh Google Calendar token...")
                    new_token = await refresh_google_token(uid, integration)
                    if new_token:
                        try:
                            await delete_google_calendar_event(new_token, event_id)
                            report_outcome('done')
                            return f"✅ Successfully deleted calendar event (ID: {event_id})"
                        except Exception as retry_error:
                            _log_failure("Error after token refresh deleting event", retry_error)
                            if lost or _may_have_happened(retry_error):
                                return _unconfirmed(DELETE_UNCONFIRMED)
                            if _is_gone(retry_error):
                                return EVENT_GONE
                            return "Error deleting calendar event. Please try again."
                    elif lost:
                        return _unconfirmed(DELETE_UNCONFIRMED)
                    else:
                        return sign_in_failed(SIGN_IN_EXPIRED, must_reconnect=bool(integration.get('reauth_required')))
                elif e.is_permission_error:
                    return "Google Calendar write access is not available. Please reconnect your Google Calendar from settings with proper permissions."
                else:
                    return f"Error deleting calendar event (Google Calendar status {e.status_code}). Please try again."
            except httpx.HTTPError as e:
                _log_failure("Network error deleting event by ID", e)
                if _may_have_happened(e):
                    return _unconfirmed(DELETE_UNCONFIRMED)
                return "Unable to reach Google Calendar right now. Please try again in a moment."
            except Exception as e:
                _log_failure("Unexpected error deleting event by ID", e)
                return "Error deleting calendar event. Please try again."

        # Otherwise, search for events matching criteria
        if not event_title and not start_date:
            return (
                "Error: Please provide either event_id, event_title, or start_date to identify which events to delete."
            )

        # Parse dates if provided
        time_min = None
        time_max = None

        time_min, err = parse_iso_with_tz(
            'start_date',
            start_date,
            "in format YYYY-MM-DDTHH:MM:SS+HH:MM (e.g., '2024-01-20T18:00:00-08:00')",
        )
        if err:
            return err
        time_max, err = parse_iso_with_tz(
            'end_date',
            end_date,
            "in format YYYY-MM-DDTHH:MM:SS+HH:MM (e.g., '2024-01-20T19:00:00-08:00')",
        )
        if err:
            return err

        # If only start_date provided, set end_date to 1 day later
        if time_min and not time_max:
            time_max = time_min + timedelta(days=1)
            logger.info("Auto-set calendar end_date to one day after start_date")
        time_min, err = readable_range(time_min, time_max)
        if err:
            return err

        # Search for matching events
        try:
            events = await get_google_calendar_events(
                uid=uid,
                access_token=access_token,
                time_min=time_min,
                time_max=time_max,
                max_results=DELETE_SEARCH_LIMIT,
                search_query=event_title,
            )

            if not events:
                date_info = searched_window(time_min, time_max, clock)
                title_info = f" matching '{event_title}'" if event_title else ""
                return f"No calendar events found{title_info}{date_info}."

            # Filter events by title if provided
            matching_events: List[Dict[str, Any]] = events
            if event_title:
                matching_events = [e for e in events if event_title.lower() in e.get('summary', '').lower()]

            if not matching_events:
                date_info = searched_window(time_min, time_max, clock)
                return f"No calendar events found matching '{event_title}'{date_info}."

            logger.info(f"📅 Found {len(matching_events)} matching event(s) to delete")

            # Delete all matching events, keeping success and failure attribution separate.
            mutation_result = CalendarMutationResult()

            for event in matching_events:
                event_id_val = event.get('id')
                event_title_found = event.get('summary', 'Untitled')

                if not event_id_val:
                    logger.warning("⚠️ Event missing ID, skipping")
                    continue

                try:
                    await delete_google_calendar_event(access_token, event_id_val)
                    mutation_result.succeeded.append(event)
                except Exception as e:
                    logger.error("Failed to delete calendar event: %s", sanitize_provider_error(e))
                    _note_delete_failure(mutation_result, event_title_found, e)

            return _deleted_text(mutation_result, len(events))

        except GoogleAPIError as e:
            _log_failure("Google API error searching events to delete", e)

            if e.is_auth_error:
                logger.info(f"🔄 Attempting to refresh Google Calendar token...")
                new_token = await refresh_google_token(uid, integration)
                if new_token:
                    try:
                        events = await get_google_calendar_events(
                            uid=uid,
                            access_token=new_token,
                            time_min=time_min,
                            time_max=time_max,
                            max_results=DELETE_SEARCH_LIMIT,
                            search_query=event_title,
                        )

                        date_info_retry = searched_window(time_min, time_max, clock)

                        if not events:
                            return f"No calendar events found matching '{event_title}'{date_info_retry}."

                        matching_events = events
                        if event_title:
                            matching_events = [e for e in events if event_title.lower() in e.get('summary', '').lower()]

                        if not matching_events:
                            return f"No calendar events found matching '{event_title}'{date_info_retry}."

                        mutation_result = CalendarMutationResult()
                        for event in matching_events:
                            event_id_val = event.get('id')
                            event_title_found = calendar_event_title(event)
                            if event_id_val:
                                try:
                                    await delete_google_calendar_event(new_token, event_id_val)
                                    mutation_result.succeeded.append(event)
                                except Exception as delete_error:
                                    logger.error(
                                        "Failed to delete calendar event after token refresh: %s",
                                        sanitize_provider_error(delete_error),
                                    )
                                    _note_delete_failure(mutation_result, event_title_found, delete_error)

                        return _deleted_text(mutation_result, len(events))
                    except Exception as retry_error:
                        _log_failure("Error after token refresh deleting events", retry_error)
                        return "Error deleting calendar events. Please try again."
                else:
                    return sign_in_failed(SIGN_IN_EXPIRED, must_reconnect=bool(integration.get('reauth_required')))
            elif e.is_permission_error:
                return "Google Calendar write access is not available. Please reconnect your Google Calendar from settings with proper permissions."
            else:
                return (
                    f"Error searching for calendar events (Google Calendar status {e.status_code}). Please try again."
                )
        except (httpx.TimeoutException, httpx.ConnectError) as e:
            _log_failure("Network error searching events to delete", e)
            return "Unable to reach Google Calendar right now. Please try again in a moment."
        except Exception as e:
            _log_failure("Unexpected error searching events to delete", e)
            return "An unexpected error occurred while searching for calendar events to delete. Please try again later."

    except Exception as e:
        _log_failure("Unexpected error in delete_calendar_event_tool", e)
        return "An unexpected error occurred while deleting calendar events. Please try again later."


def _shifted_end(event: Dict[str, Any], new_start: datetime) -> Optional[datetime]:
    """End that keeps the event's current duration when only the start moves; None when it is unknown."""
    try:
        start = datetime.fromisoformat(event['start']['dateTime'].replace('Z', '+00:00'))
        end = datetime.fromisoformat(event['end']['dateTime'].replace('Z', '+00:00'))
    except (KeyError, TypeError, AttributeError, ValueError):
        return None
    return new_start + (end - start)


@tool
async def update_calendar_event_tool(
    event_id: Optional[str] = None,
    event_title: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    title: Optional[str] = None,
    description: Optional[str] = None,
    location: Optional[str] = None,
    add_attendees: Optional[str] = None,
    remove_attendees: Optional[str] = None,
    set_attendees: Optional[str] = None,
    new_start: Optional[str] = None,
    new_end: Optional[str] = None,
    config: RunnableConfig = None,  # type: ignore[reportAssignmentType]  # langchain injects at runtime; None default for direct calls
) -> str:
    """
    Update an existing calendar event in the user's Google Calendar.
    Can modify event title, description, location, time, or attendees.

    Use this tool when:
    - User asks to "update" or "modify" a calendar event
    - User wants to "change" something about an event
    - User asks to "add" or "remove" attendees from an event
    - User wants to "edit" an event
    - **ALWAYS use this tool when the user wants to modify an existing calendar event**

    To identify the event:
    - If event_id is provided, use it directly
    - Otherwise, search for events matching event_title and date range
    - start_date/end_date only narrow that search; to reschedule, pass new_start/new_end

    Attendee modifications:
    - add_attendees: Comma-separated list of names or emails to ADD to existing attendees
    - remove_attendees: Comma-separated list of names or emails to REMOVE from existing attendees
    - set_attendees: Comma-separated list of names or emails to REPLACE all attendees
    - Names will be automatically resolved to email addresses via Google Contacts

    Args:
        event_id: Optional specific event ID to update (if known)
        event_title: Optional event title to search for
        start_date: Optional start date/time for search range in ISO format with timezone
        end_date: Optional end date/time for search range in ISO format with timezone
        title: Optional new event title
        description: Optional new event description
        location: Optional new event location
        add_attendees: Optional comma-separated list of attendee names or emails to add
        remove_attendees: Optional comma-separated list of attendee names or emails to remove
        set_attendees: Optional comma-separated list of attendee names or emails to set (replaces all)
        new_start: Optional new event start in ISO format with timezone (if new_end is omitted, the duration is kept)
        new_end: Optional new event end in ISO format with timezone

    Returns:
        Confirmation message with updated event details if successful, or error message if failed.
    """
    logger.info(
        f"🔧 update_calendar_event_tool called - event_id: {event_id}, has_event_title: {bool(event_title)}, "
        f"add_attendees: {bool(add_attendees)}, remove_attendees: {bool(remove_attendees)}, "
        f"set_attendees: {bool(set_attendees)}"
    )

    try:
        uid, integration, access_token, access_err = await run_blocking(
            db_executor,
            prepare_access,
            cast(Optional[Dict[str, Any]], config),
            'google_calendar',
            'Google Calendar',
            'Google Calendar is not connected. Please connect your Google Calendar from settings to update events.',
            'Google Calendar access token not found. Please reconnect your Google Calendar from settings.',
            'Error checking Google Calendar connection',
        )
        if access_err:
            return access_err
        if uid is None or integration is None or access_token is None:
            return "Google Calendar access token not found."
        new_start_dt, err = parse_iso_with_tz('new_start', new_start, "(with timezone)")
        if err:
            return err
        new_end_dt, err = parse_iso_with_tz('new_end', new_end, "(with timezone)")
        if err:
            return err
        if new_start_dt and new_end_dt and new_end_dt <= new_start_dt:
            return "Error: new_end must be after new_start."
        # Find the event if event_id not provided
        target_event_id = event_id
        if not target_event_id:
            if not event_title:
                return "Error: Please provide either event_id or event_title to identify which event to update."

            # Parse dates if provided
            time_min = None
            time_max = None

            time_min, err = parse_iso_with_tz('start_date', start_date, "(with timezone)")
            if err:
                return err
            time_max, err = parse_iso_with_tz('end_date', end_date, "(with timezone)")
            if err:
                return err

            # If only start_date provided, set end_date to 1 day later
            if time_min and not time_max:
                time_max = time_min + timedelta(days=1)
            time_min, err = readable_range(time_min, time_max)
            if err:
                return err

            # Search for matching events
            async def search(token: str) -> List[Dict[str, Any]]:
                return await get_google_calendar_events(
                    uid=uid,
                    access_token=token,
                    time_min=time_min,
                    time_max=time_max,
                    max_results=10,
                    search_query=event_title,
                )

            try:
                try:
                    events = await search(access_token)
                except GoogleAPIError as search_error:
                    if not search_error.is_auth_error:
                        raise
                    new_token = await refresh_google_token(uid, integration)
                    if not new_token:
                        return sign_in_failed(SIGN_IN_EXPIRED, must_reconnect=bool(integration.get('reauth_required')))
                    access_token = new_token
                    events = await search(access_token)

                # Filter events by title if provided
                matching_events = [e for e in events if event_title.lower() in e.get('summary', '').lower()]

                clock = clock_for_config(config, uid)
                if not matching_events:
                    window = searched_window(time_min, time_max, clock)
                    return f"No calendar events found matching '{event_title}'{window}."

                if len(matching_events) > 1:
                    return (
                        f"Multiple events found matching '{event_title}'; nothing was changed. Ask the user which one, "
                        f"then call again with its event_id:\n{render_event_choices(matching_events, clock)}\n"
                        f"{UNTRUSTED_LEGEND}"
                    )

                target_event_id = matching_events[0].get('id')
                if not target_event_id:
                    return f"Event found but missing ID."

                logger.info(f"📅 Found event ID: {target_event_id}")
            except Exception as e:
                logger.error("Error searching for calendar event: %s", sanitize_provider_error(e))
                return "Error searching for calendar event. Please try again."

        # Get current event to preserve existing data
        try:
            current_event = await get_google_calendar_event(access_token, target_event_id)
        except GoogleAPIError as e:
            _log_failure("Google API error getting event", e)

            if _is_gone(e):
                return EVENT_GONE
            if e.is_auth_error:
                logger.info(f"🔄 Attempting to refresh Google Calendar token...")
                new_token = await refresh_google_token(uid, integration)
                if new_token:
                    try:
                        current_event = await get_google_calendar_event(new_token, target_event_id)
                        access_token = new_token
                    except Exception as retry_error:
                        _log_failure("Error after token refresh getting event", retry_error)
                        if _is_gone(retry_error):
                            return EVENT_GONE
                        return "Error getting calendar event. Please try again."
                else:
                    return sign_in_failed(SIGN_IN_EXPIRED, must_reconnect=bool(integration.get('reauth_required')))
            elif e.is_permission_error:
                return "Google Calendar access denied. Please reconnect your Google Calendar from settings with proper permissions."
            else:
                return f"Error getting calendar event (Google Calendar status {e.status_code}). Please try again."
        except (httpx.TimeoutException, httpx.ConnectError) as e:
            _log_failure("Network error getting event", e)
            return "Unable to reach Google Calendar right now. Please try again in a moment."
        except Exception as e:
            _log_failure("Unexpected error getting event", e)
            return "Error getting calendar event. Please try again."

        # Google still answers for a deleted event, marked cancelled; changing it would change nothing visible.
        if current_event.get('status') == 'cancelled':
            return EVENT_GONE

        # Prepare update fields
        update_summary = title if title is not None else None
        update_description = description if description is not None else None
        update_location = location if location is not None else None

        # Handle attendees
        update_attendees: Optional[List[Dict[str, Any]]] = None
        current_attendees: List[Dict[str, Any]] = current_event.get('attendees') or []
        if set_attendees is not None:
            # Replace all attendees
            attendee_strings = [a.strip() for a in set_attendees.split(',') if a.strip()]
            resolved_emails: List[str] = []
            unresolved_attendees: List[str] = []

            for attendee in attendee_strings:
                email = await resolve_attendee_to_email(access_token, attendee)
                if email:
                    resolved_emails.append(email)
                else:
                    unresolved_attendees.append(attendee)

            if unresolved_attendees:
                return f"Error: Could not find email addresses for the following attendees: {', '.join(unresolved_attendees)}. Please provide email addresses directly or ensure these contacts exist in your Google Contacts."

            entries = {a['email'].lower(): a for a in current_attendees if a.get('email')}
            update_attendees = list(
                {email.lower(): entries.get(email.lower(), {'email': email}) for email in resolved_emails}.values()
            )
        elif add_attendees is not None or remove_attendees is not None:
            # Modify existing attendees
            update_attendees = list(current_attendees)
            current_emails: List[str] = [a['email'] for a in current_attendees if a.get('email')]

            # Add attendees
            if add_attendees:
                attendee_strings = [a.strip() for a in add_attendees.split(',') if a.strip()]
                for attendee in attendee_strings:
                    email = await resolve_attendee_to_email(access_token, attendee)
                    if email and email.lower() not in {current.lower() for current in current_emails}:
                        current_emails.append(email)
                        update_attendees.append({'email': email})
                    elif not email:
                        return f"Error: Could not find email address for attendee: {attendee}. Please provide email address directly or ensure this contact exists in your Google Contacts."

            # Remove attendees
            if remove_attendees:
                attendee_strings = [a.strip() for a in remove_attendees.split(',') if a.strip()]
                emails_to_remove: List[str] = []
                not_guests: List[str] = []
                for attendee in attendee_strings:
                    email = await resolve_attendee_to_email(access_token, attendee)
                    if email:
                        emails_to_remove.append(email)
                    else:
                        # Try to find by name in current attendees
                        for current_email in current_emails:
                            if attendee.lower() in current_email.lower():
                                emails_to_remove.append(current_email)
                                break
                        else:
                            not_guests.append(attendee)
                    if email and email.lower() not in [current.lower() for current in current_emails]:
                        not_guests.append(attendee)
                if not_guests:
                    return (
                        f"Error: {', '.join(not_guests)} could not be matched to a guest of this event, so nothing was "
                        f"changed. Its guests are: {', '.join(current_emails) or 'none'}. Ask the user whom to remove."
                    )

                removed = {email.lower() for email in emails_to_remove}
                update_attendees = [a for a in update_attendees if (a.get('email') or '').lower() not in removed]

        if new_start_dt and not new_end_dt:
            new_end_dt = _shifted_end(current_event, new_start_dt)
            if new_end_dt is None:  # all-day or malformed event: never send a start-only PATCH
                return "Error: Could not keep this event's duration. Please also provide new_end."
        update_fields: Dict[str, Any] = {
            'summary': update_summary,
            'start_time': new_start_dt,
            'end_time': new_end_dt,
            'description': update_description,
            'location': update_location,
            'attendees': update_attendees,
        }
        if all(value is None for value in update_fields.values()):
            return (
                "Error: No changes were provided. Please specify what to update: title, description, location, "
                "attendees, or a new start/end time (new_start/new_end)."
            )

        def _format_updated(updated_event: Dict[str, Any]) -> str:
            report_outcome('done')
            result = f"✅ Successfully updated calendar event: {updated_event.get('summary', 'Untitled')}\n"
            if update_summary:
                result += f"   Title: {update_summary}\n"
            if new_start_dt or new_end_dt:
                result += f"   Time: {format_span(new_start_dt, new_end_dt, clock_for_config(config, uid))}\n"
            if update_location:
                result += f"   Location: {update_location}\n"
            if update_attendees is not None:
                result += f"   Attendees: {', '.join(str(a.get('email', '')) for a in update_attendees)}\n"
            event_link = updated_event.get('htmlLink', '')
            if event_link:
                result += f"   View event: {event_link}"
            return result.strip()

        # Update the event
        try:
            updated_event = await update_google_calendar_event(
                access_token=access_token, event_id=target_event_id, **update_fields
            )
            return _format_updated(updated_event)

        except GoogleAPIError as e:
            _log_failure("Google API error updating calendar event", e)

            lost = _may_have_happened(e)
            if lost and not e.is_auth_error:
                return _unconfirmed(UPDATE_UNCONFIRMED)
            if _is_gone(e):
                return EVENT_GONE
            if e.is_auth_error:
                logger.info(f"🔄 Attempting to refresh Google Calendar token...")
                new_token = await refresh_google_token(uid, integration)
                if new_token:
                    try:
                        updated_event = await update_google_calendar_event(
                            access_token=new_token, event_id=target_event_id, **update_fields
                        )
                        return _format_updated(updated_event)
                    except Exception as retry_error:
                        _log_failure("Error after token refresh updating event", retry_error)
                        if lost or _may_have_happened(retry_error):
                            return _unconfirmed(UPDATE_UNCONFIRMED)
                        return "Error updating calendar event. Please try again."
                elif lost:
                    return _unconfirmed(UPDATE_UNCONFIRMED)
                else:
                    return sign_in_failed(SIGN_IN_EXPIRED, must_reconnect=bool(integration.get('reauth_required')))
            elif e.is_permission_error:
                return "Google Calendar write access is not available. Please reconnect your Google Calendar from settings with proper permissions."
            else:
                return f"Error updating calendar event (Google Calendar status {e.status_code}). Please try again."
        except httpx.HTTPError as e:
            _log_failure("Network error updating calendar event", e)
            if _may_have_happened(e):
                return _unconfirmed(UPDATE_UNCONFIRMED)
            return "Unable to reach Google Calendar right now. Please try again in a moment."

    except Exception as e:
        _log_failure("Unexpected error in update_calendar_event_tool", e)
        return "An unexpected error occurred while updating the calendar event. Please try again later."
