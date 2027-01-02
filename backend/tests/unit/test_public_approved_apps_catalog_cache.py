"""The public approved app catalog is read through one process copy and one compressed Redis copy.

Prod, 2026-12-10: the catalog entry was 10.8 MB of JSON (3,244 apps) and every Redis SLOWLOG entry
(128/128, 10.6-13.1 ms). Each backend/pusher process refetched it every 30 s per reader, and
`search_apps_db` refetched it on every request. These tests pin the replacement contract:

- one process-wide copy, shared by every reader, kept for 10 minutes and dropped by pub/sub;
- a zlib-compressed Redis copy under its own key, so revisions that still read the JSON key keep
  working during a rolling deploy, and invalidation clears both;
- the shared records are never annotated in place by the per-user list builders.
"""

import base64
import fnmatch
import os
import zlib

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import fakeredis  # noqa: E402
import pytest  # noqa: E402

import database.cache as cache_module  # noqa: E402
from database import apps as apps_db  # noqa: E402
from database import apps_catalog_cache as catalog_cache  # noqa: E402
from database import redis_db  # noqa: E402
from database.cache_manager import InMemoryCacheManager  # noqa: E402
from utils import apps as apps_utils  # noqa: E402

KEY = redis_db.PUBLIC_APPROVED_APPS_CACHE_KEY


def _app(app_id, **extra):
    return {
        'id': app_id,
        'name': f'App {app_id}',
        'category': 'productivity',
        'author': 'Someone',
        'description': 'Does things ' * 20,
        'image': 'http://img',
        'capabilities': ['chat'],
        'approved': True,
        'private': False,
        'uid': 'creator',
        **extra,
    }


@pytest.fixture
def redis(monkeypatch):
    client = fakeredis.FakeRedis()
    monkeypatch.setattr(redis_db, 'r', client)
    return client


@pytest.fixture
def catalog(monkeypatch, redis):
    """Real process cache and real (fake-server) Redis helpers; only Firestore is stubbed."""
    memory = InMemoryCacheManager()
    firestore_reads = []

    def firestore():
        firestore_reads.append(1)
        return [_app('a1'), _app('a2')]

    monkeypatch.setattr(apps_db, 'get_memory_cache', lambda: memory)
    monkeypatch.setattr(apps_utils, 'get_memory_cache', lambda: memory)
    monkeypatch.setattr(apps_db, 'get_public_approved_apps_db', firestore)
    monkeypatch.setattr(apps_utils, 'current_app_records', lambda ids: [_app(key) for key in ids])
    return memory, firestore_reads


def test_catalog_is_fetched_once_per_process_and_kept_for_ten_minutes(catalog, redis, monkeypatch):
    memory, firestore_reads = catalog
    redis_reads = []
    original = apps_db.get_public_approved_apps_cache
    monkeypatch.setattr(apps_db, 'get_public_approved_apps_cache', lambda: redis_reads.append(1) or original())

    for _ in range(5):
        assert [a['id'] for a in apps_db.get_public_approved_apps_cached_db()] == ['a1', 'a2']

    assert len(redis_reads) == 1
    assert len(firestore_reads) == 1
    assert memory.cache[KEY].ttl == 600
    assert apps_db.PUBLIC_APPROVED_APPS_MEMORY_TTL_SECONDS == 600


def test_a_second_process_reads_the_compressed_redis_copy_not_firestore(catalog, redis):
    memory, firestore_reads = catalog
    apps_db.get_public_approved_apps_cached_db()
    memory.clear()  # another instance: empty process cache, same Redis

    assert [a['id'] for a in apps_db.get_public_approved_apps_cached_db()] == ['a1', 'a2']
    assert len(firestore_reads) == 1


