#!/usr/bin/env python3
"""Re-drive batch privacy late sweeps that predate a Firestore copy (FIRESTORE_MIGRATION_EPOCH, SCA-6184).

A copy (export/import) resets every document's create/update time and keeps no
point-in-time history from before it. The live reconciler therefore dead-letters
every non-account intent whose ``changed_at`` is before the epoch with cause
``migration_epoch``. This operator finishes those intents with the normal sweep
(``database.batch_privacy_late_sweeps._run``): every write and erasure lands on
the target database through the existing path. Only the policy commit time, the
scope at that commit and receipt create times are read from the source database,
which still holds them.

Dry-run (default) writes nothing. It certifies each intent's scope from the
source and counts the target receipts the sweep would erase. ``--apply`` first
claims every still-queued pre-epoch intent (dead letter ``migration_epoch``, off
the live queues), then drives each to completion: oldest ``changed_at`` first
within an owner, owners in parallel. Re-running is safe: completed intents are
gone and a claimed intent keeps its scan cursor.

Every run reports the cutover cohort that is still unresolved (pre-epoch,
non-account intents and receipt retries still stored on the target) by cause.
Exit 0 means custody is complete: nothing eligible and nothing unresolved.
Exit 2 means rerun; exit 3 means the drive is done but unresolved rows remain
for reconciliation (an intent relabelled with another cause is never done).

Run with the backend runtime env (``JOBSTORE_PG_*``, ``BUCKET_*``,
``FIRESTORE_READ_LEVERS`` with ``bpp_late_erasure_execute``) and an identity
that can write the target and read the source. Output is counts only.

  python scripts/redrive_batch_privacy_migration_epoch.py --project based-hardware \\
      --target-database omi-uc1 --epoch 2026-12-05T08:20:00Z [--apply] [--workers 32]
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import sys
import threading
import time
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from google.api_core.exceptions import FailedPrecondition, NotFound
from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from database import legal_holds, rpc_deadline
from database import batch_privacy_late_sweeps as sweeps
from database.batch_pipeline_conversation_purge import purge_cursor
from database.batch_pipeline_privacy import privacy_owner_key
from database.batch_pipeline_privacy_queries import owner_documents
from database.batch_pipeline_purge import NAMESPACES
from database.batch_privacy_late_intents import COLLECTION
from database.privacy_check_metrics import POST_WINDOW_DEAD_LETTERS

logger = logging.getLogger('redrive_batch_privacy_migration_epoch')
PAGE = 500
EARLIEST = datetime.min.replace(tzinfo=timezone.utc)
TERMINAL = {'completed', 'superseded', 'gone'}
STOP_FOR_NOW = {'early', 'waiting_for_upload', 'held'}


class Paused(Exception):
    """The bpp_late_erasure_execute kill switch is off."""


class Report:
    def __init__(self):
        self._lock = threading.Lock()
        self.outcomes: Counter = Counter()
        self.reads: Counter = Counter()
        self.writes = 0

    def outcome(self, name: str) -> None:
        with self._lock:
            self.outcomes[name] += 1

    def read(self, kind: str, count: int = 1) -> None:
        with self._lock:
            self.reads[kind] += count

    def wrote(self, count: int = 1) -> None:
        with self._lock:
            self.writes += count


def parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if parsed.utcoffset() is None:
        raise argparse.ArgumentTypeError('epoch needs a UTC offset')
    return parsed


def pre_epoch_intents(client: Any, epoch: datetime, report: Report) -> list:
    """Every intent whose change predates the epoch, by the built-in changed_at index."""
    query = client.collection(COLLECTION).where(filter=FieldFilter('changed_at', '<', epoch)).order_by('changed_at')
    rows, last = [], None
    while True:
        page = list((query.start_after(last) if last is not None else query).limit(PAGE).stream())
        report.read('intents', max(1, len(page)))
        rows.extend(page)
        if len(page) < PAGE:
            return rows
        last = page[-1]


def classify(snapshot: Any) -> str:
    data = snapshot.to_dict() or {}
    if data.get('reason') == 'account_deleted':
        # Decided without receipt or scope metadata; the live sweep owns it.
        return 'skip_account_deleted'
    cause = data.get('dead_letter_error')
    if cause is not None and cause != sweeps.MIGRATION_EPOCH_CAUSE:
        return f'skip_dead_letter:{cause}'
    return 'eligible'


def unresolved(rows: list) -> tuple[Counter, Counter]:
    """The cutover cohort still stored on the target, by cause (all, and receipt retries)."""
    causes, retries = Counter(), Counter()
    for row in rows:
        data = row.to_dict() or {}
        if data.get('reason') == 'account_deleted':
            continue
        cause = data.get('dead_letter_error') or 'queued'
        causes[cause] += 1
        if 'artifact_id' in data:
            retries[cause] += 1
    return causes, retries


def claim_row(snapshot: Any, now: datetime, report: Report) -> str:
    try:
        return 'claimed' if claim(snapshot, now, report) else 'claim_changed'
    except Exception as error:  # noqa: BLE001 - a later run claims it; the drive re-reads it
        logger.warning('batch privacy migration claim failed error_type=%s', type(error).__name__)
        return 'claim_failed'


def claim(snapshot: Any, now: datetime, report: Report) -> bool:
    """Take a still-queued pre-epoch intent off the live queues, as the live guard would."""
    data = snapshot.to_dict() or {}
    if 'due_at' not in data and 'execute_at' not in data:
        return True
    try:
        snapshot.reference.update(
            {
                'dead_letter_error': sweeps.MIGRATION_EPOCH_CAUSE,
                'dead_lettered_at': now,
                'due_at': firestore.DELETE_FIELD,
                'execute_at': firestore.DELETE_FIELD,
            },
            option=firestore.LastUpdateOption(snapshot.update_time),
        )
    except (FailedPrecondition, NotFound):
        return False  # The live reconciler moved it first; the drive re-reads it.
    report.wrote()
    POST_WINDOW_DEAD_LETTERS.labels(sweeps.MIGRATION_EPOCH_CAUSE).inc()
    return True


def origin_for(source: Any, event: Any, epoch: datetime, report: Report) -> sweeps.MigrationOrigin | str:
    data = event.to_dict() or {}
    if 'artifact_id' in data:
        # A receipt retry carries the policy commit at full precision.
        return sweeps.MigrationOrigin(source, data['changed_at'], epoch)
    original = source.collection(COLLECTION).document(event.id).get(field_paths=['uid', 'reason', 'changed_at'])
    report.read('source')
    if not original.exists:
        return 'origin_missing'
    kept = original.to_dict() or {}
    if any(kept.get(name) != data.get(name) for name in ('uid', 'reason', 'changed_at')):
        return 'origin_mismatch'
    return sweeps.MigrationOrigin(source, original.create_time, epoch)


def dead_letter(event: Any, error: Exception, now: datetime, report: Report) -> str:
    """A re-drive refusal is final for this pass: keep it visible under its own cause."""
    data = event.to_dict() or {}
    attempts = sweeps._attempts(data.get('permanent_attempts'))  # pyright: ignore[reportPrivateUsage]
    try:
        event.reference.update(
            {
                'permanent_attempts': attempts,
                'dead_lettered_at': now,
                'dead_letter_error': str(error),
                'due_at': firestore.DELETE_FIELD,
                'execute_at': firestore.DELETE_FIELD,
            },
            option=firestore.LastUpdateOption(event.update_time),
        )
    except (FailedPrecondition, NotFound):
        return 'changed'
    report.wrote()
    POST_WINDOW_DEAD_LETTERS.labels(str(error)).inc()
    logger.error('batch privacy migration re-drive dead-lettered cause=%s', error)
    return f'dead_lettered:{error}'


def drive(target: Any, source: Any, reference: Any, epoch: datetime, report: Report, max_steps: int) -> str:
    origin, transient, last = None, 0, 'not_started'
    for _ in range(max_steps):
        event = reference.get()
        report.read('intents')
        if not event.exists:
            return last if last in TERMINAL else 'gone'
        data = event.to_dict() or {}
        cause = data.get('dead_letter_error')
        if cause is not None and cause != sweeps.MIGRATION_EPOCH_CAUSE:
            return f'dead_lettered:{cause}'
        now = sweeps._now()  # pyright: ignore[reportPrivateUsage]
        if 'due_at' in data or 'execute_at' in data:
            claim(event, now, report)
            continue
        if origin is None:
            resolved = origin_for(source, event, epoch, report)
            if isinstance(resolved, str):
                return resolved
            origin = resolved
        before, receipts = origin.reads, origin.receipts
        try:
            last = sweeps._run(target, event, now, origin=origin)  # pyright: ignore[reportPrivateUsage]
        except legal_holds.LegalHoldActive:
            return 'held'
        except sweeps.PermanentSweepError as error:
            return dead_letter(event, error, now, report)
        except Exception as error:  # noqa: BLE001 - transient; the intent keeps its cursor
            transient += 1
            logger.warning('batch privacy migration re-drive retry error_type=%s', type(error).__name__)
            if transient >= 3:
                return f'error:{type(error).__name__}'
            time.sleep(transient)
            continue
        finally:
            report.read('source', origin.reads - before)
            report.read('receipts', origin.receipts - receipts)
        if last == 'paused':
            raise Paused()
        if last in TERMINAL or last in STOP_FOR_NOW:
            return last
    return 'step_limit'


def plan(target: Any, source: Any, event: Any, epoch: datetime, report: Report) -> str:
    """Read-only twin of the drive: the scope decision and the receipts it would erase."""
    data = event.to_dict() or {}
    resolved = origin_for(source, event, epoch, report)
    if isinstance(resolved, str):
        return resolved
    uid, reason, cid = data.get('uid'), data.get('reason'), data.get('conversation_id') or ''
    if not isinstance(uid, str) or not uid:
        return 'malformed'
    if data.get('scope_verified') is not True:
        try:
            owed = sweeps.scope_denies(source, uid, reason, cid, resolved.commit_time)
        except sweeps.PermanentSweepError as error:
            return f'would_dead_letter:{error}'
        report.read('source')
        if not owed:
            return 'would_supersede'
    changed_at = resolved.commit_time if 'artifact_id' not in data else data['changed_at']
    matches = sweeps._matches  # pyright: ignore[reportPrivateUsage]
    key, matched, index = privacy_owner_key(uid), 0, data.get('namespace_index', 0)
    if not isinstance(index, int) or not 0 <= index <= len(NAMESPACES):
        return 'malformed'
    for position, namespace in enumerate(NAMESPACES[index:]):
        after = data.get('after') if position == 0 else None
        while True:
            if 'artifact_id' in data:
                page = [target.document(f"{namespace}_artifacts/{data['artifact_id']}").get()]
            else:
                cursor = purge_cursor(target, namespace, 'artifacts', after)
                page = owner_documents(target, namespace, 'artifacts', key, after=cursor)
            report.read('receipts', max(1, len(page)))
            candidates = [
                snapshot
                for snapshot in page
                if snapshot.exists
                and matches(snapshot, snapshot.to_dict() or {}, uid, reason, cid, changed_at, EARLIEST)
            ]
            before = resolved.reads
            try:
                created = resolved.receipt_create_times(candidates)
            except sweeps.PermanentSweepError as error:
                return f'would_dead_letter:{error}'
            finally:
                report.read('source', resolved.reads - before)
            for snapshot in candidates:
                created_at = created.get(snapshot.reference.path, snapshot.create_time)
                matched += matches(snapshot, snapshot.to_dict() or {}, uid, reason, cid, changed_at, created_at)
            if 'artifact_id' in data or len(page) < 100:
                break
            after = page[-1].id
        if 'artifact_id' in data:
            break
    return 'would_erase' if matched else 'would_complete_no_match'


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--project', required=True)
    parser.add_argument('--target-database', required=True)
    parser.add_argument('--source-database', default='(default)')
    parser.add_argument('--epoch', required=True, type=parse_time, help='FIRESTORE_MIGRATION_EPOCH, RFC3339')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--claim-only', action='store_true', help='with --apply: only take intents off the queues')
    parser.add_argument('--workers', type=int, default=32)
    parser.add_argument('--max-intents', type=int, default=0, help='0 = all')
    parser.add_argument('--max-steps', type=int, default=2000, help='sweep steps per intent before moving on')
    parser.add_argument('--source-impersonate', default='', help='service account that reads the source database')
    args = parser.parse_args(argv)
    if args.claim_only and not args.apply:
        parser.error('--claim-only needs --apply')
    if not 1 <= args.workers <= 128:
        parser.error('--workers must be 1-128')
    if args.target_database == args.source_database:
        parser.error('target and source must be different databases')

    logging.basicConfig(level=logging.WARNING, format='%(levelname)s %(message)s')
    target = rpc_deadline.bind_firestore_client(firestore.Client(project=args.project, database=args.target_database))
    source_kwargs: dict[str, Any] = {'project': args.project, 'database': args.source_database}
    if args.source_impersonate:
        import google.auth
        from google.auth import impersonated_credentials

        base, _ = google.auth.default(scopes=['https://www.googleapis.com/auth/cloud-platform'])
        source_kwargs['credentials'] = impersonated_credentials.Credentials(
            source_credentials=base,
            target_principal=args.source_impersonate,
            target_scopes=['https://www.googleapis.com/auth/datastore'],
        )
    source = rpc_deadline.bind_firestore_client(firestore.Client(**source_kwargs))

    report = Report()
    started = time.monotonic()
    rows = pre_epoch_intents(target, args.epoch, report)
    classes = Counter()
    by_uid: dict[str, list] = defaultdict(list)
    for row in rows:
        kind = classify(row)
        classes[kind] += 1
        if kind == 'eligible':
            by_uid[(row.to_dict() or {}).get('uid') or ''].append(row)
    eligible = list(by_uid.values())
    if args.max_intents:
        budget, kept = args.max_intents, []
        for group in eligible:
            if budget <= 0:
                break
            kept.append(group[:budget])
            budget -= len(kept[-1])
        eligible = kept

    status = 'complete'
    now = sweeps._now()  # pyright: ignore[reportPrivateUsage]
    claim_started = time.monotonic()
    if args.apply:
        with ThreadPoolExecutor(args.workers) as pool:
            claims = Counter(pool.map(lambda row: claim_row(row, now, report), [r for g in eligible for r in g]))
        classes.update(claims)
    claim_seconds = time.monotonic() - claim_started

    def run_uid(group: list) -> None:
        for row in group:
            try:
                if args.apply:
                    outcome = drive(target, source, row.reference, args.epoch, report, args.max_steps)
                else:
                    outcome = plan(target, source, row, args.epoch, report)
            except Paused:
                raise
            except Exception as error:  # noqa: BLE001 - count, keep going with other owners
                outcome = f'error:{type(error).__name__}'
            report.outcome(outcome)

    drive_started = time.monotonic()
    if not args.claim_only:
        with ThreadPoolExecutor(args.workers) as pool:
            futures = [pool.submit(run_uid, group) for group in eligible]
            for done, future in enumerate(as_completed(futures), 1):
                try:
                    future.result()
                except Paused:
                    status = 'paused_bpp_late_erasure_execute_off'
                    for pending in futures:
                        pending.cancel()
                    break
                if done % 500 == 0:
                    progress = {'progress_owners': done, 'of': len(futures), 'rows_scanned': sum(report.reads.values())}
                    print(json.dumps(progress), file=sys.stderr, flush=True)
    drive_seconds = time.monotonic() - drive_started
    driven = sum(report.outcomes.values())
    remaining, left = None, rows
    if args.apply and not args.claim_only:
        # Receipt retries created by this pass are parked as new migration_epoch rows.
        left = pre_epoch_intents(target, args.epoch, report)
        remaining = sum(classify(row) == 'eligible' for row in left)
    causes, retries = unresolved(left)
    print(
        json.dumps(
            {
                'mode': 'apply' if args.apply else 'dry_run',
                'status': status,
                'epoch': args.epoch.isoformat(),
                'target_database': args.target_database,
                'source_database': args.source_database,
                'pre_epoch_intents': len(rows),
                'remaining_eligible': remaining,
                # Custody is complete only when both this and remaining_eligible are 0.
                'unresolved': sum(causes.values()),
                'unresolved_by_cause': dict(causes),
                'unresolved_receipt_retries_by_cause': dict(retries),
                'classes': dict(classes),
                'owners': len(eligible),
                # Each owner runs serially under its account gate: the long pole.
                'max_intents_per_owner': max(map(len, eligible), default=0),
                'outcomes': dict(report.outcomes),
                'rows_scanned': sum(report.reads.values()),
                'rows_scanned_by_kind': dict(report.reads),
                'writes_outside_sweep': report.writes,
                'claim_seconds': round(claim_seconds, 2),
                'drive_seconds': round(drive_seconds, 2),
                'intents_per_second': round(driven / drive_seconds, 2) if drive_seconds and driven else 0,
                'elapsed_seconds': round(time.monotonic() - started, 2),
            },
            sort_keys=True,
        )
    )
    pending = report.outcomes.keys() - TERMINAL - {'would_erase', 'would_complete_no_match', 'would_supersede'}
    failed_claims = classes['claim_failed']
    if status != 'complete' or pending or remaining or failed_claims:
        return 2
    if args.apply and not args.claim_only and causes:
        return 3
    return 0


if __name__ == '__main__':
    sys.exit(main())
