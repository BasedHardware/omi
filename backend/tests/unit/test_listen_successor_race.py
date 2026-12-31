"""A lifecycle poll and an End checkpoint share one successor per recording."""

import asyncio
from typing import Any
from unittest.mock import AsyncMock

import pytest

from database.listen_continuations import supersede_live_continuation
from tests.unit.test_listen_reconnect_continuity import CaptureHarness

COMMON = ['open_live_recording_session', 'get_meetings_in_time_range', 'create_in_progress_conversation', 'arm']


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'first,pause',
    [('poll', point) for point in [*COMMON, 'lookup', 'adopt', 'set_in_progress_conversation_id']]
    + [('end', point) for point in [*COMMON, 'supersede_live_continuation']],
)
async def test_concurrent_successors(monkeypatch: pytest.MonkeyPatch, first: str, pause: str) -> None:
    monkeypatch.setenv('LISTEN_QUIET_FINALIZATION_ENABLED', 'true')
    harness = CaptureHarness(monkeypatch)
    controller = harness.connect()
    host = controller.host
    host.state.current_conversation_id = 'original'
    host.state.capture_timeline = {}
    origins: set[str] = set()
    host.state.conversations_awaiting_capture_origin = origins
    entered, release = asyncio.Event(), asyncio.Event()

    async def call(fn: Any, *args: Any, **kwargs: Any) -> Any:
        name = fn.__name__
        if name == 'resolve_live_continuation':
            name = 'adopt' if kwargs['proposed'] else 'lookup'
        if name == pause and not entered.is_set():
            entered.set()
            await release.wait()
        if fn is supersede_live_continuation:
            return 'moved'
        return await harness.call(fn, *args, **kwargs)

    host.persistence.call = call
    monkeypatch.setenv('LISTEN_LIFECYCLE_EPOCH', 'off')
    host.wait = AsyncMock(side_effect=[False, True])
    competing = asyncio.Event()

    async def create(actor: str) -> None:
        if actor != first:
            competing.set()
        if actor == 'poll':
            await controller.lifecycle_loop()
        else:
            await controller.create_new_in_progress_conversation(rollover=True, supersede='original')

    async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
        tasks.create_task(create(first))
        await entered.wait()
        tasks.create_task(create('end' if first == 'poll' else 'poll'))
        await competing.wait()
        release.set()
    current = host.state.current_conversation_id
    assert harness.creates == 1
    assert current != 'original' and harness.pointer == current
    assert harness.bindings[host.recording_session_id] == current
    assert origins == {current}
    assert harness.rows['original']['transcript_segments'] == [{'text': 'Previous recording'}]
