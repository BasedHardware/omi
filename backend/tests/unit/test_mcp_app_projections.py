"""Verify marketplace projections and owner behavior with synthetic MCP registrations."""

import copy
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from firebase_admin.auth import CertificateFetchError, InvalidIdTokenError

from database import apps as apps_db
from database import apps_catalog_cache, redis_db
from models.app import App, AppBaseModel, AppCatalogItem, ChatTool, ExternalIntegration
from models.persona_sources import short_persona_prompt
from routers import apps as apps_router
from routers import conversations as conversations_router
from utils import apps as apps_utils
from utils import mcp_client
from utils.retrieval.tools import app_tools

_CREDENTIALS = {
    'client_secret': 'fixture-client-secret',
    'access_token': 'fixture-access-token',
    'refresh_token': 'fixture-refresh-token',
    'code_verifier': 'fixture-verifier',
}
_SERVER = 'https://mcp.example.test/mcp'


@pytest.fixture
def app_doc():
    return {
        'id': 'app-1',
        'uid': 'owner',
        'name': 'Calendar Tools',
        'category': 'utilities-and-tools',
        'author': 'Owner',
        'description': 'Calendar tools',
        'image': '',
        'capabilities': ['chat'],
        'approved': True,
        'private': False,
        'external_integration': {
            'mcp_server_url': _SERVER,
            'mcp_oauth_tokens': dict(_CREDENTIALS),
            **_CREDENTIALS,
        },
        'chat_tools': [{'name': 'calendar', 'description': 'Read events', 'endpoint': _SERVER, 'is_mcp': True}],
    }


def _assert_projected(app):
    assert app['id'] == 'app-1'
    integration = app['external_integration']
    assert integration['mcp_server_url'] == _SERVER
    assert {'mcp_oauth_tokens', *_CREDENTIALS}.isdisjoint(app)
    assert {'mcp_oauth_tokens', *_CREDENTIALS}.isdisjoint(integration)


class _MemoryCache:
    def __init__(self):
        self.entries = {}

    def get_or_fetch(self, key, fetcher, ttl=None):
        if key not in self.entries:
            self.entries[key] = fetcher()
        return self.entries[key]


@pytest.fixture
def marketplace(monkeypatch, app_doc):
    memory = _MemoryCache()
    redis = {}
    monkeypatch.setattr(redis_db, 'get_app_grants', lambda uid, ids: {})
    monkeypatch.setattr(
        redis_db, 'r', SimpleNamespace(get=redis.get, set=lambda key, value, ex: redis.__setitem__(key, value))
    )
    monkeypatch.setattr(apps_utils, 'get_memory_cache', lambda: memory)
    monkeypatch.setattr(apps_db, 'get_memory_cache', lambda: memory)
    monkeypatch.setattr(apps_utils, 'get_app_by_id_db', lambda app_id: copy.deepcopy(app_doc))
    monkeypatch.setattr(apps_db, 'get_public_approved_apps_db', lambda: [copy.deepcopy(app_doc)])
    monkeypatch.setattr(apps_utils, 'current_app_records', lambda ids: [copy.deepcopy(app_doc)] if ids else [])
    monkeypatch.setattr(apps_utils, 'get_popular_apps_db', lambda: [copy.deepcopy(app_doc)])
    monkeypatch.setattr(apps_utils, 'get_private_apps', lambda uid: [])
    monkeypatch.setattr(apps_utils, 'get_public_unapproved_apps', lambda uid: [])
    monkeypatch.setattr(apps_utils, 'is_tester', lambda uid: False)
    monkeypatch.setattr(apps_utils, 'can_tester_access_app', lambda uid, app_id: False)
    monkeypatch.setattr(apps_utils, 'account_deletion_blocks_user_work', lambda uid, **_kw: False)
    for module in (apps_utils, apps_router):
        monkeypatch.setattr(module, 'get_enabled_apps', lambda uid: {'app-1'})
        monkeypatch.setattr(module, 'get_apps_installs_count', lambda ids: {})
        monkeypatch.setattr(module, 'get_apps_reviews', lambda ids: {})
    monkeypatch.setattr(apps_utils, 'get_app_reviews', lambda app_id: {})
    monkeypatch.setattr(apps_router, 'get_is_user_paid_app', lambda app_id, uid: False)
    api = FastAPI()
    api.include_router(apps_router.router)
    api.dependency_overrides[apps_router.auth.get_current_user_uid] = lambda: 'owner'
    return TestClient(api), memory.entries, redis


@pytest.mark.parametrize('model', [App, AppBaseModel, AppCatalogItem])
def test_app_response_models_exclude_credentials(app_doc, model):
    _assert_projected(model.model_validate(app_doc).model_dump())


def test_marketplace_responses_and_cache_entries_exclude_credentials(marketplace, monkeypatch):
    client, memory, redis = marketplace
    monkeypatch.setattr(apps_router.auth, 'verify_token', lambda token, request=None: token)
    # Search can populate the public Redis cache independently of the list.
    for url in ('/v2/apps/search', '/v1/apps', '/v1/approved-apps', '/v1/apps/popular', '/v1/apps/app-1'):
        response = client.get(url, headers={'Authorization': 'Bearer owner'})
        assert response.status_code == 200
        data = response.json()
        if url == '/v2/apps/search':
            data = data['data']
        _assert_projected(data[0] if isinstance(data, list) else data)
    _assert_projected(apps_utils.get_available_app_by_id('app-1', 'owner'))
    assert len(redis) == 2
    for payload in map(apps_catalog_cache.decode_zlib_json, redis.values()):
        _assert_projected(payload[0] if isinstance(payload, list) else payload)
    key = apps_db.PUBLIC_APPROVED_APPS_CACHE_KEY
    _assert_projected(memory[key][0])
    for key in (f'{key}:reviews=0', redis_db.POPULAR_APPS_CACHE_KEY):
        app = memory[key][0]
        _assert_projected(app.model_dump())
        assert not hasattr(app.external_integration, 'mcp_oauth_tokens')


def test_private_owner_slice_excludes_credentials(marketplace, app_doc, monkeypatch):
    client, memory, _ = marketplace
    monkeypatch.setattr(apps_db, 'get_public_approved_apps_db', lambda: [])
    monkeypatch.setattr(apps_utils, 'get_private_apps', lambda uid: [copy.deepcopy(app_doc)])
    app_doc.update(private=True, approved=False)
    response = client.get('/v1/apps')
    assert response.status_code == 200
    _assert_projected(response.json()[0])
    _assert_projected(memory['user_apps_slice:owner:0']['private_data'][0])


def test_marketplace_bypasses_legacy_redis_app_projections(marketplace, app_doc, monkeypatch):
    client, _, redis = marketplace
    redis['apps:app-1'] = json.dumps(app_doc)
    redis_db.set_generic_cache('get_public_approved_apps_data', [app_doc], 600)
    redis_db.set_generic_cache('get_popular_apps_data', [app_doc], 1800)
    legacy_keys = set(redis)
    reads = []

    def read(key):
        reads.append(key)
        return redis.get(key)

    monkeypatch.setattr(redis_db.r, 'get', read)
    monkeypatch.setattr(apps_router.auth, 'verify_token', lambda token, request=None: token)
    for url in ('/v2/apps/search', '/v1/apps', '/v1/approved-apps', '/v1/apps/popular'):
        response = client.get(url, headers={'Authorization': 'Bearer owner'})
        assert response.status_code == 200
        data = response.json()
        _assert_projected((data['data'] if url == '/v2/apps/search' else data)[0])
    _assert_projected(apps_utils.get_available_app_by_id('app-1', 'owner'))

    assert legacy_keys.isdisjoint(reads)
    new_keys = redis.keys() - legacy_keys
    assert len(new_keys) == 2
    for key in new_keys:
        payload = apps_catalog_cache.decode_zlib_json(redis[key])
        _assert_projected(payload[0] if isinstance(payload, list) else payload)


