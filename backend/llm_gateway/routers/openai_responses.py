"""Native OpenAI Responses transport over gateway-owned generation routes."""

from __future__ import annotations

import asyncio
import copy
import json
from collections.abc import AsyncGenerator, Mapping
from dataclasses import dataclass, field
from typing import Any, cast

import anyio
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.types import Receive, Scope, Send

from llm_gateway.gateway.accounting import AccountingContext, AttemptTrace, ProviderResponseMetadata, UsageStatus
from llm_gateway.gateway.accounting_sink import schedule_attempt_trace
from llm_gateway.gateway.auth import ServiceAuthDependency
from llm_gateway.gateway.cache_policy import INTERNAL_POLICY, apply_lane_cache_policy
from llm_gateway.gateway.config_loader import GatewayConfig
from llm_gateway.gateway.credentials import CredentialContext, is_fallback_eligible_by_default
from llm_gateway.gateway.errors import (
    GatewayCapabilityMismatchError,
    GatewayError,
    GatewayInvalidRequestError,
    GatewayInvalidRouteConfigError,
)
from llm_gateway.gateway.executor import (
    ProviderRegistry,
    _map_provider_failure,  # pyright: ignore[reportPrivateUsage]
    _validate_credential_mode,  # pyright: ignore[reportPrivateUsage]
    selected_route_is_lkg,
    selected_route_serving_class,
    selected_serving_route,
)
from llm_gateway.gateway.metrics import (
    observe_error,
    observe_request_rejection,
    observe_route_result,
    report_observation_failure,
    time_request,
)
from llm_gateway.gateway.output_budget import output_budget_bucket
from llm_gateway.gateway.proactivity_budget import context_from_request
from llm_gateway.gateway.providers import OpenAICompatibleChatCompletionProvider, ProviderFailure, response_metadata
from llm_gateway.gateway.request_context import request_id_for
from llm_gateway.gateway.reserved_fallback import can_try_next_provider
from llm_gateway.gateway.resolver import ResolvedRoute, resolve_response_route, select_lkg_route_for_failure
from llm_gateway.gateway.schemas import CredentialMode, FailureClass, ProviderRef, RouteArtifact, RouteServingClass
from llm_gateway.gateway.sse import SSEEventDecoder
from llm_gateway.routers.dependencies import get_gateway_config, get_provider_registry
from llm_gateway.routers.openai_common import accounting_context, error_response, request_json, resolve_credentials
from utils.llm import margin_attribution
from utils.llm.model_config import uses_explicit_cache_and_chat_sanitizer
from utils.observability.fallback import record_fallback

router = APIRouter()
API_SURFACE = 'openai_responses'
_TERMINALS = {
    'response.completed': 'none',
    'response.failed': 'response_failed',
    'response.incomplete': 'response_incomplete',
    'error': 'provider_stream_error',
}


def _provider_request(resolved: ResolvedRoute, route: RouteArtifact, ref: ProviderRef) -> dict[str, Any]:
    params = resolved.validated_request.forwarded_params
    options = route.provider_options
    defaults = {**options.get('extra_body', {}), **options}
    body = {key: defaults[key] for key in ('prompt_cache_retention', 'prompt_cache_options') if key in defaults}
    body.update(copy.deepcopy(dict(params)))
    body['model'] = ref.model
    reasoning = dict(defaults.get('reasoning', {}))
    if 'reasoning_effort' in defaults:
        reasoning.setdefault('effort', defaults['reasoning_effort'])
    reasoning.update(params.get('reasoning', {}))
    if reasoning:
        body['reasoning'] = reasoning
    if route.output_budget:
        body.setdefault('max_output_tokens', route.output_budget.max_completion_tokens)

    apply_lane_cache_policy(body, lane=route.lane_id, provider=ref.provider, model=ref.model, responses=True)
    if uses_explicit_cache_and_chat_sanitizer(ref.model):
        body.pop('prompt_cache_retention', None)
    else:
        body.pop('prompt_cache_options', None)
    return body


