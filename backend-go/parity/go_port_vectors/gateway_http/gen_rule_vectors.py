"""Write rule vectors for the Go gateway port from the real Python gateway functions.

Run from ``backend/``::

    PYTHONPATH=../backend-go .venv/bin/python -m parity.go_port_vectors.gateway_http.gen_rule_vectors

Hermetic: pure functions only, no network, no Firestore, synthetic values. Every expected
value is computed by the Python gateway; nothing here is typed by hand. Output is canonical
JSON so a second run is byte-identical.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

os.environ.setdefault('OMI_LLM_GATEWAY_SERVICE_TOKEN', 'test-gateway-service-token')
os.environ.setdefault('LLM_GATEWAY_IDEMPOTENCY_ENCRYPTION_SECRET', 'synthetic-idempotency-secret-0123456789abcdef')

from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from starlette.responses import JSONResponse  # noqa: E402

from llm_gateway.gateway import auth, executor, providers  # noqa: E402
from llm_gateway.gateway.accounting import (  # noqa: E402
    cache_requested_for_openai_request,
    complete_openai_embedding_usage,
    openai_usage_from_response,
)
from llm_gateway.gateway.auth import ServiceCaller  # noqa: E402
from llm_gateway.gateway.credentials import (  # noqa: E402
    build_byok_credential_context,
    build_omi_managed_credential_context,
)
from llm_gateway.gateway.idempotency_store import IdempotencyError, Operation, _KeyRing  # noqa: E402
from llm_gateway.gateway.provider_types import ProviderFailure  # noqa: E402
from llm_gateway.gateway.request_context import resolve_request_id  # noqa: E402
from llm_gateway.gateway.schemas import ProviderRef  # noqa: E402
from llm_gateway.gateway.sse import SSEEventDecoder  # noqa: E402
from llm_gateway.idempotency_request import canonical_request  # noqa: E402
from llm_gateway.routers.openai_compatible import _error_response  # noqa: E402

REPO = Path(__file__).resolve().parents[4]
RULES_OUT = REPO / 'backend-go/internal/api/gateway/rules/testdata/python_vectors.json'
STORE_OUT = REPO / 'backend-go/internal/adapters/gatewaystore/testdata/python_crypto_vectors.json'

BODIES = [
    '{"model":"omi:auto:conv-structure","messages":[{"role":"user","content":"synthetic prompt"}]}',
    '{"b":1,"a":2,"b":3}',
    '{"temperature":1.0,"top_p":1e-05,"n":10,"seed":-0,"x":1E3,"y":0.1,"z":123456789012345678.0,"w":1e16,"v":1e15}',
    '{"u":"caf\\u00e9 \\ud83d\\ude00 \\u2028 \\u007f \\" \\\\ / \\b\\f\\n\\r\\t \\u0001"}',
    '{"u":"café 😀 日本語"}',
    '{"é":1,"z":2,"a":3,"😀":4,"Z":5}',
    '{"response_format":{"type":"json_schema","json_schema":{"name":"n","schema":{"type":"object","properties":{"b":{"type":"string"},"a":{"type":"object","properties":{"y":{},"x":{}}}},"$defs":{"q":{"properties":{"k2":{},"k1":{}}}},"items":[{"properties":{"i":{}}}],"not":{"properties":{"n":{}}},"default":{"properties":{"ignored":1}}}}}}',
    '{"response_format":{"type":"json_object","json_schema":{"schema":{"properties":{"a":{}}}}}}',
    '{"tools":[{"type":"function","function":{"name":"f","parameters":{"properties":{"second":{},"first":{}},"anyOf":[{"properties":{"z":{},"y":{}}}]}}},"bad",{"function":7}]}',
    '{"nested":{"k":[1,2.5,true,false,null,{"deep":[[]]}]},"big":123456789012345678901234567890,"neg":-12.50}',
    '{"f":4.9e-324,"g":1.7976931348623157e308,"h":0.000123,"i":123456.789e3,"j":5e-5,"k":-0.0}',
    '[1,2,3]',
    '"text"',
    '{"inf":1e999}',
]

FORWARDED = [{}, {'openai': 'sk-synthetic'}, {'openai': 'sk-b', 'anthropic': 'sk-a'}]


def _canonical() -> list[dict[str, Any]]:
    out = []
    for raw in BODIES:
        for forwarded in FORWARDED:
            source = 'service_forwarded_byok' if forwarded else 'omi_managed'
            try:
                body = json.loads(raw)
                canonical = canonical_request(body, source, forwarded).decode() if isinstance(body, dict) else None
                failed = canonical is None
            except ValueError:
                canonical, failed = None, True
            try:
                rendered = bytes(JSONResponse(content=json.loads(raw)).body).decode()
            except ValueError:
                rendered = None
            out.append(
                {
                    'body': raw,
                    'source': source,
                    'forwarded': forwarded,
                    'canonical': canonical,
                    'not_keyable': failed,
                    'response_body': rendered,
                }
            )
    return out


def _scopes() -> list[dict[str, Any]]:
    out = []
    for name, uid, tenant, key in [
        ('backend', 'uid-test-1', None, '0b0e7d5e-3b0a-4c58-9a3e-1f2f4d5e6a7b'),
        ('backend', 'uid-test-1', 'tenant-a', '0b0e7d5e-3b0a-4c58-9a3e-1f2f4d5e6a7b'),
        ('omi-web', 'uid-tést-é', None, 'ffffffff-ffff-ffff-ffff-ffffffffffff'),
    ]:
        caller = ServiceCaller(name=name, user_uid=uid, tenant_id=tenant)
        for environment in ('prod', 'dev'):
            operation = Operation.for_caller(caller, key, environment)
            out.append(
                {
                    'environment': environment,
                    'caller': name,
                    'owner': uid,
                    'tenant': tenant,
                    'key': key,
                    'document': json.dumps([environment, name, uid, tenant, key], separators=(',', ':')),
                    'document_id': operation.document_id,
                }
            )
    for bad in ('.', '..', 'a/b', '__x__', None):
        try:
            Operation.for_caller(ServiceCaller(name='backend', user_uid=bad), BODIES[0][:0] + '0' * 8, 'prod')
            refused = False
        except IdempotencyError:
            refused = True
        out.append({'owner': bad, 'refused': refused})
    return out


def _errors() -> list[dict[str, Any]]:
    out = []
    managed = build_omi_managed_credential_context(ServiceCaller(name='backend'))
    byok = build_byok_credential_context(ServiceCaller(name='backend'), {'openai': 'sk-synthetic'})
    ref = ProviderRef(provider='openai', model='gpt-synthetic')
    bodies = [
        b'',
        b'not json',
        b'[]',
        b'{"error":"text"}',
        b'{"error":{"code":"context_length_exceeded"}}',
        b'{"error":{"code":"model_not_found"}}',
        b'{"error":{"code":"unsupported_parameter","param":"temperature"}}',
        b'{"error":{"code":"unsupported_parameter","param":"messages[2].content[0].file.file_id"}}',
        b'{"error":{"code":"invalid_value","param":"max_tokens"}}',
        b'{"error":{"code":"invalid_type","param":"tool_choice.function"}}',
        b'{"error":{"code":"invalid_parameter","param":"stream_options.include_usage"}}',
        b'{"error":{"code":"invalid_parameter","param":7}}',
        b'{"error":{"code":"invalid_value","param":"messages[0].content[1].image_url"}}',
        b'{"error":{"code":"invalid_value","param":"prompt_cache_key"}}',
        b'{"error":{"code":"invalid_value","param":"unheard_of"}}',
        b'{"error":{"type":"invalid_request_error"}}',
        b'{"error":{"type":"other"}}',
    ]
    for status in (400, 401, 402, 403, 404, 408, 409, 422, 429, 500, 502, 503, 529):
        for credentials in (managed, byok):
            for body in bodies if status in (400, 404, 422) else bodies[:1]:
                for retry_after in (None, '7', ' 12 ', 'Wed, 21 Oct 2026 07:28:00 GMT', '-1', '1.5'):
                    if retry_after is not None and status != 429:
                        continue
                    try:
                        providers._raise_for_status(
                            status, body, credential_mode=credentials.mode, retry_after_header=retry_after
                        )
                    except ProviderFailure as failure:
                        mapped = executor._map_provider_failure(failure, credentials, ref)
                        response = _error_response(mapped)
                        out.append(
                            {
                                'status': status,
                                'byok': credentials is byok,
                                'body': body.decode(),
                                'retry_after': retry_after,
                                'class': failure.failure_class.value,
                                'rejection': failure.provider_rejection.value,
                                'retry_after_seconds': failure.retry_after_seconds,
                                'http_status': response.status_code,
                                'response_body': bytes(response.body).decode(),
                            }
                        )
    return out


USAGE_RESPONSES: list[dict[str, Any]] = [
    {'id': 'chatcmpl_fake', 'model': 'gpt-synthetic'},
    {'id': ' r1 ', 'model': 'm', 'service_tier': 'flex', 'usage': {}},
    {'id': 'r2', 'model': 'm', 'usage': {'prompt_tokens': 10, 'completion_tokens': 5, 'total_tokens': 15}},
    {'id': 'r3', 'model': 'm', 'usage': {'prompt_tokens': 10, 'completion_tokens': 5}},
    {'id': 'r4', 'model': 'm', 'usage': {'input_tokens': 10, 'output_tokens': 5, 'total_tokens': 16}},
    {
        'id': 'r5',
        'model': 'm',
        'usage': {
            'prompt_tokens': 100,
            'completion_tokens': 20,
            'total_tokens': 120,
            'prompt_tokens_details': {'cached_tokens': 100},
            'completion_tokens_details': {'reasoning_tokens': 7},
        },
    },
    {
        'id': 'r6',
        'model': 'm',
        'usage': {
            'prompt_tokens': 100,
            'completion_tokens': 20,
            'prompt_tokens_details': {'cached_tokens': 40, 'cache_write_tokens': 30},
        },
    },
    {
        'id': 'r7',
        'model': 'm',
        'usage': {'prompt_tokens': 100, 'completion_tokens': 1, 'prompt_tokens_details': {'cached_tokens': 0}},
    },
    {
        'id': 'r8',
        'model': 'm',
        'usage': {'prompt_tokens': 5, 'completion_tokens': 1, 'prompt_tokens_details': {'cached_tokens': 500}},
    },
    {'id': 'r9', 'model': 'm', 'usage': {'prompt_tokens': True, 'completion_tokens': 2.9, 'total_tokens': -4}},
    {'id': 'r10', 'model': 'm', 'usage': {'prompt_tokens': 3, 'completion_tokens': 4, 'prompt_tokens_details': None}},
    {'id': 'r11', 'model': 'm', 'usage': {'prompt_tokens': 3, 'input_tokens': 4, 'completion_tokens': 1}},
    {
        'id': 'r12',
        'model': 'm',
        'usage': {'prompt_tokens': 3, 'completion_tokens': 1, 'completion_tokens_details': {'reasoning_tokens': 9}},
    },
    {'id': 7, 'model': '  ', 'usage': {'total_tokens': 9}},
    {'usage': 'none'},
]

CACHE_REQUESTS: list[dict[str, Any]] = [
    {},
    {'prompt_cache_key': '  '},
    {'prompt_cache_key': 'k'},
    {'prompt_cache_key': 'k', 'prompt_cache_options': {'mode': 'explicit', 'ttl': '30m'}},
    {
        'prompt_cache_key': 'k',
        'prompt_cache_options': {'mode': 'explicit', 'ttl': '30m'},
        'messages': [
            {
                'role': 'user',
                'content': [{'type': 'text', 'text': 't', 'prompt_cache_breakpoint': {'mode': 'explicit'}}],
            }
        ],
    },
    {'prompt_cache_options': {'mode': 'explicit', 'ttl': '30m'}},
    {'prompt_cache_key': 'k', 'prompt_cache_options': {'mode': 'explicit', 'ttl': '5m'}},
]


def _cache_mode(request: dict[str, Any]) -> str:
    # The expression OpenAICompatibleChatCompletionProvider.create_chat_completion evaluates.
    return (
        'explicit'
        if cache_requested_for_openai_request(request) and request.get('prompt_cache_options')
        else 'none' if request.get('prompt_cache_options') else 'implicit'
    )


def _usage() -> dict[str, Any]:
    chat = []
    for response in USAGE_RESPONSES:
        for cache_requested in (False, True):
            metadata = openai_usage_from_response(response, cache_requested=cache_requested)
            usage = metadata.usage
            chat.append(
                {
                    'response': json.dumps(response),
                    'cache_requested': cache_requested,
                    'has_usage': usage is not None,
                    'complete': metadata.billable_usage_complete,
                    'response_id': metadata.provider_response_id,
                    'model_version': metadata.actual_model_version,
                    'traffic_type': metadata.traffic_type,
                    'usage': (
                        None
                        if usage is None
                        else {
                            'prompt_tokens': usage.prompt_tokens,
                            'cached_input_tokens': usage.cached_input_tokens,
                            'uncached_input_tokens': usage.uncached_input_tokens,
                            'output_tokens': usage.output_tokens,
                            'reasoning_tokens': usage.reasoning_tokens,
                            'cache_write_tokens': usage.cache_write_tokens,
                            'cache_write_ttl': usage.cache_write_ttl,
                            'total_tokens': usage.total_tokens,
                            'cache_status': usage.cache_status.value,
                        }
                    ),
                }
            )
    embedding = [
        {'usage': json.dumps(raw), 'complete': complete_openai_embedding_usage(raw)}
        for raw in [
            {},
            {'prompt_tokens': 4},
            {'prompt_tokens': 4, 'total_tokens': 4},
            {'prompt_tokens': 4, 'total_tokens': 5},
            {'prompt_tokens': -1},
            {'prompt_tokens': True},
            {'prompt_tokens': 4, 'total_tokens': None},
        ]
    ]
    cache = [
        {
            'request': json.dumps(request),
            'requested': cache_requested_for_openai_request(request),
            'mode': _cache_mode(request),
        }
        for request in CACHE_REQUESTS
    ]
    return {'chat': chat, 'embedding': embedding, 'cache': cache}


def _backoff() -> list[dict[str, Any]]:
    out = []
    for attempt in (0, 1, 2, 3, 6, 40):
        for retry_after in (None, 0.0, 3.0, 90.0, -1.0):
            for remaining in (-1.0, 0.5, 10.0, 600.0):
                for jitter in (0.0, 0.25, 0.999):
                    delay = executor.provider_429_backoff_seconds(
                        attempt=attempt,
                        retry_after_seconds=retry_after,
                        remaining_budget_seconds=remaining,
                        random_uniform=lambda low, high, j=jitter: low + (high - low) * j,
                    )
                    out.append(
                        {
                            'attempt': attempt,
                            'retry_after': retry_after,
                            'remaining': remaining,
                            'jitter': jitter,
                            'delay_micros': round(delay * 1_000_000),
                        }
                    )
    return out


SSE_STREAMS: list[list[str]] = [
    ['data: {"a":1}\n\n', 'data: [DONE]\n\n'],
    ['data: {"a"', ':1}\r', '\n\r\n', 'event: ping\ndata:x\n\n'],
    ['event:  usage \ndata: one\ndata:  two\n: comment\n\n', 'data: tail-without-end'],
    ['data: a\r\rdata: b\n\n', '\r', '\n\n'],
    ['\n\n', 'event:\ndata:\n\n'],
    ['data: café  x\n\n'],
]


def _sse() -> list[dict[str, Any]]:
    out = []
    for chunks in SSE_STREAMS:
        decoder = SSEEventDecoder()
        events = []
        for chunk in chunks:
            events.append([[event.event, event.data] for event in decoder.feed(chunk.encode())])
        out.append({'chunks': chunks, 'events': events})
    return out


class _Request:
    """The two attributes require_service_auth reads."""

    def __init__(self, headers: dict[str, str]):
        self.headers = {key.lower(): value for key, value in headers.items()}

        class _State:
            request_id = '00000000-0000-4000-8000-000000000000'

        self.state = _State()


AUTH_HEADERS: list[dict[str, str]] = [
    {},
    {'Authorization': 'Bearer wrong', 'X-Omi-Service-Caller': 'backend'},
    {'Authorization': 'Basic test-gateway-service-token', 'X-Omi-Service-Caller': 'backend'},
    {'Authorization': 'bearer  test-gateway-service-token ', 'X-Omi-Service-Caller': 'backend'},
    {'Authorization': 'Bearer test-gateway-service-token'},
    {'Authorization': 'Bearer test-gateway-service-token', 'X-Omi-Service-Caller': '   '},
    {'Authorization': 'Bearer test-gateway-service-token', 'X-Omi-Service-Caller': ' Backend '},
    {'Authorization': 'Bearer test-gateway-service-token', 'X-Omi-Service-Caller': 'pusher'},
    {'Authorization': 'Bearer test-gateway-service-token', 'X-Omi-Service-Caller': 'omi-web'},
    {'Authorization': 'Bearer test-gateway-service-token', 'X-Omi-Service-Caller': '9backend'},
    {'Authorization': 'Bearer test-gateway-service-token', 'X-Omi-Service-Caller': 'back end'},
    {
        'Authorization': 'Bearer test-gateway-service-token',
        'X-Omi-Service-Caller': 'backend',
        'X-Omi-User-Uid': ' uid-test-1 ',
        'X-Omi-Tenant-Id': ' ',
        'X-Omi-LLM-Feature': 'conv_structure',
        'X-Omi-App-Platform': 'Desktop',
        'X-Omi-Lane': 'Focus',
        'X-Omi-Client-Platform': 'linux',
    },
    {
        'Authorization': 'Bearer test-gateway-service-token',
        'X-Omi-Service-Caller': 'backend',
        'X-Omi-LLM-Feature': 'bad feature',
    },
    {
        'Authorization': 'Bearer test-gateway-service-token',
        'X-Omi-Service-Caller': 'backend',
        'X-Omi-User-Uid': 'u' * 257,
    },
    {
        'Authorization': 'Bearer test-gateway-service-token',
        'X-Omi-Service-Caller': 'backend',
        'X-Omi-User-Uid': 'u' * 256,
        'X-Omi-App-Platform': 'tv',
        'X-Omi-Lane': 'nope',
        'X-Omi-Client-Platform': 'MacOS',
    },
    {
        'Authorization': 'Bearer test-gateway-service-token',
        'X-Omi-Service-Caller': 'backend',
        'X-Omi-Tenant-Id': 't' * 129,
    },
]


def _auth() -> list[dict[str, Any]]:
    out = []
    for headers in AUTH_HEADERS:
        try:
            caller = auth.require_service_auth(_Request(headers))  # type: ignore[arg-type]
            result: dict[str, Any] = {
                'status': 200,
                'name': caller.name,
                'user_uid': caller.user_uid,
                'tenant_id': caller.tenant_id,
                'usage_feature': caller.usage_feature,
                'app_platform': caller.app_platform,
                'product_lane': caller.product_lane,
                'client_platform': caller.client_platform,
            }
        except HTTPException as exc:
            result = {'status': exc.status_code, 'detail': exc.detail}
        out.append({'headers': headers, 'result': result})
    return out


def _request_ids() -> list[dict[str, Any]]:
    fixed = '0b0e7d5e-3b0a-4c58-9a3e-1f2f4d5e6a7b'
    out = []
    for raw in (
        fixed,
        fixed.upper(),
        f'  {fixed} ',
        fixed.replace('-', ''),
        '{' + fixed + '}',
        'urn:uuid:' + fixed,
        'not-a-uuid',
        '',
        fixed + 'x',
    ):
        resolved = resolve_request_id(raw)
        out.append({'header': raw, 'accepted': resolved == fixed})
    return out


def _crypto() -> dict[str, Any]:
    owner = 'uid-test-1'
    ring = _KeyRing(owner)
    version = ring.active_version
    canonical = canonical_request(json.loads(BODIES[0]), 'omi_managed', {})
    document_id = hashlib.sha256(b'synthetic-scope').hexdigest()
    nonce = bytes(range(12))
    plaintext = (200).to_bytes(2, 'big') + b'{"id":"chatcmpl_fake"}'
    sealed = nonce + AESGCM(ring.key(version, b'result')).encrypt(nonce, plaintext, document_id.encode())
    return {
        'secret': os.environ['LLM_GATEWAY_IDEMPOTENCY_ENCRYPTION_SECRET'],
        'owner': owner,
        'key_version': version,
        'canonical': canonical.decode(),
        'fingerprint': ring.fingerprint(version, canonical),
        'document_id': document_id,
        'nonce_hex': nonce.hex(),
        'plaintext_hex': plaintext.hex(),
        'sealed_hex': sealed.hex(),
    }


def _event_fields() -> dict[str, Any]:
    """Field names of an unkeyed and a keyed attempt event, before the persistence layer adds its own."""
    from dataclasses import replace

    from llm_gateway.gateway.accounting import AccountingContext, AttemptTrace, build_accounting_event

    context = AccountingContext.create(
        request_id='22222222-2222-4222-8222-222222222222',
        caller='backend',
        user_uid='uid-test-1',
        feature='conv_structure',
        api_surface='openai_chat_completions',
        payer='omi',
    )
    trace = AttemptTrace()
    attempt = trace.record(
        provider='openai',
        configured_model='gpt-synthetic',
        route_artifact_id='route-1',
        fallback_reason=None,
        retry_ordinal=1,
        outcome='success',
        error_class='none',
    )
    unkeyed = build_accounting_event(context, attempt).as_dict()
    keyed = build_accounting_event(
        replace(context, idempotency_scope='s', idempotency_environment='prod'), attempt
    ).as_dict()
    persisted = ['subscription_tier', 'plan_id', 'plan_attribution_status', 'cost_attribution_status']
    defaults = {
        key: value
        for key, value in unkeyed.items()
        if key not in {'attempt_id', 'invocation_id', 'occurred_at', 'date'}
    }
    return {
        'unkeyed': sorted([*unkeyed, *persisted]),
        'keyed': sorted([*keyed, *persisted]),
        'no_usage_defaults': defaults,
    }


def _write(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, sort_keys=True, indent=1, ensure_ascii=True) + '\n')


def main() -> None:
    _write(
        RULES_OUT,
        {
            'auth': _auth(),
            'backoff': _backoff(),
            'canonical': _canonical(),
            'errors': _errors(),
            'event_fields': _event_fields(),
            'request_ids': _request_ids(),
            'scopes': _scopes(),
            'sse': _sse(),
            'usage': _usage(),
        },
    )
    _write(STORE_OUT, _crypto())
    print(f'wrote {RULES_OUT.relative_to(REPO)} and {STORE_OUT.relative_to(REPO)}')


if __name__ == '__main__':
    main()
