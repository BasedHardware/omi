"""Home pagination across long runs of hidden rows (v3 smell audit F1/F2, 2026-11-18).

Synthetic data only. A v3 owner's indexed Home query (``discarded == False``)
still matches ``home_hidden`` windows and recordings; readers hide them. The
page fill must count only hidden rows against its cap, and report the storage
advance so released apps (which add ``X-Omi-Conversation-Page-Size`` to their
offset and stop below the page size) page past a hidden run.
"""

from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from functools import partial
from hashlib import sha256
import json
import logging
import re
from threading import Event
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Request, Response
from google.api_core.exceptions import Aborted, DeadlineExceeded, InternalServerError, ServiceUnavailable, Unknown

from database import conversations as db
from database import home_visibility_index
from tests.unit.test_fsr_wq4_cursor import CountingQuery, budget, rows
from utils import conversation_page_cursor
from utils.conversations import list_telemetry
from utils.home_feed import list_transcript
from utils.other import list_budget
from utils.other.list_budget import ListReadBudget

PAGE = 50  # app/lib/providers/conversation_provider.dart _conversationPageSize


@pytest.fixture(autouse=True)
def cursor_lever_off(monkeypatch):
    monkeypatch.delenv('FIRESTORE_READ_LEVERS', raising=False)


def owner(before=30, hidden=150, after=100, *, reason='home_hidden'):
    """Newest first: ``before`` visible, a run of ``hidden`` hidden, ``after`` visible."""
    data = rows(before + hidden + after)
    for row in data:
        row['status'] = 'completed'
    for row in data[before : before + hidden]:
        if reason == 'recording':
            row['recording'] = True
        else:
            row['home_hidden'] = True
    visible = [row['id'] for row in data if not (row.get('home_hidden') or row.get('recording'))]
    return data, visible


def page(monkeypatch, data, **kwargs):
    query = CountingQuery(data)
    monkeypatch.setattr(db, 'db', query)
    info = {}
    # The Home route always reads under a request budget; that is what earns the larger cap.
    kwargs.setdefault('budget', budget())
    result = db.get_conversations_without_photos('u', limit=PAGE, hide_home=True, cursor_page=info, **kwargs)
    return [row['id'] for row in result], info, query.counts


def released_app_walk(monkeypatch, data, *, read_header=True):
    """Mirror conversation_provider.dart: offset += storage count; hasMore = storage count >= 50."""
    seen, offset, reads = [], 0, []
    for _ in range(50):
        ids, info, counts = page(monkeypatch, data, offset=offset)
        reads.append(counts['reads'] - offset)
        seen.extend(i for i in ids if i not in seen)
        storage = info['storage_rows'] if read_header else len(ids)
        offset += storage
        if storage < PAGE:
            return seen, reads
    raise AssertionError('pagination did not terminate')


@pytest.mark.parametrize('reason', ['home_hidden', 'recording'])
def test_150_hidden_rows_then_visible_rows_are_all_reachable(monkeypatch, reason):
    data, visible = owner(reason=reason)
    seen, reads = released_app_walk(monkeypatch, data)
    assert seen == visible
    # Every page stays bounded: a page plus the hidden-row cap.
    assert max(reads) <= PAGE + db._HIDDEN_ROW_PAGE_SKIP_CAP


def test_page_after_the_run_is_full_and_advances_past_it(monkeypatch):
    data, visible = owner()
    ids, info, _ = page(monkeypatch, data, offset=0)
    assert ids == visible[:PAGE]
    # 30 visible + 150 hidden + 20 visible rows consumed, not the 64-read cap.
    assert info == {'storage_rows': 200, 'has_more': True, 'hidden_rows': 150}
    ids, info, _ = page(monkeypatch, data, offset=200)
    assert ids == visible[PAGE : 2 * PAGE]
    # No re-served rows: the advance is in storage rows, which the offset counts.
    assert info['storage_rows'] == PAGE


def test_apps_that_ignore_the_header_still_reach_every_row(monkeypatch):
    """The day page counts returned rows; it re-reads some rows but never dead-ends on this run."""
    data, visible = owner()
    seen, _ = released_app_walk(monkeypatch, data, read_header=False)
    assert seen == visible


def test_run_longer_than_the_cap_returns_a_short_page_that_still_pages_on(monkeypatch):
    monkeypatch.setattr(db, '_HIDDEN_ROW_PAGE_SKIP_CAP', 64)
    data, visible = owner(before=10, hidden=150, after=100)
    ids, info, counts = page(monkeypatch, data, offset=0)
    assert ids == visible[:10]
    assert info == {'storage_rows': 10 + 64, 'has_more': True, 'hidden_rows': 64}
    assert counts['reads'] == 10 + 64
    seen, _ = released_app_walk(monkeypatch, data)
    assert seen == visible


def test_unbudgeted_readers_keep_the_old_allowance(monkeypatch):
    """Full-document internal callers have no request budget; their worst case must not grow."""
    data, visible = owner(before=10, hidden=150, after=100)
    ids, info, counts = page(monkeypatch, data, offset=0, budget=None)
    assert ids == visible[:10]
    assert counts['reads'] == 10 + db._UNBUDGETED_HIDDEN_ROW_SKIP_CAP
    assert info['has_more'] is True


def test_end_of_collection_reports_no_more(monkeypatch):
    data, visible = owner(before=5, hidden=20, after=5)
    ids, info, _ = page(monkeypatch, data, offset=0)
    assert ids == visible
    assert info == {'storage_rows': 30, 'has_more': False, 'hidden_rows': 20}


def test_budget_cut_keeps_prefix_and_says_more(monkeypatch):
    data, visible = owner()
    ids, info, _ = page(monkeypatch, data, offset=0, budget=budget(60))
    assert ids == visible[:30]
    assert info['has_more'] is True


def test_budget_spent_before_the_first_row_does_not_say_more(monkeypatch):
    data, _ = owner()
    ids, info, _ = page(monkeypatch, data, offset=0, budget=budget(0))
    assert ids == []
    # A client honoring has-more would repeat the identical request forever.
    assert info == {'storage_rows': 0, 'has_more': False, 'hidden_rows': 0}


def test_discarded_scan_spent_before_a_row_does_not_say_more(monkeypatch):
    data, _ = owner()
    ids, info, _ = page(monkeypatch, data, offset=0, budget=budget(0), include_discarded=True)
    assert ids == []
    assert info['storage_rows'] == 0 and info['has_more'] is False


def test_offset_charge_that_exhausts_the_budget_ends_the_walk(monkeypatch):
    data, _ = owner()
    ids, info, counts = page(monkeypatch, data, offset=100, budget=budget(60))
    assert ids == []
    assert counts['reads'] == 0
    # No storage row was read, so there is no position to resume from.
    assert info == {'storage_rows': 0, 'has_more': False, 'hidden_rows': 0}


def test_cursor_walk_crosses_the_run(monkeypatch):
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"conversation_list_cursor":100}')
    data, visible = owner()
    seen, cursor = [], None
    for _ in range(20):
        ids, info, _ = page(monkeypatch, data, offset=0, cursor=cursor)
        seen.extend(ids)
        if not info['has_more']:
            break
        cursor = info['next_cursor']
    assert seen == visible


# -- route: headers, day view, body shape ------------------------------------


@pytest.fixture
def routes(monkeypatch):
    from routers import conversations as routes

    monkeypatch.setattr(routes, '_heal_locked_conversations_if_eligible', lambda *a: None)
    monkeypatch.setattr(routes, 'redact_conversations_for_list', lambda *a: None)
    return routes


def call_route(routes, **kwargs):
    response = Response()
    params = dict(
        request=None,
        response=response,
        uid='u',
        limit=PAGE,
        offset=0,
        statuses='processing,completed',
        include_discarded=False,
        sources=None,
        start_date=None,
        end_date=None,
        folder_id=None,
        starred=None,
        cursor=None,
    )
    params.update(kwargs)
    result = routes.get_conversations(**params)
    if isinstance(result, Response):
        return json.loads(result.body), result
    return result, response


@pytest.fixture
def timed_list(monkeypatch, routes, caplog):
    monkeypatch.setenv('OMI_LIST_PAGE_WALL_BUDGET_ENABLED', 'off')
    monkeypatch.setenv('ENCRYPTION_SECRET', 'synthetic-telemetry-secret-for-tests')
    caplog.set_level('INFO', logger=routes.logger.name)
    caplog.set_level('INFO', logger=list_telemetry.logger.name)

    def run(seconds=11, **kwargs):
        caplog.clear()
        clock = iter((0, seconds, seconds))
        monkeypatch.setattr(routes, 'time', SimpleNamespace(monotonic=lambda: next(clock)))
        monkeypatch.setattr(db, 'db', CountingQuery([]))
        body, _ = call_route(routes, **kwargs)
        assert body == []
        (meter,) = [line for line in caplog.messages if line.startswith('conversation_list_read ')]
        assert f' total_ms={int(seconds * 1000)} compact_rows=0' in meter
        return [line for line in caplog.messages if line.startswith('event=slow_home_first_page ')]

    return run


def test_slow_home_empty_cursor_matches_first_page(timed_list):
    assert len(timed_list(cursor='')) == 1


def test_slow_home_meter_failure_preserves_page(monkeypatch, routes, caplog, timed_list):
    def failure(*args):
        raise RuntimeError('synthetic-internal-detail')

    monkeypatch.setattr(list_telemetry, 'hmac', SimpleNamespace(digest=failure))
    clock = iter((0, 11, 11))
    monkeypatch.setattr(routes, 'time', SimpleNamespace(monotonic=lambda: next(clock)))
    data, visible = owner()
    monkeypatch.setattr(db, 'db', CountingQuery(data))
    body, response = call_route(routes)
    assert [row['id'] for row in body] == visible[:PAGE]
    assert response.headers['X-Omi-Conversation-Page-Size'] == '200'
    assert response.headers['X-Omi-Has-More'] == 'true'
    assert 'synthetic-internal-detail' not in caplog.text
    assert 'event=slow_home_first_page' not in caplog.text


def test_slow_home_phase_totals_on_multiple_batches(monkeypatch, caplog, timed_list):
    ticks = iter(range(0, 100_000_000_000, 1_000_000))
    monkeypatch.setattr(db, 'perf_counter_ns', lambda: next(ticks))
    data, visible = owner(before=1, hidden=310)
    meter = budget()
    result, _, _ = page(monkeypatch, data, budget=meter)
    assert result == visible[:PAGE]
    assert meter.list_scan_ns >= 3_000_000
    assert 0 < meter.list_markers_ns <= meter.list_scan_ns
    list_telemetry.record_slow_home_owner(
        'synthetic', home=True, paging='first', total_ms=11000, budget=meter, hidden=310
    )
    assert (
        f'hidden=310 scan_ms={meter.list_scan_ns // 1_000_000} marker_ms={meter.list_markers_ns // 1_000_000}'
        in caplog.text
    )


def test_slow_home_counts_lean_stream_wait_before_hydration(monkeypatch):
    tick = 0
    original = db.budgeted_stream_iter
    meter = budget()

    def stream(*args, **kwargs):
        nonlocal tick
        for doc in original(*args, **kwargs):
            tick += 1_000_000
            yield doc

    monkeypatch.setattr(db, 'perf_counter_ns', lambda: tick)
    monkeypatch.setattr(db, 'budgeted_stream_iter', stream)
    data, visible = owner()
    result, _, counts = page(monkeypatch, data, budget=meter)
    assert result == visible[:PAGE]
    assert counts['lean'] == 150
    assert meter.list_scan_ns == 200_000_000
    assert meter.list_markers_ns == 0


def test_slow_home_counts_wait_before_scan_budget_exhaustion(monkeypatch):
    meter = budget()
    tick = 0

    def expired():
        nonlocal tick
        tick += 11_000_000_000
        raise db.ListReadBudgetExhausted('documents')

    monkeypatch.setattr(db, 'perf_counter_ns', lambda: tick)
    with pytest.raises(db.ListReadBudgetExhausted):
        list(db._checked_list_rows(iter(expired, None), 'u', bool, False, meter, 50))
    assert meter.list_scan_ns == 11_000_000_000
    assert meter.list_markers_ns == 0


@pytest.mark.parametrize('lean', [False, True])
def test_slow_home_snapshot_includes_stalled_scan(monkeypatch, routes, caplog, lean):
    entered, release = Event(), Event()
    worker = []
    meter = budget()
    tick = 0
    stream = db.budgeted_stream_iter
    wait = routes.wait

    def stalled(query, *args, **kwargs):
        nonlocal tick
        if bool(query.fields) == lean:
            entered.set()
            assert release.wait(5)
            raise db.ListReadBudgetExhausted('deadline')
        yield from stream(query, *args, **kwargs)
        tick = 2_000_000_000

    def timeout(futures, **kwargs):
        nonlocal tick
        if worker:
            return wait(futures, **kwargs)
        worker.extend(futures)
        assert entered.wait(3)
        tick = 24_000_000_000
        return set(), set(futures)

    monkeypatch.setenv('OMI_LIST_PAGE_WALL_BUDGET_ENABLED', 'true')
    monkeypatch.setattr(routes, 'time', SimpleNamespace(monotonic=lambda: tick / 1e9))
    monkeypatch.setattr(routes, 'wait', timeout)
    monkeypatch.setattr(routes, 'list_read_budget_for_request', lambda *a, **kw: meter)
    monkeypatch.setattr(db, 'db', CountingQuery(owner(before=0, hidden=100)[0]))
    monkeypatch.setattr(db, 'perf_counter_ns', lambda: tick)
    monkeypatch.setattr(list_budget, 'time', SimpleNamespace(perf_counter_ns=lambda: tick))
    monkeypatch.setattr(db, 'budgeted_stream_iter', stalled)
    caplog.set_level('INFO', logger=list_telemetry.logger.name)
    try:
        body, response = call_route(routes)
        assert body == [] and response.headers['X-Omi-List-Truncated'] == 'true'
        assert not worker[0].done()
        assert 'scan_ms=24000 marker_ms=0 total_ms=24000' in caplog.text
        assert meter.list_scan_ns == tick
        tick = 25_000_000_000
        assert meter.list_scan_ns == tick
    finally:
        release.set()
        if worker:
            worker[0].result(timeout=3)
    tick = 26_000_000_000
    assert meter.list_scan_ns == 25_000_000_000