@pytest.mark.parametrize('previously_approved', [False, True])
def test_owner_visibility_change_submits_mcp_app_for_review(marketplace, app_doc, monkeypatch, previously_approved):
    client, _, _ = marketplace
    app_doc.update(private=True, approved=previously_approved)
    monkeypatch.setattr(apps_router, 'update_app_in_db', app_doc.update)
    monkeypatch.setattr(apps_router, 'delete_app_cache_by_id', lambda app_id: None)
    monkeypatch.setattr(apps_router, 'invalidate_approved_apps_cache', lambda: None)
    monkeypatch.setattr(
        apps_db, 'get_public_approved_apps_db', lambda: [copy.deepcopy(app_doc)] if app_doc['approved'] else []
    )
    response = client.patch('/v1/apps/app-1/change-visibility', params={'private': 'false'})
    assert response.status_code == 200
    assert app_doc['private'] is False
    assert app_doc['approved'] is False
    assert app_doc['status'] == 'under-review'
    assert client.get('/v1/approved-apps').json() == []


def test_owner_app_edit_preserves_the_mcp_connection(marketplace, app_doc, monkeypatch):
    client, _, _ = marketplace
    app_doc.update(private=True, approved=True)
    monkeypatch.setattr(apps_router, 'update_app_in_db', app_doc.update)
    monkeypatch.setattr(apps_router, 'upsert_app_payment_link', lambda *args, **kwargs: None)
    monkeypatch.setattr(apps_router, 'delete_app_cache_by_id', lambda app_id: None)

    response = client.patch(
        '/v1/apps/app-1',
        data={'app_data': json.dumps({'private': False, 'external_integration': {'mcp_server_url': _SERVER}})},
    )
    assert response.status_code == 200
    assert app_doc['approved'] is False
    assert app_doc['status'] == 'under-review'
    assert app_doc['external_integration']['mcp_oauth_tokens'] == _CREDENTIALS


@pytest.mark.parametrize(
    ('sent', 'saved'),
    [
        ({'triggers_on': 'memory_creation', 'webhook_url': ''}, 'https://hooks.example.test/in'),
        ({'triggers_on': 'memory_creation', 'webhook_url': 'https://new.example.test'}, 'https://new.example.test'),
        ({'webhook_url': ''}, ''),  # Without a trigger nothing is delivered, so the author may clear it.
    ],
)
def test_an_edit_from_a_list_without_the_address_keeps_it(marketplace, app_doc, monkeypatch, sent, saved):
    client, _, _ = marketplace
    stored = {'triggers_on': 'memory_creation', 'webhook_url': 'https://hooks.example.test/in'}
    app_doc['external_integration'] = stored
    monkeypatch.setattr(apps_router, 'update_app_in_db', app_doc.update)
    monkeypatch.setattr(apps_router, 'upsert_app_payment_link', lambda *args, **kwargs: None)
    monkeypatch.setattr(apps_router, 'invalidate_approved_apps_cache', lambda: None)
    monkeypatch.setattr(apps_router, 'delete_app_cache_by_id', lambda app_id: None)
    response = client.patch('/v1/apps/app-1', data={'app_data': json.dumps({'external_integration': sent})})
    assert response.status_code == 200
    assert app_doc['external_integration']['webhook_url'] == saved


def test_an_edit_from_a_copy_without_addresses_keeps_them_all(marketplace, app_doc, monkeypatch):
    client, _, _ = marketplace
    tool = {'name': 'events', 'description': 'Read events', 'endpoint': 'https://app.example.test/events'}
    app_doc['external_integration'] = {
        'triggers_on': 'memory_creation',
        'webhook_url': _WEBHOOK,
        'chat_tools_manifest_url': _MANIFEST,
    }
    app_doc.update(status='approved', chat_tools=[tool])
    fetched = Mock(return_value=None)
    monkeypatch.setattr(apps_router, 'fetch_app_chat_tools_from_manifest', fetched)
    monkeypatch.setattr(apps_router, 'update_app_in_db', app_doc.update)
    monkeypatch.setattr(apps_router, 'upsert_app_payment_link', lambda *args, **kwargs: None)
    monkeypatch.setattr(apps_router, 'invalidate_approved_apps_cache', lambda: None)
    monkeypatch.setattr(apps_router, 'delete_app_cache_by_id', lambda app_id: None)
    copied = apps_utils.app_list_item(App(**app_doc), None)
    assert _WEBHOOK not in str(copied) and 'app.example.test' not in str(copied)

    moved = 'https://moved.example.test/tools.json'
    for manifest in (copied['external_integration']['chat_tools_manifest_url'], moved):
        edit = {'external_integration': {**copied['external_integration'], 'chat_tools_manifest_url': manifest}}
        assert client.patch('/v1/apps/app-1', data={'app_data': json.dumps(edit)}).status_code == 200
        assert app_doc['external_integration']['webhook_url'] == _WEBHOOK
        assert app_doc['external_integration']['chat_tools_manifest_url'] == (manifest or _MANIFEST)
        fetched.assert_called_with(manifest or _MANIFEST)
        assert app_doc['approved'] and app_doc['chat_tools'] == [tool]


@pytest.mark.parametrize(
    'has_server, sends_one, kept',
    [
        (False, False, True),
        (False, True, False),  # Its author gives it a server, so this is not a copy.
        (True, True, False),
        (True, False, False),
    ],
)
def test_an_app_with_only_tools_keeps_the_address_of_its_manifest(
    marketplace, app_doc, monkeypatch, has_server, sends_one, kept
):
    client, _, _ = marketplace
    tool = {'name': 'events', 'description': 'Read events', 'endpoint': 'https://app.example.test/events'}
    stored = {
        'webhook_url': _WEBHOOK if has_server else '',
        'chat_tools_manifest_url': _MANIFEST,
        'actions': [{'action': 'read_tasks'}],
    }
    app_doc.update(status='approved', chat_tools=[tool], external_integration=stored)
    monkeypatch.setattr(apps_router, 'fetch_app_chat_tools_from_manifest', Mock(return_value=None))
    monkeypatch.setattr(apps_router, 'update_app_in_db', app_doc.update)
    monkeypatch.setattr(apps_router, 'upsert_app_payment_link', lambda *args, **kwargs: None)
    monkeypatch.setattr(apps_router, 'invalidate_approved_apps_cache', lambda: None)
    monkeypatch.setattr(apps_router, 'delete_app_cache_by_id', lambda app_id: None)
    copied = apps_utils.app_list_item(App(**app_doc), None)['external_integration']
    assert not copied['chat_tools_manifest_url']

    # The phone sends an address that it does not have as an empty text.
    edit = {
        'external_integration': {**copied, 'webhook_url': _WEBHOOK if sends_one else '', 'chat_tools_manifest_url': ''}
    }
    assert client.patch('/v1/apps/app-1', data={'app_data': json.dumps(edit)}).status_code == 200
    assert app_doc['external_integration']['chat_tools_manifest_url'] == (_MANIFEST if kept else '')
    assert app_doc['chat_tools'] == [tool]


