"""Hermetic unit tests ensuring conversation_photo_manifest excludes photos from soft-deleted, invisible, and orphaned conversations."""

from __future__ import annotations

import base64
import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from database import _client as database_client
from database import conversations as conversations_db
from services.users import data_export

UID = "uid-photo-guard"
NOW = datetime(2026, 2, 3, 4, 5, 6, tzinfo=timezone.utc)


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _export_json(streaming: bool) -> dict:
    gen = data_export.iter_user_data_export_streaming(UID) if streaming else data_export.iter_user_data_export(UID)
    return json.loads("".join(gen))


def _isolate_export(monkeypatch, conversations, photos, *, pixel_map=None):
    monkeypatch.setattr(data_export, "get_user_profile", MagicMock(return_value={"uid": UID}))
    monkeypatch.setattr(
        data_export,
        "MemoryService",
        MagicMock(return_value=MagicMock(iter_portability_export_memories=MagicMock(return_value=iter([])))),
    )
    monkeypatch.setattr(data_export, "get_people", MagicMock(return_value=[]))
    monkeypatch.setattr(data_export, "iter_all_action_items", MagicMock(return_value=[]))
    monkeypatch.setattr(data_export, "export_plugin_user_state", MagicMock(return_value={}))
    monkeypatch.setattr(data_export, "_iter_user_subcollection", MagicMock(return_value=iter([])))
    monkeypatch.setattr(data_export, "_iter_user_nested_subcollection", MagicMock(return_value=iter([])))
    monkeypatch.setattr(data_export, "_list_user_collections", lambda _uid: [])
    monkeypatch.setattr(data_export, "_iter_user_child_collections", lambda *_args, **_kwargs: iter(()))
    monkeypatch.setattr(data_export.chat_db, "iter_all_messages", MagicMock(return_value=iter([])))
    monkeypatch.setattr(data_export.conversations_db, "export_deleted_ids", lambda _uid, _ids: set())

    def _iter_conversations(uid, include_discarded=True, include_recordings=True, on_read=None):
        for conv in conversations:
            if on_read is not None:
                on_read(conv)
            if conversations_db.is_soft_deleted(conv):
                continue
            if not conversations_db.is_visible_conversation(
                conv, include_discarded=include_discarded, include_recordings=include_recordings
            ):
                continue
            yield conv

    monkeypatch.setattr(data_export.conversations_db, "iter_all_conversations", _iter_conversations)
    monkeypatch.setattr(data_export.conversations_db, "iter_all_conversation_photos", lambda _uid: iter(photos))

    pixels = pixel_map or {}
    download = MagicMock(side_effect=lambda _uid, sid: pixels[sid])
    monkeypatch.setattr(data_export, "download_frame_request_pixels", download)
    return download


@pytest.mark.parametrize("streaming", [False, True], ids=["spooled", "streaming"])
def test_live_and_locked_visible_conversation_photos_are_exported(monkeypatch, streaming):
    inline_live = _b64(b"live-inline")
    conversations = [
        {"id": "conv-live", "created_at": NOW, "status": "completed"},
        {"id": "conv-locked", "created_at": NOW, "status": "completed", "is_locked": True},
    ]
    photos = [
        ("conv-live", {"id": "p-live", "base64": inline_live, "content_type": "image/jpeg"}),
        ("conv-locked", {"id": "p-locked", "storage_id": "obj-locked", "content_type": "image/png"}),
    ]
    download = _isolate_export(monkeypatch, conversations, photos, pixel_map={"obj-locked": b"locked-pixels"})

    payload = _export_json(streaming)

    assert [c["id"] for c in payload["conversations"]] == ["conv-live", "conv-locked"]
    manifest = payload["conversation_photo_manifest"]
    assert [(m["conversation_id"], m["photo_id"], m["bytes_available"]) for m in manifest] == [
        ("conv-live", "p-live", True),
        ("conv-locked", "p-locked", True),
    ]
    assert manifest[0]["bytes_base64"] == inline_live
    assert manifest[1]["bytes_base64"] == _b64(b"locked-pixels")
    download.assert_called_once_with(UID, "obj-locked")


