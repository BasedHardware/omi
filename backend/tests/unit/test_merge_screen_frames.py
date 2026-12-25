"""A merge moves the donor's meeting pictures to the note that shows them, or deletes them. No file is orphaned."""

import contextlib
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import Forbidden, NotFound, PreconditionFailed

from database import _client, action_items, legal_holds
from database import screen_frames as frames_db
from tests.unit.fixtures.strict_firestore_transaction import (
    StrictFirestore,
    StrictFirestoreCollection,
    StrictFirestoreDocument,
    StrictFirestoreTransaction,
)
from utils.conversations import merge_conversations as merge
from utils.other import storage
from utils.screen_frames import merge as frames_merge

UID, BUCKET, OTHER_BUCKET = 'owner', 'this-env-frames', 'other-env-frames'
START = datetime(2026, 12, 1, tzinfo=timezone.utc)


class _Collection(StrictFirestoreCollection):
    def document(self, name):
        return _Document(self._database, (*self._path, name))

    def stream(self, transaction=None):
        if transaction:
            transaction._assert_read_allowed()
        size = len(self._path) + 1
        for path in [p for p in self._database.rows if len(p) == size and p[: size - 1] == self._path]:
            snapshot = _Document(self._database, path).get()
            snapshot.reference = _Document(self._database, path)
            yield snapshot


class _Document(StrictFirestoreDocument):
    def get(self, field_paths=None, transaction=None, **kwargs):
        return super().get(transaction=transaction) if transaction else super().get()

    def collection(self, name):
        return _Collection(self._database, (*self.path, name))

    def delete(self, *args, **kwargs):
        self._database.rows.pop(self.path, None)


class _Transaction(StrictFirestoreTransaction):
    def set(self, ref, data, *, merge=False):
        if not merge:
            return super().set(ref, data)
        self.has_written = True
        state = data.pop('screen_frames_env_state')
        self._database.rows[ref.path].update(data)
        (key, value), revisions = next(iter(state.items())), self._database.revisions
        revisions[ref.id] = revisions.get(ref.id, 0) + value['revision'].value


class _Store(StrictFirestore):
    def __init__(self):
        super().__init__()
        self.revisions = {}

    def collection(self, name):
        return _Collection(self, (name,))

    def transaction(self, **_):
        return _Transaction(self)

    def batch(self):
        batch = MagicMock()
        batch.delete.side_effect = lambda ref: self.rows.pop(ref.path, None)
        return batch


class _Bucket:
    def __init__(self, world, name):
        self.world, self.name = world, name

    def blob(self, path):
        blob = MagicMock()
        blob.path = path
        blob.delete.side_effect = lambda: self._delete(path)
        return blob

    def _delete(self, path):
        if self.name in self.world.refused_buckets:
            raise PermissionError('no access')
        if (self.name, path) not in self.world.files:
            raise NotFound('gone')
        del self.world.files[self.name, path]

    def copy_blob(self, blob, target, path, *, if_generation_match):
        assert if_generation_match == 0
        self.world.copies.append(path)
        if len(self.world.copies) == self.world.fail_copy_at:
            raise self.world.copy_error
        if (target.name, path) in self.world.files:
            raise PreconditionFailed('exists')
        if (self.name, blob.path) not in self.world.files:
            raise NotFound('gone')
        self.world.files[target.name, path] = self.world.files[self.name, blob.path]
        meanwhile, self.world.meanwhile = self.world.meanwhile, None
        if meanwhile:
            meanwhile()


