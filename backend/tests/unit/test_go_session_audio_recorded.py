"""What a save looks at once more after its sound was recorded, and what becomes of sound that nobody recorded."""

from datetime import timedelta
import functools
import json
from unittest.mock import Mock

import pytest

from google.api_core.exceptions import ServiceUnavailable

from database import record_projection_rebuild, session_audio_purge_jobs as jobs
from database.legal_holds import DestructiveOperationInProgress, LegalHoldActive
from tests.unit.test_audio_resend import FILES, _deleted, phone  # noqa: F401
from tests.unit.test_go_session_audio import CID, KEYS, SESSION, START, UID, _add_piece, save, world  # noqa: F401
from tests.unit.test_go_session_audio_deleted_card import (
    ENDED,
    HOLD,
    SHAPES,
    UNREADABLE,
    _chunks,
    _delete,
    _pieces,
    _recording,
    _seconds,
)
from tests.unit.test_go_session_audio_purge import Killed, _handle, _owed, _remove
from tests.unit.test_go_session_audio_redirects import SURVIVOR, _merge
from utils.batch_pipeline import go_session, go_session_audio, piece_audio
from utils.batch_pipeline.go_transport import AudioListUnavailable, GoAdmissionUnavailable
from utils.other import storage

LEFT = {'a piece each': set(range(2700, 2710)), 'one piece for both': set(range(6, 12))}


def _while_recorded(world, action, asked=0):
    """Run it once, after the last look before the sound is recorded and before workerd has recorded it.

    ``asked``: how often this save asks workerd before that, once something is stored.
    """
    before = []

    def settle():
        if world.bucket.names:
            before.append(1)
        if len(before) == asked + 1:
            world.on_settle = None
            action()

    world.on_settle = settle


@pytest.mark.parametrize('shape', SHAPES)
def test_a_card_deleted_while_its_sound_is_recorded_is_cut_out_by_the_same_save(world, shape):
    _recording(world, shape)
    _while_recorded(world, lambda: _delete(world))
    done = save()
    assert (done['stored'], done['saved'], world.finished) == (2, 1, 1)  # What both of its tries did.
    assert _seconds(world) == LEFT[shape] and set(world.states.values()) == {'saved'}


@pytest.mark.parametrize('dies', ['before its last look', 'after it'])
@pytest.mark.parametrize('shape', SHAPES)
def test_a_save_that_dies_there_leaves_the_cut_to_the_next_one(world, monkeypatch, shape, dies):
    _recording(world, shape)
    _while_recorded(world, lambda: _delete(world))
    look = go_session_audio.Save._changed

    def killed(this):
        if dies == 'after it':
            assert look(this) == 'target_changed'
        raise Killed

    with monkeypatch.context() as process:
        process.setattr(go_session_audio.Save, '_changed', killed)
        with pytest.raises(Killed):
            save()
    # workerd would list none of it, and nothing says that the save is over.
    assert set(world.states.values()) == {'saved'} and world.finished == 0 and 1 in _seconds(world)
    assert save()['saved'] == 1 and world.finished == 1 and _seconds(world) == LEFT[shape]


def test_what_was_found_stored_is_recorded_before_the_last_look_too(world):
    _recording(world, 'one piece for both')
    save()
    world.states.clear()  # A save before it broke off.
    _while_recorded(world, lambda: _delete(world), asked=1)
    assert save()['saved'] == 1 and _seconds(world) == LEFT['one piece for both']


@pytest.mark.parametrize('hold', [HOLD, UNREADABLE])
def test_a_hold_that_came_with_the_deletion_keeps_the_sound_and_the_session_owed(world, hold):
    _recording(world, 'one piece for both')
    _while_recorded(world, lambda: (_delete(world), world.client.rows.update({('legal_holds', UID): hold})))
    assert save()['blocked'] == 1 and world.finished == 0 and 1 in _seconds(world)
    world.client.rows[('legal_holds', UID)] = ENDED
    assert save()['saved'] == 1 and _seconds(world) == LEFT['one piece for both']


def test_a_save_that_cloud_sync_ends_takes_its_last_look_too(world):
    """The third piece finds it off. The second is erased, the first was stored before and is recorded."""
    _add_piece(world, 3)
    _pieces(world, (0, 6, [(1, 5)]), (10, 16, [(11, 15)]), (20, 26, [(21, 25)]))
    sync = lambda on: world.user.update(private_cloud_sync_enabled=on)
    world.on_fetch = lambda: len(world.fetches) == 3 and sync(False)
    _while_recorded(world, lambda: (_delete(world), sync(True)))
    assert save()['saved'] == 1 and _seconds(world) == {*range(10, 16), *range(20, 26)}