def test_owner_price_change_updates_payment_fields_and_preserves_integration(marketplace, app_doc, monkeypatch):
    client, _, _ = marketplace
    app_doc.update(price=5, payment_product_id='prod_calendar', payment_price_id='price_old')
    original_integration = copy.deepcopy(app_doc['external_integration'])
    payment_fields = {
        'payment_product_id': 'prod_calendar',
        'payment_price_id': 'price_new',
        'payment_link_id': 'link_new',
        'payment_link': 'https://checkout.example.test/calendar',
    }
    stripe = Mock()
    stripe.create_app_monthly_recurring_price.return_value = SimpleNamespace(id=payment_fields['payment_price_id'])
    stripe.create_app_payment_link.return_value = SimpleNamespace(
        id=payment_fields['payment_link_id'], url=payment_fields['payment_link']
    )
    monkeypatch.setattr(apps_utils, 'stripe', stripe)
    monkeypatch.setattr(apps_utils, 'get_stripe_connect_account_id', lambda uid: 'acct_calendar')
    write_payment = Mock(side_effect=app_doc.update)
    monkeypatch.setattr(apps_utils, 'update_app_in_db', write_payment)
    monkeypatch.setattr(apps_router, 'update_app_in_db', app_doc.update)
    monkeypatch.setattr(apps_router, 'invalidate_approved_apps_cache', lambda: None)
    monkeypatch.setattr(apps_router, 'delete_app_cache_by_id', lambda app_id: None)

    response = client.patch(
        '/v1/apps/app-1',
        data={'app_data': json.dumps({'is_paid': True, 'price': 8, 'payment_plan': 'monthly_recurring'})},
    )

    assert response.status_code == 200
    assert app_doc['price'] == 8
    assert app_doc['external_integration'] == original_integration
    assert {field: app_doc[field] for field in payment_fields} == payment_fields
    write_payment.assert_called_once_with({'id': 'app-1', **payment_fields})
    stripe.create_app_monthly_recurring_price.assert_called_once_with('prod_calendar', 800)


@pytest.mark.parametrize('tool_edit', ['omitted', 'unchanged', 'changed'])
def test_owner_tool_definition_changes_require_review(marketplace, app_doc, monkeypatch, tool_edit):
    client, _, _ = marketplace
    app_doc.update(status='approved', is_popular=True)
    schema = {'type': 'object', 'properties': {'days': {'type': 'integer'}}}
    stored_tool = app_doc['chat_tools'][0]
    stored_tool['parameters'] = json.dumps(schema)
    updates = {'description': 'Tools for reading calendars'}
    if tool_edit != 'omitted':
        tool = {**stored_tool, 'parameters': schema, 'method': 'POST'}
        if tool_edit == 'changed':
            tool['description'] = 'Read upcoming events'
        updates['chat_tools'] = [tool]
    monkeypatch.setattr(apps_router, 'update_app_in_db', app_doc.update)
    monkeypatch.setattr(apps_router, 'invalidate_approved_apps_cache', lambda: None)
    invalidate_popular = Mock()
    monkeypatch.setattr(apps_router, 'invalidate_popular_apps_cache', invalidate_popular)
    monkeypatch.setattr(apps_router, 'delete_app_cache_by_id', lambda app_id: None)

    response = client.patch('/v1/apps/app-1', data={'app_data': json.dumps(updates)})

    assert response.status_code == 200
    assert app_doc['private'] is False
    assert app_doc['description'] == updates['description']
    if tool_edit == 'changed':
        assert app_doc['chat_tools'][0]['description'] == 'Read upcoming events'
        assert app_doc['approved'] is False
        assert app_doc['status'] == 'under-review'
        invalidate_popular.assert_called_once_with()
    else:
        assert app_doc['approved'] is True
        assert app_doc['status'] == 'approved'
        invalidate_popular.assert_not_called()


@pytest.mark.parametrize('requires_oauth', [False, True])
@pytest.mark.parametrize(
    'user,author',
    [
        ({'display_name': 'Owner', 'email': None}, 'Owner'),
        ({'display_name': None, 'email': 'ada@example.test'}, 'ada'),
        ({'display_name': None, 'email': None}, 'Anonymous'),
        (None, 'Anonymous'),
    ],
)
def test_mcp_creation_leaves_marketplace_approval_pending(marketplace, monkeypatch, requires_oauth, user, author):
    client, _, _ = marketplace
    saved = []
    monkeypatch.setenv('BASE_API_URL', 'https://backend.example.test')
    monkeypatch.setattr(apps_router, 'fetch_brandfetch_logo', AsyncMock(return_value=None))
    monkeypatch.setattr(apps_router, 'get_user_from_uid', lambda uid: user)
    metadata = {
        'authorization_endpoint': 'https://mcp.example.test/authorize',
        'registration_endpoint': 'https://mcp.example.test/register',
        'token_endpoint': 'https://mcp.example.test/token',
    }
    monkeypatch.setattr(
        apps_router, 'discover_oauth_metadata', AsyncMock(return_value=metadata if requires_oauth else None)
    )
    monkeypatch.setattr(apps_router, 'register_oauth_client', AsyncMock(return_value={'client_id': 'fixture-client'}))
    monkeypatch.setattr(apps_router, 'create_mcp_oauth_state', lambda app_id, uid: 'fixture-state')
    monkeypatch.setattr(
        apps_router,
        'discover_mcp_tools',
        AsyncMock(return_value=[ChatTool(name='calendar', description='Read events', endpoint=_SERVER, is_mcp=True)]),
    )
    monkeypatch.setattr(apps_router, 'add_app_to_db', saved.append)

    response = client.post('/v1/apps/mcp', json={'name': 'Calendar Tools', 'mcp_server_url': _SERVER})

    assert response.status_code == 200
    assert response.json()['requires_oauth'] is requires_oauth
    [registered] = saved
    assert registered['private'] is True
    assert registered['approved'] is False
    assert registered['status'] == ('pending_mcp_auth' if requires_oauth else 'approved')
    assert registered['author'] == author
    assert App(**registered).id == response.json()['app_id']  # an app that fails to load answers 404


@pytest.mark.asyncio
async def test_owner_mcp_tool_uses_credentials_from_storage(app_doc, monkeypatch):
    app_doc.update(private=True, approved=False)
    monkeypatch.setattr(apps_utils, 'account_deletion_blocks_user_work', lambda uid, *, fresh: False)
    monkeypatch.setattr(apps_utils, 'is_tester', lambda uid: False)
    monkeypatch.setattr(apps_utils, 'can_tester_access_app', lambda uid, app_id: False)
    monkeypatch.setattr(app_tools, 'get_enabled_apps', lambda uid: {'app-1'})
    monkeypatch.setattr(app_tools, 'get_app_by_id_db', lambda app_id: copy.deepcopy(app_doc))
    monkeypatch.setattr(app_tools, 'is_app_webhook_disabled', lambda app_id: False)
    monkeypatch.setattr(app_tools, 'record_app_webhook_success', lambda *args: None)
    monkeypatch.setattr(
        app_tools,
        'get_webhook_circuit_breaker',
        lambda url: SimpleNamespace(allow_request=lambda: True, record_success=lambda: None),
    )
    call = AsyncMock(return_value='Calendar result')
    monkeypatch.setattr(app_tools, 'call_mcp_tool', call)

    [tool] = app_tools.load_app_tools('owner')
    assert 'Calendar result' in await tool.ainvoke({})
    assert app_tools.load_app_tools('other-user') == []
    call.assert_awaited_once()
    assert call.await_args is not None
    assert call.await_args.args == (
        _SERVER,
        'calendar',
        {},
        _CREDENTIALS['access_token'],
        _CREDENTIALS,
        'streamable_http',
    )
    assert callable(call.await_args.kwargs['on_token_refresh'])
    assert callable(call.await_args.kwargs['reload_tokens'])


