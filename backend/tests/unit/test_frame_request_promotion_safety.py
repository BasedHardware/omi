from datetime import datetime, timedelta, timezone
from io import BytesIO
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException, UploadFile
from PIL import Image

from database.frame_requests import attach_frame_request_to_conversation
from database import frame_requests as frame_requests_db
from models.frame_request import FrameRequest, FrameRequestCleanupState, FrameRequestPromotion, FrameRequestState
from routers import frame_request_cleanup_tasks, frame_requests
from services import conversation_frame_evidence, frame_request_cleanup
from utils.retrieval import frame_request_authority


async def _allow(_uid: str, _generation: int, **_kwargs) -> None:
    return None


def _request(state: FrameRequestState) -> FrameRequest:
    now = datetime(2026, 8, 24, tzinfo=timezone.utc)
    return FrameRequest(
        request_id="frame-1",
        uid="user-1",
        device_id="desktop-1",
        account_generation=3,
        dedupe_key="opaque",
        conversation_id="conversation-1",
        screenshot_id="42",
        state=state,
        created_at=now,
        expires_at=now if state == FrameRequestState.attached else now.replace(day=25),
        storage_id="storage-1",
        byte_count=1024,
        content_type="image/jpeg",
        cleanup_state=(
            FrameRequestCleanupState.permanent
            if state == FrameRequestState.attached
            else FrameRequestCleanupState.pending
        ),
    )


@pytest.mark.asyncio
async def test_attached_retry_is_idempotent_and_never_cleans_permanent_evidence(monkeypatch):
    request = _request(FrameRequestState.attached)
    acknowledged = []
    monkeypatch.setattr(frame_requests, "_authorize", _allow)
    monkeypatch.setattr(frame_requests, "get_frame_request", lambda uid, request_id: request)
    monkeypatch.setattr(
        frame_requests,
        "acknowledge_frame_storage_cleanup",
        lambda uid, storage_id: acknowledged.append((uid, storage_id)),
    )
    monkeypatch.setattr(
        frame_requests,
        "delete_frame_request_pixels",
        lambda *args: pytest.fail("permanent pixels must not be deleted on retry"),
    )

    result = await frame_requests.promote_frame_request(
        "frame-1",
        FrameRequestPromotion(device_id="desktop-1", account_generation=3, conversation_id="conversation-1"),
        uid="user-1",
    )

    assert result.request.state == FrameRequestState.attached
    assert acknowledged == [("user-1", "storage-1")]


def test_image_decoder_accepts_only_bounded_jpeg_png_and_webp(monkeypatch):
    for image_format, content_type in (("JPEG", "image/jpeg"), ("PNG", "image/png"), ("WEBP", "image/webp")):
        payload = BytesIO()
        Image.new("RGB", (2, 2), color="white").save(payload, format=image_format)
        assert frame_requests._validated_image_content_type(payload.getvalue()) == content_type

    with pytest.raises(HTTPException) as invalid:
        frame_requests._validated_image_content_type(b"not-an-image")
    assert invalid.value.status_code == 415

    class OversizedImage:
        format = "PNG"
        size = (5001, 5001)

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def verify(self):
            return None

    monkeypatch.setattr(frame_requests.Image, "open", lambda *_args: OversizedImage())
    with pytest.raises(HTTPException) as oversized:
        frame_requests._validated_image_content_type(b"header")
    assert oversized.value.status_code == 413


@pytest.mark.asyncio
async def test_ambiguous_state_commit_leaves_object_retryable(monkeypatch):
    request = _request(FrameRequestState.uploaded)
    monkeypatch.setattr(frame_requests, "_authorize", _allow)
    monkeypatch.setattr(frame_requests, "get_frame_request", lambda uid, request_id: request)
    monkeypatch.setattr(frame_requests, "is_frame_request_cleanup_dispatch_configured", lambda: True)
    monkeypatch.setattr(frame_requests, "enqueue_frame_request_cleanup", lambda *_args: True)
    monkeypatch.setattr(
        frame_requests,
        "attach_frame_request_to_conversation",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("commit outcome unknown")),
    )
    monkeypatch.setattr(frame_requests, "reserve_frame_promotion_copy", lambda *args: True)
    monkeypatch.setattr(frame_requests, "reserve_frame_storage_cleanup", lambda *args: None)
    monkeypatch.setattr(frame_requests, "copy_frame_request_pixels_to_permanent", lambda *args: None)
    monkeypatch.setattr(
        frame_requests,
        "delete_frame_request_pixels",
        lambda *args: pytest.fail("ambiguous commit must not delete the object"),
    )

    with pytest.raises(RuntimeError, match="commit outcome unknown"):
        await frame_requests.promote_frame_request(
            "frame-1",
            FrameRequestPromotion(device_id="desktop-1", account_generation=3, conversation_id="conversation-1"),
            uid="user-1",
        )


