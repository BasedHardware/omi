"""parse_event_times: floating dateTimes carry an IANA timeZone and must be converted to UTC.

Google Calendar sends ``start.dateTime`` without an offset for floating-time or
ICS-imported events, with ``start.timeZone`` next to it. Before the fix the naive
datetime was coerced as if it were already UTC; the first test below fails on main
and passes with the timeZone attached before coercion.
"""

from datetime import datetime, timezone

from utils.conversations.calendar_utils import parse_event_times


def _event(start: dict, end: dict) -> dict:
    return {'start': start, 'end': end}


def test_naive_datetime_with_timezone_is_converted_to_utc():
    # 2026-12-23 is EST (UTC-5): 09:00 in New York is 14:00 UTC
    start, end = parse_event_times(
        _event(
            {'dateTime': '2026-12-23T09:00:00', 'timeZone': 'America/New_York'},
            {'dateTime': '2026-12-23T10:00:00', 'timeZone': 'America/New_York'},
        )
    )
    assert start == datetime(2026, 12, 23, 14, 0, tzinfo=timezone.utc)
    assert end == datetime(2026, 12, 23, 15, 0, tzinfo=timezone.utc)


def test_summer_datetime_with_timezone_uses_daylight_time():
    # 2026-07-01 is EDT (UTC-4): 09:00 in New York is 13:00 UTC
    start, _ = parse_event_times(
        _event(
            {'dateTime': '2026-07-01T09:00:00', 'timeZone': 'America/New_York'},
            {'dateTime': '2026-07-01T10:00:00', 'timeZone': 'America/New_York'},
        )
    )
    assert start == datetime(2026, 7, 1, 13, 0, tzinfo=timezone.utc)


def test_invalid_timezone_falls_back_to_utc():
    start, end = parse_event_times(
        _event(
            {'dateTime': '2026-12-23T09:00:00', 'timeZone': 'Not/AZone'},
            {'dateTime': '2026-12-23T10:00:00'},
        )
    )
    assert start == datetime(2026, 12, 23, 9, 0, tzinfo=timezone.utc)
    assert end == datetime(2026, 12, 23, 10, 0, tzinfo=timezone.utc)


def test_offset_aware_datetime_with_timezone_is_unchanged():
    # The offset wins: the timeZone is ignored when the dateTime already has one
    start, end = parse_event_times(
        _event(
            {'dateTime': '2026-12-23T09:00:00+02:00', 'timeZone': 'Asia/Shanghai'},
            {'dateTime': '2026-12-23T10:00:00+02:00', 'timeZone': 'Asia/Shanghai'},
        )
    )
    assert start == datetime(2026, 12, 23, 7, 0, tzinfo=timezone.utc)
    assert end == datetime(2026, 12, 23, 8, 0, tzinfo=timezone.utc)
