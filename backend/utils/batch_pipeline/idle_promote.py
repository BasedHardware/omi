"""Day-45 leader pass. Each stream has its own bounded discovery cursor."""

import logging
import time

from prometheus_client import Counter
from config.batch_idle_backlog import PROMOTE_AGE, promotion_reason
from database.batch_idle_backlog import candidates
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from utils.batch_pipeline.input_retention import staged_enqueue
from utils.batch_pipeline.scheduler import Scheduler

PROMOTED = Counter('omi_batch_idle_backlog_promoted_total', 'Committed idle retention promotions', ['reason'])
CHURN = Counter('omi_batch_idle_backlog_churn_skipped_total', 'Held idle work observed at its release limit')
WAITING = Counter('omi_batch_idle_backlog_clock_wait_total', 'Invalid clock observations retained until rollover')


logger = logging.getLogger(__name__)
CHECKPOINT = 'idle_retention_scan_v1'


def promote_page(store, now, metrics):
    previous = store.run(lambda tx: tx.get('control', CHECKPOINT))
    cursors = dict(previous.get('positions', {}))
    seen = set()
    oldest = 0.0
    scanned = 0
    scan_complete = True
    for backlog in (False, True):
        for field, limit in (('audio_staged_at', 18), ('enqueued_at', 18), ('idle_clock_check_at', 9), ('__name__', 5)):
            key = f'{int(backlog)}_{field}'
            cutoff = now if field == 'idle_clock_check_at' else now - PROMOTE_AGE
            try:
                heads = []
                if field in ('audio_staged_at', 'enqueued_at'):
                    # Keep the oldest indexed row visible while the repair cursor advances.
                    heads = candidates(store, backlog, field, now, None, 1)
                    limit -= 1
                rows = candidates(store, backlog, field, cutoff, cursors.get(key), limit)
            except Exception as error:
                # Retry this stream from its last checkpoint while the other streams advance.
                logger.warning('event=idle_backlog_discovery_failed stream=%s error=%s', key, type(error).__name__)
                scan_complete = False
                continue
            scanned += len(heads) + len(rows)
            for sid, _ in (*heads, *rows):
                if sid in seen:
                    continue
                seen.add(sid)

                def promote(tx):
                    job = tx.get('jobs', sid)
                    if job.get('state') != 'allowance_held' and not (
                        job.get('state') == 'ready' and job.get('priority') == 3 and job.get('idle_backlog')
                    ):
                        return None, 0.0
                    age = max(0.0, now - (staged_enqueue(job) or now))
                    reason = promotion_reason(job, now)
                    if not reason:
                        return None, age
                    if reason == 'waiting_for_month':
                        return reason, age
                    return (reason if Scheduler.promote_backlog_in_transaction(tx, job, now) else None), age

                try:
                    reason, age = store.run(promote)
                except BatchPrivacyBlocked:
                    continue
                except Exception as error:
                    # Revisit on wrap. One contended job must not pin the rest of the page.
                    logger.warning('event=idle_backlog_candidate_failed stream=%s error=%s', key, type(error).__name__)
                    scan_complete = False
                    continue
                oldest = max(oldest, age)
                if reason == 'waiting_for_month':
                    WAITING.inc()
                elif reason:
                    PROMOTED.labels(reason).inc()
            if len(rows) == limit:
                cursors[key] = [rows[-1][1], rows[-1][0]]
            else:
                cursors.pop(key, None)
    if cursors != previous.get('positions', {}):

        def checkpoint(tx):
            # A former leader must never rewind a later generation, even across EOF.
            if tx.get('control', CHECKPOINT) == previous:
                tx.put('control', CHECKPOINT, dict(generation=previous.get('generation', 0) + 1, positions=cursors))

        store.run(checkpoint)
    if metrics and (scan_complete or oldest >= 50 * 86400):
        metrics.held_age.labels('idle_backlog').set(oldest)
        metrics.idle_age_expires = time.monotonic() + 1200
    logger.info('event=idle_backlog_promote rows_scanned=%s', scanned)
