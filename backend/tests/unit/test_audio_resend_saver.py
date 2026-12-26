"""What the save step decides on its own while it stores a phone's sound: its deadline, its last look and its lists."""

import hashlib
import json
import zlib

import pytest

from database.legal_holds import DestructiveOperationInProgress, LegalHoldActive
from database.transcript_pointer import TranscriptBlobAbsent, TranscriptShredded
from tests.unit.test_audio_resend import SECOND, _deleted, _segment, _sound, phone  # noqa: F401
from tests.unit.test_go_session_audio import CID, START, UID, world  # noqa: F401
from utils.batch_pipeline import go_session_audio, resent_audio
from utils.other import storage


def test_what_there_was_no_time_for_is_asked_for_again(phone, monkeypatch):
    monkeypatch.setattr(go_session_audio, 'SAVE_SECONDS', 0)
    assert phone.send() == 'later' and phone.asked == 1
    assert set(phone.world.stored) == {'1790000000.000'}
    assert sorted(phone.world.states.values()) == ['saved', 'staged_missing']
    monkeypatch.setattr(go_session_audio, 'SAVE_SECONDS', 45)
    assert phone.send() == 'stored' and phone.asked == 0
    assert set(phone.world.stored) == {'1790000000.000', '1790000015.000'}


def test_sound_the_player_cannot_list_any_more_is_not_sent_again(phone, monkeypatch):
    monkeypatch.setattr(go_session_audio, 'persist_sync_playback', lambda *_args, on_listing, **_: 'too_large')
    assert phone.send() == 'stored' and phone.asked == 0
    assert set(phone.world.states.values()) == {'saved'}


def test_an_owner_who_switches_sync_off_during_the_upload_keeps_nothing(phone):
    phone.world.bucket.before = lambda *_args: phone.world.user.update(private_cloud_sync_enabled=False)
    assert phone.send() != 'stored'
    assert phone.world.stored == {} and set(phone.world.states.values()) == {'staged_missing'}


def test_an_erasure_that_is_running_is_waited_for(phone, monkeypatch):
    def busy(*_args):
        raise DestructiveOperationInProgress('peer')

    monkeypatch.setattr(storage, 'owner_storage_write_gate', busy)
    assert phone.send() == 'later' and phone.asked == 1 and phone.world.stored == {}


@pytest.mark.parametrize('busy, left', [(3, 0), (99, 1)])
def test_sound_is_taken_back_once_another_deletion_is_done(phone, monkeypatch, busy, left):
    gate, tries, waits = storage.audio_purge_gate, [], []

    def purge(uid):
        tries.append(uid)
        if len(tries) <= busy:
            raise DestructiveOperationInProgress('peer')
        return gate(uid)

    monkeypatch.setattr(storage, 'audio_purge_gate', purge)
    monkeypatch.setattr(resent_audio.time, 'sleep', waits.append)
    phone.world.bucket.after = lambda *_args: phone.world.row.update(deleted_spans=_deleted(0, 26))
    assert phone.send() == 'later' and phone.asked == 1
    # If that deletion never ends, the part stays until the recording is deleted.
    assert len(phone.world.stored) == left
    assert phone.world.projected == []
    assert waits == [1, 2, 4] * (1 + left)  # The save looks once more when it ends.


def test_a_hold_that_forbids_the_erasure_is_not_an_error(phone, monkeypatch):
    def held(*_args):
        raise LegalHoldActive('held')

    monkeypatch.setattr(storage, 'audio_purge_gate', held)
    phone.world.bucket.after = lambda *_args: phone.world.user.update(private_cloud_sync_enabled=False)
    assert phone.send() == 'later' and phone.asked == 1
    assert len(phone.world.stored) == 1 and phone.world.projected == []


@pytest.fixture
def unpacked(monkeypatch):
    """Every stored transcript that was unpacked."""
    seen, unpack = [], go_session_audio.conversations_db.decode_transcript_segments_verified

    def counted(uid, stored, compressed):
        seen.append(stored)
        return unpack(uid, stored, compressed)

    monkeypatch.setattr(go_session_audio.conversations_db, 'decode_transcript_segments_verified', counted)
    return seen


def _packed(lines):
    return zlib.compress(json.dumps(lines).encode())


def test_a_long_transcript_is_unpacked_once_while_it_stays_the_same(phone, unpacked):
    lines = phone.world.row['transcript_segments']
    phone.world.row.update(transcript_segments=_packed(lines), transcript_segments_compressed=True)
    assert phone.send() == 'stored' and len(phone.world.stored) == 2
    assert len(unpacked) == 1


def test_a_line_that_goes_from_a_packed_transcript_is_noticed(phone, unpacked):
    lines = phone.world.row['transcript_segments']
    phone.world.row.update(transcript_segments=_packed(lines), transcript_segments_compressed=True)
    phone.world.bucket.after = lambda *_args: phone.world.row.update(transcript_segments=_packed(lines[1:]))
    assert phone.send() == 'later' and phone.world.stored == {}
    assert unpacked == [_packed(lines), _packed(lines[1:])]


@pytest.mark.parametrize('gone', [TranscriptBlobAbsent, TranscriptShredded])
def test_words_erased_behind_a_pointer_take_their_sound_along(phone, monkeypatch, gone):
    lines, erased = phone.world.row['transcript_segments'], []

    def follow(*_args):
        if erased:
            raise gone('erased')
        return lines

    monkeypatch.setattr(go_session_audio.conversations_db, 'decode_transcript_segments_verified', follow)
    phone.world.row['transcript_segments'] = {'pointer': 'the same before and after'}
    phone.world.bucket.after = lambda *_args: erased.append(True)
    assert phone.send() == 'later' and phone.asked == 1
    assert phone.world.stored == {} and phone.world.projected == []


