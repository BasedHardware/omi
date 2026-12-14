"""OpenRouter direct-lane failures as surfaced by the OpenAI SDK."""

import httpx
import openai


def openrouter_credits_exhausted() -> openai.APIStatusError:
    body = {
        'error': {'code': 402, 'message': 'Private billing details', 'metadata': {'limit_source': 'openrouter_credits'}}
    }
    request = httpx.Request('POST', 'https://openrouter.ai/api/v1/chat/completions')
    response = httpx.Response(402, request=request, json=body)
    return openai.APIStatusError(f'Error code: 402 - {body}', response=response, body=body)
