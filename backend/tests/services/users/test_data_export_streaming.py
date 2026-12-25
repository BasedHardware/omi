import base64
import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import DeadlineExceeded

from database.conversation_markers import ConversationMarkersUnavailable
from database.firestore_retry import FIRESTORE_NO_RETRY

from services.users import data_export


@pytest.fixture(autouse=True)
def _isolate_firestore_collection_iterators(monkeypatch):
    monkeypatch.setattr(data_export, "_iter_user_subcollection", MagicMock(return_value=iter([])))
    monkeypatch.setattr(data_export, "_iter_user_nested_subcollection", MagicMock(return_value=iter([])))
    monkeypatch.setattr(data_export, "_list_user_collections", lambda _uid: [])
    monkeypatch.setattr(data_export, "_iter_user_child_collections", lambda *_args, **_kwargs: iter(()))
    monkeypatch.setattr(data_export.conversations_db, "iter_all_conversation_photos", MagicMock(return_value=[]))
    monkeypatch.setattr(data_export, "export_plugin_user_state", MagicMock(return_value={}))


def _stub_all_sections(monkeypatch, **overrides):
    now = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    memory_service = MagicMock()
    memory_service.iter_portability_export_memories.return_value = iter(
        [MagicMock(model_dump=MagicMock(return_value={"id": "mem1"}))]
    )
    seams = {
        "get_user_profile": MagicMock(return_value={"created_at": now}),
        "get_people": MagicMock(return_value=[{"id": "person1"}]),
        "iter_all_action_items": MagicMock(return_value=[{"id": "task1"}]),
    }
    for name, seam in seams.items():
        monkeypatch.setattr(data_export, name, overrides.get(name, seam))
    monkeypatch.setattr(
        data_export, "MemoryService", overrides.get("MemoryService", MagicMock(return_value=memory_service))
    )
    monkeypatch.setattr(
        data_export.conversations_db,
        "iter_all_conversations",
        overrides.get(
            "iter_all_conversations",
            MagicMock(return_value=iter([{"id": "conv1", "is_locked": True}, {"id": "conv2"}])),
        ),
    )
    monkeypatch.setattr(
        data_export.conversations_db,
        "iter_all_conversation_photos",
        overrides.get("iter_all_conversation_photos", MagicMock(return_value=[])),
    )
    monkeypatch.setattr(
        data_export.chat_db,
        "iter_all_messages",
        overrides.get("iter_all_messages", MagicMock(return_value=iter([{"id": "msg1", "created_at": now}]))),
    )
    return memory_service


def test_streaming_first_yield_performs_no_user_data_reads(monkeypatch):
    def _fail(*args, **kwargs):
        raise AssertionError("user data read before first yield")

    _stub_all_sections(
        monkeypatch,
        get_user_profile=_fail,
        get_people=_fail,
        iter_all_action_items=_fail,
        iter_all_conversations=_fail,
        iter_all_conversation_photos=_fail,
        iter_all_messages=_fail,
        MemoryService=MagicMock(return_value=MagicMock(iter_portability_export_memories=MagicMock(side_effect=_fail))),
    )
    monkeypatch.setattr(data_export, "_iter_user_subcollection", _fail)
    monkeypatch.setattr(data_export, "_iter_user_nested_subcollection", _fail)

    stream = data_export.iter_user_data_export_streaming("uid1")

    assert next(stream) == "{\n"
    stream.close()


def test_streaming_sections_match_legacy_export(monkeypatch):
    _stub_all_sections(monkeypatch)

    legacy = json.loads("".join(data_export.iter_user_data_export("uid1")))

    _stub_all_sections(monkeypatch)
    streamed = "".join(data_export.iter_user_data_export_streaming("uid1"))

    assert streamed.endswith(',\n  "export_complete": true\n}\n')
    payload = json.loads(streamed)
    assert payload.pop("export_complete") is True
    assert payload == legacy


def test_streaming_includes_inline_and_stored_photo_bytes(monkeypatch):
    inline = base64.b64encode(b"png-bytes").decode("ascii")
    stored = base64.b64encode(b"stored-bytes").decode("ascii")
    _stub_all_sections(
        monkeypatch,
        iter_all_conversation_photos=MagicMock(
            return_value=[
                ("conv1", {"id": "p1", "base64": inline}),
                ("conv1", {"id": "p2", "storage_id": "obj-2"}),
            ]
        ),
    )
    download = MagicMock(return_value=b"stored-bytes")
    monkeypatch.setattr(data_export, "download_frame_request_pixels", download)

    payload = json.loads("".join(data_export.iter_user_data_export_streaming("uid1")))

    manifest = payload["conversation_photo_manifest"]
    assert manifest[0]["bytes_base64"] == inline
    assert manifest[0]["bytes_available"] is True
    assert manifest[1]["bytes_base64"] == stored
    assert manifest[1]["bytes_available"] is True
    download.assert_called_once_with("uid1", "obj-2")


