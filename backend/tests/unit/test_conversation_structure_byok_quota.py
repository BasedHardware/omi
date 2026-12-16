"""A spent BYOK provider account must answer as a typed 429, not the generic 500.

Live prod signature (backend image /app, 2026-10-15, api.omi.me):

    File "/app/utils/conversations/process_conversation.py", line 632, in _get_structured
      raise conversation_processing_http_exception(e) from e
    fastapi.exceptions.HTTPException: 500: Error processing conversation, please try again later
    [chained from]
      File "/app/utils/llm/conversation_processing.py", line 466, in model_turn
      response = await call_model.ainvoke(messages)
    File "/opt/venv/.../anthropic/_base_client.py", line 1941, in request
      raise self._make_status_error_from_response(response) from None
    anthropic.BadRequestError: Error code: 400 - {'type': 'error', 'error': {'type':
      'invalid_request_error', 'message': 'Your credit balance is too low to access the
      Anthropic API. Please go to Plans & Billing to upgrade or purchase credits.'}}

Recurring live signature (backend image /app, 2026-10-19, api.omi.me, group frame
``process_conversation.py:633``):

    File "/app/utils/conversations/process_conversation.py", line 633, in _get_structured
      raise conversation_processing_http_exception(e) from e
    fastapi.exceptions.HTTPException: 500: Error processing conversation, please try again later
    [chained from]
      File "/app/utils/conversations/process_conversation.py", line 610, in _get_structured
      structured = llm_input_dedupe.notes(
    File "/app/utils/llm/conversation_processing.py", line 466, in model_turn
      response = await call_model.ainvoke(messages)
    File "/opt/venv/.../openai/_base_client.py", line 1716, in request
      raise self._make_status_error_from_response(err.response) from None
    openai.APIStatusError: Error code: 402 - {'error': {'message': 'This request requires
      more credits, or fewer max_tokens. You requested up to 65535 tokens, but can only
      afford 65032. To increase, visit https://openrouter.ai/settings/credits and upgrade
      to a paid account', 'code': 402, 'metadata': {'limit_source': 'openrouter_credits', ...}}}

The notes lane serves BYOK users on their own Anthropic key (#21415 kept that lane working),
and BYOK users whose only key is OpenRouter's are routed to openrouter.ai directly
(``_get_or_create_openrouter_llm``). When that account's credits cannot cover the request,
every conversation-processing call fails before generation and retries can never succeed:
users re-polled against the same 500 for hours. The gateway already classifies this account
state as ``byok_quota`` and answers 429 (``_THROTTLED_FAILURE_CLASSES`` — answering
401/500 would make a fixable account state look like a server bug), and the composition
boundary already carries that contract for ``byok_rate_limit`` (#11112) and direct
Anthropic credit exhaustion (#21779). This module extends the same boundary to the direct
OpenRouter spelling: the user gets an actionable typed response, and the provider's error
body still never reaches logs or clients.

Since 2026-10-24 the classifier also covers Anthropic's usage-limit 400 spelling
("You have reached your specified API usage limits" — the residual 500s in the
03:51–04:21Z window), OpenAI's 429 ``insufficient_quota``, OpenRouter's 429
``limit_source`` rate limits, and rejected keys (``byok_invalid_key``). Direct
provider errors only classify when the request ran on the user's own validated
key; the same error on Omi's server-paid key stays a loud server fault. The
boundary logs one structured WARNING (``byok=true failure_class=...``) so
severity>=ERROR stops counting user account state.

Recurring live signature (2026-10-22, GCP group frame ``_base_client.py:1716``): Google
moved depleted AI Studio prepayment credits from 429 to a plain 402, and direct Gemini
BYOK rides the OpenAI-compatible AI Studio endpoint, so the same boundary must also carry
Google's wording.
"""

import logging
import os

os.environ.setdefault("ENCRYPTION_SECRET", "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7XUHnc4tFABPU6pZ2c2DKgehtfgi4RZv")
os.environ.setdefault("OPENAI_API_KEY", "sk-test-not-real")

import httpx  # noqa: E402
import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402

import anthropic  # noqa: E402
import openai  # noqa: E402

from tests.unit.fixtures.gemini_errors import gemini_permission_denied  # noqa: E402
from utils.byok import set_byok_uid, set_validated_byok_keys  # noqa: E402
from utils.llm.gateway_error_contract import (  # noqa: E402
    BYOK_INVALID_KEY_ERROR_DETAIL,
    BYOK_QUOTA_ERROR_DETAIL,
    BYOK_RATE_LIMIT_ERROR_DETAIL,
    BYOK_ROUTE_UNAVAILABLE_ERROR_DETAIL,
    GENERIC_CONVERSATION_PROCESSING_ERROR_DETAIL,
    byok_failure_class_of,
    classify_byok_provider_failure,
    conversation_processing_http_exception,
    is_byok_account_state_http_exception,
    is_byok_quota_error,
)

