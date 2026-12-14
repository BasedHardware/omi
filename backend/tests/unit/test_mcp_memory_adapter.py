"""MCP memory surfaces use the universal MemoryService while keeping auth wire contracts."""

from pathlib import Path
from types import SimpleNamespace

import pytest

import utils.memory.memory_service as service_mod
from models.memories import compute_veracity
from utils.mcp_server.handlers import memories
from utils.memory.default_read_rollout import MemoryReadDecision
from utils.mcp_memories import (
    McpMemoryListResult,
    McpMemorySearchResult,
    list_default_mcp_memories,
    mcp_legacy_read_authorized,
    search_default_mcp_memories,
    search_default_mcp_memories_vector,
)

BACKEND = Path(__file__).resolve().parents[2]


def test_mcp_legacy_read_is_never_authorized_after_universal_cutover():
    assert (
        mcp_legacy_read_authorized(McpMemorySearchResult(memories=[], read_decision=MemoryReadDecision.DENY_MEMORY))
        is False
    )
    assert (
        mcp_legacy_read_authorized(McpMemoryListResult(memories=[], read_decision=MemoryReadDecision.DENY_MEMORY))
        is False
    )


class _Memory:
    def __init__(self, memory_id: str, *, category: str = "manual", reviewed: bool = False):
        self.memory_id = memory_id
        self.category = category
        self.reviewed = reviewed

    def model_dump(self, mode="json"):
        return {
            "id": self.memory_id,
            "content": f"content-{self.memory_id}",
            "category": self.category,
            "reviewed": self.reviewed,
            "manually_added": True,
        }


def test_mcp_compatibility_list_adapter_delegates_arbitrary_uid_to_universal_service(monkeypatch):
    calls = []

    class _UniversalService:
        def __init__(self, **_kwargs):
            pass

        def read(self, uid, **kwargs):
            calls.append((uid, kwargs))
            return [_Memory("m1"), _Memory("m2", category="personal")]

    monkeypatch.setattr(service_mod, "MemoryService", _UniversalService)
    result = list_default_mcp_memories(
        uid="uid-former-cohort",
        limit=10,
        offset=0,
        db_client=SimpleNamespace(),
        categories=["manual"],
    )

    assert result.read_decision == MemoryReadDecision.USE_MEMORY
    assert [item["id"] for item in result.memories] == ["m1"]
    assert calls == [("uid-former-cohort", {"limit": 500, "offset": 0})]


def test_mcp_search_and_vector_adapters_delegate_to_universal_service(monkeypatch):
    calls = []

    class _UniversalService:
        def __init__(self, **_kwargs):
            pass

        def search_mcp(self, uid, query, **kwargs):
            calls.append((uid, query, kwargs))
            return [{"id": "m1", "content": "coffee", "relevance_score": 0.9}]

    monkeypatch.setattr(service_mod, "MemoryService", _UniversalService)
    search = search_default_mcp_memories(
        uid="uid-arbitrary-account", query="coffee", limit=50, db_client=SimpleNamespace(), rollout_capabilities=None
    )
    vector = search_default_mcp_memories_vector(
        uid="uid-arbitrary-account", query="coffee", limit=50, db_client=SimpleNamespace()
    )

    assert search == [{"id": "m1", "content": "coffee", "relevance_score": 0.9}]
    assert vector.read_decision == MemoryReadDecision.USE_MEMORY
    assert vector.memories == search
    assert calls == [
        ("uid-arbitrary-account", "coffee", {"limit": 20}),
        ("uid-arbitrary-account", "coffee", {"limit": 20}),
    ]


def test_mcp_rest_routes_keep_scope_grants_and_use_universal_service():
    source = (BACKEND / "routers/mcp.py").read_text(encoding="utf-8")
    search_route = source[
        source.index('@router.get("/v1/mcp/memories/search"') : source.index('@router.get("/v1/mcp/memories"')
    ]
    list_route = source[source.index('@router.get("/v1/mcp/memories"') : source.index("class SimpleStructured")]

    assert "get_mcp_memory_default_memory_read_context" in search_route
    assert "authorize_memory_external_default_memory_read(auth_context, db_client=db)" in search_route
    # The search read is delegated to the shared registry handler, which owns
    # the MemoryService.search_mcp path for both MCP and REST.
    assert '_call_tool_handler("search_memories"' in search_route
    assert "read_default_read_rollout" not in search_route
    assert "search_default_mcp_memories_vector" not in search_route
    assert "memories_db" not in search_route
    # The list read is delegated to the shared handler core, which owns the
    # MemoryService read/collect path for both MCP and REST.
    assert "mcp_memory_handlers.memories_page_core(" in list_route
    assert "read_default_read_rollout" not in list_route
    assert "memories_db" not in list_route


