"""Validate the shared admin key and audit every accepted use of it."""

import hashlib
import hmac
import json
import logging
import os
from typing import Any, Dict

logger = logging.getLogger(__name__)

_AUDIT_USER_AGENT_MAX = 128
_AUDIT_ADMIN_USER_MAX = 128
_AUDIT_FORWARDED_FOR_MAX = 256
_AUDIT_REMOTE_ADDR_MAX = 64
_AUDIT_PATH_MAX = 256
_AUDIT_UID_MAX = 128


def _audit_text(value: Any, limit: int) -> str:
    """One-line, bounded text for an audit field."""
    if isinstance(value, bytes):
        value = value.decode('utf-8', errors='replace')
    text = ''.join(ch for ch in str(value or '') if ch >= ' ' and ch != '\x7f').strip()
    return text[:limit]


def _audit_attribution(request: Any) -> Dict[str, str]:
    """Caller attribution from the ASGI scope and plain headers.

    Never reads credential headers or the query string, and never touches
    ``request.url``: building it decodes the query, which fails on bytes that are
    not UTF-8. ``remote_addr`` is the socket peer; X-Forwarded-For is client-set,
    so it is kept apart as ``forwarded_for`` and never stands in for the peer.
    """
    if request is None:
        return {'method': 'unknown', 'path': 'unknown', 'remote_addr': 'unknown', 'user_agent': 'unknown'}
    scope: Any = getattr(request, 'scope', None) or {}
    headers: Any = getattr(request, 'headers', None) or {}
    method = 'WS' if scope.get('type') == 'websocket' else scope.get('method')
    raw_path = scope.get('path') or ''
    if isinstance(raw_path, bytes):
        raw_path = raw_path.decode('utf-8', errors='replace')
    path = _audit_text(str(raw_path).split('?', 1)[0], _AUDIT_PATH_MAX)
    client = scope.get('client')
    remote_addr = _audit_text(client[0] if client else '', _AUDIT_REMOTE_ADDR_MAX)
    fields = {
        'method': _audit_text(method, 16) or 'unknown',
        'path': path or 'unknown',
        'remote_addr': remote_addr or 'unknown',
        'user_agent': _audit_text(headers.get('user-agent', ''), _AUDIT_USER_AGENT_MAX) or 'unknown',
    }
    forwarded_for = _audit_text(headers.get('x-forwarded-for', ''), _AUDIT_FORWARDED_FOR_MAX)
    if forwarded_for:
        fields['forwarded_for'] = forwarded_for
    admin_user = _audit_text(headers.get('x-admin-user', ''), _AUDIT_ADMIN_USER_MAX)
    if admin_user:
        fields['x_admin_user'] = admin_user
    return fields


def log_admin_key_use(
    admin_key: str,
    *,
    auth_surface: str,
    request: Any = None,
    impersonated_uid: Any = None,
    audit_logger: logging.Logger | None = None,
) -> None:
    """Write one audit record for an accepted ADMIN_KEY: attribution and a key fingerprint, never the key.

    Every field after the fixed prefix is one JSON object, so no header value can
    add or overwrite a field. Never raises: a failure here must not fail the auth.
    """
    log = audit_logger or logger
    try:
        impersonating = impersonated_uid is not None
        fields: Dict[str, str] = {
            'event': 'admin_key_impersonation' if impersonating else 'admin_key_header_auth',
            'auth_surface': auth_surface,
            **_audit_attribution(request),
            'key_fingerprint': hashlib.sha256(admin_key.encode('utf-8')).hexdigest()[:8],
        }
        if impersonating:
            fields['impersonated_uid'] = _audit_text(impersonated_uid, _AUDIT_UID_MAX)
        audit = json.dumps(fields, ensure_ascii=True, separators=(',', ':'), sort_keys=True)
        if impersonating:
            message = 'ADMIN_KEY auth used to impersonate uid=%s audit=%s'
            args: tuple[str, ...] = (json.dumps(fields['impersonated_uid'], ensure_ascii=True), audit)
        else:
            message, args = 'ADMIN_KEY header auth used audit=%s', (audit,)
        log.warning(message, *args, extra=fields)
    except Exception:
        try:
            log.warning('ADMIN_KEY auth audit attribution failed')
        except Exception:
            pass


def has_valid_admin_key(secret_key: str | None, request: Any = None) -> bool:
    """Constant-time check of a header-presented admin key; an accepted key is audited."""
    admin_key = os.getenv('ADMIN_KEY')
    if not secret_key or not admin_key:
        return False
    try:
        valid = hmac.compare_digest(secret_key.encode('utf-8'), admin_key.encode('utf-8'))
    except UnicodeEncodeError:
        return False
    if valid:
        log_admin_key_use(admin_key, auth_surface='http_header_key', request=request)
    return valid