_ANTHROPIC_CREDIT_BODY = {
    "type": "error",
    "error": {
        "type": "invalid_request_error",
        "message": "Your credit balance is too low to access the Anthropic API. "
        "Please go to Plans & Billing to upgrade or purchase credits.",
    },
}

# Anthropic's usage-limit spelling from the 2026-10-24 03:51-04:21Z prod window:
# also a plain 400, also only fixable by the user.
_ANTHROPIC_USAGE_LIMIT_BODY = {
    "type": "error",
    "error": {
        "type": "invalid_request_error",
        "message": "You have reached your specified API usage limits. Please visit "
        "https://console.anthropic.com/settings/limits to learn more.",
    },
}

_OPENROUTER_CREDIT_BODY = {
    "error": {
        "message": "This request requires more credits, or fewer max_tokens. You requested up to 65535 "
        "tokens, but can only afford 65032. To increase, visit https://openrouter.ai/settings/credits "
        "and upgrade to a paid account",
        "code": 402,
        "metadata": {"limit_source": "openrouter_credits", "provider_name": None},
    }
}

_OPENAI_INSUFFICIENT_QUOTA_BODY = {
    "error": {
        "message": "You exceeded your current quota, please check your plan and billing details.",
        "type": "insufficient_quota",
        "code": "insufficient_quota",
    }
}

_GEMINI_PREPAYMENT_DEPLETED_BODY = {
    "error": {
        "code": 402,
        "message": "Your prepayment credits are depleted. To resolve this error, go to AI Studio "
        "Billing and purchase the minimum required prepayment.",
        "status": "RESOURCE_EXHAUSTED",
    }
}


def _anthropic_error(body: dict, status_code: int = 400) -> anthropic.BadRequestError:
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    response = httpx.Response(status_code, request=request, headers={"request-id": "req_unit"}, json=body)
    return anthropic.BadRequestError(f"Error code: {status_code} - {body}", response=response, body=body)


def _openai_error(body: dict, status_code: int) -> openai.APIStatusError:
    request = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
    response = httpx.Response(status_code, request=request, headers={"x-request-id": "req_unit"}, json=body)
    return openai.APIStatusError(f"Error code: {status_code} - {body}", response=response, body=body)


def _openrouter_error(body: dict, status_code: int = 402) -> openai.APIStatusError:
    request = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")
    response = httpx.Response(status_code, request=request, headers={"x-openrouter-request-id": "req_unit"}, json=body)
    if status_code == 403:
        return openai.PermissionDeniedError(f"Error code: 403 - {body}", response=response, body=body)
    if status_code == 404:
        return openai.NotFoundError(f"Error code: 404 - {body}", response=response, body=body)
    return openai.APIStatusError(f"Error code: {status_code} - {body}", response=response, body=body)


def _gemini_error(body: dict, status_code: int = 402) -> openai.APIStatusError:
    # Direct Gemini BYOK rides AI Studio's OpenAI-compatible endpoint, so the
    # depleted-prepayment account state arrives as the OpenAI SDK's APIStatusError.
    request = httpx.Request("POST", "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions")
    response = httpx.Response(status_code, request=request, json=body)
    return openai.APIStatusError(f"Error code: {status_code} - {body}", response=response, body=body)


class _GatewayStyleError(Exception):
    """Raised gateway credential failure carrying its typed failure class."""

    def __init__(self, code: str, failure_class: str, status_code: int, body: dict | None = None):
        super().__init__("gateway credential failure")
        self.code = code
        self.failure_class = failure_class
        self.status_code = status_code
        self.body = body


@pytest.fixture
def byok_anthropic_key():
    set_validated_byok_keys({"anthropic": "sk-ant-byok-unit"}, "uid_byok_unit")
    yield
    set_validated_byok_keys({}, "uid_byok_unit")
    set_byok_uid(None)


@pytest.fixture
def byok_openrouter_key():
    set_validated_byok_keys({"openrouter": "sk-or-byok-unit"}, "uid_byok_unit")
    yield
    set_validated_byok_keys({}, "uid_byok_unit")
    set_byok_uid(None)


@pytest.fixture
def byok_openai_key():
    set_validated_byok_keys({"openai": "sk-byok-unit"}, "uid_byok_unit")
    yield
    set_validated_byok_keys({}, "uid_byok_unit")
    set_byok_uid(None)


@pytest.fixture
def byok_gemini_key():
    set_validated_byok_keys({"gemini": "AIza-byok-unit"}, "uid_byok_unit")
    yield
    set_validated_byok_keys({}, "uid_byok_unit")
    set_byok_uid(None)


