"""Two saves, or a save and the job that erases what nobody recorded, at one stored object: who may erase it, and when."""

import contextlib
import json
from unittest.mock import Mock

import pytest

from database import session_audio_purge_jobs as jobs
from tests.unit.test_audio_resend import _deleted, phone  # noqa: F401
from tests.unit.test_go_session_audio import CID, KEYS, SESSION, UID, save, world  # noqa: F401
from tests.unit.test_go_session_audio_deleted_card import _chunks, _delete, _dies, _pieces, _seconds
from tests.unit.test_go_session_audio_purge import Killed, _handle, _owed
from tests.unit.test_go_session_audio_recorded import (
    LONG,
    SHORT,
    _dies_before_the_record,
    _is_other_debt,
    _run,
    _run_each,
    _short_then_long,
)
from tests.unit.test_go_session_audio_redirects import SURVIVOR, _merge
from utils.batch_pipeline import go_session, go_session_audio, piece_audio
from utils.batch_pipeline.go_transport import AudioListUnavailable, GoAdmissionUnavailable

APART = (0, 6, [(1, 5)]), (10, 16, [(11, 15)])


def _run_alone(world, job, age=jobs.PASSES[0]):
    others = {path: world.client.rows.pop(path) for path in list(world.client.rows) if _is_other_debt(path, job)}
    try:
        return _run(world, age)
    finally:
        world.client.rows.update(others)


def _once(monkeypatch, module, name, before):
    """The next call of ``name`` waits for ``before``."""
    real = getattr(module, name)

    def late(*args, **options):
        monkeypatch.setattr(module, name, real)
        before()
        return real(*args, **options)

    monkeypatch.setattr(module, name, late)


def test_an_erasure_that_was_begun_and_broke_off_holds_the_next_save_back_only_until_the_job_has_run(
    world, monkeypatch
):
    _pieces(world, *APART)
    both, world.chunks = world.chunks, world.chunks[:1]

    def settle():
        if world.bucket.names:
            raise AudioListUnavailable('no list')

    def dies():
        raise Killed

    world.on_settle = settle
    _once(monkeypatch, go_session_audio.audio_purge, 'delete_generation', dies)
    with pytest.raises(Killed):
        save()
    world.on_settle, world.chunks = None, both
    ((first, row),) = _owed(world).items()
    assert row['save']['erased'] and _seconds(world) == set(range(6))
    with pytest.raises(GoAdmissionUnavailable):
        save()
    _run_alone(world, first)
    assert not _seconds(world) & set(range(6))
    assert save()['saved'] == 1 and set(world.states.values()) == {'saved'}
    assert _seconds(world) == {*range(6), *range(10, 16)}


def test_but_the_job_does_not_end_it_when_the_sound_was_recorded(world, monkeypatch):
    first = _short_then_long(world, monkeypatch)
    (file,) = (name.rpartition('/')[2] for name in world.bucket.names)
    assert jobs.claim(first, [file]) == {file}
    world.states[KEYS[0]] = 'saved'
    assert _run(world) == 'kept' and _seconds(world) == set(range(6))


@pytest.mark.parametrize('gone', [False, True])
def test_a_save_that_can_tell_nobody_what_it_needs_looks_whether_it_is_there(world, monkeypatch, gone):
    """The last run of the first save's debt comes between the next one's find and its note. Only sometimes it erases."""
    first = _short_then_long(world, monkeypatch)
    world.states[KEYS[0]] = 'sync_off' if gone else 'saved'
    lean = go_session_audio.Save.lean

    def late(this, states):
        if states and first in _owed(world):
            assert _run_alone(world, first, jobs.PASSES[1]) == 'kept'
        return lean(this, states)

    monkeypatch.setattr(go_session_audio.Save, 'lean', late)
    if gone:
        with pytest.raises(GoAdmissionUnavailable):
            save()
        assert world.states == {KEYS[0]: 'sync_off'}
    save()
    assert first not in _owed(world) and world.states[KEYS[1]] == 'saved' and _seconds(world) == set(range(12))


