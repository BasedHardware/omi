"""A public recap link closes when a conversation the recap was written from is gone."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.exceptions import ServiceUnavailable

from routers import users
from tests.unit.fixtures.generic_firestore_fake import FakeFirestore

UID = 'synthetic-owner'
RECAP = f'users/{UID}/daily_summaries/recap'
ROWS = f'users/{UID}/conversations'
MARKERS = f'users/{UID}/deleted_conversations'
SOURCES = {
    'conversation_refs': [{'id': 'source'}],
    'earlier_recap_refs': [{'id': 'source'}],
    'highlights': [{'topic': 'A talk', 'conversation_ids': ['live', 'source']}],
    'action_items': [{'description': 'Call', 'source_conversation_id': 'source'}],
    'decisions_made': [{'decision': 'Go', 'conversation_id': 'source'}],
}


class Store(FakeFirestore):
    readable = True

    def get_all(self, references, **_options):
        if not self.readable:
            raise ServiceUnavailable('synthetic outage')
        return [reference.get() for reference in references]


@pytest.fixture
def store(monkeypatch):
    fake = Store()
    fake.docs[f'{ROWS}/live'] = {'id': 'live'}
    monkeypatch.setattr(users.daily_summaries_db, 'db', fake)
    monkeypatch.setattr(users, 'get_daily_summary_uid', lambda _summary_id: UID)
    monkeypatch.setattr(users, 'account_deletion_blocks_user_work', lambda _uid: False)
    return fake


def open_link(store, **fields):
    store.docs[RECAP] = {
        'id': 'recap',
        'date': '2026-12-24',
        'headline': 'A day',
        'overview': 'What was said',
        'visibility': 'shared',
        **fields,
    }
    app = FastAPI()
    app.include_router(users.router)
    return TestClient(app, raise_server_exceptions=False).get('/v1/daily-summaries/recap/shared')


@pytest.mark.parametrize('field', SOURCES)
@pytest.mark.parametrize(
    'rows',
    [
        {},
        {f'{ROWS}/source': {'id': 'source', 'deleted': True}},
        {f'{ROWS}/source': {'id': 'source'}, f'{MARKERS}/source': {'id': 'source'}},
        {f'{ROWS}/source': {'id': 'source', 'sync_merged_into': 'gone'}},
        {'users/someone-else/conversations/source': {'id': 'source'}},
    ],
    ids=['no-longer-stored', 'hidden', 'marked', 'merged-into-one-that-is-gone', 'only-in-another-account'],
)
def test_one_source_that_is_gone_closes_the_link(store, field, rows):
    store.docs.update(rows)

    response = open_link(store, **{field: SOURCES[field]})

    assert (response.status_code, response.json()) == (404, {'detail': 'Daily summary not found'})


@pytest.mark.parametrize(
    'rows',
    [
        {f'{ROWS}/source': {'id': 'source'}},
        {f'{ROWS}/source': {'id': 'source', 'deleted': True, 'sync_merged_into': 'live'}},
    ],
    ids=['stored', 'merged-into-a-live-one'],
)
def test_live_sources_keep_the_link_open(store, rows):
    store.docs.update(rows)

    response = open_link(store, **SOURCES)

    assert response.status_code == 200
    assert response.json()['overview'] == 'What was said'


@pytest.mark.parametrize('fields', [{}, {'conversation_refs': [{'id': 'not/a-document-id'}, {'id': None}]}])
def test_a_recap_that_names_no_conversation_stays_open(store, fields):
    assert open_link(store, **fields).status_code == 200


def test_sources_that_cannot_be_read_never_show_the_recap(store):
    store.docs[f'{ROWS}/source'] = {'id': 'source'}
    store.readable = False

    response = open_link(store, **SOURCES)

    assert (response.status_code, response.json()) == (503, {'detail': 'Daily summary unavailable'})
