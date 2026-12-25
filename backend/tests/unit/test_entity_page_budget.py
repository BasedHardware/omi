"""Count point reads, query rows and empty queries at the Firestore boundary."""

from collections import Counter
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.exceptions import ServiceUnavailable
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
from google.cloud.firestore_v1 import DocumentReference, Query

from database import _client
from database.firestore_read_scope import budget_firestore_rpc, request_read_budget
from routers import review
from utils import entity_pages as pages
from utils.other.list_budget import OMI_LIST_TRUNCATED_HEADER as HEADER

AT = datetime(2026, 12, 1, tzinfo=timezone.utc)
PAGE = '/v1/entities/root/page'
CHIPS = '/v1/conversations/c/entities'


class CounterDB:
    def __init__(self):
        self.rows = {}
        self.points = Counter()
        self.queries = Counter()
        self.batches = Counter()
        self.markers_down = False
        self.docs = 0

    def snapshot(self, key):
        row = self.rows.get(key)
        return SimpleNamespace(
            id=key[1], exists=row is not None, to_dict=lambda: dict(row) if row is not None else None
        )

    def chain(self, index):
        keys = [f'a{index:04}'] + [f'z{index}-{hop}' for hop in range(7)] + [f'person:p{index}']
        for key, target in zip(keys, keys[1:]):
            self.rows['knowledge_nodes', key] = dict(id=key, redirect_entity_id=target, conversation_ids=['c'])
        self.rows['people', f'p{index}'] = dict(name=f'Person {index:04}')
        return keys[0]


@pytest.fixture
def harness(monkeypatch):
    db = CounterDB()
    monkeypatch.setenv('FIRESTORE_EMULATOR_HOST', '127.0.0.1:1')
    client = firestore.Client(project='demo-review', credentials=AnonymousCredentials())
    monkeypatch.setattr(_client, '_firestore_client', client)
    monkeypatch.setenv('REVIEW_SURFACE_MODE', 'on')
    monkeypatch.delenv('OMI_LIST_READ_MAX_DOCUMENTS', raising=False)

    def get(ref, *, timeout=None, retry=None):
        if timeout is not None:
            assert timeout > 0
        key = (ref.parent.id, ref.id)
        db.points[key] += 1
        db.docs += 1
        return db.snapshot(key)

    def stream(query, *, timeout=None, retry=None):
        assert timeout > 0
        name = query._parent.id
        db.queries[name] += 1
        keys = sorted(key for key in db.rows if key[0] == name)[: query._limit]
        db.docs += max(1, len(keys))
        return iter(db.snapshot(key) for key in keys)

    def get_all(client, references, field_paths=None, transaction=None, retry=None, timeout=None):
        assert timeout > 0
        for ref in references:
            if db.markers_down and ref.parent.id == 'deleted_conversations':
                raise ServiceUnavailable('down')
            db.batches[ref.parent.id] += 1
            db.docs += 1
            yield db.snapshot((ref.parent.id, ref.id))

    monkeypatch.setattr(DocumentReference, 'get', budget_firestore_rpc(get))
    monkeypatch.setattr(firestore.Client, 'get_all', budget_firestore_rpc(get_all, stream=True, batch=True))
    monkeypatch.setattr(Query, 'stream', budget_firestore_rpc(stream, stream=True))
    db.rows['knowledge_nodes', 'root'] = dict(id='root', node_type='organization', merged_entity_ids=['alias'])
    db.rows['conversations', 'c'] = dict(id='c', entity_ids=['person:s'], data_protection_level='standard')
    db.rows['people', 's'] = dict(name='Sam')
    app = FastAPI()
    app.include_router(review.router)
    app.dependency_overrides[review.ReadUser.dependency] = lambda: 'owner'
    with TestClient(app) as http:
        yield http, db
    client.close()


@pytest.mark.parametrize('url', [PAGE, CHIPS])
def test_ordinary_projection(harness, url):
    http, db = harness
    db.rows['knowledge_edges', 'e'] = dict(source_id='alias', target_id='person:s')
    db.rows['knowledge_nodes', 'root']['memory_ids'] = ['m']
    if url == CHIPS:
        db.rows['memories', 'm'] = dict(memory_id='c')
    result = http.get(url)
    assert result.status_code == 200, result.text
    assert HEADER not in result.headers
    assert (db.docs, db.queries.total()) == ((14, 7) if url == PAGE else (7, 2))
    if url == PAGE:
        assert result.json()['people'][0]['name'] == 'Sam'
    else:
        assert [ref['entity_id'] for ref in result.json()['entities']] == ['root', 'person:s']
        assert not db.points['knowledge_nodes', 'root']


@pytest.mark.parametrize('url, ceiling', [(PAGE, 1536), (CHIPS, 768)])
def test_deep_graph(harness, url, ceiling):
    http, db = harness
    for index in range(600):
        endpoint = db.chain(index)
        for offset, key in enumerate(('root', 'alias')):
            db.rows['knowledge_edges', f'{2*index+offset:04}'] = dict(source_id=key, target_id=endpoint)
        if url == CHIPS:
            db.rows['memories', str(index)] = dict(memory_id='c')
    result = http.get(url)
    assert result.status_code == 200, result.text
    assert db.queries.total() == (7 if url == PAGE else 2)
    assert result.headers[HEADER] == 'true'
    assert db.docs == ceiling
    assert max(db.points.values()) == 1
    if url == PAGE:
        assert [r['entity_id'] for r in result.json()['people']] == [f'person:p{i}' for i in range(30)]
    else:
        assert {r['entity_id'] for r in result.json()['entities']} == {
            'person:s',
            'person:p0',
            'person:p1',
            'person:p2',
        }


