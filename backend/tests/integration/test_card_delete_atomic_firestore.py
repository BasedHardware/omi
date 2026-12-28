"""A card's delete mark and what it writes to its recordings are one commit, on real Firestore transactions.

A vendor send checks the recording. Between two commits it would still see the deleted interval as live.
"""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import threading
import time
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
from google.api_core.exceptions import Aborted, FailedPrecondition, InvalidArgument, ServiceUnavailable
from google.cloud import firestore
import pytest

from database import conversation_batch_purge_jobs as jobs
from database import conversations
from database.conversation_disclosure import CLEAN_OF, UNCHECKED, UNREAD_LINES, WAITING_NOTES
from database import conversation_tombstones as tombstones
from database import conversations_v3 as v3
from database import conversations_v3_beside_deletion as beside_deletion
from database import legal_holds
from database import privacy_check_metrics as metrics
from database import recording_cuts as cuts
from database import session_audio_purge_jobs as later
from database import transcript_multipart
from database.firestore_transaction_retry import FirestoreContentionExhausted
from tests.integration.test_conversation_batch_purge_emulator import (  # noqa: F401
    _drain_erasures,
    plane,
    route,
)
from tests.support.purge_dispatch import purge_tasks  # noqa: F401  (pytest fixture)
from utils import notification_dispatch
from utils.sync.assignment import assign_in_transaction
from utils.sync.assignment_errors import SyncAssignmentSuperseded
from utils.conversations import deletion_batch_purge, merge_conversations
from utils.conversations import merge_conversations_job as merge_job
from utils.other.account_gate_app import register_account_gate_handlers

pytestmark = pytest.mark.integration

AT = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)


def _at(seconds):
    return AT + timedelta(seconds=seconds)


def _claim(cid, start, end):
    return {'conversation_id': cid, 'start': _at(start), 'end': _at(end)}


def _rows(plane):
    return plane.client.collection('users').document(plane.uid).collection('conversations')


def _recording(plane, rid='rec'):
    return _rows(plane).document(rid).get()


def _mark(plane, cid='gone'):
    return plane.client.document(f'users/{plane.uid}/deleted_conversations/{cid}').get()


def _card(cid, start, end, *rids):
    return {
        'id': cid,
        'v3_derived': True,
        'status': 'completed',
        'started_at': _at(start),
        'finished_at': _at(end),
        'v3_recording_ids': list(rids or ['rec']),
    }


@pytest.fixture
def cards(monkeypatch, plane):
    """Two finished cards of one recording that is still going."""
    # A busy test host must not spend the budget of a healthy delete.
    monkeypatch.setattr(tombstones, 'DELETE_RETRY_SECONDS', 300.0)
    _rows(plane).document('rec').set(
        {
            'id': 'rec',
            'recording': True,
            'status': 'in_progress',
            'started_at': AT,
            'claims': [_claim('gone', 0, 60), _claim('kept', 90, 150)],
            'transcript_segments': [],
        }
    )
    _rows(plane).document('gone').set(_card('gone', 0, 60))
    _rows(plane).document('kept').set(_card('kept', 90, 150))
    return plane


def _hold(plane, active=True):
    legal_holds.place_legal_hold(plane.uid, issuer='admin', active=active)


def _busy(monkeypatch, route):
    """Another delete of the account holds the gate, so this one is accepted for the runner."""
    monkeypatch.setattr(route.routes, '_same_account_delete_running', lambda *a: True)


def _replace_commit(monkeypatch, commit):
    """Every transaction of the test ends here, so a test can change what happens at that moment."""
    monkeypatch.setattr(firestore.Transaction, '_commit', commit)


def _delete(route, cid='gone', *, cascade=True, revision=None):
    with TestClient(route.app, raise_server_exceptions=revision is not None) as client:
        headers = {'X-Omi-Expected-Updated-At': revision.isoformat()} if revision else {}
        return client.delete(f'/v1/conversations/{cid}' + ('?cascade=true' if cascade else ''), headers=headers)


def _assert_blocked(plane):
    row = _recording(plane).to_dict()
    assert row[cuts.SEND_BLOCKED] == [_claim('gone', 0, 60)]
    assert row['claims'] == [_claim('gone', 0, 60), _claim('kept', 90, 150)]
    assert 'deleted_spans' not in row and 'v3_audio_purge_pending' not in row


def _assert_cut(plane):
    row = _recording(plane).to_dict()
    assert row['deleted_spans'] == [_claim('gone', 0, 60)]
    assert row['claims'] == [_claim('kept', 90, 150)]
    assert not row.get(cuts.SEND_BLOCKED)


def _assert_untouched(plane):
    assert not _mark(plane).exists
    assert not _rows(plane).document('gone').get().to_dict().get('deleted')
    row = _recording(plane).to_dict()
    assert 'deleted_spans' not in row and cuts.SEND_BLOCKED not in row and len(row['claims']) == 2
    assert not jobs.erasure_job_ref(plane.client, plane.uid, 'gone').get().exists


def test_a_delete_cuts_the_recording_in_the_commit_of_its_mark(cards):
    tombstones.record_deletion(cards.uid, 'gone')
    _assert_cut(cards)
    assert _mark(cards).create_time == _recording(cards).update_time


def test_an_accepted_delete_blocks_the_interval_in_the_commit_of_its_mark(cards):
    tombstones.accept_deletion(cards.uid, 'gone')
    _assert_blocked(cards)
    assert _mark(cards).update_time == _recording(cards).update_time


@pytest.mark.parametrize('path', [tombstones.record_deletion, tombstones.accept_deletion])
def test_a_process_lost_at_the_commit_leaves_no_half_of_a_delete(monkeypatch, cards, path):
    with monkeypatch.context() as lost:
        lost.setattr(firestore.Transaction, '_commit', lambda self: (_ for _ in ()).throw(SystemError('lost')))
        with pytest.raises(SystemError):
            path(cards.uid, 'gone')
    _assert_untouched(cards)
    path(cards.uid, 'gone')
    assert _mark(cards).create_time == _recording(cards).update_time


@pytest.mark.parametrize('path', [tombstones.record_deletion, tombstones.accept_deletion])
def test_a_repeated_delete_writes_the_recording_once(cards, path):
    path(cards.uid, 'gone')
    first = _recording(cards)
    path(cards.uid, 'gone')
    again = _recording(cards)
    assert again.to_dict() == first.to_dict() and again.update_time == first.update_time


@pytest.mark.parametrize('accepted', [False, True])
@pytest.mark.parametrize('conditional', [False, True])
def test_lost_contention_answers_a_retry_and_the_retry_finishes(monkeypatch, cards, route, accepted, conditional):
    revision = _rows(cards).document('gone').get().update_time if conditional else None
    register_account_gate_handlers(route.app)
    if accepted:
        _busy(monkeypatch, route)
    commit = firestore.Transaction._commit

    def lose_the_delete(self):
        if any('deleted_conversations' in write.update.name for write in self._write_pbs):
            self._rollback()  # an aborted transaction holds no lock
            raise Aborted('synthetic contention')
        return commit(self)

    path = 'accept' if accepted else 'delete'
    refusals, conflicts = metrics.DELETE_COMMITS.labels(path, 'refused'), metrics.DELETE_CONFLICTS.labels(path)
    before = refusals._value.get(), conflicts._value.get()
    with monkeypatch.context() as contended:
        contended.setattr(firestore.Transaction, '_commit', lose_the_delete)
        contended.setattr(tombstones, 'DELETE_RETRY_SECONDS', 1.0)
        started = time.monotonic()
        refused = _delete(route, revision=revision)
        waited = time.monotonic() - started
    assert (refused.status_code, refused.json()) == (409, {'detail': 'account_gate_busy'}), 'released apps retry it'
    assert waited < 20, 'released apps stop reading after 30 s'
    assert refusals._value.get() == before[0] + 1 and conflicts._value.get() > before[1]
    _assert_untouched(cards)

    assert _delete(route, revision=revision).status_code == 204
    _drain_erasures(monkeypatch, route)
    _assert_cut(cards)
    assert not _rows(cards).document('gone').get().exists


def test_the_runner_turns_the_block_into_a_cut_in_one_commit(monkeypatch, cards, route):
    _busy(monkeypatch, route)
    assert _delete(route).headers['X-Omi-Delete-Outcome'] == 'accepted_deferred'
    _assert_blocked(cards)

    # Lost at the commit that carries the cut: the block still stands and the delete is still owed.
    commit = firestore.Transaction._commit

    def lose_the_cut(self):
        if any(cuts.SEND_BLOCKED in write.update_mask.field_paths for write in self._write_pbs):
            raise SystemError('lost')
        return commit(self)

    job = jobs.erasure_job_ref(cards.client, cards.uid, 'gone')
    with monkeypatch.context() as lost:
        lost.setattr(firestore.Transaction, '_commit', lose_the_cut)
        with pytest.raises(SystemError):
            _drain_erasures(monkeypatch, route)
    _assert_blocked(cards)
    assert job.get().exists

    assert 'erased' in _drain_erasures(monkeypatch, route)
    _assert_cut(cards)
    assert not _rows(cards).document('gone').get().exists and not job.get().exists


