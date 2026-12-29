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
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import fakeredis  # noqa: E402
import pytest  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import database.cache as cache_module  # noqa: E402
from database import apps as apps_db  # noqa: E402
from database import apps_catalog_cache as catalog_cache  # noqa: E402
from database import fsr_read_cache  # noqa: E402
from database import redis_db  # noqa: E402
from database.cache_manager import InMemoryCacheManager  # noqa: E402
from routers import apps as apps_router  # noqa: E402
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore  # noqa: E402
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
    monkeypatch.setattr(
        apps_db, 'get_public_approved_apps_cache', lambda generation: redis_reads.append(1) or original(generation)
    )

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


def test_installed_and_rollback_public_reads_recheck_warm_catalog(catalog, redis, monkeypatch):
    monkeypatch.setenv('PUBLIC_APPS_VIEW_CACHE_ENABLED', 'false')
    parents = {'a1': _app('a1')}
    testers = {'tester'}
    redis.sadd('users:tester:enabled_plugins', 'a1')
    monkeypatch.setattr(apps_utils, 'account_deletion_blocks_user_work', lambda uid, *, fresh: not fresh)
    monkeypatch.setattr(apps_utils, 'is_tester', testers.__contains__)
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


@pytest.fixture
def browse(catalog, monkeypatch):
    monkeypatch.delenv('PUBLIC_APPS_VIEW_CACHE_ENABLED', raising=False)
    rows = {'a1': _app('a1'), 'a2': _app('a2', uid='second')}
    reads = Mock(side_effect=lambda ids: [dict(rows[key]) for key in ids if key in rows])
    markers = Mock(side_effect=lambda owners: owners)
    builds = Mock(wraps=apps_utils._safe_build_app)
    monkeypatch.setattr(apps_utils, 'current_app_records', reads)
    monkeypatch.setattr(apps_utils, 'active_creator_ids', markers)
    monkeypatch.setattr(apps_utils, '_safe_build_app', builds)
    monkeypatch.setattr(apps_utils, 'get_apps_installs_count', lambda ids: {'a1': 7, 'a2': 25})
    monkeypatch.setattr(apps_utils, 'get_apps_reviews', lambda ids: {})
    monkeypatch.setattr(apps_db, 'get_pubsub_manager', Mock())
    monkeypatch.setattr(cache_module, '_memory_cache', catalog[0])
    return rows, reads, markers, builds


def test_v2_pages_share_one_live_build_and_marker_read(browse, catalog):
    rows, reads, markers, builds = browse
    memory, queries = catalog
    api = FastAPI()
    api.include_router(apps_router.router)
    client = TestClient(api)
    for query in ('', '&capability=chat', '&category=productivity'):
        response = client.get('/v2/apps?offset=1&limit=1' + query)
        assert response.status_code == 200
        body = response.json()
        if not query:
            assert body['meta']['groupCount'] == 1
            body = body['groups'][0]
        assert [app['id'] for app in body['data']] == ['a1']
        assert body['pagination']['total'] == 2
        assert body['pagination']['count'] == 1
        assert body['pagination']['hasPrevious'] and not body['pagination']['hasNext']
        assert len(queries) == reads.call_count == markers.call_count == 1
        assert builds.call_count == len(rows)

    entry = memory.cache[f'{KEY}:reviews=0']
    assert entry.ttl == 600
    assert all(app.score is None for app in entry.data)
    entry.timestamp -= 601
    assert len(apps_utils.get_approved_available_apps()) == 2
    assert reads.call_count == 2
    assert builds.call_count == 4
    assert markers.call_count == 1


