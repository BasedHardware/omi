import asyncio
import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from config.end_checkpoint import UPLOAD_FIELD
from utils.conversations import end_checkpoint as checkpoint


@pytest.fixture(autouse=True)
def enable_checkpoints(monkeypatch):
    monkeypatch.setenv('END_CHECKPOINT_ENABLED', 'true')


def test_released_client_id_still_honors_the_server_kill_switch(monkeypatch):
    end_id = str(uuid4())
    assert checkpoint.identifier(None) is None
    assert checkpoint.identifier(end_id) == end_id
    monkeypatch.setenv('END_CHECKPOINT_ENABLED', 'false')
    assert checkpoint.identifier(end_id) is None


class Receipts:
    def __init__(self):
        self.data = {}

    async def get(self, key):
        return self.data.get(key)

    async def set(self, key, value, *, ex, nx=False):
        assert ex == 600
        if nx and key in self.data:
            return False
        self.data[key] = value
        return True


@pytest.fixture
def receipts(monkeypatch):
    from database import redis_db

    store = Receipts()
    monkeypatch.setattr(redis_db, 'get_async_redis_client', AsyncMock(return_value=store))
    return store


@pytest.mark.parametrize('http_first', [False, True])
@pytest.mark.asyncio
async def test_socket_commit_before_http_finalize(receipts, http_first):
    from routers.listen.end_checkpoint import drain

    uid, end_id = 'owner', str(uuid4())
    writes = []
    transcripts = SimpleNamespace(
        checkpoint_inflight={'word': 'original', 'other_word': 'other'}, segment_buffer=[], _v2_legacy_fallback=[]
    )

    async def provider():
        assert not writes
        transcripts.checkpoint_pending.remove('word')
        transcripts.checkpoint_commits += 1

    async def ack(frame):
        assert json.loads(await receipts.get(checkpoint.key(uid, end_id)))['segments'] == 1
        writes.append(frame)

    host = SimpleNamespace(
        request=SimpleNamespace(uid=uid, sample_rate=16000, websocket=SimpleNamespace(send_json=ack)),
        state=SimpleNamespace(current_conversation_id='original'),
        transcripts=transcripts,
        is_multi_channel=False,
    )
    receiver = SimpleNamespace(
        host=host,
        capture_timeline=SimpleNamespace(next_sample=32000),
        _checkpoint_cuts=[],
        _flush_stt_buffer=AsyncMock(),
        stt_socket=SimpleNamespace(checkpoint_flush=provider),
    )

    async def http():
        return await checkpoint.wait(uid, end_id, 'live')

    waiter = asyncio.create_task(http()) if http_first else None
    await asyncio.sleep(0)
    await drain(receiver, {'end_id': end_id}, bytearray())
    result = await waiter if waiter else await http()
    assert result == checkpoint.receipt('drained', 'original', 2, 1)
    assert writes == [dict(type='end_checkpoint_ack', end_id=end_id, status='drained')]
    assert receiver._end_checkpoint_owner == 'original'


@pytest.mark.asyncio
async def test_timeout_and_batch_pin_survive_rollover(receipts, monkeypatch):
    uid, end_id = 'owner', str(uuid4())
    monkeypatch.setattr(checkpoint, '_holds_speech', AsyncMock(return_value=True))
    receipts.data['users:owner:in_progress_memory_id'] = 'ending'
    assert await checkpoint.bind_batch_owner(uid, end_id) == 'ending'
    receipts.data['users:owner:in_progress_memory_id'] = 'successor'
    monkeypatch.setitem(checkpoint.WAIT_SECONDS, 'batch', 0.01)
    result = await checkpoint.wait(uid, end_id, 'batch')
    assert result == checkpoint.receipt('missing', 'ending', None, 0)


def test_finalize_can_proceed_when_the_checkpoint_stamp_is_unavailable(monkeypatch, caplog):
    def fail_stamp(*args):
        raise RuntimeError('Firestore unavailable')

    monkeypatch.setattr(checkpoint.conversations_db, 'update_conversation', fail_stamp)
    checkpoint.record_finalize(
        'owner', 'ending', checkpoint.receipt('drained', 'ending', 10, 1), datetime.fromtimestamp(10, timezone.utc)
    )
    assert 'event=end_checkpoint_stamp outcome=unavailable' in caplog.text
    assert 'pre_end_transcribed_share=1' not in caplog.text


def test_only_new_pre_end_speech_forces_a_rewrite(monkeypatch):
    at = datetime.fromtimestamp(10, timezone.utc)
    row = dict(end_checkpoint_at=at, status='completed', sync_content_revision=4)
    assert not checkpoint.late_tail_patch(row, [10.1], 4)
    row.update(checkpoint.late_tail_patch(row, [9.9], 4))
    assert checkpoint.owes_tail(row)
    monkeypatch.setenv('END_CHECKPOINT_ENABLED', 'false')
    assert not checkpoint.owes_tail(row)
    assert checkpoint.identifier(str(uuid4())) is None


