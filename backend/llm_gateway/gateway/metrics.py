from __future__ import annotations

import json
import logging
import re
import threading
import time
from typing import Protocol

from prometheus_client import Counter, Gauge, Histogram

from utils.llm import margin_attribution
from llm_gateway.gateway.accounting import AccountingEvent, rate_card_for
from llm_gateway.gateway.config_loader import GatewayConfig
from llm_gateway.gateway.errors import GatewayError, GatewayErrorCode, INVALID_REQUEST_REJECTION_CODES
from llm_gateway.gateway.output_budget import OutputBudgetDecision, output_budget_bucket
from llm_gateway.gateway.schemas import FailureClass, ProviderRejection, RouteServingClass
from utils.observability.reasons import ConvStructureFlexFallbackReason

logger = logging.getLogger(__name__)

_OBSERVATION_WARNING_INTERVAL_SECONDS = 60.0
_observation_warning_lock = threading.Lock()
_last_observation_warning_at = 0.0

_REQUEST_LABELS = [
    'lane_id',
    'route_artifact_id',
    'provider',
    'model',
    'credential_source',
    'api_surface',
    'streaming',
    'phase',
    'route_serving_class',
    'used_lkg',
    'fallback_used',
    'fallback_reason',
    'fallback_from_route_artifact_id',
    'fallback_to_route_artifact_id',
    'outcome',
    'error_class',
    'provider_rejection',
    'budget_source',
    'output_budget',
    'completion_size',
    'finish_reason',
]

REQUEST_LATENCY_SECONDS = Histogram(
    'llm_gateway_request_latency_seconds',
    'LLM gateway request latency by route selection and terminal outcome',
    _REQUEST_LABELS,
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 20, 40, 60, 120, 180, 300),
)

REQUESTS_TOTAL = Counter(
    'llm_gateway_requests_total',
    'LLM gateway requests by route selection and terminal outcome',
    [*_REQUEST_LABELS, 'upstream_http_status'],
)

AUTH_REJECTIONS_TOTAL = Counter(
    'llm_gateway_auth_rejections_total',
    'LLM gateway service-auth rejections by bounded reason',
    ['reason'],
)

REQUEST_REJECTIONS_TOTAL = Counter(
    'llm_gateway_request_rejections_total',
    'LLM gateway request rejections before a route is selected',
    ['api_surface', 'error_class'],
)

# A zero must be scraped before the first rejection for increase() to see it.
for _surface in ('openai_chat_completions', 'openai_embeddings', 'openrouter_systemone', 'anthropic_messages'):
    REQUEST_REJECTIONS_TOTAL.labels(api_surface=_surface, error_class='invalid_request')

LUNA_UNSUPPORTED_PARAMS_DROPPED_TOTAL = Counter(
    'llm_gateway_luna_unsupported_params_dropped_total',
    'OpenAI request parameters omitted because gpt-6-luna does not accept them',
    ['param'],
)

FINALIZATION_FLEX_LANES = frozenset({'omi:auto:conv-structure', 'omi:auto:memory-l1'})
LIVE_CLOSE_FLEX_ARMS = frozenset({'control', 'treatment'})

BACKGROUND_FLEX_HEADER_TOTAL = Counter(
    'llm_gateway_background_flex_header_total',
    'Finalization-lane request budget header outcomes',
    ['lane_id', 'outcome'],
)
BACKGROUND_FLEX_DECISION_TOTAL = Counter(
    'llm_gateway_background_flex_decision_total',
    'Finalization-lane scoped Flex eligibility decisions',
    ['lane_id', 'outcome'],
)
BACKGROUND_FLEX_DISPATCH_TOTAL = Counter(
    'llm_gateway_background_flex_dispatch_total',
    'Finalization-lane scoped Flex provider dispatches',
    ['lane_id', 'attempt'],
)
LIVE_CLOSE_FLEX_ATTEMPTS_TOTAL = Counter(
    'llm_gateway_live_close_flex_attempts_total',
    'Platform-paid provider attempts in the live-close experiment',
    ['lane_id', 'arm', 'attempt', 'outcome', 'traffic_type', 'cost_status'],
)
LIVE_CLOSE_FLEX_COST_MICRO_USD_TOTAL = Counter(
    'llm_gateway_live_close_flex_cost_micro_usd_total',
    'Estimated platform-paid provider cost in the live-close experiment',
    ['lane_id', 'arm', 'traffic_type'],
)

