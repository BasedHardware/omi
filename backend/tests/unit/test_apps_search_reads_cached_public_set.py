"""GET /v2/apps/search must read the approved+public app set through the shared Redis cache.

Prod signature (api.omi.me load-balancer logs, 2026-08-18/19, image c5b0b5d): `?q=<term>` searches
ran p50 13.4s / p90 30.0s and 24 of 29 requests exceeded 5s, most terminating as 504 at the 30s
edge — app search was effectively unusable in the mobile Apps tab. `installed_apps=true` requests
served by the same branch (>30 enabled apps) carried the same tail; the `id in [...]` fast path
sat at p50 0.15s.

Root cause: `search_apps_db` streamed `approved==True AND private==False` from Firestore on every
request. That is 3,247 documents / ~25MB in prod. The marketplace list path
(`utils.apps.get_approved_available_apps`) already serves exactly those documents from a 10-minute
Redis cache; search was the one reader that bypassed it.

These tests drive the real route over HTTP with only the Firestore client and the Redis cache
helpers stubbed, so the router, `search_apps_db` and the cache read all execute.
"""

from __future__ import annotations

import os

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import pytest  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from database import apps as apps_db  # noqa: E402
from database.cache_manager import InMemoryCacheManager  # noqa: E402
from database.apps_catalog_cache import PUBLIC_APPROVED_APPS_COMPRESSED_CACHE_KEY as CATALOG_KEY  # noqa: E402
from utils import apps as apps_utils  # noqa: E402
from routers import apps as apps_mod  # noqa: E402

UID = 'uid-apps-search'


def _app_doc(app_id: str, name: str, **overrides):
    doc = {
        'id': app_id,
        'name': name,
        'category': 'productivity',
        'author': 'Someone',
        'description': f'{name} description',
        'image': 'http://img',
        'capabilities': ['chat'],
        'approved': True,
        'private': False,
        'uid': 'author-uid',
        # Excluded by App.reduce_dict — present on the Firestore document, absent from the cache.
        'chat_prompt': 'x' * 128,
        'memory_prompt': 'y' * 128,
    }
    doc.update(overrides)
    return doc


class _FakeDoc:
    def __init__(self, data):
        self._data = data

    def to_dict(self):
        return dict(self._data)


class _FakeQuery:
    def __init__(self, collection, docs):
        self._collection = collection
        self._docs = docs

    def stream(self):
        self._collection.streams += 1
        return [_FakeDoc(d) for d in self._docs]


class _FakeCollection:
    """Streams every seeded document; the point of the assertions is *whether* it is streamed."""

    def __init__(self, docs):
        self.docs = docs
        self.streams = 0

    def document(self, key):
        return key

    def where(self, filter=None):  # noqa: A002 - matches the firestore kwarg
        return _FakeQuery(self, self.docs)


class _FakeFirestore:
    def __init__(self, docs):
        self.collection_obj = _FakeCollection(docs)

    def get_all(self, refs):
        for row in reversed(self.collection_obj.docs):
            if row['id'] in refs:
                doc = _FakeDoc(row)
                doc.id = row['id']
                doc.exists = True
                yield doc

    def collection(self, _name):
        return self.collection_obj


@pytest.fixture
def env(monkeypatch):
    """Real router + real search_apps_db; only Firestore and the Redis cache are stubbed."""
    docs = [_app_doc('a1', 'Todoist'), _app_doc('a2', 'Grok'), _app_doc('a3', 'Calendar Sync')]
    monkeypatch.setattr(apps_utils, 'account_deletion_blocks_user_work', lambda uid, *, fresh: not fresh)
    firestore = _FakeFirestore(docs)
    cache: dict[str, object] = {}

    memory = InMemoryCacheManager()

    monkeypatch.setattr(apps_db, 'db', firestore)
    monkeypatch.setattr(apps_db, 'get_memory_cache', lambda: memory)
    monkeypatch.setattr(apps_db, 'public_catalog_generation', lambda: b'')
    monkeypatch.setattr(apps_db, 'get_public_approved_apps_cache', lambda generation: cache.get(CATALOG_KEY))
    monkeypatch.setattr(
        apps_db, 'set_public_approved_apps_cache', lambda data, ttl, generation: cache.__setitem__(CATALOG_KEY, data)
    )
    monkeypatch.setattr(apps_mod, 'get_enabled_apps', lambda uid: set())
    monkeypatch.setattr(apps_mod, 'get_apps_installs_count', lambda ids: {})
    monkeypatch.setattr(apps_mod, 'get_apps_reviews', lambda ids: {})

    app = FastAPI()
    app.include_router(apps_mod.router)
    app.dependency_overrides[apps_mod.auth.get_current_user_uid] = lambda: UID

    class Env:
        client = TestClient(app)

    Env.firestore = firestore
    Env.cache = cache
    Env.memory = memory
    Env.docs = docs
    return Env


