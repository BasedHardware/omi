"""
Google Calendar Integration App for Omi

This app provides Google Calendar integration through OAuth2 authentication
and chat tools for managing calendar events.
"""
import html
import os
import re
import sys
import secrets
from datetime import date, datetime, timedelta, timezone, tzinfo
from functools import lru_cache
from typing import Callable, Optional, List, Any
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

import requests
from dotenv import load_dotenv
import asyncio

from fastapi import Depends, FastAPI, Request, Query, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse

from db import (
    store_google_tokens,
    get_google_tokens,
    update_google_tokens,
    delete_google_tokens,
    store_oauth_state,
    get_oauth_state,
    delete_oauth_state,
    store_user_setting,
    get_user_setting,
)
from models import ChatToolResponse
from omi_plugin_auth import (
    auth_ready,
    clear_oauth,
    finish_oauth,
    page_account,
    require_session,
    require_status,
    require_tool_call,
    signin_required_page,
    start_oauth,
    start_session,
)

REQUEST_TIMEOUT = (5, 30)

load_dotenv()


def log(msg: str):
    """Print and flush immediately for Railway logging."""
    print(msg)
    sys.stdout.flush()


# Google OAuth2 Configuration
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET", "")
GOOGLE_REDIRECT_URI = os.getenv("GOOGLE_REDIRECT_URI", "http://localhost:8080/auth/google/callback")

# Google API endpoints
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v2/userinfo"
GOOGLE_CALENDAR_API = "https://www.googleapis.com/calendar/v3"

# Scopes needed for Calendar access
GOOGLE_SCOPES = [
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/userinfo.profile",
]

app = FastAPI(
    title="Google Calendar Omi Integration",
    description="Google Calendar integration for Omi - Manage your calendar with chat",
    version="1.0.0"
)


# ============================================
# Helper Functions
# ============================================

def _coerce_int(value, default: int, minimum: int, maximum: int) -> int:
    """
    Coerce an optional integer tool parameter into [minimum, maximum].

    The Omi backend sends JSON null for optional manifest params the LLM
    omitted, and body.get(key, default) only applies its default when the
    key is absent, so handlers must not assume the declared type: None,
    booleans, and unparseable values fall back to ``default`` while ints
    and numeric strings are clamped to the documented range.
    """
    if value is None or isinstance(value, bool):
        return default
    if isinstance(value, int):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = int(value.strip())
        except ValueError:
            return default
    else:
        return default
    return max(minimum, min(parsed, maximum))


def _normalize_attendees(attendees_raw: Any) -> List[str]:
    """Normalize attendees from string, list, or comma/semicolon-separated emails."""
    if isinstance(attendees_raw, str):
        attendees_raw = [attendees_raw]
    if not isinstance(attendees_raw, list):
        return []
    attendees = []
    for item in attendees_raw:
        if isinstance(item, str):
            for part in re.split(r"[,;]+", item):
                part = part.strip()
                if part and part not in attendees:
                    attendees.append(part)
    return attendees


def get_valid_access_token(uid: str) -> Optional[str]:
    """
    Get a valid access token, refreshing if necessary.
    Returns None if user is not authenticated.
    """
    tokens = get_google_tokens(uid)
    if not tokens:
        return None

    access_token = tokens.get("access_token")
    refresh_token = tokens.get("refresh_token")
    expires_at = tokens.get("expires_at")

    # Check if token is expired (with 5 minute buffer)
    if expires_at:
        try:
            expiry = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
            if datetime.now(expiry.tzinfo) >= expiry - timedelta(minutes=5):
                # Token expired or about to expire, refresh it
                log(f"Token expired for {uid}, refreshing...")
                new_token = refresh_access_token(refresh_token)
                if new_token:
                    access_token = new_token["access_token"]
                    new_expires_at = (datetime.now(timezone.utc) + timedelta(seconds=new_token.get("expires_in", 3600))).strftime("%Y-%m-%dT%H:%M:%SZ")
                    update_google_tokens(uid, access_token, new_expires_at)
                else:
                    return None
        except Exception as e:
            log(f"Error checking token expiry: {e}")

    return access_token


def refresh_access_token(refresh_token: str) -> Optional[dict]:
    """Refresh the access token using the refresh token."""
    try:
        response = requests.post(
            GOOGLE_TOKEN_URL,
            data={
                "client_id": GOOGLE_CLIENT_ID,
                "client_secret": GOOGLE_CLIENT_SECRET,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token"
            },
            timeout=REQUEST_TIMEOUT,
        )

        if response.status_code == 200:
            return response.json()
        else:
            log(f"Token refresh failed: {response.status_code}")
            return None
    except Exception as e:
        log(f"Error refreshing token: {e}")
        return None


def calendar_api_request(uid: str, method: str, endpoint: str, params: dict = None, json_data: dict = None) -> Optional[dict]:
    """Make an authenticated request to the Google Calendar API."""
    access_token = get_valid_access_token(uid)
    if not access_token:
        return None

    url = f"{GOOGLE_CALENDAR_API}{endpoint}"
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json"
    }

    try:
        if method == "GET":
            response = requests.get(url, headers=headers, params=params, timeout=REQUEST_TIMEOUT)
        elif method == "POST":
            response = requests.post(url, headers=headers, json=json_data, timeout=REQUEST_TIMEOUT)
        elif method == "PUT":
            response = requests.put(url, headers=headers, json=json_data, timeout=REQUEST_TIMEOUT)
        elif method == "PATCH":
            response = requests.patch(url, headers=headers, json=json_data, timeout=REQUEST_TIMEOUT)
        elif method == "DELETE":
            response = requests.delete(url, headers=headers, timeout=REQUEST_TIMEOUT)
        else:
            return None

        if response.status_code in [200, 201, 204]:
            if response.status_code == 204:
                return {"success": True}
            return response.json()
        else:
            log(f"Calendar API error: {response.status_code}")
            return {"error": f"HTTP {response.status_code}", "status_code": response.status_code}

    except Exception as e:
        log(f"Calendar API request error: {e}")
        return {"error": str(e)}