@pytest.mark.asyncio
async def test_ambiguous_upload_commit_reconciles_without_deleting_object(monkeypatch):
    request = _request(FrameRequestState.uploaded)
    uploaded_storage_id = ""
    monkeypatch.setattr(frame_requests, "_authorize", _allow)
    monkeypatch.setattr(frame_requests, "upload_frame_request_pixels", lambda *args: None)

    async def run_blocking(_executor, function, *args, **kwargs):
        if function is frame_requests.upload_frame_request_pixels:
            nonlocal uploaded_storage_id
            uploaded_storage_id = args[1]
            return None
        if function is frame_requests.transition_frame_request:
            raise RuntimeError("commit outcome unknown")
        if function is frame_requests.reconcile_ambiguous_frame_upload:
            return request.model_copy(update={"storage_id": uploaded_storage_id})
        raise AssertionError(function)

    monkeypatch.setattr(frame_requests, "run_blocking", run_blocking)
    monkeypatch.setattr(
        frame_requests,
        "delete_frame_request_pixels",
        lambda *args: pytest.fail("ambiguous upload must not delete an object"),
    )

    image = BytesIO()
    Image.new("RGB", (2, 2), color="white").save(image, format="JPEG")
    image.seek(0)
    result = await frame_requests.upload_frame_request(
        "frame-1",
        device_id="desktop-1",
        account_generation=3,
        file=UploadFile(filename="frame.jpg", file=image, headers={"content-type": "image/jpeg"}),
        uid="user-1",
    )
    assert result.request.state == FrameRequestState.uploaded


@pytest.mark.asyncio
async def test_upload_rechecks_authority_after_canonicalization_before_gcs(monkeypatch):
    authority_checks = []
    canonicalized = False

    async def authorize(_uid, _generation, **kwargs):
        authority_checks.append((canonicalized, kwargs))
        if canonicalized:
            raise HTTPException(status_code=503, detail="frame_requests_unavailable")

    def canonicalize(payload):
        nonlocal canonicalized
        canonicalized = True
        return payload

    monkeypatch.setattr(frame_requests, "_authorize", authorize)
    monkeypatch.setattr(frame_requests, "_canonicalize_frame_image", canonicalize)
    monkeypatch.setattr(
        frame_requests,
        "upload_frame_request_pixels",
        lambda *_args, **_kwargs: pytest.fail("revoked upload must not reach GCS"),
    )

    image = BytesIO()
    Image.new("RGB", (2, 2), color="white").save(image, format="JPEG")
    image.seek(0)
    with pytest.raises(HTTPException) as error:
        await frame_requests.upload_frame_request(
            "frame-1",
            device_id="desktop-1",
            account_generation=3,
            file=UploadFile(filename="frame.jpg", file=image, headers={"content-type": "image/jpeg"}),
            uid="user-1",
        )

    assert error.value.status_code == 503
    assert authority_checks == [
        (False, {}),
        (True, {}),
    ]


class _FakeSnapshot:
    def __init__(self, data, exists=True, doc_id="id-1", path="users/u/doc/id"):
        self._data = data
        self.exists = exists
        self.id = doc_id
        self.reference = MagicMock()
        self.reference.path = path

    def to_dict(self):
        return self._data


