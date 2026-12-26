"""Import-job lifecycle: POST /v1/import/jobs/{job_id}/cancel and DELETE /v1/import/jobs/{job_id}.

A user can start, list, and get the status of import jobs, but there was no way to cancel a stuck
or running import or remove a finished one. cancel handles the in-progress states (pending/
processing -> cancelled); delete handles the terminal states (completed/failed/cancelled). Both
mirror the existing ownership pattern (404 unknown, 403 wrong owner). The worker skips its final
status write when the job was cancelled mid-run, so a cancel sticks.

Test isolation: routers.imports imports cleanly (tests/conftest.py sets the env, stubs tiktoken,
and blocks network), so the module is imported normally and the db helpers are patched.
"""

import asyncio
import io
import os
from contextlib import nullcontext

os.environ.setdefault("ENCRYPTION_SECRET", "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv")
os.environ.setdefault("OPENAI_API_KEY", "sk-test")

from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from google.api_core.exceptions import NotFound, ServiceUnavailable

import database.conversations as conversations_db
from models.import_job import ImportJob, ImportJobStatus, ImportSourceType
from routers import imports as imports_mod
from utils import cloud_tasks
from utils.multipart import IMPORT_MAX_PART_SIZE, MULTIPART_OVERHEAD_BYTES
from tests.unit._account_gate import answered
from database.legal_holds import LegalHoldActive

UID = "u1"


def _job(status, uid=UID, job_id="j1"):
    return {
        "id": job_id,
        "uid": uid,
        "status": status,
        "total_files": 3,
        "processed_files": 3,
        "conversations_created": 2,
        "created_at": "2026-01-01T00:00:00",
        "error": None,
    }


class TestCancelImportJob:
    # The status check and the cancel write happen in one transaction
    # (cancel_import_job_if_active), so the route only maps its answer.
    @pytest.mark.parametrize("status", ["pending", "processing"])
    def test_cancel_in_progress(self, status):
        with patch.object(
            imports_mod.import_jobs_db,
            "get_import_job",
            side_effect=[
                _job(status),
                {**_job("cancelled"), "cancellation_pending": status == "processing", "conversations_created": 4},
            ],
        ), patch.object(imports_mod.import_jobs_db, "cancel_import_job_if_active", return_value=True) as cancel:
            resp = imports_mod.cancel_import_job("j1", uid=UID)
        assert resp.status == ImportJobStatus.cancelled
        assert resp.cancellation_pending == (status == "processing")
        assert resp.conversations_created == 4
        cancel.assert_called_once_with("j1")

    @pytest.mark.parametrize("status", ["completed", "failed", "cancelled"])
    def test_cancel_terminal_is_409(self, status):
        with patch.object(imports_mod.import_jobs_db, "get_import_job", return_value=_job(status)), patch.object(
            imports_mod.import_jobs_db, "cancel_import_job_if_active", return_value=False
        ):
            with pytest.raises(HTTPException) as ei:
                imports_mod.cancel_import_job("j1", uid=UID)
        assert ei.value.status_code == 409

    def test_cancel_of_a_job_deleted_meanwhile_is_404(self):
        with patch.object(
            imports_mod.import_jobs_db, "get_import_job", side_effect=[_job("pending"), None]
        ), patch.object(imports_mod.import_jobs_db, "cancel_import_job_if_active", return_value=False):
            with pytest.raises(HTTPException) as ei:
                imports_mod.cancel_import_job("j1", uid=UID)
        assert ei.value.status_code == 404

    def test_cancel_missing_is_404(self):
        with patch.object(imports_mod.import_jobs_db, "get_import_job", return_value=None):
            with pytest.raises(HTTPException) as ei:
                imports_mod.cancel_import_job("j1", uid=UID)
        assert ei.value.status_code == 404

    def test_cancel_wrong_owner_is_403(self):
        with patch.object(imports_mod.import_jobs_db, "get_import_job", return_value=_job("pending", uid="other")):
            with pytest.raises(HTTPException) as ei:
                imports_mod.cancel_import_job("j1", uid=UID)
        assert ei.value.status_code == 403