def calendar_zone(uid: str, calendar_id: str) -> Callable[[], tzinfo]:
    """The calendar's own time zone, for times given without an offset. Read once, and only when needed."""

    @lru_cache(maxsize=1)
    def read() -> tzinfo:
        calendar = calendar_api_request(uid, "GET", f"/calendars/{calendar_id}")
        try:
            return ZoneInfo(calendar["timeZone"])
        except (KeyError, TypeError, ValueError):  # ZoneInfoNotFoundError is a KeyError
            raise ValueError(
                "Could not read the calendar's time zone. "
                "Give the time with its UTC offset, such as 2026-01-25T14:00:00-05:00."
            ) from None

    return read


def parse_datetime(
    dt_str: str, as_written: bool = False, zone: Callable[[], tzinfo] = lambda: timezone.utc
) -> tuple[datetime, bool]:
    """
    Parse a datetime string into a datetime object.
    Returns (datetime, is_all_day).
    Handles various formats including natural language.
    as_written keeps the date the text names, for all-day events, instead of
    converting to UTC, which can land on another day. Any other time comes back
    in UTC; text without an offset is read in the time zone that zone() returns.
    """
    if not isinstance(dt_str, str):
        raise ValueError(f"Could not parse datetime: {dt_str}")
    dt_str = dt_str.strip().lower()

    def result(parsed: datetime) -> datetime:
        if not as_written:
            parsed = (parsed if parsed.tzinfo else parsed.replace(tzinfo=zone())).astimezone(timezone.utc)
        return parsed.replace(tzinfo=None)

    def local_today() -> datetime:
        return datetime.now(zone()).replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)

    # Handle relative dates
    if dt_str in ("today", "now"):
        return result(datetime.now(zone())), False
    elif dt_str == "tomorrow":
        return local_today() + timedelta(days=1), True
    elif dt_str == "next week":
        return local_today() + timedelta(weeks=1), True

    # Handle time-only strings (assume today), also after "today" or "tomorrow"
    days_ahead, time_str = 0, dt_str
    relative = re.fullmatch(r"(today|tomorrow)(?:\s+at)?\s+(.+)", dt_str)
    if relative:
        time_str = relative.group(2)
        if relative.group(1) == "tomorrow":
            days_ahead = 1
    time_formats = ["%H:%M", "%I:%M %p", "%I:%M%p", "%I %p", "%I%p"]
    for fmt in time_formats:
        try:
            time_part = datetime.strptime(time_str, fmt)
        except ValueError:
            continue
        day = local_today() + timedelta(days=days_ahead)
        return result(day.replace(hour=time_part.hour, minute=time_part.minute)), False

    # Handle date formats
    date_formats = [
        "%Y-%m-%d",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%dT%H:%M:%S%z",
        "%m/%d/%Y",
        "%d/%m/%Y",
        "%B %d, %Y",
        "%b %d, %Y",
        "%B %d %Y",
        "%b %d %Y",
        "%B %d",
        "%b %d",
        "%b %d %I%p",
    ]

    for fmt in date_formats:
        try:
            if "%Y" in fmt:
                parsed = datetime.strptime(dt_str, fmt)
            else:
                # Leap year, so that Feb 29 can be recognized before the real year is known.
                datetime.strptime(f"2000 {dt_str}", f"%Y {fmt}")
        except ValueError:
            continue
        if "%Y" not in fmt:
            today = local_today()
            try:
                # Validate yearless dates against the current year, including leap days.
                parsed = datetime.strptime(f"{today.year} {dt_str}", f"%Y {fmt}")
                # "Jan 15" said in December means the coming one.
                if parsed < today:
                    parsed = datetime.strptime(f"{today.year + 1} {dt_str}", f"%Y {fmt}")
            except ValueError:
                continue
        # If no time in format, it's an all-day event
        if "%H" not in fmt and "%I" not in fmt:
            return parsed, True
        return result(parsed), False

    # Default: try to parse as ISO format
    try:
        parsed = datetime.fromisoformat(dt_str.replace("z", "+00:00"))
    except ValueError:
        raise ValueError(f"Could not parse datetime: {dt_str}") from None
    return result(parsed), False


def _all_day_end(start: datetime, end: datetime, end_is_date: bool) -> datetime:
    """Google's end date is the day after the last one; the caller names the last day."""
    start, day = (moment.replace(hour=0, minute=0, second=0, microsecond=0) for moment in (start, end))
    # A midnight written with its time is already the moment after the last day.
    if not end_is_date and end == day and day > start:
        return day
    return day + timedelta(days=1)


def get_user_calendars(uid: str) -> Optional[list]:
    """Fetch list of calendars for UI display."""
    access_token = get_valid_access_token(uid)
    if not access_token:
        return None

    result = calendar_api_request(uid, "GET", "/users/me/calendarList")
    if not result or "error" in result:
        return None

    calendars = result.get("items", [])
    return [
        {
            "id": cal.get("id", ""),
            "name": cal.get("summary", "Unnamed"),
            "primary": cal.get("primary", False),
            "access_role": cal.get("accessRole", "")
        }
        for cal in calendars
        if cal.get("accessRole") in ("owner", "writer")  # Only show calendars user can write to
    ]


def get_default_calendar(uid: str) -> str:
    """Get the user's default calendar ID, falling back to 'primary'."""
    saved_cal = get_user_setting(uid, "default_calendar")
    return saved_cal if saved_cal else "primary"


def format_event_time(event: dict) -> str:
    """Format event start/end time for display."""
    if not isinstance(event, dict):
        return ""
    start = event.get("start", {})
    end = event.get("end", {})
    if not isinstance(start, dict):
        start = {}
    if not isinstance(end, dict):
        end = {}

    if "date" in start:
        # All-day event
        start_date = start.get("date", "")
        # Calendar's end date is exclusive. Only the display uses the last included day.
        try:
            first = date.fromisoformat(start_date)
            end_date = date.fromisoformat(end.get("date", ""))
        except (TypeError, ValueError):
            return f"All day on {start_date}"
        if (end_date - first).days <= 1:
            return f"All day on {start_date}"
        return f"All day from {start_date} to {end_date - timedelta(days=1)}"
    else:
        # Timed event
        start_dt = start.get("dateTime", "")
        end_dt = end.get("dateTime", "")
        try:
            start_parsed = datetime.fromisoformat(start_dt.replace("Z", "+00:00"))
            end_parsed = datetime.fromisoformat(end_dt.replace("Z", "+00:00"))
            start_str = start_parsed.strftime("%b %d, %Y %I:%M %p")
            end_str = end_parsed.strftime("%I:%M %p")
            return f"{start_str} - {end_str}"
        except:
            return f"{start_dt} - {end_dt}"