def test_direct_anthropic_credit_exhaustion_maps_to_typed_429(byok_anthropic_key):
    error = _anthropic_error(_ANTHROPIC_CREDIT_BODY)

    assert is_byok_quota_error(error)

    mapped = conversation_processing_http_exception(error)

    assert isinstance(mapped, HTTPException)
    assert mapped.status_code == 429
    assert mapped.detail == BYOK_QUOTA_ERROR_DETAIL
    assert mapped.detail["code"] == "byok_quota"
    # The provider's error body must not leak into the response contract.
    assert "credit balance" not in str(mapped.detail["message"])


def test_direct_anthropic_usage_limit_maps_to_typed_429(byok_anthropic_key):
    # The residual "500 path" from the 2026-10-24 prod window: same account
    # state as the credit spelling, different provider wording.
    error = _anthropic_error(_ANTHROPIC_USAGE_LIMIT_BODY)

    assert is_byok_quota_error(error)

    mapped = conversation_processing_http_exception(error)

    assert mapped.status_code == 429
    assert mapped.detail == BYOK_QUOTA_ERROR_DETAIL


def test_sdk_wrapped_gateway_quota_envelope_maps_to_typed_429():
    # The gateway answers byok_quota as 429 with its OpenAI-compatible envelope.
    error = _GatewayStyleError(
        code="credential_failure",
        failure_class="byok_quota",
        status_code=429,
        body={"error": {"code": "credential_failure", "failure_class": "byok_quota"}},
    )

    assert is_byok_quota_error(error)
    assert conversation_processing_http_exception(error).detail == BYOK_QUOTA_ERROR_DETAIL


def test_raised_gateway_quota_class_maps_to_typed_429():
    error = _GatewayStyleError(code="credential_failure", failure_class="byok_quota", status_code=400)

    assert is_byok_quota_error(error)
    assert conversation_processing_http_exception(error).status_code == 429


def test_direct_openrouter_credit_exhaustion_maps_to_typed_429(byok_openrouter_key):
    error = _openrouter_error(_OPENROUTER_CREDIT_BODY)

    assert is_byok_quota_error(error)

    mapped = conversation_processing_http_exception(error)

    assert isinstance(mapped, HTTPException)
    assert mapped.status_code == 429
    assert mapped.detail == BYOK_QUOTA_ERROR_DETAIL
    assert mapped.detail["code"] == "byok_quota"
    # The provider's error body must not leak into the response contract.
    assert "credits" not in str(mapped.detail["message"])


def test_openrouter_credit_metadata_alone_classifies(byok_openrouter_key):
    # The limit_source metadata is the machine-readable spelling of the same
    # account state; it must classify even if the message wording changes.
    error = _openrouter_error(
        {"error": {"message": "Request rejected", "code": 402, "metadata": {"limit_source": "openrouter_credits"}}}
    )

    assert is_byok_quota_error(error)
    assert conversation_processing_http_exception(error).status_code == 429


def test_openai_insufficient_quota_maps_to_typed_429(byok_openai_key):
    # The SDK raises the spent-account state as a 429 even though retrying
    # can never succeed; it must still answer the typed quota contract.
    error = _openai_error(_OPENAI_INSUFFICIENT_QUOTA_BODY, 429)

    assert is_byok_quota_error(error)

    mapped = conversation_processing_http_exception(error)

    assert mapped.status_code == 429
    assert mapped.detail == BYOK_QUOTA_ERROR_DETAIL


def test_direct_gemini_prepayment_depleted_maps_to_typed_429(byok_gemini_key):
    # 2026-10: Google answers depleted AI Studio prepayment credits with a plain
    # 402 on the OpenAI-compatible endpoint, so the Gemini BYOK spelling reaches
    # this boundary as the OpenAI SDK's APIStatusError.
    error = _gemini_error(_GEMINI_PREPAYMENT_DEPLETED_BODY)

    assert is_byok_quota_error(error)

    mapped = conversation_processing_http_exception(error)

    assert isinstance(mapped, HTTPException)
    assert mapped.status_code == 429
    assert mapped.detail == BYOK_QUOTA_ERROR_DETAIL
    assert mapped.detail["code"] == "byok_quota"
    # The provider's error body must not leak into the response contract.
    assert "prepayment" not in str(mapped.detail["message"])


def test_gemini_free_tier_unavailable_is_invalid_key(byok_gemini_key):
    error = gemini_permission_denied()
    assert classify_byok_provider_failure(error) == ('byok_invalid_key', 'gemini')
    assert classify_byok_provider_failure(gemini_permission_denied('Project access denied')) is None

    mapped = conversation_processing_http_exception(error)
    assert mapped.status_code == 429
    assert mapped.detail == BYOK_INVALID_KEY_ERROR_DETAIL