FLEX_FIRST_TOTAL = Counter(
    'llm_gateway_flex_first_total',
    'Flex-first provider attempts and terminal outcomes by lane',
    ['lane_id', 'outcome'],
)

FLEX_FALLBACK_REASON_TOTAL = Counter(
    'llm_gateway_flex_fallback_reason_total',
    'Flex-to-Standard fallbacks by lane and bounded reason',
    ['lane_id', 'reason'],
)

CONV_STRUCTURE_FLEX_FALLBACK_REASON_TOTAL = Counter(
    'llm_gateway_conv_structure_flex_fallback_reason_total',
    'Conversation structure Flex-to-Standard fallbacks by bounded reason',
    ['reason'],
)

# Expose zero-count buckets before their first fallback so increase() can see it.
CONV_STRUCTURE_FLEX_FALLBACK_REASON_TOTAL.labels(reason=ConvStructureFlexFallbackReason.TIMEOUT)
CONV_STRUCTURE_FLEX_FALLBACK_REASON_TOTAL.labels(reason=ConvStructureFlexFallbackReason.HTTP_429)
CONV_STRUCTURE_FLEX_FALLBACK_REASON_TOTAL.labels(reason=ConvStructureFlexFallbackReason.OTHER)

STREAM_TTFB_SECONDS = Histogram(
    'llm_gateway_stream_ttfb_seconds',
    'Time to first non-empty stream chunk by bounded API surface, provider, and credential source',
    ['api_surface', 'provider', 'credential_source'],
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 20, 40, 60, 120),
)

ACCOUNTING_EVENTS_TOTAL = Counter(
    'llm_gateway_accounting_events_total',
    'LLM gateway accounting-event delivery by bounded provider and accounting state',
    ['api_surface', 'provider', 'payer', 'usage_status', 'cost_status', 'delivery'],
)

KEYED_PROVIDER_ATTEMPTS_TOTAL = Counter(
    'llm_gateway_keyed_provider_attempts_total',
    'Keyed provider attempts before dispatch',
)
KEYED_ACCOUNTING_DELIVERY_TOTAL = Counter(
    'llm_gateway_keyed_accounting_delivery_total',
    'Accounting event delivery for keyed chat provider attempts',
    ['delivery'],
)

# Only newly persisted events contribute. Delivery failures/drops remain visible
# in ACCOUNTING_EVENTS_TOTAL; duplicate persistence never bills a second time.
_SPEND_LABELS = ['lane_id', 'api_surface', 'provider', 'model', 'payer', 'traffic_type']
_spend_lane_ids: frozenset[str] = frozenset()
_spend_model_ids: frozenset[tuple[str, str]] = frozenset()
ACCOUNTED_ATTEMPTS_TOTAL = Counter(
    'llm_gateway_accounted_attempts_total',
    'Newly persisted provider attempts by usage and cost coverage (not vendor invoices)',
    [*_SPEND_LABELS, 'usage_status', 'cost_status'],
)
ACCOUNTED_TOKENS_TOTAL = Counter(
    'llm_gateway_accounted_tokens_total',
    'Reported token classes on newly persisted attempts; reasoning overlaps billable output',
    [*_SPEND_LABELS, 'token_type'],
)
ESTIMATED_COST_MICRO_USD_TOTAL = Counter(
    'llm_gateway_estimated_cost_micro_usd_total',
    'Rate-card estimated Omi cost on newly persisted attempts, never invoice-backed savings',
    [*_SPEND_LABELS, 'rate_card_id'],
)

MARGIN_ATTEMPTS_TOTAL = Counter(
    'llm_gateway_margin_attempts_total',
    'Omi-paid conversation attempts by completion cohort and rate-card coverage',
    ['lane_id', 'revision', 'input_size', 'cost_status'],
)
MARGIN_COST_MICRO_USD_TOTAL = Counter(
    'llm_gateway_margin_cost_micro_usd_total',
    'Rate-card estimated Omi-paid conversation cost by completion cohort',
    ['lane_id', 'revision', 'input_size'],
)

GATEWAY_CONFIG_INFO = Gauge(
    'llm_gateway_config_info',
    'Immutable gateway build and route/config artifact identity',
    ['build_identity', 'lane_id', 'route_role', 'route_artifact_id', 'artifact_digest'],
)


