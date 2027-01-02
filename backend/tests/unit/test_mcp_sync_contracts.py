"""Hosted MCP sync and provenance contracts (synthetic data).

Covers the ingest watermark under a stalled card, truthful ``effective_limit`` on budget-capped
pages, ISO-8601 date bounds, action-item ``source_started_at`` and response budget, card
``revision`` and the partial ``search_transcripts`` warning.
"""

import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import jsonschema
import pytest

from database import conversation_markers, mcp_conversation_pages
from database.transcript_search import TranscriptScanPage, TranscriptScanRow
from utils import mcp_dates
from utils.mcp_server.constants import MCP_CONVERSATION_BATCH_RESPONSE_MAX_CHARS
from utils.mcp_server.errors import ToolExecutionError
from utils.mcp_server.handlers import action_items, conversations, transcripts
from utils.mcp_server.helpers import CONVERSATION_KINDS, conversation_card
from utils.mcp_server.payloads import json_safe, tool_response_serialized_chars
from utils.mcp_server.registry import TOOLS_BY_NAME

pytestmark = pytest.mark.usefixtures('nothing_deleted')

OWNER = 'synthetic-sync-owner'
T0 = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)


def _validate(result, tool):
    jsonschema.validate(json_safe(result), TOOLS_BY_NAME[tool].output_schema)


# 1. Ingest watermark: a stalled card must not pin next_ingested_since.


@pytest.fixture
def feed(monkeypatch):
    monkeypatch.setattr(mcp_conversation_pages, 'deleted_ids', lambda uid, ids, **kwargs: set())
    now = datetime.now(timezone.utc)
    rows = {}
    client = MagicMock()
    query = client.collection.return_value.document.return_value.collection.return_value
    for method in ('where', 'order_by', 'select', 'limit'):
        getattr(query, method).return_value = query
    bookmark = None

    def start_after(position):
        nonlocal bookmark
        bookmark = position
        return query

    def stream(**kwargs):
        nonlocal bookmark
        floor = query.where.call_args.kwargs['filter'].value
        ordered = sorted((row['arrival_at'], cid) for cid, row in rows.items() if row['arrival_at'] >= floor)
        if bookmark:
            ordered = [key for key in ordered if key > (bookmark['arrival_at'], bookmark['__name__'])]
        bookmark = None
        return [
            SimpleNamespace(
                id=cid,
                update_time=rows[cid].get('_written', now),
                to_dict=lambda cid=cid: {k: v for k, v in rows[cid].items() if k != '_written'},
            )
            for _, cid in ordered[: query.limit.call_args.args[0]]
        ]

    query.start_after.side_effect = start_after
    query.document.side_effect = lambda cid: cid
    query.stream.side_effect = stream
    monkeypatch.setattr(mcp_conversation_pages, 'get_firestore_client', lambda: client)
    return now, rows


def _card(arrival, status='completed', **extra):
    return {'arrival_at': arrival, 'clock': 'device', 'created_at': arrival, 'status': status, **extra}


def _ingest(since, **arguments):
    return conversations.get_conversations(OWNER, {'ingested_since': since, **arguments})


def test_one_stalled_card_no_longer_pins_the_watermark_behind_completed_cards(feed):
    # The 2026-12-14 repro: one card stuck in processing for 19h held next_ingested_since at its
    # arrival, so every poll re-fetched the ~94 cards that completed after it.
    now, rows = feed
    stuck_at = now - timedelta(hours=19)
    rows['stuck'] = _card(stuck_at, 'processing', _written=stuck_at + timedelta(minutes=2))
    for i in range(5):
        rows[f'done-{i}'] = _card(now - timedelta(hours=18 - i))
    page = _ingest((now - timedelta(days=1)).isoformat(), limit=50)
    assert [c['id'] for c in page['conversations']] == [f'done-{i}' for i in range(5)]
    watermark = datetime.fromisoformat(page['next_ingested_since'])
    assert watermark >= now - timedelta(seconds=61)
    assert page['pending_ids'] == ['stuck']
    _validate(page, 'get_conversations')
    # The next poll does not re-deliver the completed cards.
    assert _ingest(page['next_ingested_since'])['conversations'] == []


