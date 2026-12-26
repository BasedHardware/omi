from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, replace
from functools import partial
import json
import time
from typing import Any, cast

from fastapi import APIRouter, Depends, Request
import httpx
import os
from fastapi.responses import JSONResponse, Response, StreamingResponse

from utils.llm.idempotency_request import NOTES_V2_ROUTE
from utils.other.request_deadline import UPLOAD_DEADLINE_HEADER
from llm_gateway.gateway import conversation_cap, idempotency
from utils.llm import background_flex, margin_attribution
from llm_gateway.gateway.accounting import (
    AccountingContext,
    AttemptTrace,
    ProviderResponseMetadata,
    UsageStatus,
    build_accounting_event,
    cache_requested_for_openai_request,
    image_usage,
    openai_usage_from_sse_payload,
)
from llm_gateway.gateway.proactivity_budget import attempt_scope, context_from_request
from llm_gateway.gateway.accounting_sink import schedule_attempt_trace
from llm_gateway.gateway.pilot_budget import authorize_pilot, pilot_fields
from llm_gateway.gateway.dream_usage import with_dream_usage
from llm_gateway.gateway.dream_lanes import DREAM_LANES
from llm_gateway.gateway.auth import ServiceAuthDependency
from llm_gateway.gateway.config_loader import GatewayConfig
from llm_gateway.gateway.credentials import (
    CredentialContext,
    build_byok_credential_context,
    build_omi_managed_credential_context,
    parse_forwarded_byok_headers,
)
from llm_gateway.gateway.errors import (
    GatewayError,
    GatewayErrorCode,
    GatewayInvalidRouteConfigError,
    GatewayProviderFailureError,
    GatewayInvalidRequestError,
)
from llm_gateway.gateway.schemas import ProviderRejection
from llm_gateway.gateway.executor import (
    ProviderRegistry,
    execute_chat_completion,
    background_flex_limit_ms,
    V3_SUMMARY_LANE,
    _map_provider_failure,  # type: ignore[reportPrivateUsage]  # shared gateway failure mapper
    output_budget_for,
    provider_request_for,
    selected_serving_route,
    selected_serving_route_artifact_id,
    selected_route_is_lkg,
    selected_route_serving_class,
)
from llm_gateway.gateway.metrics import (
    observe_error,
    observe_image_generation,
    observe_request_rejection,
    observe_route_result,
    observe_success,
    report_observation_failure,
    time_request,
)
from llm_gateway.gateway.output_budget import OutputBudgetDecision, completion_size_bucket, output_budget_bucket
from llm_gateway.gateway.providers import ProviderFailure
from llm_gateway.gateway.request_context import request_id_for
from llm_gateway.gateway.vertex_diagnostics import vertex_attempt_scope
from llm_gateway.gateway.reserved_fallback import can_try_next_provider, record_reserved_rejection_fallback
from llm_gateway.gateway.resolver import ResolvedRoute, resolve_chat_completion_route
from llm_gateway.gateway.schemas import FailureClass, RouteArtifact, RouteServingClass
from llm_gateway.gateway.sse import SSEEvent, SSEEventDecoder
from llm_gateway.routers.dependencies import get_gateway_config, get_provider_registry

router = APIRouter()
_image_generation_client: httpx.AsyncClient | None = None

# The provider throttled the caller's own key. These reach the router as a
# credential failure, but they are not a bad credential: answering 401 tells
# callers the key is invalid and makes a transient failure look permanent.
_THROTTLED_FAILURE_CLASSES = frozenset({FailureClass.BYOK_RATE_LIMIT, FailureClass.BYOK_QUOTA})
# Keep CRLF atomic: without the atomic group, the regex engine can backtrack
# from ``\r\n`` to ``\r`` + ``\n`` and split a multi-line SSE event at its
# first line ending.


def _background_flex_budget(request: Request, service: str, lane: str) -> int | None:
    if service != 'backend':
        return None
    # Older backends could send a summary budget without enabling foreground takeover.
    header = background_flex.SUMMARY_BUDGET_HEADER if lane == V3_SUMMARY_LANE else background_flex.BUDGET_HEADER
    raw = request.headers.get(header, '')
    if not (raw.isascii() and raw.isdigit() and 1 <= len(raw) <= 6):
        return None
    budget = int(raw)
    return budget if 0 < budget <= background_flex_limit_ms(lane) else None


