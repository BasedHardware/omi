"""Hermetic ownership and visibility guards for persona Twitter verification and greeting routes."""

import asyncio
import copy
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from database import apps as apps_db
from routers import apps as apps_router
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils import apps as apps_utils
from utils import social


def _build_client(viewer_state: SimpleNamespace) -> TestClient:
    api = FastAPI()
    api.include_router(apps_router.router)
    for route in api.routes:
        for dependency in getattr(getattr(route, 'dependant', None), 'dependencies', []):
            if dependency.name == 'uid':
                api.dependency_overrides[dependency.call] = lambda: viewer_state.uid
    return TestClient(api)


def _setup_verify_ownership(monkeypatch, persona_doc, *, viewer_uid: str = 'attacker'):
    viewer = SimpleNamespace(uid=viewer_uid)
    verify_tweet = AsyncMock(return_value={'tweet': 'Verifying my clone(handle)', 'verified': True})
    add_twitter = AsyncMock(return_value=True)
    monkeypatch.setattr(apps_router, 'get_user_from_uid', lambda uid: {'uid': uid})
    monkeypatch.setattr(
        apps_router.auth,
        'get_user',
        lambda uid: SimpleNamespace(provider_data=[SimpleNamespace(provider_id='google.com')]),
    )
    monkeypatch.setattr(
        apps_router,
        'get_persona_by_id_db',
        lambda pid: copy.deepcopy(persona_doc) if persona_doc and pid == persona_doc.get('id') else None,
    )
    monkeypatch.setattr(apps_router, 'is_app_creator_deletion_blocked', lambda doc: False)
    monkeypatch.setattr(apps_router, 'verify_latest_tweet', verify_tweet)
    monkeypatch.setattr(apps_router, 'add_twitter_to_persona', add_twitter)
    return _build_client(viewer), verify_tweet, add_twitter


def test_verify_twitter_ownership_rejects_non_owner_before_verifying_or_linking(monkeypatch):
    client, verify_tweet, add_twitter = _setup_verify_ownership(
        monkeypatch,
        {'id': 'persona-1', 'uid': 'owner', 'category': 'personality-emulation'},
        viewer_uid='attacker',
    )

    resp = client.get(
        '/v1/personas/twitter/verify-ownership',
        params={'username': 'victim', 'handle': '@victim', 'persona_id': 'persona-1'},
    )

    assert resp.status_code == 403
    verify_tweet.assert_not_awaited()
    add_twitter.assert_not_awaited()


@pytest.mark.parametrize(
    'persona_id, persona_doc', [('missing-persona', None), ('bad/id', {'id': 'bad/id', 'uid': 'owner'})]
)
def test_verify_twitter_ownership_rejects_missing_or_invalid_persona_with_404(monkeypatch, persona_id, persona_doc):
    client, verify_tweet, add_twitter = _setup_verify_ownership(monkeypatch, persona_doc, viewer_uid='owner')

    resp = client.get(
        '/v1/personas/twitter/verify-ownership',
        params={'username': 'owner', 'handle': '@owner', 'persona_id': persona_id},
    )

    assert resp.status_code == 404
    verify_tweet.assert_not_awaited()
    add_twitter.assert_not_awaited()


def test_verify_twitter_ownership_succeeds_for_owner(monkeypatch):
    client, verify_tweet, add_twitter = _setup_verify_ownership(
        monkeypatch,
        {'id': 'persona-1', 'uid': 'owner', 'category': 'personality-emulation'},
        viewer_uid='owner',
    )

    resp = client.get(
        '/v1/personas/twitter/verify-ownership',
        params={'username': '@owner', 'handle': '@owner_handle', 'persona_id': 'persona-1'},
    )

    assert resp.status_code == 200
    assert resp.json()['verified'] is True
    assert resp.json()['persona_id'] == 'persona-1'
    verify_tweet.assert_awaited_once_with('owner', 'owner_handle')
    add_twitter.assert_awaited_once_with('owner_handle', 'persona-1', 'owner')


