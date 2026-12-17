"""Retire ready FIFO heads whose conversation the owner deleted (SCA-9622).

A pull parks a privacy-refused head and rotates past it. Nothing removed a deleted
conversation's ready head, so every unit queued behind it waited forever (2026-12-17:
8 cloud-sync-on owners, about 11k units, up to 16.7 days). A pull now notes such a head;
after the pull commits, each noted head is retired in its own store transaction
(``Store.retire_deleted_head``) that re-proves the refusal. The next pull then sees the
following unit as head, and that unit passes its own privacy check before any lease.

Only ``conversation_deleted`` refusals of cloud-sync-on owners are retired. Pending account
deletion, privacy holds, recording-policy refusals and sync-off owners stay parked.
"""

from __future__ import annotations

import logging
import os
from typing import Any

from database.batch_pipeline_privacy import BatchPrivacyBlocked, BatchPrivacyReason

logger = logging.getLogger(__name__)

# Kill switch: 'false' restores parking without retirement.
ENABLED_ENV = 'BATCH_DELETED_HEAD_RETIRE_ENABLED'
EVENT = 'deleted_head'
# Each retirement is one short transaction on the pull path; a pull parks few heads.
MAX_PER_PULL = 4


def enabled() -> bool:
    return os.getenv(ENABLED_ENV, 'true').strip().lower() != 'false'


def note(observations: list, error: BatchPrivacyBlocked, job: dict, queue: dict) -> None:
    """Record a refused queue head (never a spliced candidate) for retirement after commit."""
    if error.reason == BatchPrivacyReason.CONVERSATION_DELETED and job.get('segment_id') == queue.get('head'):
        observations.append((EVENT, job['segment_id']))


def retire(store: Any, observations: list, now: float, priority: Any, metrics: Any = None) -> list:
    """Retire the noted heads and return the other observations. Never raises into the pull."""
    heads = list(dict.fromkeys(value for event, value in observations if event == EVENT))
    rest = [observation for observation in observations if observation[0] != EVENT]
    if not heads or not enabled():
        return rest
    label = priority.name.lower()
    for segment_id in heads[:MAX_PER_PULL]:
        try:
            retired = store.retire_deleted_head(segment_id, now)
        except Exception as error:  # A failed retirement leaves the head parked, as before.
            logger.warning(
                'event=batch_ring_head_purge_failed reason=conversation_deleted priority=%s error=%s',
                label,
                type(error).__name__,
            )
            continue
        if not retired:
            continue  # Another worker retired it, or the head changed: nothing written.
        logger.info('event=batch_ring_head_purged reason=conversation_deleted priority=%s', label)
        if metrics is not None:
            try:
                metrics.record_head('purged_conversation_deleted', priority)
            except Exception:
                pass  # Telemetry cannot undo a committed retirement.
    return rest