class TestDeleteImportJob:
    @pytest.mark.parametrize("status", ["completed", "failed", "cancelled"])
    def test_delete_terminal_ok(self, status):
        with patch.object(imports_mod.import_jobs_db, "get_import_job", return_value=_job(status)), patch.object(
            imports_mod.import_jobs_db, "delete_import_job"
        ) as dele:
            result = imports_mod.delete_import_job("j1", uid=UID)
        assert result == {"status": "ok", "job_id": "j1"}
        dele.assert_called_once_with("j1")

    @pytest.mark.parametrize("status", ["pending", "processing"])
    def test_delete_in_progress_is_409(self, status):
        with patch.object(imports_mod.import_jobs_db, "get_import_job", return_value=_job(status)), patch.object(
            imports_mod.import_jobs_db, "delete_import_job"
        ) as dele:
            with pytest.raises(HTTPException) as ei:
                imports_mod.delete_import_job("j1", uid=UID)
        assert ei.value.status_code == 409
        dele.assert_not_called()

    def test_delete_missing_is_404(self):
        with patch.object(imports_mod.import_jobs_db, "get_import_job", return_value=None):
            with pytest.raises(HTTPException) as ei:
                imports_mod.delete_import_job("j1", uid=UID)
        assert ei.value.status_code == 404

    def test_delete_wrong_owner_is_403(self):
        with patch.object(imports_mod.import_jobs_db, "get_import_job", return_value=_job("completed", uid="other")):
            with pytest.raises(HTTPException) as ei:
                imports_mod.delete_import_job("j1", uid=UID)
        assert ei.value.status_code == 403


class _FakeDocRef:
    def __init__(self, store, doc_id):
        self._store = store
        self.id = doc_id


class _FakeSnapshot:
    def __init__(self, doc_id, data, ref):
        self.id = doc_id
        self._data = data
        self.reference = ref
        self.exists = data is not None

    def to_dict(self):
        return dict(self._data) if self._data is not None else None


class _FakeWriteBatch:
    def __init__(self, store):
        self._store = store
        self._deletes = []

    def delete(self, ref):
        self._deletes.append(ref.id)

    def commit(self):
        self._store.batch_commit_sizes.append(len(self._deletes))
        for cid in self._deletes:
            self._store.docs.pop(cid, None)
        self._deletes.clear()


class _FakeConversationsQuery:
    def __init__(self, store, filters):
        self._store = store
        self._filters = list(filters)

    def where(self, *, filter):
        return _FakeConversationsQuery(self._store, [*self._filters, filter])

    def select(self, fields):
        raise AssertionError("Selective delete must not combine .select() with .where()")

    def stream(self):
        self._store.recorded_filters.append(list(self._filters))
        results = []
        for cid, data in list(self._store.docs.items()):
            matched = True
            for flt in self._filters:
                if flt.op_string == '==' and data.get(flt.field_path) != flt.value:
                    matched = False
                    break
            if matched:
                results.append(_FakeSnapshot(cid, data, _FakeDocRef(self._store, cid)))
        return results


class _FakeConversationsCollection:
    def __init__(self, store):
        self._store = store

    def where(self, *, filter):
        return _FakeConversationsQuery(self._store, [filter])


class _FakeUserDoc:
    def __init__(self, store):
        self._store = store

    def collection(self, name):
        assert name == 'conversations'
        return _FakeConversationsCollection(self._store)

    def update(self, fields):
        if self._store.owner is None:
            raise NotFound('no owner row')
        self._store.owner.update(fields)
        self._store.docs_left_at_owner_write.append(len(self._store.docs))


class _FakeUsersCollection:
    def __init__(self, store):
        self._store = store

    def document(self, uid):
        self._store.queried_uids.append(uid)
        return _FakeUserDoc(self._store)


