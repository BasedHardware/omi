"""Memory edit requests from current and released MCP clients."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import mcp
from utils.memory import memory_service

PATH = "/v1/mcp/memories/m1"
TEXT = "Blue comet & green moon? #3 + 50% 🌙"


@pytest.fixture
def endpoint(monkeypatch):
    app = FastAPI()
    app.include_router(mcp.router)
    auth = SimpleNamespace(uid="test-user")
    app.dependency_overrides[mcp.get_mcp_memory_default_memory_write_context] = lambda: auth
    grant = SimpleNamespace(allowed=True, status_code=403, observability="denied")
    monkeypatch.setattr(mcp, "authorize_memory_external_default_memory_write", Mock(return_value=grant))
    monkeypatch.setattr(memory_service, "read_canonical_memory_item", Mock(return_value=object()))
    monkeypatch.setattr(memory_service, "memory_item_to_memorydb", Mock(return_value=Mock(is_locked=False)))
    monkeypatch.setattr(memory_service, "visible_records", Mock(return_value=True))
    handler = Mock()
    monkeypatch.setattr(mcp, "_call_tool_handler", handler)
    with TestClient(app) as client:
        yield client, auth, grant, handler


@pytest.mark.parametrize(
    "kwargs",
    [
        {"json": {"value": TEXT}},
        {"params": {"value": TEXT}},
        {"params": {"value": "old"}, "json": {"value": TEXT}},
    ],
)
def test_mcp_edit_accepts_body_and_legacy_query(endpoint, kwargs):
    client, auth, _, handler = endpoint
    response = client.patch(PATH, **kwargs)
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    if "params" not in kwargs:
        assert not response.request.url.query
    handler.assert_called_once_with("edit_memory", auth.uid, {"memory_id": "m1", "content": TEXT}, auth)


@pytest.mark.parametrize(
    "kwargs",
    [
        {},
        {"json": {}},
        {"json": {"content": TEXT}},
        {"json": {"value": [TEXT]}, "params": {"value": "old"}},
        {"json": {"value": TEXT, "extra": True}},
        {"content": TEXT, "headers": {"content-type": "text/plain"}},
        {"content": "{" + TEXT, "headers": {"content-type": "application/json"}},
    ],
)
def test_mcp_edit_rejects_missing_or_malformed_value(endpoint, kwargs):
    client, _, _, handler = endpoint
    response = client.patch(PATH, **kwargs)
    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid memory edit"}
    handler.assert_not_called()


@pytest.mark.parametrize("visible,locked,status", [(False, False, 404), (True, True, 402)])
def test_mcp_edit_checks_visibility_and_lock(endpoint, visible, locked, status):
    client, auth, _, handler = endpoint
    memory_service.visible_records.return_value = visible
    memory_service.memory_item_to_memorydb.return_value.is_locked = locked
    assert client.patch(PATH, json={"value": TEXT}).status_code == status
    memory_service.read_canonical_memory_item.assert_called_once_with(auth.uid, "m1", db_client=mcp.db)
    handler.assert_not_called()


def test_mcp_edit_body_still_requires_write_access(endpoint):
    client, _, grant, handler = endpoint
    grant.allowed = False
    assert client.patch(PATH, json={"value": TEXT}).status_code == 403
    handler.assert_not_called()