class _World:
    def __init__(self):
        self.store, self.files, self.copies = _Store(), {}, []
        self.gated, self.retained, self.fail_copy_at, self.refused_buckets = 0, False, None, set()
        self.copy_error = RuntimeError('gcs unavailable')
        # Runs once, right after the first file is copied: what somebody else does while a move is under way.
        self.meanwhile = None

    def hold(self):
        self.store.rows['legal_holds', UID] = {
            'schema_version': legal_holds.LEGAL_HOLD_SCHEMA_VERSION,
            'issuer': 'admin',
            'active': True,
        }

    def switch_pictures_off(self):
        self.store.rows['users', UID] = {'meeting_note_screenshots_enabled': False}

    def row(self, cid, **fields):
        self.store.rows['users', UID, 'conversations', cid] = {'id': cid, **fields}

    def get(self, cid):
        return self.store.rows.get(('users', UID, 'conversations', cid))

    def frame(self, cid, fid, minute=0, bucket=BUCKET, **fields):
        self.store.rows['users', UID, 'conversations', cid, 'screen_frames', fid] = {
            'id': fid,
            'captured_at': START + timedelta(minutes=minute),
            'banner_suitability': 0.1,
            'role': 'strip',
            'rank': 0,
            'caption': fid,
            'storage_bucket': bucket,
            'data_protection_level': 'standard',
            **fields,
        }
        for path in storage.screen_frame_object_paths(UID, cid, fid):
            self.files[bucket, path] = fid

    def frames(self, cid):
        prefix = ('users', UID, 'conversations', cid, 'screen_frames')
        return {path[-1]: row for path, row in self.store.rows.items() if path[:-1] == prefix}

    def files_of(self, cid, bucket=BUCKET):
        return sorted(path.split('/')[-1] for name, path in self.files if name == bucket and f'/{cid}/' in path)

    def delete_by_owner(self, cid):
        self.store.rows['users', UID, 'deleted_conversations', cid] = {'conversation_id': cid}


def _pair(*fids):
    return sorted(name for fid in fids for name in (f'{fid}.jpg', f'{fid}_thumb.jpg'))


@pytest.fixture
def world(monkeypatch):
    world = _World()
    monkeypatch.setenv('BUCKET_SCREEN_FRAMES', BUCKET)
    # Every database module resolves these clients, so the real merge, task, hold and picture code runs.
    monkeypatch.setattr(_client, '_firestore_client', world.store)
    monkeypatch.setattr(_client, '_data_plane_firestore_client', world.store)
    client = MagicMock()
    client.bucket.side_effect = lambda name: _Bucket(world, name)
    monkeypatch.setattr(storage, '_get_storage_client', lambda: client)
    monkeypatch.setattr(storage, 'delete_cached_signed_url', MagicMock())

    @contextlib.contextmanager
    def gate(uid, **_):
        world.gated += 1
        legal_holds.assert_account_deletion_permitted(uid)
        yield

    def drop(_uid, cid, **_):
        prefix = ('users', UID, 'conversations', cid)
        for path in [p for p in world.store.rows if p[:4] == prefix]:
            del world.store.rows[path]

    monkeypatch.setattr(frames_merge, 'destructive_operation_gate', gate)
    # The rest of the merge cleanup is not under test.
    monkeypatch.setattr(merge, 'fence_record_audio_removal', lambda *_: world.retained)
    monkeypatch.setattr(merge, 'retraction_can_be_skipped', lambda *_a, **_k: True)
    for module, name in (
        (merge, 'MemoryService'),
        (merge, 'delete_vector'),
        (merge, 'delete_conversation_audio_files'),
        (merge, 'record_survivor_deleted'),
        (merge, '_purge_rederive_priors'),
        (merge.conversations_db, '_delete_conversation_search_index'),
        (action_items, 'get_action_items_by_conversation'),
        (action_items, 'delete_action_items_for_conversation'),
    ):
        monkeypatch.setattr(module, name, MagicMock())
    monkeypatch.setattr(merge.conversation_tombstones, 'record_deletion', lambda _uid, cid: world.delete_by_owner(cid))
    monkeypatch.setattr(merge.conversations_db, 'delete_conversation', drop)
    world.row('donor')
    world.row('merged')
    return world


def _merge():
    merge._delete_conversation_and_related_data(UID, 'donor', merged_into='merged')


def test_a_shown_picture_moves_with_its_roles_and_leaves_nothing_behind(world):
    world.frame('donor', 'a', 1, banner_suitability=0.9, moved_from_test='kept')
    world.frame('merged', 'b', 2, banner_suitability=0.5, role='banner')
    _merge()
    frames = world.frames('merged')
    assert {fid: frame['role'] for fid, frame in frames.items()} == {'a': 'banner', 'b': 'strip'}
    assert frames['a']['moved_from_test'] == 'kept' and 'moved_to' not in frames['a']
    assert world.files_of('merged') == _pair('a', 'b') and world.files_of('donor') == []
    assert world.get('donor') is None and world.store.revisions == {'merged': 1}


