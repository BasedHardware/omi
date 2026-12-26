"""A stored voice sample is read in memory, and the recording check needs no download."""

import numpy as np
import pytest
from google.cloud.exceptions import NotFound

from database import owner_profile_updates as recovery_db
from routers import conversations as conversation_routes
from utils.other import storage
from utils.stt import owner_profile


class _Blob:
    def __init__(self, body):
        self.body = body

    def exists(self, *, timeout):
        assert timeout == 10
        return self.body is not None

    def download_as_bytes(self):
        if self.body is None:
            raise NotFound('absent')
        return self.body

    def download_to_filename(self, _path):
        raise AssertionError('audio written to disk')


@pytest.fixture
def blobs(monkeypatch):
    rows = {}
    bucket = type('Bucket', (), {'blob': lambda self, path: _Blob(rows.get(path))})()
    client = type('Client', (), {'bucket': lambda self, name: bucket})()
    monkeypatch.setattr(storage, '_get_storage_client', lambda: client)
    monkeypatch.setattr(storage, 'speech_profiles_bucket', 'synthetic')
    monkeypatch.setattr(storage, 'memories_recordings_bucket', 'synthetic')
    return rows


@pytest.mark.parametrize('stored', [True, False])
def test_owner_voiceprint_is_rebuilt_from_bytes(blobs, monkeypatch, stored):
    if stored:
        blobs['u/speech_profile.wav'] = b'enrolled'
    monkeypatch.setattr(recovery_db, 'get_user_speaker_embedding_recovery_state', lambda uid: (None, None))
    monkeypatch.setattr(recovery_db, 'recover_user_speaker_embedding', lambda *a, **kw: True)
    heard = []

    def extract(audio, _name):
        heard.append(audio)
        return np.array([[1.0, 0.0]])

    vector = owner_profile.load_owner_embedding('u', stored_embedding=None, extractor=extract)
    assert (vector is not None) is stored
    assert heard == ([b'enrolled'] if stored else [])


@pytest.mark.parametrize('stored', [True, False])
def test_recording_check_answers_without_a_download(blobs, monkeypatch, stored):
    if stored:
        blobs['u/c1.wav'] = b'recording'
    monkeypatch.setattr(conversation_routes, '_get_valid_conversation_by_id', lambda *a, **kw: {})
    assert conversation_routes.conversation_has_audio_recording('c1', uid='u') == {'has_recording': stored}
