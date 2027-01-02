"""Privacy-safe gateway failure details consumed at backend composition boundaries."""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from enum import Enum
from typing import NamedTuple

from fastapi import HTTPException

try:
    from langchain_core.exceptions import OutputParserException
    from openai import LengthFinishReasonError

    _NOTES_OUTPUT_ERRORS: tuple[type[BaseException], ...] = (OutputParserException, LengthFinishReasonError)
except ImportError:  # Import-isolation tests provide minimal SDK stubs.
    _NOTES_OUTPUT_ERRORS = ()

from utils.byok import get_byok_key, has_validated_byok_keys
from utils.conversations.processing_metrics import REPROCESS_METRIC_ROUTE, record_retryable_processing_response
from utils.conversations.processing_retry import retryable_provider_failure_class
from utils.conversations.reprocess_contract import EmptyAppResult
from utils.other.raise_site import raise_site_of, tag_raise_site
from utils.other.request_deadline import REPROCESS_REQUEST_BUDGET_SECONDS, RequestDeadlineExceeded

BYOK_RATE_LIMIT_FAILURE_CLASS = 'byok_rate_limit'
BYOK_QUOTA_FAILURE_CLASS = 'byok_quota'
BYOK_INVALID_KEY_FAILURE_CLASS = 'byok_invalid_key'
BYOK_ROUTE_UNAVAILABLE_FAILURE_CLASS = 'byok_route_unavailable'
GATEWAY_CREDENTIAL_FAILURE_CODE = 'credential_failure'
BYOK_RATE_LIMIT_ERROR_DETAIL = {
    'code': BYOK_RATE_LIMIT_FAILURE_CLASS,
    'message': 'The configured provider account is rate limited. Please retry later or check its limits.',
}
BYOK_QUOTA_ERROR_DETAIL = {
    'code': BYOK_QUOTA_FAILURE_CLASS,
    'message': 'The configured provider account is out of credit or quota. Please top up the '
    'provider account or review its limits.',
}
BYOK_INVALID_KEY_ERROR_DETAIL = {
    'code': BYOK_INVALID_KEY_FAILURE_CLASS,
    'message': 'The configured provider account rejected the API key. Please update the provider '
    'key in settings to restore processing.',
}
BYOK_ROUTE_UNAVAILABLE_ERROR_DETAIL = {
    'code': BYOK_ROUTE_UNAVAILABLE_FAILURE_CLASS,
    'message': 'The configured OpenRouter workspace has no eligible endpoint. '
    'Review its guardrail, data policy, and provider key settings to restore processing.',
}
# Anthropic's stable wordings for account state only the user can fix; direct-lane
# BYOK raises them as a plain 400, so the provider's own text is the only classifier.
_ANTHROPIC_QUOTA_EXHAUSTED_MARKERS = (
    'credit balance is too low',
    'reached your specified api usage limits',
)
# OpenRouter's stable spellings for a credit balance that cannot cover the
# request; direct-lane BYOK raises it as a plain 402, once in the message and
# once as the ``limit_source`` metadata value. Either identifies the account state.
_OPENROUTER_CREDIT_EXHAUSTED_MARKERS = ('requires more credits', 'openrouter_credits')
# OpenAI's stable spellings for a spent server-paid-account quota on the user's
# own key; the SDK raises them as a 429 although retrying can never succeed.
_OPENAI_QUOTA_EXHAUSTED_MARKERS = ('insufficient_quota', 'you exceeded your current quota')
# Stable provider wordings for a rejected key. A bare 401 without one of these
# markers is not classified: it may be an unmapped request shape.
_INVALID_KEY_MARKERS = (
    'invalid api key',
    'invalid_api_key',
    'incorrect api key',
    'invalid x-api-key',
    'api key not valid',
    'no auth credentials found',
)
# OpenRouter's machine-readable rate-limit metadata values (``limit_source``);
# ``openrouter_credits`` is quota (never retried into success), the rest are the
# account's own rate limits.
_OPENROUTER_RATE_LIMIT_SOURCES = frozenset({'requester_rates', 'free-tier_rates', 'provider_rates'})
# OpenRouter's stable spellings when the user's own workspace/account settings
# block the requested model (BYOK-only workspace without matching provider keys,
# or guardrail / ZDR data-policy restrictions); direct-lane BYOK raises 404.
_OPENROUTER_ACCOUNT_RESTRICTION_STEPS = frozenset({'Add BYOK Endpoints', 'Filter by Guardrails'})
_OPENROUTER_ACCOUNT_RESTRICTION_REASONS = frozenset({'model-ignored-by-guardrail', 'zdr-violation-by-account'})
_OPENROUTER_ACCOUNT_RESTRICTION_MARKERS = (
    'restricted to byok capacity',
    'matching your guardrail restrictions and data policy',
    'matching your data policy',
    'model blocked by guardrail',
    'zdr violation (account settings)',
)
# OpenRouter's per-API-key spend cap raises HTTP 403 with ``openrouter_key_limit``
# (unlike credit exhaustion on 402); only the user can raise or remove the cap.
_OPENROUTER_KEY_LIMIT_MARKERS = ('key limit exceeded', 'openrouter_key_limit')
# OpenRouter's in-flight credit ceiling raises HTTP 402 with
# ``openrouter_in_flight_budget`` (transient until in-flight requests settle).
_OPENROUTER_IN_FLIGHT_BUDGET_MARKERS = (
    'openrouter_in_flight_budget',
    'in_flight_budget_exhausted',
    'exceed your available credits given your current in-flight requests',
)
# Google AI Studio's stable wording for depleted prepaid credits on the Gemini
# OpenAI-compatible endpoint (2026-10: Google moved this account state from 429
# to a plain 402, and the wording is the only classifier — no machine-readable
# metadata like OpenRouter's ``limit_source``).
_GEMINI_PREPAYMENT_DEPLETED_MARKER = 'prepayment credits are depleted'
_GEMINI_FREE_TIER_UNAVAILABLE_MARKER = 'the gemini api free tier is not available for this project'
_BYOK_ACCOUNT_STATE_FAILURE_CLASSES = frozenset(
    {
        BYOK_RATE_LIMIT_FAILURE_CLASS,
        BYOK_QUOTA_FAILURE_CLASS,
        BYOK_INVALID_KEY_FAILURE_CLASS,
        BYOK_ROUTE_UNAVAILABLE_FAILURE_CLASS,
    }
)
GENERIC_CONVERSATION_PROCESSING_ERROR_DETAIL = 'Error processing conversation, please try again later'
APP_RESULT_FAILED_ERROR_DETAIL = {
    'code': 'app_result_failed',
    'message': 'The selected app produced no summary content.',
}
# A provider/transport fault another attempt can clear is not a server fault and
# not a terminal answer: the conversation is preserved and the caller can retry.
# Answering the explicit retryable contract (503 + Retry-After) instead of the
# generic 500 lets the mobile caller make one delayed same-request retry and
# stops provider timeouts from counting as user-visible processing 500s.
RETRYABLE_CONVERSATION_PROCESSING_ERROR_CODE = 'conversation_processing_retryable'
RETRYABLE_CONVERSATION_PROCESSING_ERROR_DETAIL = {
    'code': RETRYABLE_CONVERSATION_PROCESSING_ERROR_CODE,
    'message': 'Conversation processing is temporarily unavailable. Please retry.',
}
RETRYABLE_CONVERSATION_PROCESSING_RETRY_AFTER_SECONDS = '2'
# Kill switch (default on). Off restores the generic 500 for transient
# provider/transport failures while keeping the conversation recoverable: the
# admission guard rolls the row back to ``in_progress``. No schema or migration.
RETRYABLE_PROVIDER_FAILURE_SWITCH = 'CONVERSATION_PROCESSING_RETRYABLE_PROVIDER_FAILURE_ENABLED'


