"""Backend-owned AI user profile: source selection, cadence and the canonical write.

``users/{uid}.ai_user_profile`` is the one profile every surface reads (desktop chat and
assistants, the notes agent, MCP, owner-name fallback). The backend selects the sources
itself, runs ``utils.llm.ai_user_profile`` and writes the field; clients only read it,
edit it (``source=user_edit``) or seed it (``source=exploration``). Only an explicit
user edit enters the next merge. Generated text is rebuilt from current inputs.

Cadence: ``schedule_refresh`` runs after a processed conversation and when a client reads
the profile. It is a no-op unless the last backend refresh is older than
``REFRESH_AFTER``; at most ``MAX_CONCURRENT_AUTOMATIC`` automatic refreshes run per process,
so they never occupy more than that many postprocessing workers, and a skipped one is
retried by the next trigger. A refresh then needs the owner's hourly automatic cooldown
key (so a failure is not retried in a loop), the short in-progress lock that it shares
with the explicit route, and generated-compute admission. Redis errors fail closed.
A deleted conversation removes the profile it may be in (``forget_profile_after_deletion``) and one
refresh follows a minute after the last deletion, outside the hourly cooldown.
``AI_PROFILE_BACKEND_REFRESH_ENABLED=false`` stops automatic refreshes; the explicit
``POST /v1/users/ai-profile/refresh`` keeps working under its own fail-closed rate limit.
"""

from __future__ import annotations

import logging
import os
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from uuid import uuid4

from fastapi import HTTPException

import database.action_items as action_items_db
import database.chat as chat_db
import database.conversation_tombstones as conversation_tombstones_db
import database.conversations as conversations_db
import database.goals as goals_db
import database.redis_db as redis_db
import database.users as users_db
from database._client import get_firestore_client
from database.ai_profile_deletion import deletion_mark
from database.conversation_effect_fence import (
    ConversationEffectFenced,
    ConversationEffectSource,
    ConversationEffectSourceChanged,
    ProfileConversationInput,
)
from database.conversation_sources import visible_records
from models.knowledge_ledger_policy import is_prompt_memory_eligible, is_prompt_memory_visible
from models.memories import MemoryDB
from utils.executors import postprocess_executor, submit_with_context
from utils.generated_compute import generated_compute_allowed
from utils.llm import ai_user_profile as profile_llm
from utils.llm import background_flex
from utils.memory.memory_service import MemoryService
from utils.observability.ai_profile import SOURCE_FENCE_RETRY_EXHAUSTED
from utils.other.deferred_delete import DeferredDeleter

logger = logging.getLogger(__name__)

KILL_SWITCH_ENV = 'AI_PROFILE_BACKEND_REFRESH_ENABLED'
REFRESH_AFTER = timedelta(hours=20)
CONVERSATION_DAYS = 7
MEMORY_LINES = 100
TASK_LIMIT = 50
CONVERSATION_LIMIT = 20
MESSAGE_LIMIT = 30
SOURCE_BACKEND = 'backend'
SOURCE_USER_EDIT = 'user_edit'
IN_PROGRESS_TTL_SECONDS = 10 * 60
AUTOMATIC_COOLDOWN_SECONDS = 60 * 60
MAX_CONCURRENT_AUTOMATIC = 2
MAX_INDEPENDENT_ATTEMPTS = 3
# One refresh for deletions in a row: it starts once none has followed for this long.
QUIET_AFTER_DELETION = timedelta(seconds=60)
MAX_ATTEMPTS_AFTER_DELETION = 5
_RETRY_AFTER_DELETION = {
    'busy',
    'locked',
    'lock_unavailable',
    'superseded',
    'source_fenced',
    'ai_profile_synthesis_failed',
    'error',
}

_automatic_slots = threading.BoundedSemaphore(MAX_CONCURRENT_AUTOMATIC)


