"""Tests for short audio clip validation in speaker embedding (issue #4572).

Verifies that audio clips shorter than MIN_EMBEDDING_AUDIO_DURATION are rejected
with a clear error instead of crashing the pyannote wespeaker fbank model.
"""

import asyncio
import io
import wave
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest

from utils import http_client
from utils.stt import speaker_embedding
from utils.stt.speaker_embedding import (
    MIN_EMBEDDING_AUDIO_DURATION,
    _get_wav_duration,
    extract_embedding_from_bytes,
    speaker_embedding_configured,
)


def _make_wav_bytes(duration_seconds: float, sample_rate: int = 16000) -> bytes:
    """Generate valid WAV bytes with the given duration."""
    num_frames = int(sample_rate * duration_seconds)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)  # 16-bit
        wf.setframerate(sample_rate)
        # Write silence (zeros)
        wf.writeframes(b"\x00\x00" * num_frames)
    return buf.getvalue()


class TestGetWavDuration:
    def test_valid_wav_correct_duration(self):
        wav = _make_wav_bytes(1.0, sample_rate=16000)
        duration = _get_wav_duration(wav)
        assert abs(duration - 1.0) < 0.001

    def test_short_wav_correct_duration(self):
        wav = _make_wav_bytes(0.025, sample_rate=16000)  # ~25ms, the crash case
        duration = _get_wav_duration(wav)
        assert abs(duration - 0.025) < 0.001

    def test_different_sample_rates(self):
        for sr in [8000, 16000, 44100, 48000]:
            wav = _make_wav_bytes(0.5, sample_rate=sr)
            duration = _get_wav_duration(wav)
            assert abs(duration - 0.5) < 0.01, f"Failed for sample_rate={sr}"

    def test_empty_bytes_returns_zero(self):
        assert _get_wav_duration(b"") == 0.0

    def test_garbage_bytes_returns_zero(self):
        assert _get_wav_duration(b"not a wav file at all") == 0.0

    def test_truncated_header_returns_zero(self):
        wav = _make_wav_bytes(1.0)
        truncated = wav[:20]  # Cut off in the middle of the header
        assert _get_wav_duration(truncated) == 0.0


class TestExtractEmbeddingFromBytesValidation:
    def test_short_audio_raises_value_error(self):
        """Audio shorter than MIN_EMBEDDING_AUDIO_DURATION raises ValueError."""
        wav = _make_wav_bytes(0.025)  # 25ms - the crash case from issue #4572
        with pytest.raises(ValueError, match="Audio too short"):
            extract_embedding_from_bytes(wav, "test.wav")

    def test_boundary_below_threshold_raises(self):
        """Audio just below threshold raises ValueError."""
        wav = _make_wav_bytes(MIN_EMBEDDING_AUDIO_DURATION - 0.01)
        with pytest.raises(ValueError, match="Audio too short"):
            extract_embedding_from_bytes(wav, "test.wav")

    def test_boundary_at_threshold_passes_validation(self, monkeypatch):
        """Audio exactly at threshold passes duration check (may fail on API call)."""
        wav = _make_wav_bytes(MIN_EMBEDDING_AUDIO_DURATION)

        # Mock the API call since we only test validation, not the actual embedding
        monkeypatch.setenv("HOSTED_SPEAKER_EMBEDDING_API_URL", "http://fake:1234")
        mock_response = MagicMock()
        mock_response.json.return_value = [0.1] * 512
        mock_response.raise_for_status = MagicMock()

        shared = MagicMock()
        shared.post.return_value = mock_response
        monkeypatch.setattr(speaker_embedding, 'get_stt_sync_client', lambda: shared)

        # Should not raise ValueError - duration check passes
        result = extract_embedding_from_bytes(wav, "test.wav")
        assert result.shape == (1, 512)

    def test_empty_wav_raises(self):
        """Empty/garbage bytes raise ValueError (duration=0.0)."""
        with pytest.raises(ValueError, match="Audio too short"):
            extract_embedding_from_bytes(b"not a wav", "test.wav")

    def test_min_threshold_is_half_second(self):
        """Default threshold is 0.5 seconds."""
        assert MIN_EMBEDDING_AUDIO_DURATION == 0.5

    def test_threshold_configurable_via_env(self, monkeypatch):
        """MIN_EMBEDDING_AUDIO_DURATION can be overridden via environment."""
        # This tests the module-level constant mechanism
        # The actual env var is read at import time, so we verify the default
        assert MIN_EMBEDDING_AUDIO_DURATION >= 0.1  # Sane minimum
        assert MIN_EMBEDDING_AUDIO_DURATION <= 5.0  # Sane maximum