def test_every_catalog_reader_shares_the_one_process_copy(catalog, monkeypatch):
    _, firestore_reads = catalog
    monkeypatch.setattr(apps_utils, 'get_apps_installs_count', lambda ids: {})
    monkeypatch.setattr(apps_utils, 'get_apps_reviews', lambda ids: {})
    monkeypatch.setattr(apps_utils, 'account_deletion_blocks_user_work', lambda uid, *, fresh: False)
    monkeypatch.setattr(apps_utils, 'is_tester', lambda uid: False)
    monkeypatch.setattr(apps_utils, 'can_tester_access_app', lambda uid, app_id: False)
    monkeypatch.setattr(apps_utils, 'get_private_apps', lambda uid: [])
    monkeypatch.setattr(apps_utils, 'get_public_unapproved_apps', lambda uid: [])
    monkeypatch.setattr(apps_utils, 'get_enabled_apps', lambda uid: ['a1'])

    apps_utils.get_approved_available_apps(include_reviews=False)
    apps_utils.get_approved_available_apps(include_reviews=True)
    apps_utils.get_available_apps('viewer')
    apps_utils.get_available_apps('viewer', enabled_only=True)
    apps_db.search_apps_db('viewer')

    assert len(firestore_reads) == 1


def test_list_builders_never_annotate_the_shared_records(catalog, monkeypatch):
    monkeypatch.setattr(apps_utils, 'get_apps_installs_count', lambda ids: {i: 7 for i in ids})
    monkeypatch.setattr(apps_utils, 'get_apps_reviews', lambda ids: {})
    monkeypatch.setattr(apps_utils, 'account_deletion_blocks_user_work', lambda uid, *, fresh: False)
    monkeypatch.setattr(apps_utils, 'is_tester', lambda uid: False)
    monkeypatch.setattr(apps_utils, 'can_tester_access_app', lambda uid, app_id: False)
    monkeypatch.setattr(apps_utils, 'get_private_apps', lambda uid: [])
    monkeypatch.setattr(apps_utils, 'get_public_unapproved_apps', lambda uid: [])
    monkeypatch.setattr(apps_utils, 'get_enabled_apps', lambda uid: ['a1'])

    listed = apps_utils.get_approved_available_apps(include_reviews=True)
    available = apps_utils.get_available_apps('viewer')
    searched = apps_db.search_apps_db('viewer')
    for record in searched:
        record['enabled'] = True

    assert {app.installs for app in listed} == {7}
    assert [app.enabled for app in available] == [True, False]
    for record in apps_db.get_public_approved_apps_cached_db():
        assert not {'installs', 'enabled', 'rating_avg', 'rating_count', 'reviews'} & set(record)


def test_pubsub_invalidation_drops_the_process_copy(catalog, monkeypatch):
    memory, firestore_reads = catalog
    monkeypatch.setattr(cache_module, '_memory_cache', memory)
    apps_db.get_public_approved_apps_cached_db()
    catalog_cache.delete_public_approved_apps_cache()  # the invalidating instance already cleared Redis

    # What another instance receives from `invalidate_public_approved_apps_cache`.
    published = [KEY, *apps_db.PUBLIC_APPROVED_APPS_REVIEW_KEYS]
    assert all(fnmatch.fnmatch(key, f'{KEY}*') for key in published)  # the subscribed pattern
    cache_module._invalidate_keys(published)

    apps_db.get_public_approved_apps_cached_db()
    assert len(firestore_reads) == 2


def test_invalidation_clears_process_redis_and_peers(catalog, redis, monkeypatch):
    memory, firestore_reads = catalog
    published = []
    monkeypatch.setattr(
        apps_db,
        'get_pubsub_manager',
        lambda: type('P', (), {'publish_invalidation': lambda self, k: published.append(k)})(),
    )
    apps_db.get_public_approved_apps_cached_db()
    memory.set(f'{KEY}:reviews=0', ['view'], ttl=30)
    redis_db.set_generic_cache(KEY, [_app('legacy')], 600)  # written by a revision that predates this

    apps_utils.invalidate_approved_apps_cache()

    assert published == [[KEY, f'{KEY}:reviews=0', f'{KEY}:reviews=1']]
    assert memory.get(KEY) is None and memory.get(f'{KEY}:reviews=0') is None
    assert redis.get(catalog_cache.PUBLIC_APPROVED_APPS_COMPRESSED_CACHE_KEY) is None
    assert redis_db.get_generic_cache(KEY) is None
    apps_db.get_public_approved_apps_cached_db()
    assert len(firestore_reads) == 2


