"""SCA-6364 list bookmark helper: scope, page map, fallbacks and budget isolation (hermetic)."""

import json
import logging
import time
import zlib
from datetime import datetime, timezone

import pytest
from google.api_core.datetime_helpers import DatetimeWithNanoseconds
from google.api_core.exceptions import DeadlineExceeded, ServiceUnavailable
from prometheus_client import REGISTRY

from database import conversation_list_bookmarks as list_bookmarks
from database import conversations as conversations_db
from database.firestore_retry import FIRESTORE_NO_RETRY
from utils.other.list_budget import ListReadBudget

UID = 'synthetic-owner'


class FakeRedis:
    def __init__(self, fail=False):
        self.values = {}
        self.fail = fail
        self.calls = 0

    def get(self, key):
        self.calls += 1
        if self.fail:
            raise ConnectionError('redis down')
        return self.values.get(key)

    def set(self, key, value, ex=None):
        self.calls += 1
        if self.fail:
            raise ConnectionError('redis down')
        self.values[key] = value


class Doc:
    def __init__(self, doc_id, created_at):
        self.id = doc_id
        self._data = {'created_at': created_at}

    def get(self, field):
        return self._data[field]


@pytest.fixture()
def redis(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr(list_bookmarks.Plan, '_redis', staticmethod(lambda: fake))
    return fake


def _levers(monkeypatch, *, serve=0, shadow=0):
    monkeypatch.setenv(
        'FIRESTORE_READ_LEVERS',
        json.dumps({'conversation_list_bookmark': serve, 'conversation_list_bookmark_shadow': shadow}),
    )


def _plan(monkeypatch, *, serve=0, shadow=100, route='conversations', **scope):
    _levers(monkeypatch, serve=serve, shadow=shadow)
    return list_bookmarks.plan_for(uid=UID, list_route=route, scope_fields=scope)


def _docs(count, start=0):
    return [
        Doc(
            f'c{start + i:04}',
            DatetimeWithNanoseconds(2026, 1, 1, 0, 0, 59 - (start + i) % 60, nanosecond=123456789, tzinfo=timezone.utc),
        )
        for i in range(count)
    ]


def _rows(docs):
    scan = list_bookmarks.scan_row('created_at')
    return [scan(doc) for doc in docs]


def _sample(name, **labels):
    return REGISTRY.get_sample_value(name, labels) or 0


def test_plan_scope_and_levers(monkeypatch):
    assert _plan(monkeypatch, shadow=0) is None
    assert _plan(monkeypatch, route='speaker-browse') is None
    _levers(monkeypatch, shadow=100)
    assert list_bookmarks.plan_for(uid=None, list_route='conversations', scope_fields={}) is None
    plan = _plan(monkeypatch, start_date=datetime(2026, 1, 1, tzinfo=timezone.utc))
    assert plan.route == 'conversations_dated' and plan.shadow and not plan.serve
    other = _plan(monkeypatch, route='developer-conversations')
    assert other.key != _plan(monkeypatch).key  # routes never share a page map
    assert _plan(monkeypatch, folder_id='a').key != _plan(monkeypatch, folder_id='b').key


def test_record_then_candidate_keeps_nanoseconds(monkeypatch, redis):
    plan = _plan(monkeypatch)
    docs = _docs(30)
    plan.record(0, _rows(docs), has_more=True)
    fresh = _plan(monkeypatch)
    stamp, doc_id = fresh.candidate(25)
    assert doc_id == 'c0024' and stamp == docs[24].get('created_at') and stamp.nanosecond == 123456789
    assert fresh.candidate(30)[1] == 'c0029'
    before = _sample('omi_conversation_list_bookmark_shadow_total', route='conversations', outcome='no_candidate')
    assert _plan(monkeypatch).candidate(31) is None
    assert (
        _sample('omi_conversation_list_bookmark_shadow_total', route='conversations', outcome='no_candidate')
        == before + 1
    )


def test_keeps_last_four_pages_and_replaces_same_start(monkeypatch, redis):
    for start in (0, 10, 20, 30, 40):
        _plan(monkeypatch).record(start, _rows(_docs(10, start)), has_more=True)
    _plan(monkeypatch).record(20, _rows(_docs(5, 20)), has_more=True)
    pages = json.loads(zlib.decompress(next(iter(redis.values.values()))))['pages']
    assert [page[0] for page in pages] == [10, 30, 40, 20]
    assert _plan(monkeypatch).candidate(5) is None
    assert _plan(monkeypatch).candidate(26) is None  # start 20 now holds 5 rows
    assert _plan(monkeypatch).candidate(25)[1] == 'c0024'


def test_first_page_without_more_is_not_recorded(monkeypatch, redis):
    _plan(monkeypatch).record(0, _rows(_docs(5)), has_more=False)
    assert redis.values == {}


def test_unorderable_row_keeps_prefix(monkeypatch, redis):
    docs = _docs(6)
    docs[3]._data['created_at'] = None
    _plan(monkeypatch).record(0, _rows(docs), has_more=True)
    assert _plan(monkeypatch).candidate(3)[1] == 'c0002'
    assert _plan(monkeypatch).candidate(4) is None


@pytest.mark.parametrize(
    'payload, outcome',
    [
        (None, 'expired'),
        (b'not zlib', 'redis_error'),
        (zlib.compress(b'{"v": 9, "pages": []}'), 'redis_error'),
        (zlib.compress(b'{"v": 1, "pages": [[0, [["x"]]]]}'), 'no_candidate'),
        (zlib.compress(b'{"v": 1, "pages": [[0, [["not-a-time", "c1"]]]]}'), 'no_candidate'),
    ],
)
def test_bad_or_missing_maps_fall_back(monkeypatch, redis, payload, outcome):
    plan = _plan(monkeypatch, serve=100)
    if payload is not None:
        redis.values[plan.key] = payload
    before = _sample('omi_conversation_list_bookmark_serve_total', route='conversations', outcome=outcome)
    assert plan.candidate(1) is None
    assert _sample('omi_conversation_list_bookmark_serve_total', route='conversations', outcome=outcome) == before + 1


def test_redis_down_is_an_outcome_not_an_error(monkeypatch):
    fake = FakeRedis(fail=True)
    monkeypatch.setattr(list_bookmarks.Plan, '_redis', staticmethod(lambda: fake))
    plan = _plan(monkeypatch)
    assert plan.candidate(10) is None
    plan.record(0, _rows(_docs(5)), has_more=True)  # swallowed


def test_worth_skipping_and_count_reads():
    assert not list_bookmarks.worth_skipping(10, 10)
    assert list_bookmarks.worth_skipping(10, 9)
    assert not list_bookmarks.worth_skipping(10, 5)
    assert not list_bookmarks.worth_skipping(10, 11)
    assert [list_bookmarks.count_reads(n) for n in (0, 1, 1000, 1001, 2500)] == [1, 1, 1, 2, 3]


def test_spent_budget_sends_no_bookmark_rpc():
    budget = ListReadBudget(deadline_monotonic=100.0, clock=lambda: 100.01)
    with pytest.raises(TimeoutError):
        list_bookmarks.rpc_timeout(budget)
    assert not budget.truncated


def test_rpc_timeout_never_exhausts_the_budget():
    now = [100.0]
    budget = ListReadBudget(deadline_monotonic=100.2, max_documents=0, clock=lambda: now[0], strict_documents=True)
    assert list_bookmarks.rpc_timeout(budget) == pytest.approx(0.2)
    assert not list_bookmarks.shadow_has_time(budget)
    assert not budget.truncated
    assert list_bookmarks.rpc_timeout(None) == 1.0


def test_same_window():
    assert list_bookmarks.same_window(['a', 'b'], ['a', 'b'], complete=True)
    assert not list_bookmarks.same_window(['a', 'b'], ['a'], complete=True)
    assert list_bookmarks.same_window(['a', 'b'], ['a'], complete=False)
    assert not list_bookmarks.same_window(['a', 'b'], ['b'], complete=False)


class _NoBookmarkQuery:
    """A fake query whose cursor and transaction seams must stay unused when the levers are off."""

    def __init__(self, docs):
        self.docs = docs
        self._limit = None
        self._offset = 0

    def limit(self, n):
        q = _NoBookmarkQuery(self.docs)
        q._limit, q._offset = n, self._offset
        return q

    def offset(self, n):
        q = _NoBookmarkQuery(self.docs)
        q._limit, q._offset = self._limit, n
        return q

    def stream(self, **kwargs):
        assert 'transaction' not in kwargs
        end = None if self._limit is None else self._offset + self._limit
        return iter(self.docs[self._offset : end])

    def order_by(self, *args, **kwargs):
        raise AssertionError('levers off must not build a bookmark query')


class _Snap:
    def __init__(self, doc_id):
        self.id = doc_id
        self.update_time = None

    def to_dict(self):
        return {'id': self.id, 'status': 'completed', 'discarded': False}


def test_levers_off_keeps_the_offset_query_untouched(monkeypatch, redis):
    monkeypatch.setattr(conversations_db.conversation_markers, 'deleted_ids', lambda *a, **kw: set())
    _levers(monkeypatch)
    page = {}
    rows = conversations_db._collect_visible_conversation_page(
        _NoBookmarkQuery([_Snap(f'c{i}') for i in range(10)]),
        limit=3,
        offset=4,
        include_discarded=False,
        budget=ListReadBudget(deadline_monotonic=time.monotonic() + 10),
        uid=UID,
        cursor_page=page,
        list_route='conversations',
    )
    assert [row['id'] for row in rows] == ['c4', 'c5', 'c6']
    assert redis.calls == 0


class _Api:
    def __init__(self):
        self.calls = []

    def begin_transaction(self, **kwargs):
        self.calls.append(('begin', kwargs))
        return type('R', (), {'transaction': b'tx-1'})()

    def rollback(self, **kwargs):
        self.calls.append(('rollback', kwargs))


class _Client:
    _database_string = 'projects/p/databases/(default)'
    _rpc_metadata = ()

    def __init__(self):
        self._firestore_api = _Api()

    def transaction(self, **kwargs):
        from google.cloud.firestore_v1.transaction import Transaction

        return Transaction(self, **kwargs)


class _Ref:
    def __init__(self):
        self._client = _Client()

    def limit(self, n):
        return self

    def offset(self, n):
        return ('offset-query', n)

    def order_by(self, *args, **kwargs):
        return self


class _FailingInSnapshot:
    """A page fill whose snapshot read fails before any row reaches the caller."""

    runs = []
    consume = None

    def __init__(self):
        self.consumed = 0
        self.rows = []

    def run(self, query, batch_limit, *, transaction=None):
        _FailingInSnapshot.runs.append((query, transaction))
        if transaction is not None:
            self.consumed = 7  # hidden and unpublished rows were scanned before the error
            raise RuntimeError('UNAVAILABLE')
        self.rows = ['offset-row']
        return self


def test_snapshot_rpcs_are_bounded_and_a_failed_snapshot_read_falls_back_outside_it(monkeypatch):
    plan = _plan(monkeypatch)
    monkeypatch.setattr(
        plan, 'candidate', lambda offset: (DatetimeWithNanoseconds(2026, 1, 1, tzinfo=timezone.utc), 'c1')
    )
    ref = _Ref()
    _FailingInSnapshot.runs = []
    budget = ListReadBudget(deadline_monotonic=time.monotonic() + 30)
    fill = list_bookmarks.fill_offset_page(
        ref, _FailingInSnapshot, plan, offset=10, limit=5, sort_field='created_at', budget=budget
    )
    assert fill.rows == ['offset-row']
    assert [transaction is None for _, transaction in _FailingInSnapshot.runs] == [False, True]
    assert _FailingInSnapshot.runs[-1][0] == ('offset-query', 10)
    calls = ref._client._firestore_api.calls
    assert [name for name, _ in calls] == ['begin', 'rollback']
    for _, kwargs in calls:
        assert kwargs['retry'] is FIRESTORE_NO_RETRY
        assert 0 < kwargs['timeout'] <= 1.0
    assert not budget.truncated


def test_rows_already_handed_over_keep_the_error(monkeypatch):
    plan = _plan(monkeypatch)
    monkeypatch.setattr(
        plan, 'candidate', lambda offset: (DatetimeWithNanoseconds(2026, 1, 1, tzinfo=timezone.utc), 'c1')
    )

    class Published(_FailingInSnapshot):
        consume = staticmethod(lambda *args: None)

        def run(self, query, batch_limit, *, transaction=None):
            self.consumed, self.rows = 3, ['handed-over']
            raise RuntimeError('UNAVAILABLE mid-page')

    with pytest.raises(RuntimeError):
        list_bookmarks.fill_offset_page(
            _Ref(), Published, plan, offset=10, limit=5, sort_field='created_at', budget=None
        )


class _Row:
    def __init__(self, doc_id, hidden=False):
        self.id = doc_id
        self.update_time = None
        self._data = {'id': doc_id, 'hidden': hidden}

    def to_dict(self):
        return dict(self._data)

    def get(self, field):
        return DatetimeWithNanoseconds(2026, 1, 1, tzinfo=timezone.utc)


class _ServedQuery:
    """The conversations query: the served bookmark window streams ``bookmark`` and fails after it."""

    def __init__(self, log, *, bookmark, offset_rows, count, kind='ref', count_error=None):
        self.log, self.bookmark, self.offset_rows, self.count_value = log, bookmark, offset_rows, count
        self.kind, self.count_error = kind, count_error
        self._client = _SHARED_CLIENT[0]

    def _as(self, kind):
        return _ServedQuery(
            self.log,
            bookmark=self.bookmark,
            offset_rows=self.offset_rows,
            count=self.count_value,
            kind=kind,
            count_error=self.count_error,
        )

    def limit(self, n):
        return self

    def offset(self, n):
        return self._as('offset')

    def order_by(self, *args, **kwargs):
        return self._as('ordered')

    def end_at(self, position):
        return self._as('proof')

    def start_after(self, position):
        return self._as('bookmark' if self.kind == 'ordered' else 'refill')

    def count(self):
        return self

    def get(self, **kwargs):
        if self.count_error is not None:
            raise self.count_error
        return [[type('Aggregate', (), {'value': self.count_value})()]]

    def stream(self, **kwargs):
        self.log.append((self.kind, kwargs.get('transaction') is not None))
        if self.kind != 'bookmark':
            return iter(self.offset_rows)

        def failing():
            yield from self.bookmark
            raise ServiceUnavailable('UNAVAILABLE mid-stream')

        return failing()


_SHARED_CLIENT = [None]


def _served_fill(monkeypatch, *, bookmark, offset_rows, count_error=None):
    """Serve 100 with a proven anchor (count == offset), a real ``_PageFill``, and a recording on_prepared."""
    plan = _plan(monkeypatch, serve=100, shadow=0)
    monkeypatch.setattr(
        plan, 'candidate', lambda offset: (DatetimeWithNanoseconds(2026, 1, 1, tzinfo=timezone.utc), 'c09')
    )
    _SHARED_CLIENT[0] = _Client()
    log, published = [], []
    ref = _ServedQuery(log, bookmark=bookmark, offset_rows=offset_rows, count=10, count_error=count_error)
    budget = ListReadBudget(deadline_monotonic=time.monotonic() + 30)

    def page_fill():
        return conversations_db._PageFill(
            ref,
            limit=5,
            budget=budget,
            visible=lambda row: not row.get('hidden'),
            consume=lambda row, doc, storage_rows, hidden_rows: published.append(doc.id),
            scan=list_bookmarks.scan_row('created_at'),
        )

    def run():
        return list_bookmarks.fill_offset_page(
            ref, page_fill, plan, offset=10, limit=5, sort_field='created_at', budget=budget
        )

    return run, log, published, plan


def test_served_stream_error_after_a_published_row_fails_like_the_offset_path(monkeypatch):
    """Panel F2 trigger: the served window hands rows to on_prepared, then Firestore fails mid-stream.

    The route may already return those rows at its deadline, so a re-read would publish them twice.
    The error stands, as the same error on the offset query does, and nothing is read again.
    """
    run, log, published, _ = _served_fill(
        monkeypatch, bookmark=[_Row('c10'), _Row('c11')], offset_rows=[_Row(f'c{i}') for i in range(10, 15)]
    )
    with pytest.raises(ServiceUnavailable):
        run()
    assert published == ['c10', 'c11']
    assert log == [('bookmark', True)]
    assert [name for name, _ in _SHARED_CLIENT[0]._firestore_api.calls] == ['begin', 'rollback']


def test_served_stream_error_before_any_published_row_reads_the_offset_page_once(monkeypatch, caplog):
    """Only hidden rows were scanned when the served window failed: the full offset page is read instead."""
    before = _sample(
        'omi_conversation_list_bookmark_reads_spent_total', route='conversations', mode='served', kind='fallback'
    )
    run, log, published, _ = _served_fill(
        monkeypatch,
        bookmark=[_Row('c10', hidden=True), _Row('c11', hidden=True)],
        offset_rows=[_Row(f'c{i}') for i in range(10, 15)],
    )
    fill = run()
    assert [row['id'] for row in fill.rows] == ['c10', 'c11', 'c12', 'c13', 'c14']
    assert published == ['c10', 'c11', 'c12', 'c13', 'c14']
    assert fill.has_more and fill.consumed == 5
    assert log == [('bookmark', True), ('offset', False)]
    assert not _no_error_traceback(caplog)
    after = _sample(
        'omi_conversation_list_bookmark_reads_spent_total', route='conversations', mode='served', kind='fallback'
    )
    assert after - before == 2


def _no_error_traceback(caplog):
    return [record for record in caplog.records if record.exc_info is not None or record.levelno >= logging.WARNING]


def test_count_deadline_serves_the_offset_window_in_the_same_snapshot(monkeypatch, caplog):
    """SCA-6888: the count aggregation hitting its 504 must not propagate, re-read, or log a traceback."""
    caplog.set_level(logging.INFO, logger='database.conversation_list_bookmarks')
    outcome_before = _sample(
        'omi_conversation_list_bookmark_serve_total', route='conversations', outcome='count_deadline'
    )
    spent_before = _sample(
        'omi_conversation_list_bookmark_reads_spent_total', route='conversations', mode='served', kind='count'
    )
    run, log, published, _ = _served_fill(
        monkeypatch,
        bookmark=[_Row('c10'), _Row('c11')],
        offset_rows=[_Row(f'c{i}') for i in range(10, 15)],
        count_error=DeadlineExceeded('504 Deadline Exceeded'),
    )
    fill = run()
    assert [row['id'] for row in fill.rows] == ['c10', 'c11', 'c12', 'c13', 'c14']
    assert published == ['c10', 'c11', 'c12', 'c13', 'c14']
    assert fill.has_more and fill.consumed == 5
    # The offset window is read once, inside the snapshot that was already open: no second read.
    assert log == [('offset', True)]
    assert [name for name, _ in _SHARED_CLIENT[0]._firestore_api.calls] == ['begin', 'rollback']
    assert (
        _sample('omi_conversation_list_bookmark_serve_total', route='conversations', outcome='count_deadline')
        == outcome_before + 1
    )
    assert (
        _sample('omi_conversation_list_bookmark_reads_spent_total', route='conversations', mode='served', kind='count')
        == spent_before + 1
    )
    # Cloud Error Reporting groups traceback lines as outages: an expected deadline must log no traceback.
    assert _no_error_traceback(caplog) == []
    assert any('count hit the page budget' in record.getMessage() for record in caplog.records)


def test_count_budget_timeout_takes_the_same_degraded_path(monkeypatch, caplog):
    """``rpc_timeout`` raises builtin ``TimeoutError`` when no budget is left; it is the same degradation."""
    caplog.set_level(logging.INFO, logger='database.conversation_list_bookmarks')
    outcome_before = _sample(
        'omi_conversation_list_bookmark_serve_total', route='conversations', outcome='count_deadline'
    )
    run, log, published, _ = _served_fill(
        monkeypatch, bookmark=[_Row('c10')], offset_rows=[_Row(f'c{i}') for i in range(10, 15)]
    )
    monkeypatch.setattr(
        list_bookmarks, 'count_through', lambda *args, **kwargs: (_ for _ in ()).throw(TimeoutError('no time left'))
    )
    fill = run()
    assert [row['id'] for row in fill.rows] == ['c10', 'c11', 'c12', 'c13', 'c14']
    assert published == ['c10', 'c11', 'c12', 'c13', 'c14']
    assert log == [('offset', True)]
    assert (
        _sample('omi_conversation_list_bookmark_serve_total', route='conversations', outcome='count_deadline')
        == outcome_before + 1
    )
    assert _no_error_traceback(caplog) == []


def test_unexpected_count_failure_still_logs_and_falls_back_outside_the_snapshot(monkeypatch, caplog):
    """Only a deadline is silent: any other proof failure keeps the loud WARNING and the outside re-read."""
    caplog.set_level(logging.INFO, logger='database.conversation_list_bookmarks')
    run, log, published, _ = _served_fill(
        monkeypatch,
        bookmark=[_Row('c10')],
        offset_rows=[_Row(f'c{i}') for i in range(10, 15)],
        count_error=ServiceUnavailable('UNAVAILABLE'),
    )
    fill = run()
    assert [row['id'] for row in fill.rows] == ['c10', 'c11', 'c12', 'c13', 'c14']
    assert published == ['c10', 'c11', 'c12', 'c13', 'c14']
    assert log == [('offset', False)]  # no snapshot read survived the failure: the offset page is read live
    assert [record for record in caplog.records if record.exc_info is not None]
    assert any(record.levelno == logging.WARNING for record in caplog.records)


def test_deadline_that_reaches_the_page_handler_is_not_logged_as_an_error(monkeypatch, caplog):
    """Defence in depth: even a deadline raised outside the count is a degradation, never a grouped error."""
    caplog.set_level(logging.INFO, logger='database.conversation_list_bookmarks')
    outcome_before = _sample(
        'omi_conversation_list_bookmark_serve_total', route='conversations', outcome='deadline_fallback'
    )
    run, log, published, _ = _served_fill(
        monkeypatch, bookmark=[_Row('c10')], offset_rows=[_Row(f'c{i}') for i in range(10, 15)]
    )

    def deadline(*args, **kwargs):
        raise DeadlineExceeded('504 Deadline Exceeded')

    monkeypatch.setattr(list_bookmarks, '_fill_in_snapshot', deadline)
    fill = run()
    assert [row['id'] for row in fill.rows] == ['c10', 'c11', 'c12', 'c13', 'c14']
    assert published == ['c10', 'c11', 'c12', 'c13', 'c14']
    assert log == [('offset', False)]
    assert (
        _sample('omi_conversation_list_bookmark_serve_total', route='conversations', outcome='deadline_fallback')
        == outcome_before + 1
    )
    assert _no_error_traceback(caplog) == []
