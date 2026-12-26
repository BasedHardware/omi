"""A merge keeps the phone's original uploads with the speech, and only a real deletion erases them.

The merge, its cleanup, its rollback, the storage purge and the later passes a delete owes are the real code over the
local storage adapter. Conversation rows are in memory.
"""

from contextlib import nullcontext
from contextvars import Context
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

from google.api_core.exceptions import PreconditionFailed, RetryError, ServiceUnavailable
from google.auth.credentials import AnonymousCredentials
from google.cloud import storage as gcs
from prometheus_client import REGISTRY
import pytest

import database.action_items as action_items_db
from database import (
    action_item_refresh,
    audio_purge,
    batch_pipeline_purge,
    conversation_merge_jobs,
    conversation_tombstones,
    conversations as conversations_db,
)
from database import legal_holds as holds
from database import raw_live_route_writes, review_overlay_merge, session_audio_purge_jobs as later
from database.account_deletion_operational_holds import StoragePrefixPurgeBlocked, StoragePrefixPurgeError
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_audio_purge_gate import GATE, KIND, UID, Clock, db  # noqa: F401 (fixture)
from tests.unit.test_merge_own_audio import world as audio_world  # noqa: F401 (fixture)
from utils.batch_pipeline import go_session_audio
from utils.conversations import merge_conversations as merge
from utils.other import storage
from utils.other.local_storage import LocalBlob

REAL_CLEANUP = merge._delete_conversation_and_related_data
REAL_ROLLBACK = merge._handle_merge_failure
PREFIXES = ('raw-sync', 'raw-mobile-batch')


# What a person's delete writes. Automatic removals write markers without this key.
BY_OWNER = {'client_session_id': None}


def marker(cid):
    return ('users', UID, 'deleted_conversations', cid)


class UploadRows:
    """The rows of the uploads, as the search for the one that lists a stored file reads them."""

    def __init__(self, rows, table=None, path=None):
        self.rows, self.table, self.path = rows, table, path

    def collection(self, table):
        return UploadRows(self.rows, table)

    def where(self, *, filter):
        assert (filter.field_path, filter.op_string) == ('raw_capture_paths', 'array_contains')
        return UploadRows(self.rows, self.table, filter.value)

    def stream(self):
        listed = [
            (key[1], row)
            for key, row in self.rows.items()
            if key[0] == self.table and self.path in row['raw_capture_paths']
        ]
        return [SimpleNamespace(id=job, to_dict=lambda row=row: row) for job, row in listed]

    def document(self, key):
        return SimpleNamespace(get=lambda: SimpleNamespace(to_dict=lambda: self.rows.get((self.table, key))))


def lost_connection(blob, **_kwargs):
    """What the Cloud Storage client raises: the error names the object."""
    raise ServiceUnavailable(f'https://storage.googleapis.com/b/private/o/{blob.name}')