def test_slow_home_daily_alias(monkeypatch, caplog, timed_list):
    from utils.observability import home_reads

    monkeypatch.setattr(home_reads, 'perf_counter_ns', lambda: 1)
    monkeypatch.setattr(db, 'perf_counter_ns', lambda: 1)
    now = datetime(2026, 12, 23, 23, 59, 59, tzinfo=timezone.utc)
    monkeypatch.setattr(list_telemetry, 'datetime', SimpleNamespace(now=lambda tz: now.astimezone(tz)))
    uid = 'synthetic-owner@example.invalid'
    (first,) = timed_list(uid=uid)
    assert re.fullmatch(
        r'event=slow_home_first_page utc_day=2026-12-23 owner_alias=[0-9a-f]{32} hidden=0 scan_ms=\d+ marker_ms=0 total_ms=11000 status=200 limit=50 v1_projection=False reason=- docs=0 exhaustion=- sdk_deadline=- v1_refill_rows=0 v1_replay=False read_queue_ms=0 finish_queue_ms=0 read_count=0 longest_ms=0 marker_retries=0 omitted=0 reads=-',
        first,
    )
    assert uid not in caplog.text and 'synthetic-telemetry-secret' not in caplog.text
    assert timed_list(uid=uid) == [first]
    (other,) = timed_list(uid='another-owner')
    assert other != first
    monkeypatch.setenv('ENCRYPTION_SECRET', 'separate-synthetic-secret-for-tests')
    (rotated,) = timed_list(uid=uid)
    assert rotated != first
    monkeypatch.setenv('ENCRYPTION_SECRET', 'synthetic-telemetry-secret-for-tests')
    now += timedelta(seconds=1)
    (second,) = timed_list(uid=uid)
    assert 'utc_day=2026-12-24' in second
    assert first.split('owner_alias=')[1] != second.split('owner_alias=')[1]


def test_slow_home_excludes_other_pages_and_missing_secret(monkeypatch, timed_list):
    assert timed_list(seconds=10) == []
    assert timed_list(seconds=1) == []
    assert timed_list(offset=1) == []
    assert timed_list(cursor='synthetic-cursor') == []
    assert timed_list(starred=True) == []
    monkeypatch.delenv('ENCRYPTION_SECRET')
    assert timed_list() == []
    monkeypatch.setenv('ENCRYPTION_SECRET', ' ')
    assert timed_list() == []


@pytest.mark.parametrize('offset', [0, PAGE])
@pytest.mark.parametrize('error', [Unknown, ServiceUnavailable])
def test_stream_reset_retries_the_page(monkeypatch, routes, caplog, offset, error):
    data, _ = owner()
    monkeypatch.setattr(db, 'db', CountingQuery(data))
    candidates = []
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"conversation_list_bookmark":100}')
    monkeypatch.setattr(db.list_bookmarks.Plan, 'candidate', lambda self, offset: candidates.append(offset))
    original = CountingQuery.stream
    calls = []

    def reset(self, **kwargs):
        calls.append(kwargs)
        yield next(iter(original(self, **kwargs)))
        raise error('Stream removed')

    monkeypatch.setattr(CountingQuery, 'stream', reset)
    with pytest.raises(HTTPException) as failed:
        call_route(routes, offset=offset)
    assert failed.value.status_code == 503
    assert failed.value.headers['Retry-After'] == '10'
    assert candidates == ([offset] if offset else [])
    assert len(calls) == 1
    assert calls[0]['retry'] is list_budget.FIRESTORE_NO_RETRY
    assert calls[0]['timeout'] > 0
    assert not any(record.exc_info for record in caplog.records)


def test_stream_reset_after_wall_deadline_does_not_log_a_traceback(routes, caplog):
    future = Future()
    future.set_exception(Unknown('Stream removed'))
    routes._log_abandoned_list_page_failure(future)
    assert not any(record.exc_info for record in caplog.records)


@pytest.mark.parametrize('error', [Aborted, InternalServerError, RuntimeError])
def test_large_page_stream_open_failure(monkeypatch, routes, error):
    data, _ = owner()
    monkeypatch.setattr(db, 'db', CountingQuery(data))

    def fail(self, **kwargs):
        raise error('open failed')

    monkeypatch.setattr(CountingQuery, 'stream', fail)
    if error is RuntimeError:
        with pytest.raises(RuntimeError, match='open failed'):
            call_route(routes, limit=100)
        return
    with pytest.raises(HTTPException) as failed:
        call_route(routes, limit=100)
    assert failed.value.status_code == 429
    assert failed.value.headers['Retry-After'] == '2'


def test_route_sets_storage_advance_and_has_more_headers(monkeypatch, routes):
    data, visible = owner()
    query = CountingQuery(data)
    monkeypatch.setattr(db, 'db', query)
    body, response = call_route(routes)
    assert isinstance(body, list) and [row['id'] for row in body] == visible[:PAGE]
    assert response.headers['X-Omi-Conversation-Page-Size'] == '200'
    assert response.headers['X-Omi-Has-More'] == 'true'
    assert 'X-Omi-Next-Cursor' not in response.headers


def test_route_cursor_header_and_param_round_trip(monkeypatch, routes):
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"conversation_list_cursor":100}')
    data, visible = owner()
    monkeypatch.setattr(db, 'db', CountingQuery(data))
    body, response = call_route(routes)
    cursor = response.headers['X-Omi-Next-Cursor']
    monkeypatch.setattr(db, 'db', CountingQuery(data))
    body, response = call_route(routes, cursor=cursor, offset=9999)
    # The body stays a plain list; the cursor replaces the offset.
    assert isinstance(body, list) and [row['id'] for row in body] == visible[PAGE : 2 * PAGE]


@pytest.mark.parametrize(
    'filters, hide_home',
    [
        ({}, True),
        # The day view is Home's own drill-in: a date range alone still hides what Home hides.
        ({'start_date': datetime(2026, 11, 18, tzinfo=timezone.utc)}, True),
        (
            {
                'start_date': datetime(2026, 11, 18, tzinfo=timezone.utc),
                'end_date': datetime(2026, 11, 18, tzinfo=timezone.utc) + timedelta(days=1),
            },
            True,
        ),
        # Explicit reveal filters keep showing hidden rows.
        ({'include_discarded': True}, False),
        ({'starred': True}, False),
        ({'folder_id': 'f'}, False),
        ({'statuses': 'in_progress'}, False),
    ],
)
def test_day_view_applies_home_visibility(monkeypatch, routes, filters, hide_home):
    calls = []

    def fetch(uid, limit, offset, **kw):
        calls.append(kw)
        return []

    monkeypatch.setattr(routes.conversations_db, 'get_conversations_without_photos', fetch)
    call_route(routes, **filters)
    assert calls[0]['hide_home'] is hide_home


# -- Lean refills: a hidden run is scanned by its visibility fields, not downloaded (2026-11-24) --


def test_hidden_run_is_scanned_lean_and_only_visible_rows_are_read_in_full(monkeypatch):
    data, visible = owner()
    ids, info, counts = page(monkeypatch, data, offset=0)
    assert ids == visible[:PAGE]
    # The first window (50 rows: 30 visible, 20 hidden) is a full read, as for an owner with no
    # hidden rows. Everything after it is scouted: 130 hidden + 20 visible rows by projection.
    assert counts['lean'] == 150
    # Only the 20 visible candidates are then read in full.
    assert counts['hydrated'] == 20
    assert counts['reads'] == 200 + 20
    assert info == {'storage_rows': 200, 'has_more': True, 'hidden_rows': 150}


def test_owner_with_no_hidden_rows_pays_no_extra_read(monkeypatch):
    data, visible = owner(before=120, hidden=0, after=0)
    ids, _, counts = page(monkeypatch, data, offset=0)
    assert ids == visible[:PAGE]
    assert counts['reads'] == PAGE and 'lean' not in counts and 'hydrated' not in counts


def test_scout_projection_carries_only_visibility_fields(monkeypatch):
    data, _ = owner()
    seen = []
    original = db._Scout.hidden
    monkeypatch.setattr(db._Scout, 'hidden', lambda self, row: seen.append(set(row)) or original(self, row))
    page(monkeypatch, data, offset=0)
    # The first window is a full read (its hidden rows are also shown to the scout, to decide whether
    # lean refills fit this page); every row after it reaches the scout as a projection.
    scouted = [fields for fields in seen if 'discarded' not in fields]
    assert len(scouted) == 150
    assert all(fields <= {'created_at', 'recording', 'home_hidden', 'deleted'} for fields in scouted)


def test_row_only_the_full_predicate_hides_is_dropped_after_the_full_read(monkeypatch):
    """The scout knows three flags. A dream duplicate passes it and is hidden by the full predicate."""
    data, visible = owner(before=10, hidden=80, after=100)
    duplicate = data[95]
    duplicate['dream_duplicate_of'] = 'x'
    visible.remove(duplicate['id'])
    seen, _ = released_app_walk(monkeypatch, data)
    assert seen == visible


def test_budget_cut_mid_refill_never_skips_a_candidate(monkeypatch):
    """Rows scouted as candidates but not yet read in full are not counted as consumed."""
    data, visible = owner(before=10, hidden=40, after=200)
    seen, offset = [], 0
    for _ in range(200):
        # 70 documents: the first window (50) and a scout batch cut before its candidates hydrate.
        ids, info, _ = page(monkeypatch, data, offset=offset, budget=budget(offset + 70))
        seen.extend(i for i in ids if i not in seen)
        offset += info['storage_rows']
        if not info['has_more']:
            break
    assert seen == visible


def test_kill_switch_restores_full_document_refills(monkeypatch):
    monkeypatch.setenv('OMI_LIST_LEAN_SKIP_ENABLED', 'false')
    data, visible = owner()
    ids, info, counts = page(monkeypatch, data, offset=0)
    assert ids == visible[:PAGE]
    assert counts['reads'] == 200 and 'lean' not in counts and 'hydrated' not in counts
    assert info['storage_rows'] == 200


def test_cursor_pages_refill_lean_and_reach_every_row(monkeypatch):
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"conversation_list_cursor":100}')
    data, visible = owner(before=10, hidden=300, after=120)
    seen, cursor, lean = [], None, 0
    for _ in range(50):
        ids, info, counts = page(monkeypatch, data, cursor=cursor) if cursor else page(monkeypatch, data, offset=0)
        lean += counts.get('lean', 0)
        seen.extend(i for i in ids if i not in seen)
        if not info['has_more']:
            break
        cursor = info['next_cursor']
        assert cursor
    assert seen == visible
    assert lean >= 300


def test_run_the_scout_cannot_explain_keeps_full_document_refills(monkeypatch):
    """Rows hidden for a reason only the full predicate sees would each cost a second read if scouted."""
    data, visible = owner(before=10, hidden=150, after=100, reason='recording')
    for row in data[10:160]:
        del row['recording']
        row['dream_duplicate_of'] = 'x'
    ids, info, counts = page(monkeypatch, data, offset=0)
    assert ids == visible[:PAGE]
    assert 'lean' not in counts and 'hydrated' not in counts
    assert counts['reads'] == info['storage_rows'] == 200


def home_request(mode, *, compact=False, resume=False):
    headers = [(b'x-omi-home-page-mode', mode.encode())]
    if resume:
        headers.append((b'x-omi-list-resume', b'1'))
    if compact:
        headers.append((b'x-omi-home-list-transcript', b'1'))
    return Request({'type': 'http', 'query_string': b'', 'headers': headers})


@pytest.fixture
def hybrid(monkeypatch, routes):
    """A served v3 owner whose cutoff is whatever the test sets on ``state['cutoff']``."""
    monkeypatch.setattr(routes, 'conversations_v3_enabled', lambda uid: True)
    monkeypatch.setenv('OMI_HOME_VISIBILITY_INDEX_OWNERS', 'u')
    monkeypatch.delenv('OMI_HOME_VISIBILITY_INDEX_ENABLED', raising=False)
    state = {'cutoff': None, 'calls': 0}

    def cutoff(uid, **kwargs):
        state['calls'] += 1
        return state['cutoff']

    monkeypatch.setattr(home_visibility_index, 'cutoff', cutoff)
    return state


