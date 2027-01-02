"""Tests for Developer API soft-deleted conversation access guard.

Verifies that soft-deleted conversations (deleted=True / is_soft_deleted)
are properly guarded and return 404 Not Found in Developer API endpoints:
- GET /v1/dev/user/conversations/{conversation_id}
- PATCH /v1/dev/user/conversations/{conversation_id}
- DELETE /v1/dev/user/conversations/{conversation_id}
"""

from __future__ import annotations

from contextlib import nullcontext
import os
from unittest.mock import MagicMock
import pytest
from fastapi import HTTPException

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

from database import conversations as conversations_db
from database.conversation_tombstones import DeleteScope
from routers import developer as dev_routes
from routers.developer import UpdateConversationRequest

pytestmark = pytest.mark.usefixtures('nothing_deleted')


@pytest.fixture(autouse=True)
def reminders(monkeypatch):
    """test_action_item_source_answers_emulator.py runs the real look at the tasks."""
    monkeypatch.setattr(dev_routes, 'cancel_unsourced_reminders', cancel := MagicMock())
    return cancel


def _make_conversation(deleted: bool = False, locked: bool = False, conversation_id: str = 'conv-1') -> dict:
    return {
        'id': conversation_id,
        'deleted': deleted,
        'is_locked': locked,
        'structured': {
            'title': 'Test Conversation',
            'overview': 'Test overview',
            'action_items': [],
            'events': [],
            'category': 'personal',
        },
        'transcript_segments': [],
        'started_at': '2024-01-01T00:00:00',
        'finished_at': '2024-01-01T01:00:00',
        'created_at': 1704067200,
        'discarded': False,
        'visibility': 'private',
        'geolocation': None,
        'language': 'en',
        'status': 'completed',
        'source': 'friend',
    }