def test_marker_expiry_and_writer_fence_on_warm_v2_view(browse, redis):
    _, reads, markers, builds = browse
    api = FastAPI()
    api.include_router(apps_router.router)
    client = TestClient(api)

    def listed():
        return [item['id'] for item in client.get('/v2/apps?capability=chat').json()['data']]

    assert listed() == ['a2', 'a1']
    (marker_key,) = redis.keys('apps:active_creators:*')
    assert 0 < redis.pttl(marker_key) <= 30_000
    markers.side_effect = lambda owners: owners - {'second'}
    # The same generation change as a completed deletion_marker_cache writer.
    root = fsr_read_cache._root('deletion_marker_cache', 'second')
    redis.set(root + ':generation', 'deleted')
    assert listed() == ['a1']
    assert listed() == ['a1']
    assert markers.call_count == 2
    markers.assert_called_with({'second'})
    redis.delete(marker_key)
    markers.side_effect = RuntimeError('marker plane unavailable')
    assert listed() == []
    assert not redis.exists(marker_key)
    markers.side_effect = lambda owners: owners - {'second'}
    assert listed() == ['a1']
    assert reads.call_count == 1
    assert builds.call_count == 2


def test_approval_disable_and_missed_pubsub_on_warm_views(browse, monkeypatch):
    rows, reads, _, _ = browse
    rows['a2']['approved'] = False
    monkeypatch.setattr(apps_utils, 'account_deletion_blocks_user_work', lambda uid, *, fresh: False)
    for reviews in (False, True):
        assert [app.id for app in apps_utils.get_approved_available_apps(reviews)] == ['a1']
    rows['a2']['approved'] = True
    apps_utils.invalidate_approved_apps_cache()
    for reviews in (False, True):
        assert [app.id for app in apps_utils.get_approved_available_apps(reviews)] == ['a1', 'a2']
    rows['a1']['disabled'] = True
    cache_module._invalidate_catalog_keys([KEY, *apps_db.PUBLIC_APPROVED_APPS_REVIEW_KEYS])
    assert [app.id for app in apps_utils.get_approved_available_apps()] == ['a2']
    rows['a2']['private'] = True
    catalog_cache.delete_public_approved_apps_cache()  # peer wrote, local pub/sub missed it
    assert apps_utils.get_approved_available_apps() == []
    assert reads.call_count == 6


def test_invalidation_while_loading_cannot_republish_a_private_app(browse, monkeypatch):
    rows, reads, _, _ = browse
    monkeypatch.setattr(apps_utils, 'account_deletion_blocks_user_work', lambda uid, *, fresh: False)
    fetch = reads.side_effect

    def during_write(ids):
        result = fetch(ids)
        if reads.call_count == 1:
            rows['a1']['private'] = True
            apps_utils.invalidate_approved_apps_cache()
        return result

    reads.side_effect = during_write
    for _ in range(2):
        assert [app.id for app in apps_utils.get_approved_available_apps()] == ['a2']
    assert reads.call_count == 2


def test_concurrent_cold_requests_share_catalog_and_marker_refresh(browse):
    _, reads, markers, builds = browse
    entered, release = Event(), Event()
    fetch = reads.side_effect

    def wait_for_readers(ids):
        entered.set()
        assert release.wait(timeout=5)
        return fetch(ids)

    reads.side_effect = wait_for_readers
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(apps_utils.get_approved_available_apps) for _ in range(4)]
        assert entered.wait(timeout=5)
        release.set()
        for future in futures:
            assert [app.id for app in future.result(timeout=5)] == ['a1', 'a2']
    assert reads.call_count == markers.call_count == 1
    assert builds.call_count == 2


def test_deletion_during_marker_refresh_hides_creator_immediately(browse, redis):
    _, reads, markers, _ = browse

    def deleting(owners):
        redis.set(fsr_read_cache._root('deletion_marker_cache', 'second') + ':generation', 'changed')
        return owners

    markers.side_effect = deleting
    assert [app.id for app in apps_utils.get_approved_available_apps()] == ['a1']
    assert not redis.keys('apps:active_creators:*')
    markers.side_effect = lambda owners: owners - {'second'}
    assert [app.id for app in apps_utils.get_approved_available_apps()] == ['a1']
    assert reads.call_count == 1


