"""The live batch being saved stays apart from new speech until the store confirms it.

A drained batch used to live only in local variables: a failed read of the conversation lost it, a missing row lost it,
and putting it back into a full buffer pushed out the words spoken meanwhile.
"""

import asyncio
import time
from collections import deque
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

import routers.listen.transcripts as transcripts_module
from tests.unit.test_live_oversized_persist_recovery import _processor, _raw_segments, _run_until
from utils.async_tasks import drain_tasks


@pytest.fixture
def anyio_backend():
    return 'asyncio'


def _spoken(prefix, count, start=100.0):
    return [
        {'id': f'{prefix}-{i}', 'text': f'{prefix} {i}', 'start': start + i, 'end': start + i + 0.5}
        for i in range(count)
    ]


@pytest.fixture
def live(monkeypatch):
    """A processor with a four-line buffer; ``script`` decides what each save does."""
    world = SimpleNamespace(saved=[], script=[], attempts=0)

    async def update(_conversation, segments, _photos, _finished_at, _started_at):
        world.attempts += 1
        step = world.script.pop(0) if world.script else None
        if step is not None:
            await step()
        world.saved.append([segment.id for segment in segments])
        return SimpleNamespace(id=world.state.current_conversation_id), segments, []

    world.processor, world.state, world.clock = _processor(
        monkeypatch, segments=[], update=update, rollover=AsyncMock(return_value=None)
    )
    world.state.speaker_map_dirty = False
    world.processor.segment_buffer = deque(_raw_segments(4), maxlen=4)
    world.losses = []
    monkeypatch.setattr(
        world.processor,
        '_report_lost_segments',
        lambda count, reason, details='': world.losses.append((count, reason, details)),
    )
    return world


def _speak(world, segments):
    world.processor._report_evicted_segments(len(segments))
    world.processor.segment_buffer.extend(segments)


@pytest.mark.anyio
async def test_words_spoken_during_a_failed_save_are_kept_behind_the_batch(live):
    async def fail_while_speech_arrives():
        _speak(live, _spoken('new', 4))
        raise TimeoutError('synthetic')

    live.script = [fail_while_speech_arrives]
    await _run_until(live.processor, live.clock, lambda: len(live.saved) == 2)
    assert live.saved == [[f'segment-{i}' for i in range(4)], [f'new-{i}' for i in range(4)]]
    assert live.losses == []


@pytest.mark.anyio
async def test_when_both_are_full_the_oldest_waiting_line_goes_and_is_counted(live):
    """The batch being saved is never the one that gives way."""

    async def fail_while_more_speech_arrives_than_fits():
        _speak(live, _spoken('new', 4))
        _speak(live, _spoken('newer', 1, start=200.0))
        raise TimeoutError('synthetic')

    live.script = [fail_while_more_speech_arrives_than_fits]
    await _run_until(live.processor, live.clock, lambda: len(live.saved) == 2)
    assert live.saved == [[f'segment-{i}' for i in range(4)], ['new-1', 'new-2', 'new-3', 'newer-0']]
    assert live.losses == [(1, 'capacity_full', '')]


@pytest.mark.anyio
async def test_a_failed_read_of_the_conversation_keeps_the_recording_and_its_words(live):
    get, reads = live.processor.cache.get, []

    async def read(conversation_id, **kwargs):
        reads.append(conversation_id)
        if len(reads) < 3:
            raise ConnectionError('synthetic')
        return await get(conversation_id)

    live.processor.cache.get = read
    await _run_until(live.processor, live.clock, lambda: bool(live.saved))
    assert live.saved == [[f'segment-{i}' for i in range(4)]]
    assert live.processor._legacy_persist_failures == 0


@pytest.mark.anyio
@pytest.mark.parametrize('first_rollover_fails', [False, True])
async def test_words_for_a_missing_row_land_on_its_successor(live, first_rollover_fails):
    rows = {'conversation-2': {'transcript_segments': []}}
    rollovers = []

    async def read(conversation_id, **_kwargs):
        return rows.get(conversation_id)

    async def rollover(*, rollover):
        rollovers.append(rollover)
        if first_rollover_fails and len(rollovers) == 1:
            raise ConnectionError('synthetic')
        live.state.current_conversation_id = 'conversation-2'

    live.processor.cache.get = read
    live.processor.host.conversations.create_new_in_progress_conversation = rollover
    await _run_until(live.processor, live.clock, lambda: bool(live.saved))
    assert live.saved == [[f'segment-{i}' for i in range(4)]]
    assert rollovers == [True] * (1 + first_rollover_fails)


@pytest.mark.anyio
async def test_words_are_counted_once_however_often_the_save_is_retried(live):
    async def fail():
        raise TimeoutError('synthetic')

    live.script = [fail, fail, fail]
    await _run_until(live.processor, live.clock, lambda: bool(live.saved))
    assert live.attempts == 4
    assert live.state.words_transcribed_since_last_record == 8  # four lines of two words


@pytest.mark.anyio
async def test_a_store_that_stays_down_ends_at_the_close_deadline_and_reports_the_loss(live, monkeypatch):
    """After the stop event the wait returns at once; the drain must still yield, and stop when it is told to."""

    async def fail():
        raise TimeoutError('synthetic')

    live.script = [fail] * 10_000
    monkeypatch.setattr(transcripts_module, 'time', time)
    monkeypatch.setattr(transcripts_module, 'SHUTDOWN_RETRY_SECONDS', 0.02)
    monkeypatch.setattr(transcripts_module, 'SHUTDOWN_DRAIN_PAUSE_SECONDS', 0.005)
    live.state.active = False
    live.processor.host.wait = AsyncMock(return_value=True)
    task = asyncio.ensure_future(live.processor.process_loop())
    await asyncio.sleep(0)
    began = time.monotonic()
    await drain_tasks([task], timeout=5.0, label='test', cancel=False, deadline=began + 0.1)
    assert time.monotonic() - began < 1.0
    await asyncio.gather(task, return_exceptions=True)
    assert task.cancelled() and live.attempts < 20
    live.processor.cache.clear = lambda: None
    live.processor.translation_coordinator = None
    live.processor.language_cache = MagicMock()
    live.processor.suggested_segments = set()
    live.processor.translation_service = MagicMock()
    live.processor.clear()
    assert live.losses == [(4, 'other', ' {"unknown":4,"omitted":0}')]
