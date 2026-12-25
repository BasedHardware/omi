"""A merge keeps the phone's original uploads with the speech, and only a real deletion erases them.

The merge, its cleanup, its rollback and the storage purge are the real code over the local storage adapter.
Conversation rows are in memory.
"""

from contextvars import Context
from unittest.mock import MagicMock, Mock

from google.api_core.exceptions import PreconditionFailed, ServiceUnavailable
from google.cloud import storage as gcs
import pytest

import database.action_items as action_items_db
from database import audio_purge, conversation_tombstones, conversations as conversations_db, legal_holds as holds
from database import review_overlay_merge
from database.account_deletion_operational_holds import StoragePrefixPurgeBlocked
from tests.unit.test_audio_purge_gate import GATE, KIND, UID, Clock, db  # noqa: F401 (fixture)
from tests.unit.test_merge_own_audio import world as audio_world  # noqa: F401 (fixture)
from utils.conversations import merge_conversations as merge
from utils.other import storage
from utils.other.local_storage import LocalBlob

REAL_CLEANUP = merge._delete_conversation_and_related_data
REAL_ROLLBACK = merge._handle_merge_failure
PREFIXES = ('raw-sync', 'raw-mobile-batch')


@pytest.fixture
def world(audio_world, monkeypatch):  # noqa: F811
    """The audio world with the real source cleanup and rollback; only their Firestore leaves are stubbed."""
    world = audio_world
    world.deleted, world.owed, world.removed = set(), [], []

    def delete_row(uid, cid, **_kw):
        world.removed.append((cid, world.labels()))
        world.rows.pop(cid, None)

    def owe(uid, cid, *, source_ids, due_in_seconds):
        world.owed.append((uid, cid, source_ids, due_in_seconds))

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
        (action_items_db, 'get_action_items_by_conversation', lambda *_a: []),
        (action_items_db, 'delete_action_items_for_conversation', nothing),
        (conversations_db, 'delete_conversation_photos', nothing),
        (conversations_db, 'delete_conversation', delete_row),
        (conversation_tombstones, 'is_deleted', lambda uid, cid: cid in world.deleted),
        (conversation_tombstones, 'record_deletion', lambda uid, cid: world.deleted.add(cid)),
        (conversation_tombstones, 'owe_audio_purge', owe),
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

    world.original, world.labels = original, labels
    return world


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
    assert set(world.rows) == {'m1'} and world.owed == []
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


@pytest.mark.parametrize('answer', ['refused', 'lost'])
def test_a_stopped_move_leaves_every_original_labelled_and_a_replay_finishes_it(world, monkeypatch, answer):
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
            raise ServiceUnavailable('synthetic')

    monkeypatch.setattr(LocalBlob, 'patch', fail_once)
    with pytest.raises(ServiceUnavailable):
        merge.delete_merged_source(UID, 'a', 'm1')

    stored = [blob.metadata for prefix in PREFIXES for blob in world.bucket.list_blobs(f'{prefix}/{UID}/')]
    assert [m['conversation_id'] for m in stored] == ['m1', 'm1' if answer == 'lost' else 'a', 'a', 'a', 'a', 'a']
    assert 'a' in world.rows and world.removed == []

    for _ in range(2):
        merge.delete_merged_source(UID, 'a', 'm1')
        assert world.labels() == dict.fromkeys('123', ('m1', '["m1"]')) and 'a' not in world.rows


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


def test_a_merge_stopped_by_protected_audio_leaves_the_source_its_originals(world, monkeypatch):
    before = two_recordings(world)
    protected = StoragePrefixPurgeBlocked({('bucket', 'chunk', 1): 'objectUnderActiveHold'})
    monkeypatch.setattr(storage, '_delete_owner_bucket_prefix', Mock(side_effect=protected))
    with pytest.raises(StoragePrefixPurgeBlocked):
        merge.delete_merged_source(UID, 'a', 'm1')
    assert world.labels() == before and 'a' in world.rows


