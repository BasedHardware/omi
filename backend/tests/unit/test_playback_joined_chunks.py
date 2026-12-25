"""A conversation still plays when its sound was merged from chunks with a tiny gap between them."""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from utils.conversations.v3 import audio
from utils.other import storage
from utils.sync import playback

AT = datetime.fromtimestamp(1000, timezone.utc)
CHUNK = b'\1\0' * 80000  # 5 seconds


class Mp3:
    def __init__(self, data, **_kwargs):
        self.data = data

    def export(self, buffer, **_kwargs):
        buffer.write(self.data)


@pytest.mark.parametrize(
    ('starts', 'end', 'ready'),
    [
        ([1000.0, 1005.0], 10.0, True),
        ([1000.0, 1005.0006], 10.0006, True),
        ([1000.0, 1005.0006, 1010.0012], 15.0012, True),
        ([1000.0, 1005.0006], 10.0026, False),
        ([1000.0], 5.0006, False),
    ],
)
def test_a_piece_may_end_in_the_gap_that_the_merge_dropped(monkeypatch, starts, end, ready):
    """The merge joins chunks up to 1 ms apart, so the file is a few samples shorter than its recorded length."""
    chunks = [
        {
            'timestamp': start,
            'path': f'chunks/u/r/{start:.3f}.enc',
            'span': {'start': start, 'samples': 80000, 'sample_rate': 16000},
        }
        for start in starts
    ]
    monkeypatch.setattr(storage, '_get_storage_client', lambda: SimpleNamespace(bucket=lambda _name: None))
    monkeypatch.setattr(storage, 'list_audio_chunks', lambda *_args, **_kwargs: chunks)
    monkeypatch.setattr(storage, 'download_and_decode_chunk_blob', lambda *_args, **_kwargs: CHUNK)
    monkeypatch.setattr(playback, 'AudioSegment', Mp3)
    part = {
        'piece': {'recording_id': 'r', 'audio_file_id': 'f', 'start': 0, 'end': end},
        'recording_id': 'r',
        'source': {'id': 'f', 'chunk_timestamps': starts, 'duration': end},
        'origin': AT,
        'intervals': [(0, end)],
    }
    conversation = {'started_at': AT, '_v3_playback_parts': [part]}
    if ready:
        sound, spans = audio.build_artifact('u', conversation)
        assert sound == CHUNK * len(starts)
        assert [span['len'] for span in spans] == [5.0 * len(starts)]
    else:
        with pytest.raises(audio.V3PieceNotReady):
            audio.build_artifact('u', conversation)