def test_generation_outage_uses_live_visibility_once_per_request(browse, monkeypatch):
    rows, reads, markers, _ = browse
    monkeypatch.setattr(apps_utils, 'public_catalog_generation', lambda: None)
    monkeypatch.setattr(apps_utils, 'account_deletion_blocks_user_work', lambda uid, *, fresh: False)
    assert len(apps_utils.get_approved_available_apps()) == 2
    rows['a1']['private'] = True
    assert [app.id for app in apps_utils.get_approved_available_apps()] == ['a2']
    assert reads.call_count == 2
    assert markers.call_count == 1


def test_v2_excludes_personas_and_keeps_reviews_separate(browse, monkeypatch):
    rows, _, _, _ = browse
    rows['a2']['capabilities'] = ['persona', 'chat']
    monkeypatch.setattr(apps_utils, 'get_apps_reviews', lambda ids: {'a1': {'reviewer': {'score': 5}}})
    api = FastAPI()
    api.include_router(apps_router.router)
    client = TestClient(api)
    for reviews, count in ((True, 1), (False, 0), (True, 1)):
        response = client.get('/v2/apps', params={'category': 'productivity', 'include_reviews': reviews})
        assert response.status_code == 200
        assert [(app['id'], app['rating_count']) for app in response.json()['data']] == [('a1', count)]


def test_cold_review_mode_after_missed_approval_reloads_source_catalog(browse, catalog, monkeypatch):
    rows, _, _, _ = browse
    assert len(apps_utils.get_approved_available_apps()) == 2
    stale = catalog[0].get(KEY)
    rows['new'] = _app('new')
    monkeypatch.setattr(apps_db, 'get_public_approved_apps_db', lambda: list(rows.values()))
    catalog_cache.delete_public_approved_apps_cache()  # no local pub/sub delivery
    # Another pod started filling the compressed entry before the approval.
    catalog_cache.set_public_approved_apps_cache(stale, 600, stale.generation)

    assert [app.id for app in apps_utils.get_approved_available_apps(True)] == ['a1', 'a2', 'new']
    assert catalog[0].get(KEY).generation == catalog_cache.public_catalog_generation()


def test_failed_generation_bump_retries_outside_writer_pool(browse, redis, monkeypatch):
    rows, _, _, _ = browse
    assert len(apps_utils.get_approved_available_apps()) == 2
    rows['a1']['private'] = True
    monkeypatch.setattr(apps_utils, 'account_deletion_blocks_user_work', lambda uid, *, fresh: False)
    with monkeypatch.context() as writer:
        exhausted = Mock()
        exhausted.pipeline.side_effect = ConnectionError('writer pool full')
        writer.setattr(redis_db, 'r', exhausted)
        writer.setattr(redis_db, 'create_bounded_redis_client', lambda timeout: redis)
        catalog_cache.delete_public_approved_apps_cache()

    # This reader received no pub/sub message.
    assert [app.id for app in apps_utils.get_approved_available_apps()] == ['a2']


def test_failed_invalidation_surfaces_and_still_drops_local_views(browse, catalog, redis, monkeypatch):
    apps_utils.get_approved_available_apps()
    apps_utils.get_approved_available_apps(True)
    monkeypatch.setattr(redis, 'pipeline', Mock(side_effect=ConnectionError('offline')))
    monkeypatch.setattr(redis_db, 'create_bounded_redis_client', lambda timeout: redis)
    with pytest.raises(ConnectionError, match='offline'):
        apps_utils.invalidate_approved_apps_cache()
    for key in [KEY, *apps_db.PUBLIC_APPROVED_APPS_REVIEW_KEYS]:
        assert catalog[0].get(key) is None
    apps_db.get_pubsub_manager().publish_invalidation.assert_called_once()


