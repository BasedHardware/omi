from datetime import datetime, timezone

import pytest

from utils.conversations.calendar_utils import parse_event_times


@pytest.mark.parametrize('extra', [{}, {'dateTime': None}])
def test_all_day_uses_exclusive_date_end_even_with_a_null_time(extra):
    event = {
        'start': {'date': '2026-03-08', **extra},
        'end': {'date': '2026-03-10', **extra},
    }
    assert parse_event_times(event) == (
        datetime(2026, 3, 8, tzinfo=timezone.utc),
        datetime(2026, 3, 9, 23, 59, 59, tzinfo=timezone.utc),
    )


def test_floating_meeting_crosses_daylight_saving_boundary():
    event = {
        'start': {'dateTime': '2026-03-08T01:30:00', 'timeZone': 'America/New_York'},
        'end': {'dateTime': '2026-03-08T03:30:00', 'timeZone': 'America/New_York'},
    }
    assert parse_event_times(event) == (
        datetime(2026, 3, 8, 6, 30, tzinfo=timezone.utc),
        datetime(2026, 3, 8, 7, 30, tzinfo=timezone.utc),
    )


def test_explicit_offsets_take_precedence_over_time_zone():
    event = {
        'start': {'dateTime': '2026-10-25T02:30:00+02:00', 'timeZone': 'Asia/Tokyo'},
        'end': {'dateTime': '2026-10-25T01:30:00Z', 'timeZone': 'Asia/Tokyo'},
    }
    assert parse_event_times(event) == (
        datetime(2026, 10, 25, 0, 30, tzinfo=timezone.utc),
        datetime(2026, 10, 25, 1, 30, tzinfo=timezone.utc),
    )


@pytest.mark.parametrize('zone', ['Unknown/City', 'America', 'x' * 300], ids=['unknown', 'directory', 'too-long'])
def test_absent_or_invalid_zone_keeps_existing_utc_interpretation(zone):
    event = {
        'start': {'dateTime': '2026-07-01T09:00:00'},
        'end': {'dateTime': '2026-07-01T10:00:00', 'timeZone': zone},
    }
    assert parse_event_times(event) == (
        datetime(2026, 7, 1, 9, tzinfo=timezone.utc),
        datetime(2026, 7, 1, 10, tzinfo=timezone.utc),
    )
