"""Unit tests for client device identity contract and registry."""

from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from models.memories import Evidence
from tests.support.direct_account_writes import direct_account_writes  # noqa: F401
from utils.client_device import (
    build_client_device_id,
    resolve_client_device,
    resolve_client_device_from_websocket_auth_message,
)


def test_build_client_device_id_matches_fcm_shape():
    assert build_client_device_id("ios", "abc12345") == "ios_abc12345"
    assert build_client_device_id("macos", "deadbeef") == "macos_deadbeef"


def test_build_client_device_id_null_when_missing():
    assert build_client_device_id(None, "abc") is None
    assert build_client_device_id("ios", None) is None
    assert build_client_device_id("ios", "default") is None
    assert build_client_device_id("ios", "nothex!!") is None
    assert build_client_device_id("unknown", "a1b2c3d4") is None


def test_resolve_client_device_from_headers():
    ctx = resolve_client_device(x_app_platform="macos", x_device_id_hash="a1b2c3d4", x_app_version="1.2.3")
    assert ctx.client_device_id == "macos_a1b2c3d4"
    assert ctx.platform == "macos"
    assert ctx.app_version == "1.2.3"


def test_resolve_client_device_from_websocket_auth_message_uses_web_platform():
    context = resolve_client_device_from_websocket_auth_message(
        {"text": '{"type":"auth","token":"firebase","device_id_hash":"a1b2c3d4"}'}
    )

    assert context.client_device_id == "web_a1b2c3d4"
    assert context.platform == "web"


@pytest.mark.usefixtures("direct_account_writes")
@patch("database.redis_db.try_acquire_client_device_write_lock", return_value=True)
def test_record_client_device_upserts_and_throttles(mock_lock):
    import importlib
    import os
    from pathlib import Path

    from tests.unit.memory_import_isolation import drop_stale_module

    backend_dir = Path(__file__).resolve().parents[2]
    users_file = os.path.join(backend_dir, "database", "users.py")
    drop_stale_module("database.users", users_file)
    import database.users as users_db

    importlib.reload(users_db)

    mock_doc = MagicMock()
    mock_doc.get.return_value.exists = False
    mock_collection = MagicMock()
    mock_collection.document.return_value = mock_doc
    mock_user = MagicMock()
    mock_user.collection.return_value = mock_collection

    mock_db = MagicMock()
    original_db = users_db.__dict__.get("db")
    users_db.db = mock_db
    try:
        mock_db.collection.return_value.document.return_value = mock_user
        users_db.record_client_device(
            "uid-1",
            client_device_id="macos_a1b2c3d4",
            platform="macos",
            app_version="1.0.0",
        )
    finally:
        users_db.db = original_db

    mock_lock.assert_called_once_with("uid-1", "macos_a1b2c3d4")
    mock_doc.set.assert_called_once()
    payload = mock_doc.set.call_args[0][0]
    assert payload["platform"] == "macos"
    assert payload["device_class"] == "desktop"
    assert "first_seen_at" in payload
    assert users_db._normalize_platform("windows") == ("desktop", "windows")


def test_evidence_id_unchanged_when_client_device_absent():
    artifact = {"kind": "transcript_segments", "conversation_id": "conv-1"}
    without_device = Evidence.from_source(
        source_id="conv-1",
        source_type="conversation",
        source_signal="transcription",
        extractor_id="new_memories_extractor",
        extractor_version="v1",
        artifact_ref=artifact,
    )
    with_device = Evidence.from_source(
        source_id="conv-1",
        source_type="conversation",
        source_signal="transcription",
        extractor_id="new_memories_extractor",
        extractor_version="v1",
        artifact_ref=artifact,
        client_device_id="macos_abc",
    )
    assert without_device.evidence_id == with_device.evidence_id
    assert with_device.client_device_id == "macos_abc"


