"""Bounded visibility of sync intake awaiting a same-capture live bridge.

This is independent of enrichment's quiet hold and of episode admission.
The deadline is never renewed by appends or retries; expiry is enforced by
readers as well as workers, so a lost worker cannot hide a recording forever.
"""

import logging
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any

from utils.conversations.fragment_visibility import is_user_curated, is_completed_rule_discard

logger = logging.getLogger(__name__)

FIELD = 'sync_bridge_pending'
MAX_WAIT_SECONDS = 600
# A still-``in_progress`` bridge target goes stale on the same bound the
# self-heal sweep uses to admit a live capture to recovery
# (``services/conversation_selfheal.STALE_AFTER``, 2 h): a session that has not
# written speech or any other field for that long never closed. Waiting on it
# past this bound is a stuck-target wait, so the bridge abandons and the donor
# gets a standalone summary instead of polling (SCA-6640).
STUCK_TARGET_ABANDON_SECONDS = 2 * 3600


def current_time() -> float:
    return datetime.now(timezone.utc).timestamp()


def hidden(row: Mapping[str, Any], *, now: float | None = None) -> bool:
    state = row.get(FIELD)
    if not isinstance(state, Mapping) or is_user_curated(row):
        return False
    deadline = state.get('expires_at')
    return isinstance(deadline, (float, int)) and deadline > (current_time() if now is None else now)


def hidden_from_default_detail(row: Mapping[str, Any]) -> bool:
    """Default detail reads preserve the same bridge/noise visibility as Home."""
    return hidden(row) or is_completed_rule_discard(row)


def live_finalization_owns(row: Mapping[str, Any]) -> bool:
    """Open capture or a bound processing job owns live finalization.

    A bare processing row can belong to sync's own retry; it must remain
    reprocessable rather than waiting for a durable owner that does not exist.
    """
    return bool(
        row.get('sync_live_target')
        and (
            row.get('status') == 'in_progress' or (row.get('status') == 'processing' and row.get('finalization_job_id'))
        )
    )


def target_stale(uid: str, target: Mapping[str, Any], *, now: float) -> bool:
    """Whether an open live target has provably stopped writing (dead session).

    The freshest observed clock decides: the speech clock (``last_speech_at`` /
    ``finished_at``) and the document's own ``updated_at`` write revision. A
    session still writing anything — speech or not — is never stale, and a
    silent or absent clock errs toward keeping the wait alive. Only when every
    recorded clock beats the abandon bound has the merge provably lost its
    target (SCA-6640).
    """
    from utils.conversations.lifecycle_clocks import speech_clock, utc

    clocks = [clock for clock in (speech_clock(uid, target), utc(target.get('updated_at'))) if clock]
    if not clocks:
        return False
    return max(clocks).timestamp() <= now - STUCK_TARGET_ABANDON_SECONDS


def wake_pending_donors(uid: str, target_id: str, *, client: Any = None, limit: int = 8) -> int:
    """Expedite enrichment rows parked behind a live capture that just stopped being live.

    Called after a terminal status claim on ``target_id``: donors that deferred
    on ``pending_live_bridge`` re-poll hourly once stuck, so the target's own
    finish is the prompt wake. Each expedite keeps the outbox's own fences — a
    merged, dormant, leased or already-due donor is a no-op — and only re-arms
    open obligations. Bounded to ``limit`` donors per finish; the sweep owns
    anything beyond it.
    """
    from google.cloud.firestore_v1 import FieldFilter

    from database._client import get_firestore_client
    from utils.enrichment import outbox

    resolved = client if client is not None else get_firestore_client()
    snapshots = list(
        resolved.collection('users')
        .document(uid)
        .collection('conversations')
        .where(filter=FieldFilter(f'{FIELD}.target_id', '==', target_id))
        .limit(limit)
        .stream()
    )
    woken = 0
    for snapshot in snapshots:
        if snapshot.id == target_id:
            continue
        try:
            if outbox.expedite_row(outbox.key(uid, snapshot.id), client=resolved) is not None:
                woken += 1
        except Exception as error:
            logger.warning('event=sync_bridge_pending outcome=wake_failed exception_type=%s', type(error).__name__)
    if woken:
        logger.info('event=sync_bridge_pending outcome=donors_woken count=%d', woken)
    return woken
