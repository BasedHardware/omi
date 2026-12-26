"""Tests for Limitless import idempotency (deterministic conversation IDs).

Re-importing the same Limitless export must not create duplicate conversations,
and must not clobber edits a user made to a previously-imported conversation.
This is achieved by deriving each conversation's Firestore document ID
deterministically from (uid, lifelog start-time) and skipping lifelogs that are
already stored ("first import wins").
"""

import asyncio
import io
import threading
from concurrent.futures import ThreadPoolExecutor
import uuid as uuid_lib
from datetime import datetime, timedelta, timezone
from zipfile import ZipFile
from unittest.mock import MagicMock

import pytest
from google.cloud.exceptions import NotFound as BlobNotFound

from database.conversation_effect_fence import AccountUnavailable
from database.document_ids import document_id_from_seed
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils.imports import limitless
from utils.notification_dispatch import (
    NotificationDispatchOutcome,
    NotificationDispatchStatus,
    NotificationDispatcher,
    NotificationKind,
)

_REAL_CONDITIONAL_JOB_UPDATE = limitless.import_jobs_db.update_import_job_unless_cancelled
_REAL_SETTLE_CANCELLATION = limitless.import_jobs_db.settle_import_job_cancellation
_REAL_GET_JOB = limitless.import_jobs_db.get_import_job

UID = "user-abc"
FN_A = "2025-10-08_07h00m25s_Morning-standup.md"
FN_B = "2025-10-09_09h15m00s_Design-review.md"


class _FakeConversationStore:
    """In-memory stand-in for Firestore's atomic create-if-absent (document.create())."""

    def __init__(self):
        self.docs = {}
        self.owners = {}
        self.fail_ids = set()

    def reset(self):
        self.docs = {}
        self.owners = {}
        self.fail_ids = set()

    def persist_imported_conversation(self, uid, data):
        cid = data["id"]
        if cid in self.fail_ids:
            raise RuntimeError("simulated firestore error")
        if cid in self.docs:
            return False
        self.docs[cid] = data
        self.owners[cid] = uid
        return True

    def find_legacy_limitless_conversation_id(self, uid, started_at):
        for cid, data in self.docs.items():
            if self.owners.get(cid) != uid:
                continue
            if data.get("source") in ("limitless",) and data.get("started_at") == started_at:
                return cid
        return None


@pytest.fixture
def store(monkeypatch):
    fake = _FakeConversationStore()
    monkeypatch.setattr(
        limitless.lifecycle_service,
        "persist_imported_conversation",
        fake.persist_imported_conversation,
    )
    monkeypatch.setattr(
        limitless,
        "find_legacy_limitless_conversation_id",
        fake.find_legacy_limitless_conversation_id,
    )
    monkeypatch.setattr(limitless.import_jobs_db, "create_import_job", MagicMock())
    monkeypatch.setattr(limitless.import_jobs_db, "update_import_job", MagicMock())
    monkeypatch.setattr(limitless.import_jobs_db, "get_import_job", MagicMock(return_value={'status': 'processing'}))

    # Existing parser/idempotency cases exercise the worker against conditional job writes.
    def conditional(job_id, fields, **kwargs):
        current = limitless.import_jobs_db.get_import_job(job_id)
        if current is None or current.get('status') == 'cancelled':
            return False
        limitless.import_jobs_db.update_import_job(job_id, fields)
        return True

    monkeypatch.setattr(limitless.import_jobs_db, "update_import_job_unless_cancelled", conditional)
    monkeypatch.setattr(limitless.import_jobs_db, "settle_import_job_cancellation", MagicMock())
    monkeypatch.setattr(
        limitless,
        "dispatch_notification",
        MagicMock(return_value=NotificationDispatchOutcome(NotificationDispatchStatus.DISPATCHED)),
    )
    return fake


def _lifelog_md(first_line_text: str = "Hello team, let's begin.", start_ms: int = 1000) -> str:
    return (
        "# Morning Standup\n\n"
        "## Summary\n\n"
        "### Key point\n\n"
        f"> [1](#startMs={start_ms}&endMs={start_ms + 4000}): {first_line_text}\n"
        f"> [2](#startMs={start_ms + 4000}&endMs={start_ms + 8000}): Sounds good to me.\n"
    )


def _zip_bytes(files: dict) -> bytes:
    buf = io.BytesIO()
    with ZipFile(buf, "w") as zf:
        for path, content in files.items():
            zf.writestr(path, content)
    return buf.getvalue()


def _run_import(tmp_path, zip_data: bytes, uid: str = UID, job_id: str = "job-1"):
    zip_path = tmp_path / "export.zip"
    zip_path.write_bytes(zip_data)
    limitless.process_limitless_import(job_id, uid, str(zip_path))


def test_conversation_id_is_deterministic_and_timestamp_keyed():
    id1 = limitless.conversation_id_for_lifelog(UID, FN_A)
    id2 = limitless.conversation_id_for_lifelog(UID, FN_A)

    assert id1 == id2, "same (uid, filename) must yield the same ID"
    uuid_lib.UUID(id1)

    retitled = "2025-10-08_07h00m25s_Completely-different-title.md"
    assert limitless.conversation_id_for_lifelog(UID, retitled) == id1

    assert limitless.conversation_id_for_lifelog(UID, FN_B) != id1
    assert limitless.conversation_id_for_lifelog("user-xyz", FN_A) != id1

    started_at, _slug = limitless.parse_lifelog_filename(FN_A)
    assert started_at is not None
    assert id1 == document_id_from_seed(f"{limitless.LIMITLESS_IMPORT_ID_NAMESPACE}:{UID}:{started_at.isoformat()}")