def test_a_long_live_recording_still_being_written_holds_the_watermark(feed):
    # arrival_at is stamped once at creation, so a two-hour live capture is old by arrival but alive
    # by its document writes: it must keep pinning so it is delivered when it completes.
    now, rows = feed
    started = now - timedelta(hours=2)
    rows['live'] = _card(started, 'in_progress', _written=now - timedelta(minutes=1))
    rows['fresh'] = _card(now - timedelta(minutes=5), 'processing', _written=now - timedelta(minutes=5))
    rows['done'] = _card(now - timedelta(minutes=30))
    page = _ingest((now - timedelta(days=1)).isoformat())
    assert datetime.fromisoformat(page['next_ingested_since']) == started
    assert 'pending_ids' not in page
    rows['live']['status'] = 'completed'
    again = _ingest(page['next_ingested_since'])
    assert [c['id'] for c in again['conversations']] == ['live', 'done']


def test_pending_ids_are_bounded(feed):
    now, rows = feed
    old = now - timedelta(hours=3)
    for i in range(mcp_conversation_pages.MCP_INGEST_PENDING_IDS_MAX + 5):
        rows[f'stuck-{i:02d}'] = _card(old + timedelta(seconds=i), 'merging', _written=old)
    since = (now - timedelta(days=1)).isoformat()
    page = _ingest(since)
    assert len(page['pending_ids']) == mcp_conversation_pages.MCP_INGEST_PENDING_IDS_MAX
    # The overflow is not dropped: the page ends before it and the next page names it.
    rest = _ingest(since, cursor=page['next_cursor'])
    assert page['pending_ids'] + rest['pending_ids'] == sorted(k for k in rows if k.startswith('stuck-'))


def test_hidden_stalled_rows_are_never_named(feed):
    now, rows = feed
    old = now - timedelta(hours=3)
    rows['dupe'] = _card(old, 'processing', _written=old, dream_duplicate_of='other')
    rows['stuck'] = _card(old + timedelta(seconds=1), 'processing', _written=old)
    page = _ingest((now - timedelta(days=1)).isoformat())
    assert page['pending_ids'] == ['stuck']


# 2. effective_limit reports the admitted card count when the response budget cuts a page.


def _big_page(count, overview_chars=4000):
    return [
        {
            'id': f'card-{i:03d}',
            'status': 'completed',
            'created_at': T0 - timedelta(minutes=i),
            'started_at': T0 - timedelta(minutes=i),
            'structured': {'title': f'Title {i}', 'overview': 'o' * overview_chars},
        }
        for i in range(count)
    ]


def test_budget_capped_page_reports_the_admitted_count_as_effective_limit(monkeypatch):
    page = _big_page(100)
    monkeypatch.setattr(conversations, 'conversation_cards_page_core', lambda *a, **k: (page, None))
    result = conversations.get_conversations(OWNER, {'limit': 100})
    served = len(result['conversations'])
    assert 0 < served < 100
    assert result['effective_limit'] == served
    assert result['truncated_by'] == 'response_budget'
    assert result['has_more'] and result['next_cursor']
    assert tool_response_serialized_chars(result) <= MCP_CONVERSATION_BATCH_RESPONSE_MAX_CHARS
    _validate(result, 'get_conversations')


def test_uncapped_page_keeps_effective_limit_at_the_requested_limit(monkeypatch):
    page = _big_page(3, overview_chars=10)
    monkeypatch.setattr(conversations, 'conversation_cards_page_core', lambda *a, **k: (page, None))
    result = conversations.get_conversations(OWNER, {'limit': 40})
    assert result['effective_limit'] == 40 and 'truncated_by' not in result


# 3. ISO-8601 start_date / end_date on get_conversations and search_conversations.


