"""Exercise the production release-channel route locally with synthetic auth."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import dream_cohort
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore


def _make_client(monkeypatch, db: StrictFirestore, uid: str = 'synthetic-authed-user') -> TestClient:
    monkeypatch.setattr(dream_cohort, 'get_firestore_client', lambda: db)
    app = FastAPI()
    app.include_router(dream_cohort.router)
    app.dependency_overrides[dream_cohort.auth.get_current_user_uid] = lambda: uid
    return TestClient(app)


def test_authenticated_channel_contract_and_store_exit(monkeypatch):
    db = StrictFirestore()
    client = _make_client(monkeypatch, db)
    user_path = ('users', 'synthetic-authed-user')

    monkeypatch.setenv('DREAM_AGENT_ENABLED', 'false')
    assert client.put('/v1/users/release-channel', json={'release_channel': 'testflight'}).status_code == 404
    assert user_path not in db.rows

    monkeypatch.setenv('DREAM_AGENT_ENABLED', 'true')
    for channel in ('testflight', 'app_store', 'dev'):
        response = client.put('/v1/users/release-channel', json={'release_channel': channel, 'app_build': 300})
        assert response.status_code == 204
        assert db.rows[user_path] == {'dream_release_channel': channel, 'dream_app_build': 300}

    response = client.put('/v1/users/release-channel', json={'release_channel': 'testflight'})
    assert response.status_code == 204
    assert db.rows[user_path] == {'dream_release_channel': 'testflight', 'dream_app_build': None}

    assert client.put('/v1/users/release-channel', json={'release_channel': 'production'}).status_code == 422


def test_release_channel_hint_does_not_control_all_user_eligibility(monkeypatch):
    from config.dream_agent import eligible

    monkeypatch.setenv('DREAM_AGENT_ENABLED', 'true')
    monkeypatch.setenv('DREAM_AGENT_TESTFLIGHT_ENABLED', 'true')
    monkeypatch.setenv('DREAM_AGENT_UID_ALLOWLIST', '')
    monkeypatch.delenv('DREAM_AGENT_TESTFLIGHT_MIN_BUILD', raising=False)
    db = StrictFirestore()
    client = _make_client(monkeypatch, db)
    response = client.put('/v1/users/release-channel', json={'release_channel': 'testflight'})
    assert response.status_code == 204
    user = db.rows[('users', 'synthetic-authed-user')]
    assert eligible('synthetic-authed-user', user)
    monkeypatch.setenv('DREAM_AGENT_TESTFLIGHT_MIN_BUILD', '300')
    assert eligible('synthetic-authed-user', user)


@pytest.mark.parametrize('wipe_status', ['pending_deletion', 'pending', 'running', 'completed', None, 123])
def test_release_channel_refuses_and_does_not_recreate_deleted_user_doc(monkeypatch, wipe_status):
    monkeypatch.setenv('DREAM_AGENT_ENABLED', 'true')
    db = StrictFirestore()
    marker = {} if wipe_status is None else {'wipe_status': wipe_status}
    db.rows[('account_deletions', 'synthetic-authed-user')] = marker
    client = _make_client(monkeypatch, db)

    response = client.put('/v1/users/release-channel', json={'release_channel': 'app_store', 'app_build': 1500})

    assert response.status_code == 403
    assert ('users', 'synthetic-authed-user') not in db.rows


@pytest.mark.parametrize('wipe_status', ['cancelled', 'billing_failed'])
def test_release_channel_allows_restored_or_billing_failed_accounts(monkeypatch, wipe_status):
    monkeypatch.setenv('DREAM_AGENT_ENABLED', 'true')
    db = StrictFirestore()
    db.rows[('account_deletions', 'synthetic-authed-user')] = {'wipe_status': wipe_status}
    db.rows[('users', 'synthetic-authed-user')] = {'language': 'en'}
    client = _make_client(monkeypatch, db)

    response = client.put('/v1/users/release-channel', json={'release_channel': 'app_store', 'app_build': 1500})

    assert response.status_code == 204
    assert db.rows[('users', 'synthetic-authed-user')] == {
        'language': 'en',
        'dream_release_channel': 'app_store',
        'dream_app_build': 1500,
    }