@pytest.mark.parametrize("streaming", [False, True], ids=["spooled", "streaming"])
def test_soft_deleted_and_invisible_parent_conversation_photos_are_excluded(monkeypatch, streaming):
    conversations = [
        {"id": "conv-live", "created_at": NOW, "status": "completed"},
        {"id": "conv-deleted", "created_at": NOW, "status": "completed", "deleted": True},
        {"id": "conv-failed", "created_at": NOW, "status": "failed"},
        {"id": "conv-hidden", "created_at": NOW, "status": "completed", "hidden": True},
    ]
    photos = [
        ("conv-live", {"id": "p-live", "base64": _b64(b"keep-me")}),
        ("conv-deleted", {"id": "p-deleted-inline", "base64": _b64(b"secret-deleted")}),
        ("conv-deleted", {"id": "p-deleted-stored", "storage_id": "obj-deleted"}),
        ("conv-failed", {"id": "p-failed", "storage_id": "obj-failed"}),
        ("conv-hidden", {"id": "p-hidden", "base64": _b64(b"secret-hidden")}),
    ]
    download = _isolate_export(monkeypatch, conversations, photos)

    payload = _export_json(streaming)

    assert [c["id"] for c in payload["conversations"]] == ["conv-live"]
    assert [(m["conversation_id"], m["photo_id"]) for m in payload["conversation_photo_manifest"]] == [
        ("conv-live", "p-live")
    ]
    download.assert_not_called()


@pytest.mark.parametrize("streaming", [False, True], ids=["spooled", "streaming"])
def test_soft_deleted_conversation_skipped_without_on_read_still_excludes_photos(monkeypatch, streaming):
    """Even if an iterator skips soft-deleted parents before on_read runs, photos are not leaked."""
    _isolate_export(
        monkeypatch,
        conversations=[{"id": "conv-live", "created_at": NOW, "status": "completed"}],
        photos=[
            ("conv-soft-deleted", {"id": "p-leaked", "base64": _b64(b"deleted-secret")}),
            ("conv-soft-deleted", {"id": "p-leaked-obj", "storage_id": "obj-leaked"}),
        ],
    )
    monkeypatch.setattr(
        data_export.conversations_db,
        "iter_all_conversations",
        lambda _uid, **_kwargs: iter([{"id": "conv-live", "created_at": NOW, "status": "completed"}]),
    )

    payload = _export_json(streaming)

    assert "conversation_photo_manifest" not in payload


@pytest.mark.parametrize("streaming", [False, True], ids=["spooled", "streaming"])
@pytest.mark.parametrize("orphan_id", ["orphan-conv", "", None])
def test_orphaned_and_unknown_conversation_photos_are_excluded(monkeypatch, streaming, orphan_id):
    conversations = [{"id": "conv-live", "created_at": NOW, "status": "completed"}]
    photos = [
        (orphan_id, {"id": "p-orphan-inline", "base64": _b64(b"orphan-secret")}),
        (orphan_id, {"id": "p-orphan-stored", "storage_id": "obj-orphan"}),
    ]
    download = _isolate_export(monkeypatch, conversations, photos)

    payload = _export_json(streaming)

    assert [c["id"] for c in payload["conversations"]] == ["conv-live"]
    assert "conversation_photo_manifest" not in payload
    download.assert_not_called()


class _FakeSnap:
    def __init__(self, doc_id: str, data: dict, path: str):
        self.id = doc_id
        self._data = dict(data)
        self.reference = SimpleNamespace(path=path)

    def to_dict(self):
        return dict(self._data)


class _FakeQuery:
    def __init__(self, docs):
        self._docs = list(docs)

    def where(self, **_kwargs):
        return self

    def order_by(self, *_args, **_kwargs):
        return self

    def limit(self, _n):
        return self

    def start_after(self, _cursor):
        return self

    def stream(self, **_kwargs):
        yield from self._docs


