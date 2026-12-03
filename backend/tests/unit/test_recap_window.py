"""Recap window: since the previous recap, with late syncs and unfinished rows carried."""

from datetime import datetime, timedelta, timezone
from types import ModuleType
from unittest.mock import MagicMock

import pytest

from testing.import_isolation import load_module_fresh, stub_modules

NOW = datetime(2026, 12, 4, 3, 0, tzinfo=timezone.utc)
DAY_START = datetime(2026, 12, 3, 5, 0, tzinfo=timezone.utc)


@pytest.fixture
def rw():
    conversations = ModuleType('database.conversations')
    conversations.get_conversations = MagicMock(return_value=[])
    conversations.get_conversations_by_id = MagicMock(return_value=[])
    summaries = ModuleType('database.daily_summaries')
    summaries.get_daily_summaries = MagicMock(return_value=[])
    with stub_modules({'database.conversations': conversations, 'database.daily_summaries': summaries}):
        yield load_module_fresh('utils.other.recap_window', 'utils/other/recap_window.py')


def test_window_starts_where_the_previous_recap_ended(rw):
    previous = {'window_end': '2026-12-03T03:00:00+00:00', 'carry_conversation_ids': ['c9']}
    start, end, carry = rw.resolve_window(previous, DAY_START, NOW)
    assert (start, end, carry) == (datetime(2026, 12, 3, 3, 0, tzinfo=timezone.utc), NOW, ['c9'])


def test_legacy_recap_ends_at_its_creation(rw):
    previous = {'date': '2026-12-02', 'created_at': datetime(2026, 12, 3, 2, 33, tzinfo=timezone.utc)}
    start, _end, carry = rw.resolve_window(previous, DAY_START, NOW)
    assert start == datetime(2026, 12, 3, 2, 33, tzinfo=timezone.utc)
    assert carry == []


def test_older_date_created_today_ends_with_its_own_date(rw):
    previous = {'date': '2026-11-30', 'created_at': NOW - timedelta(hours=1)}
    assert rw.recap_end(previous) == datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


def test_first_recap_starts_at_local_midnight(rw):
    assert rw.resolve_window(None, DAY_START, NOW)[0] == DAY_START


def test_window_is_capped_at_seven_days(rw):
    previous = {'window_end': '2026-11-01T00:00:00+00:00'}
    assert rw.resolve_window(previous, DAY_START, NOW)[0] == NOW - timedelta(days=7)


def test_previous_recap_skips_unfinished_stubs(rw):
    rw.daily_summaries_db.get_daily_summaries.return_value = [
        {'date': '2026-12-03', 'status': 'pending'},
        {'date': '2026-12-02', 'status': 'generated'},
    ]
    assert rw.previous_recap('u', '2026-12-04')['date'] == '2026-12-02'
    assert rw.daily_summaries_db.get_daily_summaries.call_args.kwargs['end_date'] == '2026-12-03'


def test_reads_page_past_100_and_adds_carried_rows(rw):
    def started(i):
        return {'id': f's{i}', 'status': 'completed', 'started_at': DAY_START + timedelta(minutes=i)}

    started_rows = [started(i) for i in range(150)]
    unfinished = {'id': 'busy', 'status': 'processing', 'started_at': DAY_START + timedelta(hours=1)}

    def get_conversations(uid, *, limit, offset, start_date, end_date, date_field):
        assert date_field == 'started_at'
        rows = started_rows + [unfinished]
        return rows[offset : offset + limit]

    rw.conversations_db.get_conversations.side_effect = get_conversations
    rw.conversations_db.get_conversations_by_id.return_value = [{'id': 'carried', 'status': 'completed'}]

    rows, unfinished_ids = rw.read_window_conversations('u', DAY_START, NOW, ['carried', 's3'])
    ids = [r['id'] for r in rows]

    assert len(ids) == len(set(ids)) == 152
    assert 'carried' in ids and 'busy' in ids
    rw.conversations_db.get_conversations_by_id.assert_called_once_with('u', ['carried'])
    assert unfinished_ids == ['busy']


def test_kill_switch(rw, monkeypatch):
    assert rw.since_last_enabled()
    monkeypatch.setenv('RECAP_WINDOW_MODE', 'calendar_day')
    assert not rw.since_last_enabled()


def test_regenerate_keeps_the_stored_window(rw):
    summary = {
        'window_start': '2026-12-02T03:00:00+00:00',
        'window_end': '2026-12-03T03:00:00+00:00',
        'carry_conversation_ids': ['busy'],
        'covers_until': '2026-12-03T03:00:00+00:00',
        'headline': 'not a window key',
    }
    assert rw.stored_window({'date': '2026-12-02'}) is None
    assert set(rw.stored_window(summary)) == {'window_start', 'window_end', 'carry_conversation_ids', 'covers_until'}
    rw.conversations_db.get_conversations_by_id.return_value = [{'id': 'busy', 'status': 'completed'}]
    start, end, rows = rw.regenerate_inputs('u', summary)
    assert (start.isoformat(), end.isoformat()) == (summary['window_start'], summary['window_end'])
    assert [r['id'] for r in rows] == ['busy']
