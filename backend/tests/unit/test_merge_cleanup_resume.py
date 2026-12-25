"""Sealed manual merge cleanup retries do not rerun transcription or discard targets."""

from unittest.mock import Mock
import pytest
from utils.conversations import merge_conversations_job as coordinator
from utils.conversations import merge_conversations as merge
from database import conversations
from utils import notification_dispatch


@pytest.mark.parametrize('failed_source', ['a', 'b'])
def test_cleanup_failure_withholds_completion_and_retry_uses_same_survivor(monkeypatch, failed_source):
    job = {
        'uid': 'synthetic-owner',
        'job_id': 'job',
        'lease_epoch': 2,
        'merge_target_id': 'target',
        'conversation_ids': ['a', 'b'],
        'listen_audio_revisions': {'a': 0, 'b': 0},
    }
    rows = {
        'target': {'id': 'target', 'status': 'completed'},
        **{cid: {'id': cid, 'merge_job_id': 'job', 'transcript_corrections_moved_to': 'target'} for cid in ['a', 'b']},
    }
    monkeypatch.setattr(coordinator, 'checkpoint', lambda *_args: None)
    # Only the merged card is decoded: a source may already have lost its transcript.
    monkeypatch.setattr(conversations, 'get_conversation', lambda _owner, cid: {'target': rows['target']}[cid])

    def raw(_owner, cid):
        assert cid != 'target', 'the merged card must prove that it can be read'
        return rows.get(cid)

    monkeypatch.setattr(conversations, 'get_conversation_raw_snapshot', raw)
    notify = Mock()
    process = Mock(side_effect=AssertionError('cleanup cannot reprocess'))
    monkeypatch.setattr(notification_dispatch, 'dispatch_merge_completed', notify)
    monkeypatch.setattr(merge, 'perform_merge_async', process)
    failed = False
    deleted = []

    def delete(owner, cid, target, *, merge_claim):
        nonlocal failed
        assert (merge_claim.job_id, merge_claim.epoch, merge_claim.target) == ('job', 2, target)
        assert owner == 'synthetic-owner' and target == 'target'
        if cid == failed_source and not failed:
            failed = True
            raise RuntimeError('synthetic unavailable')
        if cid == 'a':
            rows[cid].update(deleted=True, sync_merged_into=target)
        else:
            del rows[cid]
        deleted.append(cid)

    monkeypatch.setattr(merge, 'delete_merged_source', delete)
    with pytest.raises(RuntimeError, match='synthetic unavailable'):
        coordinator.resume_source_cleanup(job)
    notify.assert_not_called()
    assert rows['target']['status'] == 'completed'
    assert coordinator.resume_source_cleanup(job)
    assert deleted == ['a', 'b']
    assert set(rows) == {'target', 'a'} and rows['a']['deleted']
    process.assert_not_called()
    notify.assert_called_once_with('synthetic-owner', 'target', ['a', 'b'])


def test_cleanup_refuses_to_delete_a_rebound_source(monkeypatch):
    job = {
        'uid': 'owner',
        'job_id': 'job',
        'lease_epoch': 2,
        'merge_target_id': 'target',
        'conversation_ids': ['a', 'b'],
    }
    monkeypatch.setattr(coordinator, 'checkpoint', lambda *_args: None)
    monkeypatch.setattr(conversations, 'get_conversation', lambda _owner, cid: {'target': {'id': 'target'}}[cid])
    monkeypatch.setattr(conversations, 'get_conversation_raw_snapshot', lambda *_: {'merge_job_id': 'new-job'})
    delete = Mock()
    monkeypatch.setattr(merge, 'delete_merged_source', delete)
    with pytest.raises(coordinator.MergeLeaseLost):
        coordinator.resume_source_cleanup(job)
    delete.assert_not_called()
