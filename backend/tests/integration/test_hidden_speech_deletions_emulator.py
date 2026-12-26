"""Only a person's own delete erases the words that Go hid (database/hidden_speech_deletions.py).

The delete routes, real Firestore transactions and the job that carries the command to workerd. workerd is stubbed; what
it does with the command is tested in backend-go/cmd/workerd/session_owner_delete_test.go.
"""

from argparse import Namespace
from datetime import datetime, timedelta, timezone

from google.cloud import firestore
import pytest

from database import batch_go_privacy
from database import conversation_batch_purge_jobs as jobs
from database import conversation_tombstones as tombstones
from database import hidden_speech_deletions as hidden
from database.support_actions import ActionContext, ActionRecord
from tests.integration.test_card_delete_atomic_firestore import (  # noqa: F401
    _busy,
    _claim,
    _delete,
    _hold,
    _mark,
    _rows,
    cards,
    plane,
    route,
)
from utils.conversations import deleted_upload, merge_conversations_job
from utils.support import late_sound

pytestmark = pytest.mark.integration


class Workerd:
    """What workerd was told, and whether it answers."""

    def __init__(self):
        self.told, self.answers, self.meanwhile = [], True, lambda: None

    def __call__(self, uid, conversation_ids):
        self.told.append(conversation_ids)
        self.meanwhile()
        return self.answers


@pytest.fixture
def workerd(monkeypatch):
    monkeypatch.setenv('GO_BATCH_WORKERD_URL', 'https://workerd.invalid')
    stub = Workerd()
    monkeypatch.setattr(batch_go_privacy, 'push_hidden_speech_deletion', stub)
    return stub


def _owed(plane):
    rows = [row for row in plane.client.collection(jobs.COLLECTION).stream() if hidden.DUE in row.to_dict()]
    return {row.to_dict()['conversation_id']: row for row in rows}


def _put_off(plane):
    """Bring what waits for its next try forward to now."""
    for row in _owed(plane).values():
        row.reference.update({hidden.DUE: firestore.SERVER_TIMESTAMP})


def _finish(plane, rid='rec', claims=()):
    """The recording is over and the builder has made its cards."""
    _rows(plane).document(rid).update(
        {'status': 'completed', 'claims': list(claims), 'v3_pending': firestore.DELETE_FIELD}
    )


@pytest.mark.parametrize('cascade', [True, False], ids=['cascade', 'plain'])
@pytest.mark.parametrize('state', ['free', 'busy', 'held'])
def test_every_way_a_person_deletes_owes_the_erasure(monkeypatch, cards, route, workerd, state, cascade):
    if state == 'busy':
        _busy(monkeypatch, route)
    if state == 'held':
        _hold(cards)
    assert _delete(route, cascade=cascade).status_code == 204
    assert _mark(cards).exists
    assert list(_owed(cards)) == ['gone']
    assert hidden.reconcile() == 1
    assert workerd.told == [['gone']]  # and not the recording, which has another card


@pytest.mark.parametrize('path', [tombstones.record_deletion, tombstones.accept_deletion])
def test_the_command_is_owed_in_the_commit_of_the_mark(cards, workerd, path):
    path(cards.uid, 'gone', by_owner=True)
    assert _owed(cards)['gone'].update_time == _mark(cards).update_time


def test_a_plain_conversation_owes_it_in_one_commit_too(plane, workerd):
    _rows(plane).document('plain').set({'id': 'plain', 'status': 'completed'})
    tombstones.record_deletion(plane.uid, 'plain', by_owner=True)
    first = _owed(plane)['plain']
    assert first.update_time == _mark(plane, 'plain').update_time
    tombstones.record_deletion(plane.uid, 'plain', by_owner=True)
    assert _owed(plane)['plain'].update_time > first.update_time
    assert _mark(plane, 'plain').update_time == first.update_time


@pytest.mark.parametrize('bound', [False, True], ids=['not Go', 'Go'])
def test_no_other_removal_owes_it(cards, workerd, bound):
    """A merge removes its source with record_deletion, and a refused upload hides its card with accept_deletion."""
    if bound:
        _rows(cards).document('gone').update({'sync_batch_session_id': 'bss_1'})
    _hold(cards)
    deleted_upload.remove_deleted_upload(cards.uid, 'gone')
    tombstones.record_deletion(cards.uid, 'gone')
    assert _mark(cards).exists
    assert _owed(cards) == {}