class _FakeFirestoreForSelectiveDelete:
    def __init__(self, docs):
        self.docs = dict(docs)
        self.recorded_filters = []
        self.batch_commit_sizes = []
        self.queried_uids = []
        self.owner = {}
        self.docs_left_at_owner_write = []

    def collection(self, name):
        assert name == 'users'
        return _FakeUsersCollection(self)

    def batch(self):
        return _FakeWriteBatch(self)


class TestSelectiveDeleteLimitlessConversations:
    def test_selective_delete_preserves_pendant_syncs_and_non_limitless_imports(self, monkeypatch):
        docs = {
            "imp-1": {"id": "imp-1", "imported": True, "source": "limitless", "folder_id": "f1"},
            "imp-2": {"id": "imp-2", "imported": True, "source": "limitless", "folder_id": "f1"},
            "imp-3": {"id": "imp-3", "imported": True, "source": "limitless", "folder_id": "f2"},
            # Live Limitless pendant syncs (never touch!)
            "sync-false": {"id": "sync-false", "imported": False, "source": "limitless"},
            "sync-none": {"id": "sync-none", "imported": None, "source": "limitless"},
            "sync-missing": {"id": "sync-missing", "source": "limitless"},
            # Other importers (never touch!)
            "plaud-imp": {"id": "plaud-imp", "imported": True, "source": "plaud"},
            # Sync-merged donor redirect (never touch!)
            "donor": {"id": "donor", "imported": True, "source": "limitless", "sync_merged_into": "live-1"},
        }
        fake_db = _FakeFirestoreForSelectiveDelete(docs)
        folder_refreshes = []
        invalidated = []
        tombstoned = []

        monkeypatch.setattr(
            conversations_db.folders_db,
            "update_folder_conversation_count",
            lambda uid, fid, firestore_client=None: folder_refreshes.append((uid, fid)) or 0,
        )
        monkeypatch.setattr(conversations_db, "invalidate_people_stats_cache", lambda uid: invalidated.append(uid))
        monkeypatch.setattr(
            "database.conversation_tombstones.record_deletion",
            lambda *a, **k: tombstoned.append((a, k)),
        )

        before = datetime.now(timezone.utc)
        result = conversations_db.delete_imported_limitless_conversations(UID, firestore_client=fake_db, batch_size=2)

        assert result["deleted_count"] == 3
        assert set(result["batch_deleted_ids"]) == {"imp-1", "imp-2", "imp-3"}
        assert result["full_deleted_ids"] == []
        # Remaining docs untouched
        assert set(fake_db.docs) == {"sync-false", "sync-none", "sync-missing", "plaud-imp", "donor"}
        # Single-field index filter only
        assert len(fake_db.recorded_filters) == 1
        flt = fake_db.recorded_filters[0][0]
        assert (flt.field_path, flt.op_string, flt.value) == ("imported", "==", True)
        # Batched in chunks of batch_size=2 (2 + 1)
        assert fake_db.batch_commit_sizes == [2, 1]
        # Refreshed once per unique folder_id and invalidated people stats once
        assert folder_refreshes == [(UID, "f1"), (UID, "f2")]
        assert invalidated == [UID]
        # No deleted_conversations tombstones written
        assert tombstoned == []
        # The owner's row says so instead, before the first row goes
        assert set(fake_db.owner) == {conversations_db.LIMITLESS_IMPORTS_DELETED_AT}
        assert before <= fake_db.owner[conversations_db.LIMITLESS_IMPORTS_DELETED_AT] <= datetime.now(timezone.utc)
        assert fake_db.docs_left_at_owner_write == [len(docs)]

    def test_owner_row_stays_as_it_is_when_nothing_was_imported(self):
        fake_db = _FakeFirestoreForSelectiveDelete({"live": {"id": "live", "source": "limitless"}})

        result = conversations_db.delete_imported_limitless_conversations(UID, firestore_client=fake_db)

        assert result["deleted_count"] == 0
        assert fake_db.owner == {}

    def test_missing_owner_row_is_not_created_and_does_not_stop_the_deletion(self, monkeypatch):
        fake_db = _FakeFirestoreForSelectiveDelete({"imp": {"id": "imp", "imported": True, "source": "limitless"}})
        fake_db.owner = None
        monkeypatch.setattr(conversations_db, "invalidate_people_stats_cache", lambda uid: None)

        result = conversations_db.delete_imported_limitless_conversations(UID, firestore_client=fake_db)

        assert result["deleted_ids"] == ["imp"]
        assert fake_db.docs == {}
        assert fake_db.owner is None

    @pytest.mark.parametrize('fails', [False, True])
    def test_owner_row_is_dated_before_the_first_full_delete(self, monkeypatch, fails):
        """These rows get no tombstone either, and a deletion that stops half way must still leave its date."""
        docs = {
            cid: {"id": cid, "imported": True, "source": "limitless", "has_transcript_corrections": True}
            for cid in ("a", "b")
        }
        fake_db = _FakeFirestoreForSelectiveDelete(docs)
        dated = []

        def full_delete(_uid, cid):
            dated.append(conversations_db.LIMITLESS_IMPORTS_DELETED_AT in fake_db.owner)
            if fails and len(dated) == 2:
                raise ServiceUnavailable("later")

        monkeypatch.setattr(conversations_db, "delete_conversation", full_delete)
        monkeypatch.setattr(conversations_db, "invalidate_people_stats_cache", lambda uid: None)

        with pytest.raises(ServiceUnavailable) if fails else nullcontext():
            conversations_db.delete_imported_limitless_conversations(UID, firestore_client=fake_db)

        assert dated == [True, True]
        assert conversations_db.LIMITLESS_IMPORTS_DELETED_AT in fake_db.owner

    def test_failed_owner_write_leaves_the_imports_in_place(self, monkeypatch):
        fake_db = _FakeFirestoreForSelectiveDelete({"imp": {"id": "imp", "imported": True, "source": "limitless"}})
        monkeypatch.setattr(_FakeUserDoc, "update", MagicMock(side_effect=ServiceUnavailable("later")))

        with pytest.raises(ServiceUnavailable):
            conversations_db.delete_imported_limitless_conversations(UID, firestore_client=fake_db)

        assert set(fake_db.docs) == {"imp"}

    @pytest.mark.parametrize(
        "lineage_fields",
        [
            {"has_photos": True},
            {"sync_batch_session_id": "sess-1"},
            {"sync_merged_from": ["donor-1"]},
            {"audio_files": [{"id": "af-1"}]},
            {"transcript_parts_present": True},
            {"transcript_segments": {"format": "omi_transcript_parts_v1", "parts": ["a"]}},
            {"transcript_segments": {"key": "spaces/u1/transcript/c1/abc", "bucket": "lake"}},
            {"_v3_staged_multipart": {"parts": ["a"]}},
            {"_v3_prior_multipart": {"parts": ["a"]}},
        ],
    )
    def test_lineage_or_offloaded_docs_delegate_to_full_delete_conversation(self, monkeypatch, lineage_fields):
        docs = {
            "rich-1": {"id": "rich-1", "imported": True, "source": "limitless", **lineage_fields},
            "light-1": {"id": "light-1", "imported": True, "source": "limitless"},
        }
        fake_db = _FakeFirestoreForSelectiveDelete(docs)
        full_deleted = []
        monkeypatch.setattr(conversations_db, "delete_conversation", lambda uid, cid: full_deleted.append((uid, cid)))
        monkeypatch.setattr(conversations_db, "invalidate_people_stats_cache", lambda uid: None)

        result = conversations_db.delete_imported_limitless_conversations(UID, firestore_client=fake_db)

        assert full_deleted == [(UID, "rich-1")]
        assert result["full_deleted_ids"] == ["rich-1"]
        assert result["batch_deleted_ids"] == ["light-1"]
        assert "light-1" not in fake_db.docs

    def test_route_enforces_legal_hold_and_gate_busy_409(self, monkeypatch):
        monkeypatch.setattr(imports_mod, "assert_account_deletion_permitted", MagicMock())
        monkeypatch.setattr(
            imports_mod,
            "destructive_operation_gate",
            MagicMock(side_effect=LegalHoldActive("hold active")),
        )

        error = answered(
            "DELETE",
            "/v1/import/limitless/conversations",
            lambda: asyncio.run(imports_mod.delete_limitless_conversations(uid=UID)),
        )
        assert error.status_code == 409
        assert error.detail == "account_gate_busy"

    def test_route_runs_inline_cleanup_for_small_deletes(self, monkeypatch):
        monkeypatch.setattr(imports_mod, "assert_account_deletion_permitted", MagicMock())
        gate_cm = MagicMock()
        gate_cm.__enter__ = MagicMock(return_value=None)
        gate_cm.__exit__ = MagicMock(return_value=False)
        monkeypatch.setattr(imports_mod, "destructive_operation_gate", MagicMock(return_value=gate_cm))
        monkeypatch.setattr(
            imports_mod.conversations_db,
            "delete_imported_limitless_conversations",
            lambda uid: {
                "deleted_count": 2,
                "deleted_ids": ["c1", "c2"],
                "batch_deleted_ids": ["c1"],
                "full_deleted_ids": ["c2"],
            },
        )
        vec_batch = MagicMock()
        chunk_vec = MagicMock()
        ts_del = MagicMock()
        monkeypatch.setattr(imports_mod.vector_db, "delete_conversation_vectors_batch", vec_batch)
        monkeypatch.setattr(imports_mod.vector_db, "delete_transcript_chunk_vectors", chunk_vec)
        monkeypatch.setattr(imports_mod, "delete_conversation_index_doc", ts_del)

        result = asyncio.run(imports_mod.delete_limitless_conversations(uid=UID))

        assert result == {"deleted_count": 2, "message": "Successfully deleted 2 Limitless conversations"}
        vec_batch.assert_called_once_with(UID, ["c1", "c2"])
        assert [c.args for c in chunk_vec.call_args_list] == [(UID, "c1"), (UID, "c2")]
        ts_del.assert_called_once_with(UID, "c1")

    def test_route_offloads_large_cleanup_to_background_task(self, monkeypatch):
        ids = [f"c-{i}" for i in range(imports_mod.INLINE_POST_DELETE_CLEANUP_LIMIT + 5)]
        monkeypatch.setattr(imports_mod, "assert_account_deletion_permitted", MagicMock())
        gate_cm = MagicMock()
        gate_cm.__enter__ = MagicMock(return_value=None)
        gate_cm.__exit__ = MagicMock(return_value=False)
        monkeypatch.setattr(imports_mod, "destructive_operation_gate", MagicMock(return_value=gate_cm))
        monkeypatch.setattr(
            imports_mod.conversations_db,
            "delete_imported_limitless_conversations",
            lambda uid: {
                "deleted_count": len(ids),
                "deleted_ids": ids,
                "batch_deleted_ids": ids,
                "full_deleted_ids": [],
            },
        )
        started = []

        def fake_start(coro, *, name):
            started.append((coro, name))
            coro.close()

        monkeypatch.setattr(imports_mod, "start_background_task", fake_start)

        result = asyncio.run(imports_mod.delete_limitless_conversations(uid=UID))

        assert result["deleted_count"] == len(ids)
        assert len(started) == 1
        assert started[0][1] == f"limitless_delete_cleanup:{UID}"


