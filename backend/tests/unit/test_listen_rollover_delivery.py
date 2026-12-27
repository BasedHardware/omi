"""Exercise the socket boundary with committed Firestore writes and delayed replies."""

import asyncio
import os
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from google.cloud.firestore import Client

from database import conversations as db
from routers.listen import transcripts
from routers.listen.conversations import ConversationLifecycleAction, LiveConversationController, _LifecyclePlan
from tests.unit.test_audio_timeline_round3 import T0, UID, _processor, _v2_segment

pytestmark = pytest.mark.asyncio


@pytest.fixture
def session(monkeypatch):
    if os.environ.get('FIRESTORE_EMULATOR_HOST', '').rpartition(':')[0] not in ('127.0.0.1', 'localhost', '[::1]'):
        pytest.skip('requires a loopback Firestore emulator')
    client = Client(project='demo-listen-' + uuid4().hex[:12])
    rows = client.collection('users').document(UID).collection('conversations')
    for cid in ('first', 'next'):
        start = datetime.fromtimestamp(T0, timezone.utc)
        rows.document(cid).set(
            dict(
                id=cid,
                status='in_progress',
                created_at=start,
                started_at=start,
                finished_at=start,
                structured={},
                transcript_segments=[],
                audio_timeline={'version': 2},
            )
        )
    processor, sent = _processor(monkeypatch, client, current='first')
    processor.host.state.capture_timeline_v2 = True
    processor.cache.loader = processor._load_conversation
    monkeypatch.setattr(db, 'invalidate_people_stats_cache', lambda uid: None)

    async def call(fn, *args, **kwargs):
        if fn is db.sync_conversation_search_index_public:
            return
        if fn is db.get_conversation:
            return db.prepare_conversation_for_read(rows.document(args[1]).get().to_dict(), UID)
        assert fn is db.update_conversation_segments
        return fn(*args, **kwargs)

    processor.host.persistence.call = call
    yield processor, sent
    client.close()


async def test_late_write_preserves_current_words_for_translation(session, monkeypatch):
    processor, sent = session
    processor.host.state.current_conversation_id = 'next'
    await processor._process_v2_batches([_v2_segment('new', T0 + 2, T0 + 3, 'next', text='next')], [], {})
    await processor._process_v2_batches([_v2_segment('old', T0, T0 + 1, 'first')], [], {})
    assert len(sent) == 1
    processor.host.translation_language = 'es'
    processor.translation_lock = asyncio.Lock()
    monkeypatch.setattr(transcripts, 'resolve_ondemand_config', lambda: SimpleNamespace(gate_enabled=False))
    assert await processor._on_translation_ready('new', 'siguiente', 'en', 'next')
    current = await processor._load_conversation('next')
    assert current['transcript_segments'][0]['translations'][0]['text'] == 'siguiente'


@pytest.mark.parametrize('switch_at', ['read', 'notify', None])
async def test_completed_poll_does_not_roll_over_a_successor(session, monkeypatch, switch_at):
    processor, _ = session
    host = processor.host
    host.conversation_creation_timeout = 120
    controller = LiveConversationController(host)
    monkeypatch.setenv('LISTEN_LIFECYCLE_EPOCH', 'off')
    row = db.get_firestore_client().collection('users').document(UID).collection('conversations').document('first')
    row.update({'status': 'completed'})
    call = host.persistence.call

    async def read(fn, *args, **kwargs):
        result = await call(fn, *args, **kwargs)
        if switch_at == 'read':
            await controller._switch_recording('next')
        return result

    async def notify(cid):
        if switch_at == 'notify':
            await controller._switch_recording('next')

    async def create(*, rollover):
        assert rollover
        await controller._switch_recording('third')

    host.persistence.call = read
    controller._notify_recording_close = notify
    controller.create_new_in_progress_conversation = create
    assert await controller._lifecycle_iteration('first')
    assert host.state.current_conversation_id == ('next' if switch_at else 'third')


async def test_silence_finalization_does_not_roll_over_a_successor(session, monkeypatch):
    processor, _ = session
    host = processor.host
    host.transcripts = processor
    host.conversation_creation_timeout = 120
    controller = LiveConversationController(host)
    monkeypatch.setenv('LISTEN_LIFECYCLE_EPOCH', 'off')

    async def finalize(process, cid, *, stage):
        assert stage == 'lifecycle_rollover' and cid == 'first'
        await controller._switch_recording('next')

    controller._finalize_isolated = finalize
    controller.create_new_in_progress_conversation = AsyncMock()
    assert await controller._lifecycle_iteration('first')
    assert host.state.current_conversation_id == 'next'
    controller.create_new_in_progress_conversation.assert_not_awaited()


async def test_switch_during_close_still_finishes_previous_recording(session):
    processor, _ = session
    host = processor.host
    host.transcripts = processor
    host.conversation_creation_timeout = 120
    controller = LiveConversationController(host)

    async def notify(cid):
        assert cid == 'first'
        await controller._switch_recording('next')

    controller._notify_recording_close = notify
    controller._finalize_isolated = AsyncMock()
    controller.create_new_in_progress_conversation = AsyncMock()
    plan = _LifecyclePlan(ConversationLifecycleAction.process_and_create_new, {}, notify_close=True)
    assert await controller._lifecycle_act('first', plan)
    controller._finalize_isolated.assert_awaited_once_with(
        controller.process_conversation, 'first', stage='lifecycle_rollover'
    )
    assert host.state.current_conversation_id == 'next'
    controller.create_new_in_progress_conversation.assert_not_awaited()
