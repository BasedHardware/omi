"""Real Firestore SDK cursor/query verification; loopback emulator only.

FIRESTORE_EMULATOR_HOST=127.0.0.1:18539 PYTHONPATH=backend \
  backend/.venv/bin/python -m pytest backend/tests/integration/test_direct_transcript_search_emulator.py -q
"""

from datetime import datetime, timedelta, timezone
import json
import os
from unittest.mock import MagicMock
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
from google.cloud.firestore_v1.document import DocumentReference
import pytest

from database import _client, conversations, review_store, transcript_multipart, transcript_search as store
from database.firestore_retry import FIRESTORE_NO_RETRY
from routers import mcp_sse
from utils.mcp_server import transport
from utils.mcp_server.auth import MCPAuthContext
from utils.mcp_server.handlers import transcripts
from utils.other.list_budget import ListReadBudget
from utils.retrieval.tool_services.transcript_search import search_saved_transcripts_text

pytestmark = pytest.mark.integration


@pytest.fixture
def owner(monkeypatch):
    assert os.environ.get('FIRESTORE_EMULATOR_HOST', '').startswith(('127.0.0.1:', 'localhost:'))
    monkeypatch.setenv('CONVERSATION_HEADROOM_WRITES', 'off')
    client = firestore.Client(project='demo-omi-transcript-recall', credentials=AnonymousCredentials())
    monkeypatch.setattr(_client, '_firestore_client', client)
    monkeypatch.setattr(_client, '_data_plane_firestore_client', client)
    uid = 'transcript-qa-' + uuid4().hex
    collection = client.collection('users').document(uid).collection('conversations')
    try:
        yield client, uid, collection
    finally:
        for doc in collection.stream():
            for part in doc.reference.collection(transcript_multipart.COLLECTION).stream():
                part.reference.delete()
            doc.reference.delete()
        for doc in client.collection('users').document(uid).collection('transcript_corrections').stream():
            doc.reference.delete()
        client.close()


def test_real_sdk_tied_cursor_resumes_after_deleted_bookmark_and_ignores_newer_arrival(owner):
    client, uid, collection = owner
    stamp = datetime(2026, 10, 27, tzinfo=timezone.utc)
    batch = client.batch()
    for i in range(55):
        batch.set(
            collection.document(f'c{i:03}'),
            {
                'id': f'c{i:03}',
                'created_at': stamp,
                'discarded': False,
                'is_locked': False,
                'transcript_segments': [
                    {'text': 'The invoice was 47 dollars.', 'is_user': False, 'start': 0, 'end': 3}
                ],
            },
        )
    batch.commit()

    def read(cursor=None, **bounds):
        return store.read_transcript_search_page(
            uid,
            'invoice',
            cursor=cursor,
            firestore_client=client,
            budget=ListReadBudget.for_request(None, route='qa', seconds=6, max_documents=50),
            **bounds,
        )

    first = read()
    assert [entry.conversation['id'] for entry in first.rows] == [f'c{i:03}' for i in range(54, 29, -1)]
    assert not first.exhausted
    collection.document('c030').delete()
    collection.document('new').set({'created_at': stamp + timedelta(seconds=1), 'discarded': False})
    middle = read(first.rows[-1].cursor)
    assert [entry.conversation['id'] for entry in middle.rows] == [f'c{i:03}' for i in range(29, 4, -1)]
    rest = read(middle.rows[-1].cursor)
    assert [entry.conversation['id'] for entry in rest.rows] == [f'c{i:03}' for i in range(4, -1, -1)]
    assert rest.exhausted
    assert not read(start_date=stamp + timedelta(days=1)).rows


@pytest.mark.parametrize('exact', [False, True], ids=['scan', 'exact'])
@pytest.mark.parametrize('level', ['standard', 'enhanced'])
def test_real_sdk_projects_encrypted_corrections_with_the_original_read_budget(owner, monkeypatch, exact, level):
    client, uid, collection = owner
    stamp = datetime(2026, 10, 27, tzinfo=timezone.utc)
    captured = {
        'id': 'corrected',
        'created_at': stamp,
        'discarded': False,
        'data_protection_level': level,
        'has_transcript_corrections': True,
        'transcript_segments': [dict(id='s1', text='The invoice was 47 dollars.', start=0, end=3, is_user=False)],
    }
    collection.document('corrected').set(conversations.encode_conversation_for_write(uid, captured, level))
    client.collection('users').document(uid).collection('transcript_corrections').document('corrected').set(
        review_store.encode_doc(
            uid,
            {
                'source': [
                    dict(
                        undone=False,
                        segment_index=0,
                        segment_id='s1',
                        start=0,
                        kind='transcript',
                        before='The invoice was 47 dollars.',
                        after='The invoice was 83 dollars.',
                    )
                ]
            },
        )
    )
    real_get = DocumentReference.get
    calls = []

    def observed_get(ref, *args, **kwargs):
        if ref.path == f'users/{uid}/transcript_corrections/corrected':
            calls.append(kwargs)
        return real_get(ref, *args, **kwargs)

    monkeypatch.setattr(DocumentReference, 'get', observed_get)
    monkeypatch.setattr(conversations, 'db', client)
    monkeypatch.setattr(review_store, 'client', lambda: client)
    budget = ListReadBudget.for_request(None, route='qa', seconds=4, max_documents=50)
    if exact:
        result = conversations.get_conversations_by_id_without_photos(uid, ['corrected'], read_budget=budget)
    else:
        page = store.read_transcript_search_page(uid, 'invoice', firestore_client=client, budget=budget)
        assert page.exhausted
        result = [entry.conversation for entry in page.rows]
    assert result[0]['transcript_segments'][0]['text'] == 'The invoice was 83 dollars.'
    assert result[0]['transcript_segments'][0]['original_text'] == 'The invoice was 47 dollars.'
    assert len(calls) == 1 and 0 < calls[0]['timeout'] < 4
    assert calls[0]['retry'] is FIRESTORE_NO_RETRY
    assert budget.docs_scanned == 3  # Parent, correction and deletion marker.


