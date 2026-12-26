"""A merge that stops while it copies leaves copies under an ID that never becomes a recording. Nothing else changes."""

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from database import conversation_merge_jobs as jobs
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_audio_durable_outbox import remote  # noqa: F401 (fixture)
from tests.unit.test_merge_carries_raw_audio import (  # noqa: F401 (checksums is a fixture)
    checksums,
    heard,
    kept,
    noise,
    played,
    raw,
)
from tests.unit.test_merge_keeps_skipped_audio import START, UID, world  # noqa: F401 (fixture)
from utils.batch_pipeline import record_orphan_repair
from utils.conversations import merge_conversations as merge
from utils.conversations.merge_conversations_job import reconcile

NOW = datetime(2026, 12, 26, tzinfo=timezone.utc)


class Stopped:
    """A real job whose worker stopped after every copy and before the merged row."""

    def __init__(self, bucket, monkeypatch):
        self.bucket, self.clock = bucket, NOW
        monkeypatch.setattr(jobs, '_now', lambda: self.clock)
        self.rows = StrictFirestore({('users', UID, 'conversations', cid): {'status': 'completed'} for cid in 'ab'})
        for cid, sound in (('a', noise[:3]), ('b', noise[3:])):
            raw(bucket, START, sound[0] + sound[1], cid)
            played(START + 1, sound[2], cid)
        self.originals = self.stored()
        self.sound = heard('a')
        self.job = self.admit()
        build = merge.conversations_db.create_audio_files_from_chunks
        monkeypatch.setattr(merge.conversations_db, 'create_audio_files_from_chunks', MagicMock(side_effect=OSError))
        assert self.merge(self.job) is False
        monkeypatch.setattr(merge.conversations_db, 'create_audio_files_from_chunks', build)
        self.copies = self.stored(self.target)
        assert {name.split('/')[0] for name in self.copies} == {'chunks', 'raw-live', 'audio-outbox'}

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
        return reconcile(self.job['job_id'], firestore_client=self.rows)


@pytest.fixture
def stopped(world, monkeypatch):
    return Stopped(world, monkeypatch)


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
    assert record_orphan_repair.candidate_refusal({}, NOW) == 'not_candidate'
    assert heard('a') == stopped.sound