@pytest.fixture
def world(audio_world, monkeypatch):  # noqa: F811
    """The audio world with the real source cleanup and rollback; only their Firestore leaves are stubbed."""
    world = audio_world
    world.removed, world.merges, world.firestore = [], {}, StrictFirestore({})
    markers = world.firestore.rows

    def delete_row(uid, cid, **_kw):
        world.removed.append((cid, world.labels()))
        world.rows.pop(cid, None)

    def record_deletion(uid, cid, *, merged_into=None, voice_samples_too=None, kept_by_merge=False):
        assert kept_by_merge == bool(merged_into)
        assert not (merged_into and voice_samples_too)  # A merge keeps the voices too.
        markers[marker(cid)] = {'sync_merged_into': merged_into} if merged_into else BY_OWNER

    def merge_target(_uid, cid):
        return world.merges.get(cid) or markers.get(marker(cid), {}).get('sync_merged_into')

    nothing = lambda *_a, **_k: None
    for module, name, value in [
        (merge, '_delete_conversation_and_related_data', REAL_CLEANUP),
        (merge, '_handle_merge_failure', REAL_ROLLBACK),
        (merge, 'fence_record_audio_removal', lambda *_a, **_k: False),
        (merge, '_go_bound', lambda *_a: False),
        (merge, 'MemoryService', MagicMock()),
        (merge, 'retraction_can_be_skipped', lambda *_a, **_k: True),
        (merge, 'delete_vector', nothing),
        (merge, '_purge_rederive_priors', nothing),
        (merge, '_says_deleted_words', lambda *_a: False),
        (merge, '_keep_touched_tasks', lambda *_a, **_k: []),
        (action_item_refresh, 'undo_merge', lambda *_a, **_k: []),
        (action_items_db, 'get_action_items_by_conversation', lambda *_a: []),
        (action_items_db, 'delete_action_items_for_conversation', nothing),
        (conversations_db, 'delete_conversation_photos', nothing),
        (conversations_db, 'delete_conversation', delete_row),
        (conversations_db, 'get_conversation_raw_snapshot', lambda uid, cid, **_kw: deepcopy(world.rows.get(cid))),
        (conversations_db, 'delete_pipeline_ledger_row', nothing),
        (conversation_tombstones, 'is_deleted', lambda uid, cid: marker(cid) in markers),
        (conversation_tombstones, 'record_deletion', record_deletion),
        (conversation_tombstones, 'db', world.firestore),
        (conversation_merge_jobs, 'merge_target', merge_target),
        (storage, 'get_firestore_client', lambda: world.firestore),
        (batch_pipeline_purge, 'get_data_plane_firestore_client', lambda: UploadRows(markers)),
        (storage, 'audio_purge_gate', lambda uid: nullcontext()),
        (raw_live_route_writes, 'delete_conversation_routes', nothing),
    ]:
        monkeypatch.setattr(module, name, value)

    def original(name, **metadata):
        for prefix in PREFIXES:
            blob = world.bucket.blob(f'{prefix}/{UID}/{name}')
            blob.metadata = {'sync_job_id': f'job-{name}', 'sha256': name, **metadata}
            blob.upload_from_string(f'speech of {name}')

    def labels():
        """What each stored original says it belongs to, after checking that nothing else about it changed."""
        found = {}
        for prefix in PREFIXES:
            for blob in world.bucket.list_blobs(f'{prefix}/{UID}/'):
                name = blob.name.rsplit('/', 1)[1]
                assert blob.download_as_bytes() == f'speech of {name}'.encode()
                assert (blob.metadata['sync_job_id'], blob.metadata['sha256']) == (f'job-{name}', name)
                links = blob.metadata.get('conversation_ids')
                found.setdefault(name, []).append((blob.metadata.get('conversation_id'), links))
        assert all(len(pair) == 2 and pair[0] == pair[1] for pair in found.values())
        return {name: pair[0] for name, pair in found.items()}

    def linked(cid, **row):
        """A conversation row as the purge of another conversation reads it."""
        markers['users', UID, 'conversations', cid] = row

    def run_later():
        """Run every later pass that is owed."""
        owed = [path[1] for path in list(markers) if path[0] == later.SESSION_AUDIO_COLLECTION]
        erase = go_session_audio.erase_saved_audio
        return [later.run(job, 0, erase=erase, firestore_client=world.firestore) for job in owed]

    world.original, world.labels, world.linked, world.run_later = original, labels, linked, run_later
    return world


@pytest.fixture
def met():
    """How many stored originals had this outcome since the test began."""
    value = lambda outcome: REGISTRY.get_sample_value('omi_audio_purge_originals_total', {'outcome': outcome}) or 0
    before = {outcome: value(outcome) for outcome in ('erased', 'still_used', 'unreadable', 'unnamed', 'moved')}
    return lambda: {outcome: value(outcome) - count for outcome, count in before.items() if value(outcome) != count}


