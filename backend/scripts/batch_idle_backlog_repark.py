#!/usr/bin/env python3
# LIFECYCLE: permanent
"""Bounded rollback page and legacy capture census. Default is read-only."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config.policy.kill_switches import kill_switch
from database import batch_idle_backlog, batch_pipeline_allowance_hold as holds
from database.batch_pipeline_store import FirestoreStore
from utils.batch_pipeline.scheduler import unlink_ready_in_transaction


def repark(tx, sid, now):
    job = tx.get('jobs', sid)
    if job.get('priority') != 3 or job.get('state') != 'ready' or not job.get('idle_backlog'):
        return False
    if not unlink_ready_in_transaction(tx, job):
        return False
    job.update(
        priority=job['admitted_priority'], state='retry', compute_decision=dict(outcome='held', reason=holds.EXHAUSTED)
    )
    job.pop('idle_backlog')
    if not holds.park(tx, job, now):
        raise ValueError('rollback parking refused')
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', choices=['prod', 'dev'], required=True)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--day45-census', choices=['held', 'backlog'], help='count one clock-independent audit page')
    parser.add_argument('--after', help='resume the census after the previous document ID')
    args = parser.parse_args()
    if args.apply and args.day45_census:
        parser.error('the day-45 census is read-only')
    if args.stage == 'prod' and os.getenv('GCP_AGENT_TIER') != ('prod-operator' if args.apply else 'ro-prod'):
        parser.error('production identity does not match operation')
    if args.apply and kill_switch('BATCH_ALLOWANCE_IDLE_BACKLOG_ENABLED', log=False):
        parser.error('set the idle release and pull switch off before rollback')
    os.environ['OMI_ENV_STAGE'] = args.stage
    store = FirestoreStore(f'batch_pipeline_{args.stage}')
    if args.day45_census:
        from collections import Counter
        from config.batch_idle_backlog import promotion_reason

        now = time.time()
        cursor = (None, args.after) if args.after else None
        batch = batch_idle_backlog.candidates(store, args.day45_census == 'backlog', '__name__', now, cursor, 100)
        counts = Counter()
        for sid, _ in batch:
            job = store.run(lambda tx: tx.get('jobs', sid))
            reason = promotion_reason(job, now)
            if reason and (
                job.get('state') == 'allowance_held' or (job.get('state') == 'ready' and job.get('priority') == 3)
            ):
                counts[reason] += 1
        print(
            json.dumps(
                dict(rows_scanned=len(batch), reasons=counts, next_after=batch[-1][0] if len(batch) == 100 else None)
            )
        )
        return
    ids = batch_idle_backlog.rollback_page(store, 100)
    legacy = batch_idle_backlog.legacy_stock(store, datetime(2026, 12, 1, tzinfo=timezone.utc).timestamp())
    now = time.time()
    changed = sum(store.run(lambda tx: repark(tx, sid, now)) for sid in ids) if args.apply else 0
    print(json.dumps(dict(rows_scanned=len(ids), reparked=changed, pre_december_held=legacy)))


if __name__ == '__main__':
    main()
