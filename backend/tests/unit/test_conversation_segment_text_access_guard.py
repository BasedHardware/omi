"""Access validation and account-gate handling for user transcript edits."""

from __future__ import annotations

import os
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

from database import (
    account_deletion_marker,
    conversation_tombstones,
    conversations as conversations_db,
    legal_holds,
    review_store,
    review_transcript_changes,
    users as users_db,
    vector_db,
)
from database.account_deletion_marker import get_user_deletion_wipe_status
from models.users import PlanType, Subscription
from routers import conversations as routes
from tests.support.transcript_correction_store import install_store, read
from utils import review_projection

UID = "test-user-segment-text-guard"
CONV_LOCKED = "conv-locked-123"
CONV_DELETED = "conv-deleted-456"
CONV_VALID = "conv-valid-789"


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.auth.get_current_user_uid] = lambda: UID
    with TestClient(app) as test_client:
        yield test_client


def _setup_mock_db(monkeypatch):
    # The locked-access cases represent an actual Free owner. An unresolved
    # subscription is now a retryable 503 rather than a purchase denial.
    monkeypatch.setattr(users_db, 'get_user_valid_subscription', lambda *a, **k: Subscription(plan=PlanType.basic))
    mock_conversations = {
        CONV_LOCKED: {
            "id": CONV_LOCKED,
            "is_locked": True,
            "deleted": False,
            "transcript_segments": [{"id": "seg-1", "text": "Original locked segment"}],
        },
        CONV_DELETED: {
            "id": CONV_DELETED,
            "is_locked": False,
            "deleted": True,
            "transcript_segments": [{"id": "seg-2", "text": "Original deleted segment"}],
        },
        CONV_VALID: {
            "id": CONV_VALID,
            "is_locked": False,
            "deleted": False,
            "transcript_segments": [{"id": "seg-3", "text": "Original valid segment"}],
        },
    }

    def mock_get_conversation(uid, conversation_id, **kwargs):
        return mock_conversations.get(conversation_id)

    monkeypatch.setattr(routes, "deleted_ids", lambda uid, ids: set())
    updated_calls = []

    def mock_update_conversation_segment_text(uid, conversation_id, segment_id, text):
        if conversation_id not in mock_conversations:
            return "not_found"
        conv = mock_conversations[conversation_id]
        segments = conv.get("transcript_segments", [])
        if not any(s.get("id") == segment_id for s in segments):
            return "segment_not_found"
        updated_calls.append((conversation_id, segment_id, text))
        return "ok"

    monkeypatch.setattr(conversations_db, "get_conversation", mock_get_conversation)
    monkeypatch.setattr(conversations_db, "update_conversation_segment_text", mock_update_conversation_segment_text)
    return updated_calls