logger = logging.getLogger(__name__)


class ByokProviderFailure(NamedTuple):
    """A provider failure raised on the user's own key, safe to name in logs."""

    failure_class: str
    provider: str


def is_byok_rate_limit_gateway_error(error: BaseException) -> bool:
    """Return whether ``error`` is the gateway's typed BYOK rate-limit failure.

    Gateway code may be raised directly in in-process tests, while production
    callers receive either the gateway's OpenAI-compatible error envelope or
    its unwrapped ``error`` member through the SDK. Require both the credential
    error code and the explicit failure class so generic provider 429s and other
    BYOK credential failures remain distinct.
    """
    failure = classify_byok_provider_failure(error)
    return failure is not None and failure.failure_class == BYOK_RATE_LIMIT_FAILURE_CLASS


def _string_value(value: object) -> str | None:
    if isinstance(value, str):
        return value
    if isinstance(value, Enum) and isinstance(value.value, str):
        return value.value
    return None


def _bounded_error_text(error: BaseException) -> str:
    """Message text used only for class matching, never for logging or responses."""
    parts = [
        _string_value(getattr(error, 'message', None)) or '',
        str(error),
    ]
    body = getattr(error, 'body', None)
    if isinstance(body, Mapping):
        provider_error = body.get('error', body)
        if isinstance(provider_error, Mapping):
            parts.append(_string_value(provider_error.get('message')) or '')
    return '\n'.join(part for part in parts if part)


