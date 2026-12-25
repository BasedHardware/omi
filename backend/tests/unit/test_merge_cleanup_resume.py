"""Sealed manual merge cleanup retries do not rerun transcription or discard targets."""

from unittest.mock import Mock, call
import pytest
from utils.conversations import merge_conversations_job as coordinator
from utils.conversations import merge_conversations as merge
from database import conversation_tombstones, conversations
from database.legal_holds import LegalHoldActive
from utils import notification_dispatch

JOB = {
    'uid': 'owner',
    'job_id': 'job',
    'lease_epoch': 2,
    'merge_target_id': 'target',
    'conversation_ids': ['a', 'b'],
}


@pytest.fixture(autouse=True)
def deleted_by_owner(monkeypatch):
    marks = set()
    monkeypatch.setattr(conversation_tombstones, 'is_deleted', lambda _owner, cid: cid in marks)
    monkeypatch.setattr(conversation_tombstones, 'marked_by_merge', lambda *_: False)
    return marks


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
    monkeypatch.setattr(conversations, 'get_conversation', lambda _owner, cid: rows.get(cid))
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
    monkeypatch.setattr(
        conversations,
        'get_conversation',
        lambda _owner, cid: {'id': 'target'} if cid == 'target' else {'merge_job_id': 'new-job'},
    )
    delete = Mock()
    monkeypatch.setattr(merge, 'delete_merged_source', delete)
    with pytest.raises(coordinator.MergeLeaseLost):
        coordinator.resume_source_cleanup(job)
    delete.assert_not_called()


@pytest.fixture
def merged_card_deleted(monkeypatch, deleted_by_owner):
    """The owner deleted the merged card after its merge was sealed; both sources are still there."""
    deleted_by_owner.add('target')
    rows = {cid: {'id': cid, 'merge_job_id': 'job', 'transcript_corrections_moved_to': 'target'} for cid in ['a', 'b']}
    accept, notify = Mock(), Mock()
    monkeypatch.setattr(coordinator, 'checkpoint', lambda *_args: None)
    monkeypatch.setattr(conversations, 'get_conversation', lambda _owner, cid: rows.get(cid))
    monkeypatch.setattr(conversation_tombstones, 'accept_deletion', accept)
    monkeypatch.setattr(
        merge, 'delete_merged_source', Mock(side_effect=AssertionError('no merged card holds this now'))
    )
    monkeypatch.setattr(notification_dispatch, 'dispatch_merge_completed', notify)
    yield rows, accept
    notify.assert_not_called()


def test_the_sources_of_a_deleted_merged_card_are_deleted_with_it(merged_card_deleted):
    _rows, accept = merged_card_deleted
    assert coordinator.resume_source_cleanup(JOB)
    assert accept.call_args_list == [call('owner', 'a'), call('owner', 'b')]


def test_under_a_legal_hold_the_sources_are_hidden_and_kept(merged_card_deleted):
    _rows, accept = merged_card_deleted

    def held(_owner, _cid, legal_hold_deferred=False):
        if not legal_hold_deferred:
            raise LegalHoldActive('held')

    accept.side_effect = held
    assert coordinator.resume_source_cleanup(JOB)
    assert accept.call_args_list[-1] == call('owner', 'b', legal_hold_deferred=True)


@pytest.mark.parametrize('rebound', [{'merge_job_id': 'new-job'}, {'transcript_corrections_moved_to': 'other-card'}])
def test_a_source_of_another_merge_survives_the_deleted_merged_card(merged_card_deleted, rebound):
    rows, accept = merged_card_deleted
    rows['a'].update(rebound)
    with pytest.raises(coordinator.MergeLeaseLost):
        coordinator.resume_source_cleanup(JOB)
    accept.assert_not_called()


def test_a_merged_card_removed_by_another_merge_keeps_its_sources(monkeypatch, merged_card_deleted):
    _rows, accept = merged_card_deleted
    monkeypatch.setattr(conversation_tombstones, 'marked_by_merge', lambda _owner, cid: cid == 'target')
    with pytest.raises(coordinator.MergeLeaseLost, match='survivor'):
        coordinator.resume_source_cleanup(JOB)
    accept.assert_not_called()


@pytest.mark.parametrize('target', [None, {'id': 'target', 'deleted': True}])
def test_a_merged_card_that_is_gone_without_a_mark_keeps_its_sources(monkeypatch, target):
    monkeypatch.setattr(coordinator, 'checkpoint', lambda *_args: None)
    monkeypatch.setattr(conversations, 'get_conversation', lambda _owner, cid: target if cid == 'target' else {})
    accept = Mock()
    monkeypatch.setattr(conversation_tombstones, 'accept_deletion', accept)
    with pytest.raises(coordinator.MergeLeaseLost, match='survivor'):
        coordinator.resume_source_cleanup(JOB)
    accept.assert_not_called()
