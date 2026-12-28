"""Exercise historical memory deletion and owner-scoped graph reads on loopback Firestore."""

from datetime import datetime, timezone
import os
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from google.auth.credentials import AnonymousCredentials
from google.cloud.firestore_v1 import Client
import pytest

from database import _client, knowledge_graph as graph, review_store
from models.product_memory import MemoryTier
from routers import review
from tests.unit.test_memory_outbox_worker import _control, _item
from utils import entity_pages
from utils.memory import memory_service as service
from utils.other.list_budget import OMI_LIST_TRUNCATED_HEADER

pytestmark = pytest.mark.integration


@pytest.fixture
def account(monkeypatch):
    if not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith(('localhost:', '127.0.0.1:')):
        pytest.skip('requires loopback Firestore')
    client = Client(project='demo-memory-graph', credentials=AnonymousCredentials())
    monkeypatch.setattr(_client, '_firestore_client', client)
    monkeypatch.setattr(service, 'delete_memory_vector', lambda *_: None)
    monkeypatch.setenv('ENCRYPTION_SECRET', 'local-graph-test-only' * 2)
    monkeypatch.setenv('OMI_KG_PRUNE_ENABLED', 'true')
    user = client.collection('users').document(uuid4().hex)
    user.set(dict(uid=user.id, data_protection_level='standard'))
    now = datetime.now(timezone.utc)
    user.collection('memories').document('m').set(
        dict(
            id='m',
            uid=user.id,
            content='Team meeting',
            created_at=now,
            updated_at=now,
            category='interesting',
            visibility='private',
            manually_added=True,
            data_protection_level='standard',
        )
    )
    for key in ('a', 'b'):
        user.collection('knowledge_nodes').document(key).set(
            dict(id=key, label=key, node_type='organization', memory_ids=['m'])
        )
    user.collection('knowledge_edges').document('e').set(
        dict(id='e', label='related', source_id='a', target_id='b', memory_ids=['m'])
    )
    yield user, service.MemoryService(db_client=client)
    client.close()


def delete(account, method):
    user, memories = account
    getattr(memories, method)(user.id, *(['m'] if method == 'delete' else []))


def check_graph(user):
    assert not list(user.collection('knowledge_nodes').stream())
    assert not list(user.collection('knowledge_edges').stream())
    assert not user.collection('memories').document('m').get().exists


class StopAfterCommit(BaseException):
    pass


@pytest.mark.parametrize('method', ['delete', 'delete_all', 'delete_default'])
@pytest.mark.parametrize('step', ['suppression', 'a', 'b', 'e', 'vector', 'content', 'finalization'])
def test_retry(account, monkeypatch, method, step):
    user, memories = account
    api = memories.db_client._firestore_api
    commit = api.commit

    def interrupt(*args, **kwargs):
        result = commit(*args, **kwargs)
        for write in kwargs['request']['writes']:
            name = write.delete or write.update.name
            if not name:
                continue
            collection, key = name.split('/')[-2:]
            if collection == 'memory_historical_overrides':
                key = 'finalization' if write.delete else 'suppression'
            elif collection == 'memories':
                key = 'content'
            if key == step:
                raise StopAfterCommit
        return result

    def stop_vector(*args):
        raise StopAfterCommit

    with monkeypatch.context() as fault:
        fault.setattr(api, 'commit', interrupt)
        if step == 'vector':
            fault.setattr(service, 'delete_memory_vector', stop_vector)
        with pytest.raises(StopAfterCommit):
            delete(account, method)
    assert not graph.get_knowledge_graph(user.id, db_client=memories.db_client)['nodes']
    with pytest.raises(review_store.ReviewNotFound):
        entity_pages.resolve_entity(user.id, 'a')
    if step == 'finalization' and method == 'delete':
        with pytest.raises(HTTPException) as missing:
            delete(account, method)
        assert missing.value.status_code == 404
    else:
        delete(account, method)
    check_graph(user)


