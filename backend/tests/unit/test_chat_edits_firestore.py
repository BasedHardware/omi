"""Exact undo and owner receipts against loopback Firestore, no cloud IO."""

from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4
import zlib
import os

import pytest
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
from database import chat_edits
from database.transcript_pointer import TranscriptSegmentsDecodeError
from config.policy import FirstSummaryPolicy
from utils.conversations.summary_delivery import refusal
from database.messaging import MessagingStore
from utils.messaging.undo import UndoStore
from utils.messaging.projection import SurfaceRuntime, chat_write_runtime
from utils.messaging.contracts import Principal
from utils.messaging import undo
from utils.retrieval.tools.edit_tools import envelope


@pytest.fixture
def store(monkeypatch):
    host = os.getenv('MESSAGING_TEST_FIRESTORE_HOST')
    if not host:
        pytest.skip('Loopback Firestore not requested')
    assert host.startswith('127.0.0.1:')
    monkeypatch.setenv('FIRESTORE_EMULATOR_HOST', host)
    client = firestore.Client(project='demo-chat-edits-' + uuid4().hex[:8], credentials=AnonymousCredentials())
    yield MessagingStore(firestore_client=client)
    client.close()


@pytest.mark.parametrize(
    'kind,collection,before,after',
    [
        (
            'conversation',
            'conversations',
            {
                'structured': {'title': 'Old', 'overview': 'Summary'},
                'transcript_segments': zlib.compress(b'[{"text":"unchanged","start":0,"end":1}]'),
                'transcript_segments_compressed': True,
            },
            {
                'structured': {'title': 'New', 'overview': 'Summary'},
                'user_title': 'New',
                'user_corrections': [{'note': 'Film correction'}],
                'transcript_segments': zlib.compress(b'[{"text":"unchanged","start":0,"end":1}]'),
                'transcript_segments_compressed': True,
            },
        ),
        (
            'person',
            'people',
            {'name': 'Old', 'aliases': ['Alias'], 'updated_at': datetime(2026, 10, 1, tzinfo=timezone.utc)},
            {'name': 'New', 'aliases': ['Alias', 'Old'], 'updated_at': datetime(2026, 10, 11, tzinfo=timezone.utc)},
        ),
        (
            'task',
            'action_items',
            {'description': 'Task', 'completed': False, 'due_at': datetime(2099, 10, 11, tzinfo=timezone.utc)},
            {
                'description': 'Task',
                'completed': True,
                'deleted': True,
                'deleted_at': datetime(2026, 10, 11, tzinfo=timezone.utc),
                'due_at': None,
            },
        ),
    ],
)
def test_exact_restore_including_missing_fields_and_timestamps(store, kind, collection, before, after):
    ref = store.user('owner').collection(collection).document('target')
    ref.set(before)
    prior = chat_edits.snapshot('owner', kind, 'target', firestore_client=store.db)
    ref.set(after)
    expected = chat_edits.snapshot('owner', kind, 'target', firestore_client=store.db)
    with pytest.raises(PermissionError):
        chat_edits.restore('foreign', kind, 'target', expected, prior, firestore_client=store.db)
    ref.update({'description' if kind == 'task' else 'name' if kind == 'person' else 'structured': 'concurrent'})
    with pytest.raises(PermissionError):
        chat_edits.restore('owner', kind, 'target', expected, prior, firestore_client=store.db)
    ref.set(after)
    chat_edits.restore('owner', kind, 'target', expected, prior, firestore_client=store.db)
    restored = ref.get().to_dict()
    if kind == 'conversation':
        # The write hook refreshes the Home version on every structured write.
        version = UUID(hex=restored['home_source_version'])
        assert version.version == 4
        before = {**before, 'home_source_version': version.hex, 'home_content_invalidated': False}
    assert restored == before


def test_undo_refuses_undecodable_speech(store):
    ref = store.user('owner').collection('conversations').document('target')
    ref.set({'user_title': 'New', 'transcript_segments': b'unchanged'})
    stored = ref.get().to_dict()
    with pytest.raises(TranscriptSegmentsDecodeError):
        chat_edits.restore(
            'owner', 'conversation', 'target', {'user_title': 'New'}, {'user_title': 'Old'}, firestore_client=store.db
        )
    assert ref.get().to_dict() == stored


