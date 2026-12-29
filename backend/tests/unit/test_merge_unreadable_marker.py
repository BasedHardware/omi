"""A merge whose summary cannot be made keeps its sources: the user gets them back, nothing is lost."""

from __future__ import annotations

from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

from fastapi import HTTPException
from google.api_core.exceptions import InvalidArgument, ServiceUnavailable
import pytest

from database import conversation_merge_jobs as jobs, conversation_tombstones, legal_holds, review_overlay_merge
from database.conversation_markers import ConversationMarkersUnavailable
from database.conversation_merge_policy import TARGET_JOB
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils import notification_dispatch
from utils.conversations import merge_conversations as merge, merge_conversations_job, process_conversation as pc

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)
SOURCES = ('first', 'second')


@pytest.fixture
def world(monkeypatch):
    uid = uuid4().hex
    times = {'created_at': NOW, 'started_at': NOW, 'finished_at': NOW + timedelta(minutes=1)}
    store = StrictFirestore(
        {('users', uid, 'conversations', cid): {'id': cid, 'status': 'completed', **times} for cid in SOURCES}
    )
    monkeypatch.setattr(jobs, 'get_firestore_client', lambda: store)
    monkeypatch.setattr(conversation_tombstones, 'db', store)
    clock = [NOW]
    monkeypatch.setattr(jobs, '_now', lambda: clock[0])
    monkeypatch.setattr(
        merge.conversations_db,
        'get_conversation',
        lambda _uid, cid: dict(store.rows[('users', uid, 'conversations', cid)]),
    )
    monkeypatch.setattr(merge, '_collect_all_photos', lambda *a: [])
    monkeypatch.setattr(merge, '_copy_audio_chunks_for_merge', lambda *a, **k: [])
    lifecycle = SimpleNamespace(
        merge_jobs=merge.lifecycle_service.merge_jobs,
        create_processing_conversation=MagicMock(),
        processing_admission_guard=lambda *a, **k: nullcontext(),
        complete=MagicMock(),
    )
    monkeypatch.setattr(merge, 'lifecycle_service', lifecycle)
    monkeypatch.setattr(review_overlay_merge, 'transfer', lambda *a, **k: False)
    monkeypatch.setattr(merge, '_delete_conversation_and_related_data', MagicMock())
    # The real summary run, up to its first look at the marker.
    monkeypatch.setattr(pc.funded_processing, 'enabled', lambda *a: False)
    monkeypatch.setattr(pc, '_enrich_meeting_context', lambda *a: None)
    monkeypatch.setattr(pc, 'resolve_speakers_for_processing', lambda *a, **k: False)
    monkeypatch.setattr(pc, 'deleted_ids', MagicMock(side_effect=ConversationMarkersUnavailable('down')))
    return uid, store, clock


def statuses(uid, store):
    return {store.rows[('users', uid, 'conversations', cid)]['status'] for cid in SOURCES}


@pytest.mark.asyncio
async def test_an_unreadable_marker_ends_the_merge_with_every_source_back(world):
    uid, store, _clock = world
    job = jobs.admit(uid, list(SOURCES), True)
    assert statuses(uid, store) == {'merging'}

    assert await merge_conversations_job.run(job['job_id']) == 'recovery_pending'

    pc.deleted_ids.assert_called_once_with(uid, [job['merge_target_id']])
    merge._delete_conversation_and_related_data.assert_not_called()
    merge.lifecycle_service.complete.assert_not_called()
    assert statuses(uid, store) == {'completed'}  # At once, without waiting out the lease.


@pytest.mark.asyncio
async def test_the_sources_wait_while_nobody_can_tell_if_the_owner_deleted_the_merged_card(world, monkeypatch):
    uid, store, clock = world
    job = jobs.admit(uid, list(SOURCES), True)
    readable = conversation_tombstones.deletion_of
    monkeypatch.setattr(conversation_tombstones, 'deletion_of', MagicMock(side_effect=ServiceUnavailable('down')))

    assert await merge_conversations_job.run(job['job_id']) == 'recovery_pending'
    merge._delete_conversation_and_related_data.assert_not_called()
    assert statuses(uid, store) == {'merging'}  # Not shown again: the owner may have deleted these words.

    monkeypatch.setattr(conversation_tombstones, 'deletion_of', readable)
    clock[0] += jobs.LEASE + timedelta(seconds=1)
    assert merge_conversations_job.reconcile(job['job_id']) == 'rolled_back'
    assert statuses(uid, store) == {'completed'}


def test_a_merge_outside_a_job_gives_the_sources_back_itself(world, monkeypatch):
    uid, _store, _clock = world
    rolled_back = MagicMock()
    monkeypatch.setattr(merge, '_handle_merge_failure', rolled_back)
    merge.perform_merge_async(uid, list(SOURCES))
    pc.deleted_ids.assert_called_once()
    merge._delete_conversation_and_related_data.assert_not_called()
    assert rolled_back.call_args.kwargs['failure_phase'] is merge.MergeFailurePhase.BEFORE_SOURCE_DELETION


FAILURES = {
    'record_too_large': InvalidArgument('exceeds the maximum allowed size'),
    'model': RuntimeError('no answer'),
    'conflict': HTTPException(status_code=409, detail='busy'),
}