@dataclass
class _Invocation:
    resolved: ResolvedRoute
    credentials: CredentialContext
    context: AccountingContext
    started: float
    route: RouteArtifact
    ref: ProviderRef
    trace: AttemptTrace = field(default_factory=AttemptTrace)
    body: dict[str, Any] = field(default_factory=dict[str, Any])
    fallback: FailureClass | None = None
    ttfb: float | None = None
    finished: bool = False

    @property
    def streaming(self) -> bool:
        return self.resolved.validated_request.forwarded_params.get('stream') is True

    def record(self, outcome: str, error: str, metadata: ProviderResponseMetadata | None = None) -> None:
        self.trace.record(
            lane_id=self.route.lane_id,
            provider=self.ref.provider,
            configured_model=self.ref.model,
            route_artifact_id=self.route.route_artifact_id,
            retry_ordinal=1,
            fallback_reason=self.fallback,
            outcome=outcome,
            error_class=error,
            metadata=metadata,
            cache_policy=self.body.get(INTERNAL_POLICY),
            usage_status=(
                UsageStatus.INDETERMINATE
                if (metadata and metadata.usage and not metadata.billable_usage_complete)
                or (outcome != 'success' and not (metadata and metadata.usage))
                else None
            ),
        )

    def finish(
        self,
        error: str,
        *,
        metadata: ProviderResponseMetadata | None = None,
        failure: GatewayError | None = None,
        terminal: bool = False,
    ) -> None:
        if self.finished:
            return
        self.finished = True
        success = error == 'none'
        outcome = 'success' if success else 'cancelled' if error == 'client_cancelled' else 'error'
        if failure is None:
            self.record(outcome, error, metadata)
        try:
            schedule_attempt_trace(self.context, self.trace)
        except Exception:
            report_observation_failure(api_surface=API_SURFACE, request_id=self.context.request_id)
        try:
            initial = selected_serving_route(self.resolved)
            used_lkg = selected_route_is_lkg(self.resolved) or self.route != initial
            if self.fallback:
                record_fallback(
                    component='llm_gateway',
                    from_mode='openai',
                    to_mode='openai',
                    reason='other',
                    outcome='recovered' if success else 'exhausted',
                )
            if failure is not None:
                observe_error(
                    self.started,
                    lane_id=self.route.lane_id,
                    route_artifact_id=self.route.route_artifact_id,
                    error=failure,
                    credential_source=self.credentials.source.value,
                    request_id=self.context.request_id,
                    api_surface=API_SURFACE,
                    streaming=self.streaming,
                    used_lkg=used_lkg,
                    route_serving_class=(
                        RouteServingClass.LKG if used_lkg else selected_route_serving_class(self.resolved)
                    ),
                )
                return
            fallback = success and self.fallback is not None and (self.route != initial or self.ref != initial.primary)
            budget = self.body.get('max_output_tokens')
            observe_route_result(
                self.started,
                lane_id=self.route.lane_id,
                route_artifact_id=self.route.route_artifact_id,
                provider=self.ref.provider,
                model=self.ref.model,
                credential_source=self.credentials.source.value,
                route_serving_class=(
                    RouteServingClass.ACTUAL_FALLBACK if fallback else selected_route_serving_class(self.resolved)
                ),
                used_lkg=used_lkg,
                fallback_used=fallback,
                fallback_reason=self.fallback if fallback else None,
                fallback_from_route_artifact_id=initial.route_artifact_id if fallback else None,
                fallback_to_route_artifact_id=self.route.route_artifact_id if fallback else None,
                outcome=outcome,
                error_class=error,
                request_id=self.context.request_id,
                api_surface=API_SURFACE,
                streaming=self.streaming,
                ttfb_seconds=self.ttfb,
                phase=(
                    ('terminal_marker' if self.streaming else 'terminal')
                    if terminal
                    else ('midstream' if self.ttfb is not None else 'before_output')
                ),
                budget_source=(
                    'caller'
                    if 'max_output_tokens' in self.resolved.validated_request.forwarded_params
                    else 'route_default' if budget else 'none'
                ),
                output_budget=output_budget_bucket(budget),
            )
        except Exception:
            report_observation_failure(api_surface=API_SURFACE, request_id=self.context.request_id)


@router.post('/v1/responses', response_model=None)
async def create_response(
    request: Request,
    caller: ServiceAuthDependency,
    config: GatewayConfig = Depends(get_gateway_config),
    provider_registry: ProviderRegistry = Depends(get_provider_registry),
) -> JSONResponse | StreamingResponse:
    started = time_request()
    request_id = request_id_for(request)
    invocation = None
    try:
        resolved = resolve_response_route(config, await request_json(request))
        route = selected_serving_route(resolved)
        credentials = resolve_credentials(request, caller)
        context = accounting_context(
            request_id=request_id,
            caller=caller,
            api_surface=API_SURFACE,
            payer='byok' if credentials.mode == CredentialMode.BYOK else 'omi',
            fallback_feature=route.lane_id,
        )
        if context_from_request(request, caller, context) is not None or route.lane_id in margin_attribution.LANES:
            raise GatewayInvalidRequestError('budgeted chat requests require Chat Completions')
        if route.primary.provider != 'openai' or route.provider_options.get('reserved_capacity_only'):
            raise GatewayCapabilityMismatchError('Responses requires an OpenAI primary', param='model')
        provider = provider_registry.provider_for('openai')
        if provider is None or not hasattr(provider, 'create_response') or not hasattr(provider, 'stream_response'):
            raise GatewayInvalidRouteConfigError('Responses provider is unavailable')
        invocation = _Invocation(resolved, credentials, context, started, route, route.primary)
        return await _dispatch(invocation, cast(OpenAICompatibleChatCompletionProvider, provider))
    except GatewayError as exc:
        if invocation is not None:
            invocation.finish(exc.code.value, failure=exc)
        else:
            try:
                observe_request_rejection(
                    api_surface=API_SURFACE, error_class=exc.code.value, request_id=request_id, error=exc
                )
            except Exception:
                report_observation_failure(api_surface=API_SURFACE, request_id=request_id)
        return error_response(exc)
    except asyncio.CancelledError:
        if invocation is not None:
            invocation.finish('client_cancelled')
        raise
    except Exception:
        if invocation is not None:
            invocation.finish('unexpected_internal')
        raise


