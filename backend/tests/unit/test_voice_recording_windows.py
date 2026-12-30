"""Audio positions used by voice teaching on recordings."""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from utils.conversations import teaching_placement as placement
from utils.speaker_tag_prompts import clips

AT = datetime(2026, 1, 1, tzinfo=timezone.utc)


@pytest.mark.parametrize('mode', ['capture', 'search'])
def test_teaching_window_on_recording(monkeypatch, mode):
    origin = AT.timestamp()
    row = {
        'id': 'r',
        'recording': True,
        'started_at': AT,
        'audio_files': [{'chunk_timestamps': [origin]}],
        'deleted_spans': [{'start': AT, 'end': AT + timedelta(seconds=5)}],
        'transcript_segments': [
            dict(id='s', start=6, end=12, audio_capture_start=origin, audio_capture_end=origin + 6)
        ],
    }
    reads = []

    def read(uid, cid, start, end, rate, **kwargs):
        reads.append((start, end))

    if mode == 'capture':
        monkeypatch.setattr(clips, 'legacy_speaker_clip_pcm', read)
        monkeypatch.setattr(clips, 'prompt_window_covered', lambda *args: True)
        clips.conversation_clip_pcm('u', row, 6, 12, caller='owner_confirmation', prefer_capture=True)
    else:
        monkeypatch.setenv('SPEAKER_TEACHING_TEXT_PLACEMENT', '1')
        monkeypatch.setattr(placement, 'legacy_speaker_clip_pcm', read)
        asyncio.run(placement.recover_teaching_clip('u', row, 6, 12, 'one two three four five six', 'en'))
    assert reads == []
