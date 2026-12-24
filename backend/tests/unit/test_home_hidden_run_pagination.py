"""Home pagination across long runs of hidden rows (v3 smell audit F1/F2, 2026-11-18).

Synthetic data only. A v3 owner's indexed Home query (``discarded == False``)
still matches ``home_hidden`` windows and recordings; readers hide them. The
page fill must count only hidden rows against its cap, and report the storage
advance so released apps (which add ``X-Omi-Conversation-Page-Size`` to their
offset and stop below the page size) page past a hidden run.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import re
from threading import Event
from types import SimpleNamespace

import pytest
from fastapi import Request, Response

from database import conversations as db
from database import home_visibility_index
from tests.unit.test_fsr_wq4_cursor import CountingQuery, budget, rows
from utils.conversations import list_telemetry
from utils.home_feed import list_transcript
from utils.other import list_budget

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
        r'event=slow_home_first_page utc_day=2026-12-23 owner_alias=[0-9a-f]{32} hidden=0 scan_ms=\d+ marker_ms=0 total_ms=11000 status=200 read_queue_ms=0 finish_queue_ms=0 read_count=0 longest_ms=0 marker_retries=0 omitted=0 reads=-',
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


def home_request(mode, *, compact=False):
    headers = [(b'x-omi-home-page-mode', mode.encode())]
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


def test_cursor_from_another_cutoff_or_tampered_restarts_at_page_one(monkeypatch, routes, hybrid):
    data, cutoff, legacy = recent_owner(recent_visible=80, recent_hidden=0, tail_visible=80, tail_hidden=0)
    hybrid['cutoff'] = cutoff
    monkeypatch.setattr(db, 'db', CountingQuery(data))
    _, response = call_route(routes, request=home_request('auto'))
    issued = response.headers['X-Omi-Next-Cursor']

    hybrid['cutoff'] = data[10]['created_at']
    for token in (issued, issued[:-2] + 'xx', 'not-a-cursor'):
        body, response = call_route(routes, request=home_request('indexed'), cursor=token, offset=PAGE)
        assert [row['id'] for row in body] == legacy[:PAGE]
        assert response.headers['X-Omi-Home-Page-Mode'] == 'legacy'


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


def test_marker_probe_error_retries_then_refuses_page(monkeypatch, routes, caplog):
    from fastapi import HTTPException
    from types import SimpleNamespace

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
        call_route(routes)
    assert error.value.status_code == 503
    assert len(probes) == 2
    assert 'status=503' in caplog.text and 'marker_retries=1' in caplog.text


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
    assert error.value.status_code == 503


@pytest.mark.parametrize('limit', [50, 100, 200])
@pytest.mark.parametrize('more', [True, False])
def test_large_page_requires_confirmed_end_for_short_success(monkeypatch, routes, limit, more):
    from fastapi import HTTPException

    data, visible = owner(before=limit - 1, hidden=db._HIDDEN_ROW_PAGE_SKIP_CAP if more else 0, after=2 if more else 0)
    monkeypatch.setattr(db, 'db', CountingQuery(data))
    if more and limit > 50:
        with pytest.raises(HTTPException) as error:
            call_route(routes, limit=limit)
        assert error.value.status_code == 503
    else:
        result, response = call_route(routes, limit=limit)
        assert [r['id'] for r in result] == visible[: limit - 1]
        assert response.headers['X-Omi-Has-More'] == str(more).lower()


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
