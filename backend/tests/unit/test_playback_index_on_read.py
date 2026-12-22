"""A conversation with stored audio gets its player when it is read, with no repair marker (SCA-6569)."""

from copy import deepcopy
from unittest.mock import MagicMock

import pytest

from database import conversation_tombstones, record_projection_rebuild as jobs
from database.batch_pipeline_privacy import privacy_owner_key
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils.batch_pipeline import record_projection_rebuild as repair
from utils.other import storage
from utils.sync import playback, playback_metadata

ROW = ('users', 'u', 'conversations', 'c')
RECORDING = ('users', 'u', 'conversations', 'rec')


class _Part:
    def model_dump(self):
        return {'id': 'part', 'chunk_timestamps': [100.0]}


@pytest.fixture
def world(monkeypatch):
    client = StrictFirestore(
        {
            ('users', 'u'): {'private_cloud_sync_enabled': True},
            ROW: {'audio_files': [], 'status': 'completed'},
        }
    )
    for module in (jobs, repair):
        monkeypatch.setattr(module, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(conversation_tombstones, 'is_deleted', lambda uid, cid: False)
    monkeypatch.setattr(jobs, 'pending_version', lambda uid, cid: None)

    def snapshot(uid, cid, **kwargs):
        return client.rows.get(('users', uid, 'conversations', cid))

    monkeypatch.setattr(repair.conversations_db, 'get_conversation_raw_snapshot', snapshot)
    listed = MagicMock(return_value=[{'timestamp': 100.0}])
    monkeypatch.setattr(storage, 'list_audio_chunks', listed)
    monkeypatch.setattr(repair.audio_archive, 'admitted', lambda *args: False)
    monkeypatch.setattr(
        repair.conversations_db,
        'create_audio_files_from_chunks',
        lambda uid, cid, listed_chunks: [_Part()] if listed_chunks else [],
    )
    wakes = []
    monkeypatch.setattr(repair, '_wake_v3', lambda uid, cid: wakes.append(cid))
    monkeypatch.setattr(playback_metadata, '_coordinator', playback_metadata.DemandCoordinator())
    return client, listed, wakes


def _open(client):
    return playback_metadata.with_index('u', {**client.rows.get(ROW, {}), 'id': 'c'})


def test_open_indexes_stored_audio_without_marker_or_batch_lane(world):
    client, _, wakes = world

    assert [part['id'] for part in _open(client)['audio_files']] == ['part']
    assert [part['id'] for part in client.rows[ROW]['audio_files']] == ['part']
    assert wakes == []


@pytest.mark.parametrize(
    'fence',
    [
        'account_deleted',
        'account_sync_off',
        'tombstone',
        'purging',
        'deleted',
        'discarded',
        'is_locked',
        'private_cloud_sync_enabled',
        'deleted_spans',
        'v3_audio_erased',
        'v3_audio_purge_pending',
    ],
)
def test_deleted_or_disallowed_audio_never_becomes_playable(world, fence):
    client, listed, _ = world
    if fence == 'account_deleted':
        client.rows[('account_deletions', 'u')] = {'wipe_status': 'completed'}
    elif fence == 'account_sync_off':
        client.rows[('users', 'u')]['private_cloud_sync_enabled'] = False
    elif fence == 'tombstone':
        client.rows[('users', 'u', 'deleted_conversations', 'c')] = {}
    elif fence == 'purging':
        client.rows[('batch_pipeline_privacy', privacy_owner_key('u'))] = {'purging': True}
    elif fence == 'private_cloud_sync_enabled':
        client.rows[ROW][fence] = False
    elif fence == 'deleted_spans':
        client.rows[ROW][fence] = [{'start': 1, 'end': 2}]
    else:
        client.rows[ROW][fence] = True
    before = deepcopy(client.rows)

    assert not _open(client)['audio_files']
    listed.assert_not_called()
    assert client.rows == before


def test_erasure_that_lands_during_discovery_is_not_overwritten(world):
    client, listed, _ = world

    def erase_while_listing(*args, **kwargs):
        client.rows[ROW]['deleted_spans'] = [{'start': 1, 'end': 2}]
        return [{'timestamp': 100.0}]

    listed.side_effect = erase_while_listing

    assert not _open(client)['audio_files']
    assert client.rows[ROW]['audio_files'] == []


def test_card_indexes_its_recording_and_wakes_the_planner(world):
    client, _, wakes = world
    client.rows[ROW]['v3_recording_ids'] = ['rec']
    client.rows[RECORDING] = {'audio_files': [], 'recording': True, 'status': 'completed'}

    assert not _open(client)['audio_files']  # the planner, not this read, writes the card's pieces
    assert [part['id'] for part in client.rows[RECORDING]['audio_files']] == ['part']
    assert client.rows[ROW]['audio_files'] == [] and wakes == ['rec']


def test_erased_but_indexed_recording_still_wakes_its_card(world):
    client, _, wakes = world
    client.rows[ROW]['v3_recording_ids'] = ['rec']
    client.rows[RECORDING] = {
        'audio_files': [{'id': 'part', 'chunk_timestamps': [100.0]}],
        'recording': True,
        'deleted_spans': [{'start': 1, 'end': 2}],
    }

    _open(client)

    assert wakes == ['rec']


def test_every_claimed_recording_is_indexed(world):
    client, _, wakes = world
    ids = [f'rec{number}' for number in range(5)]
    client.rows[ROW]['v3_recording_ids'] = ids
    for rid in ids:
        client.rows[('users', 'u', 'conversations', rid)] = {'audio_files': [], 'recording': True}

    _open(client)

    assert wakes == ids


def test_urls_read_of_an_empty_card_indexes_its_recording(world, monkeypatch):
    client, _, wakes = world
    client.rows[ROW].update(v3_recording_ids=['rec'], recording_pieces=[])
    client.rows[RECORDING] = {'audio_files': [], 'recording': True, 'status': 'completed'}

    response = playback.get_audio_signed_urls('u', 'c', [], conversation={**client.rows[ROW], 'id': 'c'})

    assert response == {'audio_files': [], 'poll_after_ms': 5000}
    assert wakes == ['rec']


def test_empty_storage_is_listed_once_across_reopens(world):
    client, listed, _ = world
    listed.return_value = []

    assert not _open(client)['audio_files']
    assert not _open(client)['audio_files']
    assert listed.call_count == 1


def test_kill_switch_restores_the_marker_gate(world, monkeypatch):
    client, listed, _ = world
    monkeypatch.setenv('PLAYBACK_INDEX_READ_DERIVE', 'false')

    assert not _open(client)['audio_files']
    listed.assert_not_called()
