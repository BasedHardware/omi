"""A merge moves the donor's meeting pictures to the living conversation with its words. None is lost or orphaned."""

import contextlib
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import Forbidden, NotFound, PreconditionFailed, ServiceUnavailable

from database import (
    _client,
    action_item_refresh,
    action_items,
    batch_pipeline_purge,
    conversation_tombstones,
    legal_holds,
)
from database import screen_frames as frames_db
from models.screen_frame import ScreenFrameGround
from tests.unit.fixtures.strict_firestore_transaction import (
    StrictFirestore,
    StrictFirestoreCollection,
    StrictFirestoreDocument,
    StrictFirestoreTransaction,
)
from utils.conversations import merge_conversations as merge
from utils.observability.fallback import OMI_FALLBACK_TOTAL
from utils.other import storage
from utils.screen_frames import enforcement
from utils.screen_frames import merge as frames_merge
from utils.screen_frames import store as frame_store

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
            snapshot.reference, snapshot.id = _Document(self._database, path), path[-1]
            yield snapshot

    def list_documents(self, page_size):
        size = len(self._path) + 1
        names = {path[size - 1] for path in self._database.rows if len(path) >= size and path[: size - 1] == self._path}
        return [self.document(name) for name in sorted(names)][:page_size]

    def where(self, field=None, operator=None, values=None, filter=None):
        if filter is not None:
            if self._path[-1] == 'proactivity_items':
                assert (filter.field_path, filter.op_string) == ('source_id', '==')
                rows = self.stream()
                return SimpleNamespace(
                    stream=lambda: [doc for doc in rows if doc.to_dict()['source_id'] == filter.value]
                )
            assert (self._path, filter.field_path) == (('conversation_finalization_jobs',), 'conversation_ids')
            query = MagicMock()
            query.limit.return_value.stream = lambda **_: [
                doc for doc in self.stream() if filter.value in doc.to_dict()['conversation_ids']
            ]
            return query
        assert (self._path, field, operator) == (('screen_frame_cleanup',), 'bucket', 'in')
        query = MagicMock()
        query.limit.return_value.stream = lambda: [doc for doc in self.stream() if doc.to_dict()[field] in values]
        return query


class _Document(StrictFirestoreDocument):
    def get(self, field_paths=None, transaction=None, **kwargs):
        snapshot = super().get(transaction=transaction)
        if not field_paths or not snapshot.exists:
            return snapshot
        # As in Firestore: a live row that has none of the fields comes back as an empty one.
        row = snapshot.to_dict()
        return SimpleNamespace(exists=True, to_dict=lambda: {name: row[name] for name in field_paths if name in row})

    def collection(self, name):
        return _Collection(self._database, (*self.path, name))

    def collections(self):
        size = len(self.path) + 1
        names = {path[size - 1] for path in self._database.rows if len(path) > size and path[: size - 1] == self.path}
        return [self.collection(name) for name in sorted(names)]

    def delete(self, *args, **kwargs):
        self._database.rows.pop(self.path, None)

    def set(self, data):
        self._database.rows[self.path] = data

    def update(self, data):
        self._database.rows[self.path].update(data)


class _Transaction(StrictFirestoreTransaction):
    def set(self, ref, data, *, merge=False):
        if not merge:
            return super().set(ref, data)
        self.has_written = True
        if ref.path[-2] == 'screen_frames':
            self._database.rows.setdefault(ref.path, {}).update(deepcopy(data))
            return None
        state = data.pop('screen_frames_env_state')
        self._database.rows[ref.path].update(data)
        (key, value), revisions = next(iter(state.items())), self._database.revisions
        revisions[ref.id] = revisions.get(ref.id, 0) + value['revision'].value
        self._database.run_once('after_move')


