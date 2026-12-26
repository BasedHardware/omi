"""A merge that stops while it copies leaves copies under an ID that never becomes a recording. Nothing else changes."""

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from google.api_core.exceptions import ServiceUnavailable
from google.cloud import firestore

from database import action_item_refresh, action_items, conversation_merge_jobs as jobs, review_overlay_merge
from database.review_overlay_merge import transfer as transferred
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_audio_durable_outbox import remote  # noqa: F401 (fixture)
from tests.unit.test_merge_carries_raw_audio import (  # noqa: F401 (checksums is a fixture)
    checksums,
    heard,
    kept,
    noise,
    played,
    raw,
    wipe,
)
from tests.unit.test_merge_keeps_skipped_audio import START, UID, world  # noqa: F401 (fixture)
from utils import cloud_tasks
from utils.batch_pipeline import record_orphan_repair
from utils.conversations import merge_conversations as merge
from utils.conversations.merge_conversations_job import reconcile
from utils.other import storage


class Recordings:
    """Two recordings with hidden raw audio, and the real merge job."""

    def __init__(self, bucket, monkeypatch):
        self.bucket, self.monkeypatch = bucket, monkeypatch
        self.clock = datetime.now(timezone.utc)  # The transfer reads the real clock.
        monkeypatch.setattr(jobs, '_now', lambda: self.clock)
        self.rows = StrictFirestore({('users', UID, 'conversations', cid): {'status': 'completed'} for cid in 'ab'})
        for cid, start, sound in (('a', START, noise[:3]), ('b', START + 10, noise[3:])):
            raw(bucket, start, sound[0] + sound[1], cid)
            played(start + 1, sound[2], cid)
        self.originals = self.stored()
        self.sound = heard('a')

    def stop_while_copying(self):
        self.job = self.admit()
        with self.monkeypatch.context() as patch:
            patch.setattr(merge.conversations_db, 'create_audio_files_from_chunks', MagicMock(side_effect=OSError))
            assert self.merge(self.job) is False
        self.copies = self.stored(self.target)
        assert {name.split('/')[0] for name in self.copies} == {'chunks', 'audio-outbox'}
        return self

    def admit(self):
        job = jobs.admit(UID, ['a', 'b'], False, firestore_client=self.rows)
        assert jobs.claim(job['job_id'], firestore_client=self.rows)['lease_epoch'] == 1
        return job

    def merge(self, job):
        return merge.perform_merge_async(
            UID,
            ['a', 'b'],
            reprocess=False,
            merge_job_id=job['job_id'],
            merge_lease_epoch=1,
            merge_target_id=job['merge_target_id'],
        )

    @property
    def target(self):
        return self.job['merge_target_id']

    def stored(self, cid=None):
        return {b.name: b.data for b in self.bucket.list_blobs('') if cid is None or b.name.split('/')[2] == cid}

    def statuses(self):
        return {self.rows.rows[('users', UID, 'conversations', cid)]['status'] for cid in 'ab'}

    def recover(self):
        self.clock += jobs.LEASE + timedelta(seconds=1)
        result = reconcile(self.job['job_id'], firestore_client=self.rows)
        for row in self.rows.rows.values():  # The fake stores a deleted field as its marker.
            for key in [key for key, value in row.items() if value is firestore.DELETE_FIELD]:
                del row[key]
        return result


@pytest.fixture
def stopped(world, monkeypatch):
    """The worker stopped after every copy and before the merged row."""
    return Recordings(world, monkeypatch).stop_while_copying()


@pytest.fixture
def lost_reply(world, monkeypatch):
    """The transfer commits, then its reply is lost."""
    recordings = Recordings(world, monkeypatch)
    rows = recordings.rows.rows

    def create(uid, row):
        rows[('users', uid, 'conversations', row['id'])] = dict(row)

    def transfer(*args, **kwargs):
        assert transferred(*args, **kwargs) is True
        recordings.target_id = args[2]
        raise ServiceUnavailable('the reply was lost')

    monkeypatch.setattr(merge, 'firestore_db', recordings.rows)
    monkeypatch.setattr(merge.lifecycle_service, 'create_processing_conversation', create)
    monkeypatch.setattr(review_overlay_merge, 'transfer', transfer)
    return recordings