def test_a_note_that_shows_no_pictures_gets_none_and_they_are_deleted(world):
    world.switch_pictures_off()
    world.frame('donor', 'a')
    _merge()
    assert world.files == {} and world.frames('merged') == {} and world.copies == []


def test_the_cap_holds_and_what_it_drops_is_deleted(world):
    for index in range(5):
        world.frame('donor', f'd{index}', 10 + index)
        world.frame('merged', f'm{index}', index)
    _merge()
    kept = ('m3', 'm4', 'd0', 'd1', 'd2', 'd3', 'd4')
    assert set(world.frames('merged')) == set(kept)
    assert world.files_of('merged') == _pair(*kept) and world.files_of('donor') == []


@pytest.mark.parametrize('fail_copy_at', [1, 2, 3])
def test_an_interrupted_copy_loses_nothing_and_a_retry_finishes(world, fail_copy_at):
    world.frame('donor', 'a', 1)
    world.frame('donor', 'b', 2)
    world.fail_copy_at = fail_copy_at
    with pytest.raises(RuntimeError, match='gcs unavailable'):
        _merge()
    assert world.get('donor') and world.files_of('donor') == _pair('a', 'b') and world.frames('merged') == {}
    # Nothing names the copies, so none may stay behind.
    assert world.files_of('merged') == []
    _merge()
    assert set(world.frames('merged')) == {'a', 'b'}
    assert world.files_of('merged') == _pair('a', 'b') and world.files_of('donor') == []


def test_copies_a_killed_worker_left_go_when_the_note_no_longer_shows_pictures(world):
    world.frame('donor', 'a')
    world.files.update({(BUCKET, path): 'a' for path in storage.screen_frame_object_paths(UID, 'merged', 'a')})
    world.switch_pictures_off()
    _merge()
    assert world.files == {} and world.get('donor') is None


def test_a_picture_the_owner_deletes_during_the_copy_does_not_come_back(world):
    world.frame('donor', 'a', 1)
    world.frame('donor', 'b', 2)
    world.meanwhile = lambda: frames_merge.screen_frame_store.delete_screen_frame(UID, 'donor', 'a')
    _merge()
    assert set(world.frames('merged')) == {'b'}
    assert world.files_of('merged') == _pair('b') and world.files_of('donor') == []


def test_a_picture_the_merged_note_already_has_is_not_added_again(world):
    world.frame('merged', 'a', canonical_sha256='same')
    world.frame('donor', 'again', 1, canonical_sha256='same')
    world.frame('donor', 'other', 2, canonical_sha256='other')
    _merge()
    assert set(world.frames('merged')) == {'a', 'other'} and world.files_of('merged') == _pair('a', 'other')


def test_a_retry_after_the_move_does_not_bring_back_a_picture_the_owner_deleted(world, monkeypatch):
    world.frame('donor', 'a', 1)
    world.frame('donor', 'b', 2)
    with monkeypatch.context() as failing:
        delete = MagicMock(side_effect=RuntimeError('stopped'))
        failing.setattr(frames_merge.screen_frame_store, 'delete_conversation_screen_frames', delete)
        with pytest.raises(RuntimeError, match='stopped'):
            _merge()
    assert world.files_of('merged') == _pair('a', 'b') and world.files_of('donor') == _pair('a', 'b')
    assert frames_merge.screen_frame_store.delete_screen_frame(UID, 'merged', 'a')
    _merge()
    assert set(world.frames('merged')) == {'b'}
    assert world.files_of('merged') == _pair('b') and world.files_of('donor') == []


def test_a_legal_hold_moves_and_deletes_nothing_and_keeps_the_row(world):
    world.hold()
    world.frame('donor', 'a')
    before = deepcopy(world.store.rows)
    with pytest.raises(legal_holds.LegalHoldActive):
        _merge()
    assert world.store.rows == before and world.files_of('donor') == _pair('a') and world.copies == []


