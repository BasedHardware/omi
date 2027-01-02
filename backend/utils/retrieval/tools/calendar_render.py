"""Model-facing rendering of Google Calendar events for the chat calendar tools.

Kept apart from calendar_tools.py (API access and tool entry points) so event text
formatting, untrusted-content fencing and all-day date handling live in one place.
"""

import logging
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from utils.model_text import DisplayClock, format_date, format_instant, format_span, truncation_note, untrusted_block

logger = logging.getLogger(__name__)


def all_day_date(value: Any, clock: DisplayClock) -> Optional[Tuple[date, str]]:
    """Interpret a Calendar all-day date in the user's calendar zone, not UTC midnight."""
    try:
        day = date.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    local_midnight = datetime.combine(day, time.min).replace(tzinfo=clock.tz)
    return day, format_date(local_midnight, clock)


def readable_range(
    time_min: Optional[datetime], time_max: Optional[datetime]
) -> tuple[Optional[datetime], Optional[str]]:
    """The start to search from, or an error to return.

    A missing start means now, which Google refuses when the end is already past: read the week before that end.
    """
    if time_min and time_max and time_max <= time_min:
        return None, "Error: end_date must be after start_date. Nothing was searched; correct the dates and call again."
    if time_min is None and time_max and time_max <= datetime.now(timezone.utc):
        return time_max - timedelta(days=7), None
    return time_min, None


def searched_window(time_min: Optional[datetime], time_max: Optional[datetime], clock: DisplayClock) -> str:
    """The range an event search really covered; with no dates that is only the coming week."""
    if time_min and time_max:
        return f" between {format_instant(time_min, clock)} and {format_instant(time_max, clock)}"
    if time_max:
        return f" between now and {format_instant(time_max, clock)}"
    return " in the next 7 days, the only range searched. If it may be earlier or later, search again with its dates"


def render_event_choices(events: List[Dict[str, Any]], clock: DisplayClock) -> str:
    """Events the person has to choose between, each with the id a follow-up call needs."""
    return "".join(
        render_calendar_event(event, i, clock).rstrip() + f"\n   event_id: {event.get('id')}\n"
        for i, event in enumerate(events, 1)
    )


def render_calendar_event(event: Dict[str, Any], index: int, clock: DisplayClock) -> str:
    """Format one event, fencing text supplied by event owners and attendees."""
    summary = event.get('summary') or 'No title'
    result = f"{index}. Title: {untrusted_block('calendar title', str(summary))}\n"

    start = event.get('start') if isinstance(event.get('start'), dict) else {}
    end = event.get('end') if isinstance(event.get('end'), dict) else {}
    if start.get('dateTime') is not None or ('dateTime' in start and 'date' not in start):
        try:
            start_dt = datetime.fromisoformat(start['dateTime'].replace('Z', '+00:00'))
            end_dt = datetime.fromisoformat(end['dateTime'].replace('Z', '+00:00'))
            result += f"   When: {format_span(start_dt, end_dt, clock)}\n"
        except (ValueError, TypeError, KeyError, AttributeError):
            result += "   When: unknown time (event timestamp could not be parsed)\n"
    elif 'date' in start:
        start_day = all_day_date(start.get('date'), clock)
        end_day = all_day_date(end.get('date'), clock) if 'date' in end else None
        if start_day is None:
            result += "   When: all day; date unavailable\n"
        elif end_day is None:
            result += f"   When: all day, {start_day[1]}\n"
        else:
            inclusive_end = end_day[0] - timedelta(days=1)
            inclusive_end_label = all_day_date(
                inclusive_end.isoformat(),  # not-model-facing: local date parsing helper input
                clock,
            )
            if inclusive_end_label and inclusive_end > start_day[0]:
                result += f"   When: all day, {start_day[1]} – {inclusive_end_label[1]}\n"
            else:
                result += f"   When: all day, {start_day[1]}\n"

    location = event.get('location')
    if location:
        result += f"   Location: {untrusted_block('calendar location', str(location))}\n"

    attendees = event.get('attendees')
    if isinstance(attendees, list) and attendees:
        attendee_text: List[str] = []
        for attendee in attendees:
            if isinstance(attendee, dict):
                display_name = attendee.get('displayName')
                email = attendee.get('email')
                label = (
                    ' <'.join([str(display_name), str(email)]) + '>'
                    if display_name and email
                    else str(display_name or email or '')
                )
            else:
                label = str(attendee)
            if label:
                attendee_text.append(label)
        if attendee_text:
            result += f"   Attendees ({len(attendee_text)}): {untrusted_block('calendar attendees', ', '.join(attendee_text))}\n"

    description = event.get('description', '')
    if description:
        description = str(description)
        was_cut = len(description) > 100
        desc_preview = description[:100] + ('...' if was_cut else '')
        result += f"   Description: {untrusted_block('calendar description', desc_preview)}\n"
        if was_cut:
            result += (
                "   "
                + truncation_note(
                    shown=100,
                    total=len(description),
                    unit="description characters",
                    how_to_get_more="Ask for the event description to be retrieved in full.",
                )
                + "\n"
            )

    return result + "\n"
