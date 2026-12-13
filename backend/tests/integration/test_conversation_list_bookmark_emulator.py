"""SCA-6364: count-verified list bookmarks equal the offset page on a real Firestore emulator.

Every scenario reads the same page twice at one quiet snapshot: once through the
plain offset query (levers off) and once through the bookmark path (serve on),
then asserts rows, ``storage_rows``, ``hidden_rows``, ``has_more``,
``next_cursor``, budget ``docs_scanned`` and truncation are identical, and that
the path the request took is the one the scenario expects.

Run: ``firebase emulators:exec --only firestore --project demo-list-bookmark
"backend/.venv/bin/python -m pytest backend/tests/integration/test_conversation_list_bookmark_emulator.py"``
"""

import base64
import json
import os
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter
from prometheus_client import REGISTRY

from database import _client
from database import conversation_list_bookmarks as list_bookmarks
from database import conversations as conversations_db
from testing.firestore_read_budget import request_read_trace
from utils.other.list_budget import ListReadBudget

pytestmark = pytest.mark.integration

ROUTE = 'conversations'
BASE = datetime(2026, 1, 1, tzinfo=timezone.utc)


class FakeRedis:
    def __init__(self):
        self.values = {}

    def get(self, key):
        return self.values.get(key)

    def set(self, key, value, ex=None):
        assert ex == 900
        self.values[key] = value


@pytest.fixture()
def env(monkeypatch):
    host = os.getenv('FIRESTORE_EMULATOR_HOST', '')
    if not host:
        pytest.skip('requires a dedicated loopback Firestore emulator')
    assert urlsplit(f'http://{host}').hostname in {'127.0.0.1', 'localhost', '::1'}
    client = firestore.Client(project=f'demo-list-bookmark-{uuid4().hex[:8]}', credentials=AnonymousCredentials())
    monkeypatch.setattr(_client, '_firestore_client', client)
    redis = FakeRedis()
    monkeypatch.setattr(list_bookmarks.Plan, '_redis', staticmethod(lambda: redis))
    monkeypatch.setattr(list_bookmarks, '_FULL_COMPARE_RATE', 1.0)
    monkeypatch.setenv('OMI_LIST_LEAN_SKIP_ENABLED', 'true')
    yield Env(client, monkeypatch, redis)
    client.close()