def test_streaming_omits_manifest_section_when_no_photos(monkeypatch):
    _stub_all_sections(monkeypatch)

    payload = json.loads("".join(data_export.iter_user_data_export_streaming("uid1")))

    assert "conversation_photo_manifest" not in payload


def test_streaming_retained_byte_failure_yields_no_completion_marker(monkeypatch):
    _stub_all_sections(
        monkeypatch,
        iter_all_conversation_photos=MagicMock(return_value=[("conv1", {"id": "p2", "storage_id": "obj-2"})]),
    )
    monkeypatch.setattr(data_export, "download_frame_request_pixels", MagicMock(return_value=b""))

    stream = data_export.iter_user_data_export_streaming("uid1")
    parts = []
    with pytest.raises(data_export.PortabilityExportIncomplete):
        for chunk in stream:
            parts.append(chunk)

    assert not "".join(parts).endswith(',\n  "export_complete": true\n}\n')


def test_streaming_non_finite_late_record_yields_no_completion_marker(monkeypatch):
    _stub_all_sections(
        monkeypatch,
        iter_all_messages=MagicMock(return_value=iter([{"id": "msg1", "score": float("nan")}])),
    )

    parts = []
    with pytest.raises(data_export.PortabilityExportIncomplete):
        for chunk in data_export.iter_user_data_export_streaming("uid1"):
            parts.append(chunk)

    assert not "".join(parts).endswith(',\n  "export_complete": true\n}\n')


def test_streaming_export_completes_for_bytes_valued_conversation_field(monkeypatch):
    raw_segments = b'[{"text": "legacy segments"}]'
    _stub_all_sections(
        monkeypatch,
        iter_all_conversations=MagicMock(
            return_value=iter([{"id": "conv-bytes", "transcript_segments": raw_segments}])
        ),
    )

    payload = json.loads("".join(data_export.iter_user_data_export_streaming("uid1")))

    assert payload["export_complete"] is True
    marked = payload["conversations"][0]["transcript_segments"]
    assert base64.b64decode(marked["$bytes_base64"]) == raw_segments


def test_streaming_export_encodes_bytes_from_python_memory_values(monkeypatch):
    memory = MagicMock(model_dump=MagicMock(return_value={"id": "mem-bytes", "arguments": {"raw": b"\xff"}}))
    memory_service = MagicMock(iter_portability_export_memories=MagicMock(return_value=iter([memory])))
    _stub_all_sections(monkeypatch, MemoryService=MagicMock(return_value=memory_service))

    payload = json.loads("".join(data_export.iter_user_data_export_streaming("uid1")))

    memory.model_dump.assert_called_once_with(mode="python")
    assert payload["export_complete"] is True
    assert payload["memories"] == [{"id": "mem-bytes", "arguments": {"raw": {"$bytes_base64": "/w=="}}}]


def test_streaming_late_memory_iteration_failure_yields_no_completion_marker(monkeypatch):
    def _memories(_uid, *, include_archive=True):
        yield MagicMock(model_dump=MagicMock(return_value={"id": "mem-ok"}))
        raise RuntimeError("memory iteration failed")

    _stub_all_sections(
        monkeypatch,
        MemoryService=MagicMock(
            return_value=MagicMock(iter_portability_export_memories=MagicMock(side_effect=_memories))
        ),
    )

    parts = []
    with pytest.raises(RuntimeError, match="memory iteration failed"):
        for chunk in data_export.iter_user_data_export_streaming("uid1"):
            parts.append(chunk)

    assert not "".join(parts).endswith(',\n  "export_complete": true\n}\n')


def test_streaming_late_chat_iteration_failure_yields_no_completion_marker(monkeypatch):
    def _messages(_uid):
        yield {"id": "msg1"}
        raise RuntimeError("chat iteration failed")

    _stub_all_sections(
        monkeypatch,
        iter_all_messages=MagicMock(side_effect=_messages),
    )

    parts = []
    with pytest.raises(RuntimeError, match="chat iteration failed"):
        for chunk in data_export.iter_user_data_export_streaming("uid1"):
            parts.append(chunk)

    assert not "".join(parts).endswith(',\n  "export_complete": true\n}\n')