def test_undo_leaves_a_hidden_recording_alone(store):
    ref = store.user('owner').collection('conversations').document('target')
    ref.set({'user_title': 'New', 'pre_pairing_quarantined': True})
    after = ref.get().to_dict()
    expected = chat_edits.snapshot('owner', 'conversation', 'target', firestore_client=store.db)
    with pytest.raises(PermissionError):
        chat_edits.restore(
            'owner', 'conversation', 'target', expected, {'user_title': 'Old'}, firestore_client=store.db
        )
    assert ref.get().to_dict() == after


@pytest.mark.parametrize('field', ['user_title', 'user_overview'])
@pytest.mark.parametrize(
    'refused',
    [
        {},
        {'summary_completed_at': 150},
        {'discarded': True},
        {'status': 'processing'},
        {'finalization_job_id': 'owned'},
    ],
)
def test_manual_undo_restores_missing_fields_and_only_rearms_owed_debt(store, field, refused):
    ref = store.user('owner').collection('conversations').document('target')
    ref.set(
        {
            'status': 'completed',
            'structured': {'title': 'Minimum', 'title_provenance': 'server_minimum'},
            'summary_title_provenance': 'server_minimum',
            'summary_first_pending_at': 100,
            'summary_due_at': 160,
            'first_summary_policy': FirstSummaryPolicy(first_summary_deadline_seconds=60).to_dict(),
        }
    )
    previous = chat_edits.snapshot('owner', 'conversation', 'target', firestore_client=store.db)
    expected = chat_edits.apply_update(
        'owner', 'conversation', 'target', previous, {field: 'Manual'}, firestore_client=store.db
    )
    assert ref.get().to_dict()['summary_due_at'] is None
    if refused:
        ref.update(refused)
    chat_edits.restore('owner', 'conversation', 'target', expected, previous, firestore_client=store.db)
    restored = ref.get().to_dict()
    assert 'user_title' not in restored and 'user_overview' not in restored
    assert restored['summary_first_pending_at'] == 100
    assert restored['summary_due_at'] == (None if refused else 160)
    assert (refusal(restored) is None) == (not refused)


@pytest.mark.parametrize('field', ['user_title', 'user_overview'])
@pytest.mark.parametrize('remove', [None, firestore.DELETE_FIELD])
@pytest.mark.parametrize('existing_due', [None, 211])
def test_manual_update_removal_rearms_in_the_same_commit(store, field, remove, existing_due):
    ref = store.user('owner').collection('conversations').document('target')
    ref.set(
        {
            'status': 'completed',
            'structured': {'title': 'Minimum'},
            'summary_title_provenance': 'server_minimum',
            'summary_first_pending_at': 100,
            'summary_due_at': existing_due,
            'first_summary_policy': FirstSummaryPolicy(first_summary_deadline_seconds=60).to_dict(),
            field: 'Manual',
        }
    )
    previous = chat_edits.snapshot('owner', 'conversation', 'target', firestore_client=store.db)
    after = chat_edits.apply_update(
        'owner', 'conversation', 'target', previous, {field: remove, 'summary_due_at': None}, firestore_client=store.db
    )
    restored = ref.get().to_dict()
    assert restored.get(field) is None
    assert (field not in restored) == (remove is firestore.DELETE_FIELD)
    assert after == chat_edits.snapshot('owner', 'conversation', 'target', firestore_client=store.db)
    assert refusal(restored) is None
    assert restored['summary_due_at'] == (160 if existing_due is None else existing_due)
    chat_edits.restore('owner', 'conversation', 'target', after, previous, firestore_client=store.db)
    restored_manual = ref.get().to_dict()
    assert refusal(restored_manual) == 'manual'
    assert restored_manual['summary_due_at'] is None