@pytest.mark.asyncio
@pytest.mark.parametrize('owner_credentials', [True, False])
async def test_non_owner_never_gets_tools_that_need_the_owner_credentials(app_doc, monkeypatch, owner_credentials):
    monkeypatch.setattr(apps_utils, 'account_deletion_blocks_user_work', lambda uid, *, fresh: False)
    if not owner_credentials:
        app_doc['external_integration'] = {'mcp_server_url': _SERVER}
    monkeypatch.setattr(app_tools, 'get_enabled_apps', lambda uid: {'app-1'})
    monkeypatch.setattr(app_tools, 'get_app_by_id_db', lambda app_id: copy.deepcopy(app_doc))
    monkeypatch.setattr(app_tools, 'is_app_webhook_disabled', lambda app_id: False)

    loaded = app_tools.load_app_tools('other-user')

    assert len(loaded) == (0 if owner_credentials else 1)


@pytest.mark.asyncio
@pytest.mark.parametrize('transport', ['http', 'sse'])
@pytest.mark.parametrize('failure', ['HTTP 500', 'RuntimeError'])
async def test_a_failing_server_is_not_named_to_whoever_uses_the_app(monkeypatch, transport, failure):
    answer = httpx.Response(500, request=httpx.Request('POST', _SERVER))
    error = RuntimeError(f'{_SERVER} did not answer')
    if failure == 'HTTP 500':
        with pytest.raises(httpx.HTTPStatusError, match='mcp.example.test') as raised:
            answer.raise_for_status()
        error = raised.value
    refuse = AsyncMock(side_effect=error)
    monkeypatch.setattr(mcp_client, '_initialize_session', refuse)
    monkeypatch.setattr(mcp_client, '_call_tool_via_sse', refuse)
    result = await mcp_client.call_mcp_tool(_SERVER, 'calendar', {}, transport=transport, uid='owner')
    assert result.startswith('Error') and result.endswith(failure) and 'example' not in result


@pytest.mark.parametrize('changed', [False, True])
def test_mcp_refresh_sends_a_changed_public_tool_list_back_to_review(marketplace, app_doc, monkeypatch, changed):
    client, _, _ = marketplace
    app_doc.update(status='approved')
    description = 'Read upcoming events' if changed else 'Read events'
    monkeypatch.setattr(
        apps_router,
        'discover_mcp_tools',
        AsyncMock(return_value=[ChatTool(name='calendar', description=description, endpoint=_SERVER, is_mcp=True)]),
    )
    monkeypatch.setattr(apps_router, 'get_app_by_id_db', lambda app_id: copy.deepcopy(app_doc))
    monkeypatch.setattr(apps_router, 'update_app_in_db', app_doc.update)
    monkeypatch.setattr(apps_router, 'delete_app_cache_by_id', lambda app_id: None)
    invalidate_approved, invalidate_popular = Mock(), Mock()
    monkeypatch.setattr(apps_router, 'invalidate_approved_apps_cache', invalidate_approved)
    monkeypatch.setattr(apps_router, 'invalidate_popular_apps_cache', invalidate_popular)

    response = client.post('/v1/apps/app-1/mcp/refresh')

    assert response.status_code == 200
    assert app_doc['approved'] is not changed
    assert app_doc['status'] == ('under-review' if changed else 'approved')
    assert invalidate_approved.called is changed
    assert invalidate_popular.called is changed


@pytest.mark.parametrize('private', [None, False, True])
@pytest.mark.parametrize('changed', [False, True])
def test_oauth_reconnect_stages_only_changed_tools(app_doc, private, changed):
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

    app_doc.update(private=private, status='approved')
    path = ('plugins_data', 'app-1')
    database = StrictFirestore({path: app_doc})
    discovered = copy.deepcopy(app_doc['chat_tools'])
    if changed:
        discovered[0]['description'] = 'Read upcoming events'
    assert apps_db.complete_mcp_oauth_authorization(
        'app-1', 'owner', _CREDENTIALS, _SERVER, discovered, firestore_client=database
    )
    assert database.rows[path]['approved'] and database.rows[path]['chat_tools'] == app_doc['chat_tools']
    draft = database.rows.get(('marketplace_drafts', 'app-1'))
    if changed:
        assert draft['fields']['chat_tools'] == discovered
        assert draft['status'] == ('private' if private else 'under-review')
    else:
        assert draft is None


@pytest.mark.parametrize('route', ['patch', 'refresh'])
@pytest.mark.parametrize('private, changed', [(False, True), (False, False), (True, True)])
def test_manifest_tool_review_after_endpoint_resolution(marketplace, app_doc, monkeypatch, route, private, changed):
    client, _, _ = marketplace
    integration = {
        'app_home_url': 'https://calendar.example.test/',
        'chat_tools_manifest_url': 'https://calendar.example.test/manifest.json',
    }
    tool = {'name': 'calendar', 'description': 'Read events', 'endpoint': '/events'}
    app_doc.update(
        private=private,
        status='approved',
        is_popular=True,
        external_integration=integration,
        chat_tools=[{**tool, 'endpoint': 'https://calendar.example.test/events', 'method': 'POST'}],
    )
    if changed:
        tool['description'] = 'Read upcoming events'
    manifest = {'tools': [tool], 'chat_messages': {'enabled': True, 'target': 'main'}}
    monkeypatch.setattr(apps_router, 'fetch_app_chat_tools_from_manifest', Mock(return_value=manifest))
    write, approved, popular, detail = Mock(), Mock(), Mock(), Mock()
    monkeypatch.setattr(apps_router, 'update_app_in_db', write)
    monkeypatch.setattr(apps_router, 'upsert_app_payment_link', Mock())
    monkeypatch.setattr(apps_router, 'invalidate_approved_apps_cache', approved)
    monkeypatch.setattr(apps_router, 'invalidate_popular_apps_cache', popular)
    monkeypatch.setattr(apps_router, 'delete_app_cache_by_id', detail)

    if route == 'patch':
        response = client.patch('/v1/apps/app-1', data={'app_data': json.dumps({'external_integration': integration})})
    else:
        response = client.post('/v1/apps/app-1/refresh-manifest')

    assert response.status_code == 200
    write.assert_called_once()
    updates = write.call_args.args[0]
    assert updates['chat_tools'][0]['endpoint'] == 'https://calendar.example.test/events'
    if route == 'patch':
        assert updates['external_integration']['chat_messages_target'] == 'main'
    else:
        assert response.json()['tools_count'] == 1
        assert 'external_integration' not in updates
        assert updates['external_integration.chat_messages_target'] == 'main'
    if changed and not private:
        assert updates['approved'] is False
        assert updates['status'] == 'under-review'
        popular.assert_called_once_with()
    else:
        assert 'approved' not in updates and 'status' not in updates
        popular.assert_not_called()
    assert approved.call_count == (0 if private else 1)
    detail.assert_called_once_with('app-1')