def test_nothing_is_owed_where_go_never_ran(monkeypatch, cards):
    monkeypatch.delenv('GO_BATCH_WORKERD_URL', raising=False)
    tombstones.record_deletion(cards.uid, 'gone', by_owner=True)
    assert _owed(cards) == {}
    _rows(cards).document('kept').update({'sync_batch_session_id': 'bss_1'})
    tombstones.record_deletion(cards.uid, 'kept', by_owner=True)
    assert list(_owed(cards)) == ['kept']


def test_the_words_of_a_recording_go_with_its_last_card(cards, workerd):
    tombstones.record_deletion(cards.uid, 'gone', by_owner=True)
    _finish(cards, claims=[_claim('kept', 90, 150)])
    assert hidden.reconcile() == 1
    assert workerd.told == [['gone']]

    tombstones.record_deletion(cards.uid, 'kept', by_owner=True)
    _rows(cards).document('rec').update({'v3_pending': True})
    assert hidden.reconcile() == 0  # the builder can still show a rest of the recording
    _finish(cards)
    _put_off(cards)
    assert hidden.reconcile() == 1
    assert workerd.told[1:] == [['kept'], ['kept', 'rec']]
    assert _owed(cards) == {}


def test_a_card_that_the_builder_adds_keeps_the_words(cards, workerd):
    tombstones.record_deletion(cards.uid, 'gone', by_owner=True)
    tombstones.record_deletion(cards.uid, 'kept', by_owner=True)
    _rows(cards).document('new').set({'id': 'new', 'v3_derived': True, 'v3_recording_ids': ['rec']})
    _finish(cards, claims=[_claim('new', 200, 260)])
    assert hidden.reconcile() == 2
    assert sorted(workerd.told) == [['gone'], ['kept']]


def test_the_sources_of_a_merge_go_with_the_merged_conversation(plane, workerd):
    rows = _rows(plane)
    rows.document('merged').set(
        {
            'id': 'merged',
            'status': 'completed',
            'sync_merged_from': ['automatic', 'taken'],
            'external_data': {'merge_metadata': {'source_conversation_ids': ['manual', 'alive']}},
        }
    )
    rows.document('automatic').set({'deleted': True, 'sync_merged_into': 'merged'})
    # Another conversation took this source since, and that one is not deleted.
    rows.document('taken').set({'deleted': True, 'sync_merged_into': 'other'})
    for cid in ('other', 'alive'):
        rows.document(cid).set({'id': cid, 'status': 'completed'})
    tombstones.record_deletion(plane.uid, 'merged', by_owner=True)
    rows.document('merged').delete()
    # The app repeats its delete. The row that names the sources is gone, and they stay owed.
    tombstones.record_deletion(plane.uid, 'merged', by_owner=True)
    assert hidden.reconcile() == 1
    assert workerd.told == [['merged', 'automatic', 'manual']]


def test_what_a_source_had_taken_in_before_goes_too(plane, workerd):
    rows = _rows(plane)
    taken_in = {
        'external_data': {'merge_metadata': {'source_conversation_ids': ['older'], 'earlier_source_ids': ['oldest']}}
    }
    rows.document('merged').set({'id': 'merged', 'status': 'completed', 'sync_merged_from': ['manual', 'taken']})
    rows.document('manual').set({'deleted': True, 'sync_merged_into': 'merged', **taken_in})
    # What this one had taken in lives on in the other conversation.
    theirs = {'external_data': {'merge_metadata': {'source_conversation_ids': ['theirs']}}}
    rows.document('taken').set({'deleted': True, 'sync_merged_into': 'other', **theirs})
    rows.document('other').set({'id': 'other', 'status': 'completed'})
    tombstones.record_deletion(plane.uid, 'merged', by_owner=True)
    for cid in ('merged', 'manual'):
        rows.document(cid).delete()
    assert hidden.reconcile() == 1
    assert workerd.told == [['merged', 'manual', 'older', 'oldest']]


