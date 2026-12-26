"""Unsampled per-tool Prometheus metrics for hosted MCP tools/call (synthetic calls, no IO)."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from redis.exceptions import TimeoutError as RedisTimeoutError

from database import redis_db
from utils.other import endpoints

import utils.mcp_analytics as mcp_analytics

import utils.mcp_server.transport as mcp_transport
from utils.mcp_scopes import MCP_SUPPORTED_SCOPES
from utils.mcp_server import tool_metrics
from utils.mcp_server.auth import MCPAuthContext
from utils.mcp_server.errors import ToolExecutionError


def _auth(client_id='test-client', scopes=None):
    return MCPAuthContext(
        uid='uid-metrics',
        auth_type='oauth',
        scopes=list(MCP_SUPPORTED_SCOPES if scopes is None else scopes),
        client_id=client_id,
    )


def _call(name, result=None, error=None, client_id='test-client', scopes=None, cap=None):
    message = {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': name, 'arguments': {}}}
    with (
        patch.object(mcp_transport, 'enforce_daily_cap', return_value=None, side_effect=cap),
        patch.object(mcp_transport, 'schedule_mcp_tool_call'),
        patch.object(mcp_transport, 'schedule_mcp_tool_use_succeeded'),
        patch.object(mcp_transport, 'execute_tool', return_value=result, side_effect=error),
    ):
        return mcp_transport.handle_mcp_message(_auth(client_id, scopes), message)


def calls(*labels):
    return tool_metrics.MCP_TOOL_CALLS_TOTAL.labels(*labels)._value.get()


def histogram_count(histogram, tool):
    return sum(bucket.get() for bucket in histogram.labels(tool)._buckets)


@pytest.fixture(autouse=True)
def no_posthog():
    with patch.object(mcp_analytics, 'emit_mcp_posthog_event'):
        yield


def test_success_counts_the_call_its_duration_size_and_truncation():
    tool = 'get_conversation_by_id'
    before = calls(tool, 'other_registered', 'success', 'none')
    durations = histogram_count(tool_metrics.MCP_TOOL_DURATION_SECONDS, tool)
    sizes = histogram_count(tool_metrics.MCP_TOOL_RESPONSE_CHARS, tool)
    truncated = tool_metrics.MCP_TOOL_TRUNCATED_TOTAL.labels(tool)._value.get()
    response = _call(tool, result={'conversation': {'id': 'c'}, 'truncated': True, 'next_cursor': 'x'})
    assert not response['result'].get('isError')
    assert calls(tool, 'other_registered', 'success', 'none') == before + 1
    assert histogram_count(tool_metrics.MCP_TOOL_DURATION_SECONDS, tool) == durations + 1
    assert histogram_count(tool_metrics.MCP_TOOL_RESPONSE_CHARS, tool) == sizes + 1
    assert tool_metrics.MCP_TOOL_TRUNCATED_TOTAL.labels(tool)._value.get() == truncated + 1


def test_model_visible_errors_are_counted_by_category():
    before = calls('search_conversations', 'other_registered', 'error', 'validation')
    response = _call('search_conversations', error=ToolExecutionError('bad date', code=-32602))
    assert response['result']['isError'] is True
    assert calls('search_conversations', 'other_registered', 'error', 'validation') == before + 1


def test_unknown_tools_collapse_to_one_label():
    before = calls('unknown', 'other_registered', 'error', 'unknown_tool')
    _call('no_such_tool_' + 'x' * 40, error=ToolExecutionError('Unknown tool', code=-32601))
    assert calls('unknown', 'other_registered', 'error', 'unknown_tool') == before + 1


def test_internal_failures_are_counted_and_still_answer():
    before = calls('get_memories', 'other_registered', 'error', 'internal')
    response = _call('get_memories', error=RuntimeError('boom'))
    assert response['result']['isError'] is True
    assert calls('get_memories', 'other_registered', 'error', 'internal') == before + 1


def test_a_broken_metric_never_breaks_the_tool_call():
    with patch.object(tool_metrics.MCP_TOOL_CALLS_TOTAL, 'labels', side_effect=RuntimeError('registry')):
        with patch.object(tool_metrics.MCP_TOOL_RESPONSE_CHARS, 'labels', side_effect=RuntimeError('registry')):
            response = _call('get_goals', result={'goals': []})
    assert response['result']['structuredContent'] == {'goals': []}


def test_a_full_bounded_memory_window_without_a_cursor_counts_as_a_discovery_end():
    tool = 'get_memories'
    before = tool_metrics.MCP_MEMORY_WINDOW_END_TOTAL.labels(tool)._value.get()
    _call(
        tool,
        result={
            'memories': [{'id': 'm'}],
            'has_more': False,
            'scan_truncated': True,
            'scanned_count': 100,
            'source_window_limit': 100,
        },
    )
    assert tool_metrics.MCP_MEMORY_WINDOW_END_TOTAL.labels(tool)._value.get() == before + 1


def test_a_short_memory_window_is_not_counted_as_a_discovery_end():
    tool = 'get_memories'
    before = tool_metrics.MCP_MEMORY_WINDOW_END_TOTAL.labels(tool)._value.get()
    _call(
        tool,
        result={
            'memories': [{'id': 'm'}],
            'has_more': False,
            'scan_truncated': True,
            'scanned_count': 3,
            'source_window_limit': 100,
        },
    )
    assert tool_metrics.MCP_MEMORY_WINDOW_END_TOTAL.labels(tool)._value.get() == before


def test_capped_calls_are_counted_without_a_latency_sample_from_a_handler():
    before = calls('get_memories', 'other_registered', 'error', 'capped')
    capped = HTTPException(status_code=429, detail={'error': 'mcp_daily_cap', 'limit': 1})
    response = _call('get_memories', result={'memories': []}, cap=capped)
    assert response['result']['isError'] is True
    assert calls('get_memories', 'other_registered', 'error', 'capped') == before + 1


def test_a_quota_store_outage_is_counted_before_its_503():
    before = calls('get_memories', 'other_registered', 'error', 'internal')
    outage = HTTPException(status_code=503, detail='usage_unavailable')
    with pytest.raises(HTTPException):
        _call('get_memories', result={'memories': []}, cap=outage)
    assert calls('get_memories', 'other_registered', 'error', 'internal') == before + 1


def test_scope_denials_are_counted_as_authorization_denied():
    before = calls('get_memories', 'other_registered', 'error', 'authorization_denied')
    response = _call('get_memories', result={'memories': []}, scopes=['conversations.read'])
    assert response['error']['code'] == -32003
    assert calls('get_memories', 'other_registered', 'error', 'authorization_denied') == before + 1


def test_client_family_labels_are_the_bounded_analytics_families():
    chatgpt = next(iter(mcp_analytics._CHATGPT_CLIENT_IDS))
    assert mcp_analytics.mcp_client_family('oauth', chatgpt) == 'chatgpt'
    assert mcp_analytics.mcp_client_family('oauth', 'some-registered-client') == 'other_registered'
    assert mcp_analytics.mcp_client_family('legacy_mcp_key', None) == 'api_key'
    assert mcp_analytics.mcp_client_family('firebase', None) == 'unknown'


def test_reloading_with_a_different_shape_fails_loudly():
    with pytest.raises(ValueError, match='different shape'):
        tool_metrics._registered('omi_mcp_tool_calls_total', tool_metrics.Counter, ['tool'], lambda: None)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'methods,label',
    [(('ping',), 'ping'), (('ping', 'ping'), 'batch'), (('arbitrary-client-method',), 'unknown')],
)
async def test_post_observes_request_duration_once(methods, label, capsys):
    messages = [{'jsonrpc': '2.0', 'id': index + 1, 'method': method} for index, method in enumerate(methods)]
    body = messages[0] if len(messages) == 1 else messages
    request = SimpleNamespace(json=AsyncMock(return_value=body), headers={})
    before = histogram_count(tool_metrics.MCP_REQUEST_DURATION_SECONDS, label)
    with (
        patch.object(mcp_transport, 'authenticate_mcp_request', return_value=_auth()),
        patch.object(mcp_transport, 'check_rate_limit_inline'),
        patch.object(mcp_transport, 'schedule_mcp_active'),
    ):
        response = await mcp_transport.handle_post_request(request, None, path_kind='canonical')
    assert response.status_code == 200
    assert histogram_count(tool_metrics.MCP_REQUEST_DURATION_SECONDS, label) == before + 1
    event = json.loads(capsys.readouterr().out)
    for phase in ('auth_ms', 'admission_ms', 'dispatch_ms'):
        assert isinstance(event[phase], int)
        assert event[phase] >= 0


@pytest.mark.asyncio
async def test_request_metric_failure_does_not_fail_post():
    request = SimpleNamespace(json=AsyncMock(return_value={'jsonrpc': '2.0', 'id': 1, 'method': 'ping'}), headers={})
    with (
        patch.object(mcp_transport, 'authenticate_mcp_request', return_value=_auth()),
        patch.object(mcp_transport, 'check_rate_limit_inline'),
        patch.object(mcp_transport, 'schedule_mcp_active'),
        patch.object(tool_metrics.MCP_REQUEST_DURATION_SECONDS, 'labels', side_effect=RuntimeError('registry')),
    ):
        response = await mcp_transport.handle_post_request(request, None, path_kind='canonical')
    assert response.status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'method', ['initialize', 'ping', 'server/discover', 'tools/list', 'notifications/initialized', 'tools/call']
)
async def test_dispatch_only_offloads_tools_call(method):
    auth = _auth()
    request = mcp_transport.McpRequestContext(auth_context=auth, header_version=None)
    message = {'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': {}}
    with (
        patch.object(mcp_transport, 'run_blocking', new_callable=AsyncMock, return_value={}) as worker,
        patch.object(mcp_transport, 'handle_mcp_message', return_value={}) as handler,
        patch.object(mcp_transport, '_handle_control_message', return_value={}) as control,
    ):
        assert await mcp_transport.dispatch_message(auth, message, request) == {}
    if method == 'tools/call':
        worker.assert_awaited_once_with(mcp_transport.db_executor, handler, auth, message, request)
        handler.assert_not_called()
        control.assert_not_called()
    else:
        worker.assert_not_awaited()
        handler.assert_not_called()
        control.assert_called_once_with(auth, message, request)


def test_control_messages_never_reach_tool_call():
    auth = _auth()
    request = mcp_transport.McpRequestContext(auth_context=auth, header_version=None)
    message = {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': 'get_memories'}}
    with patch.object(mcp_transport, '_handle_tool_call') as tool_call:
        response = mcp_transport._handle_control_message(auth, message, request)
    tool_call.assert_not_called()
    assert response['error']['code'] == -32601


@pytest.mark.asyncio
async def test_admission_redis_timeout_admits_and_restores_client(monkeypatch, caplog):
    def timeout(*args):
        assert redis_db.request_deadline_redis_client() is redis_db._REQUEST_DEADLINE_REDIS_CLIENT
        raise RedisTimeoutError('synthetic timeout')

    monkeypatch.setattr(endpoints, 'check_rate_limit', timeout)
    assert redis_db.request_deadline_redis_client() is redis_db.r
    await mcp_transport.run_blocking(mcp_transport.critical_executor, mcp_transport._charge_admission, 'synthetic')
    assert 'Rate limit Redis error policy=mcp:sse' in caplog.text
    with redis_db.bounded_redis():
        assert redis_db.request_deadline_redis_client() is redis_db._REQUEST_DEADLINE_REDIS_CLIENT
    assert redis_db.request_deadline_redis_client() is redis_db.r


@pytest.mark.parametrize("reason", ["response_size", "response_budget"])
def test_truncated_by_counts_once_even_with_boolean_flag(reason):
    metric = tool_metrics.MCP_TOOL_TRUNCATED_TOTAL.labels("get_memories")._value
    before = metric.get()
    for flag in (True, False):
        tool_metrics.record_tool_result("get_memories", {"truncated": flag, "truncated_by": reason}, {})
    assert metric.get() == before + 2


def test_internal_reasons_are_closed_and_count_each_failure_once():
    from database.conversation_markers import MarkerReadUnavailable
    from utils.other.list_budget import ListReadBudgetExhausted

    counter = tool_metrics.MCP_TOOL_INTERNAL_TOTAL
    assert tuple(counter._labelnames) == ('reason',)
    kinds = {'deadline', 'budget', '429', 'marker_read', 'other'}
    before = {key: counter.labels(key)._value.get() for key in kinds}
    marker = MarkerReadUnavailable('private')
    marker.__cause__ = TimeoutError('private')
    for cause in [
        marker,
        MarkerReadUnavailable('private'),
        ListReadBudgetExhausted('documents'),
        ValueError('private'),
    ]:
        error = ToolExecutionError('private', code=-32009, http_status=503)
        error.__cause__ = cause
        _call('get_conversations', error=error)
    _call('get_conversations', error=HTTPException(status_code=429, detail='private'))
    _call('get_conversations', error=ToolExecutionError('private', code=-32602))
    assert {key: counter.labels(key)._value.get() - before[key] for key in kinds} == dict.fromkeys(kinds, 1)
    assert all(sample.labels['reason'] in kinds for series in counter.collect() for sample in series.samples)


def test_missing_cause_and_cyclic_exception_chain_do_not_expose_messages():
    from utils.other.list_budget import ListReadBudgetExhausted

    error = ValueError('DeadlineExceeded 429')
    error.__cause__ = error
    assert tool_metrics._internal_reason(error) == 'other'
    assert tool_metrics._internal_reason(ListReadBudgetExhausted('deadline')) == 'deadline'
