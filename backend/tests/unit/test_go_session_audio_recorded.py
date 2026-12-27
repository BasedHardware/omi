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
    assert _run(world) == 'kept' and _seconds(world) == set(range(12))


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


def test_sound_that_a_phone_sends_again_keeps_what_it_found_under_another_protection_level(phone, monkeypatch):
    """The earlier objects are of pieces that are gone since, so only a note can keep them."""
    world = phone.world
    _dies_before_the_record(world, monkeypatch, phone.send)
    names = set(world.bucket.names)
    for metadata in world.bucket.metadata.values():
        metadata['piece'] = '9' * 64
    world.user['data_protection_level'] = 'enhanced'
    phone.send()
    assert set(world.states.values()) == {'saved'}
    assert _run(world) == 'kept' and world.bucket.names == names


def _short_then_long(world, monkeypatch, act=save):
    """The first save knows only the shorter piece and dies with it stored. Then its staged copy expires."""
    _pieces(world, SHORT, LONG)
    both, world.chunks = world.chunks, world.chunks[:1]
    _dies_before_the_record(world, monkeypatch)
    world.chunks = both
    del world.staged[world.name(KEYS[0])]
    ((job, _),) = _owed(world).items()
    return job


def _run_each(world, age=jobs.PASSES[0]):
    """Each debt is run beside the others."""
    for job in list(_owed(world)):
        others = {path: world.client.rows.pop(path) for path in list(world.client.rows) if _is_other_debt(path, job)}
        _run(world, age)
        world.client.rows.update(others)


def _is_other_debt(path, job):
    return path[0] == jobs.SESSION_AUDIO_COLLECTION and path[1] != job


@pytest.mark.parametrize('listed', [False, True])
def test_a_longer_piece_that_was_found_whole_keeps_what_it_needs_too(world, monkeypatch, listed):
    """Both were stored by the save that died, so the next one writes nothing."""
    _pieces(world, SHORT, LONG)
    _dies_before_the_record(world, monkeypatch)
    del world.staged[world.name(KEYS[0])]
    save()
    assert world.states == {KEYS[0]: 'staged_missing', KEYS[1]: 'saved'} and _seconds(world) == set(range(12))
    if listed:
        world.listed.add(CID)
    _run(world)
    assert _seconds(world) == set(range(12))


def test_nothing_is_recorded_while_it_cannot_be_noted_what_it_needs(world, monkeypatch):
    _short_then_long(world, monkeypatch)
    with monkeypatch.context() as down, pytest.raises(ServiceUnavailable):
        down.setattr(jobs, 'note', Mock(side_effect=ServiceUnavailable('synthetic')))
        save()
    assert KEYS[1] not in world.states
    assert save()['saved'] == 1 and world.states[KEYS[1]] == 'saved'
    world.listed.add(CID)
    _run_each(world)
    assert _seconds(world) == set(range(12))


@pytest.mark.parametrize('recorded', [False, True])
def test_a_run_that_looked_before_the_note_does_not_erase_after_it(world, monkeypatch, recorded):
    """The other save comes while this run asks workerd."""
    first = _short_then_long(world, monkeypatch)
    world.states[KEYS[0]] = 'sync_off'  # Cloud sync was off for a while. The longer piece came later.
    look = piece_audio.written_by

    def beside(*args):
        monkeypatch.setattr(piece_audio, 'written_by', look)
        if recorded:
            assert save()['saved'] == 1
        return look(*args)

    monkeypatch.setattr(piece_audio, 'written_by', beside)
    assert _run(world) == ('unrecorded' if recorded else 'kept')
    assert _seconds(world) == (set(range(12)) if recorded else set())
    if recorded:
        assert _run(world, jobs.PASSES[1]) == 'kept' and _seconds(world) == set(range(12))
    else:
        assert _owed(world)[first]['save']['erased'] and save()['saved'] == 1 and _seconds(world) == set(range(12))


