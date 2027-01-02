"""OpenRouter and gateway credit and rate-limit failures as surfaced by the OpenAI SDK."""

import httpx
import openai


def _quota_error(url: str, status_code: int, **fields) -> openai.APIStatusError:
    body = {'error': {'message': 'Private billing details', **fields}}
    request = httpx.Request('POST', url)
    response = httpx.Response(status_code, request=request, json=body)
    return openai.APIStatusError(f'Error code: {status_code} - {body}', response=response, body=body)


def openrouter_credits_exhausted(status_code: int = 402) -> openai.APIStatusError:
    return _quota_error(
        'https://openrouter.ai/api/v1/chat/completions',
        status_code,
        code=status_code,
        metadata={'limit_source': 'openrouter_credits'},
    )


def gateway_quota_exhausted() -> openai.APIStatusError:
    return _quota_error(
        'https://gateway.test/v1/chat/completions', 429, code='credential_failure', failure_class='byok_quota'
    )


def gateway_rate_limited() -> openai.APIStatusError:
    return _quota_error(
        'https://gateway.test/v1/chat/completions', 429, code='credential_failure', failure_class='byok_rate_limit'
    )
