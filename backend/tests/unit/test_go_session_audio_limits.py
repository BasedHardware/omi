"""How long one Go Batch playable-audio save may run, and what it does when the owner's settings change meanwhile."""

from types import SimpleNamespace

import pytest

from tests.unit.test_go_session_audio import CID, KEYS, START, UID, _add_piece, save, world  # noqa: F401
from utils.batch_pipeline import go_session_audio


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
            world.bucket.names.add(f'chunks/{UID}/{CID}/{START + 10 * index:.3f}.opus')
    else:
        world.row['transcript_segments'] = world.row['transcript_segments'][-3:]
    _save_until_settled(world, slow)
    # The first five outlast the limit in every save, yet each save settles one more piece for good.
    assert list(world.states.values()) == [leading] * 5 + ['saved'] * 3 and len(slow.saves) == 3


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
    assert save() == {'stored': 1, 'target_changed': 1}
    assert world.states == {} and world.finished == 0


def test_the_owner_is_read_once_per_stored_piece(world, monkeypatch):
    reads = []
    policy = go_session_audio._policy
    monkeypatch.setattr(go_session_audio, '_policy', lambda *args: reads.append(1) or policy(*args))
    save()
    assert len(reads) == 1 + len(KEYS)  # Once before the save and once for each piece, for both settings.
