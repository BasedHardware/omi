"""Hosted ingest feed pagination through the masked Firestore reader."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, call

import pytest

from database import mcp_conversation_pages
from utils.mcp_server.errors import ToolExecutionError
from utils.mcp_server.handlers import conversations
from utils.other.list_budget import ListReadBudgetExhausted

pytestmark = pytest.mark.usefixtures('nothing_deleted')

OWNER = 'synthetic-feed-owner'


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
        ordered = sorted(
            (row['arrival_at'], cid)
            for cid, row in rows.items()
            if row.get('arrival_at') is not None and row['arrival_at'] >= floor
        )
        if bookmark:
            ordered = [key for key in ordered if key > (bookmark['arrival_at'], bookmark['__name__'])]
        bookmark = None
        return [
            SimpleNamespace(id=cid, update_time=now, to_dict=lambda cid=cid: rows[cid].copy())
            for _, cid in ordered[: query.limit.call_args.args[0]]
        ]

    query.start_after.side_effect = start_after
    query.document.side_effect = lambda cid: cid
    query.stream.side_effect = stream
    monkeypatch.setattr(mcp_conversation_pages, 'get_firestore_client', lambda: client)
    monkeypatch.setenv('ENCRYPTION_SECRET', 'synthetic-ingest-test-secret-long-enough')
    return now, rows, query


def read(since, **arguments):
    return conversations.get_conversations(OWNER, {'ingested_since': since, **arguments})


def _row(arrival, status='completed', **extra):
    return {'arrival_at': arrival, 'clock': 'device', 'created_at': arrival, 'status': status, **extra}


def test_ingest_feed_orders_by_arrival_and_document_id_and_keeps_last_watermark(feed):
    now, rows, query = feed
    floor = (now - timedelta(hours=2)).isoformat()
    first_at, second_at = now - timedelta(minutes=15), now - timedelta(minutes=10)
    rows.update(
        z=_row(first_at),
        a=_row(first_at),
        later=_row(second_at),
        missing={'status': 'completed'},
        deleted=_row(second_at, deleted=True),
        discarded=_row(second_at, discarded=True),
        hidden=_row(second_at, dream_duplicate_of='a'),
    )
    page = read(floor, limit=2)
    assert [row['id'] for row in page['conversations']] == ['a', 'z']
    assert 'next_ingested_since' not in page
    assert query.where.call_count == 1
    assert query.where.call_args.kwargs['filter'].field_path == 'arrival_at'
    assert query.where.call_args.kwargs['filter'].op_string == '>='
    assert query.order_by.call_args_list == [call('arrival_at'), call('__name__')]
    assert 'transcript_segments' not in query.select.call_args.args[0]
    last = read(floor, cursor=page['next_cursor'], limit=2, timezone='America/New_York')
    assert [row['id'] for row in last['conversations']] == ['later']
    assert not last['has_more']
    assert datetime.fromisoformat(last['next_ingested_since']) >= now - timedelta(seconds=60)


def test_recent_processing_pin_survives_page_and_redelivers_on_completion(feed):
    now, rows, _ = feed
    floor = (now - timedelta(days=2)).isoformat()
    pinned = now - timedelta(minutes=15)
    rows.update(
        old=_row(now - timedelta(hours=25), 'merging'),
        still_processing=_row(pinned, 'processing'),
        discarded=_row(now - timedelta(hours=1), 'in_progress', discarded=True),
        first=_row(now - timedelta(minutes=10)),
        second=_row(now - timedelta(minutes=5)),
    )
    first = read(floor, limit=1)
    last = read(floor, limit=1, cursor=first['next_cursor'])
    assert 'next_ingested_since' not in first
    assert datetime.fromisoformat(last['next_ingested_since']) == pinned
    rows['still_processing']['status'] = 'completed'
    poll = read(last['next_ingested_since'])
    assert [row['id'] for row in poll['conversations']] == ['still_processing', 'first', 'second']


@pytest.mark.parametrize(
    'since,options',
    [
        ('2026-12-01T12:00:00', {}),
        ('2026-12-01T12:00:00Z', {'start_date': '2026-12-01'}),
        ('2026-12-01T12:00:00Z', {'end_date': '2026-12-05'}),
        ('2026-12-01T12:00:00Z', {'categories': ['other']}),
        ('2026-12-01T12:00:00Z', {'offset': 1}),
    ],
)
def test_bad_ingest_filters_fail_before_firestore(feed, since, options):
    with pytest.raises(ToolExecutionError) as error:
        read(since, **options)
    assert error.value.code == -32602
    feed[2].where.assert_not_called()


def test_empty_budget_cut_returns_retryable_error(feed, monkeypatch):
    now, _, _ = feed

    def stop(query, budget, **kwargs):
        budget.mark_exhausted('deadline')
        raise ListReadBudgetExhausted('deadline')

    monkeypatch.setattr(mcp_conversation_pages, 'projected_stream_iter', stop)
    with pytest.raises(ToolExecutionError) as error:
        read((now - timedelta(hours=1)).isoformat())
    assert error.value.code == -32009
    assert error.value.http_status == 503


def test_raw_scan_cap_and_cursor_filter_binding(feed, monkeypatch):
    now, rows, query = feed
    floor = (now - timedelta(hours=1)).isoformat()
    monkeypatch.setattr(mcp_conversation_pages, 'MCP_CARD_PAGE_SCAN_BUDGET', 2)
    rows.update(
        tombstone=_row(now - timedelta(minutes=15), deleted=True),
        discarded=_row(now - timedelta(minutes=10), discarded=True),
        completed=_row(now - timedelta(minutes=5)),
    )
    cut = read(floor)
    assert query.limit.call_args.args == (2,)
    assert cut['conversations'] == [] and cut['has_more']
    assert 'next_ingested_since' not in cut
    with pytest.raises(ToolExecutionError, match='Invalid ingest cursor'):
        read(now.isoformat(), cursor=cut['next_cursor'])
    resumed = read(floor, cursor=cut['next_cursor'])
    assert [row['id'] for row in resumed['conversations']] == ['completed']
    assert resumed['next_ingested_since']


def test_marker_hides_ingest_rows_and_unfinished_references(feed, monkeypatch):
    now, rows, _ = feed
    floor = (now - timedelta(days=2)).isoformat()
    rows.update(old=_row(now - timedelta(hours=25), 'processing'), hidden=_row(now), kept=_row(now))
    monkeypatch.setattr(mcp_conversation_pages, 'deleted_ids', lambda uid, ids, **kwargs: {'old', 'hidden'})
    page = read(floor, limit=3)
    assert [row['id'] for row in page['conversations']] == ['kept']
    assert 'old' not in page.get('pending_ids', [])