@pytest.mark.parametrize('action', ['approve', 'reject'])
def test_moderation_refreshes_catalog_caches(marketplace, app_doc, monkeypatch, action):
    client, _, _ = marketplace
    change, approved, popular, detail = Mock(return_value=app_doc), Mock(), Mock(), Mock()
    monkeypatch.setattr(apps_router, 'has_valid_admin_key', lambda key: True)
    monkeypatch.setattr(apps_router, 'change_app_approval_status', change)
    monkeypatch.setattr(apps_router, 'invalidate_approved_apps_cache', approved)
    monkeypatch.setattr(apps_router, 'invalidate_popular_apps_cache', popular)
    monkeypatch.setattr(apps_router, 'delete_app_cache_by_id', detail)
    monkeypatch.setattr(apps_router, 'get_available_app_by_id', lambda *a: app_doc)
    monkeypatch.setattr(apps_router, 'send_notification', Mock())

    response = client.post(f'/v1/apps/app-1/{action}', params={'uid': 'owner'}, headers={'secret-key': 'test'})

    assert response.status_code == 200
    change.assert_called_once_with('app-1', action == 'approve')
    approved.assert_called_once_with()
    popular.assert_called_once_with()
    detail.assert_called_once_with('app-1')


# Typed by the owner, so the desktop client can apply them for everyone who opens the app.
_SHARED_PROMPTS = {'persona_prompt': 'persona prompt', 'chat_prompt': 'chat prompt'}
_NOT_FOR_VIEWERS = {
    'email': 'owner@example.test',
    'memory_prompt': 'memory prompt',
    'money_made': 98765.25,
    'usage_count': 424242,
    'payment_product_id': 'prod_fixture',
    'payment_price_id': 'price_fixture',
    'payment_link_id': 'plink_fixture',
}
_BUYING = {'is_paid': True, 'price': 5.0, 'payment_plan': 'monthly_recurring', 'payment_link': 'https://buy.test/x'}
_REVIEWS = [
    {'uid': 'reviewer-1', 'rated_at': '2026-12-01T00:00:00Z', 'score': 5, 'review': 'Great', 'username': 'Alice'},
    {'uid': 'reviewer-2', 'rated_at': '2026-12-02T00:00:00Z', 'score': 4, 'review': 'Nice', 'username': 'Carol'},
    {'uid': 'other', 'rated_at': '2026-12-03T00:00:00Z', 'score': 4, 'review': 'Mine', 'username': 'Bob'},
]
_DETAIL, _SUGGESTED = '/v1/apps/app-1', '/v1/conversations/c1/suggested-apps'
_LISTS = [
    '/v1/apps',
    '/v1/apps?include_reviews=true',
    '/v2/apps',
    '/v2/apps?capability=chat',
    '/v2/apps?category=utilities-and-tools',
    '/v2/apps/capability/chat/grouped',
    '/v2/apps/search',
    '/v1/approved-apps',
    '/v1/apps/popular',
]


@pytest.fixture
def app_routes(marketplace, app_doc, monkeypatch):
    """Read a route that shows apps as one signed-in person. The stored record holds every field."""
    client, _, _ = marketplace
    state = SimpleNamespace(viewer='other', paid=set(), client=client)
    reviews = {review['uid']: review for review in _REVIEWS}
    app_doc.update(
        _NOT_FOR_VIEWERS,
        **_SHARED_PROMPTS,
        **_BUYING,
        capabilities=['chat', 'memories'],
        is_popular=True,
        thumbnails=['thumb-1'],
        username='calendar',
        twitter={'username': 'calendar'},
    )
    monkeypatch.setattr(apps_router, 'get_app_by_id_db', lambda app_id: copy.deepcopy(app_doc))
    monkeypatch.setattr(apps_router, '_resolve_optional_viewer_uid', lambda request: state.viewer)
    for module in (apps_utils, apps_router):
        monkeypatch.setattr(module, 'get_app_reviews', lambda app_id: reviews)
        monkeypatch.setattr(module, 'get_apps_reviews', lambda ids: {'app-1': reviews})
        monkeypatch.setattr(module, 'get_is_user_paid_app', lambda app_id, uid: uid in state.paid)
    monkeypatch.setattr(conversations_router, '_get_valid_conversation_by_id', lambda uid, cid: {'id': cid})
    monkeypatch.setattr(
        conversations_router,
        'deserialize_conversation',
        lambda data: SimpleNamespace(suggested_summarization_apps=['app-1']),
    )
    client.app.include_router(conversations_router.router)
    for module in (apps_router, conversations_router):
        client.app.dependency_overrides[module.auth.get_current_user_uid] = lambda: state.viewer

    def read(url, viewer='other', **headers):
        state.viewer = viewer
        response = client.get(url, headers=headers)
        assert response.status_code == 200, response.text
        return response

    state.read = read
    return state


def _one_app(response):
    body = response.json()
    [app] = body['suggested_apps'] if 'suggested_apps' in body else [body]
    return app


@pytest.mark.parametrize('url', [_DETAIL, _SUGGESTED, _DETAIL + '/reviews', *_LISTS])
def test_other_people_never_get_the_owners_fields_from_any_app_route(app_routes, url):
    for _ in range(2):  # The second read comes from the shared caches.
        text = app_routes.read(url).text
        assert ('Great' if url.endswith('/reviews') else 'Calendar Tools') in text
        for value in _NOT_FOR_VIEWERS.values():
            assert json.dumps(value) not in text
        assert 'reviewer-1' not in text and 'reviewer-2' not in text


@pytest.mark.parametrize('url', [_DETAIL, _SUGGESTED])
def test_a_whole_app_leaves_out_what_only_its_owner_may_read(app_routes, url):
    others, owners = _one_app(app_routes.read(url)), _one_app(app_routes.read(url, 'owner'))

    assert [field for field in _NOT_FOR_VIEWERS if others[field] is not None] == []
    # The owner's edit forms read the summary prompt. No client reads the other fields, even for the owner.
    assert {field: owners[field] for field in _NOT_FOR_VIEWERS if owners[field] is not None} == {
        'memory_prompt': 'memory prompt'
    }
    assert [review['uid'] for review in owners['reviews']] == ['reviewer-1', 'reviewer-2', 'other']
    first, second, own = others['reviews']
    assert first['uid'].startswith('anon_') and second['uid'].startswith('anon_') and first['uid'] != second['uid']
    assert own['uid'] == others['user_review']['uid'] == 'other'
    # The same app opens for both: nothing else differs.
    differing = {field for field in owners if owners[field] != others[field]}
    assert differing == {
        *('memory_prompt', 'reviews', 'user_review', 'payment_link'),
        *('external_integration', 'chat_tools'),  # The addresses of its server.
    }


# What released clients read: phone schema/app.dart, web/app types/apps.ts, APIClient+Apps.swift, AppDetailSheet.tsx.
_READ_BY_CLIENTS = {
    'id': 'app-1',
    'uid': 'owner',
    'name': 'Calendar Tools',
    'author': 'Owner',
    'description': 'Calendar tools',
    'image': '',
    'category': 'utilities-and-tools',
    'status': 'approved',
    'approved': True,
    'private': False,
    'enabled': True,
    'installs': 0,
    'rating_count': 3,
    'username': 'calendar',
    'twitter': {'username': 'calendar'},
    'thumbnails': ['thumb-1'],
    'is_popular': True,
    'disabled': False,
    **_SHARED_PROMPTS,
}


