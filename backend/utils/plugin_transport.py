"""Server-side routing and signing for Plugin Transport v2."""

import hashlib
import os
import secrets
import time
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import unquote, unquote_plus, urlencode, urlsplit, urlunsplit

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from .plugin_transport_wire import (
    DELIVERY_HEADER,
    ISSUER,
    LAUNCH_PARAMS,
    MAX_TTL,
    b64encode,
    canonical_payload,
    checked_query,
    decode_key,
    decode_token,
    launch_digest,
    query_digest,
    query_pairs,
    unique_json,
    valid_kid,
    verify_keyring,
)

BACKUP_AUDIO = 'backup_audio'
ZAPIER_CONNECTION = 'zapier_connection'
VOICE_ORIGIN = 'voice_origin'
CAPABILITIES = frozenset((BACKUP_AUDIO, ZAPIER_CONNECTION, VOICE_ORIGIN))
# Chat-tool fields carrying the stored id of the message that started the turn (VOICE_ORIGIN apps only).
# A turn carries exactly one: the voice field on a voice turn, the typed field on a typed Ask Omi turn.
VOICE_MESSAGE_FIELD = '_omi_voice_message_id'
TYPED_MESSAGE_FIELD = '_omi_typed_message_id'
# A VOICE_ORIGIN tool response sets this to true when it holds a receipt for this exact turn.
TURN_HANDLED_FIELD = 'omi_turn_handled'


@lru_cache(maxsize=2)
def _load_signer(raw: str, raw_keyring: str) -> tuple[str, Ed25519PrivateKey]:
    config = unique_json(raw)
    if not isinstance(config, dict) or set(config) != {'kid', 'seed'} or not valid_kid(config['kid']):
        raise ValueError('Invalid plugin signer configuration')
    kid = config['kid']
    key = Ed25519PrivateKey.from_private_bytes(decode_key(config['seed']))
    public = verify_keyring(raw_keyring).get(kid)
    if public is None or public.public_bytes_raw() != key.public_key().public_bytes_raw():
        raise ValueError('The plugin signer does not match its public keyring')
    return kid, key


def _signer() -> tuple[str, Ed25519PrivateKey]:
    return _load_signer(os.getenv('OMI_PLUGIN_SIGNER_JSON', ''), os.getenv('OMI_PLUGIN_VERIFY_KEYS', ''))


def _request_parts(url: str) -> tuple[str, str]:
    try:
        path, _, query = httpx.URL(url).raw_path.decode('ascii').partition('?')
        return path, query
    except httpx.InvalidURL as exc:
        raise ValueError('Invalid plugin request URL') from exc


def replace_query_params(url: str, **values: str) -> str:
    """Replace backend-owned query fields, keeping other pairs in their original order."""
    parts = urlsplit(url)
    fields = [
        field for field in parts.query.split('&') if field and unquote_plus(field.partition('=')[0]) not in values
    ]
    return urlunsplit(parts._replace(query='&'.join([*fields, urlencode(values)])))


def merge_tool_query(url: str, payload: dict) -> str:
    """Form the complete GET target once, retaining existing query pairs."""
    parts = urlsplit(url)
    pairs = query_pairs(parts.query) + list(httpx.QueryParams(payload).multi_items())
    result = urlunsplit(parts._replace(query=urlencode(pairs)))
    checked_query(urlsplit(result).query)
    return result


@dataclass(frozen=True)
class PluginTransport:
    app_id: str
    base_url: str
    health_path: str = '/health'
    capabilities: frozenset[str] = frozenset()

    def validate_url(self, url: str) -> None:
        expected, actual = urlsplit(self.base_url), urlsplit(url)
        expected_path, _ = _request_parts(self.base_url)
        actual_path, _ = _request_parts(url)
        if (
            actual.scheme != 'https'
            or actual.netloc != expected.netloc
            or actual.username is not None
            or actual.password is not None
            or '#' in url
            or not actual_path.startswith(expected_path.rstrip('/') + '/')
            or not _safe_path(actual_path)
        ):
            raise ValueError('Configured plugin endpoint does not match its trusted transport origin')

    def health_url(self) -> str:
        return self.base_url + self.health_path

    def token(self, uid: str, scope: str, *, ttl: int | None = None, **claims) -> str:
        lifetime = MAX_TTL[scope] if ttl is None else ttl
        if not uid or type(lifetime) is not int or not 0 < lifetime <= MAX_TTL[scope]:
            raise ValueError('Invalid plugin token subject or lifetime')
        now = int(time.time())
        kid, key = _signer()
        return jwt.encode(
            {
                **claims,
                'iss': ISSUER,
                'aud': self.app_id,
                'sub': uid,
                'scope': scope,
                'iat': now,
                'exp': now + lifetime,
                'jti': secrets.token_urlsafe(24),
            },
            key,
            algorithm='EdDSA',
            headers={'kid': kid, 'typ': 'JWT'},
        )

    def decode(self, token: str, scope: str) -> dict:
        return decode_token(token, self.app_id, scope, verify_keyring(os.getenv('OMI_PLUGIN_VERIFY_KEYS', '')))

    def launch_binding(self, url: str) -> dict:
        self.validate_url(url)
        path, query = _request_parts(url)
        return {'path': path, 'query_sha256': launch_digest(query_pairs(query))}

    def grant_matches(self, claims: dict, urls) -> bool:
        """Whether a grant was issued for one of the app's stored links. External links never carry one."""
        bindings = [self.launch_binding(url) for url in urls if url and not self.is_external_link(url)]
        return any(all(claims.get(key) == value for key, value in binding.items()) for binding in bindings)

    def setup_url(self, url: str, uid: str, scope: str = 'setup') -> str:
        token = self.token(uid, scope, **self.launch_binding(url))
        result = replace_query_params(url, uid=uid, omi_token=token)
        checked_query(urlsplit(result).query)
        return result

    def is_external_link(self, url: str) -> bool:
        """An HTTPS link to a host other than this service. It never carries a grant."""
        parts = urlsplit(url)
        return parts.scheme == 'https' and bool(parts.hostname) and parts.hostname != urlsplit(self.base_url).hostname

    def launch_url(self, url: str, uid: str) -> str:
        """Sign a user-facing link on this service. An external link is returned as stored, with no grant."""
        return url if self.is_external_link(url) else self.setup_url(url, uid)

    def delivery_headers(
        self, uid: str, url: str, payload, method: str = 'POST', *, idempotency_key: str | None = None
    ) -> dict[str, str]:
        body = b'' if method.upper() == 'GET' else canonical_payload(payload)
        return self.raw_delivery_headers(uid, url, body, method, idempotency_key=idempotency_key)

    def raw_delivery_headers(
        self, uid: str, url: str, body: bytes, method: str = 'POST', *, idempotency_key: str | None = None
    ) -> dict[str, str]:
        self.validate_url(url)
        path, query = _request_parts(url)
        return {
            DELIVERY_HEADER: self.token(
                uid,
                'delivery',
                path=path,
                query_sha256=query_digest(checked_query(query)),
                sha256=hashlib.sha256(body).hexdigest(),
                method=method.upper(),
                idempotency_key=idempotency_key,
            )
        }