class _Store(StrictFirestore):
    def __init__(self):
        super().__init__()
        self.revisions = {}
        # What somebody else does right before a transaction starts, and right after a move is committed.
        self.before_transaction, self.after_move = None, None

    def run_once(self, hook):
        action = getattr(self, hook)
        setattr(self, hook, None)
        if action:
            action()

    def collection(self, name):
        return _Collection(self, (name,))

    def transaction(self, **_):
        self.run_once('before_transaction')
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
        blob.exists.side_effect = lambda: (self.name, path) in self.world.files and not self.world.copies_vanish
        return blob

    def _delete(self, path):
        if self.world.before_delete and '/merged/' in path:
            before, self.world.before_delete = self.world.before_delete, None
            before()
        if self.name in self.world.refused_buckets:
            raise PermissionError('no access')
        if (self.name, path) not in self.world.files:
            raise NotFound('gone')
        del self.world.files[self.name, path]

    def copy_blob(self, blob, target, path, *, if_generation_match):
        assert if_generation_match == 0
        # Whatever stops the worker from here on, the copy is already on record. Checked by the fixture: a bridge
        # swallows what is raised here.
        if path not in self.world.recorded_paths():
            self.world.unrecorded.append(path)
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
        self.store, self.files, self.copies, self.unrecorded = _Store(), {}, [], []
        self.gated, self.retained, self.fail_copy_at, self.refused_buckets = 0, False, None, set()
        self.copy_error = RuntimeError('gcs unavailable')
        # Runs once, right after the first file is copied: what somebody else does while a move is under way.
        self.meanwhile, self.copies_vanish, self.gate_busy = None, False, False
        # The same, right before a file of the merged conversation is deleted.
        self.before_delete = None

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

    def names(self, cid):
        """A moved picture has a new id; its caption is still the id it had."""
        return {row['caption'] for row in self.frames(cid).values()}

    def files_are_those_named(self, cid):
        return self.files_of(cid) == _pair(*self.frames(cid))

    def records(self):
        return {path[-1]: row for path, row in self.store.rows.items() if path[0] == 'screen_frame_cleanup'}

    def recorded_paths(self):
        return sorted(path for row in self.records().values() for path in row['object_paths'])

    def an_hour_later(self):
        for row in self.records().values():
            row['created_at'] -= timedelta(hours=1)
            row['retry_at'] -= timedelta(hours=1)

    def delete_by_owner(self, cid, **by_merge):
        self.store.rows['users', UID, 'deleted_conversations', cid] = {'conversation_id': cid, **by_merge}

    def drop(self, cid):
        """As in Firestore: the picture docs under a deleted row stay."""
        self.store.rows.pop(('users', UID, 'conversations', cid), None)

    def merged_by_hand(self, cid, target):
        self.store.rows['conversation_finalization_jobs', f'merge-{cid}'] = {
            'kind': 'conversation_merge',
            'uid': UID,
            'conversation_ids': [cid],
            'merge_target_id': target,
            'phase': 'source_cleanup',
        }

    def undamaged(self, cid, names, *, not_shown=()):
        """These pictures, each once, with their files, and no file anywhere that nothing knows of."""
        living = [c for c in ('donor', 'merged', 'target', 'earlier') if self.get(c)]
        named = {path for c in living for fid in self.frames(c) for path in self.paths(c, fid)}
        shown = {row['id'] for row in frames_db.own_frames(self.frames(cid).values(), BUCKET)}
        for expected, are_shown in ((names, True), (not_shown, False)):
            found = [row['caption'] for fid, row in self.frames(cid).items() if (fid in shown) is are_shown]
            assert sorted(found) == sorted(expected)
        assert {path for fid in self.frames(cid) for path in self.paths(cid, fid)} <= {path for _, path in self.files}
        assert {path for _, path in self.files} <= named | set(self.recorded_paths())

    @staticmethod
    def paths(cid, fid):
        return storage.screen_frame_object_paths(UID, cid, fid)


def _pair(*fids):
    return sorted(name for fid in fids for name in (f'{fid}.jpg', f'{fid}_thumb.jpg'))


@pytest.fixture
def world(monkeypatch):
    world = _World()
    monkeypatch.setenv('BUCKET_SCREEN_FRAMES', BUCKET)
    # Every database module resolves these clients, so the real merge, hold and picture code runs.
    monkeypatch.setattr(_client, '_firestore_client', world.store)
    monkeypatch.setattr(_client, '_data_plane_firestore_client', world.store)
    client = MagicMock()
    client.bucket.side_effect = lambda name: _Bucket(world, name)
    monkeypatch.setattr(storage, '_get_storage_client', lambda: client)
    monkeypatch.setattr(storage, 'delete_cached_signed_url', MagicMock())
    monkeypatch.setattr(storage, '_screen_frame_signed_url', lambda _blob: ('https://picture', START))

    @contextlib.contextmanager
    def gate(uid, **_):
        world.gated += 1
        if world.gate_busy:
            raise legal_holds.DestructiveOperationInProgress('busy')
        legal_holds.assert_account_deletion_permitted(uid)
        yield

    monkeypatch.setattr(frames_merge, 'destructive_operation_gate', gate)
    # The rest of the merge cleanup is not under test.
    monkeypatch.setattr(merge, 'fence_record_audio_removal', lambda *_: world.retained)
    monkeypatch.setattr(merge, 'retraction_can_be_skipped', lambda *_a, **_k: True)
    for module, name in (
        (merge, '_keep_touched_tasks'),
        (batch_pipeline_purge, 'purge_batch_owner'),
        (merge, 'MemoryService'),
        (merge, 'delete_vector'),
        (merge, 'delete_conversation_audio_files'),
        (merge, 'record_survivor_deleted'),
        (merge, '_purge_rederive_priors'),
        (merge.conversations_db, '_delete_conversation_search_index'),
        (action_items, 'get_action_items_by_conversation'),
        (action_items, 'delete_action_items_for_conversation'),
        (action_item_refresh, 'undo_merge'),
    ):
        monkeypatch.setattr(module, name, MagicMock())
    world.row('donor')
    world.row('merged')
    yield world
    assert world.unrecorded == []


def _undeleted():
    labels = ('conversation_notes', 'screen_frame_deleted', 'screen_frame_cleanup_pending', 'other', 'degraded')
    return OMI_FALLBACK_TOTAL.labels(*labels)._value.get()


def _merge():
    merge._delete_conversation_and_related_data(UID, 'donor', merged_into='merged')


def _bridge():
    merge.retract_sync_bridge_source(UID, 'donor')


def _delete_by_route(cid):
    """The delete route, in its order: the conversation's own pictures, then the row with its donors."""
    frame_store.delete_conversation_screen_frames(UID, cid)
    merge.delete_conversation_with_sync_sources(UID, cid)


def test_a_shown_picture_moves_with_its_roles_and_leaves_nothing_behind(world):
    world.frame('donor', 'a', 1, banner_suitability=0.9, moved_from_test='kept')
    world.frame('merged', 'b', 2, banner_suitability=0.5, role='banner')
    _merge()
    frames = {frame['caption']: frame for frame in world.frames('merged').values()}
    assert {name: frame['role'] for name, frame in frames.items()} == {'a': 'banner', 'b': 'strip'}
    assert frames['a']['moved_from_test'] == 'kept' and 'moved_to' not in frames['a']
    assert world.files_are_those_named('merged') and world.files_of('donor') == [] and world.records() == {}
    assert world.get('donor') is None and world.store.revisions == {'merged': 1}