@pytest.mark.parametrize('recordings', [['rec'], []], ids=['recording', 'no recording'])
@pytest.mark.parametrize('ends', ['with the merged one', 'comes back'])
def test_a_source_that_a_merge_still_holds_is_waited_for(cards, workerd, ends, recordings):
    """The owner deletes the merged conversation before the merge is over. Its sources go later (merge_conversations_job)."""
    rows = _rows(cards)
    for cid in ('gone', 'kept'):
        rows.document(cid).update({'status': 'merging', 'merge_job_id': 'job'})
    sources = {'source_conversation_ids': ['gone', 'kept']}
    rows.document('merged').set(
        {'id': 'merged', 'v3_recording_ids': recordings, 'external_data': {'merge_metadata': sources}}
    )
    _finish(cards, claims=[_claim('gone', 10, 50), _claim('kept', 90, 150)])
    tombstones.record_deletion(cards.uid, 'merged', by_owner=True)
    rows.document('merged').delete()
    assert hidden.reconcile() == 0
    assert workerd.told == [['merged']] and hidden.settle(cards.client, cards.uid) is False

    if ends == 'comes back':
        for cid in ('gone', 'kept'):
            rows.document(cid).update({'status': 'completed', 'merge_job_id': firestore.DELETE_FIELD})
    else:
        job = {'job_id': 'job', 'uid': cards.uid, 'merge_target_id': 'merged', 'conversation_ids': ['gone', 'kept']}
        assert merge_conversations_job._delete_sources_with_their_card(job)
        _finish(cards)
    _put_off(cards)
    assert hidden.reconcile() == 1 and _owed(cards) == {}
    assert workerd.told[-1] == (['merged'] if ends == 'comes back' else ['merged', 'gone', 'kept', *recordings])


def test_many_sources_go_in_pages(plane, workerd):
    sources = [f's{index}' for index in range(120)]
    _rows(plane).document('merged').set({'id': 'merged', 'sync_merged_from': [*sources, 'not/an id', None]})
    tombstones.record_deletion(plane.uid, 'merged', by_owner=True)
    assert hidden.reconcile() == 1
    assert [len(page) for page in workerd.told] == [50, 50, 21]
    assert sum(workerd.told, []) == ['merged', *sources]


def test_it_is_tried_until_it_is_done(cards, workerd):
    def outcome(name):
        return hidden.HIDDEN_DELETIONS.labels(name)._value.get()

    tombstones.record_deletion(cards.uid, 'gone', by_owner=True)
    _finish(cards, claims=[_claim('kept', 90, 150)])
    workerd.answers = False
    failed, done = outcome('failed'), outcome('done')
    assert hidden.reconcile() == 0
    assert (outcome('failed'), outcome('done')) == (failed + 1, done)
    from database.privacy_check_metrics import HIDDEN_DELETIONS_PENDING

    assert HIDDEN_DELETIONS_PENDING._value.get() == 1
    wait = _owed(cards)['gone'].to_dict()[hidden.DUE] - datetime.now(timezone.utc)
    assert timedelta(minutes=4) < wait <= hidden.RETRY_MIN
    assert hidden.reconcile() == 0 and len(workerd.told) == 1  # not due yet

    workerd.answers = True
    _put_off(cards)
    assert hidden.reconcile() == 1
    assert (outcome('failed'), outcome('done')) == (failed + 1, done + 1)
    assert HIDDEN_DELETIONS_PENDING._value.get() == 0


def test_a_delete_during_the_call_is_still_owed(cards, workerd):
    tombstones.record_deletion(cards.uid, 'gone', by_owner=True)
    _finish(cards, claims=[_claim('kept', 90, 150)])
    workerd.meanwhile = lambda: tombstones.record_deletion(cards.uid, 'gone', by_owner=True)
    hidden.reconcile()
    workerd.meanwhile = lambda: None
    assert list(_owed(cards)) == ['gone']
    assert hidden.reconcile() == 1
    assert _owed(cards) == {}


def test_nothing_is_brought_back_while_a_deletion_is_owed(monkeypatch, cards, workerd):
    asked = []
    monkeypatch.setattr(late_sound, '_firestore_client', lambda: cards.client)
    monkeypatch.setattr(batch_go_privacy, 'show_late_sound', lambda *a: asked.append(a) or 1)
    command = Namespace(uid=cards.uid, first='2026-12-20T12:00:00+00:00', last='2026-12-20T13:00:00+00:00')

    def show():
        context = ActionContext(ticket='t', actor='a', reason='r', agent='g', apply=True)
        return late_sound.show(command, context, ActionRecord(action_id='1'))

    tombstones.record_deletion(cards.uid, 'gone', by_owner=True)
    _finish(cards, claims=[_claim('kept', 90, 150)])
    workerd.answers = False
    with pytest.raises(late_sound.LateSoundError):
        show()
    assert asked == [] and 'late_sound_shown_at' not in _mark(cards).to_dict()
    workerd.answers = True
    assert show()['sessions_to_publish'] == 1
    assert len(asked) == 1 and _owed(cards) == {}


def test_another_persons_deletion_does_not_wait_for_this_one(cards, workerd):
    tombstones.record_deletion(cards.uid, 'gone', by_owner=True)
    workerd.answers = False
    assert hidden.settle(cards.client, 'somebody else') is True
    assert workerd.told == []