def test_mcp_sse_memory_tools_keep_scope_grants_and_use_universal_service():
    source = (BACKEND / "utils/mcp_server/handlers/memories.py").read_text(encoding="utf-8")
    get_tool = source[source.index('def get_memories(') : source.index('def create_memory(')]
    search_tool = source[source.index('def search_memories(') :]

    assert "auth_context is None" in get_tool
    assert "authorize_memory_external_default_memory_read(auth_context, db_client=db)" in get_tool
    assert "memories_page_core(" in get_tool
    assert "MemoryService(db_client=db_client).read_mcp_filtered(" in source
    assert "service.read_page(" in source
    assert "collect_filtered_memories" not in source
    assert "read_default_read_rollout" not in get_tool
    assert "memories_db" not in get_tool
    assert "authorize_memory_external_default_memory_read(auth_context, db_client=db)" in search_tool
    assert "MemoryService(db_client=db).search_mcp" in search_tool
    assert "read_default_read_rollout" not in search_tool
    assert "vector_db.find_similar_memories" not in search_tool


def test_mcp_rest_memory_list_uses_single_authorization_context():
    source = (BACKEND / "routers/mcp.py").read_text(encoding="utf-8")
    profile_route = source[source.index('@router.get("/v1/mcp/profile"') : source.index("class CleanerMemory")]
    list_route = source[source.index('@router.get("/v1/mcp/memories"') : source.index("class SimpleStructured")]
    assert 'uid: str = Depends(get_uid_with_mcp_memories_read)' in profile_route
    assert 'uid: str = Depends(get_uid_from_mcp_api_key)' not in list_route
    assert (
        "auth_context: ProductAuthorizationContext = Depends(get_mcp_memory_default_memory_read_context)" in list_route
    )
    assert "uid = auth_context.uid" in list_route


def test_mcp_sse_transport_authenticates_full_api_key_context_without_inferred_scopes():
    source = (BACKEND / "utils/mcp_server/auth.py").read_text(encoding="utf-8")
    transport_source = (BACKEND / "utils/mcp_server/transport.py").read_text(encoding="utf-8")
    assert "def authenticate_api_key_auth_context(authorization: Optional[str])" in source
    assert "def authenticate_mcp_request(" in source
    assert "request: Optional[Request] = None" in source
    assert "mcp_api_key_db.get_api_key_auth_result(token)" in source
    assert 'record_api_key_repairs(key_kind="mcp", operation="auth"' in source
    assert "scopes=tuple(user_data.get(\"scopes\") or ())" in source
    assert "memory_context=_mcp_memory_context_from_auth_data(user_data)" in source
    assert (
        "auth_context = await run_blocking(db_executor, authenticate_mcp_request, authorization, request)"
        in transport_source
    )
    assert "uid = auth_context.uid" in transport_source


def test_mcp_search_projects_known_provenance_without_exposing_evidence(monkeypatch):
    from datetime import datetime, timezone
    from models.memories import MemoryDB

    captured = datetime(2026, 10, 22, tzinfo=timezone.utc)
    memory = MemoryDB(
        id='synthetic',
        uid='owner',
        content='Prefers tea',
        category='interesting',
        created_at=captured,
        updated_at=captured,
        evidence=[
            {
                'evidence_id': 'synthetic-evidence',
                'independence_group': 'synthetic-source',
                'captured_at': captured,
                'source_id': 'synthetic-source',
            }
        ],
    )
    service = object.__new__(service_mod.MemoryService)
    monkeypatch.setattr(service, 'search', lambda *a, **k: [SimpleNamespace(memory=memory, score=0.9)])
    result = service.search_mcp('owner', 'tea')
    assert result[0]['source_at'] == captured
    assert result[0]['extracted_at'] is None
    assert 'evidence' not in result[0]


def test_hosted_compatibility_list_reports_partial_read_budget(monkeypatch):
    calls = []

    class PartialService:
        def __init__(self, **kwargs):
            pass

        def read(self, uid, *, limit, offset, budget):
            assert 0 < budget.remaining_seconds <= 24
            calls.append((limit, offset))
            budget.mark_exhausted('deadline')
            return [_Memory('partial')]

    monkeypatch.setattr(memories, 'MemoryService', PartialService)
    monkeypatch.setattr(
        memories, 'authorize_memory_external_default_memory_read', lambda *args, **kwargs: SimpleNamespace(allowed=True)
    )
    result = memories.get_memories('owner', {'limit': 100}, auth_context=SimpleNamespace())
    assert calls == [(200, 0)]
    assert result['source_window_limit'] == 200
    assert result['scan_truncated'] is True
    assert result['returned_count'] == result['scanned_count'] == 1
    assert result['memories'][0]['id'] == 'partial'