class Env:
    def __init__(self, client, monkeypatch, redis):
        self.client = client
        self.monkeypatch = monkeypatch
        self.redis = redis
        self.uid = f'synthetic-bookmark-{uuid4().hex}'
        self.levers(serve=0, shadow=0)

    @property
    def col(self):
        return self.client.collection('users').document(self.uid).collection('conversations')

    def levers(self, *, serve, shadow):
        self.monkeypatch.setenv(
            'FIRESTORE_READ_LEVERS',
            '{"conversation_list_cursor":100,"conversation_list_bookmark":%d,"conversation_list_bookmark_shadow":%d}'
            % (serve, shadow),
        )

    def seed(self, rows):
        """``rows``: list of (doc_id, created_at, extra fields)."""
        for chunk in range(0, len(rows), 400):
            batch = self.client.batch()
            for doc_id, created_at, extra in rows[chunk : chunk + 400]:
                data = {'id': doc_id, 'created_at': created_at, 'discarded': False, 'status': 'completed'}
                data.update(extra)
                batch.set(self.col.document(doc_id), data)
            batch.commit()

    def query(self, statuses=None):
        ref = self.col.where(filter=FieldFilter('discarded', '==', False))
        if statuses:
            ref = ref.where(filter=FieldFilter('status', 'in', statuses))
        return ref.order_by('created_at', direction=firestore.Query.DESCENDING)

    def page(self, offset, limit, *, max_documents=25_000, statuses=None, hide_home=False):
        budget = ListReadBudget(deadline_monotonic=time.monotonic() + 30, max_documents=max_documents, route=ROUTE)
        cursor_page = {}
        rows = conversations_db._collect_visible_conversation_page(
            self.query(statuses),
            limit=limit,
            offset=offset,
            include_discarded=False,
            budget=budget,
            uid=self.uid,
            cursor_page=cursor_page,
            cursor_filters={'statuses': statuses or []},
            hide_home=hide_home,
            list_route=ROUTE,
        )
        return {
            'ids': [row.get('id') for row in rows],
            'rows': rows,
            'page': dict(cursor_page, next_cursor=_cursor_position(cursor_page.get('next_cursor'))),
            'docs_scanned': budget.docs_scanned,
            'truncated': budget.truncated,
            'reason': budget.exhaustion_reason,
        }

    def record(self, offset, limit, **kwargs):
        """Serve a page with the levers on so its scanned rows are stored."""
        self.levers(serve=100, shadow=0)
        return self.page(offset, limit, **kwargs)

    def parity(self, offset, limit, expect, **kwargs):
        """Offset page vs bookmark page at the same quiet snapshot; assert ``expect`` outcome."""
        self.levers(serve=0, shadow=0)
        plain = self.page(offset, limit, **kwargs)
        self.levers(serve=100, shadow=0)
        before = _serve(expect)
        bookmark = self.page(offset, limit, **kwargs)
        assert _serve(expect) - before == 1, f'expected bookmark outcome {expect!r}'
        assert bookmark['rows'] == plain['rows']
        for field in ('page', 'docs_scanned', 'truncated', 'reason'):
            assert bookmark[field] == plain[field], field
        return plain

    def shadow(self, offset, limit, expect, **kwargs):
        self.levers(serve=0, shadow=100)
        before = _shadow(expect), _shadow('divergent')
        self.page(offset, limit, **kwargs)
        assert (_shadow(expect), _shadow('divergent')) == (before[0] + 1, before[1])


def _cursor_position(token):
    """The cursor's position and scope; ``issued`` is a wall-clock second and may tick between reads."""
    if token is None:
        return None
    payload = json.loads(base64.b64decode(token + '=' * (-len(token) % 4), altchars=b'-_')[32:])
    payload.pop('issued')
    return payload


def _serve(outcome):
    return (
        REGISTRY.get_sample_value('omi_conversation_list_bookmark_serve_total', {'route': ROUTE, 'outcome': outcome})
        or 0
    )


def _shadow(outcome):
    return (
        REGISTRY.get_sample_value('omi_conversation_list_bookmark_shadow_total', {'route': ROUTE, 'outcome': outcome})
        or 0
    )


def _linear(count, *, start=0, extra=None):
    return [(f'c{start + i:05}', BASE - timedelta(minutes=start + i), dict(extra or {})) for i in range(count)]


# -- primitives -------------------------------------------------------------------------------