@pytest.mark.parametrize(
    'start,end,zone,expected',
    [
        # Exact instants with an offset.
        (
            '2026-12-14T12:39:00-05:00',
            '2026-12-15T07:44:00Z',
            None,
            (datetime(2026, 12, 14, 17, 39, tzinfo=timezone.utc), datetime(2026, 12, 15, 7, 44, tzinfo=timezone.utc)),
        ),
        # A naive datetime is read in the requested timezone.
        (
            '2026-12-14T08:00:00',
            None,
            'America/New_York',
            (datetime(2026, 12, 14, 13, 0, tzinfo=timezone.utc), None),
        ),
        # Date-only keeps the whole-local-day contract.
        (
            '2026-12-14',
            '2026-12-14',
            None,
            (
                datetime(2026, 12, 14, tzinfo=timezone.utc),
                datetime(2026, 12, 14, 23, 59, 59, 999999, tzinfo=timezone.utc),
            ),
        ),
    ],
)
def test_iso_datetime_bounds_are_exact_and_dates_stay_whole_days(start, end, zone, expected):
    start_dt, end_dt, _ = mcp_dates.local_date_window(OWNER, start, end, zone, allow_datetime=True)
    assert (start_dt, end_dt) == expected


@pytest.mark.parametrize('bad', ['yesterday', '2026-13-01', '2026-12-14Tnoon', 20261214, ['2026-12-14']])
def test_garbage_dates_still_fail_cleanly(bad):
    with pytest.raises(ToolExecutionError) as error:
        mcp_dates.local_date_window(OWNER, bad, None, allow_datetime=True)
    assert error.value.code == -32602


def test_datetimes_stay_rejected_where_not_opted_in():
    with pytest.raises(ToolExecutionError, match='Expected YYYY-MM-DD.'):
        mcp_dates.local_date_window(OWNER, '2026-12-14T12:00:00Z', None)


def test_get_conversations_passes_exact_iso_bounds_to_the_page(monkeypatch):
    seen = {}

    def page_core(uid, **kwargs):
        seen.update(kwargs)
        return [], None

    monkeypatch.setattr(conversations, 'conversation_cards_page_core', page_core)
    conversations.get_conversations(
        OWNER, {'start_date': '2026-12-14T12:39:00-05:00', 'end_date': '2026-12-15T07:44:00-05:00'}
    )
    assert seen['start_dt'] == datetime(2026, 12, 14, 17, 39, tzinfo=timezone.utc)
    assert seen['end_dt'] == datetime(2026, 12, 15, 12, 44, tzinfo=timezone.utc)


# 4. Action items: source_started_at and the response budget.


def _items(count, description_chars=40):
    return [
        {
            'id': f'item-{i:03d}',
            'description': f'{i} ' + 'd' * description_chars,
            'completed': False,
            'created_at': T0,
            'updated_at': T0 + timedelta(seconds=i),
            'conversation_id': f'conv-{i % 3}' if i % 4 else None,
        }
        for i in range(count)
    ]


@pytest.fixture
def item_store(monkeypatch, intact_conversation_sources):
    state = {'items': [], 'sources': {}, 'lookups': [], 'list_calls': [], 'sync_calls': []}

    def get_action_items(uid, *, offset, limit, **kwargs):
        state['list_calls'].append(offset)
        return [dict(i) for i in state['items'][offset : offset + limit]]

    def sync_page(uid, *, updated_since, after, limit, budget):
        state['sync_calls'].append(after)
        rows = [i for i in state['items'] if after is None or (i['updated_at'], i['id']) > after]
        return [dict(i) for i in rows[:limit]], (
            (rows[limit - 1]['updated_at'], rows[limit - 1]['id']) if len(rows) > limit else None
        )

    def lookup(uid, ids, **kwargs):
        state['lookups'].append(list(ids))
        return [{'id': cid, **state['sources'][cid]} for cid in ids if cid in state['sources']]

    state['removed'] = set()
    monkeypatch.setattr(conversation_markers, 'deleted_ids', lambda uid, ids, **kw: state['removed'])
    monkeypatch.setattr(action_items.action_items_db, 'get_action_items', get_action_items)
    monkeypatch.setattr(action_items.action_item_sync_db, 'get_action_items_sync_page', sync_page)
    monkeypatch.setattr(action_items.conversations_db, 'get_mcp_conversations_by_id', lookup)
    return state