class _FakeFirestore:
    def __init__(self, conversations: list[dict], photos: list[tuple[str, str, dict]], deleted_markers: set[str]):
        self._conversations = [_FakeSnap(c["id"], c, f"users/{UID}/conversations/{c['id']}") for c in conversations]
        self._photos = [
            _FakeSnap(pid, payload, f"users/{UID}/conversations/{cid}/photos/{pid}") for cid, pid, payload in photos
        ]
        self._deleted_markers = set(deleted_markers)

    def collection(self, name: str):
        assert name == "users"
        outer = self

        class _Users:
            def document(self, uid: str):
                assert uid == UID

                class _User:
                    def collection(self, sub: str):
                        if sub == "conversations":
                            return _FakeQuery(outer._conversations)
                        raise AssertionError(f"unexpected subcollection {sub}")

                return _User()

        return _Users()

    def collection_group(self, name: str):
        assert name == "photos"
        return _FakeQuery(self._photos)

    def document(self, path: str):
        return SimpleNamespace(path=path)

    def get_all(self, refs, field_paths=None, **kwargs):
        return [SimpleNamespace(id=cid, exists=cid in self._deleted_markers) for cid in refs]


@pytest.mark.parametrize("streaming", [False, True], ids=["spooled", "streaming"])
def test_end_to_end_with_real_conversations_db_iterators_excludes_soft_deleted_without_marker(monkeypatch, streaming):
    """Verify real iter_all_conversations + iter_all_conversation_photos never leak soft-deleted parent photos even without a marker."""
    fake_db = _FakeFirestore(
        conversations=[
            {"id": "conv-live", "created_at": NOW, "status": "completed", "transcript_segments": []},
            {
                "id": "conv-soft-del",
                "created_at": NOW,
                "status": "completed",
                "deleted": True,
                "transcript_segments": [],
            },
            {"id": "conv-failed", "created_at": NOW, "status": "failed", "transcript_segments": []},
        ],
        photos=[
            ("conv-live", "p-live", {"id": "p-live", "base64": _b64(b"live-bytes")}),
            ("conv-soft-del", "p-del", {"id": "p-del", "base64": _b64(b"soft-deleted-bytes")}),
            ("conv-failed", "p-fail", {"id": "p-fail", "storage_id": "obj-fail"}),
            ("conv-purged-orphan", "p-orphan", {"id": "p-orphan", "storage_id": "obj-orphan"}),
        ],
        deleted_markers=set(),
    )
    monkeypatch.setattr(database_client, "db", fake_db)
    monkeypatch.setattr(database_client, "get_firestore_client", lambda: fake_db)
    monkeypatch.setattr(conversations_db, "db", fake_db)
    monkeypatch.setattr(conversations_db, "prepare_conversation_for_read", lambda data, _uid: data)
    monkeypatch.setattr(conversations_db, "prepare_photo_for_read", lambda data, _uid: data)
    monkeypatch.setattr(
        conversations_db.conversation_markers,
        "deleted_ids",
        lambda _uid, ids, **_kwargs: {cid for cid in ids if cid in fake_db._deleted_markers},
    )

    monkeypatch.setattr(data_export, "get_user_profile", MagicMock(return_value={"uid": UID}))
    monkeypatch.setattr(
        data_export,
        "MemoryService",
        MagicMock(return_value=MagicMock(iter_portability_export_memories=MagicMock(return_value=iter([])))),
    )
    monkeypatch.setattr(data_export, "get_people", MagicMock(return_value=[]))
    monkeypatch.setattr(data_export, "iter_all_action_items", MagicMock(return_value=[]))
    monkeypatch.setattr(data_export, "export_plugin_user_state", MagicMock(return_value={}))
    monkeypatch.setattr(data_export, "_iter_user_subcollection", MagicMock(return_value=iter([])))
    monkeypatch.setattr(data_export, "_iter_user_nested_subcollection", MagicMock(return_value=iter([])))
    monkeypatch.setattr(data_export, "_list_user_collections", lambda _uid: [])
    monkeypatch.setattr(data_export, "_iter_user_child_collections", lambda *_args, **_kwargs: iter(()))
    monkeypatch.setattr(data_export.chat_db, "iter_all_messages", MagicMock(return_value=iter([])))

    download = MagicMock(side_effect=AssertionError("excluded photo storage must not be downloaded"))
    monkeypatch.setattr(data_export, "download_frame_request_pixels", download)

    payload = _export_json(streaming)

    assert [c["id"] for c in payload["conversations"]] == ["conv-live"]
    assert payload["conversation_photo_manifest"] == [
        {
            "conversation_id": "conv-live",
            "photo_id": "p-live",
            "content_type": None,
            "created_at": None,
            "storage_id": None,
            "bytes_available": True,
            "bytes_base64": _b64(b"live-bytes"),
        }
    ]
    download.assert_not_called()