def _lowered_error_text(error: BaseException) -> str:
    return _bounded_error_text(error).lower()


def _byok_key_in_use(provider: str) -> bool:
    """Whether the current request carries the user's validated key for *provider*.

    Only validated keys reach provider clients (the middleware and the pusher
    finalization boundary install them), so this is the authoritative
    "the failing request ran on the user's own key" signal. Without it, the
    same provider error raised on Omi's server-paid key must stay a loud
    server fault.
    """
    return has_validated_byok_keys() and bool(get_byok_key(provider))


def _error_status_code(error: BaseException) -> int | None:
    status_code = getattr(error, 'status_code', None)
    if isinstance(status_code, int) and not isinstance(status_code, bool):
        return status_code
    response = getattr(error, 'response', None)
    response_status = getattr(response, 'status_code', None)
    return response_status if isinstance(response_status, int) and not isinstance(response_status, bool) else None


def _openrouter_metadata(error: BaseException) -> Mapping[str, object] | None:
    body = getattr(error, 'body', None)
    if not isinstance(body, Mapping):
        response = getattr(error, 'response', None)
        if response is not None:
            try:
                parsed = response.json()
            except Exception:
                parsed = None
            body = parsed if isinstance(parsed, Mapping) else None
    if not isinstance(body, Mapping):
        return None
    provider_error = body.get('error', body)
    if not isinstance(provider_error, Mapping):
        return None
    metadata = provider_error.get('metadata')
    return metadata if isinstance(metadata, Mapping) else None


def _openrouter_limit_source(error: BaseException) -> str | None:
    metadata = _openrouter_metadata(error)
    if metadata is None:
        return None
    return _string_value(metadata.get('limit_source'))


def is_openrouter_account_restriction_error(error: BaseException) -> bool:
    """Whether *error* is an OpenRouter 404 caused by the user's account/workspace rules."""
    if _error_status_code(error) != 404:
        return False
    metadata = _openrouter_metadata(error)
    if metadata is not None:
        if _string_value(metadata.get('failed_routing_step')) in _OPENROUTER_ACCOUNT_RESTRICTION_STEPS:
            return True
        reasons = metadata.get('ineligibility_reasons')
        if isinstance(reasons, (list, tuple)):
            for entry in reasons:
                if (
                    isinstance(entry, Mapping)
                    and _string_value(entry.get('reason')) in _OPENROUTER_ACCOUNT_RESTRICTION_REASONS
                ):
                    return True
    text = _lowered_error_text(error)
    return any(marker in text for marker in _OPENROUTER_ACCOUNT_RESTRICTION_MARKERS)