@pytest.mark.parametrize('method', ['delete', 'delete_all', 'delete_default'])
def test_uncertain_support_is_retryable(account, monkeypatch, method):
    user, memories = account
    node = user.collection('knowledge_nodes').document('a')
    node.update({'memory_ids': ['m', 'other']})
    api = memories.db_client._firestore_api
    get = api.batch_get_documents

    def unavailable(*args, **kwargs):
        if any(name.endswith('/other') for name in kwargs['request']['documents']):
            raise RuntimeError('read unavailable')
        return get(*args, **kwargs)

    with monkeypatch.context() as fault:
        fault.setattr(api, 'batch_get_documents', unavailable)
        with pytest.raises(HTTPException) as retry:
            delete(account, method)
    assert retry.value.status_code == 503
    assert node.get().to_dict()['memory_ids'] == ['m', 'other']
    assert user.collection('memories').document('m').get().exists
    delete(account, method)
    check_graph(user)


@pytest.mark.parametrize('source', ['memories', 'memory_items'])
def test_shared_name_and_relation(account, source):
    user, _ = account
    user.collection(source).document('other').set(dict(status='active', source_state='active', id='other'))
    refs = [user.collection('knowledge_nodes').document(key) for key in ('a', 'b')]
    refs.append(user.collection('knowledge_edges').document('e'))
    for ref in refs:
        ref.update({'memory_ids': ['m', 'other']})
    delete(account, 'delete')
    for ref in refs:
        assert ref.get().to_dict()['memory_ids'] == ['other']
    assert entity_pages.resolve_entity(user.id, 'a')['name'] == 'a'


@pytest.mark.parametrize('method', ['delete', 'delete_all', 'delete_default'])
def test_paused_graph_cleanup(account, monkeypatch, method):
    user, memories = account
    monkeypatch.setenv('OMI_KG_PRUNE_ENABLED', 'false')
    delete(account, method)
    assert not user.collection('memories').document('m').get().exists
    assert user.collection('knowledge_nodes').document('a').get().to_dict()['memory_ids'] == ['m']
    assert user.collection('knowledge_edges').document('e').get().exists
    assert not graph.get_knowledge_graph(user.id, db_client=memories.db_client)['nodes']
    with pytest.raises(review_store.ReviewNotFound):
        entity_pages.resolve_entity(user.id, 'a')


def test_default_keeps_archive_with_same_key(account):
    user, _ = account
    user.collection('memory_state').document('apply_control').set({**_control(), 'uid': user.id})
    user.collection('memory_items').document('m').set(_item('m', uid=user.id, tier=MemoryTier.archive))
    delete(account, 'delete_default')
    assert not user.collection('memories').document('m').get().exists
    assert user.collection('memory_items').document('m').get().to_dict()['status'] == 'active'
    assert user.collection('knowledge_nodes').document('a').get().to_dict()['memory_ids'] == ['m']
    assert user.collection('knowledge_edges').document('e').get().to_dict()['memory_ids'] == ['m']


@pytest.mark.parametrize('marked', [False, True])
def test_independent_conversation_support(account, marked):
    user, _ = account
    user.collection('conversations').document('c').set(dict(id='stored'))
    if marked:
        user.collection('deleted_conversations').document('stored').set(dict(id='stored'))
    node = user.collection('knowledge_nodes').document('a')
    node.update({'conversation_ids': ['c']})
    delete(account, 'delete')
    assert node.get().exists is not marked
    if not marked:
        assert node.get().to_dict()['memory_ids'] == []
        assert entity_pages.resolve_entity(user.id, 'a')['name'] == 'a'


def test_replaced_and_unreadable_citations_keep_the_row(account):
    user, _ = account
    user.collection('memory_items').document('old').set(dict(status='superseded', superseded_by='new'))
    user.collection('memory_items').document('odd').set(dict(memory_id='odd'))
    user.collection('knowledge_nodes').document('a').update({'memory_ids': ['m', 'old']})
    user.collection('knowledge_nodes').document('b').update({'memory_ids': ['m', 'odd', 'x/y', '']})
    delete(account, 'delete')
    assert user.collection('knowledge_nodes').document('a').get().to_dict()['memory_ids'] == ['old']
    assert user.collection('knowledge_nodes').document('b').get().to_dict()['memory_ids'] == ['odd']


