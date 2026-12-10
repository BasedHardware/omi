"""Writer side of the automatic summary retry queue (SCA-6950).

A retryable summary failure arms ``users/{uid}/summary_auto_retry/{conversation_id}``
with a due clock (failure time plus a settle delay). The arm is a hint, never
authority: the sweep's claim transaction (``database.summary_auto_retry``) re-reads the
row, the attention item and the shared retry claim before any paid work. A lost arm
only means no automatic retry, which is the behaviour before this change.

This module has no dependency on the claim side, so failure writers can import it.
"""

from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping

from database._client import get_firestore_client

logger = logging.getLogger(__name__)

SUMMARY_AUTO_RETRY_ENABLED_ENV = 'SUMMARY_AUTO_RETRY_ENABLED'
SUMMARY_AUTO_RETRY_SETTLE_SECONDS_ENV = 'SUMMARY_AUTO_RETRY_SETTLE_SECONDS'

QUEUE = 'summary_auto_retry'
DUE = 'due_at'
DEFAULT_SETTLE_SECONDS = 1800

SOURCE_DEAD_LETTER = 'dead_letter'
SOURCE_V3 = 'v3'
# A summary retry is LLM-only; a failed transcription needs audio work it cannot do.
TERMINAL_V3_REASONS = frozenset({'transcription'})


def enabled() -> bool:
    """Kill switch, on unless set off. Off stops arming and the sweep."""
    return os.getenv(SUMMARY_AUTO_RETRY_ENABLED_ENV, 'true').strip().lower() not in {'false', '0', 'off', 'no'}


def settle_delay() -> timedelta:
    try:
        seconds = int(os.getenv(SUMMARY_AUTO_RETRY_SETTLE_SECONDS_ENV, '') or DEFAULT_SETTLE_SECONDS)
    except ValueError:
        seconds = DEFAULT_SETTLE_SECONDS
    return timedelta(seconds=max(0, seconds))


def payload(conversation_id: str, source: str, now: datetime, attention_item_id: str | None) -> dict[str, Any]:
    # Flat fields only: a merge keeps the sweep's attempt marker on the same document.
    return {
        'conversation_id': conversation_id,
        DUE: now + settle_delay(),
        'source': source,
        'attention_item_id': attention_item_id,
        'armed_at': now,
    }


def arm_in_transaction(
    transaction: Any,
    user_ref: Any,
    conversation_id: str,
    *,
    source: str,
    now: datetime,
    attention_item_id: str | None = None,
) -> None:
    """Blind merge in the failure transaction: no read, so call it among the writes."""
    if not enabled():
        return
    ref = user_ref.collection(QUEUE).document(conversation_id)
    transaction.set(ref, payload(conversation_id, source, now, attention_item_id), merge=True)


def v3_armable(row: Mapping[str, Any] | None, patch: Mapping[str, Any]) -> bool:
    """A v3 failure the sweep may retry: retryable, live (not backfill), not a transcription failure."""
    return bool(
        patch.get('summary_retryable')
        and patch.get('v3_process_failure_reason', (row or {}).get('v3_process_failure_reason'))
        not in TERMINAL_V3_REASONS
        and not any((row or {}).get(key) for key in ('backfilled', 'v3_backfill_process_pending'))
        and (row or {}).get('processing_tier') != 'historical'
    )


def arm_after_commit(uid: str, row: Mapping[str, Any], *, firestore_client: Any | None = None) -> bool:
    """Arm a committed v3 failure. Fail-open: the committed failure never depends on it."""
    if not enabled() or not row.get('id') or not v3_armable(row, row):
        return False
    try:
        client = firestore_client or get_firestore_client()
        ref = client.collection('users').document(uid).collection(QUEUE).document(row['id'])
        ref.set(payload(row['id'], SOURCE_V3, datetime.now(timezone.utc), None), merge=True)
        return True
    except Exception as error:  # A hint write never fails the projection that committed the failure.
        logger.warning('event=summary_auto_retry_arm outcome=failed exception_type=%s', type(error).__name__)
        return False