class ExecutorResultLike(Protocol):
    @property
    def lane_id(self) -> str: ...

    @property
    def selected_route_artifact_id(self) -> str: ...

    @property
    def selected_provider(self) -> str: ...

    @property
    def selected_model(self) -> str: ...

    @property
    def fallback_used(self) -> bool: ...

    @property
    def fallback_reason(self) -> FailureClass | None: ...

    @property
    def fallback_from_route_artifact_id(self) -> str | None: ...

    @property
    def fallback_to_route_artifact_id(self) -> str | None: ...

    @property
    def used_lkg(self) -> bool: ...

    @property
    def route_serving_class(self) -> RouteServingClass: ...

    @property
    def output_budget(self) -> OutputBudgetDecision: ...


def observe_success(
    started_at: float,
    result: ExecutorResultLike,
    *,
    credential_source: str,
    request_id: str,
    api_surface: str = 'openai_chat_completions',
    completion_size: str = 'unknown',
    finish_reason: str = 'unknown',
) -> None:
    observe_route_result(
        started_at,
        lane_id=result.lane_id,
        route_artifact_id=result.selected_route_artifact_id,
        provider=result.selected_provider,
        model=result.selected_model,
        credential_source=credential_source,
        route_serving_class=result.route_serving_class,
        used_lkg=result.used_lkg,
        fallback_used=result.fallback_used,
        fallback_reason=result.fallback_reason,
        fallback_from_route_artifact_id=result.fallback_from_route_artifact_id,
        fallback_to_route_artifact_id=result.fallback_to_route_artifact_id,
        outcome='success',
        error_class='none',
        request_id=request_id,
        api_surface=api_surface,
        streaming=False,
        phase='terminal',
        budget_source=result.output_budget.source,
        output_budget=output_budget_bucket(result.output_budget.max_completion_tokens),
        completion_size=completion_size,
        finish_reason=finish_reason,
    )


def observe_error(
    started_at: float,
    *,
    lane_id: str,
    route_artifact_id: str,
    error: GatewayError,
    credential_source: str,
    request_id: str,
    api_surface: str = 'openai_chat_completions',
    streaming: bool = False,
    used_lkg: bool = False,
    route_serving_class: RouteServingClass | str = RouteServingClass.ACTIVE,
) -> None:
    observe_route_result(
        started_at,
        lane_id=lane_id,
        route_artifact_id=route_artifact_id,
        provider=error.provider,
        model=error.model,
        credential_source=credential_source,
        route_serving_class=route_serving_class,
        used_lkg=used_lkg,
        fallback_used=False,
        fallback_reason=error.failure_class,
        fallback_from_route_artifact_id=None,
        fallback_to_route_artifact_id=None,
        outcome='error',
        error_class=error.code.value,
        provider_rejection=error.provider_rejection,
        request_id=request_id,
        api_surface=api_surface,
        streaming=streaming,
        phase='before_output',
        rejection_reason=invalid_request_reason(error),
        upstream_http_status=error.upstream_http_status,
    )


_IMAGE_ERROR_CODES = frozenset(
    {
        'billing_hard_limit_reached',
        'content_policy_violation',
        'insufficient_quota',
        'invalid_api_key',
        'invalid_parameter',
        'invalid_type',
        'invalid_value',
        'missing_required_parameter',
        'model_not_found',
        'organization_verification_required',
        'rate_limit_exceeded',
        'unknown_parameter',
        'unsupported_parameter',
    }
)
_IMAGE_ERROR_TYPES = frozenset({'api_error', 'invalid_request_error', 'rate_limit_error', 'server_error'})
_IMAGE_ERROR_PARAMS = frozenset(
    {
        'model',
        'n',
        'prompt',
        'quality',
        'size',
        'response_format',
        'output_format',
        'background',
        'user',
    }
)


