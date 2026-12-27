"""One recording, two cards, and the owner deletes one: its sound goes into no new object, its neighbour's stays."""

import array
from datetime import datetime, timedelta, timezone
import io
import math
import wave

import pytest

from database.legal_holds import DestructiveOperationInProgress
from tests.unit.test_go_session_audio import CID, KEYS, START, UID, _segment, save, world  # noqa: F401
from utils.batch_pipeline import go_session_audio
from utils.other import audio_opus, storage

RATE = 16000
BOTH = [(0, 6), (2700, 2710)], [(1, 5), (2701, 2709)]
TOGETHER = [(0, 12)], [(1, 5), (7, 11)]  # One piece reaches into both cards.
SHAPES = {'a piece each': BOTH, 'one piece for both': TOGETHER}


def _at(seconds):
    return datetime.fromtimestamp(START + seconds, timezone.utc)


DELETED = [{'conversation_id': 'card', 'start': _at(0), 'end': _at(6)}]


def _tone(first, last):
    """Every second has a value of its own, so stored sound says which seconds it holds."""
    return array.array('h', [int(first + i / RATE) + 1 for i in range(int((last - first) * RATE))]).tobytes()


def _recording(world, shape, sound=_tone):
    pieces, lines = SHAPES[shape]
    keys = [KEYS[0]] * 2 if len(pieces) == 1 else KEYS
    world.row['transcript_segments'] = [_segment(key, f'l{a}', a, b) for key, (a, b) in zip(keys, lines)]
    world.chunks = world.chunks[: len(pieces)]
    for chunk, (first, last) in zip(world.chunks, pieces):
        output = io.BytesIO()
        with wave.open(output, 'wb') as wav:
            wav.setparams((1, 2, RATE, 0, 'NONE', None))
            wav.writeframes(sound(first, last))
        world.stage(chunk['key'], 0, wav=output.getvalue())
        chunk.update(capture_start=START + first, capture_end=START + last, segments=len(lines) // len(pieces))
    return lines[1]


def _seconds(world):
    """The seconds of the recording in all stored objects, each found where its object says it is."""
    found = set()
    for name in world.bucket.names:
        first = float(name.split('/')[3].split('.opus')[0]) - START
        samples = array.array('h', world.bucket.payloads[name].removeprefix(b'opus5'))
        assert all(value == int(first + i / RATE + 1e-9) + 1 for i, value in enumerate(samples))
        found |= {value - 1 for value in samples}
    return found


def _delete(world):
    world.row['deleted_spans'] = DELETED


@pytest.mark.parametrize('shape', SHAPES)
def test_both_cards_get_their_sound_while_nothing_is_deleted(world, shape):
    first, last = _recording(world, shape)
    save()
    assert {1, 4, first, last - 1} <= _seconds(world)


@pytest.mark.parametrize('shape', SHAPES)
def test_a_card_deleted_before_the_save_gets_none_and_its_neighbour_all(world, shape):
    first, last = _recording(world, shape)
    _delete(world)
    assert save()['saved'] == 1 and world.finished == 1
    # A piece nothing was deleted from is stored whole. Of one that also held the deleted card, the lines that are left.
    assert _seconds(world) == set(range(2700, 2710) if shape == 'a piece each' else range(first, last))


@pytest.mark.parametrize('blocked', [False, True])
@pytest.mark.parametrize('when', ['read', 'written', 'recorded'])
@pytest.mark.parametrize('shape', SHAPES)
def test_a_card_deleted_during_the_save_gets_none_and_its_neighbour_all(world, shape, when, blocked):
    first, last = _recording(world, shape)

    def delete(*_args):
        world.row.update({'send_blocked_spans' if blocked else 'deleted_spans': DELETED})

    if when == 'read':
        world.on_fetch = delete
    elif when == 'written':
        world.bucket.after = delete
    else:  # Right before what was written is recorded: the piece of the first settling call is the empty one.
        world.bucket.after = lambda *_args: len(world.bucket.payloads) == len(world.chunks) and delete()
    assert save()['target_changed'] == 1
    assert world.states == {} and world.finished == 0 and _seconds(world) == set()
    world.on_fetch = world.bucket.after = None
    world.row.pop('send_blocked_spans', None)
    _delete(world)
    assert save()['saved'] == 1
    assert set(range(first, last)) <= _seconds(world) and not _seconds(world) & set(range(6))


@pytest.mark.parametrize('shape', SHAPES)
def test_what_a_broken_off_save_left_of_the_deleted_card_goes_with_the_next_one(world, monkeypatch, shape):
    first, last = _recording(world, shape)
    gate = storage.audio_purge_gate

    def busy(_uid):
        raise DestructiveOperationInProgress('the delete itself')

    monkeypatch.setattr(go_session_audio, 'GATE_WAITS', (0, 0))
    monkeypatch.setattr(storage, 'audio_purge_gate', busy)
    world.bucket.after = lambda *_args: _delete(world)
    with pytest.raises(DestructiveOperationInProgress):
        save()
    assert 1 in _seconds(world) and world.states == {}  # Not erased, and not recorded either: asked for again.
    world.bucket.after = None
    passes = []
    monkeypatch.setattr(storage, 'audio_purge_gate', lambda uid: passes.append(uid) or gate(uid))
    assert save()['saved'] == 1 and passes == [UID]
    assert set(range(first, last)) <= _seconds(world) and not _seconds(world) & set(range(6))


def test_a_deleted_card_without_words_in_the_piece_gets_none_either(world):
    _recording(world, 'one piece for both')
    world.row['transcript_segments'].pop(0)  # Its words came from another device's piece.
    world.chunks[0]['segments'] = 1
    _delete(world)
    save()
    assert _seconds(world) == set(range(7, 11))


def test_a_dry_run_takes_nothing_back(world):
    _recording(world, 'one piece for both')
    save()
    world.states, names = {}, set(world.bucket.names)
    _delete(world)
    save(dry_run=True)
    assert world.bucket.names == names


@pytest.mark.parametrize('deleted', [(-5, 0), (12, 20)])
def test_a_piece_that_only_meets_a_deleted_card_is_stored_whole(world, deleted):
    _recording(world, 'one piece for both')
    world.row['deleted_spans'] = [{'conversation_id': 'card', 'start': _at(deleted[0]), 'end': _at(deleted[1])}]
    save()
    assert _seconds(world) == set(range(12))


@pytest.mark.parametrize('kept_as', ['1790000000.000.opus.enc', '1790000000.005.opus'])
def test_the_copy_is_found_under_every_name_a_save_can_give_it(world, kept_as):
    _recording(world, 'one piece for both')
    save()
    (name,) = world.bucket.names
    moved = name.rpartition('/')[0] + '/' + kept_as
    world.bucket.names, world.states = {moved}, {}
    for stored in (world.bucket.metadata, world.bucket.payloads, world.bucket.generations):
        stored[moved] = stored.pop(name)
    _delete(world)
    save()
    assert moved not in world.bucket.names and _seconds(world) == set(range(7, 11))


def test_a_hold_keeps_what_was_stored_and_the_neighbour_still_gets_its_sound(world):
    _recording(world, 'one piece for both')
    save()
    world.states = {}
    _delete(world)
    world.client.rows[('legal_holds', UID)] = {'schema_version': 'legal_hold.v1', 'issuer': 'admin', 'active': True}
    names = set(world.bucket.names)
    save()
    assert names <= world.bucket.names


@pytest.mark.parametrize('mark, value', [('rendition', 'live'), ('pcm_sha256', None), ('v2_samples', '16000')])
def test_only_a_save_s_own_copy_of_the_whole_piece_is_taken_back(world, mark, value):
    _recording(world, 'one piece for both')
    save()
    (name,) = world.bucket.names
    world.states = {}
    _delete(world)
    fields = {**world.bucket.metadata[name], mark: value}
    world.bucket.metadata[name] = {key: value for key, value in fields.items() if value is not None}
    save()
    assert name in world.bucket.names


@pytest.mark.parametrize('claim', [{'conversation_id': 'card'}, {}])
def test_a_deletion_whose_cut_is_not_written_yet_is_waited_for(world, monkeypatch, claim):
    _recording(world, 'a piece each')
    world.row.update(recording=True, claims=[claim])
    world.client.rows[('users', UID, 'deleted_conversations', 'card')] = {'deleted': True}
    monkeypatch.setattr('database.conversation_tombstones.is_deleted', lambda _uid, cid: cid == 'card')
    assert save() == {'blocked': 1}
    assert world.bucket.names == set() and world.states == {} and world.finished == 0


def test_a_recording_whose_cards_are_still_being_built_is_saved(world):
    _recording(world, 'a piece each')
    world.row['v3_pending'] = True
    assert save() == {'stored': 2, 'saved': 1}


def _hum(first, last):
    """300 Hz in the deleted card, 1100 Hz in the other one, loud enough to survive the codec."""
    wave_at = lambda t: math.sin(2 * math.pi * (300 if t < 6 else 1100) * t)
    return array.array(
        'h', [int(12000 * wave_at(first + i / RATE)) for i in range(int((last - first) * RATE))]
    ).tobytes()


def _strength(pcm, pitch):
    samples = array.array('h', pcm)[::4]
    turn = 2 * math.pi * pitch * 4 / RATE
    real = sum(v * math.cos(turn * i) for i, v in enumerate(samples))
    unreal = sum(v * math.sin(turn * i) for i, v in enumerate(samples))
    return 2 * math.hypot(real, unreal) / max(len(samples), 1)


@pytest.mark.parametrize('deleted', [False, True])
@pytest.mark.parametrize('shape', SHAPES)
def test_real_opus_read_back_holds_the_neighbour_and_nothing_of_the_deleted_card(world, monkeypatch, shape, deleted):
    try:
        audio_opus._get_opuslib()
    except RuntimeError:
        pytest.skip('native libopus is not installed')
    monkeypatch.setattr(storage, 'encode_pcm_to_opus', audio_opus.encode_pcm_to_opus)
    _recording(world, shape, _hum)
    if deleted:
        _delete(world)
    save()
    sounds = [audio_opus.decode_opus_to_pcm(world.bucket.payloads[name]) for name in world.bucket.names]
    assert max(_strength(pcm, 1100) for pcm in sounds) > 3000
    assert (max(_strength(pcm, 300) for pcm in sounds) > 3000) != deleted
    assert not deleted or max(_strength(pcm, 300) for pcm in sounds) < 60
