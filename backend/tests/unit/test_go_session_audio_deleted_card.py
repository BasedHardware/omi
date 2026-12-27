"""One recording, two cards, and the owner deletes one: its sound goes into no new object, its neighbour's stays."""

import array
from datetime import datetime, timedelta, timezone
import hashlib
import io
from itertools import count
import math
from types import SimpleNamespace
import wave

import pytest

from google.api_core.exceptions import PreconditionFailed, ServiceUnavailable

from database import audio_purge, session_audio_purge_jobs
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.legal_holds import DestructiveGateTakeover, DestructiveOperationInProgress, LegalHoldActive
from tests.unit.test_go_session_audio import CID, KEYS, START, UID, _add_piece, _segment, save, world  # noqa: F401
from tests.unit.test_go_session_audio_redirects import SURVIVOR, _merge
from utils.batch_pipeline import go_session_audio, piece_audio
from utils.batch_pipeline.go_transport import AudioListUnavailable, GoAdmissionUnavailable
from utils.other import audio_opus, storage

RATE = 16000
BOTH = [(0, 6), (2700, 2710)], [(1, 5), (2701, 2709)]
TOGETHER = [(0, 12)], [(1, 5), (7, 11)]  # One piece reaches into both cards.
SHAPES = {'a piece each': BOTH, 'one piece for both': TOGETHER}
HOLD = {'schema_version': 'legal_hold.v1', 'issuer': 'admin', 'active': True}
FOUR = [(1, 5), (7, 11), (13, 17), (19, 23)]


def _at(seconds):
    return datetime.fromtimestamp(START + seconds, timezone.utc)


DELETED = [{'conversation_id': 'card', 'start': _at(0), 'end': _at(6)}]


def _tone(first, last):
    """Every second has a value of its own, so stored sound says which seconds it holds."""
    return _steps(first, int((last - first) * RATE)).tobytes()


def _steps(first, length):
    """The sound of _tone from any time on, a second at once: an hour has 57 million samples."""
    samples = array.array('h')
    for second in count(int(first)):
        if len(samples) >= length:
            return samples
        end = min(length, math.ceil((second + 1 - first) * RATE - 1e-3))
        samples.extend(array.array('h', [second + 1]) * (end - len(samples)))


def _wav(sound):
    output = io.BytesIO()
    with wave.open(output, 'wb') as wav:
        wav.setparams((1, 2, RATE, 0, 'NONE', None))
        wav.writeframes(sound)
    return output.getvalue()


def _pieces(world, *pieces, sound=_tone):
    """Each piece as its first and last second and its lines."""
    world.row['transcript_segments'] = []
    world.chunks = world.chunks[: len(pieces)]
    for chunk, (first, last, lines) in zip(world.chunks, pieces):
        world.row['transcript_segments'] += [_segment(chunk['key'], f'{chunk["key"][:2]}{a}', a, b) for a, b in lines]
        world.stage(chunk['key'], 0, wav=_wav(sound(first, last)))
        chunk.update(capture_start=START + first, capture_end=START + last, segments=len(lines))


def _recording(world, shape, sound=_tone):
    pieces, lines = SHAPES[shape]
    own = [[line] for line in lines] if len(pieces) == 2 else [lines]
    _pieces(world, *((*piece, some) for piece, some in zip(pieces, own)), sound=sound)
    return lines[1]


def _seconds(world):
    """The seconds of the recording in all stored objects, each found where its object says it is."""
    found = set()
    for name in world.bucket.names:
        first = round(float(name.split('/')[3].split('.opus')[0]) - START, 3)
        samples = array.array('h', world.bucket.payloads[name].removeprefix(b'opus5'))
        # Beside an object of the same start a save writes some milliseconds further on.
        assert any(
            samples == _steps(at, len(samples))
            for at in (round(first - beside / 1000, 3) for beside in range(piece_audio.BESIDE + 1))
        )
        found |= set(range(samples[0] - 1, samples[-1]))
    return found


def _length(world):
    """How many seconds are stored, a second stored twice counted twice."""
    return (
        sum(int(fields['v2_samples']) for name, fields in world.bucket.metadata.items() if name in world.bucket.names)
        / RATE
    )


def _delete(world, *times):
    spans = [{'conversation_id': f'card{first}', 'start': _at(first), 'end': _at(last)} for first, last in times]
    world.row['deleted_spans'] = spans or DELETED


def _dies(world, error=ServiceUnavailable, stored=True):
    """The save ends when it wants its first new sound recorded, or already at its first question to workerd."""
    before = set(world.bucket.names)

    def settle():
        if not stored or world.bucket.names - before:
            raise error('workerd went away')

    world.on_settle = settle
    with pytest.raises(error):
        save()
    world.on_settle = None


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
    assert _seconds(world) == set(range(2700, 2710) if shape == 'a piece each' else range(6, 12))
    assert {first, last - 1} <= _seconds(world)


def test_the_neighbour_keeps_every_second_of_the_long_time_between_two_deleted_cards(world):
    _pieces(world, (0, 1200, [(1, 5), (10, 400), (410, 898), (901, 909), (912, 1190)]))
    _delete(world, (0, 6), (900, 910))
    assert save() == {'stored': 1, 'saved': 1}
    assert _seconds(world) == set(range(6, 900)) | set(range(910, 1200)) and _length(world) == 1184