def test_a_run_whose_debt_was_ended_meanwhile_erases_nothing(world, monkeypatch):
    """The same task comes twice, and between the first one's question and its claim another save records the sound."""
    first = _short_then_long(world, monkeypatch)
    world.states[KEYS[0]] = 'sync_off'

    def meanwhile():
        assert save()['saved'] == 1
        task = {'job_id': first, 'generation': _owed(world)[first]['generation'], 'kind': 'session_audio'}
        assert json.loads(_handle(task).body)['outcome'] == 'kept' and first not in _owed(world)

    _once(monkeypatch, jobs, 'claim', meanwhile)
    _run(world, jobs.PASSES[1])
    assert world.states[KEYS[1]] == 'saved' and _seconds(world) == set(range(12))


def _noted_before(world, monkeypatch):
    """The first try to save the longer piece wrote its need of the stored one's sound down and died."""
    first = _short_then_long(world, monkeypatch)
    (file,) = (name.rpartition('/')[2] for name in world.bucket.names)
    jobs.note(first, leans=[_need(file)])
    return first, file


def _need(file, piece=KEYS[1]):
    return {'file': file, 'session': SESSION, 'origin': CID, 'piece': piece, 'own': False}


def test_an_earlier_note_does_not_let_a_save_record_what_is_being_erased(world, monkeypatch):
    """A run finds the person on the list and begins the erasure. Just before the next one ends it they are off it."""
    _noted_before(world, monkeypatch)
    world.listed.add(CID)
    assert _run(world) == 'unrecorded' and _seconds(world) == set(range(6))

    def meanwhile():
        world.listed.clear()
        with pytest.raises(GoAdmissionUnavailable):
            save()

    _once(monkeypatch, go_session_audio.audio_purge, 'delete_generation', meanwhile)
    _run(world)
    assert KEYS[1] not in world.states and not _seconds(world) & set(range(6))


@pytest.mark.parametrize('deleted', [(20, 26), (10, 16)])
def test_a_save_that_sees_a_deletion_keeps_what_another_one_has_recorded(world, deleted):
    """The other save ran from beginning to end after this one's last upload. Then the owner deletes a card."""
    _pieces(world, *APART)

    def after(*_args):
        if len(world.bucket.names) == 2:
            world.bucket.after = None
            assert save() == {'present': 2, 'saved': 1}
            _delete(world, deleted)

    world.bucket.after = after
    save()
    save()
    assert _seconds(world) == {*range(6), *range(10, 16)} - set(range(*deleted))
    assert world.states[KEYS[0]] == 'saved'


@pytest.mark.parametrize('what', ['sync off', 'card'])
def test_so_does_the_sound_that_a_phone_sends_twice_at_once(phone, what):  # noqa: F811
    world, window = phone.world, phone.window

    def after(*_args):
        if len(world.bucket.names) == 2:
            world.bucket.after = None
            phone.send()
            if what == 'card':
                world.row['deleted_spans'] = _deleted(3, 5)
            else:
                world.user['private_cloud_sync_enabled'] = False

    world.bucket.after = after
    with contextlib.suppress(KeyError):  # The page's fake cannot take one stretch off it twice.
        phone.send(window=window)
    assert set(world.states.values()) == {'saved'} and len(world.bucket.names) == 2


@pytest.mark.parametrize('how', ['listed', 'no list'])
def test_a_saves_own_note_does_not_keep_what_it_may_not_record(world, how):
    """Two of its pieces share an object."""
    _pieces(world, SHORT, LONG)

    def settle():
        if len(world.bucket.names) == 2:
            if how == 'listed':
                world.listed.add(CID)
            else:
                raise AudioListUnavailable('no list')

    world.on_settle = settle
    if how == 'listed':
        assert save()['left_out'] == 1
    else:
        with pytest.raises(AudioListUnavailable):
            save()
    assert world.states == {} and not _seconds(world)


@pytest.mark.parametrize('edge', [6, 14])
def test_a_line_of_another_piece_that_reaches_into_the_deleted_card_keeps_its_own_side(world, edge):
    """Only one object holds it, and no staged copy is left."""
    _pieces(world, (0, 24, [(1, 5)]), (12, 18, [(13, 17)]))
    both, world.chunks = world.chunks, world.chunks[:1]
    _dies(world)
    world.chunks = both
    _delete(world, (0, edge))
    world.staged.clear()
    save()
    assert set(range(max(edge, 13), 17)) <= _seconds(world)