def test_what_a_save_noted_and_then_did_not_record_keeps_nothing(world, monkeypatch):
    first = _short_then_long(world, monkeypatch)
    with monkeypatch.context() as process, pytest.raises(Killed):
        process.setattr(go_session, 'settle_audio', lambda _uid, _session, states, **_: not states or _dies())
        save()
    assert KEYS[1] not in world.states and _owed(world)[first]['save']['leans']
    world.listed.add(CID)
    _run_each(world)
    assert _seconds(world)  # Until the next run its record could still be on the way.
    _run_each(world)
    assert not _seconds(world)


def _dies():
    raise Killed


def test_the_notes_of_one_debt_add_up(world, monkeypatch):
    first = _short_then_long(world, monkeypatch)
    leans = [{'file': 'one', 'session': SESSION, 'origin': CID, 'piece': key} for key in KEYS[:2]]
    for lean in (leans[0], *leans):
        jobs.note(first, leans=[lean])
    jobs.note(first, kept=['two'])
    assert _owed(world)[first]['save']['leans'] == leans
    assert jobs.claim(first, ['one', 'two', 'three'], leans[:1]) == {'three'}
    assert jobs.claim(first, ['one', 'two', 'three'], leans) == {'one', 'three'}
    assert _owed(world)[first]['save']['erased'] == ['one', 'three']
    jobs.note('0' * 32, leans=leans)  # Its save is over: nothing to tell.
    assert set(_owed(world)) == {first}


def test_a_save_does_not_record_with_the_help_of_what_is_being_erased(world, monkeypatch):
    first = _short_then_long(world, monkeypatch)
    (file,) = (name.rpartition('/')[2] for name in world.bucket.names)
    assert jobs.claim(first, [file]) == {file}
    with pytest.raises(GoAdmissionUnavailable):
        save()
    assert KEYS[1] not in world.states
    world.bucket.names = {name for name in world.bucket.names if not name.endswith(file)}
    assert save()['saved'] == 1 and _seconds(world) == set(range(12))


def test_sound_that_two_sessions_need_is_asked_about_in_both(world, monkeypatch):
    first = _short_then_long(world, monkeypatch)
    (file,) = (name.rpartition('/')[2] for name in world.bucket.names)
    world.states[KEYS[0]] = 'sync_off'
    jobs.note(first, leans=[{'file': file, 'session': 'other', 'origin': 'another', 'piece': KEYS[1]}])
    asked, recorded, settle = {}, go_session.recorded_pieces, go_session.settle_audio

    def takes(uid, session, states, *, finished, into):
        asked[session] = into
        return session == 'other' or settle(uid, session, states, finished=finished, into=into)

    monkeypatch.setattr(go_session, 'settle_audio', takes)
    says = lambda uid, session, keys: set(keys) if session == 'other' else recorded(uid, session, keys)
    monkeypatch.setattr(go_session, 'recorded_pieces', says)
    assert _run(world) == 'kept' and _seconds(world) == set(range(6)) and asked == {SESSION: None, 'other': CID}


def test_a_save_that_loses_the_list_keeps_what_another_one_has_recorded(world):
    """The other save ran from beginning to end between this one's upload and its record."""
    _recording(world, 'one piece for both')

    def settle():
        if world.bucket.names:
            world.on_settle = None
            assert save() == {'present': 1, 'saved': 1}
            raise AudioListUnavailable('no list')

    world.on_settle = settle
    with pytest.raises(AudioListUnavailable):
        save()
    assert set(world.states.values()) == {'saved'} and _seconds(world) == set(range(12))


def test_so_does_a_save_that_may_record_nothing_any_more(world):
    """The person is put on the list after the other save was over. What only this one wrote goes."""
    _pieces(world, (0, 6, [(1, 5)]), (10, 16, [(11, 15)]))
    both = world.chunks

    def settle():
        if len(world.bucket.names) == 2:
            world.on_settle, world.chunks = None, both[:1]
            assert save() == {'present': 1, 'saved': 1}
            world.chunks = both
            world.listed.add(CID)

    world.on_settle = settle
    assert save()['left_out'] == 1 and world.states == {KEYS[0]: 'saved'} and _seconds(world) == set(range(6))


