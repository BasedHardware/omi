"""A person's stored voice samples match the committed profile."""

import asyncio
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

from tests.unit import test_speaker_learning_pool as pool
from tests.unit.test_speaker_learning_pool import world  # noqa: F401
from utils.stt import speaker_embedding


def test_teaching_embedding_uses_private_result(world, monkeypatch):
    pool.set_conversation(world, pool.conversation([pool.seg('s1', 0, 12)]))
    monkeypatch.setattr(pool.teaching, 'extract_embedding_from_bytes', speaker_embedding.extract_embedding_from_bytes)
    monkeypatch.setattr(speaker_embedding, '_get_api_url', lambda: 'https://example.invalid')
    monkeypatch.setattr(speaker_embedding, '_cached', lambda *a: ('key', None))
    put = Mock()
    monkeypatch.setattr(speaker_embedding.embedding_cache, 'put', put)

    def post(*a, **k):
        world.store.rows[pool.CONV_PATH]['deleted'] = True
        return httpx.Response(200, json=[1, 0], request=httpx.Request('POST', 'https://example.invalid'))

    monkeypatch.setattr(speaker_embedding, 'get_stt_sync_client', lambda: SimpleNamespace(post=post))
    assert pool.teach() == 'error'
    put.assert_not_called()


@pytest.mark.parametrize('committed', [False, True])
def test_staged_sample_reconciled_with_profile(world, monkeypatch, committed):
    pool.set_conversation(world, pool.conversation([pool.seg('s1', 0, 12)]))
    store = pool.users.replace_person_speech_profile

    def publish(*args, **kwargs):
        if committed:
            assert store(*args, **kwargs) == []
        raise RuntimeError('transaction unavailable')

    monkeypatch.setattr(pool.users, 'replace_person_speech_profile', publish)
    assert pool.teach() == 'error'
    assert len(world.uploads) == 1
    assert world.deleted == ([] if committed else world.uploads)


@pytest.fixture
def storage_calls(monkeypatch):
    calls = []
    submit = pool.teaching.storage_executor.submit

    def track(*args, **kwargs):
        future = submit(*args, **kwargs)
        calls.append(future)
        return future

    monkeypatch.setattr(pool.teaching.storage_executor, 'submit', track)
    return calls


async def test_cancelled_upload_reconciles_sample(world, monkeypatch, storage_calls):
    pool.set_conversation(world, pool.conversation([pool.seg('s1', 0, 12)]))
    loop = asyncio.get_running_loop()
    task = asyncio.current_task()
    upload = pool.teaching.upload_person_speech_sample_from_bytes

    def cancel(*args):
        loop.call_soon_threadsafe(task.cancel)
        return upload(*args)

    monkeypatch.setattr(pool.teaching, 'upload_person_speech_sample_from_bytes', cancel)
    with pytest.raises(asyncio.CancelledError):
        await pool.teaching.extract_speaker_samples(pool.UID, pool.PERSON, pool.CONV, ['s1'])
    await asyncio.wrap_future(storage_calls[-1])
    assert len(world.uploads) == 1
    samples = world.store.rows[pool.PERSON_PATH].get('speech_samples') or []
    assert (samples, world.deleted) in [(world.uploads, []), ([], world.uploads)]


def test_loop_shutdown_during_store_keeps_published_sample(world, monkeypatch, storage_calls):
    pool.set_conversation(world, pool.conversation([pool.seg('s1', 0, 12)]))
    started, resume = threading.Event(), threading.Event()
    authorize = pool.users.person_teaching_authorized

    def pause_transaction(*args, **kwargs):
        started.set()
        assert resume.wait(10)
        return authorize(*args, **kwargs)

    monkeypatch.setattr(pool.users, 'person_teaching_authorized', pause_transaction)

    async def stop_during_store():
        task = asyncio.create_task(pool.teaching.extract_speaker_samples(pool.UID, pool.PERSON, pool.CONV, ['s1']))
        assert await asyncio.to_thread(started.wait, 5)
        assert not task.done()

    try:
        asyncio.run(stop_during_store())
    finally:
        resume.set()
    storage_calls[-1].result(timeout=5)
    assert len(world.uploads) == 1 and not world.deleted
    assert world.store.rows[pool.PERSON_PATH]['speech_samples'] == world.uploads
