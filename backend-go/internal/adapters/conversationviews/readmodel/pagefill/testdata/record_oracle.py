"""Record pagefill goldens from Python's own list readers (SCA-9191, lane apid-conv-pagefill).

Run from backend/ of a BasedHardware/omi checkout (synthetic rows only, no network):

    .venv/bin/python -m pytest -q -p tests.unit.conftest \
        ../backend-go/internal/adapters/conversationviews/readmodel/pagefill/testdata/record_oracle.py

It rewrites oracle.json beside this file. Since 2026-12-23 Python reads the deletion markers inside
the page fill, which Go does outside pagefill (marked.go), so a new recording reads the clock more
often than Go. ``RECORD=<case>,<case>`` records only these cases, without their clock reads, and
keeps the others as they are. The readers run unchanged:
get_conversations_without_photos and get_home_hybrid_conversations, through
_collect_visible_conversation_page and _PageFill, against Python's own in-memory query fake
(tests/unit/test_fsr_wq4_cursor.CountingQuery). Only the seams pagefill takes as functions are
replaced: row preparation, the cursor codec and scope (readable labels instead of HMAC tokens),
and the budget clock, which ticks once per read so a deadline cut lands on a named check.
The route's read-deadline rule (routers/conversations.py get_conversations: the deadline check
before the read, and the prefix taken when the read ends past the deadline) is applied here as
written there, because the readers are called without the route.
"""

import json
import os
from datetime import datetime, timedelta, timezone

import pytest

from database import conversations as db
from tests.unit.test_fsr_wq4_cursor import CountingQuery
from utils.other.list_budget import ListReadBudget

UID = 'synthetic-owner'
T0 = datetime(2026, 10, 19, tzinfo=timezone.utc)
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'oracle.json')
FAR = 10**9


def micros(value):
    return (value - datetime(1970, 1, 1, tzinfo=timezone.utc)) // timedelta(microseconds=1)


def enc(value):
    if isinstance(value, datetime):
        return {'ts': micros(value)}
    if isinstance(value, (list, tuple)):
        return [enc(item) for item in value]
    if isinstance(value, dict):
        return {key: enc(item) for key, item in value.items()}
    return value


def build(*segments, tie=None):
    """Rows newest first. Each segment is (count, flags); ``tie`` = (first, count) share one stamp."""
    flat = [flags for count, flags in segments for _ in range(count)]
    rows = []
    for i, flags in enumerate(flat):
        stamp = T0 - timedelta(seconds=i)
        if tie and tie[0] <= i < tie[0] + tie[1]:
            stamp = T0 - timedelta(seconds=tie[0])
        row = dict(id=f'c{len(flat) - i:04d}', created_at=stamp, status='completed', discarded=False)
        row.update(flags)
        rows.append(row)
    return rows


V = {}
HIDDEN = {'home_hidden': True}
REC = {'recording': True}
DUP = {'dream_duplicate_of': 'x'}
GONE = {'deleted': True}
TOSSED = {'discarded': True}
INDEXED = {'home_list_visible': True}


class Ticks:
    def __init__(self):
        self.n = 0

    def __call__(self):
        value = self.n
        self.n += 1
        return value


class Token:
    """A readable cursor: scope label, created_at micros and id. Python's HMAC token is C5's."""

    @staticmethod
    def encode(timestamp, document_id, scope):
        if not isinstance(timestamp, datetime) or timestamp.tzinfo is None:
            raise ValueError('cursor ordering key must be a timezone-aware timestamp')
        return f'{scope}|{micros(timestamp)}|{document_id}'

    @staticmethod
    def decode(token, scope):
        label, stamp, document_id = token.split('|')
        if label != scope:
            raise ValueError('invalid cursor scope or version')
        return datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=int(stamp)), document_id


CASES = []


def case(name, rows, **params):
    CASES.append(dict(name=name, rows=rows, params=params))