def test_a_saved_piece_without_deleted_time_is_not_looked_at_again(world):
    _pieces(world, (0, 6, [(1, 5)]), (2700, 2710, [(2701, 2709)]))
    save()
    fetched = len(world.fetches)
    _delete(world, (2700, 2703))
    assert save()['saved'] == 1 and _seconds(world) == {*range(6), *range(2703, 2710)}
    assert world.fetches[fetched:] == [world.name(KEYS[1])]


def test_a_saved_piece_without_its_staged_copy_counts_as_no_missing_one(world):
    _recording(world, 'one piece for both')
    save()
    _delete(world)
    world.staged.clear()
    names = set(world.bucket.names)
    assert save() == {'present': 1, 'saved': 1} and world.bucket.names == names


def test_a_dry_run_asks_for_no_saved_pieces(world):
    _recording(world, 'one piece for both')
    save()
    _delete(world)
    assert save(dry_run=True) == {'saved': 1}


def test_out_of_time_what_is_saved_is_still_cut_and_something_new_stored(world, monkeypatch):
    _pieces(world, (20, 32, [(21, 25), (27, 31)]), (0, 6, [(1, 5)]))
    save()
    world.bucket.names = {name for name in world.bucket.names if float(name[-19:-5]) > START}
    del world.states[KEYS[1]]
    _delete(world, (20, 26))
    monkeypatch.setattr(go_session_audio, 'SAVE_SECONDS', -1)
    assert save()['saved'] == 1 and _seconds(world) == {*range(6), *range(26, 32)}
    assert world.states[KEYS[1]] == 'saved'


def test_a_recording_without_a_deletion_is_listed_once(world, monkeypatch):
    asked, answer = [], go_session._call
    ask = lambda method, path, *args, **options: asked.append(path) or answer(method, path, *args, **options)
    monkeypatch.setattr(go_session, '_call', ask)
    _recording(world, 'one piece for both')
    save()
    assert asked.count(go_session.AUDIO_PATH) == 1
    _delete(world)
    save()
    assert asked.count(go_session.AUDIO_PATH) == 3


# Sound that nobody recorded.


def _run(world, age=jobs.PASSES[0]):
    """How the task of the one debt ends when it is this old. An error leaves it to be sent again."""
    ((job, row),) = _owed(world).items()
    row.update(armed_at=jobs._now() - age, generation=int(row.get('generation') or 0) + 1)  # It was sent out.
    task = {'job_id': job, 'generation': row['generation'], 'kind': 'session_audio'}
    answer = json.loads(_handle(task).body)
    return answer.get('outcome', answer['status'])


@pytest.fixture
def left(world, monkeypatch):
    """A save writes its sound, workerd has no valid list, and nothing may be erased then. Returns the run of its debt."""

    def broken_off(fails=lambda: bool(world.bucket.names)):
        with monkeypatch.context() as process, pytest.raises(AudioListUnavailable):

            def settle():
                if fails():
                    process.setattr(go_session_audio, 'GATE_WAITS', ())
                    process.setattr(
                        storage, 'audio_purge_gate', Mock(side_effect=DestructiveOperationInProgress('peer'))
                    )
                    raise AudioListUnavailable('no list')

            world.on_settle = settle
            save()
        world.on_settle = None
        return functools.partial(_run, world)

    return broken_off


def test_what_nobody_recorded_of_someone_left_out_is_erased(world, left):
    _recording(world, 'one piece for both')
    run = left()
    assert world.bucket.names and world.states == {}
    world.listed.add(CID)
    assert run() == 'kept' and world.bucket.names == set() and world.relisted[-1] == (UID, CID)
    assert run(jobs.PASSES[1]) == 'kept' and _owed(world) == {}


def test_so_it_is_in_the_conversation_a_merge_moved_the_session_to(world, left):
    _merge(world)
    run = left()
    world.listed.add(SURVIVOR)
    assert run() == 'kept' and world.bucket.names == set() and world.relisted[-1] == (UID, SURVIVOR)