def _event_length(event: dict) -> Optional[timedelta]:
    """How long a stored event lasts, or None if its times cannot be read."""
    try:
        start, end = (
            datetime.fromisoformat((event[side].get("dateTime") or event[side]["date"]).replace("Z", "+00:00"))
            for side in ("start", "end")
        )
        return end - start
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


# ============================================
# Chat Tools Manifest
# ============================================

@app.get("/.well-known/omi-tools.json")
async def get_omi_tools_manifest():
    """
    Omi Chat Tools Manifest endpoint.
    """
    return {
        "tools": [
            {
                "name": "list_events",
                "description": "List upcoming calendar events. Use this when the user wants to see their schedule, check upcoming meetings, view their calendar, or see what's planned.",
                "endpoint": "/tools/list_events",
                "method": "POST",
                "parameters": {
                    "properties": {
                        "days": {
                            "type": "integer",
                            "description": "Number of days to look ahead (default: 7, max: 30)"
                        },
                        "max_results": {
                            "type": "integer",
                            "description": "Maximum number of events to return (default: 10, max: 50)"
                        },
                        "calendar_id": {
                            "type": "string",
                            "description": "Calendar ID to list events from (default: primary calendar)"
                        }
                    },
                    "required": []
                },
                "auth_required": True,
                "status_message": "Getting your calendar events..."
            },
            {
                "name": "create_event",
                "description": "Create a new calendar event. Use this when the user wants to schedule a meeting, add an event, create an appointment, or set a reminder.",
                "endpoint": "/tools/create_event",
                "method": "POST",
                "parameters": {
                    "properties": {
                        "title": {
                            "type": "string",
                            "description": "Event title/summary. Required."
                        },
                        "start": {
                            "type": "string",
                            "description": "Event start time, preferably with the user's UTC offset, such as '2026-01-25T14:00:00-05:00'. A time without an offset, such as '2pm' or 'Jan 15 3pm', is read in the calendar's time zone. Required."
                        },
                        "end": {
                            "type": "string",
                            "description": "Event end time. If not provided, defaults to 1 hour after start for timed events. For all-day events, the last day as a date, such as '2026-01-27'."
                        },
                        "description": {
                            "type": "string",
                            "description": "Event description or notes."
                        },
                        "location": {
                            "type": "string",
                            "description": "Event location (address, room name, or video call link)."
                        },
                        "attendees": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "List of attendee email addresses to invite."
                        },
                        "all_day": {
                            "type": "boolean",
                            "description": "If true, create an all-day event."
                        },
                        "calendar_id": {
                            "type": "string",
                            "description": "Calendar ID to create event in (default: primary)"
                        }
                    },
                    "required": ["title", "start"]
                },
                "auth_required": True,
                "status_message": "Creating calendar event..."
            },
            {
                "name": "get_event",
                "description": "Get details of a specific calendar event. Use this when the user wants to see event details, check meeting info, or get specifics about an appointment.",
                "endpoint": "/tools/get_event",
                "method": "POST",
                "parameters": {
                    "properties": {
                        "event_id": {
                            "type": "string",
                            "description": "The event ID to get details for. Required."
                        },
                        "calendar_id": {
                            "type": "string",
                            "description": "Calendar ID the event is in (default: primary)"
                        }
                    },
                    "required": ["event_id"]
                },
                "auth_required": True,
                "status_message": "Getting event details..."
            },
            {
                "name": "update_event",
                "description": "Update an existing calendar event. Use this when the user wants to change, reschedule, modify, or edit an event.",
                "endpoint": "/tools/update_event",
                "method": "POST",
                "parameters": {
                    "properties": {
                        "event_id": {
                            "type": "string",
                            "description": "The event ID to update. Required."
                        },
                        "title": {
                            "type": "string",
                            "description": "New event title."
                        },
                        "start": {
                            "type": "string",
                            "description": "New start time, preferably with the user's UTC offset, such as '2026-01-25T14:00:00-05:00'. Without an offset it is read in the calendar's time zone."
                        },
                        "end": {
                            "type": "string",
                            "description": "New end time. For all-day events, the last day as a date, such as '2026-01-27'."
                        },
                        "description": {
                            "type": "string",
                            "description": "New description."
                        },
                        "location": {
                            "type": "string",
                            "description": "New location."
                        },
                        "calendar_id": {
                            "type": "string",
                            "description": "Calendar ID (default: primary)"
                        }
                    },
                    "required": ["event_id"]
                },
                "auth_required": True,
                "status_message": "Updating event..."
            },
            {
                "name": "delete_event",
                "description": "Delete a calendar event. Use this when the user wants to remove, cancel, or delete an event from their calendar.",
                "endpoint": "/tools/delete_event",
                "method": "POST",
                "parameters": {
                    "properties": {
                        "event_id": {
                            "type": "string",
                            "description": "The event ID to delete. Required."
                        },
                        "calendar_id": {
                            "type": "string",
                            "description": "Calendar ID (default: primary)"
                        }
                    },
                    "required": ["event_id"]
                },
                "auth_required": True,
                "status_message": "Deleting event..."
            },
            {
                "name": "list_calendars",
                "description": "List all calendars available to the user. Use this when the user wants to see their calendars, check which calendars they have access to, or find a calendar ID.",
                "endpoint": "/tools/list_calendars",
                "method": "POST",
                "parameters": {
                    "properties": {},
                    "required": []
                },
                "auth_required": True,
                "status_message": "Getting your calendars..."
            }
        ]
    }