def is_openrouter_key_limit_error(error: BaseException) -> bool:
    """Whether *error* is an OpenRouter 403 per-API-key spend-limit rejection."""
    if _error_status_code(error) != 403:
        return False
    if _openrouter_limit_source(error) == 'openrouter_key_limit':
        return True
    text = _lowered_error_text(error)
    return any(marker in text for marker in _OPENROUTER_KEY_LIMIT_MARKERS)


def classify_byok_provider_failure(error: BaseException) -> ByokProviderFailure | None:
    """Classify a provider failure raised on the user's own (BYOK) key.

    The gateway answers BYOK account states with its ``credential_failure``
    classes (``byok_quota``/``byok_rate_limit`` as throttled 429s, ``byok_auth``
    as 401); those carry the BYOK verdict themselves. Direct-lane providers
    raise plain SDK errors, so those are only classified when the marker
    identifies the account state (quota, rejected key, or unavailable route)
    AND the current request runs on the user's validated key for that provider.
    Everything else — including the same provider error on Omi's server-paid
    key — returns None and keeps the generic server-fault response and logging.
    """
    code = _string_value(getattr(error, 'code', None))
    failure_class = _string_value(getattr(error, 'failure_class', None))
    if code == GATEWAY_CREDENTIAL_FAILURE_CODE and failure_class:
        if failure_class == BYOK_RATE_LIMIT_FAILURE_CLASS:
            return ByokProviderFailure(BYOK_RATE_LIMIT_FAILURE_CLASS, 'gateway')
        if failure_class == BYOK_QUOTA_FAILURE_CLASS:
            return ByokProviderFailure(BYOK_QUOTA_FAILURE_CLASS, 'gateway')
        # The gateway's byok_auth is the same user-actionable state under its
        # own registry name; surface it under the backend's invalid-key class.
        if failure_class == 'byok_auth':
            return ByokProviderFailure(BYOK_INVALID_KEY_FAILURE_CLASS, 'gateway')

    status_code = _error_status_code(error)
    body = getattr(error, 'body', None)
    gateway_error = body.get('error', body) if isinstance(body, Mapping) else None
    if (
        isinstance(gateway_error, Mapping)
        and _string_value(gateway_error.get('code')) == GATEWAY_CREDENTIAL_FAILURE_CODE
    ):
        failure_class = _string_value(gateway_error.get('failure_class'))
        if status_code == 429 and failure_class == BYOK_RATE_LIMIT_FAILURE_CLASS:
            return ByokProviderFailure(BYOK_RATE_LIMIT_FAILURE_CLASS, 'gateway')
        if status_code == 429 and failure_class == BYOK_QUOTA_FAILURE_CLASS:
            return ByokProviderFailure(BYOK_QUOTA_FAILURE_CLASS, 'gateway')
        if status_code in (401, 429) and failure_class == 'byok_auth':
            return ByokProviderFailure(BYOK_INVALID_KEY_FAILURE_CLASS, 'gateway')

    error_module = type(error).__module__
    is_anthropic_sdk = error_module.startswith('anthropic')
    is_openai_sdk = error_module.startswith('openai')

    if is_anthropic_sdk:
        if status_code == 400 and _byok_key_in_use('anthropic'):
            text = _lowered_error_text(error)
            if any(marker in text for marker in _ANTHROPIC_QUOTA_EXHAUSTED_MARKERS):
                return ByokProviderFailure(BYOK_QUOTA_FAILURE_CLASS, 'anthropic')
        if status_code in (401, 403) and _byok_key_in_use('anthropic'):
            if any(marker in _lowered_error_text(error) for marker in _INVALID_KEY_MARKERS) or type(error).__name__ in (
                'AuthenticationError',
                'PermissionDeniedError',
            ):
                return ByokProviderFailure(BYOK_INVALID_KEY_FAILURE_CLASS, 'anthropic')
        return None

    if is_openai_sdk:
        if status_code == 402 and _byok_key_in_use('openrouter'):
            limit_source = _openrouter_limit_source(error)
            text = _lowered_error_text(error)
            if limit_source == 'openrouter_in_flight_budget' or any(
                marker in text for marker in _OPENROUTER_IN_FLIGHT_BUDGET_MARKERS
            ):
                return ByokProviderFailure(BYOK_RATE_LIMIT_FAILURE_CLASS, 'openrouter')
            if limit_source == 'openrouter_credits' or any(
                marker in text for marker in _OPENROUTER_CREDIT_EXHAUSTED_MARKERS
            ):
                return ByokProviderFailure(BYOK_QUOTA_FAILURE_CLASS, 'openrouter')
        if status_code == 402 and _byok_key_in_use('gemini'):
            # Gemini's OpenAI-compatible endpoint has no machine-readable
            # metadata for the depleted-prepayment state; the wording is the
            # only classifier (2026-10: the account state moved from 429 to a
            # plain 402).
            if _GEMINI_PREPAYMENT_DEPLETED_MARKER in _lowered_error_text(error):
                return ByokProviderFailure(BYOK_QUOTA_FAILURE_CLASS, 'gemini')
            return None
        if (
            status_code == 403
            and _byok_key_in_use('gemini')
            and _GEMINI_FREE_TIER_UNAVAILABLE_MARKER in _lowered_error_text(error)
        ):
            return ByokProviderFailure(BYOK_INVALID_KEY_FAILURE_CLASS, 'gemini')
        if status_code == 403 and _byok_key_in_use('openrouter') and is_openrouter_key_limit_error(error):
            return ByokProviderFailure(BYOK_QUOTA_FAILURE_CLASS, 'openrouter')
        if status_code == 404 and _byok_key_in_use('openrouter'):
            request = getattr(error, 'request', None)
            if request is not None and request.url.host == 'openrouter.ai':
                if os.getenv('OMI_BYOK_ROUTE_TYPED_ERRORS') != '0':
                    # Keep lightweight callers free of LangChain imports until a route 404 needs classification.
                    from utils.llm.provider_route_errors import provider_route_exclusion

                    if provider_route_exclusion(error):
                        return ByokProviderFailure(BYOK_ROUTE_UNAVAILABLE_FAILURE_CLASS, 'openrouter')
                if is_openrouter_account_restriction_error(error):
                    return ByokProviderFailure(BYOK_INVALID_KEY_FAILURE_CLASS, 'openrouter')
        if status_code == 429:
            text = _lowered_error_text(error)
            if _byok_key_in_use('openai') and any(marker in text for marker in _OPENAI_QUOTA_EXHAUSTED_MARKERS):
                return ByokProviderFailure(BYOK_QUOTA_FAILURE_CLASS, 'openai')
            if _byok_key_in_use('openrouter'):
                limit_source = _openrouter_limit_source(error)
                if limit_source == 'openrouter_credits':
                    return ByokProviderFailure(BYOK_QUOTA_FAILURE_CLASS, 'openrouter')
                if limit_source in _OPENROUTER_RATE_LIMIT_SOURCES:
                    return ByokProviderFailure(BYOK_RATE_LIMIT_FAILURE_CLASS, 'openrouter')
            return None
        if status_code == 401:
            text = _lowered_error_text(error)
            for provider in ('openai', 'openrouter'):
                if _byok_key_in_use(provider) and (
                    any(marker in text for marker in _INVALID_KEY_MARKERS)
                    or type(error).__name__ == 'AuthenticationError'
                ):
                    return ByokProviderFailure(BYOK_INVALID_KEY_FAILURE_CLASS, provider)
        return None

    return None


