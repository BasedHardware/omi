"""Desktop screen-task extraction only for owners who use tasks.

``OMI_DESKTOP_SCREEN_TASK_OPTIN_ONLY`` (default on) admits an owner to screen-task
extraction only when they have completed at least one task. desktop-backend has
its own Redis, so the answer is cached there per owner for 12 hours and costs at
most one limit-1 Firestore read on the single-field ``completed`` index per owner
per 12 hours. Redis or Firestore errors admit the owner (fail open). The release
probe always passes; ``false`` restores extraction for every owner.

Refusals: the admission poll answers ``enabled=false``, the gate and flagged
screenshots a typed non-retryable 409, and a legacy task-extraction request the
quiet reservation refusal the desktop clients already end without retrying.
"""

import json
import logging

from fastapi import HTTPException

import database.action_items as action_items_db
import database.redis_db as redis_db
from config.refactor_modes import default_on
from utils.llm.desktop_reservation_policy import TASK_TOOLS
from utils.observability.fallback import record_fallback
from utils.subscription import RELEASE_PROBE_UID

logger = logging.getLogger(__name__)

SCREEN_TASK_OPTIN_ONLY_ENV = 'OMI_DESKTOP_SCREEN_TASK_OPTIN_ONLY'
NOT_ELIGIBLE_ERROR = 'screen_task_not_eligible'
CACHE_TTL_SECONDS = 12 * 60 * 60
# A failed read is retried after 10 minutes, not on every 30-second admission poll.
FAILED_READ_TTL_SECONDS = 10 * 60
_GENERATE_ACTIONS = frozenset({'generateContent', 'streamGenerateContent'})


def optin_only_enabled() -> bool:
    return default_on(SCREEN_TASK_OPTIN_ONLY_ENV)


def _key(uid: str) -> str:
    return f'screen_task:eligible:{uid}'


def _admit_on_error(reason: str) -> bool:
    record_fallback(
        component='other',
        from_mode='screen_task_eligibility',
        to_mode='admit',
        reason=reason,
        outcome='degraded',
        log=logger,
    )
    return True


def eligible(uid: str) -> bool:
    """Whether ``uid`` may run screen-task extraction. Blocking; call off the event loop."""
    if not optin_only_enabled() or uid == RELEASE_PROBE_UID:
        return True
    try:
        cached = redis_db.r.get(_key(uid))
    except Exception:  # noqa: BLE001 - admission fails open
        return _admit_on_error('unavailable')
    if cached is not None:
        return cached in (b'1', '1')
    try:
        completed = action_items_db.has_completed_action_item(uid)
        ttl = CACHE_TTL_SECONDS
    except Exception:  # noqa: BLE001 - admission fails open
        _admit_on_error('unavailable')
        completed, ttl = True, FAILED_READ_TTL_SECONDS
    try:
        redis_db.r.set(_key(uid), '1' if completed else '0', ex=ttl)
    except Exception:  # noqa: BLE001 - the next request reads again
        logger.warning('screen_task_eligibility cache write failed')
    return completed


def not_eligible_error() -> HTTPException:
    return HTTPException(status_code=409, detail={'error': NOT_ELIGIBLE_ERROR}, headers={'X-Omi-Retryable': 'false'})


def task_extraction_request(action: str, body: bytes) -> bool:
    """Whether a proxied Gemini request is legacy screen-task extraction (it declares the task tools)."""
    if action not in _GENERATE_ACTIONS:
        return False
    try:
        payload = json.loads(body)
    except (TypeError, ValueError):
        return False
    tools = payload.get('tools') if isinstance(payload, dict) else None
    if not isinstance(tools, list):
        return False
    names = set()
    for tool in tools:
        declarations = (
            tool.get('functionDeclarations', tool.get('function_declarations')) if isinstance(tool, dict) else None
        )
        if isinstance(declarations, list):
            names.update(d.get('name') for d in declarations if isinstance(d, dict))
    return TASK_TOOLS <= names