@pytest.mark.parametrize('deleted', ['donor', 'merged'])
def test_a_conversation_its_owner_deleted_gives_and_gets_no_picture(world, deleted):
    world.delete_by_owner(deleted)
    world.frame('donor', 'a')
    _merge()
    assert world.frames('merged') == {} and world.files == {}


def test_refused_storage_moves_nothing(world, monkeypatch):
    @contextlib.contextmanager
    def refused(*_):
        raise legal_holds.DestructiveOperationInProgress('account wipe')
        yield

    monkeypatch.setattr(storage, 'owner_storage_write_gate', refused)
    world.frame('donor', 'a')
    with pytest.raises(legal_holds.DestructiveOperationInProgress):
        _merge()
    assert world.frames('merged') == {} and world.files_of('donor') == _pair('a')


@pytest.mark.parametrize(
    'donor, survivor, shared',
    [
        ({'screenshot_sharing_enabled': False, 'visibility': 'shared'}, {'visibility': 'shared'}, False),
        ({'visibility': 'private'}, {'visibility': 'shared'}, False),
        ({}, {'visibility': 'public'}, False),
        ({'visibility': 'shared'}, {'visibility': 'shared', 'screenshot_sharing_enabled': False}, False),
        ({'visibility': 'shared'}, {'visibility': 'shared'}, True),
        ({'visibility': 'private'}, {'visibility': 'private'}, True),
    ],
)
def test_a_merge_never_starts_sharing_a_picture(world, donor, survivor, shared):
    world.row('donor', **donor)
    world.row('merged', **survivor)
    world.frame('donor', 'a')
    _merge()
    assert 'a' in world.frames('merged')
    assert frames_db.get_conversation_screenshot_sharing_enabled(world.get('merged')) is shared


def test_another_environments_picture_is_recorded_for_cleanup_and_never_copied(world, monkeypatch):
    record = MagicMock()
    monkeypatch.setattr(frames_db, 'record_screen_frame_cleanup', record)
    world.refused_buckets = {OTHER_BUCKET}
    world.frame('donor', 'foreign', bucket=OTHER_BUCKET)
    _merge()
    assert world.copies == [] and world.frames('merged') == {}
    record.assert_called_once_with(
        OTHER_BUCKET, UID, 'donor', 'foreign', storage.screen_frame_object_paths(UID, 'donor', 'foreign')
    )


def test_a_host_without_the_bucket_leaves_the_pictures_for_one_that_has_it(world, monkeypatch):
    monkeypatch.delenv('BUCKET_SCREEN_FRAMES')
    monkeypatch.setattr(storage, 'screen_frames_bucket', None)
    world.frame('donor', 'a')
    with pytest.raises(RuntimeError, match='no screen-frame bucket'):
        _merge()
    assert world.get('donor') and world.files_of('donor') == _pair('a')


def test_a_picture_whose_file_is_gone_does_not_block_the_merge(world):
    world.frame('donor', 'a', 1)
    world.frame('donor', 'b', 2)
    del world.files[BUCKET, f'{UID}/donor/a_thumb.jpg']
    _merge()
    assert set(world.frames('merged')) == {'b'} and world.files_of('merged') == _pair('b')
    assert world.files_of('donor') == []


def _redirect(world):
    world.row('donor', deleted=True, sync_merged_into='middle')
    world.row('middle', deleted=True, sync_merged_into='merged')


def test_a_sync_bridge_moves_pictures_to_the_live_end_of_the_redirects(world):
    _redirect(world)
    world.frame('donor', 'a')
    merge.retract_sync_bridge_source(UID, 'donor')
    assert set(world.frames('merged')) == {'a'} and world.files_of('merged') == _pair('a')
    assert world.get('donor') and world.files_of('donor') == []
    # A bridge runs beside live capture, so it never takes the exclusive account gate.
    assert world.gated == 0


