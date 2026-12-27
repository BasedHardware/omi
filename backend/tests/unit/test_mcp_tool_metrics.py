"""Unsampled per-tool Prometheus metrics for hosted MCP tools/call (synthetic calls, no IO)."""

import json
from datetime import timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from redis.exceptions import TimeoutError as RedisTimeoutError
from requests.exceptions import ReadTimeout

from database import redis_db
from utils.other import endpoints

import utils.mcp_analytics as mcp_analytics

import utils.mcp_server.transport as mcp_transport
from utils.mcp_scopes import MCP_SUPPORTED_SCOPES
from utils.conversations.search import ConversationSearchUnavailableError
from utils.mcp_server import list_metrics, search_timing, tool_metrics
from utils.mcp_server.handlers import conversations
from utils.other.list_budget import ListReadBudgetExhausted
from utils.retrieval.lexical_recall import LexicalRecallTimeout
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


def calls(*labels, reason='none'):
    return tool_metrics.MCP_TOOL_CALLS_TOTAL.labels(*labels, reason)._value.get()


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
    before = calls('search_conversations', 'other_registered', 'error', 'validation', reason='parameters')
    response = _call('search_conversations', error=ToolExecutionError('bad date', code=-32602))
    assert response['result']['isError'] is True
    assert calls('search_conversations', 'other_registered', 'error', 'validation', reason='parameters') == before + 1


@pytest.mark.parametrize(
    'code, stale, reason',
    [
        (-32001, False, 'not_found'),
        (-32002, False, 'paid_plan_required'),
        (-32602, True, 'stale_cursor'),
        (-32602, False, 'parameters'),
    ],
)
def test_validation_reason_does_not_use_error_text(code, stale, reason):
    labels = ('get_conversation_by_id', 'other_registered', 'error', 'validation')
    before = calls(*labels, reason=reason)
    error = ToolExecutionError('untrusted text', code=code, analytics_stale_cursor=stale)
    response = _call(labels[0], error=error)
    assert response['result']['isError']
    assert calls(*labels, reason=reason) == before + 1


