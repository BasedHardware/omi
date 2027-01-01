"""Own the loop-local async transport used by a notes invocation."""

from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any, AsyncIterator
from uuid import uuid4

import anthropic
import httpx
from langchain_core.language_models import BaseChatModel
from langchain_openai import ChatOpenAI

from utils.conversations.v3 import recap_telemetry
from utils.llm.finalization_notes_operation import (
    notes_operation_active,
    route_notes_operation,
    verify_notes_receipt,
)
from utils.llm.gateway_client import GatewayContextChatOpenAI

if TYPE_CHECKING:
    from langchain_anthropic import ChatAnthropic
else:
    try:
        from langchain_anthropic import ChatAnthropic
    except ImportError:
        # Unit tests path-load this module after replacing langchain_core in
        # sys.modules. langchain_anthropic then fails importing langchain_core
        # submodules those stubs do not provide. A placeholder keeps this module
        # importable; real Anthropic models only exist when the import succeeds.
        class ChatAnthropic:  # noqa: D101
            pass


def _anthropic_client_params(model: ChatAnthropic) -> dict[str, Any]:
    """Public-field copy of ChatAnthropic's async client settings.

    The library keeps the same mapping on a protected cached property.
    Notes must not read that name: pyright treats it as private, and the
    cached client underneath it is the loop-bound pool this helper replaces.
    """
    params: dict[str, Any] = {
        'api_key': model.anthropic_api_key.get_secret_value(),
        'base_url': model.anthropic_api_url,
        'max_retries': model.max_retries,
        'default_headers': model.default_headers or None,
    }
    timeout = model.default_request_timeout
    if timeout is None or timeout > 0:
        params['timeout'] = timeout
    return params


def _isolated_anthropic(model: ChatAnthropic, transport: httpx.AsyncClient) -> ChatAnthropic:
    """Copy a BYOK Anthropic model onto a loop-local HTTP client.

    ``ChatAnthropic`` caches one process-wide async httpx pool. Notes calls
    ``asyncio.run`` once per conversation, so reusing that pool binds sockets
    to a loop that has already closed. ``cached_property`` has no setter; the
    copy's instance dict is the override, and the cached model is left untouched.
    """
    isolated = model.model_copy()
    params = _anthropic_client_params(isolated)
    params['http_client'] = transport
    isolated.__dict__['_async_client'] = anthropic.AsyncClient(**params)
    return isolated


async def _recap_request(request: httpx.Request) -> None:
    observation = recap_telemetry.admit_dispatch()
    if observation is not None:
        # The gateway records this UUID on every underlying provider attempt,
        # including its own retries/failures. The hook runs once per SDK HTTP
        # dispatch. No provider receipt means the paid count is unverified.
        gateway_request = str(uuid4())
        request.headers['X-Omi-Request-Id'] = gateway_request
        observation.record('gateway_dispatch', gateway_request=gateway_request)


@asynccontextmanager
async def isolated_notes_model(
    model: BaseChatModel, *, finalization_notes: bool = False, max_output_tokens: int | None = None
) -> AsyncIterator[BaseChatModel]:
    """Copy model configuration, never reuse/mutate its cached async connection pool.

    Inline notes runs in a short-lived worker loop and continued notes runs in
    the async coordinator. The clone keeps sockets on the invoking loop,
    preserves the gateway subclass, callbacks and request-time attribution,
    and closes its transport at the end of the invocation.
    OpenAI-compatible lanes (managed gateway and OpenAI/Gemini/OpenRouter BYOK)
    clone the OpenAI client. Anthropic BYOK is a ``ChatAnthropic`` and needs
    the same loop-local client, or conversation notes die as HTTP 500.
    """
    if not isinstance(model, (ChatOpenAI, ChatAnthropic)):
        raise TypeError('Shaped notes requires an OpenAI-compatible or Anthropic notes lane')
    # A bounded call (a held-backlog summary) is one managed provider dispatch with a hard output cap.
    if max_output_tokens is not None and not isinstance(model, GatewayContextChatOpenAI):
        raise RuntimeError('bounded notes requires the managed gateway')
    keyed = finalization_notes and notes_operation_active()
    if keyed:
        if not isinstance(model, GatewayContextChatOpenAI):
            raise RuntimeError('pinned notes requires the managed gateway')
        request_hooks = [_recap_request, route_notes_operation] if recap_telemetry.active() else [route_notes_operation]
        transport = httpx.AsyncClient(event_hooks={'request': request_hooks, 'response': [verify_notes_receipt]})
    elif recap_telemetry.active():
        if not isinstance(model, GatewayContextChatOpenAI):
            raise TypeError('Live recap requires the accounted gateway notes lane')
        transport = httpx.AsyncClient(event_hooks={'request': [_recap_request]})
    else:
        transport = httpx.AsyncClient()
    async with transport:
        if isinstance(model, ChatAnthropic):
            yield _isolated_anthropic(model, transport)
            return
        client = model.root_async_client.with_options(http_client=transport)
        if keyed or max_output_tokens is not None:
            client = client.with_options(max_retries=0)
        updates: dict[str, Any] = {
            'http_async_client': transport,
            'root_async_client': client,
            'async_client': client.chat.completions,
        }
        if keyed:
            updates['include_response_headers'] = True
        if max_output_tokens is not None:
            updates.update(max_tokens=max_output_tokens, max_retries=0)
        yield model.model_copy(update=updates)
