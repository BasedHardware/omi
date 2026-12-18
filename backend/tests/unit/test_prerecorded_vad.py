"""Pre-recorded Modulate vendor-VAD slicing: trim, restore clock, fall back safely."""

from __future__ import annotations

import io
import time
import wave
from unittest.mock import MagicMock, Mock

import httpx
import pytest
from prometheus_client import REGISTRY

from utils.stt import local_vad, pre_recorded as stt
from utils.stt.prerecorded_deadline import verification_stt_deadline
from utils.stt.vendor_guard import reset_vendor_guard_for_tests


def _wav_bytes(seconds: float = 10.0, *, rate: int = 16000, channels: int = 1) -> bytes:
    frames = int(seconds * rate)
    pcm = b''.join((i % 30000).to_bytes(2, 'little') for i in range(frames * channels))
    output = io.BytesIO()
    with wave.open(output, 'wb') as writer:
        writer.setparams((channels, 2, rate, 0, 'NONE', 'not compressed'))
        writer.writeframes(pcm)
    return output.getvalue()


def _wav_duration(audio: bytes) -> float:
    with wave.open(io.BytesIO(audio)) as reader:
        return reader.getnframes() / reader.getframerate()


def _spans(_pcm: bytes):
    return [{'start': 1.0, 'end': 2.0, 'duration': 1.0}, {'start': 8.0, 'end': 9.0, 'duration': 1.0}]


def _reply(payload: dict):
    if not payload.get('utterances'):
        payload = {**payload, 'text': '', 'duration_ms': 120}
    response = MagicMock()
    response.json.return_value = payload
    response.raise_for_status = MagicMock()
    return response


def _install_http(monkeypatch, post):
    client = MagicMock()
    client.__enter__.return_value = client
    client.__exit__.return_value = False
    client.post.side_effect = post
    monkeypatch.setattr(stt.httpx, 'Client', MagicMock(return_value=client))
    return client


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv('MODULATE_API_KEY', 'synthetic-key')
    monkeypatch.setenv('STT_PRERECORDED_VENDOR_FAIL_FAST', 'true')
    monkeypatch.setenv('PRERECORDED_SONIOX_FAILOVER_ENABLED', 'false')
    monkeypatch.delenv('BATCH_VENDOR_VAD_SLICING_ENABLED', raising=False)
    monkeypatch.setattr(local_vad, 'offline_pcm_speech_segments', _spans)
    reset_vendor_guard_for_tests()
    yield
    reset_vendor_guard_for_tests()


def test_slices_padded_speech_and_restores_word_clock(monkeypatch):
    payload = {
        'utterances': [
            {'text': 'first', 'start_ms': 0, 'duration_ms': 1000, 'speaker': 1, 'language': 'en'},
            {'text': 'seam', 'start_ms': 1200, 'duration_ms': 1000, 'speaker': 2, 'language': 'en'},
            {'text': 'last', 'start_ms': 2000, 'duration_ms': 1000, 'speaker': 1, 'language': 'en'},
        ]
    }
    client = _install_http(monkeypatch, [_reply(payload)])
    original = _wav_bytes()
    before = (
        REGISTRY.get_sample_value(
            'omi_prerecorded_vendor_audio_seconds_total', {'provider': 'modulate', 'endpoint': 'stt', 'outcome': 'ok'}
        )
        or 0
    )
    result = stt.modulate_prerecorded_from_bytes(original, return_language=True)
    assert isinstance(result, tuple)
    words, language = result
    assert language == 'en'
    upload = client.post.call_args.kwargs['files']['upload_file'][1].getvalue()
    assert upload != original
    assert _wav_duration(upload) == pytest.approx(3.0)
    # Padded windows [0.75, 2.25) and [7.75, 9.25): starts on joins belong to the right
    # piece and ends to the left, matching the batch VendorSlice contract.
    assert [(w['text'], w['timestamp']) for w in words] == [
        ('first', [0.75, 1.75]),
        ('seam', [1.95, 8.45]),
        ('last', [8.25, 9.25]),
    ]
    after = (
        REGISTRY.get_sample_value(
            'omi_prerecorded_vendor_audio_seconds_total', {'provider': 'modulate', 'endpoint': 'stt', 'outcome': 'ok'}
        )
        or 0
    )
    assert after - before == pytest.approx(3.0)


def test_retry_reuses_sliced_audio_without_rerunning_vad(monkeypatch):
    error = httpx.Response(503, request=httpx.Request('POST', 'https://modulate.test'))
    client = _install_http(monkeypatch, [error, _reply({'utterances': []})])
    calls = []
    monkeypatch.setattr(local_vad, 'offline_pcm_speech_segments', lambda pcm: calls.append(pcm) or _spans(pcm))
    monkeypatch.setattr(stt, '_fail_fast_retry_sleep', lambda: None)
    original = _wav_bytes()
    assert stt.modulate_prerecorded_from_bytes(original) == []
    assert len(calls) == 1
    assert client.post.call_count == 2
    first = client.post.call_args_list[0].kwargs['files']['upload_file'][1].getvalue()
    second = client.post.call_args_list[1].kwargs['files']['upload_file'][1].getvalue()
    assert first == second and _wav_duration(first) == pytest.approx(3.0)


