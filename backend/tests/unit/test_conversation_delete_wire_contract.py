"""Released-client wire contract for DELETE /v1/conversations/{conversation_id}.

The 2026-07-04 response_model backfill (e22938ac78) silently converted this
route from ``status_code=204`` to a 200-with-body. The released mobile client
(``app/lib/backend/http/api/conversations.dart::deleteConversationServer``)
gates delete success on exactly 204, so every conversation delete read as a
failure there: the optimistic tombstone was dropped, the server-cursor bookkeeping
skipped the rebase, and once the server delete itself could not complete the
conversation resurfaced on the next refresh (#10446 recurrence class).

Two layers assert the same contract so one layer failing alone cannot hide the
drift: the router declaration and the generated app-client OpenAPI spec.
"""

from __future__ import annotations

import json
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from google.api_core.exceptions import InvalidArgument, ServiceUnavailable

from database import speaker_auto_enroll
from database.conversation_tombstones import DeleteScope
from routers import conversations
from database.legal_holds import DestructiveOperationInProgress
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreTransaction
from utils.other.account_gate_app import register_account_gate_handlers

ROOT_DIR = Path(__file__).resolve().parents[3]
APP_CLIENT_SPEC_PATH = ROOT_DIR / 'docs' / 'api-reference' / 'app-client-openapi.json'

CONVERSATION_DELETE_PATH = '/v1/conversations/{conversation_id}'
EXPECTED = 'X-Omi-Expected-Updated-At'
STAMP = '2026-12-26T22:45:54.123456Z'
CONDITIONAL_HEADERS = [
    [(EXPECTED, STAMP)],
    [(EXPECTED, '2000-01-01T00:00:00Z')],
    [(EXPECTED, 'bad')],
    [(EXPECTED, STAMP), (EXPECTED.lower(), STAMP)],
]


def _conversation_delete_route() -> APIRoute:
    matches = [
        route
        for route in conversations.router.routes
        if isinstance(route, APIRoute) and route.path == CONVERSATION_DELETE_PATH and 'DELETE' in route.methods
    ]
    assert matches, 'conversation delete route must stay registered'
    return matches[0]


def test_conversation_delete_declares_released_204_contract():
    route = _conversation_delete_route()

    assert route.status_code == 204
    # A 204 route has no body; a response_model forces FastAPI to serialize one.
    assert route.response_model is None


def test_app_client_spec_declares_204_not_200_for_conversation_delete():
    spec = json.loads(APP_CLIENT_SPEC_PATH.read_text())
    responses = spec['paths'][CONVERSATION_DELETE_PATH]['delete']['responses']

    assert '204' in responses
    # The released mobile client treats a 200 body as a failed DELETE.
    assert '200' not in responses


def _delete_client(monkeypatch) -> TestClient:
    """The real route and FastAPI serialization; only storage side effects are stubbed."""
    for name in (
        'delete_owner_prompt_embedding_cache',
        'delete_conversation_screen_frames',
        'delete_conversation_and_frame_evidence',
        'delete_privacy_conversation_audio',
        'delete_vector',
        'delete_transcript_chunk_vectors',
        'delete_action_item_vectors_batch',
        'record_product_event',
        'MemoryService',
    ):
        monkeypatch.setattr(conversations, name, MagicMock())
    monkeypatch.setattr(conversations.conversation_tombstones, 'is_deleted', lambda *args, **kwargs: False)
    monkeypatch.setattr(conversations.conversation_tombstones, 'record_deletion', MagicMock())
    monkeypatch.setattr(conversations, 'destructive_operation_gate', lambda *args, **kwargs: nullcontext())
    monkeypatch.setattr(conversations, '_legal_hold_defers_delete', lambda uid: False)
    monkeypatch.setattr(conversations.conversations_db, 'delete_pipeline_ledger_row', MagicMock())
    monkeypatch.setattr(conversations.conversations_db, 'get_conversation', lambda *args: {})
    monkeypatch.setattr(conversations.conversations_db, 'get_conversation_raw_snapshot', lambda *args, **kwargs: {})
    monkeypatch.setattr(conversations, 'retraction_can_be_skipped', lambda *args, **kwargs: True)
    monkeypatch.setattr(conversations.action_items_db, 'get_action_items_by_conversation', lambda *args, **kwargs: [])
    monkeypatch.setattr(conversations.action_items_db, 'get_action_items', lambda *a, **k: [])
    monkeypatch.setattr(conversations.action_items_db, 'delete_action_items_for_conversation', MagicMock())
    monkeypatch.setattr(conversations.wider_delete, 'adds', lambda *args: False)
    app = FastAPI()
    register_account_gate_handlers(app)
    app.include_router(conversations.router)
    app.dependency_overrides[conversations.auth.get_current_user_uid] = lambda: 'uid-delete-contract'
    return TestClient(app)


