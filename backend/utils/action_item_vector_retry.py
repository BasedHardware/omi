"""Durable Cloud Tasks retries for action-item vector writes that cannot complete inline."""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import time
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from database import action_items as action_items_db
from database.account_deletion_marker import account_deletion_blocks_user_work
from database.legal_holds import DestructiveOperationInProgress
from utils.cloud_tasks import enqueue_named_task, listen_finalization_binding
from utils.encryption import ENCRYPTION_SECRET
from utils.observability.fallback import record_fallback

ACTION_ITEM_VECTOR_RETRY_KIND = 'action_item_vector_retry'
ACTION_ITEM_VECTOR_RETRY_MAX_DELAY_SECONDS = 300
ACTION_ITEM_VECTOR_RETRY_MAX_ATTEMPTS = 293
ACTION_ITEM_VECTOR_RETRY_INITIAL_DELAY_SECONDS = 60
ACTION_ITEM_VECTOR_ITEM_CREATION_GRACE_ATTEMPTS = 2
_UID_TOKEN_AAD = b'action-item-vector-retry-uid-v1'
_UID_TOKEN_KEY = hmac.digest(ENCRYPTION_SECRET, _UID_TOKEN_AAD, 'sha256')
logger = logging.getLogger(__name__)


def _retry_delay_seconds(attempt: int) -> int:
    if attempt == 0:
        return ACTION_ITEM_VECTOR_RETRY_INITIAL_DELAY_SECONDS
    return min(2 ** min(attempt + 1, 9), ACTION_ITEM_VECTOR_RETRY_MAX_DELAY_SECONDS)


def _protect_uid(uid: str) -> str:
    """Encrypt the UID for task routing; task diagnostics never receive it in plaintext."""
    nonce = os.urandom(12)
    ciphertext = AESGCM(_UID_TOKEN_KEY).encrypt(nonce, uid.encode('utf-8'), _UID_TOKEN_AAD)
    return base64.urlsafe_b64encode(nonce + ciphertext).decode('ascii')


def _unprotect_uid(token: str, uid_hash: str) -> str | None:
    try:
        encoded = token.encode('ascii')
        raw = base64.b64decode(encoded + b'=' * (-len(encoded) % 4), altchars=b'-_', validate=True)
        if len(raw) <= 12 + 16:
            return None
        uid = AESGCM(_UID_TOKEN_KEY).decrypt(raw[:12], raw[12:], _UID_TOKEN_AAD).decode('utf-8')
    except (InvalidTag, ValueError, UnicodeDecodeError):
        return None
    if not uid or len(uid) > 256 or hashlib.sha256(uid.encode('utf-8')).hexdigest() != uid_hash:
        return None
    return uid


def enqueue_action_item_vector_retry(
    uid: str,
    action_item_id: str,
    *,
    attempt: int = 0,
) -> None:
    """Persist a named repair task with opaque routing data only."""
    binding = listen_finalization_binding()
    if not all(binding.values()):
        raise RuntimeError('Action-item vector retry task binding is incomplete')

    uid_hash = hashlib.sha256(uid.encode('utf-8')).hexdigest()
    uid_token = _protect_uid(uid)
    identity = f'{uid_hash}\0{action_item_id}\0{attempt}'.encode('utf-8')
    task_id = f'action-item-vector-{hashlib.sha256(identity).hexdigest()}'
    enqueue_named_task(
        binding['queue'],
        binding['handler'],
        task_id,
        {
            'kind': ACTION_ITEM_VECTOR_RETRY_KIND,
            'uid_hash': uid_hash,
            'uid_token': uid_token,
            'action_item_id': action_item_id,
            'attempt': attempt,
        },
        audience=binding['audience'],
        invoker_sa=binding['invoker_sa'],
        schedule_at=int(time.time()) + _retry_delay_seconds(attempt),
    )


def parse_action_item_vector_retry_payload(payload: Any) -> tuple[str, str, str, int] | None:
    if not isinstance(payload, dict) or set(payload) != {'kind', 'uid_hash', 'uid_token', 'action_item_id', 'attempt'}:
        return None
    uid_hash = payload.get('uid_hash')
    uid_token = payload.get('uid_token')
    action_item_id = payload.get('action_item_id')
    attempt = payload.get('attempt')
    if (
        payload.get('kind') != ACTION_ITEM_VECTOR_RETRY_KIND
        or not isinstance(uid_hash, str)
        or len(uid_hash) != 64
        or any(character not in '0123456789abcdef' for character in uid_hash)
        or not isinstance(uid_token, str)
        or not uid_token
        or len(uid_token) > 1024
        or not isinstance(action_item_id, str)
        or not action_item_id
        or len(action_item_id) > 256
        or not isinstance(attempt, int)
        or isinstance(attempt, bool)
        or attempt < 0
    ):
        return None
    return uid_hash, uid_token, action_item_id, attempt


def _record_terminal_retry(uid: str, action_item_id: str, reason: str, *, repair_required: bool = False) -> None:
    record_fallback(
        component='other',
        from_mode='action_item_vector_retry',
        to_mode='terminal',
        reason=reason,
        outcome='exhausted',
    )
    if repair_required:
        uid_hash = hashlib.sha256(uid.encode('utf-8')).hexdigest()
        logger.error(
            'event=action_item_vector_repair status=required uid_hash=%s action_item_id=%s reason=%s',
            uid_hash,
            action_item_id,
            reason,
        )


def _reschedule_or_exhaust(uid: str, action_item_id: str, attempt: int, reason: str) -> str:
    if attempt + 1 >= ACTION_ITEM_VECTOR_RETRY_MAX_ATTEMPTS:
        _record_terminal_retry(uid, action_item_id, reason, repair_required=True)
        return 'exhausted'
    enqueue_action_item_vector_retry(uid, action_item_id, attempt=attempt + 1)
    return 'rescheduled'


def run_action_item_vector_retry(payload: Any) -> str:
    """Retry one vector upsert; never creates or mutates an action item."""
    parsed = parse_action_item_vector_retry_payload(payload)
    if parsed is None:
        return 'invalid_payload'

    from database.vector_db import upsert_action_item_vector

    uid_hash, uid_token, action_item_id, attempt = parsed
    uid = _unprotect_uid(uid_token, uid_hash)
    if uid is None:
        return 'invalid_payload'
    if account_deletion_blocks_user_work(uid):
        _record_terminal_retry(uid, action_item_id, 'policy')
        return 'account_blocked'
    action_item = action_items_db.get_action_item(uid, action_item_id)
    if action_item is None:
        if attempt < ACTION_ITEM_VECTOR_ITEM_CREATION_GRACE_ATTEMPTS:
            enqueue_action_item_vector_retry(uid, action_item_id, attempt=attempt + 1)
            return 'rescheduled'
        _record_terminal_retry(uid, action_item_id, 'input_missing')
        return 'item_missing'
    if action_item.get('deleted'):
        _record_terminal_retry(uid, action_item_id, 'policy')
        return 'item_deleted'
    try:
        vector = upsert_action_item_vector(uid, action_item_id, action_item.get('description') or '')
    except DestructiveOperationInProgress:
        return _reschedule_or_exhaust(uid, action_item_id, attempt, 'gate_unavailable')
    if vector is None:
        return _reschedule_or_exhaust(uid, action_item_id, attempt, 'unavailable')
    return 'complete'
