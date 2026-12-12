"""The shared guarded scan: one bad row, or a page of rows that stay, never stops the rows behind it."""

import logging

import pytest

from database import guarded_scan
from database.guarded_scan import GuardedScan, Outcome


class Rows:
    """Due rows ordered by (due, id); ``fetch`` reads a page after a cursor, like the Firestore helpers."""

    def __init__(self, rows):
        self.rows = sorted(rows)
        self.fetches = []

    def fetch(self, after, limit):
        self.fetches.append(after)
        due = [row for row in self.rows if after is None or row > tuple(after)]
        return due[:limit]

    def remove(self, row):
        self.rows.remove(row)


def key(row):
    return row


def test_a_raising_row_is_counted_and_the_rows_behind_it_progress(caplog):
    rows = Rows([(0, 'poison'), (1, 'a'), (2, 'b')])

    def handle(row):
        if row[1] == 'poison':
            raise KeyError('uri')
        rows.remove(row)
        return True

    with caplog.at_level(logging.INFO, logger=guarded_scan.__name__):
        result = GuardedScan('test_raising', page_size=10, max_pages=3).run(rows.fetch, handle, key)
    assert (result.progressed, result.error, result.stayed) == (2, 1, 0)
    assert result.errors == {'KeyError': 1}
    assert rows.rows == [(0, 'poison')]
    text = caplog.text
    assert 'event=scan_loop_row loop=test_raising outcome=error exception_type=KeyError' in text
    assert 'event=scan_loop_pass loop=test_raising mode=guarded read=3 scanned=3 progressed=2' in text
    assert 'poison' not in text and "'uri'" not in text


def test_a_full_page_of_staying_rows_does_not_block_the_page_behind_it():
    stayers = [(n, f'stay-{n:03}') for n in range(100)]
    rows = Rows([(-1, 'poison'), *stayers, (500, 'work')])
    done = []

    def handle(row):
        if row[1] == 'poison':
            raise RuntimeError('active owner capacity exceeded')
        if row[1] == 'work':
            done.append(row)
            rows.remove(row)
            return Outcome.PROGRESSED
        return Outcome.STAYED

    result = GuardedScan('test_stayers', page_size=100, max_pages=3).run(rows.fetch, handle, key)
    assert done == [(500, 'work')]
    assert (result.pages, result.stayed, result.error, result.progressed, result.complete) == (2, 100, 1, 1, True)


def test_rows_past_the_page_bound_are_reached_on_a_later_pass_and_the_cursor_wraps():
    rows = Rows([*[(n, f'stay-{n:03}') for n in range(25)], (100, 'work')])
    scan = GuardedScan('test_rotation', page_size=10, max_pages=2)

    def handle(row):
        if row[1] == 'work':
            rows.remove(row)
            return True
        return False

    first = scan.run(rows.fetch, handle, key)
    assert (first.progressed, first.complete) == (0, False)
    assert scan.cursor == (19, 'stay-019')
    second = scan.run(rows.fetch, handle, key)
    assert (second.progressed, second.complete) == (1, True)
    assert scan.cursor is None  # The short page reached the end: next pass starts at the head.
    third = scan.run(rows.fetch, handle, key)
    assert rows.fetches[-2] is None and third.read == 20


def test_a_pass_whose_rows_progress_reads_one_page():
    rows = Rows([(n, f'row-{n:03}') for n in range(250)])

    def handle(row):
        rows.remove(row)
        return True

    result = GuardedScan('test_budget', page_size=100, max_pages=3).run(rows.fetch, handle, key)
    assert (result.pages, result.progressed, result.complete) == (1, 100, False)


def test_held_rows_are_offered_first_on_the_next_pass():
    rows = Rows([(0, 'done'), (1, 'held'), (2, 'other')])
    scan = GuardedScan('test_held', page_size=10, max_pages=2)

    def handle(row):
        if row[1] == 'held':
            return Outcome.HELD
        rows.remove(row)
        return Outcome.PROGRESSED

    scan.run(rows.fetch, handle, key)
    assert scan.cursor == (0, 'done')
    scan.run(rows.fetch, handle, key)
    assert rows.fetches[-1] == (0, 'done') and rows.rows == [(1, 'held')]


