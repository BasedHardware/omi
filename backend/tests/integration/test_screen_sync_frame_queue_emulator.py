"""Exercise screen storage and frame queue transactions on a loopback Firestore emulator."""

import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import urlparse
from uuid import uuid4

import pytest
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore

from database import _client, frame_requests
from models.frame_request import FrameRequestState
from database.screen_activity import normalize_screen_activity_timestamp, upsert_screen_activity
from services.conversation_keyframes import ensure_conversation_keyframe_job, reconcile_conversation_keyframe_jobs
from testing.hermetic_network import block_outbound_network
from utils.retrieval.frame_request_policy import FRAME_REQUEST_MAX_PENDING_PER_DEVICE

DEVICE = "mac-a"
GENERATION = 7
CONVERSATION = "conversation-1"


@pytest.fixture
def screen_sync(monkeypatch):
    host = os.environ.get("FIRESTORE_EMULATOR_HOST", "")
    if urlparse(f"//{host}").hostname not in {"localhost", "127.0.0.1", "::1"}:
        pytest.fail("A loopback Firestore emulator is required")
    db = firestore.Client(project="demo-omi-isolated-tests", credentials=AnonymousCredentials())
    monkeypatch.setattr(_client, "_data_plane_firestore_client", db)
    uid = uuid4().hex
    user = db.collection("users").document(uid)
    captured = datetime.now(timezone.utc) - timedelta(minutes=1)
    finished = captured + timedelta(seconds=1)
    job = user.collection("conversation_keyframe_jobs").document(CONVERSATION)

    with block_outbound_network():
        conversation = SimpleNamespace(
            id=CONVERSATION,
            source="desktop",
            client_device_id=DEVICE,
            started_at=captured - timedelta(seconds=1),
            finished_at=finished,
        )
        assert ensure_conversation_keyframe_job(uid, conversation, firestore_client=db)

        def sync():
            upsert_screen_activity(
                uid,
                [
                    {
                        "id": 42,
                        "storageId": f"{DEVICE}-42",
                        "timestamp": normalize_screen_activity_timestamp(captured.isoformat()),
                        "accountGeneration": GENERATION,
                        "clientDeviceId": DEVICE,
                        "appName": "Editor",
                        "captureEligible": True,
                    }
                ],
            )
            reconcile_conversation_keyframe_jobs(uid, device_id=DEVICE, account_generation=GENERATION)
            return frame_requests.list_recoverable_frame_requests(uid, device_id=DEVICE, account_generation=GENERATION)

        yield uid, user, job, sync
    db.close()


def enqueue(uid, key, **kwargs):
    request, _ = frame_requests.enqueue_frame_request(
        uid, device_id=DEVICE, account_generation=GENERATION, dedupe_key=key, **kwargs
    )
    return request.request_id


def test_full_queue_is_delivered_and_job_retries_after_drain(screen_sync):
    uid, user, job, sync = screen_sync
    queued = [enqueue(uid, f"pending-{index}") for index in range(FRAME_REQUEST_MAX_PENDING_PER_DEVICE)]
    with pytest.raises(ValueError, match="frame request quota exceeded: pending_count"):
        enqueue(uid, "over-quota")

    assert {item.request_id for item in sync()} == set(queued)
    assert job.get().get("state") == "pending"
    assert {row.id for row in user.collection("frame_requests").stream()} == set(queued)

    frame_requests.transition_frame_request(
        uid,
        queued[0],
        next_state=FrameRequestState.failed,
        device_id=DEVICE,
        account_generation=GENERATION,
        terminal_reason="device_capture_unavailable",
    )

    delivered = sync()
    requested = job.get()
    assert requested.get("state") == "requested"
    assert {item.request_id for item in delivered} == {requested.get("frame_request_id"), *queued[1:]}


def test_sync_expires_stale_requests(screen_sync):
    uid, user, job, sync = screen_sync
    stale = enqueue(uid, "stale", now=datetime.now(timezone.utc) - timedelta(days=1), requested_ttl_seconds=60)
    queued = [enqueue(uid, f"pending-{index}") for index in range(FRAME_REQUEST_MAX_PENDING_PER_DEVICE - 1)]

    assert {item.request_id for item in sync()} == {job.get().get("frame_request_id"), *queued}
    expired = user.collection("frame_requests").document(stale).get()
    assert expired.get("state") == "pruned"
    assert expired.get("terminal_reason") == "retention_expired"


def test_sync_enqueues_and_delivers_new_keyframe(screen_sync):
    _, _, job, sync = screen_sync

    (item,) = sync()
    requested = job.get()
    assert requested.get("state") == "requested"
    assert item.request_id == requested.get("frame_request_id")
    assert item.device_id == DEVICE
    assert item.account_generation == GENERATION
    assert item.conversation_id == CONVERSATION
    assert item.screenshot_id == "42"
    assert item.state == FrameRequestState.requested
