import os

os.environ.setdefault(
    "ENCRYPTION_SECRET",
    "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv",
)
os.environ.setdefault("OPENAI_API_KEY", "test-openai-key-not-real")
os.environ.setdefault("PINECONE_API_KEY", "test-pinecone-key-not-real")

import asyncio
import fakeredis
import pytest

from starlette.requests import Request

import database.redis_db as redis_db
import routers.apps as apps


def _fake_request() -> Request:
    """Minimal ASGI-scope Request double for request-taking endpoints.

    ``record_product_event`` only reads ``request.headers`` (fail-open on any
    other shape), so an empty-header Request is a sufficient double here —
    consistent with tests/unit/test_product_metrics.py.
    """
    return Request({'type': 'http', 'headers': []})


def _public_app() -> dict:
    return {
        'id': 'app-1',
        'uid': 'developer-1',
        'name': 'Daily Journal',
        'category': 'productivity-and-organization',
        'author': 'Developer',
        'description': 'Summarizes the day',
        'image': 'https://example.com/icon.png',
        'capabilities': {'memories'},
        'approved': True,
        'private': False,
    }


@pytest.mark.parametrize('tester', [True, False])
def test_rank_tracks_the_original_install(monkeypatch, tester):
    fake = fakeredis.FakeRedis()
    monkeypatch.setattr(redis_db, 'r', fake)
    monkeypatch.setattr(apps, 'get_available_app_by_id', lambda app_id, uid, **kw: _public_app())
    monkeypatch.setattr(apps, 'is_tester', lambda uid: tester)
    monkeypatch.setattr(apps, 'record_product_event', lambda *a, **kw: None)
    for uid in ('user-1', 'user-2', 'user-1'):
        asyncio.run(apps.enable_app_endpoint('app-1', _fake_request(), uid=uid))
    assert redis_db.get_apps_installs_count(['app-1']).get('app-1', 0) == (0 if tester else 2)
    monkeypatch.setattr(apps, 'is_tester', lambda uid: not tester)
    for uid in ('user-1', 'user-2'):
        apps.disable_app_endpoint('app-1', _fake_request(), uid=uid)
    assert int(fake.get('plugins:app-1:installs') or 0) == 0


@pytest.mark.parametrize(
    'change',
    [
        {'capabilities': ['memories', 'chat']},
        {'external_integration': {'actions': [{'action': 'read_tasks'}]}},
        {'external_integration': {'triggers_on': 'audio_bytes'}},
        {'proactive_notification': {'scopes': ['user_chat']}},
    ],
)
def test_access_additions_require_review(change):
    apps._prepare_catalog_tool_review(_public_app(), change)
    assert change['approved'] is False
    assert change['status'] == 'under-review'


def test_access_reordering_and_removal_do_not_request_review():
    patch = {'capabilities': ['memories']}
    apps._prepare_catalog_tool_review({**_public_app(), 'capabilities': ['chat', 'memories']}, patch)
    assert 'approved' not in patch


@pytest.mark.parametrize('legacy', [False, True])
def test_renewal_is_explicit_and_bound_to_current_access(monkeypatch, legacy):
    from utils import apps as service

    fake = fakeredis.FakeRedis()
    monkeypatch.setattr(redis_db, 'r', fake)
    app = _public_app()

    def lookup(*args, **kw):
        return app.copy()

    monkeypatch.setattr(apps, 'get_available_app_by_id', lookup)
    monkeypatch.setattr(service, 'get_available_app_by_id', lookup)
    monkeypatch.setattr(apps, 'get_available_app_by_id_with_reviews', lambda *a: dict(app, enabled=True))
    monkeypatch.setattr(apps, 'get_is_user_paid_app', lambda *a: False)
    monkeypatch.setattr(apps, 'is_tester', lambda uid: False)
    monkeypatch.setattr(apps, 'record_product_event', lambda *a, **kw: None)

    def install(headers=()):
        request = Request({'type': 'http', 'headers': headers})
        asyncio.run(apps.enable_app_endpoint('app-1', request, uid='user'))

    def pending():
        response = apps.Response()
        apps.get_app_details('app-1', uid='user', response=response)
        return response.headers.get('X-App-Access-Review')

    if legacy:
        fake.sadd('users:user:enabled_plugins', 'app-1')
    else:
        install()
        assert pending() is None
    app['legacy_access'] = ['capability:memories']
    app['capabilities'].add('chat')
    app['external_integration'] = {'mcp_server_url': 'https://example.test/mcp'}
    app['chat_tools'] = [
        {'name': 'read', 'description': 'Read', 'endpoint': 'https://example.test/read'},
        {'name': 'list', 'description': 'List', 'endpoint': 'https://example.test/mcp', 'is_mcp': True},
    ]
    install()  # ordinary retries cannot widen a grant
    assert set(service.get_app_for_execution('app-1', 'user')['capabilities']) == {'memories'}
    headers = [(b'x-app-access-review', pending().encode())]
    app['chat_tools'][0]['endpoint'] = 'https://example.test/updated'
    with pytest.raises(apps.HTTPException) as error:
        install(headers)
    assert error.value.status_code == 409
    current = [(b'x-app-access-review', pending().encode())]
    install(current)
    assert pending() is None
    assert set(service.get_app_for_execution('app-1', 'user')['capabilities']) == app['capabilities']
    assert service.get_app_for_execution('app-1', 'user')['chat_tools'] == app['chat_tools']
    redis_db.disable_app('user', 'app-1')
    assert not redis_db.get_app_grants('user', ['app-1'])
    with pytest.raises(apps.HTTPException):
        install(current)


