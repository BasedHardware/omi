"""A rollback removes the merged row only while it is the one its own job made, and never sound that came later."""

from datetime import timedelta
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import ServiceUnavailable

from database import (
    action_item_refresh,
    action_items,
    conversation_merge_jobs as jobs,
    conversation_tombstones,
    legal_holds,
)
from database.conversation_merge_policy import TARGET_JOB
from tests.unit.test_audio_durable_outbox import remote  # noqa: F401 (fixture)
from tests.unit.test_merge_carries_raw_audio import checksums, really_delete  # noqa: F401 (checksums is a fixture)
from tests.unit.test_merge_keeps_skipped_audio import UID, world  # noqa: F401 (fixture)
from tests.unit.test_merge_stopped_copies import stopped  # noqa: F401 (fixture)
from utils.conversations import merge_conversations as merge, merge_conversations_job
from utils.memory.memory_service import MemoryService
from utils.other import storage


@pytest.fixture
def saved(stopped, monkeypatch):  # noqa: F811
    """The worker stopped after it saved the merged row."""
    stopped.removed = MagicMock(return_value=True)
    monkeypatch.setattr('utils.conversations.merge_conversations.cleanup_failed_merge_target', stopped.removed)
    stopped.path = ('users', UID, 'conversations', stopped.target)
    stopped.rows.rows[stopped.path] = {'status': 'processing', TARGET_JOB: stopped.job['job_id']}
    monkeypatch.setattr(conversation_tombstones, 'owner_scope', lambda *_: None)
    return stopped


def test_recovery_removes_the_row_its_own_job_made(saved):
    def remove(*args, **kwargs):
        assert legal_holds.destructive_gate_active(UID, kind='explicit_memory_deletion')
        marked = saved.rows.rows.pop(saved.path)
        assert marked['deleted'] is True and marked['merge_rollback'] is True
        return True

    saved.removed.side_effect = remove
    stored = saved.stored()
    assert saved.recover() == 'rolled_back'
    assert saved.removed.call_args.kwargs['claim'] == jobs.TargetClaim(saved.job['job_id'])
    # The sound stays for the cleanup, which checks again and deletes exact versions.
    assert saved.stored() == stored and saved.rows.rows[(jobs.COLLECTION, saved.job['job_id'])][jobs.LEFTOVERS] is True


def test_a_hold_leaves_the_card_visible(saved):
    legal_holds.place_legal_hold(UID, issuer='admin', firestore_client=saved.rows)
    before = dict(saved.rows.rows[saved.path])
    with pytest.raises(legal_holds.LegalHoldActive):
        saved.recover()
    assert not saved.removed.called and saved.rows.rows[saved.path] == before


def test_a_row_replaced_after_the_first_check_keeps_its_new_sound(stopped, monkeypatch):  # noqa: F811
    """The owner deletes the merged row and listen records under the same ID, all during the rollback."""
    path = ('users', UID, 'conversations', stopped.target)
    rows = stopped.rows.rows
    rows[path] = {'status': 'processing', TARGET_JOB: stopped.job['job_id']}
    new = stopped.bucket.blob(f'raw-live/{UID}/{stopped.target}/new.bin')

    def replaced(*args, **kwargs):
        rows[path] = {'status': 'in_progress'}
        new.upload_from_string(b'new sound', if_generation_match=0)

    def delete(uid, cid, merge_claim):  # The transaction's own check, on the row it finds.
        merge_claim.check(None, None, uid, cid, rows[path])
        raise AssertionError('another recording was deleted')

    for name in ('retract_conversation_memories', 'delete_conversation_photos', 'delete_vector'):
        owner = {'delete_conversation_photos': merge.conversations_db, 'delete_vector': merge}.get(name, MemoryService)
        monkeypatch.setattr(owner, name, replaced if owner is MemoryService else MagicMock())
    for name in ('undo_merge', 'delete_action_items_for_conversation'):
        monkeypatch.setattr(action_item_refresh if name == 'undo_merge' else action_items, name, lambda *a, **kw: [])
    monkeypatch.setattr(merge, '_says_deleted_words', lambda *a: False)
    monkeypatch.setattr(merge.conversations_db, 'delete_conversation', delete)
    before = stopped.stored()
    assert stopped.recover() == 'cleanup_pending'
    assert rows[path] == {'status': 'in_progress'} and stopped.stored() == {**before, new.name: b'new sound'}
    # The next sweep sees that the row isn't this job's, and leaves both alone.
    assert stopped.recover() == 'target_kept'
    assert stopped.stored() == {**before, new.name: b'new sound'} and stopped.statuses() == {'completed'}