def test_patch_conversation_segment_text_rejects_soft_deleted_conversation_with_404(monkeypatch, client):
    updated_calls = _setup_mock_db(monkeypatch)

    response = client.patch(
        f"/v1/conversations/{CONV_DELETED}/segments/text",
        json={"segment_id": "seg-2", "text": "Attempted edit on deleted conversation"},
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Conversation not found"
    assert updated_calls == []


def test_patch_conversation_segment_text_rejects_locked_conversation_with_402(monkeypatch, client):
    updated_calls = _setup_mock_db(monkeypatch)

    response = client.patch(
        f"/v1/conversations/{CONV_LOCKED}/segments/text",
        json={"segment_id": "seg-1", "text": "Attempted edit on locked conversation"},
    )

    assert response.status_code == 402
    assert response.json()["detail"] == "A paid plan is required to access this conversation."
    assert updated_calls == []


def test_patch_conversation_segment_text_rejects_nonexistent_conversation_with_404(monkeypatch, client):
    updated_calls = _setup_mock_db(monkeypatch)

    response = client.patch(
        "/v1/conversations/nonexistent-id/segments/text",
        json={"segment_id": "seg-1", "text": "Attempted edit on nonexistent conversation"},
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Conversation not found"
    assert updated_calls == []


def test_patch_conversation_segment_text_allows_valid_conversation(monkeypatch, client):
    updated_calls = _setup_mock_db(monkeypatch)

    response = client.patch(
        f"/v1/conversations/{CONV_VALID}/segments/text",
        json={"segment_id": "seg-3", "text": "Updated text"},
    )

    assert response.status_code == 200
    assert response.json() == {"status": "Ok"}
    assert updated_calls == [(CONV_VALID, "seg-3", "Updated text")]


def test_patch_conversation_segment_text_rejects_nonexistent_segment_with_404(monkeypatch, client):
    updated_calls = _setup_mock_db(monkeypatch)

    response = client.patch(
        f"/v1/conversations/{CONV_VALID}/segments/text",
        json={"segment_id": "nonexistent-seg", "text": "Updated text"},
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Segment not found"
    assert updated_calls == []


@pytest.fixture
def edit_store(monkeypatch):
    database = install_store(
        monkeypatch,
        UID,
        CONV_VALID,
        {"transcript_segments": [{"id": "seg-3", "text": "Original text"}]},
    )

    def deleted_ids(uid, ids):
        return {cid for cid in ids if ("users", uid, "deleted_conversations", cid) in database.rows}

    monkeypatch.setattr(routes, "deleted_ids", deleted_ids)
    monkeypatch.setattr(conversations_db, "get_conversation", lambda uid, cid, **kwargs: read(database, uid, cid))
    return database


def _patch_text(client):
    return client.patch(
        f"/v1/conversations/{CONV_VALID}/segments/text",
        json={"segment_id": "seg-3", "text": "Updated text"},
    )


def _assert_one_edit(database):
    assert read(database, UID, CONV_VALID)["transcript_segments"][0]["text"] == "Updated text"
    for collection in ("review_changes", "memory_commits"):
        assert sum(path[:3] == ("users", UID, collection) for path in database.rows) == 1
    overlay = database.rows[("users", UID, "transcript_corrections", CONV_VALID)]
    corrections = review_store.require_doc(UID, overlay)["source"]
    assert len(corrections) == 1
    assert corrections[0]["after"] == "Updated text"


def _embedding_error():
    request = httpx.Request("POST", "https://gateway.test/v1/embeddings")
    return httpx.HTTPStatusError("Bad Gateway", request=request, response=httpx.Response(502, request=request))


@pytest.mark.parametrize("error", [_embedding_error(), RuntimeError("index unavailable")])
def test_search_failure_after_commit_returns_vectors_pending(monkeypatch, edit_store, caplog, error):
    monkeypatch.setattr(review_transcript_changes, "_sync_search", Mock(side_effect=error))

    result = review_transcript_changes.edit_user_segment(UID, CONV_VALID, "seg-3", "Updated text")

    assert result == "vectors_pending"
    _assert_one_edit(edit_store)
    assert type(error).__name__ in caplog.text
    assert str(error) not in caplog.text


def test_segment_edit_rejects_deletion_marker_before_row_catches_up(edit_store, client):
    edit_store.rows[("users", UID, "deleted_conversations", CONV_VALID)] = {"conversation_id": CONV_VALID}
    before = deepcopy(edit_store.rows)

    response = _patch_text(client)

    assert response.status_code == 404
    assert response.json() == {"detail": "Conversation not found"}
    assert edit_store.rows == before


def test_commit_failure_propagates_without_repair(monkeypatch, edit_store, client):
    before = deepcopy(edit_store.rows)
    monkeypatch.setattr(review_transcript_changes, "record_change", Mock(side_effect=RuntimeError("commit failed")))
    retry = AsyncMock()
    monkeypatch.setattr(routes, "retry_user_segment_vectors", retry)

    with pytest.raises(RuntimeError, match="commit failed"):
        _patch_text(client)

    assert edit_store.rows == before
    retry.assert_not_called()


def test_segment_edit_during_destructive_operation_is_retryable_without_duplicate_writes(edit_store, client):
    database = edit_store

    with legal_holds.destructive_operation_gate(UID, firestore_client=database):
        before = deepcopy(database.rows)
        response = _patch_text(client)

        assert response.status_code == 409
        assert response.json() == {"detail": "account_gate_busy"}
        assert response.headers["Retry-After"] == "2"
        assert database.rows == before

    for _ in range(2):
        response = _patch_text(client)
        assert response.status_code == 200
        assert response.json() == {"status": "Ok"}
    _assert_one_edit(database)


@pytest.fixture
def vectors(monkeypatch, edit_store):
    provider = Mock()
    provider.list.return_value = [["old-chunk"]]
    embed = Mock(return_value=[[0.1]])
    monkeypatch.setattr(vector_db, "index", provider)
    monkeypatch.setattr(vector_db, "default_db_client", edit_store)
    monkeypatch.setattr(conversation_tombstones, "db", edit_store)
    monkeypatch.setattr(vector_db, "owner_index", lambda raw, uid, **kwargs: raw)
    monkeypatch.setattr(vector_db, "embeddings", SimpleNamespace(embed_documents=embed))
    return provider, embed


def test_embedding_502_after_commit_schedules_vector_repair(monkeypatch, edit_store, vectors, client, caplog):
    provider, embed = vectors
    embed.side_effect = [_embedding_error(), [[0.1]]]
    retry = AsyncMock(wraps=review_projection.retry_user_segment_vectors)
    monkeypatch.setattr(routes, "retry_user_segment_vectors", retry)
    monkeypatch.setattr(review_projection, "sleep", AsyncMock())

    response = _patch_text(client)

    assert response.status_code == 200
    assert response.json() == {"status": "Ok"}
    retry.assert_awaited_once_with(UID, CONV_VALID)
    assert "from=transcript_vectors to=deferred reason=unavailable" in caplog.text
    assert "reason=gate_unavailable" not in caplog.text
    _assert_one_edit(edit_store)
    assert embed.call_count == 2
    assert "Updated text" in embed.call_args.args[0][0]
    provider.upsert.assert_called_once()


def test_gate_between_vector_delete_and_upsert_repairs_current_projection(
    monkeypatch, edit_store, vectors, client, caplog
):
    provider, embed = vectors
    gate = dict(kind="explicit_memory_deletion", token="peer", firestore_client=edit_store)
    provider.delete.side_effect = lambda **kwargs: legal_holds.acquire_destructive_operation(UID, **gate)

    async def release_gate(delay):
        _assert_one_edit(edit_store)
        provider.delete.side_effect = None
        legal_holds.finish_destructive_operation(UID, outcome="completed", **gate)
        # A second segment arrived while the provider was blocked.
        row = edit_store.rows[("users", UID, "conversations", CONV_VALID)]
        segments = conversations_db.decode_transcript_segments_verified(UID, row["transcript_segments"], True)
        segments.append({"id": "seg-4", "text": "Later text"})
        row.update(conversations_db.encode_conversation_for_write(UID, {"transcript_segments": segments}))

    monkeypatch.setattr(review_projection, "sleep", release_gate)
    response = _patch_text(client)

    assert response.status_code == 200
    assert response.json() == {"status": "Ok"}
    assert "Retry-After" not in response.headers
    assert "from=transcript_vectors to=deferred reason=gate_unavailable" in caplog.text
    _assert_one_edit(edit_store)
    provider.upsert.assert_called_once()
    embed.assert_called_once()
    assert "Updated text" in embed.call_args.args[0][0]
    assert "Later text" in embed.call_args.args[0][0]


def test_identical_replay_recovers_after_gate_outlasts_retries(monkeypatch, edit_store, vectors, client):
    provider, embed = vectors
    gate = dict(kind="explicit_memory_deletion", token="peer", firestore_client=edit_store)
    monkeypatch.setattr(
        review_transcript_changes,
        "sync_conversations",
        lambda *args, **kwargs: legal_holds.acquire_destructive_operation(UID, **gate),
    )
    pause = AsyncMock()
    monkeypatch.setattr(review_projection, "sleep", pause)

    assert _patch_text(client).status_code == 200
    assert pause.await_count > 0
    _assert_one_edit(edit_store)
    assert provider.mock_calls == []
    embed.assert_not_called()

    legal_holds.finish_destructive_operation(UID, outcome="completed", **gate)
    before = deepcopy(edit_store.rows)
    assert _patch_text(client).status_code == 200
    assert edit_store.rows == before
    provider.upsert.assert_called_once()
    assert "Updated text" in embed.call_args.args[0][0]


@pytest.mark.parametrize("revocation", ["deleted", "is_locked", "tombstone", "account_deletion"])
def test_vector_repair_skips_revoked_content(monkeypatch, edit_store, vectors, client, revocation):
    provider, embed = vectors
    gate = dict(kind="explicit_memory_deletion", token="peer", firestore_client=edit_store)
    provider.delete.side_effect = lambda **kwargs: legal_holds.acquire_destructive_operation(UID, **gate)

    async def revoke_access(delay):
        legal_holds.finish_destructive_operation(UID, outcome="completed", **gate)
        if revocation == "account_deletion":
            edit_store.rows[("account_deletions", UID)] = {"wipe_status": "pending_deletion"}
        elif revocation == "tombstone":
            edit_store.rows[("users", UID, "deleted_conversations", CONV_VALID)] = {"conversation_id": CONV_VALID}
        else:
            edit_store.rows[("users", UID, "conversations", CONV_VALID)][revocation] = True

    pause = AsyncMock(side_effect=revoke_access)
    monkeypatch.setattr(review_projection, "sleep", pause)
    # The unit harness normally stubs the account marker as absent. Read our strict store here.
    with monkeypatch.context() as patch:
        patch.setattr(account_deletion_marker, "get_user_deletion_wipe_status", get_user_deletion_wipe_status)
        assert _patch_text(client).status_code == 200
    pause.assert_awaited_once()
    provider.delete.assert_called_once()
    embed.assert_not_called()
    provider.upsert.assert_not_called()
