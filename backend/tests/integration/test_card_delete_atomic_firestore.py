"""A card's delete mark and what it writes to its recordings are one commit, on real Firestore transactions.

A vendor send checks the recording. Between two commits it would still see the deleted interval as live.
"""

from datetime import datetime, timedelta, timezone
import threading
import time

from fastapi.testclient import TestClient
from google.api_core.exceptions import Aborted
from google.cloud import firestore
import pytest

from database import conversation_batch_purge_jobs as jobs
from database import conversation_tombstones as tombstones
from database import legal_holds
from database import privacy_check_metrics as metrics
from database import recording_cuts as cuts
from tests.integration.test_conversation_batch_purge_emulator import (  # noqa: F401
    _drain_erasures,
    plane,
    route,
)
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
def cards(plane):
    """Two finished cards of one recording that is still going."""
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


def _delete(route, cid='gone', *, cascade=True):
    with TestClient(route.app, raise_server_exceptions=False) as client:
        return client.delete(f'/v1/conversations/{cid}' + ('?cascade=true' if cascade else ''))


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
    assert _mark(cards).update_time == _recording(cards).update_time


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
    assert _mark(cards).update_time == _recording(cards).update_time


@pytest.mark.parametrize('path', [tombstones.record_deletion, tombstones.accept_deletion])
def test_a_repeated_delete_writes_the_recording_once(cards, path):
    path(cards.uid, 'gone')
    first = _recording(cards)
    path(cards.uid, 'gone')
    again = _recording(cards)
    assert again.to_dict() == first.to_dict() and again.update_time == first.update_time


@pytest.mark.parametrize('accepted', [False, True])
def test_lost_contention_answers_a_retry_and_the_retry_finishes(monkeypatch, cards, route, accepted):
    register_account_gate_handlers(route.app)
    if accepted:
        _busy(monkeypatch, route)
    commit = firestore.Transaction._commit

    def lose_the_delete(self):
        if any('deleted_conversations' in write.update.name for write in self._write_pbs):
            self._rollback()  # an aborted transaction holds no lock
            raise Aborted('synthetic contention')
        return commit(self)

    monkeypatch.setattr(tombstones, 'DELETE_RETRY_SECONDS', 1.0)
    path = 'accept' if accepted else 'delete'
    refusals, conflicts = metrics.DELETE_COMMITS.labels(path, 'refused'), metrics.DELETE_CONFLICTS.labels(path)
    before = refusals._value.get(), conflicts._value.get()
    with monkeypatch.context() as contended:
        contended.setattr(firestore.Transaction, '_commit', lose_the_delete)
        started = time.monotonic()
        refused = _delete(route)
        waited = time.monotonic() - started
    assert (refused.status_code, refused.json()) == (409, {'detail': 'account_gate_busy'}), 'released apps retry it'
    assert waited < 20, 'released apps stop reading after 30 s'
    assert refusals._value.get() == before[0] + 1 and conflicts._value.get() > before[1]
    _assert_untouched(cards)

    assert _delete(route).status_code == 204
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
def test_a_hold_released_during_the_delete_still_ends_in_a_cut(monkeypatch, cards, route, cascade):
    accept = tombstones.accept_deletion

    def released_first(*args, **kwargs):
        _hold(cards, active=False)
        accept(*args, **kwargs)
        _assert_blocked(cards)

    monkeypatch.setattr(tombstones, 'accept_deletion', released_first)
    _hold(cards)
    assert _delete(route, cascade=cascade).status_code == 204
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

    monkeypatch.setattr(firestore.Transaction, '_commit', move_first)
    path(cards.uid, 'gone')
    assert moved
    field = 'deleted_spans' if path is tombstones.record_deletion else cuts.SEND_BLOCKED
    assert _recording(cards, 'next').to_dict()[field] == [_claim('gone', 0, 60)]
    assert field not in _recording(cards).to_dict()


def test_live_speech_never_waits_for_the_delete_of_its_earlier_card(cards):
    """The recording's writer reads and rewrites the whole row, as a live append does, five times as often.

    It holds the row for a production round trip. Nothing it adds is lost, and nothing it adds comes late.
    """
    stop, waits, errors = threading.Event(), [], []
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
            started = time.monotonic()
            try:
                append(cards.client.transaction(), number)
            except Exception as error:  # surface a thread's failure
                errors.append(repr(error))
                return
            waits.append(time.monotonic() - started)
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
    assert [line['id'] for line in lines] == [str(number) for number in range(len(waits))]
    # A lock held by the delete would cost the writer about two seconds here.
    assert max(waits) < 1, max(waits)
    # The live part of the recording is in neither list, so its audio is sent as before.
    assert all(span['end'] <= _at(60) for span in _recording(cards).to_dict()['deleted_spans'])


@pytest.mark.parametrize('path', [tombstones.record_deletion, tombstones.accept_deletion])
def test_speech_that_lands_before_a_delete_commits_is_kept(monkeypatch, cards, path):
    landed, plans = [], []
    commit = firestore.Transaction._commit
    planned = tombstones._plan_recordings

    def speak_first(self):
        if not landed and any('deleted_conversations' in write.update.name for write in self._write_pbs):
            started = time.monotonic()
            _rows(cards).document('rec').update(
                {'claims': [_claim('gone', 0, 60), _claim('kept', 90, 150), _claim('new', 160, 170)]}
            )
            landed.append(time.monotonic() - started)
        return commit(self)

    monkeypatch.setattr(firestore.Transaction, '_commit', speak_first)
    monkeypatch.setattr(tombstones, '_plan_recordings', lambda *a, **k: plans.append(1) or planned(*a, **k))
    path(cards.uid, 'gone')
    # The write did not wait for the delete's transaction to end.
    assert landed and landed[0] < 1
    row = _recording(cards).to_dict()
    assert _claim('new', 160, 170) in row['claims'] and _claim('kept', 90, 150) in row['claims']
    assert _mark(cards).update_time == _recording(cards).update_time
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
def test_a_card_of_many_recordings_still_commits_whole(plane, path):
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
    marked = _mark(plane).update_time
    changed = list(plane.client.get_all([_rows(plane).document(rid) for rid in rids], field_paths=['claims']))
    assert len(changed) == 600 and {snapshot.update_time for snapshot in changed} == {marked}