class RefreshError(Exception):
    """Typed outcome of an explicit refresh; ``code`` is the HTTP detail string."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def automatic_refresh_enabled() -> bool:
    return os.getenv(KILL_SWITCH_ENV, 'true').strip().lower() not in {'false', '0', 'off', 'no'}


def _strict_memory_gate_enabled() -> bool:
    return os.getenv('AI_PROFILE_STRICT_MEMORY_GATE_ENABLED', 'true').strip().lower() not in {'false', '0', 'off', 'no'}


def _parse_time(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    return None


def is_stale(profile: Optional[dict], now: Optional[datetime] = None) -> bool:
    refreshed_at = _parse_time((profile or {}).get('refreshed_at'))
    return refreshed_at is None or (now or datetime.now(timezone.utc)) - refreshed_at >= REFRESH_AFTER


def _safe(name: str, uid: str, read) -> list[str]:
    # One unreadable source degrades the profile; it must not abort the refresh.
    try:
        return [line for line in read() if line and line.strip()]
    except Exception as error:
        logger.warning('event=ai_profile_source_failed source=%s uid=%s exc=%s', name, uid, type(error).__name__)
        return []


def _historical_backfill(arrival: Any, source: Any) -> bool:
    arrived, captured = _parse_time(arrival), _parse_time(source)
    return arrived is not None and captured is not None and arrived - captured > timedelta(days=CONVERSATION_DAYS)


def _profile_memory_eligible(memory: MemoryDB) -> bool:
    if not is_prompt_memory_eligible(memory) or memory.subject_attribution == 'third_party':
        return False
    if memory.manually_added or memory.memory_tier == 'long_term':
        return True

    # The API's source_at is the earliest evidence capture, not the evidence insertion time.
    evidence = [item for item in memory.evidence if item.redaction_status == 'active' and item.source_usable]
    source_at = min((item.captured_at for item in evidence if item.captured_at), default=None)
    if _historical_backfill(memory.created_at, source_at):
        return False
    if memory.user_review is True or memory.memory_tier != 'short_term':
        return True
    if memory.subject_attribution in ('user', 'owner', 'primary_user'):
        return True
    if not memory.evidence and memory.veracity is None:
        return True  # Legacy rows predate confidence tracking.
    # A stored score may still reflect evidence that has since been withdrawn.
    if len(evidence) == len(memory.evidence) and memory.veracity is not None and memory.veracity >= 0.5:
        return True
    groups = {item.independence_group or item.source_id for item in evidence}
    return len(groups - {None, '', 'unknown'}) >= 2


def _memories(uid: str) -> list[tuple[str, str]]:
    rows = MemoryService(db_client=get_firestore_client()).read(uid, limit=MEMORY_LINES)
    admit = _profile_memory_eligible if _strict_memory_gate_enabled() else is_prompt_memory_visible
    lines = []
    for memory in rows or []:
        if not memory.content.strip() or not admit(memory):
            continue
        category = getattr(memory.category, 'value', memory.category)
        lines.append((memory.id, f'[{category}] {memory.content}'))
    return lines


def _tasks(uid: str) -> list[str]:
    items = action_items_db.get_action_items(uid, limit=TASK_LIMIT) or []
    items = visible_records(uid, items, client=get_firestore_client())
    return [
        f"[{'done' if item.get('completed') else 'todo'}/{item.get('priority') or 'medium'}] {item.get('description')}"
        for item in items
        if item.get('description')
    ]


def _goals(uid: str) -> list[str]:
    lines = []
    for goal in goals_db.get_all_goals(uid) or []:
        title = goal.get('title')
        if not title:
            continue
        target = float(goal.get('target_value') or 0)
        current = float(goal.get('current_value') or 0)
        progress = int(current / target * 100) if target > 0 else 0
        lines.append(f'{title} ({progress}% complete)')
    return lines


def _conversations(uid: str, now: datetime) -> tuple[list[str], tuple[ProfileConversationInput, ...]]:
    rows = (
        conversations_db.get_conversations_without_photos(
            uid,
            limit=CONVERSATION_LIMIT,
            start_date=now - timedelta(days=CONVERSATION_DAYS),
            end_date=now,
        )
        or []
    )
    lines = []
    inputs = []
    strict = _strict_memory_gate_enabled()
    for row in rows:
        if strict and _historical_backfill(row.get('arrival_at'), row.get('finished_at')):
            continue
        structured = (row or {}).get('structured') or {}
        title = structured.get('title')
        conversation_id, updated_at = row.get('id'), row.get('updated_at')
        if not title or not conversation_id or not isinstance(updated_at, datetime):
            continue
        # Legacy deletion paths can leave a visible row behind the durable intent.
        if conversation_tombstones_db.is_deleted(uid, conversation_id):
            continue
        lines.append(f"{title}: {structured.get('overview') or ''}".strip())
        inputs.append(ProfileConversationInput(conversation_id, row.get('sync_content_revision'), updated_at))
    return lines, tuple(inputs)


def _messages(uid: str) -> list[str]:
    rows = chat_db.get_messages(uid, limit=MESSAGE_LIMIT, for_answer=True) or []
    return [f"[{row.get('sender')}] {row.get('text')}" for row in rows if row.get('text')]


def collect_sources(
    uid: str, now: Optional[datetime] = None
) -> tuple[profile_llm.ProfileSources, tuple[ProfileConversationInput, ...]]:
    now = now or datetime.now(timezone.utc)
    try:
        conversations, inputs = _conversations(uid, now)
    except Exception as error:
        logger.warning('event=ai_profile_source_failed source=conversations uid=%s exc=%s', uid, type(error).__name__)
        conversations, inputs = [], ()
    try:
        memories = _memories(uid)
    except Exception as error:
        logger.warning('event=ai_profile_source_failed source=memories uid=%s exc=%s', uid, type(error).__name__)
        memories = []
    sources = profile_llm.ProfileSources(
        memories=[line for _, line in memories],
        source_memory_ids=[memory_id for memory_id, _ in memories],
        tasks=_safe('tasks', uid, lambda: _tasks(uid)),
        goals=_safe('goals', uid, lambda: _goals(uid)),
        conversations=conversations,
        messages=_safe('messages', uid, lambda: _messages(uid)),
    )
    return sources, inputs[: profile_llm.MAX_LINES_PER_SOURCE]


def _generate(uid: str, *, effect_source: ConversationEffectSource | None = None) -> tuple[dict, bool]:
    """Synthesize and write; returns (stored profile, written). Raises ``RefreshError`` without writing."""
    now = datetime.now(timezone.utc)
    mark = deletion_mark(uid)
    previous = users_db.get_ai_user_profile_fresh(uid) or {}
    previous_text = str(previous.get('profile_text') or '').strip()
    sources, conversation_inputs = collect_sources(uid, now)
    if sources.total_items() == 0:
        raise RefreshError('ai_profile_insufficient_data')
    user_edited = previous.get('source') == SOURCE_USER_EDIT
    merge_previous = user_edited or not _strict_memory_gate_enabled()
    try:
        synthesis = profile_llm.synthesize_ai_user_profile(
            uid,
            sources,
            past_profiles=[previous_text] if previous_text and merge_previous else [],
            latest_past_user_edited=user_edited,
        )
    except profile_llm.ProfileSynthesisInsufficientCredits as error:
        raise RefreshError('ai_profile_synthesis_insufficient_credits') from error
    if synthesis is None:
        raise RefreshError('ai_profile_synthesis_failed')
    stamp = now.isoformat()
    profile = {
        'profile_text': synthesis.profile_text,
        'generated_at': stamp,
        'refreshed_at': stamp,
        'data_sources_used': synthesis.item_count,
        'source_memory_ids': sources.source_memory_ids[: synthesis.memory_count],
        'source': SOURCE_BACKEND,
    }
    # The user may have edited or deleted the profile while the model ran; their
    # change wins (atomically) and is folded in by the next refresh.
    if not users_db.write_ai_user_profile_if_unchanged(
        uid,
        previous_text,
        profile,
        effect_source=effect_source,
        conversation_inputs=conversation_inputs,
        deletion_mark=mark,
    ):
        logger.info('event=ai_profile_refresh outcome=superseded uid=%s', uid)
        return users_db.get_ai_user_profile_fresh(uid) or {}, False
    logger.info(
        'event=ai_profile_refresh outcome=written uid=%s items=%d chars=%d sources=%s',
        uid,
        synthesis.item_count,
        len(synthesis.profile_text),
        ','.join(synthesis.data_sources_used),
    )
    return profile, True


def _release_in_progress(uid: str) -> None:
    try:
        redis_db.release_ai_profile_refresh_lock(uid)
    except Exception:
        pass  # The lock expires on its own after IN_PROGRESS_TTL_SECONDS.


def refresh_now(uid: str) -> dict:
    """Explicit refresh for the owner. Caller has already passed compute admission."""
    try:
        acquired = redis_db.try_acquire_ai_profile_refresh_lock(uid, ttl=IN_PROGRESS_TTL_SECONDS)
    except Exception:
        raise RefreshError('ai_profile_refresh_unavailable')  # No lock, no spend.
    if not acquired:
        raise RefreshError('ai_profile_refresh_in_progress')
    try:
        return _generate(uid)[0]
    except ConversationEffectFenced as error:
        raise RefreshError('ai_profile_refresh_superseded') from error
    finally:
        _release_in_progress(uid)


def _refresh_under_cooldown(uid: str, effect_source: ConversationEffectSource | None) -> str:
    try:
        if not redis_db.try_acquire_ai_profile_refresh_lock(uid, ttl=IN_PROGRESS_TTL_SECONDS):
            return 'locked'
    except Exception:
        return 'lock_unavailable'
    try:
        if not is_stale(users_db.get_ai_user_profile_fresh(uid)):
            return 'fresh'
        if not generated_compute_allowed(uid, 'memories'):
            return 'compute_denied'
        return 'written' if _generate(uid, effect_source=effect_source)[1] else 'superseded'
    finally:
        _release_in_progress(uid)


def _retry_independent_refresh(uid: str, token: str) -> str:
    clear_cooldown = False
    try:
        # Keep the same Redis reservation across fences. Each attempt reads the
        # current inputs and uses the ordinary lock, cadence and compute guards.
        for _ in range(MAX_INDEPENDENT_ATTEMPTS):
            try:
                outcome = _refresh_under_cooldown(uid, None)
            except ConversationEffectSourceChanged:
                continue
            clear_cooldown = outcome == 'written'
            return outcome
        SOURCE_FENCE_RETRY_EXHAUSTED.inc()
        clear_cooldown = True
        return 'source_fence_retry_exhausted'
    finally:
        redis_db.finish_ai_profile_auto_retry(uid, token, clear=clear_cooldown)


def refresh_if_stale(uid: str, *, effect_source: ConversationEffectSource | None = None) -> str:
    """Automatic refresh; returns an outcome label and never raises."""
    try:
        if not uid or not automatic_refresh_enabled():
            return 'disabled'
        if not is_stale(users_db.get_ai_user_profile(uid)):
            return 'fresh'
        token = uuid4().hex if effect_source is not None else None
        try:
            if not redis_db.try_acquire_ai_profile_auto_cooldown(uid, ttl=AUTOMATIC_COOLDOWN_SECONDS, token=token):
                return 'cooldown'
        except Exception:
            return 'lock_unavailable'

        source_fenced = False
        retry_independently = False
        try:
            outcome = _refresh_under_cooldown(uid, effect_source)
        except ConversationEffectSourceChanged:
            outcome = 'source_fenced'
            source_fenced = True
        finally:
            if token is not None:
                retry_independently = redis_db.settle_ai_profile_auto_cooldown(uid, token, source_fenced=source_fenced)
        if token is not None and retry_independently:
            return _retry_independent_refresh(uid, token)
        return outcome
    except ConversationEffectSourceChanged:
        return 'source_fenced'
    except ConversationEffectFenced:
        return 'account_fenced'
    except RefreshError as error:
        logger.info('event=ai_profile_refresh outcome=%s uid=%s', error.code, uid)
        return error.code
    except Exception as error:
        logger.warning('event=ai_profile_refresh outcome=error uid=%s exc=%s', uid, type(error).__name__)
        return 'error'


def _run_scheduled(uid: str, effect_source: ConversationEffectSource | None = None) -> None:
    try:
        refresh_if_stale(uid, effect_source=effect_source)
    finally:
        _automatic_slots.release()


def refresh_for_finalization(uid: str, *, effect_source: ConversationEffectSource) -> str:
    """Run the bounded automatic refresh under the finalization's source fence."""
    if not _automatic_slots.acquire(blocking=False):
        return 'busy'
    try:
        return refresh_if_stale(uid, effect_source=effect_source)
    finally:
        _automatic_slots.release()


