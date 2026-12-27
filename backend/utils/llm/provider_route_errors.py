"""Provider routing dead ends: account policy or capacity leaves no endpoint.

OpenRouter answers a request whose every eligible endpoint was excluded by the
account's privacy/data setting with a 404 *before* any model runs. The response
carries the exclusion in machine-readable metadata, so it is distinguishable
from a missing model or a pre-route gateway: repeating the same request can
never succeed, while another model on the same account still can.

This module owns that classification (bounded and content-free) and the single
reroute the notes lane may make. It never reads or logs request content.
"""

from __future__ import annotations

import contextvars
import logging
from dataclasses import dataclass
from typing import Any, Mapping

from utils.llm.model_config import BYOK_OPENROUTER_ZDR_NOTES_MODEL

logger = logging.getLogger(__name__)
_OPENROUTER_REROUTE_PENDING: contextvars.ContextVar[bool] = contextvars.ContextVar(
    'omi_openrouter_route_reroute_pending', default=False
)


def openrouter_route_reroute_pending() -> bool:
    """True during the first attempt of a ZDR-reroutable OpenRouter notes call."""
    return _OPENROUTER_REROUTE_PENDING.get()


# OpenRouter reports policy exclusions in endpoint metadata. Capacity and
# some guardrail errors arrive with only a message.
ZDR_ACCOUNT_REASON = 'zdr-violation-by-account'
GUARDRAIL_ROUTE_REASON = 'endpoint-policy-excluded'
MODEL_GUARDRAIL_REASON = 'model-ignored-by-guardrail'
BYOK_CAPACITY_REASON = 'byok-capacity'
_NOTES_REROUTE_REASONS = (ZDR_ACCOUNT_REASON, GUARDRAIL_ROUTE_REASON)
_BYOK_CAPACITY_MARKER = 'no endpoints found that can be served by your own provider keys'
_ROUTE_EXCLUDED_MESSAGE_MARKERS = (
    'endpoints out of',
    'matching your guardrail restrictions and data policy',
)
OPENROUTER_BASE_URL = 'https://openrouter.ai/api/v1'


@dataclass(frozen=True)
class RouteExclusion:
    """A route the provider refused before running any model."""

    reason: str
    excluded_endpoints: int


def _response_body(error: object) -> Mapping[str, Any] | None:
    body = getattr(error, 'body', None)
    if isinstance(body, Mapping):
        return body
    response = getattr(error, 'response', None)
    if response is None:
        return None
    try:
        payload = response.json()
    except Exception:
        return None
    return payload if isinstance(payload, Mapping) else None


def _error_detail(body: Mapping[str, Any]) -> Mapping[str, Any]:
    detail = body.get('error')
    return detail if isinstance(detail, Mapping) else body


def provider_route_exclusion(error: BaseException) -> RouteExclusion | None:
    """Classify an OpenRouter "no endpoint this account may use" 404.

    Returns None for every other failure. A 404 that names a missing model, or a
    bare gateway 404, is a different problem; folding it into this class would
    hide real misconfiguration behind a silent retry.
    """
    if getattr(error, 'status_code', None) != 404:
        return None
    body = _response_body(error)
    if body is None:
        return None
    detail = _error_detail(body)
    metadata = detail.get('metadata')
    reason = ''
    excluded_endpoints = 0
    if isinstance(metadata, Mapping):
        reasons = metadata.get('ineligibility_reasons')
        if isinstance(reasons, list):
            for entry in reasons:
                if not isinstance(entry, Mapping):
                    continue
                entry_reason = entry.get('reason')
                if entry_reason == MODEL_GUARDRAIL_REASON:
                    reason = MODEL_GUARDRAIL_REASON
                if entry_reason not in _NOTES_REROUTE_REASONS:
                    continue
                reason = entry_reason
                count = entry.get('endpoint_count')
                if isinstance(count, int) and not isinstance(count, bool):
                    excluded_endpoints = count
                break
    if reason not in _NOTES_REROUTE_REASONS:
        message = detail.get('message')
        text = message.casefold() if isinstance(message, str) else ''
        if all(marker in text for marker in _ROUTE_EXCLUDED_MESSAGE_MARKERS):
            reason = GUARDRAIL_ROUTE_REASON
        elif _BYOK_CAPACITY_MARKER in text:
            reason = BYOK_CAPACITY_REASON
        elif 'model blocked by guardrail: model-ignored-by-guardrail' in text:
            reason = MODEL_GUARDRAIL_REASON
    if not reason:
        return None
    return RouteExclusion(reason=reason, excluded_endpoints=excluded_endpoints)