def test_action_items_carry_source_started_at_from_one_batch_lookup(item_store):
    late = T0 - timedelta(days=11)
    item_store['items'] = _items(8)
    item_store['sources'] = {'conv-1': {'started_at': late}, 'conv-2': {'started_at': None, 'created_at': late}}
    result = action_items.get_action_items(OWNER, {})
    by_id = {i['id']: i for i in result['action_items']}
    assert item_store['lookups'] == [['conv-1', 'conv-2', 'conv-0']]
    assert by_id['item-001']['source_started_at'] == late  # conv-1
    assert by_id['item-002']['source_started_at'] == late  # conv-2 falls back to created_at
    assert by_id['item-003']['source_started_at'] is None  # conv-0 is gone
    assert by_id['item-000']['source_started_at'] is None  # no source conversation
    _validate(result, 'get_action_items')


def test_action_items_without_sources_skip_the_lookup(item_store):
    item_store['items'] = [dict(i, conversation_id=None) for i in _items(3)]
    action_items.get_action_items(OWNER, {})
    assert item_store['lookups'] == []


def test_action_item_page_stops_at_the_budget_and_resumes_at_the_first_item_left_out(item_store):
    item_store['items'] = _items(400, description_chars=600)
    first = action_items.get_action_items(OWNER, {'limit': 400})
    served = len(first['action_items'])
    assert 0 < served < 400 and first['next_cursor']
    assert tool_response_serialized_chars(first) <= MCP_CONVERSATION_BATCH_RESPONSE_MAX_CHARS
    second = action_items.get_action_items(OWNER, {'limit': 400, 'cursor': first['next_cursor']})
    assert item_store['list_calls'][-1] == served
    assert second['action_items'][0]['id'] == f'item-{served:03d}'


def test_action_item_sync_feed_stops_at_the_budget_and_resumes_after_the_last_served_row(item_store):
    item_store['items'] = _items(400, description_chars=600)
    since = (T0 - timedelta(days=1)).isoformat()
    first = action_items.get_action_items(OWNER, {'limit': 400, 'updated_since': since})
    served = first['action_items']
    assert 0 < len(served) < 400 and first['next_cursor']
    assert tool_response_serialized_chars(first) <= MCP_CONVERSATION_BATCH_RESPONSE_MAX_CHARS
    action_items.get_action_items(OWNER, {'limit': 400, 'updated_since': since, 'cursor': first['next_cursor']})
    assert item_store['sync_calls'][-1] == (served[-1]['updated_at'], served[-1]['id'])


# 4b. search_conversations stays inside the response budget and names what it left out.


def test_search_conversations_names_hits_past_the_budget(monkeypatch):
    rows = _big_page(60, overview_chars=4000)
    hits = conversations.ConversationSearchHits(rows, [r['id'] for r in rows], [], vectors_ok=True, keyword_ok=True)
    monkeypatch.setattr(conversations, 'search_conversation_hits', lambda *a, **k: hits)
    result = conversations.search_conversations(OWNER, {'query': 'budget', 'limit': 60})
    served = [c['id'] for c in result['conversations']]
    assert 0 < len(served) < 60
    assert served + result['omitted_ids'] == [r['id'] for r in rows]
    assert result['truncated_by'] == 'response_budget'
    assert tool_response_serialized_chars(result) <= MCP_CONVERSATION_BATCH_RESPONSE_MAX_CHARS
    _validate(result, 'search_conversations')


# 5. Card revision and the partial transcript-scan warning.