def classify_conversation_topic_byok_failure(error: BaseException) -> ByokProviderFailure | None:
    """Only failures the topic helper logs and the topic route translates to 429."""
    # The shared classifier trusts a typed gateway envelope even without request context.
    # Topics must also verify that the request carried a validated user key.
    if not has_validated_byok_keys():
        return None
    failure = classify_byok_provider_failure(error)
    if failure in (
        ByokProviderFailure(BYOK_INVALID_KEY_FAILURE_CLASS, 'gemini'),
        ByokProviderFailure(BYOK_QUOTA_FAILURE_CLASS, 'openrouter'),
        ByokProviderFailure(BYOK_QUOTA_FAILURE_CLASS, 'gateway'),
    ):
        return failure
    return None


def is_byok_quota_error(error: BaseException) -> bool:
    """Return whether ``error`` reports the caller's own BYOK provider account
    being out of credit or quota.

    The gateway answers that account state with its ``byok_quota`` credential
    failure class (HTTP 429, in ``_THROTTLED_FAILURE_CLASSES``), while direct
    Anthropic BYOK raises the SDK's ``BadRequestError`` for an exhausted
    prepaid balance or usage limit and direct OpenRouter/OpenAI BYOK answers
    402/429 when the account's credits cannot cover the request, and direct
    Gemini BYOK (AI Studio's OpenAI-compatible endpoint) answers 402 when the
    account's prepayment credits are depleted. All are
    account state only the user can fix on their own key; every other request
    shape keeps the generic response.
    """
    failure = classify_byok_provider_failure(error)
    return failure is not None and failure.failure_class == BYOK_QUOTA_FAILURE_CLASS