@pytest.mark.parametrize('cascade', ['false', 'true'])
def test_conversation_delete_answers_204_with_an_empty_body_over_http(monkeypatch, cascade):
    # The released mobile client reads anything but exactly 204 as a failed delete
    # and lets the conversation reappear on the next refresh.
    with _delete_client(monkeypatch) as client:
        response = client.delete(f'/v1/conversations/conversation-1?cascade={cascade}')

    assert response.status_code == 204
    assert response.content == b''
    assert response.headers['X-Omi-Delete-Outcome'] == 'tombstoned'


def test_conversation_delete_erases_oversized_source_and_retry_is_already_deleted(monkeypatch):
    uid, cid = 'uid-delete-contract', 'conversation-1'
    source = ('users', uid, 'conversations', cid)
    tombstone = ('users', uid, 'deleted_conversations', cid)
    store = StrictFirestore({source: {'id': cid}})
    update = StrictFirestoreTransaction.update
    rejected_writes = []

    def reject_source_update(transaction, ref, fields):
        if ref.path == source:
            rejected_writes.append(fields)
            raise InvalidArgument(
                'Document cannot be written because its size (1,048,611 bytes) exceeds the maximum allowed size'
                ' of 1,048,576 bytes.'
            )
        update(transaction, ref, fields)

    def retract_then_delete(owner, conversation_id):
        speaker_auto_enroll.retract_conversation(owner, conversation_id, firestore_client=store)
        store.rows.pop(source)

    monkeypatch.setattr(StrictFirestoreTransaction, 'update', reject_source_update)
    monkeypatch.setattr(speaker_auto_enroll, 'external_write_fence', lambda *a, **kw: nullcontext())
    monkeypatch.setattr(speaker_auto_enroll, 'bump_conversation_epoch', lambda *a, **kw: nullcontext())
    with _delete_client(monkeypatch) as client:
        monkeypatch.setattr(conversations.conversation_tombstones, 'is_deleted', lambda *args: tombstone in store.rows)
        conversations.conversation_tombstones.record_deletion.side_effect = (
            lambda *args, **kwargs: store.rows.setdefault(tombstone, {'id': cid})
        )
        monkeypatch.setattr(
            conversations.conversations_db, 'get_conversation_raw_snapshot', lambda *a, **kw: store.rows.get(source)
        )
        conversations.delete_conversation_and_frame_evidence.side_effect = retract_then_delete
        response = client.delete(f'/v1/conversations/{cid}')
        retry = client.delete(f'/v1/conversations/{cid}')

    assert response.status_code == 204
    assert response.headers['X-Omi-Delete-Outcome'] == 'tombstoned'
    assert retry.status_code == 204
    assert retry.headers['X-Omi-Delete-Outcome'] == 'already_deleted'
    assert rejected_writes == [{'deleted': True, speaker_auto_enroll.OWNER_INDEX: []}]
    assert source not in store.rows and tombstone in store.rows
    conversations.delete_conversation_and_frame_evidence.assert_called_once_with(uid, cid)


def test_cascade_keeps_tasks_on_vector_failure_and_retries_before_deleting_rows(monkeypatch):
    with _delete_client(monkeypatch) as client:
        monkeypatch.setattr(
            conversations.action_items_db, 'get_action_items_by_conversation', lambda *a: [{'id': 'a'}, {'id': 'b'}]
        )
        conversations.delete_action_item_vectors_batch.side_effect = [TimeoutError(), None]
        url = '/v1/conversations/conversation-1?cascade=true'
        assert client.delete(url).status_code == 503
        conversations.delete_action_item_vectors_batch.assert_called_once_with('uid-delete-contract', ['a', 'b'])
        conversations.action_items_db.delete_action_items_for_conversation.assert_not_called()
        conversations.delete_conversation_and_frame_evidence.assert_not_called()
        assert client.delete(url).status_code == 204
        conversations.action_items_db.delete_action_items_for_conversation.assert_called_once()


