"""Exercise the existing-persona verification flow with local profile and datastore fakes."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException

from database import apps as apps_db
from database import persona_sources
from routers import apps
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils import social


@pytest.fixture
def flow(monkeypatch):
    path = (apps_db.apps_collection, 'persona')
    database = StrictFirestore(
        {path: {'uid': 'owner', 'category': 'personality-emulation', 'connected_accounts': ['omi'], 'name': 'original'}}
    )
    monkeypatch.setattr(apps_db, 'get_firestore_client', lambda: database)
    monkeypatch.setattr(persona_sources, 'get_firestore_client', lambda: database)
    monkeypatch.setattr(
        apps,
        'get_persona_by_id_db',
        lambda pid: (
            dict(database.rows[(apps_db.apps_collection, pid)])
            if (apps_db.apps_collection, pid) in database.rows
            else None
        ),
    )
    monkeypatch.setattr(apps, 'get_user_from_uid', lambda uid: {'uid': uid})
    provider = SimpleNamespace(provider_id='apple.com')
    monkeypatch.setattr(apps.auth, 'get_user', lambda uid: SimpleNamespace(provider_data=[provider]))
    monkeypatch.setattr(apps, 'verify_latest_tweet', AsyncMock(return_value={'verified': True}))
    monkeypatch.setattr(
        social, 'get_twitter_profile', AsyncMock(return_value=SimpleNamespace(profile='handle', avatar=''))
    )
    timeline = AsyncMock(return_value=SimpleNamespace(timeline=['synthetic tweet']))
    memories = Mock()
    invalidate = Mock()
    monkeypatch.setattr(social, 'get_twitter_timeline', timeline)
    monkeypatch.setattr(social, 'create_memories_from_twitter_tweets', memories)
    monkeypatch.setattr(social, 'invalidate_public_approved_apps_cache', invalidate)
    return SimpleNamespace(database=database, path=path, timeline=timeline, memories=memories, invalidate=invalidate)


def verify():
    return asyncio.run(apps.verify_twitter_ownership_tweet('name', 'handle', uid='owner', persona_id='persona'))


def test_owner_can_link_and_retry(flow):
    for _ in range(2):
        assert verify() == {'verified': True, 'persona_id': 'persona'}
    row = flow.database.rows[flow.path]
    assert row['uid'] == 'owner' and row['name'] == 'original'
    assert row['twitter']['username'] == 'handle'
    assert row['connected_accounts'] == ['omi', 'twitter']
    assert flow.memories.call_count == 2
    flow.memories.assert_called_with('owner', 'persona', ['synthetic tweet'])


@pytest.mark.parametrize('change', ['transferred', 'deleted', 'nonpersona'])
def test_target_must_be_owned_at_commit(flow, monkeypatch, change):
    async def profile(_handle):
        if change == 'transferred':
            flow.database.rows[flow.path]['uid'] = 'new-owner'
        elif change == 'deleted':
            del flow.database.rows[flow.path]
        else:
            flow.database.rows[flow.path]['category'] = 'utilities-and-tools'
        return SimpleNamespace(profile='handle', avatar='')

    monkeypatch.setattr(social, 'get_twitter_profile', profile)
    with pytest.raises(HTTPException) as error:
        verify()
    assert error.value.status_code == 404
    assert flow.database.transactions[0].updates == []
    flow.timeline.assert_not_awaited()
    flow.memories.assert_not_called()
    flow.invalidate.assert_not_called()


@pytest.mark.parametrize('state', ['new', 'owner', 'other', 'transferred', 'deleted'])
def test_create_or_update_checks_the_owner_before_publication(flow, monkeypatch, state):
    monkeypatch.setattr(apps.auth, 'get_user', lambda uid: SimpleNamespace(provider_data=[]))
    key = flow.path
    row = flow.database.rows[key]
    row['id'] = 'persona'
    if state == 'other':
        row['uid'] = 'another-owner'
    if state == 'new':
        del flow.database.rows[key]
    monkeypatch.setattr(
        social, 'get_persona_by_username_twitter_handle_db', lambda *_: None if state == 'new' else dict(row)
    )
    monkeypatch.setattr(
        social,
        'get_twitter_profile',
        AsyncMock(return_value=SimpleNamespace(profile='handle', avatar='', name='name', desc='description')),
    )
    flow.timeline.return_value = SimpleNamespace(timeline=[SimpleNamespace(text='fixture', created_at='today')])
    cached_username = Mock()
    monkeypatch.setattr(social, 'claim_username', cached_username)
    monkeypatch.setattr(social, 'username_owner_db', lambda _name: None)

    def prompt(*_):
        if state == 'transferred':
            row['uid'] = 'new-owner'
        elif state == 'deleted':
            del flow.database.rows[key]
        elif state == 'owner':
            row['name'] = 'updated during generation'
        return 'synthetic prompt'

    monkeypatch.setattr(social, 'generate_twitter_persona_prompt', prompt)
    if state in {'other', 'transferred', 'deleted'}:
        with pytest.raises(HTTPException) as error:
            verify()
        assert error.value.status_code == 404
        assert all(not txn.updates and not txn.creates for txn in flow.database.transactions)
        # The latch is taken before the write, so only a persona lost during generation reaches it.
        assert cached_username.called == (state != 'other')
        flow.memories.assert_not_called()
        flow.invalidate.assert_not_called()
        return

    persona_id = verify()['persona_id']
    saved = flow.database.rows[(apps_db.apps_collection, persona_id)]
    assert saved['uid'] == 'owner'
    assert saved['twitter']['username'] == 'handle'
    assert saved['persona_prompt'] == 'synthetic prompt'
    assert saved['name'] == ('name' if state == 'new' else 'updated during generation')
    cached_username.assert_called_once_with('name', 'owner')
    flow.memories.assert_called_once_with('owner', persona_id, flow.timeline.return_value.timeline)


def test_mixed_case_handle_resolves_canonical_owner_check(flow, monkeypatch):
    monkeypatch.setattr(apps.auth, 'get_user', lambda uid: SimpleNamespace(provider_data=[]))
    existing_row = {**flow.database.rows[flow.path], 'id': 'persona', 'uid': 'owner'}

    def lookup(username, handle):
        return dict(existing_row) if (username, handle) == ('name', 'handle') else None

    monkeypatch.setattr(social, 'get_persona_by_username_twitter_handle_db', lookup)
    monkeypatch.setattr(
        social,
        'get_twitter_profile',
        AsyncMock(return_value=SimpleNamespace(profile='handle', avatar='', name='name', desc='description')),
    )
    flow.timeline.return_value = SimpleNamespace(timeline=[SimpleNamespace(text='fixture', created_at='today')])
    cached_username = Mock()
    monkeypatch.setattr(social, 'claim_username', cached_username)
    monkeypatch.setattr(social, 'username_owner_db', lambda _name: None)

    with pytest.raises(HTTPException) as error:
        asyncio.run(apps.verify_twitter_ownership_tweet('name', 'HANDLE', uid='other', persona_id=None))
    assert error.value.status_code == 404
    assert flow.database.transactions == []
    cached_username.assert_not_called()
    flow.memories.assert_not_called()
    flow.invalidate.assert_not_called()


def test_omi_personas_skip_null_connected_accounts(monkeypatch):
    rows = [{'id': 'a', 'connected_accounts': None}, {'id': 'b'}, {'id': 'c', 'connected_accounts': ['omi']}]
    docs = [SimpleNamespace(to_dict=lambda row=row: row) for row in rows]
    query = SimpleNamespace(get=lambda: docs)
    collection = SimpleNamespace(where=lambda **_: query)
    monkeypatch.setattr(apps_db, 'db', SimpleNamespace(collection=lambda _name: collection))
    assert [row['id'] for row in apps_db.get_omi_personas_by_uid_db('owner')] == ['c']


def test_a_username_another_account_holds_writes_no_persona(monkeypatch, flow):
    monkeypatch.setattr(apps.auth, 'get_user', lambda uid: SimpleNamespace(provider_data=[]))
    monkeypatch.setattr(social, 'get_persona_by_username_twitter_handle_db', lambda *_: None)
    monkeypatch.setattr(
        social,
        'get_twitter_profile',
        AsyncMock(return_value=SimpleNamespace(profile='handle', avatar='', name='name', desc='description')),
    )
    flow.timeline.return_value = SimpleNamespace(timeline=[SimpleNamespace(text='fixture', created_at='today')])
    monkeypatch.setattr(social, 'generate_twitter_persona_prompt', lambda *_: 'synthetic prompt')
    cached_username = Mock()
    monkeypatch.setattr(social, 'claim_username', cached_username)
    monkeypatch.setattr(social, 'username_owner_db', lambda _name: 'someone-else')

    with pytest.raises(HTTPException) as error:
        asyncio.run(apps.verify_twitter_ownership_tweet('name', 'handle', uid='owner', persona_id=None))

    assert error.value.status_code == 409
    assert all(not txn.updates and not txn.creates for txn in flow.database.transactions)
    cached_username.assert_not_called()


def test_a_lost_username_latch_race_writes_no_persona(monkeypatch, flow):
    # Both claimants pass the persona-owner check; the latch loser must not have written a persona.
    monkeypatch.setattr(apps.auth, 'get_user', lambda uid: SimpleNamespace(provider_data=[]))
    monkeypatch.setattr(social, 'get_persona_by_username_twitter_handle_db', lambda *_: None)
    monkeypatch.setattr(
        social,
        'get_twitter_profile',
        AsyncMock(return_value=SimpleNamespace(profile='handle', avatar='', name='name', desc='description')),
    )
    flow.timeline.return_value = SimpleNamespace(timeline=[SimpleNamespace(text='fixture', created_at='today')])
    monkeypatch.setattr(social, 'generate_twitter_persona_prompt', lambda *_: 'synthetic prompt')
    monkeypatch.setattr(social, 'username_owner_db', lambda _name: None)
    lost_latch = Mock(side_effect=ValueError('username_taken'))
    monkeypatch.setattr(social, 'claim_username', lost_latch)
    rows_before = dict(flow.database.rows)

    with pytest.raises(HTTPException) as error:
        asyncio.run(apps.verify_twitter_ownership_tweet('name', 'handle', uid='owner', persona_id=None))

    assert error.value.status_code == 409
    lost_latch.assert_called_once_with('name', 'owner')
    assert flow.database.rows == rows_before
    assert all(not txn.updates and not txn.creates for txn in flow.database.transactions)
    flow.memories.assert_not_called()
    flow.invalidate.assert_not_called()