def two_recordings(world):
    world.ordinary('a', (0, 10, 1))
    world.ordinary('b', (200, 10, 2))
    world.original('from-a', conversation_id='a')
    world.original('from-b', conversation_id='b')
    world.original('elsewhere', conversation_id='other')
    return {'from-a': ('a', None), 'from-b': ('b', None), 'elsewhere': ('other', None)}


def test_a_merge_keeps_the_originals_until_the_merged_conversation_is_deleted(world):
    before = two_recordings(world)

    world.merge('m1', 'a', 'b')

    moved = ('m1', '["m1"]')
    assert set(world.rows) == {'m1'}
    assert world.labels() == {**before, 'from-a': moved, 'from-b': moved}
    # The label had moved before the source's row went, so no original ever pointed at a missing conversation.
    assert [(cid, labels[f'from-{cid}']) for cid, labels in world.removed] == [('a', moved), ('b', moved)]

    world.ordinary('c', (400, 10, 3))
    world.merge('m2', 'm1', 'c')
    assert world.labels() == {**before, 'from-a': ('m2', '["m2"]'), 'from-b': ('m2', '["m2"]')}

    storage.delete_conversation_audio_files(UID, 'm2')
    assert world.labels() == {'elsewhere': ('other', None)}


def test_a_merge_also_keeps_the_originals_of_a_conversation_joined_to_its_source_earlier(world):
    two_recordings(world)
    world.rows['a']['sync_merged_from'] = ['donor']
    world.original('from-donor', conversation_id='donor')

    world.merge('m1', 'a', 'b')

    assert world.labels()['from-donor'] == ('m1', '["m1"]')


@pytest.mark.parametrize('merged_into', [None, 'm1'])
def test_a_deletion_that_gives_up_waiting_for_the_storage_does_not_name_the_file(world, monkeypatch, merged_into):
    world.original('from-a', conversation_id='a')
    monkeypatch.setattr(storage, 'canonical_regional_bucket', lambda: None)
    for name in ('patch', 'delete'):
        monkeypatch.setattr(LocalBlob, name, Mock(side_effect=RetryError('names the file', None)))
    with pytest.raises(StoragePrefixPurgeError) as failed:
        storage.delete_conversation_audio_files(UID, 'a', merged_into=merged_into)
    assert str(failed.value) == 'original uploads: RetryError' and failed.value.__suppress_context__


@pytest.mark.parametrize('answer', ['refused', 'lost'])
def test_a_stopped_move_leaves_every_original_labelled_and_a_replay_finishes_it(world, monkeypatch, met, answer):
    world.ordinary('a', (0, 10, 1))
    world.rows['m1'] = world._row('m1', 0, 10)
    for name in ('1', '2', '3'):
        world.original(name, conversation_id='a')
    patch, sent = LocalBlob.patch, []

    def fail_once(blob, **kwargs):
        sent.append(blob.name)
        if answer == 'lost' or len(sent) != 2:
            patch(blob, **kwargs)
        if len(sent) == 2:
            lost_connection(blob)

    monkeypatch.setattr(LocalBlob, 'patch', fail_once)
    with pytest.raises(StoragePrefixPurgeError) as stopped:
        merge.delete_merged_source(UID, 'a', 'm1')
    assert str(stopped.value) == 'original uploads: ServiceUnavailable'
    assert stopped.value.__suppress_context__ and stopped.value.__cause__ is None

    stored = [blob.metadata for prefix in PREFIXES for blob in world.bucket.list_blobs(f'{prefix}/{UID}/')]
    assert [m['conversation_id'] for m in stored] == ['m1', 'm1' if answer == 'lost' else 'a', 'a', 'a', 'a', 'a']
    assert 'a' in world.rows and world.removed == []

    for _ in range(2):
        merge.delete_merged_source(UID, 'a', 'm1')
        assert world.labels() == dict.fromkeys('123', ('m1', '["m1"]')) and 'a' not in world.rows
    assert met() == {'moved': 5 if answer == 'lost' else 6}  # The one whose answer was lost is not counted.


