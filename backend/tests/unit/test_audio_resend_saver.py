"""What the save step decides on its own while it stores a phone's sound: its deadline, its last look and its lists."""

import hashlib

import pytest

from database.legal_holds import DestructiveOperationInProgress
from tests.unit.test_audio_resend import SECOND, _deleted, _sound, phone  # noqa: F401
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
    gate, tries = storage.audio_purge_gate, []

    def purge(uid):
        tries.append(uid)
        if len(tries) <= busy:
            raise DestructiveOperationInProgress('peer')
        return gate(uid)

    monkeypatch.setattr(storage, 'audio_purge_gate', purge)
    monkeypatch.setattr(resent_audio, 'GATE_WAITS', (0, 0, 0))
    phone.world.bucket.after = lambda *_args: phone.world.row.update(deleted_spans=_deleted(0, 26))
    assert phone.send() == 'later' and phone.asked == 1
    # If that deletion never ends, the part stays until the recording is deleted.
    assert len(phone.world.stored) == left
    assert phone.world.projected == []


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