def test_search_populates_the_shared_cache_on_a_cold_read(env):
    response = env.client.get('/v2/apps/search', params={'q': 'todoist', 'limit': 100})

    assert response.status_code == 200
    assert [a['id'] for a in response.json()['data']] == ['a1']
    assert env.firestore.collection_obj.streams == 1

    cached = env.cache[CATALOG_KEY]
    assert [a['id'] for a in cached] == ['a1', 'a2', 'a3']
    # Cached as reduced records, matching the marketplace list path.
    assert 'chat_prompt' not in cached[0]
    assert 'description' in cached[0]


def test_search_enriches_only_query_matches(env, monkeypatch):
    enrichment_ids = {}

    def installs(ids):
        enrichment_ids['installs'] = list(ids)
        return {'a1': 3}

    def reviews(ids):
        enrichment_ids['reviews'] = list(ids)
        return {}

    monkeypatch.setattr(apps_mod, 'get_apps_installs_count', installs)
    monkeypatch.setattr(apps_mod, 'get_apps_reviews', reviews)

    response = env.client.get('/v2/apps/search', params={'q': 'todoist', 'limit': 100})

    assert response.status_code == 200
    assert [a['id'] for a in response.json()['data']] == ['a1']
    assert enrichment_ids == {'installs': ['a1'], 'reviews': ['a1']}


def test_warm_cache_serves_search_without_streaming_the_collection(env):
    assert env.client.get('/v2/apps/search', params={'q': 'grok', 'limit': 100}).status_code == 200
    env.firestore.collection_obj.streams = 0

    response = env.client.get('/v2/apps/search', params={'q': 'grok', 'limit': 100})

    assert response.status_code == 200
    assert [a['id'] for a in response.json()['data']] == ['a2']
    # The regression: this is the read that cost 13s+ per request in prod.
    assert env.firestore.collection_obj.streams == 0


def test_default_browse_and_filters_are_served_from_the_cache(env):
    env.client.get('/v2/apps/search', params={'limit': 100})
    env.firestore.collection_obj.streams = 0

    browse = env.client.get('/v2/apps/search', params={'limit': 100})
    assert [a['id'] for a in browse.json()['data']] == ['a3', 'a2', 'a1']  # name_asc default

    matching = env.client.get('/v2/apps/search', params={'category': 'productivity', 'limit': 100})
    assert [a['id'] for a in matching.json()['data']] == ['a3', 'a2', 'a1']
    other = env.client.get('/v2/apps/search', params={'category': 'entertainment', 'limit': 100})
    assert other.json()['data'] == []

    has_cap = env.client.get('/v2/apps/search', params={'capability': 'chat', 'limit': 100})
    assert len(has_cap.json()['data']) == 3
    no_cap = env.client.get('/v2/apps/search', params={'capability': 'persona', 'limit': 100})
    assert no_cap.json()['data'] == []

    assert env.firestore.collection_obj.streams == 0


def test_redis_warm_cache_serves_a_fresh_process_without_streaming(env):
    """Another instance (empty process cache) reads the compressed Redis copy, not Firestore."""
    assert env.client.get('/v2/apps/search', params={'q': 'grok', 'limit': 100}).status_code == 200
    env.memory.clear()
    env.firestore.collection_obj.streams = 0

    response = env.client.get('/v2/apps/search', params={'q': 'calendar', 'limit': 100})

    assert [a['id'] for a in response.json()['data']] == ['a3']
    assert env.firestore.collection_obj.streams == 0


def test_search_annotations_never_leak_into_the_shared_catalog(env):
    """The router writes per-user fields (enabled, installs, ratings) onto the records it is handed."""
    env.client.get('/v2/apps/search', params={'limit': 100})

    shared = apps_db.get_public_approved_apps_cached_db()

    assert [a['id'] for a in shared] == ['a1', 'a2', 'a3']
    for record in shared:
        assert not {'enabled', 'installs', 'rating_avg', 'rating_count'} & set(record)


def test_my_apps_still_reads_firestore(env):
    """Private/unapproved records are not in the public cache — that branch must keep querying."""
    env.client.get('/v2/apps/search', params={'limit': 100})  # warm the cache
    env.firestore.collection_obj.streams = 0

    response = env.client.get('/v2/apps/search', params={'my_apps': 'true', 'limit': 100})

    assert response.status_code == 200
    assert env.firestore.collection_obj.streams == 1