def test_openrouter_rate_limit_metadata_maps_to_typed_429(byok_openrouter_key):
    error = _openrouter_error(
        {"error": {"message": "Rate limit exceeded", "code": 429, "metadata": {"limit_source": "requester_rates"}}},
        status_code=429,
    )

    mapped = conversation_processing_http_exception(error)

    assert mapped.status_code == 429
    assert mapped.detail == BYOK_RATE_LIMIT_ERROR_DETAIL


def test_gateway_byok_auth_maps_to_typed_invalid_key():
    # The gateway answers a rejected BYOK key as credential_failure/byok_auth
    # (401). The conversation boundary keeps the throttled typed answer so a
    # stale key is never mistaken for a server fault or an Omi session expiry.
    error = _GatewayStyleError(
        code="credential_failure",
        failure_class="byok_auth",
        status_code=401,
        body={"error": {"code": "credential_failure", "failure_class": "byok_auth"}},
    )

    mapped = conversation_processing_http_exception(error)

    assert mapped.status_code == 429
    assert mapped.detail == BYOK_INVALID_KEY_ERROR_DETAIL
    assert mapped.detail["code"] == "byok_invalid_key"


def test_direct_anthropic_invalid_key_maps_to_typed_invalid_key(byok_anthropic_key):
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    body = {"type": "error", "error": {"type": "authentication_error", "message": "invalid x-api-key"}}
    response = httpx.Response(401, request=request, json=body)
    error = anthropic.AuthenticationError(f"Error code: 401 - {body}", response=response, body=body)

    mapped = conversation_processing_http_exception(error)

    assert mapped.status_code == 429
    assert mapped.detail == BYOK_INVALID_KEY_ERROR_DETAIL


def test_server_paid_provider_failures_stay_loud_500(caplog):
    # The same provider error raised on Omi's own key (no validated BYOK key in
    # the request context) is a genuine server fault: generic 500, ERROR log.
    caplog.set_level(logging.WARNING, logger="utils.llm.gateway_error_contract")
    credit_error = _anthropic_error(_ANTHROPIC_CREDIT_BODY)
    openrouter_error = _openrouter_error(_OPENROUTER_CREDIT_BODY)

    for error in (credit_error, openrouter_error, gemini_permission_denied()):
        assert classify_byok_provider_failure(error) is None
        mapped = conversation_processing_http_exception(error)
        assert mapped.status_code == 500
        assert mapped.detail == GENERIC_CONVERSATION_PROCESSING_ERROR_DETAIL

    assert [record for record in caplog.records if record.levelno >= logging.ERROR]
    assert not [
        record for record in caplog.records if record.levelno == logging.WARNING and "byok=true" in record.getMessage()
    ]


def test_other_402_responses_keep_the_generic_500(byok_openrouter_key):
    # A 402 without OpenRouter's credit markers is not an identified account
    # state, so it keeps the privacy-safe generic response.
    error = _openrouter_error({"error": {"message": "Payment required", "code": 402}})

    assert not is_byok_quota_error(error)

    mapped = conversation_processing_http_exception(error)

    assert mapped.status_code == 500
    assert mapped.detail == GENERIC_CONVERSATION_PROCESSING_ERROR_DETAIL

    gemini_unrelated = _gemini_error({"error": {"code": 402, "message": "Payment required"}})

    assert not is_byok_quota_error(gemini_unrelated)
    assert (
        conversation_processing_http_exception(gemini_unrelated).detail == GENERIC_CONVERSATION_PROCESSING_ERROR_DETAIL
    )


@pytest.mark.parametrize(
    'provider_detail',
    [
        *[
            {'metadata': {'ineligibility_reasons': [{'reason': reason, 'endpoint_count': 1}]}}
            for reason in ('zdr-violation-by-account', 'model-ignored-by-guardrail', 'endpoint-policy-excluded')
        ],
        {'message': 'Model blocked by guardrail: model-ignored-by-guardrail'},
        {
            'message': 'No endpoints found that can be served by your own provider keys. '
            'This workspace is restricted to BYOK capacity.'
        },
    ],
)
def test_openrouter_route_unavailable_is_typed_account_state(byok_openrouter_key, provider_detail, caplog, monkeypatch):
    from utils.llm import byok_errors

    monkeypatch.setenv('OMI_BYOK_ROUTE_TYPED_ERRORS', '1')
    error = _openrouter_error({'error': provider_detail}, status_code=404)
    assert byok_errors.classify_byok_llm_error(error) == 'route_unavailable'
    byok_errors.handle_llm_error(error, 'openrouter', feature='conv_structure')
    mapped = conversation_processing_http_exception(error)

    assert mapped.status_code == 429
    assert mapped.detail == BYOK_ROUTE_UNAVAILABLE_ERROR_DETAIL
    assert is_byok_account_state_http_exception(mapped)
    assert byok_failure_class_of(mapped) == 'byok_route_unavailable'
    assert [(record.levelno, record.exc_info) for record in caplog.records] == [(logging.WARNING, None)] * 2
    assert 'failure_class=byok_route_unavailable provider=openrouter route=conversation_processing' in caplog.text
    assert 'uid=' not in caplog.text