def test_a_runner_that_finds_the_cut_still_finishes_the_erasure(monkeypatch, cards, route):
    _busy(monkeypatch, route)
    assert _delete(route).status_code == 204
    # An earlier run committed the cut and died before it erased anything.
    tombstones.record_deletion(cards.uid, 'gone')
    _assert_cut(cards)
    cut = _recording(cards).update_time
    assert _rows(cards).document('gone').get().exists

    assert 'erased' in _drain_erasures(monkeypatch, route)
    assert not _rows(cards).document('gone').get().exists
    assert not jobs.erasure_job_ref(cards.client, cards.uid, 'gone').get().exists
    route.routes.delete_privacy_conversation_audio.assert_called()
    assert _recording(cards).update_time == cut


@pytest.mark.parametrize('order', ['hold, delete', 'delete, hold'])
def test_a_hold_on_either_side_of_a_delete_never_cuts_and_never_unblocks(monkeypatch, cards, route, order):
    if order == 'hold, delete':
        _hold(cards)
        assert _delete(route).headers['X-Omi-Delete-Outcome'] == 'held_deferred'
    else:
        _busy(monkeypatch, route)
        assert _delete(route).headers['X-Omi-Delete-Outcome'] == 'accepted_deferred'
        _hold(cards)
    neighbour = _rows(cards).document('kept').get().to_dict()
    assert set(_drain_erasures(monkeypatch, route, passes=2)) == {'held'}
    _assert_blocked(cards)
    assert _rows(cards).document('gone').get().exists
    assert _rows(cards).document('kept').get().to_dict() == neighbour

    _hold(cards, active=False)
    assert 'erased' in _drain_erasures(monkeypatch, route)
    _assert_cut(cards)
    assert not _rows(cards).document('gone').get().exists


@pytest.mark.parametrize('cascade', [True, False])
@pytest.mark.parametrize('conditional', [False, True])
def test_a_hold_released_during_the_delete_still_ends_in_a_cut(monkeypatch, cards, route, cascade, conditional):
    revision = _rows(cards).document('gone').get().update_time if conditional else None
    accept = tombstones.accept_deletion

    def released_first(*args, **kwargs):
        _hold(cards, active=False)
        accept(*args, **kwargs)
        _assert_blocked(cards)

    monkeypatch.setattr(tombstones, 'accept_deletion', released_first)
    _hold(cards)
    assert _delete(route, cascade=cascade, revision=revision).status_code == 204
    _drain_erasures(monkeypatch, route)
    _assert_cut(cards)
    assert not _rows(cards).document('gone').get().exists


def test_a_hold_cannot_land_while_the_gate_owner_cuts(monkeypatch, cards, route):
    plan, refused = cuts.plan_cut, []

    def hold_now(*args, **kwargs):
        with pytest.raises(legal_holds.DestructiveOperationInProgress):
            _hold(cards)
        refused.append(1)
        return plan(*args, **kwargs)

    monkeypatch.setattr(cuts, 'plan_cut', hold_now)
    assert _delete(route).status_code == 204
    assert refused
    _assert_cut(cards)


def test_a_caller_without_the_gate_only_blocks_a_held_account(cards):
    _hold(cards)
    tombstones.record_deletion(cards.uid, 'gone')
    _assert_blocked(cards)


@pytest.mark.parametrize('path', [tombstones.record_deletion, tombstones.accept_deletion])
def test_a_card_reassigned_during_its_delete_is_cut_where_its_claim_went(monkeypatch, cards, path):
    """The delete read the card, then its claim moved to another recording and the delete ran again."""
    moved = []
    commit = firestore.Transaction._commit

    def move_first(self):
        if not moved and any('deleted_conversations' in write.update.name for write in self._write_pbs):
            moved.append(1)
            self._rollback()
            batch = cards.client.batch()
            batch.set(
                _rows(cards).document('next'),
                {'recording': True, 'status': 'completed', 'claims': [_claim('gone', 0, 60)]},
            )
            batch.update(_rows(cards).document('rec'), {'claims': [_claim('kept', 90, 150)]})
            batch.update(_rows(cards).document('gone'), {'v3_recording_ids': ['next']})
            batch.commit()
            raise Aborted('the card changed')
        return commit(self)

    _replace_commit(monkeypatch, move_first)
    path(cards.uid, 'gone')
    assert moved
    field = 'deleted_spans' if path is tombstones.record_deletion else cuts.SEND_BLOCKED
    assert _recording(cards, 'next').to_dict()[field] == [_claim('gone', 0, 60)]
    assert field not in _recording(cards).to_dict()


def _sealed_merge(monkeypatch, plane, *sources, remove=None):
    """A merge into ``merged`` whose worker was lost after the seal. Returns its resume."""
    _rows(plane).document('merged').set(_card('merged', 0, 60))
    for cid in sources:
        sealed = {'merge_job_id': 'job', 'transcript_corrections_moved_to': 'merged'}
        _rows(plane).document(cid).update(sealed)
    job = {
        'uid': plane.uid,
        'job_id': 'job',
        'lease_epoch': 1,
        'merge_target_id': 'merged',
        'conversation_ids': list(sources),
    }
    remove = remove or (lambda _uid, cid, _target: _rows(plane).document(cid).delete())
    monkeypatch.setattr(merge_job, 'checkpoint', lambda *_: None)
    monkeypatch.setattr(notification_dispatch, 'dispatch_merge_completed', lambda *_: None)
    monkeypatch.setattr(merge_conversations, 'delete_merged_source', remove)
    return lambda: merge_job.resume_source_cleanup(job)


def test_a_resumed_merge_moves_the_claim_of_a_source_deleted_meanwhile(monkeypatch, cards, route):
    _busy(monkeypatch, route)
    resume = _sealed_merge(monkeypatch, cards, 'gone')
    assert _delete(route).status_code == 204
    _assert_blocked(cards)
    assert resume()
    row = _recording(cards).to_dict()
    assert _claim('merged', 0, 60) in row['claims'] and row[cuts.SEND_BLOCKED] == [] and 'deleted_spans' not in row


@pytest.mark.parametrize('level', ['standard', 'enhanced'])
@pytest.mark.parametrize('last_line, clean', [(50, True), (64, False)])
def test_a_resumed_merge_reads_the_lines_of_a_source_as_it_is_stored(monkeypatch, cards, level, last_line, clean):
    """An earlier conversation was deleted right after this one, and a line can run past the end of its own."""
    span = {'conversation_id': 'before', 'start': _at(62), 'end': _at(70)}
    _rows(cards).document('rec').update({'deleted_spans': [span]})
    resume = _sealed_merge(monkeypatch, cards, 'gone')
    _rows(cards).document('merged').update({CLEAN_OF: ['before']})
    line = {'id': 'a', 'text': 'the plan for monday', 'speaker': 'SPEAKER_00', 'is_user': False, 'start': 0.0}
    source = {**_rows(cards).document('gone').get().to_dict(), 'data_protection_level': level}
    source['transcript_segments'] = [{**line, 'end': float(last_line)}]
    stored = conversations.encode_conversation_for_write(cards.uid, source, level)
    assert not isinstance(stored['transcript_segments'], list)
    _rows(cards).document('gone').set(stored)
    assert resume()
    assert _rows(cards).document('merged').get().to_dict().get(CLEAN_OF) == (['before'] if clean else [])
    assert _claim('merged', 0, 60) in _recording(cards).to_dict()['claims']
    assert not _rows(cards).document('gone').get().exists


@pytest.mark.parametrize('old', [{'recording': True, 'deleted': True, 'claims': []}, None])
def test_a_resumed_merge_finishes_when_a_listed_recording_is_gone(monkeypatch, cards, old):
    """A card keeps listing a recording it holds nothing of, and its last holder was deleted."""
    if old:
        _rows(cards).document('old').set(old)
    _rows(cards).document('gone').update({'v3_recording_ids': ['old', 'rec']})
    assert _sealed_merge(monkeypatch, cards, 'gone')()
    assert not _rows(cards).document('gone').get().exists
    assert _claim('merged', 0, 60) in _recording(cards).to_dict()['claims']
    assert _recording(cards, 'old').exists is bool(old)


def test_a_merge_that_is_not_resumed_refuses_a_recording_that_is_gone(cards):
    """Its list can be out of date, so the claim may be on another recording by now. A resume reads it again."""
    _rows(cards).document('old').set({'recording': True, 'deleted': True, 'claims': []})
    _rows(cards).document('merged').set(_card('merged', 0, 60))
    with pytest.raises(v3.Conflict, match='merge_recording_unavailable'):
        v3.transfer_claims(
            cards.uid, [_card('gone', 0, 60, 'old', 'rec')], {'id': 'merged'}, firestore_client=cards.client
        )
    assert _claim('gone', 0, 60) in _recording(cards).to_dict()['claims']


def test_a_resumed_merge_moves_every_claim_before_it_removes_a_source(monkeypatch, cards):
    def lost(*_):
        raise RuntimeError('worker lost')

    with pytest.raises(RuntimeError, match='worker lost'):
        _sealed_merge(monkeypatch, cards, 'gone', 'kept', remove=lost)()
    claims = _recording(cards).to_dict()['claims']
    assert sorted(claims, key=lambda c: c['start']) == [_claim('merged', 0, 60), _claim('merged', 90, 150)]


def test_a_resumed_merge_leaves_the_claims_of_a_card_of_another_merge(monkeypatch, cards):
    resume = _sealed_merge(monkeypatch, cards, 'gone', 'kept')
    _rows(cards).document('kept').update({'merge_job_id': 'other'})
    with pytest.raises(merge_job.MergeLeaseLost):
        resume()
    assert _claim('kept', 90, 150) in _recording(cards).to_dict()['claims']
    assert _rows(cards).document('kept').get().exists