def test_a_held_row_on_the_last_page_is_where_the_next_pass_starts():
    rows = Rows([*[(n, f'stay-{n:02}') for n in range(15)], (15, 'held'), *[(n, f'tail-{n}') for n in range(16, 20)]])
    scan = GuardedScan('test_held_last_page', page_size=10, max_pages=2)
    scan.run(rows.fetch, lambda row: Outcome.HELD if row[1] == 'held' else Outcome.STAYED, key)
    assert scan.cursor == (14, 'stay-14')  # Read every page, but the held row is past where the pass started.


def test_held_rows_that_fill_every_page_from_the_start_are_moved_past():
    rows = Rows([(n, f'held-{n:02}') for n in range(25)])
    scan = GuardedScan('test_held_full', page_size=10, max_pages=2)
    scan.run(rows.fetch, lambda row: Outcome.HELD, key)
    assert scan.cursor == (19, 'held-19')
    scan.run(rows.fetch, lambda row: Outcome.HELD, key)
    assert rows.fetches[-1] == (19, 'held-19') and scan.cursor is None  # Held from its start to the end: wrap.


def test_a_stop_ends_the_pass_before_the_next_row_and_resumes_there():
    rows = Rows([(n, f'row-{n}') for n in range(5)])
    handled = []
    scan = GuardedScan('test_stop', page_size=10, max_pages=2)
    scan.run(rows.fetch, lambda row: handled.append(row) or False, key, stop=lambda: len(handled) >= 2)
    assert handled == [(0, 'row-0'), (1, 'row-1')] and scan.cursor == (1, 'row-1')


def test_propagated_and_base_exceptions_end_the_pass():
    class Budget(BaseException):
        pass

    rows = Rows([(0, 'a'), (1, 'b')])

    def handle(row):
        raise Budget()

    with pytest.raises(Budget):
        GuardedScan('test_budget_exhausted', page_size=10, max_pages=2).run(rows.fetch, handle, key)
    with pytest.raises(OSError):
        GuardedScan('test_catch', page_size=10, max_pages=2).run(
            rows.fetch, lambda row: (_ for _ in ()).throw(OSError('io')), key, catch=(ValueError,)
        )


def test_the_kill_switch_returns_a_loop_to_one_page_from_the_head(monkeypatch):
    rows = Rows([(n, f'stay-{n:03}') for n in range(30)])
    scan = GuardedScan('test_legacy', page_size=10, max_pages=3)
    scan.run(rows.fetch, lambda row: False, key)
    assert scan.cursor == (29, 'stay-029')
    monkeypatch.setenv(guarded_scan.LEGACY_ENV, 'other_loop, test_legacy')
    result = scan.run(rows.fetch, lambda row: False, key)
    assert (result.mode, result.pages, result.read) == ('legacy', 1, 10)
    assert rows.fetches[-1] is None and scan.cursor is None
    monkeypatch.setenv(guarded_scan.LEGACY_ENV, 'all')
    assert guarded_scan.legacy('anything')
    monkeypatch.delenv(guarded_scan.LEGACY_ENV)
    assert not guarded_scan.legacy('test_legacy')


def test_pacing_skips_a_pass_without_reading():
    now = [100.0]
    rows = Rows([(0, 'a')])
    scan = GuardedScan('test_paced', page_size=10, max_pages=1, min_interval_seconds=60)
    assert scan.run(rows.fetch, lambda row: False, key, clock=lambda: now[0]).read == 1
    now[0] = 130.0
    assert scan.run(rows.fetch, lambda row: False, key, clock=lambda: now[0]).mode == 'paced'
    now[0] = 161.0
    assert scan.run(rows.fetch, lambda row: False, key, clock=lambda: now[0]).read == 1
    assert len(rows.fetches) == 2