def test_but_a_line_that_was_deleted_too_keeps_nothing(world):
    _pieces(world, (0, 24, [(1, 5)]), (6, 12, [(7, 11)]))
    both, world.chunks = world.chunks, world.chunks[:1]
    _dies(world)
    world.chunks = both
    _delete(world, (0, 12))
    world.staged.clear()
    save()
    assert set(world.states.values()) == {'no_retained_text'} and not _seconds(world)


def test_the_rest_of_a_cut_piece_goes_with_its_last_words(world):
    """Between the two deletions the staged copy expires."""
    _pieces(world, (0, 24, [(1, 5), (7, 11)]))
    save()
    _delete(world, (0, 6))
    save()
    assert _seconds(world) == set(range(6, 24))
    world.staged.clear()
    _delete(world, (0, 6), (6, 12))
    save()
    assert not _seconds(world)


def test_but_another_devices_sound_at_the_same_time_stays(world):
    _pieces(world, (0, 9, [(1, 5)]), (6, 18, [(13, 17)]))
    _delete(world, (10, 12))
    save()
    assert _seconds(world) == {*range(10), *range(12, 18)}
    del world.staged[world.name(KEYS[0])]
    _delete(world, (0, 6), (10, 12))
    save()
    assert _seconds(world) == {*range(6, 10), *range(12, 18)}


def test_of_a_piece_in_two_parts_only_the_one_with_anothers_words_stays(world):
    _pieces(world, (0, 24, [(1, 5)]), (16, 22, [(17, 21)]))
    _delete(world, (8, 10))
    save()
    assert _seconds(world) == {*range(8), *range(10, 24)}
    del world.staged[world.name(KEYS[0])]
    _delete(world, (0, 6), (8, 10))
    save()
    assert _seconds(world) == set(range(10, 24))


def test_after_a_merge_the_job_asks_about_the_conversation_the_sound_is_in(world, monkeypatch):
    _merge(world)
    pieces = world.client.rows[('users', UID, 'conversations', SURVIVOR)]
    monkeypatch.setattr(type(world), 'row', property(lambda _self: pieces))
    first = _short_then_long(world, monkeypatch)
    assert save()['saved'] == 1 and world.states[KEYS[1]] == 'saved'
    (lean,) = _owed(world)[first]['save']['leans']
    assert (lean['origin'], lean['piece']) == (CID, KEYS[1])
    asked = len(world.checked)
    world.listed.add(SURVIVOR)
    assert _run_alone(world, first) == 'kept' and _seconds(world) == set(range(12))
    assert set(world.checked[asked:]) == {SURVIVOR}


def test_what_was_found_is_noted_too_when_the_owners_settings_end_the_save(world, monkeypatch):
    """The longer piece was stored whole by a save that died. The next one writes nothing before sync is switched off."""
    _chunks(world, SHORT, LONG, (60, 66, [(61, 65)]))
    all_pieces, world.chunks = world.chunks, world.chunks[:2]
    _dies_before_the_record(world, monkeypatch)
    ((first, _),) = _owed(world).items()
    world.chunks = all_pieces
    short, long, _ = (chunk['key'] for chunk in all_pieces)
    del world.staged[world.name(short)]

    def fetched():
        if world.fetches[-1] == world.name(all_pieces[2]['key']):
            world.user['private_cloud_sync_enabled'] = False

    world.on_fetch = fetched
    save()
    assert world.states[long] == 'saved' and _seconds(world) == set(range(12))
    world.listed.add(CID)
    _run_alone(world, first)
    assert _seconds(world) == set(range(12))