def _conv(**overrides):
    base = {
        'id': 'c1',
        'status': 'completed',
        'created_at': T0,
        'started_at': T0,
        'finished_at': T0 + timedelta(minutes=30),
        'updated_at': T0,
        'structured': {'title': 'Standup', 'overview': 'Talked about launch', 'category': 'work', 'emoji': 'x'},
    }
    return {**base, **overrides}


def test_card_revision_is_stable_and_moves_only_with_visible_content():
    revision = conversation_card(_conv())['revision']
    assert revision == conversation_card(_conv(updated_at=T0 + timedelta(hours=3)))['revision']
    assert revision == conversation_card(_conv(started_at=T0.astimezone(ZoneInfo('Asia/Tokyo'))))['revision']
    rewrites = [
        _conv(structured={**_conv()['structured'], 'title': 'Launch sync'}),
        _conv(structured={**_conv()['structured'], 'overview': 'Merged with the 3pm call'}),
        _conv(finished_at=T0 + timedelta(hours=2)),
        _conv(status='processing'),
    ]
    assert all(conversation_card(row)['revision'] != revision for row in rewrites)


def test_list_cards_carry_revision(monkeypatch):
    page = _big_page(2, overview_chars=10)
    monkeypatch.setattr(conversations, 'conversation_cards_page_core', lambda *a, **k: (page, None))
    cards = conversations.get_conversations(OWNER, {})['conversations']
    assert all(isinstance(card['revision'], str) and len(card['revision']) == 16 for card in cards)


@pytest.fixture
def scan(monkeypatch):
    state = {'rows': [], 'exhausted': False}

    def read_page(uid, query, **kwargs):
        return TranscriptScanPage(
            [TranscriptScanRow(row, f'cursor-{i}') for i, row in enumerate(state['rows'])],
            exhausted=state['exhausted'],
        )

    monkeypatch.setattr(transcripts, 'read_transcript_search_page', read_page)
    monkeypatch.setattr(transcripts, 'local_date_window', lambda *a, **k: (None, None, ZoneInfo('UTC')))
    return state


def _spoken(cid, created_at, text='nothing relevant'):
    return {
        'id': cid,
        'status': 'completed',
        'created_at': created_at,
        'structured': {'title': cid},
        'transcript_segments': [{'id': f'{cid}-0', 'text': text, 'start': 0, 'end': 1}],
    }


def test_partial_transcript_miss_says_how_far_back_it_searched(scan):
    scan['rows'] = [_spoken(f'c{i}', T0 - timedelta(days=i)) for i in range(4)]
    result = transcripts.search_transcripts(OWNER, {'query': 'series a'})
    assert result['matches'] == [] and result['complete'] is False
    assert datetime.fromisoformat(result['scanned_through']) == T0 - timedelta(days=3)
    assert 'next_cursor' in result['warning'] and result['next_cursor'] == 'cursor-3'
    _validate(result, 'search_transcripts')


def test_complete_transcript_scan_carries_no_warning(scan):
    scan['rows'], scan['exhausted'] = [_spoken('c0', T0)], True
    result = transcripts.search_transcripts(OWNER, {'query': 'series a'})
    assert result['complete'] is True
    assert 'warning' not in result and 'scanned_through' not in result


def test_partial_scan_with_matches_reports_reach_without_a_warning(scan):
    scan['rows'] = [_spoken('c0', T0, 'the series a closed'), _spoken('c1', T0 - timedelta(days=1))]
    result = transcripts.search_transcripts(OWNER, {'query': 'series a'})
    assert [m['conversation']['id'] for m in result['matches']] == ['c0']
    assert 'warning' not in result and result['scanned_through']


# 6. get_conversations lists what Home shows by default; include_hidden and kind reach the rest.