def schedule_refresh(
    uid: str,
    profile: Optional[dict] = None,
    *,
    known: bool = False,
    effect_source: ConversationEffectSource | None = None,
) -> bool:
    """Queue an automatic refresh if the profile looks stale and a process slot is free.

    ``known`` means ``profile`` is the caller's current read (``None`` = no profile), which
    saves a cache read. Returns whether work was queued.
    """
    try:
        if not uid or not automatic_refresh_enabled():
            return False
        if not is_stale(profile if known else users_db.get_ai_user_profile(uid)):
            return False
        if not _automatic_slots.acquire(blocking=False):
            return False  # Busy: the next trigger retries.
        try:
            # A finalizer's memory Flex scope must not reach the profile job (it shares the memories lane).
            with background_flex.cleared():
                submit_with_context(postprocess_executor, _run_scheduled, uid, effect_source)
        except Exception:
            _automatic_slots.release()
            raise
        return True
    except Exception as error:
        logger.warning('event=ai_profile_refresh outcome=schedule_error uid=%s exc=%s', uid, type(error).__name__)
        return False


def forget_profile_after_deletion(uid: str, conversation_id: str) -> None:
    """Drop the profile a deleted conversation may be in, then write a new one.

    Call it once the deletion is recorded. A failure answers the retryable 503, so no
    deletion is confirmed while the old text is still there.
    """
    try:
        owed = users_db.forget_ai_user_profile(uid, conversation_id)
    except Exception as error:
        logger.warning('event=ai_profile_after_deletion outcome=not_removed exc=%s', type(error).__name__)
        raise HTTPException(503, 'Conversation storage deletion is busy, please retry') from error
    if owed:
        _after_deletion.schedule((uid, 1), QUIET_AFTER_DELETION.total_seconds())


