"""A recording is one account's file, so no shared cache may keep the answer."""

import pytest

from utils.sync import playback


@pytest.mark.parametrize(('range_header', 'status'), [(None, 200), ('bytes=0-3', 206), ('bytes=99-', 416)])
def test_recording_downloads_are_not_stored(range_header, status):
    response = playback._stream_audio_response(b'0123456789', 'audio/wav', 'wav', 'c1', 'f1', range_header)
    assert response.status_code == status
    assert response.headers['cache-control'] == 'private, no-store'
