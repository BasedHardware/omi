"""Why a conversation cannot yield a durable memory, or None to extract.

``skip_reason`` is pure: no IO, no environment read beyond the kill switch, no
mutation. ``skip`` reads the owner's MCP/Chat activity markers
(``OMI_MEMORY_L1_ACTIVE_ONLY_ENABLED``): an owner who uses neither reads no new
memories, so a non-curated row is skipped as ``inactive_owner``. A recording from the
owner's first day is exempt, because a new owner has had no time to use either.
The account's sign-up time is read only when the row would otherwise be dropped for
short owner speech or an inactive owner.

The verdicts mirror the deterministic noise decision the Home row contract
already makes (``utils.conversations.home_step``):
a server minimum, a media/noise content kind, or content the relevance rules
settled as content-free. The presentation-only parts of that contract
(processing age, stand-in titles) are not repeated here.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from datetime import datetime
from functools import lru_cache
from typing import Any

from firebase_admin import auth
from prometheus_client import Counter
from utils.observability.reasons import MemoryL1Reason, ReasonFamily, reason_label

from config.on_demand_gates import CHAT, MCP, memory_l1_active_only_enabled
from config.memory_l1_admission import (
    L1_FIRST_DAY_MIN_OWNER_WORDS,
    L1_FIRST_DAY_SECONDS,
    L1_MIN_OWNER_WORDS,
    memory_source_guard_enabled,
    noise_skip_enabled,
)
from database.sync_capture_clock import account_created_at
from utils.conversations.admission import excluded_by_r20261026_02
from utils.conversations.minimum_derived import is_server_minimum
from utils.conversations.owner_attribution import speaker_role_projection
from utils.conversations.relevance_rules import transcript_word_count
from utils.feature_activity import recently_active
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

NOISE = 'noise'
SHORT_OWNER_SPEECH = 'short_owner_speech'
VOICE_WORK = 'voice_work'
INACTIVE_OWNER = 'inactive_owner'

SKIPPED = Counter(
    'omi_memory_l1_skipped_total',
    'L1 memory extraction skipped before the model call',
    ['reason'],
)

# A user action protects the row: never skip a conversation the owner kept.
_CURATED_FIELDS = ('sync_relevance_user_kept', 'has_photos', 'photos', 'user_title', 'starred', 'folder_user_set')


def _field(row: Any, name: str, default: Any = None) -> Any:
    return row.get(name, default) if isinstance(row, Mapping) else getattr(row, name, default)


def _value(value: Any) -> Any:
    return getattr(value, 'value', value)


def _curated(conversation: Any) -> bool:
    return any(bool(_field(conversation, name)) for name in _CURATED_FIELDS)


def _text(row: Any) -> str:
    return str(_field(row, 'text', '') or '')


def total_word_count(segments: Sequence[Any] | None) -> int:
    return sum(transcript_word_count(_text(row)) for row in segments or ())


def owner_word_count(segments: Sequence[Any] | None) -> int | None:
    """Words the owner spoke, or None when no owner is positively identified.

    None is unknown, never zero: a transcript without owner evidence must not be
    read as "the owner said nothing".
    """
    rows = list(segments or ())
    if not rows:
        return 0
    roles = speaker_role_projection(rows)
    if roles is None:
        return None
    total = 0
    identified = False
    for row in rows:
        if roles.for_segment(row).role != 'primary_user':
            continue
        identified = True
        total += transcript_word_count(_text(row))
    return total if identified else None


def skip_reason(conversation: Any, *, min_owner_words: int = L1_MIN_OWNER_WORDS) -> str | None:
    """The reason to skip this conversation's L1 call, or None to extract."""
    curated = _curated(conversation)
    # R-20261026-02 is a privacy gate with its own kill switch: EPISODE_COMPOSER_REUSE never reopens it.
    if excluded_by_r20261026_02(conversation) and not curated:
        return NOISE
    if curated:
        return None
    # Dictation to an agent or a design spec is the owner's work, not a fact about the owner.
    if memory_source_guard_enabled() and _field(conversation, 'kind') == 'voice_work':
        return VOICE_WORK
    if not noise_skip_enabled():
        return None
    if is_server_minimum(conversation):
        return NOISE
    if _value(_field(conversation, 'content_kind')) in ('media', 'noise'):
        return NOISE
    if _value(_field(conversation, 'source')) == 'external_integration':
        # Imported text has no owner speech to measure; its own admission runs
        # on the external path.
        return None
    segments = _field(conversation, 'transcript_segments')
    words = owner_word_count(segments)
    if words is None:
        # The owner cannot have spoken more than the whole transcript, so a
        # short total is a sound upper bound even without owner attribution.
        words = total_word_count(segments)
    if words < min_owner_words:
        return SHORT_OWNER_SPEECH
    return None


@lru_cache(maxsize=4096)
def _signed_up_at(uid: str) -> float:
    """The sign-up time never changes. A failed read is not cached."""
    return account_created_at(uid)


def _first_day(uid: str, conversation: Any, *, unreadable: bool = False) -> bool:
    """Whether the conversation was recorded within a day of the account's sign-up.

    ``unreadable`` is the answer when the read fails. An account that is gone or has no
    sign-up time stays that way, so it is never first-day.
    """
    recorded_at = _field(conversation, 'started_at') or _field(conversation, 'created_at')
    if not isinstance(recorded_at, datetime):
        return False
    try:
        age = recorded_at.timestamp() - _signed_up_at(uid)
    except Exception as error:
        admit = unreadable and not isinstance(error, (auth.UserNotFoundError, ValueError))
        record_fallback(
            component='conversation_finalization',
            from_mode='first_day_floor',
            to_mode='admit' if admit else 'normal_floor',
            reason='other',
            outcome='degraded',
            log=logger,
        )
        return admit
    return 0 <= age < L1_FIRST_DAY_SECONDS


def _first_day_recording(uid: str, conversation: Any) -> bool:
    """A first-day recording, not imported text. A skip is never retried, so a failed account read admits."""
    if _field(conversation, 'imported') or _value(_field(conversation, 'source')) == 'external_integration':
        return False
    return _first_day(uid, conversation, unreadable=True)


def _inactive_owner(uid: str, conversation: Any) -> bool:
    """An owner with no hosted-MCP or Chat use in 14 days reads no new memories; a kept row still extracts."""
    return memory_l1_active_only_enabled() and not _curated(conversation) and not recently_active(uid, (MCP, CHAT))


def skip(uid: str, conversation: Any) -> bool:
    """Count, log and report whether this conversation's L1 call must be skipped."""
    reason = skip_reason(conversation)
    if reason == SHORT_OWNER_SPEECH and _first_day(uid, conversation):
        reason = skip_reason(conversation, min_owner_words=L1_FIRST_DAY_MIN_OWNER_WORDS)
    if reason is None and _inactive_owner(uid, conversation) and not _first_day_recording(uid, conversation):
        reason = INACTIVE_OWNER
    if reason is None:
        return False
    SKIPPED.labels(reason=reason_label(ReasonFamily.MEMORY_L1, reason, MemoryL1Reason)).inc()
    logger.info(
        'memory extraction skipped: reason=%s uid=%s conv=%s',
        reason,
        uid,
        _field(conversation, 'id'),
    )
    return True
