#!/usr/bin/env python3
"""30-day terminal-row pruning CLI for internal-only `prod-jobs` Postgres tables.

Owns bounded deletion SQL, safety validation, and CLI execution for completed
internal jobstore and queue rows in `prod-jobs` Postgres (`jobs`, `results`,
`outbox`, internal `docs` rows with `tbl IN ('intakes', 'artifacts')`, and
`queue_jobs`).

Data-safety invariant:
- Hardcoded allowlist of internal bookkeeping tables ONLY.
- NEVER touches any user conversation, memory, transcript, audio, or erasure
  authority table (nor `docs` rows with `tbl='conversations'` or `'content'`).
- Only deletes terminal rows strictly older than `retention_days` (default 30,
  enforced minimum 7 days), in bounded batches.
- Dry-run by default; `--apply` requires `--confirmation PRUNE_PROD_JOBS_POSTGRES`.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import os
from typing import Any, Mapping

DEFAULT_RETENTION_DAYS = 30
MIN_RETENTION_DAYS = 7
CONFIRMATION = 'PRUNE_PROD_JOBS_POSTGRES'

ALLOWED_BOOKKEEPING_TABLES: tuple[str, ...] = (
    'jobs',
    'results',
    'outbox',
    'docs_internal_bookkeeping',
    'queue_jobs',
)

ALLOWED_DOCS_INTERNAL_TBLS: tuple[str, ...] = ('intakes', 'artifacts')

FORBIDDEN_USER_TABLES: frozenset[str] = frozenset(
    {
        'users',
        'conversations',
        'memories',
        'memory_items',
        'transcript_segments',
        'transcript_parts',
        'audio_files',
        'photos',
        'action_items',
        'messages',
        'recording_sessions',
        'screen_activity',
        'content',
        'queue_tenants',
        'queue_erasure',
        'queue_settings',
        'owner_usage',
    }
)


@dataclass(frozen=True)
class PruneSpec:
    target: str
    count_sql: str
    delete_sql: str


def _prune_specs() -> dict[str, PruneSpec]:
    return {
        'jobs': PruneSpec(
            target='jobs',
            count_sql=(
                "SELECT count(*) FROM jobs "
                "WHERE namespace = %s AND state IN ('completed', 'superseded') AND enqueued_at < %s"
            ),
            delete_sql=(
                "DELETE FROM jobs WHERE (namespace, key) IN ("
                "SELECT namespace, key FROM jobs "
                "WHERE namespace = %s AND state IN ('completed', 'superseded') AND enqueued_at < %s "
                "ORDER BY enqueued_at ASC, key ASC LIMIT %s)"
            ),
        ),
        'results': PruneSpec(
            target='results',
            count_sql=(
                "SELECT count(*) FROM results "
                "WHERE namespace = %s AND projection_state IN ('projected', 'completed') AND committed_at < %s"
            ),
            delete_sql=(
                "DELETE FROM results WHERE (namespace, key) IN ("
                "SELECT namespace, key FROM results "
                "WHERE namespace = %s AND projection_state IN ('projected', 'completed') AND committed_at < %s "
                "ORDER BY committed_at ASC, key ASC LIMIT %s)"
            ),
        ),
        'outbox': PruneSpec(
            target='outbox',
            count_sql="SELECT count(*) FROM outbox WHERE namespace = %s AND done_at IS NOT NULL AND done_at < %s",
            delete_sql=(
                "DELETE FROM outbox WHERE id IN ("
                "SELECT id FROM outbox "
                "WHERE namespace = %s AND done_at IS NOT NULL AND done_at < %s "
                "ORDER BY done_at ASC, id ASC LIMIT %s)"
            ),
        ),
        'docs_internal_bookkeeping': PruneSpec(
            target='docs_internal_bookkeeping',
            count_sql=(
                "SELECT count(*) FROM docs "
                "WHERE namespace = %s AND tbl IN ('intakes', 'artifacts') "
                "AND doc ? 'expires_at' "
                "AND (doc->>'expires_at') ~ '^\\d{4}-\\d{2}-\\d{2}T' "
                "AND (doc->>'expires_at')::timestamptz < %s"
            ),
            delete_sql=(
                "DELETE FROM docs WHERE (namespace, tbl, key) IN ("
                "SELECT namespace, tbl, key FROM docs "
                "WHERE namespace = %s AND tbl IN ('intakes', 'artifacts') "
                "AND doc ? 'expires_at' "
                "AND (doc->>'expires_at') ~ '^\\d{4}-\\d{2}-\\d{2}T' "
                "AND (doc->>'expires_at')::timestamptz < %s "
                "ORDER BY key ASC LIMIT %s)"
            ),
        ),
        'queue_jobs': PruneSpec(
            target='queue_jobs',
            count_sql=(
                "SELECT count(*) FROM queue_jobs "
                "WHERE state = 'completed' AND outcome IS NOT NULL AND updated_at < %s"
            ),
            delete_sql=(
                "DELETE FROM queue_jobs WHERE job_key IN ("
                "SELECT job_key FROM queue_jobs "
                "WHERE state = 'completed' AND outcome IS NOT NULL AND updated_at < %s "
                "ORDER BY updated_at ASC, job_key ASC LIMIT %s)"
            ),
        ),
    }


PRUNE_SPECS: Mapping[str, PruneSpec] = _prune_specs()


def validate_targets(targets: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    if not targets:
        raise ValueError('at least one internal bookkeeping target is required')
    validated: list[str] = []
    for raw in targets:
        name = (raw or '').strip()
        if name in FORBIDDEN_USER_TABLES:
            raise ValueError(f'refusing user-data or protected table: {name!r}')
        if name not in PRUNE_SPECS:
            allowed = ', '.join(ALLOWED_BOOKKEEPING_TABLES)
            raise ValueError(f'table {name!r} is not in internal bookkeeping allowlist ({allowed})')
        if name not in validated:
            validated.append(name)
    return tuple(validated)


def prune_prod_jobs(
    connection: Any,
    *,
    namespace: str = 'batch_pipeline_prod',
    targets: tuple[str, ...] | list[str] = ALLOWED_BOOKKEEPING_TABLES,
    retention_days: int = DEFAULT_RETENTION_DAYS,
    batch_size: int = 1000,
    apply: bool = False,
    confirmation: str = '',
    now: datetime | None = None,
) -> dict[str, Any]:
    """Count or delete aged terminal internal bookkeeping rows in prod-jobs Postgres."""
    resolved = validate_targets(targets)
    if retention_days < MIN_RETENTION_DAYS:
        raise ValueError(f'retention_days must be >= {MIN_RETENTION_DAYS}, got {retention_days}')
    if batch_size < 1 or batch_size > 10000:
        raise ValueError(f'batch_size must be in [1, 10000], got {batch_size}')
    if apply and confirmation != CONFIRMATION:
        raise ValueError(f'apply requires confirmation {CONFIRMATION}')
    if not namespace or not namespace.startswith('batch_pipeline_'):
        raise ValueError(f'invalid batch_pipeline namespace: {namespace!r}')

    clock_now = now or datetime.now(timezone.utc)
    if clock_now.tzinfo is None:
        clock_now = clock_now.replace(tzinfo=timezone.utc)
    cutoff = clock_now - timedelta(days=retention_days)
    cutoff_epoch = cutoff.timestamp()

    results: dict[str, dict[str, int]] = {}
    with connection.cursor() as cur:
        for name in resolved:
            spec = PRUNE_SPECS[name]
            if name == 'queue_jobs':
                count_params: tuple[Any, ...] = (cutoff,)
                delete_params: tuple[Any, ...] = (cutoff, batch_size)
            elif name == 'docs_internal_bookkeeping':
                count_params = (namespace, cutoff)
                delete_params = (namespace, cutoff, batch_size)
            else:
                count_params = (namespace, cutoff_epoch)
                delete_params = (namespace, cutoff_epoch, batch_size)

            cur.execute(spec.count_sql, count_params)
            row = cur.fetchone()
            eligible = int(row[0]) if row else 0
            deleted = 0
            if apply and eligible > 0:
                cur.execute(spec.delete_sql, delete_params)
                deleted = int(cur.rowcount or 0)
            results[name] = {'eligible': eligible, 'deleted': deleted}
    if apply:
        connection.commit()

    return {
        'namespace': namespace,
        'mode': 'apply' if apply else 'dry_run',
        'retention_days': retention_days,
        'cutoff': cutoff.isoformat(),
        'batch_size': batch_size,
        'tables': results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--namespace', default='batch_pipeline_prod')
    parser.add_argument('--retention-days', type=int, default=DEFAULT_RETENTION_DAYS)
    parser.add_argument('--batch-size', type=int, default=1000)
    parser.add_argument('--table', action='append', dest='tables', choices=list(ALLOWED_BOOKKEEPING_TABLES))
    parser.add_argument('--dsn-env', default='BATCH_JOBSTORE_POSTGRES_DSN')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--confirmation', default='')
    args = parser.parse_args(argv)

    targets = validate_targets(args.tables or list(ALLOWED_BOOKKEEPING_TABLES))
    if args.apply and args.confirmation != CONFIRMATION:
        parser.error(f'--apply requires --confirmation {CONFIRMATION}')

    dsn = os.getenv(args.dsn_env, '').strip()
    if not dsn:
        parser.error(f'missing Postgres DSN in environment variable {args.dsn_env}')

    import psycopg

    with psycopg.connect(dsn) as conn:
        report = prune_prod_jobs(
            conn,
            namespace=args.namespace,
            targets=targets,
            retention_days=args.retention_days,
            batch_size=args.batch_size,
            apply=args.apply,
            confirmation=args.confirmation,
        )
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
