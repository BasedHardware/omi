"""Relay audio must survive a deletion that briefly blocks the account's storage writes (SCA-10569).

The gate, tombstone and account-marker rows are real documents in an in-memory store, read by the
production fences through the production uploader. Only the Firestore and GCS clients are fakes.
"""

import asyncio
import io
import struct
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.websockets import WebSocketDisconnect
from starlette.websockets import WebSocketState

import routers.pusher as pusher
from database import _client, conversation_tombstones, record_audio as record_audio_db
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_pusher_destructive_operation_upload_stop import journey, runtime  # noqa: F401
from tests.unit.test_live_audio_hold import FaultyRows, delete_conversation, gate_down, gate_up
from utils import pusher_audio_hold as relay
from utils.other import storage

UID = 'owner'
RATE = 8000
SECOND = RATE * 2


class Writer(io.BytesIO):
    def __init__(self, bucket, name):
        super().__init__()
        self.bucket, self.name = bucket, name

    def __exit__(self, *_exc):
        self.bucket.writes.append((self.name, self.getvalue()))
        self.bucket.objects[self.name] = self.getvalue()


class Bucket:
    name = 'private'

    def __init__(self):
        self.objects, self.writes = {}, []

    def blob(self, name, **_kwargs):
        return SimpleNamespace(
            name=name,
            metadata=None,
            exists=lambda: name in self.objects,
            download_as_bytes=lambda: self.objects[name],
            open=lambda *_a, **_k: Writer(self, name),
        )


class Socket:
    """Frames are pushed by the test; ``hang_up`` ends the session."""

    def __init__(self):
        self.queue = asyncio.Queue()
        self.client_state = WebSocketState.CONNECTED
        self.close_code = None

    async def accept(self):
        pass

    async def send_bytes(self, _data):
        pass

    async def close(self, code=1000, reason=None):
        self.close_code, self.client_state = code, WebSocketState.DISCONNECTED

    async def receive_bytes(self):
        data = await self.queue.get()
        if data is None:
            self.client_state = WebSocketState.DISCONNECTED
            raise WebSocketDisconnect(code=1000)
        return data

    def conversation(self, name):
        self.queue.put_nowait(struct.pack('<I', 103) + name.encode())

    def second(self, index):
        self.queue.put_nowait(struct.pack('<Id', 101, 1000.0 + index) + pcm(index))

    def hang_up(self):
        self.queue.put_nowait(None)


def pcm(index):
    return struct.pack('<h', index + 1) * RATE


@pytest.fixture
def limits(monkeypatch):
    def apply(module, **values):
        for name, value in values.items():
            monkeypatch.setattr(module, name, value)

    return apply


@pytest.fixture
def world(runtime, journey, limits, monkeypatch):
    bucket, store = Bucket(), StrictFirestore()
    store.rows = FaultyRows()
    monkeypatch.delenv('AUDIO_REFUSAL_KEEP_ENABLED')  # ``runtime`` pins the previous path.
    monkeypatch.setattr(pusher.PusherAudioProjection, 'refresh', lambda *a, **k: None)
    monkeypatch.setattr(storage, '_get_storage_client', lambda: SimpleNamespace(bucket=lambda name: bucket))
    monkeypatch.setattr(storage, 'uses_real_gcs_bucket', lambda bucket: True)  # Run the real owner fence.
    monkeypatch.setattr(_client, 'get_data_plane_firestore_client', lambda: store)
    monkeypatch.setattr(conversation_tombstones, 'db', store)
    # Real time, but short: every tick, chunk and retry is a small fraction of production's.
    limits(pusher, PRIVATE_CLOUD_SYNC_PROCESS_INTERVAL=0.01, PRIVATE_CLOUD_CHUNK_DURATION=1.0)
    limits(relay, RETRY_FIRST_SECONDS=0.02, RETRY_MAX_SECONDS=0.04)
    attempts = []
    upload = storage.upload_audio_chunks_batch

    def counted(chunks, *args, **kwargs):
        attempts.append(chunks[0]['timestamp'])
        return upload(chunks, *args, **kwargs)

    monkeypatch.setattr(pusher, 'upload_audio_chunks_batch', counted)
    return SimpleNamespace(
        bucket=bucket,
        rows=store.rows,
        attempts=attempts,
        failed=record_audio_db.mark_record_upload_failed,
        journey=journey,
        before=seconds(),
    )


def seconds():
    return {labels: child._value.get() for labels, child in relay.HOLD_SECONDS._metrics.items()}


def counted(world):
    """Seconds since the test began, by outcome or drop reason."""
    return {
        (reason if outcome == 'dropped' else outcome): round(value - world.before[(outcome, reason)], 3)
        for (outcome, reason), value in seconds().items()
        if value != world.before[(outcome, reason)]
    }


async def until(condition):
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.005)


