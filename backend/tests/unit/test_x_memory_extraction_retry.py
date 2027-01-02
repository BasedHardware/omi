"""Durability contracts for X raw-source memory extraction."""

from __future__ import annotations

import os
from unittest.mock import Mock

import fakeredis
import pytest
from fastapi import HTTPException

os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

from models.memories import Memory, MemoryCategory
from models.memory_contracts import MemoryExtractionError
from tests.support.account_deletion_store import store  # noqa: F401
from utils import x_connector
from utils.memory.promotion_flex import PromotionFlexDeferred


async def _inline_run_blocking(_executor, func, *args, **kwargs):
    return func(*args, **kwargs)


@pytest.fixture
def pending_sync(monkeypatch):
    post = {'id': 'post-1', 'text': 'I prefer tea', 'created_at': '2026-07-14T00:00:00Z', 'kind': 'tweet'}
    saved_counts = iter([1, 0])
    integration_updates = []

    monkeypatch.setattr(x_connector.redis_db, 'r', fakeredis.FakeRedis())
    monkeypatch.setattr(x_connector, 'run_blocking', _inline_run_blocking)
    monkeypatch.setattr(
        x_connector.users_db, 'get_integration', lambda *args: {'x_user_id': 'x-user', 'connected': True}
    )
    monkeypatch.setattr(
        x_connector.users_db,
        'set_integration',
        lambda _uid, _key, payload, **_: integration_updates.append(payload),
    )
    monkeypatch.setattr(x_connector.x_posts_db, 'get_newest_tweet_id', lambda _uid: None)
    monkeypatch.setattr(x_connector.x_posts_db, 'save_x_posts', lambda _uid, _posts: next(saved_counts))
    monkeypatch.setattr(
        x_connector.x_posts_db,
        'get_pending_memory_extraction_posts',
        lambda _uid, _limit: [post],
    )
    monkeypatch.setattr(x_connector.x_posts_db, 'count_x_posts', lambda _uid: 1)
    monkeypatch.setattr(x_connector, 'upsert_x_post_vectors_batch', lambda *args: None)
    monkeypatch.setattr(x_connector, 'get_valid_access_token', lambda _uid: _async_value('token'))
    monkeypatch.setattr(x_connector, 'fetch_tweets', lambda *args: _async_value(([post], None)))
    monkeypatch.setattr(x_connector, 'fetch_bookmarks', lambda *args: _async_value(([], None)))

    return post, integration_updates


def test_disconnect_stops_ingestion_before_deleting_vectors_and_marks_pending_on_failure(store, monkeypatch):
    key = ('users', 'uid-1', 'integrations', 'x')
    store.rows[key] = {'connected': True, 'connection_generation': 2}
    events = []
    real_run_transactional = x_connector.run_transactional
    real_set_integration = x_connector.users_db.set_integration

    def tracked_run_transactional(client, fn, **kwargs):
        result = real_run_transactional(client, fn, **kwargs)
        events.append(('clear_transaction', dict(store.rows[key])))
        return result

    def tracked_set_integration(uid, integration_key, payload, **kwargs):
        events.append(('set_integration', dict(payload)))
        return real_set_integration(uid, integration_key, payload, **kwargs)

    def unregister(_uid):
        events.append(('unregister', _uid))

    delete = Mock(side_effect=[TimeoutError(), None])

    def delete_vectors(uid):
        events.append(('delete_x_post_vectors', uid))
        return delete(uid)

    monkeypatch.setattr(x_connector, 'get_firestore_client', lambda: store)
    monkeypatch.setattr(x_connector, 'run_transactional', tracked_run_transactional)
    monkeypatch.setattr(x_connector.users_db, 'set_integration', tracked_set_integration)
    monkeypatch.setattr(x_connector, '_unregister_user', unregister)
    monkeypatch.setattr(x_connector, 'delete_x_post_vectors', delete_vectors)

    # First disconnect: Pinecone fails, yet ingestion is stopped immediately and cleanup stays pending.
    x_connector.disconnect('uid-1')
    assert [name for name, _ in events] == [
        'clear_transaction',
        'unregister',
        'delete_x_post_vectors',
    ]
    assert store.rows[key]['connected'] is False
    assert store.rows[key]['syncing'] is False
    assert store.rows[key]['connection_generation'] == 3
    assert store.rows[key]['ns_x_cleanup_pending'] is True

    # Retry disconnect: cleanup succeeds and clears the pending marker.
    events.clear()
    x_connector.disconnect('uid-1')
    assert events[-2:] == [
        ('delete_x_post_vectors', 'uid-1'),
        ('set_integration', {'ns_x_cleanup_pending': False}),
    ]
    assert store.rows[key]['ns_x_cleanup_pending'] is False
    assert store.rows[key]['connection_generation'] == 4