def test_unparseable_filename_falls_back_to_full_path():
    a = limitless.conversation_id_for_lifelog(UID, "no-timestamp.md")
    b = limitless.conversation_id_for_lifelog(UID, "no-timestamp.md")
    c = limitless.conversation_id_for_lifelog(UID, "other-no-timestamp.md")
    assert a == b and a != c
    d = limitless.conversation_id_for_lifelog(UID, "a/lifelogs/note.md")
    e = limitless.conversation_id_for_lifelog(UID, "b/lifelogs/note.md")
    assert d != e


def test_unparseable_filename_uses_recovered_startms_before_path():
    started_at = datetime.fromtimestamp(1.0, tz=timezone.utc)
    wrapped = limitless.conversation_id_for_lifelog(UID, "export/lifelogs/note.md", started_at=started_at)
    nested = limitless.conversation_id_for_lifelog(UID, "lifelogs/note.md", started_at=started_at)
    path_only = limitless.conversation_id_for_lifelog(UID, "lifelogs/note.md")

    assert wrapped == nested
    assert wrapped != path_only
    assert wrapped == document_id_from_seed(f"{limitless.LIMITLESS_IMPORT_ID_NAMESPACE}:{UID}:{started_at.isoformat()}")


def test_reimport_same_export_creates_no_duplicates(tmp_path, store):
    zip_data = _zip_bytes({f"lifelogs/{FN_A}": _lifelog_md(), f"lifelogs/{FN_B}": _lifelog_md("Design review.")})

    _run_import(tmp_path, zip_data)
    after_first = dict(store.docs)
    _run_import(tmp_path, zip_data)

    assert len(after_first) == 2, "both lifelogs imported on first run"
    assert set(store.docs) == set(after_first), "re-import must not add or change document IDs"


def test_completed_import_stays_completed_when_push_delivery_fails(tmp_path, store, monkeypatch, caplog):
    """A transport outage must not turn a committed import into a failed job."""
    send = MagicMock(side_effect=RuntimeError('push transport unavailable'))
    monkeypatch.setattr(limitless, 'dispatch_notification', NotificationDispatcher(sync_delivery=send).dispatch)

    _run_import(tmp_path, _zip_bytes({f"lifelogs/{FN_A}": _lifelog_md()}))

    assert len(store.docs) == 1
    updates = limitless.import_jobs_db.update_import_job.call_args_list
    assert updates[-1].args[1]['status'] == 'completed'
    assert send.call_count == 1
    assert 'Limitless import notification not delivered' in caplog.text


def test_import_notifications_keep_client_payload_and_kind(tmp_path, store):
    _run_import(tmp_path, _zip_bytes({f"lifelogs/{FN_A}": _lifelog_md()}))

    intent = limitless.dispatch_notification.call_args.args[0]
    assert intent.kind == NotificationKind.IMPORT_JOB
    assert intent.source == 'limitless_import'
    assert intent.user_id == UID
    assert intent.title == 'Limitless Import Complete! 🎉'
    assert intent.body == 'Successfully imported 1 conversations from your Limitless data.'
    assert intent.data == {
        'type': 'import_complete',
        'job_id': 'job-1',
        'conversations_created': '1',
        'conversations_skipped': '0',
    }


def test_failed_import_keeps_failure_when_push_delivery_fails(tmp_path, store, monkeypatch):
    store.fail_ids.add(limitless.conversation_id_for_lifelog(UID, FN_A))
    send = MagicMock(side_effect=RuntimeError('push transport unavailable'))
    monkeypatch.setattr(limitless, 'dispatch_notification', NotificationDispatcher(sync_delivery=send).dispatch)

    _run_import(tmp_path, _zip_bytes({f"lifelogs/{FN_A}": _lifelog_md()}))

    updates = limitless.import_jobs_db.update_import_job.call_args_list
    assert updates[-1].args[1]['status'] == 'failed'
    assert send.call_count == 1
    assert send.call_args.args[1] == 'Limitless Import Failed'
    assert send.call_args.args[2] == (
        f'All files failed to process. First error: Error processing lifelogs/{FN_A}: simulated firestore error'
    )
    assert send.call_args.args[3] == {'type': 'import_failed', 'job_id': 'job-1'}


def test_dispatcher_exception_cannot_rewrite_completed_import(tmp_path, store, monkeypatch):
    monkeypatch.setattr(limitless, 'dispatch_notification', MagicMock(side_effect=RuntimeError('unexpected')))

    _run_import(tmp_path, _zip_bytes({f"lifelogs/{FN_A}": _lifelog_md()}))

    updates = limitless.import_jobs_db.update_import_job.call_args_list
    assert updates[-1].args[1]['status'] == 'completed'


def test_zero_token_delivery_is_observable_without_failing_import(tmp_path, store, monkeypatch, caplog):
    monkeypatch.setattr(
        limitless, 'dispatch_notification', NotificationDispatcher(sync_delivery=lambda *_args: 0).dispatch
    )

    _run_import(tmp_path, _zip_bytes({f"lifelogs/{FN_A}": _lifelog_md()}))

    updates = limitless.import_jobs_db.update_import_job.call_args_list
    assert updates[-1].args[1]['status'] == 'completed'
    assert 'delivered=0' in caplog.text


def test_skipped_lifelog_log_does_not_include_title_slug(tmp_path, store, caplog):
    zip_data = _zip_bytes({f"lifelogs/{FN_A}": _lifelog_md()})
    _run_import(tmp_path, zip_data)
    with caplog.at_level("INFO"):
        _run_import(tmp_path, zip_data)

    skip_logs = [rec.message for rec in caplog.records if "Skipped already-imported" in rec.message]
    assert skip_logs, "re-import should log that the lifelog was skipped"
    assert all("Morning-standup" not in message and FN_A not in message for message in skip_logs)