@pytest.fixture
def cards(monkeypatch):
    monkeypatch.setattr(mcp_conversation_pages, 'deleted_ids', lambda uid, ids, **kwargs: set())
    rows = {}
    client = MagicMock()
    query = client.collection.return_value.document.return_value.collection.return_value
    for method in ('where', 'order_by', 'select'):
        getattr(query, method).return_value = query
    state = {'limit': None, 'after': None, 'offset': 0}

    def limit(n):
        state['limit'] = n
        return query

    def start_after(position):
        state['after'] = (position['created_at'], position['__name__'])
        return query

    def stream(**kwargs):
        ordered = sorted(((row['created_at'], cid) for cid, row in rows.items()), reverse=True)
        if state['after'] is not None:
            ordered = [key for key in ordered if key < state['after']]
        skip, state['after'], state['offset'] = state['offset'], None, 0
        return [
            SimpleNamespace(id=cid, update_time=None, to_dict=lambda cid=cid: dict(rows[cid]))
            for _, cid in ordered[skip : skip + state['limit']]
        ]

    query.limit.side_effect = limit
    query.offset.side_effect = lambda n: state.update(offset=n) or query
    query.start_after.side_effect = start_after
    query.document.side_effect = lambda cid: cid
    query.stream.side_effect = stream
    monkeypatch.setattr(mcp_conversation_pages, 'get_firestore_client', lambda: client)
    return rows


def _stored(i, **extra):
    at = T0 - timedelta(minutes=i)
    return {'status': 'completed', 'created_at': at, 'started_at': at, 'structured': {'title': f't{i}'}, **extra}


def _list_all(**arguments):
    """Follow next_cursor to the end, returning every page."""
    pages, cursor = [], None
    while True:
        page = conversations.get_conversations(OWNER, {**arguments, **({'cursor': cursor} if cursor else {})})
        pages.append(page)
        cursor = page.get('next_cursor')
        if not cursor:
            return pages


def test_default_list_leaves_out_cards_home_hides_and_pages_through_them(cards):
    for i in range(30):
        cards[f'c{i:02d}'] = _stored(i, home_hidden=i % 3 != 0, kind='conversation')
    pages = _list_all(limit=4)
    listed = [c['id'] for page in pages for c in page['conversations']]
    assert listed == [f'c{i:02d}' for i in range(0, 30, 3)]
    assert all(page['conversations'] for page in pages)  # no empty page while has_more
    assert all(c['shown_on_home'] is True and c['kind'] == 'conversation' for p in pages for c in p['conversations'])


def test_default_offset_counts_listed_cards_not_hidden_rows(cards):
    # Newest first: hidden h0, then visible v1..v3. A raw offset would skip h0 and v1 and repeat v2.
    cards.update(h0=_stored(0, home_hidden=True), v1=_stored(1), v2=_stored(2), v3=_stored(3))
    first = conversations.get_conversations(OWNER, {'limit': 2})
    second = conversations.get_conversations(OWNER, {'limit': 2, 'offset': 2})
    assert [c['id'] for c in first['conversations']] == ['v1', 'v2']
    assert [c['id'] for c in second['conversations']] == ['v3']


def test_include_hidden_lists_every_card_with_its_home_flag(cards):
    cards.update(shown=_stored(1, home_hidden=False), junk=_stored(2, home_hidden=True), legacy=_stored(3))
    page = conversations.get_conversations(OWNER, {'include_hidden': True})
    flags = {c['id']: (c['shown_on_home'], c['kind']) for c in page['conversations']}
    assert flags == {
        'shown': (True, 'conversation'),
        'junk': (False, 'conversation'),
        'legacy': (True, 'conversation'),
    }
    _validate(page, 'get_conversations')


def test_kind_filter_reaches_media_that_home_always_hides(cards):
    cards.update(
        talk=_stored(1, kind='conversation', home_hidden=False),
        tv=_stored(2, kind='media', home_hidden=True),
        legacy=_stored(3),
        noise=_stored(4, kind='background', home_hidden=True),
    )
    media = conversations.get_conversations(OWNER, {'kind': 'media'})
    assert [(c['id'], c['kind'], c['shown_on_home']) for c in media['conversations']] == [('tv', 'media', False)]
    assert conversations.get_conversations(OWNER, {'kind': 'media', 'include_hidden': False})['conversations'] == []
    talk = conversations.get_conversations(OWNER, {'kind': 'conversation'})
    assert [c['id'] for c in talk['conversations']] == ['talk', 'legacy']