def test_many_pieces_beside_deleted_cards_cost_one_listing_and_no_question_each(world):
    """A save has 45 seconds, and a recording can have hundreds of such pieces."""
    keys = [f'{n:064x}' for n in range(1, 13)]
    world.chunks = [{**world.chunks[0], 'key': key, 'audio_uri': f'gs://staging/{world.name(key)}#7'} for key in keys]
    _pieces(world, *((at, at + 10, [(at + 1, at + 3), (at + 5, at + 9)]) for at in range(0, 120, 10)))
    _delete(world, *((at, at + 4) for at in range(0, 120, 10)))
    asked, listings = [], go_session_audio.LISTINGS._value.get()
    world.on_settle = lambda: asked.append(len(world.bucket.names))
    assert save() == {'stored': 12, 'saved': 1}
    assert _seconds(world) == {at + second for at in range(0, 120, 10) for second in range(4, 10)}
    assert go_session_audio.LISTINGS._value.get() == listings + 2, 'the other one is for the player'
    assert asked == [0, 0, 12, 12], 'before the listing, before the first upload, to record, at the end'


def test_what_two_pieces_find_in_a_deleted_card_is_erased_once(world):
    _pieces(world, (0, 12, TOGETHER[1]), (0, 12, TOGETHER[1]))
    _delete(world)
    name = f'chunks/{UID}/{CID}/{START + 1:.3f}.opus'
    world.bucket.names.add(name)
    world.bucket.metadata[name] = {
        **{'rendition': 'sync-pcm-reencode', 'pcm_sha256': 'another device', 'v2_start': repr(START + 1)},
        **{'v2_samples': '32000', 'v2_sample_rate': str(RATE)},
    }
    world.bucket.generations[name] = 7
    assert save()['saved'] == 1 and name not in world.bucket.names and len(world.relisted) == 1


def test_a_line_that_crosses_the_edge_of_a_deleted_card_keeps_its_own_side(world):
    _pieces(world, (0, 60, [(1, 5), (5.5, 40), (41, 59)]))
    _delete(world)
    save()
    assert _seconds(world) == set(range(6, 60))


def test_a_word_at_a_single_instant_does_not_hold_the_recording_up(world):
    _pieces(world, (0, 24, [(1, 5), (7, 11), (13, 13), (19, 23)]))
    _delete(world)
    assert save()['saved'] == 1 and _seconds(world) == set(range(6, 24))


def test_only_the_lines_left_are_stored_where_the_owner_also_edited_some_away(world):
    _pieces(world, (0, 24, FOUR))
    world.row['transcript_segments'].pop(2)
    _delete(world)
    save()
    assert _seconds(world) == {*range(7, 11), *range(19, 23)}


def test_a_hidden_line_outside_the_deleted_time_takes_its_sound_along():
    row = {'started_at': _at(0), 'deleted_spans': DELETED}
    lines = [{'start': a, 'end': b} for a, b in ((1, 5), (5, 8), (9, 11), (13, 13), (15, 17))]
    assert piece_audio.deleted_times(row, lines, lines[-1:]) == [(START, START + 6), (START + 9, START + 11)]


def test_a_deleted_time_nobody_can_read_stops_the_save():
    with pytest.raises(BatchPrivacyBlocked):
        piece_audio.deleted_times({'started_at': _at(0), 'deleted_spans': [{'start': '', 'end': _at(6)}]}, [], [])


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
    _pieces(world, (0, 12, [(7, 11)]))  # Its words came from another device's piece.
    _delete(world)
    save()
    assert _seconds(world) == set(range(6, 12))


def _two_devices_with_one_start(world):
    _pieces(world, (0, 6, [(1, 5)]), (0, 24, FOUR))


def _a_line_edited_away(world):
    _pieces(world, (0, 24, FOUR))
    world.row['transcript_segments'].pop(1)


def _a_card_deleted_before(world):
    _pieces(world, (0, 24, FOUR))
    _delete(world)


@pytest.mark.parametrize(
    'broken_off, left',
    [
        (_two_devices_with_one_start, {*range(12), *range(18, 24)}),
        (_a_line_edited_away, {*range(1, 5), *range(19, 23)}),
        (_a_card_deleted_before, {*range(6, 12), *range(18, 24)}),
    ],
)
def test_every_shape_a_broken_off_save_left_loses_a_card_deleted_later(world, broken_off, left):
    broken_off(world)
    _dies(world)
    assert {13, 16} <= _seconds(world) and world.states == {}
    _delete(world, *[(0, 6)] * (broken_off is _a_card_deleted_before), (12, 18))
    save()
    assert _seconds(world) == left and _length(world) == len(left)
    assert set(world.states.values()) == {'saved'} and world.finished == 1


def test_what_a_broken_off_save_left_beside_the_deleted_card_is_not_stored_twice(world):
    _pieces(world, (0, 24, FOUR))
    _delete(world)
    _dies(world)
    names = set(world.bucket.names)
    assert save() == {'present': 1, 'saved': 1} and world.bucket.names == names
    world.states, world.bucket.names = {}, set()
    world.row.pop('deleted_spans')
    edited = world.row['transcript_segments'].pop(0)
    _dies(world)  # Three lines are stored, each on its own.
    world.row['transcript_segments'].insert(0, edited)
    _delete(world)
    save()
    assert _seconds(world) == set(range(6, 24)) and _length(world) == 18


@pytest.mark.parametrize('words', [[], [(13, 17)]])
def test_a_longer_piece_of_the_same_sound_costs_a_shorter_one_nothing(world, words):
    """The shorter one is recorded and not looked at again. The longer one has lost some of its own words, or all."""
    _pieces(world, (0, 12, TOGETHER[1]), (0, 24, words))
    world.chunks[1]['segments'] = 4
    longer = world.chunks.pop()
    save()
    assert world.states == {KEYS[0]: 'saved'} and _seconds(world) == set(range(12))
    world.chunks.append(longer)
    _delete(world)
    save()
    assert _seconds(world) == {*range(6, 12), *(range(13, 17) if words else ())}
    assert _length(world) == len(_seconds(world))


