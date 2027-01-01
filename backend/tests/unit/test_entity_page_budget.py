"""Count point reads, query rows and empty queries at the Firestore boundary."""

from collections import Counter
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.exceptions import DeadlineExceeded, ServiceUnavailable
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
from google.cloud.firestore_v1 import DocumentReference, Query

from database import _client
from database.firestore_read_scope import budget_firestore_rpc, request_read_budget
from models.product_memory import MemoryItem
from routers import review
from utils import entity_pages as pages
from utils.conversations import media_disclosure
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
        self.deadlines = True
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
        assert timeout > 0 if db.deadlines else timeout is None or timeout > 0
        name = query._parent.id
        db.queries[name] += 1
        keys = sorted(key for key in db.rows if key[0] == name)[: query._limit]
        db.docs += max(1, len(keys))
        return iter(db.snapshot(key) for key in keys)

    def get_all(client, references, field_paths=None, transaction=None, retry=None, timeout=None):
        assert timeout > 0 if db.deadlines else timeout is None or timeout > 0
        for ref in references:
            if db.markers_down and ref.parent.id == 'deleted_conversations':
                raise ServiceUnavailable('down')
            db.batches[ref.parent.id] += 1
            db.docs += 1
            snap = db.snapshot((ref.parent.id, ref.id))
            if ref.parent.id == 'conversations' and field_paths and snap.exists:
                fields = {field.split('.')[0] for field in field_paths}
                data = {k: v for k, v in snap.to_dict().items() if k in fields}
                snap.to_dict = lambda data=data: data
            yield snap

    monkeypatch.setattr(DocumentReference, 'get', budget_firestore_rpc(get))
    monkeypatch.setattr(firestore.Client, 'get_all', budget_firestore_rpc(get_all, stream=True, batch=True))
    monkeypatch.setattr(Query, 'stream', budget_firestore_rpc(stream, stream=True))
    db.rows['knowledge_nodes', 'root'] = dict(id='root', node_type='organization', merged_entity_ids=['alias'])
    db.rows['conversations', 'c'] = dict(
        id='c', entity_ids=['person:s'], data_protection_level='standard', transcript_segments=[]
    )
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


@pytest.mark.parametrize('url, check', [(CHIPS, 'whole'), (PAGE, 'whole_page')])
def test_unreadable_card_withholds_projection(harness, monkeypatch, url, check):
    http, _ = harness

    def unreadable(*args, **kwargs):
        if check == 'whole':
            assert kwargs['raise_on_unavailable'] is True
        raise media_disclosure.CardUnreadable

    monkeypatch.setattr(pages.generation_disclosure, check, unreadable)
    result = http.get(url)
    assert result.status_code == 503
    assert result.json() == {'detail': 'Conversation temporarily unavailable'}
    assert result.headers['Retry-After'] == '2'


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
        transcript_segments=[],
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


def _fact(db, mid, text, *sources, canonical):
    evidence = [
        dict(evidence_id=f'{mid}-{index}', source_id=key, source_type='conversation')
        for index, key in enumerate(sources)
    ]
    row = dict(uid='owner', content=text, created_at=AT, updated_at=AT, subject_entity_id='root')
    if canonical:
        kept = dict(source_version='v1', source_state='active', artifact_preservation='preserved')
        db.rows['memory_items', mid] = MemoryItem(
            **row,
            memory_id=mid,
            tier='long_term',
            status='active',
            processing_state='processed',
            source_state='active',
            captured_at=AT,
            evidence=[dict(entry, **kept) for entry in evidence],
            visibility='private',
            user_asserted=False,
            sensitivity_labels=[],
            promotion={},
            account_generation=1,
            version=1,
            ledger_commit_id='root',
            ledger_sequence=1,
        ).model_dump(mode='python')
    else:
        extra = dict(source_signal='transcription', extractor_id='x', extractor_version='1', independence_group='g')
        db.rows['memories', mid] = dict(
            row,
            id=mid,
            category='interesting',
            conversation_id=sources[-1],
            evidence=[dict(entry, **extra) for entry in evidence],
        )


def _facts(response):
    assert response.status_code == 200, response.text
    return {fact['text'] for fact in response.json()['facts']}


def _task(text, source):
    return dict(description=text, status='active', workstream_id='work', conversation_id=source, created_at=AT)


def _tasks(response):
    assert response.status_code == 200, response.text
    return {task['description'] for task in response.json()['open_tasks']}


WORK = '/v1/entities/work/page'