def test_kill_switch_sends_full_audio(monkeypatch):
    monkeypatch.setenv('BATCH_VENDOR_VAD_SLICING_ENABLED', '0')
    monkeypatch.setattr(local_vad, 'offline_pcm_speech_segments', lambda _pcm: pytest.fail('VAD ran while disabled'))
    client = _install_http(monkeypatch, [_reply({'utterances': []})])
    original = _wav_bytes()
    assert stt.modulate_prerecorded_from_bytes(original) == []
    assert client.post.call_args.kwargs['files']['upload_file'][1].getvalue() == original


def test_no_speech_keeps_full_audio(monkeypatch):
    monkeypatch.setattr(local_vad, 'offline_pcm_speech_segments', lambda _pcm: [])
    client = _install_http(monkeypatch, [_reply({'utterances': []})])
    original = _wav_bytes()
    assert stt.modulate_prerecorded_from_bytes(original) == []
    assert client.post.call_args.kwargs['files']['upload_file'][1].getvalue() == original


@pytest.mark.parametrize(
    'audio',
    [
        b'not-a-wav',
        _wav_bytes(3.0),  # too short to trim
        _wav_bytes(10.0, rate=8000),  # not canonical 16 kHz
        _wav_bytes(10.0, channels=2),  # not mono
    ],
    ids=['invalid', 'short', 'rate', 'channels'],
)
def test_unsupported_audio_falls_back_to_full_bytes(monkeypatch, audio):
    monkeypatch.setattr(
        local_vad, 'offline_pcm_speech_segments', lambda _pcm: pytest.fail('VAD ran on unsupported audio')
    )
    client = _install_http(monkeypatch, [_reply({'utterances': []})])
    assert stt.modulate_prerecorded_from_bytes(audio) == []
    assert client.post.call_args.kwargs['files']['upload_file'][1].getvalue() == audio


def test_vad_failure_falls_back_and_keeps_serving(monkeypatch):
    def boom(_pcm):
        raise RuntimeError('synthetic VAD failure')

    monkeypatch.setattr(local_vad, 'offline_pcm_speech_segments', boom)
    client = _install_http(monkeypatch, [_reply({'utterances': []})])
    original = _wav_bytes()
    assert stt.modulate_prerecorded_from_bytes(original) == []
    assert client.post.call_args.kwargs['files']['upload_file'][1].getvalue() == original


def test_near_deadline_skips_vad(monkeypatch):
    monkeypatch.setattr(local_vad, 'offline_pcm_speech_segments', lambda _pcm: pytest.fail('VAD ran near deadline'))
    client = _install_http(monkeypatch, [_reply({'utterances': []})])
    original = _wav_bytes()
    with verification_stt_deadline(time.monotonic() + 1.0):
        assert stt.modulate_prerecorded_from_bytes(original) == []
    assert client.post.call_args.kwargs['files']['upload_file'][1].getvalue() == original


def test_flac_input_is_decoded_sliced_and_restored(monkeypatch):
    sf = pytest.importorskip('soundfile')
    import numpy as np

    pcm = np.frombuffer(_wav_bytes()[44:], dtype='<i2')
    buffer = io.BytesIO()
    sf.write(buffer, pcm, 16000, format='FLAC', subtype='PCM_16')
    flac = buffer.getvalue()
    payload = {'utterances': [{'text': 'second', 'start_ms': 1500, 'duration_ms': 500, 'speaker': 1, 'language': 'ja'}]}
    client = _install_http(monkeypatch, [_reply(payload)])
    words, language = stt.modulate_prerecorded_from_bytes(flac, return_language=True)
    upload = client.post.call_args.kwargs['files']['upload_file'][1].getvalue()
    assert upload.startswith(b'RIFF') and _wav_duration(upload) == pytest.approx(3.0)
    assert language == 'ja' and words[0]['timestamp'] == [7.75, 8.25]


def test_soniox_failover_receives_original_full_audio(monkeypatch):
    monkeypatch.setenv('PRERECORDED_SONIOX_FAILOVER_ENABLED', 'true')

    failure = httpx.Response(402, text='payment required', request=httpx.Request('POST', 'https://modulate.test'))
    _install_http(monkeypatch, [failure])
    soniox = Mock(return_value=([{'timestamp': [0.0, 1.0], 'speaker': 'SPEAKER_00', 'text': 'recovered'}], 'en'))
    monkeypatch.setattr(stt, 'soniox_transcribe', soniox)
    monkeypatch.setattr(stt, 'record_fallback', Mock())
    original = _wav_bytes()
    words, language = stt.modulate_prerecorded_from_bytes_with_soniox(original, language='en', return_language=True)
    assert language == 'en' and words[0]['text'] == 'recovered'
    assert soniox.call_args.args[0] == original
    assert soniox.call_args.args[1] == pytest.approx(10.0)
