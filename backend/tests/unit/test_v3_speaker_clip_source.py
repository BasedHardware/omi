"""Voice clips of conversations cut from one recording: right folder, right moment, right voice."""

import asyncio
from copy import deepcopy
from datetime import datetime, timezone

import numpy as np
import pytest

from database import conversation_tombstones
from tests.unit import test_speaker_learning_pool as pool
from tests.unit.fixtures.audio_chunk_storage import memory_bucket  # noqa: F401
from tests.unit.test_speaker_learning_pool import world  # noqa: F401
from utils import speaker_audio, speaker_sample
from utils.conversations import teaching_placement
from utils.conversations.v3 import audio
from utils.other import audio_chunks, storage
from utils.speaker_tag_prompts import service
from utils.speaker_tag_prompts.clips import conversation_clip_pcm

UID = 'synthetic-user'
T = 1700000000.0
RATE = 16000


def at(seconds):
    return datetime.fromtimestamp(T + seconds, timezone.utc)


def voice(number, seconds):
    """PCM that names its speaker and never repeats a sample position within a chunk."""
    return (np.arange(round(seconds * RATE)) % 997 + number * 1000).astype(np.int16).tobytes()


def heard(pcm):
    return {int(sample) // 1000 for sample in np.frombuffer(pcm, dtype=np.int16)}


FIRST, SECOND = 1, 2  # The first conversation's voice, then the second's.


def card(cid, left, right, *segments, files=(('r', 'file', 0.0),)):
    return {
        'id': cid,
        'v3_derived': True,
        'started_at': at(left),
        'finished_at': at(right),
        'language': 'en',
        'audio_files': [
            {
                'id': f'{rid}-{fid}-alias',
                'recording_id': rid,
                'recording_file_id': fid,
                'chunk_timestamps': [T + first, T + first + 30],
                'duration': 60,
            }
            for rid, fid, first in files
        ],
        'recording_pieces': [
            {'recording_id': rid, 'audio_file_id': fid, 'start': left - first, 'end': right - first}
            for rid, fid, first in files
        ],
        'transcript_segments': [
            {'id': f's{i}', 'start': a, 'end': b, 'text': 'hello there friend', 'speaker_id': 1, 'is_user': True}
            for i, (a, b) in enumerate(segments)
        ],
        'manual_speaker_assignments': {
            'generation': 1,
            'segments': {f's{i}': {'generation': 1, 'is_user': True} for i in range(len(segments))},
        },
    }


@pytest.fixture
def day(memory_bucket, monkeypatch):  # noqa: F811
    """One recording of 60 s: conversation a (first voice) until 30 s, conversation b (second voice) after."""
    bucket = memory_bucket.bucket

    def store(rid, first, number):
        blob = bucket.blob(f'chunks/{UID}/{rid}/{T + first:.3f}.bin')
        blob.data = voice(number, 30)
        blob.metadata = storage.span_blob_metadata({'start': T + first, 'samples': 30 * RATE, 'sample_rate': RATE})
        memory_bucket.objects[blob.name] = blob

    store('r', 0, FIRST)
    store('r', 30, SECOND)
    rows = {
        'a': card('a', 0, 30, (2, 10)),
        'b': card('b', 30, 60, (2, 10)),
        'r': {
            'id': 'r',
            'recording': True,
            'started_at': at(0),
            'audio_files': [{'id': 'file', 'chunk_timestamps': [T, T + 30], 'duration': 60}],
            'claims': [
                {'conversation_id': 'a', 'start': at(0), 'end': at(30)},
                {'conversation_id': 'b', 'start': at(30), 'end': at(60)},
            ],
        },
    }
    monkeypatch.setattr(audio.conversations_db, 'get_conversation', lambda uid, cid, **k: deepcopy(rows.get(cid)))
    monkeypatch.setattr(conversation_tombstones, 'is_deleted', lambda uid, cid: False)
    memory_bucket.rows, memory_bucket.store = rows, store
    return memory_bucket


@pytest.mark.parametrize('cid, number, first', [('a', FIRST, 0), ('b', SECOND, 30)])
def test_each_conversation_of_a_shared_recording_gets_its_own_voice(day, cid, number, first):
    pcm = conversation_clip_pcm(UID, day.rows[cid], 2, 10)
    assert heard(pcm) == {number}
    assert pcm == voice(number, 30)[2 * RATE * 2 : 10 * RATE * 2]
    assert day.listings == [f'chunks/{UID}/r/']


def test_owner_answer_learns_from_the_answered_conversation(day, monkeypatch):
    clips, pooled = [], []

    async def verify(wav, rate, text, language=None):
        clips.append(wav[44:])
        return text, True, 'ok'

    monkeypatch.setattr(service, 'verify_and_transcribe_sample', verify)
    monkeypatch.setattr(service, 'extract_embedding_from_bytes', lambda *a: np.array([[3.0, 4.0]]))
    monkeypatch.setattr(
        service.voice_profiles_db, 'add_owner_voice_confirmation', lambda *a, **k: pooled.append(a[1]) or 1
    )
    assert asyncio.run(service.store_owner_voice_sample(UID, 'b', ['s0'])) == 'stored'
    assert [heard(clip) for clip in clips] == [{SECOND}] and len(pooled) == 1


def test_a_clip_whose_words_do_not_match_is_never_learned(day, monkeypatch):
    async def verify(wav, rate, text, language=None):
        return None, False, 'text_mismatch: containment=0.20'

    monkeypatch.setattr(service, 'verify_and_transcribe_sample', verify)
    monkeypatch.setattr(
        service.voice_profiles_db, 'add_owner_voice_confirmation', lambda *a, **k: pytest.fail('must not learn')
    )
    assert asyncio.run(service.store_owner_voice_sample(UID, 'b', ['s0'])) == 'rejected_quality'


@pytest.mark.parametrize('start, end', [(-4, 4), (-10, -2), (26, 34)])
def test_a_window_reaching_the_neighbour_has_no_clip(day, start, end):
    b = day.rows['b']
    assert speaker_audio.speaker_clip_pcm(UID, b, T + 30 + start, T + 30 + end) is None
    assert day.reads == []


@pytest.mark.parametrize(
    'change',
    [
        lambda rows: rows.pop('b'),
        lambda rows: rows['b'].update(deleted=True),
        lambda rows: rows['b'].update(is_locked=True),
        lambda rows: rows['b'].update(v3_pending=True),
        lambda rows: rows['b'].update(pre_pairing_quarantined=True),
        lambda rows: rows.pop('r'),
        lambda rows: rows['r'].update(deleted=True),
        lambda rows: rows['r'].update(is_locked=True),
        lambda rows: rows['r'].update(v3_audio_erased=True),
        lambda rows: rows['r'].update(v3_audio_purge_pending=True),
        lambda rows: rows['r'].update(record_audio_removal_pending=True),
        lambda rows: rows['r'].update(record_lane_owner='batch_live_v1', private_cloud_sync_enabled=False),
        lambda rows: rows['r'].update(owner_uid='someone-else'),
        lambda rows: rows['r']['claims'].pop(),
        lambda rows: rows['r'].update(audio_files=[]),
        lambda rows: rows['r'].update(deleted_spans=[{'start': at(35), 'end': at(36)}]),
        lambda rows: rows['r'].update(deleted_spans=[{'start': at(36), 'end': at(35)}]),
        lambda rows: rows['b'].update(recording_pieces=[]),
    ],
)
def test_sound_playback_may_not_use_gives_no_clip(day, change):
    asked = deepcopy(day.rows['b'])  # The caller's copy can be older than the stored rows.
    change(day.rows)
    assert conversation_clip_pcm(UID, asked, 2, 10) is None
    assert day.reads == []


@pytest.mark.parametrize('gone', ['a', 'b', 'r'])
def test_a_pending_deletion_blocks_the_clip(day, monkeypatch, gone):
    monkeypatch.setattr(conversation_tombstones, 'is_deleted', lambda uid, cid: cid == gone)
    assert conversation_clip_pcm(UID, day.rows['b'], 2, 10) is None


def test_a_deletion_elsewhere_in_the_recording_keeps_the_clip(day):
    day.rows['r']['deleted_spans'] = [{'start': at(50), 'end': at(55)}]
    assert heard(conversation_clip_pcm(UID, day.rows['b'], 2, 10)) == {SECOND}


def test_a_corrected_recording_clock_cuts_where_playback_does(day):
    # The chunk names say 171 s later than the talk was; playback places the file by playback_start.
    for name in list(day.objects):
        del day.objects[name]
    day.store('r', 171, FIRST)
    day.store('r', 201, SECOND)
    stamps = [T + 171, T + 201]
    day.rows['r']['audio_files'][0].update(chunk_timestamps=stamps, playback_start=T)
    day.rows['b']['audio_files'][0].update(chunk_timestamps=stamps, playback_start=T)
    source = audio.clip_source(UID, day.rows['b'], T + 32, T + 40)
    assert source.shift == 171.0
    pcm = speaker_audio.speaker_clip_pcm(UID, day.rows['b'], T + 32, T + 40)
    assert pcm == voice(SECOND, 30)[2 * RATE * 2 : 10 * RATE * 2]


def test_two_recordings_of_the_same_moment_are_never_guessed_between(day):
    day.store('other', 30, 3)
    day.rows['other'] = {
        'id': 'other',
        'recording': True,
        'started_at': at(30),
        'audio_files': [{'id': 'file', 'chunk_timestamps': [T + 30], 'duration': 30}],
        'claims': [{'conversation_id': 'b', 'start': at(30), 'end': at(60)}],
    }
    day.rows['b'] = card('b', 30, 60, (2, 10), files=(('r', 'file', 0.0), ('other', 'file', 30.0)))
    assert conversation_clip_pcm(UID, day.rows['b'], 2, 10) is None


def test_naming_a_person_pools_clips_from_two_recordings_under_one_budget(world, day, monkeypatch):  # noqa: F811
    monkeypatch.setattr(storage, 'list_audio_chunks', world.real_listing)
    monkeypatch.setattr(storage, 'download_audio_chunks_and_merge', world.real_merge)
    monkeypatch.setattr(speaker_audio, 'iter_audio_chunk_pcm', audio_chunks.iter_audio_chunk_pcm)
    for rid, first in (('r1', 0), ('r2', 100)):
        blob = day.bucket.blob(f'chunks/{pool.UID}/{rid}/{pool.STARTED_AT + first:.3f}.bin')
        blob.data = voice(SECOND, 30)
        blob.metadata = storage.span_blob_metadata(
            {'start': pool.STARTED_AT + first, 'samples': 30 * RATE, 'sample_rate': RATE}
        )
        day.objects[blob.name] = blob
        day.rows[rid] = {
            'id': rid,
            'recording': True,
            'audio_files': [{'id': 'file', 'chunk_timestamps': [pool.STARTED_AT + first], 'duration': 30}],
            'claims': [{'conversation_id': pool.CONV}],
        }
    segments = [pool.seg('a', 2.0, 9.0), pool.seg('b', 102.0, 109.0)]
    conversation = pool.conversation(
        segments,
        id=pool.CONV,
        audio_files=[
            {
                'id': f'{rid}-alias',
                'recording_id': rid,
                'recording_file_id': 'file',
                'chunk_timestamps': [pool.STARTED_AT + first],
                'duration': 30,
            }
            for rid, first in (('r1', 0), ('r2', 100))
        ],
        recording_pieces=[
            {'recording_id': rid, 'audio_file_id': 'file', 'start': 0, 'end': 30} for rid in ('r1', 'r2')
        ],
    )
    day.rows[pool.CONV] = conversation
    pool.set_conversation(world, conversation)
    sessions = []
    real_session = pool.teaching.AudioChunkReadSession

    def session(*args, **kwargs):
        sessions.append(real_session(*args, **kwargs))
        return sessions[-1]

    monkeypatch.setattr(pool.teaching, 'AudioChunkReadSession', session)
    assert pool.teach(('a', 'b')) == 'stored'
    assert heard(world.captured['pcm']) == {SECOND}
    assert len(world.captured['pcm']) == 14 * RATE * 2
    assert len(sessions) == 1 and sessions[0].downloads == 2


def test_word_search_stays_inside_the_conversation(day, monkeypatch):
    monkeypatch.setenv('SPEAKER_TEACHING_TEXT_PLACEMENT', '1')
    searched = []

    def words(wav, *args, **kwargs):
        searched.append(wav[44:])
        return []

    monkeypatch.setattr(speaker_sample, 'deepgram_prerecorded_from_bytes', words)
    asyncio.run(teaching_placement.recover_teaching_clip(UID, day.rows['b'], 2, 10, 'hello there friend', 'en'))
    assert [heard(pcm) for pcm in searched] == [{SECOND}]  # Ten seconds back would be the first voice.


def test_a_conversation_that_owns_its_chunks_reads_no_other_row(day, monkeypatch):
    day.store('old', 0, FIRST)
    old = {
        'id': 'old',
        'started_at': at(0),
        'audio_files': [{'id': 'file', 'chunk_timestamps': [T], 'duration': 30}],
    }
    monkeypatch.setattr(audio.conversations_db, 'get_conversation', lambda *a, **k: pytest.fail('extra read'))
    assert heard(conversation_clip_pcm(UID, old, 2, 10)) == {FIRST}
    assert day.listings == [f'chunks/{UID}/old/']
