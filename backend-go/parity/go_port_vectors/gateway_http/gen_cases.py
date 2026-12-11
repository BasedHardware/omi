"""Write the gateway unit's parity cases: `given` and `when` only.

Run from `backend/`:

    PYTHONPATH=../backend-go .venv/bin/python -m parity.go_port_vectors.gateway_http.gen_cases

Every case is written with `"then": null` and `"expect_go": null`. This script never writes
an expected outcome: only a recorder that drives the Python app may. It is hermetic: it
imports the gateway's own canonical-request and key-derivation functions to build the
claim and sealed-result documents a case starts from, and touches no network or store.
All ids, tokens and secrets are synthetic.
"""

from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
from typing import Any

SECRET = 'synthetic-idempotency-secret-0123456789abcdef'
os.environ.setdefault('OMI_LLM_GATEWAY_SERVICE_TOKEN', 'test-gateway-service-token')
os.environ.setdefault('LLM_GATEWAY_IDEMPOTENCY_ENCRYPTION_SECRET', SECRET)

from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # noqa: E402

from llm_gateway.gateway.idempotency_store import _KeyRing  # noqa: E402  # pyright: ignore[reportPrivateUsage]
from llm_gateway.idempotency_request import canonical_request  # noqa: E402

REPO = Path(__file__).resolve().parents[4]
OUT = REPO / 'backend-go/parity/corpus/gateway'

TOKEN = 'test-gateway-service-token'
UID = 'uid-test-1'
ENVIRONMENT = 'local'
CLOCK = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
KEY = '0b0e7d5e-3b0a-4c58-9a3e-1f2f4d5e6a7b'
REQUEST_ID = '7d1f5c0a-93a1-4a52-8a41-0c2f6f1f3b10'
CHAT_LANE = 'omi:auto:conv-structure'
EMBED_LANE = 'omi:auto:openai-embeddings'
OPERATIONS = '/v1/chat/completions/operations'

CHAT_BODY: dict[str, Any] = {'model': CHAT_LANE, 'messages': [{'role': 'user', 'content': 'synthetic prompt'}]}
COMPLETION: dict[str, Any] = {
    'id': 'chatcmpl-fake',
    'object': 'chat.completion',
    'created': 1,
    'model': 'provider-model',
    'choices': [{'index': 0, 'message': {'role': 'assistant', 'content': 'synthetic answer'}, 'finish_reason': 'stop'}],
    'usage': {'prompt_tokens': 11, 'completion_tokens': 7, 'total_tokens': 18},
}
EMBEDDINGS: dict[str, Any] = {
    'object': 'list',
    'data': [{'object': 'embedding', 'index': 0, 'embedding': [0.25, -0.5]}],
    'model': 'provider-embedding',
    'usage': {'prompt_tokens': 3, 'total_tokens': 3},
}


def headers(
    *, uid: str | None = UID, token: str | None = TOKEN, caller: str | None = 'backend', **extra: str
) -> list[list[str]]:
    out: list[list[str]] = []
    if token is not None:
        out.append(['authorization', f'Bearer {token}'])
    if caller is not None:
        out.append(['x-omi-service-caller', caller])
    if uid is not None:
        out.append(['x-omi-user-uid', uid])
    out.extend([name.replace('_', '-'), value] for name, value in extra.items())
    return out


def provider(
    status: int, body: dict[str, Any], *, lane: str = 'llm.chat', path: str = '/v1/chat/completions', **respond: Any
):
    return {'lane': lane, 'match': {'path': path}, 'respond': {'status': status, 'json': body, **respond}}


def ts(moment: datetime) -> dict[str, str]:
    return {'timestampValue': moment.isoformat().replace('+00:00', 'Z')}


def scope(key: str = KEY, uid: str = UID, environment: str = ENVIRONMENT) -> str:
    return hashlib.sha256(
        json.dumps([environment, 'backend', uid, None, key], separators=(',', ':')).encode()
    ).hexdigest()


