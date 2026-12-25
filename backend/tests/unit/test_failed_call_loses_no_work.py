"""A call that failed must not be recorded as finished work.

Each case breaks one outside call and checks that the person's words, memories, tasks or
purchase are still there, or still queued, afterwards.
"""

import asyncio
import json
from collections import deque
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

import database.review_overlay_merge as review_overlay_merge
import database.x_posts as x_posts_db
import routers.integration as integration
import routers.payment as payment
import utils.conversations.memories as integration_memories
import utils.conversations.merge_conversations as merge
import utils.conversations.process_conversation as process_conversation
import utils.llm.knowledge_graph as kg
import utils.llm.memories as llm_memories
import utils.notifications as notifications
from models.integrations import ExternalIntegrationCreateMemory
from models.memory_contracts import MemoryExtractionError
from tests.unit.test_live_oversized_persist_recovery import _processor, _raw_segments, _run_until
from tests.unit.test_listen_runtime_regressions import _deletion_teardown_runtime, _runtime_for_periodic_usage
from utils import x_connector

UID = 'user-1'


# --- merging conversations -------------------------------------------------------------------


@pytest.fixture
def merging(monkeypatch):
    sources = {cid: {'id': cid, 'status': 'completed', 'started_at': None} for cid in ('c1', 'c2')}
    seen = SimpleNamespace(deleted=[], rolled_back=MagicMock(), completed=MagicMock())
    monkeypatch.setattr(merge.conversations_db, 'get_conversation', lambda uid, cid: sources.get(cid))
    monkeypatch.setattr(merge, '_collect_all_photos', lambda *_a: [])
    monkeypatch.setattr(merge, '_copy_audio_chunks_for_merge', lambda *_a, **_k: [])
    monkeypatch.setattr(merge, '_determine_visibility', lambda _c: 'private')
    monkeypatch.setattr(merge.lifecycle_service, 'create_processing_conversation', lambda *_a: True)
    monkeypatch.setattr(merge.lifecycle_service, 'processing_admission_guard', lambda *_a, **_k: nullcontext())
    monkeypatch.setattr(merge.lifecycle_service, 'complete', seen.completed)
    monkeypatch.setattr(merge.lifecycle_service.merge_jobs, 'checkpoint', lambda *_a: None)
    monkeypatch.setattr(merge, 'is_audio_merge_dispatch_enabled', lambda: False)
    monkeypatch.setattr(merge, 'canonical_intake_is_fenced', lambda: False)
    monkeypatch.setattr(merge, '_delete_conversation_and_related_data', lambda uid, cid, **_k: seen.deleted.append(cid))
    monkeypatch.setattr(merge, '_handle_merge_failure', seen.rolled_back)
    monkeypatch.setattr(review_overlay_merge, 'transfer', lambda *_a, **_k: True)
    monkeypatch.setattr(notifications, 'send_merge_completed_message', lambda *_a: None)
    monkeypatch.setattr(
        process_conversation, 'process_conversation', MagicMock(side_effect=RuntimeError('provider unavailable'))
    )
    return seen


def test_a_merge_whose_notes_fail_keeps_the_conversations_it_was_merging(merging):
    merge.perform_merge_async(UID, ['c1', 'c2'])

    assert merging.deleted == []
    merging.completed.assert_not_called()
    assert merging.rolled_back.call_args.kwargs['failure_phase'] is merge.MergeFailurePhase.BEFORE_SOURCE_DELETION


def test_a_durable_merge_whose_notes_fail_is_left_to_its_recovery(merging):
    assert merge.perform_merge_async(UID, ['c1', 'c2'], merge_job_id='job', merge_target_id='target') is False
    assert merging.deleted == []


# --- knowledge graph --------------------------------------------------------------------------