def test_redis_copy_is_compressed_under_its_own_key(catalog, redis):
    apps_db.get_public_approved_apps_cached_db()

    raw = redis.get(catalog_cache.PUBLIC_APPROVED_APPS_COMPRESSED_CACHE_KEY)
    assert raw.startswith(b'omi-zlib-json:1:')
    plain = zlib.decompress(raw[len(b'omi-zlib-json:1:') :])
    assert len(raw) < len(plain)
    assert 0 < redis.ttl(catalog_cache.PUBLIC_APPROVED_APPS_COMPRESSED_CACHE_KEY) <= 600
    legacy_key = 'cache:' + base64.b64encode(KEY.encode()).decode()
    assert catalog_cache.PUBLIC_APPROVED_APPS_COMPRESSED_CACHE_KEY != legacy_key


def test_rolling_deploy_old_revision_never_sees_compressed_bytes(catalog, redis):
    """A pre-compression revision reads the JSON key through get_generic_cache; new writes skip it."""
    apps_db.get_public_approved_apps_cached_db()
    assert redis_db.get_generic_cache(KEY) is None  # old revision: plain miss, refills its own key

    redis_db.set_generic_cache(KEY, [_app('old-revision')], 600)
    catalog[0].clear()
    # The new revision keeps reading its compressed copy, untouched by the old revision's write.
    assert [a['id'] for a in apps_db.get_public_approved_apps_cached_db()] == ['a1', 'a2']


def test_reader_accepts_plain_json_and_fails_open_on_corrupt_bytes(redis):
    redis.set(catalog_cache.PUBLIC_APPROVED_APPS_COMPRESSED_CACHE_KEY, b'[{"id": "plain"}]')
    assert catalog_cache.get_public_approved_apps_cache() == [{'id': 'plain'}]

    apps = [_app('x')]
    assert catalog_cache.decode_zlib_json(catalog_cache.encode_zlib_json(apps)) == apps

    redis.set(catalog_cache.PUBLIC_APPROVED_APPS_COMPRESSED_CACHE_KEY, b'omi-zlib-json:1:not-zlib')
    assert catalog_cache.get_public_approved_apps_cache() is None  # corrupt entry fails open to a refetch


def test_redis_outage_fails_open_to_firestore(catalog, monkeypatch):
    _, firestore_reads = catalog

    class Down:
        def get(self, *_a, **_k):
            raise ConnectionError('down')

        set = delete = get

    monkeypatch.setattr(redis_db, 'r', Down())
    assert [a['id'] for a in apps_db.get_public_approved_apps_cached_db()] == ['a1', 'a2']
    assert len(firestore_reads) == 1


def test_legacy_revision_invalidation_also_drops_the_compressed_copy(catalog, redis, monkeypatch):
    """An old revision deletes only the JSON key, then publishes; receivers must drop the v3 copy."""
    memory, firestore_reads = catalog
    monkeypatch.setattr(cache_module, '_memory_cache', memory)
    apps_db.get_public_approved_apps_cached_db()
    assert redis.get(catalog_cache.PUBLIC_APPROVED_APPS_COMPRESSED_CACHE_KEY)

    # Exactly what the pre-compression invalidator publishes after deleting only the JSON key.
    cache_module._invalidate_catalog_keys([KEY, f'{KEY}:reviews=0', f'{KEY}:reviews=1'])

    assert redis.get(catalog_cache.PUBLIC_APPROVED_APPS_COMPRESSED_CACHE_KEY) is None
    apps_db.get_public_approved_apps_cached_db()
    assert len(firestore_reads) == 2  # reloaded from the source of truth, not the stale Redis copy


