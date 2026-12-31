"""Bound the single Listen writer's fallback pacing without wall-clock timing assertions."""

import asyncio
from datetime import datetime, timezone
from itertools import groupby
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from database import conversations as db
from models.conversation_photo import ConversationPhoto
from routers.listen import transcripts
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_audio_timeline_round3 import T0, UID, _processor, _seed_row, _v2_segment


@pytest.fixture
def drain(monkeypatch):
    store = StrictFirestore()
    row = _seed_row(store, 'current', started_at=datetime.fromtimestamp(T0, tz=timezone.utc))
    processor, _ = _processor(monkeypatch, store, current='current')
    host = processor.host
    host.state.active = False
    host.state.capture_timeline_v2 = True
    host.request.owner_persistence_blocked = asyncio.Event()
    host.wait = AsyncMock(return_value=True)
    host.speakers.tasks = []
    host.speakers.drain = AsyncMock()
    processor.flush_speaker_assignments = AsyncMock()
    processor._legacy_retry_until = 0.0
    monkeypatch.setattr(transcripts, 'record_fallback', lambda **kwargs: None)
    clock = SimpleNamespace(ms=0, pauses=[], row=row, processor=processor)

    async def pause(seconds):
        clock.pauses.append(seconds)
        clock.ms = min(2000, clock.ms + round(1000 * seconds))
        await asyncio.sleep(0)
        if clock.ms >= 2000:
            raise asyncio.CancelledError

    monkeypatch.setattr(
        transcripts, 'time', SimpleNamespace(monotonic=lambda: clock.ms / 1000, time=lambda: T0 + clock.ms / 1000)
    )
    monkeypatch.setattr(transcripts, 'asyncio', SimpleNamespace(**{**vars(asyncio), 'sleep': pause}))
    return clock


def queue(processor, count):
    for i in range(count):
        processor._queue_v2_fallback(_v2_segment(str(i), T0, T0 + 0.1, 'other' if i % 2 else 'current'))


@pytest.mark.parametrize('fault', ['none', 'transient', 'sustained'])
async def test_bounded_shutdown_drain_with_mixed_owners(drain, fault):
    p = drain.processor
    queue(p, 421)
    saved, failures, normal = [], [], []
    p.segment_buffer.append(_v2_segment('ordinary', T0, T0 + 1, 'third'))
    p.photo_buffer.append(object())

    async def fallback(raw):
        drain.ms += 1
        if raw['id'] == '1' and (fault == 'sustained' or (fault == 'transient' and not failures)):
            failures.append(drain.ms)
            raise TimeoutError
        saved.append((raw['_conversation_id'], raw['id']))

    async def regular(segments, photos, _diarized):
        normal.append((len(saved), len(segments), len(photos)))

    p._persist_v1_unplaced = fallback
    p._process_v2_batches = regular
    try:
        await p.process_loop()
    except asyncio.CancelledError:
        assert drain.ms == 2000
    if fault == 'none':
        # Each group starts with a paid pause. Even a healthy queue must pause again.
        assert drain.pauses[0] == 0.05
        assert max(len(list(group)) for delay, group in groupby(drain.pauses) if delay == 0) == 15
    assert normal == [(1, 1, 1)]
    assert len(set(saved)) == len(saved)
    assert len(saved) == 421 - int(fault == 'sustained')
    assert p._v2_legacy_fallback_ids == ({'1'} if fault == 'sustained' else set())
    assert len(failures) == {'none': 0, 'transient': 1, 'sustained': 2}[fault]
    if fault == 'sustained':
        assert failures[1] - failures[0] >= 500
    else:
        assert drain.ms < 2000


