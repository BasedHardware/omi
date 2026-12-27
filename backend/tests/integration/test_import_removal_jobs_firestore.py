"""An import removal that dies half way is finished later, on a real Firestore. Invented data only."""

from datetime import datetime, timedelta, timezone

from google.api_core.exceptions import ServiceUnavailable
from google.cloud import firestore
import pytest

from database import conversations, import_removal_jobs, legal_holds
from database.conversation_sources import visible_records
from tests.integration.test_conversation_batch_purge_emulator import plane  # noqa: F401
from tests.integration.test_review_journal_erasure_firestore import (  # noqa: F401
    _conversation,
    _entries,
    _many,
    _refuse_a_large_commit,
    _user,
    owner,
)
from utils.action_item_visibility import visible_action_items
from utils.conversations import import_removals

pytestmark = pytest.mark.integration

ENTRIES = 805  # Three pages.


def _row(owner, cid='gone'):
    return _user(owner).collection('conversations').document(cid)


def _import(owner, cid='gone', entries=ENTRIES):
    _row(owner, cid).update({'imported': True, 'source': 'limitless'})
    _many(owner, cid, entries)


def _jobs(owner):
    return list(owner.client.collection(import_removal_jobs.COLLECTION).stream())


def _come_due(owner):
    for job in _jobs(owner):
        job.reference.update({'due_at': datetime.now(timezone.utc) - timedelta(seconds=1)})


def _remove(owner):
    return conversations.delete_imported_limitless_conversations(owner.uid, firestore_client=owner.client)


def _die_half_way(owner, monkeypatch, pages=0):
    """The request hides the conversation, removes this many pages of entries, and is lost."""
    original = firestore.WriteBatch.commit

    def lost(self, *args, **kwargs):
        nonlocal pages
        if any('/review_changes/' in write.delete for write in self._write_pbs):
            if pages == 0:
                raise ServiceUnavailable('worker lost')
            pages -= 1
        return original(self, *args, **kwargs)

    with monkeypatch.context() as dying:
        dying.setattr(firestore.WriteBatch, 'commit', lost)
        _refuse_a_large_commit(dying, writes=300)
        with pytest.raises(ServiceUnavailable):
            _remove(owner)
    assert _row(owner).get().to_dict()['deleted'] is True


def _pass(owner):
    _come_due(owner)
    return import_removals.finish_owed(client=owner.client)


def _memory():
    return {'id': 'm1', 'content': 'Invented fact', 'evidence': [{'conversation_id': 'gone'}]}


def _shown_of(owner, task):
    """What the person sees of the tasks and memories that came from the import."""
    return (
        visible_action_items(owner.uid, [{'id': 't1', **task.get().to_dict()}]),
        visible_records(owner.uid, [_memory()], client=owner.client),
    )


@pytest.mark.parametrize('pages', [0, 2])
def test_a_lost_removal_is_finished_and_leaves_tasks_and_memories(owner, monkeypatch, pages):
    task = _user(owner).collection('action_items').document('t1')
    task.set({'description': 'Invented task', 'conversation_id': 'gone'})
    memory = _user(owner).collection('memories').document('m1')
    memory.set(_memory())
    before = _shown_of(owner, task)
    assert len(before[0]) == len(before[1]) == 1
    _import(owner)
    _die_half_way(owner, monkeypatch, pages)
    assert len(_entries(owner)) == ENTRIES - 400 * pages
    (job,) = _jobs(owner)
    assert set(job.to_dict()) == {'uid', 'conversation_id', 'due_at'}
    # The request may still be running for ten minutes.
    assert job.to_dict()['due_at'] > datetime.now(timezone.utc) + timedelta(minutes=10)
    assert import_removals.finish_owed(client=owner.client) == {} and _row(owner).get().exists

    assert _pass(owner) == {'done': 1}
    assert not _row(owner).get().exists and _entries(owner) == [] and _jobs(owner) == []
    assert _shown_of(owner, task) == before and memory.get().to_dict() == _memory()
    assert list(_user(owner).collection('deleted_conversations').stream()) == []
    assert _row(owner, 'kept').get().exists


@pytest.mark.parametrize('entries', [3, ENTRIES])
def test_a_removed_import_owes_nothing_and_can_come_back(owner, monkeypatch, entries):
    _import(owner, entries=entries)
    _refuse_a_large_commit(monkeypatch, writes=300)
    assert _remove(owner)['deleted_ids'] == ['gone']
    assert _jobs(owner) == [] and _entries(owner) == []
    again = {'id': 'gone', 'status': 'completed', 'imported': True, 'source': 'limitless', 'transcript_segments': []}
    assert conversations.create_conversation_if_absent_with_lifecycle(owner.uid, again) is True
    assert not _row(owner).get().to_dict().get('deleted')


def test_the_person_can_finish_it_too(owner, monkeypatch):
    _import(owner)
    _die_half_way(owner, monkeypatch)
    assert _remove(owner)['deleted_ids'] == ['gone']
    assert not _row(owner).get().exists and _entries(owner) == []
    _pass(owner)
    assert _jobs(owner) == []


