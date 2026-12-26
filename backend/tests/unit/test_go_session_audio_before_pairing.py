"""No playable audio is kept of a Go Batch recording that is hidden as from before pairing."""

from google.api_core.exceptions import ServiceUnavailable
import pytest

from database import legal_holds
from tests.unit.test_go_session_audio import KEYS, START, _segment, save, world  # noqa: F401
from utils.batch_pipeline import go_session_audio
from utils.other import storage

FLAG = {'pre_pairing_quarantined': True}
REASON = {'home_hidden_reason': 'pre_account_untrusted_capture'}
HIDDEN = {**FLAG, **REASON, 'home_hidden': True, 'home_list_visible': False, 'terminal_no_derived_effects': True}


@pytest.mark.parametrize('mark', [HIDDEN, FLAG, REASON, {**HIDDEN, 'recording': True}, {**HIDDEN, 'v3_derived': True}])
@pytest.mark.parametrize('cloud_sync', [True, False, None])
def test_a_recording_with_the_mark_is_not_saved(world, mark, cloud_sync):  # noqa: F811
    world.row.update(mark, private_cloud_sync_enabled=cloud_sync)
    before = dict(world.row)
    alerted = go_session_audio.PIECES.labels('row_sync_off')._value.get()
    for options in ({'dry_run': True}, {}):
        assert save(**options) == {'row_sync_off_before_pairing': 1, 'row_sync_off': 1}
        assert (world.stored, world.fetches, world.projected, world.row) == ({}, [], [], before)
    assert world.states == dict.fromkeys(KEYS, 'row_sync_off') and world.finished == 1
    assert go_session_audio.PIECES.labels('row_sync_off')._value.get() == alerted


@pytest.mark.parametrize(
    'other', [{}, {'pre_pairing_quarantined': False}, {'home_hidden': True, 'home_hidden_reason': 'x'}]
)
def test_a_recording_without_the_mark_is_saved(world, other):  # noqa: F811
    world.row.update(other)
    assert save() == {'stored': 2, 'saved': 1}
    assert len(world.stored) == 2 and world.states == dict.fromkeys(KEYS, 'saved')


def test_a_recording_that_is_shown_again_is_saved_with_its_next_save(world):  # noqa: F811
    world.row.update(HIDDEN)
    save()
    world.row.update(pre_pairing_quarantined=False, home_hidden=False, home_hidden_reason=None)
    assert save() == {'stored': 2, 'saved': 1}


def test_storage_that_is_off_wins(world):  # noqa: F811
    world.row.update(HIDDEN)
    world.user.update(private_cloud_sync_enabled=False)
    assert save() == {'sync_off': 1} and world.states == dict.fromkeys(KEYS, 'sync_off')


def test_an_undated_recording_waits_until_its_text_is_placed(world):  # noqa: F811
    world.row.update(capture_time_trust='untrusted', v3_pending=True)
    assert save() == {'unplaced': 1}
    assert (world.stored, world.fetches, world.states, world.finished) == ({}, [], {}, 0)  # Still owed.
    world.row.update(v3_pending=False)
    assert save() == {'stored': 2, 'saved': 1}


@pytest.mark.parametrize('row', [{'v3_pending': True}, {'capture_time_trust': 'untrusted'}])
def test_nothing_else_waits(world, row):  # noqa: F811
    world.row.update(row)
    assert save() == {'stored': 2, 'saved': 1}


@pytest.mark.parametrize('uploads', [1, 2])
def test_a_recording_that_is_hidden_during_its_save_keeps_no_copy(world, uploads):  # noqa: F811
    done = []

    def hide(_cid, start):
        done.append(start)
        if len(done) == uploads:
            world.row.update(HIDDEN)

    world.bucket.after = hide
    assert save() == {'stored': 0, 'row_sync_off_before_pairing': 1, 'row_sync_off': 1}
    assert not world.stored and world.states == dict.fromkeys(KEYS, 'row_sync_off') and world.finished == 1
    # The staged copies are still there, so it is saved again once it is shown again.
    world.bucket.after = None
    world.row.update(pre_pairing_quarantined=False, home_hidden_reason=None)
    assert save() == {'stored': 2, 'saved': 1}


def test_a_check_that_fails_erases_nothing(world, monkeypatch):  # noqa: F811
    read, asked = go_session_audio._read_row, []

    def fail_after_the_first(*args):
        asked.append(args)
        if len(asked) > 1:
            raise ServiceUnavailable('no answer')
        return read(*args)

    monkeypatch.setattr(go_session_audio, '_read_row', fail_after_the_first)
    with pytest.raises(ServiceUnavailable):
        save()
    assert len(world.stored) == 2 and world.finished == 0  # Asked for again, and the copies are found then.
    monkeypatch.setattr(go_session_audio, '_read_row', read)
    assert save() == {'present': 2, 'saved': 1}


def test_only_what_the_save_itself_wrote_is_erased(world, monkeypatch):  # noqa: F811
    monkeypatch.setattr(go_session_audio, 'BATCH', 1)
    save()
    first = set(world.bucket.names)
    assert len(first) == 2
    world.states.clear()
    world.bucket.names.discard(max(first))  # The second piece has to be written again.
    world.bucket.after = lambda *_args: world.row.update(HIDDEN)
    save()
    assert world.bucket.names == {min(first)}


def test_a_piece_that_is_recorded_as_saved_keeps_its_copy(world, monkeypatch):  # noqa: F811
    third = '3' * 64
    world.stage(third, 10.0)
    uri = f'gs://staging/{world.name(third)}#7'
    piece = {'key': third, 'capture_start': START + 20, 'capture_end': START + 30, 'audio_uri': uri, 'segments': 1}
    world.chunks.append(piece)
    world.row['transcript_segments'].append(_segment(third, 'c0', 21.0, 22.0))
    monkeypatch.setattr(go_session_audio, 'BATCH', 1)
    world.bucket.after = lambda _cid, start: world.row.update(HIDDEN) if start >= START + 20 else None
    save()
    assert world.states == {KEYS[0]: 'saved', KEYS[1]: 'row_sync_off', third: 'row_sync_off'}
    assert len(world.stored) == 1  # workerd never changes a saved piece, so its copy must stay.


def test_a_legal_hold_keeps_what_was_written(world, monkeypatch):  # noqa: F811
    def held(_uid):
        raise legal_holds.LegalHoldActive('held')

    monkeypatch.setattr(storage, 'audio_purge_gate', held)
    world.bucket.after = lambda *_args: world.row.update(HIDDEN)
    with pytest.raises(legal_holds.LegalHoldActive):
        save()
    assert world.stored
