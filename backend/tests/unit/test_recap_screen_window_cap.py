"""Screen minutes are capped by the recap window, not by one day."""

from datetime import datetime, timedelta, timezone

from utils.daily_summary_read_contract import screen_observation_by_hour, union_interval_minutes

T0 = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)


def test_multi_day_window_counts_past_24_hours():
    intervals = [(T0, T0 + timedelta(hours=30))]
    assert union_interval_minutes(intervals, T0, T0 + timedelta(days=2)) == 30 * 60


def test_one_day_window_still_caps_at_the_window():
    intervals = [(T0 - timedelta(hours=2), T0 + timedelta(hours=26))]
    assert union_interval_minutes(intervals, T0, T0 + timedelta(days=1)) == 1440


def test_hour_buckets_sum_to_the_total():
    rows = [{'timestamp': (T0 + timedelta(minutes=m)).isoformat(), 'clientDeviceId': 'mac'} for m in range(0, 150, 4)]
    end = T0 + timedelta(hours=3)
    buckets = screen_observation_by_hour(rows, T0, end)
    assert [b['minutes'] for b in buckets] == [60, 60, 28]
