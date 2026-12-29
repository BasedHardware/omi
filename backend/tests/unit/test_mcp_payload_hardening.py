"""Hosted MCP read hardening: response-size admission, memory window continuation,
keyset backing-store degradation, batch-create time budget (synthetic data)."""

import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from database import action_items as action_items_db
from models.memories import MemoryCategory
from utils.mcp_data import clean_action_item
from utils.mcp_server.helpers import conversation_card
from utils.mcp_server import registry
from utils.mcp_server.constants import MCP_CONVERSATION_BATCH_RESPONSE_MAX_CHARS
from utils.mcp_server.errors import ToolExecutionError
from utils.mcp_server.handlers import memories, other
from utils.mcp_server.payloads import admitted_row_count, tool_response_serialized_chars
from utils.memory.read_resilience import MemoryBackingStoreUnavailable, MemoryReadAdmissionDenied
from utils.other.list_budget import ListReadBudget

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)
OWNER = 'synthetic-owner'
CAP = MCP_CONVERSATION_BATCH_RESPONSE_MAX_CHARS


def _rows(count, *, content_chars=20):
    return [
        {'id': f'memory-{i:04}', 'content': 'x' * content_chars, 'created_at': NOW - timedelta(seconds=i)}
        for i in range(count)
    ]


def _window_service(stored):
    service = MagicMock()
    service.read.side_effect = lambda uid, *, limit, offset, **kw: [
        SimpleNamespace(model_dump=lambda row=row, **k: row) for row in stored[offset : offset + limit]
    ]
    return service


def _drain(read_page, **kwargs):
    seen, cursor, pages = [], None, []
    while True:
        page = read_page(cursor_token=cursor, **kwargs)
        pages.append(page)
        seen.extend(row['id'] for row in page['memories'])
        assert page['has_more'] == bool(page.get('next_cursor'))
        cursor = page.get('next_cursor')
        if cursor is None:
            return seen, pages


# -- shared admission helper -------------------------------------------------


def test_admitted_row_count_finds_the_largest_fitting_prefix():
    rows = [{'text': 'y' * 1000} for _ in range(300)]
    count = admitted_row_count(len(rows), lambda n: {'rows': rows[:n]}, 50_000)
    assert tool_response_serialized_chars({'rows': rows[:count]}) <= 50_000
    assert tool_response_serialized_chars({'rows': rows[: count + 1]}) > 50_000


def test_admitted_row_count_keeps_everything_that_fits_and_one_oversized_row():
    assert admitted_row_count(3, lambda n: {'rows': ['a'] * n}, 10_000) == 3
    assert admitted_row_count(0, lambda n: {'rows': []}, 10) == 0
    # One row larger than the budget is still emitted so paging makes progress.
    assert admitted_row_count(2, lambda n: {'rows': ['z' * 500] * n}, 100) == 1


# -- get_memories: bounded source windows -----------------------------------


def test_window_end_continues_into_older_windows_without_duplicates(monkeypatch):
    stored = _rows(520)
    monkeypatch.setattr(memories, 'MemoryService', lambda **kw: _window_service(stored))
    seen, pages = _drain(memories.memories_page_core, uid=OWNER, limit=50, sort='created_desc', cursor_kind='test')
    assert len(seen) == len(set(seen)) == 520
    starts = sorted({page['source_window_start'] for page in pages})
    assert starts == [0, 150, 300, 450]
    assert pages[-1]['has_more'] is False and pages[-1]['scanned_count'] < pages[-1]['source_window_limit']


def test_window_continuation_stops_at_the_compatibility_ceiling(monkeypatch):
    stored = _rows(700)
    monkeypatch.setattr(memories, 'MemoryService', lambda **kw: _window_service(stored))
    seen, pages = _drain(
        memories.memories_page_core, uid=OWNER, limit=100, sort='created_desc', cursor_kind='test', max_scan=400
    )
    assert len(seen) == len(set(seen)) == 400
    assert pages[-1]['has_more'] is False and 'sort=updated_desc' in pages[-1]['coverage']