@pytest.mark.anyio
async def test_inflight_sync_repurges_vectors_if_disconnect_races_with_upsert(monkeypatch, pending_sync):
    state = {'connected': True, 'x_user_id': 'x-user', 'connection_generation': 1}
    monkeypatch.setattr(x_connector.users_db, 'get_integration', lambda *_a: dict(state))
    delete_mock = Mock()
    monkeypatch.setattr(x_connector, 'delete_x_post_vectors', delete_mock)

    def racing_upsert(uid, chunk):
        # Simulate disconnect completing while the upsert RPC is in flight.
        state['connected'] = False
        state['connection_generation'] = 2
        state['ns_x_cleanup_pending'] = True
        return len(chunk)

    extract_mock = Mock()
    monkeypatch.setattr(x_connector, 'upsert_x_post_vectors_batch', racing_upsert)
    monkeypatch.setattr(x_connector, '_extract_and_index', extract_mock)

    result = await x_connector.sync_x_for_user('uid-1')
    assert result['skipped'] == 'disconnected'
    delete_mock.assert_called_once_with('uid-1')
    extract_mock.assert_not_called()


@pytest.mark.anyio
async def test_inflight_sync_skips_upsert_when_disconnected_before_chunk(monkeypatch, pending_sync):
    active = {'connected': True, 'x_user_id': 'x-user', 'connection_generation': 1}
    reads = iter([active, active, active])
    monkeypatch.setattr(
        x_connector.users_db,
        'get_integration',
        lambda *_a: next(reads, {'connected': False, 'connection_generation': 2}),
    )
    upsert_mock = Mock()
    delete_mock = Mock()
    extract_mock = Mock()
    monkeypatch.setattr(x_connector, 'upsert_x_post_vectors_batch', upsert_mock)
    monkeypatch.setattr(x_connector, 'delete_x_post_vectors', delete_mock)
    monkeypatch.setattr(x_connector, '_extract_and_index', extract_mock)

    result = await x_connector.sync_x_for_user('uid-1')
    assert result['skipped'] == 'disconnected'
    upsert_mock.assert_not_called()
    delete_mock.assert_not_called()
    extract_mock.assert_not_called()


@pytest.mark.anyio
@pytest.mark.parametrize('recovers', [False, True])
async def test_only_the_failed_x_chunk_retries_once(monkeypatch, pending_sync, caplog, recovers):
    post, _ = pending_sync
    posts = [dict(post, id=str(i)) for i in range(101)]
    index = Mock(side_effect=[TimeoutError(), 100 if recovers else TimeoutError(), 1])
    monkeypatch.setattr(x_connector.x_posts_db, 'get_pending_memory_extraction_posts', lambda *a: posts)
    monkeypatch.setattr(x_connector, 'upsert_x_post_vectors_batch', index)
    monkeypatch.setattr(x_connector, '_extract_and_index', lambda *a: 0)
    await x_connector.sync_x_for_user('uid-1')

    first, retry, last = index.call_args_list
    assert first == retry and len(first.args[1]) == 100
    assert [item['post_id'] for item in last.args[1]] == ['100']
    assert caplog.text.count('failed to index x_posts chunk') == (0 if recovers else 1)


@pytest.mark.anyio
async def test_sync_retries_pending_raw_posts_when_a_prior_canonical_write_failed(monkeypatch, pending_sync):
    """Raw dedupe cannot hide a source whose prior memory write failed."""
    post, integration_updates = pending_sync
    extraction_calls = []

    def extract(_uid, posts):
        extraction_calls.append(posts)
        if len(extraction_calls) == 1:
            raise HTTPException(status_code=503, detail='canonical write unavailable')
        return 1

    monkeypatch.setattr(x_connector, '_extract_and_index', extract)

    with pytest.raises(HTTPException, match='canonical write unavailable'):
        await x_connector.sync_x_for_user('uid-1')
    result = await x_connector.sync_x_for_user('uid-1')

    assert extraction_calls == [[post], [post]]
    assert result['new_posts'] == 0
    assert result['memories_created'] == 1
    assert integration_updates[-1]['memory_count'] == 1


