"""Real app HTTP metadata and real finalized-webhook composition with fake IO."""

import json
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from urllib.parse import parse_qs, urlsplit

import fakeredis
import pytest

from testing.bounded_http import mock_post
from redis.exceptions import ConnectionError
from fastapi import FastAPI
from fastapi.testclient import TestClient

os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import routers.apps as apps
import utils.app_integrations as integrations
import utils.plugin_backup_audio as backup_audio
from database import conversation_tombstones
from testing.plugin_transport_test_keys import config_for
from tests.support.lost_reply import lose_reply
from utils.plugin_transport import BACKUP_AUDIO, ZAPIER_CONNECTION, PluginTransport
from utils.plugin_transport_wire import b64encode, decode_base64url, nonce_key, query_digest

APP = 'signed-backup'
BASE = 'https://backup.example.invalid'
ORDINARY = 'signed-ordinary'


def app_record():
    return {
        'id': APP,
        'uid': 'author',
        'name': 'Backup',
        'category': 'productivity-and-organization',
        'author': 'Developer',
        'description': 'Conversation backup',
        'image': 'https://example.invalid/icon.png',
        'capabilities': ['external_integration'],
        'approved': True,
        'private': False,
        'external_integration': {
            'triggers_on': 'memory_creation',
            'webhook_url': BASE + '/conversation',
            'auth_steps': [{'name': 'Connect', 'url': BASE + '/setup/pcloud'}],
            'app_home_url': BASE + '/setup/pcloud',
            'setup_completed_url': BASE + '/setup-completed',
        },
    }


def _registry(monkeypatch, capabilities):
    monkeypatch.setenv(
        'OMI_PLUGIN_TRANSPORT_JSON',
        json.dumps({APP: {'base_url': BASE, 'capabilities': capabilities}, ORDINARY: {'base_url': BASE}}),
    )


@pytest.fixture
def config(monkeypatch):
    for name, value in config_for().items():
        monkeypatch.setenv(name, value)
    _registry(monkeypatch, [BACKUP_AUDIO, ZAPIER_CONNECTION])
    return PluginTransport(APP, BASE)


def test_zapier_connect_issues_a_backend_credential_once_and_requires_current_capability(config, monkeypatch):
    used = {}

    def consume(key, value, *, nx, ex):
        assert nx and 0 < ex <= 615
        if key in used:
            return None
        used[key] = value
        return True

    monkeypatch.setattr(apps, 'request_deadline_redis_client', lambda: SimpleNamespace(set=consume))
    monkeypatch.setattr(apps.auth, 'enforce_account_deletion_http_access', lambda uid: None)
    monkeypatch.setattr(apps, 'get_available_app_by_id', lambda app_id, uid: app_record())
    api = FastAPI()
    api.include_router(apps.router)
    path = f'/v1/apps/{APP}/zapier-connection'
    with TestClient(api) as client:

        def launch(url=BASE + '/setup/pcloud', scope='setup'):
            return parse_qs(urlsplit(config.setup_url(url, 'user-a', scope)).query)['omi_token'][0]

        def exchange(token):
            return client.post(path, headers={'Authorization': f'Bearer {token}'})

        setup = launch()
        response = exchange(setup)
        assert response.status_code == 200
        assert response.headers['Cache-Control'] == 'no-store'
        version, uid, secret = response.json()['token'].split('.')
        assert version == 'oz2' and uid == b64encode(b'user-a') and len(decode_base64url(secret)) == 32
        assert set(used) == {nonce_key(config.decode(setup, 'setup'))}
        assert exchange(setup).status_code == 401
        assert exchange(response.json()['token']).status_code == 401
        assert client.post(path).status_code == 401
        assert exchange(launch(scope='status')).status_code == 401
        assert exchange(launch(url=BASE + '/elsewhere')).status_code == 401

        pending = launch()
        _registry(monkeypatch, [BACKUP_AUDIO])
        assert exchange(pending).status_code == 403
        assert nonce_key(config.decode(pending, 'setup')) not in used
        _registry(monkeypatch, [BACKUP_AUDIO, ZAPIER_CONNECTION])
        assert exchange(pending).status_code == 200

        store = fakeredis.FakeRedis()
        monkeypatch.setattr(apps, 'request_deadline_redis_client', lambda: store)
        answered = launch()
        with lose_reply(store, 'execute_command', error=ConnectionError('reset')):
            assert exchange(answered).status_code == 200
        assert exchange(answered).status_code == 401

        down = MagicMock()
        down.set.side_effect = ConnectionError('offline')
        monkeypatch.setattr(apps, 'request_deadline_redis_client', lambda: down)
        assert exchange(launch()).status_code == 503

        monkeypatch.delenv('OMI_PLUGIN_TRANSPORT_JSON')
        assert exchange(setup).status_code == 503