@pytest.mark.parametrize(
    'words, deleted, left',
    [
        (TOGETHER[1], [(0, 6)], range(6, 12)),
        (TOGETHER[1], [(0, 6), (14, 18)], range(6, 12)),
        (TOGETHER[1], [(0, 6), (11, 13)], range(6, 11)),
        (
            [(1, 3), (7, 11)],
            [(0, 4), (5, 6)],
            [4, *range(6, 12)],
        ),  # The pause between two deleted cards is the shorter's.
    ],
)
def test_a_longer_piece_whose_words_were_all_deleted_adds_no_sound(world, words, deleted, left):
    """The shorter one's words are stored again. What the longer one holds beyond them has no words, and is no new sound."""
    _pieces(world, (0, 12, words), (0, 24, words[:1]))
    longer = world.chunks.pop()
    save()
    world.chunks.append(longer)
    _delete(world, *deleted)
    save()
    assert _seconds(world) == set(left) and _length(world) == len(left)
    assert world.states == {KEYS[0]: 'saved', KEYS[1]: 'no_retained_text'}
    before = dict(world.bucket.generations)
    save()
    assert world.bucket.generations == before and _length(world) == len(left)


def _chunks(world, *pieces):
    """As ``_pieces``, for any number of them."""
    keys = [f'{n:064x}' for n in range(1, len(pieces) + 1)]
    world.chunks = [{**world.chunks[0], 'key': key, 'audio_uri': f'gs://staging/{world.name(key)}#7'} for key in keys]
    _pieces(world, *pieces)


def test_nor_when_several_of_its_objects_overlap_or_only_one_goes(world):
    _chunks(world, (0, 12, TOGETHER[1]), (8, 20, [(9, 11)]), (20, 30, [(27, 29)]), (0, 30, []))
    world.chunks[3]['segments'] = 5
    longer = world.chunks.pop()
    save()
    world.chunks.append(longer)
    _delete(world, (0, 2), (22, 24))
    save()
    assert _seconds(world) == {*range(2, 22), *range(24, 30)}


SHORTER, LONGER = (20, 32, [(21, 25), (27, 31)]), (20, 38, [(21, 25), (27, 31), (33, 37)])


@pytest.mark.parametrize('pieces', [[SHORTER, LONGER], [(0, 10, [(1, 3), (7, 9)]), SHORTER, LONGER]])
def test_a_list_that_goes_bad_after_new_sound_replaced_an_old_object_costs_nothing(world, pieces):
    """What a save broken off before has stored goes for what this save wrote just now, listed or not."""
    _chunks(world, LONGER)
    _dies(world)
    assert _seconds(world) == set(range(20, 38))
    _chunks(world, *pieces)
    _delete(world, *[(4, 6)][: len(pieces) - 2], (32, 38))

    def settle():
        if not _seconds(world) & set(range(32, 38)):
            raise AudioListUnavailable('no list')

    world.on_settle = settle
    with pytest.raises(AudioListUnavailable):
        save()
    assert _seconds(world) & set(range(20, 38)) == set(range(20, 32))


@pytest.mark.parametrize(
    'at, samples, stays',
    [
        *((at, samples, at < 6 * RATE) for at in (0, 6 * RATE - 16, 6 * RATE, 9 * RATE) for samples in (1, 8, 16)),
        *((6 * RATE - 100 + past, 100, past == 1) for past in (1, 2, 10)),  # A cut can lie a sample beside its place.
    ],
)
def test_new_sound_of_a_millisecond_takes_an_old_object_s_place_only_where_that_was(world, at, samples, stays):
    """What lies elsewhere is still this save's own, and a refusal erases it."""
    sound = array.array('h', [n % 32000 for n in range(12 * RATE)]).tobytes()
    digest = hashlib.sha256(sound[2 * at : 2 * (at + samples)]).hexdigest()
    fields = {'v2_start': repr(START + at / RATE), 'v2_samples': str(samples), 'v2_sample_rate': str(RATE)}
    new = SimpleNamespace(metadata={**fields, 'pcm_sha256': digest})
    old = SimpleNamespace(metadata={})
    work = SimpleNamespace(unsettled=[('new', new)], unchecked=[('new', new)], again=set(), keep=lambda written: None)
    work.take_back = lambda key, blobs: (key, blobs) == ('piece', [old])
    assert go_session_audio.Save.replace(work, 'piece', [((0.0, 6.0), old)], sound, START)
    assert (work.unsettled == []) == (work.unchecked == []) == (work.again == {'new'}) == stays


def test_another_device_s_sound_of_the_same_time_stays(world):
    _pieces(world, (0, 12, TOGETHER[1]), (0, 12, TOGETHER[1]))
    world.stage(
        KEYS[1], 0, wav=_wav(array.array('h', [value + 100 for value in array.array('h', _tone(0, 12))]).tobytes())
    )
    second = world.chunks.pop()
    save()
    world.chunks.append(second)
    _delete(world)
    save()
    assert world.states == dict.fromkeys(KEYS, 'saved')
    stored = [set(array.array('h', world.bucket.payloads[n].removeprefix(b'opus5'))) for n in world.bucket.names]
    assert sorted(stored, key=min) == [set(range(7, 13)), set(range(107, 113))]