def test_it_waits_while_the_session_still_owes_a_save(world, left):
    _recording(world, 'one piece for both')
    run, names = left(), set(world.bucket.names)
    for age in (*jobs.PASSES, timedelta(days=29)):
        assert run(age) == 'unrecorded' and world.bucket.names == names
        ((_, row),) = _owed(world).items()
        assert row['due_at'] - jobs._now() > timedelta(hours=23)
    assert run(jobs.UNRECORDED_FOR) == 'kept' and _owed(world) == {} and world.bucket.names == names


def test_what_a_later_save_recorded_stays(world, left):
    _recording(world, 'one piece for both')
    run = left()
    assert save() == {'present': 1, 'saved': 1}
    names = set(world.bucket.names)
    assert run() == 'kept' and run(jobs.PASSES[1]) == 'kept' and _owed(world) == {} and world.bucket.names == names


def test_what_a_later_save_recorded_stays_also_of_someone_left_out(world, left):
    _recording(world, 'a piece each')
    run = left()
    assert save()['saved'] == 1
    names = set(world.bucket.names)
    world.listed.add(CID)
    assert run() == 'kept' and world.bucket.names == names


@pytest.mark.parametrize(
    'says,outcome',
    [
        (None, 'unrecorded'),
        ({'version': 1, 'owned': True}, 'unrecorded'),
        ({'version': 1, 'owned': False, 'recorded': None}, 'unrecorded'),
        ({'version': 2, 'owned': False, 'recorded': []}, 'retry'),
    ],
)
def test_it_stays_owed_while_workerd_cannot_say_what_is_recorded(world, left, monkeypatch, says, outcome):
    _recording(world, 'one piece for both')
    run, names = left(), set(world.bucket.names)
    world.listed.add(CID)
    answer = go_session._call
    asked = lambda method, path, *args, **options: (
        says if path == go_session.AUDIO_OWNED_PATH else answer(method, path, *args, **options)
    )
    with monkeypatch.context() as old:
        old.setattr(go_session, '_call', asked)
        assert run() == outcome and world.bucket.names == names
        assert run(jobs.UNRECORDED_FOR + timedelta(days=10)) == outcome and _owed(world)
    assert run() == 'kept' and world.bucket.names == set()


def test_what_no_save_can_record_any_more_goes(world, left):
    _recording(world, 'one piece for both')
    run = left()
    world.states[world.chunks[0]['key']] = 'sync_off'
    assert run() == 'kept' and world.bucket.names == set()


def _dies_before_the_record(world, monkeypatch, act=save):
    with monkeypatch.context() as process, pytest.raises(Killed):
        process.setattr(go_session_audio.Save, '_record', Mock(side_effect=Killed))
        act()
    assert world.bucket.names and 'saved' not in world.states.values()


def test_a_piece_whose_staged_copy_is_gone_keeps_its_only_sound(world, monkeypatch):
    _recording(world, 'one piece for both')
    _dies_before_the_record(world, monkeypatch)
    names = set(world.bucket.names)
    world.staged.clear()
    save()
    assert world.states == {KEYS[0]: 'staged_missing'}
    assert _run(world) == 'unrecorded' and world.bucket.names == names
    world.listed.add(CID)
    assert _run(world) == 'kept' and world.bucket.names == set()


SHORT, LONG = (0, 6, [(1, 5)]), (0, 12, [(1, 5), (7, 11)])


@pytest.mark.parametrize('listed', [False, True])
@pytest.mark.parametrize('moved', [False, True])
def test_a_longer_piece_that_was_recorded_with_the_help_of_it_keeps_it(world, monkeypatch, moved, listed):
    """The first save dies with the shorter piece stored. The next one stores only the rest of the longer one."""
    _pieces(world, SHORT, LONG)
    both, world.chunks = world.chunks, world.chunks[:1]
    _dies_before_the_record(world, monkeypatch)
    world.chunks = both
    if moved:  # The words of the shorter piece are now the longer one's.
        lines = world.row['transcript_segments']
        world.row['transcript_segments'] = [line for line in lines if KEYS[0] not in str(line['speaker_id_scope'])]
    else:
        del world.staged[world.name(KEYS[0])]
    save()
    assert world.states == {KEYS[0]: 'no_retained_text' if moved else 'staged_missing', KEYS[1]: 'saved'}
    if listed:
        world.listed.add(CID)
    assert _seconds(world) == set(range(12))
    _run(world)
    assert _seconds(world) == set(range(12))