# ============================================
# Chat Tool Endpoints
# ============================================

@app.post("/tools/list_events", tags=["chat_tools"], response_model=ChatToolResponse, dependencies=[Depends(require_tool_call)])
async def tool_list_events(request: Request):
    """List upcoming calendar events."""
    try:
        body = await request.json()
        if not isinstance(body, dict):
            body = {}
        log(f"=== LIST_EVENTS ===")

        uid = body.get("uid")
        days = _coerce_int(body.get("days"), default=7, minimum=1, maximum=30)
        max_results = _coerce_int(body.get("max_results"), default=10, minimum=1, maximum=50)

        if not uid:
            return ChatToolResponse(error="User ID is required")

        access_token = get_valid_access_token(uid)
        if not access_token:
            return ChatToolResponse(error="Please connect your Google Calendar first in the app settings.")

        # Use provided calendar_id or fall back to user's default
        calendar_id = body.get("calendar_id") or get_default_calendar(uid)

        # Calculate time range
        now = datetime.now(timezone.utc)
        time_min = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        time_max = (now + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")

        result = calendar_api_request(uid, "GET", f"/calendars/{calendar_id}/events", params={
            "timeMin": time_min,
            "timeMax": time_max,
            "maxResults": max_results,
            "singleEvents": True,
            "orderBy": "startTime"
        })

        if not result or "error" in result:
            return ChatToolResponse(error=f"Failed to get events: {result.get('error', 'Unknown error')}")

        events = result.get("items", [])
        if not isinstance(events, list):
            events = []

        if not events:
            return ChatToolResponse(result=f"No events in the next {days} days.")

        result_parts = [f"**Upcoming Events ({len(events)})**", ""]

        for event in events:
            if not isinstance(event, dict):
                continue
            summary = event.get("summary", "No title")
            time_str = format_event_time(event)
            location = event.get("location", "")
            event_id = event.get("id", "")

            line = f"- **{summary}**\n  {time_str}"
            if location:
                line += f"\n  Location: {location}"
            line += f"\n  ID: `{event_id}`"
            result_parts.append(line)

        return ChatToolResponse(result="\n".join(result_parts))

    except Exception as e:
        log(f"Error listing events: {e}")
        import traceback
        traceback.print_exc()
        return ChatToolResponse(error=f"Failed to list events: {str(e)}")


@app.post("/tools/create_event", tags=["chat_tools"], response_model=ChatToolResponse, dependencies=[Depends(require_tool_call)])
async def tool_create_event(request: Request):
    """Create a new calendar event."""
    try:
        body = await request.json()
        if not isinstance(body, dict):
            body = {}
        log(f"=== CREATE_EVENT ===")
        log(f"Request: {body}")

        uid = body.get("uid")
        title = body.get("title")
        start_str = body.get("start")
        end_str = body.get("end")
        description = body.get("description", "")
        location = body.get("location", "")
        attendees = _normalize_attendees(body.get("attendees"))
        all_day = body.get("all_day") is True

        if not uid:
            return ChatToolResponse(error="User ID is required")

        # Use provided calendar_id or fall back to user's default
        calendar_id = body.get("calendar_id") or get_default_calendar(uid)

        if not title:
            return ChatToolResponse(error="Event title is required")

        if not start_str:
            return ChatToolResponse(error="Event start time is required")

        access_token = get_valid_access_token(uid)
        if not access_token:
            return ChatToolResponse(error="Please connect your Google Calendar first in the app settings.")

        # Parse start time
        zone = calendar_zone(uid, calendar_id)
        try:
            start_dt, is_all_day = parse_datetime(start_str, as_written=all_day, zone=zone)
            if all_day:
                is_all_day = True
        except ValueError as e:
            return ChatToolResponse(error=str(e))

        # Parse or calculate end time
        if end_str:
            try:
                end_dt, end_is_date = parse_datetime(end_str, as_written=is_all_day, zone=zone)
            except ValueError as e:
                return ChatToolResponse(error=f"Invalid end time: {e}")
            if is_all_day:
                end_dt = _all_day_end(start_dt, end_dt, end_is_date)
            if end_dt <= start_dt:
                return ChatToolResponse(error="End time must be after start time")
        else:
            if is_all_day:
                end_dt = start_dt + timedelta(days=1)
            else:
                end_dt = start_dt + timedelta(hours=1)

        # Build event data
        event_data = {
            "summary": title,
        }

        if is_all_day:
            event_data["start"] = {"date": start_dt.strftime("%Y-%m-%d")}
            event_data["end"] = {"date": end_dt.strftime("%Y-%m-%d")}
        else:
            event_data["start"] = {"dateTime": start_dt.isoformat(), "timeZone": "UTC"}
            event_data["end"] = {"dateTime": end_dt.isoformat(), "timeZone": "UTC"}

        if description:
            event_data["description"] = description

        if location:
            event_data["location"] = location

        if attendees:
            event_data["attendees"] = [{"email": email} for email in attendees]

        log(f"Creating event: {event_data}")

        result = calendar_api_request(uid, "POST", f"/calendars/{calendar_id}/events", json_data=event_data)

        if not result or "error" in result:
            return ChatToolResponse(error=f"Failed to create event: {result.get('error', 'Unknown error')}")

        event_id = result.get("id", "")
        html_link = result.get("htmlLink", "")
        time_str = format_event_time(result)

        result_parts = [
            "**Event Created!**",
            "",
            f"**{title}**",
            f"When: {time_str}",
        ]
        if location:
            result_parts.append(f"Where: {location}")
        if attendees:
            result_parts.append(f"Attendees: {', '.join(attendees)}")
        if html_link:
            result_parts.append(f"Link: {html_link}")
        result_parts.append(f"ID: `{event_id}`")

        return ChatToolResponse(result="\n".join(result_parts))

    except Exception as e:
        log(f"Error creating event: {e}")
        import traceback
        traceback.print_exc()
        return ChatToolResponse(error=f"Failed to create event: {str(e)}")


@app.post("/tools/get_event", tags=["chat_tools"], response_model=ChatToolResponse, dependencies=[Depends(require_tool_call)])
async def tool_get_event(request: Request):
    """Get details of a specific event."""
    try:
        body = await request.json()
        if not isinstance(body, dict):
            body = {}
        uid = body.get("uid")
        event_id = body.get("event_id")

        if not uid:
            return ChatToolResponse(error="User ID is required")

        if not event_id:
            return ChatToolResponse(error="Event ID is required. Use 'list events' to find event IDs.")

        access_token = get_valid_access_token(uid)
        if not access_token:
            return ChatToolResponse(error="Please connect your Google Calendar first in the app settings.")

        # Use provided calendar_id or fall back to user's default
        calendar_id = body.get("calendar_id") or get_default_calendar(uid)

        result = calendar_api_request(uid, "GET", f"/calendars/{calendar_id}/events/{event_id}")

        if not result or "error" in result:
            return ChatToolResponse(error=f"Event not found: {result.get('error', 'Unknown error')}")

        summary = result.get("summary", "No title")
        description = result.get("description", "")
        location = result.get("location", "")
        status = result.get("status", "confirmed")
        html_link = result.get("htmlLink", "")
        time_str = format_event_time(result)

        attendees = result.get("attendees", [])
        if not isinstance(attendees, list):
            attendees = []
        attendee_list = [
            a.get("email", "").strip()
            for a in attendees
            if isinstance(a, dict) and a.get("email") and a.get("email").strip()
        ]

        result_parts = [
            f"**{summary}**",
            "",
            f"**When:** {time_str}",
            f"**Status:** {status.title()}",
        ]

        if location:
            result_parts.append(f"**Where:** {location}")

        if description:
            desc_preview = description[:300]
            if len(description) > 300:
                desc_preview += "..."
            result_parts.append(f"**Description:** {desc_preview}")

        if attendee_list:
            result_parts.append(f"**Attendees:** {', '.join(attendee_list)}")

        if html_link:
            result_parts.append(f"**Link:** {html_link}")

        result_parts.append(f"**Event ID:** `{event_id}`")

        return ChatToolResponse(result="\n".join(result_parts))

    except Exception as e:
        log(f"Error getting event: {e}")
        return ChatToolResponse(error=f"Failed to get event: {str(e)}")


@app.post("/tools/update_event", tags=["chat_tools"], response_model=ChatToolResponse, dependencies=[Depends(require_tool_call)])
async def tool_update_event(request: Request):
    """Update an existing calendar event."""
    try:
        body = await request.json()
        if not isinstance(body, dict):
            body = {}
        log(f"=== UPDATE_EVENT ===")

        uid = body.get("uid")
        event_id = body.get("event_id")
        title = body.get("title")
        start_str = body.get("start")
        end_str = body.get("end")
        description = body.get("description")
        location = body.get("location")
        attendees_raw = body.get("attendees")

        if not uid:
            return ChatToolResponse(error="User ID is required")

        if not event_id:
            return ChatToolResponse(error="Event ID is required. Use 'list events' to find event IDs.")

        access_token = get_valid_access_token(uid)
        if not access_token:
            return ChatToolResponse(error="Please connect your Google Calendar first in the app settings.")

        # Use provided calendar_id or fall back to user's default
        calendar_id = body.get("calendar_id") or get_default_calendar(uid)

        # Get existing event first
        existing = calendar_api_request(uid, "GET", f"/calendars/{calendar_id}/events/{event_id}")
        if not existing or "error" in existing:
            return ChatToolResponse(error=f"Event not found: {existing.get('error', 'Unknown error')}")

        # Build update data
        update_data = {}
        updates = []

        if title:
            update_data["summary"] = title
            updates.append(f"Title: {title}")

        start_dt = None
        end_dt = None
        zone = calendar_zone(uid, calendar_id)

        if start_str:
            try:
                start_dt, is_all_day = parse_datetime(start_str, zone=zone)
                if is_all_day:
                    update_data["start"] = {"date": start_dt.strftime("%Y-%m-%d")}
                else:
                    update_data["start"] = {"dateTime": start_dt.isoformat(), "timeZone": "UTC"}
                updates.append(f"Start: {start_str}")
            except ValueError as e:
                return ChatToolResponse(error=f"Invalid start time: {e}")

        if end_str:
            try:
                end_dt, is_all_day = parse_datetime(end_str, zone=zone)
                if is_all_day:
                    end_dt += timedelta(days=1)  # Google's end date is the day after the last one
                    update_data["end"] = {"date": end_dt.strftime("%Y-%m-%d")}
                else:
                    update_data["end"] = {"dateTime": end_dt.isoformat(), "timeZone": "UTC"}
                updates.append(f"End: {end_str}")
            except ValueError as e:
                return ChatToolResponse(error=f"Invalid end time: {e}")

        if start_dt and not end_str:
            # Moving only the start keeps the event's length; otherwise it could end before it starts.
            length = _event_length(existing)
            if length and "date" in update_data["start"] and "date" in existing["start"]:
                update_data["end"] = {"date": (start_dt + length).strftime("%Y-%m-%d")}
            elif length and "dateTime" in update_data["start"] and "dateTime" in existing["start"]:
                update_data["end"] = {"dateTime": (start_dt + length).isoformat(), "timeZone": "UTC"}

        if start_dt and end_dt and end_dt <= start_dt:
            return ChatToolResponse(error="End time must be after start time")

        if description is not None:
            update_data["description"] = description
            updates.append("Description updated")

        if location is not None:
            update_data["location"] = location
            updates.append(f"Location: {location}")

        if attendees_raw is not None:
            attendees = _normalize_attendees(attendees_raw)
            update_data["attendees"] = [{"email": email} for email in attendees]
            updates.append(f"Attendees: {', '.join(attendees)}")

        if not update_data:
            return ChatToolResponse(error="No updates provided. Specify title, start, end, description, location, or attendees.")

        result = calendar_api_request(uid, "PATCH", f"/calendars/{calendar_id}/events/{event_id}", json_data=update_data)

        if not result or "error" in result:
            return ChatToolResponse(error=f"Failed to update event: {result.get('error', 'Unknown error')}")

        result_parts = ["**Event Updated!**", ""] + updates

        return ChatToolResponse(result="\n".join(result_parts))

    except Exception as e:
        log(f"Error updating event: {e}")
        return ChatToolResponse(error=f"Failed to update event: {str(e)}")


@app.post("/tools/delete_event", tags=["chat_tools"], response_model=ChatToolResponse, dependencies=[Depends(require_tool_call)])
async def tool_delete_event(request: Request):
    """Delete a calendar event."""
    try:
        body = await request.json()
        if not isinstance(body, dict):
            body = {}
        uid = body.get("uid")
        event_id = body.get("event_id")

        if not uid:
            return ChatToolResponse(error="User ID is required")

        if not event_id:
            return ChatToolResponse(error="Event ID is required. Use 'list events' to find event IDs.")

        access_token = get_valid_access_token(uid)
        if not access_token:
            return ChatToolResponse(error="Please connect your Google Calendar first in the app settings.")

        # Use provided calendar_id or fall back to user's default
        calendar_id = body.get("calendar_id") or get_default_calendar(uid)

        # Get event title first for confirmation message
        existing = calendar_api_request(uid, "GET", f"/calendars/{calendar_id}/events/{event_id}")
        event_title = existing.get("summary", "Event") if existing and "error" not in existing else "Event"

        result = calendar_api_request(uid, "DELETE", f"/calendars/{calendar_id}/events/{event_id}")

        if result and "error" in result:
            return ChatToolResponse(error=f"Failed to delete event: {result.get('error', 'Unknown error')}")

        return ChatToolResponse(result=f"**Event Deleted**\n\nDeleted: {event_title}")

    except Exception as e:
        log(f"Error deleting event: {e}")
        return ChatToolResponse(error=f"Failed to delete event: {str(e)}")


@app.post("/tools/list_calendars", tags=["chat_tools"], response_model=ChatToolResponse, dependencies=[Depends(require_tool_call)])
async def tool_list_calendars(request: Request):
    """List all calendars available to the user."""
    try:
        body = await request.json()
        if not isinstance(body, dict):
            body = {}
        uid = body.get("uid")

        if not uid:
            return ChatToolResponse(error="User ID is required")

        access_token = get_valid_access_token(uid)
        if not access_token:
            return ChatToolResponse(error="Please connect your Google Calendar first in the app settings.")

        result = calendar_api_request(uid, "GET", "/users/me/calendarList")

        if not result or "error" in result:
            return ChatToolResponse(error=f"Failed to list calendars: {result.get('error', 'Unknown error')}")

        calendars = result.get("items", [])
        if not isinstance(calendars, list):
            calendars = []

        if not calendars:
            return ChatToolResponse(result="No calendars found.")

        result_parts = [f"**Your Calendars ({len(calendars)})**", ""]

        for cal in calendars:
            if not isinstance(cal, dict):
                continue
            name = cal.get("summary", "Unnamed")
            cal_id = cal.get("id", "")
            primary = " (Primary)" if cal.get("primary") else ""
            access_role = cal.get("accessRole", "")

            result_parts.append(f"- **{name}**{primary}")
            result_parts.append(f"  ID: `{cal_id}`")
            if access_role:
                result_parts.append(f"  Access: {access_role}")

        return ChatToolResponse(result="\n".join(result_parts))

    except Exception as e:
        log(f"Error listing calendars: {e}")
        return ChatToolResponse(error=f"Failed to list calendars: {str(e)}")


# ============================================
# OAuth & Setup Endpoints
# ============================================

@app.get("/")
async def root(request: Request, uid: str = Query(None), omi_token: str = Query(None)):
    """Root endpoint - Homepage."""
    if not uid:
        return {
            "app": "Google Calendar Omi Integration",
            "version": "1.0.0",
            "status": "active",
            "endpoints": {
                "auth": "/auth/google?uid=<user_id>",
                "setup_check": "/setup/google?uid=<user_id>",
                "tools_manifest": "/.well-known/omi-tools.json"
            }
        }

    if await asyncio.to_thread(page_account, request, uid, omi_token) is None:
        return signin_required_page("Google Calendar")

    tokens = get_google_tokens(uid)

    if not tokens:
        # uid is client-controlled and lands in href/action attributes below;
        # percent-encode once so a quote cannot break out of the attribute.
        auth_url = f"/auth/google?uid={quote(uid, safe='')}"
        return start_session(HTMLResponse(content=f"""
        <html>
            <head>
                <meta name="viewport" content="width=device-width, initial-scale=1">
                <title>Google Calendar - Connect</title>
                <style>{get_css()}</style>
            </head>
            <body>
                <div class="container">
                    <div class="icon">📅</div>
                    <h1>Google Calendar</h1>
                    <p>Manage your calendar through Omi chat</p>

                    <a href="{auth_url}" class="btn btn-primary btn-block">
                        Connect Google Calendar
                    </a>

                    <div class="card">
                        <h3>What You Can Do</h3>
                        <ul>
                            <li><strong>View Events</strong> - See your upcoming schedule</li>
                            <li><strong>Create Events</strong> - Schedule meetings and appointments</li>
                            <li><strong>Update Events</strong> - Reschedule or modify events</li>
                            <li><strong>Delete Events</strong> - Remove events from your calendar</li>
                        </ul>
                    </div>

                    <div class="card">
                        <h3>Example Commands</h3>
                        <div class="example">"What's on my calendar today?"</div>
                        <div class="example">"Schedule a meeting tomorrow at 2pm"</div>
                        <div class="example">"Cancel my 3pm appointment"</div>
                    </div>

                    <div class="footer">Powered by <strong>Omi</strong></div>
                </div>
            </body>
        </html>
        """), uid)

    # User is connected - fetch calendars for selection
    calendars = get_user_calendars(uid)
    current_calendar = get_default_calendar(uid)

    # Build calendar options HTML
    calendar_options = ""
    current_calendar_name = "Primary Calendar"
    if calendars:
        for cal in calendars:
            cal_id = str(cal.get("id", ""))
            cal_name = str(cal.get("name", ""))
            selected = "selected" if cal_id == current_calendar or (current_calendar == "primary" and cal.get("primary")) else ""
            primary_badge = " (Primary)" if cal.get("primary") else ""
            safe_id = html.escape(cal_id, quote=True)
            safe_name = html.escape(cal_name)
            calendar_options += f'<option value="{safe_id}" {selected}>{safe_name}{primary_badge}</option>'
            if selected:
                current_calendar_name = cal_name + primary_badge
    else:
        calendar_options = '<option value="primary" selected>Primary Calendar</option>'

    return start_session(HTMLResponse(content=f"""
    <html>
        <head>
            <meta name="viewport" content="width=device-width, initial-scale=1">
            <title>Google Calendar - Connected</title>
            <style>{get_css()}</style>
        </head>
        <body>
            <div class="container">
                <div class="success-box">
                    <div class="icon" style="font-size: 48px;">✓</div>
                    <h2>Google Calendar Connected</h2>
                    <p>Your Google Calendar is linked to Omi</p>
                </div>

                <div class="card">
                    <h3>Default Calendar</h3>
                    <p style="text-align: left; margin-bottom: 12px;">Choose which calendar to use when creating events:</p>
                    <form action="/update-calendar" method="POST" id="calendarForm">
                        <input type="hidden" name="uid" value="{html.escape(uid)}">
                        <select name="calendar_id" class="select-input" onchange="this.form.submit()">
                            {calendar_options}
                        </select>
                    </form>
                </div>

                <div class="card">
                    <h3>Try These Commands</h3>
                    <div class="example">"Show me my calendar for this week"</div>
                    <div class="example">"Create a meeting with John tomorrow at 3pm"</div>
                    <div class="example">"What do I have scheduled for Friday?"</div>
                </div>

                <form method="post" action="/disconnect?uid={html.escape(quote(uid, safe=''))}">
                    <button type="submit" class="btn btn-secondary btn-block">
                        Disconnect Google Calendar
                    </button>
                </form>

                <div class="footer">Powered by <strong>Omi</strong></div>
            </div>
        </body>
    </html>
    """), uid)


@app.get("/auth/google")
async def google_auth(request: Request, uid: str = Query(...), omi_token: str = Query(None)):
    """Start Google OAuth2 flow for the signed-in account."""
    if not GOOGLE_CLIENT_ID or not GOOGLE_CLIENT_SECRET:
        raise HTTPException(status_code=500, detail="Google OAuth credentials not configured")
    if await asyncio.to_thread(page_account, request, uid, omi_token) is None:
        return signin_required_page("Google Calendar")

    # A random state, held server-side per account and bound to this browser.
    response = RedirectResponse(url="/")
    state = start_oauth(response, uid)
    store_oauth_state(uid, state)

    params = {
        "client_id": GOOGLE_CLIENT_ID,
        "redirect_uri": GOOGLE_REDIRECT_URI,
        "response_type": "code",
        "scope": " ".join(GOOGLE_SCOPES),
        "access_type": "offline",
        "prompt": "consent",
        "state": state
    }

    response.headers["location"] = f"{GOOGLE_AUTH_URL}?{urlencode(params)}"
    return start_session(response, uid)


@app.get("/auth/google/callback")
async def google_callback(
    request: Request,
    code: str = Query(None),
    state: str = Query(None),
    error: str = Query(None)
):
    """Handle Google OAuth2 callback."""
    if error:
        return HTMLResponse(content=f"""
        <html>
            <head><style>{get_css()}</style></head>
            <body>
                <div class="container">
                    <div class="error-box">
                        <h2>Authorization Failed</h2>
                        <p>{html.escape(error)}</p>
                    </div>
                </div>
            </body>
        </html>
        """, status_code=400)

    if not code or not state:
        return HTMLResponse(content=f"""
        <html>
            <head><style>{get_css()}</style></head>
            <body>
                <div class="container">
                    <div class="error-box">
                        <h2>Authorization Failed</h2>
                        <p>Missing authorization code or state.</p>
                    </div>
                </div>
            </body>
        </html>
        """, status_code=400)

    # The account comes from the signed state cookie of the browser that started
    # this flow, never from the state value itself.
    uid = finish_oauth(request, state)
    if not uid:
        return HTMLResponse(
            content="This sign-in link expired. Open Google Calendar settings from Omi again.", status_code=400
        )

    # Verify state against the value held server-side for that account
    stored_state = get_oauth_state(uid)
    if not isinstance(stored_state, str) or not secrets.compare_digest(stored_state.encode(), state.encode()):
        return HTMLResponse(content="State mismatch", status_code=400)

    delete_oauth_state(uid)

    # Exchange code for tokens
    try:
        response = requests.post(
            GOOGLE_TOKEN_URL,
            data={
                "client_id": GOOGLE_CLIENT_ID,
                "client_secret": GOOGLE_CLIENT_SECRET,
                "code": code,
                "grant_type": "authorization_code",
                "redirect_uri": GOOGLE_REDIRECT_URI
            },
            timeout=REQUEST_TIMEOUT,
        )

        if response.status_code != 200:
            log(f"Token exchange failed: {response.status_code}")
            return HTMLResponse(content=f"Token exchange failed: {response.status_code}", status_code=400)

        token_data = response.json()
        access_token = token_data.get("access_token")
        refresh_token = token_data.get("refresh_token")
        expires_in = token_data.get("expires_in", 3600)

        if not access_token:
            return HTMLResponse(content="No access token received", status_code=400)

        expires_at = (datetime.utcnow() + timedelta(seconds=expires_in)).isoformat() + "Z"

        store_google_tokens(uid, access_token, refresh_token or "", expires_at)

        connected = HTMLResponse(content=f"""
        <html>
            <head>
                <meta name="viewport" content="width=device-width, initial-scale=1">
                <title>Connected!</title>
                <style>{get_css()}</style>
            </head>
            <body>
                <div class="container">
                    <div class="success-box">
                        <div class="icon" style="font-size: 72px;">🎉</div>
                        <h2>Successfully Connected!</h2>
                        <p>Your Google Calendar is now linked to Omi</p>
                    </div>

                    <a href="/?uid={quote(uid, safe='')}" class="btn btn-primary btn-block">
                        Continue to Settings
                    </a>

                    <div class="card">
                        <h3>Ready to Go!</h3>
                        <p>You can now manage your calendar by chatting with Omi.</p>
                        <p>Try: <strong>"What's on my calendar today?"</strong></p>
                    </div>

                    <div class="footer">Powered by <strong>Omi</strong></div>
                </div>
            </body>
        </html>
        """)
        return clear_oauth(start_session(connected, uid))

    except Exception as e:
        log(f"OAuth error: {e}")
        import traceback
        traceback.print_exc()
        return HTMLResponse(content="Authentication error. Please try connecting again.", status_code=500)


@app.get("/setup/google")
async def check_setup(request: Request, uid: str = Query(...)):
    """Check if user has completed Google Calendar setup."""
    require_status(request, uid)
    tokens = get_google_tokens(uid)
    return {"is_setup_completed": tokens is not None}


@app.post("/disconnect")
async def disconnect(request: Request, uid: str = Query(...)):
    """Disconnect Google Calendar. Requires the signed-in settings session for this account."""
    require_session(request, uid)
    delete_google_tokens(uid)
    return RedirectResponse(url=f"/?uid={quote(uid, safe='')}", status_code=303)


@app.post("/update-calendar")
async def update_calendar(request: Request):
    """Update the default calendar for a user."""
    form_data = await request.form()
    uid = form_data.get("uid")
    calendar_id = form_data.get("calendar_id")

    if not isinstance(uid, str) or not uid:
        raise HTTPException(status_code=400, detail="User ID is required")
    require_session(request, uid)

    if calendar_id:
        store_user_setting(uid, "default_calendar", calendar_id)
        log(f"Updated default calendar for {uid} to {calendar_id}")

    return RedirectResponse(url=f"/?uid={quote(uid, safe='')}", status_code=303)


@app.get("/health")
async def health_check():
    await asyncio.to_thread(auth_ready)
    """Health check endpoint."""
    return {"status": "healthy", "service": "google-calendar-omi"}


# ============================================
# CSS Styles
# ============================================

def get_css() -> str:
    """Returns Google-inspired dark theme CSS."""
    return """
        * { margin: 0; padding: 0; box-sizing: border-box; }
        body {
            font-family: 'Google Sans', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
            background: #1a1a2e;
            color: #e0e0e0;
            min-height: 100vh;
            padding: 20px;
            line-height: 1.6;
        }
        .container { max-width: 600px; margin: 0 auto; }
        .icon { font-size: 64px; text-align: center; margin-bottom: 20px; }
        h1 { color: #fff; font-size: 28px; text-align: center; margin-bottom: 8px; }
        h2 { color: #fff; font-size: 22px; margin-bottom: 12px; }
        h3 { color: #fff; font-size: 18px; margin-bottom: 12px; }
        p { color: #a0a0a0; text-align: center; margin-bottom: 24px; }
        .card {
            background: #252540;
            border-radius: 12px;
            padding: 24px;
            margin-bottom: 16px;
            border: 1px solid #3a3a5c;
        }
        .btn {
            display: inline-block;
            padding: 14px 24px;
            border-radius: 8px;
            text-decoration: none;
            font-weight: 500;
            font-size: 16px;
            border: none;
            cursor: pointer;
            text-align: center;
            transition: all 0.2s;
        }
        .btn-primary {
            background: #4285f4;
            color: #fff;
        }
        .btn-primary:hover { background: #5a9cf5; }
        .btn-secondary {
            background: transparent;
            color: #a0a0a0;
            border: 1px solid #3a3a5c;
        }
        .btn-secondary:hover { background: #3a3a5c; }
        .btn-block { display: block; width: 100%; margin: 12px 0; }
        .success-box {
            background: rgba(52, 168, 83, 0.15);
            border: 1px solid #34a853;
            border-radius: 12px;
            padding: 32px;
            text-align: center;
            margin-bottom: 24px;
        }
        .success-box h2 { color: #34a853; }
        .error-box {
            background: rgba(234, 67, 53, 0.15);
            border: 1px solid #ea4335;
            border-radius: 12px;
            padding: 32px;
            text-align: center;
        }
        .error-box h2 { color: #ea4335; }
        ul { list-style: none; padding: 0; }
        li { padding: 10px 0; border-bottom: 1px solid #3a3a5c; }
        li:last-child { border-bottom: none; }
        .example {
            background: #1a1a2e;
            padding: 12px 16px;
            border-radius: 8px;
            margin: 8px 0;
            font-style: italic;
            color: #a0a0a0;
            border: 1px solid #3a3a5c;
        }
        .footer {
            text-align: center;
            color: #606060;
            margin-top: 40px;
            padding: 20px;
            font-size: 14px;
        }
        .footer strong { color: #4285f4; }
        .select-input {
            width: 100%;
            padding: 12px 16px;
            font-size: 16px;
            border: 1px solid #3a3a5c;
            border-radius: 8px;
            background: #1a1a2e;
            color: #e0e0e0;
            cursor: pointer;
            appearance: none;
            background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='12' height='12' viewBox='0 0 12 12'%3E%3Cpath fill='%23a0a0a0' d='M6 8L1 3h10z'/%3E%3C/svg%3E");
            background-repeat: no-repeat;
            background-position: right 12px center;
        }
        .select-input:focus {
            outline: none;
            border-color: #4285f4;
        }
        .select-input:hover {
            border-color: #5a5a8c;
        }
        @media (max-width: 480px) {
            body { padding: 12px; }
            .card { padding: 18px; }
            h1 { font-size: 24px; }
        }
    """


# ============================================
# Main Entry Point
# ============================================

if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PORT", 8080))
    host = os.getenv("HOST", "0.0.0.0")

    print("Google Calendar Omi Integration")
    print("=" * 50)
    print(f"Starting on {host}:{port}")
    print("=" * 50)

    uvicorn.run("main:app", host=host, port=port, reload=True)