@pytest.mark.parametrize('stage', ['saving the merged conversation', 'sealing the merge'])
def test_a_merge_that_is_rolled_back_never_moved_the_originals(world, monkeypatch, stage):
    before = two_recordings(world)
    fail = Mock(side_effect=RuntimeError('synthetic'))
    if stage == 'sealing the merge':
        monkeypatch.setattr(review_overlay_merge, 'transfer', fail)
    else:
        monkeypatch.setattr(merge.lifecycle_service, 'create_processing_conversation', fail)

    world.merge('m1', 'a', 'b')

    fail.assert_called_once()
    assert world.labels() == before and set(world.rows) == {'a', 'b'}
    assert world.stored('m1') == [] and world.stored('a') and world.stored('b')


def test_a_merge_that_is_rolled_back_returns_an_upload_that_finished_into_it(world, monkeypatch, met):
    before = two_recordings(world)

    def an_upload_finishes_and_the_merge_fails(*_args, **_kwargs):
        world.original('late', conversation_id='m1', conversation_ids='["m1"]')
        raise RuntimeError('synthetic')

    monkeypatch.setattr(review_overlay_merge, 'transfer', an_upload_finishes_and_the_merge_fails)
    world.merge('m1', 'a', 'b')

    assert set(world.rows) == {'a', 'b'} and world.stored('m1') == []
    assert world.labels() == {**before, 'late': ('multiple', '["a", "b"]')} and met() == {'moved': 2}
    storage.delete_conversation_audio_files(UID, 'a')
    storage.delete_conversation_audio_files(UID, 'b')
    assert world.labels() == {'elsewhere': before['elsewhere']}


def test_a_rollback_that_cannot_return_an_original_keeps_its_row_and_is_repeated(world, monkeypatch, caplog):
    world.rows['m1'] = {'external_data': {'merge_metadata': {'source_conversation_ids': ['a', 'b']}}}
    world.original('late', conversation_id='m1')
    with monkeypatch.context() as patch:
        patch.setattr(LocalBlob, 'patch', lost_connection)
        assert merge.cleanup_failed_merge_target(UID, 'm1', ['a', 'b']) is False
    assert 'm1' in world.rows and world.labels() == {'late': ('m1', None)}
    assert 'outcome=originals_not_moved exception_type=StoragePrefixPurgeError' in caplog.text
    assert 'raw-' not in caplog.text
    assert merge.cleanup_failed_merge_target(UID, 'm1', ['a', 'b']) is True
    assert 'm1' not in world.rows and world.labels() == {'late': ('multiple', '["a", "b"]')}


def test_a_rollback_keeps_an_original_that_arrives_while_it_runs(world, monkeypatch):
    world.rows['m1'] = {'external_data': {'merge_metadata': {'source_conversation_ids': ['a', 'b']}}}
    move = merge.move_conversation_originals

    def move_and_receive(*args):
        move(*args)
        world.original('late', conversation_id='m1')

    monkeypatch.setattr(merge, 'move_conversation_originals', move_and_receive)
    assert merge.cleanup_failed_merge_target(UID, 'm1', ['a', 'b']) is True
    assert 'm1' not in world.rows and world.labels() == {'late': ('m1', None)}


def test_a_merge_stopped_by_protected_audio_leaves_the_source_its_originals(world, monkeypatch):
    before = two_recordings(world)
    protected = StoragePrefixPurgeBlocked({('bucket', 'chunk', 1): 'objectUnderActiveHold'})
    monkeypatch.setattr(storage, '_delete_owner_bucket_prefix', Mock(side_effect=protected))
    with pytest.raises(StoragePrefixPurgeBlocked):
        merge.delete_merged_source(UID, 'a', 'm1')
    assert world.labels() == before and 'a' in world.rows


