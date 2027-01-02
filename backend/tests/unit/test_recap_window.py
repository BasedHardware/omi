"""Recap inputs: finished conversations of the last few days that no earlier recap covered."""

from datetime import datetime, timedelta, timezone
from types import ModuleType
from unittest.mock import MagicMock

import pytest

from testing.import_isolation import load_module_fresh, stub_modules

# Loaded once here: a fresh recap_window would otherwise load the Firestore SDK a second time.
import utils.action_item_visibility  # noqa: F401

NOW = datetime(2026, 12, 4, 3, 0, tzinfo=timezone.utc)
DAY_START = datetime(2026, 12, 3, 5, 0, tzinfo=timezone.utc)


def _row(cid, hours_ago, status='completed', now=NOW):
    return {'id': cid, 'started_at': now - timedelta(hours=hours_ago), 'status': status}


class Store:
    def __init__(self):
        self.conversations = []
        self.recaps = []
        self.full_reads = []


@pytest.fixture
def store():
    return Store()


@pytest.fixture
def rw(store):
    conversations = ModuleType('database.conversations')

    def index(uid, *, limit, start_date, end_date, date_field, metadata_only):
        return [dict(r) for r in store.conversations if start_date <= r['started_at'] <= end_date]

    def by_id(uid, ids):
        store.full_reads.extend(ids)
        return [dict(r) for r in store.conversations if r['id'] in ids]

    conversations.get_conversations = index
    conversations.get_conversations_by_id = by_id
    summaries = ModuleType('database.daily_summaries')
    summaries.get_daily_summaries = lambda uid, limit, start_date, offset=0: [
        r for r in sorted(store.recaps, key=lambda r: r['date'], reverse=True) if r['date'] >= start_date
    ][offset : offset + limit]
    cards = ModuleType('utils.conversations.recap_cards')
    cards.app_cards, cards.whole_ids = lambda _uid, rows: rows, None
    fakes = {
        'database.conversations': conversations,
        'database.daily_summaries': summaries,
        'utils.conversations.recap_cards': cards,
    }
    with stub_modules(fakes):
        yield load_module_fresh('utils.other.recap_window', 'utils/other/recap_window.py')


def _recap(rw, store, date, now):
    """Generate and store one recap the way the job does."""
    day_start = datetime.fromisoformat(f'{date}T05:00:00+00:00')
    since, rows = rw.uncovered_inputs('u', date, day_start, now)
    ids = [r['id'] for r in rows]
    store.recaps.append(
        {
            'date': date,
            'conversation_refs': [{'id': i} for i in ids],
            'coverage_basis': rw.COVERAGE_BASIS,
            **rw.window_fields(since, now),
        }
    )
    return ids


def test_late_arrival_lands_in_the_next_recap_exactly_once(rw, store):
    store.conversations = [_row('morning', 10)]
    first = _recap(rw, store, '2026-12-03', NOW)
    # Started before recap 1 was generated, synced after it.
    store.conversations.append(_row('late-sync', 8))
    second = _recap(rw, store, '2026-12-04', NOW + timedelta(days=1))
    third = _recap(rw, store, '2026-12-05', NOW + timedelta(days=2))

    assert first == ['morning']
    assert second == ['late-sync']
    assert third == []


def test_nothing_repeats_across_three_recaps(rw, store):
    seen = []
    for day, date in enumerate(['2026-12-03', '2026-12-04', '2026-12-05']):
        now = NOW + timedelta(days=day)
        store.conversations.append(_row(f'c{day}', 4, now=now))
        store.conversations.append(_row(f'busy{day}', 1, status='processing', now=now))
        seen += _recap(rw, store, date, now)
        store.conversations[-1]['status'] = 'completed'

    assert len(seen) == len(set(seen))
    assert seen == ['c0', 'busy0', 'c1', 'busy1', 'c2']


def test_first_recap_after_deploy_does_not_repeat_old_recaps(rw, store):
    # Stored before coverage was recorded: no coverage_basis, and no id for every row it covered.
    store.recaps = [
        {
            'date': '2026-12-02',
            'window_end': (NOW - timedelta(hours=24)).isoformat(),
            'carry_conversation_ids': ['was-busy'],
            'conversation_refs': [{'id': 'listed'}],
        }
    ]
    store.conversations = [
        _row('listed', 30),
        _row('dropped-by-budget', 29),
        _row('was-busy', 28),
        _row('after', 5),
    ]

    assert _recap(rw, store, '2026-12-03', NOW) == ['was-busy', 'after']
    assert _recap(rw, store, '2026-12-04', NOW + timedelta(days=1)) == []


def test_recap_from_before_windows_covers_up_to_its_creation(rw, store):
    store.recaps = [{'date': '2026-12-02', 'created_at': datetime(2026, 12, 3, 2, 33, tzinfo=timezone.utc)}]
    store.conversations = [_row('before', 26), _row('after', 5)]

    assert _recap(rw, store, '2026-12-03', NOW) == ['after']


def test_older_date_created_today_ends_with_its_own_local_date(rw):
    # DAY_START is local midnight of 12-03 (UTC-5); 11-30's local day ends at 12-01 05:00Z.
    previous = {'date': '2026-11-30', 'created_at': NOW - timedelta(hours=1)}
    assert rw.recap_end(previous, DAY_START, '2026-12-03') == datetime(2026, 12, 1, 5, 0, tzinfo=timezone.utc)