def test_reimport_preserves_user_edits(tmp_path, store):
    zip_data = _zip_bytes({f"lifelogs/{FN_A}": _lifelog_md()})

    _run_import(tmp_path, zip_data)
    (conv_id,) = list(store.docs)
    store.docs[conv_id]["structured"]["title"] = "My edited title"

    _run_import(tmp_path, zip_data)

    assert len(store.docs) == 1, "no duplicate created"
    assert store.docs[conv_id]["structured"]["title"] == "My edited title", "edit must survive re-import"


def test_distinct_lifelogs_get_distinct_ids(tmp_path, store):
    zip_data = _zip_bytes({f"lifelogs/{FN_A}": _lifelog_md(), f"lifelogs/{FN_B}": _lifelog_md("Design review.")})

    _run_import(tmp_path, zip_data)

    assert len(store.docs) == 2, "two different lifelogs must map to two different IDs"


# Start of a real AppleDouble header (magic, version, "Mac OS X" filler, entry table); not UTF-8.
APPLEDOUBLE = (
    b"\x00\x05\x16\x07\x00\x02\x00\x00Mac OS X        \x00\x02\x00\x00\x00\x09\x00\x00\x00\x32\x00\x00\x0e\xb0"
)


def test_macos_archive_metadata_is_not_imported_as_lifelogs(tmp_path, store):
    """A ZIP re-compressed in Finder carries __MACOSX/ and ._ AppleDouble entries beside the lifelogs."""
    zip_data = _zip_bytes(
        {
            f"lifelogs/{FN_A}": _lifelog_md(),
            f"lifelogs/{FN_B}": _lifelog_md("Design review."),
            "__MACOSX/": b"",
            "__MACOSX/lifelogs/": b"",
            f"__MACOSX/lifelogs/._{FN_A}": APPLEDOUBLE,
            f"__MACOSX/lifelogs/._{FN_B}": APPLEDOUBLE,
            f"lifelogs/._{FN_A}": APPLEDOUBLE,
        }
    )

    _run_import(tmp_path, zip_data)

    assert len(store.docs) == 2
    updates = [call.args[1] for call in limitless.import_jobs_db.update_import_job.call_args_list]
    assert {'total_files': 2} in updates, "metadata entries must not count as lifelog files"
    final = updates[-1]
    assert final['status'] == 'completed'
    assert final['error'] is None, "metadata entries must not be reported as failed files"
    assert (final['conversations_created'], final['conversations_skipped']) == (2, 0)
    intent = limitless.dispatch_notification.call_args.args[0]
    assert intent.body == 'Successfully imported 2 conversations from your Limitless data.'


def test_retitled_lifelog_is_deduped_across_imports(tmp_path, store):
    original = "2025-10-08_07h00m25s_Morning-standup.md"
    retitled = "2025-10-08_07h00m25s_Daily-sync.md"

    _run_import(tmp_path, _zip_bytes({f"lifelogs/{original}": _lifelog_md()}))
    _run_import(tmp_path, _zip_bytes({f"lifelogs/{retitled}": _lifelog_md()}))

    assert len(store.docs) == 1, "re-titled re-export of the same lifelog must dedupe"


def test_duplicate_basename_in_archive_does_not_overwrite(tmp_path, store):
    zip_data = _zip_bytes(
        {
            f"a/lifelogs/{FN_A}": _lifelog_md("FIRST occurrence content."),
            f"b/lifelogs/{FN_A}": _lifelog_md("SECOND occurrence content."),
        }
    )

    _run_import(tmp_path, zip_data)

    assert len(store.docs) == 1, "same-identity entries collapse to one conversation"
    (conv_id,) = list(store.docs)
    assert store.docs[conv_id]["transcript_segments"][0]["text"] == "FIRST occurrence content."


def test_nested_unparseable_basenames_do_not_collide(tmp_path, store):
    zip_data = _zip_bytes(
        {
            "a/lifelogs/note.md": _lifelog_md("Folder A content.", start_ms=1000),
            "b/lifelogs/note.md": _lifelog_md("Folder B content.", start_ms=2000),
        }
    )

    _run_import(tmp_path, zip_data)

    assert len(store.docs) == 2, "same basename in different folders must not be deduped when startMs differs"


def test_wrapper_prefixed_unparseable_lifelogs_share_recovered_startms(tmp_path, store):
    _run_import(tmp_path, _zip_bytes({"lifelogs/note.md": _lifelog_md()}), job_id="job-1")
    _run_import(tmp_path, _zip_bytes({"export/lifelogs/note.md": _lifelog_md()}), job_id="job-2")

    assert len(store.docs) == 1, "same recovered startMs must dedupe across ZIP wrapper prefixes"


def test_persisted_id_is_deterministic_not_random(tmp_path, store):
    _run_import(tmp_path, _zip_bytes({f"lifelogs/{FN_A}": _lifelog_md()}))

    assert list(store.docs) == [limitless.conversation_id_for_lifelog(UID, FN_A)]


def test_different_users_do_not_collide(tmp_path, store):
    _run_import(tmp_path, _zip_bytes({f"lifelogs/{FN_A}": _lifelog_md()}), uid="user-a", job_id="job-a")
    _run_import(tmp_path, _zip_bytes({f"lifelogs/{FN_A}": _lifelog_md()}), uid="user-b", job_id="job-b")

    assert len(store.docs) == 2, "same export imported by two users must not share conversation IDs"