def test_app_http_response_receives_a_fresh_account_bound_launch(config, monkeypatch):
    record = app_record()
    monkeypatch.setattr(apps, 'get_available_app_by_id_with_reviews', lambda app_id, uid: record)
    monkeypatch.setattr(apps, 'get_is_user_paid_app', lambda *args: False)
    api = FastAPI()
    api.include_router(apps.router)
    api.dependency_overrides[apps.auth.get_current_user_uid] = lambda: 'user-a'
    with TestClient(api) as client:
        response = client.get('/v1/apps/' + APP)
    assert response.status_code == 200
    integration = response.json()['external_integration']
    for url, scope in (
        (integration['auth_steps'][0]['url'], 'setup'),
        (integration['app_home_url'], 'setup'),
        (integration['setup_completed_url'], 'status'),
    ):
        params = parse_qs(urlsplit(url).query)
        assert params['uid'] == ['user-a']
        assert config.decode(params['omi_token'][0], scope)['sub'] == 'user-a'
    assert 'omi_token' not in record['external_integration']['auth_steps'][0]['url']


@pytest.mark.asyncio
@pytest.mark.parametrize('visibility', ['visible', 'removed', 'unavailable'])
async def test_actual_finalized_fanout_signs_payload_and_retains_idempotency(config, monkeypatch, visibility):
    def check(uid, held, **_):
        assert uid == 'user-a' and held is conversation
        if visibility == 'unavailable':
            raise integrations.ConversationMarkersUnavailable()
        return None if visibility == 'removed' else held

    monkeypatch.setattr(integrations, 'as_sent', check)
    app = MagicMock()
    app.id, app.uid, app.enabled = APP, 'author', True
    app.external_integration.webhook_url = BASE + '/conversation'
    app.triggers_on_conversation_creation.return_value = True
    conversation = SimpleNamespace(
        id='conversation-a', discarded=False, is_locked=False, source=None, client_platform='ios'
    )
    ordinary = MagicMock()
    ordinary.id, ordinary.uid, ordinary.enabled = ORDINARY, 'author', True
    ordinary.external_integration.webhook_url = BASE + '/ordinary'
    ordinary.triggers_on_conversation_creation.return_value = True
    monkeypatch.setattr(integrations, 'get_available_apps', lambda uid, **kwargs: [app, ordinary])
    monkeypatch.setattr(integrations, 'account_deletion_blocks_user_work', lambda uid: False)
    monkeypatch.setattr(integrations, 'is_app_webhook_disabled', lambda app_id: False)
    monkeypatch.setattr(
        integrations, 'conversation_to_dict', lambda value: {'id': value.id, 'structured': {'title': 'Synthetic'}}
    )
    monkeypatch.setattr(
        integrations,
        'safe_request_target',
        lambda url: (url, {'headers': {'Host': 'backup.example.invalid'}, 'extensions': {}}),
    )
    monkeypatch.setattr(integrations, 'get_webhook_circuit_breaker', lambda url: MagicMock())
    monkeypatch.setattr(integrations, 'record_app_webhook_success', lambda *args: None)
    monkeypatch.setattr(integrations, 'record_app_usage', lambda *args, **kwargs: None)
    client = SimpleNamespace(post=AsyncMock(return_value=SimpleNamespace(status_code=202, json=lambda: {})))
    monkeypatch.setattr(integrations, 'send_bounded', mock_post)
    monkeypatch.setattr(integrations, 'get_pinned_delivery_client', lambda: client)
    delivery = integrations.trigger_external_integrations(
        'user-a', conversation, idempotency_key='durable-key', require_delivery=True
    )
    if visibility == 'unavailable':
        with pytest.raises(RuntimeError, match='visibility_unavailable'):
            await delivery
        client.post.assert_not_awaited()
        return
    await delivery
    if visibility == 'removed':
        client.post.assert_not_awaited()
        return
    sent_by_path = {urlsplit(call.args[0]).path: call.kwargs for call in client.post.call_args_list}
    assert set(sent_by_path) == {'/conversation', '/ordinary'}
    sent = sent_by_path['/conversation']
    ordinary_sent = sent_by_path['/ordinary']
    assert '_omi_backup_audio_token' not in ordinary_sent['json']
    ordinary_claims = PluginTransport(ORDINARY, BASE).decode(
        ordinary_sent['headers']['X-Omi-Plugin-Authorization'], 'delivery'
    )
    assert ordinary_claims['path'] == '/ordinary' and ordinary_claims['idempotency_key'] == 'durable-key'
    assert sent['headers']['X-Omi-Idempotency-Key'] == 'durable-key'
    claims = config.decode(sent['headers']['X-Omi-Plugin-Authorization'], 'delivery')
    assert claims['sub'] == 'user-a' and claims['path'] == '/conversation'
    assert claims['idempotency_key'] == 'durable-key'
    assert claims['query_sha256'] == query_digest([('uid', 'user-a')])
    audio = config.decode(sent['json']['_omi_backup_audio_token'], 'audio')
    assert audio['sub'] == 'user-a' and audio['conversation_id'] == 'conversation-a'


