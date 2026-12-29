"""The compact storage format must remain invisible to playback and coverage consumers."""

import pytest

from models.audio_file import AudioFile
from utils.audio_timeline import validated_chunk_spans
from utils.conversations.audio_placement import manifest_inventory, prepare_audio_coverage
from utils.other import storage
from utils.sync import playback
from utils.speaker_tag_prompts.clips import v2_relevant_timestamps

BOUNDS = [(10.125, 11.875), (12.5, 13.75)]
FILE = {
    'id': 'f',
    'uid': 'u',
    'conversation_id': 'c',
    'duration': 3.625,
    'chunk_timestamps': [10.1249, 12.5],
    'chunk_spans': [dict(start=a, end=b) for a, b in BOUNDS],
}
PACKED = {**FILE, 'chunk_spans': 'z1:eJxzUHFgAAEH9QMQWpMBQms3gGkAOpEDIA=='}


def test_detail_preserves_exact_keys_and_bounds():
    assert AudioFile(**PACKED) == AudioFile(**FILE)


def test_coverage_and_clips_see_the_gap():
    assert validated_chunk_spans([PACKED]) == BOUNDS
    assert manifest_inventory([PACKED]) == list(zip(FILE['chunk_timestamps'], BOUNDS))
    assert prepare_audio_coverage([PACKED]).validated
    assert v2_relevant_timestamps({'audio_files': [PACKED]}, 10.5, 11) == [10.1249]


@pytest.mark.parametrize('source', [False, True])
def test_storage_encoding_cannot_change_artifact_identity(monkeypatch, source):
    monkeypatch.setattr(storage, 'playback_on_demand', lambda: False)
    fingerprint = storage.compute_audio_files_fingerprint
    assert fingerprint([PACKED], source_identity=source) == fingerprint([FILE], source_identity=source)


@pytest.mark.parametrize('bad', ['z2:', 'z1:not-a-stream', PACKED['chunk_spans'][:-4], PACKED['chunk_spans'] + 'a'])
def test_invalid_data_cannot_authorize_an_artifact(bad):
    files = [{**PACKED, 'chunk_spans': bad}]
    assert validated_chunk_spans(files) is None
    assert manifest_inventory(files) is None
    assert not prepare_audio_coverage(files).validated
    with pytest.raises(ValueError):
        storage.compute_audio_files_fingerprint(files, source_identity=True)


def test_wrong_count_refuses_instead_of_truncating():
    with pytest.raises(ValueError):
        AudioFile(**{**PACKED, 'chunk_timestamps': [10.125]})


def test_damaged_playback_is_unavailable_not_empty(monkeypatch):
    damaged = [dict(PACKED, chunk_spans='z1:bad')]
    monkeypatch.setattr(playback, 'is_audio_merge_dispatch_enabled', lambda: True)
    monkeypatch.setattr(
        playback, 'enqueue_conversation_audio_merge', lambda *a, **kw: pytest.fail('queued broken file')
    )
    monkeypatch.setattr(playback, '_get_audio_urls_via_artifacts', lambda *a: pytest.fail('looked up broken file'))
    assert playback.precache_audio_files('u', 'c', damaged)['status'] == 'unavailable'
    result = playback.get_audio_signed_urls('u', 'c', damaged)
    assert result['conversation_audio']['status'] == 'unavailable'
    assert result['audio_files'][0]['status'] == 'unavailable'