async def test_ambiguous_commit_keeps_original_id_across_following_writes(drain):
    p = drain.processor
    for i in range(6):
        p._queue_v2_fallback(_v2_segment(str(i), T0, T0 + 0.1, 'current'))
    call = p.host.persistence.call
    attempts = []

    async def lose_first_reply(fn, *args, **kwargs):
        result = await call(fn, *args, **kwargs)
        if fn is db.update_conversation_segments:
            attempts.append(drain.ms)
            if len(attempts) == 1:
                raise TimeoutError
        return result

    p.host.persistence.call = lose_first_reply
    await p.process_loop()
    written = db._decode_transcript_segments_strict(
        UID, drain.row['transcript_segments'], bool(drain.row.get('transcript_segments_compressed'))
    )
    assert sorted(s['id'] for s in written) == [str(i) for i in range(6)]
    assert len(attempts) == 7 and attempts[-1] - attempts[0] >= 500
    assert not p._v2_legacy_fallback_ids


async def test_cancellation_between_successes_leaves_waiting_items_queued(drain):
    p = drain.processor
    queue(p, 4)
    writes = []

    async def persist(raw):
        writes.append(raw['id'])
        if len(writes) == 1:
            asyncio.get_running_loop().call_soon(asyncio.current_task().cancel)

    p._persist_v1_unplaced = persist
    task = asyncio.create_task(p.process_loop())
    with pytest.raises(asyncio.CancelledError):
        await task
    assert writes == ['0']
    assert p._v2_legacy_fallback_ids == {'1', '2', '3'}


async def test_unavailable_store_keeps_full_shutdown_pause(drain):
    p = drain.processor
    queue(p, 421)
    p._persist_v1_unplaced = AsyncMock(side_effect=TimeoutError)
    with pytest.raises(asyncio.CancelledError):
        await p.process_loop()
    assert p._persist_v1_unplaced.await_count == 39
    assert len(p._v2_legacy_fallback) == 421
    assert set(drain.pauses) == {0.05}


async def test_deletion_during_drain_stops_next_write(drain):
    p = drain.processor
    queue(p, 4)

    async def persist(raw):
        p.host.request.owner_persistence_blocked.set()

    p._persist_v1_unplaced = persist
    await p.process_loop()
    assert p._v2_legacy_fallback_ids == {'1', '2', '3'}


async def test_cancellation_during_write_keeps_unconfirmed_head(drain):
    p = drain.processor
    queue(p, 3)

    async def persist(raw):
        if raw['id'] == '1':
            raise asyncio.CancelledError

    p._persist_v1_unplaced = persist
    with pytest.raises(asyncio.CancelledError):
        await p.process_loop()
    assert [raw['id'] for raw in p._v2_legacy_fallback] == ['1', '2']
    assert p._v2_legacy_fallback_ids == {'1', '2'}


@pytest.mark.parametrize('phase', ['read', 'success', 'failure', 'lost_reply'])
async def test_mixed_deletion_stops_same_turn_writes(drain, phase):
    p = drain.processor
    queue(p, 1)
    drain.row['audio_timeline'] = {'version': 2}
    ordinary = _v2_segment('ordinary', T0, T0 + 1, 'current')
    photo = ConversationPhoto(id='photo', base64='ZmFrZQ==')
    p.segment_buffer.append(ordinary)
    p.photo_buffer.append(photo)
    blocked = p.host.request.owner_persistence_blocked
    read, call = p.cache.get, p.host.persistence.call
    attempts = []

    async def read_owner(*args, **kwargs):
        data = await read(*args, **kwargs)
        if phase == 'read':
            blocked.set()
        return data

    async def dispatch(fn, *args, **kwargs):
        attempts.append((fn, blocked.is_set()))
        if fn is db.update_conversation_segments and not blocked.is_set():
            blocked.set()
            if phase == 'failure':
                raise TimeoutError
            result = await call(fn, *args, **kwargs)
            if phase == 'lost_reply':
                raise TimeoutError
            return result
        return await call(fn, *args, **kwargs)

    p._deliver_segments = AsyncMock()
    p._process_v2_batches = AsyncMock(wraps=p._process_v2_batches)
    p.cache.get = read_owner
    p.host.persistence.call = dispatch
    if phase == 'read':
        with pytest.raises(asyncio.CancelledError):
            await p.process_loop()
    else:
        await p.process_loop()
    assert attempts == ([] if phase == 'read' else [(db.update_conversation_segments, False)])
    p._process_v2_batches.assert_not_awaited()
    p._deliver_segments.assert_not_awaited()
    assert list(p.segment_buffer) == [ordinary]
    assert list(p.photo_buffer) == [photo]
    pending = [] if phase == 'success' else ['0']
    assert [raw['id'] for raw in p._v2_legacy_fallback] == pending
    assert p._v2_legacy_fallback_ids == set(pending)
    written = db._decode_transcript_segments_strict(
        UID, drain.row['transcript_segments'], bool(drain.row.get('transcript_segments_compressed'))
    )
    assert [s['id'] for s in written] == (['0'] if phase in ('success', 'lost_reply') else [])


