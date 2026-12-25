"""Ending a live session with the speech supplier, the pusher and Firestore silent, one at a time and together.

Needs both the socket limits (utils/peer_socket.py) and the storage limit (routers/listen/persistence.py).
"""

import asyncio
import time

import pytest

from tests.unit.test_firestore_call_limits import LIMIT, HealthyPusher, closing_runtime, silent_firestore
from tests.unit.test_quiet_peer_limits import _supplier, fill, silent_peer
from utils import listen_pusher_session
from utils.stt import soniox


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'silent',
    [{'supplier'}, {'pusher'}, {'firestore'}, {'supplier', 'pusher', 'firestore'}],
    ids=lambda peers: '+'.join(sorted(peers)),
)
async def test_ending_a_live_session_is_bounded_when_peers_go_silent(silent, silent_firestore, monkeypatch):
    """The supplier's tail drain, then the real runtime teardown, storage boundary and pusher session."""
    for module, name in (
        (soniox, 'PROVIDER_SEND_DRAIN_SECONDS'),
        (soniox, 'PROVIDER_CLOSE_SECONDS'),
        (listen_pusher_session, 'PUSHER_SEND_SECONDS'),
        (listen_pusher_session, 'PUSHER_CLOSE_SECONDS'),
    ):
        monkeypatch.setattr(module, name, LIMIT)
    async with silent_peer() as connect:
        pusher_ws = await connect() if 'pusher' in silent else HealthyPusher()
        runtime, session = closing_runtime(monkeypatch, pusher_ws, silent_firestore if 'firestore' in silent else None)
        await session.connect()
        if 'pusher' in silent:
            await fill(pusher_ws)
        session.audio_bytes_send(b'\1\0' * 100, received_at=1.0)

        async def end_session():
            if 'supplier' in silent:
                supplier_ws = await connect()
                await fill(supplier_ws)
                supplier = _supplier('soniox', supplier_ws, [])
                supplier.send(b'\1\0' * 1600)
                await asyncio.sleep(0)
                await supplier.drain_and_close()
            await runtime._teardown()

        started = time.monotonic()
        await asyncio.wait_for(end_session(), 20)
        assert time.monotonic() - started < 6
        # The conversation is asked for whenever Firestore answers; the pusher is always released.
        assert runtime.conversations.process_conversation.await_count == (0 if 'firestore' in silent else 1)
        if 'pusher' in silent:
            await asyncio.wait_for(pusher_ws.wait_closed(), 1)
            assert sum(len(run.data) for run in session.audio_runs) == 200
        else:
            assert pusher_ws.frames[-1] == 1000
            assert any(b'\1\0' * 100 in frame for frame in pusher_ws.frames[:-1])
