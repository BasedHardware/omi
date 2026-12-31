"""Home pagination across long runs of hidden rows (v3 smell audit F1/F2, 2026-11-18).

Synthetic data only. A v3 owner's indexed Home query (``discarded == False``)
still matches ``home_hidden`` windows and recordings; readers hide them. The
page fill must count only hidden rows against its cap, and report the storage
advance so released apps (which add ``X-Omi-Conversation-Page-Size`` to their
offset and stop below the page size) page past a hidden run.
"""

from types import SimpleNamespace

import pytest
from google.api_core.exceptions import DeadlineExceeded

from database import conversations as db
from database import home_visibility_index
from tests.unit.test_fsr_wq4_cursor import CountingQuery, budget, rows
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


home_audit = home_visibility_index.audit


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


def test_markers_preserve_discarded_visible_offsets(monkeypatch):
    data, visible = owner(before=8, hidden=0, after=0)
    query = CountingQuery(data)
    query.markers = {visible[0], visible[2]}
    monkeypatch.setattr(db, 'db', query)
    info = {}
    result = db.get_conversations_without_photos('u', limit=2, offset=1, include_discarded=True, cursor_page=info)
    assert [row['id'] for row in result] == visible[3:5]
    assert info['storage_rows'] == 2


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