def claim(
    state: str,
    *,
    body: dict[str, Any] = CHAT_BODY,
    started: timedelta = timedelta(seconds=-30),
    expires: timedelta = timedelta(days=30),
    environment: str = ENVIRONMENT,
    stored: tuple[int, dict[str, Any]] | None = None,
    result_expires: timedelta = timedelta(hours=23),
) -> dict[str, Any]:
    """Firestore documents (REST Value encoding) for one keyed operation in the given state."""
    ring = _KeyRing(UID)
    document = scope()
    fields: dict[str, Any] = {
        'fingerprint': {
            'stringValue': ring.fingerprint(ring.active_version, canonical_request(body, 'omi_managed', {}))
        },
        'key_version': {'stringValue': ring.active_version},
        'claim_token': {'stringValue': 'claim-token-test'},
        'state': {'stringValue': state},
        'environment': {'stringValue': environment},
        'started_at': ts(CLOCK + started),
        'expires_at': ts(CLOCK + started + expires),
    }
    docs: dict[str, Any] = {}
    if stored is not None:
        status, response = stored
        nonce = bytes(range(12))
        plaintext = status.to_bytes(2, 'big') + json.dumps(response, separators=(',', ':')).encode()
        sealed = nonce + AESGCM(ring.key(ring.active_version, b'result')).encrypt(nonce, plaintext, document.encode())
        fields['result_expires_at'] = ts(CLOCK + result_expires)
        docs[f'users/{UID}/llm_gateway_idempotency_results/{document}'] = {
            'fields': {
                'sealed': {'bytesValue': base64.b64encode(sealed).decode()},
                'expires_at': ts(CLOCK + result_expires),
                'environment': {'stringValue': environment},
            }
        }
    docs[f'users/{UID}/llm_gateway_idempotency_claims/{document}'] = {'fields': fields}
    return docs


def deleting(uid: str = UID) -> dict[str, Any]:
    return {f'account_deletions/{uid}': {'fields': {'wipe_status': {'stringValue': 'pending'}}}}


CASES: list[dict[str, Any]] = []


def case(
    slug: str,
    rules: list[str],
    *,
    method: str = 'POST',
    path: str,
    hdrs: list[list[str]] | None = None,
    body: Any = None,
    raw: str | None = None,
    firestore: dict[str, Any] | None = None,
    providers: list[dict[str, Any]] | None = None,
    faults: list[dict[str, Any]] | None = None,
    note: str = '',
) -> None:
    """Add one case. `note` documents the case here; it is not part of the case format."""
    del note
    when: dict[str, Any] = {
        'method': method,
        'path': path,
        'query': [],
        'headers': hdrs if hdrs is not None else headers(),
    }
    if raw is not None:
        when['body_text'] = raw
    elif body is not None:
        when['json'] = body
    CASES.append(
        {
            'schema': 'parity-case/v1',
            'unit': 'gateway',
            'id': f'gateway-{slug}',
            'rules': rules,
            'given': {
                'clock': CLOCK.isoformat().replace('+00:00', 'Z'),
                'id_seed': 7,
                'firestore': firestore or {},
                'redis': {},
                'objects': {},
                'providers': providers or [],
                'faults': faults or [],
            },
            'when': when,
            'then': None,
            'normalize': [],
            'expect_go': None,
            'python': None,
        }
    )