@pytest.mark.parametrize('url', [_DETAIL, _SUGGESTED])
def test_an_app_still_opens_for_other_people(app_routes, url):
    app = _one_app(app_routes.read(url))
    assert {field: app[field] for field in _READ_BY_CLIENTS} == _READ_BY_CLIENTS
    assert set(app['capabilities']) == {'chat', 'memories'}
    assert app['rating_avg'] == pytest.approx(13 / 3)
    assert [tool['name'] for tool in app['chat_tools']] == ['calendar']
    assert app['thumbnail_urls'][0].endswith('thumb-1.jpg')
    assert [review['review'] for review in app['reviews']] == ['Great', 'Nice', 'Mine']


@pytest.mark.parametrize('url', [_DETAIL, _SUGGESTED])
def test_an_app_is_still_bought_the_same_way(app_routes, monkeypatch, url):
    app = _one_app(app_routes.read(url))
    assert {field: app[field] for field in ('is_paid', 'price', 'payment_plan')} == {
        'is_paid': True,
        'price': 5.0,
        'payment_plan': 'monthly_recurring',
    }
    assert app['is_user_paid'] is False
    assert app['payment_link'] == 'https://buy.test/x?client_reference_id=uid_other'

    app_routes.paid.add('other')
    assert _one_app(app_routes.read(url))['is_user_paid'] is True

    # A Google Play build gets the price without the link.
    for module in (apps_router, conversations_router):
        monkeypatch.setattr(
            module.play_billing_config,
            'hide_payment_links',
            lambda headers, uid: headers.get('X-App-Platform') == 'android',
        )
    played = _one_app(app_routes.read(url, **{'X-App-Platform': 'android'}))
    assert played['payment_link'] is None and played['price'] == 5.0


@pytest.mark.parametrize('flags', [{'private': True}, {'approved': False}], ids=['private', 'unapproved'])
def test_an_app_that_is_not_published_is_shown_to_its_owner_alone(app_routes, app_doc, monkeypatch, flags):
    app_doc.update(flags)
    app_doc.pop('external_integration')
    monkeypatch.setattr(apps_utils, 'is_tester', lambda uid: True)
    monkeypatch.setattr(apps_utils, 'can_tester_access_app', lambda uid, app_id: True)

    assert _one_app(app_routes.read(_SUGGESTED, 'owner'))['id'] == 'app-1'
    assert _one_app(app_routes.read(_DETAIL, 'owner'))['id'] == 'app-1'
    assert app_routes.read(_SUGGESTED).json()['suggested_apps'] == []
    assert app_routes.client.get(_DETAIL).status_code == 404


_FACTS = 'Ada works at a harbour. '
_WRITTEN_BY_OMI = f'You are Ada. {_FACTS}Personal Facts and Context: sails on Sundays'


@pytest.mark.parametrize('url', [_DETAIL, _SUGGESTED])
@pytest.mark.parametrize(
    'stored',
    [
        {'persona_prompt': _WRITTEN_BY_OMI},
        {'persona_prompt': _FACTS, 'connected_accounts': ['omi']},
        {'persona_prompt': _FACTS, 'persona_rebuild': ['persona_prompt']},
    ],
    ids=['generated', 'connected', 'awaiting-rebuild'],
)
def test_other_people_get_a_short_prompt_for_a_persona_omi_wrote(app_routes, app_doc, url, stored):
    app_doc.update(stored, name='Ada', capabilities=['persona', 'memories'])

    others, owners = _one_app(app_routes.read(url)), _one_app(app_routes.read(url, 'owner'))

    assert others['persona_prompt'] == short_persona_prompt('Ada')
    assert _FACTS.strip() not in json.dumps(others)
    assert owners['persona_prompt'] == stored['persona_prompt']
    assert others['chat_prompt'] == owners['chat_prompt'] == 'chat prompt'


@pytest.mark.parametrize('url', [_DETAIL, _SUGGESTED])
def test_a_generated_chat_prompt_is_left_out_for_other_people(app_routes, app_doc, url):
    app_doc.update(chat_prompt=_WRITTEN_BY_OMI)

    others, owners = _one_app(app_routes.read(url)), _one_app(app_routes.read(url, 'owner'))

    assert others['chat_prompt'] is None and owners['chat_prompt'] == _WRITTEN_BY_OMI
    assert others['persona_prompt'] == owners['persona_prompt'] == 'persona prompt'


def test_an_app_without_a_persona_prompt_gains_none(app_routes, app_doc):
    app_doc.update(persona_prompt=None, connected_accounts=['omi'])
    assert _one_app(app_routes.read(_DETAIL))['persona_prompt'] is None


def test_the_stored_record_keeps_every_field(app_doc):
    app_doc.update(_NOT_FOR_VIEWERS, reviews=copy.deepcopy(_REVIEWS))
    app_doc.update(persona_prompt=_WRITTEN_BY_OMI, chat_prompt=_WRITTEN_BY_OMI)
    before = copy.deepcopy(app_doc)
    shown = apps_utils.app_for_viewer(app_doc, 'other')
    assert shown is not None and shown.memory_prompt is None and shown.reviews[0].uid != 'reviewer-1'
    assert shown.persona_prompt == short_persona_prompt('Calendar Tools') and shown.chat_prompt is None
    assert app_doc == before


def test_a_malformed_record_is_no_app(app_doc):
    assert apps_utils.app_for_viewer(None, 'owner') is None
    assert apps_utils.app_for_viewer({'id': 'app-1', 'uid': 'owner'}, 'owner') is None


@pytest.mark.parametrize(
    'flags',
    [{}, {'private': True}, {'disabled': True}],
    ids=['listed', 'private', 'disabled'],
)
def test_popular_apps_skip_private_and_disabled_apps(app_doc, monkeypatch, flags):
    app_doc.update(is_popular=True, **flags)
    hidden = {**app_doc, 'id': 'app-2', 'private': True}
    query = SimpleNamespace(
        stream=lambda: [SimpleNamespace(to_dict=lambda d=d: copy.deepcopy(d)) for d in (app_doc, hidden)]
    )
    collection = SimpleNamespace(where=lambda filter: query)
    monkeypatch.setattr(apps_db, 'db', SimpleNamespace(collection=lambda name: collection))

    ids = [app['id'] for app in apps_db.get_popular_apps_db()]

    assert ids == ([] if flags else ['app-1'])


@pytest.mark.parametrize('flags', [{'private': True}, {'disabled': True}], ids=['private', 'disabled'])
def test_popular_endpoint_rechecks_cached_entries(marketplace, app_doc, monkeypatch, flags):
    client, _, _ = marketplace
    cached = {**app_doc, 'is_popular': True, **flags}
    monkeypatch.setattr(apps_utils, 'get_generic_cache', lambda key: [copy.deepcopy(cached)])

    response = client.get('/v1/apps/popular')

    assert response.status_code == 200
    assert response.json() == []


def test_making_a_popular_app_private_removes_it_from_the_popular_list(marketplace, app_doc, monkeypatch):
    client, _, _ = marketplace
    app_doc.update(is_popular=True)
    write, visibility, popular = Mock(side_effect=app_doc.update), Mock(), Mock()
    monkeypatch.setattr(apps_router, 'update_app_in_db', write)
    monkeypatch.setattr(apps_router, 'update_app_visibility_in_db', visibility)
    monkeypatch.setattr(apps_router, 'invalidate_popular_apps_cache', popular)
    monkeypatch.setattr(apps_router, 'invalidate_approved_apps_cache', lambda: None)
    monkeypatch.setattr(apps_router, 'delete_app_cache_by_id', lambda app_id: None)
    monkeypatch.setattr(apps_router, 'get_available_app_by_id', lambda *a: copy.deepcopy(app_doc))

    assert client.patch('/v1/apps/app-1/change-visibility', params={'private': 'true'}).status_code == 200

    write.assert_called_once_with({'id': 'app-1', 'private': True, 'is_popular': False})
    visibility.assert_not_called()
    popular.assert_called_once_with()
    assert app_doc['is_popular'] is False


