"""Read-only shadow of the settle proof on strict-path uploads (SCA-5807).

While both handoff switches stay off in production, nothing settles, so the
proof's real covered share and its v1/v2 disagreement are unknown. For a uid
cohort (``RECORD_WAL_SETTLE_SHADOW_PERCENT``, default 0) this runs the v2 proof
on uploads the strict path refused for a closed record whose units have all
committed, and counts outcomes. It writes nothing and changes no answer.

Bounds: percent 0 returns before any fetch or decode; one shadow per process at
a time (a busy slot skips and counts ``..._skipped_total``); decode, features
and record reads share one budget (``record_wal_settle.READ_MAX_BYTES`` /
``READ_MAX_OBJECTS``, ``DEADLINE_SECONDS`` of wall clock) per upload, and running
out counts as ``check_failed``.
"""

from __future__ import annotations

import hashlib
import logging
import threading
import time

from config.record_wal_settle_shadow import settle_shadow_percent
from utils.batch_pipeline import record_wal_metrics as metrics
from utils.batch_pipeline import record_wal_settle
from utils.executors import run_blocking, sync_executor

logger = logging.getLogger(__name__)

# The shadow holds a refused upload's 503 while it runs: keep its wall clock short.
DEADLINE_SECONDS = 10.0
_slot = threading.BoundedSemaphore(1)


def selected(uid: str) -> bool:
    percent = settle_shadow_percent()
    if not percent:
        return False
    return int.from_bytes(hashlib.sha256(uid.encode()).digest()[:8], 'big') % 100 < percent


def eligible(row: dict, jobs: list[dict]) -> bool:
    return bool(jobs) and bool(row.get('record_audio_closed')) and all(job.get('state') == 'committed' for job in jobs)


def _check(paths, jobs, store, budget):
    from utils.batch_pipeline.artifact_policy import artifacts_for
    from utils.batch_pipeline.capture_decode import decode_units

    return record_wal_settle.envelope_coverage(decode_units(paths), jobs, artifacts_for(store), budget)


async def observe(*, uid: str, row: dict, paths, jobs: list[dict], store) -> str | None:
    """Count one shadow verdict; returns the v2 outcome (None when not run). Never raises."""
    if not selected(uid) or not eligible(row, jobs):
        return None
    if not _slot.acquire(blocking=False):
        metrics.settle_shadow_skipped.inc()
        return None
    started = time.monotonic()
    budget = record_wal_settle.read_budget(DEADLINE_SECONDS)
    try:
        verdict = await run_blocking(sync_executor, _check, paths, jobs, store, budget)
        v1, v2 = verdict.level_outcome, verdict.outcome
    except Exception as error:
        logger.info('event=record_wal_settle_shadow outcome=check_failed exception_type=%s', type(error).__name__)
        v1 = v2 = 'check_failed'
    finally:
        _slot.release()
        metrics.settle_shadow_fetch_bytes.inc(budget.received_bytes)
        metrics.settle_shadow_seconds.inc(time.monotonic() - started)
    metrics.settle_shadow.labels(v1, v2).inc()
    logger.info('event=record_wal_settle_shadow v1=%s v2=%s', v1, v2)
    return v2
