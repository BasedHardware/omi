"""Exercise the REST grant, registry and mixed search under one request clock."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient


@pytest.fixture(autouse=True)
def _isolate_memory_read_allowance(monkeypatch):
    from utils.memory import read_resilience

    # Earlier searches can exhaust the process-wide burst before the worker reaches the stage under test.
    monkeypatch.setattr(read_resilience, '_retry_allowance', read_resilience.RetryAllowance())


@pytest.mark.parametrize('canonical_seconds, expected_timeout', [(15, 4), (20, None)])
def test_mcp_keyword_scan_uses_remaining_request_time(monkeypatch, canonical_seconds, expected_timeout):
    from google.api_core.exceptions import DeadlineExceeded

    from config.request_clock import started_at
    from routers import mcp
    from utils.mcp_server.handlers import memories
    from utils.memory.memory_service import MemoryService, MemorySearchMatch
    from utils.other import timeout
    from utils.other.list_budget import ListReadBudget

    monkeypatch.setenv('HTTP_GET_TIMEOUT', '30')
    monkeypatch.delenv('OMI_LIST_READ_BUDGET_SECONDS', raising=False)
    monkeypatch.delenv('MEMORY_HISTORICAL_SEARCH_ENABLED', raising=False)
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(timeout, 'time', SimpleNamespace(monotonic=lambda: clock.now, time=lambda: 1000.0))
    factory = ListReadBudget.for_request
    monkeypatch.setattr(
        ListReadBudget, 'for_request', lambda request, **kw: factory(request, **dict(kw, clock=lambda: clock.now))
    )

    def auth():
        assert started_at.get() == 1000.0
        clock.now += 5
        return SimpleNamespace(uid='owner')

    def canonical(*args, **kwargs):
        clock.now += canonical_seconds
        memory = SimpleNamespace(
            id='canonical', content='tea', category=mcp.MemoryCategory.interesting, model_dump=dict
        )
        return [MemorySearchMatch(memory, 0.8)]

    def slow_stream(*, timeout, retry):
        clock.now += timeout
        raise DeadlineExceeded('slow keyword source')

    db = Mock()
    scan = (
        db.collection.return_value.document.return_value.collection.return_value.order_by.return_value.limit.return_value
    )
    scan.stream.side_effect = slow_stream
    service = MemoryService(db_client=db)
    service._canonical.search = Mock(side_effect=canonical)
    service.history.search = Mock(side_effect=AssertionError('historical vector search'))
    monkeypatch.setattr(memories, 'MemoryService', Mock(return_value=service))
    for module in (mcp, memories):
        monkeypatch.setattr(
            module, 'authorize_memory_external_default_memory_read', Mock(return_value=SimpleNamespace(allowed=True))
        )

    app = FastAPI()
    app.add_middleware(timeout.TimeoutMiddleware, methods_timeout={'GET': 30})
    app.include_router(mcp.router)
    app.dependency_overrides[mcp.get_mcp_memory_default_memory_read_context] = auth
    with TestClient(app) as client:
        response = client.get('/v1/mcp/memories/search', params={'query': 'tea'})
        assert response.status_code == 200
        assert [row['id'] for row in response.json()] == ['canonical']
        assert clock.now < 130
        if expected_timeout is None:
            scan.stream.assert_not_called()
        else:
            assert scan.stream.call_args.kwargs['timeout'] == expected_timeout
        service.history.search.assert_not_called()

        service._canonical.search.side_effect = HTTPException(503, 'unavailable')
        scan.stream.reset_mock()
        assert client.get('/v1/mcp/memories/search', params={'query': 'tea'}).status_code == 503
        scan.stream.assert_not_called()


@pytest.mark.parametrize('stage', ['queue', 'canonical', 'projection'])
def test_search_timeout_covers_queue_and_required_work(monkeypatch, stage):
    import asyncio
    from concurrent.futures import Future
    from threading import Event

    from routers import mcp
    from utils.mcp_server.handlers import memories
    from utils.memory.memory_service import MemoryService, MemorySearchMatch
    from utils.other.list_budget import ListReadBudget

    monkeypatch.setenv('HTTP_GET_TIMEOUT', '30')
    monkeypatch.delenv('OMI_LIST_READ_BUDGET_SECONDS', raising=False)
    monkeypatch.delenv('MEMORY_HISTORICAL_SEARCH_ENABLED', raising=False)
    entered, release, finished = Event(), Event(), Event()
    queued = Future()
    if stage == 'queue':
        monkeypatch.setattr(mcp.mcp_memory_search_executor, 'submit', Mock(return_value=queued))

    def stall():
        entered.set()
        try:
            assert release.wait(5)
        finally:
            finished.set()

    def canonical(*args, **kwargs):
        if stage == 'canonical':
            stall()
        memory = SimpleNamespace(
            id='canonical', content='tea', category=mcp.MemoryCategory.interesting, model_dump=dict
        )
        return [MemorySearchMatch(memory, 0.8)]

    service = MemoryService(db_client=Mock())
    service._canonical.search = Mock(side_effect=canonical)
    service.history.search = Mock(side_effect=AssertionError('historical vector search'))
    monkeypatch.setattr(memories, 'MemoryService', Mock(return_value=service))
    if stage == 'projection':
        monkeypatch.setattr(memories, '_memory_search_fields', lambda row: stall() or {})
    grant = Mock(return_value=SimpleNamespace(allowed=True))
    for module in (mcp, memories):
        monkeypatch.setattr(module, 'authorize_memory_external_default_memory_read', grant)

    # Advance directly to the timeout while the worker is queued or held at the selected stage.
    async def expire(future, timeout):
        assert timeout == 21  # 24s read + 2s for keyword fallback - 5s before dispatch
        if stage != 'queue':
            assert entered.wait(5)
        return await asyncio.wait_for(future, timeout=0)

    monkeypatch.setattr(
        mcp,
        'asyncio',
        SimpleNamespace(wait_for=expire, wrap_future=asyncio.wrap_future, TimeoutError=asyncio.TimeoutError),
    )
    factory = ListReadBudget.for_request
    monkeypatch.setattr(
        ListReadBudget, 'for_request', lambda request, **kw: factory(request, **dict(kw, clock=lambda: 105.0))
    )
    request = SimpleNamespace(state=SimpleNamespace(omi_request_started_monotonic=100.0))
    try:
        with pytest.raises(HTTPException) as error:
            asyncio.run(mcp.search_memories(query='.', request=request, auth_context=SimpleNamespace(uid='owner')))
        assert error.value.status_code == 503
        assert error.value.headers['Retry-After'] == '1'
        if stage == 'queue':
            assert queued.cancelled()
            grant.assert_not_called()
        else:
            assert grant.call_count == 2
    finally:
        release.set()
        if entered.is_set():
            assert finished.wait(5)
    service.history.search.assert_not_called()


def test_search_saturation_returns_retryable_503_without_dispatch(monkeypatch):
    import asyncio
    from threading import Event

    from routers import mcp
    from utils.executors import MonitoredThreadPoolExecutor

    assert mcp.mcp_memory_search_executor is not mcp.conversation_list_executor
    assert mcp.mcp_memory_search_executor.max_queue_size is not None
    assert not mcp.mcp_memory_search_executor.wait_on_saturation
    grant = Mock()
    monkeypatch.setattr(mcp, 'authorize_memory_external_default_memory_read', grant)
    release = Event()
    with MonitoredThreadPoolExecutor(name='test_search', max_workers=1, max_queue_size=0) as pool:
        monkeypatch.setattr(mcp, 'mcp_memory_search_executor', pool)
        pool.submit(release.wait, 5)
        try:
            with pytest.raises(HTTPException) as error:
                asyncio.run(mcp.search_memories(query='tea', auth_context=SimpleNamespace(uid='owner')))
            assert error.value.status_code == 503
            assert error.value.headers['Retry-After'] == '1'
            grant.assert_not_called()
        finally:
            release.set()