def test_tampered_window_position_is_an_invalid_cursor(monkeypatch):
    stored = _rows(400)
    monkeypatch.setattr(memories, 'MemoryService', lambda **kw: _window_service(stored))
    filters = {
        'categories': [],
        'sort': 'created_desc',
        'reviewed': None,
        'manually_added': None,
        'updated_after': None,
        'include_activity': False,
        'include_sensitive': True,
    }
    token = memories.encode_cursor(
        kind='test', uid=OWNER, position={'offset': 0, 'window': 10_000, 'window_limit': 150}, filters=filters
    )
    with pytest.raises(ToolExecutionError) as excinfo:
        memories.memories_page_core(OWNER, limit=50, sort='created_desc', cursor_kind='test', cursor_token=token)
    assert excinfo.value.code == -32602


# -- get_memories: response-size cap ------------------------------------------


def test_oversized_memory_page_is_capped_and_resumes_after_the_last_row(monkeypatch):
    stored = _rows(150, content_chars=4_000)
    monkeypatch.setattr(memories, 'MemoryService', lambda **kw: _window_service(stored))
    kwargs = dict(uid=OWNER, limit=100, sort='created_desc', cursor_kind='test', max_response_chars=CAP)
    first = memories.memories_page_core(**kwargs)
    assert tool_response_serialized_chars(first) <= CAP
    assert first['truncated_by'] == 'response_size' and first['has_more'] is True
    assert 0 < first['returned_count'] < 100
    seen, pages = _drain(memories.memories_page_core, **kwargs)
    assert seen == [row['id'] for row in stored]
    assert all(tool_response_serialized_chars(page) <= CAP for page in pages)


def test_keyset_page_cap_resumes_inside_the_same_keyset_page(monkeypatch):
    stored = _rows(40, content_chars=6_000)
    service = MagicMock()

    def read_page(uid, *, limit, cursor=None, **kwargs):
        start = int(cursor or 0)
        chunk = stored[start : start + limit]
        nxt = str(start + len(chunk)) if start + len(chunk) < len(stored) else None
        return SimpleNamespace(
            memories=[SimpleNamespace(model_dump=lambda row=row, **k: row) for row in chunk],
            next_cursor=nxt,
            truncated=False,
        )

    service.read_page.side_effect = read_page
    monkeypatch.setattr(memories, 'MemoryService', lambda **kw: service)
    seen, pages = _drain(
        memories.memories_page_core,
        uid=OWNER,
        limit=30,
        sort='updated_desc',
        cursor_kind='test',
        max_response_chars=CAP,
    )
    assert seen == [row['id'] for row in stored]
    assert any(page.get('truncated_by') == 'response_size' for page in pages)


# -- get_memories: keyset backing-store failures (S2-13 / internal errors) -----


def _keyset_service(failures):
    """read_page yields two rows per call; ``failures`` maps call index -> exception."""
    stored = _rows(10)
    calls = {'n': 0}
    service = MagicMock()

    def read_page(uid, *, limit, cursor=None, **kwargs):
        index = calls['n']
        calls['n'] += 1
        if index in failures:
            raise failures[index]
        start = int(cursor or 0)
        chunk = stored[start : start + 2]
        return SimpleNamespace(
            memories=[SimpleNamespace(model_dump=lambda row=row, **k: row) for row in chunk],
            next_cursor=str(start + 2),
            truncated=False,
        )

    service.read_page.side_effect = read_page
    service.read.side_effect = _window_service(stored).read.side_effect
    return service, calls


def test_keyset_failure_after_rows_returns_them_with_a_resuming_cursor(monkeypatch):
    service, calls = _keyset_service(
        {1: MemoryBackingStoreUnavailable('Historical memory unavailable', stream='historical')}
    )
    monkeypatch.setattr(memories, 'MemoryService', lambda **kw: service)
    page = memories.memories_page_core(OWNER, limit=5, sort='updated_desc', cursor_kind='test')
    assert [row['id'] for row in page['memories']] == ['memory-0000', 'memory-0001']
    assert page['has_more'] is True and page['scan_truncated'] is True
    following = memories.memories_page_core(
        OWNER, limit=2, sort='updated_desc', cursor_kind='test', cursor_token=page['next_cursor']
    )
    assert [row['id'] for row in following['memories']] == ['memory-0002', 'memory-0003']


