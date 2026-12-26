"""Exercise the canonical projection with the real visibility, MCP and prompt readers."""

import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from database.conversation_markers import ConversationMarkersUnavailable
from models.memories import Evidence
from models.product_memory import MemoryItem
from tests.unit.test_recent_word_candidates import UID, _Sources, _source
from utils import mcp_memory_reads
from utils.llms import memory as prompts
from utils.mcp_server.handlers import memories as mcp
from utils.memory import canonical_memory_adapter as adapter, memory_service as service, read_resilience


@pytest.fixture
def store(monkeypatch):
    monkeypatch.setattr(read_resilience, '_retry_allowance', read_resilience.RetryAllowance())
    db = _Sources(deleted=['hidden-link'])
    row = db.rows[0]
    row.update(tier='long_term', expires_at=None, ledger_commit_id='commit', ledger_sequence=1)
    row['evidence'] = [_source('summary', source_type='summary', conversation_id='hidden-link')]
    db.rows.append(
        dict(row, memory_id='shared', content='Shared example', evidence=[_source('live'), *row['evidence']])
    )
    db.rows.append(
        dict(
            row,
            memory_id='kept',
            content='Detached example',
            evidence=[_source('edit', source_type='explicit_user_correction')],
        )
    )
    monkeypatch.setattr(adapter, 'indexed_list_reads_enabled', lambda: False)
    monkeypatch.setattr(service.HistoricalMemoryAdapter, 'read', lambda *a, **kw: [])
    monkeypatch.setattr(service._HistoricalCursorStream, 'peek', lambda self: None)
    monkeypatch.setattr(service, 'cursor_secret', lambda: b'test' * 8)
    monkeypatch.setattr(
        service,
        'read_canonical_memory_item',
        lambda uid, key, **kw: MemoryItem(**next(r for r in db.rows if r['memory_id'] == key)),
    )
    monkeypatch.setattr(mcp, 'db', db)
    monkeypatch.setattr(
        mcp_memory_reads,
        'read_mcp_memory_candidates',
        lambda uid, origin, **kw: (
            [SimpleNamespace(id=r['memory_id'], to_dict=lambda r=r: dict(r)) for r in db.rows]
            if origin == 'memory_items'
            else []
        ),
    )
    monkeypatch.setattr(prompts, 'firestore_db', db)
    monkeypatch.setattr(prompts, 'get_user_name', lambda uid: 'Tester')
    monkeypatch.setattr(prompts, '_prompt_data_cache', {})
    return db


@pytest.mark.parametrize('cursor', [False, True])
def test_list_checks_indirect_and_multiple_sources(store, cursor):
    reader = service.MemoryService(db_client=store)
    rows = reader.read_page(UID).memories if cursor else reader.read(UID)
    assert [row.id for row in rows] == ['kept']
    assert store.lookups == [{'hidden-link', 'live'}]


def test_fetch_checks_original_evidence(store):
    reader = service.MemoryService(db_client=store)
    with pytest.raises(HTTPException) as caught:
        reader.fetch(UID, 'm0000')
    assert caught.value.status_code == 404
    assert reader.fetch(UID, 'kept').content == 'Detached example'


@pytest.mark.parametrize('reviewed', [None, False])
def test_mcp_checks_before_returning_fields(store, reviewed):
    def page():
        return mcp.memories_page_core(UID, limit=20, reviewed=reviewed, cursor_kind='test', include_evidence=True)

    result = page()
    assert [row['id'] for row in result['memories']] == ['kept']
    store.deleted.clear()
    result = page()
    assert len(result['memories']) == 3
    assert 'hidden-link' not in json.dumps(result, default=str)
    assert all('candidate' not in row for row in result['memories'])


def test_prompt_only_contains_detached_memory(store):
    _, text = prompts.get_prompt_memories(UID)
    assert 'Detached example' in text
    assert 'Synthetic Seattle' not in text and 'Shared example' not in text


def test_marker_failure_with_only_an_indirect_link(store):
    store.rows = store.rows[:1]
    store.unavailable = True
    with pytest.raises(ConversationMarkersUnavailable):
        service.MemoryService(db_client=store).read(UID)


def test_reference_does_not_add_response_fields(store):
    item = MemoryItem(**store.rows[0])
    projected = adapter.memory_item_to_memorydb(item)
    item = item.model_copy(update={'evidence': [item.evidence[0].model_copy(update={'conversation_id': None})]})
    assert projected.model_dump(mode='json') == adapter.memory_item_to_memorydb(item).model_dump(mode='json')
    assert 'hidden-link' not in projected.model_dump_json()
    for mode in ('validation', 'serialization'):
        assert 'conversation_id' not in Evidence.model_json_schema(mode=mode)['properties']


def test_filtered_mcp_does_not_serialize_check_inputs_or_read_other_candidates(store):
    store.rows[1]['promotion'] = {'reviewed': True}
    store.deleted.clear()
    result, scanned = service.MemoryService(db_client=store).read_mcp_filtered(UID, filters={'reviewed': False})
    assert scanned == 3
    assert store.lookups == [{'hidden-link'}]
    assert {row['id'] for row in result} == {'m0000', 'kept'}
    assert all('candidate' not in row for row in result)
    assert 'hidden-link' not in json.dumps(result)


def test_summary_id_is_not_a_conversation_and_detached_edits_stay_unlinked(store):
    store.deleted = {'summary', 'edit'}
    result = service.MemoryService(db_client=store).read(UID)
    assert {row.id for row in result} == {'m0000', 'shared', 'kept'}
    assert store.lookups == [{'hidden-link', 'live'}]