def test_what_no_save_can_record_goes_beside_a_piece_that_still_waits(world, monkeypatch):
    _pieces(world, (0, 6, [(1, 5)]), (10, 16, [(11, 15)]))
    _dies_before_the_record(world, monkeypatch)
    world.states.update({KEYS[0]: 'no_retained_text', KEYS[1]: 'sync_off'})
    assert _run(world) == 'unrecorded' and _seconds(world) == set(range(6))


def test_a_debt_is_run_without_the_list_of_what_is_left_to_save(world, monkeypatch):
    """workerd gives that list only once it can ask for the requests of its owners."""
    _recording(world, 'one piece for both')
    _dies_before_the_record(world, monkeypatch)
    world.states[KEYS[0]] = 'sync_off'
    monkeypatch.setattr(go_session, 'unsaved_audio', Mock(side_effect=GoAdmissionUnavailable('503')))
    assert _run(world) == 'kept' and not _seconds(world)


def test_a_piece_of_which_only_deleted_words_were_stored_goes_without_its_staged_copy(world, monkeypatch):
    """The sound reaches a little past the deleted card."""
    _pieces(world, (0, 12, [(1, 5)]))
    _dies_before_the_record(world, monkeypatch)
    world.staged.clear()
    _delete(world)
    assert save()['saved'] == 1 and world.states == {KEYS[0]: 'no_retained_text'} and not _seconds(world)


def test_but_not_of_someone_who_is_left_out_by_then(world, monkeypatch):
    _pieces(world, (0, 12, [(1, 5)]))
    _dies_before_the_record(world, monkeypatch)
    world.staged.clear()
    _delete(world)
    asked = []
    world.on_settle = lambda: asked.append(1) or len(asked) == 2 and world.listed.add(CID)
    assert save()['left_out'] == 1 and world.states == {} and _seconds(world) == set(range(12))


@pytest.mark.parametrize('hold', [HOLD, UNREADABLE])
def test_so_it_does_once_a_hold_is_over(world, monkeypatch, hold):
    _pieces(world, (0, 12, [(1, 5)]))
    _dies_before_the_record(world, monkeypatch)
    world.staged.clear()
    _delete(world)
    world.client.rows[('legal_holds', UID)] = hold
    assert save()['blocked'] == 1 and _seconds(world) == set(range(12))
    world.client.rows[('legal_holds', UID)] = ENDED
    assert save()['saved'] == 1 and not _seconds(world)


def test_a_longer_piece_keeps_what_was_stored_under_another_protection_level(world, monkeypatch):
    _short_then_long(world, monkeypatch)
    world.user['data_protection_level'] = 'enhanced'
    save()
    names = set(world.bucket.names)
    assert world.states[KEYS[1]] == 'saved' and {name.endswith('.enc') for name in names} == {True, False}
    world.listed.add(CID)
    _run_each(world)
    assert world.bucket.names == names


def test_a_run_after_one_that_died_right_after_its_erasure_marks_the_list(world, left, monkeypatch):
    _recording(world, 'one piece for both')
    run = left()
    world.states[KEYS[0]] = 'sync_off'
    steps, erase = [], go_session_audio.audio_purge.delete_generation
    monkeypatch.setattr(record_projection_rebuild, 'mark_due', lambda *_: steps.append('marked'))

    def dies(blob):
        erase(blob)
        steps.append('erased')
        raise Killed

    with monkeypatch.context() as process, pytest.raises(Killed):
        process.setattr(go_session_audio.audio_purge, 'delete_generation', dies)
        run()
    assert run() == 'kept' and steps == ['marked', 'erased', 'marked']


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
