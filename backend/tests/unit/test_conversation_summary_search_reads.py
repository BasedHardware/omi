"""Writing a conversation summary must never use the wider memory or task scans.

Summaries search on every conversation, tens of thousands of times a day. The composer stays off
the memory scan through ``vector_only`` and ``owner_summary``; the notes agent, which searches as
the owner, stays on the newest page through ``newest_rows_only``.
"""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from database import _client, vector_db
from tests.unit import test_action_item_search_reach as tasks
from tests.unit import test_recent_word_candidates as memories
from utils.agent_capabilities import search as agent_search
from utils.conversations import notes_agent_tools, notes_task_context
from utils.conversations.notes_agent_tools import NotesToolbox
from utils.memory.memory_service import MemoryService
from utils.other.list_budget import ListReadBudget
from utils.summary_context import composer_context

NOW = datetime.now(timezone.utc)

_offline = memories._offline
account = tasks.account


@pytest.fixture
def store(monkeypatch):
    saved = memories._Store(['The locker code is 4471', *memories._filler(1500)])
    monkeypatch.setattr(vector_db, 'query_memory_vector_candidates', lambda *a, **k: SimpleNamespace(hits=[]))
    monkeypatch.setattr(_client, 'db', saved)
    monkeypatch.setattr(agent_search, 'MemoryService', lambda: MemoryService(db_client=saved))
    return saved


def _toolbox(uid):
    return NotesToolbox(uid=uid, conversation_id='c1', started_at=NOW, finished_at=NOW)


def test_the_summary_composer_does_not_scan_memories(store):
    summary = {'structured': {'title': 'Locker code', 'overview': 'Locker code for the gym'}, 'transcript_segments': []}
    assert composer_context.retrieval_queries([summary])

    budget = ListReadBudget.for_request(None, route='summary-test', seconds=20)
    composer_context._search_memories(memories.UID, [summary], budget=budget)
    assert store.reads == 0

    memories._service_search(store)  # A person's own search of the same account does scan.
    assert store.reads == 1000


@pytest.mark.asyncio
async def test_the_notes_agent_reads_only_the_newest_page_of_memories(store):
    assert await _toolbox(memories.UID).search_memories('locker code') == {'memories': []}
    assert store.reads == 100

    memories._service_search(store)  # The limit ends with the notes search.
    assert store.reads == 1100


@pytest.mark.asyncio
async def test_the_notes_agent_reads_only_the_newest_open_tasks(account):
    account.rows = [tasks._task(i) for i in range(1100)]

    assert await _toolbox(tasks.UID).search_tasks('canoe permit') == {'tasks': []}
    assert tasks._reads(account) <= 140  # 100 open tasks, the slack for deleted ones and an empty query

    account.ledger.clear()
    tasks._search('canoe permit')
    assert tasks._reads(account) > 1000


@pytest.mark.asyncio
async def test_the_notes_agent_reads_no_task_of_a_deleted_conversation(monkeypatch):
    hits = [{'ref': f'action_items/{name}', 'snippet': name} for name in ('living', 'of the deleted')]

    async def found(*_args):
        return hits

    toolbox = _toolbox(tasks.UID)
    monkeypatch.setattr(toolbox, '_owner_search', found)
    asked = []
    monkeypatch.setattr(notes_agent_tools, 'living_tasks', lambda uid, ids: asked.append((uid, ids)) or {'living'})
    assert await toolbox.search_tasks('canoe') == {'tasks': [{'id': 'living', 'text': 'living'}]}
    assert asked == [(tasks.UID, ['living', 'of the deleted'])]


@pytest.mark.asyncio
async def test_a_past_meeting_lists_no_task_that_a_deleted_conversation_reworded(monkeypatch):
    deleted = {'provenance': [{'kind': 'conversation', 'id': 'past'}, {'kind': 'conversation', 'id': 'gone'}]}
    rows = [{'description': 'its own', 'conversation_id': 'past'}, {'description': 'reworded', **deleted}]

    def listed(_uid, *, extra_fields=(), **_asked):
        return [
            {k: v for k, v in row.items() if k in ('description', 'conversation_id', *extra_fields)} for row in rows
        ]

    async def read(_ref):
        return {'structured': {'title': 'Past'}}

    monkeypatch.setattr(notes_task_context.action_items_db, 'get_action_items', listed)
    monkeypatch.setattr(notes_task_context, 'deleted_ids', lambda uid, ids: {'gone'} & set(ids))
    toolbox = _toolbox(tasks.UID)
    toolbox.seen_conversations.add('past')
    monkeypatch.setattr(toolbox, '_search', SimpleNamespace(read=read))
    assert (await toolbox.get_past_meeting('past'))['open_tasks'] == ['its own']