def _safe_path(path: str) -> bool:
    decoded = unquote(path)
    return '\\' not in decoded and not any(part in ('.', '..') for part in decoded.split('/'))


def plugin_transport(app_id: str) -> PluginTransport | None:
    """An absent registration retains legacy behavior. Registered apps fail closed."""
    raw = os.getenv('OMI_PLUGIN_TRANSPORT_JSON', '').strip()
    if not raw:
        return None
    config = unique_json(raw)
    if not isinstance(config, dict):
        raise ValueError('OMI_PLUGIN_TRANSPORT_JSON must be an object')
    if app_id not in config:
        return None
    entry = config[app_id]
    if not app_id.strip() or not isinstance(entry, dict) or set(entry) - {'base_url', 'health_path', 'capabilities'}:
        raise ValueError('Invalid plugin transport registration')
    base_url = entry.get('base_url')
    if not isinstance(base_url, str) or any(c.isspace() or ord(c) < 32 for c in base_url):
        raise ValueError('Plugin transport needs an HTTPS origin')
    parts = urlsplit(base_url)
    if (
        parts.scheme != 'https'
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or '?' in base_url
        or '#' in base_url
        or not _safe_path(parts.path)
        or (parts.port is not None and not 1 <= parts.port <= 65535)
    ):
        raise ValueError('Invalid plugin transport origin')
    health_path = entry.get('health_path', '/health')
    if (
        not isinstance(health_path, str)
        or not health_path.startswith('/')
        or health_path.startswith('//')
        or '?' in health_path
        or '#' in health_path
        or not _safe_path(health_path)
        or unquote(health_path).startswith('//')
        or any(c.isspace() or ord(c) < 32 for c in health_path)
    ):
        raise ValueError('Invalid plugin transport health path')
    caps = entry.get('capabilities', [])
    if (
        not isinstance(caps, list)
        or any(not isinstance(cap, str) or cap not in CAPABILITIES for cap in caps)
        or len(set(caps)) != len(caps)
    ):
        raise ValueError('Invalid plugin transport capabilities')
    _signer()
    return PluginTransport(app_id, base_url.rstrip('/'), health_path, frozenset(caps))


def opaque_connection_token(uid: str) -> str:
    return f'oz2.{b64encode(uid.encode())}.{secrets.token_urlsafe(32)}'


def authorize_app_setup(app, uid: str):
    """Decorate only this authenticated response; never modify cached app data."""
    transport = plugin_transport(app.id)
    if transport is None or app.external_integration is None:
        return app
    result = app.model_copy(deep=True)
    integration = result.external_integration
    for step in integration.auth_steps or []:
        step.url = transport.launch_url(step.url, uid)
    if integration.app_home_url:
        integration.app_home_url = transport.launch_url(integration.app_home_url, uid)
    if integration.setup_completed_url:
        integration.setup_completed_url = transport.setup_url(integration.setup_completed_url, uid, 'status')
    return result


def strip_launch_credentials(app_id: str, integration: dict) -> None:
    """An owner editing app details must not persist a short-lived launch grant."""
    if plugin_transport(app_id) is None:
        return
    values = [(integration, field) for field in ('app_home_url', 'setup_completed_url')]
    values.extend((step, 'url') for step in integration.get('auth_steps') or [] if isinstance(step, dict))
    for container, field in values:
        url = container.get(field)
        if isinstance(url, str):
            parts = urlsplit(url)
            query = [(key, value) for key, value in query_pairs(parts.query) if key not in LAUNCH_PARAMS]
            container[field] = urlunsplit(parts._replace(query=urlencode(query)))