@pytest.mark.parametrize('bridge', [False, True])
def test_pictures_switched_off_are_moved_and_are_all_there_when_switched_on_again(world, bridge):
    world.switch_pictures_off()
    world.frame('donor', 'a', 1)
    world.frame('merged', 'b', 2)
    if bridge:
        _redirect(world)
        merge.retract_sync_bridge_source(UID, 'donor')
    else:
        _merge()
    world.undamaged('merged', ['a', 'b'])
    assert world.files_of('donor') == []


@pytest.mark.parametrize('bridge', [False, True])
@pytest.mark.parametrize('donor_is_newer', [False, True])
@pytest.mark.parametrize('each, moved', [(7, 0), (5, 2)])
def test_a_merge_over_the_cap_deletes_no_picture(world, bridge, donor_is_newer, each, moved):
    """The note keeps its own and the newest of the donor's fill the free places. The rest stay with a hidden row. A
    merge by hand deletes the row, so there they move too, and nothing shows them."""
    if bridge:
        _redirect(world)
    for index in range(each):
        world.frame('donor', f'd{index}', index + 20 * donor_is_newer)
        world.frame('merged', f'm{index}', index + 20 * (not donor_is_newer))
    (_bridge if bridge else _merge)()
    own, left_out = [f'm{index}' for index in range(each)], [f'd{index}' for index in range(each - moved)]
    shown = own + [f'd{index}' for index in range(each - moved, each)]
    world.undamaged('merged', shown, not_shown=[] if bridge else left_out)
    world.undamaged('donor', left_out if bridge else [])
    assert world.files_of('donor') == (_pair(*left_out) if bridge else []) and world.records() == {}
    assert bool(world.get('donor')) is bridge and len(world.files) == 4 * each
    # That is for good: not even a place that is free later takes them, and running it again copies nothing.
    copies = len(world.copies)
    assert frame_store.delete_screen_frame(UID, 'merged', 'm0')
    enforcement.promote_banner_after_deletion(UID, 'merged')
    frames_merge.settle_merged_screen_frames(UID, 'donor', 'merged', donor_kept=bridge)
    world.undamaged('merged', shown[1:], not_shown=[] if bridge else left_out)
    assert len(world.copies) == copies
    # The owner deletes the merged conversation: every picture and file goes, those it never showed too.
    if bridge:
        world.get('merged')['sync_merged_from'] = ['donor']
    _delete_by_route('merged')
    assert world.files == {} and world.frames('merged') == world.frames('donor') == {}


def test_a_picture_an_automatic_merge_left_out_moves_with_a_later_merge_by_hand(world):
    world.row('earlier', deleted=True, sync_merged_into='donor')
    world.row('donor', sync_merged_from=['earlier'])
    for index in range(7):
        world.frame('donor', f'd{index}', index)
    world.frame('earlier', 'left', 30)
    merge.retract_sync_bridge_source(UID, 'earlier')
    world.undamaged('earlier', ['left'])
    assert frame_store.delete_screen_frame(UID, 'donor', 'd0')
    _merge()
    # Not shown there either, although a place is free: the owner may have removed the picture that held it.
    world.undamaged('merged', [f'd{index}' for index in range(1, 7)], not_shown=['left'])
    # The same once more, now that it is the merged conversation's own. It is the newest, and still takes no place.
    world.row('target')
    world.frame('target', 't')
    merge._delete_conversation_and_related_data(UID, 'merged', merged_into='target')
    world.undamaged('target', ['t', *(f'd{index}' for index in range(1, 7))], not_shown=['left'])
    # The marks that left it with the first row did not come along.
    assert not any('moved_to' in frame for frame in world.frames('target').values())
    _delete_by_route('target')
    assert world.files == {} and world.frames('target') == {}


def test_a_picture_that_is_not_shown_takes_no_place_and_goes_when_the_owner_deletes_all(world):
    for index in range(6):
        world.frame('merged', f'm{index}', index, banner_suitability=0.5 if index == 0 else 0.1)
    world.frame('merged', 'hidden', 30, not_shown=True, banner_suitability=0.9)
    world.frame('donor', 'd', 20)
    _merge()
    world.undamaged('merged', [f'm{index}' for index in range(6)] + ['d'], not_shown=['hidden'])
    answer = enforcement.build_frame_set_response(UID, 'merged')
    assert answer.banner and answer.banner.caption == 'm0'
    assert [frame.caption for frame in answer.strip] == ['m1', 'm2', 'm3', 'm4', 'm5', 'd']
    frame_store.delete_conversation_screen_frames(UID, 'merged')
    assert world.files == {} and world.frames('merged') == {}


def test_a_note_keeps_its_pictures_that_are_not_shown_when_it_is_absorbed_itself(world):
    _redirect(world)
    world.frame('donor', 'a')
    world.frame('donor', 'hidden', not_shown=True)
    _bridge()
    world.undamaged('merged', ['a'])
    world.undamaged('donor', [], not_shown=['hidden'])
    assert len(world.copies) == 2


def test_a_conversations_own_pictures_go_before_those_of_an_earlier_donor(world):
    world.row('donor', sync_merged_from=['earlier'])
    world.row('earlier', deleted=True, sync_merged_into='donor')
    world.frame('earlier', 'newer', 30)
    for index in range(7):
        world.frame('donor', f'd{index}', index)
    _merge()
    world.undamaged('merged', [f'd{index}' for index in range(7)], not_shown=['newer'])
    assert world.files_of('earlier') == [] and world.get('earlier') is None


