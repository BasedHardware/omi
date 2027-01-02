"""A session end stores refused audio before its conversation completes, when one retry can (SCA-10543).

Completion lets a merge delete the source, and a write that lands later is refused. These run the real
session runtime over the storage fences and the in-memory store of ``test_live_audio_hold``.
"""

import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from google.api_core.exceptions import ServiceUnavailable

import routers.listen.runtime as runtime_module
from tests.unit.test_live_audio_hold import delete_conversation, gate_down, gate_up, speak, stored, world  # noqa: F401
from tests.unit.test_live_cost_router import controls  # noqa: F401
from tests.unit.test_live_recovery_shutdown_tail import (
    ClientSocket,
    make_runtime,
    stub_transcript_persistence,
    wire_providers,
)
from tests.unit.test_live_replay_provider_pairs import stop, until
from tests.unit.test_parakeet_window_live import Client, receiver, runtime  # noqa: F401
from utils.other import live_audio_hold as hold
from utils.stt import parakeet_window as window, streaming as st

UID, SPOKEN = 'shutdown-tail', [0.0, 1.0, 2.0]


@pytest.fixture
async def refused(world, monkeypatch):  # noqa: F811
    """A live session with one refused pack. ``end`` disconnects and returns what completion saw."""
    monkeypatch.setenv('STT_FAILOVER_RECOVERY_ENABLED', 'true')
    monkeypatch.setattr(st, 'stt_service_models', ['parakeet-window', 'soniox'])
    monkeypatch.setattr(window, 'get_stt_client', lambda: Client())
    ws, raws, seen = ClientSocket(), [], SimpleNamespace(finalizing=None, stored=None, seconds=None)
    ws.query_params = {}
    rt = make_runtime(ws, monkeypatch)
    stub_transcript_persistence(rt, [], monkeypatch)
    rt.request.client_device_context = None
    rt.private_cloud_sync_enabled = True
    rt.receiver._teardown_body = AsyncMock()
    wire_providers(monkeypatch, rt, raws, [])
    archive = rt.receiver.raw_archive

    async def complete(conversation_id):
        seen.stored = stored(world, UID)
        return True

    async def end(code=1000):
        started = time.monotonic()
        if code is not None:
            ws.disconnect(code)
        await asyncio.wait_for(run, 20)
        seen.seconds = time.monotonic() - started
        return seen

    call = rt.persistence.call

    async def persist(fn, *args, **kwargs):
        if kwargs.get('read_site') is runtime_module.FirestoreReadSite.LISTEN_RUNTIME_TEARDOWN:
            seen.finalizing = stored(world, UID)  # Teardown starts to finalize the conversation here.
        return await call(fn, *args, **kwargs)

    rt.persistence.call = persist
    rt.conversations.process_conversation = complete
    # A long pause, so only the session end itself can bring the retry forward.
    monkeypatch.setattr(hold, 'RETRY_FIRST_SECONDS', 5.0)
    run = asyncio.create_task(rt.run())
    await until(lambda: rt.receiver.stt_socket is not None)
    await speak(archive, 0, len(SPOKEN), 'conv-1')
    gate_up(world, UID)
    await archive.flush(next(iter(archive.packs)))
    await until(lambda: archive.failed and not archive.inflight)
    yield SimpleNamespace(archive=archive, end=end, world=world, ws=ws, rt=rt)
    run.cancel()
    await asyncio.gather(run, return_exceptions=True)
    await stop(raws)


@pytest.mark.asyncio
async def test_a_slow_retry_is_stored_before_the_conversation_completes(refused):
    refused.world.bucket.before_upload = lambda name: time.sleep(0.3)
    gate_down(refused.world, UID)
    assert (await refused.end()).stored == SPOKEN
    delete_conversation(refused.world, UID, 'conv-1')  # A merge right after completion has everything to copy.
    assert not refused.archive.uncommitted


@pytest.mark.asyncio
async def test_a_refusal_from_before_the_disconnect_does_not_count_as_the_last_try(refused, monkeypatch):
    """The disconnect arrives while the refusal is still being classified, so ``failed`` is not set yet."""
    archive, reading, release = refused.archive, asyncio.Event(), asyncio.Event()
    gate_down(refused.world, UID)
    archive._retry_now.set()
    await until(lambda: not archive.uncommitted and not archive.failed)
    gate_up(refused.world, UID)
    deleted_by_user = hold.deleted_by_user

    async def slow_lookup(*args):
        reading.set()
        await release.wait()
        return await deleted_by_user(*args)

    monkeypatch.setattr(hold, 'deleted_by_user', slow_lookup)
    await speak(archive, 3, 2, 'conv-1')
    await archive.flush(next(iter(archive.packs)))
    await asyncio.wait_for(reading.wait(), 5)
    assert not archive.failed
    ending = asyncio.create_task(refused.end())
    await until(lambda: archive._ends_at is not None)
    gate_down(refused.world, UID)
    release.set()
    seen = await ending
    assert seen.finalizing == seen.stored == [0.0, 1.0, 2.0, 3.0, 4.0]


@pytest.mark.asyncio
@pytest.mark.parametrize('close', ['server error', 1006])
async def test_an_error_close_also_stores_the_audio_before_the_conversation_is_finalized(refused, close):
    """The runtime cancels the receiver at once after these, in the middle of the retry."""
    refused.world.bucket.before_upload = lambda name: time.sleep(1.5)
    gate_down(refused.world, UID)
    if close == 'server error':
        refused.archive._moving = ServiceUnavailable('second fault')
        refused.ws.feed_audio(b'\1\0' * 1600)
        seen = await refused.end(None)
    else:
        seen = await refused.end(close)
    assert seen.finalizing[:3] == SPOKEN  # The server error also needs one more frame, which is stored too.
    assert refused.rt.state.close_code == (1011 if close == 'server error' else 1006)


@pytest.mark.asyncio
async def test_a_retry_that_is_already_running_gets_the_same_wait(refused, monkeypatch):
    monkeypatch.setattr(hold, 'SETTLE_WAIT_SECONDS', 0.1)  # The limit for audio that was never refused.
    refused.world.bucket.before_upload = lambda name: time.sleep(0.3)
    gate_down(refused.world, UID)
    refused.archive._retry_now.set()
    await until(lambda: refused.archive.inflight)
    assert (await refused.end()).stored == SPOKEN


@pytest.mark.asyncio
async def test_a_second_refusal_ends_the_wait_and_the_hold_goes_on(refused):
    seen = await refused.end()
    assert seen.stored == [] and seen.seconds < 3
    assert refused.archive.uncommitted
    gate_down(refused.world, UID)
    refused.archive._retry_now.set()
    await asyncio.wait_for(refused.archive._settler, 8)
    assert stored(refused.world, UID) == SPOKEN


@pytest.mark.asyncio
async def test_the_session_deadline_still_bounds_a_hung_retry(refused, monkeypatch):
    monkeypatch.setattr(runtime_module.receiver_module, 'SHUTDOWN_DELIVERY_SECONDS', 0.2)
    monkeypatch.setattr(runtime_module.receiver_module, 'SHUTDOWN_CLEANUP_SECONDS', 0.2)
    refused.world.bucket.before_upload = lambda name: time.sleep(1.5)
    gate_down(refused.world, UID)
    seen = await refused.end()
    assert seen.stored == [] and seen.seconds < 1.5
    await asyncio.wait_for(refused.archive._settler, 8)  # Leaving early gives up the wait, not the audio.
    assert stored(refused.world, UID) == SPOKEN
