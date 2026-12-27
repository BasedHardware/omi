"""How long one Go Batch playable-audio save may run, and what it does when the owner's settings change meanwhile."""

from datetime import datetime, timezone
from types import SimpleNamespace

from google.api_core.exceptions import PreconditionFailed, ServiceUnavailable
import pytest

from database import legal_holds
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from tests.unit.test_go_session_audio import CID, KEYS, START, UID, _add_piece, save, world  # noqa: F401
from utils.batch_pipeline import go_session_audio, piece_audio

SYNC_OFF = ('private_cloud_sync_enabled', False)


def _at(seconds):
    return datetime.fromtimestamp(START + seconds, timezone.utc)


@pytest.fixture
def slow(world, monkeypatch):
    """Every piece takes 20 s."""
    clock = SimpleNamespace(now=0.0, saves=[])
    save_piece = go_session_audio._save_piece

    def timed(*args):
        clock.now += 20
        return save_piece(*args)

    monkeypatch.setattr(go_session_audio, 'time', SimpleNamespace(monotonic=lambda: clock.now))
    monkeypatch.setattr(go_session_audio, '_save_piece', timed)
    return clock


def _save_until_settled(world, slow, limit=20):
    """workerd asks again for as long as a finished save leaves a piece without a state."""
    while any(chunk['key'] not in world.states for chunk in world.chunks):
        assert len(slow.saves) < limit, 'the saves repeat without settling anything'
        started, finished = slow.now, world.finished
        save()
        assert world.finished == finished + 1
        slow.saves.append(slow.now - started)


def test_a_long_save_ends_early_and_the_next_ones_take_the_rest(world, slow):
    for index in range(3, 9):
        _add_piece(world, index)
    assert save() == {'stored': 3, 'saved': 1}
    # What it saved is recorded and listed, its erasure is no longer owed, and workerd sees the rest unsettled.
    assert list(world.states.values()) == ['saved'] * 3 and world.finished == 1
    assert world.projected == [(UID, CID)]
    assert not [path for path in world.client.rows if path[0] == 'session_audio_purge_jobs']
    _save_until_settled(world, slow)
    assert len(world.stored) == 8 and slow.saves == [60, 40]


@pytest.mark.parametrize('leading', ['conflict', 'no_retained_text'])
def test_pieces_that_stay_owed_never_keep_a_save_from_the_ones_behind_them(world, slow, leading):
    for index in range(3, 9):
        _add_piece(world, index)
    if leading == 'conflict':
        for index in range(5):
            for beside in range(piece_audio.BESIDE + 1):
                world.bucket.names.add(f'chunks/{UID}/{CID}/{START + 10 * index + beside / 1000:.3f}.opus')
    else:
        world.row['transcript_segments'] = world.row['transcript_segments'][-3:]
    _save_until_settled(world, slow)
    # The first five outlast the limit in every save, yet each save settles one more piece for good.
    assert [state for _, state in sorted(world.states.items())] == [leading] * 5 + ['saved'] * 3
    assert len(slow.saves) == 3


def test_a_dry_run_checks_every_piece_however_long_it_takes(world, slow):
    for index in range(3, 9):
        _add_piece(world, index)
    assert save(dry_run=True) == {'stored': 8, 'saved': 1}


def test_a_target_lost_before_an_early_end_is_not_acknowledged(world, slow):
    for index in range(3, 9):
        _add_piece(world, index)
    tombstone = {('users', UID, 'deleted_conversations', CID): {'deleted': True}}
    world.on_fetch = lambda: world.client.rows.update(tombstone)
    assert save() == {'stored': 3, 'target_changed': 1}
    assert world.states == {} and world.finished == 0 and world.projected == []


def _change_before_the_second_piece(world, **settings):
    world.on_fetch = lambda: world.user.update(settings) if len(world.fetches) == 2 else None


def test_an_unsupported_protection_level_set_during_a_save_stops_it(world):
    _change_before_the_second_piece(world, data_protection_level='e2ee')
    assert save() == {'stored': 1, 'unsupported_protection': 1}
    assert world.stored == {'1790000000.000': (10.0, 'standard')}  # The piece saved before the change stays.
    assert world.states == {KEYS[0]: 'saved', KEYS[1]: 'unsupported_protection'} and world.finished == 1


@pytest.mark.parametrize('when', ['before the second piece', 'after the last one'])
@pytest.mark.parametrize(
    'setting, refusal', [(('data_protection_level', 'e2ee'), 'unsupported_protection'), (SYNC_OFF, 'sync_off')]
)
def test_what_a_refused_save_stored_goes_when_the_owner_is_on_the_leave_out_list_by_then(world, setting, refusal, when):
    def change(*_args):
        world.user.update([setting])
        world.listed.add(CID)

    if when == 'before the second piece':
        world.on_fetch = lambda: change() if len(world.fetches) == 2 else None
    else:
        world.bucket.after = lambda _cid, at: change() if at == START + 10 else None
    assert save() == {'stored': 0, 'left_out': 1}
    assert world.stored == {} and world.states == {} and world.finished == 0 and world.projected == []
    world.listed.clear()  # Without the list the owner's setting has the last word.
    assert save() == {refusal: 1} and world.states == dict.fromkeys(KEYS, refusal)