def _image_rejection_details(body: object) -> tuple[str, dict[str, str]]:
    # Provider errors can echo input in any field. Keep only known wire values
    # and recognize fixed provider message prefixes without copying their text.
    if not isinstance(body, dict) or not isinstance(error := body.get('error'), dict):
        return 'unknown', {}
    fields = {}
    for field, allowed in (('code', _IMAGE_ERROR_CODES), ('type', _IMAGE_ERROR_TYPES), ('param', _IMAGE_ERROR_PARAMS)):
        value = error.get(field)
        if isinstance(value, str) and value in allowed:
            fields[field] = value
    message = error.get('message')
    if isinstance(message, str) and message.startswith('Your organization must be verified'):
        fields['message'] = 'organization_verification_required'
    reason = fields.get('message') or fields.get('code') or fields.get('type') or 'unknown'
    return reason, fields


def observe_image_generation(
    started_at: float,
    *,
    request_id: str,
    model: str,
    outcome: str,
    error_class: str,
    upstream_http_status: int | None,
    rejection_body: object,
) -> None:
    observe_route_result(
        started_at,
        lane_id='unknown',
        route_artifact_id='unknown',
        provider='openai',
        model='gpt-image-1' if model == 'gpt-image-1' else 'unknown',
        credential_source='omi_managed',
        used_lkg=False,
        fallback_used=False,
        fallback_reason=None,
        outcome=outcome,
        error_class=error_class,
        request_id=request_id,
        api_surface='openai_images_generations',
        streaming=False,
        phase='terminal',
        upstream_http_status=upstream_http_status,
        image_rejection=(
            _image_rejection_details(rejection_body)
            if upstream_http_status is not None and upstream_http_status >= 400
            else None
        ),
    )


def observe_route_result(
    started_at: float,
    *,
    lane_id: str,
    route_artifact_id: str,
    provider: str,
    model: str,
    credential_source: str,
    route_serving_class: RouteServingClass | str = RouteServingClass.ACTIVE,
    used_lkg: bool,
    fallback_used: bool,
    fallback_reason: FailureClass | str | None,
    fallback_from_route_artifact_id: str | None = None,
    fallback_to_route_artifact_id: str | None = None,
    outcome: str,
    error_class: str,
    request_id: str,
    api_surface: str,
    streaming: bool,
    phase: str,
    provider_rejection: ProviderRejection | str = ProviderRejection.NONE,
    ttfb_seconds: float | None = None,
    budget_source: str = 'none',
    output_budget: str = 'none',
    completion_size: str = 'unknown',
    finish_reason: str = 'unknown',
    rejection_reason: str = 'none',
    upstream_http_status: int | None = None,
    image_rejection: tuple[str, dict[str, str]] | None = None,
) -> None:
    labels = {
        'lane_id': _bounded(lane_id),
        'route_artifact_id': _bounded(route_artifact_id),
        'provider': _bounded(provider),
        'model': _bounded(model),
        'credential_source': _bounded(credential_source),
        'api_surface': _bounded(api_surface),
        'streaming': _bool_label(streaming),
        'phase': _bounded(phase),
        'route_serving_class': _route_serving_class_label(route_serving_class),
        'used_lkg': _bool_label(used_lkg),
        'fallback_used': _bool_label(fallback_used),
        'fallback_reason': _enum_label(fallback_reason, default='none'),
        'fallback_from_route_artifact_id': _optional_identity_label(fallback_from_route_artifact_id),
        'fallback_to_route_artifact_id': _optional_identity_label(fallback_to_route_artifact_id),
        'outcome': _bounded(outcome),
        'error_class': _bounded(error_class),
        'provider_rejection': _provider_rejection_label(provider_rejection),
        'budget_source': _budget_source_label(budget_source),
        'output_budget': _output_budget_label(output_budget),
        'completion_size': _completion_size_label(completion_size),
        'finish_reason': _finish_reason_label(finish_reason),
    }
    REQUESTS_TOTAL.labels(**labels, upstream_http_status=_http_status_label(upstream_http_status)).inc()
    REQUEST_LATENCY_SECONDS.labels(**labels).observe(time.monotonic() - started_at)
    if streaming and ttfb_seconds is not None:
        STREAM_TTFB_SECONDS.labels(
            api_surface=labels['api_surface'],
            provider=labels['provider'],
            credential_source=labels['credential_source'],
        ).observe(ttfb_seconds)
    terminal_log = logger.warning if outcome == 'error' else logger.info
    if image_rejection is not None:
        safe_reason, error_fields = image_rejection
        rejection_suffix = f' upstream_error={json.dumps(error_fields, separators=(",", ":"))}'
    else:
        safe_reason = _safe_rejection_reason(rejection_reason) if error_class == 'invalid_request' else 'none'
        rejection_suffix = ''
    terminal_log(
        'llm_gateway_terminal request_id=%s surface=%s streaming=%s phase=%s lane=%s route=%s provider=%s '
        'model=%s credential_source=%s outcome=%s error_class=%s route_serving_class=%s failure_class=%s '
        'fallback_used=%s fallback_from=%s fallback_to=%s '
        'provider_rejection=%s '
        'budget_source=%s output_budget=%s completion_size=%s finish_reason=%s ttfb_seconds=%s rejection_reason=%s '
        'upstream_http_status=%s%s',
        request_id,
        _bounded(api_surface),
        _bool_label(streaming),
        _bounded(phase),
        labels['lane_id'],
        labels['route_artifact_id'],
        labels['provider'],
        labels['model'],
        labels['credential_source'],
        labels['outcome'],
        labels['error_class'],
        labels['route_serving_class'],
        labels['fallback_reason'],
        labels['fallback_used'],
        labels['fallback_from_route_artifact_id'],
        labels['fallback_to_route_artifact_id'],
        labels['provider_rejection'],
        labels['budget_source'],
        labels['output_budget'],
        labels['completion_size'],
        labels['finish_reason'],
        f'{ttfb_seconds:.6f}' if ttfb_seconds is not None else 'none',
        safe_reason,
        (upstream_http_status if type(upstream_http_status) is int and 100 <= upstream_http_status <= 599 else 'none'),
        rejection_suffix,
    )