def _upload(world, fid, digest):
    for path in world.paths('merged', fid):
        world.files[BUCKET, path] = fid
    return enforcement.NewPersistedFrame(
        frame_id=fid,
        captured_at=START + timedelta(minutes=30),
        caption=fid,
        labels=[],
        source_badge=None,
        banner_suitability=0.1,
        width=8,
        height=6,
        canonical_sha256=digest,
        ground=ScreenFrameGround(stops=['#111111', '#222222'], is_neutral=True),
    )


@pytest.mark.parametrize('mixed', [True, False])
def test_offering_the_same_pictures_after_a_merge_keeps_every_original_once(world, mixed):
    world.store.rows['users', UID] = {'data_protection_level': 'standard'}
    shown, hidden = [f'a{i}' for i in range(7)], [f'b{i}' for i in range(7)]
    for i in range(7):
        world.frame('merged', shown[i], i, canonical_sha256=shown[i])
        world.frame('donor', hidden[i], i + 10, canonical_sha256=hidden[i], role='banner')
    _merge()
    before = dict(world.files)
    offered = shown[::2] + hidden[::2] if mixed else hidden
    uploads = [_upload(world, f'new-{name}', name) for name in offered]
    assert not enforcement.persist_enforced_frames(UID, 'merged', 7, uploads)
    world.undamaged('merged', shown, not_shown=hidden)
    assert world.files == before
    assert all(f['role'] == 'strip' for f in world.frames('merged').values() if f.get('not_shown'))


def test_only_hidden_pictures_in_this_bucket_block_a_new_upload(world):
    world.store.rows['users', UID] = {'data_protection_level': 'standard'}
    world.frame('merged', 'here', not_shown=True, canonical_sha256='here')
    world.frame('merged', 'elsewhere', bucket=OTHER_BUCKET, not_shown=True, canonical_sha256='elsewhere')
    uploads = [_upload(world, 'repeat', 'here'), _upload(world, 'fresh', 'elsewhere')]
    assert enforcement.persist_enforced_frames(UID, 'merged', 7, uploads)
    assert world.files_of('merged') == _pair('fresh', 'here')
    assert world.files_of('merged', OTHER_BUCKET) == _pair('elsewhere')
    assert set(world.frames('merged')) == {'fresh', 'here', 'elsewhere'}


def test_an_upload_that_read_the_note_before_a_merge_leaves_every_picture_with_its_files(world):
    for index in range(5):
        world.frame('merged', f'm{index}', index)
    for index in range(3):
        world.frame('donor', f'd{index}', 10 + index)
    upload = _upload(world, 'up', 'up')
    world.store.rows['users', UID] = {'data_protection_level': 'standard'}
    world.store.before_transaction = _merge
    assert enforcement.persist_enforced_frames(UID, 'merged', 7, [upload])
    assert world.get('donor') is None
    world.undamaged('merged', ['m0', 'm1', 'm2', 'm3', 'm4', 'd1', 'd2', 'up'], not_shown=['d0'])


@pytest.mark.parametrize('fail_copy_at', [1, 2, 3])
def test_an_interrupted_copy_loses_nothing_and_a_retry_finishes(world, fail_copy_at):
    world.frame('donor', 'a', 1)
    world.frame('donor', 'b', 2)
    world.fail_copy_at = fail_copy_at
    with pytest.raises(RuntimeError, match='gcs unavailable'):
        _merge()
    assert world.get('donor') and world.files_of('donor') == _pair('a', 'b') and world.frames('merged') == {}
    _merge()
    assert world.names('merged') == {'a', 'b'} and world.files_of('donor') == []
    # Only the drain takes what the stopped attempt copied, and only once no worker can still commit it.
    assert frame_store.drain_screen_frame_cleanups() == 0
    world.an_hour_later()
    assert frame_store.drain_screen_frame_cleanups() == fail_copy_at // 2 + fail_copy_at % 2
    assert world.files_are_those_named('merged') and world.records() == {}


def test_a_copy_the_drain_may_be_deleting_is_not_committed(world):
    world.frame('donor', 'a')
    world.meanwhile = world.an_hour_later
    with pytest.raises(RuntimeError, match='waited too long'):
        _merge()
    assert world.frames('merged') == {} and world.files_of('donor') == _pair('a')
    _merge()
    assert world.names('merged') == {'a'}


def test_a_picture_the_owner_deletes_during_the_copy_does_not_come_back(world):
    world.frame('donor', 'a', 1)
    world.frame('donor', 'b', 2)
    world.meanwhile = lambda: frame_store.delete_screen_frame(UID, 'donor', 'a')
    _merge()
    assert world.names('merged') == {'b'}
    assert world.files_are_those_named('merged') and world.files_of('donor') == []


def test_a_picture_the_merged_note_already_has_is_not_added_again(world):
    world.frame('merged', 'a', canonical_sha256='same')
    world.frame('donor', 'again', 1, canonical_sha256='same')
    world.frame('donor', 'other', 2, canonical_sha256='other')
    _merge()
    world.undamaged('merged', ['a', 'other'])
    assert frame_store.delete_screen_frame(UID, 'merged', 'a')
    world.undamaged('merged', ['other'])
    assert len(world.files) == 2 and not world.records()


def test_a_bridge_honours_a_decision_another_worker_made_during_the_copy(world):
    _redirect(world)
    world.frame('donor', 'held')
    world.meanwhile = lambda: world.frames('donor')['held'].update(moved_to='merged', moved_as=None)
    _bridge()
    world.undamaged('merged', [])
    world.undamaged('donor', ['held'])
    assert not world.records()