def byok_failure_class_of(error: BaseException) -> str | None:
    """Return the byok failure class an already-mapped exception carries.

    ``conversation_processing_http_exception`` answers byok failures as typed
    HTTPExceptions whose detail ``code`` is the failure class; wrappers
    (finalization, background tasks) re-raise them as their cause. This reads
    that verdict back without re-classifying, for severity decisions upstream.
    """
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, HTTPException):
            detail = current.detail
            if isinstance(detail, Mapping):
                code = _string_value(detail.get('code'))
                if code in _BYOK_ACCOUNT_STATE_FAILURE_CLASSES:
                    return code
        current = current.__cause__ or current.__context__
    return None


def log_byok_provider_failure(failure: ByokProviderFailure, route: str) -> None:
    """One structured WARNING line; never ERROR, never a traceback, no uid, no key material."""
    logger.warning(
        'byok provider failure is user account state, not a server fault: byok=true failure_class=%s '
        'provider=%s route=%s',
        failure.failure_class,
        failure.provider,
        route,
    )


def is_byok_account_state_http_exception(error: BaseException) -> bool:
    """Return whether ``error`` is the typed BYOK account-state response that
    ``conversation_processing_http_exception`` raises for a rate-limited or
    spent provider account, a rejected provider key, or an unavailable route.

    Lifecycle owners wrapping the composition boundary use it to log the halt
    by its bounded class: the boundary already logged it, and a traceback there
    would re-emit the chained provider error body for account state only the
    user can fix.
    """
    if not isinstance(error, HTTPException) or error.status_code != 429:
        return False
    detail = error.detail
    if not isinstance(detail, Mapping):
        return False
    return _string_value(detail.get('code')) in _BYOK_ACCOUNT_STATE_FAILURE_CLASSES


def is_retryable_processing_http_exception(error: BaseException) -> bool:
    """Return whether ``error`` is the typed retryable response this boundary raises.

    Lifecycle owners wrapping the composition boundary use it to log a transient
    provider halt by its bounded class: the boundary already logged it, and a
    traceback there would re-emit the chained provider error body.
    """
    if not isinstance(error, HTTPException) or error.status_code != 503:
        return False
    detail = error.detail
    if not isinstance(detail, Mapping):
        return False
    return _string_value(detail.get('code')) == RETRYABLE_CONVERSATION_PROCESSING_ERROR_CODE


def is_retryable_provider_failure(error: BaseException) -> bool:
    """Whether a provider/transport failure can use the synchronous retry contract."""
    return retryable_provider_failure_class(error) is not None


