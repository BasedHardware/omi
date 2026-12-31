"""Bound the single Listen writer's fallback pacing without wall-clock timing assertions."""

import asyncio
from datetime import datetime, timezone
from itertools import groupby
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from database import conversations as db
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

    monkeypatch.setattr(transcripts, 'time', SimpleNamespace(monotonic=lambda: clock.ms / 1000))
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
