#!/usr/bin/env python3
# LIFECYCLE: one-time
"""Release pre-rollover batch units re-parked on the new month's allowance (SCA-6157).

Dry-run is the default: it walks owner holds and held-row metadata, writes nothing
and prints counts only (owners, rows scanned, legacy candidates). Apply needs
prod-operator, the explicit confirmation flag and a bounded row rate; it
checkpoints after each completed owner page and never checkpoints a page that
failed. Run one driver process only, and only after the legacy-period admission
build serves on backend-integration and the provider-STT workers.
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
from config.batch_legacy_operator import OPERATOR_FIELD as LEGACY_SWITCH_FIELD
from database.batch_pipeline_legacy_period import LEGACY_ENQUEUED_BEFORE
from database.batch_pipeline_store import FirestoreStore
from scripts.batch_pipeline_allowance_migration import error_report
from utils.batch_pipeline.allowance_legacy_release import (
    KEY,
    OWNER_PAGE,
    Releaser,
    Report,
    firestore_owner_page,
    firestore_rows,
    require_enabled,
)

MAX_APPLY_ROWS_PER_SECOND = 100.0


def run_page(releaser: Releaser, owners, now: float, concurrency: int) -> Report:
    report = Report()
    if concurrency == 1:
        for owner_key, active in owners:
            report.merge(releaser.owner(owner_key, active, now))
        return report
    # One task per owner: no two transactions in this process write the same hold document.
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        pending = {pool.submit(copy_context().run, releaser.owner, key, active, now) for key, active in owners}
        try:
            while pending:
                done, pending = wait(pending, return_when=FIRST_COMPLETED)
                for future in done:
                    report.merge(future.result())
        except BaseException:
            releaser.stopped.set()
            wait(pending)  # Committing work cannot be cancelled safely; drain it first.
            raise
    return report


def checkpoint(store, expected: dict, after: str | None, complete: bool, now: float) -> None:
    progress = store.client.collection(f'{store.namespace}_migrations').document(KEY)

    @firestore.transactional
    def write(transaction):
        current = progress.get(transaction=transaction).to_dict() or {}
        if current != expected:
            raise RuntimeError('legacy release checkpoint changed; resume durable progress')
        transaction.set(progress, {'after': None if complete else after, 'complete': complete, 'updated_at': now})

    write(store.client.transaction())


def drive(
    store,
    releaser: Releaser,
    owner_page,
    *,
    apply: bool,
    max_owner_pages: int,
    concurrency: int,
    clock=time.time,
    restart: bool = False,
):
    """Owner pages in document order. Apply checkpoints after each fully successful page;
    a failed page raises before its checkpoint, so a rerun resumes at that page. An apply
    rerun after a complete pass reads nothing unless ``restart`` asks for a new full pass."""
    progress = store.client.collection(f'{store.namespace}_migrations').document(KEY)
    expected = (progress.get().to_dict() or {}) if apply else {}
    total = Report()
    mode = 'apply' if apply else 'dry_run'
    if apply and expected.get('complete') and not restart:
        print(json.dumps({'total': total.as_dict(), 'mode': mode, 'skipped': 'checkpoint_complete'}), flush=True)
        return total
    after = expected.get('after') if apply and not restart else None
    for _ in range(max_owner_pages):
        now = clock()
        owners = owner_page(store, after)
        report = run_page(releaser, owners, now, concurrency)
        total.merge(report)
        complete = len(owners) < OWNER_PAGE
        after = owners[-1][0] if owners else after
        if apply:
            checkpoint(store, expected, after, complete, now)
            expected = {'after': None if complete else after, 'complete': complete, 'updated_at': now}
        print(json.dumps({**report.as_dict(), 'complete': complete, 'mode': mode}), flush=True)
        if complete:
            break
    print(json.dumps({'total': total.as_dict(), 'mode': mode}), flush=True)
    return total


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', choices=('prod', 'dev'), required=True)
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--confirm-approved-release', action='store_true')
    parser.add_argument(
        '--restart',
        action='store_true',
        help='apply only: start a new full pass from the first owner even after a complete pass (a full pass of reads)',
    )
    parser.add_argument('--max-owner-pages', type=int, default=1, help=f'owner pages of {OWNER_PAGE} (1..1000)')
    parser.add_argument('--concurrency', type=int, default=1, help='concurrent owners, 1..16')
    parser.add_argument(
        '--max-rows-per-second',
        type=float,
        help=f'shared transaction-attempt rate, including retries; required for --apply (<= {MAX_APPLY_ROWS_PER_SECOND:g})',
    )
    parser.add_argument(
        '--enqueued-before',
        type=float,
        default=LEGACY_ENQUEUED_BEFORE,
        help='epoch seconds; only rows enqueued before this are released (default 2026-12-01T00:00Z)',
    )
    args = parser.parse_args()
    if args.apply and (args.dry_run or not args.confirm_approved_release):
        parser.error('apply requires --confirm-approved-release and cannot combine with --dry-run')
    if args.apply and (
        args.max_rows_per_second is None or not 0 < args.max_rows_per_second <= MAX_APPLY_ROWS_PER_SECOND
    ):
        parser.error(f'apply requires --max-rows-per-second in (0, {MAX_APPLY_ROWS_PER_SECOND:g}]')
    if args.restart and not args.apply:
        parser.error('--restart applies to --apply only; a dry run never reads the checkpoint')
    if not 1 <= args.max_owner_pages <= 1000:
        parser.error('max-owner-pages must be 1..1000')
    if not 1 <= args.concurrency <= 16:
        parser.error('concurrency must be 1..16')
    if not 0 < args.enqueued_before <= LEGACY_ENQUEUED_BEFORE:
        parser.error('enqueued-before must be positive and no later than 2026-12-01T00:00Z')
    try:
        limiter = RowRateLimiter(args.max_rows_per_second)
    except ValueError as error:
        parser.error(str(error))
    allowed = {'prod-operator'} if args.apply else {'ro-prod', 'prod-operator'}
    if args.stage == 'prod' and (os.getenv('FIRESTORE_EMULATOR_HOST') or os.getenv('GCP_AGENT_TIER') not in allowed):
        parser.error('wrong identity for production operation')
    logging.disable(logging.CRITICAL)
    os.environ['OMI_ENV_STAGE'] = args.stage
    legacy_switch = require_enabled(apply=args.apply)
    print(json.dumps({LEGACY_SWITCH_FIELD: legacy_switch, 'mode': 'apply' if args.apply else 'dry_run'}), flush=True)
    store = FirestoreStore(f'batch_pipeline_{args.stage}')
    releaser = Releaser(
        store,
        firestore_rows(store),
        apply=args.apply,
        limiter=limiter,
        enqueued_before=args.enqueued_before,
    )
    drive(
        store,
        releaser,
        firestore_owner_page,
        apply=args.apply,
        max_owner_pages=args.max_owner_pages,
        concurrency=args.concurrency,
        restart=args.restart,
    )


def run() -> int:
    try:
        main()
    except Exception as error:
        print(json.dumps(error_report(error)), flush=True)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(run())
