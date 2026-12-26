from unittest.mock import Mock

import pytest

from routers import conversations
from utils.other import storage


@pytest.fixture
def recordings(monkeypatch):
    monkeypatch.setenv('BUCKET_MEMORIES_RECORDINGS', 'archive')
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.delenv('PROVIDER_MODE', raising=False)
    monkeypatch.setattr(conversations, '_get_valid_conversation_by_id', Mock())
    client = Mock()
    monkeypatch.setattr(storage, '_get_storage_client', lambda: client)
    return client.bucket.return_value


@pytest.mark.parametrize('present', [True, False])
def test_exists_only(recordings, present):
    obj = recordings.blob.return_value
    obj.exists.return_value = present
    assert conversations.conversation_has_audio_recording('call', 'owner') == {'has_recording': present}
    recordings.blob.assert_called_once_with('owner/call.wav')
    obj.exists.assert_called_once_with(timeout=10)
    obj.download_to_filename.assert_not_called()
    obj.download_as_bytes.assert_not_called()


def test_unconfigured_recording_bucket_returns_false(recordings, monkeypatch):
    monkeypatch.delenv('BUCKET_MEMORIES_RECORDINGS')
    monkeypatch.setattr(storage, 'memories_recordings_bucket', None)
    assert conversations.conversation_has_audio_recording('call', 'owner') == {'has_recording': False}
    recordings.blob.assert_not_called()
