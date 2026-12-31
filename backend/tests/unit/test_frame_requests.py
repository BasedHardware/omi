from datetime import datetime, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from models.frame_request import FrameRequest
from routers import frame_requests
from utils.other.endpoints import get_current_user_uid


@pytest.fixture(autouse=True)
def _deny_authority(monkeypatch):
    async def deny(*_args, **_kwargs):
        raise PermissionError("disabled")

    monkeypatch.setattr(frame_requests, "authorize_frame_request", deny)


def _enable_authority(monkeypatch, generation: int) -> None:
    async def allow(_uid, account_generation, **_kwargs):
        if account_generation != generation:
            raise PermissionError("generation mismatch")

    monkeypatch.setattr(frame_requests, "authorize_frame_request", allow)


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(frame_requests.router)
    app.dependency_overrides[get_current_user_uid] = lambda: "uid-1"
    return TestClient(app)


def _request() -> FrameRequest:
    now = datetime(2026, 8, 24, tzinfo=timezone.utc)
    return FrameRequest(
        request_id="frame-1",
        uid="uid-1",
        device_id="mac-1",
        dedupe_key="dedupe-1",
        created_at=now,
        expires_at=now,
    )


def test_temporary_frame_image_route_is_removed():
    response = _client().get("/v1/frame-requests/temporary/frame-1/image?account_generation=7")

    assert response.status_code == 404


def test_pending_route_is_owner_device_scoped(monkeypatch):
    _enable_authority(monkeypatch, 0)
    monkeypatch.setattr(
        frame_requests,
        "list_pending_frame_requests",
        lambda *args, **kwargs: [_request()],
    )
    response = _client().get("/v1/frame-requests/pending?device_id=mac-1&account_generation=0")
    assert response.status_code == 200
    assert [item["request_id"] for item in response.json()["requests"]] == ["frame-1"]


def test_conversation_photo_image_serves_active_conversation(monkeypatch):
    monkeypatch.setattr(
        frame_requests,
        "read_conversation_frame",
        lambda uid, cid, pid: (b"image_bytes", "image/jpeg"),
    )
    response = _client().get("/v1/conversations/conv-1/photos/photo-1/image")
    assert response.status_code == 200
    assert response.content == b"image_bytes"
    assert response.headers["content-type"] == "image/jpeg"


def test_conversation_photo_image_rejects_soft_deleted_conversation(monkeypatch):
    def reject(uid, cid, pid):
        raise KeyError("conversation frame not found")

    monkeypatch.setattr(frame_requests, "read_conversation_frame", reject)
    response = _client().get("/v1/conversations/conv-1/photos/photo-1/image")
    assert response.status_code == 404
    assert response.json() == {"detail": "Photo not found"}
