"""Recorded-audio sync on the default stack: production's sync-job dispatch, run locally.

The app uploads recordings it stored offline to ``POST /v2/sync-local-files``.
The router classifies each batch: recent recordings from a known device are the
fresh lane, anything older than six hours (or with an untrusted clock) is the
backfill lane. Production queues both as Cloud Tasks (``SYNC_DISPATCH_MODE=cloud_tasks``,
queues ``sync-jobs-fresh`` and ``sync-backfill-fresh``) and runs them on
``/v2/sync-jobs/run``.

The default stack left the mode at its code default, ``inline``. Fresh uploads
then ran inside the request, but the backfill lane fails closed by design when
it cannot be queued (``sync_backfill_dispatch_unavailable``, 503 ``backfill_capacity``),
so a phone that had been offline for a few hours could never sync those
recordings. This module gives the default stack production's dispatch through
the task queue it already runs for conversation finalization
(``dev_harness.local_finalize``): both lanes are queued and delivered to the
backend's own ``/v2/sync-jobs/run``, where production sends backfill to a separate
service. The worker route keeps its token check, and the local queue lets this
stack's worker run backfill deliveries (``local_task_queue._accept_backfill_deliveries``).

Only the dispatch wiring is production's. The default stack's other sync
settings stay at their code defaults; the prod-parity profile takes all of them.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .config import HarnessConfig

HANDLER_ROUTE = "/v2/sync-jobs/run"
# Production's backend-sync values (backend/deploy/ops/prod.yaml); test_local_sync checks them.
FRESH_QUEUE = "sync-jobs-fresh"
BACKFILL_QUEUE = "sync-backfill-fresh"
# Playback: /v1/sync/audio/{id}/urls enqueues the conversation's playable artifact build as a Cloud
# Task. Without a queue and handler the enqueue fails ("task env vars are incomplete"), every /urls
# poll answers "pending" forever, and the app never shows the player. Production sets these live-only
# (backend/deploy/ops/live_only.yaml); the queue's settings are local_task_queue._QUEUES_OUTSIDE_OPS.
AUDIO_MERGE_ROUTE = "/v2/audio-merge-jobs/run"
AUDIO_MERGE_QUEUE = "audio-merge"


def handler_url(cfg: "HarnessConfig") -> str:
    return f"{cfg.backend_url}{HANDLER_ROUTE}"


def audio_merge_handler_url(cfg: "HarnessConfig") -> str:
    return f"{cfg.backend_url}{AUDIO_MERGE_ROUTE}"


def backend_overrides(cfg: "HarnessConfig") -> dict[str, str]:
    from . import local_finalize

    handler = handler_url(cfg)
    return {
        "SYNC_DISPATCH_MODE": "cloud_tasks",
        "SYNC_TASKS_QUEUE": FRESH_QUEUE,
        "SYNC_TASKS_HANDLER_URL": handler,
        # One local identity enqueues and verifies, as production gives both the same account.
        "SYNC_TASKS_INVOKER_SA": local_finalize.invoker_sa(cfg),
        # The worker's budget is the queue's, so a job never dead-letters while the queue would still retry.
        "SYNC_TASKS_MAX_ATTEMPTS": str(local_finalize.queue_max_attempts(cfg, FRESH_QUEUE)),
        "SYNC_BACKFILL_ROUTING_ENABLED": "true",
        "SYNC_BACKFILL_TASKS_QUEUE": BACKFILL_QUEUE,
        # One backend process serves both lanes here.
        "SYNC_BACKFILL_TASKS_HANDLER_URL": handler,
        # Playback artifacts; the handler verifies the same invoker as the sync worker.
        "AUDIO_MERGE_TASKS_QUEUE": AUDIO_MERGE_QUEUE,
        "AUDIO_MERGE_HANDLER_URL": audio_merge_handler_url(cfg),
    }


def status_line(cfg: "HarnessConfig") -> str:
    return (
        f"sync: task-queue delivers {FRESH_QUEUE} and {BACKFILL_QUEUE} (recordings older than six hours) "
        f"to {handler_url(cfg)}; {AUDIO_MERGE_QUEUE} (playback audio) to {audio_merge_handler_url(cfg)}"
    )