@pytest.mark.parametrize(
    'ours, named',
    [(True, 'recording_sessions'), (False, 'recording_sessions'), (False, None)],
)
def test_recovery_leaves_a_row_that_may_be_someone_elses(saved, ours, named):
    """Listen goes on when it can't save its session, so a missing session proves nothing."""
    if not ours:
        saved.rows.rows[saved.path] = {'status': 'in_progress'}
    if named:
        saved.rows.rows[('users', UID, named, saved.target)] = {'x': 1}
    before, stored = dict(saved.rows.rows[saved.path]), saved.stored()
    assert saved.recover() == 'target_kept'
    assert not saved.removed.called
    assert saved.rows.rows[saved.path] == before and saved.stored() == stored
    assert saved.statuses() == {'completed'}, 'the originals are back'
    job = saved.rows.rows[(jobs.COLLECTION, saved.job['job_id'])]
    assert job['failure_code'] == 'merge_target_unproven' and jobs.LEFTOVERS not in job and job['expires_at']


def test_recovery_waits_when_it_cannot_check(saved, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(jobs, 'claimed_elsewhere', MagicMock(side_effect=ServiceUnavailable('down')))
        with pytest.raises(ServiceUnavailable):
            saved.recover()
    assert not saved.removed.called and saved.statuses() == {'merging'}
    assert saved.recover() == 'rolled_back'


def test_a_row_that_was_replaced_is_refused_in_the_delete_itself(saved):
    claim = jobs.TargetClaim(saved.job['job_id'])
    job = jobs.begin_recovery(saved.job['job_id'], owner_epoch=1, firestore_client=saved.rows)
    assert claim.mark(saved.rows, job)
    claim.check(None, None, UID, saved.target, saved.rows.rows[saved.path])
    for replaced in ({}, {'status': 'in_progress'}, {TARGET_JOB: 'merge-other'}, {TARGET_JOB: claim.job_id}):
        with pytest.raises(RuntimeError):
            claim.check(None, None, UID, saved.target, replaced)


@pytest.mark.parametrize('proven', [True, False], ids=['matching mark', 'ambiguous mark'])
@pytest.mark.parametrize('when', ['after the first look', 'during the cleanup', 'before the release', 'no row'])
def test_a_delete_that_lands_during_the_rollback_never_releases_the_originals(saved, monkeypatch, proven, when):
    rows, seen = saved.rows.rows, []
    accept = MagicMock()
    monkeypatch.setattr(conversation_tombstones, 'accept_deletion', accept)
    monkeypatch.setattr(
        'database.conversations.get_conversation_raw_snapshot',
        lambda uid, cid: dict(rows[('users', uid, 'conversations', cid)]),
    )
    looked, finish = merge_conversations_job._deleted_card, jobs.finish_recovery
    if when == 'no row':
        del rows[saved.path]

    def deletes():
        if not seen:
            seen.append(when)
            hidden = {TARGET_JOB: saved.job['job_id']} if proven else {'sync_merged_from': ['x']}
            mark = conversation_tombstones.deletion_metadata(saved.target, hidden, saved.clock)
            rows[('users', UID, 'deleted_conversations', saved.target)] = mark
            if saved.path in rows:
                rows[saved.path]['deleted'] = True

    def first_look(*args):
        answer = looked(*args)
        if when in ('after the first look', 'no row'):
            deletes()
        return answer

    def cleanup(*args, **kwargs):
        if when == 'during the cleanup':
            deletes()
        return bool(rows.pop(saved.path))

    def release(*args, **kwargs):
        if when == 'before the release':
            deletes()
        return finish(*args, **kwargs)

    monkeypatch.setattr(merge_conversations_job, '_deleted_card', first_look)
    monkeypatch.setattr(jobs, 'finish_recovery', release)
    saved.removed.side_effect = cleanup
    assert saved.recover() == 'fenced' and seen == [when]
    assert saved.statuses() == {'merging'} and not accept.called
    # The next sweep decides with the mark in view.
    assert saved.recover() == ('rolled_back' if proven else 'manual_recovery')
    assert [call.args for call in accept.call_args_list] == ([(UID, 'a'), (UID, 'b')] if proven else [])
    assert proven or saved.statuses() == {'merging'}


@pytest.mark.parametrize('proven, deleted', [(True, True), (False, True), (False, False)])
def test_a_deleted_card_is_erased_and_an_unclear_delete_is_held(saved, monkeypatch, proven, deleted):
    """The real marks, the real job row and the real audio erasure that a delete by the owner owes."""
    rows, job_row = saved.rows.rows, (jobs.COLLECTION, saved.job['job_id'])
    saved.removed.side_effect = lambda *args, **kwargs: bool(rows.pop(saved.path))
    mark = conversation_tombstones.deletion_metadata(
        saved.target, rows[saved.path] if proven else {'sync_merged_from': ['x']}, saved.clock
    )
    assert proven or mark['has_merged_sources'] is True, 'which says nothing about whose recording it was'
    rows[('users', UID, 'deleted_conversations', saved.target)] = mark
    if not proven:
        del rows[saved.path]
    accept = MagicMock()
    monkeypatch.setattr(conversation_tombstones, 'accept_deletion', accept)
    monkeypatch.setattr(
        'database.conversations.get_conversation_raw_snapshot',
        lambda uid, cid: dict(rows[('users', uid, 'conversations', cid)]),
    )
    stored = saved.stored()
    counted = merge_conversations_job.NEEDS_PERSON.labels(outcome='held')._value.get
    before = counted()
    assert saved.recover() == ('rolled_back' if proven else 'manual_recovery')
    if not proven:
        assert not accept.called and saved.statuses() == {'merging'} and saved.stored() == stored
        held = rows[job_row]
        assert (held['status'], held['failure_code']) == ('dead_letter', 'merge_deletion_unproven')
        assert 'expires_at' not in held and jobs.LEFTOVERS not in held
        assert counted() == before + 1
        assert saved.recover() == 'fenced', 'only a person ends it'
        for days in (0, 1, 0):  # Counted again once a day, so that the alert goes on.
            saved.clock += timedelta(days=days)
            merge_conversations_job.remind(saved.job['job_id'], firestore_client=saved.rows)
        assert counted() == before + 2 and saved.statuses() == {'merging'}
        # "End a held merge" in the change note: one update, and the next sweep does the rest.
        held.update({jobs.CARD_DELETED: deleted, 'status': 'leased', 'phase': 'recovering'})
        held['reconcile_after_at'] = saved.clock
        assert saved.recover() == 'rolled_back'
        assert [call.args for call in accept.call_args_list] == ([(UID, 'a'), (UID, 'b')] if deleted else [])
        assert held['phase'] == 'rolled_back' and saved.statuses() == {'completed'}
        return
    assert [call.args for call in accept.call_args_list] == [(UID, 'a'), (UID, 'b')]
    assert not saved.removed.called and saved.stored(saved.target)
    # The delete's own erasure takes the card and its sound, with the mark still there.
    del rows[saved.path]
    really_delete(MagicMock(), monkeypatch)
    storage.delete_conversation_audio_files(UID, saved.target)
    assert saved.stored() == saved.originals
