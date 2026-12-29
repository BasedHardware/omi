"""Shared HTTP envelope for the gateway's OpenAI-shaped routes."""

from __future__ import annotations

from typing import Any, cast

from fastapi import Request
from fastapi.responses import JSONResponse

from llm_gateway.gateway.accounting import AccountingContext
from llm_gateway.gateway.auth import ServiceAuthDependency
from llm_gateway.gateway.credentials import (
    CredentialContext,
    build_byok_credential_context,
    build_omi_managed_credential_context,
    parse_forwarded_byok_headers,
)
from llm_gateway.gateway.errors import GatewayError, GatewayErrorCode, GatewayInvalidRequestError
from llm_gateway.gateway.schemas import FailureClass, ProviderRejection

# The provider throttled the caller's own key. These reach the router as a
# credential failure, but they are not a bad credential: answering 401 tells
# callers the key is invalid and makes a transient failure look permanent.
_THROTTLED_FAILURE_CLASSES = frozenset({FailureClass.BYOK_RATE_LIMIT, FailureClass.BYOK_QUOTA})


async def request_json(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except ValueError as exc:
        raise GatewayInvalidRequestError(
            'request body must be valid JSON', rejection_reason='request_body_json'
        ) from exc
    if not isinstance(body, dict):
        raise GatewayInvalidRequestError('request body must be an object', rejection_reason='request_body_object')
    return cast(dict[str, Any], body)


def resolve_credentials(request: Request, caller: ServiceAuthDependency) -> CredentialContext:
    forwarded = parse_forwarded_byok_headers(request.headers)
    if forwarded:
        return build_byok_credential_context(caller, forwarded)
    return build_omi_managed_credential_context(caller)


def error_response(exc: GatewayError) -> JSONResponse:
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


def accounting_context(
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