@pytest.mark.parametrize(
    'hidden',
    [{'deleted': True}, {'pre_pairing_quarantined': True}, {'home_hidden_reason': 'pre_account_untrusted_capture'}],
)
@pytest.mark.parametrize('deletion_tombstone_exists', [False, True])
def test_attach_frame_request_rejects_a_hidden_conversation(hidden, deletion_tombstone_exists):
    uid = "user-1"
    request_id = "frame-1"
    device_id = "desktop-1"
    account_generation = 3
    conversation_id = "conversation-1"
    permanent_storage_id = f"{frame_requests.PERMANENT_STORAGE_PREFIX}1"
    now = datetime(2026, 8, 24, tzinfo=timezone.utc)

    client = MagicMock()
    tx = MagicMock()
    client.transaction.return_value = tx

    req_snap = _FakeSnapshot(
        {
            "uid": uid,
            "request_id": request_id,
            "device_id": device_id,
            "account_generation": account_generation,
            "dedupe_key": "opaque",
            "conversation_id": conversation_id,
            "screenshot_id": "42",
            "state": FrameRequestState.uploaded.value,
            "created_at": now,
            "expires_at": now,
            "storage_id": "storage-1",
            "byte_count": 1024,
            "content_type": "image/jpeg",
            "cleanup_state": "pending",
        },
        exists=True,
        doc_id=request_id,
        path=f"users/{uid}/frame_requests/{request_id}",
    )
    conv_snap = _FakeSnapshot(
        {"id": conversation_id, "data_protection_level": "standard", **hidden},
        exists=True,
        doc_id=conversation_id,
        path=f"users/{uid}/conversations/{conversation_id}",
    )
    tombstone_snap = _FakeSnapshot(
        {},
        exists=deletion_tombstone_exists,
        doc_id=conversation_id,
        path=f"users/{uid}/deleted_conversations/{conversation_id}",
    )

    req_doc = MagicMock()
    req_doc.get.return_value = req_snap
    conv_doc = MagicMock()
    conv_doc.get.return_value = conv_snap
    tombstone_doc = MagicMock()
    tombstone_doc.get.return_value = tombstone_snap

    user_doc = MagicMock()

    def user_doc_collection(name):
        if name == "frame_requests":
            return MagicMock(document=lambda _id: req_doc)
        if name == "conversations":
            return MagicMock(document=lambda _id: conv_doc)
        if name == "deleted_conversations":
            return MagicMock(document=lambda _id: tombstone_doc)
        return MagicMock()

    user_doc.collection.side_effect = user_doc_collection
    client.collection.side_effect = lambda name: (
        MagicMock(document=lambda _id: user_doc) if name == "users" else MagicMock()
    )

    with pytest.raises(KeyError, match="conversation not found"):
        attach_frame_request_to_conversation(
            uid,
            request_id,
            device_id=device_id,
            account_generation=account_generation,
            conversation_id=conversation_id,
            permanent_storage_id=permanent_storage_id,
            now=now,
            firestore_client=client,
        )


@pytest.mark.parametrize("deletion_tombstone_exists", [False, True])
def test_promotion_reservation_is_fenced_by_conversation_tombstone(monkeypatch, deletion_tombstone_exists):
    monkeypatch.setattr(frame_requests_db.firestore, "transactional", lambda function: function)
    client = MagicMock()
    transaction = MagicMock()
    client.transaction.return_value = transaction
    user_document = MagicMock()
    frame_requests_collection = MagicMock()
    tombstones_collection = MagicMock()
    orphans_collection = MagicMock()
    user_document.collection.side_effect = lambda name: {
        "frame_requests": frame_requests_collection,
        "deleted_conversations": tombstones_collection,
        "frame_upload_orphans": orphans_collection,
    }[name]
    users_collection = MagicMock()
    users_collection.document.return_value = user_document
    client.collection.return_value = users_collection

    request_id = "frame-1"
    permanent_storage_id = f"{frame_requests.PERMANENT_STORAGE_PREFIX}1"
    request_snapshot = _FakeSnapshot(
        {
            "uid": "user-1",
            "request_id": request_id,
            "device_id": "desktop-1",
            "account_generation": 3,
            "dedupe_key": "opaque",
            "conversation_id": "conversation-1",
            "screenshot_id": "42",
            "state": FrameRequestState.uploaded.value,
            "created_at": datetime(2026, 8, 24, tzinfo=timezone.utc),
            "expires_at": datetime(2026, 8, 25, tzinfo=timezone.utc),
            "storage_id": "storage-1",
            "byte_count": 1024,
            "content_type": "image/jpeg",
            "cleanup_state": FrameRequestCleanupState.pending.value,
        },
        doc_id=request_id,
        path="users/user-1/frame_requests/frame-1",
    )
    request_ref = frame_requests_collection.document.return_value
    request_ref.get.return_value = request_snapshot
    tombstone_snapshot = MagicMock(exists=deletion_tombstone_exists)
    tombstones_collection.document.return_value.get.return_value = tombstone_snapshot
    receipt_ref = orphans_collection.document.return_value

    reserved = frame_requests_db.reserve_frame_promotion_copy(
        "user-1",
        request_id,
        permanent_storage_id,
        firestore_client=client,
    )

    assert reserved is (not deletion_tombstone_exists)
    if deletion_tombstone_exists:
        transaction.set.assert_called_once()
        assert transaction.set.call_args.args[0] is receipt_ref
        assert transaction.set.call_args.args[1]["cleanup_ready"] is True
    else:
        transaction.set.assert_called_once()
        assert transaction.set.call_args.args[0] is receipt_ref
        assert transaction.set.call_args.args[1]["conversation_id"] == "conversation-1"


