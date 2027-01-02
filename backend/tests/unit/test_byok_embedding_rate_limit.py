"""An exhausted user key never authorizes a platform-paid embedding."""

import asyncio
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from utils.llm import clients


@pytest.fixture
def proxy(monkeypatch):
    monkeypatch.setattr(clients, 'get_byok_key', lambda provider: 'user-key')
    monkeypatch.setattr(clients, 'handle_llm_error', Mock())
    monkeypatch.setattr(clients, 'handle_llm_error_async', AsyncMock())
    monkeypatch.setattr(clients, 'generated_compute_configured', lambda: False)
    return clients._OpenAIEmbeddingsProxy('test', Mock(), {})


@pytest.mark.parametrize('method', ['embed_query', 'embed_documents', 'aembed_query', 'aembed_documents'])
@pytest.mark.parametrize('route', ['direct', 'gateway', 'wrapper'])
@pytest.mark.parametrize('limited', [True, False], ids=['quota', 'bad-key'])
def test_retry_only_for_auth(monkeypatch, proxy, method, route, limited):
    asynchronous = method.startswith('a')
    mock = AsyncMock if asynchronous else Mock
    query = method.endswith('query')
    status = 429 if limited else 401
    monkeypatch.setattr(type(proxy), '_gateway_mode', lambda self: route == 'gateway')
    if route == 'gateway':
        request = httpx.Request('POST', 'https://example.invalid/embeddings')
        error = httpx.HTTPStatusError('refused', request=request, response=httpx.Response(status, request=request))
        provider = mock(side_effect=[error, [[0.5]]])
        name = 'ainvoke_openai_embeddings_gateway' if asynchronous else 'invoke_openai_embeddings_gateway'
        monkeypatch.setattr(clients, name, provider)
    else:
        error = RuntimeError('insufficient_quota' if limited else 'invalid_api_key')
        user = Mock()
        provider = mock(side_effect=error)
        setattr(user, method, provider)
        monkeypatch.setattr(type(proxy), '_resolve', lambda self: user)
        setattr(proxy._default, method, mock(return_value=[0.5] if query else [[0.5]]))

    call = proxy.__getattr__(method) if route == 'wrapper' else getattr(proxy, method)

    def invoke():
        result = call('example' if query else ['example'])
        return asyncio.run(result) if asynchronous else result

    if limited:
        with pytest.raises(type(error)) as caught:
            invoke()
        assert caught.value is error
    else:
        assert invoke() == ([0.5] if query else [[0.5]])
    if route == 'gateway':
        assert [c.kwargs.get('byok_api_key') for c in provider.call_args_list] == (
            ['user-key'] if limited else ['user-key', None]
        )
    else:
        provider.assert_called_once()
        assert getattr(proxy._default, method).call_count == (0 if limited else 1)


@pytest.mark.parametrize('message', ['429', 'rate_limit', 'exceeded your current quota', 'insufficient_quota'])
def test_limit_wins_over_ambiguous_permission_text(proxy, message):
    assert not proxy._is_key_failure(RuntimeError(f'permission denied: {message}'))


def test_gateway_quota_in_response_body_wins_over_forbidden(proxy):
    request = httpx.Request('POST', 'https://example.invalid/embeddings')
    response = httpx.Response(403, request=request, json={'error': {'code': 'insufficient_quota'}})
    with pytest.raises(httpx.HTTPStatusError) as caught:
        response.raise_for_status()
    assert not proxy._is_key_failure(caught.value)


@pytest.mark.parametrize(
    'message', ['401', '403 forbidden', 'incorrect api key', 'model_not_found', 'permission denied']
)
def test_access_failures_still_allow_fallback(proxy, message):
    assert proxy._is_key_failure(RuntimeError(message))