@pytest.mark.parametrize('failure', ['delete_vector', 'delete_transcript_chunk_vectors'])
def test_search_cleanup_failure_leaves_parent_for_retry(monkeypatch, failure):
    with _delete_client(monkeypatch) as client:
        getattr(conversations, failure).side_effect = TimeoutError()
        with pytest.raises(TimeoutError):
            client.delete('/v1/conversations/conversation-1?cascade=true')
        conversations.conversation_tombstones.record_deletion.assert_called_once()
        conversations.delete_conversation_and_frame_evidence.assert_not_called()


def test_busy_delete_leaves_no_tombstone_or_cleanup_and_remains_retryable(monkeypatch):
    with _delete_client(monkeypatch) as client:
        monkeypatch.setattr(conversations, 'retraction_can_be_skipped', lambda *args, **kwargs: False)

        @contextmanager
        def busy(*args, **kwargs):
            raise DestructiveOperationInProgress('synthetic busy account')
            yield

        monkeypatch.setattr(conversations, 'destructive_operation_gate', busy)
        response = client.delete('/v1/conversations/conversation-1?cascade=true')

    assert response.status_code == 409
    assert response.json() == {'detail': 'account_gate_busy'}
    assert response.headers['Retry-After'] == '2'
    conversations.conversation_tombstones.record_deletion.assert_not_called()
    conversations.delete_owner_prompt_embedding_cache.assert_not_called()
    conversations.delete_conversation_and_frame_evidence.assert_not_called()


def test_cascade_gate_precedes_intent_and_covers_retraction_and_cleanup(monkeypatch):
    events = []
    with _delete_client(monkeypatch) as client:

        def retraction_required(*args, **kwargs):
            assert events == ['gate', 'intent']
            assert kwargs['cascade_sources'] == {'conversation-1', 'joined'}
            return False

        monkeypatch.setattr(conversations, 'retraction_can_be_skipped', retraction_required)

        @contextmanager
        def gate(*args, **kwargs):
            events.append('gate')
            yield 'synthetic-token'
            events.append('release')

        monkeypatch.setattr(conversations, 'destructive_operation_gate', gate)

        def record(*args, **kwargs):
            events.append('intent')
            return frozenset({'conversation-1', 'joined'})

        conversations.conversation_tombstones.record_deletion.side_effect = record
        conversations.MemoryService.return_value.retract_conversation_memories.side_effect = (
            lambda *args, cascade_sources: events.append(
                'retract' if cascade_sources == {'conversation-1', 'joined'} else 'merge'
            )
        )
        conversations.delete_conversation_and_frame_evidence.side_effect = lambda *args: events.append('delete')
        response = client.delete('/v1/conversations/conversation-1?cascade=true')

    assert response.status_code == 204
    assert events == ['gate', 'intent', 'retract', 'delete', 'release']


class _GateDocs:
    """Minimal Firestore for the real account gate and external write fence."""

    def __init__(self):
        self.docs = {}

    def document(self, path):
        docs = self.docs
        return MagicMock(
            path=path,
            get=lambda transaction=None: MagicMock(exists=path in docs, to_dict=lambda: dict(docs.get(path) or {})),
        )

    def transaction(self):
        docs = self.docs
        return MagicMock(set=lambda ref, payload, merge=False: docs.__setitem__(ref.path, dict(payload)))


def test_cascade_delete_nested_fenced_writes_do_not_hit_their_own_gate(monkeypatch):
    """Prod regression: every cascade delete 409'd on its own explicit_memory_deletion gate.

    The real gate is acquired; nested cleanup then performs the same fenced writes
    production does (transactional speaker retraction inside conversation deletion,
    non-transactional Pinecone transcript-chunk delete).
    """
    from database import legal_holds

    gate_docs = _GateDocs()
    monkeypatch.setattr(
        legal_holds,
        '_acquire_destructive_operation_transaction',
        legal_holds._acquire_destructive_operation_transaction.to_wrap,
    )
    monkeypatch.setattr(
        legal_holds,
        '_finish_destructive_operation_transaction',
        legal_holds._finish_destructive_operation_transaction.to_wrap,
    )
    with _delete_client(monkeypatch) as client:
        monkeypatch.setattr(conversations, 'destructive_operation_gate', legal_holds.destructive_operation_gate)
        monkeypatch.setattr(conversations, 'db_client_module', MagicMock(db=gate_docs))

        def speaker_retraction_then_delete(uid, conversation_id):
            with legal_holds.external_write_fence(uid, firestore_client=gate_docs, transaction=gate_docs.transaction()):
                pass

        def transcript_chunk_delete(uid, conversation_id, *, raise_on_failure):
            assert raise_on_failure
            with legal_holds.external_write_fence(uid, firestore_client=gate_docs):
                pass

        conversations.delete_conversation_and_frame_evidence.side_effect = speaker_retraction_then_delete
        conversations.delete_transcript_chunk_vectors.side_effect = transcript_chunk_delete
        response = client.delete('/v1/conversations/conversation-1?cascade=true')

    assert response.status_code == 204
    gate = gate_docs.docs['legal_hold_deletion_gates/uid-delete-contract']
    assert gate['state'] == 'completed'
    conversations.delete_transcript_chunk_vectors.assert_called_once()


