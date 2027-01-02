"""POST /v3/upload-audio runs VAD and an embedding, so it is rate limited and takes one file."""

import io
import wave
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import speech_profile
from tests.unit.fixtures.counting_rate_limiter import install_counting_limiter


def _wav() -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, 'wb') as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(16000)
        out.writeframes(b'\0\0' * 16000 * 6)
    return buffer.getvalue()


@pytest.fixture
def upload(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    install_counting_limiter(monkeypatch)
    embedding = Mock()
    embedding.return_value.flatten.return_value.tolist.return_value = [0.1]
    monkeypatch.setattr(speech_profile, 'extract_embedding', embedding)
    monkeypatch.setattr(speech_profile, 'apply_vad_for_speech_profile', Mock())
    monkeypatch.setattr(speech_profile, 'set_user_speaker_embedding', Mock())
    monkeypatch.setattr(speech_profile, 'upload_profile_audio', Mock(return_value='https://storage.invalid/p.wav'))
    monkeypatch.setattr(speech_profile, 'set_speech_profile_duration', Mock())
    app = FastAPI()
    app.include_router(speech_profile.router)
    app.dependency_overrides[speech_profile.auth.get_current_user_uid] = lambda: 'uid1'
    return TestClient(app), embedding


def test_eleventh_upload_in_an_hour_is_refused(upload):
    client, embedding = upload
    files = {'file': ('sample.wav', _wav(), 'audio/wav')}

    statuses = [client.post('/v3/upload-audio', files=files).status_code for _ in range(11)]

    assert statuses == [200] * 10 + [429]
    assert embedding.call_count == 10


def test_a_second_file_part_is_refused_before_any_embedding(upload):
    client, embedding = upload
    sample = _wav()

    response = client.post(
        '/v3/upload-audio',
        files=[('file', ('a.wav', sample, 'audio/wav')), ('extra', ('b.wav', sample, 'audio/wav'))],
    )

    assert response.status_code == 400
    embedding.assert_not_called()
