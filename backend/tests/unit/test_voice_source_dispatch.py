"""Provider workers check the current voice source before each request."""

from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

from tests.unit import test_speaker_learning_pool as pool
from tests.unit.test_speaker_learning_pool import world  # noqa: F401
from tests.unit.test_speaker_tag_prompts_service import NOW
from tests.unit.test_voice_prompt_source import PCM, TEXT, clip  # noqa: F401
from utils import speaker_sample
from utils.speaker_tag_prompts import service
from utils.stt import batch_language, pre_recorded as stt, server_text_send, speaker_embedding, vendor_guard


@pytest.mark.parametrize('field', [None, 'deleted', 'discarded', 'is_locked'])
@pytest.mark.parametrize('phase', ['queued', 'retry'])
def test_provider_uses_current_source(monkeypatch, clip, phase, field):  # noqa: F811
    cache, _ = clip
    row = {'id': 'c', 'language': 'en', 'updated_at': NOW}
    current = dict(row)
    posts = []
    run = speaker_sample.run_blocking

    def change():
        if field:
            current[field] = True

    async def queue(executor, fn, *args, **kwargs):
        if phase == 'queued':
            change()
        return await run(executor, fn, *args, **kwargs)

    def post(*args, **kwargs):
        posts.append(current.get(field))
        change()
        raise httpx.ConnectError('retry')

    monkeypatch.setenv('MODULATE_API_KEY', 'synthetic')
    monkeypatch.setenv('PRERECORDED_SONIOX_FAILOVER_ENABLED', 'false')
    monkeypatch.setattr(stt, '_fail_fast_retry_sleep', lambda: None)
    monkeypatch.setattr(stt, 'get_prerecorded_provider', lambda *a, **k: stt.ModulatePrerecordedProvider())
    monkeypatch.setattr(stt, 'prerecorded_bytes_route', lambda *a, **k: (None, 'en'))
    monkeypatch.setattr(stt.httpx.Client, 'post', post)
    monkeypatch.setattr(speaker_sample, 'run_blocking', queue)
    monkeypatch.setattr(service, 'get_firestore_client', lambda: None)
    monkeypatch.setattr(service, 'source_deleted', lambda *a: False)
    monkeypatch.setattr(service.conversations_db, 'get_conversation_raw_snapshot', lambda *a, **k: dict(current))
    assert service.verified_clip_pcm('u', row, 0, 6, TEXT, PCM) is None
    if field is None:
        assert len(posts) > 1 and cache  # an unchanged row is retried, and the failed check is remembered
    else:
        assert posts == ([] if phase == 'queued' else [None])
        assert not cache


@pytest.mark.parametrize('field', ['deleted', 'discarded', 'is_locked'])
def test_teaching_worker_checks_before_embedding(world, monkeypatch, field):  # noqa: F811
    pool.set_conversation(world, pool.conversation([pool.seg('s1', 0, 12)]))
    post = Mock()
    monkeypatch.setattr(speaker_embedding, 'get_stt_sync_client', lambda: SimpleNamespace(post=post))
    monkeypatch.setattr(speaker_embedding, '_get_api_url', lambda: 'https://example.invalid')
    monkeypatch.setattr(pool.teaching, 'extract_embedding_from_bytes', speaker_embedding.extract_embedding_from_bytes)
    run = pool.teaching.run_blocking

    async def queue(executor, fn, *args, **kwargs):
        if fn is speaker_embedding.extract_embedding_from_bytes:
            world.store.rows[pool.CONV_PATH][field] = True
        return await run(executor, fn, *args, **kwargs)

    monkeypatch.setattr(pool.teaching, 'run_blocking', queue)
    assert pool.teach() == 'error'
    post.assert_not_called()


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