@pytest.mark.parametrize('ends', ['card', 'listed', 'no list'])
@pytest.mark.parametrize('short', ['its staged copy is gone', 'it was listed later', 'its words moved'])
def test_another_saves_need_of_the_same_sound_for_the_same_piece_is_not_this_saves_own(world, ends, short):
    """This save stores the shorter piece and what the longer one adds. Before it ends, another one finds both for the
    longer piece alone and records it."""
    _pieces(world, SHORT, LONG)
    both, lines = list(world.chunks), list(world.row['transcript_segments'])

    def after(*_args):
        if len(world.bucket.names) != 2:
            return
        world.bucket.after = None
        if short == 'its staged copy is gone':
            del world.staged[world.name(KEYS[0])]
        elif short == 'it was listed later':
            world.chunks = both[1:]
        else:
            world.row['transcript_segments'] = [line for line in lines if KEYS[0] not in str(line['speaker_id_scope'])]
        save()
        world.chunks = both
        assert world.states[KEYS[1]] == 'saved'
        if ends == 'card':
            _delete(world, (20, 26))
        elif ends == 'listed':
            world.listed.add(CID)
        else:
            world.on_settle = lambda: (_ for _ in ()).throw(AudioListUnavailable('no list'))

    world.bucket.after = after
    with contextlib.suppress(AudioListUnavailable):
        save()
    assert _seconds(world) == set(range(12))


def test_a_save_that_is_about_to_record_keeps_the_sound_that_was_noted_before(world, monkeypatch):
    """It has nothing to add to that note. While its record is on the way, a run of the job begins and ends."""
    first, _ = _noted_before(world, monkeypatch)
    settle = go_session.settle_audio

    def slowly(uid, session, states, **options):
        if states:
            monkeypatch.setattr(go_session, 'settle_audio', settle)
            world.listed.add(CID)
            assert _run_alone(world, first) == 'unrecorded'
            world.listed.clear()
        return settle(uid, session, states, **options)

    monkeypatch.setattr(go_session, 'settle_audio', slowly)
    save()
    assert world.states[KEYS[1]] == 'saved' and _seconds(world) == set(range(12))
    _run_each(world)
    assert _seconds(world) == set(range(12))


def test_a_save_that_records_between_the_jobs_question_and_its_claim_keeps_its_sound(world, monkeypatch):
    """An earlier try had written its need down, so the next one adds nothing to it."""
    first, file = _noted_before(world, monkeypatch)
    world.listed.add(CID)

    def meanwhile():
        world.listed.clear()
        assert save()['saved'] == 1

    _once(monkeypatch, jobs, 'claim', meanwhile)
    assert _run(world) == 'unrecorded'
    row = _owed(world)[first]
    assert row['due_at'] - jobs._now() <= jobs.PASSES[0]  # Until then no save may record anything with it.
    assert world.states[KEYS[1]] == 'saved' and _seconds(world) == set(range(12))
    with pytest.raises(jobs.UploadBeingErased):
        jobs.note(first, leans=[_need(file, KEYS[0])])
    assert _run(world) == 'kept' and _seconds(world) == set(range(12))
    assert jobs.note(first, leans=[_need(file, KEYS[0])]) and jobs.claim(first, [file]) == set()


def test_the_job_asks_again_within_the_hour_while_nobody_can_tell(world, monkeypatch):
    first = _short_then_long(world, monkeypatch)
    world.on_settle = lambda: (_ for _ in ()).throw(AudioListUnavailable('no list'))
    assert _run(world) == 'unrecorded'
    assert _owed(world)[first]['due_at'] - jobs._now() <= jobs.PASSES[0]
    world.on_settle = None
    assert _run(world) == 'unrecorded'
    assert _owed(world)[first]['due_at'] - jobs._now() > jobs.PASSES[0]


def test_nor_does_it_erase_while_nobody_can_tell_right_after_its_claim(world, monkeypatch):
    """The answer before the claim is not enough: a save can have recorded the piece in between."""
    first = _short_then_long(world, monkeypatch)
    world.listed.add(CID)
    real, stored = go_session.recorded_pieces, set(world.bucket.names)

    def then_not(*args):
        monkeypatch.setattr(go_session, 'recorded_pieces', lambda *_: None)
        return real(*args)

    monkeypatch.setattr(go_session, 'recorded_pieces', then_not)
    assert _run(world) == 'unrecorded' and set(world.bucket.names) == stored
    assert _owed(world)[first]['due_at'] - jobs._now() <= jobs.PASSES[0]