class TestLimitlessUploadAndWorkerRoute:
    @pytest.fixture(autouse=True)
    def _isolate_upload_rate_limit(self, monkeypatch):
        monkeypatch.setattr(imports_mod.auth, "_enforce_rate_limit", MagicMock())

    def test_limitless_route_declares_single_file_multipart_limits(self):
        route = next(r for r in imports_mod.router.routes if getattr(r, "path", None) == "/v1/import/limitless")
        assert route.multipart_max_part_size == IMPORT_MAX_PART_SIZE
        assert (route.multipart_limits.max_files, route.multipart_limits.max_fields) == (1, 0)
        assert route.multipart_limits.max_body_size == IMPORT_MAX_PART_SIZE + MULTIPART_OVERHEAD_BYTES

    def test_upload_sanitizes_filename_stages_to_gcs_and_enqueues_task(self, tmp_path, monkeypatch):
        monkeypatch.setattr(imports_mod, "TEMP_DIR", str(tmp_path))
        job = ImportJob(id="job-lim-1", uid=UID, status=ImportJobStatus.pending, source_type=ImportSourceType.limitless)
        monkeypatch.setattr(imports_mod, "create_import_job", MagicMock(return_value=job))
        staged_calls = []

        def fake_upload(uid, job_id, local_path):
            staged_calls.append((uid, job_id, local_path, Path(local_path).read_bytes()))
            return ("syncing-local", f"imports/{uid}/{job_id}.zip")

        monkeypatch.setattr(imports_mod.storage, "upload_import_archive", fake_upload)
        monkeypatch.setattr(
            imports_mod.import_jobs_db, "update_import_job_unless_cancelled", MagicMock(return_value=True)
        )
        monkeypatch.setattr(imports_mod.cloud_tasks, "is_import_jobs_dispatch_configured", lambda: True)
        enqueued = []
        monkeypatch.setattr(
            imports_mod.cloud_tasks,
            "enqueue_limitless_import_task",
            lambda job_id, cursor_index: enqueued.append((job_id, cursor_index)) or True,
        )

        app = FastAPI()
        app.include_router(imports_mod.router)
        app.dependency_overrides[imports_mod.auth.get_current_user_uid] = lambda: UID
        client = TestClient(app)

        resp = client.post(
            "/v1/import/limitless?language=es",
            files={"file": ("../../evil/Export.ZIP", b"zip-payload")},
        )

        assert resp.status_code == 200
        assert resp.json()["job_id"] == "job-lim-1"
        assert len(staged_calls) == 1
        assert staged_calls[0][2] == os.path.join(str(tmp_path), "job-lim-1.zip")
        assert staged_calls[0][3] == b"zip-payload"
        assert enqueued == [("job-lim-1", 0)]
        # Request temp file discarded once Cloud Task is enqueued
        assert list(tmp_path.iterdir()) == []

    def test_upload_enqueue_failure_cleans_up_gcs_and_local_file_with_503(self, tmp_path, monkeypatch):
        monkeypatch.setattr(imports_mod, "TEMP_DIR", str(tmp_path))
        job = ImportJob(id="job-lim-2", uid=UID, status=ImportJobStatus.pending, source_type=ImportSourceType.limitless)
        monkeypatch.setattr(imports_mod, "create_import_job", MagicMock(return_value=job))
        monkeypatch.setattr(
            imports_mod.storage,
            "upload_import_archive",
            lambda uid, jid, p: ("syncing-local", f"imports/{uid}/{jid}.zip"),
        )
        deleted_gcs = []
        monkeypatch.setattr(imports_mod.storage, "delete_import_archive", lambda b, o: deleted_gcs.append((b, o)))
        job_updates = []
        monkeypatch.setattr(
            imports_mod.import_jobs_db,
            "update_import_job_unless_cancelled",
            lambda jid, fields, **kw: job_updates.append((jid, fields)) or True,
        )
        monkeypatch.setattr(imports_mod.cloud_tasks, "is_import_jobs_dispatch_configured", lambda: True)
        monkeypatch.setattr(
            imports_mod.cloud_tasks,
            "enqueue_limitless_import_task",
            MagicMock(side_effect=RuntimeError("tasks unavailable")),
        )

        app = FastAPI()
        app.include_router(imports_mod.router)
        app.dependency_overrides[imports_mod.auth.get_current_user_uid] = lambda: UID
        client = TestClient(app)

        resp = client.post("/v1/import/limitless", files={"file": ("export.zip", b"zip-bytes")})

        assert resp.status_code == 503
        assert list(tmp_path.iterdir()) == []
        assert deleted_gcs == [("syncing-local", f"imports/{UID}/job-lim-2.zip")]
        assert job_updates[-1][1]["status"] == "failed"

    def test_upload_without_cloud_tasks_queues_async_background_task(self, tmp_path, monkeypatch):
        monkeypatch.setattr(imports_mod, "TEMP_DIR", str(tmp_path))
        job = ImportJob(id="job-lim-3", uid=UID, status=ImportJobStatus.pending, source_type=ImportSourceType.limitless)
        monkeypatch.setattr(imports_mod, "create_import_job", MagicMock(return_value=job))
        monkeypatch.setattr(imports_mod.storage, "upload_import_archive", lambda *_a: None)
        monkeypatch.setattr(imports_mod.cloud_tasks, "is_import_jobs_dispatch_configured", lambda: False)
        started = []

        def fake_start(coro, *, name):
            started.append((coro, name))
            coro.close()

        monkeypatch.setattr(imports_mod, "start_background_task", fake_start)

        app = FastAPI()
        app.include_router(imports_mod.router)
        app.dependency_overrides[imports_mod.auth.get_current_user_uid] = lambda: UID
        client = TestClient(app)

        resp = client.post("/v1/import/limitless", files={"file": ("export.zip", b"zip-bytes")})

        assert resp.status_code == 200
        assert len(started) == 1
        assert started[0][1] == "limitless_import:job-lim-3"

    def test_worker_route_rejects_unauthenticated_and_runs_chunk_when_verified(self, monkeypatch):
        app = FastAPI()
        app.include_router(imports_mod.worker_router)
        client = TestClient(app)

        # Fail closed when OIDC env is unset
        unauth = client.post(cloud_tasks.IMPORT_JOBS_PATH, json={"job_id": "j1"})
        assert unauth.status_code == 403

        # Override OIDC dependency and verify valid + transient + malformed handling
        app.dependency_overrides[cloud_tasks.verify_import_jobs_cloud_tasks_oidc] = lambda: 0

        async def fake_chunk(job_id):
            if job_id == "transient":
                raise imports_mod.LimitlessTransientError("retry")
            return {"status": "completed", "job_id": job_id}

        monkeypatch.setattr(imports_mod, "run_limitless_import_chunk", fake_chunk)

        assert client.post(cloud_tasks.IMPORT_JOBS_PATH, json={}).json() == {"status": "malformed"}
        ok = client.post(cloud_tasks.IMPORT_JOBS_PATH, json={"job_id": "job-ok"})
        assert ok.status_code == 200
        assert ok.json() == {"status": "completed", "job_id": "job-ok"}
        retry = client.post(cloud_tasks.IMPORT_JOBS_PATH, json={"job_id": "transient"})
        assert retry.status_code == 409
        assert retry.json() == {"status": "retry", "reason": "dependency_warming"}


