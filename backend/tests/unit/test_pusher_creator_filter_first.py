"""SCA-3508 L2: realtime triggers check creator deletion only for the user's enabled apps.

The kill switch PUSHER_CREATOR_FILTER_FIRST moves the enabled filter ahead of the per-creator
deletion check. Both modes must return the same apps. Filtering first limits both parent
reads and creator checks to enabled apps.
"""

import os
import random

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import pytest  # noqa: E402

from database import apps as apps_db  # noqa: E402
from models.app_access import requested_access  # noqa: E402
from utils import apps as apps_utils  # noqa: E402


@pytest.fixture(autouse=True)
def confirmed_installs(monkeypatch):
    def grants(uid, ids):
        return {key: requested_access(_record(key, 'creator')) for key in ids}

    monkeypatch.setattr(apps_utils.app_state, 'get_app_grants', grants)


class _PassThroughCache:
    def get_or_fetch(self, _key, fetcher, ttl=None):
        return fetcher()


def _record(app_id, creator, **extra):
    return {
        'id': app_id,
        'uid': creator,
        'name': f'App {app_id}',
        'category': 'productivity',
        'author': 'Someone',
        'description': 'Does things',
        'image': 'http://img',
        'capabilities': ['external_integration'],
        'external_integration': {
            'triggers_on': 'transcript_processed',
            'webhook_url': f'https://example.test/{app_id}',
        },
        'approved': True,
        'private': False,
        **extra,
    }


def _world(seed):
    rng = random.Random(seed)
    creators = [f'creator-{n}' for n in range(12)]
    ids = [f'app-{n}' for n in range(40)]

    def pick(k):
        return [_record(i, rng.choice(creators), disabled=rng.random() < 0.1) for i in rng.sample(ids, k)]

    public = pick(25)
    private = [{**r, 'private': True, 'uid': 'viewer'} for r in pick(4)]
    unapproved = [{**r, 'approved': False} for r in pick(3)]
    tester = pick(3)
    enabled = rng.sample(ids, 6) + ['missing-app']
    blocked = set(rng.sample(creators, 4))
    return public, private, unapproved, tester, enabled, blocked


def _install(monkeypatch, seed, checked):
    public, private, unapproved, tester, enabled, blocked = _world(seed)
    monkeypatch.setattr(apps_utils, 'get_memory_cache', _PassThroughCache)
    monkeypatch.setattr(apps_db, 'get_memory_cache', _PassThroughCache)
    monkeypatch.setattr(apps_db, 'get_public_approved_apps_cache', lambda: [dict(r) for r in public])
    monkeypatch.setattr(apps_utils, 'is_tester', lambda uid: True)
    monkeypatch.setattr(apps_utils, '_tester_allowed_app_ids_db', lambda uid: {r['id'] for r in tester})
    monkeypatch.setattr(apps_utils, 'get_private_apps', lambda uid: [dict(r) for r in private])
    monkeypatch.setattr(apps_utils, 'get_public_unapproved_apps', lambda uid: [dict(r) for r in unapproved])
    monkeypatch.setattr(apps_utils, 'get_apps_for_tester_db', lambda uid: [dict(r) for r in tester])
    records = {r['id']: r for r in tester + unapproved + private + public}
    monkeypatch.setattr(apps_utils, 'current_app_records', lambda ids: [records[k] for k in ids if k in records])
    monkeypatch.setattr(apps_utils, 'get_enabled_apps', lambda uid: list(enabled))
    monkeypatch.setattr(apps_utils, 'get_apps_installs_count', lambda ids: {i: len(i) for i in ids})
    monkeypatch.setattr(apps_utils, 'get_apps_reviews', lambda ids: {})

    def blocks(uid, *, fresh):
        assert fresh
        checked.append(uid)
        return uid in blocked

    monkeypatch.setattr(apps_utils, 'account_deletion_blocks_user_work', blocks)
    monkeypatch.setattr(
        apps_utils, 'active_creator_ids', lambda owners: checked.extend(sorted(owners)) or owners - blocked
    )


def _dump(apps):
    return [app.model_dump() for app in apps]


@pytest.mark.parametrize('seed', range(25))
@pytest.mark.parametrize('switch', ['true', 'false'])
def test_enabled_only_output_is_identical_to_filtering_the_full_list(monkeypatch, seed, switch):
    checked_full, checked_enabled = [], []
    monkeypatch.setenv('PUSHER_CREATOR_FILTER_FIRST', switch)
    _install(monkeypatch, seed, checked_full)
    expected = [app for app in apps_utils.get_available_apps('viewer') if app.enabled]
    _install(monkeypatch, seed, checked_enabled)
    actual = apps_utils.get_available_apps('viewer', enabled_only=True)

    assert _dump(actual) == _dump(expected)
    if switch == 'true':
        enabled_creators = {app.uid for app in expected}
        assert enabled_creators <= set(checked_enabled)
        assert len(checked_enabled) <= len(set(checked_full))
    else:
        assert checked_enabled == checked_full


def test_creator_checks_drop_to_enabled_apps(monkeypatch):
    checked = []
    monkeypatch.delenv('PUSHER_CREATOR_FILTER_FIRST', raising=False)
    monkeypatch.setattr(apps_utils, 'get_memory_cache', _PassThroughCache)
    public = [_record(f'app-{n}', f'creator-{n}') for n in range(50)]
    monkeypatch.setattr(apps_db, 'get_memory_cache', _PassThroughCache)
    monkeypatch.setattr(apps_db, 'get_public_approved_apps_cache', lambda: [dict(r) for r in public])
    monkeypatch.setattr(apps_utils, 'current_app_records', lambda ids: [r for r in public if r['id'] in ids])
    monkeypatch.setattr(apps_utils, 'is_tester', lambda uid: False)
    monkeypatch.setattr(apps_utils, 'get_private_apps', lambda uid: [])
    monkeypatch.setattr(apps_utils, 'get_public_unapproved_apps', lambda uid: [])
    monkeypatch.setattr(apps_utils, 'get_apps_for_tester_db', lambda uid: [])
    monkeypatch.setattr(apps_utils, 'get_enabled_apps', lambda uid: ['app-3', 'app-7'])
    monkeypatch.setattr(apps_utils, 'get_apps_installs_count', lambda ids: {})
    monkeypatch.setattr(apps_utils, 'active_creator_ids', lambda owners: checked.extend(owners) or owners)

    apps = apps_utils.get_available_apps('viewer', enabled_only=True)

    assert [app.id for app in apps] == ['app-3', 'app-7']
    assert sorted(checked) == ['creator-3', 'creator-7']