def test_a_safety_copy_re_transcription_is_not_a_late_tail():
    # 2026-11-30 device run: after each End the phone's safety copies were transcribed again and merged
    # with slightly different wording; that repeated speech flagged a rewrite the summary did not need.
    at = datetime.fromtimestamp(100, timezone.utc)
    row = dict(end_checkpoint_at=at, status='completed', sync_content_revision=5)
    held = ['Okay, I just finished installing the new firmware update.', 'Anyways, here goes nothing.']
    repeat = ['Okay, I just finished installing the', 'new firmware update. Anyways here goes nothing']
    assert not checkpoint.late_tail_patch(row, [90.0, 95.0], 5, texts=repeat, existing_texts=held)
    tail = ['Anyways, here goes nothing.', 'And one more thing before the end.']
    assert checkpoint.late_tail_patch(row, [95.0, 99.0], 5, texts=tail, existing_texts=held) == {
        'end_tail_revision': 5,
        'end_tail_pending': False,
    }
    assert not checkpoint.late_tail_patch(
        row, [101.0], 5, texts=['said after the End'], existing_texts=held
    ), 'after the End is the next conversation, not a tail'


def test_batch_requires_commit_to_the_target(monkeypatch):
    from database import redis_db
    from unittest.mock import Mock

    client = Mock()
    monkeypatch.setattr(redis_db, 'request_deadline_redis_client', lambda: client)
    upload = {'end_checkpoint': {'end_id': str(uuid4()), 'end_through_s': 10}}
    job = dict(uid='owner', target_conversation_id='ending', **upload[UPLOAD_FIELD])
    result = dict(total_segments=1, failed_segments=0, errors=[], outcome='success')
    checkpoint.batch_completed(job, dict(result, updated_memories=['other']), 1)
    client.set.assert_not_called()
    checkpoint.batch_completed(job, dict(result, updated_memories=['ending']), 1)
    key, payload = client.set.call_args.args
    assert key == checkpoint.key('owner', job['end_id'])
    assert json.loads(payload) == checkpoint.receipt('drained', 'ending', 10, 1)


def test_provider_words_on_either_side_of_barrier_use_end_sample_owner():
    from routers.listen.receiver import ListenReceiver
    from unittest.mock import Mock

    receiver = object.__new__(ListenReceiver)
    state = SimpleNamespace(
        conversation_sample_ranges=[(0, 16000, 'old'), (16000, 32000, 'next')], current_conversation_id='next'
    )
    receiver.host = SimpleNamespace(state=state)
    receiver._checkpoint_observed = True
    receiver._checkpoint_cuts = [16000]
    receiver._filter_replayed_segments = lambda segments, provider: segments
    receiver._enqueue_stt_segments = Mock()
    words = [
        dict(text=name, _capture_start_sample=start, _capture_end_sample=end)
        for name, start, end in [('before', 14000, 16000), ('across', 15900, 16001), ('after', 16000, 16500)]
    ]
    receiver._enqueue_translated_segments(words)
    committed = receiver._enqueue_stt_segments.call_args.args[0]
    assert [s['_conversation_id'] for s in committed] == ['old', 'next', 'next']


@pytest.mark.asyncio
async def test_unconfirmed_provider_flush_returns_timeout_and_fences_next_audio(receipts):
    from routers.listen.end_checkpoint import drain

    owner, end_id = 'old', str(uuid4())
    transcripts = SimpleNamespace(checkpoint_inflight={}, segment_buffer=[], _v2_legacy_fallback=[])
    host = SimpleNamespace(
        request=SimpleNamespace(uid='u', sample_rate=16000, websocket=SimpleNamespace(send_json=AsyncMock())),
        state=SimpleNamespace(current_conversation_id=owner),
        transcripts=transcripts,
        is_multi_channel=False,
    )
    receiver = SimpleNamespace(
        host=host,
        capture_timeline=SimpleNamespace(next_sample=16000),
        _checkpoint_cuts=[],
        _flush_stt_buffer=AsyncMock(),
        stt_socket=SimpleNamespace(checkpoint_flush=AsyncMock(side_effect=TimeoutError)),
    )
    await drain(receiver, {'end_id': end_id}, bytearray())
    assert await checkpoint.wait('u', end_id, 'live') == checkpoint.receipt('timeout', owner, 1, 0)
    host.request.websocket.send_json.assert_awaited_once_with(
        {'type': 'end_checkpoint_ack', 'end_id': end_id, 'status': 'timeout'}
    )
    assert receiver._end_checkpoint_owner == owner


@pytest.mark.asyncio
async def test_batch_end_does_not_pin_a_speechless_in_progress_conversation(receipts, monkeypatch):
    # Device runs 2026-11-30: in batch mode the listen session's in-progress id named no conversation, or a
    # placeholder with no speech;
    # the upload created the real one, its receipt was refused, and the End waited its full 30 s.
    uid, end_id = 'owner', str(uuid4())
    receipts.data['users:owner:in_progress_memory_id'] = 'never-written'
    monkeypatch.setattr(checkpoint, '_holds_speech', AsyncMock(return_value=False))
    assert await checkpoint.bind_batch_owner(uid, end_id) is None
    assert checkpoint.key(uid, end_id) + ':owner' not in receipts.data
    # An explicitly named conversation is still pinned as before.
    assert await checkpoint.bind_batch_owner(uid, end_id, 'named') == 'named'


@pytest.mark.asyncio
async def test_a_placeholder_without_speech_does_not_count_as_holding_speech(monkeypatch):
    from database import conversations as conversations_db

    rows = {'placeholder': {'id': 'placeholder', 'transcript_segments': []}, 'spoken': {'transcript_segments': [{}]}}
    monkeypatch.setattr(conversations_db, 'get_conversation', lambda uid, cid: rows.get(cid))
    assert await checkpoint._holds_speech('owner', 'placeholder') is False
    assert await checkpoint._holds_speech('owner', 'missing') is False
    assert await checkpoint._holds_speech('owner', 'spoken') is True
