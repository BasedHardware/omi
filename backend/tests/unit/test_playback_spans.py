"""The compact storage format must remain invisible to playback and coverage consumers."""

import pytest

from models.audio_file import AudioFile
from utils.conversations.v3 import audio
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


def test_mixed_files_keep_healthy_playback(monkeypatch):
    files = [dict(PACKED, id='bad', chunk_spans='z1:bad'), PACKED]
    monkeypatch.setattr(playback, 'is_audio_merge_dispatch_enabled', lambda: True)
    monkeypatch.setattr(playback, 'get_playback_artifact_signed_url', lambda u, c, key: 'cached-' + key)
    monkeypatch.setattr(playback, '_conversation_audio_urls_entry', lambda *a: pytest.fail('combined artifact'))
    urls = playback.get_audio_signed_urls('u', 'c', files)
    assert [f['status'] for f in urls['audio_files']] == ['unavailable', 'cached']
    assert urls['conversation_audio']['status'] == 'unavailable'
    queued = []
    monkeypatch.setattr(playback, 'enqueue_conversation_audio_merge', lambda u, c, parts, **kw: queued.extend(parts))
    assert playback.precache_audio_files('u', 'c', files)['audio_file_count'] == 1
    assert queued == [FILE]


def test_damaged_source_cannot_hide_a_claimed_window(monkeypatch):
    files = [dict(PACKED, id='bad', chunk_spans='z1:bad'), PACKED, dict(PACKED, id='more')]
    owner = {
        'id': 'c',
        'audio_files': [dict(FILE, id=f['id'], recording_id='r') for f in files],
        'recording_pieces': [dict(recording_id='r', audio_file_id=f['id'], start=0, end=1) for f in files],
    }
    recording = {'id': 'r', 'recording': True, 'claims': [{'conversation_id': 'c'}], 'audio_files': files}
    monkeypatch.setattr(audio.conversations_db, 'get_conversation', lambda u, c: owner if c == 'c' else recording)
    monkeypatch.setattr(audio, 'audio_allowed', lambda *a, **kw: True)
    monkeypatch.setattr(audio, 'playback_origin', lambda *a: 10)
    healthy = {**owner, 'audio_files': owner['audio_files'][1:], 'recording_pieces': owner['recording_pieces'][1:]}
    packed = {**healthy, 'audio_files': [dict(f, chunk_spans=PACKED['chunk_spans']) for f in healthy['audio_files']]}
    monkeypatch.setattr(audio.conversations_db, 'get_conversation', lambda u, c: healthy if c == 'c' else recording)
    plain_snapshot = audio.playback_snapshot('u', healthy)
    monkeypatch.setattr(audio.conversations_db, 'get_conversation', lambda u, c: packed if c == 'c' else recording)
    assert audio.playback_snapshot('u', packed) == {**plain_snapshot, 'audio_files': packed['audio_files']}
    monkeypatch.setattr(audio.conversations_db, 'get_conversation', lambda u, c: owner if c == 'c' else recording)
    snap = audio.playback_snapshot('u', owner)
    bad, good, _ = snap['_v3_playback_parts']
    assert bad['damaged'] and 'source' not in bad
    assert good['source'] == FILE and good['intervals'] == [(0, 1)]

    def sign_trimmed(u, c, files, snapshot):
        assert [p['source']['id'] for p in snapshot['_v3_playback_parts'] if 'source' in p] == ['f', 'more']
        return {'status': 'cached', 'signed_url': 'https://storage.googleapis.com/trimmed'}

    monkeypatch.setattr(playback, '_conversation_audio_urls_entry', sign_trimmed)
    urls = playback.get_audio_signed_urls('u', 'c', owner['audio_files'], owner)
    assert [f['id'] for f in urls['audio_files']] == ['bad']
    assert urls['audio_files'][0]['status'] == 'unavailable'
    assert urls['conversation_audio']['signed_url'].endswith('/trimmed')


@pytest.mark.parametrize('pieces', [None, []])
def test_broken_alias_without_windows_is_unavailable(monkeypatch, pieces):
    files = [dict(PACKED, recording_id='r', chunk_spans='z1:bad')]
    owner = {'id': 'c', 'recording_pieces': pieces, 'audio_files': files}
    monkeypatch.setattr(audio.conversations_db, 'get_conversation', lambda *_: owner)
    monkeypatch.setattr(audio, 'audio_allowed', lambda *a, **kw: True)
    monkeypatch.setattr(playback, 'get_conversation_playback_unavailable_fingerprint', lambda *_: None)
    monkeypatch.setattr(playback, 'enqueue_conversation_artifact_build', lambda *a, **kw: pytest.fail('no windows'))
    urls = playback.get_audio_signed_urls('u', 'c', files, owner)
    assert urls['audio_files'][0]['status'] == urls['conversation_audio']['status'] == 'unavailable'


def test_damaged_download_refuses_even_a_cached_file(monkeypatch):
    def cached(*args, **kwargs):
        pytest.fail('attempted to serve damaged file')

    monkeypatch.setattr(playback, 'is_audio_merge_dispatch_enabled', lambda: True)
    monkeypatch.setattr(playback, '_get_artifact_download_payload', cached)
    response = playback.download_audio_file_response(
        'u', 'c', 'f', dict(PACKED, chunk_spans='z1:bad'), playback.Request({'type': 'http'}), 'wav'
    )
    assert response.status_code == 202 and b'unavailable' in response.body
