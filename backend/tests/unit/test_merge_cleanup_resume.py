"""Sealed manual merge cleanup retries do not rerun transcription or discard targets."""

from unittest.mock import Mock, call
import pytest
from utils.conversations import merge_conversations_job as coordinator
from utils.conversations import merge_conversations as merge
from database import conversation_tombstones, conversations, legal_holds, review_journal_erasure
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


@pytest.fixture(autouse=True)
def hold(monkeypatch):
    check = Mock()
    monkeypatch.setattr(legal_holds, 'assert_account_deletion_permitted', check)
    return check


@pytest.fixture(autouse=True)
def left_edits(monkeypatch):
    """Sources whose entries an interrupted clean-up left. These tests have no store for them."""
    left = set()
    monkeypatch.setattr(review_journal_erasure, 'has_entries', lambda _owner, cid, *, client: cid in left)
    monkeypatch.setattr(review_journal_erasure, 'release_conversation', Mock())
    return left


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


@pytest.mark.parametrize('sources_before_the_hold', [0, 1])
def test_a_legal_hold_keeps_the_sources_that_are_left(monkeypatch, hold, sources_before_the_hold):
    rows = {cid: {'id': cid, 'merge_job_id': 'job', 'transcript_corrections_moved_to': 'target'} for cid in ['a', 'b']}
    delete, notify = Mock(), Mock()
    monkeypatch.setattr(coordinator, 'checkpoint', lambda *_args: None)
    monkeypatch.setattr(conversations, 'get_conversation', lambda *_: {'id': 'target'})
    monkeypatch.setattr(conversations, 'get_conversation_raw_snapshot', lambda _owner, cid: rows.get(cid))
    monkeypatch.setattr(merge, 'delete_merged_source', delete)
    monkeypatch.setattr(notification_dispatch, 'dispatch_merge_completed', notify)
    free = [None, None] if sources_before_the_hold else []  # One check at the start, one for each source.
    hold.side_effect = [*free, LegalHoldActive('held')]
    with pytest.raises(LegalHoldActive):
        coordinator.resume_source_cleanup(JOB)
    assert [c.args[1] for c in delete.call_args_list] == ['a'][:sources_before_the_hold]
    notify.assert_not_called()


@pytest.fixture
def merged_card_deleted(monkeypatch, deleted_by_owner):
    """The owner deleted the merged card after its merge was sealed; both sources are still there."""
    deleted_by_owner.add('target')
    rows = {cid: {'id': cid, 'merge_job_id': 'job', 'transcript_corrections_moved_to': 'target'} for cid in ['a', 'b']}
    accept, notify = Mock(), Mock()
    monkeypatch.setattr(coordinator, 'checkpoint', lambda *_args: None)
    monkeypatch.setattr(conversations, 'get_conversation_raw_snapshot', lambda _owner, cid: rows.get(cid))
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


def test_a_source_that_is_only_a_redirect_by_now_is_left_alone(merged_card_deleted):
    rows, accept = merged_card_deleted
    rows['a'].update(deleted=True, sync_merged_into='target')
    assert coordinator.resume_source_cleanup(JOB)
    assert accept.call_args_list == [call('owner', 'b')]


def test_a_merged_card_removed_by_another_merge_keeps_its_sources(monkeypatch, merged_card_deleted):
    _rows, accept = merged_card_deleted
    monkeypatch.setattr(conversation_tombstones, 'marked_by_merge', lambda _owner, cid: cid == 'target')
    monkeypatch.setattr(conversations, 'get_conversation', lambda *_: None)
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


@pytest.fixture
def rolled_back(monkeypatch, deleted_by_owner):
    """The worker was lost before the merge was sealed, so its sources are about to be handed back."""
    rows = {cid: {'id': cid, 'merge_job_id': 'job'} for cid in ['a', 'b']}
    order = Mock()
    client = Mock()
    client.collection().document().collection().document().get.return_value.exists = False
    monkeypatch.setattr(conversations, 'get_conversation_raw_snapshot', lambda _owner, cid: rows.get(cid))
    monkeypatch.setattr(conversation_tombstones, 'accept_deletion', order.accept)
    monkeypatch.setattr(coordinator.store, 'begin_recovery', lambda *_args, **_kw: {**JOB, 'recovery': 'rollback'})
    monkeypatch.setattr(coordinator.store, 'finish_recovery', order.release)
    return rows, order, lambda: coordinator.reconcile('job', firestore_client=client)


def test_a_rolled_back_merge_deletes_its_sources_when_the_owner_deleted_the_merged_card(rolled_back, deleted_by_owner):
    _rows, order, reconcile = rolled_back
    deleted_by_owner.add('target')
    assert reconcile() == 'rolled_back'
    assert [c[0] for c in order.mock_calls] == ['accept', 'accept', 'release'], 'hidden before they are handed back'
    assert order.accept.call_args_list == [call('owner', 'a'), call('owner', 'b')]


def test_a_failed_delete_keeps_the_sources_claimed_for_the_next_try(rolled_back, deleted_by_owner):
    _rows, order, reconcile = rolled_back
    deleted_by_owner.add('target')
    order.accept.side_effect = RuntimeError('synthetic unavailable')
    with pytest.raises(RuntimeError):
        reconcile()
    order.release.assert_not_called()


@pytest.mark.parametrize('case', ['no mark', 'removed by another merge', 'sources of another merge'])
def test_a_rolled_back_merge_hands_its_sources_back_otherwise(
    monkeypatch, rolled_back, deleted_by_owner, left_edits, case
):
    rows, order, reconcile = rolled_back
    if case != 'no mark':
        deleted_by_owner.add('target')
    if case == 'removed by another merge':
        monkeypatch.setattr(conversation_tombstones, 'marked_by_merge', lambda _owner, cid: cid == 'target')
    if case == 'sources of another merge':
        rows.update(a={'id': 'a', 'merge_job_id': 'new-job'}, b=None)
        left_edits.add('b')  # That merge has not moved them yet.
    assert reconcile() == 'rolled_back'
    order.accept.assert_not_called()
    order.release.assert_called_once()