def test_an_erasure_that_broke_off_takes_no_other_waiting_sound_with_it(world, monkeypatch):
    """Two pieces of one save wait, and the erasure was begun for one of them alone."""
    _pieces(world, *APART)
    _dies_before_the_record(world, monkeypatch)
    ((first, _),) = _owed(world).items()
    begun, other = sorted(name.rpartition('/')[2] for name in world.bucket.names)
    assert jobs.claim(first, [begun]) == {begun}
    _run(world)
    assert _seconds(world) == set(range(10, 16)) and [name.rpartition('/')[2] for name in world.bucket.names] == [other]


@pytest.mark.parametrize('dies', [True, False])
@pytest.mark.parametrize('end', [12, 18])
def test_what_takes_the_place_of_recorded_sound_is_noted_before_that_goes(world, monkeypatch, end, dies):
    """One save stores a second piece, the same sound from second 6 on. Before that is recorded the owner deletes what
    comes before it, and another save cuts the first piece: it finds the rest stored already, or most of it."""
    _pieces(world, (0, end, [(at + 1, at + 5) for at in range(0, end, 6)]), (6, 12, [(7, 11)]))
    both, world.chunks = world.chunks, world.chunks[:1]
    save()
    world.chunks = both
    real = go_session_audio.Save._record

    def record(this):
        raise Killed

    def after(*_args):
        world.bucket.after = None
        _delete(world, (0, 6))
        with monkeypatch.context() as process, contextlib.suppress(Killed):
            process.setattr(go_session_audio.Save, '_record', record if dies else real)
            save()

    world.bucket.after = after
    with contextlib.suppress(GoAdmissionUnavailable):
        save()
    world.staged.clear()
    assert _seconds(world) == set(range(6, end))


@pytest.mark.parametrize('end', [12, 18])
def test_a_save_that_dies_at_that_note_has_erased_nothing(world, monkeypatch, end):
    """``end``: whether the rest of the first piece has to be stored again, or all of it is there already."""
    _pieces(world, (0, end, [(at + 1, at + 5) for at in range(0, end, 6)]), (6, 12, [(7, 11)]))
    both, world.chunks = world.chunks, world.chunks[:1]
    save()
    world.chunks = both
    lean = go_session_audio.Save.lean

    def dies(this, states):
        if states:
            raise Killed
        return lean(this, states)

    def after(*_args):
        world.bucket.after = None
        _delete(world, (0, 6))
        with monkeypatch.context() as process, contextlib.suppress(Killed):
            process.setattr(go_session_audio.Save, 'lean', dies)
            save()

    world.bucket.after = after
    with contextlib.suppress(GoAdmissionUnavailable):
        save()
    world.staged.clear()
    assert set(range(6, end)) <= _seconds(world)


def test_what_is_only_found_when_the_rest_is_stored_is_noted_before_the_old_object_goes(world, monkeypatch):
    """Another save stores it right after this one has listed what is there, and dies. So does this one."""
    _pieces(world, (0, 12, [(1, 5), (7, 11)]), (6, 12, [(7, 11)]))
    both, world.chunks = world.chunks, world.chunks[:1]
    save()
    _delete(world, (0, 6))
    near = piece_audio.saved_near

    def dies():
        with monkeypatch.context() as process, pytest.raises(Killed):
            process.setattr(go_session_audio.Save, '_record', Mock(side_effect=Killed))
            save()

    def listed(*args):
        monkeypatch.setattr(piece_audio, 'saved_near', near)
        found = near(*args)
        world.chunks = both[1:]
        dies()
        world.chunks = both[:1]
        return found

    monkeypatch.setattr(piece_audio, 'saved_near', listed)
    dies()
    assert _seconds(world) == set(range(6, 12)) and world.states == {KEYS[0]: 'saved'}
    world.chunks = both
    world.listed.add(CID)
    for _ in range(2):
        _run_each(world)
    assert _seconds(world) == set(range(6, 12))


