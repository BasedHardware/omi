"""Durable Cloud Tasks retries for action-item vector writes refused by a gate."""

from __future__ import annotations

import hashlib
import time
from typing import Any

from database.legal_holds import DestructiveOperationInProgress
from utils.cloud_tasks import enqueue_named_task, listen_finalization_binding

ACTION_ITEM_VECTOR_RETRY_KIND = 'action_item_vector_retry'
ACTION_ITEM_VECTOR_RETRY_MAX_DELAY_SECONDS = 300


def _retry_delay_seconds(attempt: int) -> int:
    return min(2 ** min(attempt + 1, 9), ACTION_ITEM_VECTOR_RETRY_MAX_DELAY_SECONDS)


def enqueue_action_item_vector_retry(
    uid: str,
    action_item_id: str,
    description: str,
    *,
    attempt: int = 0,
) -> None:
    """Persist a named repair task; duplicate deliveries converge on one vector ID."""
    binding = listen_finalization_binding()
    if not all(binding.values()):
        raise RuntimeError('Action-item vector retry task binding is incomplete')

    identity = f'{uid}\0{action_item_id}\0{attempt}'.encode('utf-8')
    task_id = f'action-item-vector-{hashlib.sha256(identity).hexdigest()}'
    enqueue_named_task(
        binding['queue'],
        binding['handler'],
        task_id,
        {
            'kind': ACTION_ITEM_VECTOR_RETRY_KIND,
            'uid': uid,
            'action_item_id': action_item_id,
            'description': description,
            'attempt': attempt,
        },
        audience=binding['audience'],
        invoker_sa=binding['invoker_sa'],
        schedule_at=int(time.time()) + _retry_delay_seconds(attempt),
    )


def parse_action_item_vector_retry_payload(payload: Any) -> tuple[str, str, str, int] | None:
    if not isinstance(payload, dict) or set(payload) != {'kind', 'uid', 'action_item_id', 'description', 'attempt'}:
        return None
    uid = payload.get('uid')
    action_item_id = payload.get('action_item_id')
    description = payload.get('description')
    attempt = payload.get('attempt')
    if (
        payload.get('kind') != ACTION_ITEM_VECTOR_RETRY_KIND
        or not isinstance(uid, str)
        or not uid
        or len(uid) > 256
        or not isinstance(action_item_id, str)
        or not action_item_id
        or len(action_item_id) > 256
        or not isinstance(description, str)
        or not description
        or len(description) > 10000
        or not isinstance(attempt, int)
        or isinstance(attempt, bool)
        or attempt < 0
    ):
        return None
    return uid, action_item_id, description, attempt


def run_action_item_vector_retry(payload: Any) -> str:
    """Retry one vector upsert; never creates or mutates an action item."""
    parsed = parse_action_item_vector_retry_payload(payload)
    if parsed is None:
        return 'invalid_payload'

    from database.vector_db import upsert_action_item_vector

    uid, action_item_id, description, attempt = parsed
    try:
        upsert_action_item_vector(uid, action_item_id, description)
    except DestructiveOperationInProgress:
        enqueue_action_item_vector_retry(
            uid,
            action_item_id,
            description,
            attempt=attempt + 1,
        )
        return 'rescheduled'
    return 'complete'