async def _dispatch(
    call: _Invocation, provider: OpenAICompatibleChatCompletionProvider
) -> JSONResponse | StreamingResponse:
    # A retry may change model or artifact, never provider protocol or payer.
    # Once the first chunk is available, the stream owns the only terminal receipt.
    timeout_ms = call.route.timeouts.request_ms
    deadline = time_request() + timeout_ms / 1000
    remaining = [ref for ref in call.route.fallbacks if ref.provider == 'openai']
    while True:
        route, ref = call.route, call.ref
        _validate_credential_mode(route, call.credentials)
        call.body = _provider_request(call.resolved, route, ref)
        try:
            if call.streaming:
                stream = provider.stream_response(
                    call.body, provider_ref=ref, credentials=call.credentials, timeout_ms=timeout_ms
                )
                first = await anext(stream, None)
                if first is None:
                    raise ProviderFailure(FailureClass.PROVIDER_5XX_OMI_PAID)
                call.ttfb = time_request() - call.started
                return _ResponseStream(call, first, stream)
            result = await provider.create_response(
                call.body, provider_ref=ref, credentials=call.credentials, timeout_ms=timeout_ms
            )
            call.finish(_TERMINALS['response.' + result['status']], metadata=result.accounting, terminal=True)
            return JSONResponse(content=dict(result))
        except ProviderFailure as exc:
            reason = exc.failure_class
            call.record('error', reason.value, exc.accounting)
            error = _map_provider_failure(exc, call.credentials, ref)
            if not (
                can_try_next_provider(route, ref, reason)
                and is_fallback_eligible_by_default(reason, route.credential_policy)
            ):
                raise error from None
            # A fallback shares the original request budget, including an LKG
            # whose own timeout may be longer than the selected route's.
            remaining_ms = int((deadline - time_request()) * 1000)
            if remaining_ms <= 0:
                raise error from None
            if remaining:
                call.ref = remaining.pop(0)
            else:
                lkg = select_lkg_route_for_failure(call.resolved, reason)
                if (
                    lkg is None
                    or lkg == route
                    or lkg.primary.provider != 'openai'
                    or lkg.provider_options.get('reserved_capacity_only')
                ):
                    raise error from None
                call.route, call.ref = lkg, lkg.primary
                remaining = [item for item in lkg.fallbacks if item.provider == 'openai']
            timeout_ms = min(remaining_ms, call.route.timeouts.request_ms)
            call.fallback = reason


class _ResponseStream(StreamingResponse):
    def __init__(self, call: _Invocation, first: bytes, upstream: AsyncGenerator[bytes, None]):
        self.call = call
        self.upstream = upstream
        super().__init__(self._chunks(first), media_type='text/event-stream')

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            # Disconnect can occur while sending headers or a yielded chunk,
            # outside the body generator. Close the primed upstream in either case.
            self.call.finish('client_cancelled')
            with anyio.CancelScope(shield=True):
                await self.upstream.aclose()

    async def _chunks(self, first: bytes) -> AsyncGenerator[bytes, None]:
        call = self.call
        decoder = SSEEventDecoder()
        try:
            chunk: bytes | None = first
            while chunk is not None:
                for event in decoder.feed(chunk):
                    if not event.data:
                        continue
                    payload = json.loads(event.data)
                    if not isinstance(payload, dict):
                        raise ValueError('invalid SSE payload')
                    payload = cast(dict[str, Any], payload)
                    kind = payload.get('type', event.event)
                    if isinstance(kind, str) and kind in _TERMINALS:
                        response = payload.get('response')
                        if kind != 'error' and not isinstance(response, dict):
                            raise ValueError('invalid terminal response')
                        metadata = (
                            response_metadata(cast(Mapping[str, Any], response), call.body, call.credentials)
                            if isinstance(response, dict)
                            else None
                        )
                        call.finish(_TERMINALS[kind], metadata=metadata, terminal=True)
                        break
                yield chunk
                if call.finished:
                    return
                chunk = await anext(self.upstream, None)
            call.finish('eof_before_terminal_marker')
        except ProviderFailure as exc:
            call.finish(
                'timeout_midstream'
                if exc.failure_class == FailureClass.TIMEOUT_BEFORE_OUTPUT
                else 'transport_midstream'
            )
        except ValueError:
            call.finish('invalid_sse_frame')
        except Exception:
            call.finish('transport_midstream')
        finally:
            call.finish('client_cancelled')
        # A normal EOF after a broken stream looks like success to SDK callers.
        # Preserve upstream events and signal a local interruption without echoing payloads.
        yield b'\n\nevent: error\ndata: {"type":"error","code":"stream_interrupted","message":"Provider stream interrupted"}\n\n'
