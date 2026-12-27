"""Voice evidence uses the current source in provider workers and caches."""

import asyncio
import hashlib
import threading
from unittest.mock import Mock

import httpx
import pytest

from tests.unit import test_speaker_learning_pool as pool
from tests.unit.test_speaker_tag_prompts_router import _client, router_module
from tests.unit.test_speaker_learning_pool import world  # noqa: F401
from tests.unit.test_speaker_tag_prompts_service import NOW, World
from utils import speaker_sample
from utils.speaker_tag_prompts import service
from utils.stt import batch_language, pre_recorded as stt, server_text_send, speaker_embedding, vendor_guard

PCM = b'\x01\x00' * (service.CLIP_SAMPLE_RATE * 6)
TEXT = 'one two three four five six'


@pytest.fixture
def clip(monkeypatch):
    cache = {}
    monkeypatch.setattr(service.redis_db, 'get_generic_cache', cache.get)
    monkeypatch.setattr(service.redis_db, 'set_generic_cache', lambda k, v, ttl: cache.update({k: v}))
    row = {'id': 'c', 'language': 'en'}
    return cache, lambda: service.verified_clip_pcm('u', row, 0, 6, TEXT, PCM)


@pytest.mark.parametrize('phase', ['queued', 'retry'])
def test_provider_uses_current_source(monkeypatch, clip, phase):
    cache, verify = clip
    deleted = False
    posts = []
    run = speaker_sample.run_blocking

    async def queue(executor, fn, *args, **kwargs):
        nonlocal deleted
        deleted = phase == 'queued'
        return await run(executor, fn, *args, **kwargs)

    def post(*args, **kwargs):
        nonlocal deleted
        posts.append(deleted)
        deleted = True
        raise httpx.ConnectError('retry')

    monkeypatch.setenv('MODULATE_API_KEY', 'synthetic')
    monkeypatch.setenv('PRERECORDED_SONIOX_FAILOVER_ENABLED', 'false')
    monkeypatch.setattr(stt, '_fail_fast_retry_sleep', lambda: None)
    monkeypatch.setattr(stt, 'get_prerecorded_provider', lambda *a, **k: stt.ModulatePrerecordedProvider())
    monkeypatch.setattr(stt, 'prerecorded_bytes_route', lambda *a, **k: (None, 'en'))
    monkeypatch.setattr(stt.httpx.Client, 'post', post)
    monkeypatch.setattr(speaker_sample, 'run_blocking', queue)
    monkeypatch.setattr(service, '_deleted', lambda *a: deleted)
    assert verify() is None
    assert posts == ([] if phase == 'queued' else [False])
    assert not cache


@pytest.mark.parametrize('hit', [False, True])
def test_verdict_requires_current_source(monkeypatch, clip, hit):
    cache, verify = clip
    deleted = hit
    if hit:
        monkeypatch.setattr(
            service.redis_db,
            'get_generic_cache',
            lambda k: {'valid': True, 'pcm_sha256': hashlib.sha256(PCM).hexdigest()},
        )

    async def transcribe(*args, **kwargs):
        nonlocal deleted
        deleted = True
        return TEXT, True, 'ok'

    monkeypatch.setattr(service, '_deleted', lambda *a: deleted)
    monkeypatch.setattr(service, 'verify_and_transcribe_sample', transcribe)
    assert verify() is None
    assert not cache


def test_prompt_read_failure_keeps_list_retryable(monkeypatch, clip):
    cache, _ = clip
    state = World(monkeypatch)
    row = dict(
        id='c',
        started_at=NOW,
        status='completed',
        audio_files=[dict(chunk_timestamps=[NOW.timestamp()], duration=20)],
        transcript_segments=[dict(id='s', speaker_id=1, start=0, end=6, text=TEXT)],
    )
    monkeypatch.setattr(service.conversations_db, 'get_conversations', lambda *a, **k: [row])
    monkeypatch.setattr(service, 'conversation_clip_pcm', lambda *a: PCM)
    read = Mock(side_effect=RuntimeError('unavailable'))
    monkeypatch.setattr(service, '_deleted', read)
    assert service.get_prompts('u', NOW).status == 'no_candidates'
    assert read.called and not cache and 'last_empty_check_at' not in state.state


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

    monkeypatch.setattr(speaker_embedding.httpx, 'post', post)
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


def test_teaching_worker_checks_before_embedding(world, monkeypatch):
    pool.set_conversation(world, pool.conversation([pool.seg('s1', 0, 12)]))
    post = Mock()
    monkeypatch.setattr(speaker_embedding.httpx, 'post', post)
    monkeypatch.setattr(speaker_embedding, '_get_api_url', lambda: 'https://example.invalid')
    monkeypatch.setattr(pool.teaching, 'extract_embedding_from_bytes', speaker_embedding.extract_embedding_from_bytes)
    run = pool.teaching.run_blocking

    async def queue(executor, fn, *args, **kwargs):
        if fn is speaker_embedding.extract_embedding_from_bytes:
            world.store.rows[pool.CONV_PATH]['deleted'] = True
        return await run(executor, fn, *args, **kwargs)

    monkeypatch.setattr(pool.teaching, 'run_blocking', queue)
    assert pool.teach() == 'error'
    post.assert_not_called()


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


@pytest.mark.parametrize('endpoint', [vendor_guard.ENDPOINT_STT, vendor_guard.ENDPOINT_LID])
def test_source_refusal_releases_half_open_trial(monkeypatch, endpoint):
    monkeypatch.setenv('MODULATE_API_KEY', 'synthetic')
    monkeypatch.setattr(batch_language, 'probe_wav', lambda audio: (audio, 1.0))
    now = 1000.0
    monkeypatch.setattr(vendor_guard, '_clock', lambda: now)

    trials = []

    def refuse():
        trials.append(vendor_guard.breaker_refuses(endpoint))
        raise RuntimeError('changed')

    vendor_guard.reset_vendor_guard_for_tests()
    try:
        for _ in range(vendor_guard.BREAKER_FAILURE_THRESHOLD):
            vendor_guard.record_breaker_quota_error(endpoint)
        now += vendor_guard.BREAKER_OPEN_SECONDS + 1
        with server_text_send.sound_of('u', check=refuse), pytest.raises(server_text_send.SourceUnavailable):
            if endpoint == vendor_guard.ENDPOINT_STT:
                stt.modulate_prerecorded_from_bytes(b'RIFF')
            else:
                batch_language.detect(b'RIFF')
        now += vendor_guard.BREAKER_OPEN_SECONDS + 1
        assert trials == [True]
        assert vendor_guard.breaker_allows(endpoint)
    finally:
        vendor_guard.reset_vendor_guard_for_tests()


def test_clip_source_read_is_retryable(monkeypatch, clip):
    cache, _ = clip
    row = dict(
        id='c',
        updated_at=NOW,
        started_at=NOW,
        audio_files=[dict(chunk_timestamps=[NOW.timestamp()], duration=10)],
        transcript_segments=[dict(start=0, end=6, speaker_id=1, text=TEXT)],
    )
    monkeypatch.setattr(router_module, 'deleted_ids', lambda *a: set())
    monkeypatch.setattr(router_module.conversations_db, 'get_conversation', lambda *a: row)
    monkeypatch.setattr(router_module, 'conversation_clip_pcm', lambda *a: PCM)
    monkeypatch.setattr(service, 'get_firestore_client', Mock(side_effect=RuntimeError('unavailable')))
    result = _client(monkeypatch).get('/v1/speaker-tag-prompts/clip', params=dict(conversation_id='c', start=0, end=6))
    assert result.status_code == 503 and result.headers['Retry-After'] and not cache