def test_transcript_artifact_ref_omits_device_from_hash_inputs():
    from models.conversation import Conversation
    from models.structured import Structured

    def _artifact_ref(conversation: Conversation) -> dict:
        segments = conversation.transcript_segments or []
        return {
            "kind": "transcript_segments",
            "conversation_id": conversation.id,
            "segment_ids": [segment.id for segment in segments if segment.id],
            "start": min((segment.start for segment in segments), default=None),
            "end": max((segment.end for segment in segments), default=None),
        }

    base = Conversation(
        id="c1",
        created_at=datetime.now(timezone.utc),
        started_at=datetime.now(timezone.utc),
        finished_at=datetime.now(timezone.utc),
        structured=Structured(),
    )
    with_device = base.model_copy(update={"client_device_id": "macos_abc12345"})

    assert _artifact_ref(base) == _artifact_ref(with_device)


def test_ordered_capture_devices_uses_earliest_evidence_not_alphabetical():
    from utils.memory.canonical_memory_adapter import _ordered_capture_devices_from_evidence

    early = datetime(2025, 1, 1, tzinfo=timezone.utc)
    late = datetime(2025, 6, 1, tzinfo=timezone.utc)
    raw_evidence = [
        {
            "evidence_id": "ev-ios",
            "client_device_id": "ios_zzzzzzzz",
            "created_at": late,
        },
        {
            "evidence_id": "ev-macos",
            "client_device_id": "macos_aaaaaaaa",
            "created_at": early,
        },
    ]
    device_ids, primary = _ordered_capture_devices_from_evidence(raw_evidence)
    assert device_ids == ["macos_aaaaaaaa", "ios_zzzzzzzz"]
    assert primary == "macos_aaaaaaaa"


def test_ordered_capture_devices_sorts_mixed_naive_and_aware_timestamps_without_type_error():
    from utils.memory.canonical_memory_adapter import _ordered_capture_devices_from_evidence

    raw_evidence = [
        {
            "evidence_id": "ev-aware-late",
            "client_device_id": "ios_late1111",
            "created_at": datetime(2025, 6, 1, 12, 0, tzinfo=timezone.utc),
        },
        {
            "evidence_id": "ev-naive-mid",
            "client_device_id": "web_mid22222",
            "created_at": datetime(2025, 3, 1, 12, 0),
        },
        {
            "evidence_id": "ev-naive-iso-early",
            "client_device_id": "macos_early33",
            "created_at": "2025-01-01T12:00:00",
        },
        {
            "evidence_id": "ev-aware-iso-earliest",
            "client_device_id": "android_first",
            "created_at": "2024-12-01T12:00:00Z",
        },
    ]
    device_ids, primary = _ordered_capture_devices_from_evidence(raw_evidence)
    assert device_ids == ["android_first", "macos_early33", "web_mid22222", "ios_late1111"]
    assert primary == "android_first"


def test_listen_conversation_stamps_websocket_device_provenance():
    runtime = (Path(__file__).resolve().parents[2] / "routers" / "listen" / "runtime.py").read_text(encoding="utf-8")
    conversations = (Path(__file__).resolve().parents[2] / "routers" / "listen" / "conversations.py").read_text(
        encoding="utf-8"
    )

    assert "resolve_client_device_from_headers(" in runtime
    assert "client_device_id=context.client_device_id" in conversations
    assert "client_platform=context.platform" in conversations


def test_web_listen_forwards_first_message_device_provenance():
    source = (Path(__file__).resolve().parents[2] / "routers" / "transcribe.py").read_text(encoding="utf-8")

    assert "resolve_client_device_from_websocket_auth_message(first_message)" in source
    assert "client_device_context=client_device_context" in source


def test_resolve_client_device_from_websocket_auth_message_error_paths():
    # Missing text
    assert resolve_client_device_from_websocket_auth_message({}).client_device_id is None
    # Text is not a string
    assert resolve_client_device_from_websocket_auth_message({"text": 123}).client_device_id is None
    # Text is not valid JSON
    assert resolve_client_device_from_websocket_auth_message({"text": "not json"}).client_device_id is None
    # Text is valid JSON but not a dictionary
    assert resolve_client_device_from_websocket_auth_message({"text": "[1, 2, 3]"}).client_device_id is None
    # JSON has wrong type for device_id_hash
    assert (
        resolve_client_device_from_websocket_auth_message({"text": '{"device_id_hash": 123}'}).client_device_id is None
    )