async def _run_upload(request: Request, deadline_ms: str, dispatch):
    """The request body is consumed. Close the provider on disconnect or deadline."""
    if not (deadline_ms.isascii() and deadline_ms.isdigit() and len(deadline_ms) <= 15):
        raise GatewayInvalidRequestError('Invalid upload deadline')
    remaining = int(deadline_ms) - time.time_ns() // 1_000_000
    if remaining <= 0:
        raise GatewayProviderFailureError('Upload expired', failure_class=FailureClass.TIMEOUT_BEFORE_OUTPUT)

    async def disconnected():
        while (await request.receive())['type'] != 'http.disconnect':
            pass

    call = asyncio.create_task(dispatch(upload_budget_ms=remaining))
    closed = asyncio.create_task(disconnected())
    try:
        done, _ = await asyncio.wait({call, closed}, timeout=remaining / 1000, return_when=asyncio.FIRST_COMPLETED)
        if call in done:
            return call.result()
        raise GatewayProviderFailureError('Upload ended', failure_class=FailureClass.TIMEOUT_BEFORE_OUTPUT)
    finally:
        for task in (closed, call):
            if not task.done():
                task.cancel()
        await asyncio.gather(closed, call, return_exceptions=True)


@router.post('/v1/chat/completions', response_model=None)
async def create_chat_completion(
    request: Request,
    caller: ServiceAuthDependency,
    config: GatewayConfig = Depends(get_gateway_config),
    provider_registry: ProviderRegistry = Depends(get_provider_registry),
) -> Response:
    if idempotency.HEADER in request.headers:
        return idempotency.reject_ordinary_post()
    return await _create_chat_completion(request, caller, config, provider_registry)


@router.post(NOTES_V2_ROUTE, response_model=None)
@router.post('/v1/chat/completions/operations', response_model=None)
async def create_keyed_chat_completion(
    request: Request,
    caller: ServiceAuthDependency,
    config: GatewayConfig = Depends(get_gateway_config),
    provider_registry: ProviderRegistry = Depends(get_provider_registry),
) -> Response:
    async def invoke(body: dict[str, Any], keyed: idempotency.KeyedRequest) -> JSONResponse:
        result = await _create_chat_completion(
            request, caller, config, provider_registry, request_body=body, keyed_request=keyed
        )
        # Keyed requests are rejected before entering the streaming branch.
        return cast(JSONResponse, result)

    return await idempotency.complete(
        request, caller, _resolve_credentials(request, caller), invoke, v2=request.url.path == NOTES_V2_ROUTE
    )


@router.get('/v1/chat/completions/operations/{key}', response_model=None)
async def get_chat_completion_operation(key: str, caller: ServiceAuthDependency) -> Response:
    return await idempotency.lookup(caller, key)


@router.get(NOTES_V2_ROUTE + '/{key}', response_model=None)
async def get_notes_completion_operation(key: str, caller: ServiceAuthDependency) -> Response:
    return await idempotency.lookup(caller, key, v2=True)