@pytest.fixture
def graph(monkeypatch):
    store = MagicMock()
    store.upsert_knowledge_node.side_effect = lambda _uid, node, **_k: node
    monkeypatch.setattr(kg, 'kg_db', store)
    monkeypatch.setattr(kg, 'track_usage', lambda *_a, **_k: nullcontext())
    monkeypatch.setattr(kg, 'require_generated_compute', lambda *_a: None)

    def rebuild(replies):
        def invoke(prompt):
            reply = next(value for text, value in replies.items() if text in prompt)
            if isinstance(reply, Exception):
                raise reply
            return SimpleNamespace(content=reply)

        monkeypatch.setattr(kg, 'get_llm', lambda _feature: SimpleNamespace(invoke=invoke))
        kg.rebuild_knowledge_graph(UID, [{'id': text, 'content': text} for text in replies])

    return SimpleNamespace(store=store, rebuild=rebuild)


NEO = json.dumps({'nodes': [{'label': 'Neo', 'node_type': 'person', 'aliases': []}], 'edges': []})


@pytest.mark.parametrize(
    'replies',
    [{'first memory': NEO, 'second memory': TimeoutError('no reply')}, {'first memory': 'not json'}],
    ids=['provider-down', 'nothing-readable'],
)
def test_a_rebuild_that_got_no_answer_keeps_the_stored_graph(graph, replies):
    with pytest.raises(RuntimeError):
        graph.rebuild(replies)
    graph.store.delete_knowledge_graph.assert_not_called()


def test_one_unreadable_reply_does_not_stop_the_whole_rebuild(graph):
    graph.rebuild({'first memory': NEO, 'second memory': 'not json'})
    graph.store.delete_knowledge_graph.assert_called_once()
    graph.store.upsert_knowledge_node.assert_called_once()


# --- memories from apps and X -----------------------------------------------------------------


@pytest.fixture
def provider_down(monkeypatch):
    """The real extractor, with the model call failing."""
    monkeypatch.setattr(llm_memories, 'get_prompt_memories', lambda _uid: ('Sam', ''))
    monkeypatch.setattr(llm_memories, '_get_language_instruction', lambda *_a: '')
    monkeypatch.setattr(llm_memories, 'current_date_for_uid', lambda _uid: '2026-01-01')
    monkeypatch.setattr(llm_memories, 'track_usage', lambda *_a: nullcontext())
    model = SimpleNamespace(invoke=MagicMock(side_effect=TimeoutError('no reply')))
    monkeypatch.setattr(llm_memories, 'get_llm', lambda *_a, **_k: model)


def test_an_app_is_told_to_resend_text_nobody_read(monkeypatch, provider_down):
    monkeypatch.setattr(integration, 'verify_api_key', lambda *_a: True)
    monkeypatch.setattr(integration, 'check_rate_limit_inline', lambda *_a: None)
    monkeypatch.setattr(integration.apps_db, 'get_app_by_id_db', lambda _id: {'id': 'app'})
    monkeypatch.setattr(integration.redis_db, 'get_enabled_apps', lambda _uid: ['app'])
    monkeypatch.setattr(integration.apps_utils, 'app_can_create_memories', lambda _app: True)
    monkeypatch.setattr(integration, 'record_product_event', MagicMock())
    monkeypatch.setattr(integration_memories.users_db, 'get_user_language_preference', lambda _uid: 'en')

    with pytest.raises(HTTPException) as error:
        integration.create_memories_via_integration(
            None, 'app', ExternalIntegrationCreateMemory(text='I moved to Lisbon'), UID, 'Bearer key'
        )
    assert error.value.status_code == 503
    integration.record_product_event.assert_not_called()


def test_x_posts_stay_pending_when_a_manual_sync_gets_no_extraction(monkeypatch, provider_down):
    mark = MagicMock()
    monkeypatch.setattr(x_connector.x_posts_db, 'mark_memory_extraction_completed', mark)

    assert x_connector._extract_and_index(UID, [{'id': '1', 'text': 'I moved to Lisbon'}]) == 0
    mark.assert_not_called()