def test_keyset_loop_never_spends_a_third_read_on_one_request_budget(monkeypatch):
    service, calls = _keyset_service({2: MemoryReadAdmissionDenied()})
    monkeypatch.setattr(memories, 'MemoryService', lambda **kw: service)
    budget = ListReadBudget(deadline_monotonic=time.monotonic() + 24)
    page = memories.memories_page_core(OWNER, limit=20, sort='scoring_desc', cursor_kind='test', budget=budget)
    assert calls['n'] == 2
    assert len(page['memories']) == 4 and page['has_more'] is True


def test_first_page_keyset_failure_serves_the_source_window(monkeypatch):
    down = MemoryBackingStoreUnavailable('Memory cursor unavailable', stream='cursor')
    service, calls = _keyset_service({0: down, 1: down})
    monkeypatch.setattr(memories, 'MemoryService', lambda **kw: service)
    fallbacks = []
    monkeypatch.setattr(memories, 'record_fallback', lambda **kw: fallbacks.append(kw))
    page = memories.memories_page_core(OWNER, limit=4, sort='updated_desc', cursor_kind='test')
    assert [row['id'] for row in page['memories']] == [f'memory-{i:04}' for i in range(4)]
    assert page['coverage'].startswith('degraded') and page['has_more'] is True
    assert fallbacks and fallbacks[0]['to_mode'] == 'source_window'
    # While the keyset reader stays down, the degraded cursor keeps paging the window.
    following = memories.memories_page_core(
        OWNER, limit=4, sort='updated_desc', cursor_kind='test', cursor_token=page['next_cursor']
    )
    assert [row['id'] for row in following['memories']] == [f'memory-{i:04}' for i in range(4, 8)]
    assert calls['n'] == 2 and following['coverage'].startswith('degraded')


def test_resumed_keyset_failure_is_a_retryable_unavailable_error(monkeypatch):
    service, _ = _keyset_service({})
    monkeypatch.setattr(memories, 'MemoryService', lambda **kw: service)
    first = memories.memories_page_core(OWNER, limit=2, sort='updated_desc', cursor_kind='test')
    service.read_page.side_effect = MemoryBackingStoreUnavailable('Historical memory unavailable', stream='historical')
    with pytest.raises(ToolExecutionError) as excinfo:
        memories.memories_page_core(
            OWNER, limit=2, sort='updated_desc', cursor_kind='test', cursor_token=first['next_cursor']
        )
    assert excinfo.value.code == -32009 and 'same cursor' in excinfo.value.message


# -- get_memories: include_activity hint --------------------------------------


@pytest.mark.parametrize(('include_activity', 'expect_note'), [(True, True), (False, False)])
def test_include_activity_without_activity_rows_points_to_screen_activity(monkeypatch, include_activity, expect_note):
    monkeypatch.setattr(memories, 'MemoryService', lambda **kw: _window_service(_rows(5)))
    monkeypatch.setattr(
        memories,
        'authorize_memory_external_default_memory_read',
        lambda *a, **k: SimpleNamespace(allowed=True),
    )
    result = memories.get_memories(
        OWNER, {'include_activity': include_activity}, SimpleNamespace(app_id='a', key_id='k', uid=OWNER)
    )
    assert ('get_screen_activity' in result.get('note', '')) is expect_note


# -- get_screen_activity / get_daily_summaries --------------------------------


def _screen_row(i):
    return {
        'id': f's{i:04}',
        'timestamp': f'2026-12-01 10:{i // 60:02}:{i % 60:02}.000',
        'appName': 'Editor',
        'windowTitle': 'synthetic.py',
        'ocrText': 'o' * 2_000,
    }