def is_notes_route_exclusion(error: BaseException) -> bool:
    exclusion = provider_route_exclusion(error)
    return exclusion is not None and exclusion.reason in _NOTES_REROUTE_REASONS


def _model_name(model: object) -> str | None:
    for attribute in ('model_name', 'model'):
        value = getattr(model, attribute, None)
        if isinstance(value, str) and value:
            return value
    return None


def _openrouter_base_url(model: object) -> str | None:
    for attribute in ('openai_api_base', 'openai_api_base_url'):
        value = getattr(model, attribute, None)
        if isinstance(value, str) and value:
            return value.rstrip('/')
    return None


def _has_zdr_notes_fallback(model: Any) -> bool:
    if _openrouter_base_url(model) != OPENROUTER_BASE_URL:
        return False
    name = _model_name(model)
    if name is None or name == BYOK_OPENROUTER_ZDR_NOTES_MODEL:
        return False
    return callable(getattr(model, 'model_copy', None))


def zdr_eligible_notes_model(model: Any) -> Any | None:
    """Copy an OpenRouter notes client onto a model whose endpoints may be ZDR.

    The BYOK OpenRouter fallback model is a Google model whose only endpoint is
    Google AI Studio, and an account that enforces ZDR excludes it. The copy
    stays on the same user key and transport; it only asks a non-Google model
    that keeps a ZDR-eligible endpoint under every model-group ZDR scope.
    """
    if not _has_zdr_notes_fallback(model):
        return None
    return model.model_copy(update={'model_name': BYOK_OPENROUTER_ZDR_NOTES_MODEL})


def _record_reroute(outcome: str) -> None:
    # Lazy import: this module is on the notes path, and the fallback emitter
    # pulls the metrics/counter package.
    from utils.observability.fallback import record_fallback

    record_fallback(
        component='conversation_notes',
        from_mode='provider_route',
        to_mode='zdr_eligible_model',
        reason='provider_route_excluded',
        outcome=outcome,
    )


async def invoke_notes_model_with_route_fallback(model: Any, messages: list[Any]) -> Any:
    """Ask the notes model; reroute once when the provider refuses the route.

    The retry reuses the same prompt and the same user account, so no content
    moves to a different payer. A failed reroute propagates the fallback
    attempt's provider error to the composition boundary.
    """
    reroutable = _has_zdr_notes_fallback(model)
    token = _OPENROUTER_REROUTE_PENDING.set(True) if reroutable else None
    try:
        return await model.ainvoke(messages)
    except Exception as error:
        if token is not None:
            _OPENROUTER_REROUTE_PENDING.reset(token)
            token = None
        exclusion = provider_route_exclusion(error)
        if exclusion is None or exclusion.reason not in _NOTES_REROUTE_REASONS:
            raise
        fallback = zdr_eligible_notes_model(model)
        if fallback is None:
            raise
        logger.warning(
            'notes route unavailable on the provider account; retrying on a ZDR-eligible model: '
            'provider=openrouter excluded_reason=%s excluded_endpoints=%d model=%s fallback_model=%s',
            exclusion.reason,
            exclusion.excluded_endpoints,
            _model_name(model),
            _model_name(fallback),
        )
        try:
            reply = await fallback.ainvoke(messages)
        except Exception:
            _record_reroute('exhausted')
            raise
        _record_reroute('recovered')
        return reply
    finally:
        if token is not None:
            _OPENROUTER_REROUTE_PENDING.reset(token)