@pytest.mark.asyncio
async def test_promote_frame_request_maps_tombstone_rejection_to_404(monkeypatch):
    request = _request(FrameRequestState.uploaded)
    deleted = []
    acknowledged = []
    removed_requests = []
    monkeypatch.setattr(frame_requests, "_authorize", _allow)
    monkeypatch.setattr(frame_requests, "get_frame_request", lambda uid, request_id: request)
    monkeypatch.setattr(frame_requests, "is_frame_request_cleanup_dispatch_configured", lambda: True)
    monkeypatch.setattr(frame_requests, "enqueue_frame_request_cleanup", lambda *_args: True)
    monkeypatch.setattr(frame_requests, "reserve_frame_promotion_copy", lambda *args: True)
    monkeypatch.setattr(frame_requests, "reserve_frame_storage_cleanup", lambda *args: None)
    monkeypatch.setattr(frame_requests, "copy_frame_request_pixels_to_permanent", lambda *args: None)
    monkeypatch.setattr(frame_requests, "delete_frame_request_pixels", lambda uid, sid: deleted.append((uid, sid)))
    monkeypatch.setattr(
        frame_requests,
        "delete_frame_requests_for_conversation",
        lambda uid, cid: removed_requests.append((uid, cid)),
    )
    monkeypatch.setattr(
        frame_requests,
        "acknowledge_frame_storage_cleanup",
        lambda uid, sid: acknowledged.append((uid, sid)),
    )

    def attach_tombstone_fail(*args, **kwargs):
        raise KeyError("conversation not found")

    monkeypatch.setattr(frame_requests, "attach_frame_request_to_conversation", attach_tombstone_fail)

    with pytest.raises(HTTPException) as exc:
        await frame_requests.promote_frame_request(
            "frame-1",
            FrameRequestPromotion(device_id="desktop-1", account_generation=3, conversation_id="conversation-1"),
            uid="user-1",
        )
    assert exc.value.status_code == 404
    assert exc.value.detail == "frame_request_not_found"
    assert deleted == [("user-1", "permanent-1"), ("user-1", "storage-1")]
    assert acknowledged == [("user-1", "permanent-1"), ("user-1", "storage-1")]
    assert removed_requests == [("user-1", "conversation-1")]


@pytest.mark.asyncio
async def test_promotion_fails_closed_before_copy_without_durable_cleanup_dispatch(monkeypatch):
    request = _request(FrameRequestState.uploaded)
    monkeypatch.setattr(frame_requests, "_authorize", _allow)
    monkeypatch.setattr(frame_requests, "get_frame_request", lambda *_args: request)
    monkeypatch.setattr(frame_requests, "is_frame_request_cleanup_dispatch_configured", lambda: False)
    monkeypatch.setattr(
        frame_requests,
        "reserve_frame_promotion_copy",
        lambda *_args: pytest.fail("promotion must not reserve or copy without durable cleanup"),
    )
    monkeypatch.setattr(
        frame_requests,
        "copy_frame_request_pixels_to_permanent",
        lambda *_args: pytest.fail("promotion must not copy without durable cleanup"),
    )

    with pytest.raises(HTTPException) as error:
        await frame_requests.promote_frame_request(
            "frame-1",
            FrameRequestPromotion(device_id="desktop-1", account_generation=3, conversation_id="conversation-1"),
            uid="user-1",
        )

    assert error.value.status_code == 503
    assert error.value.detail == "frame_request_cleanup_unavailable"