def test_screen_activity_page_is_capped_and_resumes_after_the_last_emitted_row(monkeypatch):
    rows = [_screen_row(i) for i in range(400)]
    calls = []

    def page(uid, *, limit, after=None, **kwargs):
        calls.append(after)
        start = 0 if after is None else next(i for i, row in enumerate(rows) if row['id'] == after[1]) + 1
        chunk = rows[start : start + limit]
        return chunk, start + limit < len(rows)

    monkeypatch.setattr(other.screen_activity_db, 'get_screen_activity_page', page)
    arguments = {'start_date': '2026-12-01', 'end_date': '2026-12-01', 'timezone': 'UTC', 'limit': 1000}
    seen = []
    while True:
        result = other.get_screen_activity(OWNER, arguments)
        assert tool_response_serialized_chars(result) <= CAP
        seen.extend(row['id'] for row in result['screen_activity'])
        if 'next_cursor' not in result:
            break
        arguments = {**arguments, 'cursor': result['next_cursor']}
    assert seen == [row['id'] for row in rows]
    assert len(calls) > 1


def test_rest_screen_activity_core_is_not_capped(monkeypatch):
    rows = [_screen_row(i) for i in range(100)]
    monkeypatch.setattr(other.screen_activity_db, 'get_screen_activity_page', lambda *a, **k: (rows, False))
    result = other.screen_activity_core(
        OWNER, start=None, end=None, app=None, summary=False, group_by='none', limit=1000, cursor_kind='rest'
    )
    assert len(result['screen_activity']) == 100 and 'truncated_by' not in result


def test_hosted_daily_summaries_are_capped_but_rest_handler_keeps_whole_pages(monkeypatch):
    summaries = [{'date': f'2026-11-{30 - i:02}', 'overview': 'd' * 12_000} for i in range(20)]
    monkeypatch.setattr(
        other.daily_summaries_db,
        'get_daily_summaries',
        lambda uid, *, limit, offset, **kw: summaries[offset : offset + limit],
    )
    monkeypatch.setattr(other, '_mcp_daily_summary_payload', lambda uid, row, zone, **kw: dict(row))
    monkeypatch.setattr(other, '_mcp_can_read_memories', lambda ctx: False)

    slim = registry.execute_tool(OWNER, 'get_daily_summaries', {'limit': 20, 'fields': ['date']})
    assert slim['daily_summaries'] == [{'date': s['date']} for s in summaries]
    assert 'truncated_by' not in slim
    token = other.get_daily_summaries(OWNER, {'limit': 1, 'fields': ['date']})['next_cursor']
    with pytest.raises(ToolExecutionError) as exc:
        other.get_daily_summaries(OWNER, {'cursor': token, 'fields': ['overview']})
    assert exc.value.code == -32602
    whole = other.get_daily_summaries(OWNER, {'limit': 20})
    assert len(whole['daily_summaries']) == 20 and 'next_cursor' not in whole

    seen, arguments = [], {'limit': 20}
    while True:
        page = registry.execute_tool(OWNER, 'get_daily_summaries', arguments)
        assert tool_response_serialized_chars(page) <= CAP
        seen.extend(row['date'] for row in page['daily_summaries'])
        if 'next_cursor' not in page:
            break
        assert page['has_more'] is True and page['truncated_by'] == 'response_size'
        arguments = {'limit': 20, 'cursor': page['next_cursor']}
    assert seen == [row['date'] for row in summaries]


def _chat(monkeypatch, texts):
    rows = [{'id': f'm{i}', 'text': text, 'sender': 'ai', 'type': 'text'} for i, text in enumerate(texts)]
    monkeypatch.setattr(
        other.chat_db,
        'get_messages',
        lambda uid, *, limit, offset, **_: [dict(r) for r in rows[offset : offset + limit]],
    )
    return rows


def _drain_chat():
    pages, arguments = [], {}
    while True:
        page = registry.execute_tool(OWNER, 'get_chat_messages', arguments)
        assert tool_response_serialized_chars(page) <= CAP
        pages.append(page['messages'])
        if 'next_cursor' not in page:
            return pages
        arguments = {'cursor': page['next_cursor']}


def test_hosted_chat_messages_are_capped_but_rest_handler_keeps_whole_pages(monkeypatch):
    rows = _chat(monkeypatch, ['r' * 9_000] * 60)
    pages = _drain_chat()
    assert len(pages) > 2
    assert [m['id'] for page in pages for m in page] == [row['id'] for row in rows]
    assert all(m['text'] == 'r' * 9_000 for page in pages for m in page)
    assert len(other.get_chat_messages(OWNER, {})['messages']) == 50