@pytest.fixture
def failed_extraction(monkeypatch):
    monkeypatch.setattr(x_connector.x_posts_db, 'record_memory_extraction_failure', Mock())
    extract = Mock(side_effect=MemoryExtractionError('external_text_memory_extractor'))
    ack = Mock()
    monkeypatch.setattr(x_connector, 'extract_memories_from_text', extract)
    monkeypatch.setattr(x_connector.x_posts_db, 'mark_memory_extraction_completed', ack)
    return extract, ack


def test_default_extractor_failure_leaves_post_pending(failed_extraction):
    extract, ack = failed_extraction
    post = {'id': 'post-1', 'text': 'I prefer tea', 'kind': 'tweet'}
    assert x_connector._extract_and_index('uid-1', [post]) == 0
    extract.assert_called_once()
    assert extract.call_args.kwargs == {'strict': True, 'llm': None}
    ack.assert_not_called()


@pytest.mark.anyio
async def test_sync_without_flex_leaves_failed_extraction_pending(pending_sync, failed_extraction):
    extract, ack = failed_extraction
    result = await x_connector.sync_x_for_user('uid-1', background_flex=None)
    assert result['memories_created'] == 0
    extract.assert_called_once()
    assert extract.call_args.kwargs == {'strict': True, 'llm': None}
    ack.assert_not_called()


def test_pending_x_source_is_acknowledged_only_after_memory_writes_succeed(monkeypatch):
    post = {'id': 'post-1', 'text': 'I prefer tea', 'created_at': '2026-07-14T00:00:00Z', 'kind': 'tweet'}
    acknowledgements = []
    memory = Memory(content='User prefers tea', category=MemoryCategory.interesting)

    monkeypatch.setattr(x_connector, 'extract_memories_from_text', lambda *args, **kwargs: [memory])
    monkeypatch.setattr(
        x_connector.x_posts_db,
        'mark_memory_extraction_completed',
        lambda uid, post_ids: acknowledgements.append((uid, post_ids)),
    )

    class FailingMemoryService:
        def __init__(self, **_kwargs):
            pass

        def create_external_memory_batch(self, *_args, **_kwargs):
            raise HTTPException(status_code=503, detail='canonical write unavailable')

    monkeypatch.setattr(x_connector, 'MemoryService', FailingMemoryService)

    with pytest.raises(HTTPException, match='canonical write unavailable'):
        x_connector._extract_and_index('uid-1', [post])

    assert acknowledgements == []

    monkeypatch.setattr(x_connector, 'extract_memories_from_text', lambda *args, **kwargs: [])
    assert x_connector._extract_and_index('uid-1', [post]) == 0
    assert acknowledgements == [('uid-1', ['post-1'])]


def test_scheduled_flex_extraction_is_strict_and_fenced_before_acknowledgement(monkeypatch):
    post = {'id': 'post-1', 'text': 'I prefer tea', 'created_at': '2026-07-14T00:00:00Z', 'kind': 'tweet'}
    model = object()
    events = []

    def extract(*_args, **kwargs):
        events.append(('extract', kwargs))
        return []

    monkeypatch.setattr(x_connector, 'extract_memories_from_text', extract)
    monkeypatch.setattr(
        x_connector.x_posts_db,
        'mark_memory_extraction_completed',
        lambda _uid, _post_ids: events.append(('ack', None)),
    )

    assert (
        x_connector._extract_and_index(
            'uid-1',
            [post],
            llm=model,
            result_guard=lambda: events.append(('guard', None)),
        )
        == 0
    )
    assert events == [
        ('extract', {'strict': True, 'llm': model}),
        ('guard', None),
        ('ack', None),
    ]


def test_scheduled_x_flex_deferral_remains_pending_without_acknowledgement(monkeypatch):
    post = {'id': 'post-1', 'text': 'I prefer tea', 'created_at': '2026-07-14T00:00:00Z', 'kind': 'tweet'}
    acknowledgements = []
    monkeypatch.setattr(
        x_connector,
        'extract_memories_from_text',
        lambda *_args, **_kwargs: (_ for _ in ()).throw(PromotionFlexDeferred('capacity')),
    )
    monkeypatch.setattr(
        x_connector.x_posts_db,
        'mark_memory_extraction_completed',
        lambda uid, post_ids: acknowledgements.append((uid, post_ids)),
    )

    with pytest.raises(PromotionFlexDeferred, match='capacity'):
        x_connector._extract_and_index('uid-1', [post], llm=object())

    assert acknowledgements == []