@pytest.mark.parametrize('gone', [False, True], ids=['row still there', 'row erased'])
def test_deleting_the_merged_card_takes_the_sources_a_lost_worker_left(monkeypatch, cards, route, gone):
    """The merged card held the speech of both, so none of it may stay behind."""
    resume = _sealed_merge(monkeypatch, cards, 'gone', 'kept')
    _busy(monkeypatch, route)
    assert _delete(route, 'merged').status_code == 204
    if gone:
        _rows(cards).document('merged').delete()

    assert resume()
    for cid in ('gone', 'kept'):
        assert _mark(cards, cid).exists and _rows(cards).document(cid).get().to_dict()['deleted']
    assert resume(), 'a repeat changes nothing'

    assert 'erased' in _drain_erasures(monkeypatch, route)
    row = _recording(cards).to_dict()
    assert row['claims'] == [] and not row.get(cuts.SEND_BLOCKED)
    assert _claim('gone', 0, 60) in row['deleted_spans'] and _claim('kept', 90, 150) in row['deleted_spans']
    assert not any(_rows(cards).document(cid).get().exists for cid in ('gone', 'kept', 'merged'))


def _lost_before_the_seal(cards):
    """A merge whose worker was lost with the merged card already on screen. Returns its rollback."""
    job = f'merge-{cards.uid}'
    _rows(cards).document('merged').set({**_card('merged', 0, 60), 'merge_target_job_id': job})
    for cid in ('gone', 'kept'):
        _rows(cards).document(cid).update({'status': 'merging', 'merge_job_id': job})
    cards.client.collection('conversation_finalization_jobs').document(job).set(
        {
            'kind': 'conversation_merge',
            'uid': cards.uid,
            'merge_target_id': 'merged',
            'conversation_ids': ['gone', 'kept'],
            'status': 'leased',
            'phase': 'target_started',
            'lease_epoch': 1,
            'created_at': datetime.now(timezone.utc) - timedelta(minutes=11),
            'reconcile_after_at': datetime.now(timezone.utc) - timedelta(minutes=1),
        }
    )
    return lambda: merge_job.reconcile(job, firestore_client=cards.client)


@pytest.mark.parametrize('gone', [False, True], ids=['row still there', 'row erased'])
def test_deleting_a_merged_card_before_its_merge_is_done_takes_the_sources(monkeypatch, cards, route, gone):
    """The rollback used to hand both sources back, with the words the owner had just deleted."""
    rollback = _lost_before_the_seal(cards)
    monkeypatch.setattr(merge_conversations, 'cleanup_failed_merge_target', lambda *_: True)
    _busy(monkeypatch, route)
    assert _delete(route, 'merged').status_code == 204
    if gone:
        _rows(cards).document('merged').delete()

    assert rollback() == 'rolled_back'
    for cid in ('gone', 'kept'):
        assert _mark(cards, cid).exists and _rows(cards).document(cid).get().to_dict()['deleted']
    assert rollback() == 'fenced', 'the job is over'

    assert 'erased' in _drain_erasures(monkeypatch, route)
    row = _recording(cards).to_dict()
    assert row['claims'] == [] and not row.get(cuts.SEND_BLOCKED)
    assert _claim('gone', 0, 60) in row['deleted_spans'] and _claim('kept', 90, 150) in row['deleted_spans']
    assert not any(_rows(cards).document(cid).get().exists for cid in ('gone', 'kept'))


@pytest.mark.parametrize('sealed', [True, False], ids=['sealed', 'before the seal'])
def test_a_source_whose_transcript_is_erased_already_does_not_stop_the_rest(monkeypatch, cards, route, sealed):
    """An earlier try deleted the first source and stopped. Its erasure ran before the second source had its turn."""
    if sealed:
        finish = _sealed_merge(monkeypatch, cards, 'gone', 'kept')
    else:
        finish = _lost_before_the_seal(cards)
        monkeypatch.setattr(merge_conversations, 'cleanup_failed_merge_target', lambda *_: True)
    _busy(monkeypatch, route)
    assert _delete(route, 'merged').status_code == 204
    tombstones.accept_deletion(cards.uid, 'gone')
    parts_erased = {'format': transcript_multipart.FORMAT}
    _rows(cards).document('gone').update({'transcript_segments': parts_erased})

    assert finish()
    assert _mark(cards, 'kept').exists and _rows(cards).document('kept').get().to_dict()['deleted']


def test_a_rolled_back_merge_still_hands_its_sources_back(monkeypatch, cards):
    """The rollback removes the merged card itself. That is not a delete by the owner, also on a second try."""
    rollback = _lost_before_the_seal(cards)
    # The rollback's own cleanup runs; only the stores outside Firestore are left out.
    monkeypatch.setattr(merge_conversations, 'MemoryService', MagicMock())
    monkeypatch.setattr(merge_conversations, 'delete_vector', MagicMock())
    monkeypatch.setattr(merge_conversations, 'delete_conversation_audio_files', MagicMock())
    assert rollback() == 'rolled_back'
    assert not _rows(cards).document('merged').get().exists and not _mark(cards, 'merged').exists
    for cid in ('gone', 'kept'):
        row = _rows(cards).document(cid).get().to_dict()
        assert row['status'] == 'completed' and not row.get('deleted') and 'merge_job_id' not in row
        assert not _mark(cards, cid).exists


def test_a_held_account_keeps_but_hides_the_sources_of_a_deleted_merged_card(monkeypatch, cards, route):
    resume = _sealed_merge(monkeypatch, cards, 'gone', 'kept')
    _hold(cards)
    assert _delete(route, 'merged').status_code == 204
    assert resume()
    for cid in ('gone', 'kept'):
        assert _mark(cards, cid).to_dict()['legal_hold_deferred'] is True
        assert _rows(cards).document(cid).get().to_dict()['deleted'] is True
    row = _recording(cards).to_dict()
    assert len(row['claims']) == 2 and 'deleted_spans' not in row


@pytest.mark.parametrize('resumed', [False, True])
def test_a_merge_follows_speech_that_sync_moved_after_the_card_was_read(monkeypatch, cards, route, resumed):
    read = _card('gone', 0, 60)
    _rows(cards).document('merged').set(_card('merged', 0, 60))
    _rows(cards).document('synced').set({'id': 'synced', 'recording': True, 'claims': [_claim('gone', 0, 60)]})
    _rows(cards).document('rec').update({'claims': [_claim('kept', 90, 150)]})
    _rows(cards).document('gone').update({'v3_recording_ids': ['synced']})

    v3.transfer_claims(cards.uid, [read], {'id': 'merged'}, resumed=resumed, firestore_client=cards.client)
    assert _recording(cards, 'synced').to_dict()['claims'] == [_claim('merged', 0, 60)]
    assert _rows(cards).document('merged').get().to_dict()['v3_recording_ids'] == ['rec', 'synced']

    # The merged card's own delete finds the speech there too.
    assert _delete(route, 'merged').status_code == 204
    assert _recording(cards, 'synced').to_dict()['deleted_spans'] == [_claim('merged', 0, 60)]


def test_the_merged_card_lists_speech_that_sync_moved_before_the_resume(monkeypatch, cards, route):
    resume = _sealed_merge(monkeypatch, cards, 'gone', 'kept')
    _rows(cards).document('synced').set({'id': 'synced', 'recording': True, 'claims': [_claim('gone', 0, 60)]})
    _rows(cards).document('empty').set({'id': 'empty', 'recording': True, 'claims': []})
    _rows(cards).document('moved').set({'id': 'moved', 'recording': True, 'claims': [_claim('merged', 60, 70)]})
    _rows(cards).document('rec').update({'claims': [_claim('kept', 90, 150)]})
    _rows(cards).document('gone').update({'v3_recording_ids': ['synced', 'empty', 'moved']})

    assert resume()
    # A recording where no source holds speech is left out: the merged card's delete would cut it.
    assert _rows(cards).document('merged').get().to_dict()['v3_recording_ids'] == ['rec', 'moved', 'synced']
    assert _delete(route, 'merged').status_code == 204
    assert _recording(cards, 'synced').to_dict()['deleted_spans'] == [_claim('merged', 0, 60)]


@pytest.mark.parametrize('from_recordings', [True, False], ids=['card', 'old card'])
def test_a_merged_card_removed_by_another_merge_keeps_the_sources_a_lost_worker_left(
    monkeypatch, cards, from_recordings
):
    resume = _sealed_merge(monkeypatch, cards, 'gone', 'kept')
    if not from_recordings:
        _rows(cards).document('merged').set({'id': 'merged'})
    tombstones.record_deletion(cards.uid, 'merged')
    _mark(cards, 'merged').reference.update({'sync_merged_into': 'later'})  # as a merge marks what it removes
    _rows(cards).document('merged').delete()

    with pytest.raises(merge_job.MergeLeaseLost):
        resume()
    for cid in ('gone', 'kept'):
        assert _rows(cards).document(cid).get().exists and not _mark(cards, cid).exists


def test_a_claim_without_times_does_not_stop_a_resumed_merge(monkeypatch, cards):
    _rows(cards).document('rec').update({'claims': [{'conversation_id': 'gone'}, _claim('kept', 90, 150)]})
    assert _sealed_merge(monkeypatch, cards, 'gone')()
    assert _recording(cards).to_dict()['claims'] == [_claim('kept', 90, 150), {'conversation_id': 'merged'}]