class TestDevApiDeletedConversationGuard:
    """Developer API conversation GET/PATCH/DELETE must reject soft-deleted records with 404."""

    def test_get_conversation_rejects_deleted(self, monkeypatch):
        """GET /v1/dev/user/conversations/{id} must raise 404 when deleted=True."""
        monkeypatch.setattr(
            conversations_db,
            'get_conversation',
            lambda uid, conv_id, **kwargs: _make_conversation(deleted=True, conversation_id=conv_id),
        )

        auth_mock = MagicMock()
        auth_mock.uid = 'test-uid'
        auth_mock.key_id = 'test-key'
        auth_mock.app_id = 'test-app'

        with pytest.raises(HTTPException) as exc_info:
            dev_routes.get_conversation_endpoint(
                conversation_id='conv-1',
                include_transcript=False,
                uid=auth_mock,
            )
        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == 'Conversation ID not found or unknown conversation sub-route'

    def test_get_conversation_allows_active(self, monkeypatch):
        """GET /v1/dev/user/conversations/{id} returns active conversation."""
        monkeypatch.setattr(
            conversations_db,
            'get_conversation',
            lambda uid, conv_id, **kwargs: _make_conversation(deleted=False, conversation_id=conv_id),
        )
        monkeypatch.setattr(dev_routes, 'populate_folder_names', lambda uid, convs: None)

        auth_mock = MagicMock()
        auth_mock.uid = 'test-uid'
        auth_mock.key_id = 'test-key'
        auth_mock.app_id = 'test-app'

        res = dev_routes.get_conversation_endpoint(
            conversation_id='conv-1',
            include_transcript=False,
            uid=auth_mock,
        )
        assert res['id'] == 'conv-1'
        assert res.get('deleted') is False

    def test_delete_conversation_rejects_deleted(self, monkeypatch):
        """DELETE /v1/dev/user/conversations/{id} must raise 404 when deleted=True."""
        monkeypatch.setattr(
            conversations_db,
            'get_conversation',
            lambda uid, conv_id, **kwargs: _make_conversation(deleted=True, conversation_id=conv_id),
        )

        monkeypatch.setattr(dev_routes.conversation_tombstones, 'is_deleted', lambda uid, cid: False)

        with pytest.raises(HTTPException) as exc_info:
            dev_routes.delete_conversation_endpoint(conversation_id='conv-1', uid='test-uid')
        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == 'Conversation not found'

    def test_delete_conversation_allows_active(self, monkeypatch):
        """DELETE /v1/dev/user/conversations/{id} deletes active conversation."""
        conv = _make_conversation(deleted=False, conversation_id='conv-1')
        conv['sync_merged_from'] = ['donor-1']
        monkeypatch.setattr(
            conversations_db,
            'get_conversation',
            lambda uid, conv_id, **kwargs: conv,
        )

        mock_record_deletion = MagicMock()
        monkeypatch.setattr(dev_routes.conversation_tombstones, 'record_deletion', mock_record_deletion)
        monkeypatch.setattr('database.legal_holds.destructive_operation_gate', lambda *a, **k: nullcontext())
        # The delete also purges audio and derived evidence (#23010); none of it may reach real GCS here.
        mock_prompt_cache = MagicMock()
        monkeypatch.setattr('utils.other.storage.delete_owner_prompt_embedding_cache', mock_prompt_cache)
        mock_audio = MagicMock()
        monkeypatch.setattr('utils.other.storage.delete_privacy_conversation_audio', mock_audio)
        mock_frames = MagicMock()
        monkeypatch.setattr('utils.screen_frames.store.delete_conversation_screen_frames', mock_frames)
        mock_delete_evidence = MagicMock()
        monkeypatch.setattr(
            'services.conversation_frame_evidence.delete_conversation_and_frame_evidence', mock_delete_evidence
        )
        monkeypatch.setattr(dev_routes.vector_db, 'delete_vector', MagicMock())
        monkeypatch.setattr(dev_routes.vector_db, 'delete_transcript_chunk_vectors', MagicMock())

        result = dev_routes.delete_conversation_endpoint(conversation_id='conv-1', uid='test-uid')
        assert result == {"success": True}
        mock_record_deletion.assert_called_once_with(
            'test-uid', 'conv-1', expected_exists=True, seen_open=False, owes=DeleteScope.CONVERSATION
        )
        mock_prompt_cache.assert_called_once_with('test-uid', 'conv-1')
        mock_audio.assert_called_once_with(
            'test-uid', 'conv-1', source_ids=['donor-1'], owner_delete=True, keep_shared_originals=True
        )
        mock_frames.assert_called_once_with('test-uid', 'conv-1')
        mock_delete_evidence.assert_called_once_with('test-uid', 'conv-1')

    def test_delete_conversation_rejects_merged_donor_redirect(self, monkeypatch):
        """DELETE /v1/dev/user/conversations/{id} must reject merged donor redirects with 404."""
        conv = _make_conversation(deleted=False, conversation_id='donor-1')
        conv['sync_merged_into'] = 'survivor-1'
        monkeypatch.setattr(conversations_db, 'get_conversation', lambda uid, conv_id, **kwargs: conv)

        with pytest.raises(HTTPException) as exc_info:
            dev_routes.delete_conversation_endpoint(conversation_id='donor-1', uid='test-uid')
        assert exc_info.value.status_code == 404

    def test_delete_conversation_maps_audio_purge_error_to_503_before_doc_delete(self, monkeypatch):
        """A failed audio purge returns retryable 503 without removing the conversation row."""
        from database.account_deletion_operational_holds import StoragePrefixPurgeError

        monkeypatch.setattr(
            conversations_db,
            'get_conversation',
            lambda uid, conv_id, **kwargs: _make_conversation(deleted=False, conversation_id=conv_id),
        )
        monkeypatch.setattr(dev_routes.conversation_tombstones, 'record_deletion', MagicMock())
        monkeypatch.setattr('database.legal_holds.destructive_operation_gate', lambda *a, **k: nullcontext())
        monkeypatch.setattr('utils.other.storage.delete_owner_prompt_embedding_cache', MagicMock())
        monkeypatch.setattr(
            'utils.other.storage.delete_privacy_conversation_audio',
            MagicMock(side_effect=StoragePrefixPurgeError('gcs transient')),
        )
        mock_frames = MagicMock()
        monkeypatch.setattr('utils.screen_frames.store.delete_conversation_screen_frames', mock_frames)
        mock_delete_evidence = MagicMock()
        monkeypatch.setattr(
            'services.conversation_frame_evidence.delete_conversation_and_frame_evidence', mock_delete_evidence
        )

        with pytest.raises(HTTPException) as exc_info:
            dev_routes.delete_conversation_endpoint(conversation_id='conv-1', uid='test-uid')
        assert exc_info.value.status_code == 503
        mock_frames.assert_not_called()
        mock_delete_evidence.assert_not_called()

    def test_delete_conversation_maps_legal_hold_to_409_without_tombstone(self, monkeypatch):
        """An active legal hold or busy account gate rejects with 409 before recording deletion."""
        from contextlib import contextmanager
        from database.legal_holds import LegalHoldActive

        @contextmanager
        def held_gate(*args, **kwargs):
            raise LegalHoldActive('active hold')
            yield

        monkeypatch.setattr(
            conversations_db,
            'get_conversation',
            lambda uid, conv_id, **kwargs: _make_conversation(deleted=False, conversation_id=conv_id),
        )
        mock_record_deletion = MagicMock()
        monkeypatch.setattr(dev_routes.conversation_tombstones, 'record_deletion', mock_record_deletion)
        monkeypatch.setattr('database.legal_holds.destructive_operation_gate', held_gate)
        mock_audio = MagicMock()
        monkeypatch.setattr('utils.other.storage.delete_privacy_conversation_audio', mock_audio)
        mock_delete_evidence = MagicMock()
        monkeypatch.setattr(
            'services.conversation_frame_evidence.delete_conversation_and_frame_evidence', mock_delete_evidence
        )

        with pytest.raises(HTTPException) as exc_info:
            dev_routes.delete_conversation_endpoint(conversation_id='conv-1', uid='test-uid')
        assert exc_info.value.status_code == 409
        assert exc_info.value.detail == 'account_gate_busy'
        mock_record_deletion.assert_not_called()
        mock_audio.assert_not_called()
        mock_delete_evidence.assert_not_called()

    def test_delete_conversation_maps_donor_retraction_gate_busy_to_409(self, monkeypatch):
        """Gate contention inside delete_conversation_and_frame_evidence maps to 409, not 500."""
        from database.legal_holds import DestructiveOperationInProgress

        monkeypatch.setattr(
            conversations_db,
            'get_conversation',
            lambda uid, conv_id, **kwargs: _make_conversation(deleted=False, conversation_id=conv_id),
        )
        monkeypatch.setattr(dev_routes.conversation_tombstones, 'record_deletion', MagicMock())
        monkeypatch.setattr('database.legal_holds.destructive_operation_gate', lambda *a, **k: nullcontext())
        monkeypatch.setattr('utils.other.storage.delete_owner_prompt_embedding_cache', MagicMock())
        monkeypatch.setattr('utils.other.storage.delete_privacy_conversation_audio', MagicMock())
        monkeypatch.setattr('utils.screen_frames.store.delete_conversation_screen_frames', MagicMock())
        monkeypatch.setattr(
            'services.conversation_frame_evidence.delete_conversation_and_frame_evidence',
            MagicMock(side_effect=DestructiveOperationInProgress('donor retraction gate busy')),
        )

        with pytest.raises(HTTPException) as exc_info:
            dev_routes.delete_conversation_endpoint(conversation_id='conv-1', uid='test-uid')
        assert exc_info.value.status_code == 409
        assert exc_info.value.detail == 'account_gate_busy'

    def test_repeated_delete_finishes_the_cleanup_of_a_row_the_first_request_hid(self, monkeypatch):
        """A first request that stopped at 503 leaves a hidden row; the repeat completes instead of answering 404."""
        from database.account_deletion_operational_holds import StoragePrefixPurgeError

        row = _make_conversation(deleted=False, conversation_id='conv-1')
        monkeypatch.setattr(conversations_db, 'get_conversation', lambda uid, conv_id, **kwargs: dict(row))
        monkeypatch.setattr(dev_routes.conversation_tombstones, 'is_deleted', lambda uid, cid: row['deleted'])
        monkeypatch.setattr(
            dev_routes.conversation_tombstones, 'record_deletion', lambda uid, cid, **_: row.update(deleted=True)
        )
        monkeypatch.setattr('database.legal_holds.destructive_operation_gate', lambda *a, **k: nullcontext())
        monkeypatch.setattr('utils.other.storage.delete_owner_prompt_embedding_cache', MagicMock())
        monkeypatch.setattr(
            'utils.other.storage.delete_privacy_conversation_audio',
            MagicMock(side_effect=[StoragePrefixPurgeError('gcs transient'), None]),
        )
        monkeypatch.setattr('utils.screen_frames.store.delete_conversation_screen_frames', MagicMock())
        evidence = MagicMock()
        monkeypatch.setattr('services.conversation_frame_evidence.delete_conversation_and_frame_evidence', evidence)
        monkeypatch.setattr(dev_routes.vector_db, 'delete_vector', MagicMock())
        monkeypatch.setattr(dev_routes.vector_db, 'delete_transcript_chunk_vectors', MagicMock())

        with pytest.raises(HTTPException) as exc_info:
            dev_routes.delete_conversation_endpoint(conversation_id='conv-1', uid='test-uid')
        assert exc_info.value.status_code == 503
        assert dev_routes.delete_conversation_endpoint(conversation_id='conv-1', uid='test-uid') == {'success': True}
        evidence.assert_called_once_with('test-uid', 'conv-1')

    def test_delete_conversation_retries_after_partial_lake_purge_via_raw_snapshot(self, monkeypatch):
        """After a 503 LakeFetchError deletes the lake transcript blob, retry falls back to raw snapshot."""
        from utils.other import object_lake

        raw_row = _make_conversation(deleted=False, conversation_id='conv-1')
        raw_row['sync_merged_from'] = ['donor-1']
        tombstoned = [False]
        get_conv = MagicMock(side_effect=[raw_row, None])
        get_raw = MagicMock(return_value=raw_row)
        monkeypatch.setattr(conversations_db, 'get_conversation', get_conv)
        monkeypatch.setattr(conversations_db, 'get_conversation_raw_snapshot', get_raw)
        monkeypatch.setattr(dev_routes.conversation_tombstones, 'is_deleted', lambda uid, cid: tombstoned[0])
        monkeypatch.setattr(
            dev_routes.conversation_tombstones,
            'record_deletion',
            lambda uid, cid, **kw: tombstoned.__setitem__(0, True),
        )
        monkeypatch.setattr('database.legal_holds.destructive_operation_gate', lambda *a, **k: nullcontext())
        monkeypatch.setattr('utils.other.storage.delete_owner_prompt_embedding_cache', MagicMock())
        mock_audio = MagicMock()
        monkeypatch.setattr('utils.other.storage.delete_privacy_conversation_audio', mock_audio)
        monkeypatch.setattr('utils.screen_frames.store.delete_conversation_screen_frames', MagicMock())
        mock_evidence = MagicMock(side_effect=[object_lake.LakeFetchError('lake transient'), None])
        monkeypatch.setattr(
            'services.conversation_frame_evidence.delete_conversation_and_frame_evidence', mock_evidence
        )
        monkeypatch.setattr(dev_routes.vector_db, 'delete_vector', MagicMock())
        monkeypatch.setattr(dev_routes.vector_db, 'delete_transcript_chunk_vectors', MagicMock())

        with pytest.raises(HTTPException) as exc_info:
            dev_routes.delete_conversation_endpoint(conversation_id='conv-1', uid='test-uid')
        assert exc_info.value.status_code == 503

        result = dev_routes.delete_conversation_endpoint(conversation_id='conv-1', uid='test-uid')
        assert result == {'success': True}
        assert get_raw.call_count == 1
        assert mock_audio.call_count == 2
        mock_audio.assert_called_with(
            'test-uid', 'conv-1', source_ids=['donor-1'], owner_delete=True, keep_shared_originals=True
        )

    def test_delete_conversation_defers_batch_purges_inside_gate(self, monkeypatch):
        """Developer delete enters deferred_batch_purges so record_deletion arms jobs instead of scanning inline."""
        from contextlib import contextmanager

        deferred_entered = []

        @contextmanager
        def track_defer(uid):
            deferred_entered.append(('enter', uid))
            yield
            deferred_entered.append(('exit', uid))

        monkeypatch.setattr(
            conversations_db,
            'get_conversation',
            lambda uid, conv_id, **kwargs: _make_conversation(deleted=False, conversation_id=conv_id),
        )
        monkeypatch.setattr('utils.conversations.deletion_batch_purge.deferred_batch_purges', track_defer)
        monkeypatch.setattr('database.legal_holds.destructive_operation_gate', lambda *a, **k: nullcontext())
        monkeypatch.setattr(
            dev_routes.conversation_tombstones,
            'record_deletion',
            lambda uid, cid, **kw: deferred_entered.append(('record', cid)),
        )
        monkeypatch.setattr('utils.other.storage.delete_owner_prompt_embedding_cache', MagicMock())
        monkeypatch.setattr('utils.other.storage.delete_privacy_conversation_audio', MagicMock())
        monkeypatch.setattr('utils.screen_frames.store.delete_conversation_screen_frames', MagicMock())
        monkeypatch.setattr('services.conversation_frame_evidence.delete_conversation_and_frame_evidence', MagicMock())
        monkeypatch.setattr(dev_routes.vector_db, 'delete_vector', MagicMock())
        monkeypatch.setattr(dev_routes.vector_db, 'delete_transcript_chunk_vectors', MagicMock())

        assert dev_routes.delete_conversation_endpoint(conversation_id='conv-1', uid='test-uid') == {'success': True}
        assert deferred_entered == [('enter', 'test-uid'), ('record', 'conv-1'), ('exit', 'test-uid')]

    def test_patch_conversation_rejects_deleted(self, monkeypatch):
        """PATCH /v1/dev/user/conversations/{id} must raise 404 when deleted=True."""
        monkeypatch.setattr(
            conversations_db,
            'get_conversation',
            lambda uid, conv_id, **kwargs: _make_conversation(deleted=True, conversation_id=conv_id),
        )

        request = UpdateConversationRequest(title='New Title')
        with pytest.raises(HTTPException) as exc_info:
            dev_routes.update_conversation_endpoint(conversation_id='conv-1', request=request, uid='test-uid')
        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == 'Conversation not found'

    def test_patch_conversation_allows_active(self, monkeypatch):
        """PATCH /v1/dev/user/conversations/{id} updates title for active conversation."""
        monkeypatch.setattr(
            conversations_db,
            'get_conversation',
            lambda uid, conv_id, **kwargs: _make_conversation(deleted=False, conversation_id=conv_id),
        )
        mock_update_title = MagicMock()
        monkeypatch.setattr(conversations_db, 'update_conversation_title', mock_update_title)
        monkeypatch.setattr(dev_routes, 'populate_folder_names', lambda uid, convs: None)

        request = UpdateConversationRequest(title='New Title')
        result = dev_routes.update_conversation_endpoint(conversation_id='conv-1', request=request, uid='test-uid')
        mock_update_title.assert_called_once_with('test-uid', 'conv-1', 'New Title')
        assert result['id'] == 'conv-1'
