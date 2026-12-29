"""Stop a real Pusher with playback work still in its process queue."""

import asyncio
import logging
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

import pusher.main as main
from database import conversations
from tests.unit.test_pusher_audio_projection import world
from utils import pusher_playback_coordinator as playback, speaker_learning_jobs
from utils.pusher_audio_projection import PusherAudioProjection
from utils.readiness import ReadinessGate
from utils.ws_drain import PUSHER_DRAIN


@pytest.fixture
def pod(monkeypatch, world):
    ReadinessGate.reset_for_test()
    PUSHER_DRAIN.reset_for_test()
    monkeypatch.setattr(PUSHER_DRAIN, '_sleep', AsyncMock())
    monkeypatch.setattr(playback, '_owner', None)
    monkeypatch.setattr('database.pinecone_mutation_lifecycle.drain_on_shutdown', AsyncMock())
    monkeypatch.setattr(main.task_dates, 'drain', MagicMock())
    monkeypatch.setattr(main, 'close_all_clients', AsyncMock())
    monkeypatch.setattr(playback.record_projection_rebuild, 'retire_observed', MagicMock(return_value=True))
    monkeypatch.setattr(speaker_learning_jobs, 'schedule_person_voice_learning_retry', MagicMock())
    yield SimpleNamespace(client=SimpleNamespace(host='127.0.0.1'))
    PUSHER_DRAIN.reset_for_test()
    ReadinessGate.reset_for_test()


@pytest.mark.asyncio
async def test_shutdown_publishes_queued_playback_lists_before_exit(pod, world, monkeypatch):
    # Hold both workers in discovery until the other lifespan drains finish.
    release = threading.Event()
    loop = asyncio.get_running_loop()
    snapshot = conversations.get_conversation_raw_snapshot

    def read(*args, **kwargs):
        assert release.wait(5)
        return snapshot(*args, **kwargs)

    monkeypatch.setattr(conversations, 'get_conversation_raw_snapshot', read)
    main.task_dates.drain.side_effect = lambda: loop.call_soon_threadsafe(loop.call_later, 0.02, release.set)
    owner = playback.coordinator()
    await main.drain(pod, wait=True)
    for cid in ('first', 'second', 'queued'):
        world.add(100, cid=cid)
        world.add(101, cid=cid)
        assert owner.submit('u', cid, [], True, None, observed_update_time=cid)
    assert ('u', 'queued') in owner.pending
    try:
        await main.shutdown_event()
    finally:
        release.set()
    assert [row[0]['chunk_timestamps'] for row in world.writes] == [[100, 101]] * 3
    assert playback.record_projection_rebuild.retire_observed.call_count == 3
    assert speaker_learning_jobs.schedule_person_voice_learning_retry.call_count == 3
    assert not owner.pending and not owner.active and not owner.tasks
    main.close_all_clients.assert_awaited_once()


@pytest.mark.asyncio
async def test_shutdown_runs_waiting_close_retry_before_exit(pod, world, monkeypatch):
    owner = playback.coordinator()
    world.add(100)
    original = PusherAudioProjection.refresh
    fail_once = MagicMock(side_effect=[OSError(), None])

    def refresh(*args, **kwargs):
        fail_once()
        return original(*args, **kwargs)

    monkeypatch.setattr(PusherAudioProjection, 'refresh', refresh)
    assert owner.submit('u', 'c', [], True, None, observed_update_time='old')
    await owner.wait_owner('u')
    assert owner.retries
    await main.drain(pod, wait=True)
    await main.shutdown_event()
    assert [row['chunk_timestamps'] for row in world.stored] == [[100]]
    assert not owner.retries


def assert_summary(caplog, finished, dropped, permanent):
    records = [r for r in caplog.records if 'event=playback_drain ' in r.getMessage()]
    assert len(records) == 1
    assert records[0].levelno == logging.WARNING
    assert f'finished={finished} dropped={dropped} permanent={permanent}' in records[0].getMessage()


