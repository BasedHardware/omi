import sys
from contextlib import nullcontext
from datetime import datetime, timezone
from types import ModuleType

import pytest

from fastapi import BackgroundTasks, HTTPException

from routers import conversations as conversations_router

UID = 'uid-delete-reminders'
DUE = datetime(2026, 9, 20, 15, tzinfo=timezone.utc)


def _delete_with_tasks(monkeypatch, tasks, vector_batch_fn=None, source_lookup=None, cascade=True, cancelled=None):
    if cancelled is None:
        cancelled = []
    monkeypatch.setattr(
        conversations_router.conversations_db, 'get_conversation_raw_snapshot', source_lookup or (lambda *a, **kw: {})
    )
    monkeypatch.setattr(conversations_router.conversation_tombstones, 'record_deletion', lambda *a, **kw: None)
    # #25610's already-deleted short-circuit reads the tombstone first; this row was never deleted.
    monkeypatch.setattr(conversations_router.conversation_tombstones, 'is_deleted', lambda *a, **kw: False)
    monkeypatch.setattr(conversations_router, 'delete_owner_prompt_embedding_cache', lambda *a: None)
    vectors = []
    monkeypatch.setattr(conversations_router, 'MemoryService', lambda db_client=None: object())
    monkeypatch.setattr(conversations_router, 'retraction_can_be_skipped', lambda *a, **k: True)
    monkeypatch.setattr(conversations_router, 'destructive_operation_gate', lambda *a, **k: nullcontext())
    monkeypatch.setattr(conversations_router, '_legal_hold_defers_delete', lambda uid: False)
    monkeypatch.setattr(conversations_router, 'delete_conversation_screen_frames', lambda *a, **k: None)
    monkeypatch.setattr(conversations_router, 'delete_conversation_and_frame_evidence', lambda *a, **k: None)
    monkeypatch.setattr(conversations_router, 'delete_vector', lambda *a, **k: None)
    monkeypatch.setattr(conversations_router, 'delete_transcript_chunk_vectors', lambda *a, **k: None)
    monkeypatch.setattr(
        conversations_router,
        'delete_action_item_vectors_batch',
        vector_batch_fn or (lambda uid, ids: vectors.append((uid, list(ids)))),
        raising=False,
    )
    monkeypatch.setattr(
        conversations_router.action_items_db, 'get_action_items_by_conversation', lambda uid, cid: list(tasks)
    )
    monkeypatch.setattr(
        conversations_router.action_items_db, 'delete_action_items_for_conversation', lambda uid, cid: len(tasks)
    )
    monkeypatch.setattr(conversations_router.action_items_db, 'get_action_items', lambda *a, **k: [])
    notifications = ModuleType('utils.notifications')
    notifications.sync_action_item_reminder = lambda **kwargs: cancelled.append(kwargs)
    monkeypatch.setitem(sys.modules, 'utils.notifications', notifications)
    conversations_router.delete_conversation('conv-1', BackgroundTasks(), cascade=cascade, uid=UID)
    return cancelled, vectors


def test_cascade_delete_cancels_reminders_of_deleted_open_tasks(monkeypatch):
    cancelled, _vectors = _delete_with_tasks(
        monkeypatch,
        [
            {'id': 'due-open', 'due_at': DUE, 'completed': False},
            {'id': 'due-done', 'due_at': DUE, 'completed': True},
            {'id': 'no-due', 'due_at': None, 'completed': False},
        ],
    )
    assert cancelled == [
        {'user_id': UID, 'action_item_id': 'due-open', 'description': '', 'completed': True, 'due_at': None}
    ]


def test_cascade_delete_without_tasks_sends_nothing(monkeypatch):
    cancelled, vectors = _delete_with_tasks(monkeypatch, [])
    assert cancelled == []
    assert vectors == []


def test_cascade_delete_drops_the_removed_tasks_search_vectors(monkeypatch):
    """A deleted task's vector must not survive as a ghost.

    find_similar_action_items feeds the extraction prompt so the LLM can suppress
    duplicate tasks; a deleted task's orphaned vector makes a real new task look
    like a duplicate and it is silently never created.
    """
    _cancelled, vectors = _delete_with_tasks(
        monkeypatch,
        [
            {'id': 'due-open', 'due_at': DUE, 'completed': False},
            {'id': 'no-due', 'due_at': None, 'completed': False},
        ],
    )
    assert vectors == [(UID, ['due-open', 'no-due'])]


def test_cascade_delete_cancels_reminders_even_if_vector_delete_raises(monkeypatch):
    """A Pinecone failure when dropping task vectors must not prevent reminder cancellation."""

    def _exploding_delete_vectors(uid, ids):
        raise RuntimeError("Pinecone unavailable")

    cancelled = []
    with pytest.raises(HTTPException) as failure:
        _delete_with_tasks(
            monkeypatch,
            [{'id': 'due-open', 'due_at': DUE, 'completed': False}],
            vector_batch_fn=_exploding_delete_vectors,
            cancelled=cancelled,
        )
    assert failure.value.status_code == 503
    assert cancelled == [
        {'user_id': UID, 'action_item_id': 'due-open', 'description': '', 'completed': True, 'due_at': None}
    ]


@pytest.mark.parametrize('configured', [False, True])
def test_donor_inventory_read_only_when_canonical_bucket_configured(monkeypatch, configured):
    if configured:
        monkeypatch.setenv('BUCKET_CANONICAL_AUDIO', 'canonical')
    else:
        monkeypatch.delenv('BUCKET_CANONICAL_AUDIO', raising=False)
    reads = []

    def lookup(uid, cid, **kwargs):
        reads.append((uid, cid, kwargs.get('field_paths')))
        return {'sync_merged_from': ['donor']}

    _delete_with_tasks(monkeypatch, [], source_lookup=lookup)
    expected = [(UID, 'conv-1', ['id', 'status', 'sync_merged_into', 'transcript_corrections_moved_to'])]
    if configured:
        expected.append((UID, 'conv-1', ['sync_merged_from', 'unresolved_source_ids']))
    assert reads == expected


@pytest.mark.parametrize('cascade', [True, False])
def test_every_delete_also_looks_at_tasks_linked_only_by_evidence(monkeypatch, cascade):
    look = []
    monkeypatch.setattr(conversations_router, 'cancel_unsourced_reminders', lambda *a: look.append(a))
    monkeypatch.setattr(conversations_router, 'delete_privacy_conversation_audio', lambda *a, **k: None)
    monkeypatch.setattr(conversations_router, 'settle_interrupted_delete', lambda *a, **k: None)
    _delete_with_tasks(monkeypatch, [], cascade=cascade)
    assert look == [(UID, 'conv-1')]