def test_a_merge_leaves_the_block_when_the_merged_card_is_deleted_too(monkeypatch, cards, route):
    _busy(monkeypatch, route)
    _rows(cards).document('merged').set(_card('merged', 0, 60))
    assert _delete(route).status_code == 204
    # A delete under the account gate marks the card before it removes the row.
    cards.client.document(f'users/{cards.uid}/deleted_conversations/merged').set({'deleted_at': AT})
    with pytest.raises(v3.Conflict, match='merge_target_unavailable'):
        v3.transfer_claims(cards.uid, [_card('gone', 0, 60)], {'id': 'merged'}, firestore_client=cards.client)
    _assert_blocked(cards)


@pytest.mark.parametrize('order', ['delete, transfer', 'transfer, delete'])
def test_a_merge_that_takes_the_claim_takes_the_block_with_it(monkeypatch, cards, route, order):
    """The merged card is live and holds the interval now. The merge erases its source row before any runner comes."""
    _busy(monkeypatch, route)
    _rows(cards).document('merged').set(_card('merged', 0, 60))
    _rows(cards).document('rec').update({cuts.SEND_BLOCKED: [_claim('other', 170, 180)]})
    steps = [
        lambda: _delete(route),
        lambda: v3.transfer_claims(cards.uid, [_card('gone', 0, 60)], {'id': 'merged'}, firestore_client=cards.client),
    ]
    for step in steps if order == 'delete, transfer' else reversed(steps):
        step()
    _rows(cards).document('gone').delete()

    assert 'erased' in _drain_erasures(monkeypatch, route)
    row = _recording(cards).to_dict()
    assert row[cuts.SEND_BLOCKED] == [_claim('other', 170, 180)] and 'deleted_spans' not in row
    assert _claim('merged', 0, 60) in row['claims']


def _fill(monkeypatch, plane, *cids):
    """Bring the recording, or these documents, to the document size limit, to the byte. Returns the first."""
    refs = [_rows(plane).document(cid) for cid in cids or ('rec',)]
    for ref in refs:
        room = 1_048_576
        while room > 1:
            room //= 2
            try:
                ref.update({'transcript': 'x' * (len(ref.get().to_dict().get('transcript', '')) + room)})
            except InvalidArgument:
                pass
    commit = firestore.Transaction._commit

    def refuse_as_production_does(self):
        try:
            return commit(self)
        except InvalidArgument as error:
            assert 'maximum entity size' in str(error)
            raise InvalidArgument('cannot be written because its size exceeds the maximum allowed size') from error

    _replace_commit(monkeypatch, refuse_as_production_does)
    return refs[0]


@pytest.mark.parametrize('busy', [True, False])
def test_a_card_of_a_full_recording_is_accepted_and_its_cut_stays_owed(monkeypatch, cards, route, busy):
    ref = _fill(monkeypatch, cards)
    if busy:
        _busy(monkeypatch, route)
    full = metrics.DELETE_COMMITS.labels('accept', 'recording_full')
    before = full._value.get()
    marks = []
    for _ in range(3):
        answer = _delete(route)
        assert (answer.status_code, answer.headers['X-Omi-Delete-Outcome']) == (204, 'accepted_deferred')
        marks.append(_mark(cards).get('deleted_at'))
    assert marks[0] and len(set(marks)) == 1 and full._value.get() == before + 3
    assert _rows(cards).document('gone').get().get('deleted') is True
    row = _recording(cards).to_dict()
    assert cuts.SEND_BLOCKED not in row and 'deleted_spans' not in row and len(row['claims']) == 2

    owed = jobs.erasure_job_ref(cards.client, cards.uid, 'gone')
    with pytest.raises(tombstones.RecordingCutOwed):
        _drain_erasures(monkeypatch, route)
    assert owed.get().get('last_outcome') == 'failed' and _rows(cards).document('gone').get().exists

    ref.update({'transcript': ''})
    assert 'erased' in _drain_erasures(monkeypatch, route)
    _assert_cut(cards)
    assert not _rows(cards).document('gone').get().exists
    assert _delete(route).headers['X-Omi-Delete-Outcome'] == 'already_deleted'


@pytest.mark.parametrize('meanwhile', ['hold', 'gone'])
def test_what_lands_between_the_mark_and_the_accept_of_a_full_recording(monkeypatch, cards, route, meanwhile):
    ref = _fill(monkeypatch, cards)
    accept = tombstones.accept_deletion

    def late(*args, **kwargs):
        monkeypatch.setattr(tombstones, 'accept_deletion', accept)
        _hold(cards) if meanwhile == 'hold' else _rows(cards).document('gone').delete()
        return accept(*args, **kwargs)

    monkeypatch.setattr(tombstones, 'accept_deletion', late)
    register_account_gate_handlers(route.app)
    assert _delete(route).status_code == 409, 'released apps retry it'
    assert _mark(cards).exists and 'deleted_spans' not in _recording(cards).to_dict()
    again = _delete(route)
    outcome = 'held_deferred' if meanwhile == 'hold' else 'already_deleted'
    assert (again.status_code, again.headers['X-Omi-Delete-Outcome']) == (204, outcome)
    if meanwhile == 'hold':
        ref.update({'transcript': ''})
        assert 'erased' not in _drain_erasures(monkeypatch, route)
        assert 'deleted_spans' not in _recording(cards).to_dict() and _rows(cards).document('gone').get().exists


def test_a_full_recording_fails_a_delete_that_has_no_runner(monkeypatch, cards, route):
    """Nothing would come back for the cut, so this one must not look done."""
    ref = _fill(monkeypatch, cards)
    assert _delete(route, cascade=False).status_code == 500
    assert _mark(cards).exists and not jobs.erasure_job_ref(cards.client, cards.uid, 'gone').get().exists
    ref.update({'transcript': ''})
    assert _delete(route, cascade=False).status_code == 204
    _assert_cut(cards)


@pytest.mark.parametrize('path', [tombstones.record_deletion, tombstones.accept_deletion])
def test_a_recording_erased_during_the_delete_does_not_fail_it(monkeypatch, cards, path):
    erased = []
    commit = firestore.Transaction._commit

    def erase_first(self):
        if not erased and any('deleted_conversations' in write.update.name for write in self._write_pbs):
            erased.append(_rows(cards).document('rec').delete())
        return commit(self)

    _replace_commit(monkeypatch, erase_first)
    path(cards.uid, 'gone')
    assert erased and _mark(cards).exists and not _recording(cards).exists


@pytest.mark.parametrize('path', [tombstones.record_deletion, tombstones.accept_deletion])
def test_a_delete_takes_no_lock_on_a_recording(monkeypatch, cards, path):
    """A read inside its transaction would hold live speech up until the delete ends."""
    api, seen = cards.client._firestore_api, []
    read = api.batch_get_documents

    def watched(request, *args, **kwargs):
        seen.extend(('/'.join(name.split('/')[-2:]), bool(request.get('transaction'))) for name in request['documents'])
        return read(request, *args, **kwargs)

    monkeypatch.setattr(api, 'batch_get_documents', watched)
    path(cards.uid, 'gone')
    assert ('conversations/rec', False) in seen and ('conversations/rec', True) not in seen
    assert ('conversations/gone', True) in seen, 'the card itself is read in the transaction'


@pytest.mark.parametrize('lost', [Aborted, FailedPrecondition])
@pytest.mark.parametrize('path', [tombstones.record_deletion, tombstones.accept_deletion])
def test_a_delete_out_of_time_does_not_start_over(monkeypatch, cards, path, lost):
    """The client library repeats an aborted commit on its own and knows no deadline."""
    monkeypatch.setattr(tombstones, 'DELETE_RETRY_SECONDS', 0.0)
    tries = []

    def lose(self):
        tries.append(1)
        self._rollback()
        raise lost('speech landed first')

    _replace_commit(monkeypatch, lose)
    with pytest.raises(FirestoreContentionExhausted):
        path(cards.uid, 'gone')
    assert len(tries) == 1
    _assert_untouched(cards)


def test_a_cut_does_not_ask_again_for_audio_that_is_erased(cards):
    ref = _rows(cards).document('rec')
    ref.update({'status': 'completed', 'claims': [_claim('gone', 0, 60)], 'v3_audio_erased': True})
    tombstones.record_deletion(cards.uid, 'gone')
    row = ref.get().to_dict()
    assert row['deleted_spans'] == [_claim('gone', 0, 60)] and not row.get('v3_audio_purge_pending')


def test_live_speech_and_the_delete_of_its_earlier_card_both_land(cards):
    """The recording's writer reads and rewrites the whole row, as a live append does, five times as often.

    It holds the row for a production round trip. Nothing it adds is lost.
    """
    stop, landed, errors = threading.Event(), [], []
    ref = _rows(cards).document('rec')

    @firestore.transactional
    def append(tx, number):
        row = ref.get(transaction=tx).to_dict()
        time.sleep(0.03)
        lines = row['transcript_segments'] + [{'id': str(number), 'start': 200 + number, 'end': 201 + number}]
        tx.update(ref, {'transcript_segments': lines, 'finished_at': _at(201 + number)})

    def speak():
        number = 0
        while not stop.is_set() or number < 40:
            try:
                append(cards.client.transaction(), number)
            except Exception as error:  # surface a thread's failure
                errors.append(repr(error))
                return
            landed.append(str(number))
            number += 1
            time.sleep(0.05)

    writer = threading.Thread(target=speak)
    writer.start()
    try:
        for path in (tombstones.accept_deletion, tombstones.record_deletion):
            time.sleep(0.2)
            path(cards.uid, 'gone')
    finally:
        stop.set()
        writer.join(timeout=60)
    assert errors == [] and not writer.is_alive()
    _assert_cut(cards)
    lines = _recording(cards).to_dict()['transcript_segments']
    assert [line['id'] for line in lines] == landed
    # The live part of the recording is in neither list, so its audio is sent as before.
    assert all(span['end'] <= _at(60) for span in _recording(cards).to_dict()['deleted_spans'])