def test_owner_edit_to_private_removes_a_popular_app_from_the_popular_list(marketplace, app_doc, monkeypatch):
    client, _, _ = marketplace
    app_doc.update(is_popular=True)
    write, popular = Mock(), Mock()
    monkeypatch.setattr(apps_router, 'update_app_in_db', write)
    monkeypatch.setattr(apps_router, 'invalidate_popular_apps_cache', popular)
    monkeypatch.setattr(apps_router, 'invalidate_approved_apps_cache', lambda: None)
    monkeypatch.setattr(apps_router, 'upsert_app_payment_link', lambda *args, **kwargs: None)
    monkeypatch.setattr(apps_router, 'delete_app_cache_by_id', lambda app_id: None)
    monkeypatch.setattr(apps_router, 'get_available_app_by_id', lambda *a: copy.deepcopy(app_doc))

    response = client.patch('/v1/apps/app-1', data={'app_data': json.dumps({'private': True})})

    assert response.status_code == 200
    assert write.call_args.args[0]['is_popular'] is False
    popular.assert_called_once_with()


@pytest.mark.parametrize('persona_owner, status', [('owner', 200), ('other', 403), (None, 404)])
def test_twitter_verification_only_links_the_callers_persona(monkeypatch, persona_owner, status):
    persona = {'id': 'persona-1', 'uid': persona_owner} if persona_owner else None
    add = AsyncMock(return_value={'id': 'persona-1'})
    monkeypatch.setattr(apps_router, 'get_user_from_uid', lambda uid: {'uid': uid})
    monkeypatch.setattr(
        apps_router.auth,
        'get_user',
        lambda uid: SimpleNamespace(provider_data=[SimpleNamespace(provider_id='google.com')]),
    )
    verify = AsyncMock(return_value={'tweet': 'fixture', 'verified': True})
    monkeypatch.setattr(apps_router, 'verify_latest_tweet', verify)
    monkeypatch.setattr(apps_router, 'get_persona_by_id_db', lambda persona_id: persona)
    monkeypatch.setattr(apps_router, 'add_twitter_to_persona', add)
    api = FastAPI()
    api.include_router(apps_router.router)
    api.dependency_overrides[apps_router.auth.get_current_user_uid] = lambda: 'owner'

    response = TestClient(api).get(
        '/v1/personas/twitter/verify-ownership',
        params={'username': 'calendar', 'handle': '@calendar', 'persona_id': 'persona-1'},
    )

    assert response.status_code == status
    if status == 200:
        assert response.json()['persona_id'] == 'persona-1'
        add.assert_awaited_once_with('calendar', 'persona-1', 'owner')
    else:
        verify.assert_not_awaited()
        add.assert_not_awaited()


def test_delete_popular_app_invalidates_popular_cache(marketplace, app_doc, monkeypatch):
    client, _, _ = marketplace
    app_doc.update(is_popular=True, approved=True)
    deleted, approved, popular, detail = Mock(), Mock(), Mock(), Mock()
    monkeypatch.setattr(apps_router, 'get_available_app_by_id', lambda *a: copy.deepcopy(app_doc))
    monkeypatch.setattr(apps_router, 'delete_app_from_db', deleted)
    monkeypatch.setattr(apps_router, 'invalidate_approved_apps_cache', approved)
    monkeypatch.setattr(apps_router, 'invalidate_popular_apps_cache', popular)
    monkeypatch.setattr(apps_router, 'delete_app_cache_by_id', detail)

    response = client.delete('/v1/apps/app-1')

    assert response.status_code == 200
    deleted.assert_called_once_with('app-1')
    approved.assert_called_once_with()
    popular.assert_called_once_with()
    detail.assert_called_once_with('app-1')


def test_webhook_auto_disable_invalidates_catalog_caches(monkeypatch):
    from database import webhook_health

    updated = Mock()
    doc_ref = SimpleNamespace(get=lambda: SimpleNamespace(exists=False), update=updated)
    monkeypatch.setattr(
        webhook_health, 'db', SimpleNamespace(collection=lambda name: SimpleNamespace(document=lambda aid: doc_ref))
    )
    detail, approved, popular = Mock(), Mock(), Mock()
    monkeypatch.setattr('database.redis_db.delete_app_cache_by_id', detail)
    monkeypatch.setattr(apps_db, 'invalidate_public_approved_apps_cache', approved)
    monkeypatch.setattr(apps_db, 'invalidate_popular_apps_cache_db', popular)

    webhook_health.disable_app_in_firestore('app-1', 'timeout', 72)

    updated.assert_called_once()
    detail.assert_called_once_with('app-1')
    approved.assert_called_once_with()
    popular.assert_called_once_with()


_GENERATED_PROMPT = 'You are Ada. Personal Facts and Context: facts about Ada'


@pytest.mark.parametrize('category', ['other', 'personality-emulation'])
@pytest.mark.parametrize('cached', [False, True])
def test_an_unused_generated_prompt_is_left_out(marketplace, app_doc, cached, category):
    app_doc['category'] = category
    app_doc['persona_prompt'] = _GENERATED_PROMPT
    app_doc.pop('external_integration')
    if cached:  # exercise the cached projection
        redis_db.set_app_cache_by_id('app-1', app_doc)
    for uid in ('viewer', 'owner'):
        served = [
            apps_utils.get_available_app_by_id('app-1', uid),
            apps_utils.get_available_app_by_id('app-1', uid, fresh=True),
            apps_utils.get_available_app_by_id_with_reviews('app-1', uid),
            apps_router.get_app_details('app-1', uid=uid).model_dump(),
        ]
        assert 'facts about Ada' not in repr(served)


def test_review_reads_leave_out_an_unused_prompt_without_reporting_credentials(monkeypatch, app_doc):
    app_doc['persona_prompt'] = _GENERATED_PROMPT
    app_doc.pop('external_integration')
    monkeypatch.setattr(apps_router, 'has_valid_admin_key', lambda _key: True)
    monkeypatch.setattr(apps_router, 'get_unapproved_public_apps_db', lambda **_: [dict(app_doc)])
    response = SimpleNamespace(headers={})
    plain = apps_router.get_unapproved_public_apps(response, secret_key='k')
    versioned = apps_router.get_unapproved_public_apps(response, secret_key='k', review_versions=True)
    assert 'facts about Ada' not in repr([plain, versioned])
    assert versioned[0]['review_has_credentials'] is False


@pytest.mark.parametrize(
    'fields',
    [
        {'capabilities': ['persona']},
        {'capabilities': ['persona'], 'category': 'personality-emulation'},
        {'persona_prompt': 'Typed by its owner.'},
    ],
)
def test_other_prompts_are_kept(app_doc, fields):
    app = {**app_doc, 'persona_prompt': _GENERATED_PROMPT, **fields}
    assert apps_utils.redact_app_credentials(app)['persona_prompt'] == app['persona_prompt']


_WEBHOOK, _LAST_ERROR = 'https://hooks.example.test/in', 'HTTP 500 from the fixture server'
_MANIFEST = 'https://app.example.test/tools.json'
_PUBLIC_LISTS = [url for url in _LISTS if url.startswith(('/v2/apps', '/v1/approved')) and 'search' not in url]