def recent_owner(*, recent_visible, recent_hidden, tail_visible, tail_hidden, ties=False):
    """Newest first: a stamped slice above the cutoff, then unstamped history at and below it.

    Returns (data, cutoff, legacy-visible ids in Home order). Tail rows carry no bit, or a
    wrong one, so only the legacy predicate can serve them.
    """
    recent = recent_visible + recent_hidden
    data = rows(recent + tail_visible + tail_hidden, tied=ties)
    for i, row in enumerate(data):
        row['status'] = 'completed'
        hidden = (i < recent and i >= recent_visible) or (i >= recent + tail_visible)
        if hidden:
            row['recording' if i % 2 else 'home_hidden'] = True
        if i < recent:
            home_visibility_index.stamp(row)
        elif i % 5 == 0:
            row[home_visibility_index.FIELD] = not visible_row(row)  # a wrong bit the tail must ignore
    # No history at all: the cutoff sits just below the oldest recent row.
    cutoff = data[recent]['created_at'] if recent < len(data) else data[-1]['created_at'] - timedelta(seconds=1)
    legacy = [
        row['id']
        for row in sorted(data, key=lambda row: (row['created_at'], row['id']), reverse=True)
        if db.is_visible_conversation(row, hide_home=True)
    ]
    return data, cutoff, legacy


def visible_row(row):
    return not (row.get('recording') or row.get('home_hidden'))


def walk(routes, *, mode='auto', limit=PAGE, max_pages=40, compact=False):
    """Mirror the app: page one with auto, then the answered mode and the returned cursor."""
    seen, responses, cursor, offset = [], [], None, 0
    for _ in range(max_pages):
        body, response = call_route(
            routes, request=home_request(mode, compact=compact), cursor=cursor, offset=offset, limit=limit
        )
        responses.append(response)
        seen.extend(row['id'] for row in body)
        mode = response.headers.get('X-Omi-Home-Page-Mode', mode)
        offset += int(response.headers['X-Omi-Conversation-Page-Size'])
        if response.headers.get('X-Omi-Has-More') != 'true':
            return seen, responses
        cursor = response.headers.get('X-Omi-Next-Cursor')
        assert cursor or mode != 'indexed', 'an indexed continuation always carries a cursor'
    raise AssertionError('pagination did not terminate')


def test_recent_slice_reads_one_document_per_row_and_skips_hidden_rows(monkeypatch, routes, hybrid):
    data, cutoff, legacy = recent_owner(recent_visible=120, recent_hidden=1200, tail_visible=40, tail_hidden=10)
    # Spread the hidden rows through the slice instead of one block.
    recent = sorted(data[:1320], key=lambda row: row['id'])
    for i, row in enumerate(recent):
        hidden = i % 11 != 0
        row.pop('recording', None)
        row.pop('home_hidden', None)
        if hidden:
            row['home_hidden'] = True
        home_visibility_index.stamp(row)
    legacy = [
        row['id']
        for row in sorted(data, key=lambda row: (row['created_at'], row['id']), reverse=True)
        if db.is_visible_conversation(row, hide_home=True)
    ]
    hybrid['cutoff'] = cutoff
    query = CountingQuery(data)
    monkeypatch.setattr(db, 'db', query)

    first, response = call_route(routes, request=home_request('auto'))
    assert [row['id'] for row in first] == legacy[:PAGE]
    assert response.headers['X-Omi-Home-Page-Mode'] == 'indexed'
    assert query.counts['reads'] == PAGE

    second, response = call_route(
        routes, request=home_request('indexed'), cursor=response.headers['X-Omi-Next-Cursor'], offset=PAGE
    )
    assert [row['id'] for row in second] == legacy[PAGE : 2 * PAGE]
    assert query.counts['reads'] == 2 * PAGE


@pytest.mark.parametrize(
    'shape',
    [
        dict(recent_visible=20, recent_hidden=300, tail_visible=200, tail_hidden=150),
        dict(recent_visible=0, recent_hidden=40, tail_visible=120, tail_hidden=30),
        dict(recent_visible=50, recent_hidden=0, tail_visible=60, tail_hidden=0),
        dict(recent_visible=130, recent_hidden=7, tail_visible=0, tail_hidden=0),
        dict(recent_visible=3, recent_hidden=2, tail_visible=3, tail_hidden=600),
    ],
)
@pytest.mark.parametrize('ties', [False, True])
def test_hybrid_walk_serves_exactly_the_legacy_rows_in_order(monkeypatch, routes, hybrid, shape, ties):
    data, cutoff, legacy = recent_owner(**shape, ties=ties)
    if ties:
        # Every row shares one timestamp: the cutoff row's own key. Nothing is above it, so the
        # whole history is tail and the order is document ID alone.
        cutoff = data[0]['created_at']
    hybrid['cutoff'] = cutoff
    monkeypatch.setattr(db, 'db', CountingQuery(data))
    seen, responses = walk(routes)
    assert seen == legacy
    assert {response.headers['X-Omi-Home-Page-Mode'] for response in responses} == {'indexed'}

    monkeypatch.delenv('OMI_HOME_VISIBILITY_INDEX_OWNERS')
    legacy_seen, legacy_responses = walk(routes, mode='legacy')
    assert legacy_seen == seen
    assert {response.headers['X-Omi-Home-Page-Mode'] for response in legacy_responses} == {'legacy'}


def stamp_compact_rows(monkeypatch, data, *, certified=True):
    monkeypatch.setenv('OMI_INDEXED_LIST_READS_ENABLED', 'true')
    owner = b'u' if certified else b'another-owner'
    monkeypatch.setenv(list_transcript.CERTIFIED_OWNERS_ENV, sha256(owner).hexdigest())
    evidence = list_transcript.stamp(
        'u', [{'text': 'Owner spoke.', 'is_user': True, 'start': 0, 'end': 4}], preview_needed=False
    )
    assert evidence is not None
    for row in data:
        row.update(
            visibility='private',
            user_title='A conversation',
            structured={'title': 'A conversation'},
            recorded_start=row['created_at'],
            recorded_end=row['created_at'] + timedelta(seconds=4),
            finished_at=row['created_at'] + timedelta(seconds=4),
            home_source_version='revision',
            **{list_transcript.FIELD: evidence, list_transcript.SOURCE_VERSION: 'revision'},
        )


@pytest.mark.parametrize('compact,certified', [(False, True), (True, False), (True, True)])
def test_page_crossing_the_cutoff_fills_from_the_tail_and_keeps_the_boundary_row_once(
    monkeypatch, routes, hybrid, compact, certified
):
    data, cutoff, legacy = recent_owner(recent_visible=20, recent_hidden=5, tail_visible=100, tail_hidden=0)
    # Rows tied with the cutoff key stay entirely in the tail, whatever their document IDs.
    for row in data[25:32]:
        row['created_at'] = cutoff
    # A stamped row exactly at the cutoff is still tail, so it is served once.
    home_visibility_index.stamp(data[26])
    legacy = [
        row['id']
        for row in sorted(data, key=lambda row: (row['created_at'], row['id']), reverse=True)
        if db.is_visible_conversation(row, hide_home=True)
    ]
    stamp_compact_rows(monkeypatch, data, certified=certified)
    hybrid['cutoff'] = cutoff
    query = CountingQuery(data)
    monkeypatch.setattr(db, 'db', query)

    first, response = call_route(routes, request=home_request('auto', compact=compact))
    assert [row['id'] for row in first] == legacy[:PAGE]
    # 20 indexed reads (the hidden recent rows are never read), then 30 tail rows.
    assert query.counts['reads'] == 20 + 30
    for row in first:
        if compact and certified:
            assert 'transcript_segments' not in row
            assert row['home_list_transcript_evidence']['has_owner_speech'] is True
        else:
            assert 'home_list_transcript_evidence' not in row
    seen, _ = walk(routes, compact=compact)
    assert seen == legacy


@pytest.mark.parametrize('refused', ['expired', 'tampered', 'another cutoff', 'not a cursor'])
@pytest.mark.parametrize('recent, tail', [(160, 40), (60, 140), (20, 180)])
def test_refused_home_cursor_restarts_on_the_index_and_reaches_the_end(
    monkeypatch, routes, hybrid, refused, recent, tail
):
    """Released apps append page one and follow its cursor only while the answer stays `indexed`."""
    data, cutoff, legacy = recent_owner(recent_visible=recent, recent_hidden=0, tail_visible=tail, tail_hidden=0)
    hybrid['cutoff'] = cutoff
    monkeypatch.setattr(db, 'db', CountingQuery(data))
    _, response = call_route(routes, request=home_request('auto'))
    _, response = call_route(
        routes, request=home_request('indexed'), cursor=response.headers['X-Omi-Next-Cursor'], offset=PAGE
    )
    cursor = response.headers['X-Omi-Next-Cursor']
    if refused == 'expired':
        issued = conversation_page_cursor.time.time()
        monkeypatch.setattr(conversation_page_cursor.time, 'time', lambda: issued + 3601)
    elif refused == 'another cutoff':
        hybrid['cutoff'] = data[10]['created_at']
    else:
        cursor = cursor[:-2] + 'xx' if refused == 'tampered' else 'not-a-cursor'

    seen = []
    while cursor:
        body, response = call_route(routes, request=home_request('indexed'), cursor=cursor, offset=2 * PAGE)
        assert response.headers['X-Omi-Home-Page-Mode'] == 'indexed'
        seen += [row['id'] for row in body]
        cursor = response.headers['X-Omi-Has-More'] == 'true' and response.headers['X-Omi-Next-Cursor']
    assert seen == legacy


@pytest.mark.parametrize(
    'mode, kwargs',
    [
        # F3: an `auto` continuation's offset or cursor may come from either candidate set.
        ('auto', {'offset': PAGE}),
        ('auto', {'offset': PAGE, 'cursor': 'any'}),
        # An indexed continuation without its cursor cannot be placed in the hybrid order.
        ('indexed', {'offset': PAGE}),
    ],
)
def test_ambiguous_continuations_restart_at_page_one_as_legacy(monkeypatch, routes, hybrid, mode, kwargs):
    data, cutoff, legacy = recent_owner(recent_visible=80, recent_hidden=20, tail_visible=80, tail_hidden=0)
    hybrid['cutoff'] = cutoff
    monkeypatch.setattr(db, 'db', CountingQuery(data))
    body, response = call_route(routes, request=home_request(mode), **kwargs)
    assert [row['id'] for row in body] == legacy[:PAGE]
    assert response.headers['X-Omi-Home-Page-Mode'] == 'legacy'


def test_kill_switch_and_uncertified_owner_serve_legacy(monkeypatch, routes, hybrid):
    data, cutoff, legacy = recent_owner(recent_visible=80, recent_hidden=20, tail_visible=80, tail_hidden=0)
    monkeypatch.setattr(db, 'db', CountingQuery(data))
    hybrid['cutoff'] = cutoff
    _, response = call_route(routes, request=home_request('auto'))
    issued = response.headers['X-Omi-Next-Cursor']

    monkeypatch.setenv('OMI_HOME_VISIBILITY_INDEX_ENABLED', 'false')
    calls = hybrid['calls']
    body, response = call_route(routes, request=home_request('indexed'), cursor=issued, offset=PAGE)
    assert [row['id'] for row in body] == legacy[:PAGE]
    assert response.headers['X-Omi-Home-Page-Mode'] == 'legacy'
    assert hybrid['calls'] == calls  # off reads no cutoff

    monkeypatch.delenv('OMI_HOME_VISIBILITY_INDEX_ENABLED')
    hybrid['cutoff'] = None  # e.g. a future-dated newest row
    body, response = call_route(routes, request=home_request('auto'))
    assert [row['id'] for row in body] == legacy[:PAGE]
    assert response.headers['X-Omi-Home-Page-Mode'] == 'legacy'


def test_home_index_leaves_other_queries_and_released_clients_on_legacy(monkeypatch, routes, hybrid):
    data, cutoff, legacy = recent_owner(recent_visible=80, recent_hidden=20, tail_visible=80, tail_hidden=0)
    hybrid['cutoff'] = cutoff
    monkeypatch.setattr(db, 'db', CountingQuery(data))

    for kwargs in (
        {},
        {'request': home_request('auto'), 'start_date': data[-1]['created_at']},
        {'request': home_request('legacy')},
        {'request': home_request('legacy'), 'offset': PAGE},
    ):
        body, response = call_route(routes, **kwargs)
        expected = legacy[PAGE : 2 * PAGE] if kwargs.get('offset') else legacy[:PAGE]
        assert [row['id'] for row in body] == expected
        assert response.headers.get('X-Omi-Home-Page-Mode') != 'indexed'
    assert hybrid['calls'] == 0


def test_home_gate_rollback_restarts_indexed_continuations(monkeypatch, routes):
    monkeypatch.setattr(routes, 'conversations_v3_enabled', lambda uid: True)
    monkeypatch.delenv('OMI_HOME_VISIBILITY_INDEX_OWNERS', raising=False)
    data, visible = owner()
    monkeypatch.setattr(db, 'db', CountingQuery(data))
    body, response = call_route(routes, request=home_request('indexed'), offset=1000, cursor='old-cursor')
    assert [row['id'] for row in body] == visible[:PAGE]
    assert response.headers['X-Omi-Home-Page-Mode'] == 'legacy'


def test_only_a_refused_home_cursor_is_counted(monkeypatch, routes, hybrid):
    refused = home_visibility_index.CURSOR_REFUSED
    data, cutoff, _ = recent_owner(recent_visible=60, recent_hidden=0, tail_visible=60, tail_hidden=0)
    hybrid['cutoff'] = cutoff
    monkeypatch.setattr(db, 'db', CountingQuery(data))
    before = refused._value.get()
    _, responses = walk(routes)
    assert len(responses) == 3 and refused._value.get() == before  # a recent and a tail cursor, both good

    cursor = responses[0].headers['X-Omi-Next-Cursor']
    call_route(routes, request=home_request('indexed'), cursor=cursor[:-4] + 'AAAA')
    assert refused._value.get() == before + 1
    monkeypatch.setattr('utils.conversation_page_cursor._ttl', lambda: -1)  # expired
    call_route(routes, request=home_request('indexed'), cursor=cursor)
    assert refused._value.get() == before + 2