@pytest.mark.parametrize('left', [False, True])
def test_without_a_staged_copy_the_mark_of_a_piece_without_words_keeps_nothing(world, monkeypatch, left):
    """The shorter piece was stored by a save that died, and settled while cloud sync was off. The longer one was recorded
    with its sound, and loses all its words. ``left``: the shorter one still has some, so its sound is its own affair.
    """
    _chunks(world, (0, 12, [(1, 3), (9, 11)]), (0, 18, [(1, 3), (13, 17)]), (30, 36, [(31, 35)]))
    _delete(world, (5, 6))
    both, world.chunks = world.chunks, world.chunks[:1]
    _dies_before_the_record(world, monkeypatch)
    world.user['private_cloud_sync_enabled'] = False
    save()
    world.user['private_cloud_sync_enabled'] = True
    world.chunks = both
    save()
    assert [world.states[chunk['key']] for chunk in both] == ['sync_off', 'saved', 'saved']
    assert _seconds(world) == {*range(5), *range(6, 18), *range(30, 36)}
    world.staged.clear()
    _delete(world, *([(1, 3), (5, 6), (13, 17)] if left else [(1, 17)]))
    save()
    assert _seconds(world) == {*(range(12) if left else ()), *range(30, 36)} - {5}


@pytest.mark.parametrize('longer', [False, True])
def test_the_sound_of_a_piece_whose_staged_copy_was_missing_goes_with_its_words(world, monkeypatch, longer):
    """A save stored it and died, and the next one had no copy. ``longer``: another piece was recorded with its sound."""
    if longer:
        _short_then_long(world, monkeypatch)
    else:
        _pieces(world, (0, 12, [(1, 5), (7, 11)]))
        _dies_before_the_record(world, monkeypatch)
        world.staged.clear()
    save()
    assert world.states[KEYS[0]] == 'staged_missing' and _seconds(world) == set(range(12))
    world.staged.clear()
    _delete(world, (1, 12))
    save()
    assert not _seconds(world) and world.states[KEYS[0]] == 'no_retained_text'


def test_but_it_stays_while_words_of_it_are_left_and_is_counted_once(world, monkeypatch):
    _pieces(world, (0, 12, [(1, 5), (7, 11)]))
    _dies_before_the_record(world, monkeypatch)
    world.staged.clear()
    assert save()['staged_missing'] == 1
    _delete(world, (0, 6))
    assert save() == {'saved': 1}
    assert world.states == {KEYS[0]: 'staged_missing'} and _seconds(world) == set(range(12))


def test_a_hidden_line_of_another_piece_keeps_nothing_wherever_it_lies(world, monkeypatch):
    """The owner cannot see it any more, and it lies outside the time of the deleted card."""
    _pieces(world, (0, 24, [(1, 5)]), (12, 18, [(13, 17)]))
    both, world.chunks = world.chunks, world.chunks[:1]
    _dies_before_the_record(world, monkeypatch)
    world.chunks = both
    _delete(world, (0, 6))
    left_of = go_session_audio.Save.left_of
    shown = lambda this, row, lines: [line for line in left_of(this, row, lines) if line['start'] != 13]
    monkeypatch.setattr(go_session_audio.Save, 'left_of', shown)
    world.staged.clear()
    save()
    assert not _seconds(world) & set(range(13, 17))


def test_found_sound_of_a_piece_that_still_lacks_a_part_is_noted_as_its_written_sound_is(world, monkeypatch):
    """A save that died had stored the first part of it. The next one adds the second, and the third has no free name."""
    _pieces(world, (0, 18, [(1, 5), (7, 11), (13, 17)]))
    _delete(world, (5, 7), (11, 13))
    real, results = go_session_audio.Save.store, [True, False, False, True, False]
    monkeypatch.setattr(go_session_audio.Save, 'store', lambda *args: real(*args) if results.pop(0) else 'conflict')
    _dies_before_the_record(world, monkeypatch)
    assert save()['conflict'] == 1 and results == []
    stored = _seconds(world)
    assert stored == {*range(5), *range(7, 11)} and world.states == {KEYS[0]: 'conflict'}
    world.listed.add(CID)
    _run_each(world)
    assert _seconds(world) == stored