def seed_transcript(owner, index, parts, missing=False):
    client, uid, collection = owner
    cid = f'c{index}'
    ref = collection.document(cid)
    stamp = datetime.now(timezone.utc) - timedelta(days=index)
    last = parts * 96
    turns = [
        {'id': str(i), 'text': 'lastcanary' if i == last else 'line', 'is_user': True, 'start': i, 'end': i + 1}
        for i in range(last + 1)
    ]
    row = dict(
        id=cid,
        created_at=stamp,
        started_at=stamp,
        finished_at=stamp + timedelta(seconds=last + 1),
        discarded=False,
        status='completed',
        structured={'title': cid, 'overview': 'meeting'},
        transcript_segments=turns,
    )
    batch = client.batch()
    if parts:
        write = transcript_multipart.prepare_write(uid, row, {}, row, prepared=True)
        manifest = write['manifest']
        assert len(manifest['parts']) == parts
        row.update(transcript_segments=manifest, transcript_segments_compressed=True)
        for key, blob in write['writes'].items():
            if not missing or key != manifest['parts'][parts // 2]:
                batch.set(ref.collection(transcript_multipart.COLLECTION).document(key), {'blob': blob})
    batch.set(ref, row)
    batch.commit()


@pytest.fixture
def mcp(owner, monkeypatch):
    _, uid, _ = owner
    app = FastAPI()
    app.include_router(mcp_sse.router)
    auth = MCPAuthContext(uid=uid, auth_type='oauth', scopes=['conversations.read'], client_id='synthetic')
    monkeypatch.setattr(transport, 'authenticate_mcp_request', MagicMock(return_value=auth))
    for name in (
        'enforce_daily_cap',
        'check_rate_limit_inline',
        'check_rate_limit_context',
        'log_mcp_request',
        'schedule_mcp_active',
        'schedule_mcp_tool_call',
    ):
        monkeypatch.setattr(transport, name, MagicMock(return_value=None))
    with TestClient(app) as http:
        yield http


@pytest.mark.parametrize(
    'sizes,missing',
    [
        ([57, 0, 0], None),
        ([0, 57, 0], None),
        ([0, 0, 57], None),
        ([57, 128, 57], None),
        ([0, 57, 0], 1),
        ([0, 0, 0], None),
        ([0, 3, 0], 1),
    ],
)
def test_mcp_transcript_scan_pages_past_large_and_missing_parts(owner, mcp, monkeypatch, sizes, missing):
    client, _, _ = owner
    for index, parts in enumerate(sizes):
        seed_transcript(owner, index, parts, missing=index == missing)
    budgets = []

    def scan(*args, **kwargs):
        budgets.append(kwargs['budget'])
        return store.read_transcript_search_page(*args, **kwargs)

    monkeypatch.setattr(transcripts, 'read_transcript_search_page', scan)
    reads = []
    get_all = client.get_all

    def counted(refs, **kwargs):
        refs = list(refs)
        reads.extend(ref.path for ref in refs)
        return get_all(refs, **kwargs)

    monkeypatch.setattr(client, 'get_all', counted)
    args = {'query': 'lastcanary', 'timezone': 'UTC'}
    if sizes == [0, 3, 0]:
        args['limit'] = 1  # Do not count the next page's prefetched failure twice.
    hits = []
    examined = unreadable = 0
    for _ in range(len(sizes) + 1):
        reads.clear()
        response = mcp.post(
            '/v1/mcp',
            json={
                'jsonrpc': '2.0',
                'id': 1,
                'method': 'tools/call',
                'params': {'name': 'search_transcripts', 'arguments': args},
            },
        )
        result = response.json()['result']
        assert not result.get('isError'), result
        page = result['structuredContent']
        assert json.loads(result['content'][0]['text']) == page
        children = [p for p in reads if '/transcript_parts/' in p]
        scanned = budgets.pop().docs_scanned
        assert len(children) <= scanned <= 50 + len(children)
        if page['unreadable']:
            assert examined <= missing < examined + page['examined']
        assert len(children) <= transcript_multipart.MAX_PARTS
        assert len({p.rsplit('/', 2)[0] for p in children}) <= 1
        hits.extend((m['conversation']['id'], m['hits'][0]['segment_index']) for m in page['matches'])
        examined += page['examined']
        unreadable += page['unreadable']
        if page['unreadable']:
            assert page['search_coverage'] == 'literal_transcript_scan_partial'
        if page['complete']:
            assert page['next_cursor'] is None
            break
        assert page['examined'] and page['next_cursor'] != args.get('cursor')
        args['cursor'] = page['next_cursor']
    else:
        pytest.fail('scan did not finish')
    assert hits == [(f'c{i}', n * 96) for i, n in enumerate(sizes) if i != missing]
    assert (examined, unreadable) == (len(sizes), int(missing is not None))
    if not any(sizes):
        assert page['examined'] == 3 and scanned == 6


def test_chat_keeps_the_prefix_before_a_large_transcript(owner):
    client, uid, _ = owner
    for index, parts in enumerate([0, 57, 0]):
        seed_transcript(owner, index, parts)
    cursor = None
    seen = []
    for _ in range(4):
        budget = ListReadBudget.for_request(None, route='chat_transcript_search', seconds=4, max_documents=50)
        page = store.read_transcript_search_page(
            uid, 'lastcanary', cursor=cursor, budget=budget, firestore_client=client
        )
        assert budget.docs_scanned <= 50 + transcript_multipart.MAX_PARTS
        seen.extend(row.conversation['id'] for row in page.rows)
        if page.exhausted:
            break
        cursor = page.rows[-1].cursor
    assert page.exhausted and seen == ['c0', 'c1', 'c2']


@pytest.mark.parametrize(
    'parts,extra', [(22, {'c1': 3}), (0, {f'c{i}': 13 for i in range(25)}), (0, {'c3': 40}), (0, {'c3': 50})]
)
def test_chat_resumes_before_a_row_whose_checks_do_not_fit(owner, monkeypatch, parts, extra):
    client, uid, _ = owner
    for index in range(25):
        seed_transcript(owner, index, parts if index == 0 else 0)
    prepare = store.prepare_conversation_for_read

    def costly(row, *args, read_budget, **kwargs):
        # Stands in for correction, source and voice reads.
        read_budget.charge(extra.get(row['id'], 0))
        return prepare(row, *args, read_budget=read_budget, **kwargs)

    monkeypatch.setattr(store, 'prepare_conversation_for_read', costly)
    cursor, seen, withheld = None, [], 0
    for _ in range(26):
        budget = ListReadBudget.for_request(None, route='chat_transcript_search', seconds=8, max_documents=50)
        page = store.read_transcript_search_page(
            uid, 'lastcanary', cursor=cursor, budget=budget, firestore_client=client
        )
        seen.extend(row.conversation['id'] for row in page.rows if row.conversation)
        withheld += page.unreadable
        if page.exhausted:
            break
        assert page.rows
        cursor = page.rows[-1].cursor
    lost = {'c3'} if extra.get('c3') == 50 else set()
    assert page.exhausted and withheld == len(lost)
    assert seen == [f'c{i}' for i in range(25) if f'c{i}' not in lost]


def test_chat_keeps_the_rows_read_before_time_runs_out(owner, monkeypatch):
    client, uid, _ = owner
    for index in range(3):
        seed_transcript(owner, index, 0)
    now = [100.0]
    budget = ListReadBudget(deadline_monotonic=104, max_documents=50, clock=lambda: now[0], started_monotonic=100)
    prepare = store.prepare_conversation_for_read

    def slow(row, *args, **kwargs):
        if row['id'] == 'c1':
            now[0] = 103.5
        return prepare(row, *args, **kwargs)

    monkeypatch.setattr(store, 'prepare_conversation_for_read', slow)
    page = store.read_transcript_search_page(uid, 'lastcanary', budget=budget, firestore_client=client)
    assert [row.conversation['id'] for row in page.rows] == ['c0']
    assert not page.exhausted and not page.unreadable and budget.truncated


def test_exact_chat_search_can_reach_the_inline_tail(owner):
    _, uid, _ = owner
    seed_transcript(owner, 0, 57)
    result = search_saved_transcripts_text(uid, 'lastcanary', conversation_id='c0')
    assert 'lastcanary' in result and '1 matching conversations' in result


def test_unverifiable_first_card_is_withheld_without_blocking_older_hits(owner):
    _, uid, collection = owner
    seed_transcript(owner, 0, 57)
    seed_transcript(owner, 1, 0)
    collection.document('c0').update({'v3_recording_ids': [f'r{i}' for i in range(25)]})
    first = transcripts.search_transcripts(uid, {'query': 'lastcanary', 'timezone': 'UTC'})
    assert first['unreadable'] == 1 and not first['matches'] and first['next_cursor']
    rest = transcripts.search_transcripts(
        uid, {'query': 'lastcanary', 'timezone': 'UTC', 'cursor': first['next_cursor']}
    )
    assert [match['conversation']['id'] for match in rest['matches']] == ['c1']