def test_route_unavailable_requires_a_validated_openrouter_key():
    error = _openrouter_error(
        {'error': {'message': 'Model blocked by guardrail: model-ignored-by-guardrail'}}, status_code=404
    )
    assert conversation_processing_http_exception(error).status_code == 500


def test_unrelated_404s_keep_the_generic_500(byok_openrouter_key):
    missing_model = _openrouter_error({'error': {'message': 'Model not found'}}, status_code=404)
    other_provider = _gemini_error(
        {'error': {'message': 'Model blocked by guardrail: model-ignored-by-guardrail'}}, status_code=404
    )
    for error in (missing_model, other_provider):
        assert conversation_processing_http_exception(error).status_code == 500


def test_route_unavailable_switch_restores_existing_classification(byok_openrouter_key, monkeypatch):
    monkeypatch.setenv('OMI_BYOK_ROUTE_TYPED_ERRORS', '0')
    error = _openrouter_error(
        {'error': {'message': 'Model blocked by guardrail: model-ignored-by-guardrail'}}, status_code=404
    )
    mapped = conversation_processing_http_exception(error)
    assert mapped.status_code == 429
    assert mapped.detail == BYOK_INVALID_KEY_ERROR_DETAIL
    route_detail = {'metadata': {'ineligibility_reasons': [{'reason': 'endpoint-policy-excluded'}]}}
    new_only = conversation_processing_http_exception(_openrouter_error({'error': route_detail}, status_code=404))
    assert new_only.status_code == 500
    assert new_only.detail == GENERIC_CONVERSATION_PROCESSING_ERROR_DETAIL
    assert conversation_processing_http_exception(_openrouter_error(_OPENROUTER_CREDIT_BODY)).status_code == 429


def test_other_provider_bad_requests_keep_the_generic_500(byok_anthropic_key):
    # Any other 400 (here: an invalid request) is not account state the user can
    # fix by topping up, so it keeps the privacy-safe generic response.
    error = _anthropic_error(
        {"type": "error", "error": {"type": "invalid_request_error", "message": "max_tokens is required"}}
    )

    assert not is_byok_quota_error(error)

    mapped = conversation_processing_http_exception(error)

    assert mapped.status_code == 500
    assert mapped.detail == GENERIC_CONVERSATION_PROCESSING_ERROR_DETAIL


def test_byok_rate_limit_contract_is_unchanged():
    error = _GatewayStyleError(
        code="credential_failure",
        failure_class="byok_rate_limit",
        status_code=429,
        body={"error": {"code": "credential_failure", "failure_class": "byok_rate_limit"}},
    )

    assert not is_byok_quota_error(error)

    mapped = conversation_processing_http_exception(error)

    assert mapped.status_code == 429
    assert mapped.detail == BYOK_RATE_LIMIT_ERROR_DETAIL


def test_unrelated_exceptions_keep_the_generic_500():
    for error in (ValueError("credit balance is too low in some transcript text"), KeyError("notes")):
        assert not is_byok_quota_error(error)
        mapped = conversation_processing_http_exception(error)
        assert mapped.status_code == 500
        assert mapped.detail == GENERIC_CONVERSATION_PROCESSING_ERROR_DETAIL


def test_byok_failure_logs_one_structured_warning_not_error(byok_anthropic_key, caplog):
    # The incident signature was severity=ERROR tracebacks; a user's spent
    # provider account must surface as exactly one structured WARNING line.
    caplog.set_level(logging.WARNING, logger="utils.llm.gateway_error_contract")
    error = _anthropic_error(_ANTHROPIC_CREDIT_BODY)

    conversation_processing_http_exception(error)

    warnings = [
        record for record in caplog.records if record.levelno == logging.WARNING and "byok=true" in record.getMessage()
    ]
    assert len(warnings) == 1
    message = warnings[0].getMessage()
    assert "failure_class=byok_quota" in message
    assert "provider=anthropic" in message
    assert "route=conversation_processing" in message
    # No traceback at WARNING, and nothing at ERROR for the byok failure.
    assert warnings[0].exc_info is None
    assert not [record for record in caplog.records if record.levelno >= logging.ERROR]
    # No provider error body and no key material in the line.
    assert "credit balance" not in message
    assert "sk-ant" not in message


