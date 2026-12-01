#!/usr/bin/env python3
# LIFECYCLE: one-time
"""Re-park allowance-released batch units that admission has not authorized (SCA-6157).

Dry-run is the default: it walks owner metadata, writes nothing and prints counts
only (owners, rows scanned, candidates by state). Apply needs prod-operator and
the explicit confirmation flag; it checkpoints after each completed owner page and
never checkpoints a page that failed. Run one driver process only.
"""

import argparse
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextvars import copy_context
import json
import logging
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from google.cloud import firestore

from database.batch_pipeline_allowance_migration import RowRateLimiter
from database.batch_pipeline_store import FirestoreStore
from scripts.batch_pipeline_allowance_migration import error_report
from utils.batch_pipeline.allowance_repark import (
    KEY,
    OWNER_PAGE,
    Report,
    Reparker,
    firestore_owner_page,
    firestore_rows,
    require_enabled,
    unlimited_allowance,
)


def run_page(reparker: Reparker, owners, now: float, concurrency: int) -> Report:
    report = Report()
    if concurrency == 1:
        for owner_key, owner_id in owners:
            report.merge(reparker.owner(owner_key, owner_id, now))
        return report
    # One task per owner: no two transactions in this process write the same hold document.
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        pending = {pool.submit(copy_context().run, reparker.owner, key, uid, now) for key, uid in owners}
        try:
            while pending:
                done, pending = wait(pending, return_when=FIRST_COMPLETED)
                for future in done:
                    report.merge(future.result())
        except BaseException:
            reparker.stopped.set()
            wait(pending)  # Committing work cannot be cancelled safely; drain it first.
            raise
    return report


def checkpoint(store, expected: dict, after: str | None, complete: bool, now: float) -> None:
    progress = store.client.collection(f'{store.namespace}_migrations').document(KEY)

    @firestore.transactional
    def write(transaction):
        current = progress.get(transaction=transaction).to_dict() or {}
        if current != expected:
            raise RuntimeError('re-park checkpoint changed; resume durable progress')
        transaction.set(progress, {'after': None if complete else after, 'complete': complete, 'updated_at': now})

    write(store.client.transaction())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', choices=('prod', 'dev'), required=True)
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--confirm-approved-repark', action='store_true')
    parser.add_argument('--max-owner-pages', type=int, default=1, help=f'owner pages of {OWNER_PAGE} (1..1000)')
    parser.add_argument('--concurrency', type=int, default=1, help='concurrent owners, 1..16')
    parser.add_argument('--max-rows-per-second', type=float, help='shared transaction-attempt rate, including retries')
    args = parser.parse_args()
    if args.apply and (args.dry_run or not args.confirm_approved_repark):
        parser.error('apply requires --confirm-approved-repark and cannot combine with --dry-run')
    if not 1 <= args.max_owner_pages <= 1000:
        parser.error('max-owner-pages must be 1..1000')
    if not 1 <= args.concurrency <= 16:
        parser.error('concurrency must be 1..16')
    try:
        limiter = RowRateLimiter(args.max_rows_per_second)
    except ValueError as error:
        parser.error(str(error))
    allowed = {'prod-operator'} if args.apply else {'ro-prod', 'prod-operator'}
    if args.stage == 'prod' and (os.getenv('FIRESTORE_EMULATOR_HOST') or os.getenv('GCP_AGENT_TIER') not in allowed):
        parser.error('wrong identity for production operation')
    logging.disable(logging.CRITICAL)
    os.environ['OMI_ENV_STAGE'] = args.stage
    require_enabled()
    store = FirestoreStore(f'batch_pipeline_{args.stage}')
    reparker = Reparker(store, firestore_rows(store), unlimited_allowance, apply=args.apply, limiter=limiter)
    progress = store.client.collection(f'{store.namespace}_migrations').document(KEY)
    expected = (progress.get().to_dict() or {}) if args.apply else {}
    after = expected.get('after') if args.apply else None
    total = Report()
    for _ in range(args.max_owner_pages):
        now = time.time()
        owners = firestore_owner_page(store, after)
        report = run_page(reparker, owners, now, args.concurrency)
        total.merge(report)
        complete = len(owners) < OWNER_PAGE
        after = owners[-1][0] if owners else after
        if args.apply:
            checkpoint(store, expected, after, complete, now)
            expected = {'after': None if complete else after, 'complete': complete, 'updated_at': now}
        print(json.dumps({**report.as_dict(), 'complete': complete, 'mode': 'apply' if args.apply else 'dry_run'}))
        sys.stdout.flush()
        if complete:
            break
    print(json.dumps({'total': total.as_dict(), 'mode': 'apply' if args.apply else 'dry_run'}), flush=True)


def run() -> int:
    try:
        main()
    except Exception as error:
        print(json.dumps(error_report(error)), flush=True)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(run())