def test_find_legacy_limitless_matches_source_and_started_at(monkeypatch):
    started_at = datetime(2025, 10, 8, 7, 0, 25, tzinfo=timezone.utc)
    captured = {}

    def fake_get_conversations(uid, **kwargs):
        captured.update(kwargs)
        captured["uid"] = uid
        return [
            {"id": "omi-row", "source": "omi", "started_at": started_at},
            {"id": "legacy-uuid", "source": "limitless", "started_at": started_at},
        ]

    monkeypatch.setattr(limitless.conversations_db, "get_conversations", fake_get_conversations)

    assert limitless.find_legacy_limitless_conversation_id(UID, started_at) == "legacy-uuid"
    assert captured["uid"] == UID
    assert captured["date_field"] == "started_at"
    assert captured["start_date"] == started_at
    assert captured["end_date"] == started_at
    assert captured["include_discarded"] is True


def test_reimport_skips_legacy_uuid_row_with_same_started_at(tmp_path, store):
    started_at, _slug = limitless.parse_lifelog_filename(FN_A)
    legacy_id = str(uuid_lib.uuid4())
    store.docs[legacy_id] = {
        "id": legacy_id,
        "started_at": started_at,
        "source": "limitless",
        "structured": {"title": "legacy import"},
    }
    store.owners[legacy_id] = UID

    _run_import(tmp_path, _zip_bytes({f"lifelogs/{FN_A}": _lifelog_md()}))

    deterministic_id = limitless.conversation_id_for_lifelog(UID, FN_A)
    assert list(store.docs) == [legacy_id]
    assert deterministic_id not in store.docs
    assert store.docs[legacy_id]["structured"]["title"] == "legacy import"


def test_legacy_row_with_different_started_at_does_not_block_import(tmp_path, store):
    other_id = str(uuid_lib.uuid4())
    store.docs[other_id] = {
        "id": other_id,
        "started_at": datetime(2000, 1, 1, tzinfo=timezone.utc),
        "source": "limitless",
    }
    store.owners[other_id] = UID

    _run_import(tmp_path, _zip_bytes({f"lifelogs/{FN_A}": _lifelog_md()}))

    assert limitless.conversation_id_for_lifelog(UID, FN_A) in store.docs
    assert len(store.docs) == 2


def test_create_error_is_isolated_per_file(tmp_path, store):
    store.fail_ids.add(limitless.conversation_id_for_lifelog(UID, FN_A))

    _run_import(tmp_path, _zip_bytes({f"lifelogs/{FN_A}": _lifelog_md(), f"lifelogs/{FN_B}": _lifelog_md("ok")}))

    assert list(store.docs) == [limitless.conversation_id_for_lifelog(UID, FN_B)]


def test_retry_after_partial_failure_creates_only_missing(tmp_path, store):
    store.fail_ids.add(limitless.conversation_id_for_lifelog(UID, FN_A))
    zip_data = _zip_bytes({f"lifelogs/{FN_A}": _lifelog_md(), f"lifelogs/{FN_B}": _lifelog_md("ok")})

    _run_import(tmp_path, zip_data)
    assert list(store.docs) == [limitless.conversation_id_for_lifelog(UID, FN_B)]

    store.fail_ids.clear()
    _run_import(tmp_path, zip_data)

    assert set(store.docs) == {
        limitless.conversation_id_for_lifelog(UID, FN_A),
        limitless.conversation_id_for_lifelog(UID, FN_B),
    }
    assert store.docs[limitless.conversation_id_for_lifelog(UID, FN_B)]["transcript_segments"][0]["text"] == "ok"


def test_macos_archive_metadata_is_not_counted_or_imported(tmp_path, store):
    zip_data = _zip_bytes(
        {
            f"lifelogs/{FN_A}": _lifelog_md(),
            f"__MACOSX/lifelogs/._{FN_A}": "\x00\x05\x16\x07not utf-8 appledouble bytes",
            f"lifelogs/._{FN_A}": "\x00\x05\x16\x07not utf-8 appledouble bytes",
        }
    )

    _run_import(tmp_path, zip_data)

    assert len(store.docs) == 1, "only the real lifelog should be imported"
    updates = limitless.import_jobs_db.update_import_job.call_args_list
    total_files_updates = [u.args[1]['total_files'] for u in updates if 'total_files' in u.args[1]]
    assert total_files_updates == [1], "macOS metadata entries must not inflate total_files"
    assert updates[-1].args[1]['status'] == 'completed'


def test_cancelling_an_import_stops_the_worker(store, monkeypatch, tmp_path):
    lifelogs = {
        f"lifelogs/2025-10-{day:02d}_07h00m00s_Standup.md": _lifelog_md(start_ms=1000 + day) for day in range(1, 26)
    }
    calls = {'n': 0}

    def _job(_job_id):
        # Processing at first, cancelled by the user right after it starts.
        calls['n'] += 1
        return {'status': 'processing' if calls['n'] == 1 else 'cancelled'}

    monkeypatch.setattr(limitless.import_jobs_db, "get_import_job", _job)

    _run_import(tmp_path, _zip_bytes(lifelogs))

    assert len(store.docs) < len(lifelogs), "the worker kept importing after the cancel"