def test_add_twitter_to_persona_refuses_mismatched_expected_uid_without_db_or_memory_writes(monkeypatch):
    path = (apps_db.apps_collection, 'persona-1')
    initial = {
        'id': 'persona-1',
        'uid': 'owner',
        'category': 'personality-emulation',
        'connected_accounts': ['omi'],
    }
    database = StrictFirestore({path: copy.deepcopy(initial)})
    monkeypatch.setattr(apps_db, 'get_firestore_client', lambda: database)
    profile_mock = AsyncMock(return_value=SimpleNamespace(profile='handle', avatar='avatar-url'))
    timeline_mock = AsyncMock(return_value=SimpleNamespace(timeline=['tweet-1']))
    memories_mock = Mock()
    invalidate_mock = Mock()
    monkeypatch.setattr(social, 'get_twitter_profile', profile_mock)
    monkeypatch.setattr(social, 'get_twitter_timeline', timeline_mock)
    monkeypatch.setattr(social, 'create_memories_from_twitter_tweets', memories_mock)
    monkeypatch.setattr(social, 'invalidate_public_approved_apps_cache', invalidate_mock)

    result = asyncio.run(social.add_twitter_to_persona('handle', 'persona-1', 'owner', expected_uid='attacker'))

    assert result is False
    assert database.rows[path] == initial
    assert database.transactions == []
    profile_mock.assert_not_awaited()
    timeline_mock.assert_not_awaited()
    memories_mock.assert_not_called()
    invalidate_mock.assert_not_called()


def test_add_twitter_to_persona_refuses_non_owner_uid_at_transaction_without_mutating_or_creating_memories(monkeypatch):
    path = (apps_db.apps_collection, 'persona-1')
    initial = {
        'id': 'persona-1',
        'uid': 'owner',
        'category': 'personality-emulation',
        'connected_accounts': ['omi'],
    }
    database = StrictFirestore({path: copy.deepcopy(initial)})
    monkeypatch.setattr(apps_db, 'get_firestore_client', lambda: database)
    monkeypatch.setattr(
        social,
        'get_twitter_profile',
        AsyncMock(return_value=SimpleNamespace(profile='handle', avatar='avatar-url')),
    )
    timeline_mock = AsyncMock(return_value=SimpleNamespace(timeline=['tweet-1']))
    memories_mock = Mock()
    invalidate_mock = Mock()
    monkeypatch.setattr(social, 'get_twitter_timeline', timeline_mock)
    monkeypatch.setattr(social, 'create_memories_from_twitter_tweets', memories_mock)
    monkeypatch.setattr(social, 'invalidate_public_approved_apps_cache', invalidate_mock)

    result = asyncio.run(social.add_twitter_to_persona('handle', 'persona-1', 'attacker'))

    assert result is False
    assert database.rows[path] == initial
    assert 'twitter' not in database.rows[path]
    assert database.rows[path]['connected_accounts'] == ['omi']
    assert database.transactions[0].updates == []
    timeline_mock.assert_not_awaited()
    memories_mock.assert_not_called()
    invalidate_mock.assert_not_called()


def test_add_twitter_to_persona_succeeds_for_owner(monkeypatch):
    path = (apps_db.apps_collection, 'persona-1')
    database = StrictFirestore(
        {
            path: {
                'id': 'persona-1',
                'uid': 'owner',
                'category': 'personality-emulation',
                'connected_accounts': ['omi'],
            }
        }
    )
    monkeypatch.setattr(apps_db, 'get_firestore_client', lambda: database)
    monkeypatch.setattr(
        social,
        'get_twitter_profile',
        AsyncMock(return_value=SimpleNamespace(profile='handle', avatar='avatar-url')),
    )
    monkeypatch.setattr(social, 'get_twitter_timeline', AsyncMock(return_value=SimpleNamespace(timeline=['tweet-1'])))
    memories_mock = Mock()
    invalidate_mock = Mock()
    monkeypatch.setattr(social, 'create_memories_from_twitter_tweets', memories_mock)
    monkeypatch.setattr(social, 'invalidate_public_approved_apps_cache', invalidate_mock)

    result = asyncio.run(social.add_twitter_to_persona('handle', 'persona-1', 'owner', expected_uid='owner'))

    assert result is True
    assert database.rows[path]['connected_accounts'] == ['omi', 'twitter']
    assert database.rows[path]['twitter']['username'] == 'handle'
    invalidate_mock.assert_called_once_with()
    memories_mock.assert_called_once_with('owner', 'persona-1', ['tweet-1'])