def retryable_provider_failure_answer_enabled() -> bool:
    """Kill switch for the retryable provider-failure answer. Default on.

    Unset, blank and unknown values keep the reviewed behavior; only an explicit
    false token restores the previous generic 500. The conversation stays
    recoverable either way — the admission guard owns the rollback.
    """
    raw = os.getenv(RETRYABLE_PROVIDER_FAILURE_SWITCH)
    if raw is None:
        return True
    return raw.strip().lower() not in {'0', 'false', 'no', 'off'}


def retryable_provider_failure_http_exception(error: BaseException, *, route: str) -> HTTPException | None:
    """Build the mobile boundary's typed 503 for a transient provider/transport failure.

    Cloud Tasks routes may use this adapter for classification and metric
    recording, but must translate the result to ``retry_response`` (409):
    Cloud Tasks ignores ``Retry-After`` and can system-throttle a queue that
    sees fast 5xx responses. Returns None for anything that is not a retryable
    provider fault, or when the kill switch is off, so the caller re-raises the
    original error and genuine Omi-side bugs keep their loud 500.
    """
    budget_cut = isinstance(error, RequestDeadlineExceeded)
    failure_class = 'request_budget_exhausted' if budget_cut else retryable_provider_failure_class(error)
    # Only the structured conversation boundary owns these failures. App results and
    # task handlers keep their existing policy. Do not dispatch another paid call here.
    if route == 'conversation_processing' and isinstance(error, _NOTES_OUTPUT_ERRORS):
        failure_class = 'notes_output'
    if failure_class is None or not retryable_provider_failure_answer_enabled():
        return None
    record_retryable_processing_response(failure_class, route)
    # Class name only: never the provider message, which can carry request
    # content. WARNING, not ERROR, because this is a retryable provider
    # fault, not an Omi-side processing bug.
    logger.warning(
        'transient provider failure; answering retryable: failure_class=%s route=%s',
        failure_class,
        route,
    )
    # Name the raise site so the route-level 503 hook logs one attributable
    # WARNING line; the tag is metadata only and the response is unchanged.
    return retryable_processing_response(
        'request_budget_exhausted' if budget_cut else 'conversation_processing_retryable',
        failure_class=failure_class,
    )


def retryable_processing_response(raise_site: str, *, failure_class: str | None = None) -> HTTPException:
    response = HTTPException(
        status_code=503,
        detail=RETRYABLE_CONVERSATION_PROCESSING_ERROR_DETAIL,
        headers={'Retry-After': RETRYABLE_CONVERSATION_PROCESSING_RETRY_AFTER_SECONDS},
    )
    if failure_class is not None:
        setattr(response, 'omi_retryable_processing_failure_class', failure_class)
    return tag_raise_site(response, raise_site)


def retryable_processing_response_failure_class(error: HTTPException) -> str | None:
    if not is_retryable_processing_http_exception(error):
        return None
    default = 'request_budget_exhausted' if raise_site_of(error) == 'request_budget_exhausted' else 'other'
    return getattr(error, 'omi_retryable_processing_failure_class', default)


