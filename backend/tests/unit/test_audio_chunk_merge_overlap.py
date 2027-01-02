"""Playback merge keeps overlapping speech and never rewinds its cursor."""

import pytest

from utils.other import storage

RATE = 16000


def pcm(seconds, value):
    return bytes([value]) * (round(seconds * RATE) * 2)


@pytest.fixture(autouse=True)
def _no_gcs(monkeypatch):
    class _Client:
        def bucket(self, _name):
            return None

    monkeypatch.setattr(storage, '_get_storage_client', lambda: _Client())


def merge(chunks, spans=None):
    """``chunks`` maps start timestamp to PCM; ``spans`` maps it to a v2 span start."""
    listed = []
    for timestamp in chunks:
        entry = {'path': f'chunks/u/c/{timestamp:.3f}.bin', 'timestamp': timestamp}
        if spans:
            entry['span'] = {'start': spans[timestamp]}
        listed.append(entry)
    by_path = {entry['path']: chunks[entry['timestamp']] for entry in listed}
    return storage.download_audio_chunks_and_merge(
        'u', 'c', list(chunks), listed_chunks=listed, chunk_loader=by_path.get
    )


def test_overlapping_spanless_chunk_is_kept_whole():
    assert merge({0.0: pcm(1.0, 1), 0.5: pcm(1.0, 2)}) == pcm(1.0, 1) + pcm(1.0, 2)


def test_nested_short_chunk_does_not_rewind_the_cursor():
    merged = merge({0.0: pcm(1.0, 1), 0.25: pcm(0.1, 2), 1.0: pcm(1.0, 3)})

    assert merged == pcm(1.0, 1) + pcm(0.1, 2) + pcm(1.0, 3)


def test_positive_gap_is_still_silence():
    assert merge({0.0: pcm(1.0, 1), 1.5: pcm(1.0, 2)}) == pcm(1.0, 1) + pcm(0.5, 0) + pcm(1.0, 2)


def test_spanned_chunks_use_span_starts():
    chunks = {0.0: pcm(1.0, 1), 10.0: pcm(1.0, 2), 20.0: pcm(1.0, 3)}
    merged = merge(chunks, spans={0.0: 0.0, 10.0: 0.5, 20.0: 1.502})

    assert merged == pcm(1.0, 1) + pcm(0.5, 2) + bytes(int((1.502 - 1.5) * RATE) * 2) + pcm(1.0, 3)