def observe_auth_rejection(reason: str) -> None:
    AUTH_REJECTIONS_TOTAL.labels(reason=_bounded(reason)).inc()


def observe_request_rejection(
    *, api_surface: str, error_class: str, request_id: str, error: GatewayError | None = None
) -> None:
    surface_label = _bounded(api_surface)
    error_label = _bounded(error_class)
    REQUEST_REJECTIONS_TOTAL.labels(api_surface=surface_label, error_class=error_label).inc()
    logger.warning(
        'llm_gateway_request_rejected request_id=%s surface=%s error_class=%s rejection_reason=%s',
        request_id,
        surface_label,
        error_label,
        (
            invalid_request_reason(error)
            if error is not None
            else ('unknown' if error_class == 'invalid_request' else 'none')
        ),
    )


def observe_accounting_event(event: AccountingEvent, *, delivery: str) -> None:
    """Observe accounting delivery without user, request, or model labels."""
    delivery_label = (
        delivery if delivery in {'written', 'duplicate', 'failed', 'dropped', 'account_deleted'} else 'unknown'
    )
    ACCOUNTING_EVENTS_TOTAL.labels(
        api_surface=_bounded(event.api_surface),
        provider=_bounded(event.provider),
        payer=_bounded(event.payer),
        usage_status=_bounded(event.usage_status.value),
        cost_status=_bounded(event.cost_status.value),
        delivery=delivery_label,
    ).inc()
    if event.idempotency_scope is not None:
        KEYED_ACCOUNTING_DELIVERY_TOTAL.labels(delivery_label).inc()
    if delivery_label == 'written':
        observe_accounted_spend(event)


