"""Completion notes under the single receipt_long_poll rollout. apid serves the wait that reads them."""

from unittest.mock import Mock

import pytest

from config import reliability_experiments
from database import sync_jobs
from database.batch_pipeline_projection import ProjectionStore
from utils.batch_pipeline.contracts import ProjectionBinding

LONG_POLL, EXPERIMENT = 'receipt_long_poll', 'receipt_finished_note'
OWNER = 'owner'


def select(monkeypatch, *names):
    monkeypatch.setenv('OMI_ENV_STAGE', 'local')
    if names:
        monkeypatch.setenv(reliability_experiments.ENV, ','.join(names))
    else:
        monkeypatch.delenv(reliability_experiments.ENV, raising=False)


@pytest.mark.parametrize('on', [False, True])
def test_finished_legacy_job_leaves_a_note_before_its_wake_only_with_the_experiment(monkeypatch, on):
    select(monkeypatch, LONG_POLL if on else EXPERIMENT)
    redis = Mock()
    monkeypatch.setattr(sync_jobs, 'r', redis)
    sync_jobs._cleanup_terminal_segments('job-1', {'status': 'completed', 'uid': OWNER})
    if on:
        redis.publish.assert_called_once_with(sync_jobs.receipt_channel(OWNER), 'job-1')
        redis.set.assert_called_once_with(
            sync_jobs.receipt_note_key(OWNER, 'job-1'), '1', ex=sync_jobs.RECEIPT_NOTE_TTL_SECONDS
        )
        names = [call[0] for call in redis.method_calls]
        assert names.index('set') < names.index('publish')
    else:
        redis.publish.assert_not_called()
        redis.set.assert_not_called()


def test_note_alone_changes_nothing_without_the_long_poll(monkeypatch):
    select(monkeypatch, EXPERIMENT)
    redis = Mock()
    monkeypatch.setattr(sync_jobs, 'r', redis)
    sync_jobs._cleanup_terminal_segments('job-1', {'status': 'completed', 'uid': OWNER})
    redis.set.assert_not_called()
    redis.publish.assert_not_called()


def test_batch_completion_leaves_a_note_for_the_upload_and_each_coalesced_member(monkeypatch):
    select(monkeypatch, LONG_POLL)
    redis = Mock()
    monkeypatch.setattr(sync_jobs, 'r', redis)
    binding = ProjectionBinding(OWNER, 'bp_target', 'content', ('segment',))
    ProjectionStore._wake_receipt_waiters(binding, [('intakes', 'bp_member')])
    channel = sync_jobs.receipt_channel(OWNER)
    assert [call.args for call in redis.publish.call_args_list] == [(channel, 'bp_target'), (channel, 'bp_member')]
    noted = [call.args[0] for call in redis.set.call_args_list]
    expected = [sync_jobs.receipt_note_key(OWNER, 'bp_target'), sync_jobs.receipt_note_key(OWNER, 'bp_member')]
    assert noted == expected


def test_a_failed_note_does_not_fail_the_completion(monkeypatch):
    select(monkeypatch, LONG_POLL)
    redis = Mock()
    redis.set.side_effect = RuntimeError('synthetic redis outage')
    monkeypatch.setattr(sync_jobs, 'r', redis)
    sync_jobs._cleanup_terminal_segments('job-1', {'status': 'completed', 'uid': OWNER})
    ProjectionStore._wake_receipt_waiters(ProjectionBinding(OWNER, 'bp_target', 'content', ('segment',)), [])