async def _create_chat_completion(
    request: Request,
    caller: ServiceAuthDependency,
    config: GatewayConfig,
    provider_registry: ProviderRegistry,
    *,
    request_body: dict[str, Any] | None = None,
    keyed_request: idempotency.KeyedRequest | None = None,
) -> JSONResponse | StreamingResponse:
    started_at = time_request()
    resolved_route = None
    credential_source = 'unknown'
    is_streaming = False
    request_id = keyed_request.key if keyed_request else request_id_for(request)
    accounting_context: AccountingContext | None = None
    v2_trace = keyed_request.trace if keyed_request else None
    attempt_trace = v2_trace if v2_trace is not None else AttemptTrace(keyed=keyed_request is not None)

    def account(context: AccountingContext) -> None:
        if keyed_request is None or v2_trace is None:
            schedule_attempt_trace(context, attempt_trace)
        elif v2_trace.attempts:
            (attempt,) = v2_trace.attempts
            if v2_trace.notes_accounting_event is None:
                idempotency.V2_POST_OUTCOMES.labels(keyed_request.environment, 'provider_dispatch').inc()
                v2_trace.notes_accounting_event = build_accounting_event(context, attempt)

    try:
        if request_body is None:
            request_body = await _request_json(request)
        resolved_route = resolve_chat_completion_route(config, request_body)
        credentials = _resolve_credentials(request, caller)
        credential_source = credentials.source.value
        accounting_context = _accounting_context(
            request_id=request_id,
            caller=caller,
            api_surface='openai_chat_completions',
            payer='byok' if credentials.mode.value == 'byok' else 'omi',
            fallback_feature=resolved_route.lane.lane_id,
        )
        attribution = pilot_fields(request, caller)
        if attribution:
            accounting_context = replace(accounting_context, **attribution)
            attempt_trace.pilot_context = accounting_context
        if caller.name == 'backend' and resolved_route.lane.lane_id in margin_attribution.LANES and not keyed_request:
            revision, input_size = margin_attribution.parse_header(request.headers.get(margin_attribution.HEADER))
            accounting_context = replace(accounting_context, margin_revision=revision, margin_input_size=input_size)
            if accounting_context.payer == 'omi':
                attempt_trace.conversation_budget = conversation_cap.budget_for(
                    caller.user_uid,
                    resolved_route.lane.lane_id,
                    request.headers.get(margin_attribution.CONVERSATION_HEADER),
                    request_body['messages'],
                )
        if keyed_request:
            accounting_context = replace(
                accounting_context,
                idempotency_scope=keyed_request.scope,
                idempotency_environment=keyed_request.environment,
            )
        proactivity = context_from_request(request, caller, accounting_context)
        if proactivity is not None and attempt_trace.pilot_context is not None:
            raise GatewayInvalidRequestError('pilot and proactivity budgets cannot be combined')
        if keyed_request and (
            proactivity is not None
            or selected_serving_route(resolved_route).primary.provider not in idempotency.PROVIDERS
        ):
            raise GatewayInvalidRequestError('idempotency requires a single-dispatch chat route')
        is_streaming = resolved_route.validated_request.forwarded_params.get('stream') is True
        if proactivity is not None and is_streaming:
            raise GatewayInvalidRequestError(
                'proactivity requires a nonstreaming exclusive budget', rejection_reason='proactivity_streaming'
            )
        if is_streaming:
            return await _streaming_response(
                resolved_route,
                credentials,
                provider_registry,
                started_at=started_at,
                request_id=request_id,
                accounting_context=accounting_context,
                attempt_trace=attempt_trace,
            )
        with attempt_scope(proactivity):
            dispatch = partial(
                execute_chat_completion,
                resolved_route,
                credentials,
                provider_registry,
                attempt_trace=attempt_trace,
                max_provider_attempts=1 if keyed_request else None,
                single_dispatch_flex=v2_trace is not None,
                background_flex_budget_ms=_background_flex_budget(request, caller.name, resolved_route.lane.lane_id),
            )
            deadline = request.headers.get(UPLOAD_DEADLINE_HEADER)
            if deadline is not None and credentials.mode.value == 'byok' and keyed_request is None:
                result = await _run_upload(request, deadline, dispatch)
            else:
                result = await dispatch()
        account(accounting_context)
        _safe_observe(
            lambda: observe_success(
                started_at,
                result,
                credential_source=credential_source,
                request_id=request_id,
                completion_size=completion_size_bucket(_completion_character_count(result.response)),
                finish_reason=_response_finish_reason(result.response),
            ),
            request_id=request_id,
            api_surface='openai_chat_completions',
        )
        return JSONResponse(
            content=with_dream_usage(result.response, resolved_route.lane.lane_id, attempt_trace),
        )
    except asyncio.CancelledError:
        if accounting_context is not None:
            account(accounting_context)
        if resolved_route is not None:
            route = selected_serving_route(resolved_route)
            _safe_observe(
                lambda: observe_route_result(
                    started_at,
                    lane_id=resolved_route.lane.lane_id,
                    route_artifact_id=route.route_artifact_id,
                    provider='none',
                    model='none',
                    credential_source=credential_source,
                    route_serving_class=selected_route_serving_class(resolved_route),
                    used_lkg=selected_route_is_lkg(resolved_route),
                    fallback_used=False,
                    fallback_reason=None,
                    outcome='cancelled',
                    error_class='client_cancelled',
                    request_id=request_id,
                    api_surface='openai_chat_completions',
                    streaming=is_streaming,
                    phase='before_output',
                ),
                request_id=request_id,
                api_surface='openai_chat_completions',
            )
        raise
    except GatewayError as exc:
        if accounting_context is not None:
            account(accounting_context)
        if resolved_route is not None:
            _safe_observe(
                lambda: observe_error(
                    started_at,
                    lane_id=resolved_route.lane.lane_id,
                    route_artifact_id=selected_serving_route_artifact_id(resolved_route),
                    error=exc,
                    credential_source=credential_source,
                    request_id=request_id,
                    streaming=is_streaming,
                    used_lkg=selected_route_is_lkg(resolved_route),
                    route_serving_class=selected_route_serving_class(resolved_route),
                ),
                request_id=request_id,
                api_surface='openai_chat_completions',
            )
        else:
            _safe_observe(
                lambda: observe_request_rejection(
                    api_surface='openai_chat_completions',
                    error_class=exc.code.value,
                    request_id=request_id,
                    error=exc,
                ),
                request_id=request_id,
                api_surface='openai_chat_completions',
            )
        if (
            exc.param == 'conversation_cap'
            and resolved_route is not None
            and resolved_route.lane.lane_id == 'omi:auto:conversation-v3-outline'
        ):
            # Existing builders fall back on empty content. An HTTP error instead
            # aborts the entire lease, including unrelated conversations in the pass.
            return _capped_outline(request_id, resolved_route.lane.lane_id, is_streaming)
        response = _error_response(exc)
        if resolved_route is not None:
            content = with_dream_usage(json.loads(bytes(response.body)), resolved_route.lane.lane_id, attempt_trace)
            return JSONResponse(status_code=response.status_code, content=content)
        return response
    except Exception:
        if accounting_context is not None:
            account(accounting_context)
        if resolved_route is not None:
            route = selected_serving_route(resolved_route)
            _safe_observe(
                lambda: observe_route_result(
                    started_at,
                    lane_id=resolved_route.lane.lane_id,
                    route_artifact_id=route.route_artifact_id,
                    provider='none',
                    model='none',
                    credential_source=credential_source,
                    route_serving_class=selected_route_serving_class(resolved_route),
                    used_lkg=selected_route_is_lkg(resolved_route),
                    fallback_used=False,
                    fallback_reason=None,
                    outcome='error',
                    error_class='unexpected_internal',
                    request_id=request_id,
                    api_surface='openai_chat_completions',
                    streaming=is_streaming,
                    phase='before_output',
                ),
                request_id=request_id,
                api_surface='openai_chat_completions',
            )
        else:
            _safe_observe(
                lambda: observe_request_rejection(
                    api_surface='openai_chat_completions',
                    error_class='unexpected_internal',
                    request_id=request_id,
                ),
                request_id=request_id,
                api_surface='openai_chat_completions',
            )
        raise