@pytest.mark.anyio
async def test_scheduled_x_job_routes_every_user_through_one_flex_run(monkeypatch):
    class RegistryDocument:
        def __init__(self, uid):
            self.id = uid

    class RegistryCollection:
        def stream(self):
            return [RegistryDocument('uid-1'), RegistryDocument('uid-2')]

    class RegistryDatabase:
        def collection(self, _name):
            return RegistryCollection()

    router = object()
    router_construction = []
    sync_calls = []

    def build_router(*, db_client, started_at):
        router_construction.append((db_client, started_at))
        return router

    async def sync_user(uid, *, background_flex):
        sync_calls.append((uid, background_flex))
        if uid == 'uid-2':
            raise PromotionFlexDeferred('capacity')
        return {'success': True, 'new_posts': 3}

    async def no_sleep(_seconds):
        return None

    registry_db = RegistryDatabase()
    monkeypatch.setattr(x_connector, 'db', registry_db)
    monkeypatch.setattr(x_connector, 'PromotionFlexRunRouter', build_router)
    monkeypatch.setattr(x_connector, 'sync_x_for_user', sync_user)
    monkeypatch.setattr(x_connector.asyncio, 'sleep', no_sleep)

    summary = await x_connector.run_x_sync_job(job_started_at=123.0)

    assert router_construction == [(registry_db, 123.0)]
    assert sync_calls == [('uid-1', router), ('uid-2', router)]
    assert summary == {'users': 2, 'synced': 1, 'new_posts': 3, 'failed': 0, 'skipped': 0, 'errors': []}


def test_provider_5xx_skips_only_the_failed_chunk_and_leaves_it_pending(monkeypatch):
    """A strict provider 5xx on one chunk cannot starve the batches behind it in the same cycle, and the failed chunk stays pending for the next sync."""
    first_post = {'id': 'post-1', 'text': 'I prefer tea', 'created_at': '2026-07-14T00:00:00Z', 'kind': 'tweet'}
    second_post = {'id': 'post-2', 'text': 'Second batch', 'created_at': '2026-07-14T00:00:00Z', 'kind': 'tweet'}

    calls = []
    acknowledgements = []
    created_batches = []
    recorded = []

    monkeypatch.setattr(x_connector.x_posts_db, 'record_memory_extraction_failure', Mock())

    def extract(*_args, **_kwargs):
        chunk_text = _args[1]
        calls.append(chunk_text)
        if 'I prefer tea' in chunk_text:
            raise MemoryExtractionError('external_text_memory_extractor')
        return [Memory(content='Second batch memory', category=MemoryCategory.interesting)]

    class RecordingMemoryService:
        def __init__(self, **_kwargs):
            pass

        def create_external_memory_batch(self, _uid, memory_dbs, **_kwargs):
            created_batches.append(memory_dbs)

    monkeypatch.setattr(x_connector, 'MEMORY_BATCH_CHARS', 10)
    monkeypatch.setattr(x_connector, 'extract_memories_from_text', extract)
    monkeypatch.setattr(x_connector, 'MemoryService', RecordingMemoryService)
    monkeypatch.setattr(x_connector, 'capture_memory_write', lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        x_connector.x_posts_db,
        'mark_memory_extraction_completed',
        lambda _uid, post_ids: acknowledgements.append(post_ids),
    )
    monkeypatch.setattr(x_connector, 'record_fallback', lambda **kwargs: recorded.append(kwargs))

    total = x_connector._extract_and_index('uid-1', [first_post, second_post], llm=object())

    assert total == 1
    assert len(calls) == 2, 'a 5xx chunk must not starve the batches behind it in the same cycle'
    assert acknowledgements == [['post-2']], 'the failed chunk stays pending for the next sync'
    assert len(created_batches) == 1 and len(created_batches[0]) == 1
    assert recorded and recorded[0]['reason'] == 'provider_5xx'
    assert recorded[0]['to_mode'] == 'chunk_deferred'
    assert recorded[0]['outcome'] == 'degraded'


async def _async_value(value):
    return value