def test_the_only_copy_stays_when_the_staged_one_is_gone(world):
    _recording(world, 'one piece for both')
    _dies(world)
    names = set(world.bucket.names)
    world.staged.clear()
    _delete(world)
    assert save() == {'staged_missing': 1, 'saved': 1} and world.bucket.names == names


def test_a_card_that_is_all_there_was_leaves_nothing(world):
    _pieces(world, (0, 6, [(1, 5)]))
    _dies(world)
    _delete(world)
    assert save(dry_run=True) == {'no_retained_text': 1, 'saved': 1} and len(world.bucket.names) == 1
    assert save() == {'no_retained_text': 1, 'saved': 1} and world.bucket.names == set()


@pytest.mark.parametrize('purged', [False, True])
def test_a_card_that_is_all_there_was_never_counts_as_a_missing_copy(world, purged):
    _pieces(world, (0, 6, [(1, 5)]))
    _dies(world)
    _delete(world)
    world.staged.clear()
    if purged:
        world.chunks[0]['audio_uri'] = ''
    assert save() == {'no_retained_text': 1, 'saved': 1} and set(world.states.values()) == {'no_retained_text'}
    assert world.bucket.names == set()  # Its time alone says that it was the deleted card's.


def test_an_unclear_answer_keeps_the_sound_because_it_may_have_been_recorded(world):
    _recording(world, 'one piece for both')
    _dies(world, error=GoAdmissionUnavailable)
    assert len(world.bucket.names) == 1


@pytest.mark.parametrize('held', [False, True])
def test_a_list_that_went_bad_before_the_sound_was_recorded_leaves_none(world, held):
    _recording(world, 'one piece for both')
    if held:
        world.client.rows[('legal_holds', UID)] = HOLD
    _dies(world, error=AudioListUnavailable)
    assert len(world.bucket.names) == held and world.states == {}


def test_a_deletion_that_has_only_begun_is_noticed_before_the_sound_is_recorded(world):
    _recording(world, 'one piece for both')
    world.bucket.after = lambda *_args: world.row.update(v3_audio_purge_pending=True)
    assert save()['target_changed'] == 1 and world.bucket.names == set() and world.states == {}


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
    world.bucket.metadata[moved]['v2_start'] = kept_as.split('.opus')[0]
    _delete(world)
    save()
    assert moved not in world.bucket.names or world.bucket.generations[moved] != 1001
    assert _seconds(world) == set(range(6, 12))


def test_a_hold_keeps_what_was_stored_and_the_rest_waits_for_its_end(world):
    _recording(world, 'one piece for both')
    _dies(world)
    _delete(world)
    world.client.rows[('legal_holds', UID)] = HOLD
    names = set(world.bucket.names)
    assert save() == {'held': 1, 'blocked': 1}
    assert names == world.bucket.names and world.states == {} and world.finished == 0
    del world.client.rows[('legal_holds', UID)]
    assert save()['saved'] == 1 and _seconds(world) == set(range(6, 12))


UNREADABLE = {'active': True}
ENDED = {**HOLD, 'active': False}


@pytest.mark.parametrize('hold', [HOLD, UNREADABLE])
@pytest.mark.parametrize('stored', ['in the card', 'and beside it', 'and no words are left beside it'])
def test_nothing_is_erased_nor_called_saved_while_a_hold_stands_or_cannot_be_read(world, stored, hold):
    _pieces(world, (0, 24, FOUR if stored != 'and no words are left beside it' else FOUR[:2]))
    if stored == 'in the card':
        world.row['transcript_segments'].pop(1)  # The lines are stored one by one, the first is all in the card.
    _dies(world)
    names = set(world.bucket.names)
    _delete(world, (0, 12) if stored == 'and no words are left beside it' else (0, 6))
    world.client.rows[('legal_holds', UID)] = hold
    assert save() == {'held': 1, 'blocked': 1}
    assert world.bucket.names == names and world.states == {} and world.finished == 0
    world.client.rows[('legal_holds', UID)] = ENDED
    assert save()['saved'] == 1 and not _seconds(world) & set(range(6))


def test_a_hold_placed_while_the_new_object_is_written_keeps_the_old_one_and_the_piece_open(world):
    _pieces(world, (0, 24, FOUR))
    _dies(world)
    _delete(world)
    world.bucket.after = lambda *_args: world.client.rows.update({('legal_holds', UID): HOLD})
    assert save() == {'held': 1, 'blocked': 1}
    assert _seconds(world) == set(range(24)) and world.states == {}
    world.bucket.after = None
    world.client.rows[('legal_holds', UID)] = ENDED
    assert save()['saved'] == 1 and _seconds(world) == set(range(6, 24)) and _length(world) == 18


@pytest.mark.parametrize('when', ['before', 'during', 'after'])
def test_a_list_that_went_bad_costs_the_neighbour_nothing_it_had(world, when):
    _pieces(world, (0, 24, FOUR))
    _dies(world)
    _delete(world)
    if when == 'during':  # It fails right after the new object is written.
        world.bucket.after = lambda *_args: setattr(world, 'on_settle', bad)

    def bad():
        raise AudioListUnavailable('no list')

    if when == 'during':
        with pytest.raises(AudioListUnavailable):
            save()
        world.on_settle = world.bucket.after = None
    else:
        _dies(world, AudioListUnavailable, stored=when == 'after')
    assert set(range(6, 24)) <= _seconds(world) and world.states == {}
    assert save()['saved'] == 1 and _seconds(world) == set(range(6, 24)) and _length(world) == 18


