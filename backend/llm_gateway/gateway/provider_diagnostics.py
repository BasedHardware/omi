"""Privacy-safe classifiers shared by the gateway HTTP transports."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any, cast

import httpx

from llm_gateway.gateway.schemas import ProviderRejection


def flex_429_diagnostics(body: bytes, headers: httpx.Headers) -> str:
    # The bounded preview can be truncated or echo user input. Never log free text, even for unknown codes.
    try:
        payload = json.loads(body)
    except (ValueError, RecursionError):
        payload = None
    error = cast(dict[str, Any], payload).get('error') if isinstance(payload, dict) else None
    code = cast(dict[str, Any], error).get('code') if isinstance(error, dict) else None
    if code not in ('flex_unavailable', 'rate_limit_exceeded', 'insufficient_quota', 'billing_hard_limit_reached'):
        code = 'unknown'

    def field(name: str, pattern: str) -> str:
        value = headers.get(name)
        if value is None:
            return 'missing'
        return value if len(value) <= 32 and re.fullmatch(pattern, value) else 'invalid'

    count = r'[0-9]{1,15}'
    duration = r'(?:[0-9]{1,9}(?:\.[0-9]{1,6})?(?:ms|s|m|h|d)){1,5}'
    delay = r'[0-9]{1,12}(?:\.[0-9]{1,6})?'
    fields = [f'code={code}']
    for kind in ('requests', 'tokens'):
        for key, pattern in (('limit', count), ('remaining', count), ('reset', duration)):
            fields.append(f"{key}_{kind}={field(f'x-ratelimit-{key}-{kind}', pattern)}")
    fields.extend(
        [
            f"retry_after={field('retry-after', delay)}",
            f"retry_after_ms={field('retry-after-ms', delay)}",
            f"should_retry={field('x-should-retry', 'true|false')}",
        ]
    )
    return ' '.join(fields)


_PROVIDER_REJECTION_PARAMS = {
    'model': 'model',
    'messages': 'messages',
    'response_format': 'response_format',
    'reasoning_effort': 'reasoning_effort',
    'temperature': 'temperature',
    'max_tokens': 'output_limit',
    'max_completion_tokens': 'output_limit',
    'prompt_cache_key': 'prompt_cache',
    'prompt_cache_options': 'prompt_cache',
    'tools': 'tools',
    'tool_choice': 'tools',
    'stream': 'stream',
    'stream_options': 'stream',
}

# Attachment-shaped param suffixes under ``messages``: rejections naming them
# are about the user's file, not the request the gateway constructed.
_ATTACHMENT_PARAM_SUFFIXES = (
    '.file.file_id',
    '.file',
    '.file_id',
    '.image_url',
    '.image_url.url',
)


def provider_rejection(body: bytes) -> ProviderRejection:
    """Extract only allowlisted provider error semantics from a bounded body preview."""
    try:
        parsed = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return ProviderRejection.OTHER_4XX
    if not isinstance(parsed, Mapping):
        return ProviderRejection.OTHER_4XX
    error = cast(Mapping[str, Any], parsed).get('error')
    if not isinstance(error, Mapping):
        return ProviderRejection.OTHER_4XX

    error = cast(Mapping[str, Any], error)
    code = error.get('code')
    if code == 'context_length_exceeded':
        return ProviderRejection.CONTEXT_LENGTH_EXCEEDED
    if code == 'model_not_found':
        return ProviderRejection.MODEL_NOT_FOUND

    prefix = 'unsupported' if code == 'unsupported_parameter' else None
    if code in {'invalid_parameter', 'invalid_value', 'invalid_type'}:
        prefix = 'invalid'
    if prefix is not None:
        raw_param = error.get('param')
        if isinstance(raw_param, str) and raw_param.endswith(_ATTACHMENT_PARAM_SUFFIXES):
            # Attachment-shaped params (stale file id, unreadable image) live
            # under ``messages`` but are about the user's file, not our request
            # shape. Keep them distinguishable so composition boundaries do
            # not report unreadable input as a server fault.
            return (
                ProviderRejection.INVALID_ATTACHMENT
                if prefix == 'invalid'
                else ProviderRejection.UNSUPPORTED_ATTACHMENT
            )
        root_param = raw_param.split('[', 1)[0].split('.', 1)[0] if isinstance(raw_param, str) else ''
        bounded_param = _PROVIDER_REJECTION_PARAMS.get(root_param, 'other')
        return ProviderRejection(f'{prefix}_{bounded_param}')

    if error.get('type') == 'invalid_request_error':
        return ProviderRejection.INVALID_REQUEST
    return ProviderRejection.OTHER_4XX