@pytest.mark.parametrize('dies', [False, True])
def test_a_merged_conversation_deleted_during_the_move_loses_what_moved_to_it(world, monkeypatch, dies):
    two_recordings(world)
    # What every delete commits, also one that keeps the memories and tasks.
    world.firestore.rows[marker('m1')] = BY_OWNER
    later.schedule(world.firestore.transaction(), world.firestore, UID, [], 'm1', [])
    patch, sent = LocalBlob.patch, []

    def die_after_the_first(blob, **kwargs):
        sent.append(blob.name)
        patch(blob, **kwargs)
        if dies:
            raise KeyboardInterrupt

    monkeypatch.setattr(LocalBlob, 'patch', die_after_the_first)
    if dies:
        with pytest.raises(KeyboardInterrupt):
            storage.delete_conversation_audio_files(UID, 'a', merged_into='m1')
    else:
        storage.delete_conversation_audio_files(UID, 'a', merged_into='m1')
    assert len(sent) == (1 if dies else 2)

    # Only the passes the delete owed: a cascade would take the memories and tasks the owner kept.
    assert {path[0] for path in world.firestore.rows} == {'users', later.SESSION_AUDIO_COLLECTION}
    assert world.run_later() == ['erased']
    left = [blob.name.split('/', 2)[::2] for prefix in PREFIXES for blob in world.bucket.list_blobs(f'{prefix}/')]
    kept = [[prefix, name] for prefix in PREFIXES for name in ('elsewhere', 'from-b')]
    # What never moved still belongs to the source, whose row the stopped merge keeps.
    assert sorted(left) == sorted(kept + ([['raw-mobile-batch', 'from-a']] if dies else []))


def test_a_later_pass_keeps_the_originals_of_a_source_that_a_merge_removed(world):
    world.ordinary('a', (0, 10, 1))
    world.original('from-a', conversation_id='a')
    later.schedule(world.firestore.transaction(), world.firestore, UID, [], 'a', [])
    assert world.run_later() == ['erased'] and world.stored('a') == []
    assert world.labels() == {'from-a': ('a', None)}


@pytest.mark.parametrize(
    'removed', [{'deleted_at': 1}, {'deleted_at': 1, 'sync_merged_into': 'm1'}], ids=['empty', 'merged']
)
def test_a_later_pass_keeps_the_originals_of_a_conversation_that_nobody_deleted(world, removed):
    """The phone can still send the sound of a live session that the server removed as empty."""
    world.original('from-a', conversation_id='a')
    world.firestore.rows[marker('a')] = removed
    later.schedule(world.firestore.transaction(), world.firestore, UID, [], 'a', [])
    assert world.run_later() == ['erased'] and world.labels() == {'from-a': ('a', None)}


def test_a_source_deleted_after_its_merge_became_final_hands_its_original_to_the_merged_one(world):
    """An old screen still shows the source until the merge has removed it. Its speech lives on."""
    world.linked('m1')
    world.merges['a'] = 'm1'
    world.firestore.rows[marker('a')] = BY_OWNER
    world.original('from-a', conversation_id='a')
    storage.delete_conversation_audio_files(UID, 'a')
    assert world.labels() == {'from-a': ('m1', '["m1"]')}
    storage.delete_conversation_audio_files(UID, 'm1')
    assert world.labels() == {}


def test_a_later_pass_that_cannot_read_the_links_stays_owed(world):
    world.original('unclear', conversation_id='a', conversation_ids='{')
    world.firestore.rows[marker('a')] = BY_OWNER
    later.schedule(world.firestore.transaction(), world.firestore, UID, [], 'a', [])
    with pytest.raises(StoragePrefixPurgeError):
        world.run_later()
    assert world.labels() == {'unclear': ('a', '{')}


def test_an_original_of_several_conversations_goes_with_the_last_one(world, met):
    world.linked('b')
    world.linked('c')
    world.original('shared', conversation_id='multiple', conversation_ids='["a", "b", "c"]')
    world.original('only-a', conversation_id='a', conversation_ids='["a"]')
    storage.delete_conversation_audio_files(UID, 'a', merged_into='m1')
    assert world.labels() == {'shared': ('multiple', '["b", "c", "m1"]'), 'only-a': ('m1', '["m1"]')}
    storage.delete_conversation_audio_files(UID, 'm1')
    assert world.labels() == {'shared': ('multiple', '["b", "c"]')}
    storage.delete_conversation_audio_files(UID, 'b')
    assert world.labels() == {'shared': ('c', '["c"]')}
    storage.delete_conversation_audio_files(UID, 'c')
    assert world.labels() == {}
    assert met() == {'moved': 4, 'still_used': 4, 'erased': 4}