@pytest.mark.parametrize('cascade', ['false', 'true'])
@pytest.mark.parametrize('failure', ['purge', 'inventory'])
def test_lake_failure_answers_retryable_503_with_intent_and_documents_intact(monkeypatch, cascade, failure):
    from services import conversation_frame_evidence
    from utils.other import object_lake, lake_wipe

    monkeypatch.setattr(lake_wipe, '_fence_conversation_uploads', lambda *args: None)
    with _delete_client(monkeypatch) as client:
        monkeypatch.setenv('BUCKET_OBJECT_LAKE', 'synthetic-lake')
        monkeypatch.setattr(
            conversation_frame_evidence.conversations_db, 'get_conversation_raw_snapshot', lambda *args, **kwargs: {}
        )
        deleted = MagicMock()
        monkeypatch.setattr(
            conversations,
            'delete_conversation_and_frame_evidence',
            lambda uid, cid: conversation_frame_evidence.delete_conversation_and_frame_evidence(
                uid, cid, delete_conversation=deleted
            ),
        )
        monkeypatch.setattr(
            conversation_frame_evidence.conversations_db,
            'get_conversation_photos',
            lambda *args, include_pixels=True: [],
        )
        monkeypatch.setattr(
            conversation_frame_evidence.frame_requests_db,
            'list_all_frame_request_storage_ids',
            lambda *args, **kwargs: [],
        )
        monkeypatch.setattr(
            conversation_frame_evidence.frame_requests_db, 'persist_conversation_frame_deletion_outbox', MagicMock()
        )
        monkeypatch.setattr(
            object_lake, 'delete_space_entity', MagicMock(side_effect=object_lake.LakeFetchError('lake down'))
        )
        if failure == 'inventory':
            monkeypatch.delenv('BUCKET_CANONICAL_AUDIO', raising=False)
            monkeypatch.setattr(
                conversation_frame_evidence.conversations_db,
                'get_conversation_raw_snapshot',
                MagicMock(side_effect=[{}, RuntimeError('synthetic Firestore read failure')]),
            )
        response = client.delete(f'/v1/conversations/conversation-1?cascade={cascade}')
    assert response.status_code == 503
    assert response.json()['detail'] == 'Conversation storage deletion is busy, please retry'
    conversations.conversation_tombstones.record_deletion.assert_called_once_with(
        'uid-delete-contract',
        'conversation-1',
        expected_exists=True,
        seen_open=False,
        condition=None,
        voice_samples_too=False,
        owes=DeleteScope.EVERYTHING if cascade == 'true' else DeleteScope.CONVERSATION,
    )
    deleted.assert_not_called()


def test_cascade_retry_preserves_canonical_audio_donors_after_partial_lake_purge(monkeypatch):
    from utils.other import object_lake

    with _delete_client(monkeypatch) as client:
        monkeypatch.setenv('BUCKET_CANONICAL_AUDIO', 'synthetic-canonical')
        # A partial lake purge makes the decoded read return no conversation,
        # while the raw parent still owns its retained donor inventory.
        decoded = MagicMock(return_value=None)
        monkeypatch.setattr(conversations.conversations_db, 'get_conversation', decoded)
        monkeypatch.setattr(
            conversations.conversations_db,
            'get_conversation_raw_snapshot',
            lambda *args, **kwargs: {'sync_merged_from': ['donor-a', 'donor-b']},
        )
        conversations.delete_conversation_and_frame_evidence.side_effect = [
            object_lake.LakeFetchError('lake down'),
            None,
        ]
        assert client.delete('/v1/conversations/conversation-1?cascade=true').status_code == 503
        conversations.delete_privacy_conversation_audio.assert_not_called()
        assert client.delete('/v1/conversations/conversation-1?cascade=true').status_code == 204

    decoded.assert_not_called()
    conversations.delete_privacy_conversation_audio.assert_called_once_with(
        'uid-delete-contract',
        'conversation-1',
        source_ids=['donor-a', 'donor-b'],
        owner_delete=True,
        keep_shared_originals=True,
    )


