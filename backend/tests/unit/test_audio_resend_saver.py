"""What the save step decides on its own while it stores a phone's sound: its deadline, its last look and its lists."""

import hashlib

import pytest

from database.legal_holds import DestructiveOperationInProgress, LegalHoldActive
from tests.unit.test_audio_resend import ALONE, SECOND, _broken_off, _deleted, _sound, phone  # noqa: F401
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


def test_sound_of_a_person_left_out_is_kept_on_the_phone(phone):
    """workerd takes no more audio of the session. The phone keeps its files, because the person can leave the list."""
    phone.world.listed = {CID}
    assert phone.send() == 'later' and phone.asked == 1
    assert phone.world.stored == {} and phone.world.projected == []
    phone.world.listed = set()
    assert phone.send() == 'stored' and len(phone.world.stored) == 2


@pytest.mark.parametrize('held', [False, True])
def test_a_person_put_on_the_list_during_the_upload(phone, held):
    """What the save wrote is taken back. Under a legal hold nothing is erased, and the phone tries again."""
    asked = iter([None, lambda: phone.world.listed.add(CID)])  # Before the first upload, and before the listing.

    def settle():
        if put := next(asked, None):
            put()
            if held:
                rule = {'schema_version': 'legal_hold.v1', 'issuer': 'admin', 'active': True}
                phone.world.client.rows[('legal_holds', UID)] = rule

    phone.world.on_settle = settle
    if held:
        with pytest.raises(LegalHoldActive):
            phone.send()
    assert phone.send() == 'later' and phone.asked == 1
    assert len(phone.world.stored) == (2 if held else 0) and phone.world.projected == []


@pytest.mark.parametrize('busy, left', [(3, 0), (99, 1)])
def test_sound_is_taken_back_once_another_deletion_is_done(phone, monkeypatch, busy, left):
    gate, tries = storage.audio_purge_gate, []

    def purge(uid):
        tries.append(uid)
        if len(tries) <= busy:
            raise DestructiveOperationInProgress('peer')
        return gate(uid)

    monkeypatch.setattr(storage, 'audio_purge_gate', purge)
    monkeypatch.setattr(go_session_audio, 'GATE_WAITS', (0, 0, 0))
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


def test_an_erased_object_no_longer_counts_as_other_sound(phone, monkeypatch):
    """The list of stored sound was read for the first piece. The second one erases an object from it."""
    _broken_off(phone, monkeypatch)
    bucket = phone.world.bucket
    first, second = sorted(bucket.names)
    bucket.names -= {first, second}
    old = f'{BASE}{START + 15.005:.3f}.opus'  # It lies in the deleted card, moved on by some milliseconds.
    fields = {'v2_start': repr(START + 15.005), 'v2_samples': str(2 * SECOND), 'v2_sample_rate': '16000'}
    bucket.metadata[old] = {**fields, 'rendition': 'sync-pcm-reencode', 'pcm_sha256': 'x'}
    bucket.names.add(old)
    bucket.generations[old] = 7
    phone.world.row['deleted_spans'] = _deleted(15, 17)
    phone.world.row['transcript_segments'][1].update(start=18.0, end=19.0)
    assert phone.send() == 'stored' and phone.asked == 0
    assert phone.world.stored == {'1790000000.000': (15.0, 'standard'), '1790000017.000': (9.0, 'standard')}


@pytest.mark.parametrize('why', ['sync off', 'a legal hold'])
def test_what_changes_between_two_new_objects_stops_the_second(phone, monkeypatch, why):
    """The old object is erased only after both, so nothing is lost by the stop, and nothing is listed."""
    _broken_off(phone, monkeypatch)
    before = set(phone.world.bucket.names)
    phone.world.row['deleted_spans'] = _deleted(5, 10)
    phone.world.projected.clear()

    def change(*_args):
        for path, fields in ALONE[why].items():
            phone.world.client.rows.setdefault(path, {}).update(fields)

    phone.world.bucket.after = change
    assert phone.send() == 'later' and phone.world.projected == []
    assert before <= phone.world.bucket.names and len(phone.world.bucket.names - before) == 1