def test_count_through_end_at_is_inclusive_position_with_ties(env):
    # Groups of three equal timestamps: ties break by __name__ DESC on both queries.
    env.seed([(f'c{i:03}', BASE - timedelta(minutes=i // 3), {}) for i in range(30)])
    ordered = env.query().order_by('__name__', direction=firestore.Query.DESCENDING)
    order = [doc.id for doc in env.query().stream()]
    for position in (1, 2, 3, 4, 5, 10, 29, 30):
        anchor = env.col.document(order[position - 1]).get()
        bookmark = {'created_at': anchor.get('created_at'), '__name__': anchor.id}
        snapshot = list_bookmarks.begin_snapshot(env.query(), None)
        try:
            assert list_bookmarks.count_through(ordered.end_at(bookmark), snapshot, None) == position
            after = list_bookmarks.ids_through(ordered.start_after(bookmark).limit(3), snapshot, None)
        finally:
            list_bookmarks.end_snapshot(snapshot, None)
        assert after == order[position : position + 3]
        assert after == [doc.id for doc in env.query().offset(position).limit(3).stream()]


def test_read_only_snapshot_pins_count_and_window(env):
    """SDK 2.20.0 has no ``read_time``; one read-only transaction holds both reads at one snapshot."""
    env.seed(_linear(20))
    ordered = env.query().order_by('__name__', direction=firestore.Query.DESCENDING)
    anchor = env.col.document('c00004').get()
    bookmark = {'created_at': anchor.get('created_at'), '__name__': anchor.id}
    snapshot = list_bookmarks.begin_snapshot(env.query(), None)
    try:
        before = list_bookmarks.count_through(ordered.end_at(bookmark), snapshot, None)
        env.col.document('zz-new').set({'created_at': BASE + timedelta(hours=1), 'discarded': False})
        window = list_bookmarks.ids_through(env.query().limit(2), snapshot, None)
        after = list_bookmarks.count_through(ordered.end_at(bookmark), snapshot, None)
    finally:
        list_bookmarks.end_snapshot(snapshot, None)
    assert (before, after) == (5, 5)
    assert window == ['c00000', 'c00001']
    assert [doc.id for doc in env.query().limit(2).stream()] == ['zz-new', 'c00000']


def test_count_over_projection_query(env):
    env.seed(_linear(12))
    ordered = env.query().select(['created_at']).order_by('__name__', direction=firestore.Query.DESCENDING)
    anchor = env.col.document('c00006').get()
    snapshot = list_bookmarks.begin_snapshot(env.query(), None)
    try:
        count = list_bookmarks.count_through(
            ordered.end_at({'created_at': anchor.get('created_at'), '__name__': anchor.id}), snapshot, None
        )
    finally:
        list_bookmarks.end_snapshot(snapshot, None)
    assert count == 7


# -- sequential walks and interleaved clients ---------------------------------------------------


def test_sequential_walk_by_visible_count_and_by_storage_rows(env):
    env.seed(_linear(120))
    env.record(0, 25)
    env.parity(25, 25, 'match')  # page 2 from page 1's rows
    env.parity(50, 25, 'match')  # page 3 from page 2's rows (recorded by the parity read)
    env.parity(70, 25, 'match')  # a client that advances by less than the page
    env.parity(75, 25, 'match')


def test_interleaved_tabs_and_old_chain(env):
    env.seed(_linear(200))
    env.record(0, 10)  # tab A
    env.record(0, 40)  # tab B overwrites start 0 with a longer scan
    env.parity(10, 10, 'match')  # tab A continues from B's rows
    for start in (40, 80, 120, 160):  # B walks on; only the last four pages survive
        env.record(start, 40)
    before = _serve('no_candidate')
    env.parity(20, 10, 'no_candidate')  # A's old chain: start 0 and 10 were evicted
    assert _serve('no_candidate') - before == 1
    # That read recorded start 20 and evicted start 40; 80 survives.
    env.parity(85, 10, 'match')  # an old chain resumed inside a surviving page


def test_no_candidate_paths(env):
    env.seed(_linear(40))
    env.parity(10, 10, 'expired')  # nothing recorded for this scope
    env.record(0, 10)
    env.parity(30, 10, 'no_candidate')  # outside the stored range


def test_corrupt_map_falls_back(env):
    env.seed(_linear(40))
    env.record(0, 10)
    for key in env.redis.values:
        env.redis.values[key] = b'not zlib'
    env.parity(10, 10, 'redis_error')


# -- ties ------------------------------------------------------------------------------------


@pytest.mark.parametrize('run', [5, 50, 200])
def test_tied_timestamps_across_the_boundary(env, run):
    rows = _linear(20)
    rows += [(f't{i:05}', BASE - timedelta(days=1), {}) for i in range(run)]
    rows += _linear(30, start=1000)
    env.seed(rows)
    total = len(rows)
    for start in range(0, total - 25, 25):
        env.record(start, 25)
        env.parity(start + 25, 25, 'match')


# -- mutable sort keys -------------------------------------------------------------------------


def test_sort_key_moves(env):
    env.seed(_linear(80))
    env.record(0, 20)
    env.col.document('c00030').update({'created_at': BASE + timedelta(hours=1)})  # behind -> ahead
    env.parity(20, 20, 'shift_ahead')
    env.record(0, 20)
    env.col.document('c00005').update({'created_at': BASE - timedelta(days=9)})  # ahead -> behind
    env.parity(20, 20, 'shift_behind')
    env.record(0, 20)
    env.col.document('c00019').update({'created_at': BASE + timedelta(hours=2)})  # the anchor moves ahead
    env.parity(20, 20, 'match')
    env.record(0, 20)
    anchor = [doc.id for doc in env.query().offset(19).limit(1).stream()][0]
    env.col.document(anchor).delete()
    env.parity(20, 20, 'shift_behind')


# -- membership ------------------------------------------------------------------------------


def test_membership_changes(env):
    env.seed(_linear(100))
    env.record(0, 20)
    env.seed([('new-top', BASE + timedelta(hours=1), {})])
    env.parity(20, 20, 'shift_ahead')  # insert ahead
    env.record(0, 20)
    env.seed([('new-old', BASE - timedelta(days=30), {})])
    env.parity(20, 20, 'match')  # insert behind
    env.record(0, 20)
    env.col.document('c00003').delete()
    env.parity(20, 20, 'shift_behind')  # delete ahead
    env.record(0, 20)
    env.col.document('c00090').delete()
    env.parity(20, 20, 'match')  # delete behind
    env.record(0, 20)
    env.col.document('c00004').update({'discarded': True})
    env.parity(20, 20, 'shift_behind')  # leaves the indexed query ahead of the anchor


def test_status_flip_leaves_filtered_query(env):
    env.seed(_linear(60))
    env.record(0, 20, statuses=['completed'])
    env.col.document('c00002').update({'status': 'processing'})
    env.parity(20, 20, 'shift_behind', statuses=['completed'])


def test_home_hidden_flip_stays_in_query(env):
    env.seed(_linear(60))
    env.record(0, 20, hide_home=True)
    env.col.document('c00002').update({'home_hidden': True})
    page = env.parity(20, 20, 'match', hide_home=True)
    assert page['page']['hidden_rows'] == 0  # the flipped row is ahead of this page
    env.record(20, 20, hide_home=True)
    env.col.document('c00041').update({'home_hidden': True})
    page = env.parity(40, 20, 'match', hide_home=True)
    assert page['page']['hidden_rows'] == 1


# -- hidden runs and budgets ---------------------------------------------------------------------


@pytest.mark.parametrize('hidden', [0, 93, 511, 512, 600])
@pytest.mark.parametrize('lean', ['true', 'false'])
@pytest.mark.parametrize('advance', ['visible', 'storage'])
def test_hidden_runs_across_the_boundary(env, hidden, lean, advance):
    env.monkeypatch.setenv('OMI_LIST_LEAN_SKIP_ENABLED', lean)
    rows = _linear(15)
    rows += [(f'h{i:05}', BASE - timedelta(days=1, seconds=i), {'recording': True}) for i in range(hidden)]
    rows += _linear(60, start=2000)
    env.seed(rows)
    first = env.record(0, 20)
    step = len(first['ids']) if advance == 'visible' else first['page']['storage_rows']
    page = env.parity(step, 20, 'match')
    assert page['page']['storage_rows'] >= len(page['ids'])


def test_non_scout_hidden_run(env):
    rows = _linear(10)
    rows += [(f'd{i:05}', BASE - timedelta(days=1, seconds=i), {'dream_duplicate_of': 'x'}) for i in range(93)]
    rows += _linear(40, start=3000)
    env.seed(rows)
    first = env.record(0, 20)
    env.parity(len(first['ids']), 20, 'match')
    env.parity(first['page']['storage_rows'], 20, 'match')


def test_budget_exhausted_mid_page(env):
    env.seed(_linear(100))
    env.record(0, 30)
    page = env.parity(30, 30, 'match', max_documents=40)
    assert page['truncated'] and page['reason'] == 'documents'


def test_offset_above_remaining_budget(env):
    env.seed(_linear(100))
    env.record(0, 30)
    env.levers(serve=100, shadow=0)
    before = _serve('budget_skip')
    page = env.page(30, 30, max_documents=20)
    assert _serve('budget_skip') - before == 1
    env.levers(serve=0, shadow=0)
    assert env.page(30, 30, max_documents=20) == page
    assert page['ids'] == [] and page['truncated']


# -- shadow --------------------------------------------------------------------------------


def test_shadow_measures_without_changing_the_page(env):
    env.seed(_linear(100))
    env.record(0, 25)
    env.levers(serve=0, shadow=0)
    plain = env.page(25, 25)
    env.levers(serve=0, shadow=100)
    shadowed = env.page(25, 25)
    assert shadowed['rows'] == plain['rows'] and shadowed['page'] == plain['page']
    env.shadow(50, 25, 'match')
    env.record(0, 25)
    env.seed([('top', BASE + timedelta(hours=1), {})])
    env.shadow(25, 25, 'shift_ahead')
    env.record(0, 25)
    env.col.document('c00001').delete()
    env.shadow(25, 25, 'shift_behind')


def test_shadow_sample_of_one_row(env, monkeypatch):
    monkeypatch.setattr(list_bookmarks, '_FULL_COMPARE_RATE', 0.0)
    env.seed(_linear(60))
    env.record(0, 20)
    env.shadow(20, 20, 'match')
    env.record(0, 20)
    env.shadow(60, 20, 'no_candidate')


def test_served_live_compare(env):
    env.seed(_linear(60))
    env.record(0, 20)
    env.levers(serve=100, shadow=100)
    before = (
        REGISTRY.get_sample_value(
            'omi_conversation_list_bookmark_shadow_total', {'route': ROUTE, 'outcome': 'live_match'}
        )
        or 0
    )
    env.page(20, 20)
    after = REGISTRY.get_sample_value(
        'omi_conversation_list_bookmark_shadow_total', {'route': ROUTE, 'outcome': 'live_match'}
    )
    assert after == before + 1


def test_bookmark_page_skips_the_billed_offset(env):
    """The probe that feeds ``outcome="floor"`` bills the offset query's skips; the bookmark page has none."""
    env.seed(_linear(400))
    for start in range(0, 300, 100):
        env.record(start, 100)
    env.levers(serve=0, shadow=0)
    with request_read_trace() as plain:
        env.page(300, 20)
    env.levers(serve=100, shadow=0)
    saved, spent = _metered('served')
    with request_read_trace() as bookmark:
        env.page(300, 20)
    print(f'offset=300 limit=20: offset page {plain.reads:g} reads, bookmark page {bookmark.reads:g} reads')
    assert plain.reads >= 320
    assert bookmark.reads <= 20 + list_bookmarks.count_reads(300)
    # Net saving is metered as gross skips avoided minus the proof's own reads.
    after = _metered('served')
    assert (after[0] - saved, after[1] - spent) == (300, 1)
    assert plain.reads - bookmark.reads == (after[0] - saved) - (after[1] - spent)


def _metered(mode):
    saved = REGISTRY.get_sample_value(
        'omi_conversation_list_bookmark_reads_saved_total', {'route': ROUTE, 'mode': mode}
    )
    spent = REGISTRY.get_sample_value(
        'omi_conversation_list_bookmark_reads_spent_total', {'route': ROUTE, 'mode': mode, 'kind': 'count'}
    )
    return saved or 0, spent or 0