def test_stats_range_starts_at_the_previous_recap_or_local_midnight(rw, store):
    assert rw.uncovered_inputs('u', '2026-12-03', DAY_START - timedelta(days=1), NOW)[0] == DAY_START - timedelta(
        days=1
    )
    store.recaps = [{'date': '2026-12-02', 'window_end': (NOW - timedelta(hours=20)).isoformat()}]
    assert rw.uncovered_inputs('u', '2026-12-03', DAY_START, NOW)[0] == NOW - timedelta(hours=20)


def test_reads_stop_at_the_lookback_and_skip_quarantined_rows(rw, store):
    store.conversations = [
        _row('old', 24 * 3 + 1),
        _row('fresh', 1),
        {**_row('quarantined', 2), 'pre_pairing_quarantined': True},
        {**_row('quietly repaired', 2), 'v3_quiet_repair': True},
    ]

    assert _recap(rw, store, '2026-12-03', NOW) == ['fresh']
    store.full_reads.clear()
    assert _recap(rw, store, '2026-12-04', NOW + timedelta(hours=20)) == []
    assert 'fresh' not in store.full_reads, 'a covered row costs no full read'


def test_regenerate_rereads_exactly_the_recorded_inputs(rw, store):
    store.conversations = [_row('a', 5)]
    _recap(rw, store, '2026-12-03', NOW)
    store.conversations.append(_row('late-sync', 6))

    assert [r['id'] for r in rw.recorded_rows('u', store.recaps[0])] == ['a']
    assert rw.stored_fields(store.recaps[0])['coverage_basis'] == rw.COVERAGE_BASIS


def test_regenerate_of_an_old_calendar_day_recap_reads_its_day(rw):
    assert rw.recorded_rows('u', {'date': '2026-12-02', 'conversation_refs': [{'id': 'a'}]}) is None


def test_regenerate_drops_a_recorded_row_that_was_quietly_repaired(rw, store):
    store.conversations = [_row('a', 5), _row('b', 4)]
    _recap(rw, store, '2026-12-03', NOW)
    store.conversations[0]['v3_quiet_repair'] = True

    assert [r['id'] for r in rw.recorded_rows('u', store.recaps[0])] == ['b']


@pytest.mark.parametrize('metadata', [True, False])
@pytest.mark.parametrize('size', [3, 1001])
def test_started_pages(rw, store, caplog, metadata, size):
    store.conversations = [_row(str(i), 1) for i in range(size)]
    read = MagicMock(side_effect=[store.conversations[:1000], store.conversations[1000:]])
    rw.conversations_db.get_conversations = read
    reader = rw.read_started_between if metadata else rw.read_full_started_between
    assert reader('u', DAY_START, NOW) == store.conversations
    assert read.call_count == (2 if size > 1000 else 1)
    first = read.call_args_list[0].kwargs
    assert 'offset' not in first
    assert first.get('metadata_only', False) is metadata
    assert caplog.text.count('recap_window_page_full') == int(size > 1000)
    if size > 1000:
        assert read.call_args.kwargs == {**first, 'offset': 1000}


def test_full_filtered_page_does_not_hide_next_page(rw, store):
    discarded = [dict(_row(str(i), 1), discarded=True) for i in range(1000)]
    store.conversations = [_row('last', 1)]
    rw.conversations_db.get_conversations = MagicMock(side_effect=[discarded, store.conversations])
    assert (
        rw.read_started_between('u', DAY_START, NOW, keep=lambda row: not row.get('discarded')) == store.conversations
    )


def test_repeating_full_page_stops_without_duplicates(rw, caplog):
    page = [_row(str(i), 1) for i in range(1000)]
    read = MagicMock(side_effect=[page, page])
    rw.conversations_db.get_conversations = read
    assert rw.read_full_started_between('u', DAY_START, NOW) == page
    assert read.call_count == 2
    assert 'recap_window_page_repeated' in caplog.text


def test_full_read_continues_past_short_page_when_cursor_page_has_more(rw, caplog):
    first_page = [_row('c1', 3), _row('c2', 2)]
    second_page = [_row('c3', 1)]
    seen_offsets = []

    def paged(uid, *, limit=1000, offset=0, start_date=None, end_date=None, date_field='started_at', cursor_page=None):
        seen_offsets.append(offset)
        if offset == 0:
            cursor_page.update(storage_rows=66, has_more=True)
            return first_page
        cursor_page.update(storage_rows=1, has_more=False)
        return second_page

    rw.conversations_db.get_conversations = paged
    assert rw.read_full_started_between('u', DAY_START, NOW) == first_page + second_page
    assert seen_offsets == [0, 66]
    assert caplog.text.count('recap_window_page_full') == 1


def test_lookback_includes_coverage_on_second_page(rw, store):
    store.conversations = [_row('already-covered', 3)]
    store.recaps = [{'date': '2026-12-02', 'coverage_basis': rw.COVERAGE_BASIS} for _ in range(10)]
    store.recaps.append(
        {'date': '2026-12-01', 'coverage_basis': rw.COVERAGE_BASIS, 'conversation_refs': [{'id': 'already-covered'}]}
    )
    assert rw.uncovered_inputs('u', '2026-12-03', DAY_START, NOW)[1] == []