def test_legacy_audit_counts_rows_above_the_cutoff_without_a_true_bit(monkeypatch, routes):
    monkeypatch.setattr(routes, 'conversations_v3_enabled', lambda uid: True)
    monkeypatch.delenv('OMI_HOME_VISIBILITY_INDEX_OWNERS', raising=False)
    monkeypatch.setenv('OMI_HOME_VISIBILITY_INDEX_AUDIT_PERCENT', '100')
    data, cutoff, legacy = recent_owner(recent_visible=30, recent_hidden=0, tail_visible=30, tail_hidden=0)
    del data[0][home_visibility_index.FIELD]  # a writer that did not stamp
    data[1][home_visibility_index.FIELD] = False  # a stale bit
    monkeypatch.setattr(home_visibility_index, 'cutoff', lambda uid, **kwargs: cutoff)
    monkeypatch.setattr(db, 'db', CountingQuery(data))
    seen = []
    monkeypatch.setattr(home_visibility_index, 'audit', lambda rows, at: seen.append(home_audit(rows, at)))

    body, response = call_route(routes, request=home_request('auto'))
    assert [row['id'] for row in body] == legacy[:PAGE]
    assert response.headers['X-Omi-Home-Page-Mode'] == 'legacy'
    assert seen == [{'ok': 28, 'missing': 1, 'false': 1}]

    monkeypatch.setenv('OMI_HOME_VISIBILITY_INDEX_AUDIT_PERCENT', '0')
    call_route(routes, request=home_request('auto'))
    assert len(seen) == 1


home_audit = home_visibility_index.audit


def test_route_hard_deadline_returns_prepared_prefix(monkeypatch, routes):
    from threading import Event
    from time import monotonic

    data, visible = owner(before=3, hidden=0, after=0)
    monkeypatch.setattr(db, 'db', CountingQuery(data))
    monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', '1.0')
    monkeypatch.setenv('OMI_LIST_PAGE_WALL_BUDGET_ENABLED', 'true')
    entered, release, exited = Event(), Event(), Event()
    original = db.prepare_conversation_for_read

    def prepare(row, uid, **kwargs):
        if row['id'] == visible[1]:
            entered.set()
            try:
                release.wait(5)
            finally:
                exited.set()
        return original(row, uid, **kwargs)

    monkeypatch.setattr(db, 'prepare_conversation_for_read', prepare)
    started = monotonic()
    try:
        result, response = call_route(routes, limit=3)
        assert entered.is_set()
        assert not exited.is_set()
        assert monotonic() - started < 3.0
        assert [row['id'] for row in result] == visible[:1]
        assert response.headers['X-Omi-List-Truncated'] == 'true'
        assert response.headers['X-Omi-Conversation-Page-Size'] == '1'
    finally:
        release.set()
        if entered.is_set():
            assert exited.wait(2)


def test_route_deadline_before_first_prepared_row_keeps_page_retryable(monkeypatch, routes):
    from threading import Event

    data, visible = owner(before=3, hidden=0, after=0)
    monkeypatch.setattr(db, 'db', CountingQuery(data))
    monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', '1.0')
    monkeypatch.setenv('OMI_LIST_PAGE_WALL_BUDGET_ENABLED', 'true')
    entered, release, exited = Event(), Event(), Event()
    original = db.prepare_conversation_for_read

    def prepare(row, uid, **kwargs):
        if row['id'] == visible[0]:
            entered.set()
            try:
                release.wait(5)
            finally:
                exited.set()
        return original(row, uid, **kwargs)

    monkeypatch.setattr(db, 'prepare_conversation_for_read', prepare)
    try:
        result, response = call_route(routes, limit=3)
        assert entered.is_set()
        assert not exited.is_set()
        assert result == []
        assert response.headers['X-Omi-List-Truncated'] == 'true'
        assert response.headers['X-Omi-Has-More'] == 'true'
        assert response.headers['X-Omi-Conversation-Page-Size'] == '0'
    finally:
        release.set()
        if entered.is_set():
            assert exited.wait(2)

    retried, response = call_route(routes, limit=3)
    assert [row['id'] for row in retried] == visible
    assert 'X-Omi-List-Truncated' not in response.headers


def test_stalled_read_worker_does_not_block_prefix_finalization(monkeypatch, routes):
    from threading import Event

    data, visible = owner(before=3, hidden=0, after=0)
    monkeypatch.setattr(db, 'db', CountingQuery(data))
    monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', '1.0')
    monkeypatch.setenv('OMI_LIST_PAGE_WALL_BUDGET_ENABLED', 'true')
    entered, release, exited = Event(), Event(), Event()
    fallbacks = []
    monkeypatch.setattr(routes, 'record_fallback', lambda **kwargs: fallbacks.append(kwargs))

    with ThreadPoolExecutor(max_workers=1, thread_name_prefix='test-list-read') as list_pool, ThreadPoolExecutor(
        max_workers=1, thread_name_prefix='test-list-finish'
    ) as finish_pool:
        monkeypatch.setattr(routes, 'conversation_list_executor', list_pool)
        monkeypatch.setattr(routes, 'db_executor', finish_pool)
        original = db.prepare_conversation_for_read

        def prepare(row, uid, **kwargs):
            if row['id'] == visible[1]:
                entered.set()
                try:
                    release.wait(5)
                finally:
                    exited.set()
            return original(row, uid, **kwargs)

        monkeypatch.setattr(db, 'prepare_conversation_for_read', prepare)
        try:
            result, response = call_route(routes, limit=3)
            assert entered.is_set()
            assert not exited.is_set()
            assert [row['id'] for row in result] == visible[:1]
            assert response.headers['X-Omi-List-Truncated'] == 'true'
            assert response.headers['X-Omi-Has-More'] == 'true'
            assert len(fallbacks) == 1
            assert fallbacks[0]['component'] == 'firestore_read'
        finally:
            release.set()
        assert exited.wait(2)


def test_finish_deadline_keeps_unprojected_rows_retryable(monkeypatch, routes):
    from threading import Event

    data, _ = owner(before=3, hidden=0, after=0)
    monkeypatch.setattr(db, 'db', CountingQuery(data))
    monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', '1.0')
    monkeypatch.setenv('OMI_LIST_PAGE_WALL_BUDGET_ENABLED', 'true')
    monkeypatch.setattr(routes, '_LIST_PAGE_FINISH_SECONDS', 0.5)
    entered, release, exited = Event(), Event(), Event()
    fallbacks = []
    monkeypatch.setattr(routes, 'record_fallback', lambda **kwargs: fallbacks.append(kwargs))
    original_admissions = routes.transcribing_hold.read_admissions

    def blocked_admissions(*args, **kwargs):
        entered.set()
        try:
            release.wait(5)
        finally:
            exited.set()
        return original_admissions(*args, **kwargs)

    monkeypatch.setattr(routes.transcribing_hold, 'read_admissions', blocked_admissions)

    try:
        result, response = call_route(routes, limit=3)
        assert entered.is_set()
        assert not exited.is_set()
        assert result == []
        assert response.headers['X-Omi-List-Truncated'] == 'true'
        assert response.headers['X-Omi-Has-More'] == 'true'
        assert response.headers['X-Omi-Conversation-Page-Size'] == '0'
        assert len(fallbacks) == 1
        assert fallbacks[0]['component'] == 'conversation_finalization'
    finally:
        release.set()
    assert exited.wait(2)


@pytest.mark.parametrize('platform', ['macos', 'windows', 'web', None, 'ios', 'android'])
def test_interrupted_read_with_no_rows_is_only_empty_to_the_phone(monkeypatch, routes, platform):
    from utils.other.list_budget import ListReadBudgetExhausted

    data, _ = owner(before=3, hidden=0, after=0)
    monkeypatch.setattr(db, 'db', CountingQuery(data))

    def exhausted(*_args, **_kwargs):
        raise ListReadBudgetExhausted('deadline')

    monkeypatch.setattr(routes.conversations_db, 'get_conversations_without_photos', exhausted)
    headers = [(b'x-app-platform', platform.encode())] if platform else []
    request = Request({'type': 'http', 'method': 'GET', 'path': '/v1/conversations', 'headers': headers})
    if platform in {'ios', 'android'}:
        body, response = call_route(routes, request=request)
        assert body == [] and response.headers['X-Omi-List-Truncated'] == 'true'
    else:
        with pytest.raises(HTTPException) as failed:
            call_route(routes, request=request)
        assert failed.value.status_code == 503
        assert failed.value.headers == {'Retry-After': '10'}


@pytest.mark.parametrize('use_cursor', [False, True])
@pytest.mark.parametrize('failed_index', [0, 1])
def test_overlay_budget_exhaustion_resumes_at_the_failed_row(monkeypatch, routes, use_cursor, failed_index):
    from utils.other.list_budget import ListReadBudgetExhausted

    data, visible = owner(before=4, hidden=0, after=0)
    monkeypatch.setattr(db, 'db', CountingQuery(data))
    monkeypatch.setenv('OMI_LIST_PAGE_WALL_BUDGET_ENABLED', 'true')
    if use_cursor:
        monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"conversation_list_cursor":100}')
    original = db.prepare_conversation_for_read
    attempted = set()

    def prepare(row, uid, *, read_budget):
        if row['id'] == visible[failed_index] and not attempted:
            attempted.add(row['id'])
            raise ListReadBudgetExhausted('deadline')
        return original(row, uid, read_budget=read_budget)

    monkeypatch.setattr(db, 'prepare_conversation_for_read', prepare)
    prefix, response = call_route(routes, limit=3)
    assert [row['id'] for row in prefix] == visible[:failed_index]
    assert response.headers['X-Omi-List-Truncated'] == 'true'
    assert response.headers['X-Omi-Has-More'] == 'true'
    assert response.headers['X-Omi-Conversation-Page-Size'] == str(failed_index)

    if use_cursor:
        # No checkpoint is advanced when the first row fails preparation, so retry
        # the same cursor. Later failures resume at the last completed checkpoint.
        continuation = {'cursor': response.headers.get('X-Omi-Next-Cursor')}
    else:
        continuation = {'offset': int(response.headers['X-Omi-Conversation-Page-Size'])}
    suffix, response = call_route(routes, limit=3, **continuation)
    suffix_rows = [row['id'] for row in suffix]
    if response.headers['X-Omi-Has-More'] == 'true':
        if use_cursor:
            continuation = {'cursor': response.headers.get('X-Omi-Next-Cursor')}
        else:
            continuation = {
                'offset': int(continuation['offset']) + int(response.headers['X-Omi-Conversation-Page-Size'])
            }
        last_page, response = call_route(routes, limit=3, **continuation)
        suffix_rows.extend(row['id'] for row in last_page)
    assert suffix_rows == visible[failed_index:]
    assert 'X-Omi-List-Truncated' not in response.headers


def test_discarded_first_row_preparation_failure_retries_same_offset(monkeypatch, routes):
    from utils.other.list_budget import ListReadBudgetExhausted

    data, visible = owner(before=4, hidden=0, after=0)
    monkeypatch.setattr(db, 'db', CountingQuery(data))
    monkeypatch.setenv('OMI_LIST_PAGE_WALL_BUDGET_ENABLED', 'true')
    attempted = set()
    original = db.prepare_conversation_for_read

    def prepare(row, uid, *, read_budget):
        if row['id'] == visible[0] and row['id'] not in attempted:
            attempted.add(row['id'])
            raise ListReadBudgetExhausted('deadline')
        return original(row, uid, read_budget=read_budget)

    monkeypatch.setattr(db, 'prepare_conversation_for_read', prepare)
    first, response = call_route(routes, limit=3, include_discarded=True, offset=0)
    assert first == []
    assert response.headers['X-Omi-List-Truncated'] == 'true'
    assert response.headers['X-Omi-Has-More'] == 'true'
    assert response.headers['X-Omi-Conversation-Page-Size'] == '0'

    # No row checkpoint was published, so the client retries the same offset.
    retry, response = call_route(routes, limit=3, include_discarded=True, offset=0)
    assert [row['id'] for row in retry] == visible[:3]
    assert response.headers['X-Omi-Conversation-Page-Size'] == '3'
    assert response.headers['X-Omi-Has-More'] == 'true'


def test_day_cursor_resume_reads_current_rows_and_has_an_independent_kill_switch(monkeypatch, routes):
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"conversation_list_cursor":100}')
    data, expected = owner(before=12, hidden=0, after=0)
    # All rows tie on the date key. Firestore resolves the tie using document ID.
    for row in data:
        row['created_at'] = datetime(2026, 11, 19, tzinfo=timezone.utc)
    request = Request({'type': 'http', 'query_string': b'', 'headers': [(b'x-omi-day-cursor', b'1')]})
    params = dict(request=request, limit=3, start_date=data[0]['created_at'] - timedelta(days=1))
    monkeypatch.setattr(db, 'db', CountingQuery(data))
    first, response = call_route(routes, **params)
    assert [row['id'] for row in first] == expected[:3]
    assert response.headers['X-Omi-Day-Cursor'] == '1'
    cursor = response.headers['X-Omi-Next-Cursor']

    # Delete the cursor anchor and another unseen row, update an unseen row,
    # and insert a row above the bookmark. Pagination must use the old values,
    # and a refresh must see the new head.
    data[3]['structured'] = {'title': 'Edited between pages'}
    data[2]['deleted'] = data[4]['deleted'] = True
    data.insert(0, {**data[0], 'id': '099'})
    query = CountingQuery(data)
    monkeypatch.setattr(db, 'db', query)
    second, _ = call_route(routes, **params, cursor=cursor, offset=3)
    assert [row['id'] for row in second] == [expected[3], expected[5], expected[6]]
    assert second[0]['structured']['title'] == 'Edited between pages'
    assert query.counts['offsets'] == []
    refreshed, _ = call_route(routes, **params)
    assert refreshed[0]['id'] == '099'

    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"conversation_list_cursor":100,"conversation_day_list_cursor":0}')
    fallback_query = CountingQuery(data)
    monkeypatch.setattr(db, 'db', fallback_query)
    _, response = call_route(routes, **params, cursor=cursor, offset=3)
    assert fallback_query.counts['offsets'] == [3]
    assert 'X-Omi-Day-Cursor' not in response.headers


