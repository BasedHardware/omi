"""What an upload keeps when the notes written inside its own request fail.

The request that carries a person's own provider keys writes the notes itself, because a queued
job cannot hold the keys. The uploading app has the only other copy of the transcript and sends
the same bytes until they are accepted, so a failure that repeats must end with the transcript in
the account, not with another refusal.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from database import conversation_processing_recovery
from database import conversations as conversations_db
from models.conversation_enums import ConversationStatus
from utils.conversations import lifecycle as lifecycle_service
from utils.llm.gateway_error_contract import BYOK_RATE_LIMIT_FAILURE_CLASS, byok_failure_class_of
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

# Long enough to ride out a provider's rate limit or outage, so the notes still get written.
NOTES_RETRY_WINDOW = timedelta(hours=1)
FIRST_FAILURE_FIELD = 'from_segments_notes_failed_at'


def _first_failure(row: dict[str, Any], now: datetime) -> datetime:
    stamped = (row.get('external_data') or {}).get(FIRST_FAILURE_FIELD)
    if not isinstance(stamped, datetime):
        return now
    return stamped if stamped.tzinfo else stamped.replace(tzinfo=timezone.utc)


def settle_failed_notes(uid: str, conversation_id: str, error: BaseException) -> dict[str, Any] | None:
    """Close the stored row without notes, or release it so the next upload tries the notes again.

    An account state only its owner can change (no credit, a rejected key, no eligible endpoint)
    closes at once. Anything else gets ``NOTES_RETRY_WINDOW`` from its first failure. Returns the
    closed row, or None when the caller should answer the failure and be sent the upload again.
    """
    row = conversations_db.get_conversation(uid, conversation_id)
    if not row or row.get('status') != ConversationStatus.processing:
        return None  # a delete or another writer settled it
    now = datetime.now(timezone.utc)
    first_failure = _first_failure(row, now)
    byok_class = byok_failure_class_of(error)
    owner_must_act = byok_class is not None and byok_class != BYOK_RATE_LIMIT_FAILURE_CLASS
    if (owner_must_act or now - first_failure >= NOTES_RETRY_WINDOW) and _close_without_notes(
        uid, conversation_id, row, now
    ):
        record_fallback(
            component='conversation_notes',
            from_mode='inline_notes',
            to_mode='transcript_only',
            reason='byok' if byok_class else 'other',
            outcome='degraded',
            log=logger,
        )
        return conversations_db.get_conversation(uid, conversation_id)
    lifecycle_service.rollback_processing_admission(
        uid, conversation_id, extra_updates={f'external_data.{FIRST_FAILURE_FIELD}': first_failure}
    )
    return None


def waits_for_first_open(uid: str, row: dict[str, Any]) -> bool:
    """Whether this stored row's notes wait for the person to open it.

    The finalization job refuses such a row, so no worker will finish it and a 503 would repeat for
    as long as the client resends. An older upload may have released it to in_progress: put it back.
    """
    if row.get('deferred') is not True:
        return False
    if row.get('status') == ConversationStatus.in_progress:
        return lifecycle_service.admit_processing(uid, row['id'])
    return row.get('status') == ConversationStatus.processing


def _close_without_notes(uid: str, conversation_id: str, row: dict[str, Any], now: datetime) -> bool:
    """Reuse the crash-recovery terminal: the row stays visible, gets a title from its first words
    and can be summarized again by the person."""
    admitted_at = row.get('processing_admitted_at')
    if row.get('deferred') is True:
        # The terminal leaves lazily processed rows to their own lane; this attempt was that lane.
        if not lifecycle_service.reacquire_deferred_processing(uid, conversation_id, now):
            return False
        admitted_at = now
    return conversation_processing_recovery.complete_orphan_conversation(
        uid, conversation_id, expected_admitted_at=admitted_at
    )