def test_widely_cited_name_is_pruned_with_few_reads(account, monkeypatch):
    user, memories = account
    batch = memories.db_client.batch()
    ids = [f'k{i:03}' for i in range(300)]
    for key in ids:
        batch.set(user.collection('memories').document(key), dict(id=key))
    batch.update(user.collection('knowledge_nodes').document('a'), {'memory_ids': ['m', *ids]})
    batch.commit()
    api = memories.db_client._firestore_api
    read, calls = api.batch_get_documents, []
    monkeypatch.setattr(api, 'batch_get_documents', lambda *a, **k: calls.append(1) or read(*a, **k))
    delete(account, 'delete')
    assert len(calls) < 60
    assert user.collection('knowledge_nodes').document('a').get().to_dict()['memory_ids'] == ids


def test_one_widely_cited_name_does_not_hide_the_others(account):
    user, memories = account
    client = memories.db_client
    ids = [f'k{i:04}' for i in range(700)]
    batch = client.batch()
    for start in range(0, 700, 350):
        for key in ids[start : start + 350]:
            batch.set(user.collection('memories').document(key), dict(id=key))
        batch.commit()
        batch = client.batch()
    batch.set(user.collection('knowledge_nodes').document('all'), dict(id='all', label='all', memory_ids=ids))
    batch.set(user.collection('knowledge_nodes').document('last'), dict(id='last', label='last', memory_ids=ids[-1:]))
    batch.commit()
    assert {'all', 'last'} <= {row['id'] for row in graph.get_knowledge_graph(user.id, db_client=client)['nodes']}


def test_missing_suppression_refuses_pruning(account):
    user, memories = account
    with pytest.raises(ValueError, match='Historical suppression unavailable'):
        graph.prune_memory_citations_from_kg(user.id, ['m'], historical=True, db_client=memories.db_client)
    assert user.collection('knowledge_nodes').document('a').get().to_dict()['memory_ids'] == ['m']


def test_unknown_status_keeps_shared_name(account):
    user, _ = account
    user.collection('memory_items').document('other').set(dict(status='future'))
    node = user.collection('knowledge_nodes').document('a')
    node.update({'memory_ids': ['m', 'other']})
    delete(account, 'delete')
    assert node.get().to_dict()['memory_ids'] == ['other']
    assert entity_pages.resolve_entity(user.id, 'a')['name'] == 'a'


@pytest.mark.parametrize('status, replacement', [('hidden', True), ('superseded', False), ('superseded', True)])
@pytest.mark.parametrize('control', [False, True])
def test_corrected_memory_supports_name(account, status, replacement, control):
    user, memories = account
    if control:
        user.collection('memory_state').document('apply_control').set({**_control(), 'uid': user.id})
    user.collection('memory_items').document('old').set(dict(status=status, superseded_by='new'))
    if replacement:
        user.collection('memory_items').document('new').set(dict(status='active', source_state='active'))
    node = user.collection('knowledge_nodes').document('a')
    node.update({'memory_ids': ['m', 'old']})
    delete(account, 'delete')
    assert node.get().to_dict()['memory_ids'] == ['old']
    assert entity_pages.resolve_entity(user.id, 'a')['name'] == 'a'
    assert not graph.get_knowledge_graph(user.id, db_client=memories.db_client)['nodes']
    if status == 'superseded' and replacement:
        user.collection('memory_items').document('new').update(dict(status='tombstoned'))
        with pytest.raises(review_store.ReviewNotFound):
            entity_pages.resolve_entity(user.id, 'a')
        assert not graph.get_knowledge_graph(user.id, db_client=memories.db_client)['nodes']


