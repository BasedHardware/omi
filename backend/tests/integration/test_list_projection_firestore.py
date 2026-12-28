"""Owner page projections against a loopback Firestore emulator."""

import inspect
import os
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.exceptions import ServiceUnavailable

from database import _client, conversation_tombstones, conversations
from routers import conversations as routes, folders
from tests.integration.test_integration_deleted_pieces_emulator import _at, _claim, _row
from utils.conversations import media_disclosure
from utils.home_feed import list_transcript


@pytest.fixture
def page(monkeypatch):
    if not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith('127.0.0.1:'):
        pytest.skip('requires loopback Firestore')
    client = _client.get_firestore_client()
    user = client.collection('users').document(uuid4().hex)
    user.set({'time_zone': 'UTC'})
    user.collection('folders').document('f').set(dict(id='f', name='test'))
    app = FastAPI()
    app.include_router(routes.router)
    app.include_router(folders.router)
    app.dependency_overrides[routes.auth.get_current_user_uid] = lambda: user.id
    search_auth = inspect.signature(routes.search_conversations_endpoint).parameters['uid'].default.dependency
    app.dependency_overrides[search_auth] = lambda: user.id
    monkeypatch.setattr(routes, 'conversations_v3_enabled', lambda uid: True)
    monkeypatch.setattr(routes, 'v3_intake_held_out', lambda uid: False)
    monkeypatch.setattr(routes.home_visibility_index, 'enabled', lambda uid: True)
    monkeypatch.setattr(routes.home_visibility_index, 'cutoff', lambda uid: _at(-10))
    monkeypatch.setattr(conversations, 'indexed_list_reads_enabled', lambda: True)
    monkeypatch.setattr(list_transcript, 'owner_certified', lambda uid: True)
    monkeypatch.setattr(routes, 'pinecone_enabled', lambda: False)
    monkeypatch.setattr(
        routes,
        'search_conversations',
        lambda **kw: dict(items=[dict(id='card')], current_page=1, total_pages=1, per_page=10),
    )
    monkeypatch.setattr('database.batch_pipeline_purge.purge_batch_owner', lambda *a, **kw: None)
    try:
        yield user, TestClient(app)
    finally:
        client.recursive_delete(user)


def seed(user, start, end, finish):
    rows = user.collection('conversations')
    card = _row('card', 1, v3_derived=True, v3_recording_ids=['source'], starred=True, folder_id='f')
    card.update(finished_at=_at(finish), home_list_visible=True)
    card['structured']['action_items'] = [dict(description='actionword', completed=False)]
    rows.document('card').set(card)
    rows.document('other').set(_row('other', 0, v3_derived=True, v3_recording_ids=['source']))
    claims = [_claim('other', start, end), _claim('card', 1 if start == 0 else 0, finish)]
    rows.document('source').set(_row('source', 0, recording=True, claims=claims))


@pytest.mark.parametrize('start,end,finish,word', [(0, 2, 10, 'retained'), (1, 10, 1, 'withdrawn')])
@pytest.mark.parametrize('pending', [True, False])
def test_page_and_detail_share_projection(page, start, end, finish, word, pending):
    user, http = page
    seed(user, start, end, finish)
    before = http.get('/v1/conversations').json()
    previous = next(row['updated_at'] for row in before if row['id'] == 'card')
    commit = conversation_tombstones.accept_deletion if pending else conversation_tombstones.record_deletion
    commit(user.id, 'other')
    detail = http.get('/v1/conversations/card').json()
    assert detail['updated_at'] > previous
    assert [line['text'] for line in detail['transcript_segments']] == [word]
    missing = 'retained' if word == 'withdrawn' else 'withdrawn'
    for mode in ('legacy', 'indexed'):
        for compact in ('0', '1'):
            headers = {routes.list_page_headers.HOME_MODE_HEADER: mode, list_transcript.HEADER: compact}
            response = http.get('/v1/conversations', headers=headers)
            assert response.headers[routes.list_page_headers.HOME_MODE_HEADER] == mode
            check_card(response.json(), detail)
    for url in ('folders/f/conversations', 'conversations?starred=true', 'conversations?include_discarded=true'):
        check_card(http.get('/v1/' + url).json(), detail)
    search = http.post('/v1/conversations/search', json={'query': missing}).json()
    check_card(search['items'], detail)
    assert not search['items'][0].get('match_snippets')


def check_card(rows, detail):
    (card,) = rows
    for field in ('id', 'starred', 'folder_id', 'updated_at', 'v3_derived', 'transcript_segments'):
        assert card[field] == detail[field]
    for field in ('title', 'overview', 'action_items'):
        assert not card['structured'].get(field)


def test_page_requires_source_batch(page, monkeypatch):
    user, http = page
    seed(user, 0, 2, 10)
    conversation_tombstones.accept_deletion(user.id, 'other')

    def unavailable(*args, **kwargs):
        raise ServiceUnavailable('busy')

    monkeypatch.setattr(media_disclosure, '_load', unavailable)
    for url in ('conversations', 'folders/f/conversations'):
        assert http.get('/v1/' + url).status_code == 503