async def test_deletion_during_ordinary_commit_keeps_only_photo_pending(drain):
    p = drain.processor
    drain.row['audio_timeline'] = {'version': 2}
    p.segment_buffer.append(_v2_segment('ordinary', T0, T0 + 1, 'current'))
    photo = ConversationPhoto(id='photo', base64='ZmFrZQ==')
    p.photo_buffer.append(photo)
    call = p.host.persistence.call
    attempts = []

    async def dispatch(fn, *args, **kwargs):
        attempts.append(fn)
        if fn is db.update_conversation_segments:
            p.host.request.owner_persistence_blocked.set()
        return await call(fn, *args, **kwargs)

    p.host.persistence.call = dispatch
    with pytest.raises(asyncio.CancelledError):
        await p.process_loop()
    assert attempts == [db.update_conversation_segments]
    assert p._v2_committed_ids == {'ordinary'}
    assert not p.segment_buffer and not p._v2_legacy_fallback
    assert list(p.photo_buffer) == [photo]


@pytest.mark.parametrize('v2', [False, True], ids=['legacy', 'v2'])
@pytest.mark.parametrize('phase', ['speech', 'photo', 'delivery', 'integration'])
async def test_block_after_dispatch_stops_remaining_effects(drain, monkeypatch, v2, phase):
    p = drain.processor
    host = p.host
    host.state.capture_timeline_v2 = v2
    if v2:
        drain.row['audio_timeline'] = {'version': 2}
    start = T0 if v2 else 0
    p.segment_buffer.append(_v2_segment('speech', start, start + 1, 'current'))
    if phase == 'photo':
        p.photo_buffer.append(ConversationPhoto(id='photo', base64='ZmFrZQ=='))
    blocked = host.request.owner_persistence_blocked
    call = host.persistence.call
    writes = []

    async def dispatch(fn, *args, **kwargs):
        writes.append((fn, blocked.is_set()))
        if (phase == 'speech' and fn is db.update_conversation_segments) or (
            phase == 'photo' and fn is db.store_conversation_photos
        ):
            blocked.set()
        return await call(fn, *args, **kwargs)

    update = p._update_live_conversation

    async def with_removal(*args, **kwargs):
        conversation, updated, _ = await update(*args, **kwargs)
        return conversation, updated, ['merged']

    host.persistence.call = dispatch
    p._update_live_conversation = with_removal
    host.send_event = Mock()
    host.pusher_enabled = False
    host.complete_live_transcription = Mock()
    p._deliver_segments = AsyncMock(
        side_effect=(lambda *a, **kw: blocked.set()) if phase == 'delivery' else None, return_value=True
    )
    integration = AsyncMock(side_effect=(lambda *a, **kw: blocked.set()) if phase == 'integration' else None)
    monkeypatch.setattr(transcripts, 'trigger_realtime_integrations', integration)
    p._translate = AsyncMock()
    p._speaker_detection = AsyncMock()
    if v2:
        with pytest.raises(asyncio.CancelledError):
            await p.process_loop()
    else:
        await p.process_loop()
    assert blocked.is_set()
    assert not any(after for _, after in writes)
    assert sum(fn is db.update_conversation_segments for fn, _ in writes) == 1
    assert len(drain.row.get('photos', [])) == int(phase == 'photo')
    assert not p._has_unsaved_work()
    assert host.state.words_transcribed_since_last_record == 1
    assert host.send_event.call_count == int(phase in ('delivery', 'integration'))
    assert p._deliver_segments.await_count == int(phase in ('delivery', 'integration'))
    assert host.complete_live_transcription.call_count == int(phase == 'integration')
    assert integration.await_count == int(phase == 'integration')
    p._translate.assert_not_awaited()
    p._speaker_detection.assert_not_awaited()
    host.speakers.drain.assert_not_awaited()