def test_the_public_timeline_fallback_does_not_skip_older_unfetched_posts(monkeypatch):
    rows = {'100': {'fetched_from': 'oauth'}, '900': {'fetched_from': x_posts_db.SOURCE_PUBLIC_TIMELINE}, '50': {}}
    docs = [SimpleNamespace(id=key, to_dict=lambda row=row: row) for key, row in rows.items()]
    query = SimpleNamespace(where=lambda **_k: SimpleNamespace(stream=lambda: iter(docs)))
    monkeypatch.setattr(x_posts_db, '_posts_ref', lambda _uid: query)

    assert x_posts_db.get_newest_tweet_id(UID) == '100'


@pytest.mark.asyncio
async def test_a_fallback_sync_labels_the_posts_it_stored(monkeypatch):
    saved = []

    async def inline(_executor, func, *args, **kwargs):
        return func(*args, **kwargs)

    tweet = SimpleNamespace(id='900', text='hello', created_at='2026-01-01')
    monkeypatch.setattr(x_connector, 'run_blocking', inline)
    monkeypatch.setattr(x_connector, 'account_deletion_blocks_user_work', lambda _uid: False)
    monkeypatch.setattr(x_connector.users_db, 'get_integration', lambda *_a: {'handle': 'sam', 'x_user_id': '7'})
    monkeypatch.setattr(x_connector.users_db, 'set_integration', lambda *_a: None)
    monkeypatch.setattr(x_connector, 'get_valid_access_token', AsyncMock(return_value='token'))
    monkeypatch.setattr(x_connector, 'fetch_tweets', AsyncMock(side_effect=TimeoutError()))
    monkeypatch.setattr(x_connector.social, 'is_rapid_api_configured', lambda: True)
    monkeypatch.setattr(
        x_connector.social, 'get_twitter_timeline', AsyncMock(return_value=SimpleNamespace(timeline=[tweet]))
    )
    monkeypatch.setattr(x_connector.x_posts_db, 'get_newest_tweet_id', lambda _uid: '100')
    monkeypatch.setattr(x_connector.x_posts_db, 'save_x_posts', lambda _uid, posts: saved.extend(posts) or 1)
    monkeypatch.setattr(x_connector.x_posts_db, 'get_pending_memory_extraction_posts', lambda *_a: [])
    monkeypatch.setattr(x_connector.x_posts_db, 'count_x_posts', lambda _uid: 1)

    await x_connector.sync_x_for_user(UID)

    assert [(post['id'], post['fetched_from']) for post in saved] == [('900', x_posts_db.SOURCE_PUBLIC_TIMELINE)]


# --- memories of a settled conversation -------------------------------------------------------


@pytest.mark.parametrize('days_old, owed', [(0, True), (2, False)], ids=['tried-again', 'gives-up-after-a-day'])
def test_settled_enrichment_owes_memories_the_provider_never_gave(monkeypatch, days_old, owed):
    save_tasks = MagicMock()
    unavailable = SimpleNamespace(count=0, path='canonical', extractor_error=TimeoutError('no reply'))
    monkeypatch.setattr(process_conversation, '_extract_memories_inner', lambda *_a, **_k: unavailable)
    monkeypatch.setattr(process_conversation, 'no_side_calls', lambda _c: False)
    monkeypatch.setattr(process_conversation, 'exclude_from_derived', lambda *_a, **_k: False)
    monkeypatch.setattr(process_conversation, 'MemoryService', MagicMock())
    monkeypatch.setattr(process_conversation, 'serving_for', lambda *_a: False)
    monkeypatch.setattr(process_conversation.l1_admission, 'skip', lambda *_a: False)
    monkeypatch.setattr(process_conversation, '_sweep_owned_writer_mode', lambda _uid: None)
    monkeypatch.setattr(process_conversation, '_save_action_items', save_tasks)
    monkeypatch.setattr(process_conversation, 'save_structured_vector', lambda *_a: True)
    conversation = process_conversation.Conversation(
        id='c1',
        created_at=datetime.now(timezone.utc),
        started_at=None,
        finished_at=datetime.now(timezone.utc) - timedelta(days=days_old),
        structured={'title': 'Talk', 'overview': 'A talk'},
        transcript_segments=[],
    )

    with pytest.raises(MemoryExtractionError) if owed else nullcontext():
        process_conversation.apply_settled_enrichment(UID, conversation, people=[])
    save_tasks.assert_called_once()