def test_personas_onboarding_respects_access_review(monkeypatch):
    import json
    from pathlib import Path
    from urllib.parse import parse_qs, urlsplit

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from utils import apps as service

    root = Path(__file__).resolve().parents[3]
    fixture = root / 'web/personas-open-source/src/lib/server/enable-plugins.requests.json'
    with fixture.open(encoding='utf-8') as request_file:
        requests = json.load(request_file)
    ids = [parse_qs(urlsplit(req['url']).query)['app_id'][0] for req in requests]
    catalog = {key: dict(_public_app(), id=key) for key in ids}

    def lookup(app_id, uid, **kwargs):
        return catalog[app_id].copy()

    monkeypatch.setattr(redis_db, 'r', fakeredis.FakeRedis())
    monkeypatch.setattr(apps, 'get_available_app_by_id', lookup)
    monkeypatch.setattr(service, 'get_available_app_by_id', lookup)
    monkeypatch.setattr(apps, 'get_available_app_by_id_with_reviews', lambda key, *a: dict(catalog[key], enabled=True))
    monkeypatch.setattr(apps, 'get_is_user_paid_app', lambda *a: False)
    monkeypatch.setattr(apps, 'is_tester', lambda uid: False)
    monkeypatch.setattr(apps, 'record_product_event', lambda *a, **kw: None)

    api = FastAPI()
    api.include_router(apps.router)
    api.dependency_overrides[apps.auth.get_current_user_uid] = lambda: 'user'
    client = TestClient(api)
    for req in requests:
        assert client.request(**req).status_code == 200
    assert redis_db.get_app_grants('user', ids) == {key: {'capability:memories'} for key in ids}

    key = ids[0]
    catalog[key]['capabilities'].add('chat')
    assert client.request(**requests[0]).status_code == 200
    assert set(service.get_app_for_execution(key, 'user')['capabilities']) == {'memories'}
    details = apps.Response()
    apps.get_app_details(key, uid='user', response=details)
    headers = {**requests[0]['headers'], 'X-App-Access-Review': details.headers['X-App-Access-Review']}
    assert client.request(**dict(requests[0], headers=headers)).status_code == 200
    assert set(service.get_app_for_execution(key, 'user')['capabilities']) == {'memories', 'chat'}


@pytest.mark.parametrize('initial', [False, True])
def test_legacy_tool_snapshot_and_renewal(monkeypatch, initial):
    from io import StringIO

    from scripts.snapshot_chat_tool_grants import SNAPSHOT, apply_snapshot, capture
    from utils import apps as service

    fake = fakeredis.FakeRedis()
    monkeypatch.setattr(redis_db, 'r', fake)
    tool = {'name': 'read', 'description': 'Read', 'endpoint': 'https://example.test/read'}
    app = dict(_public_app(), chat_tools=[tool] if initial else [])
    monkeypatch.setattr(service, 'get_available_app_by_id', lambda *a, **kw: app.copy())
    monkeypatch.setattr(apps, 'get_available_app_by_id', lambda *a, **kw: app.copy())
    monkeypatch.setattr(apps, 'get_available_app_by_id_with_reviews', lambda *a: dict(app, enabled=True))
    monkeypatch.setattr(apps, 'get_is_user_paid_app', lambda *a: False)
    monkeypatch.setattr(apps, 'is_tester', lambda uid: False)
    monkeypatch.setattr(apps, 'record_product_event', lambda *a, **kw: None)
    redis_db.enable_app('user', 'app-1', access={'capability:memories'})
    redis_db.enable_app('empty', 'app-1', access=set())
    fake.sadd('users:missing:enabled_plugins', 'app-1')
    snapshot = StringIO()
    counts = capture(fake, lambda *a: app, snapshot)
    assert counts['with_tools' if initial else 'zero_tools'] == 1
    if initial:
        assert counts['empty_with_tools'] == counts['missing_with_tools'] == 1

    def replay():
        apply_snapshot(fake, StringIO(snapshot.getvalue()))

    added = dict(tool, name='added')
    app['chat_tools'].append(added)
    replay()
    replay()
    assert SNAPSHOT in redis_db.get_app_grants('user', ['app-1'])['app-1']
    assert not redis_db.get_app_grants('missing', ['app-1'])
    assert redis_db.get_app_grants('empty', ['app-1']) == {'app-1': set()}
    assert service.get_app_for_execution('app-1', 'user')['chat_tools'] == ([tool] if initial else [])
    assert not capture(fake, lambda *a: app, StringIO())['with_tools']
    if initial:
        app['chat_tools'].remove(added)
        response = apps.Response()
        apps.get_app_details('app-1', uid='user', response=response)
        assert 'X-App-Access-Review' not in response.headers
        tool['endpoint'] += '/changed'
        assert not service.get_app_for_execution('app-1', 'user')['chat_tools']

    response = apps.Response()
    apps.get_app_details('app-1', uid='user', response=response)
    review = response.headers['X-App-Access-Review'].encode()
    request = Request({'type': 'http', 'headers': [(b'x-app-access-review', review)]})
    asyncio.run(apps.enable_app_endpoint('app-1', request, uid='user'))
    with pytest.raises(RuntimeError, match='changed installs'):
        replay()
    assert service.get_app_for_execution('app-1', 'user')['chat_tools'] == app['chat_tools']