@pytest.mark.parametrize('deleted, first', [((0, 6), 6), ((18, 24), 0)])
def test_a_failed_upload_costs_the_neighbour_nothing_it_had(world, deleted, first):
    _pieces(world, (0, 24, FOUR))
    _dies(world)
    _delete(world, deleted)

    def fails(*_args):
        raise ServiceUnavailable('storage')

    world.bucket.before = fails
    with pytest.raises(ServiceUnavailable):
        save()
    assert _seconds(world) == set(range(24)) and world.states == {}
    world.bucket.before = None
    assert save()['saved'] == 1 and _seconds(world) == set(range(first, first + 18)) and _length(world) == 18


def test_cloud_sync_switched_off_meanwhile_costs_the_neighbour_nothing_it_had(world):
    _pieces(world, (0, 24, FOUR))
    _dies(world)
    _delete(world)
    world.on_fetch = lambda: world.user.update(private_cloud_sync_enabled=False)
    assert save()['sync_off'] == 1 and set(range(6, 24)) <= _seconds(world)


@pytest.mark.parametrize('deleted, left', [((0, 6), range(6, 24)), ((18, 24), range(18)), ((6, 12), None)])
def test_an_erasure_that_has_to_wait_leaves_nothing_twice(world, monkeypatch, deleted, left):
    left = set(left or [*range(6), *range(12, 24)])
    _pieces(world, (0, 24, FOUR))
    _dies(world)
    _delete(world, deleted)
    gate = storage.audio_purge_gate

    def busy(_uid):
        raise DestructiveOperationInProgress('another erasure')

    monkeypatch.setattr(go_session_audio, 'GATE_WAITS', ())
    monkeypatch.setattr(storage, 'audio_purge_gate', busy)
    with pytest.raises(DestructiveOperationInProgress):
        save()
    assert _length(world) == 24 + len(left) and world.states == {}  # The new objects are there, the old one still is.
    monkeypatch.setattr(storage, 'audio_purge_gate', gate)
    assert save() == {'present': 1, 'saved': 1} and _seconds(world) == left and _length(world) == len(left)


def _from_before_the_marks(world):
    for fields in world.bucket.metadata.values():
        fields.pop('save', None), fields.pop('piece', None)


@pytest.mark.parametrize('marked', [True, False])
@pytest.mark.parametrize('copy', ['staged', 'gone', 'never there'])
def test_an_object_that_reaches_out_of_the_deleted_card_when_no_words_are_left_beside_it(world, copy, marked):
    """Sound without words is not kept. Without the staged copy only its mark proves whose sound it is, else it stays."""
    _pieces(world, (0, 24, [(1, 5), (7, 11)]))
    _dies(world)
    if not marked:
        _from_before_the_marks(world)
    _delete(world, (0, 12))
    if copy != 'staged':
        world.staged.clear()
    if copy == 'never there':
        world.chunks[0]['audio_uri'] = None
    assert save() == {'no_retained_text': 1, 'saved': 1}
    assert _seconds(world) == (set() if copy == 'staged' or marked else set(range(24)))


@pytest.mark.parametrize('beside', [True, False])
def test_a_piece_without_words_leaves_what_holds_words_of_another_one(world, beside):
    """Both were cut from the same sound. The words of the shorter one lie in the object of the longer one."""
    _pieces(world, (0, 24, [(1, 5)]), (12, 18, [(13, 17)]))
    both, world.chunks = world.chunks, world.chunks[:1]
    _dies(world)
    if beside:
        world.chunks = both
    else:
        world.row['transcript_segments'].pop()
    _delete(world)
    world.staged.clear()
    save()
    assert world.states[KEYS[0]] == 'no_retained_text' and _seconds(world) == (set(range(24)) if beside else set())


@pytest.mark.parametrize('call', [1, 2])
def test_someone_put_on_the_leave_out_list_meanwhile_keeps_what_was_there_and_gets_nothing_recorded(world, call):
    _pieces(world, (0, 24, FOUR))
    _dies(world)
    _delete(world)
    calls = count(1)
    world.on_settle = lambda: next(calls) == call and world.listed.add(CID)
    world.projected.clear()
    assert save()['left_out'] == 1 and world.states == {} and world.projected == []
    assert set(range(6, 24)) <= _seconds(world)


def test_someone_put_on_the_leave_out_list_under_a_hold_gets_nothing_more_stored(world):
    """The hold keeps what this save wrote before, so the refusal can't erase it. No later piece may be added to it."""
    _pieces(world, (10, 34, [(11, 15), (17, 33)]))
    _dies(world)
    _delete(world, (10, 16))
    world.chunks.append({**world.chunks[0], 'key': KEYS[1], 'audio_uri': f'gs://staging/{world.name(KEYS[1])}#7'})
    world.chunks[1].update(capture_start=START, capture_end=START + 5, segments=1)
    world.stage(KEYS[1], 0, wav=_wav(_tone(0, 5)))
    world.row['transcript_segments'].append(_segment(KEYS[1], 'before', 1, 4))
    _add_piece(world, 5)  # It begins after 40 seconds.
    before = len(world.fetches)

    def listed():
        if len(world.fetches) == before + 2:  # The piece with the deleted card is read, and is asked about next.
            world.listed.add(CID)
            world.client.rows[('legal_holds', UID)] = HOLD

    world.on_fetch = listed
    with pytest.raises(LegalHoldActive):
        save()
    assert set(world.stored) == {'1790000000.000', '1790000010.000'}
    assert world.states == {} and world.projected == [] and world.finished == 0