# --- live words -------------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize('fault', ['raises', 'missing'])
async def test_live_words_survive_a_failed_read_of_their_conversation(monkeypatch, fault):
    persisted, reads = [], []

    async def update(_conversation, segments, *_args):
        persisted.append([segment.id for segment in segments])
        return SimpleNamespace(id='conversation-1'), [], []

    rollover = AsyncMock()
    processor, _state, clock = _processor(monkeypatch, segments=_raw_segments(3), update=update, rollover=rollover)

    async def read(_conversation_id):
        reads.append(clock[0])
        if len(reads) > 2:
            return {'transcript_segments': []}
        if fault == 'raises':
            raise TimeoutError('firestore did not answer')
        return None

    processor.cache = SimpleNamespace(get=read)
    processor.photo_buffer = deque()
    await _run_until(processor, clock, lambda: bool(persisted))

    assert persisted == [['segment-0', 'segment-1', 'segment-2']]
    assert rollover.await_count == (2 if fault == 'missing' else 0)


@pytest.mark.asyncio
@pytest.mark.parametrize('broken', ['_flush_usage', '_refresh_credits'])
async def test_a_failed_usage_write_does_not_end_the_recording(monkeypatch, broken):
    import routers.listen.runtime as runtime_module

    monkeypatch.setattr(runtime_module, 'FAIR_USE_ENABLED', False)
    runtime = _runtime_for_periodic_usage(tracking=False, exhausted=False)
    setattr(runtime, broken, AsyncMock(side_effect=TimeoutError('firestore did not answer')))

    await runtime._record_usage_periodically()

    getattr(runtime, broken).assert_awaited_once()


@pytest.mark.asyncio
async def test_a_failed_last_usage_write_still_finalizes_the_recording():
    async def call(fn, *_args, **_kwargs):
        return False

    request = SimpleNamespace(
        uid=UID,
        owner_persistence_blocked=asyncio.Event(),
        websocket=SimpleNamespace(client_state=None, close=AsyncMock()),
    )
    runtime = _deletion_teardown_runtime(request, call)
    runtime.is_multi_channel = True
    runtime._record_session_transcript_outcome = MagicMock()
    runtime._observe_pending_client_close = AsyncMock()
    runtime._flush_usage = AsyncMock(side_effect=TimeoutError('firestore did not answer'))

    await runtime._teardown_components()

    runtime.conversations.process_conversation.assert_awaited_once_with('conversation-1')


# --- a paid app -------------------------------------------------------------------------------


def test_a_renewal_that_could_not_be_stored_is_sent_again_by_stripe(monkeypatch):
    event = {'type': 'invoice.paid', 'data': {'object': {'subscription': 'sub_1'}}}
    subscription = {'id': 'sub_1', 'metadata': {'uid': UID, 'app_id': 'app'}}
    monkeypatch.setattr(payment.stripe_utils, 'parse_event', lambda *_a: event)
    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', staticmethod(lambda _id: subscription))
    monkeypatch.setattr(payment, 'paid_app', MagicMock(side_effect=ConnectionError('redis down')))

    async def body():
        return b'{}'

    with pytest.raises(HTTPException) as error:
        asyncio.run(payment.stripe_webhook(SimpleNamespace(body=body), 'sig'))
    assert error.value.status_code == 503
