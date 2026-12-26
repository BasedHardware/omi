"""A recording whose account check could not be read still gets its last usage, its Finish and its release."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import WebSocketException

from config import listen_reconnect as config
from routers import transcribe
from routers.listen import runtime as runtime_module
from tests.unit.test_listen_batch_reconnect_grace import (  # noqa: F401
    NOW,
    ROW,
    batch,
    claim,
    runtime_at_teardown,
    store,
)

pytestmark = pytest.mark.asyncio
UNAVAILABLE = WebSocketException(code=1013, reason='Account deletion state unavailable; retry later')
REFUSED = WebSocketException(code=4005, reason='Account deletion in progress')


class Fence:
    """The account check at teardown, answer by answer; the last one repeats."""

    def __init__(self, *answers):
        self.answers, self.asked = list(answers), 0

    def __call__(self):
        self.asked += 1
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture
def end(batch, monkeypatch):
    """Close the recording after the check during it raised ``error``, then answer ``fence`` at teardown."""
    pauses = []

    async def sleep(seconds):
        pauses.append(seconds)

    monkeypatch.setattr(runtime_module, 'asyncio', SimpleNamespace(**{**vars(runtime_module.asyncio), 'sleep': sleep}))

    async def run(error, *answers, reason=None):
        assert claim(batch, 'a') == 'claimed'
        fence = Fence(*answers)
        runtime = runtime_at_teardown(batch, close_code=1001, reason=reason, fence=fence)
        runtime.request.websocket.close = AsyncMock()

        async def check(*_args):
            raise error

        monkeypatch.setattr(transcribe, 'run_blocking', check)
        monkeypatch.setattr(transcribe, '_wait_for_account_deletion_recheck', AsyncMock())
        await transcribe._watch_account_deletion(runtime.request)
        assert runtime.request.owner_persistence_blocked.is_set()
        await runtime._teardown_components()
        return SimpleNamespace(
            fence=fence,
            pauses=pauses,
            usage=runtime._flush_usage.await_count,
            finished=runtime.conversations.process_conversation.await_count,
            phase=batch.rows[ROW][config.FIELD]['phase'],
            next_socket=claim(batch, 'next', NOW + timedelta(seconds=1)),
            blocked=runtime.request.owner_persistence_blocked.is_set(),
        )

    return run


@pytest.mark.parametrize('error', [UNAVAILABLE, RuntimeError('no database')])
async def test_the_next_socket_takes_the_recording_at_once(end, error):
    result = await end(error, False)
    assert (result.usage, result.finished, result.phase) == (1, 0, 'disconnected')
    assert result.next_socket == 'claimed'
    assert not result.blocked


async def test_a_stop_is_carried_out(end):
    result = await end(UNAVAILABLE, False, reason='user_stop')
    assert (result.usage, result.finished, result.phase) == (1, 1, 'ended')


async def test_the_check_is_asked_again_until_it_answers(end):
    result = await end(UNAVAILABLE, OSError('synthetic'), OSError('synthetic'), False)
    assert result.pauses == [1.0, 2.0]
    assert (result.usage, result.next_socket) == (1, 'claimed')


async def test_no_answer_writes_nothing(end):
    result = await end(UNAVAILABLE, OSError('synthetic'), reason='user_stop')
    assert result.pauses == list(runtime_module.OWNER_CHECK_PAUSES)
    assert (result.usage, result.finished, result.blocked) == (0, 0, True)


async def test_a_deletion_that_the_check_missed_writes_nothing(end):
    result = await end(UNAVAILABLE, OSError('synthetic'), True, reason='user_stop')
    assert (result.fence.asked, result.usage, result.finished, result.blocked) == (2, 0, 0, True)


async def test_a_refusal_is_not_asked_again(end):
    result = await end(REFUSED, False, reason='user_stop')
    assert (result.fence.asked, result.usage, result.finished, result.blocked) == (0, 0, 0, True)


async def test_a_pod_that_shuts_down_does_not_wait(end, monkeypatch):
    monkeypatch.setattr(runtime_module.LISTEN_DRAIN, 'closing', True)
    result = await end(UNAVAILABLE, OSError('synthetic'), False)
    assert (result.pauses, result.usage, result.blocked) == ([], 0, True)