def test_cascade_donor_inventory_read_failure_is_retryable_503(monkeypatch):
    with _delete_client(monkeypatch) as client:
        monkeypatch.setenv('BUCKET_CANONICAL_AUDIO', 'synthetic-canonical')
        read = MagicMock(side_effect=[{}, RuntimeError('synthetic Firestore read failure')])
        monkeypatch.setattr(conversations.conversations_db, 'get_conversation_raw_snapshot', read)
        response = client.delete('/v1/conversations/conversation-1?cascade=true')
    assert response.status_code == 503
    assert response.json()['detail'] == 'Conversation storage deletion is busy, please retry'
    assert read.call_count == 2
    assert read.call_args.kwargs == {'field_paths': ['sync_merged_from', 'unresolved_source_ids']}
    conversations.delete_privacy_conversation_audio.assert_not_called()
    conversations.delete_conversation_and_frame_evidence.assert_not_called()


def test_non_cascade_purges_primary_audio_with_canonical_donors_and_retries_read_failure(monkeypatch):
    with _delete_client(monkeypatch) as client:
        monkeypatch.setenv('BUCKET_CANONICAL_AUDIO', 'synthetic-canonical')
        read = MagicMock(side_effect=[{}, RuntimeError('synthetic Firestore read failure')])
        monkeypatch.setattr(conversations.conversations_db, 'get_conversation_raw_snapshot', read)
        failed = client.delete('/v1/conversations/conversation-1?cascade=false')
        assert failed.status_code == 503
        conversations.delete_privacy_conversation_audio.assert_not_called()
        conversations.delete_conversation_and_frame_evidence.assert_not_called()

        monkeypatch.setattr(
            conversations.conversations_db,
            'get_conversation_raw_snapshot',
            lambda *args, **kwargs: {'sync_merged_from': ['donor-a', 'donor-b']},
        )
        ok = client.delete('/v1/conversations/conversation-1?cascade=false')
    assert ok.status_code == 204 and ok.content == b''
    conversations.delete_privacy_conversation_audio.assert_called_once_with(
        'uid-delete-contract',
        'conversation-1',
        source_ids=['donor-a', 'donor-b'],
        owner_delete=True,
        keep_shared_originals=True,
    )
    conversations.delete_conversation_and_frame_evidence.assert_called_once_with(
        'uid-delete-contract', 'conversation-1'
    )