@pytest.mark.asyncio
async def test_promotion_stops_before_copy_when_populated_dispatch_cannot_enqueue(monkeypatch):
    request = _request(FrameRequestState.uploaded)
    reserved = []
    copy_attempted = False
    enqueue_attempts = []

    for name, value in {
        "SYNC_TASKS_PROJECT": "based-hardware",
        "SYNC_TASKS_LOCATION": "us-central1",
        "SYNC_TASKS_INVOKER_SA": "tasks-invoker@based-hardware.iam.gserviceaccount.com",
        "FRAME_REQUEST_CLEANUP_TASKS_QUEUE": "frame-request-cleanup",
        "FRAME_REQUEST_CLEANUP_TASKS_HANDLER_URL": "https://backend-sync.example.test/v1/frame-request-cleanups/run",
    }.items():
        monkeypatch.setenv(name, value)

    async def immediate_run_blocking(_executor, function, *args, **kwargs):
        return function(*args, **kwargs)

    def enqueue_unavailable(uid, conversation_id, storage_id):
        enqueue_attempts.append((uid, conversation_id, storage_id))
        raise RuntimeError("Cloud Tasks queue is disabled")

    def copy_pixels(*_args):
        nonlocal copy_attempted
        copy_attempted = True

    monkeypatch.setattr(frame_requests, "_authorize", _allow)
    monkeypatch.setattr(frame_requests, "get_frame_request", lambda *_args: request)
    monkeypatch.setattr(frame_requests, "run_blocking", immediate_run_blocking)
    monkeypatch.setattr(
        frame_requests,
        "reserve_frame_promotion_copy",
        lambda *args: reserved.append(args) or True,
    )
    monkeypatch.setattr(frame_requests, "enqueue_frame_request_cleanup", enqueue_unavailable)
    monkeypatch.setattr(frame_requests, "copy_frame_request_pixels_to_permanent", copy_pixels)

    assert frame_requests.is_frame_request_cleanup_dispatch_configured() is True
    with pytest.raises(HTTPException) as error:
        await frame_requests.promote_frame_request(
            "frame-1",
            FrameRequestPromotion(device_id="desktop-1", account_generation=3, conversation_id="conversation-1"),
            uid="user-1",
        )

    assert error.value.status_code == 503
    assert error.value.detail == "frame_request_cleanup_unavailable"
    assert reserved == [("user-1", "frame-1", "permanent-1")]
    assert enqueue_attempts == [("user-1", "conversation-1", "permanent-1")]
    assert copy_attempted is False