@pytest.mark.parametrize(
    'state, row, marked, kept',
    [
        ('gone, and a person deleted it', None, True, False),
        ('gone, and nobody deleted it', None, False, True),
        ('deleted, its own erasure still running', {'deleted': True}, True, False),
        ('live', {}, False, True),
        ('merged into another conversation', {'deleted': True, 'sync_merged_into': 'm1'}, True, True),
    ],
)
def test_only_a_linked_conversation_that_is_deleted_too_is_ignored(world, state, row, marked, kept):
    if row is not None:
        world.linked('other', **row)
    if marked:
        world.firestore.rows[marker('other')] = BY_OWNER
    world.original('shared', conversation_id='multiple', conversation_ids='["a", "other"]')
    storage.delete_conversation_audio_files(UID, 'a')
    assert world.labels() == ({'shared': ('other', '["other"]')} if kept else {})


def test_a_linked_conversation_that_was_merged_leads_to_the_one_that_holds_its_speech(world):
    """A merge leaves its source no row, and one that ran elsewhere may not have moved the label."""
    label = {'conversation_id': 'multiple', 'conversation_ids': '["a", "other"]'}
    world.linked('m2')
    world.merges.update({'other': 'm1', 'm1': 'm2'})
    world.original('shared', **label)
    storage.delete_conversation_audio_files(UID, 'a')
    assert world.labels() == {'shared': ('m2', '["m2"]')}

    # The deleted conversation itself can be the one it was merged into, and that one can be deleted already.
    world.original('shared', **label)
    storage.delete_conversation_audio_files(UID, 'm2', source_ids=['a'])
    assert world.labels() == {}
    world.original('shared', **label)
    del world.firestore.rows['users', UID, 'conversations', 'm2']
    world.firestore.rows[marker('m2')] = BY_OWNER
    storage.delete_conversation_audio_files(UID, 'a')
    assert world.labels() == {}


def test_an_original_is_kept_as_it_is_while_a_linked_conversation_cannot_be_read(world, monkeypatch, met):
    label = ('multiple', '["a", "other"]')
    world.firestore.rows[marker('other')] = BY_OWNER
    world.original('shared', conversation_id=label[0], conversation_ids=label[1])
    world.original('only-a', conversation_id='a')
    with monkeypatch.context() as patch:
        patch.setattr(storage, 'get_firestore_client', Mock(side_effect=ServiceUnavailable('synthetic')))
        with pytest.raises(StoragePrefixPurgeError, match='2 kept'):
            storage.delete_conversation_audio_files(UID, 'a')
    assert world.labels() == {'shared': label} and met() == {'unreadable': 2, 'erased': 2}
    storage.delete_conversation_audio_files(UID, 'a')
    assert world.labels() == {}


def test_a_failed_purge_of_a_joined_conversations_originals_fails_the_delete(world, monkeypatch, caplog):
    world.linked('donor', deleted=True, sync_merged_into='a')
    world.original('from-donor', conversation_id='donor')
    world.original('of-both', conversation_id='multiple', conversation_ids='["a", "donor"]')
    before = world.labels()
    with monkeypatch.context() as patch:
        patch.setattr(LocalBlob, 'delete', lost_connection)
        with pytest.raises(StoragePrefixPurgeError) as failed:
            storage.delete_privacy_conversation_audio(UID, 'a', source_ids=['donor'])
        assert str(failed.value) == 'original uploads: ServiceUnavailable'
        merge._delete_conversation_and_related_data(UID, 'donor', purge_sync_sources=False)
    assert world.labels() == before
    assert 'exception_type=StoragePrefixPurgeError' in caplog.text
    assert 'raw-' not in caplog.text and 'donor' not in caplog.text
    storage.delete_privacy_conversation_audio(UID, 'a', source_ids=['donor'])
    assert world.labels() == {}