@pytest.mark.parametrize('first', ['held back', 'unreadable'])
def test_the_erasure_stays_owed_while_a_piece_is_not_final(world, first):
    world.staged[world.name(KEYS[0])] = b'no sound'
    if first == 'held back':
        world.stage(KEYS[0], 10.0)
        taken = f'chunks/{UID}/{CID}/{START:.3f}.opus'
        world.row['deleted_spans'] = [{'conversation_id': 'card', 'start': _at(0), 'end': _at(0.5)}]
        world.client.rows[('legal_holds', UID)] = {'schema_version': 'legal_hold.v1', 'issuer': 'admin', 'active': True}
        world.bucket.names.add(taken)
        world.bucket.generations[taken] = 7
        world.bucket.metadata[taken] = {
            **{'rendition': 'sync-pcm-reencode', 'pcm_sha256': 'x', 'v2_start': repr(START)},
            **{'v2_samples': '8000', 'v2_sample_rate': '16000'},
        }
    assert save()['blocked' if first == 'held back' else 'failed'] == 1
    assert world.states == {KEYS[1]: 'saved'} and world.finished == 0
    assert [path for path in world.client.rows if path[0] == 'session_audio_purge_jobs']


def test_a_card_deleted_during_a_long_save_stops_it_before_its_next_part_is_recorded(world, monkeypatch):
    monkeypatch.setattr(go_session_audio, 'BATCH', 1)
    _add_piece(world, 3)

    def delete():
        if len(world.fetches) == 2:
            world.row['deleted_spans'] = [{'conversation_id': 'card', 'start': _at(0), 'end': _at(5)}]

    world.on_fetch = delete
    assert save()['target_changed'] == 1
    assert world.states == {} and world.stored == {} and world.finished == 0


def test_a_stricter_level_set_during_a_save_protects_the_next_piece(world):
    _change_before_the_second_piece(world, data_protection_level='enhanced')
    assert save() == {'stored': 2, 'saved': 1}
    assert world.stored == {'1790000000.000': (10.0, 'standard'), '1790000010.000': (10.0, 'enhanced')}


def test_a_refusal_after_the_target_was_lost_records_nothing(world):
    def change():
        if len(world.fetches) == 2:
            world.user['private_cloud_sync_enabled'] = False
            world.client.rows[('users', UID, 'deleted_conversations', CID)] = {'deleted': True}

    world.on_fetch = change
    assert save() == {'stored': 0, 'target_changed': 1}
    assert world.stored == {} and world.states == {} and world.finished == 0


def test_the_owner_is_read_once_per_stored_piece(world, monkeypatch):
    reads = []
    policy = go_session_audio._policy
    monkeypatch.setattr(go_session_audio, '_policy', lambda *args: reads.append(1) or policy(*args))
    save()
    # Once before the save, once for each piece and once after the last upload, for both settings.
    assert len(reads) == 1 + len(KEYS) + 1
    save()
    assert len(reads) == 1 + len(KEYS) + 2  # A save that writes nothing looks once.


def _turn_off_during(world, offset):
    """The owner turns cloud sync off while the piece at this offset is uploaded."""

    def off(_cid, start):
        if start == START + offset:
            world.user['private_cloud_sync_enabled'] = False

    world.bucket.after = off


@pytest.mark.parametrize('batch', [1, 50])
@pytest.mark.parametrize('piece', [0, 1, 2])
def test_a_piece_uploaded_while_sync_was_turned_off_is_erased(world, monkeypatch, batch, piece):
    monkeypatch.setattr(go_session_audio, 'BATCH', batch)
    _add_piece(world, 3)
    _turn_off_during(world, 10 * piece)
    assert save() == {'stored': piece, 'sync_off': 1}
    assert sorted(world.stored) == [f'{START + 10 * i:.3f}' for i in range(piece)]  # Saved while sync was on.
    assert list(world.states.values()) == ['saved'] * piece + ['sync_off'] * (3 - piece)
    assert world.finished == 1 and world.projected == []


def test_sync_turned_off_never_erases_audio_that_was_already_there(world):
    save()
    before = set(world.bucket.names)
    world.states.clear()
    _add_piece(world, 3)
    _turn_off_during(world, 20)
    assert save() == {'present': 2, 'stored': 0, 'sync_off': 1}
    assert world.bucket.names == before


def test_an_object_that_replaced_the_saved_one_is_kept(world):
    def replaced(_cid, start):
        if start == START + 10:
            world.user['private_cloud_sync_enabled'] = False
            world.bucket.generations[f'chunks/{UID}/{CID}/{start:.3f}.opus'] += 1

    world.bucket.after = replaced
    with pytest.raises(PreconditionFailed):
        save()
    assert len(world.stored) == 2 and world.states == {}