def test_short_hosted_chat_page_is_whole_and_has_no_cursor(monkeypatch):
    _chat(monkeypatch, ['short reply'] * 50)
    page = registry.execute_tool(OWNER, 'get_chat_messages', {})
    assert len(page['messages']) == 50 and 'next_cursor' not in page
    _chat(monkeypatch, [])
    assert registry.execute_tool(OWNER, 'get_chat_messages', {}) == {'messages': []}


@pytest.mark.parametrize(
    'giant', ['x' * 200_000, '한' * 30_000, 'x' * 40_000 + '"' * 40_000], ids=['plain', 'korean', 'uneven']
)
def test_one_chat_message_over_the_budget_is_shortened_and_paging_moves_on(monkeypatch, giant):
    _chat(monkeypatch, ['before', giant, 'after'])
    messages = [m for page in _drain_chat() for m in page]
    assert [m['id'] for m in messages] == ['m0', 'm1', 'm2']
    assert (messages[0]['text'], messages[2]['text']) == ('before', 'after')
    shortened = messages[1]['text'].removesuffix('... [message shortened]')
    assert shortened != messages[1]['text'] and giant.startswith(shortened) and len(shortened) > 5_000


# -- create_memories time budget ----------------------------------------------


def test_create_memories_stops_starting_items_after_its_time_budget(monkeypatch):
    clock = {'now': 0.0}
    monkeypatch.setattr(memories, 'time', SimpleNamespace(monotonic=lambda: clock['now']))
    monkeypatch.setattr(memories, '_require_memory_write_grant', lambda *a, **k: None)
    monkeypatch.setattr(memories, 'identify_category_for_memory', lambda content: MemoryCategory.other)
    charged = []
    monkeypatch.setattr(memories, '_charge_memories_create', lambda uid, ctx: charged.append(uid))

    def slow_create(uid, memory, *, operation, upsert_vector=False):
        clock['now'] += 20.0
        return SimpleNamespace(id=f'id-{clock["now"]}')

    monkeypatch.setattr(memories, '_create_one_memory', slow_create)
    items = [{'content': f'fact {i}', 'category': 'other'} for i in range(5)]
    result = memories.create_memories(OWNER, {'items': items})
    statuses = [row['status'] for row in result['results']]
    assert statuses == ['created', 'created', 'created', 'error', 'error']
    assert result['results'][3]['error']['code'] == 'unavailable'
    assert len(charged) == 3


def test_hosted_memory_projection_admits_100_rows_and_binds_cursor(monkeypatch):
    stored = _rows(101, content_chars=70)
    for row in stored:
        row.update({f"ledger_{i}": None for i in range(38)})
        row.update(
            category="other",
            manually_added=False,
            reviewed=False,
            visibility="private",
            memory_tier="long_term",
            updated_at=NOW,
            subject_attribution="user",
            tags=["work"],
            evidence=[
                {
                    "source_type": "conversation",
                    "source_id": "conv",
                    "captured_at": NOW - timedelta(days=8),
                    "capture_confidence": 0.9,
                    "quote_refs": [{"text": "x" * 1140}],
                }
            ],
        )
    monkeypatch.setattr(memories, 'MemoryService', lambda **kw: _window_service(stored))
    monkeypatch.setattr(
        memories, 'authorize_memory_external_default_memory_read', lambda *a, **k: SimpleNamespace(allowed=True)
    )

    def read(**args):
        return memories.get_memories(OWNER, args, SimpleNamespace(uid=OWNER))

    page = read(limit=100)
    assert page["returned_count"] == 100 and tool_response_serialized_chars(page) <= CAP
    row = page["memories"][0]
    assert row["source_id"] == row["conversation_id"] == "conv" and row["is_backfill"]
    assert row["source_type"] == "conversation" and row["capture_confidence"] == 0.9
    assert "evidence" not in row and "ledger_0" not in row
    assert read(limit=1, include_evidence=True)["memories"][0]["evidence"] == stored[0]["evidence"]
    assert read(limit=1, fields=["source_id"])["memories"] == [{"id": "memory-0000", "source_id": "conv"}]
    assert read(limit=100, exclude_backfill=True)["memories"] == []
    for change in ({"fields": ["content"]}, {"include_evidence": True}, {"exclude_backfill": True}):
        with pytest.raises(ToolExecutionError) as exc:
            read(cursor=page["next_cursor"], **change)
        assert exc.value.code == -32602
    with pytest.raises(ToolExecutionError) as exc:
        read(fields=["ledger_0"])
    assert exc.value.code == -32602