def test_a_hidden_picture_is_not_copied_again_by_a_later_merge(world):
    world.frame('merged', 'hidden', canonical_sha256='same', not_shown=True)
    world.frame('donor', 'again', canonical_sha256='same')
    _merge()
    world.undamaged('merged', [], not_shown=['hidden'])
    assert len(world.files) == 2 and not world.records()


def test_duplicates_from_one_donor_leave_only_one_copy_when_the_note_has_one_free_place(world):
    for i in range(6):
        world.frame('merged', f'm{i}', i)
    world.frame('donor', 'first', 1, canonical_sha256='same')
    world.frame('donor', 'last', 2, canonical_sha256='same')
    _merge()
    world.undamaged('merged', [*(f'm{i}' for i in range(6)), 'last'])
    assert len(world.files) == 14 and not world.records()


def test_a_picture_both_full_notes_have_does_not_vanish(world):
    for index in range(7):
        world.frame('merged', f'm{index}', index, canonical_sha256=f'm{index}')
    world.frame('donor', 'again', 20, canonical_sha256='m0')
    world.frame('donor', 'other', 21, canonical_sha256='other')
    _merge()
    world.undamaged('merged', [f'm{index}' for index in range(7)], not_shown=['other'])


def test_a_retry_after_the_move_does_not_bring_back_a_picture_the_owner_deleted(world, monkeypatch):
    world.frame('donor', 'a', 1)
    world.frame('donor', 'b', 2)
    with monkeypatch.context() as failing:
        delete = MagicMock(side_effect=RuntimeError('stopped'))
        failing.setattr(frame_store, 'delete_conversation_screen_frames', delete)
        with pytest.raises(RuntimeError, match='stopped'):
            _merge()
    assert world.names('merged') == {'a', 'b'} and world.files_of('donor') == _pair('a', 'b')
    assert frame_store.delete_screen_frame(UID, 'merged', world.frames('donor')['a']['moved_as'])
    _merge()
    assert world.names('merged') == {'b'}
    assert world.files_are_those_named('merged') and world.files_of('donor') == []


def test_a_retry_does_not_show_a_left_out_picture_in_the_place_of_a_deleted_one(world):
    for index in range(7):
        world.frame('merged', f'm{index}', 10 + index)
    world.frame('donor', 'too_old')
    world.gate_busy = True
    with pytest.raises(legal_holds.DestructiveOperationInProgress):
        _merge()
    world.gate_busy = False
    assert frame_store.delete_screen_frame(UID, 'merged', 'm3')
    _merge()
    world.undamaged('merged', [f'm{index}' for index in range(7) if index != 3], not_shown=['too_old'])
    assert world.frames('donor') == {} and world.get('donor') is None


def test_a_source_stays_while_the_note_names_a_copy_that_is_not_there(world):
    world.frame('donor', 'a')
    world.copies_vanish = True
    with pytest.raises(RuntimeError, match='its source stays'):
        _merge()
    assert world.files_of('donor') == _pair('a') and world.get('donor')


def test_a_manual_merge_finishes_when_storage_refuses_to_delete_and_the_drain_retries(world):
    counted = _undeleted()
    world.frame('donor', 'a', 1)
    world.frame('donor', 'b', 2)
    world.refused_buckets = {BUCKET}
    _merge()
    assert world.get('donor') is None and world.frames('donor') == {}
    left = {('donor', 'a'), ('donor', 'b')}
    assert {(row['conversation_id'], row['frame_id']) for row in world.records().values()} == left
    assert _undeleted() - counted == 2
    # Still refused: counted again, and not tried again at once, so it does not hold up the others.
    assert frame_store.drain_screen_frame_cleanups() == 0 and _undeleted() - counted == 4
    world.refused_buckets = set()
    assert frame_store.drain_screen_frame_cleanups() == 0
    world.an_hour_later()
    assert frame_store.drain_screen_frame_cleanups() == len(left)
    assert world.records() == {} and world.files_of('donor') == [] and world.files_are_those_named('merged')


def test_a_drain_leaves_a_held_accounts_files(world):
    world.frame('donor', 'a')
    world.refused_buckets = {BUCKET}
    _merge()
    world.refused_buckets = set()
    world.hold()
    assert frame_store.drain_screen_frame_cleanups() == 0
    assert world.files_of('donor') == _pair('a') and len(world.records()) == 1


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
    # One that an earlier try left there for want of a place goes too: its owner deleted the words.
    world.frame('donor', 'stayed', moved_to='merged', moved_as=None)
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
    assert world.names('merged') == {'a'}
    assert frames_db.get_conversation_screenshot_sharing_enabled(world.get('merged')) is shared


def test_a_bridge_leaves_another_environments_picture_with_the_hidden_row(world):
    _redirect(world)
    world.refused_buckets = {OTHER_BUCKET}
    world.frame('donor', 'foreign', bucket=OTHER_BUCKET)
    _bridge()
    assert world.names('donor') == {'foreign'} and world.copies == []
    world.frame('donor', 'a')
    _bridge()
    assert world.names('donor') == {'foreign'} and world.names('merged') == {'a'} and world.records() == {}
    assert world.files_of('donor', OTHER_BUCKET) == _pair('foreign')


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
    assert world.names('merged') == {'b'} and world.files_are_those_named('merged')
    assert world.files_of('donor') == [] and world.records() == {}


def _redirect(world):
    world.row('donor', deleted=True, sync_merged_into='middle')
    world.row('middle', deleted=True, sync_merged_into='merged')