class TestLazyStaleJobReapingOnRead:
    def test_get_import_jobs_and_status_reap_only_stale_jobs_and_clean_gcs(self, monkeypatch):
        old = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
        fresh = datetime.now(timezone.utc).isoformat()
        stale_job = {
            "id": "stale-1",
            "uid": UID,
            "status": "processing",
            "created_at": old,
            "heartbeat_at": old,
            "upload_bucket": "syncing-local",
            "upload_blob": f"imports/{UID}/stale-1.zip",
        }
        healthy_job = {"id": "fresh-1", "uid": UID, "status": "processing", "created_at": fresh, "heartbeat_at": fresh}
        reaped_job = {
            **stale_job,
            "status": "failed",
            "error": imports_mod.import_jobs_db.STALE_IMPORT_JOB_ERROR,
            "cancellation_pending": False,
        }
        reap_calls = []
        deleted_gcs = []

        def fake_reap(job_id):
            reap_calls.append(job_id)
            return reaped_job

        monkeypatch.setattr(
            imports_mod.import_jobs_db, "get_import_jobs", lambda uid, limit=50: [stale_job, healthy_job]
        )
        monkeypatch.setattr(imports_mod.import_jobs_db, "get_import_job", lambda jid: stale_job)
        monkeypatch.setattr(imports_mod.import_jobs_db, "reap_stale_import_job_if_stale", fake_reap)
        monkeypatch.setattr(imports_mod.storage, "delete_import_archive", lambda b, o: deleted_gcs.append((b, o)))

        listed = imports_mod.get_import_jobs(uid=UID, limit=50)
        assert [(r.job_id, r.status) for r in listed] == [
            ("stale-1", ImportJobStatus.failed),
            ("fresh-1", ImportJobStatus.processing),
        ]
        # Only stale-1 triggered a transaction; healthy fresh-1 had zero extra Firestore calls
        assert reap_calls == ["stale-1"]
        assert deleted_gcs == [("syncing-local", f"imports/{UID}/stale-1.zip")]

        single = imports_mod.get_import_job_status("stale-1", uid=UID)
        assert single.status == ImportJobStatus.failed
        assert single.error == imports_mod.import_jobs_db.STALE_IMPORT_JOB_ERROR
        assert reap_calls == ["stale-1", "stale-1"]


