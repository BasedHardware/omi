"""MCP memory surfaces use the universal MemoryService while keeping auth wire contracts."""

from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import DeadlineExceeded

from database.conversation_markers import ConversationMarkersUnavailable
import utils.memory.memory_service as service_mod
from models.memories import compute_veracity
from utils.mcp_server import transport
from utils.mcp_server.auth import MCPAuthContext
from utils.mcp_server.errors import ToolExecutionError
from utils.mcp_server.handlers import memories
from utils.memory.default_read_rollout import MemoryReadDecision
from utils.memory.product_authorization import ProductAuthorizationContext
from utils.mcp_memories import (
    McpMemoryListResult,
    McpMemorySearchResult,
    list_default_mcp_memories,
    mcp_legacy_read_authorized,
    search_default_mcp_memories,
    search_default_mcp_memories_vector,
)
from utils.other.list_budget import ListReadBudget, ListReadBudgetExhausted

BACKEND = Path(__file__).resolve().parents[2]
MEMORY_CONTEXT = ProductAuthorizationContext(uid='owner', consumer='mcp', surface='get_memories')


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
    assert "return authenticate_mcp_request(authorization, request)" in transport_source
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


@pytest.fixture
def hosted_memory_client(monkeypatch):
    client = MagicMock()
    monkeypatch.setattr(memories, 'db', client)
    monkeypatch.setattr(
        memories, 'authorize_memory_external_default_memory_read', lambda *args, **kwargs: SimpleNamespace(allowed=True)
    )
    return client


def _linked_memory(cid):
    row = _Memory(cid)
    row.conversation_id = cid
    return row


def test_hosted_memory_deadline_after_first_marker_batch_is_retryable(hosted_memory_client, monkeypatch):
    now = [0.0]
    monkeypatch.setattr(memories, 'time', SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(memories, 'ListReadBudget', partial(ListReadBudget, clock=lambda: now[0]))

    def window(*args, **kwargs):
        now[0] += 23
        return [_linked_memory(str(i)) for i in range(31)]

    monkeypatch.setattr(memories.MemoryService, '_read_merged_window', window)
    markers = hosted_memory_client.collection.return_value.document.return_value.collection.return_value
    markers.select.return_value.limit.return_value.stream.return_value = [object()]
    markers.document.side_effect = lambda cid: SimpleNamespace(id=cid)
    stream = markers.where.return_value.select.return_value.stream

    def first_batch(**kwargs):
        refs = markers.where.call_args.kwargs['filter'].value
        now[0] += 1
        return [refs[0]]

    stream.side_effect = first_batch
    _assert_hosted_memory_retry(monkeypatch)
    stream.assert_called_once()
    assert len(markers.where.call_args.kwargs['filter'].value) == 30
    assert 0 < stream.call_args.kwargs['timeout'] <= 0.5


def _assert_hosted_memory_retry(monkeypatch):
    monkeypatch.setattr(transport, 'enforce_daily_cap', lambda uid: None)
    monkeypatch.setattr(transport, 'schedule_mcp_tool_call', MagicMock())
    exception = MagicMock()
    monkeypatch.setattr(transport.logger, 'exception', exception)
    response = transport.handle_mcp_message(
        MCPAuthContext(uid='owner', auth_type='oauth', scopes=['memories.read'], memory_context=MEMORY_CONTEXT),
        {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': 'get_memories', 'arguments': {}}},
    )
    exception.assert_not_called()
    assert response['result']['isError'] is True
    assert response['result']['structuredContent'] == {
        'error': {'code': 'unavailable', 'message': 'Memory list temporarily unavailable. Retry shortly.'}
    }


@pytest.mark.parametrize('reason', ['deadline', 'documents'])
def test_hosted_memory_window_exhausted_before_visibility(hosted_memory_client, monkeypatch, reason):
    def exhausted(*args, budget, **kwargs):
        if reason == 'documents':
            budget.charge(budget.remaining_documents)
            assert budget.remaining_documents == 0 and budget.remaining_seconds > 0
            assert not budget.truncated
        else:
            budget.mark_exhausted('deadline')
        return [_linked_memory('unchecked')]

    monkeypatch.setattr(memories.MemoryService, '_read_merged_window', exhausted)
    with pytest.raises(ToolExecutionError) as caught:
        memories.get_memories('owner', {}, MEMORY_CONTEXT)
    assert (caught.value.code, caught.value.http_status) == (-32009, 503)
    _assert_hosted_memory_retry(monkeypatch)
    hosted_memory_client.get_all.assert_not_called()


@pytest.mark.parametrize('with_prefix', [False, True])
def test_hosted_memory_exact_document_limit_preserves_empty_or_verified_rows(
    hosted_memory_client, monkeypatch, with_prefix
):
    def window(*args, budget, **kwargs):
        budget.charge(budget.remaining_documents)
        return [_Memory('manual'), _linked_memory('unchecked')] if with_prefix else []

    monkeypatch.setattr(memories.MemoryService, '_read_merged_window', window)
    result = memories.get_memories('owner', {}, MEMORY_CONTEXT)
    assert [row['id'] for row in result['memories']] == (['manual'] if with_prefix else [])
    assert 'next_cursor' not in result
    hosted_memory_client.get_all.assert_not_called()


def test_hosted_memory_window_suppresses_deleted_sources_after_retry(hosted_memory_client, monkeypatch):
    rows = [_linked_memory('deleted'), _linked_memory('visible')]
    monkeypatch.setattr(memories.MemoryService, '_read_merged_window', MagicMock(return_value=rows))
    hosted_memory_client.get_all.side_effect = [
        DeadlineExceeded('marker timeout'),
        [SimpleNamespace(id='visible', exists=False), SimpleNamespace(id='deleted', exists=True)],
    ]
    result = memories.get_memories('owner', {}, MEMORY_CONTEXT)
    assert [row['id'] for row in result['memories']] == ['visible']
    assert result['returned_count'] == result['scanned_count'] == 1


@pytest.mark.parametrize(
    'arguments, method, error',
    [
        ({}, 'read', ConversationMarkersUnavailable('private marker error')),
        ({'sort': 'updated_desc'}, 'read_page', DeadlineExceeded('private deadline')),
        ({'reviewed': True}, 'read_mcp_filtered', ListReadBudgetExhausted('documents')),
    ],
)
def test_hosted_memory_read_errors_preserve_budget_and_retry_status(
    hosted_memory_client, monkeypatch, arguments, method, error
):
    read = MagicMock(side_effect=error)
    monkeypatch.setattr(memories.MemoryService, method, read)
    with pytest.raises(ToolExecutionError) as caught:
        memories.get_memories('owner', arguments, MEMORY_CONTEXT)
    budget = read.call_args.kwargs['request_budget' if method == 'read_page' else 'budget']
    assert 0 < budget.remaining_seconds <= 24
    assert (caught.value.code, caught.value.http_status) == (-32009, 503)
    assert caught.value.__cause__ is error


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