@pytest.mark.parametrize('capture', [0.65, 0.8, None])
def test_mcp_read_confidence_projects_present_evidence_without_priors(capture):
    evidence = [] if capture is None else [{'capture_confidence': capture, 'independence_group': 'one'}]
    memory = {'capture_confidence': None, 'veracity': None, 'evidence': evidence}
    payload = memories._memory_list_payload(memory)
    assert payload['capture_confidence'] == capture
    assert payload['veracity'] == (compute_veracity(evidence) if evidence else None)
    assert memory['capture_confidence'] is None


def test_mcp_confidence_keeps_populated_values_and_uses_first_numeric_evidence():
    evidence = [{'capture_confidence': None}, {'capture_confidence': 0.65}, {'capture_confidence': 0.8}]
    assert memories._project_confidence({'evidence': evidence, 'veracity': 0.9}) == {
        'capture_confidence': 0.65,
        'veracity': 0.9,
    }
    assert memories._project_confidence({'evidence': evidence, 'capture_confidence': 0.2, 'veracity': 0.9}) == {
        'capture_confidence': 0.2,
        'veracity': 0.9,
    }


class _ListedMemory:
    def __init__(self, memory_id, content, **fields):
        self.payload = {"id": memory_id, "content": content, "category": "system", **fields}

    def model_dump(self, mode="json"):
        return dict(self.payload)


def _search_core_with(monkeypatch, *, indexed, listed):
    reads = []

    class _Service:
        def __init__(self, **_kwargs):
            pass

        def search_mcp(self, uid, query, **kwargs):
            return list(indexed)[: kwargs["limit"]]

        def read(self, uid, **kwargs):
            reads.append(kwargs)
            return list(listed)

    monkeypatch.setattr(memories, "MemoryService", _Service)
    return reads


def test_search_returns_a_saved_memory_for_its_exact_word_before_the_index_has_it(monkeypatch):
    # Prod 2026-12-14: a memory saved 8.5 h earlier was listed but had no index
    # entry; searching one of its words returned ten other memories.
    indexed = [
        {"id": f"old-{n}", "content": f"shipping note {n}", "category": "system", "relevance_score": 0.4}
        for n in range(10)
    ]
    listed = [
        _ListedMemory("new-1", "Paid order lines with zero stock move to Floship."),
        _ListedMemory("new-2", "Refunds should be reduced to a minimum."),
    ]
    reads = _search_core_with(monkeypatch, indexed=indexed, listed=listed)

    result = memories.search_memories_core("uid-1", "floship", limit=10)

    assert [row["id"] for row in result["memories"]] == ["new-1"] + [f"old-{n}" for n in range(9)]
    assert result["memories"][0]["relevance_score"] == 1.0
    assert result["effective_limit"] == 10
    assert len(reads) == 1 and reads[0]["limit"] == 100 and reads[0]["offset"] == 0
    assert reads[0]["budget"] is not None


def test_search_exact_word_pass_needs_every_query_word_and_whole_words(monkeypatch):
    indexed = [{"id": "old-1", "content": "indexed", "category": "system", "relevance_score": 0.5}]
    listed = [
        _ListedMemory("both", "Call link only for deals above 1000 units"),
        _ListedMemory("one", "A call with the distributor"),
        _ListedMemory("substring", "Recalled the linked item for some deals"),
    ]
    _search_core_with(monkeypatch, indexed=indexed, listed=listed)

    result = memories.search_memories_core("uid-1", "Call LINK deals", limit=5)

    assert [row["id"] for row in result["memories"]] == ["both", "old-1"]


def test_search_exact_word_pass_skips_hidden_rows_and_does_not_repeat_indexed_ones(monkeypatch):
    indexed = [{"id": "seen", "content": "tea at noon", "category": "system", "relevance_score": 0.9}]
    listed = [
        _ListedMemory("seen", "tea at noon"),
        _ListedMemory("locked", "tea later", is_locked=True),
        _ListedMemory("rejected", "tea never", user_review=False),
        _ListedMemory("closed", "tea before", invalid_at="2026-12-01T00:00:00Z"),
    ]
    _search_core_with(monkeypatch, indexed=indexed, listed=listed)

    result = memories.search_memories_core("uid-1", "tea", limit=5)

    assert [row["id"] for row in result["memories"]] == ["seen"]
    assert result["memories"][0]["relevance_score"] == 1.0


def test_search_without_a_usable_word_keeps_the_indexed_result_and_reads_no_list(monkeypatch):
    indexed = [{"id": "old-1", "content": "indexed", "category": "system", "relevance_score": 0.5}]
    reads = _search_core_with(monkeypatch, indexed=indexed, listed=[_ListedMemory("new-1", "to be or no")])

    result = memories.search_memories_core("uid-1", "to be", limit=5)

    assert result["memories"] == indexed
    assert reads == []
    empty = memories.search_memories_core("uid-1", "nothinghere", limit=5)
    assert [row["id"] for row in empty["memories"]] == ["old-1"]