def test_a_sync_bridge_moves_pictures_to_the_live_end_of_the_redirects(world):
    _redirect(world)
    world.frame('donor', 'a')
    merge.retract_sync_bridge_source(UID, 'donor')
    assert world.names('merged') == {'a'} and world.files_are_those_named('merged')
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


@pytest.mark.parametrize('blocked_by', ['account gate', ServiceUnavailable('try again'), OSError('connection lost')])
def test_a_short_block_leaves_the_bridge_owing_only_its_pictures(world, monkeypatch, blocked_by):
    _redirect(world)
    world.frame('donor', 'a')
    with monkeypatch.context() as blocked:
        if blocked_by == 'account gate':
            busy = MagicMock(side_effect=legal_holds.DestructiveOperationInProgress('busy'))
            blocked.setattr(storage, 'owner_storage_write_gate', busy)
        else:
            world.fail_copy_at, world.copy_error = 1, blocked_by
        # Both bridges leave a donor owed for this error instead of marking it clean.
        with pytest.raises(frames_db.ScreenFrameMovePending):
            merge.retract_sync_bridge_source(UID, 'donor')
    merge.delete_vector.assert_called_once()
    assert world.files_of('donor') == _pair('a')
    merge.retract_sync_bridge_source(UID, 'donor')
    world.undamaged('merged', ['a'])
    assert world.files_of('donor') == []


@pytest.mark.parametrize('first_fails', [False, True])
def test_two_workers_on_one_donor_keep_the_pictures(world, first_fails):
    _redirect(world)
    world.frame('donor', 'a', 1)
    world.frame('donor', 'b', 2)

    def other_worker():
        if first_fails:
            # It stops after its own first picture and cleans up while this one is still copying.
            world.fail_copy_at = len(world.copies) + 3
        merge.retract_sync_bridge_source(UID, 'donor')

    world.meanwhile = other_worker
    merge.retract_sync_bridge_source(UID, 'donor')
    assert world.names('merged') == {'a', 'b'} and world.files_of('donor') == []
    world.an_hour_later()
    frame_store.drain_screen_frame_cleanups()
    assert world.files_are_those_named('merged') and world.records() == {}


def test_a_worker_that_fails_never_deletes_the_file_another_worker_committed(world):
    _redirect(world)
    world.frame('donor', 'a', 1)
    world.frame('donor', 'b', 2)
    # The first worker copies one picture and fails on the next. The second one commits both while the first cleans up.
    world.fail_copy_at = 3
    world.before_delete = lambda: merge.retract_sync_bridge_source(UID, 'donor')
    merge.retract_sync_bridge_source(UID, 'donor')
    merge.retract_sync_bridge_source(UID, 'donor')
    assert world.names('merged') == {'a', 'b'} and world.files_of('donor') == []
    assert set(_pair(*world.frames('merged'))) <= set(world.files_of('merged'))


def test_deleting_the_merged_conversation_during_a_move_leaves_no_copy_without_a_record(world):
    _redirect(world)
    world.frame('donor', 'a')

    def owner_deletes_it():
        world.delete_by_owner('merged')
        world.refused_buckets = {BUCKET}

    world.meanwhile = owner_deletes_it
    merge.retract_sync_bridge_source(UID, 'donor')
    # The owner deletion reaches the original too. Both file pairs are owed while storage refuses deletes.
    assert world.files_of('donor') == _pair('a') and len(world.files_of('merged')) == 2
    assert sorted(path for _bucket, path in world.files) == world.recorded_paths()
    assert world.frames('merged') == world.frames('donor') == {}
    world.refused_buckets = set()
    world.an_hour_later()
    assert frame_store.drain_screen_frame_cleanups() == 2 and not world.files


def test_two_donors_at_once_keep_the_cap_and_one_banner(world):
    for donor, minute in (('donor', 0), ('second', 20)):
        world.row(donor, deleted=True, sync_merged_into='merged')
        for index in range(7):
            world.frame(donor, f'{donor}{index}', minute + index, banner_suitability=0.9)
    world.meanwhile = lambda: merge.retract_sync_bridge_source(UID, 'second')
    merge.retract_sync_bridge_source(UID, 'donor')
    world.undamaged('merged', [f'second{index}' for index in range(7)])
    assert world.names('donor') == {f'donor{index}' for index in range(7)}
    assert world.files_of('donor') == _pair(*world.names('donor'))
    assert [frame['role'] for frame in world.frames('merged').values()].count('banner') == 1


def test_an_earlier_donor_of_a_merged_conversation_gives_its_pictures_too(world):
    world.row('donor', sync_merged_from=['earlier'])
    world.row('earlier', deleted=True, sync_merged_into='donor')
    world.frame('earlier', 'a')
    _merge()
    assert world.names('merged') == {'a'} and world.files_are_those_named('merged')
    assert world.files_of('earlier') == [] and world.get('earlier') is None
    # The merge's own deletion record says so: the owner deleted nothing.
    assert conversation_tombstones.deletion_record(UID, 'earlier')['sync_merged_into'] == 'merged'


def test_a_sync_bridge_under_a_hold_finishes_and_leaves_the_pictures_with_the_redirect(world):
    _redirect(world)
    world.hold()
    world.frame('donor', 'a')
    merge.retract_sync_bridge_source(UID, 'donor')
    assert set(world.frames('donor')) == {'a'} and world.files_of('donor') == _pair('a') and world.copies == []


def test_a_hold_placed_right_after_the_move_keeps_a_bridges_source(world):
    _redirect(world)
    world.frame('donor', 'a')
    world.store.after_move = world.hold
    _bridge()
    world.undamaged('merged', ['a'])
    world.undamaged('donor', ['a'])
    del world.store.rows['legal_holds', UID]
    _bridge()
    world.undamaged('merged', ['a'])
    assert world.frames('donor') == {} and world.files_of('donor') == []