def test_hosted_memory_source_types_and_backfill_boundary():
    for source, manual, expected in [
        ("integration:mail", False, "integration:mail"),
        ("chat", False, "chat"),
        ("api", True, "manual"),
        ("api", False, "unknown"),
    ]:
        row = memories._compact_memory(
            {
                "id": "m",
                "manually_added": manual,
                "created_at": NOW,
                "source_at": NOW - timedelta(days=7),
                "evidence": [{"source_type": source, "source_id": "s"}],
            },
            None,
            False,
        )
        assert row["source_type"] == expected and row["source_id"] == "s" and not row["is_backfill"]


def test_action_item_owner_and_conversation_backfill():
    assert clean_action_item({})["owner"] is None
    assert clean_action_item({"owner": "other"})["owner"] == "other"
    card = {"id": "c", "arrival_at": NOW, "started_at": NOW - timedelta(days=8)}
    assert conversation_card(card)["is_backfill"]
    assert not conversation_card({**card, "finished_at": NOW - timedelta(days=7)})["is_backfill"]


def test_excluded_backfill_can_page_through_an_empty_keyset(monkeypatch):
    stored = _rows(5)
    for row in stored[:4]:
        row["evidence"] = [{"captured_at": NOW - timedelta(days=9)}]

    def read_page(uid, *, limit, cursor=None, **kwargs):
        start = int(cursor or 0)
        chunk = stored[start : start + limit]
        return SimpleNamespace(
            memories=[SimpleNamespace(model_dump=lambda row=row, **k: row) for row in chunk],
            next_cursor=str(start + limit) if start + limit < len(stored) else None,
            truncated=False,
        )

    monkeypatch.setattr(memories, "MemoryService", lambda **kw: SimpleNamespace(read_page=read_page))
    options = dict(
        limit=2,
        sort="updated_desc",
        cursor_kind="get_memories",
        exclude_backfill=True,
        budget=ListReadBudget(deadline_monotonic=time.monotonic() + 24),
    )
    page = memories.memories_page_core(OWNER, **options)
    assert page["memories"] == [] and page["has_more"]
    following = memories.memories_page_core(OWNER, cursor_token=page["next_cursor"], **options)
    assert [m["id"] for m in following["memories"]] == ["memory-0004"]


def test_redacted_memory_evidence_does_not_supply_confidence_or_backfill(monkeypatch):
    row = _rows(1)[0]
    row.update(
        conversation_id="hidden",
        evidence=[
            {
                "source_id": "hidden",
                "source_type": "conversation",
                "capture_confidence": 0.9,
                "redaction_status": "redacted",
                "captured_at": NOW - timedelta(days=10),
            }
        ],
    )
    monkeypatch.setattr(memories, "MemoryService", lambda **kw: _window_service([row]))
    monkeypatch.setattr(
        memories, "authorize_memory_external_default_memory_read", lambda *a, **k: SimpleNamespace(allowed=True)
    )
    result = memories.get_memories(OWNER, {"exclude_backfill": True, "include_evidence": True}, SimpleNamespace())
    memory = result["memories"][0]
    assert memory["evidence"] == [] and memory["source_id"] is None and not memory["is_backfill"]
    assert memory["capture_confidence"] is None and memory["veracity"] is None


def test_mcp_action_query_preserves_absent_owner(monkeypatch):
    doc = SimpleNamespace(id="task", to_dict=lambda: {"description": "task"})
    monkeypatch.setattr(action_items_db, "budgeted_stream_iter", lambda *args: [doc])
    for preserve, expected in ((True, None), (False, "unknown")):
        rows, _ = action_items_db._stream_action_items_bounded(MagicMock(), max_docs=1, preserve_missing_owner=preserve)
        assert clean_action_item(rows[0])["owner"] == expected
