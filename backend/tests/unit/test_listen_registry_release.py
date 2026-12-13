"""A listen session that ends before its teardown still leaves the process registry.

`register_listen_session` runs before `conversations.prepare()` and decoder setup, while
`_teardown` (which unregisters) only covers the session body after them. A session that left in
between stayed in `routers.listen.registry._sessions` for the life of the process, with its
receiver, audio ring buffer and archive. With mobile batch reconnect on, `prepare()` refuses a
phone whose previous socket is still draining (`WebSocketException` 1013) and the phone retries,
so production Listen pods grew by about 1.6 MiB per refused reconnect (2026-12-02).
"""

import asyncio
import gc
import weakref

import pytest
from fastapi import WebSocketException

from routers.listen import registry
from routers.listen.contracts import ListenRequest
from routers.listen.runtime import ListenSessionRuntime


class _WebSocket:
    headers = {}

    def __init__(self):
        self.closed: list[tuple[int, str]] = []
        self.events: list = []

    async def send_json(self, event) -> None:
        self.events.append(event)

    async def close(self, *, code: int, reason: str) -> None:
        self.closed.append((code, reason))


class _Decoder:
    def initialize_decoders(self) -> None:
        return None


class _FailingDecoder:
    def initialize_decoders(self) -> None:
        raise RuntimeError('codec unavailable')


class _DrainingProducer:
    """`prepare()` as it answers a phone whose previous socket still holds the batch producer."""

    async def send_last_conversation(self) -> None:
        return None

    async def prepare(self):
        raise WebSocketException(code=1013, reason='Recording producer is still draining; retry')


async def _allow() -> bool:
    return True


def _runtime(uid: str) -> ListenSessionRuntime:
    runtime = ListenSessionRuntime(ListenRequest(websocket=_WebSocket(), uid=uid, source='omi'))
    # Plain attributes, not monkeypatch: its undo list would keep the instance alive.
    runtime._admit = _allow  # type: ignore[method-assign]
    runtime._bootstrap = _allow  # type: ignore[method-assign]
    return runtime


@pytest.fixture(autouse=True)
def _empty_registry():
    registry._sessions.clear()
    yield
    registry._sessions.clear()


async def _refused_session() -> weakref.ref:
    runtime = _runtime('retrying-phone')
    runtime.receiver = _Decoder()
    runtime.conversations = _DrainingProducer()
    refused = False
    try:
        await runtime.run()
    except WebSocketException:
        refused = True  # No traceback is kept: its frames would hold the session.
    assert refused
    return weakref.ref(runtime)


@pytest.mark.asyncio
async def test_refused_reconnects_leave_the_registry_and_are_freed():
    refs = [await _refused_session() for _ in range(20)]
    for _ in range(5):
        await asyncio.sleep(0)  # Let the status events the sessions queued go out.

    assert registry._sessions == {}
    gc.collect()
    assert [ref for ref in refs if ref() is not None] == [], 'a refused session is still reachable after it ended'


@pytest.mark.asyncio
async def test_decoder_failure_leaves_the_registry():
    runtime = _runtime('bad-codec')
    runtime.receiver = _FailingDecoder()

    await runtime.run()

    assert runtime.request.websocket.closed
    assert registry._sessions == {}
