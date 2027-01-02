"""Phase budgets and stale-owner discovery helpers for the v3 recovery sweep."""

import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone
from functools import lru_cache, partial

from config.conversations_v3 import multipart_transcript_reclamation_enabled
from database import conversations_v3 as store
from database import conversations_v3_manual_cuts as cuts_db
from database import transcript_part_retirement
from database._client import get_data_plane_firestore_client
from database.redis_connection import create_bounded_redis_client
from utils.conversations.v3 import metrics, quiet_late
from utils.executors import db_executor, run_blocking
from utils.observability.fallback import record_fallback
from utils.sync.stage import redis_key

logger = logging.getLogger(__name__)

# A phase that only creates Cloud Tasks stops after this many owners in a row fail, so that an outage
# cannot spend the sweep's deadline before the phases that do not need the queue.
WAKE_FAILURE_LIMIT = 3

# 525s including client setup. The route reserves another 30s for planned backfills, leaving
# 45s for authentication, scheduling and the response under the 600s POST / Scheduler deadline.
CLIENT_SECONDS = 15
BACKFILL_SECONDS = 30
PHASE_SECONDS = {
    'stale_owners': 240,
    'processing': 90,
    'audio_purges': 60,
    'transcript_parts': 45,
    'memory': 75,
    'end_drafts': 15,  # Only the dedicated parts job (120s deadline).
}
# Stop between rows while there is still time for one in-flight call and the resume hint.
STALE_WORK_SECONDS = 210
# At 30-minute intervals, each marker gets five or six chances in the priority window.
RECENT_AGE = timedelta(hours=3)
MAX_PENDING_AGE = quiet_late.SWEEP_MAX_AGE
# One wave on the builder queue (256 concurrent, 40/s in deploy/ops/prod.yaml).
# Reserve half for owed summaries, and a quarter of the builder half for older recordings.
OWNER_LIMIT = 256
STALE_OWNER_LIMIT = OWNER_LIMIT // 2
RECENT_OWNER_LIMIT = STALE_OWNER_LIMIT * 3 // 4
PROBE_ROWS = 64
STALE_ROWS = 512  # includes the probe
OLDER_RESERVE = 128
PROCESSING_ROWS = 256
PROCESSING_WORK_SECONDS = 65
PROCESSING_CURSOR_KEY = 'v3:sweep:processing'
RECENT_CURSOR_KEY = 'v3:sweep:recent'
STALE_CURSOR_KEY = 'v3:sweep:stale'


def failure(phase, error):
    """Count one failed owner, row or phase; returns 1 for the caller's total."""
    metrics.safe_metric(lambda: metrics.SWEEP_STEPS.labels(phase, 'failed').inc())
    logger.warning('event=v3_sweep phase=%s outcome=failed exception_type=%s', phase, type(error).__name__)
    return 1


def stopped(phase):
    metrics.safe_metric(lambda: metrics.SWEEP_STEPS.labels(phase, 'stopped').inc())
    logger.error('event=v3_sweep phase=%s outcome=stopped', phase)


def paused(phase):
    """A phase that is switched off owes its work to a later sweep; it neither finished nor failed."""
    metrics.safe_metric(lambda: metrics.SWEEP_STEPS.labels(phase, 'paused').inc())
    logger.info('event=v3_sweep phase=%s outcome=paused', phase)


async def run_phase(phase, run):
    """Return the failure count even when this phase runs out of time."""
    try:
        # Cancellation stops the coordinator before it can schedule another page or wake.
        # An RPC already in the executor may still finish under its own deadline.
        async with asyncio.timeout(PHASE_SECONDS[phase]):
            failures = await run()
    except Exception as error:
        return failure(phase, error)
    metrics.safe_metric(lambda: metrics.SWEEP_STEPS.labels(phase, 'finished').inc())
    return failures or 0


class SweepIncomplete(RuntimeError):
    """Failed work stays owed for the next sweep."""


async def open_client(get_client):
    try:
        async with asyncio.timeout(CLIENT_SECONDS):
            return await run_blocking(db_executor, get_client)
    except Exception as error:
        failure('client', error)
        raise SweepIncomplete('v3 sweep could not open the store') from error


async def _sweep_transcript_parts(now, *, firestore_client=None, raise_on_error=False):
    if not multipart_transcript_reclamation_enabled():
        if raise_on_error:
            raise SweepIncomplete('transcript part reclamation is disabled')
        return
    # run_phase expects a failure count, so discard the number of retired parts.
    await run_blocking(
        db_executor,
        transcript_part_retirement.sweep_due_parts,
        now,
        firestore_client=firestore_client,
        raise_on_error=raise_on_error,
    )


async def retire_parts(now):
    """The full sweep treats retirement as best effort."""
    try:
        await _sweep_transcript_parts(now)
    except Exception as error:
        logger.warning('event=v3_transcript_retirement outcome=retry exception_type=%s', type(error).__name__)


async def _expire_end_drafts(now, client):
    failures = await run_blocking(db_executor, cuts_db.expire_tails, now, firestore_client=client)
    if failures:
        raise SweepIncomplete(f'{failures} End drafts could not be cleared')


async def sweep_transcript_parts():
    client = await open_client(get_data_plane_firestore_client)
    now = datetime.now(timezone.utc)
    run = partial(_sweep_transcript_parts, now, firestore_client=client, raise_on_error=True)
    parts_failed = await run_phase('transcript_parts', run)
    # This job runs even while full recovery is paused. Record draft failures separately
    # and leave the HTTP result specific to transcript reclamation.
    await run_phase('end_drafts', partial(_expire_end_drafts, now, client))
    if parts_failed:
        raise SweepIncomplete('transcript part sweep failed')


@lru_cache(maxsize=1)
def _sweep_redis():
    return create_bounded_redis_client(1.0)


def stale_position(client, key):
    """A lost hint repeats work from the head. Only the pending markers determine what is owed."""
    try:
        raw = _sweep_redis().get(redis_key(key))
        if raw:
            if key == PROCESSING_CURSOR_KEY:
                return [client.document(json.loads(raw))]
            cutoff, since, path = json.loads(raw)
            return datetime.fromisoformat(cutoff), (datetime.fromisoformat(since), client.document(path))
    except Exception:
        record_fallback(
            component='conversations_v3',
            from_mode='sweep_cursor',
            to_mode='sweep_head',
            reason='unavailable',
            outcome='recovered',
            log=logger,
        )
    return None


def save_stale_position(key, cutoff, doc):
    name_only = key == PROCESSING_CURSOR_KEY
    key = redis_key(key)
    if doc is None:
        _sweep_redis().delete(key)
        return
    if name_only:
        _sweep_redis().set(key, json.dumps(doc.reference.path), ex=3600)
        return
    since = doc.to_dict()['v3_pending_since']
    _sweep_redis().set(key, json.dumps([cutoff.isoformat(), since.isoformat(), doc.reference.path]), ex=3600)


def held_recordings(uid):
    try:
        return store.size_quarantined(uid)
    except Exception as error:
        # One unreadable lease must not stop the sweep: treat the owner as not quarantined and wake it.
        logger.warning('event=v3_size_quarantine_read outcome=error exception_type=%s', type(error).__name__)
        record_fallback(
            component='conversations_v3',
            from_mode='size_quarantine_filter',
            to_mode='unfiltered_wake',
            reason='unavailable',
            outcome='recovered',
            log=logger,
        )
        return frozenset()
