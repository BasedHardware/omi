"""Retire dead ready FIFO heads so the units behind them drain (SCA-9622).

A pull parks a privacy-refused head and rotates past it. Nothing removed a dead head, so every
unit queued behind it waited forever (2026-12-17: 44 ring heads, about 21k units, up to 30.8
days). A pull now notes such a head; after the pull commits, each noted head is retired in its
own store transaction (``Store.retire_deleted_head``) that re-proves the refusal. The next pull
then sees the following unit as head, and that unit passes its own privacy check before any lease.

Two refusals retire a head (``retirable_head_reason``): a deleted conversation, and a
``batch_live_v1`` recording of an owner whose cloud sync is off now (David, 2026-12-17: erase
these heads, transcribe the units behind them). Pending account deletion, privacy holds and a
recording-policy refusal of a sync-on owner stay parked.
"""

from __future__ import annotations

import logging
from typing import Any

from database.batch_pipeline_privacy import BatchPrivacyBlocked, BatchPrivacyReason

logger = logging.getLogger(__name__)

EVENT = 'deleted_head'
# The scheduler's refusals worth a retirement transaction; the transaction decides.
NOTED = frozenset({BatchPrivacyReason.CONVERSATION_DELETED, BatchPrivacyReason.RECORDING_PRIVACY_CHANGED})
# Each retirement is one short transaction on the pull path; a pull parks few heads.
MAX_PER_PULL = 4


def note(observations: list, error: BatchPrivacyBlocked, job: dict, queue: dict) -> None:
    """Record a refused queue head (never a spliced candidate) for retirement after commit."""
    if error.reason in NOTED and job.get('segment_id') == queue.get('head'):
        observations.append((EVENT, job['segment_id']))


def retire(store: Any, observations: list, now: float, priority: Any, metrics: Any = None) -> list:
    """Retire the noted heads and return the other observations. Never raises into the pull."""
    heads = list(dict.fromkeys(value for event, value in observations if event == EVENT))
    rest = [observation for observation in observations if observation[0] != EVENT]
    if not heads:
        return rest
    label = priority.name.lower()
    for segment_id in heads[:MAX_PER_PULL]:
        try:
            reason = store.retire_deleted_head(segment_id, now)
        except Exception as error:  # A failed retirement leaves the head parked, as before.
            logger.warning(
                'event=batch_ring_head_purge_failed priority=%s error=%s',
                label,
                type(error).__name__,
            )
            continue
        if not reason:
            continue  # Another worker retired it, the head changed, or it no longer qualifies: nothing written.
        logger.info('event=batch_ring_head_purged reason=%s priority=%s', reason, label)
        if metrics is not None:
            try:
                metrics.record_head(f'purged_{reason}', priority)
            except Exception:
                pass  # Telemetry cannot undo a committed retirement.
    return rest