@pytest.mark.parametrize('path', [tombstones.record_deletion, tombstones.accept_deletion])
def test_speech_that_lands_before_a_delete_commits_is_kept(monkeypatch, cards, path):
    landed, plans = [], []
    commit = firestore.Transaction._commit
    planned = tombstones._plan_recordings

    def speak_first(self):
        if not landed and any('deleted_conversations' in write.update.name for write in self._write_pbs):
            landed.append(1)
            _rows(cards).document('rec').update(
                {'claims': [_claim('gone', 0, 60), _claim('kept', 90, 150), _claim('new', 160, 170)]}
            )
        return commit(self)

    _replace_commit(monkeypatch, speak_first)
    monkeypatch.setattr(tombstones, '_plan_recordings', lambda *a, **k: plans.append(1) or planned(*a, **k))
    path(cards.uid, 'gone')
    assert landed
    row = _recording(cards).to_dict()
    assert _claim('new', 160, 170) in row['claims'] and _claim('kept', 90, 150) in row['claims']
    assert _mark(cards).create_time == _recording(cards).update_time
    if path is tombstones.record_deletion:
        assert len(plans) == 2 and row['deleted_spans'] == [_claim('gone', 0, 60)] and len(row['claims']) == 2
    else:
        assert len(plans) == 1 and row[cuts.SEND_BLOCKED] == [_claim('gone', 0, 60)]


def test_a_live_card_is_blocked_only_up_to_what_it_held(cards):
    _rows(cards).document('gone').update({'status': 'in_progress'})
    tombstones.accept_deletion(cards.uid, 'gone')
    ref = _rows(cards).document('rec')
    ref.update({'transcript_segments': [{'id': 'later', 'start': 70, 'end': 75}], 'finished_at': _at(75)})
    _assert_blocked(cards)


@pytest.mark.parametrize('path', [tombstones.accept_deletion, tombstones.record_deletion])
def test_a_card_of_many_recordings_still_commits_whole(plane, monkeypatch, path):
    monkeypatch.setattr(tombstones, 'DELETE_RETRY_SECONDS', 300.0)
    rids = [f'r{number:04d}' for number in range(600)]
    batch = plane.client.bulk_writer()
    for number, rid in enumerate(rids):
        batch.set(
            _rows(plane).document(rid),
            {'recording': True, 'status': 'completed', 'claims': [_claim('gone', number, number + 1)]},
        )
    batch.close()
    _rows(plane).document('gone').set(_card('gone', 0, 600, *rids))
    path(plane.uid, 'gone')
    marked = _mark(plane).create_time
    changed = list(plane.client.get_all([_rows(plane).document(rid) for rid in rids], field_paths=['claims']))
    assert len(changed) == 600 and {snapshot.update_time for snapshot in changed} == {marked}


def _line(cid, start, end, text):
    return {'id': cid, 'text': text, 'is_user': True, 'start': float(start), 'end': float(end)}


@pytest.fixture
def talk_at_once(monkeypatch, cards):
    """A line of ``gone`` lies inside the time that ``kept`` holds of the same recording, so no cut covers it."""
    from database import conversations

    monkeypatch.setattr(conversations, 'sync_conversation_search_index_public', lambda *_: None)
    own, inside, rest = ' '.join(['garden'] * 30), 'a zebra in between', 'the zebra again'
    _rows(cards).document('rec').update(
        {
            'claims': [_claim('kept', 10, 50), _claim('gone', 12, 70)],
            'transcript_segments': [_line('a', 10, 50, own), _line('b', 12, 20, inside), _line('c', 55, 70, rest)],
        }
    )
    _rows(cards).document('gone').set(
        {**_card('gone', 12, 70), 'transcript_segments': [_line('b', 0, 8, inside), _line('c', 43, 58, rest)]}
    )
    kept = {
        **_card('kept', 10, 50),
        'summary_covers_through': _at(50),
        'v3_notes_written': True,
        'structured': {'title': 'About the zebra', 'overview': 'A zebra was mentioned.', 'sections': []},
        'transcript_segments': [_line('a', 0, 40, own)],
    }
    _rows(cards).document('kept').set(kept)
    return cards


def test_the_deleted_lines_no_cut_covers_are_marked_in_the_commit_of_the_mark(monkeypatch, talk_at_once):
    """Speech lands before the first commit, so the deletion starts over and marks the recording as it is then."""
    plane, commit, landed, written = talk_at_once, firestore.Transaction._commit, [], []

    def speak_first(self):
        names = {write.update.name.rsplit('/', 2)[-2]: write for write in self._write_pbs}
        mine = 'deleted_conversations' in names and any('v3_deleted_lines' in w.update.fields for w in self._write_pbs)
        if mine and not landed:
            landed.append(1)
            _rows(plane).document('rec').update({'v3_deleted_lines': [{'id': 'earlier'}], 'finished_at': _at(90)})
        done = commit(self)
        written.append(mine)
        return done

    _replace_commit(monkeypatch, speak_first)
    tombstones.record_deletion(plane.uid, 'gone')
    row = _recording(plane).to_dict()
    assert landed and written.count(True) == 1, 'the mark of the card and of its lines are one commit'
    assert [mark['id'] for mark in row['v3_deleted_lines']] == ['earlier', 'b'] and row['finished_at'] == _at(90)
    assert row['deleted_spans'] == [_claim('gone', 50, 70)] and row['claims'] == [_claim('kept', 10, 50)]
    assert 'zebra' not in str(row['v3_deleted_lines'])


def test_a_neighbour_gets_new_notes_only_after_the_erasure(monkeypatch, talk_at_once, route):
    from utils.conversations.v3 import triggers

    plane, woken = talk_at_once, []
    monkeypatch.setattr(triggers, 'enqueue', lambda uid, *, source, **_: woken.append(source))
    tombstones.record_deletion(plane.uid, 'gone')
    kept = _rows(plane).document('kept').get().to_dict()
    assert 'zebra' not in str(kept['structured']) and kept['v3_process_pending'] is True
    assert kept['v3_notes_after_erasure'] == ['gone'] == kept['v3_clean_of_deletions'] and not woken
    assert _mark(plane).to_dict()['v3_notes_beside'] == ['kept']

    assert _delete(route).status_code == 204
    assert not _rows(plane).document('gone').get().exists
    kept = _rows(plane).document('kept').get().to_dict()
    assert 'v3_notes_after_erasure' not in kept and kept['v3_process_pending'] is True
    assert woken == ['beside_deletion'] and 'v3_notes_beside' not in _mark(plane).to_dict()


@pytest.mark.parametrize('deleted', [True, False])
def test_a_summary_that_was_being_written_during_the_deletion_is_not_stored(monkeypatch, talk_at_once, deleted):
    """The page of the neighbour began its summary with the deleted words and ends after the deletion."""
    from database import conversations_v3_leases as leases
    from database.conversations_v3_processing import store_summary

    plane, kept = talk_at_once, _rows(talk_at_once).document('kept')
    monkeypatch.setattr('utils.conversations.v3.triggers.enqueue', lambda *_, **__: None)
    token = leases.acquire(plane.uid, 'summary-kept', firestore_client=plane.client)
    read, late = kept.get().update_time, {'title': 'A late zebra', 'overview': 'A zebra was mentioned.'}
    if not deleted:
        store_summary(plane.uid, 'kept', token, read, late, _at(50), firestore_client=plane.client)
        assert kept.get().get('structured.title') == 'A late zebra'
        return
    tombstones.record_deletion(plane.uid, 'gone')
    with pytest.raises(v3.Conflict, match='summary_source_changed'):
        store_summary(plane.uid, 'kept', token, read, late, _at(50), firestore_client=plane.client)
    assert 'zebra' not in str(kept.get().to_dict())


def test_a_conversation_of_another_device_is_found_by_its_time(monkeypatch, talk_at_once):
    """No recording in common: only the query of ``overlapping`` leads to it. One hours later is not touched."""
    from google.cloud.firestore_v1 import DocumentReference

    plane, kept = talk_at_once, _rows(talk_at_once).document('kept').get().to_dict()
    monkeypatch.setattr('utils.conversations.v3.triggers.enqueue', lambda *_, **__: None)
    heard = {**kept, 'v3_recording_ids': ['mac'], 'started_at': _at(60), 'finished_at': _at(120)}
    heard['transcript_segments'] = [_line('m', 0, 10, 'the zebra again'), _line('n', 11, 60, ' '.join(['garden'] * 30))]
    _rows(plane).document('elsewhere').set({**heard, 'id': 'elsewhere'})
    _rows(plane).document('mac').set(
        {
            **_rows(plane).document('rec').get().to_dict(),
            'claims': [_claim('elsewhere', 60, 120)],
            'transcript_segments': [_line('m', 60, 70, 'the zebra again')],
        }
    )
    _rows(plane).document('later').set({**heard, 'id': 'later', 'started_at': _at(7200), 'finished_at': _at(7260)})
    owed, update = [], DocumentReference.update

    def watched(self, patch, *args, **kwargs):
        owed.append(_mark(plane).to_dict().get('v3_beside_unchecked'))
        return update(self, patch, *args, **kwargs)

    monkeypatch.setattr(DocumentReference, 'update', watched)
    tombstones.record_deletion(plane.uid, 'gone')
    row = _rows(plane).document('elsewhere').get().to_dict()
    assert row['structured']['title'] == '' and row['v3_process_pending'] is True and 'zebra' not in str(row)
    assert [mark['id'] for mark in _rows(plane).document('mac').get().to_dict()['v3_deleted_lines']] == ['m']
    assert _rows(plane).document('later').get().to_dict()['structured'] == kept['structured']
    assert owed[0]['recordings'] and 'left' not in owed[0], 'written with the mark'
    assert 'v3_beside_unchecked' not in _mark(plane).to_dict()