@pytest.mark.parametrize('cancel_at', ['pending', 'first-file', 'before-completion', 'failure'])
def test_limitless_cancel_is_final_and_acknowledges_only_after_worker_stops(store, monkeypatch, tmp_path, cancel_at):
    client = StrictFirestore()
    ref = client.collection('import_jobs').document('job-1')
    ref.create({'status': 'pending'})
    monkeypatch.setattr(limitless.import_jobs_db, 'db', client)
    monkeypatch.setattr(limitless.import_jobs_db, 'get_import_job', _REAL_GET_JOB)
    monkeypatch.setattr(limitless.import_jobs_db, 'settle_import_job_cancellation', _REAL_SETTLE_CANCELLATION)

    def cancel():
        assert limitless.import_jobs_db.cancel_import_job_if_active('job-1', firestore_client=client)

    if cancel_at == 'pending':
        cancel()
    persist = store.persist_imported_conversation

    def save(uid, data):
        if cancel_at in ('first-file', 'failure'):
            cancel()
            assert ref.get().to_dict()['cancellation_pending'] is True
        if cancel_at == 'failure':
            raise RuntimeError('save unavailable')
        return persist(uid, data)

    monkeypatch.setattr(limitless.lifecycle_service, 'persist_imported_conversation', save)

    def conditional(job_id, fields, **kwargs):
        if cancel_at == 'before-completion' and fields.get('status') in ('completed', 'failed'):
            cancel()
        return _REAL_CONDITIONAL_JOB_UPDATE(job_id, fields, **kwargs)

    monkeypatch.setattr(limitless.import_jobs_db, 'update_import_job_unless_cancelled', conditional)
    _run_import(tmp_path, _zip_bytes({f'lifelogs/2026-10-0{i}_10h00m00s_Call.md': _lifelog_md() for i in range(1, 4)}))
    state = ref.get().to_dict()
    assert state['status'] == 'cancelled'
    assert state['cancellation_pending'] is False
    expected = {'pending': 0, 'first-file': 1, 'before-completion': 3, 'failure': 0}[cancel_at]
    assert len(store.docs) == expected
    assert state.get('conversations_created', 0) == expected
    assert state.get('processed_files', 0) == (1 if cancel_at == 'failure' else expected)
    limitless.dispatch_notification.assert_not_called()
    assert not (tmp_path / 'export.zip').exists()


@pytest.mark.parametrize('cancel_active', [False, True])
def test_limitless_rejected_duplicate_preserves_active_workers_zip(store, monkeypatch, tmp_path, cancel_active):
    client = StrictFirestore()
    ref = client.collection('import_jobs').document('job-1')
    ref.create({'status': 'pending'})
    monkeypatch.setattr(limitless.import_jobs_db, 'db', client)
    monkeypatch.setattr(limitless.import_jobs_db, 'get_import_job', _REAL_GET_JOB)
    monkeypatch.setattr(limitless.import_jobs_db, 'update_import_job_unless_cancelled', _REAL_CONDITIONAL_JOB_UPDATE)
    monkeypatch.setattr(limitless.import_jobs_db, 'settle_import_job_cancellation', _REAL_SETTLE_CANCELLATION)
    entered, release = threading.Event(), threading.Event()
    original_zip = limitless.ZipFile

    def before_open(*args, **kwargs):
        entered.set()
        release.wait(5)
        return original_zip(*args, **kwargs)

    monkeypatch.setattr(limitless, 'ZipFile', before_open)
    path = tmp_path / 'active.zip'
    path.write_bytes(_zip_bytes({f'lifelogs/{FN_A}': _lifelog_md()}))
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(limitless.process_limitless_import, 'job-1', UID, str(path))
        try:
            assert entered.wait(3)
            owner = ref.get().to_dict()['worker_id']
            if cancel_active:
                assert limitless.import_jobs_db.cancel_import_job_if_active('job-1', firestore_client=client)
            limitless.process_limitless_import('job-1', UID, str(path))
            assert path.exists()
            assert ref.get().to_dict()['worker_id'] == owner
        finally:
            release.set()
        first.result(timeout=3)
    assert not path.exists()
    assert ref.get().to_dict()['status'] == ('cancelled' if cancel_active else 'completed')
    assert len(store.docs) == (0 if cancel_active else 1)


def _setup_chunk_store(monkeypatch, tmp_path, zip_bytes: bytes, initial_doc: dict):
    client = StrictFirestore()
    job_id = initial_doc['id']
    ref = client.collection('import_jobs').document(job_id)
    ref.create(initial_doc)
    monkeypatch.setattr(limitless, 'TEMP_DIR', str(tmp_path / 'tmp'))
    monkeypatch.setattr(limitless.import_jobs_db, 'db', client)
    monkeypatch.setattr(limitless.import_jobs_db, 'get_import_job', _REAL_GET_JOB)
    monkeypatch.setattr(limitless.import_jobs_db, 'update_import_job_unless_cancelled', _REAL_CONDITIONAL_JOB_UPDATE)
    monkeypatch.setattr(limitless.import_jobs_db, 'settle_import_job_cancellation', _REAL_SETTLE_CANCELLATION)

    gcs_blobs = {}
    if initial_doc.get('upload_bucket') and initial_doc.get('upload_blob'):
        gcs_blobs[(initial_doc['upload_bucket'], initial_doc['upload_blob'])] = zip_bytes

    def fake_download(bucket, blob, local_path):
        key = (bucket, blob)
        if key not in gcs_blobs:
            raise BlobNotFound('missing')
        with open(local_path, 'wb') as f:
            f.write(gcs_blobs[key])

    deleted_gcs = []

    def fake_delete(bucket, blob):
        deleted_gcs.append((bucket, blob))
        gcs_blobs.pop((bucket, blob), None)

    monkeypatch.setattr(limitless.storage, 'download_import_archive', fake_download)
    monkeypatch.setattr(limitless.storage, 'delete_import_archive', fake_delete)
    return client, ref, gcs_blobs, deleted_gcs