def test_byok_failure_class_is_readable_off_wrapped_exceptions(byok_anthropic_key):
    # Wrappers (finalization, background funnels) re-raise the typed boundary
    # exception as their cause; the severity downgrades read the verdict back.
    typed = conversation_processing_http_exception(_anthropic_error(_ANTHROPIC_CREDIT_BODY))
    wrapped: BaseException | None = None
    try:
        try:
            raise typed
        except HTTPException as cause:
            raise RuntimeError("processing_failed") from cause
    except RuntimeError as error:
        wrapped = error
    assert wrapped is not None

    assert byok_failure_class_of(typed) == "byok_quota"
    assert byok_failure_class_of(wrapped) == "byok_quota"
    assert byok_failure_class_of(ValueError("unrelated")) is None


def test_background_task_funnel_downgrades_byok_failures(caplog):
    # The executor failure callback is what printed full ERROR tracebacks for
    # submitted processing work; a typed byok failure must not reach it.
    from concurrent.futures import Future

    from utils.executors import _log_background_failure

    caplog.set_level(logging.WARNING, logger="utils.executors")
    typed = HTTPException(status_code=429, detail=BYOK_QUOTA_ERROR_DETAIL)

    byok_future = Future()
    byok_future.set_exception(typed)
    _log_background_failure("process_byok_unit", byok_future)

    warnings = [
        record for record in caplog.records if record.levelno == logging.WARNING and "byok=true" in record.getMessage()
    ]
    assert len(warnings) == 1
    assert "failure_class=byok_quota" in warnings[0].getMessage()
    assert not [record for record in caplog.records if record.levelno >= logging.ERROR]
    assert warnings[0].exc_info is None

    caplog.clear()
    server_future = Future()
    server_future.set_exception(ValueError("real failure"))
    _log_background_failure("process_server_unit", server_future)

    errors = [record for record in caplog.records if record.levelno >= logging.ERROR]
    assert len(errors) == 1
    assert errors[0].exc_info is not None


def test_finalization_failure_metric_reason_separates_byok():
    from utils.observability.finalization import FinalizationFailureReason, classify_finalization_failure

    typed = HTTPException(status_code=429, detail=BYOK_QUOTA_ERROR_DETAIL)
    assert classify_finalization_failure(typed) is FinalizationFailureReason.byok_provider

    server_fault = _anthropic_error(_ANTHROPIC_CREDIT_BODY)
    assert classify_finalization_failure(server_fault) is FinalizationFailureReason.provider
    assert classify_finalization_failure(ValueError("bug")) is FinalizationFailureReason.processing


def test_typed_byok_account_state_responses_are_recognised_above_the_boundary(byok_anthropic_key):
    # The boundary's own typed 429s for a spent or rate-limited BYOK account are
    # what lifecycle owners must log by bounded class instead of as a traceback.
    quota = conversation_processing_http_exception(_anthropic_error(_ANTHROPIC_CREDIT_BODY))
    rate_limit = conversation_processing_http_exception(
        _GatewayStyleError(
            code="credential_failure",
            failure_class="byok_rate_limit",
            status_code=429,
            body={"error": {"code": "credential_failure", "failure_class": "byok_rate_limit"}},
        )
    )

    assert is_byok_account_state_http_exception(quota)
    assert is_byok_account_state_http_exception(rate_limit)


def test_other_failures_are_not_byok_account_state_responses():
    generic = conversation_processing_http_exception(RuntimeError("boom"))

    assert not is_byok_account_state_http_exception(generic)
    # The raw provider error is classified at the boundary, not above it.
    assert not is_byok_account_state_http_exception(_anthropic_error(_ANTHROPIC_CREDIT_BODY))
    # A 429 that is not the boundary's typed BYOK detail stays a generic failure.
    assert not is_byok_account_state_http_exception(HTTPException(status_code=429, detail="Too Many Requests"))
    assert not is_byok_account_state_http_exception(HTTPException(status_code=429, detail={"code": "other"}))
    assert not is_byok_account_state_http_exception(HTTPException(status_code=402, detail=BYOK_QUOTA_ERROR_DETAIL))


_OPENROUTER_BYOK_WORKSPACE_404_BODY = {
    "error": {
        "message": "No endpoints found that can be served by your own provider keys. "
        "This workspace is restricted to BYOK capacity. "
        "Add provider keys at https://openrouter.ai/workspaces/default/byok",
        "code": 404,
        "metadata": {
            "routing_funnel": [
                {"step": "Initial Endpoints", "endpoint_count": 2},
                {"step": "Filter by Regional Surcharge", "endpoint_count": 1},
            ],
            "failed_routing_step": "Add BYOK Endpoints",
        },
    }
}

