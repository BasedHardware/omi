#!/usr/bin/env python3
# LIFECYCLE: permanent
"""Bounded rollback page and legacy capture census. Default is read-only."""

import argparse
from collections import Counter
import fcntl
import math
import tempfile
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


def age_buckets(job, as_of):
    def valid(value):
        return type(value) in (float, int) and math.isfinite(value) and 0 < value <= as_of

    staged = job.get('audio_staged_at')
    enqueued = job.get('enqueued_at')
    clock = staged if valid(staged) else enqueued
    if valid(clock):
        days = int((as_of - clock) // 86400)
        bucket = '<45' if days < 45 else str(days) if days < 60 else '60+'
        yield ('staged' if valid(staged) else 'enqueue_proxy') + '_days_' + bucket
    else:
        yield 'unknown_staging_age'
    if not valid(staged) and not valid(enqueued) and not valid(job.get('idle_clock_check_at')):
        yield 'no_usable_age_or_repair_clock'
    if not valid(staged) and ('invalid_capture_at' in job or not valid(job.get('capture_at'))):
        yield 'no_valid_explicit_stage_or_capture'


def census_page(store, leg, path, now):
    # Keep document cursors on the operator host. Commit totals and cursor together.
    with open(str(path) + '.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = json.loads(path.read_text()) if path.exists() else dict(namespace=store.namespace, as_of=now, legs={})
        if data['namespace'] != store.namespace:
            raise ValueError('checkpoint belongs to a different namespace')
        day = datetime.fromtimestamp(now, timezone.utc).date().isoformat()
        if data.get('day') != day:
            data.update(day=day, pages=0)
        progress = data['legs'].setdefault(leg, dict(done=False, after=None, totals={}))
        scanned = 0
        if not progress['done'] and data['pages'] < 20000:
            after = (None, progress['after']) if progress['after'] else None
            rows = batch_idle_backlog.candidates(store, leg == 'backlog', '__name__', now, after, 100, census=True)
            scanned = len(rows)
            counts = Counter(progress['totals'])
            for _, job in rows:
                counts.update(age_buckets(job, data['as_of']))
            progress.update(done=scanned < 100, after=rows[-1][0] if rows else None, totals=dict(counts))
            data['pages'] += 1
            with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as saved:
                json.dump(data, saved)
                saved.flush()
                os.fsync(saved.fileno())
            os.replace(saved.name, path)
        return dict(
            as_of=data['as_of'],
            leg=leg,
            rows_scanned=scanned,
            pages_today=data['pages'],
            day_limit=data['pages'] >= 20000,
            done=progress['done'],
            totals=progress['totals'],
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', choices=['prod', 'dev'], required=True)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--day45-census', choices=['held', 'backlog'], help='count one clock-independent audit page')
    parser.add_argument('--checkpoint', type=Path, help='private local census checkpoint shared by both legs')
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
        if args.checkpoint is None:
            parser.error('--day45-census requires --checkpoint')
        print(json.dumps(census_page(store, args.day45_census, args.checkpoint, time.time())))
        return
    ids = batch_idle_backlog.rollback_page(store, 100)
    legacy = batch_idle_backlog.legacy_stock(store, datetime(2026, 12, 1, tzinfo=timezone.utc).timestamp())
    now = time.time()
    changed = sum(store.run(lambda tx: repark(tx, sid, now)) for sid in ids) if args.apply else 0
    print(json.dumps(dict(rows_scanned=len(ids), reparked=changed, pre_december_held=legacy)))


if __name__ == '__main__':
    main()