@pytest.fixture
def no_room(monkeypatch, talk_at_once):
    """The recording has no room for the ids of deleted lines, so the conversation beside must name them."""
    monkeypatch.setattr('database.conversation_headroom.needs_space', lambda row, *_: UNREAD_LINES in row)
    monkeypatch.setattr('utils.conversations.v3.triggers.enqueue', lambda *_, **__: None)
    return talk_at_once


def _unmarked(plane, cid):
    row = _rows(plane).document(cid).get().to_dict()
    assert 'zebra' not in str(row)
    return [mark['ids'] for mark in row['v3_beside_unmarked']]


def test_a_second_delete_keeps_the_line_the_first_could_not_mark(monkeypatch, no_room):
    """The first one ends after its commit. The recording is cut by then, so only its marker knows the line."""
    with monkeypatch.context() as patch:
        patch.setattr(beside_deletion, '_look', lambda *_: False)
        tombstones.record_deletion(no_room.uid, 'gone')
    owed = _mark(no_room).get(UNCHECKED)['unmarked']
    assert [mark['ids'] for mark in owed] == [['b']]
    tombstones.record_deletion(no_room.uid, 'gone')
    assert _unmarked(no_room, 'kept') == [['b']]


def test_a_conversation_merged_before_the_check_ends_is_checked_where_it_went(monkeypatch, no_room):
    plane, rows = no_room, _rows(no_room)
    kept = rows.document('kept').get().to_dict()
    with monkeypatch.context() as patch:
        patch.setattr(beside_deletion, '_clean', lambda *_: 1 / 0)
        tombstones.record_deletion(plane.uid, 'gone')
    assert _mark(plane).get(UNCHECKED)['left'] == ['kept']
    joined = {**kept, 'id': 'joined', 'finished_at': _at(150)}
    joined['transcript_segments'] = [*kept['transcript_segments'], _line('b', 2, 10, 'a zebra in between')]
    rows.document('joined').set(joined)
    v3.transfer_claims(plane.uid, [kept], joined, firestore_client=plane.client)
    _mark(plane, 'kept').reference.set({'kept_by_merge': True, 'sync_merged_into': 'joined'})
    rows.document('kept').delete()
    _mark(plane).reference.update({f'{UNCHECKED}.until': _at(0)})
    assert beside_deletion.finish_neighbours(plane.uid, ['gone'], firestore_client=plane.client) is True
    assert _unmarked(plane, 'joined') == [['b']]


@pytest.mark.parametrize('odd', [float('inf'), 'not a time', 'plain section'])
def test_odd_stored_words_do_not_block_the_delete_route(talk_at_once, route, odd):
    rows = _rows(talk_at_once)
    gone = rows.document('gone')
    if odd == 'plain section':
        gone.update({'structured': {'sections': ['a text']}})
    else:
        lines = gone.get().get('transcript_segments')
        lines[0]['end'] = odd
        gone.update({'transcript_segments': lines})
    assert _delete(route).status_code == 204
    assert not gone.get().exists and _mark(talk_at_once).exists
    assert _recording(talk_at_once).get('deleted_spans') == [_claim('gone', 50, 70)]
    if odd != 'plain section':
        assert _mark(talk_at_once).get(UNCHECKED)['recordings'] == ['rec']


def test_merge_donor_does_not_mark_lines_or_change_the_survivor(talk_at_once):
    rows = _rows(talk_at_once)
    rows.document('gone').update({'sync_merged_into': 'kept'})
    before = rows.document('kept').get()
    tombstones.record_deletion(talk_at_once.uid, 'gone', kept_by_merge=True)
    mark = _mark(talk_at_once).to_dict()
    assert mark['kept_by_merge'] and UNCHECKED not in mark and WAITING_NOTES not in mark
    assert UNREAD_LINES not in _recording(talk_at_once).to_dict()
    assert rows.document('kept').get().update_time == before.update_time


def test_deleting_one_copy_keeps_the_other_devices_entry(cards, route):
    rows = _rows(cards)
    for cid, rid in [('gone', 'rec'), ('kept', 'mac')]:
        lines = [_line(rid, 0, 25, 'The carpenter recommends oak cabinets for the kitchen')]
        rows.document(rid).set(
            {
                'id': rid,
                'recording': True,
                'status': 'completed',
                'started_at': AT,
                'claims': [_claim(cid, 0, 25)],
                'transcript_segments': lines,
            }
        )
        rows.document(cid).set(
            {
                **_card(cid, 0, 25, rid),
                'transcript_segments': lines,
                'structured': {'title': 'Kitchen', 'overview': 'Oak cabinets'},
                'v3_notes_written': True,
            }
        )
    before = rows.document('kept').get()
    assert _delete(route).status_code == 204
    assert not rows.document('gone').get().exists
    assert rows.document('kept').get().to_dict() == before.to_dict()
    assert UNREAD_LINES not in _recording(cards, 'mac').to_dict()


@pytest.fixture
def merged_card(cards, purge_tasks):  # noqa: F811  (pytest fixture)
    """The deleted card was cut from two recordings, one of them only its own, and has two merged sources."""
    _rows(cards).document('own').set({'recording': True, 'status': 'completed', 'claims': [_claim('gone', 0, 60)]})
    _rows(cards).document('source').set({'deleted': True, 'sync_merged_into': 'gone'})
    words = {'structured': {'title': 'synthetic'}, 'transcript_segments': [{'text': 'synthetic'}]}
    _rows(cards).document('gone').set(
        {**_card('gone', 0, 60, 'own', 'rec'), **words, 'sync_merged_from': ['source', 'lost']}
    )
    return cards


def _owed_audio(plane, cid='gone'):
    return later._delete_ref(plane.client, plane.uid, cid).get()


def _record(plane, cid='gone'):
    with deletion_batch_purge.deferred_batch_purges(plane.uid):
        tombstones.record_deletion(plane.uid, cid, expected_exists=True)


def _parts(plane):
    """All that one delete writes, except its two purge jobs, which a repeat arms again."""
    return [_mark(plane), _rows(plane).document('gone').get(), *_recordings(plane), _owed_audio(plane)]


def _recordings(plane):
    return [_recording(plane, 'own'), _recording(plane)]


def _assert_whole(plane):
    mark, row, own, _, owed = parts = _parts(plane)
    # The comparison with the conversations beside it follows, and writes to the marker again.
    assert {mark.create_time} == {part.update_time for part in parts[1:]}, 'one commit'
    assert row.get('deleted') is True and mark.get(later.UNRESOLVED_SOURCES) == ['lost']
    assert own.get('claims') == [] and own.get('v3_audio_purge_pending') is True
    assert own.get('deleted_spans') == [_claim('gone', 0, 60)]
    _assert_cut(plane)
    assert _recording(plane).get('v3_audio_purge_pending') is False, 'another card still plays it'
    assert owed.get('conversation_ids') == ['source', 'gone']


def test_one_commit_hides_a_merged_card_cuts_its_recordings_and_owes_its_sources(merged_card):
    _record(merged_card)
    _assert_whole(merged_card)
    first = _parts(merged_card)
    _record(merged_card)
    _, row, *recordings, owed = _parts(merged_card)
    assert [part.update_time for part in (row, *recordings, owed)] == [part.update_time for part in first[1:]]
    assert _mark(merged_card).to_dict() == first[0].to_dict()


def test_a_lost_commit_reply_repeats_nothing(monkeypatch, merged_card):
    commit, tries = firestore.Transaction._commit, []

    def lose_the_reply(self):
        ours = any('deleted_conversations' in write.update.name for write in self._write_pbs)
        result = commit(self)
        if ours:
            tries.append(_parts(merged_card))
            if len(tries) == 1:
                raise Aborted('the reply was lost')
        return result

    _replace_commit(monkeypatch, lose_the_reply)
    _record(merged_card)
    assert len(tries) == 2
    (mark, *first), (again, *second) = tries
    assert [part.update_time for part in first] == [part.update_time for part in second]
    mark, again = mark.to_dict(), again.to_dict()
    assert mark.pop(UNCHECKED).keys() == again.pop(UNCHECKED).keys() and mark == again
    assert mark[later.UNRESOLVED_SOURCES] == ['lost']


def test_a_failed_commit_leaves_a_merged_card_and_all_its_parts_alone(monkeypatch, merged_card):
    before = [(part.exists, part.to_dict(), part.update_time) for part in _parts(merged_card)]
    with monkeypatch.context() as lost:
        lost.setattr(firestore.Transaction, '_commit', lambda self: (_ for _ in ()).throw(SystemError('lost')))
        with pytest.raises(SystemError):
            _record(merged_card)
    assert [(part.exists, part.to_dict(), part.update_time) for part in _parts(merged_card)] == before
    _record(merged_card)
    _assert_whole(merged_card)