@pytest.mark.parametrize(
    'lines, stored',
    [
        ([(1, 5), (4, 8)], {1: 7}),
        ([(4, 8), (1, 5)], {1: 7}),  # A transcript need not be in the order of time.
        ([(1, 8), (3, 4), (7, 9)], {1: 8}),
        ([(1, 5), (5, 8)], {1: 7}),
        ([(1, 5), (6, 8)], {1: 4, 6: 2}),  # What lies between two lines may be a deleted one, so it is not stored.
    ],
)
def test_people_who_talk_at_once_keep_all_their_words(phone, lines, stored):
    first, second = phone.pieces
    phone.world.row['transcript_segments'] = [
        *(_segment(first['key'], f'line-{number}', *line) for number, line in enumerate(lines)),
        _segment(second['key'], 'after', 16, 17),
    ]
    for window in phone.pages[0]['windows'].values():
        for piece in window['pieces']:
            piece['segments'] = 99  # More than are left: only the lines that are left are stored.
    assert phone.send() == 'stored' and phone.asked == 0
    kept = {float(at) - START: seconds for at, (seconds, _) in phone.world.stored.items()}
    assert kept == {**stored, 16: 1} and set(phone.world.states.values()) == {'saved'}


def _chunk(name, metadata):
    span = {'start': float(metadata['v2_start']), 'samples': int(metadata['v2_samples']), 'sample_rate': SECOND}
    return {'timestamp': span['start'], 'path': name, 'span': span}


@pytest.mark.parametrize('same', [True, False])
def test_a_shorter_stored_beginning_gets_its_missing_end_once(phone, same):
    phone.send()
    phone.load(phone.recorded)
    metadata = phone.world.bucket.metadata
    (name,) = [name for name in metadata if '1790000000.000' in name]
    beginning = _sound(10, 1)[: 2 * 4 * SECOND]
    metadata[name].update(v2_samples=str(4 * SECOND), pcm_sha256=hashlib.sha256(beginning).hexdigest() if same else 'x')
    phone.world.states = {piece['key']: 'staged_missing' for piece in phone.pieces}
    phone.stored_chunks = [_chunk(*item) for item in metadata.items()]
    assert phone.send() == 'stored' and phone.asked == 0
    first = phone.world.states[phone.pieces[0]['key']]
    assert (first, '1790000004.000' in phone.world.stored) == (('saved', True) if same else ('staged_missing', False))
    if same:  # The answer was lost, so the phone sends it once more: both parts are recognised.
        phone.load(phone.recorded)
        names = set(phone.world.bucket.names)
        phone.world.states = {piece['key']: 'staged_missing' for piece in phone.pieces}
        phone.stored_chunks = [_chunk(*item) for item in metadata.items()]
        assert phone.send() == 'stored' and phone.world.bucket.names == names
        assert set(phone.world.states.values()) == {'saved'}


BASE = f'chunks/{UID}/{CID}/'


@pytest.mark.parametrize(
    'path, start, bucket',
    [
        (BASE + '1790000000.000.opus', 0, None),
        (BASE + '1790000000.000.opus.enc', 0, None),
        (BASE + '1790000000.001.opus', 0.001, None),
        (BASE + '1790000000.001.opus', 0.0006, None),
        (BASE + '1789999999.999.opus', -0.001, None),
        (BASE + '1790000000.000.bin', 0, None),
        (BASE + '1790000000.000.enc', 0, None),
        (BASE + '1790000000.000.batch.bin', 0, None),
        (BASE + '1790000000.000.opus', 0, 'derived'),
        (f'raw-live/{UID}/{CID}/x.bin', 0, None),
    ],
)
@pytest.mark.parametrize('known_length', [True, False])
def test_other_sound_at_the_start_of_a_piece_keeps_it_out(phone, path, start, bucket, known_length):
    span = {'v2_start': repr(START + start), 'v2_samples': str(15 * SECOND), 'v2_sample_rate': str(SECOND)}
    chunk = _chunk(path, span) if known_length else {'timestamp': START + start, 'path': path}
    phone.stored_chunks = [{**chunk, 'bucket': bucket} if bucket else chunk]
    if not bucket:
        phone.world.bucket.names.add(path)
        phone.world.bucket.metadata[path] = {**span, 'pcm_sha256': 'x'} if known_length else {}
    before = set(phone.world.bucket.names)
    phone.send()
    assert phone.world.bucket.names - before <= {
        BASE + '1790000015.000.opus'
    }  # Only the piece after it, if it is free.
    assert phone.world.states[phone.pieces[0]['key']] == 'staged_missing'


@pytest.mark.parametrize('start', [4, 4.001])
def test_other_sound_after_a_shorter_beginning_keeps_the_rest_out(phone, start):
    beginning, name = _sound(10, 1)[: 2 * 4 * SECOND], BASE + '1790000000.000.opus'
    other = BASE + f'{START + start:.3f}.opus'
    lengths = ((name, 0, 4, hashlib.sha256(beginning).hexdigest()), (other, start, 3, 'x'))
    for path, at, seconds, known in lengths:
        span = {'v2_start': repr(START + at), 'v2_samples': str(seconds * SECOND), 'v2_sample_rate': str(SECOND)}
        phone.world.bucket.metadata[path] = {**span, 'pcm_sha256': known}
        phone.world.bucket.names.add(path)
        phone.stored_chunks.append(_chunk(path, span))
    phone.send()
    assert phone.world.bucket.names == {name, other, BASE + '1790000015.000.opus'}
    assert phone.world.states[phone.pieces[0]['key']] == 'staged_missing'