def test_a_save_that_stops_after_sync_was_turned_off_still_erases(world):
    _turn_off_during(world, 0)

    def fails():
        if len(world.fetches) == 2:
            raise ServiceUnavailable('later')

    world.on_fetch = fails
    with pytest.raises(ServiceUnavailable):
        save()
    assert world.stored == {} and world.states == {}  # The repeat is refused before it looks at any object.


def test_an_erasure_that_is_refused_settles_nothing(world):
    legal_holds.place_legal_hold(UID, issuer='admin', firestore_client=world.client)
    _turn_off_during(world, 10)
    with pytest.raises(legal_holds.LegalHoldActive):
        save()
    assert len(world.stored) == 2 and world.states == {} and world.finished == 0


def _refuses_write(monkeypatch, number, refusal):
    """Only this write is refused, so whatever the save still tries after it would be stored."""
    gate, asked = go_session_audio.storage.owner_storage_write_gate, []

    def refuses(*args):
        asked.append(args)
        if len(asked) == number:
            raise refusal
        return gate(*args)

    monkeypatch.setattr(go_session_audio.storage, 'owner_storage_write_gate', refuses)
    return asked


@pytest.mark.parametrize(
    'refusal',
    [legal_holds.LegalHoldAuthorityUnavailable, legal_holds.LegalHoldActive, legal_holds.DestructiveGateTakeover],
)
@pytest.mark.parametrize('number', [1, 2])
def test_a_write_the_account_may_not_get_ends_the_save(world, monkeypatch, refusal, number):
    """It is no fault of the piece: the pieces after it may not be written either."""
    _add_piece(world, 3)
    asked = _refuses_write(monkeypatch, number, refusal('no proof that this account may be written to'))
    with pytest.raises(refusal):
        save()
    assert len(asked) == number and len(world.stored) == number - 1 and world.finished == 0
    assert world.projected == []
    assert save()['saved'] == 1 and len(world.stored) == 3


@pytest.mark.parametrize('number', [1, 2])
def test_an_owner_who_may_not_be_written_to_gets_no_later_piece_either(world, monkeypatch, number):
    _add_piece(world, 3)
    asked = _refuses_write(monkeypatch, number, BatchPrivacyBlocked('recording_privacy_changed'))
    assert save()['blocked'] == 1
    assert len(asked) == number and len(world.stored) == number - 1 and world.finished == 0
    assert world.projected == []


@pytest.mark.parametrize('held', [False, True])
def test_a_person_on_the_leave_out_list_at_the_first_piece_gets_none_of_the_others(world, held):
    """The list named them while the first piece was read. With a legal hold it is the same: nothing is written."""
    _add_piece(world, 3)

    def listed():
        world.listed.add(CID)
        if held:
            legal_holds.place_legal_hold(UID, issuer='admin', firestore_client=world.client)

    world.on_fetch = listed
    assert save()['left_out'] == 1
    assert len(world.fetches) == 1 and world.stored == {} and world.states == {} and world.finished == 0
    assert world.projected == [] and world.bucket.metadata == {}


def test_busy_deletion_gate_refuses_upload_then_retry_finishes(world, monkeypatch):
    monkeypatch.setattr(go_session_audio.storage, 'uses_real_gcs_bucket', lambda _: True)
    monkeypatch.setenv('PROVIDER_MODE', 'test')
    legal_holds.acquire_destructive_operation(
        UID, kind='audio_conversation_deletion', token='peer', firestore_client=world.client
    )

    def refusals():
        return next(iter(go_session_audio.SESSIONS.labels('gate_busy').collect())).samples[0].value

    before = refusals()
    with pytest.raises(legal_holds.DestructiveOperationInProgress) as refused:
        save()
    assert go_session_audio.transient(refused.value)
    assert refusals() == before + 1
    assert not world.stored and not world.states and not world.finished
    legal_holds.finish_destructive_operation(
        UID, kind='audio_conversation_deletion', token='peer', outcome='completed', firestore_client=world.client
    )
    assert save() == {'stored': 2, 'saved': 1}
    assert world.finished == 1


def test_final_unsupported_protection_keeps_obligation_and_skips_publish(world):
    world.bucket.after = lambda _, at: world.user.update(data_protection_level='e2ee') if at == START + 10 else None
    assert save() == {'stored': 2, 'unsupported_protection': 1}
    assert not world.projected and any(k[0] == 'session_audio_purge_jobs' for k in world.client.rows)


def test_cleanup_error_does_not_mask_fetch_error(world, monkeypatch, caplog):
    def fail():
        if len(world.fetches) == 2:
            monkeypatch.setattr(go_session_audio, '_policy', lambda *_: 1 / 0)
            raise ServiceUnavailable('original')

    world.on_fetch = fail
    with pytest.raises(ServiceUnavailable, match='original'):
        save()
    assert 'ZeroDivisionError' in caplog.text