def run(monkeypatch, name, rows, params):
    p = dict(
        limit=50,
        include_discarded=False,
        statuses=['processing', 'completed'],
        sources=[],
        start=None,
        end=None,
        folder_id=None,
        starred=None,
        hide_home=True,
        show_held=True,
        include_recordings=False,
        capture_only=False,
        lever=False,
        lean=True,
        max_docs=25_000,
        deadline=FAR,
        cutoff=None,
        cursor=None,
    )
    p.update(params)
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"conversation_list_cursor":100}' if p['lever'] else '{}')
    monkeypatch.setenv('OMI_LIST_LEAN_SKIP_ENABLED', 'true' if p['lean'] else 'false')
    query = CountingQuery(rows)
    query.counts.update(windows=[], hydrates=[])
    monkeypatch.setattr(db, 'db', query)
    ticks = Ticks()
    budget = ListReadBudget(deadline_monotonic=p['deadline'], max_documents=p['max_docs'], clock=ticks)
    prepared, page = [], {}
    options = dict(
        include_discarded=p['include_discarded'],
        statuses=p['statuses'],
        sources=p['sources'],
        start_date=p['start'],
        end_date=p['end'],
        folder_id=p['folder_id'],
        starred=p['starred'],
        budget=budget,
        list_fields_only=False,
        presentation=True,
        include_recordings=p['include_recordings'],
        capture_only=p['capture_only'],
        hide_home=p['hide_home'],
        show_held=p['show_held'],
        metadata_only=True,
    )

    def record(row, checkpoint):
        prepared.append((None if row is None else row['id'], dict(checkpoint)))

    error = None
    if ticks() >= p['deadline']:
        # Route: _within_list_page_deadline refuses before the read starts.
        budget.mark_exhausted('deadline')
        page = {'storage_rows': 0, 'has_more': True}
    else:
        try:
            if p['cutoff'] is not None:
                db.get_home_hybrid_conversations(
                    UID,
                    limit=p['limit'],
                    cutoff_at=p['cutoff'],
                    cursor=p['cursor'],
                    cursor_page=page,
                    on_prepared=record,
                    **options,
                )
            else:
                db.get_conversations_without_photos(
                    UID,
                    p['limit'],
                    0,
                    cursor=p['cursor'],
                    cursor_page=page,
                    list_route='conversations',
                    on_prepared=record,
                    **options,
                )
        except db.HomeCursorInvalid as exc:
            error = type(exc).__name__
        if error is None and ticks() >= p['deadline']:
            # Route: a read that ends past the deadline returns the prepared prefix.
            budget.mark_exhausted('deadline')
            page = prepared[-1][1] if prepared else {'storage_rows': 0, 'has_more': True}

    visibility = db._visibility(
        include_discarded=p['include_discarded'],
        presentation=True,
        include_recordings=p['include_recordings'],
        hide_home=p['hide_home'],
        capture_only=p['capture_only'],
        show_held=p['show_held'],
    )
    scout = db._Scout(sort_field='created_at', include_recordings=p['include_recordings'], hide_home=p['hide_home'])
    return dict(
        name=name,
        rows=rows,
        hidden=[row['id'] for row in rows if not visibility(dict(row))],
        scouted=[row['id'] for row in rows if scout.hidden(row)],
        params=enc({key: value for key, value in p.items() if key not in ('show_held',)}),
        expect=dict(
            error=error,
            windows=query.counts['windows'],
            hydrates=query.counts['hydrates'],
            prepared=[[row_id, enc(checkpoint)] for row_id, checkpoint in prepared],
            page=enc(page),
            truncated=budget.truncated,
            charged=budget.docs_scanned,
            ticks=ticks.n,
        ),
    )


def walk(name, rows, pages, **params):
    """Consecutive pages by cursor; each page is its own case, named ``<name>-p<n>``."""
    for n in range(1, pages + 1):
        case(f'{name}-p{n}', rows, walk=name, **params)