@pytest.mark.parametrize('canonical', [True, False])
@pytest.mark.parametrize('marker', ['d', 'older-id'])
def test_fact_needs_every_source(harness, marker, canonical):
    http, db = harness
    db.rows['conversations', 'c'] = _conversation('c', 'Kept')
    db.rows['conversations', 'd'] = dict(_conversation('d', 'Deleted'), id='older-id')
    _fact(db, 'one', 'One source', 'c', canonical=canonical)
    _fact(db, 'two', 'Two sources', 'd', 'c', canonical=canonical)
    assert _facts(http.get(PAGE)) == {'One source', 'Two sources'}
    db.rows['deleted_conversations', marker] = dict(id=marker)
    assert _facts(http.get(PAGE)) == {'One source'}


@pytest.mark.parametrize('marker', ['d', 'older-id'])
def test_open_tasks_use_the_shared_check(harness, marker):
    http, db = harness
    db.rows['workstreams', 'work'] = dict(title='Work')
    db.rows['conversations', 'c'] = _conversation('c', 'Kept')
    db.rows['conversations', 'd'] = dict(_conversation('d', 'Deleted'), id='older-id')
    # "gone" has no conversation row left, only a marker.
    for key, source in dict(kept='c', removed='d', gone='gone', own=None, blank='').items():
        db.rows['action_items', key] = _task(key, source)
    assert _tasks(http.get(WORK)) == {'kept', 'removed', 'gone', 'own', 'blank'}
    db.rows['deleted_conversations', marker] = dict(id=marker)
    db.rows['deleted_conversations', 'gone'] = dict(id='gone')
    result = http.get(WORK)
    assert _tasks(result) == {'kept', 'own', 'blank'}
    assert 'Deleted' not in result.text


@pytest.mark.parametrize('link', ['node', 'segment'])
def test_second_lookup_does_not_restore_a_removed_id(harness, link):
    http, db = harness
    db.rows['conversations', 'd'] = dict(_conversation('d', 'Deleted'), id='older-id')
    if link == 'node':
        db.rows['knowledge_nodes', 'root']['conversation_ids'] = ['d']
    _fact(db, 'm', 'From d', 'd', canonical=True)
    assert 'Deleted' in http.get(PAGE).text
    db.rows['deleted_conversations', 'older-id'] = dict(id='older-id')
    result = http.get(PAGE)
    assert _titles(result) == [] and _facts(result) == set()
    assert 'Deleted' not in result.text


@pytest.mark.parametrize('url', [PAGE, CHIPS])
def test_marker_under_the_document_id(harness, url):
    http, db = harness
    db.rows['conversations', 'c'] = dict(_conversation('c', 'Deleted'), id='older-id', entity_ids=['root', 'person:s'])
    assert http.get(url).status_code == 200
    db.rows['deleted_conversations', 'c'] = dict(id='c')
    result = http.get(url)
    assert result.status_code == (200 if url == PAGE else 404)
    assert 'Deleted' not in result.text and 'person:s' not in result.text


def test_stored_id_of_another_conversation(harness):
    http, db = harness
    db.rows['conversations', 'c'] = _conversation('c', 'Kept')
    db.rows['conversations', 'd'] = dict(_conversation('d', 'Deleted'), id='c')
    db.rows['deleted_conversations', 'd'] = dict(id='d')
    assert _titles(http.get(PAGE)) == ['Kept']


@pytest.mark.parametrize('bad', ['a/b', ['x'], 7])
def test_invalid_reference_leaves_out_one_row(harness, caplog, bad):
    http, db = harness
    db.rows['workstreams', 'work'] = dict(title='Work', conversation_ids=[])
    db.rows['conversations', 'c'] = dict(_conversation('c', 'Kept'), entity_ids=['work'])
    db.rows['conversations', 'd'] = dict(_conversation('d', 'Invalid'), id=bad, entity_ids=['work'])
    db.rows['knowledge_nodes', 'work'] = dict(id='work', conversation_ids=[bad, 'd'])
    db.rows['action_items', 'a'] = _task('kept', 'c')
    db.rows['action_items', 'b'] = _task('invalid', bad)
    result = http.get(WORK)
    assert _titles(result) == ['Kept'] and _tasks(result) == {'kept'}
    assert 'skipped a conversation' in caplog.text and 'skipped a task' in caplog.text


