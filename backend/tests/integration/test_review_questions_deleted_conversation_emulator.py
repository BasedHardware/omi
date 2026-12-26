"""A stored review question follows the conversation it was made from, through the real delete route."""

from datetime import datetime, timezone

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from database import conversations, review_store
from models.review import ReviewItemV2
from routers import review as routes
from services.users import data_export_registry as export
from tests.integration.test_card_delete_atomic_firestore import _delete
from tests.integration.test_conversation_batch_purge_emulator import _drain_erasures, plane, route  # noqa: F401
from utils import entity_pages, review

pytestmark = pytest.mark.integration
NOW = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)
WORDS = {'gone': 'Invented speech about Jonh', 'kept': 'Another invented line about Jonh'}


def _question(kind, key):
    detail = {
        'spelling': {'term_id': key, 'options': ['John', 'Jonh'], 'allow_custom': True},
        'same_person': {
            'left': {'entity_id': 'person:a', 'type': 'person', 'name': 'Jon'},
            'right': {'entity_id': 'person:b', 'type': 'person', 'name': 'Jonh'},
            'reason': 'Same voice',
        },
    }[kind]
    return ReviewItemV2(
        item_id=f'{kind}:{key}',
        kind=kind,
        title='Invented question',
        quote=WORDS[key],
        source_ref=f'conversations/{key}#line',
        created_at=NOW,
        **{kind: detail},
    )


@pytest.fixture
def owner(plane, monkeypatch):  # noqa: F811
    monkeypatch.setenv('REVIEW_SURFACE_MODE', 'on')
    user = plane.client.collection('users').document(plane.uid)
    for key, words in WORDS.items():
        row = {
            'id': key,
            'status': 'completed',
            'data_protection_level': 'enhanced',
            'started_at': NOW,
            'structured': {'title': 'Invented title'},
            'transcript_segments': [{'id': 'line', 'start': 0, 'end': 4, 'text': words}],
        }
        stored = conversations.encode_conversation_for_write(plane.uid, row, 'enhanced')
        user.collection('conversations').document(key).set(stored)
        source = {'records': {f'conversations/{key}': row}}
        review_store.enqueue_review_proposal(
            plane.uid, _question('spelling', key), evidence_version='v1', source=source
        )
    monkeypatch.setattr(review, 'dream_visible', lambda uid: True)
    app = FastAPI()
    app.include_router(routes.router)
    for dependency in (routes.ReadUser, routes.WriteUser):
        app.dependency_overrides[dependency.dependency] = lambda: plane.uid
    with TestClient(app) as client:
        yield client, plane.uid, user


def _shown(client):
    lists = [client.get(f'/{version}/review/items') for version in ('v1', 'v2')]
    assert [response.status_code for response in lists] == [200, 200]
    assert lists[0].json()['items'] and [item['item_id'] for item in lists[0].json()['items']] == [
        item['item_id'] for item in lists[1].json()['items']
    ]
    return {item['item_id'] for item in lists[0].json()['items']}, ''.join(response.text for response in lists)


@pytest.mark.parametrize('shown_before', [False, True])
@pytest.mark.parametrize('cascade', [True, False])
def test_a_deleted_conversation_takes_its_question_out_of_every_answer(
    owner, route, monkeypatch, cascade, shown_before  # noqa: F811
):
    client, uid, user = owner
    if shown_before:
        assert _shown(client)[0] == {'spelling:gone', 'spelling:kept'}

    assert _delete(route, cascade=cascade).status_code == 204
    # Hidden at once, before the background removal has run, and also after it.
    for _ in range(2):
        shown, text = _shown(client)
        assert shown == {'spelling:kept'}
        assert WORDS['gone'] not in text and WORDS['kept'] in text
        _drain_erasures(monkeypatch, route)

    # The first answer closes the question. The same answer again is a repeat that applies nothing.
    for version, code in (('v1', 409), ('v2', 200)):
        answer = client.post(f'/{version}/review/items/spelling:gone/answer', json={'spelling': {'value': 'John'}})
        assert answer.status_code == (code if shown_before else 404), answer.text
        assert not answer.json().get('applied')
    assert not list(user.collection('memories').limit(1).stream())
    assert client.post('/v2/review/items/spelling:kept/answer', json={'not_sure': True}).status_code == 200


def test_a_person_page_does_not_ask_about_a_deleted_conversation(owner, route):  # noqa: F811
    _, uid, _ = owner
    review_store.enqueue_review_proposal(uid, _question('same_person', 'gone'), evidence_version='v1')
    asked = entity_pages._pending_identity_question(uid, ['person:a'])
    assert asked is not None and asked.item_id == 'same_person:gone'
    assert _delete(route, cascade=False).status_code == 204
    assert entity_pages._pending_identity_question(uid, ['person:a']) is None


@pytest.mark.parametrize('name', ['review_proposals', 'review_answers'])
def test_the_export_rule_leaves_out_a_question_about_a_deleted_conversation(owner, name):
    client, uid, user = owner
    assert _shown(client)[0] == {'spelling:gone', 'spelling:kept'}
    # Neither collection is in the file today. This is the rule their rows are read with once they are.
    assert isinstance(export.USER_COLLECTIONS[name], str)
    entry = export.WITHHELD[name]
    rows = [export.decode_row(uid, entry, snapshot.to_dict()) for snapshot in user.collection(name).stream()]
    kept = [row for row in rows if export.without_cut_speech(entry, row, {'kept'}) is not None]
    assert len(rows) == 2
    assert [row['item']['item_id'] for row in kept] == ['spelling:kept']