def test_resumable_chunked_limitless_import_across_chunks_and_gcs_cleanup(store, monkeypatch, tmp_path):
    files = {
        f'lifelogs/2025-10-{day:02d}_07h00m00s_Call-{day}.md': _lifelog_md(f'Line {day}', start_ms=1000 * day)
        for day in range(1, 6)
    }
    zip_data = _zip_bytes(files)
    initial_doc = {
        'id': 'job-chunk-1',
        'uid': UID,
        'status': 'pending',
        'source_type': 'limitless',
        'language_code': 'en',
        'upload_bucket': 'syncing-local',
        'upload_blob': f'imports/{UID}/job-chunk-1.zip',
        'cursor_index': 0,
        'processed_files': 0,
        'conversations_created': 0,
        'conversations_skipped': 0,
        'error_count': 0,
        'first_error': None,
        'created_at': datetime.now(timezone.utc).isoformat(),
    }
    client, ref, gcs_blobs, deleted_gcs = _setup_chunk_store(monkeypatch, tmp_path, zip_data, initial_doc)
    enqueued = []
    monkeypatch.setattr(
        limitless.cloud_tasks,
        'enqueue_limitless_import_task',
        lambda job_id, cursor_index: enqueued.append((job_id, cursor_index)) or True,
    )

    res1 = asyncio.run(limitless.run_limitless_import_chunk('job-chunk-1', max_files=2, firestore_client=client))
    assert res1['status'] == 'chunk_enqueued'
    assert res1['cursor_index'] == 2
    assert enqueued == [('job-chunk-1', 2)]
    assert len(store.docs) == 2
    # GCS archive retained while chunks remain; local temp file cleaned up
    assert ('syncing-local', f'imports/{UID}/job-chunk-1.zip') in gcs_blobs
    assert deleted_gcs == []
    assert not (tmp_path / 'tmp' / 'job-chunk-1.zip').exists()

    res2 = asyncio.run(limitless.run_limitless_import_chunk('job-chunk-1', max_files=2, firestore_client=client))
    assert res2['status'] == 'chunk_enqueued'
    assert res2['cursor_index'] == 4
    assert enqueued == [('job-chunk-1', 2), ('job-chunk-1', 4)]
    assert len(store.docs) == 4

    res3 = asyncio.run(limitless.run_limitless_import_chunk('job-chunk-1', max_files=2, firestore_client=client))
    assert res3['status'] == 'completed'
    assert res3['cursor_index'] == 5
    assert len(store.docs) == 5
    # Terminal status deletes GCS archive and local temp file
    assert deleted_gcs == [('syncing-local', f'imports/{UID}/job-chunk-1.zip')]
    assert not gcs_blobs
    final_state = ref.get().to_dict()
    assert final_state['status'] == 'completed'
    assert final_state['processed_files'] == 5
    assert final_state['conversations_created'] == 5
    assert final_state.get('heartbeat_at') is not None


def test_an_import_stops_without_a_notice_once_the_account_is_being_erased(store, monkeypatch, tmp_path):
    zip_data = _zip_bytes({f'lifelogs/{FN_A}': _lifelog_md(), f'lifelogs/{FN_B}': _lifelog_md('Design review.')})
    blob = ('syncing-local', f'imports/{UID}/job-erased.zip')
    job = {'id': 'job-erased', 'uid': UID, 'status': 'pending', 'upload_bucket': blob[0], 'upload_blob': blob[1]}
    client, _ref, _blobs, deleted_gcs = _setup_chunk_store(monkeypatch, tmp_path, zip_data, job)
    save = MagicMock(side_effect=AccountUnavailable('erasing'))
    monkeypatch.setattr(limitless.lifecycle_service, 'persist_imported_conversation', save)

    result = asyncio.run(limitless.run_limitless_import_chunk('job-erased', firestore_client=client))

    assert result == {'status': 'cancelled'}
    assert save.call_count == 1, 'the second lifelog is not tried'
    assert deleted_gcs == [blob], 'nothing resumes the job, so its archive goes too'
    limitless.dispatch_notification.assert_not_called()


def test_chunked_import_lease_takeover_after_crash_and_unexpired_lease_skip(store, monkeypatch, tmp_path):
    files = {
        f'lifelogs/2025-10-{day:02d}_07h00m00s_Call-{day}.md': _lifelog_md(f'Line {day}', start_ms=1000 * day)
        for day in range(1, 5)
    }
    zip_data = _zip_bytes(files)
    # Seed first 2 files as already persisted before crash
    for p in sorted(files)[:2]:
        cid = limitless.conversation_id_for_lifelog(UID, p)
        store.docs[cid] = {'id': cid}

    past = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
    future = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
    crashed_doc = {
        'id': 'job-crash-1',
        'uid': UID,
        'status': 'processing',
        'source_type': 'limitless',
        'language_code': 'en',
        'worker_id': 'dead-worker',
        'started_at': past,
        'heartbeat_at': past,
        'lease_expires_at': future,
        'upload_bucket': 'syncing-local',
        'upload_blob': f'imports/{UID}/job-crash-1.zip',
        'cursor_index': 2,
        'processed_files': 2,
        'conversations_created': 2,
        'conversations_skipped': 0,
        'error_count': 0,
        'first_error': None,
        'created_at': past,
    }
    client, ref, _, deleted_gcs = _setup_chunk_store(monkeypatch, tmp_path, zip_data, crashed_doc)

    # Unexpired lease protects active worker
    skipped = asyncio.run(limitless.run_limitless_import_chunk('job-crash-1', max_files=10, firestore_client=client))
    assert skipped == {'status': 'skipped'}
    assert len(store.docs) == 2

    # Once lease expires, takeover succeeds and finishes remaining 2 files without re-creating 0..1
    assert limitless.import_jobs_db.update_import_job_unless_cancelled('job-crash-1', {'lease_expires_at': past})
    resumed = asyncio.run(limitless.run_limitless_import_chunk('job-crash-1', max_files=10, firestore_client=client))
    assert resumed['status'] == 'completed'
    assert resumed['processed_files'] == 4
    assert resumed['conversations_created'] == 4
    assert len(store.docs) == 4
    state = ref.get().to_dict()
    assert state['worker_id'] != 'dead-worker'
    assert state['started_at'] == past
    assert deleted_gcs == [('syncing-local', f'imports/{UID}/job-crash-1.zip')]