# --- plain list: page one, hidden runs, boundaries, ties ---------------------------------------
case('home-page-one', build((60, V)))
case('home-page-one-cursor', build((60, V)), lever=True)
case('home-hidden-run-3', build((10, V), (3, HIDDEN), (60, V)), lever=True)
case('home-hidden-run-600', build((10, V), (600, HIDDEN), (100, V)), lever=True)
case('home-hidden-run-600-recording', build((10, V), (600, REC), (100, V)))
walk('home-hidden-run-600-walk', build((10, V), (600, HIDDEN), (100, V)), 4, lever=True)
walk('home-boundary-exact', build((50, V)), 2, lever=True)
walk('home-tied-created-at', build((7, V), tie=(2, 3)), 4, limit=2, lever=True)
case('home-short-end', build((5, V), (20, HIDDEN), (5, V)))
case('home-cursor-lever-off', build((5, V)), limit=3)
case('home-prepare-none', build((2, V), (1, {'prep_none': True}), (4, V)), limit=4, lever=True)
# --- lean refills ------------------------------------------------------------------------------
case('lean-refill', build((30, V), (150, HIDDEN), (100, V)))
case('lean-refill-full-predicate-hides', build((10, V), (80, HIDDEN), (5, V), (1, DUP), (100, V)))
case('lean-refill-scout-cannot-explain', build((10, V), (150, DUP), (100, V)))
case('lean-refill-tombstones', build((10, V), (150, GONE), (100, V)), lever=True)
case('lean-prepare-none', build((10, V), (80, HIDDEN), (2, {'prep_none': True}), (100, V)), lever=True)
case('lean-kill-switch', build((30, V), (150, HIDDEN), (100, V)), lean=False)
case('lean-refill-cap-mid-window', build((10, V), (40, HIDDEN), (2, V), (600, HIDDEN), (50, V)), lever=True)
# --- archive (include_discarded=true, offset 0) ------------------------------------------------
archive = build((2, V), (1, TOSSED), (1, GONE), (2, V), (1, REC), (1, {'status': 'failed'}), (6, V))
case('archive-page-one', archive, include_discarded=True, hide_home=False, show_held=False, limit=5)
walk('archive-cursor', archive, 3, include_discarded=True, hide_home=False, show_held=False, limit=3, lever=True)
lost = build((2, V), (2, {'prep_none': True}), (6, V))
case('archive-prepare-none', lost, include_discarded=True, hide_home=False, show_held=False, limit=5)
case('archive-prepare-none-cut', build((2, {'prep_none': True}), (6, V)), include_discarded=True, hide_home=False, show_held=False, limit=5, max_docs=2)
case('archive-budget-cut', archive, include_discarded=True, hide_home=False, show_held=False, limit=8, max_docs=6)
# --- document budget ---------------------------------------------------------------------------
case('budget-cut-mid-page', build((60, V)), max_docs=30, lever=True)
case('budget-one-document', build((60, V)), max_docs=1, lever=True)
case('budget-cut-lean-scout', build((10, V), (40, HIDDEN), (200, V)), max_docs=70, lever=True)
case('budget-cut-lean-hydrate', build((10, V), (40, HIDDEN), (200, V)), max_docs=100, lever=True)
case('budget-cut-full-refill', build((10, V), (150, DUP), (100, V)), max_docs=120)
# --- read deadline (budget clock ticks once per read) ------------------------------------------
deadline_rows = build((10, V), (40, HIDDEN), (60, V))
for at in (0, 1, 2, 5, 40, 90, 200, 260):
    case(f'deadline-at-{at}', deadline_rows, deadline=at, lever=True)
# --- filters and their order -------------------------------------------------------------------
mixed = build(
    (3, {'status': 'processing', 'source': 'omi'}),
    (3, {'status': 'completed', 'source': 'friend', 'folder_id': 'f1', 'starred': True}),
    (3, {'status': 'in_progress', 'source': 'omi', 'recording': True}),
    (3, {'status': 'completed', 'source': 'omi', 'folder_id': 'f1', 'starred': False}),
)
case('filter-status-single', mixed, statuses=['completed'], hide_home=False, show_held=False)
case('filter-sources-multi', mixed, statuses=['completed'], sources=['omi', 'friend'], hide_home=False, show_held=False)
case('filter-source-single', mixed, sources=['omi'], hide_home=False, show_held=False)
case('filter-folder-starred', mixed, folder_id='f1', starred=True, hide_home=False, show_held=False)
case('filter-starred-false', mixed, starred=False, hide_home=False, show_held=False)
case('filter-folder-empty', mixed, folder_id='', hide_home=False, show_held=False)
case('filter-dated', mixed, start=T0 - timedelta(seconds=8), end=T0 - timedelta(seconds=2))
case('filter-start-only', mixed, start=T0 - timedelta(seconds=4), lever=True)
case(
    'capture-poll',
    mixed,
    statuses=['in_progress'],
    include_recordings=True,
    capture_only=True,
    hide_home=False,
    show_held=False,
    lever=True,
)
case('archive-filtered', mixed, include_discarded=True, statuses=['completed'], hide_home=False, show_held=False)
# --- v3 Home hybrid: recent slice above the cutoff, then the legacy tail -----------------------
recent_then_tail = build((10, {**V, **INDEXED}), (5, {**HIDDEN, **INDEXED}), (60, V), (5, HIDDEN))
CUT = T0 - timedelta(seconds=15)
hybrid = dict(cutoff=CUT, show_held=False)
case('home-recent-only', build((60, {**V, **INDEXED}), (20, V)), cutoff=T0 - timedelta(seconds=60), show_held=False)
case('home-recent-then-tail', recent_then_tail, **hybrid)
walk('home-hybrid-walk', recent_then_tail, 5, limit=12, **hybrid)
case('home-no-recent', build((40, V)), cutoff=T0 + timedelta(seconds=1), show_held=False)
case('home-recent-stale-bit', build((4, {**V, **INDEXED}), (3, V), (40, V)), cutoff=T0 - timedelta(seconds=7), show_held=False)
case('home-recent-hidden-run', build((5, {**V, **INDEXED}), (600, {**HIDDEN, **INDEXED}), (30, V)), cutoff=T0 - timedelta(seconds=605), show_held=False)
case('home-recent-budget-cut', recent_then_tail, max_docs=12, **hybrid)
case('home-tail-budget-cut', recent_then_tail, max_docs=40, **hybrid)
case('home-hybrid-deadline', recent_then_tail, deadline=60, **hybrid)
case('home-foreign-cursor', recent_then_tail, cursor=f'|{micros(T0)}|c0080', **hybrid)
case('home-recent-cursor-exhausted', recent_then_tail, cursor=f'recent|{micros(T0 - timedelta(seconds=14))}|c0066', **hybrid)