@pytest.mark.parametrize('label', ['a', 'multiple'])
@pytest.mark.parametrize('links', ['{', 'null'])
def test_an_original_whose_links_cannot_be_read_is_kept_and_its_own_purge_fails(world, monkeypatch, label, links):
    """If its label does not say whose it is, no purge fails: it would be every purge of the account, for good."""
    world.original('unclear', conversation_id=label, conversation_ids=links)
    world.original('only-a', conversation_id='a')
    kept = {'unclear': (label, links)}
    monkeypatch.setattr(storage, 'canonical_regional_bucket', lambda: 'regional')
    regional = world.client.bucket('regional')
    for prefix in ('record-wal', 'raw-live', 'audio-outbox'):
        regional.blob(f'{prefix}/{UID}/a/1').upload_from_string('speech')
    with pytest.raises(StoragePrefixPurgeError, match='2 kept') if label == 'a' else nullcontext():
        storage.delete_conversation_audio_files(UID, 'a')
    assert world.labels() == kept and list(regional.list_blobs('')) == []  # Everything else is gone.
    storage.delete_conversation_audio_files(UID, 'a', merged_into='m1')  # Nothing erases it, so a merge goes on.
    assert world.labels() == kept


@pytest.mark.parametrize(
    'metadata, named',
    [
        ({'conversation_id': 'multiple'}, False),
        ({'conversation_id': 'multiple', 'conversation_ids': '[]'}, False),
        ({'conversation_id': 'unknown', 'conversation_ids': '{'}, False),
        ({'conversation_ids': 'null'}, False),
        ({}, False),
        ({'conversation_id': 'other', 'conversation_ids': '{'}, True),
        ({'conversation_ids': '["other"]'}, True),
    ],
)
def test_an_original_that_names_no_conversation_is_kept_and_counted(world, met, metadata, named):
    world.original('unclear', **metadata)
    before = world.labels()
    storage.delete_conversation_audio_files(UID, 'a')
    assert world.labels() == before and met() == ({} if named else {'unnamed': 2})


class Api:
    """One superseded and one current version, behind the real Cloud Storage client's own requests."""

    def __init__(self):
        self.versions = {1: 4, 2: 1}
        self.bucket = gcs.Client(project='test', credentials=AnonymousCredentials()).bucket('private')
        self.bucket.client._patch_resource, self.bucket.client._delete_resource = self.patch, self.delete
        self.patches, self.deleted = [], []

    def list_blobs(self, *, prefix, versions):
        assert versions
        blobs = []
        for generation, metageneration in self.versions.items():
            if prefix.startswith('raw-sync'):
                blob = self.bucket.blob(f'raw-sync/{UID}/original', generation=generation)
                fields = {'metageneration': str(metageneration), 'metadata': {'conversation_ids': '["a", "b"]'}}
                blob._set_properties({'name': blob.name, 'generation': str(generation), **fields})
                blobs.append(blob)
        return blobs

    def check(self, query_params):
        if query_params['ifMetagenerationMatch'] != self.versions[query_params['generation']]:
            raise PreconditionFailed('synthetic', response=Mock())
        return query_params['generation']

    def patch(self, _path, body, *, query_params, **_kwargs):
        generation = self.check(query_params)
        self.patches.append((generation, body['metadata']['conversation_ids']))
        return {**body, 'generation': str(generation)}

    def delete(self, _path, *, query_params, **_kwargs):
        self.deleted.append(self.check(query_params))

    def relabel_after_listing(self):
        """Another request changes the first version's label between this one's listing and its write."""
        listed = self.list_blobs(prefix='raw-sync', versions=True)
        self.versions[1] += 1
        self.list_blobs = lambda *, prefix, versions: listed if prefix.startswith('raw-sync') else []


