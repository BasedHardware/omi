"""An MCP tool works again once its server does."""

from unittest.mock import AsyncMock, patch

import httpx
import pytest

import utils.http_client as http_client
import utils.retrieval.tools.app_tools as app_tools
from models.app import ChatTool

URL = 'https://mcp.example/recovery'


def _tool():
    tool = ChatTool(name='create_page', description='d', endpoint='', is_mcp=True)
    return app_tools.create_app_tool(tool, 'app-mcp', 'Mcp', mcp_server_url=URL)


@pytest.fixture(autouse=True)
def _no_storage():
    http_client._webhook_circuit_breakers.pop(URL, None)
    with (
        patch.object(app_tools, 'is_app_webhook_disabled', return_value=False),
        patch.object(app_tools, 'record_app_webhook_success'),
        patch.object(app_tools, 'record_app_webhook_failure', return_value=0),
    ):
        yield
    http_client._webhook_circuit_breakers.pop(URL, None)


@pytest.mark.asyncio
async def test_failed_test_call_does_not_switch_the_tool_off_for_good(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(http_client.time, 'monotonic', lambda: clock[0])
    request = httpx.Request('POST', URL)
    refused = httpx.HTTPStatusError('503', request=request, response=httpx.Response(503, request=request))
    call = AsyncMock(side_effect=[RuntimeError('down')] * 5 + [refused, 'back again'])
    tool = _tool()
    with patch.object(app_tools, 'call_mcp_tool', call):
        for _ in range(5):
            await tool.ainvoke({})
        clock[0] += 31
        assert 'HTTP 503' in await tool.ainvoke({})
        assert 'temporarily unavailable' in await tool.ainvoke({})
        clock[0] += 31
        assert 'back again' in await tool.ainvoke({})


@pytest.mark.asyncio
async def test_http_errors_count_as_failures():
    request = httpx.Request('POST', URL)
    refused = httpx.HTTPStatusError('503', request=request, response=httpx.Response(503, request=request))
    tool = _tool()
    with patch.object(app_tools, 'call_mcp_tool', AsyncMock(side_effect=refused)) as call:
        for _ in range(6):
            answer = await tool.ainvoke({})

    assert call.await_count == 5
    assert 'temporarily unavailable' in answer


@pytest.mark.asyncio
async def test_refused_requests_of_one_person_leave_the_tool_on_for_others():
    request = httpx.Request('POST', URL)
    refused = httpx.HTTPStatusError('403', request=request, response=httpx.Response(403, request=request))
    tool = _tool()
    with patch.object(app_tools, 'call_mcp_tool', AsyncMock(side_effect=[refused] * 6 + ['still here'])):
        for _ in range(6):
            assert 'HTTP 403' in await tool.ainvoke({})
        assert 'still here' in await tool.ainvoke({})