def _real_lake_delete(monkeypatch, tmp_path):
    from services import conversation_frame_evidence
    from tests.unit.fixtures.lake_firestore import LakeFirestore as StrictFirestore
    from utils.other import object_lake, space_keys, lake_wipe
    from utils.other.local_storage import LocalStorageClient

    store = StrictFirestore()
    bucket = LocalStorageClient(tmp_path).bucket('synthetic-lake')
    for key, value in {
        'BUCKET_OBJECT_LAKE': bucket.name,
        'OBJECT_LAKE_WRITE_ENABLED': 'true',
        'OBJECT_LAKE_WRITE_PERCENT': '100',
        'OBJECT_LAKE_RELEASE': 'v1',
        'OMI_ENV_STAGE': 'offline',
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv('OBJECT_LAKE_KMS_KEY', raising=False)
    monkeypatch.setattr(
        space_keys, 'space_key_firestore_client', lambda supplied=None: store if supplied is None else supplied
    )
    monkeypatch.setattr(space_keys, '_cache', None)
    monkeypatch.setattr(object_lake, '_lake_bucket', lambda: bucket)
    monkeypatch.setattr(object_lake, 'create_storage_client', lambda: bucket.client)
    monkeypatch.setattr(
        conversation_frame_evidence.conversations_db, 'get_conversation_photos', lambda *args, include_pixels=True: []
    )
    monkeypatch.setattr(
        conversation_frame_evidence.frame_requests_db, 'list_all_frame_request_storage_ids', lambda *args, **kw: []
    )
    for name in ('persist_conversation_frame_deletion_outbox', 'delete_frame_requests_for_conversation'):
        monkeypatch.setattr(conversation_frame_evidence.frame_requests_db, name, MagicMock())
    doc = (
        store.collection('users').document('uid-delete-contract').collection('conversations').document('conversation-1')
    )
    doc.create({'id': 'conversation-1'})
    monkeypatch.setattr(
        conversation_frame_evidence.conversations_db,
        'get_conversation_raw_snapshot',
        lambda *args, **kwargs: doc.get().to_dict(),
    )
    deleted = MagicMock(side_effect=lambda *args: store.rows.pop(doc.path, None))
    monkeypatch.setattr(
        conversations,
        'delete_conversation_and_frame_evidence',
        lambda uid, cid: conversation_frame_evidence.delete_conversation_and_frame_evidence(
            uid, cid, delete_conversation=deleted
        ),
    )
    return bucket, doc, deleted


def test_verified_absence_failure_is_http_503_and_retains_documents(monkeypatch, tmp_path):
    from utils.other import object_lake
    from utils.other.local_storage import LocalBlob

    with _delete_client(monkeypatch) as client:
        bucket, doc, deleted = _real_lake_delete(monkeypatch, tmp_path)
        object_lake.put_space_object('uid-delete-contract', 'transcript', 'conversation-1', b'private')
        original_delete = LocalBlob.delete
        monkeypatch.setattr(LocalBlob, 'delete', lambda *args, **kwargs: None)
        response = client.delete('/v1/conversations/conversation-1')
        assert response.status_code == 503
        assert response.json()['detail'] == 'Conversation storage deletion is busy, please retry'
        assert doc.get().exists and list(bucket.list_blobs())
        deleted.assert_not_called()
        conversations.conversation_tombstones.record_deletion.assert_called_once()
        monkeypatch.setattr(LocalBlob, 'delete', original_delete)
        response = client.delete('/v1/conversations/conversation-1')
        assert response.status_code == 204 and response.content == b''
        assert not doc.get().exists and not list(bucket.list_blobs())
        deleted.assert_called_once()


def test_upload_finishing_after_http_delete_final_listing_leaves_no_object(monkeypatch, tmp_path):
    from utils.other import object_lake

    with _delete_client(monkeypatch) as client:
        bucket, doc, deleted = _real_lake_delete(monkeypatch, tmp_path)
        statuses = []

        def finish_after_delete(method, uri, data, headers):
            if method != 'PUT' or str(headers.get('Content-Range', '')).startswith('bytes */'):
                return
            bucket.client._http.before_request = None
            response = client.delete('/v1/conversations/conversation-1')
            statuses.append(response.status_code)
            assert response.status_code == 204 and response.content == b''
            assert not list(bucket.list_blobs())

        bucket.client._http.before_request = finish_after_delete
        with pytest.raises(object_lake.LakeFetchError):
            object_lake.put_space_object('uid-delete-contract', 'transcript', 'conversation-1', b'late candidate')
        assert statuses == [204]
        assert not doc.get().exists and not list(bucket.list_blobs())
        deleted.assert_called_once()


@pytest.mark.parametrize('cascade', ['false', 'true'])
def test_already_deleted_skips_gate_and_obligation_rearm(monkeypatch, cascade):
    with _delete_client(monkeypatch) as client:
        monkeypatch.setattr(conversations.conversation_tombstones, 'is_deleted', lambda *args: True)
        monkeypatch.setattr(conversations.conversations_db, 'get_conversation_raw_snapshot', lambda *a, **k: None)
        gate = MagicMock(side_effect=AssertionError('must not acquire gate'))
        deferred = MagicMock(side_effect=AssertionError('must not arm deferred purge'))
        accept = MagicMock(side_effect=AssertionError('must not accept again'))
        monkeypatch.setattr(conversations, 'destructive_operation_gate', gate)
        monkeypatch.setattr(conversations, 'deferred_batch_purges', deferred)
        monkeypatch.setattr(conversations.conversation_tombstones, 'accept_deletion', accept)
        response = client.delete(f'/v1/conversations/gone?cascade={cascade}')

    assert response.status_code == 204
    assert response.content == b''
    assert response.headers['X-Omi-Delete-Outcome'] == 'already_deleted'
    gate.assert_not_called()
    deferred.assert_not_called()
    accept.assert_not_called()
    conversations.conversation_tombstones.record_deletion.assert_not_called()
    conversations.delete_conversation_and_frame_evidence.assert_not_called()


def test_tombstone_with_remaining_live_row_still_runs_cleanup(monkeypatch):
    with _delete_client(monkeypatch) as client:
        monkeypatch.setattr(conversations.conversation_tombstones, 'is_deleted', lambda *args: True)
        monkeypatch.setattr(conversations.conversations_db, 'get_conversation_raw_snapshot', lambda *a, **k: {})
        response = client.delete('/v1/conversations/remaining?cascade=false')
    assert response.status_code == 204
    assert response.headers['X-Omi-Delete-Outcome'] == 'tombstoned'
    conversations.conversation_tombstones.record_deletion.assert_called_once()


def _assert_no_delete():
    conversations.conversation_tombstones.record_deletion.assert_not_called()
    conversations.delete_owner_prompt_embedding_cache.assert_not_called()
    conversations.delete_privacy_conversation_audio.assert_not_called()
    conversations.delete_conversation_and_frame_evidence.assert_not_called()
    conversations.record_product_event.assert_not_called()


@pytest.mark.parametrize('headers', CONDITIONAL_HEADERS)
@pytest.mark.parametrize('status', [401, 403])
def test_access_denial_precedes_revision_parsing_and_comparison(monkeypatch, headers, status):
    def denied():
        raise HTTPException(status, 'access denied')

    with _delete_client(monkeypatch) as client:
        client.app.dependency_overrides[conversations.auth.get_current_user_uid] = denied
        parse, compare, marker, row = (MagicMock() for _ in range(4))
        monkeypatch.setattr(conversations, '_parse_delete_revision', parse)
        monkeypatch.setattr(conversations.conversation_tombstones, '_check_delete_condition', compare)
        monkeypatch.setattr(conversations.conversation_tombstones, 'is_deleted', marker)
        monkeypatch.setattr(conversations.conversations_db, 'get_conversation_raw_snapshot', row)
        answer = client.delete('/v1/conversations/a', headers=headers)
        assert (answer.status_code, answer.json()) == (status, {'detail': 'access denied'})
        for call in (parse, compare, marker, row):
            call.assert_not_called()
        _assert_no_delete()


@pytest.mark.parametrize('headers', CONDITIONAL_HEADERS)
def test_public_conversation_owned_by_someone_else_is_indistinguishable_from_missing(monkeypatch, headers):
    rows = {('other', 'shared'): {'visibility': 'public'}}
    markers = {('other', 'shared'): {'conversation_id': 'shared'}}
    row = MagicMock(side_effect=lambda uid, cid, **kw: rows.get((uid, cid)))
    marker = MagicMock(side_effect=lambda uid, cid, **kw: (uid, cid) in markers)
    with _delete_client(monkeypatch) as client:
        parse, compare, accept, gate = (MagicMock() for _ in range(4))
        monkeypatch.setattr(conversations, '_parse_delete_revision', parse)
        monkeypatch.setattr(conversations.conversation_tombstones, '_check_delete_condition', compare)
        monkeypatch.setattr(conversations.conversation_tombstones, 'accept_deletion', accept)
        monkeypatch.setattr(conversations, 'destructive_operation_gate', gate)
        monkeypatch.setattr(conversations.conversation_tombstones, 'is_deleted', marker)
        monkeypatch.setattr(conversations.conversations_db, 'get_conversation_raw_snapshot', row)
        answers = [
            client.delete(f'/v1/conversations/{cid}?cascade=true', headers=headers) for cid in ('shared', 'missing')
        ]
        assert [(r.status_code, r.json(), dict(r.headers)) for r in answers] == [
            (412, {'detail': 'conversation_revision_changed'}, dict(answers[0].headers))
        ] * 2
        assert 'X-Omi-Delete-Outcome' not in answers[0].headers
        assert [call.kwargs for call in marker.call_args_list] == [{'live_only': True}] * 2
        for read in (row, marker):
            assert [call.args for call in read.call_args_list] == [
                ('uid-delete-contract', 'shared'),
                ('uid-delete-contract', 'missing'),
            ]
        for call in (parse, compare, accept, gate):
            call.assert_not_called()
        _assert_no_delete()


@pytest.mark.parametrize(
    'headers',
    [
        [(EXPECTED, STAMP), (EXPECTED, STAMP)],
        [(EXPECTED, STAMP), (EXPECTED, '2000-01-01T00:00:00Z')],
        [(EXPECTED.upper(), STAMP), (EXPECTED.lower(), STAMP)],
        *[
            [(EXPECTED, value)]
            for value in (
                '',
                ' ',
                STAMP + ', ' + STAMP,
                STAMP[:-1],
                STAMP[:-1] + '0Z',
                STAMP[:-1] + '7Z',
                '2026-12-26T22:45:54.Z',
                '2026-12-26T22:45:54+00:60',
                '2026-12-26T22:45:54+24:00',
                '2026-02-30T22:45:54Z',
                '2026-12-26 22:45:54Z',
                '0001-01-01T00:00:00+01:00',
            )
        ],
    ],
)
def test_invalid_delete_revision_never_reaches_a_gate_or_a_write(monkeypatch, headers):
    with _delete_client(monkeypatch) as client:
        hold = MagicMock()
        monkeypatch.setattr(conversations, '_legal_hold_defers_delete', hold)
        answer = client.delete('/v1/conversations/a?cascade=true', headers=headers)
        assert (answer.status_code, answer.json()) == (400, {'detail': 'invalid_conversation_revision'})
        assert 'X-Omi-Delete-Outcome' not in answer.headers
        hold.assert_not_called()
        _assert_no_delete()


@pytest.mark.parametrize(
    'value, micros',
    [
        ('2026-12-26T22:45:54Z', 0),
        ('2026-12-26T22:45:54.1Z', 100000),
        (STAMP, 123456),
        ('2026-12-27T04:15:54.123456+05:30', 123456),
    ],
)
def test_delete_passes_one_exact_utc_instant_and_person_scope(monkeypatch, value, micros):
    with _delete_client(monkeypatch) as client:
        answer = client.delete(
            '/v1/conversations/a?cascade=true', headers={EXPECTED.swapcase(): value, 'X-Delete-Intent': 'person'}
        )
        assert answer.status_code == 204
        condition = conversations.conversation_tombstones.record_deletion.call_args.kwargs['condition']
        assert condition.revision == datetime(2026, 12, 26, 22, 45, 54, micros, tzinfo=timezone.utc)
        assert condition.revision.tzinfo is timezone.utc
        assert condition.cascade and condition.voice_samples


@pytest.mark.parametrize('failure', ['marker', 'row', 'transaction', 'gate'])
def test_conditional_read_failures_and_contention_remain_retryable(monkeypatch, failure):
    with _delete_client(monkeypatch) as client:
        failing = MagicMock(side_effect=ServiceUnavailable('synthetic'))
        if failure == 'marker':
            monkeypatch.setattr(conversations.conversation_tombstones, 'is_deleted', failing)
        elif failure == 'row':
            monkeypatch.setattr(conversations.conversations_db, 'get_conversation_raw_snapshot', failing)
        elif failure == 'transaction':
            conversations.conversation_tombstones.record_deletion.side_effect = failing
        else:
            monkeypatch.setattr(
                conversations, 'destructive_operation_gate', MagicMock(side_effect=DestructiveOperationInProgress())
            )
        answer = client.delete('/v1/conversations/a?cascade=true', headers={EXPECTED: STAMP})
        if failure == 'gate':
            assert (answer.status_code, answer.json(), answer.headers['Retry-After']) == (
                409,
                {'detail': 'account_gate_busy'},
                '2',
            )
        else:
            assert answer.status_code == 503
        conversations.delete_conversation_and_frame_evidence.assert_not_called()
        conversations.record_product_event.assert_not_called()


def test_committed_delete_retries_sibling_failure_without_bypassing_account_hold(monkeypatch):
    from database import legal_holds

    uid, cid = 'uid-delete-contract', 'gone'
    ledger = ('users', uid, 'pipeline_ledger', cid)
    fact = ('users', uid, 'recording_facts', 'fact')
    hold = ('legal_holds', uid)
    store = StrictFirestore({ledger: {}, fact: {'conversation_id': cid}})
    cleanup = conversations.conversations_db.delete_pipeline_ledger_row
    with _delete_client(monkeypatch) as client:
        monkeypatch.setattr(conversations.conversation_tombstones, 'is_deleted', lambda *args: True)
        monkeypatch.setattr(conversations.conversations_db, 'get_conversation_raw_snapshot', lambda *a, **k: None)
        monkeypatch.setattr(conversations.conversations_db, 'db', store)
        monkeypatch.setattr(conversations.conversations_db, 'delete_pipeline_ledger_row', cleanup)
        url = f'/v1/conversations/{cid}'
        # A hold arriving after the request's first check is still read in the erase transaction.
        store.rows[hold] = {
            'schema_version': legal_holds.LEGAL_HOLD_SCHEMA_VERSION,
            'issuer': 'legal_hold_service',
            'active': True,
        }
        assert client.delete(url).status_code == 503
        assert ledger in store.rows and fact in store.rows
        store.rows.pop(hold)
        retry = client.delete(url)
        assert retry.status_code == 204 and not retry.content
        assert retry.headers['X-Omi-Delete-Outcome'] == 'already_deleted'
        assert not store.rows
        conversations.delete_conversation_and_frame_evidence.assert_not_called()