def build() -> None:
    chat, ops = '/v1/chat/completions', OPERATIONS
    ok = [provider(200, COMPLETION)]
    keyed = headers(idempotency_key=KEY)

    # Service authentication and the open routes.
    case('health-open', ['auth.health-open'], method='GET', path='/health', hdrs=[])
    case('ready-authenticated', ['auth.service-token'], method='GET', path='/ready')
    case('auth-missing-token', ['auth.service-token'], method='GET', path='/ready', hdrs=headers(token=None))
    case('auth-wrong-token', ['auth.service-token'], path=chat, hdrs=headers(token='wrong'), body=CHAT_BODY)
    case('auth-missing-caller', ['auth.caller'], path=chat, hdrs=headers(caller=None), body=CHAT_BODY)
    case(
        'auth-caller-not-allowed',
        ['auth.caller-allow-list'],
        path=chat,
        hdrs=headers(caller='intruder'),
        body=CHAT_BODY,
    )
    case(
        'auth-uid-not-a-document-id',
        ['auth.uid-shape', 'G5'],
        path=chat,
        hdrs=headers(uid='uid-test/other'),
        body=CHAT_BODY,
        providers=ok,
        note='Departure G5: Go refuses at the boundary with 403 invalid service caller and calls no provider.',
    )

    # Embeddings.
    embed = [provider(200, EMBEDDINGS, lane='llm.embeddings', path='/v1/embeddings')]
    embed_body = {'model': EMBED_LANE, 'input': 'synthetic text'}
    case(
        'embeddings-success',
        ['embeddings.pass-through', 'ledger.attempt'],
        path='/v1/embeddings',
        body=embed_body,
        providers=embed,
    )
    case('embeddings-missing-input', ['embeddings.validate'], path='/v1/embeddings', body={'model': EMBED_LANE})
    case(
        'embeddings-provider-429',
        ['errors.provider-429', 'ledger.attempt'],
        path='/v1/embeddings',
        body=embed_body,
        providers=[provider(429, {'error': {'message': 'synthetic'}}, lane='llm.embeddings', path='/v1/embeddings')]
        * 4,
    )

    # Ordinary chat.
    case(
        'chat-success-writes-one-attempt',
        ['chat.success', 'ledger.attempt', 'G2'],
        path=chat,
        hdrs=headers(x_omi_request_id=REQUEST_ID, x_omi_llm_feature='chat'),
        body=CHAT_BODY,
        providers=ok,
    )
    case(
        'chat-request-id-echo',
        ['request-id.echo'],
        path=chat,
        hdrs=headers(x_omi_request_id=REQUEST_ID.upper()),
        body=CHAT_BODY,
        providers=ok,
    )
    case(
        'chat-request-id-not-a-uuid',
        ['request-id.generate'],
        path=chat,
        hdrs=headers(x_omi_request_id='not-a-uuid'),
        body=CHAT_BODY,
        providers=ok,
    )
    case('chat-invalid-json', ['errors.invalid-json'], path=chat, raw='{')
    case('chat-body-not-object', ['errors.body-object'], path=chat, body=[1])
    case('chat-unknown-model', ['errors.model-not-found'], path=chat, body={'model': 'omi:auto:none', 'messages': []})
    case(
        'chat-retry-then-success-writes-two-attempts',
        ['chat.retry', 'ledger.attempt', 'G3'],
        path=chat,
        hdrs=headers(x_omi_request_id=REQUEST_ID),
        body=CHAT_BODY,
        providers=[provider(500, {'error': {'message': 'synthetic outage'}}), provider(200, COMPLETION)],
    )
    case(
        'provider-4xx-message-is-bounded',
        ['errors.provider-rejected', 'G4'],
        path=chat,
        body=CHAT_BODY,
        providers=[provider(400, {'error': {'message': 'PROVIDER-INTERNAL-TEXT', 'param': 'messages'}})],
    )
    case(
        'chat-provider-5xx',
        ['errors.provider-5xx', 'ledger.attempt'],
        path=chat,
        body=CHAT_BODY,
        providers=[provider(503, {})] * 4,
    )
    case(
        'chat-provider-401-managed', ['errors.provider-auth'], path=chat, body=CHAT_BODY, providers=[provider(401, {})]
    )
    case(
        'chat-provider-200-wrong-shape',
        ['errors.provider-shape'],
        path=chat,
        body=CHAT_BODY,
        providers=[provider(200, {'object': 'chat.completion', 'id': 'x', 'model': 'm', 'choices': []})] * 4,
    )
    case(
        'chat-byok-forwarded-key',
        ['credentials.byok', 'ledger.byok-excluded'],
        path=chat,
        hdrs=headers(x_omi_byok_openai_key='byok-test-key'),
        body=CHAT_BODY,
        providers=ok,
    )
    case(
        'chat-byok-provider-429',
        ['credentials.byok', 'errors.byok-throttled'],
        path=chat,
        hdrs=headers(x_omi_byok_openai_key='byok-test-key'),
        body=CHAT_BODY,
        providers=[provider(429, {'error': {'message': 'synthetic'}}, headers={'retry-after': '3'})],
    )
    case(
        'chat-idempotency-header-on-ordinary-route',
        ['keyed.operations-route'],
        path=chat,
        hdrs=keyed,
        body=CHAT_BODY,
        providers=ok,
    )
    case('chat-no-owner', ['ledger.unowned'], path=chat, hdrs=headers(uid=None), body=CHAT_BODY, providers=ok)
    case(
        'accounting-refused-for-deleting-account',
        ['D1', 'SCA-4851', 'ledger.fenced'],
        path=chat,
        hdrs=headers(x_omi_request_id=REQUEST_ID),
        body=CHAT_BODY,
        firestore=deleting(),
        providers=ok,
        note='firestore_after must show no llm_gateway_attempts and no llm_gateway_user_days document.',
    )
    case(
        'injected-fault-is-unknown-500',
        ['D3'],
        path=chat,
        body=CHAT_BODY,
        providers=ok,
        faults=[{'target': 'handler', 'kind': 'panic'}],
        note='The fault schedule syntax is the harness\'s; this row is a placeholder until it is frozen.',
    )

    # Keyed chat: every claim state.
    case(
        'keyed-first-post-commits-result-and-attempt',
        ['D7', 'G1', 'keyed.claim'],
        path=ops,
        hdrs=keyed,
        body=CHAT_BODY,
        providers=ok,
    )
    case(
        'keyed-replay-one-dispatch',
        ['D7', 'keyed.replay'],
        path=ops,
        hdrs=keyed,
        body=CHAT_BODY,
        firestore=claim('committed', stored=(200, COMPLETION)),
        providers=ok,
        note='then.effects must be empty: the stored result is returned and no provider is called.',
    )
    case(
        'keyed-concurrent-one-dispatch',
        ['D7', 'keyed.pending'],
        path=ops,
        hdrs=keyed,
        body=CHAT_BODY,
        firestore=claim('pending'),
        providers=ok,
        note='A second request while the first holds the claim: 409 pending, Retry-After 2, no provider call.',
    )
    case(
        'keyed-conflict-different-body',
        ['keyed.conflict'],
        path=ops,
        hdrs=keyed,
        body={**CHAT_BODY, 'temperature': 0},
        firestore=claim('pending'),
        providers=ok,
    )
    case(
        'keyed-conflict-against-committed',
        ['keyed.conflict'],
        path=ops,
        hdrs=keyed,
        body={**CHAT_BODY, 'temperature': 0},
        firestore=claim('committed', stored=(200, COMPLETION)),
        providers=ok,
    )
    case(
        'keyed-pending-past-window-is-held',
        ['D7', 'keyed.indeterminate', 'custody.absence-is-not-proof'],
        path=ops,
        hdrs=keyed,
        body=CHAT_BODY,
        firestore=claim('pending', started=timedelta(minutes=-6)),
        providers=ok,
        note='The first holder may still commit: the key is held, never dispatched again.',
    )
    case(
        'keyed-indeterminate-is-held',
        ['D7', 'keyed.indeterminate'],
        path=ops,
        hdrs=keyed,
        body=CHAT_BODY,
        firestore=claim('indeterminate'),
        providers=ok,
    )
    case(
        'keyed-unknown-state-is-held',
        ['keyed.indeterminate'],
        path=ops,
        hdrs=keyed,
        body=CHAT_BODY,
        firestore=claim('settling'),
        providers=ok,
    )
    case(
        'keyed-claim-expired',
        ['keyed.expired'],
        path=ops,
        hdrs=keyed,
        body=CHAT_BODY,
        firestore=claim('committed', started=timedelta(days=-31), stored=(200, COMPLETION)),
        providers=ok,
    )
    case(
        'keyed-result-expired',
        ['keyed.expired'],
        path=ops,
        hdrs=keyed,
        body=CHAT_BODY,
        firestore=claim(
            'committed', started=timedelta(hours=-25), stored=(200, COMPLETION), result_expires=timedelta(hours=-1)
        ),
        providers=ok,
    )
    case(
        'keyed-claim-from-another-environment',
        ['keyed.environment'],
        path=ops,
        hdrs=keyed,
        body=CHAT_BODY,
        firestore=claim('committed', environment='prod', stored=(200, COMPLETION)),
        providers=ok,
    )
    case(
        'keyed-stored-refusal-is-replayed',
        ['keyed.replay'],
        path=ops,
        hdrs=keyed,
        body=CHAT_BODY,
        firestore=claim('committed', stored=(429, {'error': {'code': 'credential_failure'}})),
        providers=ok,
    )
    case('keyed-missing-key', ['keyed.key'], path=ops, body=CHAT_BODY, providers=ok)
    case(
        'keyed-key-not-canonical',
        ['keyed.key'],
        path=ops,
        hdrs=headers(idempotency_key=KEY.upper()),
        body=CHAT_BODY,
        providers=ok,
    )
    case(
        'keyed-two-key-headers',
        ['keyed.key'],
        path=ops,
        hdrs=[*keyed, ['idempotency-key', KEY]],
        body=CHAT_BODY,
        providers=ok,
    )
    case(
        'keyed-streaming-refused',
        ['keyed.nonstreaming'],
        path=ops,
        hdrs=keyed,
        body={**CHAT_BODY, 'stream': True},
        providers=ok,
    )
    case('keyed-body-not-object', ['keyed.nonstreaming'], path=ops, hdrs=keyed, body=[CHAT_BODY], providers=ok)
    case('keyed-invalid-json', ['keyed.body'], path=ops, hdrs=keyed, raw='{"model":', providers=ok)
    case(
        'keyed-owner-required',
        ['keyed.owner'],
        path=ops,
        hdrs=headers(uid=None, idempotency_key=KEY),
        body=CHAT_BODY,
        providers=ok,
    )
    case(
        'keyed-proactivity-feature-refused',
        ['keyed.proactivity'],
        path=ops,
        hdrs=headers(idempotency_key=KEY, x_omi_llm_feature='proactivity_v2_test'),
        body=CHAT_BODY,
        providers=ok,
    )
    case(
        'keyed-proactivity-header-refused',
        ['keyed.proactivity'],
        path=ops,
        hdrs=headers(idempotency_key=KEY, x_omi_proactivity_item='item-test'),
        body=CHAT_BODY,
        providers=ok,
    )
    case(
        'keyed-owner-deleting',
        ['D1', 'keyed.owner-unavailable'],
        path=ops,
        hdrs=keyed,
        body=CHAT_BODY,
        firestore=deleting(),
        providers=ok,
        note='No claim is written and no provider is called.',
    )
    case(
        'keyed-provider-5xx-is-held',
        ['D7', 'keyed.indeterminate', 'ledger.attempt'],
        path=ops,
        hdrs=keyed,
        body=CHAT_BODY,
        providers=[provider(500, {})],
        note='One dispatch; the claim ends indeterminate; the failed attempt is in the ledger.',
    )
    case(
        'keyed-managed-429-proposal',
        ['P1', 'keyed.indeterminate'],
        path=ops,
        hdrs=keyed,
        body=CHAT_BODY,
        providers=[provider(429, {'error': {'message': 'synthetic'}}, headers={'retry-after': '3'})],
        note='Proposal P1 in DESIGN.md is not implemented: Go behaves as Python does here.',
    )
    case(
        'keyed-provider-4xx-is-committed',
        ['keyed.commit-refusal'],
        path=ops,
        hdrs=keyed,
        body=CHAT_BODY,
        providers=[provider(400, {'error': {'message': 'synthetic'}})],
    )

    # Keyed lookup.
    look = f'{ops}/{KEY}'
    case(
        'keyed-lookup-hit',
        ['keyed.lookup'],
        method='GET',
        path=look,
        firestore=claim('committed', stored=(200, COMPLETION)),
    )
    case('keyed-lookup-not-found', ['keyed.lookup'], method='GET', path=look)
    case('keyed-lookup-pending', ['keyed.lookup', 'keyed.pending'], method='GET', path=look, firestore=claim('pending'))
    case(
        'keyed-lookup-other-user',
        ['keyed.lookup', 'isolation.owner'],
        method='GET',
        path=look,
        hdrs=headers(uid='uid-test-2'),
        firestore=claim('committed', stored=(200, COMPLETION)),
    )
    case(
        'keyed-lookup-stored-refusal-has-no-completion',
        ['keyed.lookup'],
        method='GET',
        path=look,
        firestore=claim('committed', stored=(400, {'error': {'code': 'invalid_request'}})),
    )
    case('keyed-lookup-key-not-canonical', ['keyed.key'], method='GET', path=f'{ops}/not-a-key')
    case(
        'keyed-lookup-owner-deleting',
        ['D1', 'keyed.owner-unavailable'],
        method='GET',
        path=look,
        firestore={**claim('committed', stored=(200, COMPLETION)), **deleting()},
    )


def main() -> None:
    build()
    OUT.mkdir(parents=True, exist_ok=True)
    seen: set[str] = set()
    for item in CASES:
        assert item['then'] is None and item['expect_go'] is None, item['id']
        assert item['id'] not in seen, item['id']
        seen.add(item['id'])
        (OUT / f"{item['id']}.json").write_text(json.dumps(item, indent=1, sort_keys=True) + '\n')
    print(f'wrote {len(CASES)} cases to {OUT.relative_to(REPO)}')


if __name__ == '__main__':
    main()