@pytest.mark.parametrize('canonical', [True, False])
def test_fact_with_invalid_source(harness, caplog, canonical):
    http, db = harness
    db.rows['conversations', 'c'] = _conversation('c', 'Kept')
    _fact(db, 'one', 'Valid', 'c', canonical=canonical)
    _fact(db, 'two', 'Invalid', 'a/b', 'c', canonical=canonical)
    assert _facts(http.get(PAGE)) == {'Valid'}
    assert 'skipped a fact' in caplog.text


def test_page_reads_the_stored_id(harness, monkeypatch):
    http, db = harness
    selected = []
    select = Query.select

    def record(query, fields):
        if query._parent.id == 'conversations':
            selected.append(set(fields))
        return select(query, fields)

    monkeypatch.setattr(Query, 'select', record)
    assert http.get(PAGE).status_code == 200
    # The fake returns whole rows, so check the field list itself.
    assert selected and all('id' in fields for fields in selected)


@pytest.mark.parametrize('row', ['conversation', 'fact', 'task'])
@pytest.mark.parametrize('error, status', [('budget', 200), ('timeout', 200), ('down', 503)])
def test_page_when_the_marker_read_ends(harness, monkeypatch, error, status, row):
    http, db = harness
    del db.rows['conversations', 'c']
    url = PAGE
    if row == 'conversation':
        db.rows['conversations', 'c'] = _conversation('c', 'Unchecked')
    elif row == 'fact':
        _fact(db, 'm', 'Unchecked', 'c', canonical=True)
    else:
        url = WORK
        db.rows['workstreams', 'work'] = dict(title='Work')
        db.rows['action_items', 't'] = _task('Unchecked', 'c')
        assert _tasks(http.get(url)) == {'Unchecked'}
    read = firestore.Client.get_all

    def ended(client, references, *args, **kwargs):
        refs = list(references)
        if refs[0].parent.id == 'deleted_conversations':
            if error == 'budget':
                raise pages.ListReadBudgetExhausted('documents')
            raise DeadlineExceeded('slow') if error == 'timeout' else ServiceUnavailable('down')
        return read(client, refs, *args, **kwargs)

    monkeypatch.setattr(firestore.Client, 'get_all', budget_firestore_rpc(ended, stream=True, batch=True))
    result = http.get(url)
    assert result.status_code == status and 'Unchecked' not in result.text
    if status == 200:
        assert result.headers[HEADER] == 'true'
        body = result.json()
        assert not any(body[key] for key in ('people', 'projects', 'facts', 'open_tasks', 'recent_conversations'))


def test_the_agent_reader_of_an_entity_checks_every_source(harness):
    from utils.agent_capabilities.reads import read_entity_record

    _, db = harness
    db.deadlines = False  # agent tools read outside a request budget
    db.rows['conversations', 'c'] = _conversation('c', 'Kept')
    db.rows['conversations', 'd'] = _conversation('d', 'Deleted')
    _fact(db, 'one', 'One source', 'c', canonical=True)
    _fact(db, 'two', 'Two sources', 'd', 'c', canonical=True)
    read = lambda: {fact['text'] for fact in read_entity_record('owner', 'root')['facts']}
    assert read() == {'One source', 'Two sources'}
    db.rows['deleted_conversations', 'd'] = dict(id='d')
    assert read() == {'One source'}


@pytest.mark.parametrize('encoding', ['compressed', 'encrypted', 'pointer'])
def test_entity_fact_and_recent_title_use_decoded_missing_source(harness, monkeypatch, encoding):
    import zlib
    from database import transcript_pointer
    from utils import encryption

    http, db = harness
    monkeypatch.setattr(pages, '_entity_page_conversation_page', lambda uid: ({}, set()))
    packed = zlib.compress(b'[{"text":"Example"}]')
    blob = packed
    if encoding == 'encrypted':
        blob = encryption.encrypt(packed.hex(), 'owner')
    if encoding == 'pointer':
        blob = {'storage': 'gcs'}
        monkeypatch.setattr(transcript_pointer, 'resolve_pointer', lambda uid, pointer: [{'text': 'Example'}])
    db.rows['conversations', 'past'] = dict(
        _conversation('past', 'Prior meeting'),
        transcript_segments=blob,
        transcript_segments_compressed=True,
        data_protection_level='enhanced' if encoding == 'encrypted' else 'standard',
    )
    _fact(db, 'fact', 'Related fact', 'past', canonical=False)
    response = http.get(PAGE)
    assert _facts(response) == {'Related fact'}
    assert 'Prior meeting' in _titles(response)
    db.rows['conversations', 'past']['processing_deferred'] = True
    response = http.get(PAGE)
    assert not _facts(response) and not _titles(response)