@pytest.mark.parametrize(
    'arguments', [{'kind': 'podcast'}, {'kind': 'media', 'offset': 5}, {'include_hidden': 'sometimes'}]
)
def test_bad_listing_filters_fail_cleanly(cards, arguments):
    with pytest.raises(ToolExecutionError) as error:
        conversations.get_conversations(OWNER, arguments)
    assert error.value.code == -32602


def test_cursor_is_bound_to_the_listing_filters(cards):
    for i in range(6):
        cards[f'c{i}'] = _stored(i, kind='media' if i % 2 else 'conversation')
    first = conversations.get_conversations(OWNER, {'limit': 1})
    for other in ({'include_hidden': True}, {'kind': 'media'}):
        with pytest.raises(ToolExecutionError):
            conversations.get_conversations(OWNER, {'limit': 1, 'cursor': first['next_cursor'], **other})
    assert conversations.get_conversations(OWNER, {'limit': 1, 'cursor': first['next_cursor']})['conversations']


def test_ingest_feed_leaves_out_hidden_cards_unless_asked(feed):
    now, rows = feed
    rows['shown'] = _card(now - timedelta(minutes=40), home_hidden=False)
    rows['junk'] = _card(now - timedelta(minutes=35), home_hidden=True)
    since = (now - timedelta(hours=1)).isoformat()
    assert [c['id'] for c in _ingest(since)['conversations']] == ['shown']
    assert [c['id'] for c in _ingest(since, include_hidden=True)['conversations']] == ['shown', 'junk']


def test_kind_schema_enum_matches_the_card_kinds():
    schema = TOOLS_BY_NAME['get_conversations'].input_schema['properties']['kind']
    assert tuple(schema['enum']) == CONVERSATION_KINDS


@pytest.mark.parametrize('sync', [False, True])
def test_action_item_marker_pages_advance_over_hidden_rows(item_store, sync):
    item_store['items'] = _items(5)
    item_store['removed'] = {'conv-1'}
    args = {'limit': 1}
    if sync:
        args['updated_since'] = T0.isoformat()
    seen = []
    for _ in range(5):
        out = action_items.get_action_items(OWNER, args)
        seen.extend(item['id'] for item in out['action_items'])
        if 'next_cursor' not in out:
            break
        args['cursor'] = out['next_cursor']
    assert seen == ['item-000', 'item-002', 'item-003', 'item-004']
    assert 'next_cursor' not in out
    assert all('conv-1' not in lookup for lookup in item_store['lookups'])


def test_action_item_marker_search_and_unavailable_checks(item_store, monkeypatch):
    item_store['items'] = _items(2)
    item_store['removed'] = {'conv-1'}
    monkeypatch.setattr(action_items.mcp_action_items, 'search_action_items', lambda *a, **kw: item_store['items'])
    result = action_items.search_action_items(OWNER, {'query': 'test'})
    assert [row['id'] for row in result['action_items']] == ['item-000']
    monkeypatch.setattr(
        conversation_markers,
        'deleted_ids',
        MagicMock(side_effect=conversation_markers.ConversationMarkersUnavailable()),
    )
    with pytest.raises(ToolExecutionError) as error:
        action_items.get_action_items(OWNER, {})
    assert error.value.http_status == 503


def test_action_item_size_cursor_skips_removed_source_before_first_omitted_item(item_store):
    item_store['items'] = _items(4)
    item_store['removed'] = {'conv-1'}
    page = dict(completed=None, due_start=None, due_end=None, limit=4, cursor_kind='get_action_items')
    first, cursor = action_items.action_items_list_page_core(OWNER, **page, max_response_chars=1)
    rest, final = action_items.action_items_list_page_core(OWNER, **page, cursor_token=cursor)
    assert [row['id'] for row in first + rest] == ['item-000', 'item-002', 'item-003']
    assert item_store['list_calls'] == [0, 2]
    assert final is None