def _setup_initial_message_client(monkeypatch, persona_doc, *, viewer_uid: str):
    viewer = SimpleNamespace(uid=viewer_uid)
    intro_mock = Mock(return_value='Hello from persona')
    tracked = []

    @contextmanager
    def fake_track_usage(uid, feature):
        tracked.append((uid, feature))
        yield

    monkeypatch.setattr(apps_router, 'require_generated_compute', lambda uid, feature: None)
    monkeypatch.setattr(apps_router, 'generate_persona_intro_message', intro_mock)
    monkeypatch.setattr(apps_router, 'track_usage', fake_track_usage)
    monkeypatch.setattr(
        apps_utils, 'get_persona_by_username_db', lambda _u: copy.deepcopy(persona_doc) if persona_doc else None
    )
    monkeypatch.setattr(
        apps_utils, 'get_app_by_id_db', lambda _aid: copy.deepcopy(persona_doc) if persona_doc else None
    )
    monkeypatch.setattr(apps_utils, 'is_app_creator_deletion_blocked', lambda *a, **kw: False)
    monkeypatch.setattr(apps_utils, 'is_tester', lambda _u: False)
    return _build_client(viewer), intro_mock, tracked


def _base_persona(**overrides):
    doc = {
        'id': 'persona-1',
        'uid': 'owner',
        'name': 'Ada',
        'username': 'ada',
        'author': 'Ada',
        'description': 'Sailor',
        'image': '',
        'status': 'approved',
        'approved': True,
        'private': False,
        'category': 'personality-emulation',
        'capabilities': ['persona'],
        'persona_prompt': 'SECRET PERSONA PROMPT',
    }
    doc.update(overrides)
    return doc


@pytest.mark.parametrize(
    'persona_doc',
    [
        None,
        _base_persona(approved=False, private=False),
        _base_persona(approved=True, private=True),
        _base_persona(approved=True, private=None),
        {k: v for k, v in _base_persona(approved=True).items() if k != 'private'},
    ],
    ids=['missing', 'unapproved', 'private', 'null-private', 'missing-private'],
)
def test_get_twitter_initial_message_blocks_non_owner_for_unapproved_or_non_public_personas(monkeypatch, persona_doc):
    client, intro_mock, tracked = _setup_initial_message_client(monkeypatch, persona_doc, viewer_uid='other')

    resp = client.get('/v1/personas/twitter/initial-message', params={'username': 'ada'})

    assert resp.status_code == 200
    assert resp.json() == {'message': ''}
    intro_mock.assert_not_called()
    assert tracked == []


def test_get_twitter_initial_message_allows_public_approved_persona_for_non_owner(monkeypatch):
    persona_doc = _base_persona(approved=True, private=False)
    client, intro_mock, tracked = _setup_initial_message_client(monkeypatch, persona_doc, viewer_uid='other')

    resp = client.get('/v1/personas/twitter/initial-message', params={'username': 'ada'})

    assert resp.status_code == 200
    assert resp.json() == {'message': 'Hello from persona'}
    intro_mock.assert_called_once_with('SECRET PERSONA PROMPT', 'Ada')
    assert len(tracked) == 1


@pytest.mark.parametrize(
    'persona_doc',
    [
        _base_persona(approved=False, private=True),
        _base_persona(approved=True, private=True),
        {k: v for k, v in _base_persona(approved=True).items() if k != 'private'},
    ],
    ids=['unapproved-private', 'approved-private', 'missing-private'],
)
def test_get_twitter_initial_message_allows_owner_own_persona(monkeypatch, persona_doc):
    client, intro_mock, tracked = _setup_initial_message_client(monkeypatch, persona_doc, viewer_uid='owner')

    resp = client.get('/v1/personas/twitter/initial-message', params={'username': 'ada'})

    assert resp.status_code == 200
    assert resp.json() == {'message': 'Hello from persona'}
    intro_mock.assert_called_once_with('SECRET PERSONA PROMPT', 'Ada')
    assert len(tracked) == 1
