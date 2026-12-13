"""Hermetic router tests for defensive memory vector search response shaping.

Covers POST /v1/tools/memories/search and GET /v1/dev/user/memories/vector/search
with null/NaN/boolean scores, string or missing categories, whitespace id
fallback to memory_id, and skipping matches whose resolved id is empty.
"""

# pyright: reportUnusedFunction=false, reportPrivateUsage=false
from datetime import datetime, timezone
import sys
import types
from unittest.mock import MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from models.memories import MemoryCategory
import routers.developer as dev_router
from routers.developer import get_developer_memory_default_memory_read_context
import routers.tools as tools_router
from utils.memory.product_authorization import ProductAuthorizationContext
import utils.retrieval.tool_services.memories as tool_memories_svc


@pytest.fixture(autouse=True)
def _reset_read_resilience():
    rr = sys.modules.get("utils.memory.read_resilience")
    if rr is not None and hasattr(rr, "_retry_allowance") and hasattr(rr, "RetryAllowance"):
        setattr(rr, "_retry_allowance", rr.RetryAllowance())
    yield
    rr = sys.modules.get("utils.memory.read_resilience")
    if rr is not None and hasattr(rr, "_retry_allowance") and hasattr(rr, "RetryAllowance"):
        setattr(rr, "_retry_allowance", rr.RetryAllowance())


def test_tools_memories_search_endpoint_with_null_and_malformed_vector_data(monkeypatch):
    """FastAPI POST /v1/tools/memories/search returns HTTP 200 on null/bool score and string category."""
    app = FastAPI()
    app.include_router(tools_router.router)

    for route in app.routes:
        dependant = getattr(route, "dependant", None)
        if dependant is not None:
            for dep in getattr(dependant, "dependencies", []):
                app.dependency_overrides[dep.call] = lambda: "test-uid"

    mock_service_cls = MagicMock()
    mock_service = MagicMock()
    mock_service_cls.return_value = mock_service

    match_null = types.SimpleNamespace(
        memory=types.SimpleNamespace(
            id="m-api",
            memory_id="m-api",
            is_locked=False,
            content="Likes black tea",
            category="diet",
            created_at=datetime.now(timezone.utc),
            user_review=True,
            invalid_at=None,
        ),
        score=None,
    )
    match_bool = types.SimpleNamespace(
        memory=types.SimpleNamespace(
            id="m-bool",
            memory_id="m-bool",
            is_locked=False,
            content="Enjoys green tea",
            category=None,
            created_at=datetime.now(timezone.utc),
            user_review=True,
            invalid_at=None,
        ),
        score=True,
    )
    mock_service.search.return_value = [match_null, match_bool]
    monkeypatch.setattr(tool_memories_svc, "MemoryService", mock_service_cls)

    client = TestClient(app)
    response = client.post("/v1/tools/memories/search", json={"query": "tea"})

    assert response.status_code == 200
    data = response.json()
    assert data["tool_name"] == "search_memories"
    assert data["is_error"] is False
    assert "Likes black tea" in data["result_text"]
    assert "Enjoys green tea" in data["result_text"]
    assert "relevance: 0.00" in data["result_text"]
    assert "relevance: 1.00" not in data["result_text"]


def test_developer_vector_search_endpoint_with_none_score_and_string_category(monkeypatch):
    """GET /v1/dev/user/memories/vector/search handles None/NaN/bool scores, whitespace id fallback, and skips empty ids."""
    app = FastAPI()
    app.include_router(dev_router.router)

    dummy_context = ProductAuthorizationContext(
        uid="dev-user-uid",
        consumer="developer_api",
        surface="vector_search",
        app_id="app-1",
        key_id="key-1",
        scopes=("memories.read",),
    )
    app.dependency_overrides[get_developer_memory_default_memory_read_context] = lambda: dummy_context

    mock_grant = types.SimpleNamespace(allowed=True, status_code=200, reason=None)
    monkeypatch.setattr(dev_router, "authorize_memory_external_default_memory_read", lambda *a, **k: mock_grant)

    mock_service_cls = MagicMock()
    mock_service = MagicMock()
    mock_service_cls.return_value = mock_service

    match_none = types.SimpleNamespace(
        memory=types.SimpleNamespace(
            id="mem-dev-1",
            content="Works at Acme Corp",
            category="employment",
        ),
        score=None,
    )
    match_nan = types.SimpleNamespace(
        memory=types.SimpleNamespace(
            id="mem-dev-2",
            content="Likes apples",
            category="   ",
        ),
        score=float("nan"),
    )
    match_whitespace_id = types.SimpleNamespace(
        memory=types.SimpleNamespace(
            id="   ",
            memory_id="mem-dev-3",
            content="Reads books",
            category=MemoryCategory.interesting,
        ),
        score=0.75,
    )
    match_bool_score = types.SimpleNamespace(
        memory=types.SimpleNamespace(
            id="mem-dev-4",
            content="Drinks espresso",
            category="beverages",
        ),
        score=True,
    )
    match_empty_ids = types.SimpleNamespace(
        memory=types.SimpleNamespace(
            id="",
            memory_id="   ",
            content="Missing identifier should be skipped",
            category="other",
        ),
        score=0.99,
    )
    mock_service.search.return_value = [
        match_none,
        match_nan,
        match_whitespace_id,
        match_bool_score,
        match_empty_ids,
    ]
    monkeypatch.setattr(dev_router, "MemoryService", mock_service_cls)

    client = TestClient(app)
    response = client.get("/v1/dev/user/memories/vector/search?query=work")

    assert response.status_code == 200
    data = response.json()
    assert data["returned_count"] == 4
    assert len(data["items"]) == 4
    assert all(item["id"] != "" for item in data["items"])
    assert data["items"][0]["id"] == "mem-dev-1"
    assert data["items"][0]["relevance_score"] == 0.0
    assert data["items"][1]["id"] == "mem-dev-2"
    assert data["items"][1]["relevance_score"] == 0.0
    assert data["items"][1]["category"] == "other"
    assert data["items"][2]["id"] == "mem-dev-3"
    assert data["items"][2]["category"] == "interesting"
    assert data["items"][2]["relevance_score"] == 0.75
    assert data["items"][3]["id"] == "mem-dev-4"
    assert data["items"][3]["relevance_score"] == 0.0