@pytest.mark.parametrize('mode', ['legacy', 'indexed'])
def test_marker_exclusion_refills_page_and_resumes(monkeypatch, routes, hybrid, mode):
    data, cutoff, visible = recent_owner(recent_visible=5, recent_hidden=0, tail_visible=7, tail_hidden=0)
    hybrid['cutoff'] = cutoff
    blocked = {visible[1], visible[4], visible[6]}
    for row in data:
        row['deleted'] = False
    query = CountingQuery(data)
    query.markers = blocked
    monkeypatch.setattr(db, 'db', query)
    first, response = call_route(routes, request=home_request(mode), limit=4)
    expected = [key for key in visible if key not in blocked]
    assert [row['id'] for row in first] == expected[:4]
    assert response.headers['X-Omi-Home-Page-Mode'] == mode
    if mode == 'indexed':
        advance = dict(cursor=response.headers['X-Omi-Next-Cursor'])
    else:
        advance = dict(offset=int(response.headers['X-Omi-Conversation-Page-Size']))
        assert advance['offset'] == 6
    second, _ = call_route(routes, request=home_request(mode), limit=4, **advance)
    assert [row['id'] for row in second] == expected[4:8]
    assert query.marker_batches[0] == visible[:4]


@pytest.mark.parametrize('mode', ['legacy', 'indexed'])
@pytest.mark.parametrize('failure', ['missing', 'rpc', 'duplicate'])
def test_marker_retry_is_complete_or_fails_request(monkeypatch, routes, hybrid, mode, failure):
    from fastapi import HTTPException

    data, cutoff, visible = recent_owner(recent_visible=6, recent_hidden=0, tail_visible=2, tail_hidden=0)
    hybrid['cutoff'] = cutoff
    query = CountingQuery(data)
    query.markers = {visible[1]}
    read = query.get_all
    fail = [True, False, True, True]

    def get_all(refs, **kwargs):
        batch = list(read(refs, **kwargs))
        if fail.pop(0):
            if failure == 'rpc':
                raise TimeoutError()
            if failure == 'duplicate':
                return batch + batch[:1]
            return batch[1:]
        return batch

    monkeypatch.setattr(query, 'get_all', get_all)
    monkeypatch.setattr(db, 'db', query)
    body, _ = call_route(routes, request=home_request(mode), limit=1)
    assert [row['id'] for row in body] == visible[:1]
    with pytest.raises(HTTPException) as error:
        call_route(routes, request=home_request(mode), limit=4)
    assert error.value.status_code == 503
    assert not fail


def test_marker_exclusion_during_lean_refill(monkeypatch):
    data, visible = owner(before=2, hidden=50, after=65)
    query = CountingQuery(data)
    query.markers = {visible[2]}
    monkeypatch.setattr(db, 'db', query)
    info = {}
    result = db.get_conversations_without_photos('u', limit=PAGE, hide_home=True, cursor_page=info, budget=budget())
    assert query.counts['lean'] > 0
    assert [row['id'] for row in result] == visible[:2] + visible[3 : PAGE + 1]
    assert info['storage_rows'] == PAGE + 51


def test_stalled_marker_read_cannot_publish_an_empty_page(monkeypatch, routes):
    from threading import Event
    from fastapi import HTTPException

    entered, release, finished = Event(), Event(), Event()
    query = CountingQuery(owner(before=3, hidden=0, after=0)[0])
    read = query.get_all

    def stalled(refs, **kwargs):
        entered.set()
        release.wait(5)
        finished.set()
        return read(refs, **kwargs)

    monkeypatch.setattr(query, 'get_all', stalled)
    monkeypatch.setattr(db, 'db', query)
    monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', '1.0')
    monkeypatch.setenv('OMI_LIST_PAGE_WALL_BUDGET_ENABLED', 'true')
    try:
        with pytest.raises(HTTPException) as error:
            call_route(routes, limit=3, statuses='')
        assert entered.is_set()
        assert error.value.status_code == 503
    finally:
        release.set()
        if entered.is_set():
            assert finished.wait(2)


def test_markers_preserve_discarded_visible_offsets(monkeypatch):
    data, visible = owner(before=8, hidden=0, after=0)
    query = CountingQuery(data)
    query.markers = {visible[0], visible[2]}
    monkeypatch.setattr(db, 'db', query)
    info = {}
    result = db.get_conversations_without_photos('u', limit=2, offset=1, include_discarded=True, cursor_page=info)
    assert [row['id'] for row in result] == visible[3:5]
    assert info['storage_rows'] == 2


@pytest.mark.parametrize('mode', ['legacy', 'indexed'])
def test_stream_interrupted_with_unverified_candidates(monkeypatch, routes, hybrid, mode):
    from fastapi import HTTPException
    from utils.other.list_budget import ListReadBudgetExhausted

    data, cutoff, _ = recent_owner(recent_visible=6, recent_hidden=0, tail_visible=2, tail_hidden=0)
    hybrid['cutoff'] = cutoff
    monkeypatch.setattr(db, 'db', CountingQuery(data))
    original = db.budgeted_stream_iter

    def interrupted(*args, **kwargs):
        stream = iter(original(*args, **kwargs))
        yield next(stream)
        yield next(stream)
        raise ListReadBudgetExhausted('deadline')

    monkeypatch.setattr(db, 'budgeted_stream_iter', interrupted)
    with pytest.raises(HTTPException) as error:
        call_route(routes, request=home_request(mode), limit=4)
    assert error.value.status_code == 503


@pytest.mark.parametrize('at_once', [True, False])
def test_tail_cut_by_the_budget_is_not_the_end_of_the_list(monkeypatch, routes, hybrid, at_once):
    data, cutoff, legacy = recent_owner(recent_visible=6, recent_hidden=0, tail_visible=60, tail_hidden=0)
    hybrid['cutoff'] = cutoff
    monkeypatch.setattr(db, 'db', CountingQuery(data))
    original, streams = CountingQuery.stream, []

    def expired():
        raise DeadlineExceeded('504')
        yield

    def stalled_tail(self, **kwargs):
        streams.append(self)
        if len(streams) != 2:
            return original(self, **kwargs)
        if at_once:
            raise DeadlineExceeded('504')
        return expired()  # Firestore reports it with the first row

    monkeypatch.setattr(CountingQuery, 'stream', stalled_tail)
    body, response = call_route(routes, request=home_request('auto'), limit=PAGE)
    assert [row['id'] for row in body] == legacy[:6]
    assert response.headers['X-Omi-Has-More'] == 'true'

    rest, response = call_route(
        routes, request=home_request('indexed'), cursor=response.headers['X-Omi-Next-Cursor'], limit=PAGE
    )
    assert response.headers['X-Omi-Home-Page-Mode'] == 'indexed'
    assert [row['id'] for row in rest] == legacy[6 : 6 + PAGE]


def test_empty_collection_check_is_not_reused_on_next_request(monkeypatch):
    data, visible = owner(before=60, hidden=0, after=0)
    query = CountingQuery(data)
    monkeypatch.setattr(db, 'db', query)
    first = db.get_conversations_without_photos('u', limit=PAGE, budget=budget())
    assert [row['id'] for row in first] == visible[:PAGE]
    assert query.marker_probes == 1 and not query.marker_batches
    query.markers.add(visible[0])
    second = db.get_conversations_without_photos('u', limit=PAGE, budget=budget())
    assert [row['id'] for row in second] == visible[1 : PAGE + 1]
    assert query.marker_probes == 2
    assert query.marker_batches[:2] == [visible[:30], visible[30:PAGE]]


@pytest.mark.parametrize('limit', [50, 51])
def test_marker_probe_error_retries_then_refuses_page(monkeypatch, routes, limit):
    from fastapi import HTTPException
    from types import SimpleNamespace

    monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', '20')
    data, _ = owner(before=limit, hidden=0, after=0)
    query = CountingQuery(data)
    collection = query.collection
    probes = []

    def failed(**kwargs):
        probes.append(kwargs['timeout'])
        raise TimeoutError()

    def collections(name):
        ref = collection(name)
        if name == 'deleted_conversations':
            ref.select = lambda fields: SimpleNamespace(limit=lambda count: SimpleNamespace(stream=failed))
        return ref

    monkeypatch.setattr(query, 'collection', collections)
    monkeypatch.setattr(query, 'get_all', lambda refs, **kwargs: failed(**kwargs))
    monkeypatch.setattr(db, 'db', query)
    with pytest.raises(HTTPException) as error:
        call_route(routes, limit=limit)
    assert error.value.status_code == (429 if limit > 50 else 503)
    assert error.value.__cause__.budget_or_timeout
    assert probes == [4.0, 4.0]


@pytest.mark.parametrize('header,certified', [(False, True), (True, False), (True, True)])
def test_slow_home_deadline_logs_actual_projection_before_first_row(monkeypatch, routes, caplog, header, certified):
    stamp_compact_rows(monkeypatch, [], certified=certified)
    monkeypatch.delenv(list_transcript.PERCENT_ENV, raising=False)
    monkeypatch.setenv('OMI_LIST_PAGE_WALL_BUDGET_ENABLED', 'true')
    monkeypatch.delenv('ENCRYPTION_SECRET', raising=False)
    monkeypatch.setattr(db, 'db', CountingQuery([]))
    now = 0
    monkeypatch.setattr(routes, 'time', SimpleNamespace(monotonic=lambda: now))
    meter = ListReadBudget(deadline_monotonic=24, started_monotonic=0, clock=lambda: now)
    monkeypatch.setattr(routes, 'list_read_budget_for_request', lambda *a, **kw: meter)

    def expire(query, *, budget, hydrate_fields, **kwargs):
        nonlocal now
        assert (hydrate_fields is not None) == (header and certified)
        budget.used_deadline_queries = True
        now = 24
        raise db.ListReadBudgetExhausted('deadline')

    monkeypatch.setattr(db, '_collect_visible_conversation_page', expire)
    caplog.set_level('INFO', logger=list_telemetry.logger.name)
    with pytest.raises(HTTPException) as error:
        call_route(routes, request=home_request('legacy', compact=header), statuses='', limit=50)
    assert error.value.status_code == 503 and error.value.headers == {'Retry-After': '10'}
    (record,) = [r for r in caplog.records if r.getMessage().startswith('event=slow_home_first_page ')]
    assert record.levelno == logging.WARNING
    assert 'owner_alias=' not in record.getMessage()
    assert (
        f'total_ms=24000 status=503 limit=50 v1_projection={header and certified} reason=deadline_queries'
        in record.getMessage()
    )
    assert 'exhaustion=deadline' in record.getMessage()


def test_slow_home_503_survives_failed_diagnostics(monkeypatch, caplog):
    def fail(*args):
        raise RuntimeError('synthetic-private-detail')

    monkeypatch.setenv('ENCRYPTION_SECRET', 'synthetic-only')
    monkeypatch.setattr(list_telemetry, 'hmac', SimpleNamespace(digest=fail))
    meter = budget()
    meter.home_v1_projection = True
    list_telemetry.record_slow_home_owner(
        'synthetic-private-owner',
        home=True,
        paging='first',
        total_ms=24000,
        budget=meter,
        hidden=None,
        trace=SimpleNamespace(fields=fail),
        status=503,
        limit=50,
        reason='deadline_queries',
    )
    assert caplog.text.count('event=slow_home_first_page') == 1
    assert 'status=503 limit=50 v1_projection=True reason=deadline_queries timings=unavailable' in caplog.text
    assert 'owner_alias=' not in caplog.text and 'synthetic' not in caplog.text


def test_slow_unavailable_page_reports_one_event_with_its_retry(monkeypatch, routes, caplog):
    from fastapi import HTTPException
    from types import SimpleNamespace

    monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', '20')
    data, _ = owner(before=PAGE, hidden=0, after=0)
    query = CountingQuery(data)
    collection = query.collection
    probes = []

    def failed(**kwargs):
        probes.append(kwargs['timeout'])
        raise TimeoutError()

    def collections(name):
        ref = collection(name)
        if name == 'deleted_conversations':
            ref.select = lambda fields: SimpleNamespace(limit=lambda count: SimpleNamespace(stream=failed))
        return ref

    monkeypatch.setattr(query, 'collection', collections)
    monkeypatch.setattr(db, 'db', query)
    monkeypatch.setenv('OMI_LIST_PAGE_WALL_BUDGET_ENABLED', 'off')
    monkeypatch.setenv('ENCRYPTION_SECRET', 'synthetic-only')
    clock = iter((0, 11))
    monkeypatch.setattr(routes, 'time', SimpleNamespace(monotonic=lambda: next(clock)))
    caplog.set_level('INFO', logger=list_telemetry.logger.name)
    with pytest.raises(HTTPException) as error:
        call_route(routes, limit=PAGE)
    assert error.value.status_code == 503
    assert error.value.__cause__.budget_or_timeout
    assert probes == [4.0, 4.0]
    assert caplog.text.count('event=slow_home_first_page') == 1
    assert 'status=503' in caplog.text and 'marker_retries=1' in caplog.text