def test_so_does_one_that_was_recorded_beside_a_deleted_card(world, monkeypatch):
    _pieces(world, SHORT, LONG)
    both, world.chunks = world.chunks, world.chunks[:1]
    _dies_before_the_record(world, monkeypatch)
    world.chunks = both
    del world.staged[world.name(KEYS[0])]
    _delete(world, (10, 12))
    save()
    assert world.states[KEYS[1]] == 'saved' and _seconds(world) == set(range(10))
    world.listed.add(CID)
    _run(world)
    assert _seconds(world) == set(range(10))


def test_sound_that_a_phone_sends_again_stays_until_that_is_recorded(phone, monkeypatch):
    world = phone.world
    _dies_before_the_record(world, monkeypatch, phone.send)
    names, (first,) = set(world.bucket.names), _owed(world)
    ran, record = [], go_session_audio.Save._record

    def before_the_record(this):
        others = {
            job: world.client.rows.pop((jobs.SESSION_AUDIO_COLLECTION, job)) for job in set(_owed(world)) - {first}
        }
        ran.append(_run(world))
        world.client.rows.update({(jobs.SESSION_AUDIO_COLLECTION, job): row for job, row in others.items()})
        return record(this)

    monkeypatch.setattr(go_session_audio.Save, '_record', before_the_record)
    phone.send()
    assert ran == ['unrecorded'] and set(world.states.values()) == {'saved'} and world.bucket.names == names


def test_an_erasure_whose_list_cannot_be_marked_is_not_begun(world, left, monkeypatch):
    _recording(world, 'one piece for both')
    run, names = left(), set(world.bucket.names)
    world.states[KEYS[0]] = 'sync_off'
    with monkeypatch.context() as down:
        down.setattr(record_projection_rebuild, 'mark_due', Mock(side_effect=ServiceUnavailable('synthetic')))
        assert run() == 'retry' and world.bucket.names == names
    steps, erase = [], go_session_audio.audio_purge.delete_generation
    monkeypatch.setattr(record_projection_rebuild, 'mark_due', lambda *_: steps.append('marked'))
    monkeypatch.setattr(
        go_session_audio.audio_purge, 'delete_generation', lambda blob: steps.append('erased') or erase(blob)
    )
    assert run() == 'kept' and world.bucket.names == set() and steps == ['marked', 'erased', 'marked']


def test_many_pieces_are_asked_about_in_parts(world, monkeypatch):
    monkeypatch.setattr(go_session, 'AUDIO_PIECES_PER_CALL', 1)
    _pieces(world, SHORT, LONG)
    world.states.update({key: 'saved' for key in KEYS[:2]})
    assert go_session.recorded_pieces(UID, SESSION, KEYS[:2]) == set(KEYS[:2]) and len(world.asked) == 2


def test_what_was_recorded_before_stays_also_of_someone_left_out(world, left, monkeypatch):
    monkeypatch.setattr(go_session_audio, 'BATCH', 1)
    _pieces(world, (0, 6, [(1, 5)]), (10, 16, [(11, 15)]))
    run = left(lambda: len(world.states) == 1)
    assert _seconds(world) == {*range(6), *range(10, 16)}
    world.listed.add(CID)
    assert run() == 'kept' and _seconds(world) == set(range(6))


def test_what_an_earlier_save_stored_stays_also_in_its_new_place(world, left):
    """The save found this sound. It wrote it again only because the owner had deleted the card beside it."""
    _pieces(world, (0, 12, [(1, 5), (7, 11)]), (20, 32, [(21, 25), (27, 31)]))
    save()
    world.states.clear()
    for fields in world.bucket.metadata.values():
        del fields['save'], fields['piece']  # From before a save marked its sound.
    _delete(world, (0, 6), (20, 26))
    mine = {*range(6, 12), *range(26, 32)}
    run = left(lambda: _seconds(world) == mine)
    world.listed.add(CID)
    assert run() == 'kept' and _seconds(world) == mine


def test_what_took_the_place_of_an_earlier_saves_sound_stays(world, left):
    """This save's own sound, but the conversation had it before: a shorter piece holds the start of a longer one."""
    longer = [(first, first + 18, [(first + 1, first + 5), (first + 13, first + 17)]) for first in (20, 60)]
    _chunks(world, *longer)
    save()
    world.states.clear()
    _chunks(world, *longer, *((first, first + 12, [(first + 1, first + 5)]) for first in (20, 60)))
    _delete(world, (32, 38), (72, 78))
    rest = {*range(20, 32), *range(60, 72)}
    run = left(lambda: _seconds(world) == rest)
    world.listed.add(CID)
    assert run() == 'kept' and _seconds(world) == rest


