"""A conversation deleted while its screen frames are judged leaves no bytes behind.

The adjudication route reads the conversation, then waits seconds on the privacy judge.
A DELETE that lands in that window sweeps the conversation's frames and deletes the
parent; nothing that runs afterwards may leave JPEGs that no doc points at, or recreate
the parent as a marker-only stub.
"""

import contextlib
import hashlib
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from database.legal_holds import DestructiveOperationInProgress
from models.screen_frame import ScreenFrameGround, ScreenFrameJudgement
from utils.screen_frames import approval as approval_mod
from utils.screen_frames import enforcement as enforcement_mod
from utils.screen_frames import writer as writer_mod
from utils.screen_frames.approval import build_approval_claims, mint_approval
from utils.screen_frames.enforcement import NewPersistedFrame
from utils.screen_frames.environment import LEGACY_SCREEN_FRAMES_BUCKET
from utils.screen_frames.writer import ScreenFrameWriteError, write_screen_frame

UID = "user-1"
CONVERSATION_ID = "conv-1"
CONTENT = b"canonical-jpeg-bytes"


def _token():
    claims = build_approval_claims(
        uid=UID,
        purpose="meeting_note_v1",
        subject_id=CONVERSATION_ID,
        canonical_sha256=hashlib.sha256(CONTENT).hexdigest(),
        model="gemini-2.5-flash-lite",
        policy_version="meeting_note_privacy.v1",
        prompt_version="meeting_note_frame_judge.v1",
        retention="with_subject",
        judgement=ScreenFrameJudgement(
            outcome="approved_clean",
            reject_reason=None,
            caption="a code editor",
            labels=["code"],
            source_badge="code",
            banner_suitability=0.6,
        ),
    )
    return mint_approval(claims)


@pytest.fixture
def writer(monkeypatch):
    storage, redis, conversations = MagicMock(), MagicMock(), MagicMock()
    redis.try_consume_screen_frame_jti.return_value = True
    conversations.get_conversation_raw_snapshot.return_value = {"id": CONVERSATION_ID}
    conversations.is_soft_deleted.side_effect = lambda doc: bool(doc.get("deleted"))
    tombstoned = {"value": False}
    monkeypatch.setattr(writer_mod, "storage", storage)
    monkeypatch.setattr(writer_mod, "redis_db", redis)
    monkeypatch.setattr(writer_mod, "conversations_db", conversations)
    monkeypatch.setattr(writer_mod.conversation_tombstones, "is_deleted", lambda *_: tombstoned["value"])
    monkeypatch.setattr(writer_mod, "external_write_fence", lambda _uid: contextlib.nullcontext())
    monkeypatch.delenv("SCREEN_FRAME_KMS_KEY", raising=False)
    monkeypatch.setenv("SCREEN_FRAME_SIGNING_SECRET", "test-secret")
    approval_mod.reset_signer_cache()
    yield storage, redis, conversations, tombstoned
    approval_mod.reset_signer_cache()


def _refused(reason):
    with pytest.raises(ScreenFrameWriteError) as exc_info:
        write_screen_frame(_token(), jpeg_bytes=CONTENT, thumbnail_jpeg_bytes=b"thumb")
    assert str(exc_info.value) == reason


def test_a_deleted_parent_writes_no_bytes_and_keeps_the_jti(writer):
    storage, redis, conversations, _ = writer
    conversations.get_conversation_raw_snapshot.return_value = None

    _refused("conversation_gone")

    storage.upload_screen_frame_blobs.assert_not_called()
    redis.try_consume_screen_frame_jti.assert_not_called()


def test_a_soft_deleted_parent_writes_no_bytes(writer):
    storage, redis, conversations, _ = writer
    conversations.get_conversation_raw_snapshot.return_value = {"id": CONVERSATION_ID, "deleted": True}

    _refused("conversation_gone")

    storage.upload_screen_frame_blobs.assert_not_called()
    redis.try_consume_screen_frame_jti.assert_not_called()


def test_a_tombstoned_conversation_writes_no_bytes(writer):
    storage, redis, _, tombstoned = writer
    tombstoned["value"] = True

    _refused("conversation_gone")

    storage.upload_screen_frame_blobs.assert_not_called()
    redis.try_consume_screen_frame_jti.assert_not_called()


def test_an_account_being_wiped_writes_no_bytes(writer, monkeypatch):
    storage, redis, _, _ = writer

    @contextlib.contextmanager
    def blocked(_uid):
        raise DestructiveOperationInProgress("external data write blocked by account deletion")
        yield  # pragma: no cover

    monkeypatch.setattr(writer_mod, "external_write_fence", blocked)

    _refused("write_blocked")

    storage.upload_screen_frame_blobs.assert_not_called()
    redis.try_consume_screen_frame_jti.assert_not_called()


def _frame(frame_id, offset):
    return NewPersistedFrame(
        frame_id=frame_id,
        captured_at=datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=offset),
        caption="c",
        labels=[],
        source_badge=None,
        banner_suitability=0.6,
        width=800,
        height=600,
        canonical_sha256="a" * 64,
        ground=ScreenFrameGround(stops=["#111111", "#222222"], is_neutral=True),
    )


def test_a_refused_persist_removes_the_new_bytes_and_skips_the_revision(monkeypatch):
    monkeypatch.setenv("BUCKET_SCREEN_FRAMES", LEGACY_SCREEN_FRAMES_BUCKET)
    fake_db, store, storage = MagicMock(), MagicMock(), MagicMock()
    fake_db.get_conversation_screen_frames.return_value = []
    store.persist_screen_frame_docs.return_value = False
    storage.configured_screen_frames_bucket.return_value = LEGACY_SCREEN_FRAMES_BUCKET
    monkeypatch.setattr(enforcement_mod, "screen_frames_db", fake_db)
    monkeypatch.setattr(enforcement_mod, "screen_frame_store", store)
    monkeypatch.setattr(enforcement_mod, "storage", storage)

    committed = enforcement_mod.persist_enforced_frames(UID, CONVERSATION_ID, 7, [_frame("a", 1), _frame("b", 2)])

    assert committed is False
    deleted = [call.args for call in storage.delete_screen_frame_blobs.call_args_list]
    assert deleted == [(UID, CONVERSATION_ID, "a"), (UID, CONVERSATION_ID, "b")]
    fake_db.bump_conversation_screen_frames_revision.assert_not_called()
    store.delete_screen_frame.assert_not_called()