def test_review_view_only_invalidation_keeps_the_compressed_copy(catalog, redis, monkeypatch):
    memory, _ = catalog
    monkeypatch.setattr(cache_module, '_memory_cache', memory)
    apps_db.get_public_approved_apps_cached_db()

    cache_module._invalidate_catalog_keys([f'{KEY}:reviews=1'])

    assert redis.get(catalog_cache.PUBLIC_APPROVED_APPS_COMPRESSED_CACHE_KEY)


def test_enabled_execution_keeps_only_confirmed_sources(catalog, redis, monkeypatch):
    parent = _app(
        'a1',
        capabilities=['chat', 'external_integration', 'proactive_notification'],
        external_integration={'triggers_on': 'audio_bytes'},
        proactive_notification={'scopes': ['user_context', 'user_chat']},
    )
    monkeypatch.setattr(apps_utils, 'account_deletion_blocks_user_work', lambda *a, **kw: False)
    monkeypatch.setattr(apps_utils, 'is_tester', lambda uid: False)
    monkeypatch.setattr(apps_utils, 'can_tester_access_app', lambda uid, app_id: False)
    monkeypatch.setattr(apps_utils, 'get_private_apps', lambda uid: [])
    monkeypatch.setattr(apps_utils, 'get_public_unapproved_apps', lambda uid: [])
    monkeypatch.setattr(apps_utils, 'current_app_records', lambda ids: [parent])
    redis_db.enable_app(
        'viewer',
        'a1',
        access={'capability:external_integration', 'capability:proactive_notification', 'scope:user_chat'},
    )
    (active,) = apps_utils.get_available_apps('viewer', enabled_only=True)
    assert active.enabled and not active.triggers_realtime_audio_bytes()
    assert not active.has_capability('chat')
    assert active.filter_proactive_notification_scopes(['user_context', 'user_chat']) == ['user_chat']
    (listed,) = apps_utils.get_available_apps('viewer')
    assert listed.triggers_realtime_audio_bytes() and listed.has_capability('chat')


def test_installed_and_public_reads_recheck_warm_catalog(catalog, redis, monkeypatch):
    parents = {'a1': _app('a1')}
    testers = {'tester'}
    redis.sadd('users:tester:enabled_plugins', 'a1')
    monkeypatch.setattr(apps_utils, 'account_deletion_blocks_user_work', lambda uid, *, fresh: not fresh)
    monkeypatch.setattr(apps_utils, 'is_tester', testers.__contains__)
    monkeypatch.setattr(apps_utils, 'can_tester_access_app', lambda uid, app_id: uid in testers)
    monkeypatch.setattr(apps_utils, 'get_tester_allowed_app_ids', lambda uid: {'a1'} if uid in testers else set())
    monkeypatch.setattr(apps_utils, 'get_private_apps', lambda uid: [])
    monkeypatch.setattr(apps_utils, 'get_public_unapproved_apps', lambda uid: [])
    monkeypatch.setattr(apps_utils, 'get_apps_for_tester_db', lambda uid: [])
    monkeypatch.setattr(apps_utils, 'current_app_records', lambda ids: [dict(parents[k]) for k in ids if k in parents])

    assert [a.id for a in apps_utils.get_available_apps('tester', enabled_only=True)] == ['a1']
    assert [a.id for a in apps_utils.get_approved_available_apps()] == ['a1']
    parents['a1']['private'] = True
    assert apps_utils.get_approved_available_apps() == []
    assert apps_utils.get_available_apps('other') == []
    assert apps_utils.get_available_apps('tester', enabled_only=True)
    testers.clear()
    assert apps_utils.get_available_apps('tester', enabled_only=True) == []
    parents.clear()
    assert apps_utils.get_available_apps('creator') == []
    assert redis.sismember('users:tester:enabled_plugins', 'a1')
    assert len(catalog[1]) == 1