@pytest.mark.parametrize('error', [DestructiveGateTakeover, PreconditionFailed, ValueError])
@pytest.mark.parametrize('refused', ['when it asks', 'when it erases'])
def test_an_erasure_that_fails_ends_the_save(world, monkeypatch, error, refused):
    """It is no fault of the piece it met. The pieces after it may not be written, nor anything recorded or listed."""
    _pieces(world, (10, 34, [(11, 15), (17, 33)]))
    _dies(world)
    world.projected.clear()
    _delete(world, (10, 16))
    if refused == 'when it asks':  # The first piece is written, and the next one finds the person on the list.
        world.chunks.append({**world.chunks[0], 'key': KEYS[1], 'audio_uri': f'gs://staging/{world.name(KEYS[1])}#7'})
        world.chunks[1].update(capture_start=START, capture_end=START + 5, segments=1)
        world.stage(KEYS[1], 0, wav=_wav(_tone(0, 5)))
        world.row['transcript_segments'].append(_segment(KEYS[1], 'before', 1, 4))
        world.on_fetch = lambda: len(world.bucket.names) == 2 and world.listed.add(CID)
    _add_piece(world, 5)  # It begins after 40 seconds.
    erases = []

    def fails(blob):
        erases.append(blob.name)
        raise error('it could not be erased')

    monkeypatch.setattr(audio_purge, 'delete_generation', fails)
    with pytest.raises(error):
        save()
    assert len(erases) == 1 and f'{START + 40:.3f}' not in world.stored
    assert world.states == {} and world.projected == [] and world.finished == 0


def _left_out(world, cid):
    world.listed.add(cid)


def _sync_off(world, _cid):
    world.user['private_cloud_sync_enabled'] = False


@pytest.mark.parametrize('stops, outcome', [(_left_out, 'left_out'), (_sync_off, 'sync_off')])
@pytest.mark.parametrize('merged', [False, True])
@pytest.mark.parametrize('stored', ['in the card', 'and beside it', 'and no words are left beside it'])
@pytest.mark.parametrize('when', ['before the save', 'while the piece before is stored', 'while this piece is read'])
def test_who_is_left_out_or_has_sync_off_has_nothing_listed_or_erased(world, stops, outcome, merged, stored, when):
    beside = {'in the card': (36, []), 'and beside it': (42, [(37, 41)]), 'and no words are left beside it': (42, [])}
    cid, card = CID, (30, beside[stored][0], [(31, 35), *beside[stored][1]])
    if merged:
        _merge(world)
        cid = SURVIVOR
    row = world.client.rows[('users', UID, 'conversations', cid)]
    _pieces(world, card)
    row['transcript_segments'] = world.row['transcript_segments']
    _dies(world)  # The piece is stored, and workerd recorded none of it.
    earlier, listings = set(world.bucket.names), go_session_audio.LISTINGS._value.get()
    assert earlier
    world.chunks.append({**world.chunks[0], 'key': KEYS[1], 'audio_uri': f'gs://staging/{world.name(KEYS[1])}#7'})
    world.chunks[1].update(capture_start=START, capture_end=START + 12, segments=1)
    world.stage(KEYS[1], 0, wav=_wav(_tone(0, 12)))
    earlier_piece = f'chunks/{UID}/{cid}/1790000000.000.opus'
    row['transcript_segments'].append(_segment(KEYS[1], 'before', 1, 11))
    row['deleted_spans'] = [{'conversation_id': 'card', 'start': _at(30), 'end': _at(36)}]
    if when == 'before the save':
        stops(world, cid)
    elif when == 'while the piece before is stored':
        world.bucket.after = lambda *_args: stops(world, cid)
    else:
        world.on_fetch = lambda: len(world.fetches) == 3 and stops(world, cid)
    world.relisted.clear()
    counts = save()
    if when != 'while this piece is read' or stored != 'in the card':  # What lies in the card is not read.
        assert counts[outcome] == 1 and world.projected == []
        # Sound that was stored and looked at while sync was still on stays, as without a deleted card.
        assert world.bucket.names - earlier <= ({earlier_piece} if stops is _sync_off else set())
        assert earlier <= world.bucket.names
    if when != 'while this piece is read':
        assert go_session_audio.LISTINGS._value.get() == listings
    if when == 'before the save':
        assert world.relisted == []


@pytest.mark.parametrize('stops, outcome', [(_left_out, 'left_out'), (_sync_off, 'sync_off')])
@pytest.mark.parametrize('pieces, stored', [('both', None), ('both', 1), ('both', 11), ('last', None), ('last', 11)])
def test_a_save_asks_after_its_listing_before_it_erases_or_writes(world, monkeypatch, stops, outcome, pieces, stored):
    """The first piece with deleted time asks and lists for all, and the person is listed only then."""
    _pieces(world, *[(0, 6, [(1, 5)]), (10, 22, [(11, 13), (15, 21)])][pieces == 'last' :])
    _delete(world, (0, 6), (10, 14))
    if stored:
        name = f'chunks/{UID}/{CID}/{START + stored:.3f}.opus'
        world.bucket.names.add(name)
        world.bucket.metadata[name] = {
            **{'rendition': 'sync-pcm-reencode', 'pcm_sha256': 'another device', 'v2_start': repr(START + stored)},
            **{'v2_samples': '32000', 'v2_sample_rate': str(RATE)},
        }
        world.bucket.generations[name] = 7
    earlier, uploads, listing = set(world.bucket.names), [], go_session_audio.Save.list_earlier
    world.bucket.after = lambda *args: uploads.append(args)
    monkeypatch.setattr(go_session_audio.Save, 'list_earlier', lambda save: (listing(save), stops(world, CID)))
    assert save()[outcome] == 1
    assert uploads == [] and world.bucket.names == earlier and world.relisted == [] and world.projected == []