def conversation_processing_http_exception(
    error: BaseException,
    *,
    route: str = 'conversation_processing',
    empty_app_result: EmptyAppResult | None = None,
    conversation_id: str | None = None,
) -> HTTPException:
    """Map a processing failure to the existing safe HTTP contract.

    The caller is the authoritative conversation composition boundary. A
    provider failure on the user's own key answers the typed detail (429 for
    quota/rate-limit/invalid-key/unavailable-route account states) and logs one structured
    WARNING line, so severity>=ERROR keeps counting only Omi-side faults.
    A transient provider/transport fault (timeout, dropped connection, 429/5xx)
    answers the explicit retryable contract (503 + Retry-After) and logs one
    bounded WARNING: the conversation is preserved and the caller retries, so
    the timeout class never surfaces as an unhandled processing 500.
    An app result with known empty input or output answers 502.
    Every other exception retains the existing generic response and a
    privacy-safe log entry.
    """
    failure = classify_byok_provider_failure(error)
    if failure is not None:
        log_byok_provider_failure(failure, route)
        if failure.failure_class == BYOK_RATE_LIMIT_FAILURE_CLASS:
            return HTTPException(status_code=429, detail=BYOK_RATE_LIMIT_ERROR_DETAIL)
        if failure.failure_class == BYOK_INVALID_KEY_FAILURE_CLASS:
            return HTTPException(status_code=429, detail=BYOK_INVALID_KEY_ERROR_DETAIL)
        if failure.failure_class == BYOK_ROUTE_UNAVAILABLE_FAILURE_CLASS:
            return HTTPException(status_code=429, detail=BYOK_ROUTE_UNAVAILABLE_ERROR_DETAIL)
        return HTTPException(status_code=429, detail=BYOK_QUOTA_ERROR_DETAIL)
    retryable = retryable_provider_failure_http_exception(error, route=route)
    if retryable is not None:
        return retryable
    if empty_app_result is not None:
        failure_class = empty_app_result.value
        logger.warning(
            'selected app produced no summary: failure_class=%s route=%s conversation_id=%s',
            failure_class,
            route,
            conversation_id,
        )
        return HTTPException(status_code=502, detail={**APP_RESULT_FAILED_ERROR_DETAIL, 'failure_class': failure_class})
    logger.error('Conversation processing failed: %s', type(error).__name__)
    return HTTPException(status_code=500, detail=GENERIC_CONVERSATION_PROCESSING_ERROR_DETAIL)


def reprocess_not_completed_http_exception(error: BaseException) -> HTTPException:
    """Answer a v3 writer that returned without a stored summary.

    The write was refused or the run did not complete: the conversation is
    unchanged, and a retry after the source settles can succeed. That is the
    documented retryable condition, so answer the typed 503 + ``Retry-After``
    contract the mobile caller already retries instead of an untyped 500. One
    bounded line names the stage that stopped completion and the notes lane
    that ran last, so a refused write attributes the wait as well as the cause.
    The existing provider-retry kill switch restores the generic 500.
    """
    stage = getattr(error, 'stage', None) or 'persistence_fenced'
    notes_lane = getattr(error, 'notes_stage', 'none')
    elapsed = getattr(error, 'elapsed_seconds', None)
    fields = f'stage={stage} notes_stage={notes_lane}'
    if elapsed is not None:
        fields += f' elapsed_seconds={elapsed:.3f}'
    if not retryable_provider_failure_answer_enabled():
        logger.error('event=reprocess_processing_not_completed outcome=generic_500 %s', fields)
        return HTTPException(status_code=500, detail=GENERIC_CONVERSATION_PROCESSING_ERROR_DETAIL)
    record_retryable_processing_response('other', REPROCESS_METRIC_ROUTE)
    logger.warning('event=reprocess_processing_not_completed outcome=retryable_503 %s', fields)
    return retryable_processing_response('v3_processing_not_completed')


def reprocess_request_budget_http_exception(*, elapsed_seconds: float) -> HTTPException:
    """Answer the spent reprocess budget before the caller's own 180 s pool expires.

    The client stops waiting at 180 s, so a summary that needs 209-298 s can
    never answer it usefully: without a request deadline the work ran past the
    caller and the answer arrived to a closed socket. The route arms
    ``REPROCESS_REQUEST_BUDGET_SECONDS`` so the notes loop and its step guards
    stop inside the caller's window and the existing typed 503 + ``Retry-After``
    contract is delivered in time. A request budget is the request's own
    deadline, not a provider verdict, so the provider-retry kill switch does not
    govern it (the from-segments budget answers the same way).
    """
    logger.warning(
        'event=reprocess_request_budget_exhausted budget_seconds=%.1f elapsed_seconds=%.3f route=%s',
        REPROCESS_REQUEST_BUDGET_SECONDS,
        elapsed_seconds,
        REPROCESS_METRIC_ROUTE,
    )
    record_retryable_processing_response('timeout', REPROCESS_METRIC_ROUTE)
    return retryable_processing_response('request_budget_exhausted')
