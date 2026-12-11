"""OpenAI SDK errors shaped like responses from Gemini’s compatibility endpoint."""

import httpx
import openai

GEMINI_FREE_TIER_UNAVAILABLE = 'The Gemini API free tier is not available for this project'


def gemini_permission_denied(message: str = GEMINI_FREE_TIER_UNAVAILABLE) -> openai.PermissionDeniedError:
    body = [{'error': {'code': 403, 'message': message, 'status': 'PERMISSION_DENIED'}}]
    request = httpx.Request('POST', 'https://generativelanguage.googleapis.com/v1beta/openai/chat/completions')
    response = httpx.Response(403, request=request, json=body)
    return openai.PermissionDeniedError(f'Error code: 403 - {body}', response=response, body=body)