def test_each_stored_version_is_relabelled_and_a_label_changed_meanwhile_is_not_overwritten(db):  # noqa: F811
    api = Api()
    allowed = lambda: storage.owner_storage_write_gate(UID, api.bucket)
    audio_purge.move_linked_originals(api, UID, 'a', ['m1'], write_gate=allowed)
    assert api.patches == [(1, '["b", "m1"]'), (2, '["b", "m1"]')]

    api.relabel_after_listing()
    with pytest.raises(PreconditionFailed):
        audio_purge.move_linked_originals(api, UID, 'a', ['m1'], write_gate=allowed)
    assert len(api.patches) == 2


@pytest.mark.parametrize('gated', [False, True])
def test_a_version_whose_label_changed_after_the_listing_is_not_erased(db, gated):  # noqa: F811
    erase = lambda api: audio_purge.delete_linked_originals(
        api, UID, ['a'], holder=lambda _: None, upload_users=lambda _: set(), real_gcs=True
    )
    with storage.audio_purge_gate(UID) if gated else nullcontext():
        api = Api()
        erase(api)
        assert api.deleted == [1, 2]
        api = Api()
        api.relabel_after_listing()
        with pytest.raises(PreconditionFailed):
            erase(api)
        assert api.deleted == []


def test_a_move_waits_for_a_running_deletion_and_then_leaves_the_retry_to_the_merge(db, monkeypatch):  # noqa: F811
    api, waits = Api(), []
    move = lambda: audio_purge.move_linked_originals(
        api, UID, 'a', ['m1'], write_gate=lambda: storage.owner_storage_write_gate(UID, api.bucket)
    )

    def wait(seconds):
        waits.append(seconds)
        assert api.patches == []
        if len(waits) == 2:
            holds.finish_destructive_operation(UID, kind=KIND, token='deletion', outcome='completed')

    monkeypatch.setattr('time.sleep', wait)
    holds.acquire_destructive_operation(UID, kind=KIND, token='deletion')
    move()
    assert len(waits) == 2 and len(api.patches) == 2

    monkeypatch.setattr(audio_purge, '_RETRY_SECONDS', 0)
    holds.acquire_destructive_operation(UID, kind=KIND, token='longer')
    with pytest.raises(RetryError) as refused:
        move()
    assert isinstance(refused.value.cause, holds.DestructiveOperationInProgress) and len(api.patches) == 2


def test_a_purge_that_lost_its_gate_changes_no_label_and_a_hold_stops_erasures_only(db):  # noqa: F811
    api = Api()
    unlink = lambda: audio_purge.delete_linked_originals(
        api, UID, ['a'], holder=lambda cid: None if cid == 'a' else cid, upload_users=pytest.fail, real_gcs=True
    )
    with pytest.raises(holds.DestructiveGateTakeover), storage.audio_purge_gate(UID):
        unlink()
        assert api.patches == [(1, '["b"]'), (2, '["b"]')]
        Clock.advance(91)
        Context().run(storage.reconcile_audio_purges)
        Context().run(holds.acquire_destructive_operation, UID, kind=KIND, token='successor')
        with pytest.raises(holds.DestructiveGateTakeover):
            unlink()
    assert len(api.patches) == 2 and db.rows[GATE]['token'] == 'successor'

    # A legal hold refuses erasures. Moving a label erases nothing.
    holds.finish_destructive_operation(UID, kind=KIND, token='successor', outcome='completed')
    holds.place_legal_hold(UID, issuer='admin', firestore_client=db)
    audio_purge.move_linked_originals(
        api, UID, 'a', ['m1'], write_gate=lambda: storage.owner_storage_write_gate(UID, api.bucket)
    )
    assert len(api.patches) == 4
    with pytest.raises(holds.LegalHoldActive), storage.audio_purge_gate(UID):
        pytest.fail('a held account must not start an erasure')
