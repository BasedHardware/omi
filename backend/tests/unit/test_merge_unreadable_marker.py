"""A merge whose summary cannot be made yet keeps its sources: the user gets them back, nothing is lost."""

from __future__ import annotations

from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from database import conversation_merge_jobs as jobs, review_overlay_merge
from database.conversation_markers import ConversationMarkersUnavailable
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
    monkeypatch.setattr(jobs, '_now', lambda: NOW)
    rows = merge.conversations_db
    monkeypatch.setattr(
        rows, 'get_conversation', lambda _uid, cid: dict(store.rows[('users', uid, 'conversations', cid)])
    )
    monkeypatch.setattr(merge, '_collect_all_photos', lambda *a: [])
    monkeypatch.setattr(merge, '_copy_audio_chunks_for_merge', lambda *a, **k: [])
    lifecycle = merge.lifecycle_service
    monkeypatch.setattr(lifecycle, 'create_processing_conversation', MagicMock())
    monkeypatch.setattr(lifecycle, 'processing_admission_guard', lambda *a, **k: nullcontext())
    monkeypatch.setattr(lifecycle, 'complete', MagicMock())
    monkeypatch.setattr(review_overlay_merge, 'transfer', lambda *a, **k: False)
    monkeypatch.setattr(notification_dispatch, 'dispatch_merge_completed', lambda *a: None)
    monkeypatch.setattr(merge, '_delete_conversation_and_related_data', MagicMock())
    # The real summary run, up to its first look at the marker.
    monkeypatch.setattr(pc.funded_processing, 'enabled', lambda *a: False)
    monkeypatch.setattr(pc, 'is_release_probe_uid', lambda _uid: False)
    monkeypatch.setattr(pc, '_enrich_meeting_context', lambda *a: None)
    monkeypatch.setattr(pc, 'resolve_speakers_for_processing', lambda *a, **k: False)
    monkeypatch.setattr(pc, 'deleted_ids', MagicMock(side_effect=ConversationMarkersUnavailable('down')))
    return uid, store


def statuses(uid, store):
    return {store.rows[('users', uid, 'conversations', cid)]['status'] for cid in SOURCES}


@pytest.mark.asyncio
async def test_an_unreadable_marker_ends_the_merge_with_every_source_back(world, monkeypatch):
    uid, store = world
    job = jobs.admit(uid, list(SOURCES), True)
    assert statuses(uid, store) == {'merging'}

    assert await merge_conversations_job.run(job['job_id']) == 'recovery_pending'

    pc.deleted_ids.assert_called_once_with(uid, [job['merge_target_id']])
    merge._delete_conversation_and_related_data.assert_not_called()
    merge.lifecycle_service.complete.assert_not_called()

    # The sweeper recovers the job once its lease is over.
    monkeypatch.setattr(jobs, '_now', lambda: NOW + jobs.LEASE + timedelta(seconds=1))
    assert merge_conversations_job.reconcile(job['job_id']) == 'rolled_back'
    assert statuses(uid, store) == {'completed'}


def test_a_merge_outside_a_job_gives_the_sources_back_itself(world, monkeypatch):
    uid, _store = world
    rolled_back = MagicMock()
    monkeypatch.setattr(merge, '_handle_merge_failure', rolled_back)
    merge.perform_merge_async(uid, list(SOURCES))
    pc.deleted_ids.assert_called_once()
    merge._delete_conversation_and_related_data.assert_not_called()
    assert rolled_back.call_args.kwargs['failure_phase'] is merge.MergeFailurePhase.BEFORE_SOURCE_DELETION