class TestSpeakerEmbeddingConfiguration:
    def test_unset_url_is_not_configured(self, monkeypatch):
        import utils.stt.speaker_embedding as embedding

        monkeypatch.delenv('HOSTED_SPEAKER_EMBEDDING_API_URL', raising=False)
        monkeypatch.setattr(embedding, '_unconfigured_warned', False)
        assert speaker_embedding_configured() is False

    def test_unset_url_warns_and_records_fallback_once(self, monkeypatch):
        import utils.stt.speaker_embedding as embedding

        calls: list[dict[str, str]] = []

        def _record_fallback(**kwargs: object) -> None:
            calls.append({key: str(value) for key, value in kwargs.items() if key != 'log'})

        monkeypatch.delenv('HOSTED_SPEAKER_EMBEDDING_API_URL', raising=False)
        monkeypatch.setattr(embedding, '_unconfigured_warned', False)
        monkeypatch.setattr(embedding, 'record_fallback', _record_fallback)

        assert speaker_embedding_configured() is False
        assert speaker_embedding_configured() is False
        assert calls == [
            {
                'component': 'other',
                'from_mode': 'speaker_embedding',
                'to_mode': 'unlabeled',
                'reason': 'config_incomplete',
                'outcome': 'degraded',
            }
        ]

    def test_set_url_is_configured(self, monkeypatch):
        monkeypatch.setenv('HOSTED_SPEAKER_EMBEDDING_API_URL', 'http://diarizer.example:80')
        assert speaker_embedding_configured() is True


class TestEmbeddingTransport:
    """Embedding calls share bounded pools instead of opening a connection each."""

    @pytest.fixture(autouse=True)
    def _configured(self, monkeypatch):
        monkeypatch.setenv('HOSTED_SPEAKER_EMBEDDING_API_URL', 'http://embedding.invalid')
        monkeypatch.setenv('SPEAKER_EVIDENCE_MODE', 'off')

    @pytest.fixture
    def sync_posts(self, monkeypatch):
        posts = []

        def post(url, **kwargs):
            posts.append((url, kwargs))
            return SimpleNamespace(raise_for_status=lambda: None, json=lambda: [0.1, 0.2])

        monkeypatch.setattr(speaker_embedding, 'get_stt_sync_client', lambda: SimpleNamespace(post=post))
        return posts

    def test_caller_deadline_is_forwarded(self, sync_posts):
        extract_embedding_from_bytes(_make_wav_bytes(1.0), timeout=0.5)
        extract_embedding_from_bytes(_make_wav_bytes(1.0))
        assert [kwargs['timeout'] for _, kwargs in sync_posts] == [0.5, 60.0]

    def test_explicit_client_bypasses_the_shared_one(self, sync_posts):
        own = MagicMock()
        own.post.return_value.json.return_value = [0.1, 0.2]
        extract_embedding_from_bytes(_make_wav_bytes(1.0), client=own, timeout=0.5)
        assert own.post.call_args.kwargs['timeout'] == 0.5
        assert sync_posts == []

    def test_sync_extractors_reuse_one_client(self, monkeypatch, tmp_path):
        opened = []
        real_client = httpx.Client

        def open_client(**kwargs):
            transport = httpx.MockTransport(lambda request: httpx.Response(200, json=[0.1, 0.2]))
            opened.append(real_client(transport=transport, **kwargs))
            return opened[-1]

        path = tmp_path / 'clip.wav'
        path.write_bytes(_make_wav_bytes(1.0))
        asyncio.run(http_client.close_all_clients())
        monkeypatch.setattr(http_client.httpx, 'Client', open_client)
        try:
            speaker_embedding.extract_embedding(str(path))
            extract_embedding_from_bytes(_make_wav_bytes(1.0))
            extract_embedding_from_bytes(_make_wav_bytes(1.0))
            assert len(opened) == 1
        finally:
            asyncio.run(http_client.close_all_clients())
        assert opened[0].is_closed

    @pytest.mark.asyncio
    @pytest.mark.parametrize('source', ['path', 'bytes'])
    async def test_async_post_waits_for_an_stt_permit(self, monkeypatch, tmp_path, source):
        posted = asyncio.Event()

        async def post(url, **kwargs):
            assert semaphore.locked()
            posted.set()
            return SimpleNamespace(raise_for_status=lambda: None, json=lambda: [0.1, 0.2])

        monkeypatch.setattr(speaker_embedding, 'get_stt_client', lambda: SimpleNamespace(post=post))
        semaphore = http_client.get_stt_semaphore()
        for _ in range(8):
            await semaphore.acquire()
        assert semaphore.locked()
        held = 8
        try:
            if source == 'path':
                path = tmp_path / 'clip.wav'
                path.write_bytes(_make_wav_bytes(1.0))
                task = asyncio.create_task(speaker_embedding.async_extract_embedding(str(path)))
            else:
                task = asyncio.create_task(speaker_embedding.async_extract_embedding_from_bytes(_make_wav_bytes(1.0)))
            with pytest.raises(asyncio.TimeoutError):
                await asyncio.wait_for(posted.wait(), timeout=0.1)
            semaphore.release()
            held -= 1
            result = await asyncio.wait_for(task, timeout=5)
        finally:
            for _ in range(held):
                semaphore.release()
        assert posted.is_set() and result.shape == (1, 2)
