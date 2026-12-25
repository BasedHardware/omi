"""A manual merge keeps the audio of a recording that an automatic merge has not finished moving.

An automatic merge commits its words first and copies the donor's audio afterwards. Until that copy is recorded, the
donor's own folder is the only one with its audio, and a manual merge of the survivor erases that folder too.
"""

from unittest.mock import MagicMock

import pytest

from tests.unit.test_merge_own_audio import AT, UID, world  # noqa: F401 (fixture)
from utils.conversations import merge_conversations as merge

real_delete = merge._delete_conversation_and_related_data
COPIED = {'sync_bridge_cleaned_revision': 1, 'sync_bridge_audio_target': 'kept'}


def heard(world, cid):  # noqa: F811
    """(seconds after AT, sample byte) of every stored chunk, each of which must be in a playable file."""
    files = world.rows[cid]['audio_files']
    listed = {round(at - AT.timestamp()) for af in files for at in af['chunk_timestamps']}
    chunks = [blob.download_as_bytes() for blob in map(world.bucket.blob, paths(world, cid))]
    stored = [round(float(name.removesuffix('.bin')) - AT.timestamp()) for name in world.stored(cid)]
    assert listed == set(stored)
    return [(at, pcm[0]) for at, pcm in zip(stored, chunks)]


def paths(world, cid):  # noqa: F811
    return [f'chunks/{UID}/{cid}/{name}' for name in world.stored(cid)]


@pytest.fixture
def merged(world, monkeypatch):  # noqa: F811
    """'donor' was folded into 'kept', and 'other' is about to be merged with it. The erase is the real one."""
    rows = world.rows

    def snapshot(uid, cid, *, field_paths=None, **_kw):
        row = rows.get(cid)
        return None if row is None else {k: v for k, v in row.items() if field_paths is None or k in field_paths}

    monkeypatch.setattr(merge, '_delete_conversation_and_related_data', real_delete)
    monkeypatch.setattr(merge, 'fence_record_audio_removal', lambda *_a: False)
    monkeypatch.setattr(merge, 'MemoryService', MagicMock())
    monkeypatch.setattr(merge, 'retraction_can_be_skipped', lambda *_a, **_kw: True)
    monkeypatch.setattr('database.action_items.get_action_items_by_conversation', lambda *_a: [])
    monkeypatch.setattr('database.action_items.delete_action_items_for_conversation', lambda *_a: None)
    for name in ('delete_vector', '_purge_rederive_priors', 'record_survivor_deleted'):
        monkeypatch.setattr(merge, name, lambda *_a: None)
    monkeypatch.setattr(merge.conversation_tombstones, 'record_deletion', lambda *_a: None)
    monkeypatch.setattr(merge.conversations_db, 'get_conversation_raw_snapshot', snapshot)
    monkeypatch.setattr(merge.conversations_db, 'delete_conversation_photos', lambda *_a: None)
    monkeypatch.setattr(merge.conversations_db, 'delete_conversation', lambda uid, cid, **_kw: rows.pop(cid, None))

    world.ordinary('donor', (100, 10, 2))
    rows['donor'].update(deleted=True, sync_merged_into='kept', sync_content_revision=1)
    world.ordinary('kept', (0, 10, 1))
    rows['kept'].update(sync_merged_from=['donor'], private_cloud_sync_enabled=True)
    world.ordinary('other', (200, 10, 3))
    return world


@pytest.mark.parametrize(
    'receipt',
    [
        {},
        {'sync_bridge_cleaned_revision': 1, 'sync_bridge_audio_target': None},
        {**COPIED, 'sync_content_revision': 2},
        {**COPIED, 'sync_bridge_audio_target': 'earlier'},
    ],
    ids=['never copied', 'late audio', 'changed since', 'copied elsewhere'],
)
def test_audio_still_in_the_donors_folder_reaches_the_merged_conversation(merged, receipt):
    merged.rows['donor'].update(receipt)

    merged.merge('m', 'kept', 'other')

    assert merged.failures == [] and set(merged.rows) == {'m'}
    assert not [cid for cid in ('donor', 'kept', 'other') if merged.stored(cid)]
    assert heard(merged, 'm') == [(0, 1), (100, 2), (200, 3)]


def test_a_copy_that_stopped_half_way_is_finished_without_doubling(merged):
    merged.chunk('donor', 120, 10, 4)
    merge.copy_sync_bridge_audio(UID, 'donor', 'kept')
    second = merged.stored('kept')[-1]
    merged.bucket.blob(f'chunks/{UID}/kept/{second}').delete()

    merged.merge('m', 'kept', 'other')

    assert merged.failures == []
    assert heard(merged, 'm') == [(0, 1), (100, 2), (120, 4), (200, 3)]


def test_a_finished_donor_is_not_listed_or_copied_again(merged):
    merge.copy_sync_bridge_audio(UID, 'donor', 'kept')
    merged.rows['donor'].update(COPIED)
    merged.client.copies.clear()

    merged.merge('m', 'kept', 'other')

    assert merged.failures == []
    assert heard(merged, 'm') == [(0, 1), (100, 2), (200, 3)]
    assert not [source for source, _target in merged.client.copies if '/donor/' in source]


def test_a_donor_that_cannot_be_copied_stops_the_merge(merged):
    def fail(name):
        if '/donor/' in name:
            raise ConnectionError('synthetic copy failure')

    merged.client.before_copy = fail

    merged.merge('m', 'kept', 'other')

    assert merged.failures == [merge.MergeFailurePhase.BEFORE_SOURCE_DELETION]
    assert all(merged.stored(cid) for cid in ('donor', 'kept', 'other'))
