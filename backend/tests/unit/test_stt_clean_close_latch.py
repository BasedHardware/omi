"""Regression (#10028): a clean upstream close must latch the provider socket dead.

When a Parakeet or Modulate live upstream WebSocket ends *cleanly* — the
``async for`` over the socket exhausts without raising ``ConnectionClosed`` — the
wrapper previously fell through with ``_dead`` still ``False``. ``live_stt_socket_is_dead``
then read that stale ``False``, so the listen loop kept the mobile socket in a
"Listening" zombie state (up to the 300s ``ws_receive_timeout``) instead of
terminating via the ``stt_failed`` / WebSocket 1011 path.

An explicit local drain (``_closed``) or an expected provider ``done`` frame is
finalization, not death, and must NOT latch dead.
"""

import asyncio
from contextlib import asynccontextmanager
import json

from utils.stt import streaming
from utils.stt.streaming import ParakeetWebSocketSocket, SafeModulateSocket


class _FakeUpstreamWS:
    """Async-iterable stand-in for a provider WebSocket that yields `messages`
    then closes cleanly (StopAsyncIteration) — exactly a graceful upstream close."""

    def __init__(self, messages):
        self._messages = list(messages)

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self._messages:
            return self._messages.pop(0)
        raise StopAsyncIteration

    async def send(self, _data):
        return None

    async def close(self):
        return None


# --------------------------------------------------------------------------
# Modulate
# --------------------------------------------------------------------------


def _run_modulate_recv(messages):
    loop = asyncio.new_event_loop()

    async def run():
        ws = _FakeUpstreamWS(messages)
        sock = SafeModulateSocket(ws, lambda _segments: None, loop, preseconds=0)
        sock.set_wav_header(b'')
        sock._send_task.cancel()
        await asyncio.wait_for(sock._recv_task, timeout=2)
        return sock

    try:
        return loop.run_until_complete(run())
    finally:
        loop.close()


def test_modulate_clean_upstream_close_latches_dead():
    sock = _run_modulate_recv([])  # provider closes without any terminal frame
    assert sock.is_connection_dead is True


def test_modulate_done_frame_is_not_death():
    sock = _run_modulate_recv([json.dumps({'type': 'done', 'duration_ms': 100})])
    assert sock.is_connection_dead is False


# --------------------------------------------------------------------------
# Parakeet
# --------------------------------------------------------------------------


def _run_parakeet_recv(messages, *, closed=False):
    loop = asyncio.new_event_loop()

    async def run():
        sock = ParakeetWebSocketSocket(lambda _segments: None, ws_url='ws://unused', sample_rate=16000)
        if closed:
            sock._closed = True
        await asyncio.wait_for(sock._receive_loop(_FakeUpstreamWS(messages)), timeout=2)
        return sock

    try:
        return loop.run_until_complete(run())
    finally:
        loop.close()


def test_parakeet_clean_upstream_close_latches_dead():
    sock = _run_parakeet_recv([])  # provider closes cleanly mid-stream
    assert sock.is_connection_dead is True


def test_parakeet_local_drain_close_is_not_death():
    # A local drain/finalization sets _closed before the loop ends; not a failure.
    sock = _run_parakeet_recv([], closed=True)
    assert sock.is_connection_dead is False


def test_parakeet_cancelled_flush_reply_cannot_release_the_next_checkpoint():
    async def run():
        sock = ParakeetWebSocketSocket(lambda _segments: None, ws_url='ws://unused', sample_rate=16000)
        first = asyncio.create_task(sock.checkpoint_flush())
        assert await sock._send_queue.get() == 'flush'
        first.cancel()
        await asyncio.gather(first, return_exceptions=True)

        second = asyncio.create_task(sock.checkpoint_flush())
        assert await sock._send_queue.get() == 'flush'

        async def replies():
            yield json.dumps({'type': 'flushed'})
            assert sock._flush_ack is not None
            assert not sock._flush_ack[1].done()
            yield json.dumps({'type': 'flushed'})

        await sock._receive_loop(replies())
        await asyncio.wait_for(second, timeout=1)

    asyncio.run(run())


class _StalledParakeetWS:
    """Admits the stream, then never completes an audio write (a backlog that cannot drain)."""

    def __init__(self):
        self.sent = []
        self.closed = asyncio.Event()

    async def recv(self):
        return json.dumps({'type': 'ready'})

    async def send(self, data):
        self.sent.append(data)
        await asyncio.Event().wait()

    def __aiter__(self):
        return self

    async def __anext__(self):
        await self.closed.wait()
        raise StopAsyncIteration

    async def close(self):
        self.closed.set()


def _drain_stalled_parakeet(monkeypatch, *, fill_queue):
    monkeypatch.setattr(streaming, 'PARAKEET_WS_DRAIN_TIMEOUT', 0.05)
    ws = _StalledParakeetWS()

    @asynccontextmanager
    async def connect(_url, **_kwargs):
        yield ws

    monkeypatch.setattr(streaming.websockets, 'connect', connect)

    async def run():
        sock = ParakeetWebSocketSocket(lambda _segments: None, ws_url='ws://unused', sample_rate=16000)
        await sock.start()
        assert sock.send(b'\x00\x00')
        await asyncio.sleep(0.01)  # The sender takes that frame and stalls writing it.
        while fill_queue and not sock._send_queue.full():
            sock._send_queue.put_nowait(b'\x00\x00')
        await asyncio.wait_for(sock.drain_and_close(), timeout=5)
        return sock

    return asyncio.run(run()), ws


def test_parakeet_drain_timeout_before_finalize_latches_dead(monkeypatch):
    sock, ws = _drain_stalled_parakeet(monkeypatch, fill_queue=False)
    assert sock.is_connection_dead is True
    assert 'finalize' not in ws.sent
    assert sock._sender_task.done() and sock._receiver_task.done()


def test_parakeet_full_queue_at_drain_latches_dead(monkeypatch):
    sock, ws = _drain_stalled_parakeet(monkeypatch, fill_queue=True)
    assert sock.is_connection_dead is True
    assert sock.death_reason == 'parakeet ws send queue full while draining'
    assert 'finalize' not in ws.sent