def test_streaming_iterator_close_closes_underlying_seams(monkeypatch):
    closed = []

    def _conversations(_uid, *, include_discarded=True, include_recordings=False, on_read=None):
        try:
            yield {"id": "conv1"}
        finally:
            closed.append("conversations")

    _stub_all_sections(
        monkeypatch,
        iter_all_conversations=MagicMock(side_effect=_conversations),
    )

    stream = data_export.iter_user_data_export_streaming("uid1")
    while next(stream) != "    " + json.dumps({"id": "conv1"}, indent=4):
        pass
    stream.close()

    assert closed == ["conversations"]


def test_streaming_iterator_close_closes_externally_held_source(monkeypatch):
    class _HeldSource:
        def __init__(self):
            self.closed = False

        def __iter__(self):
            return self

        def __next__(self):
            return {"id": "conv1"}

        def close(self):
            self.closed = True

    source = _HeldSource()
    _stub_all_sections(
        monkeypatch,
        iter_all_conversations=MagicMock(return_value=source),
    )

    stream = data_export.iter_user_data_export_streaming("uid1")
    while next(stream) != "    " + json.dumps({"id": "conv1"}, indent=4):
        pass
    stream.close()

    assert source.closed


def test_streaming_export_complete_marker_is_last_section_content(monkeypatch):
    _stub_all_sections(monkeypatch)

    body = "".join(data_export.iter_user_data_export_streaming("uid1"))
    payload = json.loads(body)

    assert list(payload) == [
        "profile",
        "conversations",
        "memories",
        "memory_review_data",
        "memory_ledger_data",
        "jit_data",
        "people",
        "plugin_integrations",
        "action_items",
        "task_data",
        "other_data",
        "chat_messages",
        "nested_records",
        "export_manifest",
        "export_complete",
    ]


def _marker_pages(monkeypatch, count):
    conversations = data_export.conversations_db
    _stub_all_sections(monkeypatch, iter_all_conversations=conversations.iter_all_conversations)
    client = MagicMock()
    monkeypatch.setattr(conversations, 'db', client)
    monkeypatch.setattr(conversations, '_read_export_conversation', lambda doc, *_: doc.to_dict())
    collection = client.collection.return_value.document.return_value.collection.return_value
    collection.document.side_effect = lambda key: SimpleNamespace(id=key)
    collection.select.return_value.limit.return_value.stream.return_value = [object()]
    page = collection.order_by.return_value.limit.return_value
    docs = [SimpleNamespace(id=str(i), to_dict=lambda i=i: {'id': str(i)}) for i in range(count)]
    page.stream.return_value = docs[:400]
    page.start_after.return_value.stream.return_value = docs[400:]
    return client


def test_marker_retry_discards_partial_attempt_and_filters_tombstone(monkeypatch):
    client = _marker_pages(monkeypatch, 101)

    def partial():
        yield SimpleNamespace(id='0', exists=False)
        raise DeadlineExceeded('mid-stream')

    client.get_all.side_effect = [
        partial(),
        [SimpleNamespace(id=str(i), exists=i == 0) for i in range(100)],
        [SimpleNamespace(id='100', exists=False)],
    ]
    payload = json.loads(''.join(data_export.iter_user_data_export_streaming('uid1')))
    assert payload['export_complete'] is True
    assert payload['conversations'] == [{'id': str(i)} for i in range(1, 101)]
    assert [len(call.args[0]) for call in client.get_all.call_args_list] == [100, 100, 1]
    for call in client.get_all.call_args_list:
        assert call.kwargs['retry'] is FIRESTORE_NO_RETRY
        assert call.kwargs['timeout'] == 5.0


def test_marker_budget_spans_pages_and_stops_retry(monkeypatch):
    client = _marker_pages(monkeypatch, 401)
    clock = 0.0
    monkeypatch.setattr(data_export.conversations_db.transcript_multipart, 'monotonic', lambda: clock)
    timeouts = []

    def read(refs, *, timeout, **kwargs):
        nonlocal clock
        timeouts.append(timeout)
        if len(timeouts) in (1, 3) or refs[0].id == '400':
            clock += timeout
            raise DeadlineExceeded('late page')
        return [SimpleNamespace(id=ref.id, exists=ref.id == '0') for ref in refs]

    client.get_all.side_effect = read
    payload = json.loads(''.join(data_export.iter_user_data_export_streaming('uid1')))
    assert timeouts == [5, 5, 5, 2, 2, 2, 2]
    assert payload['export_complete'] is False
    assert payload['error']['retryable'] is True
    assert payload['conversations'] == [{'id': str(i)} for i in range(1, 400)]
    assert 'memories' not in payload