@pytest.mark.asyncio
async def test_prequeued_cleanup_recovers_promotion_process_exit_before_attach(monkeypatch):
    request = _request(FrameRequestState.uploaded)
    state = {"receipt": False, "permanent_object": False, "request_row": True, "queued": []}
    events = []

    async def immediate_run_blocking(_executor, function, *args, **kwargs):
        return function(*args, **kwargs)

    def reserve_copy(_uid, _request_id, _permanent_storage_id):
        state["receipt"] = True
        return True

    def enqueue_cleanup(_uid, _conversation_id, storage_id):
        events.append("task-enqueued")
        state["queued"].append(storage_id)
        return True

    def copy_then_exit(_uid, _temporary_storage_id, _permanent_storage_id):
        events.append("copy-finished")
        state["permanent_object"] = True
        raise SystemExit("promotion process exited before attachment")

    monkeypatch.setattr(frame_requests, "_authorize", _allow)
    monkeypatch.setattr(frame_requests, "get_frame_request", lambda *_args: request)
    monkeypatch.setattr(frame_requests, "is_frame_request_cleanup_dispatch_configured", lambda: True)
    monkeypatch.setattr(frame_requests, "run_blocking", immediate_run_blocking)
    monkeypatch.setattr(frame_requests, "reserve_frame_promotion_copy", reserve_copy)
    monkeypatch.setattr(frame_requests, "enqueue_frame_request_cleanup", enqueue_cleanup)
    monkeypatch.setattr(frame_requests, "copy_frame_request_pixels_to_permanent", copy_then_exit)

    with pytest.raises(SystemExit, match="exited before attachment"):
        await frame_requests.promote_frame_request(
            "frame-1",
            FrameRequestPromotion(device_id="desktop-1", account_generation=3, conversation_id="conversation-1"),
            uid="user-1",
        )

    assert events == ["task-enqueued", "copy-finished"]
    assert state["queued"] == ["permanent-1"]
    assert state["permanent_object"] is True

    receipt = {
        "storage_id": "permanent-1",
        "request_id": "frame-1",
        "conversation_id": "conversation-1",
        "cleanup_ready": True,
        "cleanup_next_attempt_at": datetime.now(timezone.utc) - timedelta(seconds=1),
    }

    def get_receipts(_uid, conversation_id, storage_id):
        assert conversation_id == "conversation-1"
        assert storage_id == "permanent-1"
        return (receipt if state["receipt"] else None), None

    def delete_pixels(_uid, storage_ids):
        if "permanent-1" in storage_ids:
            state["permanent_object"] = False

    def acknowledge(_uid, storage_id):
        assert storage_id == "permanent-1"
        state["receipt"] = False

    def delete_request(_uid, request_id):
        assert request_id == "frame-1"
        state["request_row"] = False

    class TaskRequest:
        async def json(self):
            return {"uid": "user-1", "conversation_id": "conversation-1", "storage_id": "permanent-1"}

    monkeypatch.setattr(frame_requests_db, "get_frame_request_cleanup_receipts", get_receipts)
    monkeypatch.setattr(frame_requests_db, "acknowledge_frame_storage_cleanup", acknowledge)
    monkeypatch.setattr(frame_requests_db, "delete_frame_request_row", delete_request)
    monkeypatch.setattr(frame_request_cleanup_tasks, "run_blocking", immediate_run_blocking)
    monkeypatch.setattr(frame_request_cleanup, "delete_frame_request_pixels_for_user", delete_pixels)

    delivery = await frame_request_cleanup_tasks.run_frame_request_cleanup(TaskRequest(), _retry_count=0)

    assert delivery.status_code == 200
    assert state["permanent_object"] is False
    assert state["receipt"] is False
    assert state["request_row"] is False