def observe_accounted_spend(event: AccountingEvent) -> None:
    """Expose ledger coverage and reported units without customer identifiers.

    This runs after persistence, outside response latency. Missing usage/cost
    stays a coverage count, never an invented zero-dollar estimate. The existing
    LLM_GATEWAY_ACCOUNTING_ENABLED switch also disables this observation path.
    """
    model = (event.resolved_model or event.configured_model).strip()
    known_model = (event.provider, model) in _spend_model_ids or rate_card_for(event.provider, model) is not None
    complete = event.unit_type != 'tokens' or event.billable_usage_complete
    labels = {
        'lane_id': event.lane_id if event.lane_id in _spend_lane_ids else 'unknown',
        'api_surface': (
            event.api_surface
            if event.api_surface
            in {
                'openai_chat_completions',
                'openai_embeddings',
                'openai_images_generations',
                'openrouter_systemone',
                'anthropic_messages',
            }
            else 'unknown'
        ),
        'provider': (
            event.provider
            if event.provider in {'openai', 'gemini', 'anthropic', 'openrouter', 'perplexity'}
            else 'unknown'
        ),
        'model': model if known_model else 'unknown',
        'payer': event.payer if event.payer in {'omi', 'byok'} else 'unknown',
        'traffic_type': (
            event.traffic_type.lower()
            if event.traffic_type
            and event.traffic_type.lower()
            in {'default', 'standard', 'flex', 'batch', 'priority', 'on_demand', 'provisioned_throughput'}
            else 'unknown'
        ),
    }
    cost_status = event.cost_status.value if complete or event.cost_status.value != 'estimated' else 'indeterminate'
    ACCOUNTED_ATTEMPTS_TOTAL.labels(
        **labels,
        usage_status=(
            event.usage_status.value if complete or event.usage_status.value != 'confirmed' else 'indeterminate'
        ),
        cost_status=cost_status,
    ).inc()
    if complete and event.usage_status.value == 'confirmed' and event.unit_type == 'tokens':
        for token_type, value in {
            'prompt': event.prompt_tokens,
            'uncached_input': event.uncached_input_tokens,
            'cached_input': event.cached_input_tokens,
            'cache_write': event.cache_write_tokens,
            'tool_use_prompt': event.tool_use_prompt_tokens,
            'output': (
                event.output_tokens
                if event.output_tokens_include_reasoning
                else event.output_tokens + event.reasoning_tokens
            ),
            'reasoning': event.reasoning_tokens,
        }.items():
            ACCOUNTED_TOKENS_TOTAL.labels(**labels, token_type=token_type).inc(max(value, 0))
    price = event.estimated_cost_micro_usd if cost_status == 'estimated' and event.payer == 'omi' else None
    if price is not None:
        ESTIMATED_COST_MICRO_USD_TOTAL.labels(**labels, rate_card_id=_bounded(event.rate_card_id or 'unknown')).inc(
            max(price, 0)
        )
    if (
        event.payer == 'omi'
        and event.lane_id in FINALIZATION_FLEX_LANES
        and event.live_close_flex_arm in LIVE_CLOSE_FLEX_ARMS
    ):
        cohort = {
            'lane_id': event.lane_id,
            'arm': event.live_close_flex_arm,
            'traffic_type': labels['traffic_type'],
        }
        LIVE_CLOSE_FLEX_ATTEMPTS_TOTAL.labels(
            **cohort,
            attempt='first' if event.provider_attempt_ordinal == 1 else 'retry',
            outcome='success' if event.outcome == 'success' else 'error',
            cost_status=cost_status,
        ).inc()
        if price is not None:
            LIVE_CLOSE_FLEX_COST_MICRO_USD_TOTAL.labels(**cohort).inc(max(price, 0))
    if event.payer == 'omi' and event.lane_id in margin_attribution.LANES:
        margin = {
            'lane_id': event.lane_id,
            'revision': event.margin_revision if event.margin_revision in margin_attribution.REVISIONS else 'unknown',
            'input_size': (
                event.margin_input_size if event.margin_input_size in margin_attribution.INPUTS else 'unknown'
            ),
        }
        MARGIN_ATTEMPTS_TOTAL.labels(**margin, cost_status=cost_status).inc()
        if price is not None:
            MARGIN_COST_MICRO_USD_TOTAL.labels(**margin).inc(max(price, 0))


def observe_gateway_config_identity(config: GatewayConfig, *, build_identity: str) -> None:
    """Publish one bounded info series per lane pointer, never per request."""
    global _spend_lane_ids, _spend_model_ids
    _spend_lane_ids = frozenset(config.lanes)
    _spend_model_ids = frozenset(
        (provider.provider, provider.model)
        for route in config.route_artifacts.values()
        for provider in (route.primary, *route.fallbacks)
    )
    build_label = _build_identity_label(build_identity)
    GATEWAY_CONFIG_INFO.clear()
    for lane_id, lane in sorted(config.lanes.items()):
        for route_role, route_id in (('active', lane.active_route), ('lkg', lane.last_known_good)):
            route = config.route_artifacts[route_id]
            GATEWAY_CONFIG_INFO.labels(
                build_identity=build_label,
                lane_id=_bounded(lane_id),
                route_role=route_role,
                route_artifact_id=_bounded(route.route_artifact_id),
                artifact_digest=_artifact_digest_label(route.artifact_digest or route.content_digest),
            ).set(1)