def start(socket, **kwargs):
    return asyncio.create_task(pusher._websocket_util_trigger(socket, UID, RATE, **kwargs))


def held(world):
    return counted(world).get('held', 0)


@pytest.mark.asyncio
@pytest.mark.parametrize('timeline', [None, 2], ids=['v1', 'v2'])
async def test_short_gate_stores_every_chunk_once_and_in_order(world, timeline):
    # The gate is for another conversation of the same account.
    gate_up(world, UID)
    delete_conversation(world, UID, 'another')
    socket = Socket()
    session = start(socket, audio_timeline=timeline)
    socket.conversation('recording')
    for index in range(4):
        socket.second(index)
        await until(lambda: held(world) > index)  # Each second waits as its own chunk.
    await until(lambda: len(world.attempts) >= 3)
    assert world.bucket.writes == [] and set(world.attempts) == {1000.0}  # Only the oldest chunk probes the gate.

    gate_down(world, UID)
    await until(lambda: len(world.bucket.writes) == 4)
    socket.second(4)
    socket.hang_up()
    await asyncio.wait_for(session, 5)

    assert world.bucket.writes == [
        (f'chunks/{UID}/recording/{1000 + index}.000.batch.bin', pcm(index)) for index in range(5)
    ]
    assert counted(world) == {'held': 4.0, 'stored': 4.0}
    world.failed.assert_not_called()
    world.journey.finish.assert_called_once_with('success')


@pytest.mark.asyncio
async def test_switch_off_restores_dropping_the_rest_of_the_session(world, monkeypatch):
    monkeypatch.setenv('AUDIO_REFUSAL_KEEP_ENABLED', 'off')
    gate_up(world, UID)
    socket = Socket()
    session = start(socket)
    socket.conversation('recording')
    socket.second(0)
    await until(lambda: world.attempts)
    await asyncio.sleep(0.05)
    gate_down(world, UID)
    socket.second(1)
    socket.hang_up()
    await asyncio.wait_for(session, 5)
    assert world.attempts == [1000.0] and world.bucket.writes == [] and counted(world) == {}


@pytest.mark.asyncio
async def test_gate_that_ends_during_shutdown_still_stores_everything(world):
    gate_up(world, UID)
    socket = Socket()
    session = start(socket)
    socket.conversation('recording')
    socket.second(0)
    await until(lambda: held(world))
    socket.second(1)
    socket.hang_up()
    await until(lambda: held(world) == 2)
    assert not session.done()
    gate_down(world, UID)
    await asyncio.wait_for(session, 5)
    assert [data for _, data in world.bucket.writes] == [pcm(0), pcm(1)]
    assert counted(world) == {'held': 2.0, 'stored': 2.0}
    world.journey.finish.assert_called_once_with('success')


@pytest.mark.asyncio
async def test_gate_that_outlasts_the_bound_is_paced_and_reported_as_loss(world, limits):
    limits(pusher, CLOSE_HOLD_SECONDS=0.3)
    gate_up(world, UID)
    socket = Socket()
    session = start(socket)
    socket.conversation('recording')
    socket.second(0)
    await until(lambda: held(world))
    socket.second(1)
    socket.hang_up()
    await asyncio.wait_for(session, 5)
    assert world.bucket.writes == []
    assert 3 <= len(world.attempts) <= 25  # The retry pace, not a spin once shutdown is set.
    assert counted(world) == {'held': 2.0, 'hold_expired': 2.0}
    world.failed.assert_called()  # The recording is not sealed as complete.
    world.journey.finish.assert_called_once_with('failure')


@pytest.mark.asyncio
async def test_deleting_this_recording_drops_only_its_audio(world):
    gate_up(world, UID)
    socket = Socket()
    session = start(socket)
    socket.conversation('recording')
    socket.second(0)
    await until(lambda: held(world) == 1)
    socket.conversation('next')
    socket.second(1)
    await until(lambda: held(world) == 2)
    delete_conversation(world, UID, 'recording')
    await until(lambda: counted(world).get('user_deleted') == 1)
    gate_down(world, UID)
    await until(lambda: world.bucket.writes)
    socket.hang_up()
    await asyncio.wait_for(session, 5)
    assert world.bucket.writes == [(f'chunks/{UID}/next/1001.000.batch.bin', pcm(1))]
    assert counted(world) == {'held': 2.0, 'stored': 1.0, 'user_deleted': 1.0}


@pytest.mark.asyncio
async def test_recording_deleted_and_gate_released_between_retries_is_not_stored(world, limits):
    limits(relay, RETRY_FIRST_SECONDS=0.3)
    gate_up(world, UID)
    socket = Socket()
    session = start(socket)
    socket.conversation('recording')
    socket.second(0)
    await until(lambda: held(world))
    delete_conversation(world, UID, 'recording')
    gate_down(world, UID)  # The storage fence alone would let the retry through.
    socket.hang_up()
    await asyncio.wait_for(session, 5)
    assert world.bucket.writes == [] and counted(world) == {'held': 1.0, 'user_deleted': 1.0}