_OPENROUTER_GUARDRAIL_404_BODY = {
    "error": {
        "message": "0 endpoints out of 1 requested are available matching your guardrail restrictions and data policy. "
        "We removed them for the following reasons (an endpoint may have matched multiple reasons):\n"
        "Model blocked by guardrail: 1 endpoint excluded; configurable at https://openrouter.ai/workspaces/default/guardrails",
        "code": 404,
        "metadata": {
            "input_endpoint_count": 1,
            "ineligibility_reasons": [
                {
                    "reason": "model-ignored-by-guardrail",
                    "endpoint_count": 1,
                    "configure_url": "https://openrouter.ai/workspaces/default/guardrails",
                }
            ],
            "failed_routing_step": "Filter by Guardrails",
        },
    }
}

_OPENROUTER_ZDR_404_BODY = {
    "error": {
        "message": "0 endpoints out of 1 requested are available matching your guardrail restrictions and data policy. "
        "We removed them for the following reasons (an endpoint may have matched multiple reasons):\n"
        "ZDR violation (account settings): 1 endpoint excluded; configurable at https://openrouter.ai/settings/privacy",
        "code": 404,
        "metadata": {
            "input_endpoint_count": 1,
            "ineligibility_reasons": [
                {
                    "reason": "zdr-violation-by-account",
                    "endpoint_count": 1,
                    "configure_url": "https://openrouter.ai/settings/privacy",
                }
            ],
            "failed_routing_step": "Filter by Guardrails",
        },
    }
}

_OPENROUTER_DATA_POLICY_404_BODY = {
    "error": {
        "message": "No endpoints found matching your data policy (Free model publication).",
        "code": 404,
    }
}

_OPENROUTER_KEY_LIMIT_403_BODY = {
    "error": {
        "message": "Key limit exceeded (total limit). Manage it using https://openrouter.ai/workspaces/default/keys/abc "
        "$0.00 of $0.00 used; does not reset. Limit: Per-API key limit.",
        "code": 403,
        "metadata": {
            "limit_source": "openrouter_key_limit",
            "scope": "key_limit",
            "limit_usd": 0,
            "spend_usd": 0,
        },
    }
}

_OPENROUTER_IN_FLIGHT_BUDGET_402_BODY = {
    "error": {
        "message": "This request would exceed your available credits given your current in-flight requests. "
        "Retry after in-flight requests settle, or add credits.",
        "code": 402,
        "metadata": {
            "reason": "in_flight_budget_exhausted",
            "limit_source": "openrouter_in_flight_budget",
        },
    }
}


@pytest.mark.parametrize(
    "body, expected_detail",
    [
        (_OPENROUTER_BYOK_WORKSPACE_404_BODY, BYOK_ROUTE_UNAVAILABLE_ERROR_DETAIL),
        (_OPENROUTER_GUARDRAIL_404_BODY, BYOK_ROUTE_UNAVAILABLE_ERROR_DETAIL),
        (_OPENROUTER_ZDR_404_BODY, BYOK_ROUTE_UNAVAILABLE_ERROR_DETAIL),
        (_OPENROUTER_DATA_POLICY_404_BODY, BYOK_INVALID_KEY_ERROR_DETAIL),
    ],
    ids=["byok_workspace_only", "guardrail_blocked", "zdr_account_settings", "data_policy"],
)
def test_openrouter_account_restriction_404_maps_to_typed_429(
    byok_openrouter_key, caplog, body, expected_detail, monkeypatch
):
    monkeypatch.setenv('OMI_BYOK_ROUTE_TYPED_ERRORS', '1')
    caplog.set_level(logging.WARNING, logger="utils.llm.gateway_error_contract")
    error = _openrouter_error(body, status_code=404)

    assert classify_byok_provider_failure(error) == (expected_detail["code"], "openrouter")
    mapped = conversation_processing_http_exception(error)

    assert mapped.status_code == 429
    assert mapped.detail == expected_detail
    assert "openrouter.ai" not in str(mapped.detail["message"])
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING and "byok=true" in r.getMessage()]
    assert len(warnings) == 1
    assert f'failure_class={expected_detail["code"]}' in warnings[0].getMessage()
    assert "provider=openrouter" in warnings[0].getMessage()
    assert warnings[0].exc_info is None
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