def test_installed_apps_under_the_in_limit_still_reads_firestore(env, monkeypatch):
    monkeypatch.setattr(apps_mod, 'get_enabled_apps', lambda uid: {'a1'})
    env.client.get('/v2/apps/search', params={'limit': 100})  # warm the cache
    env.firestore.collection_obj.streams = 0

    response = env.client.get('/v2/apps/search', params={'installed_apps': 'true', 'limit': 100})

    assert response.status_code == 200
    assert env.firestore.collection_obj.streams == 0


def test_installed_apps_over_the_in_limit_reads_current_parents(env, monkeypatch):
    """Batch reads do not need a public or owner stream."""
    enabled = {'a1', 'a2'} | {f'x{i}' for i in range(30)}
    monkeypatch.setattr(apps_mod, 'get_enabled_apps', lambda uid: enabled)
    env.client.get('/v2/apps/search', params={'limit': 100})  # warm the cache
    env.firestore.collection_obj.streams = 0

    response = env.client.get('/v2/apps/search', params={'installed_apps': 'true', 'limit': 100})

    assert response.status_code == 200
    assert sorted(a['id'] for a in response.json()['data']) == ['a1', 'a2']
    assert env.firestore.collection_obj.streams == 0


def test_installed_apps_over_the_in_limit_applies_category_and_capability_filters(env, monkeypatch):
    """>30 enabled ids must not re-insert or leak user_apps that fail category/capability filters."""
    enabled = {'a1', 'a2', 'priv1'} | {f'x{i}' for i in range(30)}
    monkeypatch.setattr(apps_mod, 'get_enabled_apps', lambda uid: enabled)
    env.client.get('/v2/apps/search', params={'limit': 100})  # warm the cache WITHOUT priv1
    # The enabled parent must be found even though it is missing from the warm public index.
    env.docs.append(
        _app_doc(
            'priv1', 'Private Entertainment', category='entertainment', capabilities=['memories'], private=True, uid=UID
        )
    )

    by_cat = env.client.get(
        '/v2/apps/search', params={'installed_apps': 'true', 'category': 'entertainment', 'limit': 100}
    )
    assert by_cat.status_code == 200
    assert [a['id'] for a in by_cat.json()['data']] == ['priv1']

    by_cap = env.client.get(
        '/v2/apps/search', params={'installed_apps': 'true', 'capability': 'memories', 'limit': 100}
    )
    assert by_cap.status_code == 200
    assert [a['id'] for a in by_cap.json()['data']] == ['priv1']


def test_my_apps_with_null_capabilities_does_not_crash_on_capability_filter(env):
    """A user app record with explicit capabilities=None must not raise TypeError when capability filter is active."""
    env.docs.append(_app_doc('nullcap', 'Draft Null Cap', capabilities=None, uid=UID))
    response = env.client.get('/v2/apps/search', params={'my_apps': 'true', 'capability': 'chat', 'limit': 100})
    assert response.status_code == 200  # the null record must not 500 the capability filter
    ids = [a['id'] for a in response.json()['data']]
    # The guard's effect: an explicit capabilities=None record is dropped, not compared (`x in None`).
    assert 'nullcap' not in ids
    assert 'a1' in ids


def test_installed_apps_includes_persona_apps_for_the_chat_picker(env, monkeypatch):
    """The mobile chat picker loads installed apps from /v2/apps/search.

    Browse/search hides personas (they are private chat identities, not catalog
    listings), but an installed persona must reappear in the installed read or
    the picker silently loses it after restart/refresh.
    """
    # Seed the persona before any read so it is part of the cached public set.
    env.docs.append(_app_doc('a4', 'Friend Persona', capabilities=['persona'], chat_prompt='be a friend'))
    monkeypatch.setattr(apps_mod, 'get_enabled_apps', lambda uid: {'a1', 'a4'})

    browse = env.client.get('/v2/apps/search', params={'limit': 100})
    assert 'a4' not in [a['id'] for a in browse.json()['data']]

    installed = env.client.get('/v2/apps/search', params={'installed_apps': 'true', 'limit': 100})
    ids = [a['id'] for a in installed.json()['data']]
    assert 'a4' in ids
    assert 'a1' in ids


def test_warm_search_page_rebuilds_from_current_parents(env):
    assert len(env.client.get('/v2/apps/search').json()['data']) == 3
    env.docs[0]['private'] = True
    env.docs[1].update(name='Updated', description='New description')
    env.docs.pop()
    result = env.client.get('/v2/apps/search').json()
    assert [(app['id'], app['name']) for app in result['data']] == [('a2', 'Updated')]
    assert result['pagination']['total'] == 1
    assert env.client.get('/v2/apps/search', params={'q': 'grok'}).json()['pagination']['total'] == 0
