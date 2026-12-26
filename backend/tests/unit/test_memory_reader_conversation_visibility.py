"""An authorized result still needs a visible conversation before projection."""

import pytest
from fastapi import HTTPException

from database import _client
from models.agent_tools import Search
from models.product_memory import MemoryAccessPolicy, MemoryTier
from tests.unit.test_vector_search_service import _FirestoreFake, _VectorCandidateResult, _evidence, _hit, _memory_item
from utils.agent_capabilities import reads, search
from utils.memory import canonical_memory_adapter
from utils.memory.vector_search_service import fetch_default_vector_memory_search


@pytest.fixture
def records(monkeypatch):
    items = [
        _memory_item('shared', tier=MemoryTier.long_term, evidence=[_evidence('live'), _evidence('removed')]),
        _memory_item(
            'indirect',
            tier=MemoryTier.long_term,
            evidence=[_evidence('other').model_copy(update={'source_type': 'api', 'conversation_id': 'removed'})],
        ),
        _memory_item(
            'detached',
            tier=MemoryTier.long_term,
            evidence=[
                _evidence('removed').model_copy(
                    update={'source_type': 'explicit_user_correction', 'conversation_id': None}
                )
            ],
        ),
        _memory_item('kept', tier=MemoryTier.long_term, evidence=[_evidence('live')]),
    ]
    by_id = {item.memory_id: item for item in items}
    db = _FirestoreFake({f'users/u1/memory_items/{key}': item.model_dump(mode='json') for key, item in by_id.items()})
    db.docs['users/u1/deleted_conversations/removed'] = {}
    monkeypatch.setattr(_client, 'db', db)
    monkeypatch.setattr(canonical_memory_adapter, 'default_db_client', db)
    monkeypatch.setattr(search.dream_history, 'history_page', lambda *args, **kwargs: list(by_id))
    return db, items


def _vector(records):
    db, items = records
    return fetch_default_vector_memory_search(
        'u1',
        'coffee',
        db_client=db,
        policy=MemoryAccessPolicy.for_omi_chat(),
        vector_query=lambda *a, **k: _VectorCandidateResult(
            [_hit(item, score=1 - i / 10) for i, item in enumerate(items)]
        ),
        required_projection_commit_id='projection-1',
        required_account_generation=0,
        limit=2,
    )


def test_vector_projection_excludes_removed_before_limit(records):
    response = _vector(records)
    assert [item['memory_id'] for item in response['items']] == ['detached', 'kept']
    assert response['total_count'] == response['returned_count'] == 2
    assert 'shared' not in str(response) and 'indirect' not in str(response)


@pytest.mark.parametrize('kind', ['memories', 'memory_items'])
def test_read_record_checks_all_sources_before_conversion(records, kind):
    assert reads.read_record('u1', f'{kind}/shared') is None
    assert reads.read_record('u1', f'{kind}/indirect') is None
    assert reads.read_record('u1', f'{kind}/detached')['content'] == 'detached coffee preference'
    assert reads.read_record('u1', f'{kind}/kept')['content'] == 'kept coffee preference'


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['temporal', 'lexical'])
async def test_owner_search_omits_removed_from_previews(records, mode):
    output = await search.OwnerSearch('u1').search(Search(query='coffee', mode=mode, collections=['memory_items']))
    assert output['complete']
    assert [hit['ref'] for hit in output['results']] == ['memory_items/detached', 'memory_items/kept']


@pytest.mark.asyncio
async def test_unavailable_markers_return_no_results_and_signal_failure(records, monkeypatch):
    def failed(*args, **kwargs):
        raise TimeoutError()

    monkeypatch.setattr(records[0], 'get_all', failed)
    for call in (lambda: _vector(records), lambda: reads.read_record('u1', 'memory_items/shared')):
        with pytest.raises(HTTPException) as error:
            call()
        assert error.value.status_code == 503
    result = await search.OwnerSearch('u1').search(Search(query='coffee', collections=['memory_items']))
    assert result['results'] == [] and not result['complete'] and result['counts']['failed_paths'] == 1
