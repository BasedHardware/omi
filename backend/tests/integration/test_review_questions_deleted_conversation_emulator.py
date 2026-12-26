"""A stored review question follows the conversation it was made from, through the real delete route."""

from datetime import datetime, timezone
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.exceptions import Aborted
import pytest

from database import candidates, conversations, review_store
from models.candidate import CandidateCreate
from models.review import ReviewItemV2
from routers import review as routes, staged_tasks
from services.users import data_export_registry as export
from tests.integration.test_card_delete_atomic_firestore import _delete
from tests.integration.test_conversation_batch_purge_emulator import _drain_erasures, plane, route  # noqa: F401
from utils import entity_pages, review
from utils.task_intelligence import candidate_service, chat_first_eligibility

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


@pytest.fixture
def suggest(owner, monkeypatch):
    """Stores a suggested task that cites these conversations, and returns the id of its question."""
    _, uid, user = owner
    for key in WORDS:
        user.collection('review_proposals').document(review_store.safe_id(f'spelling:{key}')).delete()
    user.collection('task_intelligence_control').document('state').set({'account_generation': 3})
    monkeypatch.setattr(
        chat_first_eligibility,
        'resolve_task_intelligence_for_user',
        lambda **_kwargs: SimpleNamespace(intelligence_product_enabled=True),
    )
    for name in ('_dispatch_task_integration', '_sync_task_reminder'):
        monkeypatch.setattr(candidate_service, name, lambda *_args, **_kwargs: None)

    def suggest(words, *cited):
        refs = [
            {'kind': 'conversation', 'id': key, 'scope': 'canonical', 'transcript_segment_ids': ['line']}
            for key in cited
        ] or [{'kind': 'memory_item', 'id': 'memory', 'scope': 'canonical'}]
        proposal = CandidateCreate.model_validate(
            {
                'subject_kind': 'task',
                'proposed_action': 'create',
                'task_change': {'description': words},
                'capture_confidence': 0.9,
                'ownership_confidence': 0.9,
                'evidence_refs': refs,
                'source_surface': 'conversation',
            }
        )
        record = candidates.create_candidate(uid, proposal, idempotency_key=words, account_generation=3)
        return f'task:{record.candidate_id}'

    return suggest


@pytest.mark.parametrize('cascade', [True, False])
def test_a_suggested_task_needs_one_conversation_that_is_still_there(owner, route, suggest, cascade):  # noqa: F811
    client, uid, user = owner
    gone = suggest('Invented task of gone', 'gone')
    both = suggest('Invented task of both', 'gone', 'kept')
    none = suggest('Invented task without a conversation')
    accepted = user.collection('action_items').document('accepted')
    accepted.set({'id': 'accepted', 'description': 'Accepted before', 'conversation_id': 'kept', 'completed': False})
    assert _shown(client)[0] == {gone, both, none}

    assert _delete(route, cascade=cascade).status_code == 204
    shown, text = _shown(client)
    assert shown == {both, none}
    assert 'Invented task of gone' not in text and WORDS['gone'] not in text and WORDS['kept'] in text
    assert accepted.get().to_dict()['description'] == 'Accepted before'

    for version, code in (('v1', 409), ('v2', 200)):
        refused = client.post(f'/{version}/review/items/{gone}/answer', json={'task': {'decision': 'accept'}})
        assert refused.status_code == code and not refused.json().get('applied'), refused.text
    assert candidates.get_candidate(uid, gone.partition(':')[2]).status.value == 'pending'
    assert [row.id for row in user.collection('action_items').stream()] == ['accepted']
    taken = client.post(f'/v2/review/items/{both}/answer', json={'task': {'decision': 'accept'}})
    assert taken.status_code == 200, taken.text


def test_the_old_task_list_never_carries_a_task_suggested_from_a_conversation(owner, suggest):
    _, uid, _ = owner
    suggest('Invented task of kept', 'kept')
    old = CandidateCreate.model_validate(
        {
            'subject_kind': 'task',
            'proposed_action': 'create',
            'task_change': {'description': 'Invented task from the old list'},
            'capture_confidence': 0.9,
            'ownership_confidence': 0.9,
            'evidence_refs': [{'kind': 'external', 'id': 'legacy-staged-1', 'scope': 'canonical'}],
            'source_surface': 'legacy_staged',
        }
    )
    candidates.create_candidate(uid, old, idempotency_key='old', account_generation=3)
    app = FastAPI()
    app.include_router(staged_tasks.router)
    app.dependency_overrides[staged_tasks.auth.get_current_user_uid] = lambda: uid
    response = TestClient(app).get('/v1/staged-tasks')
    assert response.status_code == 200, response.text
    assert [row['description'] for row in response.json()['items']] == ['Invented task from the old list']


def test_a_suggested_task_that_cannot_be_checked_is_left_out_alone(owner, suggest, monkeypatch):
    client, _, _ = owner
    unread, kept = suggest('Invented task of gone', 'gone'), suggest('Invented task of kept', 'kept')
    read = conversations.get_conversation_raw_snapshot

    def fail(uid, key, **kwargs):
        if key == 'gone':
            raise Aborted('Synthetic read failure')
        return read(uid, key, **kwargs)

    with monkeypatch.context() as broken:
        broken.setattr(conversations, 'get_conversation_raw_snapshot', fail)
        assert _shown(client)[0] == {kept}
    assert _shown(client)[0] == {unread, kept}