@pytest.mark.parametrize(
    'failure, reason',
    [
        (None, 'none'),
        (conversations.conversation_markers.ConversationMarkersUnavailable('private'), 'marker_read'),
        (ListReadBudgetExhausted('documents'), 'budget'),
        (ListReadBudgetExhausted('deadline'), 'timeout'),
        (conversations.DeadlineExceeded('private'), 'timeout'),
        (RuntimeError('marker_read'), 'other'),
    ],
)
def test_hosted_list_observes_success_and_failure_once(failure, reason):
    outcome = 'error' if failure else 'success'
    labels = ('get_conversations', 'other_registered', outcome, 'internal' if failure else 'none')
    before = calls(*labels, reason=reason)
    docs = list_metrics.DOCUMENTS.labels(outcome)._sum.get()
    metrics = (list_metrics.SECONDS, list_metrics.DOCUMENTS)
    counts = [histogram_count(metric, outcome) for metric in metrics]

    def read(uid, arguments, limit, offset, budget):
        budget.charge(37)
        if failure:
            raise failure
        return {'conversations': [], 'has_more': False}

    message = {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': labels[0]}}
    with (
        patch.object(mcp_transport, 'enforce_daily_cap', return_value=None),
        patch.object(mcp_transport, 'schedule_mcp_tool_call'),
        patch.object(mcp_transport, 'schedule_mcp_tool_use_succeeded'),
        patch.object(conversations, '_list_conversations', side_effect=read),
    ):
        response = mcp_transport.handle_mcp_message(_auth(), message)['result']
    if failure:
        assert response['isError'] is True
        assert response['structuredContent']['error']['code'] == ('internal' if reason == 'other' else 'unavailable')
    else:
        assert response['structuredContent'] == {'conversations': [], 'has_more': False}
    assert calls(*labels, reason=reason) == before + 1
    assert list_metrics.DOCUMENTS.labels(outcome)._sum.get() == docs + 37
    assert [histogram_count(metric, outcome) for metric in metrics] == [n + 1 for n in counts]


def test_marker_timeout_and_broken_histogram_preserve_the_error():
    error = conversations.conversation_markers.ConversationMarkersUnavailable('private')
    error.__cause__ = TimeoutError()
    with (
        patch.object(conversations, '_list_conversations', side_effect=error),
        patch.object(list_metrics.SECONDS, 'labels', side_effect=RuntimeError('registry')),
        pytest.raises(ToolExecutionError) as caught,
    ):
        conversations.get_conversations('synthetic', {})
    assert caught.value.http_status == 503
    assert tool_metrics._failure_reason('internal', caught.value) == 'timeout'


def test_unknown_tools_collapse_to_one_label():
    before = calls('unknown', 'other_registered', 'error', 'unknown_tool')
    _call('no_such_tool_' + 'x' * 40, error=ToolExecutionError('Unknown tool', code=-32601))
    assert calls('unknown', 'other_registered', 'error', 'unknown_tool') == before + 1


def test_internal_failures_are_counted_and_still_answer():
    before = calls('get_memories', 'other_registered', 'error', 'internal', reason='other')
    response = _call('get_memories', error=RuntimeError('boom'))
    assert response['result']['isError'] is True
    assert calls('get_memories', 'other_registered', 'error', 'internal', reason='other') == before + 1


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
    before = calls('get_memories', 'other_registered', 'error', 'internal', reason='other')
    outage = HTTPException(status_code=503, detail='usage_unavailable')
    with pytest.raises(HTTPException):
        _call('get_memories', result={'memories': []}, cap=outage)
    assert calls('get_memories', 'other_registered', 'error', 'internal', reason='other') == before + 1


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


def _phase_counts():
    return {
        (sample.labels['phase'], sample.labels['outcome']): sample.value
        for metric in tool_metrics.MCP_SEARCH_PHASE_SECONDS.collect()
        for sample in metric.samples
        if sample.name.endswith('_count')
    }


@pytest.fixture
def search_call(monkeypatch):
    monkeypatch.setattr(conversations, 'pinecone_enabled', lambda: False)
    monkeypatch.setattr(conversations, 'local_date_window', lambda *a, **kw: (None, None, timezone.utc))
    monkeypatch.setattr(conversations.history_gate.HistoryGate, 'cutoff', lambda self: None)
    message = {
        'jsonrpc': '2.0',
        'id': 1,
        'method': 'tools/call',
        'params': {'name': 'search_conversations', 'arguments': {'query': 'meeting'}},
    }

    def run(*, keyword_error=None, read_error=None, cap=None, scopes=None):
        before = _phase_counts()
        durations = histogram_count(tool_metrics.MCP_TOOL_DURATION_SECONDS, 'search_conversations')
        with (
            patch.object(mcp_transport, 'enforce_daily_cap', return_value=None, side_effect=cap),
            patch.object(mcp_transport, 'schedule_mcp_tool_call'),
            patch.object(mcp_transport, 'schedule_mcp_tool_use_succeeded'),
            patch.object(
                conversations, 'keyword_search_conversation_ids', return_value=['c'], side_effect=keyword_error
            ),
            patch.object(
                conversations,
                '_read_conversations_by_id',
                return_value=[{'id': 'c', 'structured': {'title': 'meeting'}, 'transcript_segments': []}],
                side_effect=read_error,
            ),
        ):
            response = mcp_transport.handle_mcp_message(_auth(scopes=scopes), message)
        assert histogram_count(tool_metrics.MCP_TOOL_DURATION_SECONDS, 'search_conversations') == durations + 1
        return response, {k: v - before.get(k, 0) for k, v in _phase_counts().items() if v != before.get(k, 0)}

    return run


def test_search_phases_on_hosted_dispatch(search_call):
    response, phases = search_call()
    assert response['result']['structuredContent']['conversations'][0]['id'] == 'c'
    assert phases == {
        (phase, 'ok'): 1 for phase in ('admission', 'search_service', 'firestore_read', 'result_work', 'total')
    }


@pytest.mark.parametrize(
    'cause, outcome',
    [
        (ReadTimeout(), 'timeout'),
        (LexicalRecallTimeout('search timed out in the index'), 'timeout'),
        (ConversationSearchUnavailableError('Typesense search timed out in the index'), 'timeout'),
        (RuntimeError('generic failure'), 'unavailable'),
    ],
)
def test_search_phase_preserves_index_failure_through_503(search_call, cause, outcome):
    error = ConversationSearchUnavailableError('Keyword index unavailable')
    error.__cause__ = cause
    response, phases = search_call(keyword_error=error)
    assert response['result']['isError']
    assert phases == {('admission', 'ok'): 1, ('search_service', outcome): 1, ('total', outcome): 1}


@pytest.mark.parametrize('reason, outcome', [('deadline', 'timeout'), ('documents', 'unavailable')])
def test_search_hydration_failure(search_call, reason, outcome):
    response, phases = search_call(read_error=ListReadBudgetExhausted(reason))
    assert response['result']['isError']
    assert phases == {
        ('admission', 'ok'): 1,
        ('search_service', 'ok'): 1,
        ('firestore_read', outcome): 1,
        ('total', outcome): 1,
    }


def test_search_quota_outage_still_raises_503(search_call):
    before = _phase_counts()
    outage = HTTPException(503, 'usage_unavailable')
    with pytest.raises(HTTPException) as error:
        search_call(cap=outage)
    assert error.value is outage
    after = _phase_counts()
    for phase in ('admission', 'total'):
        assert after[phase, 'unavailable'] == before.get((phase, 'unavailable'), 0) + 1


@pytest.mark.parametrize(
    'kwargs', [{'cap': HTTPException(429, {'error': 'mcp_daily_cap', 'limit': 1})}, {'scopes': []}]
)
def test_search_admission_failure_stops_before_handler(search_call, kwargs):
    _, phases = search_call(**kwargs)
    assert phases == {('admission', 'unavailable'): 1, ('total', 'unavailable'): 1}


def test_search_metric_failure_leaves_response_intact(search_call):
    with patch.object(tool_metrics.MCP_SEARCH_PHASE_SECONDS, 'labels', side_effect=RuntimeError('registry')):
        response, phases = search_call()
    assert response['result']['structuredContent']['conversations'][0]['id'] == 'c'
    assert not phases


def test_search_phase_labels_and_dispatch_are_bounded():
    metric = tool_metrics.MCP_SEARCH_PHASE_SECONDS
    assert metric._labelnames == ('phase', 'outcome')
    assert tuple(metric._upper_bounds) == (0.05, 0.1, 0.25, 0.5, 1, 2, 4, 8, 16, 30, float('inf'))
    before = _phase_counts()
    _call('get_goals', result={'goals': []})
    with search_timing.phase('search_service'):
        pass  # Shared REST code outside hosted dispatch.
    tool_metrics.record_search_phase('embedding', 'ok', 1)
    tool_metrics.record_search_phase('total', 'unexpected', 1)
    assert _phase_counts() == before
