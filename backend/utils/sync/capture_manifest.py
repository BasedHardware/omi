"""Short-lived server-signed manifests binding fresh sync bytes to a conversation."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import time
from pathlib import Path
from typing import Any, Iterable, Optional

from config.record_wal_packet_diff import mode as packet_diff_mode
from database.redis_db import r as redis_client
from utils.sync.content_id import sync_content_id_from_claims

MANIFEST_TTL_SECONDS = 15 * 60
MANIFEST_CLAIM_TTL_SECONDS = 6 * 60 * 60


def _secret() -> bytes:
    value = os.getenv('SYNC_CONTENT_ID_SECRET') or os.getenv('ENCRYPTION_SECRET')
    if not value:
        raise RuntimeError('SYNC_CONTENT_ID_SECRET or ENCRYPTION_SECRET is required for capture manifests')
    return value.encode()


def validate_file_claims(raw_claims: Iterable[dict[str, Any]]) -> list[dict[str, str]]:
    claims: list[dict[str, str]] = []
    for raw in raw_claims:
        name = Path(str(raw.get('name', ''))).name
        digest = str(raw.get('sha256', '')).lower()
        if not name or name != str(raw.get('name', '')) or not re.fullmatch(r'[0-9a-f]{64}', digest):
            raise ValueError('invalid capture manifest file claim')
        claims.append({'name': name, 'sha256': digest})
    if not claims:
        raise ValueError('capture manifest requires at least one file')
    return sorted(claims, key=lambda item: (item['name'], item['sha256']))


def issue_capture_manifest(
    uid: str,
    client_device_id: str,
    conversation_id: str,
    file_claims: Iterable[dict[str, Any]],
    *,
    now: Optional[int] = None,
) -> str:
    issued_at = int(time.time()) if now is None else now
    payload = {
        'v': 1,
        'uid': uid,
        'device': client_device_id,
        'conversation': conversation_id,
        'files': validate_file_claims(file_claims),
        'iat': issued_at,
        'exp': issued_at + MANIFEST_TTL_SECONDS,
    }
    encoded = base64.urlsafe_b64encode(json.dumps(payload, sort_keys=True, separators=(',', ':')).encode()).rstrip(b'=')
    signature = hmac.new(_secret(), encoded, hashlib.sha256).hexdigest().encode()
    return f'{encoded.decode()}.{signature.decode()}'


def claim_conversation_manifest(uid: str, conversation_id: str, file_claims: Iterable[dict[str, Any]]) -> bool:
    """Allow one immutable fresh content set per server conversation."""
    claims = validate_file_claims(file_claims)
    fingerprint = hashlib.sha256(json.dumps(claims, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    key = f'sync_capture_manifest:{uid}:{conversation_id}'
    if redis_client.set(key, fingerprint, nx=True, ex=MANIFEST_CLAIM_TTL_SECONDS):
        return True
    existing = redis_client.get(key)
    if isinstance(existing, bytes):
        existing = existing.decode()
    return existing == fingerprint


def verify_capture_manifest(
    token: Optional[str],
    uid: str,
    client_device_id: Optional[str],
    conversation_id: Optional[str],
    filenames: Iterable[str],
    *,
    now: Optional[int] = None,
) -> Optional[list[dict[str, str]]]:
    if not token or not client_device_id or not conversation_id:
        return None
    try:
        encoded_text, signature = token.split('.', 1)
        encoded = encoded_text.encode()
        expected = hmac.new(_secret(), encoded, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            return None
        padding = '=' * (-len(encoded_text) % 4)
        payload = json.loads(base64.urlsafe_b64decode(encoded_text + padding))
        effective_now = int(time.time()) if now is None else now
        if (
            payload.get('v') != 1
            or payload.get('uid') != uid
            or payload.get('device') != client_device_id
            or payload.get('conversation') != conversation_id
            or int(payload.get('iat', 0)) > effective_now + 60
            or int(payload.get('exp', 0)) < effective_now
        ):
            return None
        claims = validate_file_claims(payload.get('files') or [])
        expected_names = sorted(Path(filename).name for filename in filenames)
        if [claim['name'] for claim in claims] != expected_names:
            return None
        return claims
    except (TypeError, ValueError, KeyError, json.JSONDecodeError):
        return None


def manifest_claims_match_paths(claims: list[dict[str, str]], paths: Iterable[str]) -> bool:
    actual: list[dict[str, str]] = []
    for path in paths:
        digest = hashlib.sha256()
        with open(path, 'rb') as audio_file:
            while chunk := audio_file.read(1024 * 1024):
                digest.update(chunk)
        actual.append({'name': Path(path).name, 'sha256': digest.hexdigest()})
    return sorted(actual, key=lambda item: (item['name'], item['sha256'])) == claims


# This authenticates the *identity* of a previously refused bundle. Only a
# fresh lookup of the ordinary 30-second memo can say whether it still waits.
RETRY_HANDLE_SECONDS = 120


def _retry_signature(uid: str, device: str, conversation: str, claims: Iterable[dict[str, str]], expires: int) -> str:
    payload = json.dumps(
        ['wal-conversation-wait-v1', uid, device, conversation, validate_file_claims(claims), expires],
        sort_keys=True,
        separators=(',', ':'),
    )
    return hmac.new(_secret(), payload.encode(), hashlib.sha256).hexdigest()


def issue_retry_handle(uid: str, device: str, conversation: str, claims: Iterable[dict[str, str]]) -> str:
    expires = int(time.time()) + RETRY_HANDLE_SECONDS
    return f'{expires}.{_retry_signature(uid, device, conversation, claims, expires)}'


def valid_retry_handle(
    handle: str | None, uid: str, device: str | None, conversation: str, claims: Iterable[dict[str, str]]
) -> bool:
    if not isinstance(handle, str) or len(handle) > 80 or not device:
        return False
    try:
        expiry, signature = handle.split('.')
        expires = int(expiry)
        now = time.time()
        return now < expires <= now + RETRY_HANDLE_SECONDS and hmac.compare_digest(
            signature, _retry_signature(uid, device, conversation, claims, expires)
        )
    except (ValueError, RuntimeError, TypeError):
        return False


# Minutes of client pacing may elapse before the first probe. The signed
# deadline also never outlasts the particular negative Redis memo that issued it.
COVERAGE_TICKET_SECONDS = 90 * 60
_COVERAGE_TICKET = re.compile(r'([0-9]{10})\.([0-9a-f]{64})\.([0-9a-f]{64})\.([0-9]{1,10})\.([0-9a-f]{64})')


def _coverage_signature(uid: str, device: str, target: str, content_id: str, fields: str) -> str:
    # A still-valid PCM ticket must not prevent a fresh upload after enforcement starts.
    version = 'wal-coverage-wait-packet-v1' if packet_diff_mode(uid) == 'enforce' else 'wal-coverage-wait-v1'
    payload = json.dumps([version, uid, device, target, content_id, fields], separators=(',', ':'))
    return hmac.new(_secret(), payload.encode(), hashlib.sha256).hexdigest()


def coverage_names_supported(names: Iterable[str]) -> bool:
    names = list(names)
    return (
        1 <= len(names) <= 20
        and len(set(names)) == len(names)
        and all(0 < len(name) <= 255 and '\n' not in name for name in names)
    )


def issue_coverage_ticket(
    uid: str, device: str, target: str, content_id: str, owner: str, memo_key: str, size: int, expires: int
) -> str:
    fields = f'{expires}.{owner}.{memo_key}.{size}'
    return f'{fields}.{_coverage_signature(uid, device, target, content_id, fields)}'


def verify_coverage_ticket(
    ticket: str, uid: str, device: str | None, target: str, claims: Iterable[dict[str, str]]
) -> tuple[str, int, int] | None:
    if not device or len(ticket) > 216 or not (match := _COVERAGE_TICKET.fullmatch(ticket)):
        return None
    expiry, _, key, size, signature = match.groups()
    expires = int(expiry)
    now = time.time()
    if not now < expires <= now + COVERAGE_TICKET_SECONDS:
        return None
    try:
        canonical = validate_file_claims(claims)
        if not coverage_names_supported(claim['name'] for claim in canonical):
            return None
        content_id = sync_content_id_from_claims(uid, ((claim['name'], claim['sha256']) for claim in canonical))
        expected = _coverage_signature(uid, device, target, content_id, ticket.rsplit('.', 1)[0])
        return (key, int(size), expires) if hmac.compare_digest(signature, expected) else None
    except (ValueError, RuntimeError, TypeError):
        return None


RECOVERY_HEADER = 'X-Omi-Wal-Coverage-Recovery'
_RECOVERY_HANDLE = re.compile(r'([0-9]{10})\.([0-9a-f]{64})')


def is_coverage_recovery_handle(handle: str | None) -> bool:
    return isinstance(handle, str) and _RECOVERY_HANDLE.fullmatch(handle) is not None


def _recovery_signature(uid: str, device: str, target: str, content_id: str, expiry: str) -> str:
    payload = json.dumps(['wal-coverage-recovery-v1', uid, device, target, content_id, expiry], separators=(',', ':'))
    return hmac.new(_secret(), payload.encode(), hashlib.sha256).hexdigest()


def issue_coverage_recovery_handle(uid: str, device: str, target: str, claim: dict[str, str]) -> str:
    if not target or target == '-':
        raise ValueError('WAL recovery requires a resolved conversation')
    canonical = validate_file_claims([claim])[0]
    content_id = sync_content_id_from_claims(uid, [(canonical['name'], canonical['sha256'])])
    expiry = str(int(time.time()) + RETRY_HANDLE_SECONDS)
    return f'{expiry}.{_recovery_signature(uid, device, target, content_id, expiry)}'


def verify_coverage_recovery_handle(handle: str, uid: str, device: str, target: str, content_id: str) -> bool:
    if not target or target == '-' or not is_coverage_recovery_handle(handle):
        return False
    expiry, signature = handle.split('.')
    now = time.time()
    return now < int(expiry) <= now + RETRY_HANDLE_SECONDS and hmac.compare_digest(
        signature, _recovery_signature(uid, device, target, content_id, expiry)
    )