@pytest.mark.parametrize('stops', [False, True])
def test_a_merged_conversation_deleted_during_the_move_owes_its_purge_again(world, monkeypatch, stops):
    two_recordings(world)
    if stops:
        monkeypatch.setattr(LocalBlob, 'patch', Mock(side_effect=ServiceUnavailable('synthetic')))
    world.deleted.add('m1')
    try:
        storage.delete_conversation_audio_files(UID, 'a', merged_into='m1')
    except ServiceUnavailable:
        assert stops
    # The source is on the list, so a purge that is already running for the conversation runs once more.
    assert world.owed == [(UID, 'm1', ['a'], 0)]


def test_an_original_of_several_conversations_goes_with_the_last_one(world):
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


@pytest.mark.parametrize('label', ['a', 'multiple'])
@pytest.mark.parametrize('links', ['{', 'null'])
def test_an_original_whose_links_cannot_be_read_is_kept_and_the_purge_fails(world, label, links):
    world.original('unclear', conversation_id=label, conversation_ids=links)
    world.original('only-a', conversation_id='a')
    kept = {'unclear': (label, links)}
    with pytest.raises(StoragePrefixPurgeBlocked, match='unverified=2'):
        storage.delete_conversation_audio_files(UID, 'a')
    assert world.labels() == kept
    with pytest.raises(RuntimeError, match='links cannot be read'):
        storage.delete_conversation_audio_files(UID, 'a', merged_into='m1')
    assert world.labels() == kept


class Api:
    """One superseded and one current version, behind the real Cloud Storage client's own requests."""

    def __init__(self):
        self.versions = {1: 4, 2: 1}
        self.bucket = gcs.Client(project='test', credentials=Mock(universe_domain='googleapis.com')).bucket('private')
        self.bucket.client._patch_resource = self.patch
        self.patches = []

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

    def patch(self, _path, body, *, query_params, **_kwargs):
        if query_params['ifMetagenerationMatch'] != self.versions[query_params['generation']]:
            raise PreconditionFailed('synthetic')
        self.patches.append((query_params['generation'], body['metadata']['conversation_ids']))
        return {**body, 'generation': str(query_params['generation'])}


def test_each_stored_version_is_relabelled_and_a_label_changed_meanwhile_is_not_overwritten(db):  # noqa: F811
    api = Api()
    allowed = lambda: storage.owner_storage_write_gate(UID, api.bucket)
    audio_purge.move_linked_originals(api, UID, 'a', 'm1', write_gate=allowed)
    assert api.patches == [(1, '["b", "m1"]'), (2, '["b", "m1"]')]

    listed = api.list_blobs(prefix='raw-sync', versions=True)
    api.versions[1] += 1
    api.list_blobs = lambda *, prefix, versions: listed if prefix.startswith('raw-sync') else []
    with pytest.raises(PreconditionFailed):
        audio_purge.move_linked_originals(api, UID, 'a', 'm1', write_gate=allowed)
    assert len(api.patches) == 2


def test_a_move_waits_for_a_running_deletion_and_a_purge_that_lost_its_gate_changes_no_label(db):  # noqa: F811
    api = Api()
    move = lambda: audio_purge.move_linked_originals(
        api, UID, 'a', 'm1', write_gate=lambda: storage.owner_storage_write_gate(UID, api.bucket)
    )
    with storage.audio_purge_gate(UID):
        with pytest.raises(holds.DestructiveOperationInProgress):
            Context().run(move)
        assert api.patches == []
        audio_purge.delete_linked_originals(api, UID, 'a', real_gcs=True)
        assert api.patches == [(1, '["b"]'), (2, '["b"]')]
        Clock.advance(91)
        Context().run(holds.acquire_destructive_operation, UID, kind=KIND, token='successor')
        with pytest.raises(holds.DestructiveGateTakeover):
            audio_purge.delete_linked_originals(api, UID, 'a', real_gcs=True)
    assert len(api.patches) == 2 and db.rows[GATE]['token'] == 'successor'

    # A legal hold refuses erasures. Moving a label erases nothing.
    holds.finish_destructive_operation(UID, kind=KIND, token='successor', outcome='completed')
    holds.place_legal_hold(UID, issuer='admin', firestore_client=db)
    move()
    assert len(api.patches) == 4
    with pytest.raises(holds.LegalHoldActive), storage.audio_purge_gate(UID):
        pytest.fail('a held account must not start an erasure')
