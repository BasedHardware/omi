"""Untitled calendar events keep the ``Untitled Event`` fallback (regression).

Google omits ``summary`` for untitled events, but provider rows also surface a
null, empty or whitespace-only value. The missing-field default in
``str(event.get('summary', 'Untitled Event'))`` never fires for those rows, so
``select_capture_gaps`` handed the capture-gaps route the literal ``"None"`` and
blank titles, and ``get_overlapping_calendar_event`` built a
``CalendarEventLink`` with the same. Both real caller paths are driven here with
provider-shaped rows; named events must keep their exact title.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import routers.google_calendar as gc
import utils.conversations.calendar_linking as cl

WINDOW_START = datetime(2027, 1, 1, 9, 0, tzinfo=timezone.utc)
WINDOW_END = datetime(2027, 1, 1, 13, 0, tzinfo=timezone.utc)


def _event(event_id: str, summary, start=None, end=None) -> dict:
    start = start or WINDOW_START + timedelta(hours=1)
    end = end or start + timedelta(minutes=30)
    return {
        'id': event_id,
        'summary': summary,
        'status': 'confirmed',
        'start': {'dateTime': start.isoformat()},
        'end': {'dateTime': end.isoformat()},
        'attendees': [{'self': True, 'responseStatus': 'accepted', 'email': 'me@example.com'}],
    }


def test_capture_gaps_route_reports_unusable_summaries_as_untitled_event():
    """get_calendar_capture_gaps -> select_capture_gaps: null/empty/whitespace
    summaries surface the fallback, not "None" or a blank."""
    events = [
        _event('evt-null', None),
        _event('evt-empty', ''),
        _event('evt-blank', '   '),
        _event('evt-named', 'Board Review'),
    ]

    with (
        patch.object(gc, '_get_google_calendar_token', MagicMock(return_value=('fixture', {'connected': True}))),
        patch.object(gc, 'get_google_calendar_events_with_truncation', AsyncMock(return_value=(events, False))),
        patch.object(gc.conversations_db, 'get_conversations', MagicMock(return_value=[])),
    ):
        rows = asyncio.run(gc.get_calendar_capture_gaps(start=WINDOW_START, end=WINDOW_END, uid='uid-1'))

    assert [(row.event_id, row.title) for row in rows] == [
        ('evt-null', 'Untitled Event'),
        ('evt-empty', 'Untitled Event'),
        ('evt-blank', 'Untitled Event'),
        ('evt-named', 'Board Review'),
    ]


def test_overlapping_calendar_event_link_falls_back_when_summary_is_null():
    """get_overlapping_calendar_event -> select_overlapping_calendar_event ->
    CalendarEventLink: a null summary links as Untitled Event."""
    event = _event(
        'evt-null-overlap',
        None,
        start=WINDOW_START + timedelta(minutes=5),
        end=WINDOW_START + timedelta(minutes=35),
    )

    with (
        patch.object(
            cl.users_db, 'get_integration', MagicMock(return_value={'connected': True, 'access_token': 'fixture'})
        ),
        patch.object(cl, 'get_google_calendar_events', AsyncMock(return_value=[event])),
    ):
        link = asyncio.run(
            cl.get_overlapping_calendar_event(
                'uid-1',
                WINDOW_START + timedelta(minutes=10),
                WINDOW_START + timedelta(minutes=30),
            )
        )

    assert link is not None
    assert link.event_id == 'evt-null-overlap'
    assert link.title == 'Untitled Event'