def test_head_and_get_recheck_current_backup_audio_capability(config, monkeypatch):
    removed = set()
    monkeypatch.setattr(conversation_tombstones, 'is_deleted', lambda uid, cid: cid in removed)
    monkeypatch.setattr(backup_audio, 'enforce_account_deletion_http_access', lambda uid: None)
    monkeypatch.setattr(backup_audio, 'get_available_app_by_id', lambda app, uid: app_record())
    monkeypatch.setattr(backup_audio, 'is_user_app_enabled', lambda uid, app: True)
    monkeypatch.setattr(backup_audio, 'get_conversation', lambda uid, cid: {'id': cid})
    playback = MagicMock(return_value={'audio_files': []})
    monkeypatch.setattr(backup_audio, 'get_audio_signed_urls', playback)
    api = FastAPI()
    api.include_router(apps.router)
    path = f'/v1/apps/{APP}/backup-audio/conversation-a'
    token = config.token('user-a', 'audio', conversation_id='conversation-a')
    headers = {'Authorization': f'Bearer {token}'}

    with TestClient(api) as client:
        assert client.head(path, headers=headers).status_code == 200
        playback.assert_not_called()
        assert client.get(path, headers=headers).json() == {'audio_files': []}
        playback.assert_called_once()
        removed.add('conversation-a')
        assert client.head(path, headers=headers).status_code == 404
        assert client.get(path, headers=headers).status_code == 404
        playback.assert_called_once()
        removed.clear()
        for mark in ({'pre_pairing_quarantined': True}, {'home_hidden_reason': 'pre_account_untrusted_capture'}):
            monkeypatch.setattr(backup_audio, 'get_conversation', lambda uid, cid: {'id': cid, **mark})
            assert client.head(path, headers=headers).status_code == 404
            assert client.get(path, headers=headers).status_code == 404
        playback.assert_called_once()
        _registry(monkeypatch, [ZAPIER_CONNECTION])
        assert client.head(path, headers=headers).status_code == 401
        assert client.get(path, headers=headers).status_code == 401
        playback.assert_called_once()