def test_chunked_import_missing_gcs_archive_fails_permanently(store, monkeypatch, tmp_path):
    initial_doc = {
        'id': 'job-missing-1',
        'uid': UID,
        'status': 'pending',
        'source_type': 'limitless',
        'upload_bucket': 'syncing-local',
        'upload_blob': f'imports/{UID}/missing.zip',
        'cursor_index': 0,
        'created_at': datetime.now(timezone.utc).isoformat(),
    }
    client, ref, gcs_blobs, _ = _setup_chunk_store(monkeypatch, tmp_path, b'', initial_doc)
    gcs_blobs.clear()

    res = asyncio.run(limitless.run_limitless_import_chunk('job-missing-1', firestore_client=client))
    assert res['status'] == 'failed'
    state = ref.get().to_dict()
    assert state['status'] == 'failed'
    assert state['error'] == limitless.ARCHIVE_MISSING_ERROR


def test_inline_background_import_settles_on_cancelled_error(store, monkeypatch, tmp_path):
    zip_data = _zip_bytes({f'lifelogs/{FN_A}': _lifelog_md()})
    zip_path = tmp_path / 'job-inline-1.zip'
    zip_path.write_bytes(zip_data)
    initial_doc = {
        'id': 'job-inline-1',
        'uid': UID,
        'status': 'pending',
        'source_type': 'limitless',
        'created_at': datetime.now(timezone.utc).isoformat(),
    }
    client, ref, _, _ = _setup_chunk_store(monkeypatch, tmp_path, zip_data, initial_doc)

    def raise_cancel(*_args, **_kwargs):
        raise asyncio.CancelledError()

    monkeypatch.setattr(limitless, '_import_single_lifelog', raise_cancel)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            limitless.run_limitless_import_background('job-inline-1', UID, str(zip_path), firestore_client=client)
        )

    state = ref.get().to_dict()
    assert state['status'] == 'failed'
    assert state['error'] == limitless.import_jobs_db.STALE_IMPORT_JOB_ERROR
    assert not zip_path.exists()


def test_chunked_import_transient_download_error_releases_lease_for_immediate_retry(store, monkeypatch, tmp_path):
    zip_data = _zip_bytes({f'lifelogs/{FN_A}': _lifelog_md()})
    initial_doc = {
        'id': 'job-transient-dl',
        'uid': UID,
        'status': 'pending',
        'source_type': 'limitless',
        'language_code': 'en',
        'upload_bucket': 'syncing-local',
        'upload_blob': f'imports/{UID}/job-transient-dl.zip',
        'cursor_index': 0,
        'created_at': datetime.now(timezone.utc).isoformat(),
    }
    client, ref, _, deleted_gcs = _setup_chunk_store(monkeypatch, tmp_path, zip_data, initial_doc)

    real_download = limitless.storage.download_import_archive
    attempts = {'n': 0}

    def flaky_download(bucket, blob, local_path):
        attempts['n'] += 1
        if attempts['n'] == 1:
            raise ConnectionError('transient gcs glitch')
        return real_download(bucket, blob, local_path)

    monkeypatch.setattr(limitless.storage, 'download_import_archive', flaky_download)

    with pytest.raises(limitless.LimitlessTransientError):
        asyncio.run(limitless.run_limitless_import_chunk('job-transient-dl', firestore_client=client))

    # Lease must be expired immediately so Cloud Tasks retry does not skip for 300s
    mid = ref.get().to_dict()
    assert mid['status'] == 'processing'
    assert deleted_gcs == []
    assert limitless.import_jobs_db.parse_job_timestamp(mid['lease_expires_at']) <= datetime.now(timezone.utc)

    res = asyncio.run(limitless.run_limitless_import_chunk('job-transient-dl', firestore_client=client))
    assert res['status'] == 'completed'
    assert res['conversations_created'] == 1
    assert deleted_gcs == [('syncing-local', f'imports/{UID}/job-transient-dl.zip')]


def test_chunked_import_cancelled_error_releases_lease_for_immediate_retry(store, monkeypatch, tmp_path):
    zip_data = _zip_bytes({f'lifelogs/{FN_A}': _lifelog_md()})
    initial_doc = {
        'id': 'job-chunk-cancel',
        'uid': UID,
        'status': 'pending',
        'source_type': 'limitless',
        'language_code': 'en',
        'upload_bucket': 'syncing-local',
        'upload_blob': f'imports/{UID}/job-chunk-cancel.zip',
        'cursor_index': 0,
        'created_at': datetime.now(timezone.utc).isoformat(),
    }
    client, ref, _, deleted_gcs = _setup_chunk_store(monkeypatch, tmp_path, zip_data, initial_doc)

    real_import = limitless._import_single_lifelog
    hit = {'first': True}

    def cancel_once(*args, **kwargs):
        if hit['first']:
            hit['first'] = False
            raise asyncio.CancelledError()
        return real_import(*args, **kwargs)

    monkeypatch.setattr(limitless, '_import_single_lifelog', cancel_once)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(limitless.run_limitless_import_chunk('job-chunk-cancel', firestore_client=client))

    mid = ref.get().to_dict()
    assert mid['status'] == 'processing'
    assert deleted_gcs == []
    assert limitless.import_jobs_db.parse_job_timestamp(mid['lease_expires_at']) <= datetime.now(timezone.utc)

    res = asyncio.run(limitless.run_limitless_import_chunk('job-chunk-cancel', firestore_client=client))
    assert res['status'] == 'completed'
    assert res['conversations_created'] == 1
    assert deleted_gcs == [('syncing-local', f'imports/{UID}/job-chunk-cancel.zip')]