@pytest.mark.parametrize('limit', [50, 51])
def test_marker_refill_timeout_at_large_page_boundary(monkeypatch, routes, limit):
    data, visible = owner(before=2 * limit, hidden=0, after=0)
    query = CountingQuery(data)
    query.markers = {visible[0]}
    monkeypatch.setattr(db, 'db', query)
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"conversation_list_cursor":100}')
    read = query.get_all
    attempts = []

    def timeout(refs, **kwargs):
        if kwargs.get('field_paths') == ['id']:
            attempts.append([ref.id for ref in refs])
            raise DeadlineExceeded('marker refill')
        return read(refs, **kwargs)

    monkeypatch.setattr(query, 'get_all', timeout)
    if limit == 51:
        with pytest.raises(HTTPException) as error:
            call_route(routes, limit=limit)
        assert error.value.status_code == 429
        assert error.value.headers == {'Retry-After': '2'}
    else:
        body, response = call_route(routes, limit=limit)
        assert [row['id'] for row in body] == visible[1:limit]
        assert response.headers['X-Omi-List-Truncated'] == 'true'
        assert response.headers['X-Omi-Has-More'] == 'true'
        assert response.headers['X-Omi-Conversation-Page-Size'] == str(limit)
        monkeypatch.setattr(query, 'get_all', read)
        resumed, _ = call_route(routes, limit=limit, cursor=response.headers['X-Omi-Next-Cursor'])
        assert [row['id'] for row in resumed] == visible[limit:]
    assert attempts == [[visible[limit]], [visible[limit]]]


@pytest.mark.parametrize('mode', ['legacy', 'indexed'])
@pytest.mark.parametrize('recover', [True, False])
def test_later_marker_group_retries_before_any_page_is_returned(monkeypatch, routes, hybrid, mode, recover):
    from fastapi import HTTPException

    data, cutoff, visible = recent_owner(recent_visible=60, recent_hidden=0, tail_visible=5, tail_hidden=0)
    hybrid['cutoff'] = cutoff
    query = CountingQuery(data)
    query.markers = {visible[29], visible[30], visible[49]}
    collection = query.collection
    attempts = []

    def collections(name):
        ref = collection(name)
        if name != 'deleted_conversations':
            return ref
        where = ref.where

        def interrupted(*, filter):
            if filter.value[0].id == visible[30]:
                attempts.append(1)
                if not recover or len(attempts) == 1:
                    raise TimeoutError()
            return where(filter=filter)

        ref.where = interrupted
        return ref

    monkeypatch.setattr(query, 'collection', collections)
    monkeypatch.setattr(db, 'db', query)
    if recover:
        page, response = call_route(routes, request=home_request(mode), limit=PAGE)
        assert response.headers['X-Omi-Home-Page-Mode'] == mode
        assert [row['id'] for row in page] == [key for key in visible if key not in query.markers][:PAGE]
    else:
        with pytest.raises(HTTPException) as error:
            call_route(routes, request=home_request(mode), limit=PAGE)
        assert error.value.status_code == 503
    assert len(attempts) == 2


@pytest.mark.parametrize('mode', ['legacy', 'indexed'])
@pytest.mark.parametrize('failure', ['retry', 'timeout', 'budget', 'wall'])
@pytest.mark.parametrize('projection', ['full', 'compact', 'leading_gap'])
def test_marker_refill_resumes_after_last_verified_row(monkeypatch, routes, hybrid, mode, failure, projection):
    compact = projection != 'full'
    data, cutoff, visible = recent_owner(recent_visible=12, recent_hidden=0, tail_visible=0, tail_hidden=0)
    hybrid['cutoff'] = cutoff
    if compact:
        stamp_compact_rows(monkeypatch, data)
        data[0]['user_title'] = 'Edited title'
        if projection == 'leading_gap':
            data[0].pop(list_transcript.FIELD)
            data[0]['updated_at'] = data[0]['created_at']
    query = CountingQuery(data)
    monkeypatch.setattr(query, 'document', lambda key: query if key == 'u' else key)
    # The last row of the first window is hidden. Legacy refills through the
    # lean scout, indexed refills through the full query after a marker hit.
    if mode == 'legacy':
        data[3]['home_hidden'] = True
    query.markers = {visible[3], visible[4]}
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"conversation_list_cursor":100}')
    monkeypatch.setenv('OMI_LIST_PAGE_WALL_BUDGET_ENABLED', 'true')
    monkeypatch.setattr(db, 'db', query)
    entered, release, exited = Event(), Event(), Event()
    attempts = []
    read = query.get_all

    def slow_refill(refs, **kwargs):
        if kwargs.get('field_paths') == ['id'] and refs[0].id == visible[4]:
            attempts.append(kwargs['timeout'])
            if failure == 'wall':
                entered.set()
                release.wait(5)
                exited.set()
            elif failure == 'budget':
                page_budget.mark_exhausted('deadline')
            if failure != 'retry' or len(attempts) == 1:
                raise DeadlineExceeded('marker read timed out')
        return read(refs, **kwargs)

    if failure == 'wall':
        monkeypatch.setenv('OMI_LIST_READ_BUDGET_SECONDS', '1.0')
    if failure == 'budget':
        page_budget = budget()
        monkeypatch.setattr(routes, 'list_read_budget_for_request', lambda *args, **kwargs: page_budget)
    monkeypatch.setattr(query, 'get_all', slow_refill)
    try:
        body, response = call_route(routes, request=home_request(mode, compact=compact), limit=4)
        if failure == 'wall':
            assert entered.is_set() and not exited.is_set()
    finally:
        release.set()
        if entered.is_set():
            assert exited.wait(2)
    if compact:
        assert body[0]['structured']['title'] == 'Edited title'
        if projection == 'leading_gap':
            assert 'home_list_transcript_evidence' not in body[0]
        projected = body[1:] if projection == 'leading_gap' else body
        assert all(row['home_list_transcript_evidence']['has_owner_speech'] for row in projected)
        assert all('transcript_segments' not in row for row in projected)
    if mode == 'legacy':
        assert query.counts['hydrated'] > 0
    if failure == 'retry':
        assert len(attempts) == 2
        assert [row['id'] for row in body] == visible[:3] + visible[5:6]
        assert 'X-Omi-List-Truncated' not in response.headers
        return
    assert len(attempts) == (2 if failure == 'timeout' else 1)
    assert [row['id'] for row in body] == visible[:3]
    assert response.headers['X-Omi-Home-Page-Mode'] == mode
    assert response.headers['X-Omi-List-Truncated'] == 'true'
    assert response.headers['X-Omi-Has-More'] == 'true'
    assert response.headers['X-Omi-Conversation-Page-Size'] == '3'
    monkeypatch.setattr(query, 'get_all', read)
    if failure == 'budget':
        page_budget = budget()
    reads = []
    query.on_read = lambda row: reads.append(row['id'])
    resumed, _ = call_route(
        routes, request=home_request(mode, compact=compact), limit=4, cursor=response.headers['X-Omi-Next-Cursor']
    )
    assert reads[0] == visible[3]
    assert [row['id'] for row in resumed] == visible[5:9]


@pytest.mark.parametrize('mode', ['legacy', 'indexed'])
@pytest.mark.parametrize('compact', [True, False])
def test_standard_home_marker_deadline_after_leading_gap(monkeypatch, routes, hybrid, mode, compact):
    data, hybrid['cutoff'], visible = recent_owner(recent_visible=60, recent_hidden=0, tail_visible=0, tail_hidden=0)
    stamp_compact_rows(monkeypatch, data)
    data[0].pop(list_transcript.FIELD)
    data[0]['updated_at'] = data[0]['created_at']
    query = CountingQuery(data)
    query.markers = {visible[1], visible[50]}
    monkeypatch.setattr(query, 'document', lambda key: query if key == 'u' else key)
    monkeypatch.setattr(db, 'db', query)
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"conversation_list_cursor":100}')
    monkeypatch.setenv('OMI_LIST_PAGE_WALL_BUDGET_ENABLED', 'true')
    meter = ListReadBudget(deadline_monotonic=24, started_monotonic=0, clock=lambda: 22.5)
    monkeypatch.setattr(routes, 'list_read_budget_for_request', lambda *a, **k: meter)
    collection = query.collection
    attempts = []

    def collections(name):
        ref = collection(name)
        if name == 'deleted_conversations':
            where = ref.where

            def interrupted(*, filter):
                if filter.value[0].id == visible[50]:
                    attempts.append(1)
                    raise DeadlineExceeded('marker refill')
                return where(filter=filter)

            ref.where = interrupted
        return ref

    monkeypatch.setattr(query, 'collection', collections)
    request = home_request(mode, compact=compact)
    if not compact:
        with pytest.raises(HTTPException) as error:
            call_route(routes, request=request, limit=50)
        assert error.value.status_code == 503
    else:
        body, response = call_route(routes, request=request, limit=50)
        assert [row['id'] for row in body] == visible[:1] + visible[2:50]
        assert 'home_list_transcript_evidence' not in body[0]
        assert response.headers['X-Omi-List-Truncated'] == 'true'
        assert response.headers['X-Omi-Has-More'] == 'true'
        assert response.headers['X-Omi-Conversation-Page-Size'] == '50'
        monkeypatch.setattr(query, 'collection', collection)
        monkeypatch.setattr(routes, 'list_read_budget_for_request', lambda *a, **k: budget())
        resumed, _ = call_route(routes, request=request, limit=50, cursor=response.headers['X-Omi-Next-Cursor'])
        assert [row['id'] for row in resumed] == visible[51:]
    assert len(attempts) == 2
    assert meter.used_deadline_queries and meter.truncated


@pytest.mark.parametrize(
    'case', ['read', 'finish', 'empty_finish', 'noncompact', 'uncertified', 'unindexed', 'offset', 'marker_error']
)
def test_standard_home_wall_deadline_during_hidden_run_refill(monkeypatch, routes, caplog, case):
    data, visible = owner(before=5, hidden=150, after=60)
    stamp_compact_rows(monkeypatch, data, certified=case != 'uncertified')
    if case == 'unindexed':
        monkeypatch.setenv('OMI_INDEXED_LIST_READS_ENABLED', 'false')
    monkeypatch.delenv(list_transcript.PERCENT_ENV, raising=False)
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"conversation_list_cursor":100}')
    monkeypatch.setenv('OMI_LIST_PAGE_WALL_BUDGET_ENABLED', 'true')
    query = CountingQuery(data)
    query.markers = {visible[1], visible[5]}
    monkeypatch.setattr(db, 'db', query)
    now = 0
    meter = ListReadBudget(deadline_monotonic=24, started_monotonic=0, clock=lambda: now)
    monkeypatch.setattr(routes, 'time', SimpleNamespace(monotonic=lambda: now))
    monkeypatch.setattr(routes, 'list_read_budget_for_request', lambda *a, **kw: meter)

    def scan(row):
        nonlocal now
        if row['id'] == visible[5]:
            now = 22.5

    query.on_read = scan
    collection = query.collection

    markers = collection('deleted_conversations')
    where = markers.where

    def check(*, filter):
        nonlocal now
        if filter.value[0].id == visible[5]:
            if case == 'marker_error':
                raise RuntimeError('marker failure')
            now = 24
        return where(filter=filter)

    def redact(batch):
        nonlocal now
        row = batch[0]
        if case == 'empty_finish' or (case == 'finish' and row['id'] == visible[3]):
            now = 26
        row['structured']['title'] = 'Redacted'

    markers.where = check
    monkeypatch.setattr(
        query, 'collection', lambda name: markers if name == 'deleted_conversations' else collection(name)
    )
    monkeypatch.setattr(routes, 'redact_conversations_for_list', redact)
    request = home_request('legacy', compact=case != 'noncompact')
    if case not in {'read', 'finish'}:
        with pytest.raises(HTTPException) as error:
            call_route(routes, request=request, offset=1 if case == 'offset' else 0)
        assert error.value.status_code == 503
        assert meter.used_deadline_queries
        assert 'conversation_list_wall_marker_prefix' not in caplog.text
        return

    body, response = call_route(routes, request=request)
    assert meter.used_deadline_queries and meter.exhaustion_reason == 'deadline'
    end = 3 if case == 'finish' else 5
    assert [row['id'] for row in body] == visible[:1] + visible[2:end]
    assert all(row['structured']['title'] == 'Redacted' for row in body)
    assert response.status_code == 200
    assert f'conversation_list_wall_marker_prefix rows={len(body)}' in caplog.text
    assert response.headers['X-Omi-List-Truncated'] == 'true'
    assert response.headers['X-Omi-Has-More'] == 'true'
    assert response.headers['X-Omi-Conversation-Page-Size'] == str(end)
    monkeypatch.setattr(query, 'collection', collection)
    query.on_read = None
    monkeypatch.setattr(routes, 'list_read_budget_for_request', lambda *a, **kw: budget())
    resumed, _ = call_route(routes, request=request, cursor=response.headers['X-Omi-Next-Cursor'])
    assert [row['id'] for row in resumed] == [key for key in visible[end:] if key not in query.markers][:PAGE]