def test_record(monkeypatch):
    monkeypatch.setattr(db, 'prepare_conversation_for_read', lambda row, uid, **_: None if row.get('prep_none') else row)
    monkeypatch.setattr(db.conversation_markers, 'deleted_ids', lambda uid, ids, **_: set())
    monkeypatch.setattr(db, 'query_scope', lambda filters: filters.get('home_branch') or '')
    monkeypatch.setattr(db, 'encode_cursor', Token.encode)
    monkeypatch.setattr(db, 'decode_cursor', Token.decode)
    stream, get_all = CountingQuery.stream, CountingQuery.get_all

    def recorded_stream(self, **kwargs):
        after = self.bookmark
        window = dict(
            filters=[[f.field_path, f.op_string, enc(f.value)] for f in self.filters],
            limit=self.size,
            offset=self.skip,
            after=None if after is None else {'ts': micros(after['created_at']), 'id': after['__name__']},
            at=enc(self.at),
            fields=None if self.fields is None else list(self.fields),
            ids=[],
        )
        self.counts['windows'].append(window)
        for snapshot in stream(self, **kwargs):
            # A row is recorded when the reader pulls it, so a cut row that was read is listed.
            window['ids'].append(snapshot.id)
            yield snapshot

    def recorded_get_all(self, references, **kwargs):
        references = list(references)
        self.counts['hydrates'].append(dict(ids=references, fields=kwargs.get('field_paths')))
        return get_all(self, references, **kwargs)

    monkeypatch.setattr(CountingQuery, 'stream', recorded_stream)
    monkeypatch.setattr(CountingQuery, 'get_all', recorded_get_all)
    out = []
    cursors = {}
    for spec in CASES:
        params = dict(spec['params'])
        chain = params.pop('walk', None)
        if chain is not None:
            if chain in cursors and cursors[chain] is None:
                continue
            params['cursor'] = cursors.get(chain)
        result = run(monkeypatch, spec['name'], spec['rows'], params)
        if chain is not None:
            page = result['expect']['page']
            cursors[chain] = page.get('next_cursor') if page.get('has_more') else None
        out.append(result)
    datasets, names, kept = {}, {}, {}
    only = set(filter(None, os.environ.get('RECORD', '').split(',')))
    if only:
        with open(OUT, encoding='utf-8') as handle:
            old = json.load(handle)
        kept = {item['name']: item for item in old['cases'] if item['name'] not in only}
        assert only <= {item['name'] for item in out}
        out = [item for item in out if item['name'] in only or item['name'] in kept]
        for item in out:
            item['expect']['ticks'] = None
    # Cases share row sets; each set is written once and named by its first case.
    for item in out:
        rows = item.pop('rows')
        key = json.dumps(enc(rows), sort_keys=True)
        if key not in names:
            names[key] = item['name']
            datasets[item['name']] = enc(rows)
        item['data'] = names[key]
    for item in out:
        # A window's result is a contiguous run of its query's order: its first id and size name it.
        for window in item['expect']['windows']:
            ids = window.pop('ids')
            window['first'], window['pulled'] = (ids[0] if ids else None), len(ids)
    out = [kept.get(item['name'], item) for item in out]
    with open(OUT, 'w', encoding='utf-8') as handle:
        handle.write('{"datasets": {\n')
        handle.write(',\n'.join(f'{json.dumps(name)}: {json.dumps(rows, sort_keys=True)}' for name, rows in datasets.items()))
        handle.write('},\n"cases": [\n' + ',\n'.join(json.dumps(item, sort_keys=True) for item in out) + '\n]}\n')
    assert len(out) >= 25