def test_a_full_merged_card_gives_up_its_words_and_still_goes_in_one_commit(monkeypatch, merged_card):
    _fill(monkeypatch, merged_card, 'gone')
    _record(merged_card)
    _assert_whole(merged_card)
    assert not {'structured', 'transcript_segments'} & _rows(merged_card).document('gone').get().to_dict().keys()


def test_a_full_recording_does_not_cost_a_card_with_room_its_words(monkeypatch, merged_card):
    _fill(monkeypatch, merged_card)
    with pytest.raises(tombstones.RecordingCutOwed):
        _record(merged_card)
    row = _rows(merged_card).document('gone').get().to_dict()
    assert row['deleted'] is True and row['transcript_segments'] and row['v3_recording_ids'] == ['own', 'rec']
    assert all('deleted_spans' not in recording.to_dict() for recording in _recordings(merged_card))
    assert _mark(merged_card).get(later.UNRESOLVED_SOURCES) == ['lost']


def test_a_full_card_of_a_full_recording_is_hidden_and_its_cut_stays_owed(monkeypatch, merged_card):
    ref = _fill(monkeypatch, merged_card, 'rec', 'gone')
    with pytest.raises(tombstones.RecordingCutOwed):
        _record(merged_card)
    assert _rows(merged_card).document('gone').get().get('deleted') is True
    assert all('deleted_spans' not in recording.to_dict() for recording in _recordings(merged_card))
    ref.update({'transcript': ''})
    _record(merged_card)
    _assert_cut(merged_card)
    assert _recording(merged_card, 'own').get('v3_audio_purge_pending') is True


def test_the_largest_delete_reads_first_and_commits_whole(plane, monkeypatch, purge_tasks):  # noqa: F811
    monkeypatch.setattr(tombstones, 'DELETE_RETRY_SECONDS', 300.0)
    rids = [f'r{number:04d}' for number in range(600)]
    sources = [f's{number:04d}' for number in range(200)]
    batch = plane.client.bulk_writer()
    for number, rid in enumerate(rids):
        claims = [_claim('gone', number, number + 1), *(_claim(f'kept-{n}', 1000 + n, 1001 + n) for n in range(20))]
        batch.set(_rows(plane).document(rid), {'recording': True, 'status': 'completed', 'claims': claims})
    for source in sources[::2]:
        batch.set(_rows(plane).document(source), {'deleted': True, 'sync_merged_into': 'gone'})
    batch.close()
    card = {**_card('gone', 0, 600, *rids), 'sync_merged_from': sources, 'sync_batch_session_id': 'synthetic'}
    _rows(plane).document('gone').set(card)

    plan, commit, sizes, open_transactions = cuts.plan_cut, firestore.Transaction._commit, [], []
    begin = firestore.Transaction._begin

    def begun(self, *args, **kwargs):
        open_transactions.append(self)
        return begin(self, *args, **kwargs)

    def last_read(*args, **kwargs):
        writes = plan(*args, **kwargs)
        assert not open_transactions[-1]._write_pbs, 'the client refuses a transactional read after a write itself'
        return writes

    def measured(self):
        if any('deleted_conversations' in write.update.name for write in self._write_pbs):
            sizes.append((len(self._write_pbs), sum(type(write).pb(write).ByteSize() for write in self._write_pbs)))
        return commit(self)

    monkeypatch.setattr(firestore.Transaction, '_begin', begun)
    monkeypatch.setattr(cuts, 'plan_cut', last_read)
    _replace_commit(monkeypatch, measured)
    _record(plane)
    print('writes, bytes:', sizes)
    [(count, size)] = sizes
    assert count <= len(rids) + 7, 'merged sources add no write'
    assert size < 10 << 20, 'the request limit of Firestore'
    marked = _mark(plane)
    changed = list(plane.client.get_all([_rows(plane).document(rid) for rid in rids], field_paths=['claims']))
    parts = [*changed, _rows(plane).document('gone').get(), _owed_audio(plane)]
    assert {part.update_time for part in parts} == {marked.create_time}
    assert marked.get(later.UNRESOLVED_SOURCES) == sources[1::2]
    assert _owed_audio(plane).get('conversation_ids') == [*sources[::2], 'gone']


@pytest.fixture
def full_source(monkeypatch, cards):
    """A merged source with no room for the flag. Its parent's delete reaches it after the account gate is gone."""
    words = {'structured': {'title': 'synthetic'}, 'transcript_segments': [{'text': 'synthetic'}]}
    _rows(cards).document('source').set({'id': 'source', 'sync_merged_into': 'gone', **words})
    _rows(cards).document('gone').update({'sync_merged_from': ['source']})
    monkeypatch.setattr(merge_conversations, 'delete_vector', MagicMock())
    monkeypatch.setattr(merge_conversations, 'delete_conversation_audio_files', MagicMock())
    _fill(monkeypatch, cards, 'source')
    return cards


def _held_count():
    return metrics.DELETE_COMMITS.labels('delete', 'held')._value.get()


def _assert_source_untouched(plane, before):
    row = _rows(plane).document('source').get()
    assert (row.to_dict(), row.update_time) == (before.to_dict(), before.update_time)
    assert row.get('transcript_segments') and not _mark(plane, 'source').exists


def test_a_hold_keeps_the_words_of_a_full_row_and_its_release_ends_that(full_source):
    before, held = _rows(full_source).document('source').get(), _held_count()
    _hold(full_source)
    with pytest.raises(legal_holds.LegalHoldActive):
        tombstones.record_deletion(full_source.uid, 'source')
    _assert_source_untouched(full_source, before)
    assert _held_count() == held + 1
    _hold(full_source, active=False)
    tombstones.record_deletion(full_source.uid, 'source')
    row = _rows(full_source).document('source').get().to_dict()
    assert row['deleted'] is True and not {'structured', 'transcript_segments'} & row.keys()
    assert _mark(full_source, 'source').exists


def test_a_hold_that_lands_at_the_commit_of_a_full_row_keeps_its_words(monkeypatch, full_source):
    before, landed, commit = _rows(full_source).document('source').get(), [], firestore.Transaction._commit

    def hold_first(self):
        drops_words = any('structured' in write.update_mask.field_paths for write in self._write_pbs)
        if drops_words and not landed:
            landed.append(1)
            self._rollback()
            _hold(full_source)
            raise Aborted('the hold changed what this read')
        return commit(self)

    _replace_commit(monkeypatch, hold_first)
    with pytest.raises(legal_holds.LegalHoldActive):
        tombstones.record_deletion(full_source.uid, 'source')
    assert landed
    _assert_source_untouched(full_source, before)


def test_the_hold_is_read_in_the_transaction_that_drops_the_words(monkeypatch, full_source):
    api, seen = full_source.client._firestore_api, []
    read = api.batch_get_documents

    def watched(request, *args, **kwargs):
        seen.extend((name.split('/')[-2], bool(request.get('transaction'))) for name in request['documents'])
        return read(request, *args, **kwargs)

    monkeypatch.setattr(api, 'batch_get_documents', watched)
    tombstones.record_deletion(full_source.uid, 'source')
    assert seen.count((legal_holds.LEGAL_HOLDS_COLLECTION, True)) == 1, 'only the attempt that drops words reads it'
    assert (legal_holds.LEGAL_HOLDS_COLLECTION, False) not in seen


@pytest.mark.parametrize('unreadable', ['malformed', 'unavailable'])
def test_a_hold_that_cannot_be_read_keeps_the_words_of_a_full_row(monkeypatch, full_source, unreadable):
    before = _rows(full_source).document('source').get()
    if unreadable == 'malformed':
        hold = full_source.client.collection(legal_holds.LEGAL_HOLDS_COLLECTION).document(full_source.uid)
        hold.set({'active': False})
        refused = legal_holds.LegalHoldAuthorityUnavailable
    else:
        refused = ServiceUnavailable
        monkeypatch.setattr(tombstones, '_held', lambda *_: (_ for _ in ()).throw(ServiceUnavailable('no answer')))
    with pytest.raises(refused):
        tombstones.record_deletion(full_source.uid, 'source')
    _assert_source_untouched(full_source, before)


def test_a_cleanup_refused_for_a_hold_stays_owed_and_waits_an_hour(monkeypatch, full_source, route):
    """The hold lands after the runner checked for one. The parent and its other sources wait with this one."""
    before = _rows(full_source).document('source').get()
    erase = route.routes.delete_conversation_and_frame_evidence

    def with_its_sources(uid, cid):
        full_source.client.collection(legal_holds.LEGAL_HOLDS_COLLECTION).document(uid).set(landing[0])
        tombstones.record_deletion(uid, 'source')
        return erase(uid, cid)

    _hold(full_source)
    active = full_source.client.collection(legal_holds.LEGAL_HOLDS_COLLECTION).document(full_source.uid).get().to_dict()
    _hold(full_source, active=False)
    landing = [active]
    monkeypatch.setattr(route.routes, 'delete_conversation_and_frame_evidence', with_its_sources)
    _busy(monkeypatch, route)
    assert _delete(route).status_code == 204
    owed = jobs.erasure_job_ref(full_source.client, full_source.uid, 'gone')
    assert _drain_erasures(monkeypatch, route, passes=1) == ['held']
    _assert_source_untouched(full_source, before)
    row = owed.get().to_dict()
    assert row['last_outcome'] == 'held' and row['due_at'] >= jobs._now() + timedelta(minutes=59)
    assert _rows(full_source).document('gone').get().exists

    landing[0] = {**active, 'active': False}
    _hold(full_source, active=False)
    assert 'erased' in _drain_erasures(monkeypatch, route)
    assert _mark(full_source, 'source').exists and not owed.get().exists