def test_app_owner_undo_once_audit_and_reloaded_message(store, monkeypatch):
    store.user('owner').set({'name': 'Synthetic'})
    store.user('owner').collection('chat_sessions').document('session').set({'id': 'session'})
    manager = UndoStore(store)
    calls = []
    token = chat_write_runtime.set(SurfaceRuntime('app', '', Principal('owner'), session_id='session', turn_id='turn'))
    try:
        receipt = manager.record(
            'owner',
            'session',
            'person',
            'target',
            envelope({'name': 'Before'}, 'Before'),
            envelope({'name': 'After'}, 'After'),
        )
    finally:
        chat_write_runtime.reset(token)
    store.user('owner').collection('messages').document('auto-document').set(
        {'id': 'message', 'content_blocks': [dict(receipt.content_block)]}
    )
    manager.bind_message('owner', receipt.id, 'message')
    monkeypatch.setattr(undo, 'apply_inverse', lambda uid, payload: calls.append((uid, payload)))
    with pytest.raises(LookupError):
        manager.undo_for_owner('foreign', receipt.id)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: manager.undo_for_owner('owner', receipt.id), range(2)))
    assert len(calls) == 1
    assert any(result.status == 'undone' for result in results)
    replay = manager.undo_for_owner('owner', receipt.id)
    assert replay.status == 'already_undone' and replay.block.undoneAt and not replay.block.undoable
    audit = store.user('owner').collection('chat_edit_audit').document(receipt.id).get().to_dict()
    assert audit['uid'] == 'owner' and audit['tool'] == 'rename_person' and audit['surface'] == 'app'
    assert audit['before_hash'] != audit['after_hash']
    assert 'Before' not in str(audit) and 'After' not in str(audit)
    blocks = store.user('owner').collection('messages').document('auto-document').get().to_dict()['content_blocks']
    assert blocks[0]['undoneAt'] and not blocks[0]['undoable']


def test_task_completion_edit_writes_canonical_mirrors_and_undoes_exactly(store):
    """A chat completion edit must pass the fence and undo back to the exact prior row.

    Regression for `Unsupported chat edit field`: the write codec derives
    `status` from `completed`, so the fence has to accept and snapshot it.
    """
    from database.action_item_codec import prepare_action_item_for_write

    ref = store.user('owner').collection('action_items').document('target')
    original = {'description': 'Task', 'completed': False, 'status': 'active', 'due_at': None}
    ref.set(original)
    previous = chat_edits.snapshot('owner', 'task', 'target', firestore_client=store.db)
    updates = prepare_action_item_for_write(
        {'completed': True, 'completed_at': datetime(2026, 11, 23, tzinfo=timezone.utc)}, partial=True
    )
    expected = chat_edits.apply_update('owner', 'task', 'target', previous, updates, firestore_client=store.db)
    written = ref.get().to_dict()
    assert written['completed'] is True
    assert written['status'] == 'completed'
    chat_edits.restore('owner', 'task', 'target', expected, previous, firestore_client=store.db)
    assert ref.get().to_dict() == original


def test_task_due_edit_clears_structured_due_and_undoes_exactly(store):
    """A chat due-date edit writes the codec's `due` mirror and undo restores it."""
    from database.action_item_codec import prepare_action_item_for_write

    ref = store.user('owner').collection('action_items').document('target')
    original = {
        'description': 'Task',
        'completed': False,
        'status': 'active',
        'due_at': datetime(2099, 1, 1, tzinfo=timezone.utc),
        'due': {'kind': 'instant', 'instant': datetime(2099, 1, 1, tzinfo=timezone.utc), 'timezone': 'UTC'},
    }
    ref.set(original)
    previous = chat_edits.snapshot('owner', 'task', 'target', firestore_client=store.db)
    updates = prepare_action_item_for_write({'due_at': datetime(2099, 2, 2, tzinfo=timezone.utc)}, partial=True)
    expected = chat_edits.apply_update('owner', 'task', 'target', previous, updates, firestore_client=store.db)
    written = ref.get().to_dict()
    assert written['due_at'] == datetime(2099, 2, 2, tzinfo=timezone.utc)
    assert written['due'] is None
    chat_edits.restore('owner', 'task', 'target', expected, previous, firestore_client=store.db)
    assert ref.get().to_dict() == original