def test_sound_recorded_beside_a_part_without_a_free_name_stays(world, monkeypatch):
    """workerd names only saved pieces, and this one still lacks a part. The save dies just after it was recorded."""
    _pieces(world, (0, 12, [(1, 5), (7, 11)]))
    _delete(world, (4, 6))
    taken = {f'chunks/{UID}/{CID}/{START:.0f}.{ms:03}.opus' for ms in range(piece_audio.BESIDE + 1)}
    world.bucket.names |= taken
    with monkeypatch.context() as process, pytest.raises(Killed):
        process.setattr(go_session_audio.Save, '_changed', Mock(side_effect=Killed))
        save()
    names = world.bucket.names - taken
    assert world.states == {KEYS[0]: 'conflict'} and len(names) == 1
    world.listed.add(CID)
    assert _run(world) == 'kept' and world.bucket.names - taken == names


def test_a_hold_keeps_what_nobody_recorded_and_it_stays_owed(world, left):
    _recording(world, 'one piece for both')
    run, names = left(), set(world.bucket.names)
    world.listed.add(CID)
    world.client.rows[('legal_holds', UID)] = HOLD
    assert run() == 'held' and world.bucket.names == names
    world.client.rows[('legal_holds', UID)] = UNREADABLE
    assert run() == 'retry' and world.bucket.names == names and len(_owed(world)) == 1
    world.client.rows[('legal_holds', UID)] = ENDED
    assert run() == 'kept' and world.bucket.names == set()


def test_it_stays_owed_while_workerd_cannot_answer(world, left):
    _recording(world, 'one piece for both')
    run, names = left(), set(world.bucket.names)
    world.listed.add(CID)
    world.on_settle = Mock(side_effect=AudioListUnavailable('no list'))
    assert run(jobs.PASSES[1]) == run(jobs.UNRECORDED_FOR) == 'unrecorded'
    world.on_settle = Mock(side_effect=GoAdmissionUnavailable('no answer'))
    assert run(jobs.PASSES[1]) == 'retry' and world.bucket.names == names and len(_owed(world)) == 1


def test_what_nobody_recorded_of_a_phones_own_files_is_erased_too(phone):
    world = phone.world

    def settle():
        if world.bucket.names:
            world.listed.add(CID)
            world.client.rows[('legal_holds', UID)] = HOLD

    world.on_settle = settle
    with pytest.raises(LegalHoldActive):
        phone.send()
    world.on_settle = None
    assert len(world.bucket.names) == 2
    world.client.rows[('legal_holds', UID)] = ENDED
    assert _run(world) == 'kept' and world.bucket.names == set()


def test_a_phones_own_files_change_no_saved_sound(phone):
    """The phone has only the files of what is still missing. The session's next save cuts what is saved."""
    first, second = (piece['key'] for piece in phone.pieces)
    phone.world.states[first] = 'saved'
    phone.world.row['deleted_spans'] = _deleted(3, 5)
    assert phone.send(FILES[1:]) == 'unproven' and phone.world.states == {first: 'saved', second: 'saved'}
    assert set(phone.world.stored) == {'1790000015.000'} and phone.world.fetches == []


def test_the_sound_of_a_deleted_conversation_goes_without_a_question(world, left):
    _recording(world, 'one piece for both')
    run = left()
    ((job, row),) = _owed(world).items()
    _remove(world, CID)
    world.client.rows[(jobs.SESSION_AUDIO_COLLECTION, job)] = row
    for other in set(_owed(world)) - {job}:
        del world.client.rows[(jobs.SESSION_AUDIO_COLLECTION, other)]
    world.on_settle = lambda: pytest.fail('nobody to ask')
    assert run() == 'erased' and world.bucket.names == set()


def test_only_this_saves_sound_is_erased(world, left):
    _recording(world, 'one piece for both')
    run = left()
    (mine,) = world.bucket.names
    other = f'chunks/{UID}/{CID}/{START + 60:.3f}.opus'
    world.bucket.names.add(other)
    world.bucket.metadata[other] = {**world.bucket.metadata[mine], 'save': 'another'}
    world.listed.add(CID)
    assert run() == 'kept' and world.bucket.names == {other}