@pytest.mark.parametrize('found', ['present', 'staged_missing', 'no_words'])
def test_a_card_deleted_during_a_save_that_writes_nothing_is_not_recorded_with_its_sound(world, monkeypatch, found):
    _pieces(world, (0, 24, FOUR), (30, 36, [(31, 32)]))
    _delete(world, (0, 6), (33, 36))
    _dies(world)  # Everything is stored, and workerd recorded none of it.
    if found == 'staged_missing':
        world.staged.pop(world.name(world.chunks[0]['key']))
    if found == 'no_words':
        world.chunks[0]['segments'] = 0
    world.projected.clear()
    world.on_fetch = lambda: _delete(world, (0, 6), (12, 18), (33, 36))
    owed = []
    with monkeypatch.context() as nothing:
        nothing.setattr(session_audio_purge_jobs, 'owe', lambda *args, **options: owed.append(args))
        nothing.setattr(go_session_audio.Save, '_relist', lambda save: pytest.fail('nothing was erased'))
        assert save()['target_changed'] == 1
    assert owed == [], 'nothing was written'
    assert world.states == {} and world.projected == [] and world.finished == 0
    world.on_fetch = None
    assert save()['saved'] == 1 and world.finished == 1
    if found == 'present':  # Its staged copy is there, so the next save can part it.
        assert _seconds(world) == set(range(6, 12)) | set(range(18, 24)) | set(range(30, 33))


def test_sound_stored_beside_a_part_without_a_free_name_is_recorded_before_it_is_listed(world, monkeypatch):
    """Such a piece is no saved one, but a refusal after the list would leave its other part stored for good."""
    _pieces(world, (0, 24, FOUR))
    _delete(world, (6, 12))
    taken = {f'chunks/{UID}/{CID}/{START:.0f}.{ms:03}.opus' for ms in range(piece_audio.BESIDE + 1)}
    world.bucket.names |= taken
    recorded = []
    publish = go_session_audio.Save._publish
    monkeypatch.setattr(
        go_session_audio.Save, '_publish', lambda save: recorded.append(dict(world.states)) or publish(save)
    )
    assert save()['conflict'] == 1
    assert len(world.bucket.names - taken) == 1, 'the part behind the deleted card is stored'
    assert recorded == [{world.chunks[0]['key']: 'conflict'}]


@pytest.mark.parametrize('ends', [6, 5.995, 5.99])
def test_a_few_living_milliseconds_do_not_lie_in_the_deleted_card(world, ends):
    _pieces(world, (0, 6, [(1, 5)]))
    first, frames = 6 - 0.005, 80
    name = f'chunks/{UID}/{CID}/{START + first:.3f}.opus'
    world.bucket.names.add(name)
    world.bucket.metadata[name] = {
        **{'rendition': 'sync-pcm-reencode', 'pcm_sha256': 'x', 'v2_start': repr(START + first)},
        **{'v2_samples': str(frames), 'v2_sample_rate': str(RATE)},
    }
    world.bucket.generations[name] = 7
    world.staged.clear()
    _delete(world, (0, ends))
    save()
    assert (name in world.bucket.names) == (ends != 6)


def test_a_piece_with_no_free_name_for_what_is_left_erases_nothing(world):
    _pieces(world, (0, 24, FOUR))
    _dies(world)
    others = {f'chunks/{UID}/{CID}/1790000000.{ms:03}.opus' for ms in range(1, piece_audio.BESIDE + 1)}
    before = set(world.bucket.names)
    world.bucket.names |= others
    _delete(world, (18, 24))
    assert save() == {'failed': 1} and world.bucket.names == before | others and world.states == {}
    world.bucket.names -= others
    assert save()['saved'] == 1 and _seconds(world) == set(range(18))


def test_a_cut_between_two_samples_leaves_a_good_object_alone(world):
    _pieces(world, (0, 24, FOUR))
    _delete(world, (0, 6.123456))
    _dies(world)
    before = dict(world.bucket.generations)
    world.client.rows[('legal_holds', UID)] = HOLD  # It would show as ``held`` if there were anything to erase.
    assert save() == {'present': 1, 'saved': 1} and world.bucket.generations == before


@pytest.mark.parametrize('past, holds', [(-0.5, False), (0.5, False), (2, True), (800, True)])
def test_an_object_holds_deleted_time_from_the_second_sample_on(past, holds):
    """The sample at the edge can belong to either side. Two samples or a twentieth of a second cannot."""
    assert piece_audio.reaches((0.0, 6 + past / RATE), [(6.0, 12.0)]) is holds
    assert piece_audio.reaches((6 - past / RATE, 24.0), [(0.0, 6.0)]) is holds


@pytest.mark.parametrize('fraction, first', [(0.4, 96000), (0.6, 96001)])
def test_a_deleted_time_ends_at_the_nearest_sample(fraction, first):
    left = piece_audio.without([(0.0, 24.0)], [(0.0, 6 + fraction / RATE)])
    ((_, sound),) = piece_audio.slices(bytes(2 * 24 * RATE), 0.0, left)
    assert len(sound) // 2 == 24 * RATE - first