def test_openrouter_key_limit_403_and_in_flight_budget_402_map_to_typed_429(byok_openrouter_key, caplog):
    caplog.set_level(logging.WARNING, logger="utils.llm.gateway_error_contract")

    key_limit = _openrouter_error(_OPENROUTER_KEY_LIMIT_403_BODY, status_code=403)
    assert classify_byok_provider_failure(key_limit) == ("byok_quota", "openrouter")
    mapped_limit = conversation_processing_http_exception(key_limit)
    assert mapped_limit.status_code == 429
    assert mapped_limit.detail == BYOK_QUOTA_ERROR_DETAIL

    in_flight = _openrouter_error(_OPENROUTER_IN_FLIGHT_BUDGET_402_BODY, status_code=402)
    assert classify_byok_provider_failure(in_flight) == ("byok_rate_limit", "openrouter")
    mapped_inflight = conversation_processing_http_exception(in_flight)
    assert mapped_inflight.status_code == 429
    assert mapped_inflight.detail == BYOK_RATE_LIMIT_ERROR_DETAIL

    warnings = [r for r in caplog.records if r.levelno == logging.WARNING and "byok=true" in r.getMessage()]
    assert len(warnings) == 2
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


def test_openrouter_account_restrictions_stay_loud_500_on_server_paid_key(caplog):
    caplog.set_level(logging.WARNING, logger="utils.llm.gateway_error_contract")
    for status_code, body in (
        (404, _OPENROUTER_BYOK_WORKSPACE_404_BODY),
        (404, _OPENROUTER_GUARDRAIL_404_BODY),
        (404, _OPENROUTER_ZDR_404_BODY),
        (404, _OPENROUTER_DATA_POLICY_404_BODY),
        (403, _OPENROUTER_KEY_LIMIT_403_BODY),
        (402, _OPENROUTER_IN_FLIGHT_BUDGET_402_BODY),
    ):
        error = _openrouter_error(body, status_code=status_code)
        assert classify_byok_provider_failure(error) is None
        mapped = conversation_processing_http_exception(error)
        assert mapped.status_code == 500
        assert mapped.detail == GENERIC_CONVERSATION_PROCESSING_ERROR_DETAIL

    assert len([r for r in caplog.records if r.levelno >= logging.ERROR]) == 6
    assert not [r for r in caplog.records if r.levelno == logging.WARNING and "byok=true" in r.getMessage()]


def test_openrouter_metadata_only_classifies_without_message_markers(byok_openrouter_key, monkeypatch):
    monkeypatch.setenv('OMI_BYOK_ROUTE_TYPED_ERRORS', '1')
    step_only = _openrouter_error(
        {
            "error": {
                "message": "Request rejected",
                "code": 404,
                "metadata": {"failed_routing_step": "Add BYOK Endpoints"},
            }
        },
        status_code=404,
    )
    reason_only = _openrouter_error(
        {
            "error": {
                "message": "Request rejected",
                "code": 404,
                "metadata": {"ineligibility_reasons": [{"reason": "zdr-violation-by-account", "endpoint_count": 1}]},
            }
        },
        status_code=404,
    )
    key_limit_only = _openrouter_error(
        {"error": {"message": "Request rejected", "code": 403, "metadata": {"limit_source": "openrouter_key_limit"}}},
        status_code=403,
    )
    assert classify_byok_provider_failure(step_only) == ("byok_invalid_key", "openrouter")
    assert classify_byok_provider_failure(reason_only) == ("byok_route_unavailable", "openrouter")
    assert classify_byok_provider_failure(key_limit_only) == ("byok_quota", "openrouter")


def test_dual_openrouter_and_gemini_byok_keys_do_not_shadow_gemini_402():
    set_validated_byok_keys({"openrouter": "sk-or-byok-unit", "gemini": "AIza-byok-unit"}, "uid_dual_byok")
    try:
        gemini_err = _gemini_error(_GEMINI_PREPAYMENT_DEPLETED_BODY)
        assert classify_byok_provider_failure(gemini_err) == ("byok_quota", "gemini")
        unrelated_402 = _openrouter_error({"error": {"message": "Payment required", "code": 402}}, status_code=402)
        assert classify_byok_provider_failure(unrelated_402) is None
    finally:
        set_validated_byok_keys({}, "uid_dual_byok")
        set_byok_uid(None)


def test_unrelated_openrouter_404_and_403_stay_loud_500(byok_openrouter_key):
    unknown_model = _openrouter_error(
        {"error": {"message": "No endpoints found for nonexistent/model-typo.", "code": 404}},
        status_code=404,
    )
    generic_forbidden = _openrouter_error(
        {"error": {"message": "Forbidden endpoint.", "code": 403}},
        status_code=403,
    )
    for error in (unknown_model, generic_forbidden):
        assert classify_byok_provider_failure(error) is None
        mapped = conversation_processing_http_exception(error)
        assert mapped.status_code == 500
        assert mapped.detail == GENERIC_CONVERSATION_PROCESSING_ERROR_DETAIL