def test_every_original_is_back_and_readable(stopped):
    assert stopped.recover() == 'rolled_back'
    assert stopped.statuses() == {'completed'}
    assert stopped.stored() == {**stopped.originals, **stopped.copies}
    assert heard('a') == stopped.sound and kept(stopped.bucket, 'a') == [noise[0] + noise[1]]


def test_a_new_merge_succeeds_beside_the_copies(stopped):
    assert stopped.recover() == 'rolled_back'
    first, first_id = stopped.job, stopped.target
    stopped.job = stopped.admit()
    assert stopped.target != first_id
    assert stopped.merge(stopped.job) is True
    assert len(stopped.stored(stopped.target)) == len(stopped.copies)
    assert stopped.stored(first_id) == stopped.copies
    # The closed job never runs again.
    assert jobs.claim(first['job_id'], firestore_client=stopped.rows) is None


def test_a_repeat_under_the_same_id_changes_no_copy(stopped):
    assert stopped.merge(stopped.job) is True
    assert stopped.stored(stopped.target) == stopped.copies


def test_no_job_or_listing_meets_the_copies(stopped):
    """Playback, transcription, repair and billing all start from a recording's row or its record job."""
    assert stopped.recover() == 'rolled_back'
    assert ('users', UID, 'conversations', stopped.target) not in stopped.rows.rows
    assert [path for path in stopped.rows.rows if stopped.target in path] == []
    assert record_orphan_repair.candidate_refusal({}, stopped.clock) == 'not_candidate'
    assert heard('a') == stopped.sound


def test_a_commit_whose_reply_is_lost_is_never_rolled_back(lost_reply, monkeypatch):
    """The transfer seals the job in the same commit. Recovery then finishes the merge instead of undoing it."""
    requeued = MagicMock()
    monkeypatch.setattr(cloud_tasks, 'enqueue_listen_finalization_job', requeued)
    lost_reply.job = lost_reply.admit()
    assert lost_reply.merge(lost_reply.job) is False
    copies = lost_reply.stored(lost_reply.target)
    assert lost_reply.recover() == 'cleanup_requeued'
    requeued.assert_called_once()
    assert lost_reply.stored() == {**lost_reply.originals, **copies}
    assert heard('a') == lost_reply.sound and copies


def test_the_path_without_a_job_deletes_only_its_own_copies(lost_reply, monkeypatch):
    """No caller uses it. It can't see that the transfer committed, so it removes the merged recording."""
    monkeypatch.setattr(storage, '_delete_owner_bucket_prefix', lambda bucket, prefix, **kw: wipe(bucket, prefix))
    monkeypatch.setattr(storage, 'delete_owner_bucket_prefix', lambda bucket, prefix, **kw: wipe(bucket, prefix))
    monkeypatch.setattr(storage.audio_purge, 'delete_linked_originals', lambda *a, **kw: None)
    monkeypatch.setattr(action_item_refresh, 'undo_merge', lambda *a, **kw: [])
    monkeypatch.setattr(action_items, 'delete_action_items_for_conversation', lambda *a: None)
    for name in (
        'MemoryService',
        '_says_deleted_words',
        '_forget_deleted_tasks',
        'delete_vector',
        'delete_screen_frames',
    ):
        monkeypatch.setattr(merge, name, MagicMock())
    for name in ('delete_conversation_photos', 'delete_conversation'):
        monkeypatch.setattr(merge.conversations_db, name, MagicMock())
    assert merge.perform_merge_async(UID, ['a', 'b'], reprocess=False) is None
    merge.delete_screen_frames.assert_called_once_with(UID, lost_reply.target_id)
    assert lost_reply.stored(lost_reply.target_id) == {}
    assert lost_reply.stored() == lost_reply.originals
    assert heard('a') == lost_reply.sound and kept(lost_reply.bucket, 'a') == [noise[0] + noise[1]]