@pytest.mark.asyncio
async def test_failed_rejection_cleanup_redelivers_cloud_task_without_account_delete(monkeypatch):
    request = _request(FrameRequestState.uploaded)
    state = {
        "tombstoned": False,
        "promotion_receipt": False,
        "temporary_receipt": False,
        "request_row": True,
        "permanent_object": False,
        "temporary_object": True,
        "permanent_delete_attempts": 0,
        "permanent_delete_calls": 0,
        "deletion_receipts": set(),
        "queued_tasks": [],
        "conversation_delete_calls": 0,
    }
    events = []

    async def immediate_run_blocking(_executor, function, *args, **kwargs):
        return function(*args, **kwargs)

    def reserve_copy(_uid, _request_id, _permanent_storage_id):
        if state["tombstoned"]:
            return False
        state["promotion_receipt"] = True
        return True

    def reserve_temporary_cleanup(*_args):
        state["temporary_receipt"] = True
        state["temporary_cleanup_ready"] = True

    def delete_request_rows(_uid, _conversation_id):
        if state["promotion_receipt"] or state["temporary_receipt"]:
            events.append("request-row-retained-for-retry")
            return 0
        state["request_row"] = False
        events.append("request-row-removed")
        return 1

    def persist_deletion_outbox(_uid, _conversation_id, storage_ids):
        state["deletion_receipts"].update(storage_ids)
        state["promotion_cleanup_ready"] = True
        state["temporary_receipt"] = True
        events.append("deletion-receipts-persisted")

    def enqueue_cleanup(_uid, _conversation_id, storage_id):
        if storage_id in state["queued_tasks"]:
            return False
        state["queued_tasks"].append(storage_id)
        events.append(f"task-queued:{storage_id}")
        return True

    def delete_conversation(_uid, _conversation_id):
        state["tombstoned"] = True
        state["conversation_delete_calls"] += 1
        events.append("conversation-deleted")

    def delete_pixels_for_user(uid, storage_ids):
        for storage_id in storage_ids:
            delete_pixels(uid, storage_id)

    def copy_after_delete_drains(_uid, _source, _destination):
        events.append("copy-started")
        # Conversation deletion drains the deterministic destination while the
        # copy is in flight, then writes its tombstone and preserves the row
        # because the promotion receipt already exists.
        conversation_frame_evidence.delete_conversation_and_frame_evidence(
            "user-1", "conversation-1", delete_conversation=delete_conversation
        )
        events.append("delete-drained-destination-before-copy-finished")
        state["permanent_object"] = True
        events.append("copy-finished-after-delete-drain")

    def delete_pixels(_uid, storage_id):
        if storage_id == "permanent-1":
            state["permanent_delete_calls"] += 1
            if not state["permanent_object"]:
                events.append("permanent-object-absent-during-delete")
                return
            state["permanent_delete_attempts"] += 1
            if state["permanent_delete_attempts"] == 1:
                events.append("permanent-cleanup-failed")
                raise RuntimeError("transient storage failure")
            if state["permanent_delete_attempts"] == 2:
                state["permanent_object"] = False
                events.append("task-stopped-after-storage-delete")
                raise RuntimeError("worker stopped before receipt acknowledgement")
            state["permanent_object"] = False
        elif storage_id == "storage-1":
            state["temporary_object"] = False

    def acknowledge(_uid, storage_id):
        if storage_id == "permanent-1":
            state["promotion_receipt"] = False
        elif storage_id == "storage-1":
            state["temporary_receipt"] = False
        events.append(f"acknowledged:{storage_id}")

    def attach(*_args, **_kwargs):
        if state["tombstoned"]:
            raise KeyError("conversation not found")
        raise AssertionError("attachment should not be attempted after deletion")

    monkeypatch.setattr(frame_requests, "_authorize", _allow)
    monkeypatch.setattr(frame_requests, "is_frame_request_cleanup_dispatch_configured", lambda: True)
    monkeypatch.setattr(frame_requests, "run_blocking", immediate_run_blocking)
    monkeypatch.setattr(frame_requests, "get_frame_request", lambda *_args: request)
    monkeypatch.setattr(frame_requests, "reserve_frame_promotion_copy", reserve_copy)
    monkeypatch.setattr(
        frame_requests,
        "reserve_frame_storage_cleanup",
        reserve_temporary_cleanup,
    )
    monkeypatch.setattr(frame_requests, "copy_frame_request_pixels_to_permanent", copy_after_delete_drains)
    monkeypatch.setattr(frame_requests, "enqueue_frame_request_cleanup", enqueue_cleanup)
    monkeypatch.setattr(frame_requests, "attach_frame_request_to_conversation", attach)
    monkeypatch.setattr(frame_requests, "delete_frame_request_pixels", delete_pixels)
    monkeypatch.setattr(frame_requests, "acknowledge_frame_storage_cleanup", acknowledge)
    monkeypatch.setattr(frame_requests, "delete_frame_requests_for_conversation", delete_request_rows)
    monkeypatch.setattr(conversation_frame_evidence.conversations_db, "get_conversation_photos", lambda *_args: [])
    monkeypatch.setattr(
        conversation_frame_evidence.frame_requests_db,
        "list_all_frame_request_storage_ids",
        lambda *_args, **_kwargs: ["permanent-1", "storage-1"],
    )
    monkeypatch.setattr(
        conversation_frame_evidence.frame_requests_db,
        "persist_conversation_frame_deletion_outbox",
        persist_deletion_outbox,
    )
    monkeypatch.setattr(
        conversation_frame_evidence.frame_requests_db,
        "delete_frame_requests_for_conversation",
        delete_request_rows,
    )
    monkeypatch.setattr(
        conversation_frame_evidence.conversations_db,
        "get_conversation_raw_snapshot",
        lambda *_args: {},
    )
    monkeypatch.setattr(conversation_frame_evidence.merged_sources, "named_by", lambda *_args: [])
    monkeypatch.setattr(conversation_frame_evidence.merged_sources, "claim", lambda *_args: [])
    monkeypatch.setattr("utils.other.lake_wipe.purge_conversation_lake_objects", lambda *_args: None)
    monkeypatch.setattr(conversation_frame_evidence, "delete_frame_request_pixels_for_user", delete_pixels_for_user)
    monkeypatch.setattr("utils.cloud_tasks.is_frame_request_cleanup_dispatch_configured", lambda: True)
    monkeypatch.setattr("utils.cloud_tasks.enqueue_frame_request_cleanup", enqueue_cleanup)

    promotion = FrameRequestPromotion(device_id="desktop-1", account_generation=3, conversation_id="conversation-1")
    with pytest.raises(HTTPException) as first_attempt:
        await frame_requests.promote_frame_request("frame-1", promotion, uid="user-1")

    assert first_attempt.value.status_code == 503
    assert first_attempt.value.detail == "frame_request_cleanup_unavailable"
    assert state["permanent_object"] is True
    assert state["promotion_receipt"] is True
    assert state["request_row"] is True
    assert state["queued_tasks"] == ["permanent-1", "storage-1"]
    assert state["deletion_receipts"] == {"permanent-1", "storage-1"}
    assert "acknowledged:permanent-1" not in events

    def get_cleanup_receipts(_uid, conversation_id, storage_id):
        orphan_exists = (storage_id == "permanent-1" and state["promotion_receipt"]) or (
            storage_id == "storage-1" and state["temporary_receipt"]
        )
        orphan = (
            {
                "storage_id": storage_id,
                "request_id": "frame-1",
                "conversation_id": conversation_id,
                "cleanup_ready": True,
                "cleanup_next_attempt_at": datetime.now(timezone.utc),
            }
            if orphan_exists
            else None
        )
        deletion = (
            {
                "storage_id": storage_id,
                "conversation_id": conversation_id,
                "cleanup_next_attempt_at": datetime.now(timezone.utc),
            }
            if storage_id in state["deletion_receipts"]
            else None
        )
        return orphan, deletion

    class TaskRequest:
        async def json(self):
            return {"uid": "user-1", "conversation_id": "conversation-1", "storage_id": self.storage_id}

        def __init__(self, storage_id):
            self.storage_id = storage_id

    async def task_run_blocking(_executor, function, *args, **kwargs):
        return function(*args, **kwargs)

    def remove_request_row(_uid, _request_id):
        state["request_row"] = False

    monkeypatch.setattr(frame_requests_db, "get_frame_request_cleanup_receipts", get_cleanup_receipts)
    monkeypatch.setattr(frame_requests_db, "delete_frame_request_row", remove_request_row)
    monkeypatch.setattr(frame_requests_db, "acknowledge_frame_storage_cleanup", acknowledge)
    monkeypatch.setattr(
        frame_requests_db,
        "acknowledge_conversation_frame_deletion",
        lambda _uid, _conversation_id, storage_id: state["deletion_receipts"].discard(storage_id),
    )
    monkeypatch.setattr(frame_request_cleanup_tasks, "run_blocking", task_run_blocking)
    monkeypatch.setattr(frame_request_cleanup, "delete_frame_request_pixels_for_user", delete_pixels_for_user)

    first_delivery = await frame_request_cleanup_tasks.run_frame_request_cleanup(
        TaskRequest("permanent-1"), _retry_count=0
    )
    assert first_delivery.status_code == 409
    assert state["permanent_object"] is False
    assert state["promotion_receipt"] is True

    redelivery = await frame_request_cleanup_tasks.run_frame_request_cleanup(TaskRequest("permanent-1"), _retry_count=1)
    assert redelivery.status_code == 200

    temporary_delivery = await frame_request_cleanup_tasks.run_frame_request_cleanup(
        TaskRequest("storage-1"), _retry_count=0
    )
    assert temporary_delivery.status_code == 200

    assert state["permanent_object"] is False
    assert state["temporary_object"] is False
    assert state["promotion_receipt"] is False
    assert state["temporary_receipt"] is False
    assert state["request_row"] is False
    assert state["permanent_delete_attempts"] == 2
    assert state["permanent_delete_calls"] == 4
    assert state["deletion_receipts"] == set()
    assert state["conversation_delete_calls"] == 1
    assert "acknowledged:permanent-1" in events
    assert "acknowledged:storage-1" in events