def test_a_job_deletes_nothing_of_an_import_that_came_back(owner, monkeypatch):
    _import(owner)
    _die_half_way(owner, monkeypatch)
    _row(owner).delete()
    _conversation(owner, 'gone')
    _row(owner).update({'imported': True, 'source': 'limitless'})
    back = _row(owner).get().to_dict()
    entries = len(_entries(owner))
    assert _pass(owner) == {'not_ours': 1}
    assert _row(owner).get().to_dict() == back and len(_entries(owner)) == entries == ENTRIES
    assert _jobs(owner) == []


def test_an_import_that_comes_back_while_the_job_runs_stays(owner, monkeypatch):
    _import(owner, entries=401)
    _die_half_way(owner, monkeypatch)
    release = import_removal_jobs.review_journal_erasure.release_conversations

    def comes_back(*args, **kwargs):
        release(*args, **kwargs)
        _row(owner).delete()
        _conversation(owner, 'gone')

    monkeypatch.setattr(import_removal_jobs.review_journal_erasure, 'release_conversations', comes_back)
    assert _pass(owner) == {'not_ours': 1}
    assert _row(owner).get().exists and _jobs(owner) == []


def test_an_account_deletion_that_starts_meanwhile_gets_the_rest(owner, monkeypatch):
    _import(owner)
    _die_half_way(owner, monkeypatch)
    marker = owner.client.document(f'account_deletions/{owner.uid}')
    commit = firestore.WriteBatch.commit

    def then_the_account_goes(self, *args, **kwargs):
        first = any('/review_changes/' in write.delete for write in self._write_pbs)
        result = commit(self, *args, **kwargs)
        if first:
            marker.set({'wipe_status': 'running'})
        return result

    with monkeypatch.context() as meanwhile:
        meanwhile.setattr(firestore.WriteBatch, 'commit', then_the_account_goes)
        assert _pass(owner) == {'stopped': 1}
    assert len(_entries(owner)) == ENTRIES - 400 and _row(owner).get().exists
    (job,) = _jobs(owner)
    assert job.to_dict()['due_at'] > datetime.now(timezone.utc) + timedelta(minutes=50)
    assert _pass(owner) == {'stopped': 1} and len(_entries(owner)) == ENTRIES - 400

    # The account deletion removes everything below the user. The job goes at its next look.
    owner.client.recursive_delete(_user(owner))
    assert _pass(owner) == {'not_ours': 1} and _jobs(owner) == []


def test_an_account_deletion_before_the_last_commit_keeps_the_row_for_it(owner, monkeypatch):
    _import(owner, entries=401)
    _die_half_way(owner, monkeypatch)
    release = import_removal_jobs.review_journal_erasure.release_conversations

    def then_the_account_goes(*args, **kwargs):
        release(*args, **kwargs)
        owner.client.document(f'account_deletions/{owner.uid}').set({'wipe_status': 'running'})

    monkeypatch.setattr(import_removal_jobs.review_journal_erasure, 'release_conversations', then_the_account_goes)
    assert _pass(owner) == {'stopped': 1}
    assert _row(owner).get().exists and len(_jobs(owner)) == 1


def test_a_legal_hold_keeps_everything_until_its_release(owner, monkeypatch):
    _import(owner)
    _die_half_way(owner, monkeypatch)
    legal_holds.place_legal_hold(owner.uid, issuer='admin', active=True)
    assert _pass(owner) == {'stopped': 1}
    assert len(_entries(owner)) == ENTRIES and _row(owner).get().exists and len(_jobs(owner)) == 1
    legal_holds.place_legal_hold(owner.uid, issuer='admin', active=False)
    assert _pass(owner) == {'done': 1} and _entries(owner) == []


def test_a_legal_hold_that_starts_after_the_gate_ran_out_keeps_the_rest(owner, monkeypatch):
    _import(owner)
    _die_half_way(owner, monkeypatch)
    commit = firestore.WriteBatch.commit

    def then_a_hold(self, *args, **kwargs):
        first = any('/review_changes/' in write.delete for write in self._write_pbs)
        result = commit(self, *args, **kwargs)
        if first:
            later = datetime.now(timezone.utc) + timedelta(days=2)
            legal_holds.place_legal_hold(owner.uid, issuer='admin', active=True, now=later)
        return result

    with monkeypatch.context() as meanwhile:
        meanwhile.setattr(firestore.WriteBatch, 'commit', then_a_hold)
        assert _pass(owner) == {'stopped': 1}
    assert len(_entries(owner)) == ENTRIES - 400 and _row(owner).get().exists and len(_jobs(owner)) == 1


def test_a_job_that_fails_does_not_keep_the_next_one_back(owner, monkeypatch):
    _import(owner)
    _die_half_way(owner, monkeypatch)
    for i in range(import_removals.PER_PASS):
        owner.client.collection(import_removal_jobs.COLLECTION).document(f'broken-{i}').set(
            {'uid': owner.uid, 'due_at': datetime(2026, 1, 1, tzinfo=timezone.utc)}
        )
    assert import_removals.finish_owed(client=owner.client) == {'failed': import_removals.PER_PASS}
    for job in _jobs(owner):
        if 'conversation_id' in job.to_dict():
            job.reference.update({'due_at': datetime.now(timezone.utc) - timedelta(seconds=1)})
    assert import_removals.finish_owed(client=owner.client) == {'done': 1}