@pytest.mark.parametrize('v2,accepted,refused,evicted,unsaved', [(False, 1001, 0, 1, 1000), (True, 2000, 1, 0, 2000)])
async def test_outage_at_capacity(drain, v2, accepted, refused, evicted, unsaved):
    p = drain.processor
    p.host.state.capture_timeline_v2 = v2
    losses = []
    p._report_lost_segments = lambda count, reason: losses.append((count, reason))
    p.host.persistence.call = AsyncMock(side_effect=TimeoutError)
    capacity = p.segment_buffer.maxlen * (2 if v2 else 1)
    p.enqueue([_v2_segment(str(i), i, i + 1, 'current') for i in range(capacity)])
    extra = [_v2_segment('extra', capacity, capacity + 1, 'current')]
    if v2:
        with pytest.raises(RuntimeError, match='capacity exhausted'):
            p.enqueue(extra)
    else:
        p.enqueue(extra)
    with pytest.raises(asyncio.CancelledError):
        await p.process_loop()
    assert p.host.persistence.call.await_count > 0
    pending = [*p.segment_buffer, *p.unsaved_segments, *p._v2_legacy_fallback]
    assert len(pending) == len({s['id'] for s in pending}) == unsaved
    assert ('extra' in {s['id'] for s in pending}) == (refused == 0)
    assert sum(n for n, reason in losses if reason == 'capacity_full') == evicted
    assert capacity + 1 == accepted + refused
    assert accepted == evicted + unsaved
    assert not drain.row['transcript_segments']


@pytest.mark.parametrize('phase', ['read', 'commit'])
async def test_block_during_translation_stops_new_write_or_event(drain, monkeypatch, phase):
    p = drain.processor
    p.host.state.active = True
    p.host.translation_language = 'fr'
    p.translation_lock = asyncio.Lock()
    p.host.send_event = Mock()
    monkeypatch.setattr(transcripts, 'resolve_ondemand_config', lambda: SimpleNamespace(gate_enabled=False))
    segments = [{'id': 'speech', 'text': 'hello'}]

    async def read(*args, **kwargs):
        if phase == 'read':
            p.host.request.owner_persistence_blocked.set()
        return {'transcript_segments': segments}

    async def commit(*args, **kwargs):
        p.host.request.owner_persistence_blocked.set()
        return segments

    p.cache.get = read
    p.host.persistence.call = AsyncMock(side_effect=commit)
    confirmed = await p._on_translation_ready('speech', 'bonjour', 'en', 'current')
    assert confirmed == (phase == 'commit')
    assert p.host.persistence.call.await_count == int(phase == 'commit')
    p.host.send_event.assert_not_called()


async def test_block_during_speaker_lookup_stops_person_creation(drain, monkeypatch):
    p = drain.processor
    p.host.request.create_speakers = True
    p.host.send_event = Mock()
    p.host.speakers.named_speakers_allowed = AsyncMock(return_value=True)
    p.host.speakers.resolve_owner_name = AsyncMock(return_value=None)
    monkeypatch.setattr(transcripts, 'name_only_allowed', lambda uid: True)

    async def lookup(fn, *args, **kwargs):
        assert fn is transcripts.user_db.get_person_by_name
        p.host.request.owner_persistence_blocked.set()

    p.host.persistence.call = AsyncMock(side_effect=lookup)
    segment = transcripts.TranscriptSegment(**_v2_segment('speech', 0, 1, 'current', text="Hi, I'm Alice"))
    await p._speaker_detection([segment], T0)
    p.host.persistence.call.assert_awaited_once()
    p.host.send_event.assert_not_called()