@pytest.mark.asyncio
@pytest.mark.parametrize('error', FAILURES.values(), ids=FAILURES)
async def test_a_failed_summary_gives_every_source_back_even_when_the_first_rollback_fails(
    world, monkeypatch, error, caplog
):
    uid, store, clock = world
    summary = MagicMock(side_effect=error)
    monkeypatch.setattr(pc, 'process_conversation', summary)
    job = jobs.admit(uid, list(SOURCES), True)
    # The merged record stays until a rollback removes it.
    target = ('users', uid, 'conversations', job['merge_target_id'])
    store.rows[target] = {'id': job['merge_target_id'], 'status': 'processing', TARGET_JOB: job['job_id']}
    cleanup = MagicMock(side_effect=[False, True])
    monkeypatch.setattr(merge, 'cleanup_failed_merge_target', cleanup)

    assert await merge_conversations_job.run(job['job_id']) == 'recovery_pending'
    merge._delete_conversation_and_related_data.assert_not_called()
    merge.lifecycle_service.complete.assert_not_called()

    assert statuses(uid, store) == {'merging'}  # Kept, and still held for the next rollback.

    (line,) = [r.getMessage() for r in caplog.records if 'outcome=recovery_pending' in r.getMessage()]
    assert 'site=utils.conversations.merge_conversations.summarize:' in line
    assert str(error) not in line and uid not in line and job['job_id'] not in line
    if isinstance(error, InvalidArgument):
        assert 'size_limit=document' in line and error.message not in line
    if isinstance(error, HTTPException):
        assert 'http_status=409' in line and error.detail not in line

    # The sweeper tries again once the lease is over.
    clock[0] += jobs.LEASE + timedelta(seconds=1)
    assert merge_conversations_job.reconcile(job['job_id']) == 'rolled_back'
    assert statuses(uid, store) == {'completed'}

    # The merge is over: neither a repeated task nor the sweeper starts it, or pays for a summary, again.
    clock[0] += jobs.LEASE + timedelta(seconds=1)
    assert await merge_conversations_job.run(job['job_id']) == 'fenced'
    assert merge_conversations_job.reconcile(job['job_id']) == 'fenced'
    summary.assert_called_once()
    merge._delete_conversation_and_related_data.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize('wrapped', [False, True])
async def test_busy_gate_retries_only_the_refused_step_and_publishes_once(world, monkeypatch, caplog, wrapped):
    uid, store, _ = world
    job = jobs.admit(uid, list(SOURCES), True)
    seen, effects = [], []

    def process(owner, language, conversation, *, when_permanent, **kwargs):
        assert conversation.id == job['merge_target_id']
        seen.append(conversation.language)
        attempt = len(seen)
        when_permanent(lambda: effects.append(attempt))
        if attempt == 1:
            conversation.language = 'changed'
            busy = legal_holds.DestructiveOperationInProgress('private gate message')
            if wrapped:
                raise HTTPException(500, detail=uid) from busy
            raise busy

    wait = MagicMock(return_value=True)
    monkeypatch.setattr(legal_holds, 'wait_out_running_erase', wait)
    monkeypatch.setattr(pc, 'process_conversation', process)
    monkeypatch.setattr(merge, '_keep_touched_tasks', MagicMock())
    monkeypatch.setattr(merge, 'canonical_intake_is_fenced', lambda: False)
    monkeypatch.setattr(notification_dispatch, 'dispatch_merge_completed', MagicMock())

    assert await merge_conversations_job.run(job['job_id']) == 'completed'
    assert len(seen) == 2 and seen[0] == seen[1]
    assert effects == [2] and wait.call_count == 1
    assert store.rows[(jobs.COLLECTION, job['job_id'])]['attempt_count'] == 1
    merge.lifecycle_service.create_processing_conversation.assert_called_once()
    notification_dispatch.dispatch_merge_completed.assert_called_once()
    (line,) = [r.getMessage() for r in caplog.records if 'outcome=gate_retry' in r.getMessage()]
    assert 'DestructiveOperationInProgress' in line and 'private gate message' not in line
    assert uid not in line and job['job_id'] not in line and job['merge_target_id'] not in line
    assert 'outcome=recovery_pending' not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize('wait_result, attempts', [(False, 1), (True, 3)])
async def test_persistent_gate_cannot_loop_or_delete_sources(world, monkeypatch, wait_result, attempts):
    uid, store, _ = world
    job = jobs.admit(uid, list(SOURCES), True)
    wait = MagicMock(return_value=wait_result)
    monkeypatch.setattr(legal_holds, 'wait_out_running_erase', wait)
    summary = MagicMock(side_effect=legal_holds.DestructiveOperationInProgress())
    monkeypatch.setattr(pc, 'process_conversation', summary)
    assert await merge_conversations_job.run(job['job_id']) == 'recovery_pending'
    assert summary.call_count == attempts
    assert len({call.kwargs['until'] for call in wait.call_args_list}) == 1
    merge._delete_conversation_and_related_data.assert_not_called()
    assert statuses(uid, store) == {'completed'}


@pytest.mark.asyncio
async def test_losing_lease_while_waiting_for_audio_copy_prevents_retry(world, monkeypatch):
    uid, store, clock = world
    job = jobs.admit(uid, list(SOURCES), True)

    def expire(*args, **kwargs):
        clock[0] += jobs.LEASE
        return True

    copy = MagicMock(side_effect=legal_holds.DestructiveOperationInProgress())
    monkeypatch.setattr(merge, '_copy_audio_chunks_for_merge', copy)
    monkeypatch.setattr(legal_holds, 'wait_out_running_erase', expire)
    assert await merge_conversations_job.run(job['job_id']) == 'recovery_pending'
    copy.assert_called_once()
    merge.lifecycle_service.create_processing_conversation.assert_not_called()
    assert statuses(uid, store) == {'merging'}
