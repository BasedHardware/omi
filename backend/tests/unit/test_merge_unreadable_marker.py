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

from database import conversation_merge_jobs as jobs, conversation_tombstones, review_overlay_merge
from database.conversation_markers import ConversationMarkersUnavailable
from database.conversation_merge_policy import TARGET_JOB
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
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
async def test_a_failed_summary_gives_every_source_back_even_when_the_first_rollback_fails(world, monkeypatch, error):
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