def test_explicit_before_citations(harness, monkeypatch):
    http, db = harness
    db.rows['conversations', 'c'].update(workstream_id='work', transcript_segments=[dict(person_id='other')])
    db.rows['workstreams', 'work'] = dict(title='Work')
    db.rows['people', 'other'] = dict(name='Other')
    for key in 'abcd':
        db.rows['knowledge_nodes', key] = dict(id=key, node_type='organization', conversation_ids=['c'])
    result = http.get(CHIPS)
    assert {r['entity_id'] for r in result.json()['entities']} == {'work', 'person:s', 'person:other', 'a'}
    monkeypatch.setenv('OMI_LIST_READ_MAX_DOCUMENTS', '9')
    result = http.get(CHIPS)
    assert result.headers[HEADER] == 'true'
    assert {r['entity_id'] for r in result.json()['entities']} == {'work', 'person:s', 'person:other'}


def test_root_cut_and_legacy_resolution(harness, monkeypatch):
    http, db = harness
    monkeypatch.setenv('OMI_LIST_READ_MAX_DOCUMENTS', '1')
    result = http.get(PAGE)
    assert result.status_code == 503 and result.headers[HEADER] == 'true'
    assert db.docs == 1
    assert pages.resolve_entity('owner', 'root')['type'] == 'organization'
    assert request_read_budget.get() is None


def test_organization_survives_nested_query_cut(harness, monkeypatch):
    http, db = harness
    db.rows['knowledge_nodes', 'person:s'] = dict(organization_id='root')
    monkeypatch.setenv('OMI_LIST_READ_MAX_DOCUMENTS', '6')
    response = http.get('/v1/entities/person:s/page')
    assert response.headers[HEADER] == 'true'
    assert response.json()['organization']['entity_id'] == 'root'
    assert db.docs == 5 and not db.queries


def test_shared_suffix_still_checks_depth(harness):
    _, db = harness
    start = db.chain(0)
    db.rows['knowledge_nodes', 'extra'] = dict(redirect_entity_id=start)
    reads = pages._Projection(pages.ListReadBudget.for_request(None, route='test', strict_documents=True))
    assert pages.resolve_entity('owner', start, projection=reads)['entity_id'] == 'person:p0'
    with pytest.raises(pages.store.ReviewStale):
        pages.resolve_entity('owner', 'extra', projection=reads)
    assert max(db.points.values()) == 1


def test_citation_cut_is_visible_even_with_reads_left(harness):
    http, db = harness
    for index in range(110):
        db.rows['memories', str(index)] = dict(memory_id='c')
    response = http.get(CHIPS)
    assert response.headers[HEADER] == 'true'
    assert response.json()['entities'][0]['entity_id'] == 'person:s'
    assert db.docs < 768


def _conversation(cid, title):
    return dict(
        id=cid,
        entity_ids=['root'],
        data_protection_level='standard',
        created_at=AT,
        started_at=AT,
        structured=dict(title=title),
    )


def _titles(response):
    return [row['title'] for row in response.json()['recent_conversations']]


@pytest.mark.parametrize('stored', ['d', 'older-id'])
@pytest.mark.parametrize('extra', [0, 12])
def test_page_leaves_out_deleted_conversations(harness, extra, stored):
    http, db = harness
    db.rows['conversations', 'c'] = _conversation('c', 'Kept')
    db.rows['conversations', 'd'] = dict(_conversation('d', 'Deleted'), id=stored)
    for index in range(extra):
        db.rows['conversations', f'e{index:02}'] = _conversation(f'e{index:02}', 'Kept')
    assert 'Deleted' in _titles(http.get(PAGE))
    db.rows['deleted_conversations', stored] = dict(id=stored)
    result = http.get(PAGE)
    assert result.status_code == 200, result.text
    assert _titles(result) == ['Kept'] * min(10, extra + 1)
    assert 'Deleted' not in result.text


def test_page_without_marker_reads_hides_titles(harness, monkeypatch):
    http, db = harness
    db.rows['conversations', 'c'] = _conversation('c', 'Unchecked')
    db.markers_down = True
    result = http.get(PAGE)
    assert result.status_code == 503 and 'Unchecked' not in result.text
    db.markers_down = False
    # One read short of the marker check: the page is partial, not failed.
    monkeypatch.setenv('OMI_LIST_READ_MAX_DOCUMENTS', '3')
    result = http.get(PAGE)
    assert result.status_code == 200 and result.headers[HEADER] == 'true'
    assert not db.batches['deleted_conversations'] and 'Unchecked' not in result.text


@pytest.mark.parametrize('stored', ['c', 'older-id'])
def test_conversation_entities_need_an_existing_conversation(harness, monkeypatch, stored):
    http, db = harness
    db.rows['conversations', 'c']['id'] = stored
    db.rows['knowledge_nodes', 'person:s'] = dict(id='person:s', node_type='person', label='Sam')
    assert http.get(CHIPS).json()['entities'][0]['entity_id'] == 'person:s'
    db.rows['deleted_conversations', stored] = dict(id=stored)
    before = db.queries.total()
    result = http.get(CHIPS)
    assert result.status_code == 404 and 'person:s' not in result.text
    assert db.queries.total() == before
    del db.rows['deleted_conversations', stored]
    db.markers_down = True
    result = http.get(CHIPS)
    assert result.status_code == 503 and 'person:s' not in result.text
    db.markers_down = False
    # The row uses up the only read, so the check itself cannot run.
    monkeypatch.setenv('OMI_LIST_READ_MAX_DOCUMENTS', '1')
    result = http.get(CHIPS)
    assert result.status_code == 503 and 'person:s' not in result.text