@pytest.mark.parametrize('case', ['source', 'source_timeout', 'source_no_documents', 'claims', 'marker_failure'])
def test_standard_home_wall_deadline_rechecks_disclosure(monkeypatch, routes, case):
    data, visible = owner(before=2, hidden=0, after=0)
    stamp_compact_rows(monkeypatch, data)
    source = case.startswith('source')
    if source:
        data[0].update(v3_recording_ids=['recording'], has_sync_speech=False, has_sync_speech_revision=None)
    else:
        data[0]['claims'] = [{'conversation_id': 'claimant'}]
    monkeypatch.setenv('OMI_LIST_PAGE_WALL_BUDGET_ENABLED', 'true')
    monkeypatch.setattr(db, 'db', CountingQuery(data))
    now = 0
    meter = ListReadBudget(deadline_monotonic=24, started_monotonic=0, clock=lambda: now)
    monkeypatch.setattr(routes, 'time', SimpleNamespace(monotonic=lambda: now))
    monkeypatch.setattr(routes, 'list_read_budget_for_request', lambda *a, **kw: meter)
    read = db.get_conversations_without_photos

    def expire(*args, **kwargs):
        nonlocal now
        result = read(*args, **kwargs)
        if case == 'source_no_documents':
            meter.set_document_limit(meter.docs_scanned)
        meter.used_deadline_queries = True
        now = 24.5  # Only 1.5 seconds remain before the absolute finish deadline.
        return result

    monkeypatch.setattr(db, 'get_conversations_without_photos', expire)
    client = CountingQuery([])
    timeouts = []

    def disclose(refs, *, timeout, **kwargs):
        timeouts.append(timeout)
        if case == 'source_timeout':
            raise DeadlineExceeded('source')
        if case == 'marker_failure':
            raise RuntimeError('marker failure')
        if source:
            return [SimpleNamespace(id='recording', exists=True, to_dict=lambda: {'recording': True})]
        return [SimpleNamespace(id='claimant', exists=False)]

    monkeypatch.setattr(client, 'get_all', disclose)
    media = routes.media_disclosure
    monkeypatch.setattr(media, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(media, 'deleted_ids', partial(media.deleted_ids, client=client))
    request = home_request('legacy', compact=True)
    if case in {'source_timeout', 'source_no_documents', 'marker_failure'}:
        with pytest.raises(HTTPException) as error:
            call_route(routes, request=request)
        assert error.value.status_code == 503
    else:
        body, response = call_route(routes, request=request)
        assert response.status_code == 200
        assert response.headers['X-Omi-List-Truncated'] == 'true'
        assert [row['id'] for row in body] == visible
    if case == 'source_no_documents':
        assert not timeouts
    else:
        assert timeouts and all(0 < timeout <= 1.5 for timeout in timeouts)
    assert meter.exhaustion_reason == 'deadline'


def test_incomplete_marker_response_in_indexed_tail_still_fails_closed(monkeypatch, routes, hybrid):
    data, cutoff, visible = recent_owner(recent_visible=2, recent_hidden=0, tail_visible=4, tail_hidden=0)
    hybrid['cutoff'] = cutoff
    query = CountingQuery(data)
    read = query.get_all

    def incomplete_tail(refs, **kwargs):
        return [] if refs[0].id == visible[2] else read(refs, **kwargs)

    monkeypatch.setattr(query, 'get_all', incomplete_tail)
    monkeypatch.setattr(db, 'db', query)
    with pytest.raises(HTTPException) as error:
        call_route(routes, request=home_request('indexed'), limit=4)
    assert error.value.status_code == 503
    assert query.marker_batches == [visible[:2]]


def test_slow_first_window_checks_candidates_before_stream_stalls(monkeypatch, routes):
    data, visible = owner(before=4, hidden=0, after=0)
    query = CountingQuery(data)
    now = [0.0]
    page_budget = ListReadBudget(deadline_monotonic=24, clock=lambda: now[0])
    monkeypatch.setattr(routes, 'list_read_budget_for_request', lambda *args, **kwargs: page_budget)
    monkeypatch.setattr(db, 'db', query)

    def slow_stream(row):
        now[0] += 3 if row['id'] == visible[0] else 22

    query.on_read = slow_stream
    body, response = call_route(routes, limit=4)
    assert query.marker_batches == [visible[:1]]
    assert [row['id'] for row in body] == visible[:1]
    assert response.headers['X-Omi-List-Truncated'] == 'true'
    assert response.headers['X-Omi-Has-More'] == 'true'
    assert response.headers['X-Omi-Conversation-Page-Size'] == '1'


@pytest.mark.parametrize('transcript_seconds', [None, 1.5])
def test_marker_timeout_recomputed_after_probe_and_retry(monkeypatch, transcript_seconds):
    now = [0.0]
    deadline = SimpleNamespace(remaining=lambda: transcript_seconds - now[0]) if transcript_seconds else None
    page_budget = ListReadBudget(deadline_monotonic=6, clock=lambda: now[0])
    query = CountingQuery([])
    markers = query.collection('deleted_conversations')
    collection = query.collection
    monkeypatch.setattr(
        query, 'collection', lambda name: markers if name == 'deleted_conversations' else collection(name)
    )
    timeouts = []

    def probe(**kwargs):
        timeouts.append(kwargs['timeout'])
        now[0] += 1.0 if deadline else 2.5
        return [object()]

    def check(**kwargs):
        timeouts.append(kwargs['timeout'])
        if len(timeouts) == 2:
            now[0] += 0.25 if deadline else kwargs['timeout']
            raise DeadlineExceeded('first attempt')
        return [SimpleNamespace(id='4')]

    markers.select = lambda fields: SimpleNamespace(limit=lambda count: SimpleNamespace(stream=probe))
    markers.where = lambda **kwargs: SimpleNamespace(select=lambda fields: SimpleNamespace(stream=check))
    deleted = db.conversation_markers.deleted_ids(
        'u', map(str, range(10)), client=query, budget=page_budget, read_deadline=deadline, timeout_limit=4.0
    )
    assert deleted == {'4'}
    if deadline:
        assert timeouts == [1.5, 0.5, 0.25]
    else:
        assert 2 < timeouts[0] < 6
        assert 0 < timeouts[2] < timeouts[1] <= 3.5 / 2
    assert not page_budget.visibility_pending


@pytest.mark.parametrize('remaining', [0, 0.01])
def test_no_marker_rpc_without_time_to_verify(monkeypatch, routes, remaining):
    data, _ = owner(before=1, hidden=0, after=0)
    query = CountingQuery(data)
    now = [0.0]
    page_budget = ListReadBudget(deadline_monotonic=24, clock=lambda: now[0])
    monkeypatch.setattr(routes, 'list_read_budget_for_request', lambda *args, **kwargs: page_budget)
    monkeypatch.setattr(db, 'db', query)
    original = db.conversation_markers.deleted_ids

    def late_check(*args, **kwargs):
        now[0] = 24 - remaining
        return original(*args, **kwargs)

    monkeypatch.setattr(db.conversation_markers, 'deleted_ids', late_check)
    with pytest.raises(HTTPException) as error:
        call_route(routes, limit=1)
    assert error.value.status_code == 503
    assert not query.marker_batches


@pytest.mark.parametrize('mode', ['legacy', 'indexed'])
def test_compact_first_marker_timeout_is_unavailable(monkeypatch, routes, hybrid, mode):
    data, hybrid['cutoff'], _ = recent_owner(recent_visible=6, recent_hidden=0, tail_visible=0, tail_hidden=0)
    stamp_compact_rows(monkeypatch, data)
    query = CountingQuery(data)
    attempts = []

    def timeout(refs, **kwargs):
        attempts.append(kwargs['field_paths'])
        raise DeadlineExceeded('marker read')

    monkeypatch.setattr(query, 'get_all', timeout)
    monkeypatch.setattr(db, 'db', query)
    with pytest.raises(HTTPException) as error:
        call_route(routes, request=home_request(mode, compact=True), limit=4)
    assert error.value.status_code == 503
    assert attempts == [['id'], ['id']]
    assert query.counts['lean'] == 4


@pytest.mark.parametrize('mode', ['legacy', 'indexed'])
@pytest.mark.parametrize('failure', ['marker', 'hydration', 'replay', 'leading_replay', 'success'])
def test_compact_prefix_stops_at_hydration_gap(monkeypatch, routes, hybrid, mode, failure):
    data, hybrid['cutoff'], visible = recent_owner(recent_visible=8, recent_hidden=0, tail_visible=0, tail_hidden=0)
    stamp_compact_rows(monkeypatch, data)
    gap = 0 if failure == 'leading_replay' else 1
    data[gap].pop(list_transcript.FIELD)
    data[gap]['updated_at'] = data[gap]['created_at']
    query = CountingQuery(data)
    query.markers = {visible[3]}
    monkeypatch.setattr(db, 'db', query)
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"conversation_list_cursor":100}')
    monkeypatch.setattr(query, 'document', lambda key: query if key == 'u' else key)
    read = query.get_all

    def read_or_fail(refs, **kwargs):
        if kwargs.get('field_paths') == ['id']:
            if failure == 'marker' and refs[0].id == visible[4]:
                raise DeadlineExceeded('marker refill')
        elif refs == [visible[gap]]:
            if failure == 'hydration':
                raise DeadlineExceeded('hydration')
            if failure in {'replay', 'leading_replay'}:
                # Force a full replay with a different first row.
                query.markers.add(visible[0])
                return []
        return read(refs, **kwargs)

    monkeypatch.setattr(query, 'get_all', read_or_fail)
    body, response = call_route(routes, request=home_request(mode, compact=True), limit=4)
    if failure in {'success', 'replay', 'leading_replay'}:
        assert [row['id'] for row in body] == [key for key in visible if key not in query.markers][:4]
        assert 'X-Omi-List-Truncated' not in response.headers
        assert ('home_list_transcript_evidence' in body[0]) == (failure == 'success')
        return
    assert [row['id'] for row in body] == visible[:1]
    assert body[0]['home_list_transcript_evidence']['has_owner_speech']
    assert response.headers['X-Omi-List-Truncated'] == 'true'
    assert response.headers['X-Omi-Has-More'] == 'true'
    assert response.headers['X-Omi-Conversation-Page-Size'] == '1'
    monkeypatch.setattr(query, 'get_all', read)
    resumed, _ = call_route(
        routes, request=home_request(mode, compact=True), limit=4, cursor=response.headers['X-Omi-Next-Cursor']
    )
    assert [row['id'] for row in resumed] == [visible[1], visible[2], visible[4], visible[5]]


@pytest.mark.parametrize('limit', [50, 51])
def test_compact_leading_gap_keeps_later_hydration_batched(monkeypatch, routes, hybrid, limit):
    data, hybrid['cutoff'], visible = recent_owner(recent_visible=limit, recent_hidden=0, tail_visible=0, tail_hidden=0)
    stamp_compact_rows(monkeypatch, data)
    for row in data[:3]:
        row.pop(list_transcript.FIELD)
        row['updated_at'] = row['created_at']
    query = CountingQuery(data)
    monkeypatch.setattr(db, 'db', query)
    monkeypatch.setattr(query, 'document', lambda key: query if key == 'u' else key)
    batches = []
    read = query.get_all

    def track_hydration(refs, **kwargs):
        if not kwargs.get('field_paths'):
            batches.append(list(refs))
        return read(refs, **kwargs)

    monkeypatch.setattr(query, 'get_all', track_hydration)
    body, response = call_route(routes, request=home_request('legacy', compact=True), limit=limit)
    assert [row['id'] for row in body] == visible
    assert 'X-Omi-List-Truncated' not in response.headers
    assert batches == ([visible[:1], visible[1:3]] if limit == 50 else [visible[:3]])


def test_compact_tail_replay_preserves_indexed_prefix_once(monkeypatch, routes, hybrid):
    data, hybrid['cutoff'], visible = recent_owner(recent_visible=2, recent_hidden=0, tail_visible=6, tail_hidden=0)
    stamp_compact_rows(monkeypatch, data)
    # The second tail row has neither evidence nor a revision for hydration.
    data[3].pop(list_transcript.FIELD)
    query = CountingQuery(data)
    monkeypatch.setattr(db, 'db', query)
    monkeypatch.setattr(query, 'document', lambda key: query if key == 'u' else key)
    body, response = call_route(routes, request=home_request('indexed', compact=True), limit=4)
    assert [row['id'] for row in body] == visible[:4]
    assert ['home_list_transcript_evidence' in row for row in body] == [True, True, False, False]
    assert response.headers['X-Omi-Conversation-Page-Size'] == '4'
    assert 'X-Omi-List-Truncated' not in response.headers
    resumed, _ = call_route(
        routes, request=home_request('indexed', compact=True), limit=4, cursor=response.headers['X-Omi-Next-Cursor']
    )
    assert [row['id'] for row in resumed] == visible[4:]