def test_progress_metrics_and_timestamps():
    rows = Rows([(0, 'poison'), (1, 'stay'), (2, 'go')])

    def handle(row):
        if row[1] == 'poison':
            raise ValueError()
        return row[1] == 'go'

    GuardedScan('test_metrics', page_size=10, max_pages=1).run(rows.fetch, handle, key)
    for outcome in ('progressed', 'stayed', 'error'):
        assert guarded_scan.ROWS.labels(loop='test_metrics', outcome=outcome)._value.get() == 1
    assert guarded_scan.LAST_PASS.labels(loop='test_metrics')._value.get() > 0
    assert guarded_scan.LAST_PROGRESS.labels(loop='test_metrics')._value.get() > 0
    idle = GuardedScan('test_metrics_idle', page_size=10, max_pages=1)
    created = guarded_scan.LAST_PROGRESS.labels(loop='test_metrics_idle')._value.get()
    assert created > 0  # Panel F4: exported from construction, so the no-progress rule can join on it.
    idle.run(Rows([(0, 'stay')]).fetch, lambda r: False, key)
    assert guarded_scan.LAST_PROGRESS.labels(loop='test_metrics_idle')._value.get() == created


def test_run_rows_guards_a_hint_list():
    handled = []

    def handle(row):
        if row == 'bad':
            raise KeyError()
        handled.append(row)
        return True

    result = GuardedScan('test_rows', page_size=1, max_pages=1).run_rows(['bad', 'good'], handle)
    assert handled == ['good'] and (result.error, result.progressed, result.mode) == (1, 1, 'rows')


def test_a_pass_that_leaves_due_rows_unread_counts_as_saturated():
    def saturated(loop):
        return guarded_scan.SATURATED.labels(loop=loop)._value.get()

    full = GuardedScan('test_saturated', page_size=10, max_pages=2)
    assert saturated('test_saturated') == 0  # Exported at zero before the first pass.
    full.run(Rows([(n, f'stay-{n:03}') for n in range(30)]).fetch, lambda row: False, key)
    assert saturated('test_saturated') == 1
    short = GuardedScan('test_unsaturated', page_size=10, max_pages=2)
    short.run(Rows([(n, f'stay-{n:03}') for n in range(15)]).fetch, lambda row: False, key)
    short.run_rows(['a'], lambda row: False)
    assert saturated('test_unsaturated') == 0


def test_a_capped_fetch_that_returns_a_full_page_keeps_paging():
    """Panel F1: the protected retry share fetches 75 ordinary rows; 75 staying rows are not the end."""
    rows = Rows([*[(n, f'stay-{n:03d}') for n in range(75)], (100, 'work')])
    done = []

    def handle(row):
        if row[1] == 'work':
            done.append(row)
            return True
        return False

    scan = GuardedScan('test_capped_fetch', page_size=100, max_pages=2)
    result = scan.run(lambda after, limit: rows.fetch(after, limit), handle, key, page_size=75)
    assert done == [(100, 'work')] and result.pages == 2 and rows.fetches == [None, (74, 'stay-074')]


def test_reset_all_cursors_starts_every_scan_at_the_head():
    rows = Rows([(n, f'stay-{n}') for n in range(4)])
    scan = GuardedScan('test_reset_all', page_size=2, max_pages=1)
    scan.run(rows.fetch, lambda row: False, key)
    assert scan.cursor is not None
    guarded_scan.reset_all_cursors()
    assert scan.cursor is None


def test_a_pass_can_override_the_page_count_and_progress_budget():
    """A caller that reads its bounds at pass time (the overflow pump's module knobs) gets exactly them."""
    rows = Rows([(n, f'go-{n}') for n in range(5)])
    scan = GuardedScan('test_pass_bounds', page_size=100, max_pages=4, progress_budget=400)
    result = scan.run(rows.fetch, lambda row: True, key, page_size=2, max_pages=1, progress_budget=2)
    assert (result.pages, result.read, result.progressed, result.complete) == (1, 2, 2, False)
    assert scan.cursor == (1, 'go-1')
    second = scan.run(rows.fetch, lambda row: True, key, page_size=2, max_pages=1, progress_budget=2)
    assert (second.read, rows.fetches[-1]) == (2, (1, 'go-1'))
