"""Omi chat reads calendars synced from the phone (iOS EventKit / Android CalendarContract).

The phone app upserts device-calendar events into ``calendar_meetings`` with
``calendar_source`` ``ios_calendar`` or ``android_calendar``. ``get_calendar_events_tool``
answers from those meetings when Google Calendar is not connected, and adds phone-only
events when both are connected, without changing the Google-only output.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType
from typing import Any, Iterator, Optional

import pytest

from testing.import_isolation import AutoMockModule, load_module_fresh, stub_modules

BACKEND_DIR = Path(__file__).resolve().parents[2]
TOOLS_DIR = BACKEND_DIR / "utils" / "retrieval" / "tools"
GOOGLE_TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
NOT_CONNECTED = (
    'Google Calendar is not connected. Please connect your Google Calendar from settings to view your events.'
)


def _module(name: str, **attributes) -> ModuleType:
    module = ModuleType(name)
    for key, value in attributes.items():
        setattr(module, key, value)
    return module


def _package(name: str) -> ModuleType:
    package = _module(name)
    package.__path__ = []
    return package


def _passthrough_tool(func=None, **_kwargs):
    return func if func is not None else (lambda inner: inner)


async def _run_blocking(_executor, function, *args, **kwargs):
    return function(*args, **kwargs)


class _GoogleAPIError(Exception):
    pass


class _Store:
    """The integrations and meetings the fakes serve, plus what the tool asked for."""

    def __init__(self) -> None:
        self.integrations: dict[str, dict] = {}
        self.meetings: list[dict] = []
        self.list_calls: list[dict] = []
        self.fail_reads = False

    def get_integration(self, _uid: str, key: str) -> Optional[dict]:
        return self.integrations.get(key)

    def list_meetings(
        self, uid: str, start_date=None, end_date=None, limit: int = 50, *, newest_first=True
    ) -> list[dict]:
        if self.fail_reads:
            raise RuntimeError('firestore unavailable')
        self.list_calls.append({'uid': uid, 'start_date': start_date, 'end_date': end_date, 'limit': limit})
        rows = [
            m
            for m in self.meetings
            if (start_date is None or m['start_time'] >= start_date)
            and (end_date is None or m['start_time'] <= end_date)
        ]
        return sorted(rows, key=lambda m: m['start_time'], reverse=newest_first)[:limit]

    def get_meetings_in_time_range(self, _uid: str, start_time: datetime, end_time: datetime) -> list[dict]:
        if self.fail_reads:
            raise RuntimeError('firestore unavailable')
        rows = [m for m in self.meetings if m['start_time'] < end_time and m['end_time'] > start_time]
        return sorted((m for m in rows if not m.get('removed_at')), key=lambda m: m['start_time'])[:10]


class _FakeGoogleCalendar:
    def __init__(self, events: list[dict]):
        self.events = events

    async def request(self, method, url, access_token, params=None, body=None, allow_204=False):
        params = dict(params or {})
        time_min = datetime.strptime(params["timeMin"], GOOGLE_TIME_FORMAT).replace(tzinfo=timezone.utc)
        time_max = datetime.strptime(params["timeMax"], GOOGLE_TIME_FORMAT).replace(tzinfo=timezone.utc)
        rows = sorted(
            (e for e in self.events if time_min <= datetime.fromisoformat(e["start"]["dateTime"]) < time_max),
            key=lambda e: e["start"]["dateTime"],
        )
        return {"items": rows[: int(params["maxResults"])]}


def _google_event(summary: str, start: datetime) -> dict:
    return {
        "id": f"g-{summary}",
        "summary": summary,
        "start": {"dateTime": start.isoformat()},
        "end": {"dateTime": (start + timedelta(minutes=30)).isoformat()},
    }


def _meeting(title: str, start: datetime, source: str = 'ios_calendar', **extra: Any) -> dict:
    return {
        'id': f'm-{title}',
        'calendar_event_id': f'{title}@{int(start.timestamp() * 1000)}',
        'calendar_source': source,
        'title': title,
        'start_time': start,
        'end_time': start + timedelta(minutes=45),
        'duration_minutes': 45,
        'participants': extra.pop('participants', []),
        **extra,
    }


@pytest.fixture
def store() -> _Store:
    return _Store()


@pytest.fixture
def calendar_tools(store: _Store) -> Iterator[ModuleType]:
    stubs = {
        "langchain_core.tools": _module("langchain_core.tools", tool=_passthrough_tool),
        "langchain_core.runnables": _module("langchain_core.runnables", RunnableConfig=dict),
        "database.users": _module("database.users", get_integration=store.get_integration),
        "database.calendar_meetings": _module(
            "database.calendar_meetings",
            list_meetings=store.list_meetings,
            get_meetings_in_time_range=store.get_meetings_in_time_range,
        ),
        "database.google_calendar_preferences": _module(
            "database.google_calendar_preferences", get_selections=lambda _uid: {}
        ),
        "database.notifications": _module("database.notifications", get_user_time_zone=lambda _uid: "UTC"),
        "models.calendar_mutation": AutoMockModule("models.calendar_mutation"),
        "utils.executors": _module("utils.executors", db_executor=object(), run_blocking=_run_blocking),
        "utils.http_client": AutoMockModule("utils.http_client"),
        "utils.integration_telemetry": AutoMockModule("utils.integration_telemetry"),
        "utils.log_sanitizer": AutoMockModule("utils.log_sanitizer"),
        "utils.retrieval.agentic": AutoMockModule("utils.retrieval.agentic"),
        "utils.retrieval.tools": _package("utils.retrieval.tools"),
        "utils.retrieval.tools.google_utils": AutoMockModule("utils.retrieval.tools.google_utils"),
    }
    stubs["utils.retrieval.tools.google_utils"].GoogleAPIError = _GoogleAPIError

    with stub_modules(stubs):
        load_module_fresh(
            "utils.retrieval.google_calendar_selection", str(TOOLS_DIR.parent / "google_calendar_selection.py")
        )
        load_module_fresh("utils.retrieval.tools.calendar_render", str(TOOLS_DIR / "calendar_render.py"))
        load_module_fresh("utils.retrieval.tools.integration_base", str(TOOLS_DIR / "integration_base.py"))
        load_module_fresh("utils.retrieval.tools.device_calendar_events", str(TOOLS_DIR / "device_calendar_events.py"))
        module = load_module_fresh("utils.retrieval.tools.calendar_tools", str(TOOLS_DIR / "calendar_tools.py"))
        yield module


def _google_disconnected(calendar_tools: ModuleType) -> None:
    calendar_tools.prepare_access = lambda *_args: ("uid-1", None, None, NOT_CONNECTED)


def _google_connected(calendar_tools: ModuleType, events: list[dict]) -> None:
    calendar_tools.prepare_access = lambda *_args: ("uid-1", {"connected": True, "access_token": "t"}, "t", None)
    calendar_tools.google_api_request = _FakeGoogleCalendar(events).request


def _hour(offset_hours: int) -> datetime:
    base = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    return base + timedelta(hours=offset_hours)


def _run(calendar_tools: ModuleType, **kwargs) -> str:
    return asyncio.run(calendar_tools.get_calendar_events_tool(**kwargs))


def test_device_calendar_answers_when_google_is_not_connected(calendar_tools, store):
    _google_disconnected(calendar_tools)
    store.integrations['device_calendar'] = {'connected': True}
    store.meetings = [
        _meeting('Design review', _hour(26), participants=[{'name': 'Alex Example', 'email': 'alex@example.com'}]),
        _meeting('Standup', _hour(3), meeting_link='https://meet.google.com/abc-defg-hij'),
        _meeting('Desktop sync', _hour(5), source='macos_calendar'),
        _meeting('Too far out', _hour(24 * 20)),
    ]

    result = _run(calendar_tools)

    assert "Calendar Events (3 found, soonest first):" in result
    assert "Source: calendars synced from the user's phone." in result
    assert result.index('Standup') < result.index('Desktop sync') < result.index('Design review')
    assert 'Too far out' not in result
    assert 'alex@example.com' in result
    assert 'https://meet.google.com/abc-defg-hij' in result
    assert store.list_calls[0]['limit'] == 200


def test_events_already_in_progress_are_listed(calendar_tools, store):
    _google_disconnected(calendar_tools)
    store.integrations['device_calendar'] = {'connected': True}
    now = datetime.now(timezone.utc)
    store.meetings = [
        _meeting('Ended standup', now - timedelta(hours=2)),
        _meeting('Running review', now - timedelta(minutes=20)),
        _meeting('Offsite', now - timedelta(days=1), end_time=now + timedelta(days=1)),
        _meeting('Later sync', now + timedelta(hours=3)),
    ]

    result = _run(calendar_tools)

    assert 'Ended standup' not in result
    assert result.index('Offsite') < result.index('Running review') < result.index('Later sync')
    assert 'Running review' in _run(calendar_tools, search_query='review', start_date=now.isoformat())


def test_device_calendar_search_matches_title_notes_and_participants(calendar_tools, store):
    _google_disconnected(calendar_tools)
    store.integrations['device_calendar'] = {'connected': True}
    store.meetings = [
        _meeting('1:1', _hour(-48), participants=[{'name': 'Alex Example', 'email': 'alex@example.com'}]),
        _meeting('Planning', _hour(-24), notes='Agenda drafted with alex'),
        _meeting('Lunch', _hour(-2)),
    ]

    result = _run(calendar_tools, search_query='Alex')

    assert "Calendar Events (2 found, newest first):" in result
    assert result.index('Planning') < result.index('1:1')
    assert 'Lunch' not in result


def test_search_pages_past_the_newest_page_to_an_older_match(calendar_tools, store):
    _google_disconnected(calendar_tools)
    store.integrations['device_calendar'] = {'connected': True}
    store.meetings = [_meeting(f'Sync {i}', _hour(-2 - i)) for i in range(250)]
    store.meetings.append(_meeting('Offsite with Riley', _hour(-24 * 30)))

    result = _run(calendar_tools, search_query='Riley')

    assert 'Offsite with Riley' in result
    assert len(store.list_calls) == 2
    assert 'Device calendar search is partial' not in result


@pytest.mark.parametrize('google_connected', [False, True])
@pytest.mark.parametrize('has_visible_match', [False, True])
def test_capped_device_calendar_search_reports_partial_results(
    calendar_tools, store, google_connected, has_visible_match
):
    if google_connected:
        _google_connected(calendar_tools, [])
    else:
        _google_disconnected(calendar_tools)
    store.integrations['device_calendar'] = {'connected': True}
    store.meetings = [_meeting(f'Sync {i}', _hour(-2 - i)) for i in range(2000)]
    store.meetings.append(_meeting('Offsite with Riley', _hour(-24 * 100)))
    if has_visible_match:
        store.meetings.append(_meeting('Lunch with Riley', _hour(-1)))

    result = _run(calendar_tools, search_query='Riley')

    assert len(store.list_calls) == 10
    assert 'Device calendar search is partial' in result
    assert 'Offsite with Riley' not in result
    if has_visible_match:
        assert 'Lunch with Riley' in result
    else:
        assert 'No calendar events found in the scanned portion of the range' in result


def test_events_removed_from_the_device_are_not_returned(calendar_tools, store):
    _google_disconnected(calendar_tools)
    store.integrations['device_calendar'] = {'connected': True}
    store.meetings = [
        _meeting('Standup', _hour(3)),
        _meeting('Canceled dinner', _hour(5), removed_at=_hour(0)),
    ]

    result = _run(calendar_tools)

    assert 'Standup' in result
    assert 'Canceled dinner' not in result


def test_not_connected_message_kept_when_no_calendar_is_connected(calendar_tools, store):
    _google_disconnected(calendar_tools)
    store.meetings = [_meeting('Standup', _hour(3))]

    assert _run(calendar_tools) == NOT_CONNECTED
    assert store.list_calls == []


def test_device_read_failure_falls_back_to_not_connected(calendar_tools, store):
    _google_disconnected(calendar_tools)
    store.integrations['device_calendar'] = {'connected': True}
    store.fail_reads = True

    assert _run(calendar_tools) == NOT_CONNECTED


def test_empty_device_window_says_so(calendar_tools, store):
    _google_disconnected(calendar_tools)
    store.integrations['device_calendar'] = {'connected': True}

    result = _run(calendar_tools)

    assert result.startswith('No calendar events found between')
    assert "calendars synced from the user's phone" in result


def test_google_and_device_merge_without_duplicates(calendar_tools, store):
    standup = _hour(3)
    _google_connected(calendar_tools, [_google_event('Standup', standup), _google_event('Board meeting', _hour(30))])
    store.integrations['device_calendar'] = {'connected': True}
    store.meetings = [
        _meeting('Standup', standup),  # the same meeting via the phone's Google account
        _meeting('Dentist', _hour(6), source='android_calendar'),
        _meeting('Desktop only', _hour(7), source='macos_calendar'),
    ]

    result = _run(calendar_tools)

    assert result.count('Standup') == 1
    assert 'Dentist' in result
    assert 'Desktop only' not in result
    assert result.index('Standup') < result.index('Dentist') < result.index('Board meeting')
    assert "Calendar Events (3 found, soonest first):" in result


def test_google_only_output_unchanged_without_device_calendar(calendar_tools, store):
    events = [_google_event('Standup', _hour(3)), _google_event('Board meeting', _hour(30))]
    _google_connected(calendar_tools, events)
    store.meetings = [_meeting('Dentist', _hour(6))]

    result = _run(calendar_tools)

    assert "Calendar Events (2 found, soonest first):" in result
    assert 'Dentist' not in result
    assert "synced from the user's phone" not in result
    assert store.list_calls == []


def test_meeting_without_end_time_uses_its_duration(calendar_tools):
    events_module = calendar_tools.device_calendar_events
    start = datetime(2026, 12, 10, 15, 0, tzinfo=timezone.utc)
    event = events_module.meeting_to_event(
        {
            'title': '',
            'start_time': start.isoformat(),
            'duration_minutes': 20,
            'participants': [{'email': 'a@example.com'}],
        }
    )

    assert event['summary'] == 'No title'
    assert event['end'] == {'dateTime': (start + timedelta(minutes=20)).isoformat()}
    assert event['attendees'] == [{'email': 'a@example.com'}]
    assert events_module.meeting_to_event({'title': 'x', 'start_time': 'not a time'}) is None


def test_device_calendar_requires_an_explicit_connected_flag(calendar_tools, store):
    events_module = calendar_tools.device_calendar_events
    store.integrations['device_calendar'] = {'connected': 'yes'}
    assert events_module.device_calendar_connected('uid-1') is False
    store.integrations['device_calendar'] = {'connected': True}
    assert events_module.device_calendar_connected('uid-1') is True


@pytest.mark.parametrize('google_connected', [False, True])
def test_plain_calendar_list_finds_soonest_phone_event_beyond_newest_page(calendar_tools, store, google_connected):
    if google_connected:
        _google_connected(calendar_tools, [])
    else:
        _google_disconnected(calendar_tools)
    store.integrations['device_calendar'] = {'connected': True}
    store.meetings = [_meeting(f'Sync {i}', _hour(i + 2)) for i in range(200)]
    store.meetings.append(_meeting('First appointment', _hour(1)))

    result = _run(calendar_tools, end_date=_hour(240).isoformat(), start_date=_hour(0).isoformat(), max_results=1)

    assert 'First appointment' in result
    assert len(store.list_calls) == 1


def test_plain_calendar_pages_past_removed_rows_until_answer_is_complete(calendar_tools, store):
    _google_connected(calendar_tools, [])
    store.integrations['device_calendar'] = {'connected': True}
    store.meetings = [_meeting(f'Gone {i}', _hour(i), removed_at=_hour(0)) for i in range(200)]
    store.meetings.extend(_meeting(f'Live {i}', _hour(i)) for i in range(200, 650))

    result = _run(calendar_tools, start_date=_hour(0).isoformat(), end_date=_hour(700).isoformat(), max_results=1)

    assert 'Live 200' in result
    assert len(store.list_calls) == 2


def test_plain_calendar_stops_when_google_and_phone_fill_the_list(calendar_tools, store):
    _google_connected(calendar_tools, [_google_event('Google', _hour(1))])
    store.integrations['device_calendar'] = {'connected': True}
    store.meetings = [_meeting('Phone', _hour(2))]
    store.meetings.extend(_meeting(f'Gone {i}', _hour(i), removed_at=_hour(0)) for i in range(3, 500))

    result = _run(calendar_tools, start_date=_hour(0).isoformat(), end_date=_hour(500).isoformat(), max_results=2)

    assert 'Google' in result and 'Phone' in result
    assert len(store.list_calls) == 1


def test_plain_calendar_stops_at_page_cap_with_partial_note(calendar_tools, store):
    _google_disconnected(calendar_tools)
    store.integrations['device_calendar'] = {'connected': True}
    store.meetings = [_meeting(f'Gone {i}', _hour(i), removed_at=_hour(0)) for i in range(2100)]

    result = _run(calendar_tools, start_date=_hour(0).isoformat(), end_date=_hour(2200).isoformat())

    assert 'Device calendar search is partial' in result
    assert len(store.list_calls) == 10


@pytest.mark.parametrize('recent', [False, True])
def test_past_calendar_list_reports_unsearched_months(calendar_tools, recent):
    events = [_google_event('Outside scan', _hour(-200 * 24))]
    if recent:
        events.append(_google_event('Recent meeting', _hour(-48)))
    _google_connected(calendar_tools, events)

    result = _run(calendar_tools, start_date=_hour(-365 * 24).isoformat(), end_date=_hour(-24).isoformat())

    if recent:
        assert 'Recent meeting' in result
        assert '1 shown; more may exist' in result
    else:
        assert 'No calendar events found in the scanned portion of the range' in result


@pytest.mark.parametrize('full_page', [False, True])
def test_phone_search_distinguishes_a_full_answer_from_an_exhausted_scan(calendar_tools, store, full_page):
    _google_disconnected(calendar_tools)
    store.integrations['device_calendar'] = {'connected': True}
    store.meetings = [_meeting('Lunch with Riley', _hour(-1))]
    if full_page:
        store.meetings.extend(_meeting(f'Sync {i}', _hour(-2 - i)) for i in range(199))
        store.meetings.append(_meeting('Offsite with Riley', _hour(-300)))

    result = _run(calendar_tools, search_query='Riley', max_results=1)

    assert 'Lunch with Riley' in result
    assert ('1 shown; more may exist' if full_page else '1 found') in result
    assert len(store.list_calls) == 1