@pytest.mark.parametrize('no_bucket', [False, True])
def test_a_host_that_cannot_move_pictures_still_finishes_the_bridge(world, monkeypatch, no_bucket):
    _redirect(world)
    world.frame('donor', 'a')
    counted = MagicMock()
    monkeypatch.setattr(frames_merge, 'record_fallback', counted)
    if no_bucket:
        monkeypatch.delenv('BUCKET_SCREEN_FRAMES')
    else:
        world.fail_copy_at, world.copy_error = 1, Forbidden('storage.objects.create')
    merge.retract_sync_bridge_source(UID, 'donor')
    assert set(world.frames('donor')) == {'a'} and world.files_of('donor') == _pair('a')
    assert world.files_of('merged') == [] and world.frames('merged') == {}
    counted.assert_called_once()


def test_pictures_the_note_does_not_show_need_no_bucket_on_this_host(world, monkeypatch):
    _redirect(world)
    world.switch_pictures_off()
    world.frame('donor', 'a')
    monkeypatch.delenv('BUCKET_SCREEN_FRAMES')
    merge.retract_sync_bridge_source(UID, 'donor')
    assert world.files == {} and world.frames('donor') == {}


def test_two_workers_on_one_donor_keep_the_picture(world):
    _redirect(world)
    world.frame('donor', 'a')
    world.meanwhile = lambda: merge.retract_sync_bridge_source(UID, 'donor')
    merge.retract_sync_bridge_source(UID, 'donor')
    assert set(world.frames('merged')) == {'a'} and world.files_of('merged') == _pair('a')
    assert world.files_of('donor') == []


def test_two_donors_at_once_keep_the_cap_and_one_banner(world):
    for donor, minute in (('donor', 0), ('second', 20)):
        world.row(donor, deleted=True, sync_merged_into='merged')
        for index in range(7):
            world.frame(donor, f'{donor}{index}', minute + index, banner_suitability=0.9)
    world.meanwhile = lambda: merge.retract_sync_bridge_source(UID, 'second')
    merge.retract_sync_bridge_source(UID, 'donor')
    kept = [f'second{index}' for index in range(7)]
    assert set(world.frames('merged')) == set(kept) and world.files_of('merged') == _pair(*kept)
    assert [frame['role'] for frame in world.frames('merged').values()].count('banner') == 1


def test_an_earlier_donor_of_a_merged_conversation_gives_its_pictures_too(world):
    world.row('donor', sync_merged_from=['earlier'])
    world.row('earlier', deleted=True, sync_merged_into='donor')
    world.frame('earlier', 'a')
    _merge()
    assert set(world.frames('merged')) == {'a'} and world.files_of('merged') == _pair('a')
    assert world.files_of('earlier') == [] and world.get('earlier') is None


def test_a_sync_bridge_under_a_hold_finishes_and_leaves_the_pictures_with_the_redirect(world):
    _redirect(world)
    world.hold()
    world.frame('donor', 'a')
    merge.retract_sync_bridge_source(UID, 'donor')
    assert set(world.frames('donor')) == {'a'} and world.files_of('donor') == _pair('a') and world.copies == []


def test_a_retained_donor_moves_its_pictures_too(world):
    world.retained = True
    world.frame('donor', 'a')
    _merge()
    assert world.get('donor') and set(world.frames('merged')) == {'a'} and world.files_of('donor') == []


def test_deleting_the_merged_conversation_deletes_moved_pictures_and_those_still_with_a_donor(world):
    world.frame('donor', 'a')
    _merge()
    world.row('redirect', deleted=True, sync_merged_into='merged')
    world.frame('redirect', 'left')
    world.get('merged')['sync_merged_from'] = ['redirect']
    # The delete route, in its order: its own pictures, then the row with its donors.
    frames_merge.screen_frame_store.delete_conversation_screen_frames(UID, 'merged')
    merge.delete_conversation_with_sync_sources(UID, 'merged')
    assert world.files == {} and world.get('merged') is None and world.get('redirect') is None


def test_a_rolled_back_merge_target_takes_its_own_pictures_with_it(world):
    world.frame('merged', 'late')
    world.frame('donor', 'a')
    assert merge.cleanup_failed_merge_target(UID, 'merged')
    assert world.files_of('merged') == [] and world.files_of('donor') == _pair('a')
    world.row('merged')
    world.frame('merged', 'late')
    world.hold()
    assert not merge.cleanup_failed_merge_target(UID, 'merged')
    assert world.files_of('merged') == _pair('late') and world.get('merged')