@pytest.mark.parametrize('count', [20, 100])
def test_late_support(account, count):
    user, _ = account
    node = user.collection('knowledge_nodes').document('a')
    node.update({'memory_ids': [f'gone{i}' for i in range(count)] + ['m']})
    assert entity_pages.resolve_entity(user.id, 'a')['name'] == 'a'


@pytest.fixture
def reader(account, monkeypatch):
    user, _ = account
    monkeypatch.setenv('REVIEW_SURFACE_MODE', 'on')
    monkeypatch.delenv('OMI_LIST_READ_MAX_DOCUMENTS', raising=False)
    user.collection('task_intelligence_control').document('state').set(dict(account_generation=3))
    app = FastAPI()
    app.include_router(review.router)
    app.dependency_overrides[review.ReadUser.dependency] = lambda: user.id
    with TestClient(app) as http:
        yield http


def conversation(user, ids):
    user.collection('conversations').document('c').set(
        dict(id='c', entity_ids=ids, data_protection_level='standard', status='completed', transcript_segments=[])
    )


@pytest.mark.parametrize('rows, count, field, expected', [(30, 60, 'people', 30), (8, 100, 'entities', 4)])
def test_citation_groups(account, reader, rows, count, field, expected):
    user, memories = account
    people = field == 'people'
    for i in range(rows):
        batch = memories.db_client.batch()
        ids = [f'k{i:02}-{j:03}' for j in range(count)]
        for key in ids:
            batch.set(user.collection('memories').document(key), dict(id=key))
        if people:
            batch.set(user.collection('people').document(f'p{i}'), dict(id=f'p{i}', name=f'P{i}'))
            row = dict(source_id='a', target_id=f'person:p{i}', label='r', memory_ids=ids)
            batch.set(user.collection('knowledge_edges').document(f'r{i}'), row)
        else:
            row = dict(id=f'o{i}', label=f'O{i}', node_type='organization', memory_ids=ids)
            batch.set(user.collection('knowledge_nodes').document(f'o{i}'), row)
        batch.commit()
    if not people:
        conversation(user, [f'o{i}' for i in range(rows)])
    result = reader.get('/v1/entities/a/page' if people else '/v1/conversations/c/entities')
    assert result.status_code == 200
    assert len(result.json()[field]) == expected
    assert OMI_LIST_TRUNCATED_HEADER not in result.headers


@pytest.mark.parametrize('limit', [None, 170])
def test_citation_checks_at_read_limit(account, reader, monkeypatch, limit):
    user, memories = account
    # Leave room for the page's 100-document queries before reaching the citation checks.
    ids = [f'gone{i}' for i in range(100)]
    batch = memories.db_client.batch()
    for key in ids:
        batch.set(user.collection('memory_items').document(key), dict(status='tombstoned'))
        batch.set(user.collection('conversations').document(key), dict(id=key, deleted=True))
    batch.commit()
    sources = dict(memory_ids=ids, conversation_ids=ids)
    user.collection('knowledge_nodes').document('b').update(sources)
    conversation(user, ['b', 'a'])
    for key, citations in [('first', sources), ('second', dict(memory_ids=['m']))]:
        user.collection('people').document(key).set(dict(id=key, name=key))
        user.collection('knowledge_edges').document(key).set(
            dict(source_id='a', target_id=f'person:{key}', label='r', **citations)
        )
    if limit:
        monkeypatch.setenv('OMI_LIST_READ_MAX_DOCUMENTS', str(limit))
    name = reader.get('/v1/entities/b/page')
    assert name.status_code == (503 if limit else 404)
    for url, field, expected in [
        ('/v1/entities/a/page', 'people', 'person:second'),
        ('/v1/conversations/c/entities', 'entities', 'a'),
    ]:
        result = reader.get(url)
        assert result.status_code == 200
        assert [row['entity_id'] for row in result.json()[field]] == [expected]
        assert (OMI_LIST_TRUNCATED_HEADER in result.headers) == bool(limit)