def test_a_delete_without_a_runner_answers_an_error_under_a_hold_and_a_repeat_finishes(monkeypatch, full_source, route):
    """The hold lands when the account gate is gone, just before the merged source goes."""
    before = _rows(full_source).document('source').get()
    register_account_gate_handlers(route.app)
    erase, landing = route.routes.delete_conversation_and_frame_evidence, [True]

    def with_its_sources(uid, cid):
        if landing:
            landing.clear()
            _hold(full_source)
        tombstones.record_deletion(uid, 'source')
        return erase(uid, cid)

    monkeypatch.setattr(route.routes, 'delete_conversation_and_frame_evidence', with_its_sources)
    answer = _delete(route, cascade=False)
    assert answer.status_code == 409 and answer.json() == {'detail': 'account_gate_busy'}
    assert 'X-Omi-Delete-Outcome' not in answer.headers
    _assert_source_untouched(full_source, before)
    assert _rows(full_source).document('gone').get().exists

    _hold(full_source, active=False)
    assert _delete(route, cascade=False).status_code == 204
    assert _mark(full_source, 'source').exists and not _rows(full_source).document('gone').get().exists


def _sync_row(cid, start, locked):
    return {
        'id': cid,
        'is_locked': locked,
        'source': 'omi',
        'status': 'completed',
        'started_at': _at(start),
        'finished_at': _at(start + 20),
        'sync_content_revision': 1,
        'transcript_segments': [{'id': cid, 'start': 0, 'end': 20, 'text': 'Synthetic speech ' + cid}],
    }


def _sync_bridge(plane, locked):
    @firestore.transactional
    def merge(tx):
        return assign_in_transaction(
            tx,
            plane.client.collection('users').document(plane.uid),
            _sync_row('a', 90, locked),
            candidate_id='b',
            decode=deepcopy,
            encode=deepcopy,
            invalidate=lambda _: None,
        )

    return merge(plane.client.transaction())


def _delete_state(plane):
    # Compare update times too, so a rewrite with identical contents cannot pass.
    user = plane.client.collection('users').document(plane.uid)
    collections = [
        user.collection(name)
        for name in (
            'conversations',
            'deleted_conversations',
            'memories',
            'action_items',
            'people',
            'conversation_history',
        )
    ] + [
        plane.client.collection(name)
        for name in (
            jobs.COLLECTION,
            jobs.ERASURE_COLLECTION,
            jobs.PARTIAL_ERASURE_COLLECTION,
            jobs.SESSION_AUDIO_COLLECTION,
        )
    ]
    return {
        doc.reference.path: (doc.update_time, doc.to_dict())
        for collection in collections
        for doc in collection.stream()
    }


@pytest.mark.parametrize('locked', [False, True])
@pytest.mark.parametrize('road', ['cascade', 'partial', 'busy', 'held', 'held_partial'])
@pytest.mark.parametrize('when', ['before_request', 'before_commit'])
def test_sync_wins_before_conditional_delete(monkeypatch, plane, route, locked, road, when):
    monkeypatch.setattr(merge_conversations, 'delete_conversation_audio_files', MagicMock())
    monkeypatch.setattr(merge_conversations, 'delete_vector', MagicMock())
    rows = _rows(plane)
    for cid, start in [('a', 0), ('b', 180), ('c', 7200)]:
        rows.document(cid).set(_sync_row(cid, start, locked))
    user = plane.client.collection('users').document(plane.uid)
    for name in ('memories', 'action_items', 'people', 'conversation_history'):
        user.collection(name).document('linked-b').set({'conversation_id': 'b'})
    revision = rows.document('a').get().update_time
    independent = rows.document('c').get()
    cascade = not road.endswith('partial')
    if road == 'busy':
        _busy(monkeypatch, route)
    elif road.startswith('held'):
        _hold(plane)
    merged = {}

    def merge():
        result, _, _ = _sync_bridge(plane, locked)
        assert result['id'] == 'a' and 'b' in result['sync_merged_from']
        assert rows.document('b').get().get('sync_merged_into') == 'a'
        merged.update(_delete_state(plane))

    if when == 'before_request':
        merge()
    else:
        commit = firestore.Transaction._commit

        def merge_at_commit(self):
            if not merged and any('deleted_conversations' in write.update.name for write in self._write_pbs):
                self._rollback()  # release the emulator's pessimistic locks before letting sync win
                merge()
                raise Aborted('sync committed first')
            return commit(self)

        _replace_commit(monkeypatch, merge_at_commit)

    for _ in range(2):
        answer = _delete(route, 'a', cascade=cascade, revision=revision)
        assert (answer.status_code, answer.text) == (412, '{"detail":"conversation_revision_changed"}')
        assert merged and _delete_state(plane) == merged
        for effect in (
            merge_conversations.delete_vector,
            merge_conversations.delete_conversation_audio_files,
            route.routes.delete_privacy_conversation_audio,
            route.routes.delete_owner_prompt_embedding_cache,
            route.routes.delete_vector,
            route.routes.delete_transcript_chunk_vectors,
            route.routes.delete_conversation_screen_frames,
            route.routes.record_product_event,
        ):
            effect.assert_not_called()

    fresh = rows.document('a').get().update_time
    answer = _delete(route, 'a', cascade=cascade, revision=fresh)
    assert answer.status_code == 204 and _mark(plane, 'a').exists
    assert rows.document('c').get().update_time == independent.update_time
    accepted = _delete_state(plane)
    again = _delete(route, 'a', cascade=cascade, revision=fresh)
    assert (again.status_code, again.headers['X-Omi-Delete-Outcome']) == (204, 'already_deleted')
    assert _delete_state(plane) == accepted
    route.routes.record_product_event.assert_called_once()


@pytest.mark.parametrize('road', ['cascade', 'partial', 'busy', 'held', 'held_partial'])
def test_conditional_delete_wins_before_sync(monkeypatch, plane, route, road):
    rows = _rows(plane)
    for cid, start in [('a', 0), ('b', 180), ('c', 7200)]:
        rows.document(cid).set(_sync_row(cid, start, True))
    donor = rows.document('b').get()
    if road == 'busy':
        _busy(monkeypatch, route)
    if road.startswith('held'):
        _hold(plane)
    answer = _delete(route, 'a', cascade=not road.endswith('partial'), revision=rows.document('a').get().update_time)
    assert answer.status_code == 204
    before = _delete_state(plane)
    with pytest.raises(SyncAssignmentSuperseded):
        _sync_bridge(plane, True)
    assert _delete_state(plane) == before
    assert rows.document('b').get().update_time == donor.update_time


@pytest.mark.parametrize('road', ['cascade', 'partial', 'busy', 'held', 'held_partial'])
def test_conditional_size_retry_rechecks_the_card(monkeypatch, cards, route, road):
    if road == 'busy':
        _busy(monkeypatch, route)
    if road.startswith('held'):
        _hold(cards)
    ref = _rows(cards).document('gone')
    revision = ref.get().update_time
    changed = {}
    commit = firestore.Transaction._commit

    def fill_then_change(self):
        if not changed and any('deleted_conversations' in write.update.name for write in self._write_pbs):
            self._rollback()
            ref.update({'sync_merged_from': ['another']})
            changed.update(_delete_state(cards))
            raise InvalidArgument('cannot be written because its size exceeds the maximum allowed size')
        return commit(self)

    _replace_commit(monkeypatch, fill_then_change)
    answer = _delete(route, cascade=not road.endswith('partial'), revision=revision)
    assert answer.status_code == 412 and changed and _delete_state(cards) == changed
    _assert_untouched(cards)
    route.routes.record_product_event.assert_not_called()


@pytest.mark.parametrize('busy', [True, False])
def test_conditional_full_recording_keeps_the_debt_through_a_lost_reply(monkeypatch, cards, route, busy):
    full = _fill(monkeypatch, cards)
    if busy:
        _busy(monkeypatch, route)
    revision = _rows(cards).document('gone').get().update_time
    first = _delete(route, revision=revision)
    assert (first.status_code, first.headers['X-Omi-Delete-Outcome']) == (204, 'accepted_deferred')
    owed = jobs.erasure_job_ref(cards.client, cards.uid, 'gone')
    assert owed.get().exists and _mark(cards).get('owner_delete.revision') == revision
    with pytest.raises(tombstones.RecordingCutOwed):
        _drain_erasures(monkeypatch, route)
    assert owed.get().get('last_outcome') == 'failed'
    state = _delete_state(cards)
    assert _delete(route, revision=revision).headers['X-Omi-Delete-Outcome'] == 'already_deleted'
    assert _delete_state(cards) == state
    full.update({'transcript': ''})
    assert 'erased' in _drain_erasures(monkeypatch, route)
    _assert_cut(cards)
    assert not owed.get().exists
    assert _delete(route, revision=revision).headers['X-Omi-Delete-Outcome'] == 'already_deleted'
    route.routes.record_product_event.assert_called_once()
