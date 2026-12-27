"""Voice prompts check the current source before cached evidence and before saving it."""

import hashlib
from unittest.mock import Mock

import pytest

from tests.unit.test_speaker_tag_prompts_router import _client, router_module
from tests.unit.test_speaker_tag_prompts_service import NOW, World
from utils.speaker_tag_prompts import service

PCM = b'\x01\x00' * (service.CLIP_SAMPLE_RATE * 6)
TEXT = 'one two three four five six'


@pytest.fixture
def clip(monkeypatch):
    cache = {}
    monkeypatch.setattr(service.redis_db, 'get_generic_cache', cache.get)
    monkeypatch.setattr(service.redis_db, 'set_generic_cache', lambda k, v, ttl: cache.update({k: v}))
    row = {'id': 'c', 'language': 'en'}
    return cache, lambda: service.verified_clip_pcm('u', row, 0, 6, TEXT, PCM)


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
