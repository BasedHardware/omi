"""Plugin Transport v2 wire primitives, vendored unchanged into each plugin deployment root."""

from __future__ import annotations

import base64
import hashlib
import json
import math
import re
import time
from functools import lru_cache
from typing import TYPE_CHECKING
from urllib.parse import parse_qsl

if TYPE_CHECKING:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

ISSUER = 'omi-plugin-transport/v2'
DELIVERY_HEADER = 'X-Omi-Plugin-Authorization'
IDEMPOTENCY_HEADER = 'X-Omi-Idempotency-Key'
CLOCK_SKEW_SECONDS = 15
MAX_TTL = {'setup': 600, 'status': 600, 'delivery': 60, 'audio': 7 * 86400}
LAUNCH_PARAMS = frozenset(('uid', 'omi_token'))
RESERVED_PARAMS = LAUNCH_PARAMS | {'sample_rate', 'app_id', 'tool_name'}


def unique_json(raw: str):
    def object_pairs(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError('Duplicate JSON key')
        return result

    return json.loads(raw, object_pairs_hook=object_pairs)


def b64encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b'=').decode('ascii')


def decode_key(value: object) -> bytes:
    result = decode_base64url(value)
    if len(result) != 32:
        raise ValueError('Expected 32 key bytes')
    return result


def decode_base64url(value: object) -> bytes:
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]+={0,2}', value):
        raise ValueError('Invalid base64url value')
    unpadded = value.rstrip('=')
    result = base64.b64decode(unpadded + '=' * (-len(unpadded) % 4), altchars=b'-_', validate=True)
    if value not in (b64encode(result), base64.urlsafe_b64encode(result).decode('ascii')):
        raise ValueError('Invalid base64url encoding')
    return result


def valid_kid(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


@lru_cache(maxsize=8)
def verify_keyring(raw: str) -> dict[str, Ed25519PublicKey]:
    # Imported lazily so plugin app modules and their stdlib-only manifest
    # tests can load without the plugin deployment's JWT/crypto dependencies.
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    config = unique_json(raw)
    if not isinstance(config, dict) or not config or not all(valid_kid(kid) for kid in config):
        raise ValueError('Invalid plugin public keyring')
    return {kid: Ed25519PublicKey.from_public_bytes(decode_key(key)) for kid, key in config.items()}


def decode_token(token: str, app_id: str, scope: str, keys: dict[str, Ed25519PublicKey]) -> dict:
    import jwt

    header = jwt.get_unverified_header(token)
    kid = header.get('kid')
    if header.get('alg') != 'EdDSA' or header.get('typ') != 'JWT' or not valid_kid(kid) or kid not in keys:
        raise ValueError('Invalid plugin token header')
    claims = jwt.decode(
        token,
        keys[kid],
        algorithms=['EdDSA'],
        audience=app_id,
        issuer=ISSUER,
        options={
            'require': ['iss', 'aud', 'sub', 'scope', 'iat', 'exp', 'jti'],
            'strict_aud': True,
            'verify_iat': False,
            'verify_exp': False,
        },
    )
    now = time.time()
    if (
        claims['aud'] != app_id
        or claims['scope'] != scope
        or not isinstance(claims['sub'], str)
        or not claims['sub']
        or not isinstance(claims['jti'], str)
        or not claims['jti']
        or type(claims['iat']) is not int
        or type(claims['exp']) is not int
        or not 0 < claims['exp'] - claims['iat'] <= MAX_TTL[scope]
        or claims['iat'] > now + CLOCK_SKEW_SECONDS
        or claims['exp'] <= now - CLOCK_SKEW_SECONDS
    ):
        raise ValueError('Invalid plugin claims')
    return claims


def canonical_payload(payload) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode()


def query_pairs(query: str) -> list[tuple[str, str]]:
    return parse_qsl(query, keep_blank_values=True, errors='strict')


def checked_query(query: str) -> list[tuple[str, str]]:
    pairs = query_pairs(query)
    reserved = [name for name, _ in pairs if name in RESERVED_PARAMS]
    if len(reserved) != len(set(reserved)):
        raise ValueError('Duplicate reserved query parameter')
    return pairs


def query_digest(pairs) -> str:
    return hashlib.sha256(canonical_payload(pairs)).hexdigest()


def launch_digest(pairs) -> str:
    return query_digest([(name, value) for name, value in pairs if name not in LAUNCH_PARAMS])


def request_target(request) -> tuple[str, list[tuple[str, str]]]:
    raw_target = request.scope.get('raw_path', b'')
    path = raw_target.split(b'?', 1)[0].decode('ascii')
    return path, checked_query(request.scope['query_string'].decode('ascii'))


def check_launch(request, token: str, uid: str, claims: dict) -> None:
    path, pairs = request_target(request)
    params = dict(pairs)
    if (
        uid != claims['sub']
        or params.get('uid') != uid
        or params.get('omi_token') != token
        or claims.get('path') != path
        or claims.get('query_sha256') != launch_digest(pairs)
    ):
        raise ValueError('Plugin grant does not match the launch URL')


def single_header(request, name: str) -> str | None:
    values = request.headers.getlist(name)
    if len(values) > 1:
        raise ValueError('Duplicate plugin header')
    return values[0] if values else None


def check_delivery(request, claims: dict, uid: str, body: bytes) -> None:
    path, pairs = request_target(request)
    query_uid = dict(pairs).get('uid')
    if (
        claims['sub'] != uid
        or (query_uid is not None and query_uid != uid)
        or claims.get('path') != path
        or claims.get('method') != request.method
        or claims.get('query_sha256') != query_digest(pairs)
        or claims.get('sha256') != hashlib.sha256(body).hexdigest()
        or 'idempotency_key' not in claims
        or claims['idempotency_key'] != single_header(request, IDEMPOTENCY_HEADER)
    ):
        raise ValueError('Plugin signature does not match the request')


def nonce_key(claims: dict) -> str:
    digest = hashlib.sha256(
        canonical_payload([claims['iss'], claims['aud'], claims['scope'], claims['jti']])
    ).hexdigest()
    return 'omi-plugin-transport:nonce:' + digest


def nonce_ttl(claims: dict) -> int:
    return math.ceil(claims['exp'] + CLOCK_SKEW_SECONDS - time.time())
