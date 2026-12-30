"""Race a stored piece against each caller's first listing."""

from copy import deepcopy
from unittest.mock import MagicMock

import pytest

from database import conversations as db
from database import record_projection_rebuild as jobs
from models.playback_spans import pack_audio_file
from tests.unit.test_process_conversation_free_tier_branch import pc  # noqa: F401
from tests.unit.test_playback_list_size import START, piece
from utils.conversations import smart_merge
from utils.sync import legacy_segment_core as sync


@pytest.fixture
def row(monkeypatch):
    stored = {}
    client = MagicMock()
    ref = client.collection.return_value.document.return_value.collection.return_value.document.return_value

    def read(**kwargs):
        snapshot = MagicMock(exists=True)
        snapshot.to_dict.return_value = deepcopy(stored)
        return snapshot

    def write(data, *, option):
        assert option is client.write_option.return_value
        stored.update(data)

    ref.get.side_effect = read
    ref.update.side_effect = write
    monkeypatch.setattr(db, 'db', client)
    monkeypatch.setattr(db, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(db, 'invalidate_people_stats_cache', lambda *_: None)
    monkeypatch.setattr(jobs, 'pack_spans_enabled', lambda: False)
    return stored


@pytest.fixture
def listing(monkeypatch):
    listing = MagicMock()
    monkeypatch.setattr(db, 'list_audio_chunks', listing)
    return listing


def pieces(count):
    return [piece(START + i * 10) for i in range(count)]


def files(count):
    return db.create_audio_files_from_chunks('u', 'c', listed_chunks=pieces(count))


@pytest.mark.parametrize('packed', [False, True])
@pytest.mark.parametrize('caller', ['process_conversation', 'smart_merge', 'sync_finalize'])
def test_new_piece_survives(monkeypatch, row, listing, packed, caller, request):
    uid, cid = ('uid', 'synthetic-conversation') if caller == 'process_conversation' else ('u', 'c')
    one, two, three = [db.create_audio_files_from_chunks(uid, cid, listed_chunks=pieces(n)) for n in (1, 2, 3)]

    def encode(file):
        data = file.model_dump()
        return pack_audio_file(data) if packed else data

    row['audio_files'] = [encode(one[0])]
    winner = dict(encode(two[0]), legacy_ids=['old'])

    def race(*args, **kwargs):
        if listing.call_count == 1:
            row['audio_files'] = [winner]
            return pieces(1)
        return pieces(3)

    listing.side_effect = race
    if caller == 'process_conversation':
        from tests.unit.test_process_conversation_deleted_meanwhile import Harness, ProcessingTrigger

        module = request.getfixturevalue('pc')
        # The processor fixture stubs the database package. Use the same writer for the helper's lazy import.
        import database

        monkeypatch.setattr(database, 'conversations', db, raising=False)
        rebuild = db.rebuild_playback_list
        harness = Harness(monkeypatch, module)
        monkeypatch.setattr(module.conversations_db, 'rebuild_playback_list', rebuild)
    else:
        module = smart_merge if caller == 'smart_merge' else sync

    fingerprint, build, cache = MagicMock(return_value='key'), MagicMock(), MagicMock()
    monkeypatch.setattr(module, 'compute_audio_files_fingerprint', fingerprint)
    monkeypatch.setattr(module, 'enqueue_conversation_artifact_build', build)
    monkeypatch.setattr(module, 'is_audio_merge_dispatch_enabled', lambda: True)
    if caller != 'smart_merge':
        monkeypatch.setattr(module, 'precache_conversation_audio', cache)
    if caller == 'smart_merge':
        monkeypatch.setattr(db, 'get_conversation', lambda *a, **k: {'private_cloud_sync_enabled': True})
        monkeypatch.setattr(module, 'copy_sync_bridge_audio', MagicMock())
        monkeypatch.setattr(module, 'mark_sync_bridge_cleaned', lambda *_: True)
        module._cleanup_donor('u', 'd', {}, 'c')
    elif caller == 'sync_finalize':
        module._finalize_sync_audio_files('u', {'new_memories': {'c'}})
    else:
        harness.process(ProcessingTrigger.CLIENT_FINALIZE)
    assert listing.call_count == 2
    assert row['audio_files'] == [dict(encode(three[0]), legacy_ids=['old', winner['id']])]
    fingerprint.assert_called_once_with(row['audio_files'])
    assert build.call_args.args[2] == 'key' and build.call_args.kwargs['caller'] == caller
    if caller != 'smart_merge':
        assert cache.call_args.args[2] == row['audio_files']


@pytest.mark.parametrize('missing', [False, True])
def test_first_save(listing, row, missing):
    if not missing:
        row['audio_files'] = []
    two = files(2)

    def race(*args, **kwargs):
        if not row.get('audio_files'):
            row['audio_files'] = [two[0].model_dump()]
            return pieces(1)
        return pieces(2)

    listing.side_effect = race
    saved = db.rebuild_playback_list('u', 'c', caller='sync_finalize')
    assert saved == row['audio_files']
    assert saved == [dict(two[0].model_dump(), legacy_ids=[])]
    assert listing.call_count == 2
    assert len(row['audio_files'][0]['chunk_timestamps']) == 2


@pytest.fixture
def marker(monkeypatch):
    mock = MagicMock()
    monkeypatch.setattr(jobs, 'mark_due', mock)
    return mock


def test_exhaustion(marker, row, listing):
    attempts = []

    def race(*args, **kwargs):
        attempts.append({'id': str(len(attempts))})
        row['audio_files'] = attempts[:]
        return pieces(1)

    listing.side_effect = race
    counters = [jobs.PLAYBACK_LIST_SAVES.labels('smart_merge', outcome) for outcome in ('saved', 'retried', 'gave_up')]
    before = [counter._value.get() for counter in counters]
    assert db.rebuild_playback_list('u', 'c', caller='smart_merge') == []
    assert len(attempts) == 3 and row['audio_files'] == attempts
    assert [counter._value.get() - old for counter, old in zip(counters, before)] == [0, 2, 1]
    marker.assert_called_once_with('u', 'c')


@pytest.mark.parametrize('flag', ['deleted', 'v3_audio_erased'])
def test_deleted_during_listing(listing, row, flag):
    def delete(*args, **kwargs):
        row[flag] = True
        return pieces(1)

    listing.side_effect = delete
    assert db.rebuild_playback_list('u', 'c', caller='smart_merge') == []
    assert row == {flag: True}


def test_missing_owner(row, listing):
    ref = db.db.collection.return_value.document.return_value.collection.return_value.document.return_value
    ref.get.side_effect = [MagicMock(exists=False)]
    assert db.rebuild_playback_list('u', 'c', caller='smart_merge') == []
    listing.assert_not_called()


def test_changed_pieces_without_fingerprint(listing, row):
    two = files(2)
    row['audio_files'] = [{'id': 'same', 'chunk_timestamps': [START]}]

    def race(*args, **kwargs):
        timestamps = row['audio_files'][0]['chunk_timestamps']
        if len(timestamps) == 1:
            timestamps.append(START + 10)
            return pieces(1)
        return pieces(2)

    listing.side_effect = race
    saved = db.rebuild_playback_list('u', 'c', caller='smart_merge')
    assert saved == [dict(two[0].model_dump(), legacy_ids=['same'])]


def test_unchanged_keeps_aliases_for_build(listing, row):
    one = files(1)
    row['audio_files'] = [dict(one[0].model_dump(), legacy_ids=['old'])]
    listing.return_value = pieces(1)
    assert db.rebuild_playback_list('u', 'c', caller='smart_merge') == row['audio_files']
    db.get_firestore_client().write_option.assert_not_called()


def test_deleted_on_final_conflict_skips_marker(marker, row, listing):
    attempts = []

    def race(*args, **kwargs):
        attempts.append({'id': str(len(attempts))})
        row['audio_files'] = attempts[:]
        return pieces(1)

    listing.side_effect = race
    ref = db.db.collection.return_value.document.return_value.collection.return_value.document.return_value
    real_get = ref.get.side_effect
    gets = []

    def get_with_final_delete(*args, **kwargs):
        gets.append(1)
        # Gets 1..6 are the 3 attempts (rebuild read + update_conversation read); get 7 is the post-exhaustion re-read.
        if len(gets) == 7:
            row['deleted'] = True
        return real_get(*args, **kwargs)

    ref.get.side_effect = get_with_final_delete
    gave_up = jobs.PLAYBACK_LIST_SAVES.labels('smart_merge', 'gave_up')
    before = gave_up._value.get()
    assert db.rebuild_playback_list('u', 'c', caller='smart_merge') == []
    assert len(attempts) == 3
    assert gave_up._value.get() == before
    marker.assert_not_called()


def test_update_precondition_failure_retries_and_succeeds(monkeypatch, row, listing):
    from google.api_core import exceptions as gexc

    one = files(1)
    listing.side_effect = [pieces(1), pieces(2)]
    ref = db.db.collection.return_value.document.return_value.collection.return_value.document.return_value
    real_update = ref.update.side_effect
    calls = []

    def update_race(data, option=None):
        calls.append(1)
        if len(calls) == 1:
            row['audio_files'] = [dict(one[0].model_dump(), id='raced')]
            raise gexc.FailedPrecondition('update_time changed between read and write')
        return real_update(data, option=option)

    ref.update.side_effect = update_race
    saved = db.rebuild_playback_list('u', 'c', caller='smart_merge')
    assert len(calls) == 2
    assert len(saved) == 1
    assert saved[0]['chunk_timestamps'] == [START, START + 10]
    assert saved[0]['legacy_ids'] == ['raced']
    assert row['audio_files'] == saved
