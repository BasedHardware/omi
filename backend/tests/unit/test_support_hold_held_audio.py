"""``hold status`` and ``hold release`` cover the held audio folder in every object version."""

from argparse import Namespace
from types import SimpleNamespace

import pytest

from config.record_wal_storage import private_archive_bucket
from database.account_deletion_operational_holds import (
    OperationalStorageHoldBlocked,
    assert_no_protected_object_hold,
    legal_hold_markers,
)
from utils.support import holds

UID = 'synthetic-owner'
FOLDER = f'chunks/{UID}/cap-held/'


class Blob:
    def __init__(self, name, generation, *, hidden=False, uid=None, prior='False', operational=False, broken=False):
        self.name, self.generation, self.metageneration, self.size = name, generation, 1, 10
        self.time_deleted = 'hidden' if hidden else None
        self.custom_time, self.broken = None, broken
        self.temporary_hold = bool(uid) or operational
        self.metadata = legal_hold_markers(uid, '1', holds._now(), prior) if uid else {'kept': 'yes'}

    def patch(self, if_metageneration_match):
        assert if_metageneration_match == self.metageneration
        if self.broken:
            raise RuntimeError('synthetic')
        self.metadata = {key: value for key, value in self.metadata.items() if value is not None}


class Storage:
    def __init__(self, blobs):
        self.blobs = blobs

    def list_blobs(self, bucket, *, prefix, page_size, versions=False):
        found = self.blobs if bucket == private_archive_bucket() else []
        return iter([b for b in found if b.name.startswith(prefix) and (versions or not b.time_deleted)])


@pytest.fixture
def run(monkeypatch):
    state = {'hold': {'active': True}, 'held_deferred_deletes': {'without_armed_erasure': 0, 'capped': False}}
    order = []
    monkeypatch.setattr(holds, '_firestore_client', lambda: None)
    monkeypatch.setattr(holds, '_state', lambda client, uid: dict(state))
    monkeypatch.setattr(holds, '_assert_fence', lambda *args, **kwargs: order.append('fence'))

    def write(uid, **kwargs):
        order.append('hold')
        state['hold'] = {'active': kwargs['active']}

    monkeypatch.setattr(holds.legal_holds, 'place_legal_hold', write)

    def call(command, blobs, apply=True):
        monkeypatch.setattr(holds, '_storage_client', lambda: Storage(blobs))
        ctx = SimpleNamespace(apply=apply, ticket='1', reason='r', actor='a', agent='g')
        record = SimpleNamespace(summary={}, before_digest=None, after_digest=None)
        return command(Namespace(uid=UID), ctx, record), record.summary

    call.state, call.order = state, order
    return call


def files():
    return [
        Blob(FOLDER + 'joined.opus.enc', 1, uid=UID),
        Blob(FOLDER + 'piece.opus.enc', 2, uid=UID, hidden=True),
        Blob(FOLDER + 'piece.opus.enc', 3, uid=UID, hidden=True),
    ]


def test_release_takes_the_hold_off_current_and_hidden_versions(run):
    blobs = files()
    with pytest.raises(OperationalStorageHoldBlocked):
        assert_no_protected_object_hold(blobs[1])
    result, summary = run(holds.release, blobs)
    assert run.order == ['hold', 'fence']  # The account hold ends before any object is let go.
    assert (result['held_audio']['objects'], result['held_audio']['released']) == (3, 3)
    assert summary['held_audio_released'] == 3
    for blob in blobs:
        assert blob.temporary_hold is False
        assert_no_protected_object_hold(blob)  # An account deletion may erase it now.


def test_release_leaves_other_holds_and_other_folders_alone(run):
    first = Blob(FOLDER + 'operational-first.enc', 1, uid=UID, prior='True')
    operational = Blob(FOLDER + 'operational.enc', 2, operational=True)
    other_owner = Blob(FOLDER + 'marked-for-somebody-else.enc', 3, uid='other')
    conversation = Blob(f'chunks/{UID}/conversation/1.enc', 4, uid=UID)
    result, _ = run(holds.release, [first, operational, other_owner, conversation])
    assert result['held_audio']['released'] == 1
    assert first.temporary_hold is True and 'legal_hold_uid' not in first.metadata
    assert operational.temporary_hold and other_owner.temporary_hold and conversation.temporary_hold


def test_a_failed_file_is_reported_and_a_rerun_finishes(run):
    blobs = files()
    blobs[2].broken = True
    with pytest.raises(holds.HoldCommandError, match='1 held audio object'):
        run(holds.release, blobs)
    assert run.state['hold'] == {'active': False}
    blobs[2] = Blob(blobs[2].name, 3, uid=UID, hidden=True)
    result, _ = run(holds.release, blobs)
    assert result['held_audio']['released'] == 1 and blobs[2].temporary_hold is False


@pytest.mark.parametrize('command, key', [(holds.release, 'would_release'), (holds.status, 'legal_held')])
def test_reading_counts_hidden_versions_and_changes_nothing(run, command, key):
    blobs = files()
    result, summary = run(command, blobs, apply=False)
    assert result['held_audio']['objects'] == result['held_audio'][key] == 3
    assert all(blob.temporary_hold for blob in blobs) and run.order == []
    assert 3 in (summary.get('held_audio_marked'), summary.get('held_audio_legal_held'))


def test_an_unreadable_folder_is_reported_after_the_hold_ended(run, monkeypatch):
    pages = holds._iter_blob_pages

    def broken(client, bucket, prefix, *, page_size):
        if bucket == private_archive_bucket():
            raise OSError('synthetic')
        return pages(client, bucket, prefix, page_size=page_size)

    monkeypatch.setattr(holds, '_iter_blob_pages', broken)
    with pytest.raises(holds.HoldCommandError, match='held audio'):
        run(holds.release, files())
    assert run.state['hold'] == {'active': False}