@pytest.mark.asyncio
async def test_socket_drain_keeps_a_transient_close_retry_and_rechecks_the_list(pod, world, monkeypatch):
    owner = playback.coordinator()
    world.add(100)
    monkeypatch.setattr(playback, 'CLOSE_RETRY_SECONDS', (0.0,))
    original = conversations.update_conversation
    calls = 0

    def racing_update(uid, cid, payload, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError()
        if calls == 2:
            world.add(101)
            # A replacement has saved the longer inventory after our LIST.
            assert PusherAudioProjection(uid).refresh(cid, force=True)
        return original(uid, cid, payload, **kwargs)

    monkeypatch.setattr(conversations, 'update_conversation', racing_update)
    await main.drain(pod, wait=True)
    assert owner.submit('u', 'c', [], True, None, observed_update_time='old')
    async with asyncio.timeout(5):
        while owner.tasks or owner.retries:
            await asyncio.sleep(0.001)
    assert calls == 4  # transient, stale CAS, replacement, then fresh CAS
    assert [row['chunk_timestamps'] for row in world.stored] == [[100, 101]]
    playback.record_projection_rebuild.retire_observed.assert_called_once_with('u', 'c', observed_update_time='old')
    speaker_learning_jobs.schedule_person_voice_learning_retry.assert_called_once_with('u', 'c')


@pytest.mark.asyncio
async def test_stuck_owner_shares_one_deadline_and_cannot_hold_another_close(pod, world, monkeypatch):
    from utils import executors

    monkeypatch.setattr(executors, 'FINISH_ON_SHUTDOWN_SECONDS', 0.1)
    owner = playback.coordinator()
    world.add(100)
    io = playback.run_blocking
    never = asyncio.Event()

    async def stalled(pool, fn, *args, **kwargs):
        if getattr(getattr(fn, '__self__', None), 'uid', None) == 'slow':
            await never.wait()
        return await io(pool, fn, *args, **kwargs)

    monkeypatch.setattr(playback, 'run_blocking', stalled)
    before = {k: playback.CLOSE_RETRIES.labels(k)._value.get() for k in ('drain_finished', 'drain_dropped')}
    await main.drain(pod, wait=True)
    for uid, cid in [('slow', 'held'), ('slow', 'held'), ('u', 'c')]:
        assert owner.submit(uid, cid, [], True, None, observed_update_time='version')
    await asyncio.wait_for(main.shutdown_event(), timeout=1)
    assert [row['chunk_timestamps'] for row in world.stored] == [[100]]
    playback.record_projection_rebuild.retire_observed.assert_called_once_with('u', 'c', observed_update_time='version')
    assert not owner.tasks and not owner.active and not owner.pending and not owner.retries
    assert playback.CLOSE_RETRIES.labels('drain_finished')._value.get() - before['drain_finished'] == 1
    assert playback.CLOSE_RETRIES.labels('drain_dropped')._value.get() - before['drain_dropped'] == 2


@pytest.mark.asyncio
async def test_last_window_retries_discovery_once_but_never_repeats_a_saved_list(pod, world, monkeypatch):
    owner = playback.coordinator()
    world.add(100)
    original = conversations.get_conversation_raw_snapshot
    retire = playback.record_projection_rebuild.retire_observed
    retire.side_effect = OSError()
    failures = iter([True, False])

    def read(*args, **kwargs):
        if next(failures):
            raise OSError()
        return original(*args, **kwargs)

    monkeypatch.setattr(conversations, 'get_conversation_raw_snapshot', read)
    await main.drain(pod, wait=True)
    assert owner.submit('u', 'c', [], True, None, observed_update_time='old')
    await main.shutdown_event()
    assert len(world.writes) == 1
    retire.assert_called_once_with('u', 'c', observed_update_time='old')
    speaker_learning_jobs.schedule_person_voice_learning_retry.assert_called_once_with('u', 'c')
    assert not owner.retries


@pytest.mark.asyncio
async def test_incomplete_close_and_late_submission_have_distinct_outcomes(pod, world, caplog):
    owner = playback.coordinator()
    await main.drain(pod, wait=True)
    assert owner.submit('u', 'empty', [], True, None, observed_update_time='old')
    await main.shutdown_event()
    assert_summary(caplog, 0, 1, 0)
    assert await PusherAudioProjection('u').defer_close_refresh('late')
    assert 'event=playback_drain_late_close' in caplog.text
    assert not world.writes
    playback.record_projection_rebuild.retire_observed.assert_not_called()