@pytest.mark.asyncio
async def test_unreadable_tombstone_waits_instead_of_storing_or_dropping(world):
    gate_up(world, UID)
    socket = Socket()
    session = start(socket)
    socket.conversation('recording')
    socket.second(0)
    await until(lambda: held(world))
    world.rows.unreadable = 'deleted_conversations'
    gate_down(world, UID)
    await asyncio.sleep(0.15)
    assert world.bucket.writes == [] and counted(world) == {'held': 1.0}
    world.rows.unreadable = None
    await until(lambda: world.bucket.writes)
    socket.hang_up()
    await asyncio.wait_for(session, 5)
    assert counted(world) == {'held': 1.0, 'stored': 1.0}


@pytest.mark.asyncio
async def test_deleting_the_account_drops_its_audio_without_retries(world):
    world.rows[('account_deletions', UID)] = {'wipe_status': 'running'}
    socket = Socket()
    session = start(socket)
    socket.conversation('recording')
    socket.second(0)
    await until(lambda: counted(world).get('user_deleted') == 1)
    socket.second(1)
    socket.hang_up()
    await asyncio.wait_for(session, 5)
    assert world.attempts == [1000.0] and world.bucket.writes == []
    assert counted(world) == {'held': 1.0, 'user_deleted': 1.0}
    world.journey.finish.assert_called_once_with('success')  # The deletion working as intended.


@pytest.mark.asyncio
async def test_account_deletion_that_can_still_be_cancelled_only_waits(world):
    world.rows[('account_deletions', UID)] = {'wipe_status': 'pending_deletion'}
    socket = Socket()
    session = start(socket)
    socket.conversation('recording')
    socket.second(0)
    await until(lambda: len(world.attempts) >= 3)
    world.rows[('account_deletions', UID)] = {'wipe_status': 'cancelled'}
    await until(lambda: world.bucket.writes)
    socket.hang_up()
    await asyncio.wait_for(session, 5)
    assert counted(world) == {'held': 1.0, 'stored': 1.0}


@pytest.mark.asyncio
async def test_full_budget_keeps_held_audio_and_counts_what_no_longer_fits(world, limits):
    limits(pusher, BUFFERED_AUDIO_MAX_BYTES=2 * SECOND)
    gate_up(world, UID)
    socket = Socket()
    session = start(socket, audio_timeline=2)
    socket.conversation('recording')
    for index in range(3):
        socket.second(index)
        await until(lambda: held(world) > index or counted(world).get('memory_limit'))
    gate_down(world, UID)
    await until(lambda: len(world.bucket.writes) == 2)
    socket.second(3)
    socket.hang_up()
    await asyncio.wait_for(session, 5)
    # Second 2 is lost and counted. Second 3 keeps its own position after the gap.
    assert world.bucket.writes == [
        (f'chunks/{UID}/recording/{1000 + index}.000.batch.bin', pcm(index)) for index in (0, 1, 3)
    ]
    assert counted(world) == {'held': 2.0, 'stored': 2.0, 'memory_limit': 1.0}
    world.failed.assert_called()


@pytest.mark.asyncio
async def test_worker_cut_by_the_socket_drain_accounts_for_held_audio(world, limits):
    limits(pusher, BG_DRAIN_TIMEOUT=0.1)
    gate_up(world, UID)
    socket = Socket()
    session = start(socket)
    socket.conversation('recording')
    socket.second(0)
    await until(lambda: held(world))
    socket.hang_up()
    await asyncio.wait_for(session, 5)
    assert world.bucket.writes == [] and counted(world) == {'held': 1.0, 'interrupted': 1.0}


@pytest.mark.asyncio
async def test_ordinary_failure_after_the_gate_keeps_its_retry_limit(world, monkeypatch):
    gate_up(world, UID)
    socket = Socket()
    session = start(socket)
    socket.conversation('recording')
    socket.second(0)
    await until(lambda: held(world))
    broken = MagicMock(side_effect=RuntimeError('storage unavailable'))
    monkeypatch.setattr(pusher, 'upload_audio_chunks_batch', broken)
    await until(lambda: counted(world).get('upload_failed'))
    socket.hang_up()
    await asyncio.wait_for(session, 5)
    assert broken.call_count == pusher.PRIVATE_CLOUD_SYNC_MAX_RETRIES + 1
    assert counted(world) == {'held': 1.0, 'upload_failed': 1.0}


def test_close_hold_fits_inside_the_socket_drain():
    assert relay.CLOSE_HOLD_SECONDS + 5 <= pusher.BG_DRAIN_TIMEOUT