def _safe_observe(fn: Callable[[], None], *, request_id: str, api_surface: str) -> None:
    """Emit metrics without risking request-handling failures."""
    try:
        fn()
    except Exception:
        report_observation_failure(api_surface=api_surface, request_id=request_id)


async def _request_json(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except ValueError as exc:
        raise GatewayInvalidRequestError(
            'request body must be valid JSON', rejection_reason='request_body_json'
        ) from exc
    if not isinstance(body, dict):
        raise GatewayInvalidRequestError('request body must be an object', rejection_reason='request_body_object')
    return cast(dict[str, Any], body)


def _resolve_credentials(request: Request, caller: ServiceAuthDependency) -> CredentialContext:
    forwarded = parse_forwarded_byok_headers(request.headers)
    if forwarded:
        return build_byok_credential_context(caller, forwarded)
    return build_omi_managed_credential_context(caller)


def _capped_outline(request_id: str, lane: str, streaming: bool) -> JSONResponse | StreamingResponse:
    choice = {
        'index': 0,
        'finish_reason': 'conversation_cap',
        'delta' if streaming else 'message': {'role': 'assistant', 'content': ''},
    }
    body = {
        'id': request_id,
        'created': int(time.time()),
        'model': lane,
        'choices': [choice],
        'object': 'chat.completion.chunk' if streaming else 'chat.completion',
    }
    if streaming:
        return StreamingResponse(
            iter([f'data: {json.dumps(body)}\n\ndata: [DONE]\n\n']), media_type='text/event-stream'
        )
    return JSONResponse(content=body)


def _error_response(exc: GatewayError) -> JSONResponse:
    error: dict[str, object] = {
        'message': exc.message,
        'type': _error_type_for_code(exc.code, exc.failure_class),
        'param': exc.param,
        'code': exc.code.value,
    }
    if exc.failure_class is not None:
        # This is a bounded gateway-owned classifier, never an upstream body.
        # Backend composition boundaries need it to preserve intentional
        # credential policy without conflating distinct throttling failures.
        error['failure_class'] = exc.failure_class.value
    if exc.provider_rejection is not ProviderRejection.NONE:
        # Bounded gateway-owned classifier over an allowlisted param set, never
        # an upstream body. Downstream composition boundaries (file chat) need
        # it to tell request-shape 400s from unreadable user attachments.
        error['provider_rejection'] = exc.provider_rejection.value
    content: dict[str, object] = {'error': error}
    return JSONResponse(
        status_code=_status_code_for_error(exc),
        content=content,
    )


def _error_type_for_code(code: GatewayErrorCode, failure_class: FailureClass | None = None) -> str:
    """Map an internal error code to an OpenAI API error category.

    OpenAI distinguishes ``type`` (a broad error category) from ``code`` (the
    specific identifier). Without this distinction clients that categorize
    errors by ``type`` cannot classify them correctly.
    """
    if failure_class in _THROTTLED_FAILURE_CLASSES:
        return 'rate_limit_error'
    if code == GatewayErrorCode.CREDENTIAL_FAILURE:
        return 'authentication_error'
    if code in {
        GatewayErrorCode.INVALID_REQUEST,
        GatewayErrorCode.INVALID_ROUTE_CONFIG,
        GatewayErrorCode.UNSUPPORTED_MODEL,
        GatewayErrorCode.CAPABILITY_NOT_SUPPORTED,
        GatewayErrorCode.PROVIDER_REQUEST_REJECTED,
    }:
        return 'invalid_request_error'
    return 'api_error'


def _status_code_for_error(exc: GatewayError) -> int:
    if exc.failure_class in _THROTTLED_FAILURE_CLASSES:
        return 429
    if exc.code == GatewayErrorCode.MODEL_NOT_FOUND:
        return 404
    if exc.code in {
        GatewayErrorCode.INVALID_REQUEST,
        GatewayErrorCode.UNSUPPORTED_MODEL,
        GatewayErrorCode.CAPABILITY_NOT_SUPPORTED,
        GatewayErrorCode.PROVIDER_REQUEST_REJECTED,
    }:
        return 400
    if exc.code == GatewayErrorCode.CREDENTIAL_FAILURE:
        return 401
    if exc.code == GatewayErrorCode.INVALID_ROUTE_CONFIG:
        return 503
    if exc.code == GatewayErrorCode.PROVIDER_FAILURE:
        return 502
    return 500


@router.post('/v1/images/generations')
async def create_image_generation(request: Request, caller: ServiceAuthDependency):
    request_body = await _request_json(request)
    _normalize_image_request_defaults(request_body)
    request_id = request_id_for(request)
    context = _accounting_context(
        request_id=request_id,
        caller=caller,
        api_surface='openai_images_generations',
        payer='omi',
        fallback_feature='image_generation',
    )
    started_at = time_request()
    model = _string_request_value(request_body, 'model', default='unknown')
    api_key = os.getenv('OPENAI_API_KEY', '').strip()
    upstream_status = None
    retry_headers: dict[str, str] = {}
    rejection_body: object = None
    error_class = 'internal_error'
    metadata = None
    try:
        if not api_key:
            error_class = 'invalid_config'
            return JSONResponse(
                status_code=503,
                content={
                    'error': {
                        'message': 'provider request failed: invalid_config',
                        'type': 'api_error',
                        'code': 'invalid_config',
                    }
                },
            )
        response = await _get_image_generation_client().post(
            'https://api.openai.com/v1/images/generations',
            headers={'Authorization': f'Bearer {api_key}', 'Content-Type': 'application/json'},
            json=request_body,
        )
        upstream_status = response.status_code
        if upstream_status == 429 and (retry_after := response.headers.get('Retry-After')) is not None:
            retry_headers['Retry-After'] = retry_after
        body = response.json()
        if response.is_error:
            rejection_body = body
        # Keep provider outages distinguishable from an internal gateway 500.
        result = JSONResponse(
            status_code=502 if upstream_status >= 500 else upstream_status, content=body, headers=retry_headers
        )
        if response.is_success:
            metadata = ProviderResponseMetadata(
                usage=image_usage(
                    count=_int_request_value(request_body, 'n', default=1),
                    size=_string_request_value(request_body, 'size', default='auto'),
                    quality=_string_request_value(request_body, 'quality', default='auto'),
                )
            )
            error_class = 'none'
        else:
            error_class = f'provider_http_{upstream_status}'
        return result
    except (httpx.HTTPError, ValueError):
        error_class = 'transport_or_invalid_response'
        return JSONResponse(
            status_code=429 if upstream_status == 429 else 502,
            content={'error': {'message': 'provider request failed', 'type': 'api_error'}},
            headers=retry_headers,
        )
    except asyncio.CancelledError:
        error_class = 'cancelled'
        raise
    finally:
        outcome = 'success' if error_class == 'none' else 'error'
        try:
            observe_image_generation(
                started_at,
                request_id=request_id,
                model=model,
                outcome=outcome,
                error_class=error_class,
                upstream_http_status=upstream_status,
                rejection_body=rejection_body,
            )
        except Exception:
            report_observation_failure(api_surface=context.api_surface, request_id=request_id)
        trace = AttemptTrace()
        trace.record(
            provider='openai',
            configured_model=model,
            route_artifact_id=None,
            fallback_reason=None,
            retry_ordinal=1,
            outcome=outcome,
            error_class=error_class,
            usage_status=UsageStatus.INDETERMINATE if metadata is None else None,
            metadata=metadata,
        )
        schedule_attempt_trace(context, trace)


def _get_image_generation_client() -> httpx.AsyncClient:
    global _image_generation_client
    if _image_generation_client is None:
        _image_generation_client = httpx.AsyncClient(timeout=120.0)
    return _image_generation_client


async def close_image_generation_client() -> None:
    global _image_generation_client
    if _image_generation_client is not None:
        await _image_generation_client.aclose()
        _image_generation_client = None


async def _streaming_response(
    resolved_route: ResolvedRoute,
    credentials: CredentialContext,
    provider_registry: ProviderRegistry,
    *,
    started_at: float,
    request_id: str,
    accounting_context: AccountingContext,
    attempt_trace: AttemptTrace,
    max_provider_attempts: int | None = None,
) -> StreamingResponse:
    route = selected_serving_route(resolved_route)
    output_budget = output_budget_for(resolved_route, route)

    prepared = await _prepared_streaming_iterator(
        resolved_route,
        credentials,
        provider_registry,
        route,
        attempt_trace=attempt_trace,
        max_provider_attempts=max_provider_attempts,
    )
    async_iterator = _stream_with_terminal_metrics(
        prepared,
        resolved_route=resolved_route,
        credentials=credentials,
        route=route,
        started_at=started_at,
        request_id=request_id,
        output_budget=output_budget,
        accounting_context=accounting_context,
        attempt_trace=attempt_trace,
    )

    return StreamingResponse(async_iterator, media_type='text/event-stream')


@dataclass(frozen=True)
class _PreparedStream:
    first_chunk: bytes | None
    stream: AsyncIterator[bytes]
    provider: str
    model: str
    fallback_used: bool
    fallback_reason: str | None
    cache_requested: bool = False


async def _prepared_streaming_iterator(
    resolved_route: ResolvedRoute,
    credentials: CredentialContext,
    provider_registry: ProviderRegistry,
    route: RouteArtifact,
    *,
    attempt_trace: AttemptTrace,
    max_provider_attempts: int | None = None,
) -> _PreparedStream:
    last_error: GatewayError | None = None
    first_failure: str | None = None
    refs = [route.primary] if route.lane_id in DREAM_LANES else [route.primary, *route.fallbacks]
    for provider_ref in refs:
        if max_provider_attempts is not None and len(attempt_trace.attempts) >= max_provider_attempts:
            raise GatewayInvalidRequestError('provider attempt budget exhausted')
        provider = provider_registry.provider_for(provider_ref.provider)
        if provider is None:
            raise GatewayInvalidRouteConfigError(f'provider is not supported for this route: {provider_ref.provider}')
        stream_chat_completion = getattr(provider, 'stream_chat_completion', None)
        if stream_chat_completion is None:
            continue
        provider_request = provider_request_for(resolved_route, provider_ref)
        _request_stream_usage(provider_request, provider_ref.provider)
        await conversation_cap.admit(attempt_trace.conversation_budget)
        await authorize_pilot(attempt_trace, provider_ref.provider, provider_ref.model, provider_request)
        stream = stream_chat_completion(
            provider_request,
            provider_ref=provider_ref,
            credentials=credentials,
            timeout_ms=route.timeouts.request_ms,
        )
        try:
            while True:
                with vertex_attempt_scope(route, provider_ref):
                    first_chunk = await anext(stream)
                if first_chunk:
                    break
        except StopAsyncIteration:
            return _PreparedStream(
                first_chunk=None,
                stream=stream,
                provider=provider_ref.provider,
                model=provider_ref.model,
                fallback_used=first_failure is not None,
                fallback_reason=first_failure,
                cache_requested=cache_requested_for_openai_request(provider_request),
            )
        except ProviderFailure as exc:
            last_error = _map_provider_failure(exc, credentials, provider_ref)
            attempt_trace.record(
                lane_id=route.lane_id,
                cache_policy=provider_request.get('_gateway_cache_policy'),
                metadata=exc.accounting,
                provider=provider_ref.provider,
                configured_model=provider_ref.model,
                route_artifact_id=route.route_artifact_id,
                fallback_reason=first_failure,
                retry_ordinal=1,
                outcome='error',
                error_class=exc.failure_class.value,
                usage_status=UsageStatus.INDETERMINATE,
            )
            first_failure = first_failure or exc.failure_class.value
            if not can_try_next_provider(route, provider_ref, exc.failure_class):
                if provider_ref != route.primary:
                    record_reserved_rejection_fallback(route, first_failure, outcome='exhausted')
                raise last_error
            continue
        return _PreparedStream(
            first_chunk=first_chunk,
            stream=stream,
            provider=provider_ref.provider,
            model=provider_ref.model,
            fallback_used=first_failure is not None,
            fallback_reason=first_failure,
            cache_requested=cache_requested_for_openai_request(provider_request),
        )
    if last_error is not None:
        record_reserved_rejection_fallback(route, first_failure, outcome='exhausted')
        raise last_error
    raise GatewayInvalidRequestError('streaming provider adapter is not configured', param='stream')


async def _stream_with_terminal_metrics(
    prepared: _PreparedStream,
    *,
    resolved_route: ResolvedRoute,
    credentials: CredentialContext,
    route: RouteArtifact,
    started_at: float,
    request_id: str,
    output_budget: OutputBudgetDecision | None = None,
    accounting_context: AccountingContext | None = None,
    attempt_trace: AttemptTrace | None = None,
) -> AsyncIterator[bytes]:
    trace = attempt_trace or AttemptTrace()
    terminal_observed = False
    saw_output = prepared.first_chunk is not None
    terminal_marker_seen = False
    decoder = SSEEventDecoder()
    ttfb_seconds = time_request() - started_at if saw_output else None
    completion_characters = 0
    finish_reason = 'unknown'
    usage_metadata: ProviderResponseMetadata | None = None
    output_budget = output_budget or OutputBudgetDecision(source='none', max_completion_tokens=None)

    async def observe_terminal(*, outcome: str, error_class: str, phase: str) -> None:
        nonlocal terminal_observed
        if terminal_observed:
            return
        terminal_observed = True
        usage_for_trace = usage_metadata
        # Per the PR behavioral contract, actual fallback requires a subsequent
        # successful provider/route.  Only stamp the actual-fallback labels when
        # the terminal outcome is success; an error or cancellation means the
        # failover did not complete, so dashboards and ad-hoc queries must not
        # count it as a completed failover.
        completed_fallback = prepared.fallback_used and outcome == 'success'
        if prepared.fallback_used:
            record_reserved_rejection_fallback(
                route, prepared.fallback_reason, outcome='recovered' if outcome == 'success' else 'exhausted'
            )
        trace.record(
            lane_id=route.lane_id,
            provider=prepared.provider,
            configured_model=prepared.model,
            route_artifact_id=route.route_artifact_id,
            fallback_reason=prepared.fallback_reason if completed_fallback else None,
            retry_ordinal=1,
            outcome=outcome,
            error_class=error_class,
            metadata=usage_for_trace,
            usage_status=(
                UsageStatus.CONFIRMED
                if outcome == 'success' and usage_for_trace is not None and usage_for_trace.usage is not None
                else UsageStatus.NOT_REPORTED if outcome == 'success' else UsageStatus.INDETERMINATE
            ),
        )
        if accounting_context is not None:
            schedule_attempt_trace(accounting_context, trace)
        _safe_observe(
            lambda: observe_route_result(
                started_at,
                lane_id=resolved_route.lane.lane_id,
                route_artifact_id=route.route_artifact_id,
                provider=prepared.provider,
                model=prepared.model,
                credential_source=credentials.source.value,
                route_serving_class=(
                    RouteServingClass.ACTUAL_FALLBACK
                    if completed_fallback
                    else selected_route_serving_class(resolved_route)
                ),
                used_lkg=selected_route_is_lkg(resolved_route),
                fallback_used=completed_fallback,
                fallback_reason=prepared.fallback_reason if completed_fallback else None,
                fallback_from_route_artifact_id=route.route_artifact_id if completed_fallback else None,
                fallback_to_route_artifact_id=route.route_artifact_id if completed_fallback else None,
                outcome=outcome,
                error_class=error_class,
                request_id=request_id,
                api_surface='openai_chat_completions',
                streaming=True,
                phase=phase,
                ttfb_seconds=ttfb_seconds,
                budget_source=output_budget.source,
                output_budget=output_budget_bucket(output_budget.max_completion_tokens),
                completion_size=completion_size_bucket(completion_characters),
                finish_reason=finish_reason,
            ),
            request_id=request_id,
            api_surface='openai_chat_completions',
        )

    async def handle_events(frame_events: list[SSEEvent]) -> bool:
        nonlocal completion_characters, finish_reason, terminal_marker_seen, usage_metadata
        done_seen = False
        for event in frame_events:
            # SSEEvent is intentionally kept behind the decoder interface; the
            # runtime only relies on its stable data attribute here.
            data = event.data
            if data.strip() == '[DONE]':
                terminal_marker_seen = True
                done_seen = True
                await observe_terminal(outcome='success', error_class='none', phase='terminal_marker')
                continue
            payload = _stream_payload(data)
            if payload is not None:
                observed_usage = openai_usage_from_sse_payload(
                    payload,
                    cache_requested=prepared.cache_requested,
                )
                if observed_usage is not None:
                    if usage_metadata is not None and '_gateway_cache_receipt' not in payload:
                        observed_usage = replace(
                            observed_usage,
                            lane_id=usage_metadata.lane_id,
                            resolved_model=usage_metadata.resolved_model,
                            cache_mode=usage_metadata.cache_mode,
                            cacheable_prefix_tokens=usage_metadata.cacheable_prefix_tokens,
                            cache_write_tokens=usage_metadata.cache_write_tokens,
                            cache_storage_token_seconds=usage_metadata.cache_storage_token_seconds,
                            cache_operation_usage_complete=usage_metadata.cache_operation_usage_complete,
                        )
                    usage_metadata = observed_usage
            completion_characters += _stream_completion_character_count(data)
            observed_finish_reason = _stream_finish_reason(data)
            if observed_finish_reason is not None:
                finish_reason = observed_finish_reason
        return done_seen

    async def inspect_chunk(chunk: bytes) -> list[bytes]:
        await handle_events(decoder.feed(chunk))
        return [chunk]

    if prepared.first_chunk is None:
        await observe_terminal(outcome='error', error_class='empty_stream_before_output', phase='before_output')
        return

    try:
        for emitted in await inspect_chunk(prepared.first_chunk):
            yield emitted
        async for chunk in prepared.stream:
            if chunk:
                for emitted in await inspect_chunk(chunk):
                    yield emitted
    except asyncio.CancelledError:
        await observe_terminal(
            outcome='cancelled',
            error_class='client_cancelled',
            phase='midstream' if saw_output else 'before_output',
        )
        raise
    except ProviderFailure as exc:
        await observe_terminal(
            outcome='error',
            error_class=f'{exc.failure_class.value}_midstream',
            phase='midstream',
        )
        raise
    except ValueError:
        await observe_terminal(outcome='error', error_class='invalid_sse_frame', phase='midstream')
        raise
    except Exception:
        await observe_terminal(outcome='error', error_class='transport_midstream', phase='midstream')
        raise
    else:
        await handle_events(decoder.feed(b'\n\n'))
        if not terminal_marker_seen:
            await observe_terminal(outcome='error', error_class='eof_before_terminal_marker', phase='midstream')
    finally:
        if not terminal_observed:
            await observe_terminal(
                outcome='cancelled',
                error_class='consumer_abandoned_stream',
                phase='midstream' if saw_output else 'before_output',
            )


def _accounting_context(
    *,
    request_id: str,
    caller: ServiceAuthDependency,
    api_surface: str,
    payer: str,
    fallback_feature: str,
) -> AccountingContext:
    feature = caller.usage_feature or fallback_feature
    return AccountingContext.create(
        request_id=request_id,
        caller=caller.name,
        user_uid=caller.user_uid,
        feature=feature.strip(),
        api_surface=api_surface,
        payer=payer,
        app_platform=caller.app_platform,
        product_lane=caller.product_lane,
        client_platform=caller.client_platform,
    )


def _request_stream_usage(request: dict[str, Any], provider: str) -> None:
    """Request terminal usage from OpenAI-compatible providers at the gateway boundary."""
    if provider.strip().lower() not in {'openai', 'openrouter', 'perplexity'}:
        return
    existing = request.get('stream_options')
    options = dict(existing) if isinstance(existing, dict) else {}
    options['include_usage'] = True
    request['stream_options'] = options


def _string_request_value(request_body: dict[str, Any], key: str, *, default: str) -> str:
    value = request_body.get(key)
    return value.strip() if isinstance(value, str) and value.strip() else default


def _int_request_value(request_body: dict[str, Any], key: str, *, default: int) -> int:
    value = request_body.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else default


def _normalize_image_request_defaults(request_body: dict[str, Any]) -> None:
    """Make documented image API defaults explicit for request and accounting parity."""
    request_body.setdefault('size', 'auto')
    request_body.setdefault('quality', 'auto')


def _completion_character_count(response: dict[str, Any]) -> int:
    choices = response.get('choices')
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return 0
    message = choices[0].get('message')
    if not isinstance(message, dict):
        return 0
    content = message.get('content')
    return len(content) if isinstance(content, str) else 0


def _response_finish_reason(response: dict[str, Any]) -> str:
    choices = response.get('choices')
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return 'unknown'
    return _normalize_finish_reason(choices[0].get('finish_reason'))


def _stream_completion_character_count(data: str) -> int:
    payload = _stream_payload(data)
    if payload is None:
        return 0
    choices = payload.get('choices')
    if not isinstance(choices, list):
        return 0
    character_count = 0
    for choice in choices:
        if not isinstance(choice, dict):
            continue
        for field in ('delta', 'message'):
            value = choice.get(field)
            if isinstance(value, dict) and isinstance(value.get('content'), str):
                character_count += len(value['content'])
    return character_count


def _stream_finish_reason(data: str) -> str | None:
    payload = _stream_payload(data)
    if payload is None:
        return None
    choices = payload.get('choices')
    if not isinstance(choices, list):
        return None
    for choice in choices:
        if isinstance(choice, dict) and choice.get('finish_reason') is not None:
            return _normalize_finish_reason(choice.get('finish_reason'))
    return None


def _stream_payload(data: str) -> dict[str, Any] | None:
    try:
        payload = json.loads(data)
    except (TypeError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def _normalize_finish_reason(value: object) -> str:
    normalized = str(value or '').strip().lower()
    if normalized in {'stop', 'length', 'content_filter', 'tool_calls'}:
        return normalized
    return 'unknown'