def report_observation_failure(*, api_surface: str, request_id: str) -> None:
    """Rate-limit a payload-free warning when best-effort telemetry itself fails."""
    global _last_observation_warning_at
    now = time.monotonic()
    with _observation_warning_lock:
        if now - _last_observation_warning_at < _OBSERVATION_WARNING_INTERVAL_SECONDS:
            return
        _last_observation_warning_at = now
    try:
        logger.warning(
            'llm_gateway_observation_failed request_id=%s surface=%s',
            request_id,
            _bounded(api_surface),
        )
    except Exception:
        return


def time_request() -> float:
    return time.monotonic()


_REJECTION_PARAM_ROOTS = frozenset(
    {
        'model',
        'messages',
        'response_format',
        'stream',
        'max_tokens',
        'max_completion_tokens',
        'state',
        'questions',
        'input',
        'reasoning_effort',
        'service_tier',
        'prompt_cache_options',
        'prompt_cache_breakpoint',
        'task_type',
        'title',
    }
)
REJECTION_REASON_MAX_LENGTH = 64


def _safe_rejection_reason(value: str) -> str:
    allowed = INVALID_REQUEST_REJECTION_CODES | {f'parameter_{root}' for root in _REJECTION_PARAM_ROOTS}
    return value[:REJECTION_REASON_MAX_LENGTH] if value in allowed else 'unknown'


def invalid_request_reason(error: GatewayError) -> str:
    if error.code != GatewayErrorCode.INVALID_REQUEST:
        return 'none'
    if error.rejection_reason is not None:
        return _safe_rejection_reason(error.rejection_reason)
    # Validators sometimes put caller-supplied question names or unsupported
    # keys in param. Only emit a recognized root, never that dynamic suffix.
    root = re.split(r'[.\[]', error.param or '', maxsplit=1)[0]
    return _safe_rejection_reason(f'parameter_{root}')


def _enum_label(value: object, *, default: str = 'unknown') -> str:
    raw_value = getattr(value, 'value', value)
    if raw_value is None:
        return default
    return _bounded(str(raw_value))


def _route_serving_class_label(value: object) -> str:
    raw_value = getattr(value, 'value', value)
    try:
        return RouteServingClass(str(raw_value)).value
    except ValueError:
        return 'unknown'


def _optional_identity_label(value: str | None) -> str:
    return 'none' if value is None else _bounded(value)


def _build_identity_label(value: str) -> str:
    normalized = value.strip().lower()
    return normalized if re.fullmatch(r'[0-9a-f]{7,64}', normalized) else 'unknown'


def _artifact_digest_label(value: str) -> str:
    normalized = value.strip().lower()
    return normalized if re.fullmatch(r'sha256:[0-9a-f]{64}', normalized) else 'unknown'


def _provider_rejection_label(value: object) -> str:
    raw_value = getattr(value, 'value', value)
    try:
        return ProviderRejection(str(raw_value)).value
    except ValueError:
        return ProviderRejection.OTHER_4XX.value


def _bounded(value: str) -> str:
    normalized = value.strip().lower().replace(' ', '_')
    return normalized[:128] if normalized else 'unknown'


def _budget_source_label(value: str) -> str:
    return value if value in {'none', 'caller', 'route_default'} else 'unknown'


def _output_budget_label(value: str) -> str:
    return (
        value
        if value
        in {'none', 'le_64', 'le_128', 'le_256', 'le_512', 'le_1024', 'le_2048', 'le_4096', 'le_8192', 'gt_8192'}
        else 'unknown'
    )


def _completion_size_label(value: str) -> str:
    return value if value in {'unknown', 'le_64', 'le_256', 'le_1024', 'le_4096', 'le_16384', 'gt_16384'} else 'unknown'


def _finish_reason_label(value: str) -> str:
    return value if value in {'unknown', 'stop', 'length', 'content_filter', 'tool_calls'} else 'unknown'


def _bool_label(value: bool) -> str:
    return 'true' if value else 'false'


def _http_status_label(value: int | None) -> str:
    """A fixed status vocabulary, without multiplying latency histogram series."""
    if type(value) is not int or not 100 <= value <= 599:
        return 'none'
    if value in {400, 401, 403, 404, 408, 409, 422, 429, 500, 502, 503, 504}:
        return str(value)
    return f'{value // 100}xx'
