"""Sealed manual merge cleanup retries do not rerun transcription or discard targets."""

from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, call
import pytest
from utils.conversations import merge_conversations_job as coordinator
from utils.conversations import merge_conversations as merge
from database import conversation_tombstones, conversations, legal_holds, review_journal_erasure
from database.legal_holds import LegalHoldActive
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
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


MARK = ('users', 'owner', 'deleted_conversations', 'target')
CARD = ('users', 'owner', 'conversations', 'target')
SESSION = ('users', 'owner', 'recording_sessions', 'target')
JOB_ROW = (coordinator.store.COLLECTION, 'job')
START = datetime(2026, 12, 26, 9, tzinfo=timezone.utc)
# A merged card takes both times from its first source.
TIMES = {'created_at': START + timedelta(seconds=2), 'started_at': START}
LATER = {'created_at': START + timedelta(hours=1), 'started_at': START + timedelta(minutes=59)}


@pytest.fixture
def rolled_back(monkeypatch):
    """The worker was lost before the merge was sealed, so its sources are about to be handed back."""
    rows = {cid: {'id': cid, 'merge_job_id': 'job', **times} for cid, times in [('a', TIMES), ('b', LATER)]}
    order, store = Mock(), StrictFirestore()
    store.rows[JOB_ROW] = {'phase': 'recovering', 'lease_epoch': 2}
    order.cleanup.side_effect = lambda *_args, **_kw: bool(store.rows.pop(CARD))
    monkeypatch.setattr(merge, 'cleanup_failed_merge_target', order.cleanup)
    monkeypatch.setattr(conversations, 'get_conversation_raw_snapshot', lambda _owner, cid: rows.get(cid))
    monkeypatch.setattr(conversation_tombstones, 'accept_deletion', order.accept)
    monkeypatch.setattr(
        coordinator.store,
        'begin_recovery',
        lambda *_args, **_kw: {**store.rows[JOB_ROW], **JOB, 'recovery': 'rollback'},
    )
    monkeypatch.setattr(coordinator.store, 'finish_recovery', order.release)
    return rows, store.rows, order, lambda: coordinator.reconcile('job', firestore_client=store)


def steps(order):
    return [c[0] for c in order.mock_calls]


NAMED = {'merge_target_job_id': 'job'}


@pytest.mark.parametrize(
    'mark, card',
    [
        pytest.param(NAMED, None, id='new versions, row erased'),
        pytest.param(NAMED, {'merge_target_job_id': 'job'}, id='new versions'),
    ],
)
def test_a_rolled_back_merge_deletes_its_sources_when_the_owner_deleted_the_merged_card(rolled_back, mark, card):
    _sources, rows, order, reconcile = rolled_back
    rows[MARK] = dict(mark)
    if card is not None:
        rows[CARD] = dict(card, deleted=True)
    assert reconcile() == 'rolled_back'
    assert steps(order) == ['accept', 'accept', 'release'], 'hidden before they are released'
    assert order.accept.call_args_list == [call('owner', 'a'), call('owner', 'b')]
    assert (CARD in rows) is (card is not None), "the delete's own erasure takes the card"


def test_a_failed_delete_keeps_the_sources_claimed_and_the_next_try_still_knows_why(rolled_back):
    sources, rows, order, reconcile = rolled_back
    rows[MARK], rows[CARD] = dict(NAMED), {'deleted': True, 'merge_target_job_id': 'job'}
    order.accept.side_effect = [None, RuntimeError('synthetic unavailable')]
    with pytest.raises(RuntimeError):
        reconcile()
    order.release.assert_not_called()
    # The deletes' own erasures ran in between: the card and the first source are gone.
    del rows[CARD], sources['a']
    order.reset_mock(side_effect=True)
    assert reconcile() == 'rolled_back'
    assert steps(order) == ['accept', 'release'] and order.accept.call_args == call('owner', 'b')


@pytest.mark.parametrize('card', [None, {}, {'merge_target_job_id': 'other'}, {'merge_target_job_id': 'job'}])
@pytest.mark.parametrize(
    'case',
    [
        'a plain recording',
        'only has_merged_sources',
        "older version, first source's times",
        "older version, second source's times",
        'mark of another job',
        'listen session',
    ],
)
def test_a_delete_that_may_be_another_recordings_neither_deletes_nor_returns_the_sources(rolled_back, card, case):
    """Listen can take the ID and its owner delete that recording before the rollback, also with the row gone.

    Python and Go roll out apart, so a mark can come from a version that copies no job ID. It is held as well.
    """
    _sources, rows, order, reconcile = rolled_back
    rows[MARK] = {
        'listen session': {'merge_target_job_id': 'job'},
        'mark of another job': {'merge_target_job_id': 'x'},
    }.get(case, {'conversation_id': 'target'})
    if case == 'only has_merged_sources':
        rows[MARK] = {'has_merged_sources': True}
    if case.startswith('older version'):
        rows[MARK] = {'has_merged_sources': True, **(TIMES if 'first' in case else LATER)}
    if 'session' in case:
        rows[SESSION] = {'status': 'open'}
    if card is not None:
        rows[CARD] = dict(card, deleted=True)
    before = dict(rows)
    assert reconcile() == 'manual_recovery'
    assert steps(order) == ['release'] and order.release.call_args.kwargs['hold'] is True and rows == before


@pytest.mark.parametrize('case', ['no mark', 'removed by another merge', 'kept by a merge', 'sources of another merge'])
def test_a_rolled_back_merge_hands_its_sources_back_otherwise(rolled_back, left_edits, case):
    sources, rows, order, reconcile = rolled_back
    if case == 'removed by another merge':
        rows[MARK] = {'merge_target_job_id': 'job', 'sync_merged_into': 'other-card'}
    if case == 'kept by a merge':
        rows[MARK] = {'merge_target_job_id': 'job', 'kept_by_merge': True}
    if case == 'sources of another merge':
        rows[MARK] = {'merge_target_job_id': 'job'}
        sources.update(a={'id': 'a', 'merge_job_id': 'new-job'}, b=None)
        left_edits.add('b')  # That merge has not moved them yet.
    assert reconcile() == 'rolled_back'
    assert steps(order) == ['release'] and 'hold' not in order.release.call_args.kwargs


@pytest.mark.parametrize('card', [{}, {'merge_target_job_id': 'x'}])
def test_a_row_that_replaced_the_deleted_card_is_no_proof(rolled_back, card):
    _sources, rows, order, reconcile = rolled_back
    rows[MARK], rows[CARD] = dict(NAMED), dict(card)
    assert reconcile() == 'manual_recovery'
    assert steps(order) == ['release'] and order.release.call_args.kwargs['hold'] is True


def test_the_version_before_this_one_reads_a_mark_with_the_jobs_id(deleted_by_owner, monkeypatch):
    """Its check asks only for a mark that no merge made, and a sealed merge still uses that check."""
    store = StrictFirestore({MARK: dict(NAMED)})
    monkeypatch.undo()
    monkeypatch.setattr(conversation_tombstones, 'db', store)
    assert conversation_tombstones.deleted_by_owner('owner', 'target')