def test_stale_worker_failure_after_lease_takeover_keeps_gcs_archive(store, monkeypatch, tmp_path):
    zip_data = _zip_bytes({f'lifelogs/{FN_A}': _lifelog_md()})
    initial_doc = {
        'id': 'job-stale-w1',
        'uid': UID,
        'status': 'pending',
        'source_type': 'limitless',
        'language_code': 'en',
        'upload_bucket': 'syncing-local',
        'upload_blob': f'imports/{UID}/job-stale-w1.zip',
        'cursor_index': 0,
        'created_at': datetime.now(timezone.utc).isoformat(),
    }
    client, ref, _, deleted_gcs = _setup_chunk_store(monkeypatch, tmp_path, zip_data, initial_doc)

    def simulate_takeover_then_boom(*_args, **_kwargs):
        # Simulate Worker 2 taking over the lease while Worker 1 was stalled
        assert limitless.import_jobs_db.update_import_job_unless_cancelled(
            'job-stale-w1', {'worker_id': 'worker-2-active'}
        )
        raise RuntimeError('stale worker exploded')

    monkeypatch.setattr(limitless, '_open_limitless_archive', simulate_takeover_then_boom)

    res = asyncio.run(limitless.run_limitless_import_chunk('job-stale-w1', firestore_client=client))
    assert res['status'] == 'failed'
    state = ref.get().to_dict()
    # Worker 2's job state and GCS archive must remain untouched
    assert state['status'] == 'processing'
    assert state['worker_id'] == 'worker-2-active'
    assert deleted_gcs == []


def test_chunked_import_cancel_between_chunks_and_mid_chunk_settles_and_deletes_gcs(store, monkeypatch, tmp_path):
    zip_data = _zip_bytes(
        {
            f'lifelogs/{FN_A}': _lifelog_md(start_ms=1000),
            f'lifelogs/{FN_B}': _lifelog_md(start_ms=2000),
        }
    )
    # 1. Cancel between chunks (after chunk 1 handed off with expired lease)
    between_doc = {
        'id': 'job-cancel-between',
        'uid': UID,
        'status': 'pending',
        'source_type': 'limitless',
        'language_code': 'en',
        'upload_bucket': 'syncing-local',
        'upload_blob': f'imports/{UID}/job-cancel-between.zip',
        'cursor_index': 0,
        'created_at': datetime.now(timezone.utc).isoformat(),
    }
    client1, ref1, _, deleted_gcs1 = _setup_chunk_store(monkeypatch, tmp_path, zip_data, between_doc)
    enqueued = []
    monkeypatch.setattr(
        limitless.cloud_tasks, 'enqueue_limitless_import_task', lambda jid, c: enqueued.append((jid, c))
    )

    r1 = asyncio.run(limitless.run_limitless_import_chunk('job-cancel-between', max_files=1, firestore_client=client1))
    assert r1['status'] == 'chunk_enqueued'
    assert deleted_gcs1 == []

    assert limitless.import_jobs_db.cancel_import_job_if_active('job-cancel-between', firestore_client=client1)
    assert ref1.get().to_dict()['cancellation_pending'] is True

    r2 = asyncio.run(limitless.run_limitless_import_chunk('job-cancel-between', max_files=1, firestore_client=client1))
    assert r2 == {'status': 'cancelled'}
    state1 = ref1.get().to_dict()
    assert state1['status'] == 'cancelled'
    assert state1['cancellation_pending'] is False
    assert deleted_gcs1 == [('syncing-local', f'imports/{UID}/job-cancel-between.zip')]

    # 2. Cancel mid-chunk settles cancellation_pending=False and deletes GCS archive
    mid_doc = {
        'id': 'job-cancel-mid',
        'uid': UID,
        'status': 'pending',
        'source_type': 'limitless',
        'language_code': 'en',
        'upload_bucket': 'syncing-local',
        'upload_blob': f'imports/{UID}/job-cancel-mid.zip',
        'cursor_index': 0,
        'created_at': datetime.now(timezone.utc).isoformat(),
    }
    client2, ref2, _, deleted_gcs2 = _setup_chunk_store(monkeypatch, tmp_path, zip_data, mid_doc)
    real_import = limitless._import_single_lifelog

    def cancel_after_first(*args, **kwargs):
        out = real_import(*args, **kwargs)
        limitless.import_jobs_db.cancel_import_job_if_active('job-cancel-mid', firestore_client=client2)
        return out

    monkeypatch.setattr(limitless, '_import_single_lifelog', cancel_after_first)
    monkeypatch.setattr(limitless, '_job_cancelled', lambda jid: ref2.get().to_dict().get('status') == 'cancelled')

    rmid = asyncio.run(limitless.run_limitless_import_chunk('job-cancel-mid', max_files=1, firestore_client=client2))
    assert rmid == {'status': 'cancelled'}
    state2 = ref2.get().to_dict()
    assert state2['status'] == 'cancelled'
    assert state2['cancellation_pending'] is False
    assert deleted_gcs2 == [('syncing-local', f'imports/{UID}/job-cancel-mid.zip')]