def test_a_retained_donor_moves_its_pictures_too(world):
    world.retained = True
    world.frame('donor', 'a')
    _merge()
    assert world.get('donor') and world.names('merged') == {'a'} and world.files_of('donor') == []


def test_deleting_the_merged_conversation_deletes_moved_pictures_and_those_still_with_a_donor(world):
    world.frame('donor', 'a')
    _merge()
    world.row('redirect', deleted=True, sync_merged_into='merged')
    world.frame('redirect', 'left')
    world.frame('redirect', 'stayed', moved_to='merged', moved_as=None)
    world.get('merged')['sync_merged_from'] = ['redirect']
    _delete_by_route('merged')
    assert world.files == {} and world.get('merged') is None and world.get('redirect') is None


def test_a_rolled_back_merge_target_takes_its_own_pictures_with_it(world):
    world.frame('merged', 'late')
    world.frame('donor', 'a')
    assert merge.cleanup_failed_merge_target(UID, 'merged', ['donor'])
    assert world.files_of('merged') == [] and world.files_of('donor') == _pair('a')
    world.row('merged')
    world.frame('merged', 'late')
    world.hold()
    assert not merge.cleanup_failed_merge_target(UID, 'merged', ['donor'])
    assert world.files_of('merged') == _pair('late') and world.get('merged')


def test_a_rollback_finishes_when_storage_refuses_to_delete_a_picture(world):
    world.frame('merged', 'late')
    world.refused_buckets = {BUCKET}
    assert merge.cleanup_failed_merge_target(UID, 'merged', ['donor'])
    assert world.get('merged') is None and world.frames('merged') == {}
    assert world.recorded_paths() == storage.screen_frame_object_paths(UID, 'merged', 'late')
    world.refused_buckets = set()
    assert frame_store.drain_screen_frame_cleanups() == 1 and world.files == {}


def test_another_owners_merge_job_cannot_redirect_pictures(world):
    world.row('target')
    world.merged_by_hand('merged', 'target')
    world.store.rows['conversation_finalization_jobs', 'merge-merged']['uid'] = 'other'
    world.drop('merged')
    world.frame('donor', 'a')
    with pytest.raises(RuntimeError, match='no living conversation'):
        _merge()
    world.undamaged('donor', ['a'])
    assert not world.frames('target')


def _absorbed(world):
    world.get('merged').update(deleted=True, sync_merged_into='target')


def _merged_by_hand(world):
    # Its row is still there and not marked deleted; only the receipt says that its words are gone.
    world.get('merged').update(transcript_corrections_moved_to='target')


def _merged_by_hand_and_gone(world):
    world.merged_by_hand('merged', 'target')
    world.drop('merged')


def _absorbed_and_then_merged_by_hand(world):
    world.delete_by_owner('merged', sync_merged_into='target')
    world.drop('merged')


MERGED_AWAY = [_absorbed, _merged_by_hand, _merged_by_hand_and_gone, _absorbed_and_then_merged_by_hand]


@pytest.mark.parametrize('merged_away', MERGED_AWAY)
def test_pictures_follow_a_conversation_that_is_itself_merged_away_during_the_copy(world, merged_away):
    world.row('target')
    world.frame('donor', 'a', 1)
    world.frame('donor', 'b', 2)
    world.meanwhile = lambda: merged_away(world)
    _merge()
    world.undamaged('target', ['a', 'b'])
    assert world.get('donor') is None and world.files_of('donor') == [] and world.files_of('merged') == []


@pytest.mark.parametrize('undone_merge', [False, True])
def test_a_source_stays_when_nothing_says_where_its_words_went(world, undone_merge):
    world.frame('donor', 'a')
    if undone_merge:
        world.row('target')
        world.merged_by_hand('merged', 'target')
        world.store.rows['conversation_finalization_jobs', 'merge-merged']['phase'] = 'rolled_back'
    world.meanwhile = lambda: world.drop('merged')
    with pytest.raises(RuntimeError, match='no living conversation'):
        _merge()
    assert world.get('donor') and world.names('donor') == {'a'} and world.files_of('donor') == _pair('a')


@pytest.mark.parametrize('bridge', [False, True])
def test_deleting_the_last_card_reaches_pictures_of_an_earlier_marked_donor(world, bridge):
    world.frame('donor', 'a')
    world.frame('donor', 'hidden', not_shown=True)
    world.frame('donor', 'stayed', moved_to='middle', moved_as=None)
    world.delete_by_owner('donor', sync_merged_into='middle')
    world.row('middle', deleted=True, sync_merged_into='later')
    world.delete_by_owner('later', sync_merged_into='last')
    world.delete_by_owner('last')
    # The original worker still has an old target. Only the stored chain leads to the owner's deletion.
    (_bridge if bridge else _merge)()
    assert not world.frames('donor') and not world.files and not world.copies


def test_a_terminal_owner_deletion_does_not_override_a_hold_or_touch_another_bucket_on_a_bridge(world):
    world.frame('donor', 'held', not_shown=True)
    world.frame('donor', 'foreign', bucket=OTHER_BUCKET)
    world.delete_by_owner('donor', sync_merged_into='last')
    world.delete_by_owner('last')
    world.hold()
    _bridge()
    assert len(world.files) == 4 and world.names('donor') == {'held', 'foreign'}
    del world.store.rows['legal_holds', UID]
    _bridge()
    assert world.files_of('donor') == [] and world.files_of('donor', OTHER_BUCKET) == _pair('foreign')
    assert world.names('donor') == {'foreign'} and not world.records()


