"""A public recap link opens only if every conversation the recap was written from can be shown."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.exceptions import ServiceUnavailable

from routers import users
from tests.unit.fixtures.generic_firestore_fake import FakeFirestore, FakeSnapshot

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
    left_out = None

    def get_all(self, references, field_paths=None, **_options):
        if not self.readable:
            raise ServiceUnavailable('synthetic outage')
        found = [reference.get() for reference in references if reference.path != self.left_out]
        if field_paths is None:
            return found
        return [
            FakeSnapshot(
                doc.reference.path,
                {key: value for key, value in doc.to_dict().items() if key in field_paths} if doc.exists else None,
            )
            for doc in found
        ]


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


def owner_reads(store):
    app = FastAPI()
    app.include_router(users.router)
    app.dependency_overrides[users.auth.get_current_user_uid] = lambda: UID
    client = TestClient(app, raise_server_exceptions=False)
    listed = client.get('/v1/users/daily-summaries')
    assert listed.status_code == 200
    by_date = users.daily_summaries_db.get_daily_summary_by_date(UID, store.docs[RECAP]['date'])
    return {
        'list': [row['id'] for row in listed.json()['summaries']],
        'detail': client.get('/v1/users/daily-summaries/recap').status_code,
        'date': by_date and by_date['id'],
    }


@pytest.mark.parametrize('field', SOURCES)
@pytest.mark.parametrize(
    'rows',
    [
        {},
        {f'{ROWS}/source': {'id': 'source', 'deleted': True}},
        {f'{ROWS}/source': {'id': 'source'}, f'{MARKERS}/source': {'id': 'source'}},
        {f'{ROWS}/source': {'id': 'source', 'sync_merged_into': 'gone'}},
        {'users/someone-else/conversations/source': {'id': 'source'}},
        {f'{ROWS}/source': {'id': 'source', 'pre_pairing_quarantined': True}},
        {f'{ROWS}/source': {'id': 'source', 'home_hidden_reason': 'pre_account_untrusted_capture'}},
        {f'{ROWS}/source': {'id': 'source', 'pre_pairing_quarantined': True, 'sync_merged_into': 'live'}},
        {
            f'{ROWS}/source': {'id': 'source', 'sync_merged_into': 'next'},
            f'{ROWS}/next': {'id': 'next', 'home_hidden_reason': 'pre_account_untrusted_capture'},
        },
    ],
    ids=[
        'no-longer-stored',
        'hidden',
        'marked',
        'merged-into-one-that-is-gone',
        'only-in-another-account',
        'early',
        'early-by-its-reason',
        'early-and-merged-on',
        'merged-into-an-early-one',
    ],
)
def test_one_source_that_cannot_be_shown_closes_the_link(store, field, rows):
    store.docs.update(rows)

    response = open_link(store, **{field: SOURCES[field]})

    assert (response.status_code, response.json()) == (404, {'detail': 'Daily summary not found'})


@pytest.mark.parametrize(
    'rows',
    [
        {f'{ROWS}/source': {'id': 'source'}},
        {f'{ROWS}/source': {'id': 'source', 'deleted': True, 'sync_merged_into': 'live'}},
        {f'{ROWS}/source': {'id': 'source', 'home_hidden': True, 'home_hidden_reason': 'another'}},
    ],
    ids=['stored', 'merged-into-a-live-one', 'hidden-from-home-only'],
)
def test_live_sources_keep_the_link_open(store, rows):
    store.docs.update(rows)

    response = open_link(store, **SOURCES)

    assert response.status_code == 200
    assert response.json()['overview'] == 'What was said'


@pytest.mark.parametrize(
    'fields',
    [
        {},
        {'conversation_refs': [{'id': 'not/a-document-id'}, {'id': None}]},
        {'earlier_recap_refs': None},
        {'earlier_recap_refs': []},
    ],
)
def test_a_recap_that_names_no_conversation_stays_open(store, fields):
    assert open_link(store, **fields).status_code == 200


def test_sources_that_cannot_be_read_never_show_the_recap(store):
    store.docs[f'{ROWS}/source'] = {'id': 'source'}
    store.readable = False

    response = open_link(store, **SOURCES)

    assert (response.status_code, response.json()) == (503, {'detail': 'Daily summary unavailable'})


@pytest.mark.parametrize('path', [f'{ROWS}/source', f'{MARKERS}/source', f'{ROWS}/next'])
def test_an_answer_that_leaves_one_out_never_shows_the_recap(store, path):
    store.docs[f'{ROWS}/source'] = {'id': 'source', 'sync_merged_into': 'next'}
    store.docs[f'{ROWS}/next'] = {'id': 'next'}
    assert open_link(store, **SOURCES).status_code == 200

    store.left_out = path

    assert open_link(store, **SOURCES).status_code == 503


# The same values as in TestSharedHidesARecapWithADeletedSource (backend-go/internal/adapters/usercontentstore).
@pytest.mark.parametrize(
    'stored',
    [
        '',
        'live',
        7,
        False,
        {},
        {'id': 'live'},
        ['live'],
        [None],
        [{}],
        [{'id': None}],
        [{'id': ''}],
        [{'id': 7}],
        [{'id': ['live']}],
        [{'id': 'a/b'}],
        [{'id': '..'}],
        [{'id': '__live__'}],
        [{'id': 'live'}, {'id': 'x' * 1501}],
    ],
    ids=repr,
)
def test_earlier_sources_that_cannot_be_read_never_show_the_recap(store, stored):
    assert open_link(store, earlier_recap_refs=stored).status_code == 503


@pytest.mark.parametrize('marked', [False, True], ids=['no-longer-stored', 'marked'])
def test_an_earlier_source_closes_the_link_and_leaves_the_owner_the_recap(store, marked):
    if marked:
        store.docs[f'{MARKERS}/source'] = {'id': 'source'}

    link = open_link(store, conversation_refs=[{'id': 'live'}], earlier_recap_refs=[{'id': 'source'}])

    assert link.status_code == 404
    assert owner_reads(store) == {'list': ['recap'], 'detail': 200, 'date': 'recap'}


def test_a_missing_one_merged_in_by_sync_closes_the_link_and_leaves_the_owner_the_recap(store):
    store.docs[f'{ROWS}/source'] = {'id': 'source', 'sync_merged_from': ['donor']}

    assert open_link(store, conversation_refs=[{'id': 'source'}]).status_code == 404
    assert owner_reads(store) == {'list': ['recap'], 'detail': 200, 'date': 'recap'}

    store.docs[f'{ROWS}/donor'] = {'id': 'donor', 'deleted': True, 'sync_merged_into': 'source'}

    assert open_link(store, conversation_refs=[{'id': 'source'}]).status_code == 200


@pytest.mark.parametrize('fields', [{'earlier_recap_refs': 7}, {'conversation_refs': [{'id': 'source'}]}])
def test_a_private_recap_is_not_found_whatever_its_sources_say(store, fields):
    store.readable = False

    response = open_link(store, visibility='private', **fields)

    assert (response.status_code, response.json()) == (404, {'detail': 'Daily summary not found'})


def test_a_source_of_its_own_still_takes_the_recap_from_the_owner(store):
    store.docs[f'{MARKERS}/source'] = {'id': 'source'}

    assert open_link(store, conversation_refs=[{'id': 'source'}]).status_code == 404
    assert owner_reads(store) == {'list': [], 'detail': 404, 'date': None}