def _first_app(body):
    """The first app anywhere in a response, whatever the list calls its groups."""
    if isinstance(body, dict) and body.get('id') == 'app-1':
        return body
    parts = body.values() if isinstance(body, dict) else body if isinstance(body, list) else []
    return next((app for app in map(_first_app, parts) if app), None)


@pytest.fixture
def connected_app(app_routes, app_doc, monkeypatch):
    """Read a route as one person. The app has a server, and its last delivery failed."""
    app_doc['external_integration'].update(webhook_url=_WEBHOOK, chat_tools_manifest_url=_MANIFEST)
    app_doc.update(disabled_reason='webhook_failures', disabled_error=_LAST_ERROR)

    def verify_token(token, request=None):
        assert request is not None  # The audit log of an admin key names its caller.
        if not token:
            raise ValueError('no token')
        if token == 'crafted':
            raise TypeError('unhashable type')
        if token == 'no-keys':
            raise CertificateFetchError('no keys', None)
        if token not in ('owner', 'other'):
            raise InvalidIdTokenError('refused')
        return token

    monkeypatch.setattr(apps_router.auth, 'verify_token', verify_token)

    def read(url, viewer, token=None):
        response = app_routes.read(url, viewer, Authorization=f'Bearer {viewer if token is None else token}')
        return _first_app(response.json())

    return read


@pytest.mark.parametrize('url', [_DETAIL, _SUGGESTED, *_LISTS])
def test_only_the_author_reads_the_apps_server_address_and_last_error(connected_app, url):
    # Another person fills the shared caches first and reads them again after the author.
    # The author gets the address from the lists too, because the phone fills its edit form from them.
    for viewer in ('other', 'owner', 'other'):
        app = connected_app(url, viewer)
        is_author = viewer == 'owner'
        assert app['external_integration']['webhook_url'] == (_WEBHOOK if is_author else '')
        assert app['external_integration']['mcp_server_url'] == (_SERVER if is_author else None)
        assert app['external_integration']['chat_tools_manifest_url'] == (_MANIFEST if is_author else None)
        for tool in app.get('chat_tools', []):  # Some lists leave the tools out.
            assert tool['endpoint'] == (_SERVER if is_author else '')
            assert (tool['name'], tool['description'], tool['is_mcp']) == ('calendar', 'Read events', True)
        if 'disabled_error' in app:
            assert app['disabled_error'] == (_LAST_ERROR if is_author else None)
            assert app['disabled_reason'] == 'webhook_failures'


# Everything another person reads of a public app whose every field has a value. A new field on App or on its
# integration belongs in one of these sets: here if anyone may read it, in the hidden one if only its author may.
_ANYONE_READS = set("""
    id name uid private approved status category author description image capabilities username connected_accounts
    external_integration rating_avg rating_count enabled trigger_workflow_memories installs score
    proactive_notification created_at is_paid price payment_plan payment_link is_user_paid thumbnails thumbnail_urls
    is_influencer is_popular official chat_tools source_code_url disabled disabled_reason disabled_at
    chat_prompt persona_prompt twitter reviews user_review
""".split())
_HIDDEN = {*_NOT_FOR_VIEWERS, 'disabled_error'}
_ANYONE_READS_OF_INTEGRATION = set("""
    triggers_on setup_completed_url setup_instructions_file_path is_instructions_url auth_steps app_home_url actions
    chat_messages_enabled chat_messages_target chat_messages_notify mcp_sign_in_required
""".split())
_HIDDEN_IN_INTEGRATION = {'webhook_url', 'chat_tools_manifest_url', 'mcp_server_url'}
# A viewer reads what a tool does and how it is called, but not where.
_ANYONE_READS_OF_TOOL = set('name description method parameters auth_required status_message is_mcp transport'.split())


@pytest.mark.parametrize('url', [_DETAIL, _SUGGESTED])
def test_another_person_reads_exactly_these_fields(connected_app, app_doc, url):
    app_doc.update(
        image='https://app.example.test/icon.png',
        connected_accounts=['calendar'],
        score=1.0,
        proactive_notification={'scopes': ['user_name']},
        created_at='2026-12-01T00:00:00Z',
        source_code_url='https://code.example.test',
        disabled=True,
        disabled_at='2026-12-01T00:00:00Z',
    )
    app_doc['external_integration'].update(
        triggers_on='memory_creation',
        setup_completed_url='https://app.example.test/done',
        setup_instructions_file_path='https://app.example.test/setup',
        auth_steps=[{'name': 'Sign in', 'url': 'https://app.example.test/sign-in'}],
        app_home_url='https://app.example.test',
        actions=[{'action': 'read_tasks'}],
    )
    app_doc['chat_tools'][0].update(parameters={'type': 'object'}, status_message='Reading events')

    app = connected_app(url, 'other')

    def filled(values):
        return {field for field, value in values.items() if value not in (None, '', [])}

    assert filled(app) == _ANYONE_READS
    assert filled(app['external_integration']) == _ANYONE_READS_OF_INTEGRATION
    assert set(App.model_fields) == _ANYONE_READS | _HIDDEN
    assert set(ExternalIntegration.model_fields) == _ANYONE_READS_OF_INTEGRATION | _HIDDEN_IN_INTEGRATION
    assert filled(app['chat_tools'][0]) == _ANYONE_READS_OF_TOOL
    assert set(ChatTool.model_fields) == _ANYONE_READS_OF_TOOL | {'endpoint'}


@pytest.mark.parametrize('token', ['', 'expired', 'no-keys', 'crafted'])
@pytest.mark.parametrize('url', _PUBLIC_LISTS)
def test_a_public_list_answers_whatever_token_comes_with_it(connected_app, url, token):
    app = connected_app(url, 'owner', token)
    assert app['external_integration']['webhook_url'] == '' and app['external_integration']['mcp_server_url'] is None


@pytest.mark.parametrize('url', _PUBLIC_LISTS)
def test_a_public_list_without_a_token_shows_no_server_even_for_an_app_with_no_author(
    connected_app, app_routes, app_doc, url
):
    app_doc['uid'] = None
    app = _first_app(app_routes.read(url).json())
    assert app['external_integration']['webhook_url'] == '' and app.get('disabled_error') is None


@pytest.mark.parametrize('url', [_DETAIL, '/v1/apps'])
@pytest.mark.parametrize('integration', [None, {'app_home_url': 'https://home.example.test'}])
def test_an_app_without_a_server_reads_as_before(connected_app, app_doc, url, integration):
    app_doc['external_integration'] = integration
    others, authors = connected_app(url, 'other')['external_integration'], connected_app(url, 'owner')
    assert others == authors['external_integration']
    assert (others or {}).get('webhook_url') is None


def test_deliveries_still_know_the_server_after_other_people_read_the_app(connected_app, app_doc):
    stored = copy.deepcopy(app_doc)
    for url in (_DETAIL, *_LISTS):
        connected_app(url, 'other')
    [app] = apps_utils.get_available_apps('other')
    assert app.external_integration.webhook_url == _WEBHOOK and app.disabled_error == _LAST_ERROR
    assert app.chat_tools[0].endpoint == app.external_integration.mcp_server_url == _SERVER
    assert apps_utils.get_available_app_by_id('app-1', 'other')['external_integration']['webhook_url'] == _WEBHOOK
    assert app_doc == stored