@pytest.mark.parametrize(
    'size,scan_seconds,hidden,slow_batch,upper_bound',
    [
        (100, 22.6, 0, False, 24),
        (200, 21.4, 0, False, 24),
        (50, 18.8, 315, False, 21),
        (50, 22.6, 300, False, 24),
        (50, 22, 300, True, 24),
        (50, 22.4, 300, True, None),
    ],
)
def test_large_page_verification_fits_slow_stream(
    monkeypatch, routes, size, scan_seconds, hidden, slow_batch, upper_bound
):
    from utils.other.list_budget import ListReadBudget

    from types import SimpleNamespace

    candidates = size if slow_batch else size + 2
    data, visible = owner(before=0, hidden=hidden, after=candidates)
    query = CountingQuery(data)
    query.markers.update({'unrelated'} if slow_batch else {visible[2], visible[size - 2]})
    elapsed = 0.0
    meter = ListReadBudget(deadline_monotonic=24, started_monotonic=0, clock=lambda: elapsed)

    def delay(_):
        nonlocal elapsed
        elapsed += scan_seconds / (candidates + hidden)

    # A BatchGet can be slower than two grouped queries. Include the row
    # preparation cost so that an incomplete response cannot pass the test.
    if slow_batch:
        prepare = db.prepare_conversation_for_read

        def delayed_prepare(*args, **kwargs):
            nonlocal elapsed
            elapsed += 0.0201
            return prepare(*args, **kwargs)

        monkeypatch.setattr(db, 'prepare_conversation_for_read', delayed_prepare)

    def latency(fn, batch=False):
        seconds = (0.6 if batch else 0.1) if slow_batch else 0.253

        def timed(*args, **kwargs):
            nonlocal elapsed
            if kwargs['timeout'] < seconds:
                raise TimeoutError()
            elapsed += seconds
            return fn(*args, **kwargs)

        return timed

    def collections(name):
        ref = CountingQuery.collection(query, name)
        if name == 'deleted_conversations':
            original = ref.where

            def where(*, filter):
                result = original(filter=filter).select([])
                result.stream = latency(result.stream)
                return SimpleNamespace(select=lambda fields: result)

            ref.where = where
            probe = ref.select([]).limit(1)
            probe.stream = latency(probe.stream)
            ref.select = lambda fields: SimpleNamespace(limit=lambda count: probe)
        return ref

    monkeypatch.setattr(query, 'collection', collections)
    monkeypatch.setattr(query, 'get_all', latency(query.get_all, batch=True))
    monkeypatch.setattr(query, 'on_read', delay)
    monkeypatch.setattr(db, 'db', query)
    monkeypatch.setattr(routes, 'list_read_budget_for_request', lambda *a, **k: meter)
    if upper_bound is None:
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as error:
            call_route(routes, limit=size)
        assert error.value.status_code == 503
        return
    page, response = call_route(routes, limit=size, statuses='processing,completed' if hidden else '')
    assert [r['id'] for r in page] == [key for key in visible if key not in query.markers]
    assert elapsed < upper_bound
    assert 'X-Omi-List-Truncated' not in response.headers


@pytest.mark.parametrize('timeout', [False, True])
def test_large_page_rechecks_deadline_after_slow_probe(monkeypatch, timeout):
    elapsed = 0.0
    meter = ListReadBudget(deadline_monotonic=3.0, clock=lambda: elapsed)
    meter.large_conversation_page = True
    keys = [str(i) for i in range(100)]
    query = CountingQuery([])
    query.markers = {keys[0], keys[-1]}
    markers = query.collection('deleted_conversations')
    collection, get_all = query.collection, query.get_all

    def probe(**kwargs):
        nonlocal elapsed
        elapsed += kwargs['timeout']
        if timeout:
            raise DeadlineExceeded('probe')
        return [object()]

    def batch(refs, **kwargs):
        assert 0 < kwargs['timeout'] <= meter.remaining_seconds / 2
        return get_all(refs, **kwargs)

    markers.select = lambda fields: SimpleNamespace(limit=lambda count: SimpleNamespace(stream=probe))
    monkeypatch.setattr(
        query, 'collection', lambda name: markers if name == 'deleted_conversations' else collection(name)
    )
    monkeypatch.setattr(query, 'get_all', batch)
    assert db.conversation_markers.deleted_ids('u', keys, client=query, budget=meter) == query.markers
    assert query.marker_batches == [keys]
    assert meter.docs_scanned == 101 and not meter.visibility_pending


@pytest.mark.parametrize('compact', [False, True])
@pytest.mark.parametrize('use_cursor', [False, True])
@pytest.mark.parametrize('failure', ['first', 'later', 'refill', 'documents', 'incomplete'])
@pytest.mark.parametrize('resume', [False, True])
def test_large_history_page_retry_or_resume(monkeypatch, routes, compact, use_cursor, failure, resume):
    data, visible = owner(before=205, hidden=0, after=0)
    if compact:
        stamp_compact_rows(monkeypatch, data)
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"conversation_list_cursor":100}')
    query = CountingQuery(data)
    monkeypatch.setattr(db, 'db', query)
    params = dict(
        request=home_request('legacy', compact=compact, resume=resume),
        limit=100,
        statuses='completed',
        start_date=data[-1]['created_at'],
    )
    if use_cursor:
        _, first = call_route(routes, **params)
        params.update(cursor=first.headers['X-Omi-Next-Cursor'], offset=1900)
    else:
        params.update(offset=100)

    # One deletion before the second group, one in the failed group. Both
    # must be excluded and refilled before the indexer can accept the page.
    query.markers = {visible[101], visible[134]}
    collection, get_all = query.collection, query.get_all
    batches = []

    def collections(name):
        ref = collection(name)
        if name == 'deleted_conversations':
            where = ref.where

            def interrupted(*, filter):
                key = filter.value[0].id
                if failure == 'first' and key == visible[100]:
                    raise DeadlineExceeded('first group')
                if failure in {'later', 'incomplete'} and key == visible[130]:
                    raise TimeoutError()
                return where(filter=filter)

            ref.where = interrupted
        return ref

    def batch_read(refs, **kwargs):
        assert kwargs['field_paths'] == ['id']
        batches.append([ref.id for ref in refs])
        if failure in {'first', 'refill'}:
            raise DeadlineExceeded('batch')
        snapshots = list(get_all(refs, **kwargs))
        if failure == 'incomplete':
            return [doc for doc in snapshots if doc.id != visible[134]]
        return snapshots

    with monkeypatch.context() as fault:
        fault.setattr(query, 'collection', collections)
        fault.setattr(query, 'get_all', batch_read)
        if failure == 'documents':
            # The query and the first marker group fit, the second does not.
            fault.setenv('OMI_LIST_READ_MAX_DOCUMENTS', str(140 if use_cursor else 240))
        if failure == 'later':
            page, response = call_route(routes, **params)
            assert batches == [visible[130:200], visible[200:202]]
        elif resume and failure == 'refill':
            page, response = call_route(routes, **params)
            assert batches == [visible[200:202]] * 2
            assert [row['id'] for row in page] == [key for key in visible[100:200] if key not in query.markers]
            assert response.headers['X-Omi-List-Truncated'] == 'true'
            assert response.headers['X-Omi-Has-More'] == 'true'
            assert response.headers['X-Omi-Conversation-Page-Size'] == '100'
            params.update(cursor=response.headers['X-Omi-Next-Cursor'] if use_cursor else None, offset=200)
        else:
            with pytest.raises(HTTPException) as error:
                call_route(routes, **params)
            if failure == 'incomplete':
                assert error.value.status_code == 503
                assert batches == [visible[130:200]]
                return
            assert error.value.status_code == 429
            assert error.value.headers == {'Retry-After': '2'}
            if failure == 'refill':
                assert batches == [visible[200:202]] * 2
            elif failure == 'first':
                assert batches == [visible[100:200]]
            else:
                assert not batches

    if resume and failure == 'refill':
        query.markers.add(visible[200])
        tail, response = call_route(routes, **params)
        assert [row['id'] for row in tail] == visible[201:]
        assert response.headers['X-Omi-Has-More'] == 'false'
        return
    if failure != 'later':
        page, response = call_route(routes, **params)
    assert [row['id'] for row in page] == [key for key in visible[100:202] if key not in query.markers]
    assert ('home_list_transcript_evidence' in page[0]) == compact
    assert response.headers['X-Omi-Conversation-Page-Size'] == '102'
    assert 'X-Omi-List-Truncated' not in response.headers
    params.update(cursor=response.headers['X-Omi-Next-Cursor'] if use_cursor else None, offset=202)
    tail, response = call_route(routes, **params)
    assert [row['id'] for row in tail] == visible[202:]
    assert response.headers['X-Omi-Has-More'] == 'false'


@pytest.mark.parametrize('size', [100, 200])
def test_large_page_never_publishes_a_timed_out_prefix(monkeypatch, routes, size):
    from fastapi import HTTPException
    from utils.other.list_budget import ListReadBudget

    data, visible = owner(before=size, hidden=0, after=0)
    query = CountingQuery(data)
    elapsed = 0.0
    meter = ListReadBudget(deadline_monotonic=24, started_monotonic=0, clock=lambda: elapsed)
    prepare = db.prepare_conversation_for_read

    def stall(row, *args, **kwargs):
        nonlocal elapsed
        if row['id'] == visible[2]:
            elapsed = 24.1
        return prepare(row, *args, **kwargs)

    monkeypatch.setattr(db, 'db', query)
    monkeypatch.setattr(db, 'prepare_conversation_for_read', stall)
    monkeypatch.setattr(routes, 'list_read_budget_for_request', lambda *a, **k: meter)
    with pytest.raises(HTTPException) as error:
        call_route(routes, limit=size)
    assert error.value.status_code == 429
    assert error.value.headers == {'Retry-After': '2'}


@pytest.mark.parametrize('limit', [50, 100, 200])
@pytest.mark.parametrize('more', [True, False])
def test_large_page_requires_confirmed_end_for_short_success(monkeypatch, routes, limit, more):
    from fastapi import HTTPException

    cap = db._HIDDEN_ROW_PAGE_SKIP_CAP * (2 if limit > 50 else 1)
    data, visible = owner(before=limit - 1, hidden=cap if more else 0, after=2 if more else 0)
    monkeypatch.setattr(db, 'db', CountingQuery(data))
    if more and limit > 50:
        with pytest.raises(HTTPException) as error:
            call_route(routes, limit=limit)
        assert error.value.status_code == 429
        assert error.value.headers == {'Retry-After': '2'}
    else:
        result, response = call_route(routes, limit=limit)
        assert [r['id'] for r in result] == visible[: limit - 1]
        assert response.headers['X-Omi-Has-More'] == str(more).lower()


@pytest.mark.parametrize('compact', [False, True])
@pytest.mark.parametrize('use_cursor', [False, True])
@pytest.mark.parametrize('before', [0, 3])
def test_large_history_hidden_run_completes_or_resumes(monkeypatch, routes, compact, use_cursor, before):
    cap = db._HIDDEN_ROW_PAGE_SKIP_CAP
    data, visible = owner(before=before, hidden=cap + 1, after=105, reason='recording')
    if compact:
        stamp_compact_rows(monkeypatch, data)
    if use_cursor:
        monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"conversation_list_cursor":100}')
    query = CountingQuery(data)
    query.markers.add(visible[before])
    monkeypatch.setattr(db, 'db', query)
    params = dict(limit=100, statuses='completed', start_date=data[-1]['created_at'])
    expected = [key for key in visible if key not in query.markers]
    full, response = call_route(routes, request=home_request('legacy', compact=compact), **params)
    assert [row['id'] for row in full] == expected[:100]
    assert 'X-Omi-List-Truncated' not in response.headers

    params['request'] = home_request('legacy', compact=compact, resume=True)
    prefix, response = call_route(routes, **params)
    assert [row['id'] for row in prefix] == visible[:before]
    assert response.headers['X-Omi-List-Truncated'] == 'true'
    assert response.headers['X-Omi-Has-More'] == 'true'
    advance = int(response.headers['X-Omi-Conversation-Page-Size'])
    assert advance == before + cap
    continuation = dict(cursor=response.headers['X-Omi-Next-Cursor']) if use_cursor else dict(offset=advance)
    page, _ = call_route(routes, **params, **continuation)
    assert [row['id'] for row in page] == expected[before : before + 100]


def test_standard_page_retains_storage_advance_at_hidden_cap_near_deadline(monkeypatch, routes):
    from utils.other.list_budget import ListReadBudget

    data, visible = owner(before=49, hidden=db._HIDDEN_ROW_PAGE_SKIP_CAP, after=2)
    meter = ListReadBudget(deadline_monotonic=24, started_monotonic=0, clock=lambda: 22.5)
    monkeypatch.setattr(db, 'db', CountingQuery(data))
    monkeypatch.setattr(routes, 'list_read_budget_for_request', lambda *a, **k: meter)
    page, response = call_route(routes, limit=50)
    assert meter.used_deadline_queries and not meter.truncated
    assert [row['id'] for row in page] == visible[:49]
    assert response.headers['X-Omi-Has-More'] == 'true'
    assert int(response.headers['X-Omi-Conversation-Page-Size']) == 49 + db._HIDDEN_ROW_PAGE_SKIP_CAP


def test_slow_lock_failure_keeps_existing_status_and_detail(monkeypatch, routes, caplog):
    def unavailable(*args):
        raise routes._PaidLockRecoveryUnavailable()

    monkeypatch.setenv('OMI_LIST_PAGE_WALL_BUDGET_ENABLED', 'off')
    monkeypatch.setenv('ENCRYPTION_SECRET', 'synthetic-only')
    monkeypatch.setenv('CONVERSATIONS_LIST_LOCK_HEAL', 'off')
    monkeypatch.setattr(routes, '_heal_locked_conversations_if_eligible', unavailable)
    monkeypatch.setattr(db, 'db', CountingQuery([]))
    clock = iter((0, 11, 12))
    monkeypatch.setattr(routes, 'time', SimpleNamespace(monotonic=lambda: next(clock)))
    caplog.set_level('INFO', logger=list_telemetry.logger.name)
    with pytest.raises(routes._PaidLockRecoveryUnavailable) as error:
        call_route(routes)
    assert error.value.status_code == 503
    assert error.value.detail == 'Saved conversation access could not be restored. Please retry.'
    assert caplog.text.count('total_ms=12000 status=503') == 1