def test_retained_writer_reads_only_that_owner_even_after_cold_fill(browse, redis):
    _, _, markers, _ = browse
    root = fsr_read_cache._root('deletion_marker_cache', 'second')
    redis.sadd(root + ':writers', 'abandoned')
    assert len(apps_utils.get_approved_available_apps()) == 2
    markers.assert_called_once_with({'creator', 'second'})
    markers.reset_mock()
    markers.side_effect = lambda owners: owners - {'second'}
    for _ in range(2):
        assert [app.id for app in apps_utils.get_approved_available_apps()] == ['a1']
    assert [call.args for call in markers.call_args_list] == [({'second'},), ({'second'},)]


def test_owner_migration_rechecks_new_creator_even_after_partial_failure(browse, monkeypatch):
    rows, _, markers, _ = browse
    assert len(apps_utils.get_approved_available_apps()) == 2
    markers.side_effect = lambda owners: owners - {'new-owner'}

    def stream():
        yield Mock(id='a1')
        raise RuntimeError('interrupted')

    collection = Mock()
    collection.where.return_value.stream.return_value = stream()
    collection.document.return_value.update.side_effect = rows['a1'].update
    monkeypatch.setattr(apps_db, 'db', Mock(collection=Mock(return_value=collection)))
    with pytest.raises(RuntimeError, match='interrupted'):
        apps_db.migrate_app_owner_id_db('new-owner', 'creator')
    assert [app.id for app in apps_utils.get_approved_available_apps()] == ['a2']


def test_popular_write_changes_group_on_warm_view(browse, monkeypatch):
    rows, _, _, _ = browse
    monkeypatch.setattr(apps_router, 'has_valid_admin_key', lambda key: True)
    monkeypatch.setattr(
        apps_router, 'set_app_popular_if_active_db', lambda key, value: rows[key].update(is_popular=value) or True
    )
    monkeypatch.setattr(apps_router, 'invalidate_popular_apps_cache', Mock())
    monkeypatch.setattr(apps_router, 'delete_app_cache_by_id', Mock())
    api = FastAPI()
    api.include_router(apps_router.router)
    client = TestClient(api)
    assert client.get('/v2/apps').json()['groups'][0]['capability']['id'] == 'chat'
    apps_router.set_app_popular('a1', True, 'admin')
    group = client.get('/v2/apps').json()['groups'][0]
    assert group['capability']['id'] == 'popular'
    assert [app['id'] for app in group['data']] == ['a1']


def test_public_mcp_sign_in_changes_invalidate_after_commit(browse):
    rows, _, _, _ = browse
    rows['a1']['external_integration'] = {'mcp_oauth_tokens': {'access_token': 'old', 'refresh_token': 'refresh'}}
    path = ('plugins_data', 'a1')
    store = StrictFirestore({path: rows['a1']}, require_begun=True)

    def required():
        rows['a1'] = store.rows[path]
        return apps_utils.get_approved_available_apps()[0].external_integration.mcp_sign_in_required

    assert not required()
    assert apps_db.mark_mcp_sign_in_required('a1', 'creator', 'old', 'refresh', firestore_client=store)
    assert required()
    committed, _ = apps_db.commit_mcp_oauth_token_refresh(
        'a1', 'refresh', {'access_token': 'new'}, firestore_client=store
    )
    assert committed and not required()


def test_owner_edit_republishing_approved_private_app_invalidates_catalog(browse, monkeypatch):
    rows, _, _, _ = browse
    monkeypatch.setattr(apps_utils, 'account_deletion_blocks_user_work', lambda uid, *, fresh: False)
    monkeypatch.setattr(apps_router, 'delete_app_cache_by_id', Mock())
    rows['a1']['private'] = True
    assert [app.id for app in apps_utils.get_approved_available_apps()] == ['a2']
    before = dict(rows['a1'])
    rows['a1']['private'] = False
    apps_router._invalidate_catalog_update(before, {'id': 'a1', 'private': False})
    assert [app.id for app in apps_utils.get_approved_available_apps()] == ['a1', 'a2']