@pytest.mark.parametrize('next_id', ['missing', 'donor', 'other/account', '', None, False])
def test_an_unproven_donor_chain_never_inherits_a_stale_targets_deletion(world, next_id):
    world.frame('donor', 'a')
    world.delete_by_owner('merged')
    world.delete_by_owner('donor', sync_merged_into='middle')
    world.delete_by_owner('middle', sync_merged_into=next_id)
    world.store.rows['users', 'someone-else', 'deleted_conversations', 'missing'] = {'conversation_id': 'missing'}
    with pytest.raises(RuntimeError, match='no living conversation'):
        _merge()
    world.undamaged('donor', ['a'])
    assert not world.copies


def test_overlong_merge_history_does_not_establish_an_owner_deletion(world):
    world.frame('donor', 'a')
    world.delete_by_owner('merged')
    world.delete_by_owner('donor', sync_merged_into='0')
    for i in range(40):
        world.delete_by_owner(str(i), sync_merged_into=str(i + 1))
    world.delete_by_owner('40')
    with pytest.raises(RuntimeError, match='no living conversation'):
        _merge()
    world.undamaged('donor', ['a'])


def test_the_owners_deletion_of_the_later_conversation_deletes_the_pictures_too(world):
    world.frame('donor', 'a')
    world.merged_by_hand('merged', 'target')
    world.drop('merged')
    world.delete_by_owner('target')
    _merge()
    assert world.files == {} and world.get('donor') is None


@pytest.mark.parametrize('how', ['upload', 'bridge'])
def test_a_picture_that_reaches_the_source_during_the_merge_is_moved_too(world, how):
    world.frame('donor', 'a', 1)
    world.row('other', deleted=True, sync_merged_into='donor')

    def arrives():
        if how == 'upload':
            world.frame('donor', 'late', 2)
        else:
            world.frame('other', 'late', 2)
            merge.retract_sync_bridge_source(UID, 'other')
            assert world.names('donor') == {'a', 'late'}

    world.meanwhile = arrives
    _merge()
    world.undamaged('merged', ['a', 'late'])
    assert world.files_of('donor') == [] and world.files_of('other') == []


def test_a_source_whose_words_have_moved_takes_no_more_pictures(world):
    world.get('donor')['transcript_corrections_moved_to'] = 'merged'
    assert not frames_db.store_conversation_screen_frames(UID, 'donor', [{'id': 'late'}])
    assert world.frames('donor') == {}
    world.row('other', deleted=True, sync_merged_into='donor')
    world.frame('other', 'a')
    merge.retract_sync_bridge_source(UID, 'other')
    world.undamaged('merged', ['a'])


def test_a_hold_placed_during_the_copy_changes_no_conversation(world):
    for index in range(6):
        world.frame('merged', f'm{index}', index)
    world.frame('donor', 'a', 10)
    world.meanwhile = world.hold
    with pytest.raises(legal_holds.LegalHoldActive):
        _merge()
    assert world.names('merged') == {f'm{index}' for index in range(6)} and world.names('donor') == {'a'}


def test_a_picture_another_worker_has_committed_is_not_added_a_second_time(world, monkeypatch):
    world.frame('donor', 'a')

    def other_worker_stops_after_its_commit():
        with monkeypatch.context() as stopping:
            stopping.setattr(frame_store, 'delete_conversation_screen_frames', MagicMock(side_effect=RuntimeError))
            with pytest.raises(RuntimeError):
                _merge()

    world.meanwhile = other_worker_stops_after_its_commit
    _merge()
    world.undamaged('merged', ['a'])
    assert world.files_are_those_named('merged')


class _Stopped(BaseException):
    pass


@pytest.mark.parametrize('bridge', [False, True])
def test_one_retry_finishes_a_merge_that_stopped_at_any_step(monkeypatch, request, bridge):
    steps = [
        (frames_db, 'record_screen_frame_cleanup'),
        (frames_db, 'move_conversation_screen_frames'),
        (frames_db, 'get_screen_frame_cleanup'),
        (frames_db, 'delete_screen_frame_cleanup'),
        (frames_db, 'delete_conversation_screen_frame_doc'),
        (storage, 'delete_screen_frame_blobs'),
        (frames_merge, '_assert_moved_files_exist'),
    ]
    at, stop_at = 0, None

    def stopping(real):
        def call(*args, **kwargs):
            nonlocal at
            result = None
            for after in (False, True):
                at += 1
                if at == stop_at:
                    raise _Stopped
                result = result if after else real(*args, **kwargs)
            return result

        return call

    world = request.getfixturevalue('world')
    for module, name in steps:
        monkeypatch.setattr(module, name, stopping(getattr(module, name)))
    fresh = deepcopy(world.store.rows)
    settle = lambda: frames_merge.settle_merged_screen_frames(UID, 'donor', 'merged', donor_kept=bridge)
    for step in range(1, 200):
        world.store.rows.clear()
        world.store.rows.update(deepcopy(fresh))
        world.files.clear()
        for index in range(6):
            world.frame('merged', f'm{index}', index)
        for index in range(3):
            world.frame('donor', f'd{index}', 10 + index)
        at, stop_at = 0, step
        try:
            settle()
            break
        except _Stopped:
            stop_at = None
        settle()
        left_out = ['d0', 'd1']
        world.undamaged('merged', [*(f'm{i}' for i in range(6)), 'd2'], not_shown=[] if bridge else left_out)
        world.undamaged('donor', left_out if bridge else [])
    assert 20 < step < 199
