"""Real pusher socket and storage writer over an in-memory bucket that counts object writes."""

import asyncio
import io
import json
import struct
from collections import Counter, deque
from types import SimpleNamespace

import pytest
from fastapi.websockets import WebSocketDisconnect
from google.api_core.exceptions import PreconditionFailed
from google.cloud.exceptions import NotFound
from starlette.websockets import WebSocketState

from tests.unit.test_audio_durable_outbox import Blob, _window_harness, pusher, remote
from utils.other import single_pcm_copy as single, storage

FLAG = 'AUDIO_CUSTODY_SINGLE_PCM_PERCENT'
RATE = 16000
A, B, C = (struct.pack('<h', value) * 160 for value in (1, 2, 3))


class CountingBlob(Blob):
    """Adds the streaming uploader and existence probe, and records every object write."""

    writes = None
    chunk_fault = None  # Callable(commit) standing in for the create-only chunk upload.

    def _stored(self):
        type(self).writes[self.name.split('/', 1)[0]] += 1

    def upload_from_string(self, data, **kwargs):
        def commit():
            super(CountingBlob, self).upload_from_string(data, **kwargs)
            self._stored()

        if self.name.startswith('chunks/'):
            assert kwargs['checksum'] == 'crc32c' and kwargs['if_generation_match'] == 0
            if type(self).chunk_fault is not None:
                return type(self).chunk_fault(commit)
        return commit()

    def exists(self):
        return self.data is not None

    def open(self, mode, *, if_generation_match=None, **kwargs):
        blob = self
        if if_generation_match == 0 and blob.data is not None:
            raise PreconditionFailed('immutable')

        class Writer(io.BytesIO):
            def close(self):
                if not self.closed:
                    blob.data, blob.generation = self.getvalue(), 17
                    blob.stored_metadata = dict(blob.metadata or {})
                    blob._stored()
                super().close()

        return Writer()

    def delete(self, *, if_generation_match=None, **kwargs):
        if self.data is None:
            raise NotFound('missing')
        self.data = None


class ScriptedSocket:
    """Delivers frames; a callable step runs (and may wait) before the next frame."""

    def __init__(self, *steps):
        self.steps, self.sent = deque(steps), []
        self.client_state, self.close_code = WebSocketState.CONNECTED, None

    async def accept(self):
        pass

    async def send_bytes(self, data):
        self.sent.append(data)

    async def receive_bytes(self):
        await asyncio.sleep(0)
        while self.steps:
            step = self.steps.popleft()
            if isinstance(step, bytes):
                return step
            result = step()
            if asyncio.iscoroutine(result):
                await result
        raise WebSocketDisconnect(1000)

    async def close(self, code=1000, **kwargs):
        self.close_code, self.client_state = code, WebSocketState.DISCONNECTED


def switch(conversation):
    return struct.pack('<I', 103) + conversation.encode()


def audio(pcm, start):
    return struct.pack('<Id', 101, start) + pcm


def confirm(conversation, *spans):
    return struct.pack('<I', 100) + json.dumps({'conversation_id': conversation, 'original_spans': spans}).encode()


HEARTBEAT = struct.pack('<I', 100)


@pytest.fixture
def world(remote, monkeypatch):
    real_upload = pusher.upload_audio_chunks_batch
    _window_harness(remote, monkeypatch, chunk_duration=0.02)  # One window is two 10 ms runs.
    monkeypatch.setattr(pusher, 'upload_audio_chunks_batch', real_upload)
    monkeypatch.setenv(FLAG, '100')
    monkeypatch.setenv('AUDIO_CUSTODY_PCM_COMPRESSION_ENABLED', 'false')
    monkeypatch.setattr(storage, 'uses_real_gcs_bucket', lambda bucket: False)
    writes = Counter()
    CountingBlob.writes, CountingBlob.chunk_fault = writes, None

    def blob(name, generation=None):
        found = remote.blobs.setdefault(name, CountingBlob(name))
        if generation is not None and found.generation != int(generation):
            raise NotFound('pinned generation missing')
        return found

    remote.blob = blob
    reads = []
    real_read = pusher.read_pcm
    monkeypatch.setattr(pusher, 'read_pcm', lambda *a: reads.append(a) or real_read(*a))
    refreshed = []
    monkeypatch.setattr(
        pusher.PusherAudioProjection,
        'refresh',
        lambda self, cid, paths=None, *, force=False: refreshed.append((cid, tuple(paths or ()))),
    )
    owner = {}
    monkeypatch.setattr(single.conversations_db, 'get_conversation_raw_snapshot', lambda *a, **kw: owner.get('row', {}))
    fallbacks = []
    real_fallback = single.record_fallback
    monkeypatch.setattr(single, 'record_fallback', lambda **kw: fallbacks.append(kw) or real_fallback(**kw))
    tombstone = SimpleNamespace(answer=lambda: False)
    monkeypatch.setattr(storage.conversation_tombstones, 'is_deleted', lambda *a: tombstone.answer())
    yield SimpleNamespace(
        bucket=remote,
        writes=writes,
        reads=reads,
        refreshed=refreshed,
        owner=owner,
        fallbacks=fallbacks,
        tombstone=tombstone,
    )
    CountingBlob.chunk_fault = None


@pytest.fixture
def outcomes():
    def value():
        return {
            name: single.SINGLE_PCM_WINDOWS.labels(outcome=name)._value.get()
            for name in (
                single.SINGLE_COPY,
                single.UNCONFIRMED_TIMEOUT,
                single.UNCONFIRMED_BOUNDARY,
                single.UNCONFIRMED_CAPACITY,
                single.WRITE_FAILED,
                single.OWNER_GONE,
            )
        }

    before = value()
    return lambda: {name: int(count - before[name]) for name, count in value().items() if count != before[name]}


async def run(sock, **overrides):
    options = {'audio_timeline': 2, 'original_confirmations': 1, **overrides}
    await asyncio.wait_for(pusher._websocket_util_trigger(sock, 'owner', RATE, **options), 20)
    assert sock.close_code in (None, 1000)


def stored_pcm(bucket, conversation='conversation'):
    return b''.join(
        blob.data for blob in sorted(bucket.list_blobs(f'chunks/owner/{conversation}/'), key=lambda b: b.name)
    )


def packs(bucket, conversation='conversation'):
    return bucket.list_blobs(f'raw-live/owner/{conversation}/')


async def settle():
    await asyncio.sleep(0.05)
