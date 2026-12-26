"""Replay synthetic client packets through the real receive loop, up to the STT buffer."""

import asyncio
import base64
import os
import sys
from pathlib import Path

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here.parents[2]), str(here.parents[3] / 'backend')]
os.environ.update(
    ENCRYPTION_SECRET='synthetic' * 8,
    GOOGLE_CLOUD_PROJECT='demo-listend',
    FIRESTORE_EMULATOR_HOST='127.0.0.1:8085',
    REDIS_DB_HOST='127.0.0.1',
    OMI_ENV_STAGE='local',
)

from parity.port_goldens.snapshot import compact
from routers.listen.contracts import ListenRequest
from routers.listen.producer_wait import EarlyPackets
from utils.stt.soniox import SafeSonioxSocket
from routers.listen.receiver import ListenReceiver
from routers.listen.runtime import ListenSessionRuntime


class Client:
    headers = {}
    scope = {}

    def __init__(self, packets):
        self.packets = iter(packets)

    async def receive(self):
        return await self._receive()

    async def _receive(self):
        packet = next(self.packets, None)
        if packet is None:
            return {'type': 'websocket.disconnect', 'code': 1000}
        return {'type': 'websocket.receive', 'bytes': packet}


class Transcriber:
    def __init__(self):
        self.frames = []
        self.done = asyncio.Event()

    async def send(self, frame):
        if frame == '':
            self.done.set()
        else:
            assert isinstance(frame, bytes)
            self.frames.append(frame)

    async def __aiter__(self):
        await self.done.wait()
        yield '{"finished":true}'

    async def close(self):
        pass


async def record(codec, held):
    packets = [b'', b'x', b'yz', bytes([0, 127, 128, 255]), b'abc', b'de', b'fgh', bytes(range(256))]
    client = Client(packets)
    request = ListenRequest(client, 'uid-test-audio', codec=codec, sample_rate=16000, source='phone')
    host = ListenSessionRuntime(request)
    receiver = host.receiver = ListenReceiver(host, [], {})
    stub = Transcriber()
    socket = SafeSonioxSocket(stub, lambda batch: None, asyncio.get_running_loop(), 0)

    async def transcriber(buffer, *, force=False):
        if buffer:
            assert socket.send(bytes(buffer))
            buffer.clear()

    receiver._flush_stt_buffer = transcriber
    early = EarlyPackets(client) if held else None
    try:
        if early:
            await asyncio.wait_for(early.left.wait(), 2)
        await receiver.receive_data()
    finally:
        if early:
            await early.close()
        await asyncio.wait_for(socket.drain_and_close(), 5)
    assert host.state.close_code == 1000 and stub.frames, host.state.close_code

    def encode(items):
        return [base64.b64encode(item).decode() for item in items]

    return dict(codec=codec, packets=encode(packets), wire=encode(stub.frames))


async def main():
    traces = []
    for codec in ('pcm8', 'pcm16'):
        trace = await record(codec, False)
        assert trace == await record(codec, True)
        traces.append(trace)
    here.joinpath('audio.json').write_bytes(compact(traces) + b'\n')


asyncio.run(main())