def test_marker_timeout_withholds_entire_first_page(monkeypatch):
    client = _marker_pages(monkeypatch, 101)
    client.get_all.side_effect = [
        [SimpleNamespace(id=str(i), exists=False) for i in range(100)],
        DeadlineExceeded('first'),
        DeadlineExceeded('second'),
    ]
    payload = json.loads(''.join(data_export.iter_user_data_export_streaming('uid1')))
    assert payload['conversations'] == []
    assert payload['export_complete'] is False
    assert client.get_all.call_count == 3


@pytest.mark.parametrize('with_prefix', [False, True])
def test_photo_marker_failure_closes_only_verified_prefix(monkeypatch, with_prefix):
    def photos(uid):
        if with_prefix:
            yield 'conv1', {'id': 'photo1', 'base64': 'YQ=='}
        raise ConversationMarkersUnavailable()

    _stub_all_sections(monkeypatch, iter_all_conversation_photos=photos)
    payload = json.loads(''.join(data_export.iter_user_data_export_streaming('uid1')))
    assert payload['export_complete'] is False
    assert ('conversation_photo_manifest' in payload) is with_prefix
    assert 'export_manifest' not in payload


def test_expired_first_attempt_cannot_retry(monkeypatch):
    client = _marker_pages(monkeypatch, 1)
    clock = 0.0
    monkeypatch.setattr(data_export.conversations_db.transcript_multipart, 'monotonic', lambda: clock)

    def expire(*args, **kwargs):
        nonlocal clock
        clock += kwargs['timeout']
        raise DeadlineExceeded('expired')

    client.get_all.side_effect = expire
    context = data_export.PortabilityReadContext()
    context.marker_seconds_remaining = 0.25
    payload = json.loads(''.join(data_export.iter_user_data_export_streaming('uid1', read_context=context)))
    assert client.get_all.call_count == 1
    assert client.get_all.call_args.kwargs['timeout'] == 0.25
    assert payload['export_complete'] is False
    assert payload['conversations'] == []


def test_frame_marker_failure_uses_remaining_conversation_budget(monkeypatch):
    client = _marker_pages(monkeypatch, 1)
    clock = 0.0
    monkeypatch.setattr(data_export.conversations_db.transcript_multipart, 'monotonic', lambda: clock)

    def read(refs, **kwargs):
        nonlocal clock
        if refs[0].id == '0':
            if client.get_all.call_count == 1:
                clock += 3
                raise DeadlineExceeded('first conversation attempt')
            return [SimpleNamespace(id='0', exists=False)]
        raise DeadlineExceeded('frame parent')

    def rows(uid, name):
        if name == 'frame_requests':
            yield {'state': 'expired'}
            yield {'state': 'expired', 'conversation_id': 'unknown'}

    client.get_all.side_effect = read
    monkeypatch.setattr(data_export, '_iter_user_subcollection', rows)
    context = data_export.PortabilityReadContext()
    context.marker_seconds_remaining = 4.0
    payload = json.loads(''.join(data_export.iter_user_data_export_streaming('uid1', read_context=context)))
    assert [call.kwargs['timeout'] for call in client.get_all.call_args_list] == [4, 1, 1, 1]
    assert payload['frame_requests'] == [{'state': 'expired'}]
    assert payload['export_complete'] is False
    assert 'export_manifest' not in payload


def test_healthy_frame_checks_can_exceed_retry_budget(monkeypatch):
    client = _marker_pages(monkeypatch, 1)
    clock = 0.0
    monkeypatch.setattr(data_export.conversations_db.transcript_multipart, 'monotonic', lambda: clock)

    def read(refs, **kwargs):
        nonlocal clock
        clock += 0.025
        return [SimpleNamespace(id=ref.id, exists=ref.id == '500') for ref in refs]

    def rows(uid, name):
        if name == 'frame_requests':
            for index in range(1, 501):
                yield {'state': 'expired', 'conversation_id': str(index)}

    client.get_all.side_effect = read
    monkeypatch.setattr(data_export, '_iter_user_subcollection', rows)
    payload = json.loads(''.join(data_export.iter_user_data_export_streaming('uid1')))
    assert clock > 12
    assert payload['export_complete'] is True
    assert [row['conversation_id'] for row in payload['frame_requests']] == [str(i) for i in range(1, 500)]
