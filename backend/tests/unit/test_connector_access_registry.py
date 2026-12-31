"""Exercise the served contract with real FastAPI validation and fake storage."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from config.mcp_scopes import (
    CONNECTOR_ACCESS_REGISTRY,
    MCP_DEFAULT_API_KEY_SCOPES,
    MCP_OPT_IN_SCOPES,
    MCP_READ_ONLY_API_KEY_SCOPES,
    MCP_SUPPORTED_SCOPES,
)
from database import mcp_oauth
from models.connector_access import connector_access
from routers import mcp
from utils.mcp_server.registry import TOOL_REQUIRED_SCOPE


def test_connector_rows_are_supported_and_do_not_imply_writes():
    assert set(CONNECTOR_ACCESS_REGISTRY) == {"chatgpt", "mcp_api_key", "claude", "muse"}
    for name in CONNECTOR_ACCESS_REGISTRY:
        contract = connector_access(name)
        for scopes in (contract.required_scopes, contract.default_scopes):
            assert set(scopes) <= set(MCP_SUPPORTED_SCOPES)
            assert all(scope.endswith(".read") for scope in scopes)
    assert connector_access("claude").required_scopes == []
    assert MCP_READ_ONLY_API_KEY_SCOPES == connector_access("mcp_api_key").default_scopes


def test_read_only_defaults_are_every_default_read_scope():
    # David, 2026-12-14: the full read surface, and every read scope added later, is a read-only default.
    default_reads = [scope for scope in MCP_DEFAULT_API_KEY_SCOPES if scope.endswith(".read")]
    assert set(default_reads) >= {
        "memories.read",
        "conversations.read",
        "action_items.read",
        "goals.read",
        "chat.read",
        "screen_activity.read",
        "people.read",
    }
    assert MCP_READ_ONLY_API_KEY_SCOPES == default_reads
    for name in ("chatgpt", "mcp_api_key", "muse"):
        assert connector_access(name).default_scopes == default_reads
    assert connector_access("chatgpt").required_scopes == default_reads
    assert mcp_oauth.CHATGPT_READ_SCOPE_FLOOR == frozenset(default_reads)
    assert mcp_oauth.implied_client_scopes("omi-chatgpt-prod") == frozenset(default_reads)


def test_every_tool_read_scope_is_a_read_only_default():
    # Ratchet: a tool gated on a new read scope must not ship hidden from read-only keys and connectors.
    tool_reads = {scope for scope in TOOL_REQUIRED_SCOPE.values() if scope.endswith(".read")}
    assert tool_reads, "registry exposes no read tools"
    missing = sorted(tool_reads - set(MCP_OPT_IN_SCOPES) - set(MCP_READ_ONLY_API_KEY_SCOPES))
    assert not missing, f"read scopes used by tools but not granted by read-only defaults: {missing}"
    for name in ("chatgpt", "mcp_api_key", "muse"):
        assert tool_reads - set(MCP_OPT_IN_SCOPES) <= set(connector_access(name).default_scopes)
    assert not set(MCP_OPT_IN_SCOPES) & set(MCP_READ_ONLY_API_KEY_SCOPES)


def test_grants_endpoint_serves_registry_even_without_grants(monkeypatch):
    app = FastAPI()
    app.include_router(mcp.router)
    app.dependency_overrides[mcp.get_current_user_id] = lambda: "test-user"
    monkeypatch.setattr(mcp.mcp_oauth_db, "list_user_grants", lambda uid: [])
    expected = {
        name: {field: list(values) for field, values in row.items()} for name, row in CONNECTOR_ACCESS_REGISTRY.items()
    }
    with TestClient(app) as client:
        grants = client.get("/v1/mcp/oauth/grants")
        assert grants.status_code == 200
        assert grants.json() == {"grants": [], "connector_access": expected}


def test_grants_response_decodes_without_connector_access_from_older_clients():
    # Older clients and recorded responses predate the field; it must stay optional.
    assert "connector_access" not in mcp.McpOauthGrantsResponse.model_json_schema().get("required", [])
    assert mcp.McpOauthGrantsResponse(grants=[]).connector_access == {}
