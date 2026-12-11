"""Hermetic unit tests for hosted MCP ``create_conversation`` and shared external ingest."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

from config.mcp_scopes import CONNECTOR_ACCESS_REGISTRY, MCP_FULL_ACCESS_SCOPES, MCP_OPT_IN_SCOPES
from models.conversation import (
    Conversation,
    CreateConversation,
    ExternalIntegrationCreateConversation,
)
from models.conversation_enums import ConversationSource, ConversationStatus
from models.structured import Structured
from models.transcript_segment import TranscriptSegment
from routers import developer, mcp_sse
from utils.conversations import demand_processing, external_create, lazy_enrichment
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.executors import db_executor, from_segments_executor
from utils.mcp_server import auth as mcp_auth
from utils.mcp_server import metadata as mcp_metadata
from utils.mcp_server import transport as mcp_transport
from utils.mcp_server.auth import MCPAuthContext
from utils.mcp_server.registry import TOOLS_BY_NAME
from utils.other.request_deadline import RequestDeadlineExceeded

UID_A = "uid-bee-a"
UID_B = "uid-bee-b"
HISTORICAL_START = datetime(2025, 8, 19, 14, 0, 0, tzinfo=timezone.utc)
HISTORICAL_END = datetime(2025, 8, 19, 14, 20, 0, tzinfo=timezone.utc)


def _auth(uid: str = UID_A, scopes=None, *, auth_type: str = "oauth", client_id: str = "omi-claude-prod"):
    resolved_scopes = list(scopes if scopes is not None else ["conversations.read", "conversations.write"])
    # Build memory_context through production _mcp_memory_context_from_auth_data (which filters to memories.* only)
    # so conversation_create cannot accidentally rely on unfiltered memory_context.scopes.
    build_mem_ctx = getattr(mcp_auth, "_mcp_memory_context_from_auth_data")
    return MCPAuthContext(
        uid=uid,
        auth_type=auth_type,
        scopes=resolved_scopes,
        client_id=client_id,
        memory_context=build_mem_ctx({"user_id": uid, "client_id": client_id, "scopes": resolved_scopes}),
    )


def _mcp_post(client: TestClient, payload):
    return client.post(
        "/v1/mcp",
        json=payload,
        headers={
            "Authorization": "Bearer test-token",
            "MCP-Protocol-Version": "2025-03-26",
        },
    )


def _tool_call(arguments, msg_id=1):
    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "method": "tools/call",
        "params": {"name": "create_conversation", "arguments": arguments},
    }


def _stored_conversation(
    uid: str,
    conv_id: str,
    create_obj,
    *,
    discarded: bool = False,
    processing_deferred: bool = False,
    status: ConversationStatus = ConversationStatus.completed,
) -> Conversation:
    started_at = create_obj.started_at or HISTORICAL_START
    finished_at = create_obj.finished_at or (started_at + timedelta(minutes=5))
    segments = list(getattr(create_obj, "transcript_segments", []) or [])
    ext_data = dict(getattr(create_obj, "external_data", None) or {})
    return Conversation(
        id=conv_id,
        uid=uid,
        created_at=started_at,
        started_at=started_at,
        finished_at=finished_at,
        language=create_obj.language or "en",
        source=create_obj.source or ConversationSource.external_integration,
        status=status,
        discarded=discarded,
        processing_deferred=processing_deferred,
        folder_id=getattr(create_obj, "folder_id", None),
        transcript_segments=segments,
        structured=Structured(
            title="" if discarded else "Migrated Bee sync",
            overview="" if discarded else "Imported historical discussion",
        ),
        external_data=ext_data,
    )


@pytest.fixture
def mcp_harness(monkeypatch):
    store = {}
    tombstones = set()
    folders = {UID_A: {"folder-1": {"id": "folder-1", "name": "Work"}}}
    folder_count_updates = []
    process_calls = []
    rate_charges = []
    lazy_enabled = {"value": False}
    auth_state = {"ctx": _auth()}

    monkeypatch.setattr(mcp_transport, "authenticate_mcp_request", lambda *a, **kw: auth_state["ctx"])
    monkeypatch.setattr(mcp_transport, "enforce_daily_cap", lambda uid: None)
    monkeypatch.setattr(mcp_transport, "check_rate_limit_inline", lambda *a, **kw: None)
    monkeypatch.setattr(
        mcp_transport,
        "_charge_write_bucket",
        lambda auth_ctx, policy: rate_charges.append((auth_ctx.uid, policy)),
    )
    monkeypatch.setattr(mcp_transport, "schedule_mcp_tool_call", lambda **kw: None)
    monkeypatch.setattr(mcp_transport, "schedule_mcp_active", lambda **kw: None)
    monkeypatch.setattr(mcp_transport, "schedule_mcp_tool_use_succeeded", lambda **kw: None)
    monkeypatch.setattr(mcp_transport, "log_mcp_request", lambda *a, **kw: None)
    monkeypatch.setattr(
        external_create.conversation_tombstones,
        "is_deleted",
        lambda uid, cid: (uid, cid) in tombstones,
    )
    monkeypatch.setattr(
        external_create.conversations_db,
        "get_conversation",
        lambda uid, cid: store.get((uid, cid)),
    )

    def _fake_update_conv(uid, cid, update_data, **kw):
        doc = store.get((uid, cid))
        if doc is None:
            return False
        for k, v in update_data.items():
            if k.startswith("external_data."):
                subkey = k.split(".", 1)[1]
                ext = dict(doc.get("external_data") or {})
                ext[subkey] = v
                doc["external_data"] = ext
            else:
                doc[k] = v
        return True

    monkeypatch.setattr(external_create.conversations_db, "update_conversation", _fake_update_conv)
    monkeypatch.setattr(
        external_create.folders_db,
        "get_folder",
        lambda uid, fid: folders.get(uid, {}).get(fid),
    )
    monkeypatch.setattr(
        external_create.folders_db,
        "update_folder_conversation_count",
        lambda uid, fid: folder_count_updates.append((uid, fid)),
    )
    monkeypatch.setattr(external_create, "resolve_geolocation", lambda g: g)
    monkeypatch.setattr(demand_processing, "lazy_enrichment_enabled", lambda uid: lazy_enabled["value"])

    def _fake_process(uid, language_code, create_obj, **kwargs):
        process_calls.append({"uid": uid, "language": language_code, "create_obj": create_obj, "kwargs": kwargs})
        conv_id = kwargs.get("conversation_id") or f"generated-{len(process_calls)}"
        conv = _stored_conversation(uid, conv_id, create_obj)
        store[(uid, conv_id)] = conv.model_dump()
        observer = kwargs.get("persistence_observer")
        if callable(observer):
            observer(True)
        return conv

    monkeypatch.setattr(external_create.process_conversation_module, "process_conversation", _fake_process)

    app = FastAPI()
    app.include_router(mcp_sse.router)
    app.include_router(developer.router)
    with TestClient(app) as client:
        yield {
            "client": client,
            "app": app,
            "store": store,
            "tombstones": tombstones,
            "folder_count_updates": folder_count_updates,
            "process_calls": process_calls,
            "rate_charges": rate_charges,
            "lazy_enabled": lazy_enabled,
            "auth_state": auth_state,
        }


def test_opt_in_scope_not_granted_to_readonly_or_default_connections(mcp_harness):
    assert "conversations.write" in MCP_OPT_IN_SCOPES
    assert "conversations.write" in mcp_metadata.MCP_SCOPES_SUPPORTED
    assert "conversations.write" in mcp_metadata.SCOPE_PERMISSION_TEXT
    assert "skips memory extraction only" in mcp_metadata.SCOPE_PERMISSION_TEXT["conversations.write"]
    assert TOOLS_BY_NAME["create_conversation"].executor is from_segments_executor
    assert TOOLS_BY_NAME["get_conversations"].executor is db_executor
    assert "conversations.write" not in MCP_FULL_ACCESS_SCOPES
    for connector in ("chatgpt", "mcp_api_key", "claude", "muse"):
        assert "conversations.write" not in CONNECTOR_ACCESS_REGISTRY[connector]["default_scopes"]
        assert "conversations.write" not in CONNECTOR_ACCESS_REGISTRY[connector]["required_scopes"]

    client = mcp_harness["client"]
    mcp_harness["auth_state"]["ctx"] = _auth(scopes=MCP_FULL_ACCESS_SCOPES)
    listed_default = _mcp_post(client, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).json()
    default_names = {t["name"] for t in listed_default["result"]["tools"]}
    assert "create_conversation" not in default_names

    mcp_harness["auth_state"]["ctx"] = _auth(scopes=["conversations.read", "conversations.write"])
    listed_opt_in = _mcp_post(client, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}).json()
    opt_in_tools = {t["name"]: t for t in listed_opt_in["result"]["tools"]}
    assert "create_conversation" in opt_in_tools
    assert opt_in_tools["create_conversation"]["securitySchemes"] == [
        {"type": "oauth2", "scopes": ["conversations.write"]}
    ]
    assert opt_in_tools["create_conversation"]["annotations"]["idempotentHint"] is False


@pytest.mark.parametrize(
    "denied_scopes",
    [
        [],
        ["conversations.read"],
        MCP_FULL_ACCESS_SCOPES,
        ["memories.write", "conversations.read"],
    ],
)
def test_unauthorized_or_readonly_credentials_denied_before_write_quota(mcp_harness, denied_scopes):
    mcp_harness["auth_state"]["ctx"] = _auth(scopes=denied_scopes)
    resp = _mcp_post(mcp_harness["client"], _tool_call({"text": "Imported note"}))
    body = resp.json()
    assert body["error"]["code"] == -32003
    assert "conversations.write" in body["error"]["data"]["_meta"]["mcp/www_authenticate"]
    assert mcp_harness["rate_charges"] == []
    assert mcp_harness["process_calls"] == []


def test_create_conversation_from_text_preserves_historical_dates_and_reads_back(mcp_harness, monkeypatch):
    payload = _tool_call(
        {
            "text": "Met with Sam to review the Q3 migration plan.",
            "text_source": "audio_transcript",
            "text_source_spec": "bee",
            "started_at": HISTORICAL_START.isoformat(),
            "finished_at": HISTORICAL_END.isoformat(),
            "language": "en",
        }
    )
    resp = _mcp_post(mcp_harness["client"], payload).json()
    result = resp["result"]["structuredContent"]

    assert resp["result"].get("isError") is not True
    assert result["success"] is True
    assert result["outcome"] == "created"
    assert result["visibility"] == "visible"
    assert result["memory_extraction"] == "completed"
    conv_id = result["conversation_id"]
    assert result["conversation"]["id"] == conv_id
    assert result["conversation"]["started_at"] == "2025-08-19T14:00:00+00:00"
    assert result["conversation"]["finished_at"] == "2025-08-19T14:20:00+00:00"
    assert mcp_harness["rate_charges"] == [(UID_A, "conversations:from-segments")]

    call = mcp_harness["process_calls"][0]
    assert isinstance(call["create_obj"], ExternalIntegrationCreateConversation)
    assert call["create_obj"].source == ConversationSource.external_integration
    assert call["create_obj"].text_source_spec == "bee"
    assert call["kwargs"]["trigger"] == ProcessingTrigger.CAPTURE_END
    assert call["kwargs"]["skip_memory_extraction"] is False
    assert call["kwargs"]["external_data"] == {
        "import_origin": "mcp_create_conversation",
        "mcp_derived_effects_state": "pending",
    }

    # Read back through the canonical MCP get_conversation_by_id handler.
    from utils.mcp_server.handlers import conversations as mcp_conv_handlers

    stored_doc = mcp_harness["store"][(UID_A, conv_id)]
    monkeypatch.setattr(
        mcp_conv_handlers.conversations_db,
        "get_mcp_conversations_by_id",
        lambda uid, ids, **kw: [stored_doc] if uid == UID_A and conv_id in ids else [],
    )
    read_back = _mcp_post(
        mcp_harness["client"],
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "get_conversation_by_id", "arguments": {"conversation_id": conv_id}},
        },
    ).json()
    card = read_back["result"]["structuredContent"]["conversation"]
    assert card["id"] == conv_id
    assert card["structured"]["title"] == "Migrated Bee sync"
    assert card["created_at"] == "2025-08-19T14:00:00+00:00"


def test_create_conversation_from_segments_preserves_order_speakers_and_folder(mcp_harness):
    payload = _tool_call(
        {
            "transcript_segments": [
                {
                    "text": "Welcome everyone.",
                    "start": 0.0,
                    "end": 4.5,
                    "speaker": "SPEAKER_00",
                    "speaker_id": 0,
                    "is_user": True,
                },
                {
                    "text": "Let us migrate the Bee archive.",
                    "start": 5.0,
                    "end": 12.0,
                    "speaker": "SPEAKER_01",
                    "speaker_id": 1,
                    "is_user": False,
                    "person_id": "person-sam",
                },
            ],
            "started_at": HISTORICAL_START.isoformat(),
            "language": "es",
            "folder_id": "folder-1",
            "text_source_spec": "bee-export",
        }
    )
    resp = _mcp_post(mcp_harness["client"], payload).json()
    result = resp["result"]["structuredContent"]
    assert result["success"] is True
    assert result["outcome"] == "created"
    assert result["visibility"] == "visible"
    assert result["conversation"]["language"] == "es"
    assert result["conversation"]["started_at"] == "2025-08-19T14:00:00+00:00"
    assert result["conversation"]["finished_at"] == "2025-08-19T14:00:12+00:00"
    assert mcp_harness["folder_count_updates"] == [(UID_A, "folder-1")]

    call = mcp_harness["process_calls"][0]
    create_obj = call["create_obj"]
    assert isinstance(create_obj, CreateConversation)
    assert call["kwargs"]["trigger"] == ProcessingTrigger.CLIENT_FINALIZE
    assert [s.text for s in create_obj.transcript_segments] == [
        "Welcome everyone.",
        "Let us migrate the Bee archive.",
    ]
    assert create_obj.transcript_segments[0].is_user is True
    assert create_obj.transcript_segments[1].person_id == "person-sam"
    assert isinstance(create_obj.transcript_segments[0], TranscriptSegment)


def test_external_id_deduplication_retry_and_owner_isolation(mcp_harness):
    first = _mcp_post(
        mcp_harness["client"],
        _tool_call({"text": "Bee conversation #42", "external_id": "bee:42"}, msg_id=1),
    ).json()["result"]["structuredContent"]
    assert first["outcome"] == "created"
    assert first["external_id"] == "bee:42"
    assert len(mcp_harness["process_calls"]) == 1

    # Retrying with the same (uid, external_id) returns duplicate without re-running process_conversation.
    retry = _mcp_post(
        mcp_harness["client"],
        _tool_call({"text": "Bee conversation #42", "external_id": "bee:42"}, msg_id=2),
    ).json()["result"]["structuredContent"]
    assert retry["success"] is True
    assert retry["outcome"] == "duplicate"
    assert retry["conversation_id"] == first["conversation_id"]
    assert len(mcp_harness["process_calls"]) == 1

    # Different user importing the same external_id gets an owner-isolated conversation ID.
    mcp_harness["auth_state"]["ctx"] = _auth(uid=UID_B)
    other_user = _mcp_post(
        mcp_harness["client"],
        _tool_call({"text": "Bee conversation #42", "external_id": "bee:42"}, msg_id=3),
    ).json()["result"]["structuredContent"]
    assert other_user["outcome"] == "created"
    assert other_user["conversation_id"] != first["conversation_id"]


def test_tombstoned_external_id_refuses_resurrection(mcp_harness):
    det_id = external_create.deterministic_external_conversation_id(UID_A, "bee:deleted-1")
    mcp_harness["tombstones"].add((UID_A, det_id))

    resp = _mcp_post(
        mcp_harness["client"],
        _tool_call({"text": "Deleted conversation", "external_id": "bee:deleted-1"}),
    ).json()["result"]["structuredContent"]

    assert resp["success"] is False
    assert resp["outcome"] == "tombstoned"
    assert resp["deleted"] is True
    assert resp["visibility"] == "deleted"
    assert resp["memory_extraction"] == "skipped"
    assert resp["conversation"] is None
    assert mcp_harness["process_calls"] == []


def test_extract_memories_false_pending_and_discarded_truthfulness(mcp_harness, monkeypatch):
    # 1. Explicit extract_memories=false skips inline memory extraction.
    skipped = _mcp_post(
        mcp_harness["client"],
        _tool_call({"text": "Facts already imported separately.", "extract_memories": False}, msg_id=1),
    ).json()["result"]["structuredContent"]
    assert skipped["memory_extraction"] == "skipped"
    assert mcp_harness["process_calls"][0]["kwargs"]["skip_memory_extraction"] is True

    # 2. Lazy enrichment active -> accepted pending writes must never claim immediately searchable.
    mcp_harness["lazy_enabled"]["value"] = True
    pending = _mcp_post(
        mcp_harness["client"],
        _tool_call({"text": "Lazy memory queue pending.", "extract_memories": True}, msg_id=2),
    ).json()["result"]["structuredContent"]
    assert pending["memory_extraction"] == "pending"
    assert "not yet searchable" in pending["message"]
    mcp_harness["lazy_enabled"]["value"] = False

    # 3. Discarded outcome reports discarded visibility and skipped memory extraction.
    monkeypatch.setattr(
        external_create.process_conversation_module,
        "process_conversation",
        lambda uid, lang, create_obj, **kw: _stored_conversation(uid, "disc-1", create_obj, discarded=True),
    )
    discarded = _mcp_post(
        mcp_harness["client"],
        _tool_call({"text": "uh"}, msg_id=3),
    ).json()[
        "result"
    ]["structuredContent"]
    assert discarded["discarded"] is True
    assert discarded["visibility"] == "discarded"
    assert discarded["memory_extraction"] == "skipped"


def test_validation_rejects_invalid_inputs_before_processing(mcp_harness):
    bad_payloads = [
        {},
        {"text": "a", "transcript_segments": [{"text": "b", "start": 0.0, "end": 1.0}]},
        {"text": "   "},
        {"text": "   ", "external_id": "bee:42"},
        {"text": "hi", "folder_id": "folder-1"},
        {"text": "hi", "folder_id": "folder-1", "external_id": "bee:42"},
        {"text": "hi", "text_source": ""},
        {"text": "ok", "started_at": "2025-08-19T14:10:00Z", "finished_at": "2025-08-19T14:00:00Z"},
        {"transcript_segments": [{"text": "hi", "start": -1.0, "end": 1.0}]},
        {"transcript_segments": [{"text": "hi", "start": 2.0, "end": 2.0}]},
        {"transcript_segments": [{"text": "hi", "start": 1724076000, "end": 1724076060}]},
        {"transcript_segments": [{"text": "hi", "start": 0.0, "end": 1.0, "speaker_id": -1}]},
        {"transcript_segments": [{"text": "hi", "start": 0.0, "end": 1.0}], "source": "omi"},
        {"transcript_segments": [{"text": "hi", "start": 0.0, "end": 1.0}], "source": "bogus_source"},
        {
            "transcript_segments": [
                {"text": "x" * 60_000, "start": 0.0, "end": 1.0},
                {"text": "y" * 60_000, "start": 1.0, "end": 2.0},
            ]
        },
        {"transcript_segments": [{"text": "hi", "start": 0.0, "end": 1.0}], "folder_id": "missing-folder"},
    ]
    for idx, args in enumerate(bad_payloads):
        resp = _mcp_post(mcp_harness["client"], _tool_call(args, msg_id=idx + 1)).json()
        assert resp["result"]["isError"] is True, args
        assert resp["result"]["structuredContent"]["error"]["code"] == "invalid_arguments"
    assert mcp_harness["process_calls"] == []

    # Direct Python enum empty-string coercion check.
    with pytest.raises(external_create.ExternalConversationValidationError):
        external_create.validate_and_build_text_conversation(text="valid", text_source="")


def test_speaker_id_fallback_duplicate_memory_state_and_midflight_tombstone_race(mcp_harness, monkeypatch):
    # 1. speaker_id without speaker defaults to SPEAKER_02.
    create_obj, _ = external_create.validate_and_build_segment_conversation(
        UID_A,
        transcript_segments=[{"text": "Hello", "start": 0.0, "end": 1.0, "speaker_id": 2}],
    )
    assert create_obj.transcript_segments[0].speaker == "SPEAKER_02"

    # 2. Retry with extract_memories=True on a stored record carrying external_data.skip_memory_extraction
    #    preserves skipped; write-only credentials do not receive the existing conversation card on duplicate.
    det_no_mem = external_create.deterministic_external_conversation_id(UID_A, "bee:no-mem")
    create_no_mem, _ = external_create.validate_and_build_text_conversation(text="No memory extraction")
    stored_no_mem = _stored_conversation(UID_A, det_no_mem, create_no_mem).model_dump()
    stored_no_mem["external_data"] = {"skip_memory_extraction": True}
    mcp_harness["store"][(UID_A, det_no_mem)] = stored_no_mem

    retry = _mcp_post(
        mcp_harness["client"],
        _tool_call({"text": "No memory extraction", "external_id": "bee:no-mem", "extract_memories": True}, msg_id=2),
    ).json()["result"]["structuredContent"]
    assert retry["outcome"] == "duplicate"
    assert retry["memory_extraction"] == "skipped"
    assert retry["conversation"]["id"] == det_no_mem

    # Write-only credential (no conversations.read) must not receive the existing card on duplicate.
    mcp_harness["auth_state"]["ctx"] = _auth(scopes=["conversations.write"])
    write_only_retry = _mcp_post(
        mcp_harness["client"],
        _tool_call({"text": "No memory extraction", "external_id": "bee:no-mem", "extract_memories": True}, msg_id=22),
    ).json()["result"]["structuredContent"]
    assert write_only_retry["outcome"] == "duplicate"
    assert write_only_retry["conversation_id"] == det_no_mem
    assert write_only_retry["conversation"] is None

    # Locked duplicate must not return a conversation card even with conversations.read + conversations.write.
    mcp_harness["auth_state"]["ctx"] = _auth(scopes=["conversations.read", "conversations.write"])
    det_locked = external_create.deterministic_external_conversation_id(UID_A, "bee:locked-1")
    locked_doc = _stored_conversation(UID_A, det_locked, create_no_mem).model_dump()
    locked_doc["is_locked"] = True
    mcp_harness["store"][(UID_A, det_locked)] = locked_doc
    locked_retry = _mcp_post(
        mcp_harness["client"],
        _tool_call({"text": "Locked retry", "external_id": "bee:locked-1"}, msg_id=23),
    ).json()["result"]["structuredContent"]
    assert locked_retry["outcome"] == "duplicate"
    assert locked_retry["conversation_id"] == det_locked
    assert locked_retry["conversation"] is None

    # Deferred import with extract_memories=False reports ("deferred", "skipped"), not "pending".
    det_deferred = external_create.deterministic_external_conversation_id(UID_A, "bee:deferred-skip")
    deferred_doc = _stored_conversation(UID_A, det_deferred, create_no_mem, processing_deferred=True).model_dump()
    deferred_doc["external_data"] = {"skip_memory_extraction": True}
    mcp_harness["store"][(UID_A, det_deferred)] = deferred_doc
    deferred_retry = _mcp_post(
        mcp_harness["client"],
        _tool_call(
            {"text": "Deferred retry", "external_id": "bee:deferred-skip", "extract_memories": False}, msg_id=24
        ),
    ).json()["result"]["structuredContent"]
    assert deferred_retry["outcome"] == "duplicate"
    assert deferred_retry["visibility"] == "deferred"
    assert deferred_retry["memory_extraction"] == "skipped"
    mcp_harness["auth_state"]["ctx"] = _auth()

    # 3. Mid-flight tombstone race (persisted=False and deleted while processing) returns tombstoned.
    race_ext_id = "bee:raced-delete"
    det_id = external_create.deterministic_external_conversation_id(UID_A, race_ext_id)

    def _raced_tombstone_process(uid, lang, create_obj_arg, **kwargs):
        mcp_harness["tombstones"].add((uid, det_id))
        observer = kwargs.get("persistence_observer")
        if callable(observer):
            observer(False)
        return _stored_conversation(uid, det_id, create_obj_arg)

    monkeypatch.setattr(external_create.process_conversation_module, "process_conversation", _raced_tombstone_process)
    raced_resp = _mcp_post(
        mcp_harness["client"],
        _tool_call({"text": "Deleted mid-flight", "external_id": race_ext_id}, msg_id=3),
    ).json()["result"]["structuredContent"]
    assert raced_resp["success"] is False
    assert raced_resp["outcome"] == "tombstoned"
    assert raced_resp["deleted"] is True


def test_real_process_conversation_wrapper_forwards_id_and_skip_flag(monkeypatch):
    from utils.conversations import process_conversation as pc_mod

    captured = {}

    def _fake_steps(uid, language_code, conversation, **kwargs):
        captured["kwargs"] = kwargs
        if False:
            yield
        return _stored_conversation(
            uid,
            kwargs.get("conversation_id") or "fallback-id",
            conversation,
        )

    monkeypatch.setattr(pc_mod, "_process_conversation_steps", _fake_steps)
    create_obj, lang = external_create.validate_and_build_text_conversation(text="Wrapper forwarding test")
    result = pc_mod.process_conversation(
        UID_A,
        lang,
        create_obj,
        conversation_id="det-conv-123",
        skip_memory_extraction=True,
        trigger=ProcessingTrigger.CAPTURE_END,
    )
    assert result.id == "det-conv-123"
    assert captured["kwargs"]["conversation_id"] == "det-conv-123"
    assert captured["kwargs"]["skip_memory_extraction"] is True
    assert captured["kwargs"]["trigger"] == ProcessingTrigger.CAPTURE_END


def test_budget_waiting_preserve_capture_and_completed_persist_stamp_skip_memory_extraction(monkeypatch):
    from fastapi import HTTPException
    from utils.conversations import process_conversation as pc_mod
    from utils.conversations.processing_steps import run_inline

    persisted_payloads = []
    monkeypatch.setattr(
        pc_mod.lifecycle_service,
        "create_completed_conversation",
        lambda uid, payload, **kw: persisted_payloads.append(payload) or True,
    )
    monkeypatch.setattr(pc_mod, "defer_estimate", lambda conv: {"seconds": 60})
    monkeypatch.setattr(pc_mod, "client_summaries_at_cap_enabled", lambda: False)

    create_obj, lang = external_create.validate_and_build_text_conversation(text="Deferred free-tier import")
    import_meta = {"import_origin": "mcp_create_conversation", "external_import_id": "bee:defer-402"}

    # 1. Mid-flight 402 usage_budget_exhausted via _preserve_capture_steps forwards conversation_id,
    #    skip_memory_extraction, and external_data to _store_budget_waiting.
    monkeypatch.setattr(pc_mod.funded_processing, "enabled", lambda uid, lane: True)

    def _raise_402(*args, **kwargs):
        raise HTTPException(status_code=402, detail={"error": "usage_budget_exhausted"})

    monkeypatch.setattr(pc_mod, "_process_conversation_steps", _raise_402)
    monkeypatch.setattr(pc_mod.v3_service, "recording_short_path", lambda fn: fn)
    captured_conv = pc_mod.process_conversation(
        UID_A,
        lang,
        create_obj,
        conversation_id="det-402-id",
        skip_memory_extraction=True,
        external_data=import_meta,
    )
    assert captured_conv.id == "det-402-id"
    assert persisted_payloads[-1]["id"] == "det-402-id"
    assert persisted_payloads[-1]["external_data"]["skip_memory_extraction"] is True
    assert persisted_payloads[-1]["external_data"]["import_origin"] == "mcp_create_conversation"
    assert persisted_payloads[-1]["external_data"]["external_import_id"] == "bee:defer-402"

    # 2. Behavioral test of the normal completed persist path in _process_conversation_steps:
    #    running the real generator must stamp external_data.skip_memory_extraction BEFORE
    #    _normal_persist_payload so lifecycle_service.create_completed_conversation receives it.
    monkeypatch.undo()
    completed_payloads = []
    monkeypatch.setattr(
        pc_mod.lifecycle_service,
        "create_completed_conversation",
        lambda uid, payload, **kw: completed_payloads.append(payload) or True,
    )
    monkeypatch.setattr(pc_mod, "require_request_budget", lambda: None)
    monkeypatch.setattr(pc_mod, "bind_generation", lambda *a, **kw: None)
    monkeypatch.setattr(pc_mod, "is_release_probe_uid", lambda uid: False)
    monkeypatch.setattr(pc_mod.funded_processing, "enabled", lambda uid, lane: False)
    monkeypatch.setattr(
        pc_mod,
        "_get_structured",
        lambda *a, **kw: (Structured(title="Migrated note", overview="Summary"), False),
    )
    monkeypatch.setattr(pc_mod, "exclude_from_derived", lambda *a, **kw: False)
    monkeypatch.setattr(pc_mod, "serving_for", lambda *a, **kw: False)
    monkeypatch.setattr(pc_mod, "record_final", lambda *a, **kw: None)
    monkeypatch.setattr(pc_mod, "record_feature", lambda *a, **kw: None)
    monkeypatch.setattr(pc_mod, "emit_recorded_decision", lambda *a, **kw: None)
    monkeypatch.setattr(pc_mod.conversations_db, "update_conversation", lambda *a, **kw: None)
    monkeypatch.setattr(pc_mod, "trigger_conversation_apps", lambda *a, **kw: ([], []))
    monkeypatch.setattr(pc_mod, "save_structured_vector", lambda *a, **kw: None)
    monkeypatch.setattr(pc_mod, "_save_action_items", lambda *a, **kw: None)
    monkeypatch.setattr(pc_mod, "update_goal_progress", lambda *a, **kw: None)
    monkeypatch.setattr(pc_mod.ai_profile_refresh, "schedule_refresh", lambda *a, **kw: None)
    monkeypatch.setattr(pc_mod, "submit_with_context", lambda *a, **kw: None)
    monkeypatch.setattr(pc_mod, "complete_explicit", lambda *a, **kw: None)
    monkeypatch.setattr(
        pc_mod, "_extract_memories", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("should skip"))
    )
    monkeypatch.setattr(demand_processing, "lazy_enrichment_enabled", lambda uid: False)

    steps_fn = getattr(pc_mod, "_process_conversation_steps")
    completed = run_inline(
        steps_fn(
            UID_A,
            lang,
            create_obj,
            conversation_id="det-completed-1",
            skip_memory_extraction=True,
            external_data=import_meta,
            trigger=ProcessingTrigger.CAPTURE_END,
        )
    )
    assert completed.id == "det-completed-1"
    assert len(completed_payloads) == 1
    assert completed_payloads[0]["id"] == "det-completed-1"
    assert completed_payloads[0]["external_data"]["skip_memory_extraction"] is True
    assert completed_payloads[0]["external_data"]["import_origin"] == "mcp_create_conversation"
    assert completed_payloads[0]["external_data"]["external_import_id"] == "bee:defer-402"


def test_mixed_success_failure_batch_import_sequence(mcp_harness):
    batch = [
        _tool_call({"text": "First imported Bee memo", "external_id": "bee:batch-1"}, msg_id=1),
        _tool_call(
            {
                "transcript_segments": [
                    {"text": "Second imported Bee call", "start": 0.0, "end": 5.0, "is_user": True}
                ],
                "external_id": "bee:batch-2",
                "started_at": HISTORICAL_START.isoformat(),
            },
            msg_id=2,
        ),
        _tool_call({"text": "First imported Bee memo", "external_id": "bee:batch-1"}, msg_id=3),
        _tool_call({"text": "   "}, msg_id=4),
    ]
    responses = _mcp_post(mcp_harness["client"], batch).json()
    by_id = {item["id"]: item for item in responses}

    assert by_id[1]["result"]["structuredContent"]["outcome"] == "created"
    assert by_id[2]["result"]["structuredContent"]["outcome"] == "created"
    assert by_id[3]["result"]["structuredContent"]["outcome"] == "duplicate"
    assert (
        by_id[3]["result"]["structuredContent"]["conversation_id"]
        == by_id[1]["result"]["structuredContent"]["conversation_id"]
    )
    assert by_id[4]["result"]["isError"] is True
    assert by_id[4]["result"]["structuredContent"]["error"]["code"] == "invalid_arguments"
    assert len(mcp_harness["process_calls"]) == 2
    # Schema contract check on every success item.
    validator = Draft202012Validator(TOOLS_BY_NAME["create_conversation"].output_schema)
    for msg_id in (1, 2, 3, 4):
        validator.validate(by_id[msg_id]["result"]["structuredContent"])


def test_developer_api_create_conversation_shares_canonical_builder(mcp_harness, monkeypatch):
    app = mcp_harness["app"]
    app.dependency_overrides[developer.get_uid_with_conversations_write] = lambda: UID_A
    dev_calls = []

    def _dev_process(uid, lang, create_obj, **kwargs):
        dev_calls.append((uid, lang, create_obj))
        return _stored_conversation(uid, "dev-conv-1", create_obj)

    monkeypatch.setattr(developer, "process_conversation", _dev_process)

    ok_resp = mcp_harness["client"].post(
        "/v1/dev/user/conversations",
        json={
            "text": "Imported from API workaround",
            "text_source": "other_text",
            "text_source_spec": "bee-" + ("x" * 150),
            "language": " en ",
            "started_at": HISTORICAL_START.isoformat(),
        },
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json()["id"] == "dev-conv-1"
    assert len(dev_calls) == 1
    assert dev_calls[0][1] == " en "
    assert dev_calls[0][2].text_source_spec == "bee-" + ("x" * 150)

    bad_resp = mcp_harness["client"].post(
        "/v1/dev/user/conversations",
        json={"text": "   "},
    )
    assert bad_resp.status_code == 422


def test_post_persist_timeout_leaves_pending_state_on_retry(mcp_harness, monkeypatch):
    ext_id = "bee:timeout-post-persist"
    det_id = external_create.deterministic_external_conversation_id(UID_A, ext_id)

    def _timeout_after_persist(uid, language_code, create_obj, **kwargs):
        stored = _stored_conversation(uid, det_id, create_obj).model_dump()
        stored["external_data"] = dict(kwargs.get("external_data") or {})
        mcp_harness["store"][(uid, det_id)] = stored
        observer = kwargs.get("persistence_observer")
        if callable(observer):
            observer(True)
        raise RequestDeadlineExceeded("budget expired after persist")

    monkeypatch.setattr(external_create.process_conversation_module, "process_conversation", _timeout_after_persist)
    first = _mcp_post(
        mcp_harness["client"],
        _tool_call({"text": "Timed out after persist", "external_id": ext_id}, msg_id=1),
    ).json()
    assert first["result"]["isError"] is True
    assert mcp_harness["store"][(UID_A, det_id)]["external_data"]["mcp_derived_effects_state"] == "pending"

    # Retrying with the same external_id returns duplicate with memory_extraction='pending', never 'completed'.
    retry = _mcp_post(
        mcp_harness["client"],
        _tool_call({"text": "Timed out after persist", "external_id": ext_id}, msg_id=2),
    ).json()["result"]["structuredContent"]
    assert retry["success"] is True
    assert retry["outcome"] == "duplicate"
    assert retry["status"] == "completed"
    assert retry["visibility"] == "visible"
    assert retry["memory_extraction"] == "pending"


def test_segment_import_extract_memories_runs_real_transcript_extractor(monkeypatch):
    from utils.conversations import process_conversation as pc_mod

    create_obj, _ = external_create.validate_and_build_segment_conversation(
        UID_A,
        transcript_segments=[
            {
                "text": "I moved my workshop to Austin yesterday.",
                "start": 0.0,
                "end": 4.0,
                "speaker": "SPEAKER_00",
                "speaker_id": 0,
                "is_user": True,
            }
        ],
        external_id="bee:seg-extract-1",
    )
    conv = _stored_conversation(UID_A, "conv-seg-extract-1", create_obj)
    assert conv.source == ConversationSource.external_integration
    assert not (conv.external_data or {}).get("text")

    text_calls = []
    transcript_calls = []

    class _FakeMemoryService:
        def __init__(self, db_client=None):
            pass

        def replace_conversation_memories(self, *args, **kwargs):
            return []

    class _FakeGate:
        enabled = False

        def __init__(self, *args, **kwargs):
            pass

        def drop(self, *args, **kwargs):
            return False

    monkeypatch.setattr(pc_mod, "MemoryService", _FakeMemoryService)
    monkeypatch.setattr(pc_mod.quality_levers, "MemoryGate", _FakeGate)
    monkeypatch.setattr(pc_mod, "source_for_conversation", lambda c: "transcript")
    monkeypatch.setattr(pc_mod, "_memory_model_dispatch_guard", lambda *a, **kw: None)
    monkeypatch.setattr(pc_mod.users_db, "get_user_language_preference", lambda uid: "en")
    monkeypatch.setattr(pc_mod.users_db, "get_people_by_ids", lambda *a, **kw: [])
    monkeypatch.setattr(pc_mod.notification_db, "get_user_time_zone", lambda uid: "UTC")
    monkeypatch.setattr(pc_mod, "get_user_name", lambda uid: "Sam")
    monkeypatch.setattr(pc_mod, "conversation_known_spellings", lambda uid: [])
    monkeypatch.setattr(pc_mod, "rich_roster_inputs", lambda *a, **kw: (None, False))
    monkeypatch.setattr(pc_mod, "_rejected_memory_examples_for_l1", lambda *a, **kw: ())
    monkeypatch.setattr(pc_mod, "extract_memories_from_text", lambda *a, **kw: text_calls.append(a) or [])
    monkeypatch.setattr(
        pc_mod,
        "extract_canonical_l1_memory_candidates",
        lambda uid, conv_id, segments, **kw: transcript_calls.append((uid, conv_id, segments)) or [],
    )
    monkeypatch.setattr("config.sync_reprocess.dedupe_enabled", lambda: False)
    monkeypatch.setattr("utils.conversations.llm_input_dedupe.l1_succeeded", lambda *a, **kw: False)

    canonical_extractor = getattr(pc_mod, "_extract_memories_canonical")
    canonical_extractor(UID_A, conv, db_client=object())
    assert text_calls == []
    assert len(transcript_calls) == 1
    assert transcript_calls[0][2][0].text == "I moved my workshop to Austin yesterday."


def test_lazy_enrichment_clears_pending_state_and_duplicate_skips_geocode(mcp_harness, monkeypatch):
    from utils.conversations import process_conversation as pc_mod

    # 1. Duplicate and tombstoned retries with geolocation never call resolve_geolocation.
    geo_calls = []
    monkeypatch.setattr(external_create, "resolve_geolocation", lambda g: geo_calls.append(g) or g)

    first = _mcp_post(
        mcp_harness["client"],
        _tool_call(
            {
                "text": "Geolocated note",
                "external_id": "bee:geo-1",
                "geolocation": {"latitude": 37.77, "longitude": -122.41},
            },
            msg_id=1,
        ),
    ).json()["result"]["structuredContent"]
    assert first["outcome"] == "created"
    assert len(geo_calls) == 1

    dup = _mcp_post(
        mcp_harness["client"],
        _tool_call(
            {
                "text": "Geolocated note",
                "external_id": "bee:geo-1",
                "geolocation": {"latitude": 37.77, "longitude": -122.41},
            },
            msg_id=2,
        ),
    ).json()["result"]["structuredContent"]
    assert dup["outcome"] == "duplicate"
    assert len(geo_calls) == 1

    tomb_ext = "bee:geo-tomb"
    tomb_id = external_create.deterministic_external_conversation_id(UID_A, tomb_ext)
    mcp_harness["tombstones"].add((UID_A, tomb_id))
    tomb = _mcp_post(
        mcp_harness["client"],
        _tool_call(
            {
                "text": "Deleted geolocated note",
                "external_id": tomb_ext,
                "geolocation": {"latitude": 37.77, "longitude": -122.41},
            },
            msg_id=3,
        ),
    ).json()["result"]["structuredContent"]
    assert tomb["outcome"] == "tombstoned"
    assert len(geo_calls) == 1

    # 2. Lazy enrichment (enrich_settled) clears mcp_derived_effects_state='pending' and sets checkpoint
    #    so duplicate retries stop reporting 'pending' once enrichment runs.
    mcp_harness["lazy_enabled"]["value"] = True
    lazy_ext = "bee:lazy-clear-1"
    lazy_id = external_create.deterministic_external_conversation_id(UID_A, lazy_ext)
    created_lazy = _mcp_post(
        mcp_harness["client"],
        _tool_call({"text": "Deferred enrichment note", "external_id": lazy_ext}, msg_id=4),
    ).json()["result"]["structuredContent"]
    assert created_lazy["memory_extraction"] == "pending"

    stored_row = mcp_harness["store"][(UID_A, lazy_id)]
    stored_row["external_data"] = {**(stored_row.get("external_data") or {}), "mcp_derived_effects_state": "pending"}

    monkeypatch.setattr(lazy_enrichment, "read_product_conversation", lambda getter, u, cid: getter(u, cid))
    monkeypatch.setattr(
        lazy_enrichment.conversations_db,
        "get_conversation",
        lambda u, cid: mcp_harness["store"].get((u, cid)),
    )
    monkeypatch.setattr(
        lazy_enrichment.conversations_db,
        "record_demand_enrichment_checkpoint",
        lambda u, cid, digest: mcp_harness["store"][(u, cid)].__setitem__(lazy_enrichment.CHECKPOINT, digest),
    )
    monkeypatch.setattr(
        lazy_enrichment.conversations_db,
        "update_conversation",
        external_create.conversations_db.update_conversation,
    )
    monkeypatch.setattr(pc_mod, "apply_settled_enrichment", lambda u, c: None)

    lazy_enrichment.enrich_settled(UID_A, lazy_id, "en")
    assert stored_row["external_data"]["mcp_derived_effects_state"] == "completed"
    assert lazy_enrichment.CHECKPOINT in stored_row

    after_enrich = _mcp_post(
        mcp_harness["client"],
        _tool_call({"text": "Deferred enrichment note", "external_id": lazy_ext}, msg_id=5),
    ).json()["result"]["structuredContent"]
    assert after_enrich["outcome"] == "duplicate"
    assert after_enrich["memory_extraction"] == "completed"

    # 3. apply_settled_enrichment honors skip_memory_extraction=True.
    extracted_calls = []
    monkeypatch.undo()
    monkeypatch.setattr(pc_mod, "extract_memories", lambda *a, **kw: extracted_calls.append(a))
    monkeypatch.setattr(pc_mod, "_conversation_people", lambda *a, **kw: [])
    monkeypatch.setattr(pc_mod, "_save_action_items", lambda *a, **kw: None)
    monkeypatch.setattr(pc_mod, "save_structured_vector", lambda *a, **kw: True)
    skip_conv = _stored_conversation(
        UID_A, "skip-settled-1", external_create.validate_and_build_text_conversation(text="x")[0]
    )
    skip_conv.external_data = {"skip_memory_extraction": True}
    pc_mod.apply_settled_enrichment(UID_A, skip_conv)
    assert extracted_calls == []
