import os

os.environ.setdefault(
    "ENCRYPTION_SECRET",
    "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv",
)
os.environ.setdefault("OPENAI_API_KEY", "test-openai-key-not-real")
os.environ.setdefault("PINECONE_API_KEY", "test-pinecone-key-not-real")

import fakeredis
import pytest


import database.redis_db as redis_db
import routers.apps as apps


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
    for uid in ('user-1', 'user-2', 'user-1'):
        redis_db.enable_app(uid, 'app-1', counted=not tester)
    assert redis_db.get_apps_installs_count(['app-1']).get('app-1', 0) == (0 if tester else 2)
    for uid in ('user-1', 'user-2'):
        redis_db.disable_app(uid, 'app-1')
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

    def pending():
        response = apps.Response()
        apps.get_app_details('app-1', uid='user', response=response)
        return response.headers.get('X-App-Access-Review')

    if legacy:
        fake.sadd('users:user:enabled_plugins', 'app-1')
    else:
        redis_db.enable_app('user', 'app-1', access={'capability:memories'})
        assert pending() is None
    app['legacy_access'] = ['capability:memories']
    app['capabilities'].add('chat')
    redis_db.enable_app('user', 'app-1', access={'capability:memories', 'capability:chat'})
    assert set(service.get_app_for_execution('app-1', 'user')['capabilities']) == {'memories'}
    assert pending() is not None
    assert redis_db.enable_app('user', 'app-1', access={'capability:memories', 'capability:chat'}, renew=True)
    assert pending() is None
    assert set(service.get_app_for_execution('app-1', 'user')['capabilities']) == app['capabilities']
    redis_db.disable_app('user', 'app-1')
    assert not redis_db.get_app_grants('user', ['app-1'])