def _start_after_deletion(item: tuple[str, int]) -> None:
    submit_with_context(postprocess_executor, _refresh_after_deletion, *item)


def _refresh_after_deletion(uid: str, attempt: int) -> str:
    """Write the profile a deletion removed. Any process that lost this leaves it to the next ordinary trigger."""
    quiet = QUIET_AFTER_DELETION.total_seconds()
    try:
        if not automatic_refresh_enabled():
            return 'disabled'
        mark = deletion_mark(uid)
        if mark is not None and datetime.now(timezone.utc) - mark < QUIET_AFTER_DELETION:
            return 'later_deletion'  # That deletion scheduled its own refresh.
        if not _automatic_slots.acquire(blocking=False):
            outcome = 'busy'
        else:
            try:
                outcome = _refresh_under_cooldown(uid, None)
            finally:
                _automatic_slots.release()
    except ConversationEffectSourceChanged:
        outcome = 'source_fenced'
    except ConversationEffectFenced:
        outcome = 'account_fenced'
    except RefreshError as error:
        outcome = error.code
    except Exception as error:
        logger.warning('event=ai_profile_after_deletion outcome=error exc=%s', type(error).__name__)
        outcome = 'error'
    if outcome in _RETRY_AFTER_DELETION and attempt < MAX_ATTEMPTS_AFTER_DELETION:
        _after_deletion.schedule((uid, attempt + 1), quiet)
    logger.info('event=ai_profile_after_deletion outcome=%s attempt=%d', outcome, attempt)
    return outcome


_after_deletion = DeferredDeleter(_start_after_deletion, name='ai-profile-after-deletion')