@pytest.mark.parametrize('off', [-1, 0, 1])
def test_a_clock_that_rounded_to_the_next_sample_still_finds_the_copy(world, off):
    _pieces(world, (0, 24, FOUR))
    _dies(world)
    (name,) = world.bucket.names
    world.bucket.metadata[name]['v2_start'] = repr(START + off / RATE)
    _delete(world)
    assert save()['saved'] == 1 and _seconds(world) == set(range(6, 24))


def test_the_listing_reaches_past_the_end_of_the_piece(world):
    save()
    ((name, fields),) = [item for item in world.bucket.metadata.items() if '1790000010' in item[0]]
    late = name.replace('010.000', '010.005')
    world.bucket.names, world.bucket.metadata = {late}, {late: fields}
    assert [blob.name for blob in piece_audio.saved_near(UID, CID, START, START + 10)] == [late]


def test_another_device_s_sound_of_the_deleted_card_goes_too_and_that_of_the_next_piece_is_left_to_its_own_save(world):
    _pieces(world, (0, 24, FOUR))
    _delete(world, (0, 6), (23.5, 40))
    fields = {'v2_sample_rate': '16000', 'rendition': 'sync-pcm-reencode', 'pcm_sha256': 'another device'}
    folder = f'chunks/{UID}/{CID}/'
    for start, samples in ((1, 32000), (5, 32000), (24, 32000)):
        name = f'{folder}{START + start:.3f}.opus'
        world.bucket.names.add(name)
        world.bucket.metadata[name] = {**fields, 'v2_start': repr(START + start), 'v2_samples': str(samples)}
        world.bucket.generations[name] = 7
    save()
    # One lies in the deleted card, one reaches out of it, and one belongs to the next piece.
    assert {name.removeprefix(folder) for name in world.bucket.names} == {
        f'{START + start:.3f}.opus' for start in (5, 6, 24)
    }


@pytest.mark.parametrize('span', [{}, {'v2_start': repr(START + 8), 'v2_samples': '16000', 'v2_sample_rate': '16000'}])
def test_another_device_s_sound_stays_when_only_a_hidden_line_or_its_name_puts_it_in_deleted_time(
    world, monkeypatch, span
):
    """Of no length nobody can say where it ends, and a line hidden beside the card is not the card."""
    _pieces(world, (0, 24, FOUR))
    _delete(world)
    left = go_session_audio.Save.left_of
    monkeypatch.setattr(go_session_audio.Save, 'left_of', lambda *a: [s for s in left(*a) if s['start'] != 7])
    name = f'chunks/{UID}/{CID}/{START + (8 if span else 1):.3f}.opus'
    world.bucket.names.add(name)
    world.bucket.metadata[name] = {'rendition': 'sync-pcm-reencode', 'pcm_sha256': 'another device', **span}
    assert save()['saved'] == 1 and name in world.bucket.names


@pytest.mark.parametrize('moved, goes', [(0.005, True), (0.02, False)])
def test_a_copy_that_was_moved_on_a_little_still_lies_in_the_deleted_card(world, moved, goes):
    _pieces(world, (0, 6, [(1, 5)]))
    _dies(world)
    world.staged.clear()
    _from_before_the_marks(world)
    (name,) = world.bucket.names
    world.bucket.metadata[name]['v2_start'] = repr(START + moved)
    _delete(world)
    save()
    assert (world.bucket.names == set()) == goes


@pytest.mark.parametrize('samples', [1, 8, 16])
@pytest.mark.parametrize(
    'start, inside',  # In samples, seen from the end of a deleted card of a second.
    [(-100, True), (0, False), (5000, False), (-20000, False)],
)
def test_an_object_of_a_millisecond_lies_in_the_deleted_card_only_when_it_is_there(samples, start, inside):
    fields = {'v2_start': repr(START + 1 + start / RATE), 'v2_samples': str(samples), 'v2_sample_rate': str(RATE)}
    blob = SimpleNamespace(metadata=fields)
    assert piece_audio.lies_in(blob, [(START, START + 1)]) == inside
    assert not piece_audio.lies_in(blob, [])


def test_deleted_times_that_overlap_count_once():
    blob = SimpleNamespace(metadata={'v2_start': repr(START), 'v2_samples': str(RATE), 'v2_sample_rate': str(RATE)})
    assert not piece_audio.lies_in(blob, [(START, START + 0.6), (START - 1, START + 0.6)])
    assert piece_audio.lies_in(blob, [(START + 0.4, START + 2), (START - 1, START + 0.6)])


def test_two_deleted_cards_that_meet_cover_what_lies_in_both(world):
    _pieces(world, (0, 12, TOGETHER[1]))
    _dies(world)
    world.staged.clear()
    _delete(world, (0, 6), (6, 12))
    save()
    assert world.bucket.names == set()


def test_a_hold_does_not_stop_a_piece_with_nothing_to_erase(world):
    _recording(world, 'one piece for both')
    _delete(world)
    world.client.rows[('legal_holds', UID)] = HOLD
    assert save()['saved'] == 1 and _seconds(world) == set(range(6, 12))


@pytest.mark.parametrize(
    'mark, value', [('rendition', 'live'), ('pcm_sha256', None), ('v2_samples', '112000'), ('v2_sample_rate', '8000')]
)
def test_only_a_save_s_own_sound_of_the_piece_is_taken_back(world, mark, value):
    _recording(world, 'one piece for both')
    save()
    (name,) = world.bucket.names
    world.states = {}
    _delete(world)
    fields = {**world.bucket.metadata[name], mark: value}
    world.bucket.metadata[name] = {key: value for key, value in fields.items() if value is not None}
    assert save() == {'stored': 1, 'saved': 1} and name in world.bucket.names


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