class TestRound1ReviewRegressions:
    def test_selective_delete_routes_transcript_corrections_to_full_delete(self):
        from database import conversations as conversations_db

        assert conversations_db._requires_full_conversation_delete({"has_transcript_corrections": True}) is True
        assert conversations_db._requires_full_conversation_delete({"listen_batch_producer": "v3"}) is True
        assert conversations_db._requires_full_conversation_delete({"status": "processing"}) is True
        assert (
            conversations_db._requires_full_conversation_delete(
                {"source": "limitless", "imported": True, "status": "completed"}
            )
            is False
        )

    def test_import_limitless_cancelled_during_gcs_staging_cleans_up_without_enqueue(self, monkeypatch, tmp_path):
        zip_bytes = b"PK\x05\x06" + b"\x00" * 18
        fake_job = MagicMock(id="job-cancel-stage")
        deleted_gcs = []
        enqueued = []
        bg_started = []

        monkeypatch.setattr(imports_mod, "TEMP_DIR", str(tmp_path))
        monkeypatch.setattr(imports_mod, "create_import_job", lambda uid, st, language_code="en": fake_job)
        monkeypatch.setattr(
            imports_mod.storage,
            "upload_import_archive",
            lambda uid, jid, path: ("syncing-local", f"imports/{uid}/{jid}.zip"),
        )
        monkeypatch.setattr(
            imports_mod.import_jobs_db, "update_import_job_unless_cancelled", lambda jid, updates: False
        )
        monkeypatch.setattr(imports_mod.storage, "delete_import_archive", lambda b, o: deleted_gcs.append((b, o)))
        monkeypatch.setattr(imports_mod.cloud_tasks, "is_import_jobs_dispatch_configured", lambda: True)
        monkeypatch.setattr(
            imports_mod.cloud_tasks, "enqueue_limitless_import_task", lambda jid, c: enqueued.append((jid, c))
        )
        monkeypatch.setattr(imports_mod, "start_background_task", lambda coro, name="": bg_started.append(name))

        upload = imports_mod.UploadFile(filename="export.zip", file=io.BytesIO(zip_bytes))
        resp = asyncio.run(imports_mod.import_limitless_data(file=upload, language="en", uid=UID))

        assert resp.job_id == "job-cancel-stage"
        assert resp.status == ImportJobStatus.cancelled
        assert enqueued == []
        assert bg_started == []
        assert deleted_gcs == [("syncing-local", f"imports/{UID}/job-cancel-stage.zip")]
        assert not (tmp_path / "job-cancel-stage.zip").exists()
