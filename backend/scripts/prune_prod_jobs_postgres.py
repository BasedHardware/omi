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

JOBSTORE_BOOKKEEPING_TABLES: tuple[str, ...] = (
    'jobs',
    'results',
    'outbox',
    'docs_internal_bookkeeping',
)
WORKERD_BOOKKEEPING_TABLES: tuple[str, ...] = ('queue_jobs',)
ALLOWED_BOOKKEEPING_TABLES: tuple[str, ...] = JOBSTORE_BOOKKEEPING_TABLES + WORKERD_BOOKKEEPING_TABLES

DB_TARGETS: Mapping[str, tuple[str, ...]] = {
    'jobstore': JOBSTORE_BOOKKEEPING_TABLES,
    'workerd': WORKERD_BOOKKEEPING_TABLES,
}
DEFAULT_DSN_ENV_BY_DB: Mapping[str, str] = {
    'jobstore': 'BATCH_JOBSTORE_POSTGRES_DSN',
    'workerd': 'WORKERD_DATABASE_URL',
}

ALLOWED_DOCS_INTERNAL_TBLS: tuple[str, ...] = ('intakes', 'artifacts')
TERMINAL_JOB_STATES: tuple[str, ...] = ('committed', 'provider_superseded')
TERMINAL_RESULT_PROJECTION_STATES: tuple[str, ...] = ('completed',)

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
    db: str
    count_sql: str
    delete_sql: str


def _sql_in_literals(values: tuple[str, ...]) -> str:
    return ', '.join(f"'{v}'" for v in values)


# Extracts expires_at written either via jobstore codec.dumps ({"$datetime": "<iso>"})
# or as a legacy plain ISO-8601 string. Guarded by CASE so PostgreSQL never casts
# malformed or non-ISO values to timestamptz.
_DOCS_EXPIRES_AT_EXPR = (
    "CASE "
    "WHEN jsonb_typeof(doc->'expires_at') = 'object' "
    "AND jsonb_typeof(doc->'expires_at'->'$datetime') = 'string' "
    "AND (doc->'expires_at'->>'$datetime') ~ '^\\d{4}-\\d{2}-\\d{2}T' "
    "THEN (doc->'expires_at'->>'$datetime')::timestamptz "
    "WHEN jsonb_typeof(doc->'expires_at') = 'string' "
    "AND (doc->>'expires_at') ~ '^\\d{4}-\\d{2}-\\d{2}T' "
    "THEN (doc->>'expires_at')::timestamptz "
    "ELSE NULL END"
)


def _prune_specs() -> dict[str, PruneSpec]:
    job_states_sql = _sql_in_literals(TERMINAL_JOB_STATES)
    result_states_sql = _sql_in_literals(TERMINAL_RESULT_PROJECTION_STATES)
    docs_tbls_sql = _sql_in_literals(ALLOWED_DOCS_INTERNAL_TBLS)
    return {
        'jobs': PruneSpec(
            target='jobs',
            db='jobstore',
            count_sql=(
                f"SELECT count(*) FROM jobs "
                f"WHERE namespace = %s AND state IN ({job_states_sql}) AND enqueued_at < %s"
            ),
            delete_sql=(
                f"DELETE FROM jobs WHERE (namespace, key) IN ("
                f"SELECT namespace, key FROM jobs "
                f"WHERE namespace = %s AND state IN ({job_states_sql}) AND enqueued_at < %s "
                f"ORDER BY enqueued_at ASC, key ASC LIMIT %s)"
            ),
        ),
        'results': PruneSpec(
            target='results',
            db='jobstore',
            count_sql=(
                f"SELECT count(*) FROM results "
                f"WHERE namespace = %s AND projection_state IN ({result_states_sql}) AND committed_at < %s"
            ),
            delete_sql=(
                f"DELETE FROM results WHERE (namespace, key) IN ("
                f"SELECT namespace, key FROM results "
                f"WHERE namespace = %s AND projection_state IN ({result_states_sql}) AND committed_at < %s "
                f"ORDER BY committed_at ASC, key ASC LIMIT %s)"
            ),
        ),
        'outbox': PruneSpec(
            target='outbox',
            db='jobstore',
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
            db='jobstore',
            count_sql=(
                f"SELECT count(*) FROM docs "
                f"WHERE namespace = %s AND tbl IN ({docs_tbls_sql}) "
                f"AND doc ? 'expires_at' "
                f"AND ({_DOCS_EXPIRES_AT_EXPR}) < %s"
            ),
            delete_sql=(
                f"DELETE FROM docs WHERE (namespace, tbl, key) IN ("
                f"SELECT namespace, tbl, key FROM docs "
                f"WHERE namespace = %s AND tbl IN ({docs_tbls_sql}) "
                f"AND doc ? 'expires_at' "
                f"AND ({_DOCS_EXPIRES_AT_EXPR}) < %s "
                f"ORDER BY key ASC LIMIT %s)"
            ),
        ),
        'queue_jobs': PruneSpec(
            target='queue_jobs',
            db='workerd',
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


def validate_targets(
    targets: tuple[str, ...] | list[str],
    *,
    db: str | None = None,
) -> tuple[str, ...]:
    if db is not None and db not in DB_TARGETS:
        raise ValueError(f'unknown database target {db!r}; expected one of {tuple(DB_TARGETS)}')
    if not targets:
        raise ValueError('at least one internal bookkeeping target is required')
    validated: list[str] = []
    seen_dbs: set[str] = set()
    for raw in targets:
        name = (raw or '').strip()
        if name in FORBIDDEN_USER_TABLES:
            raise ValueError(f'refusing user-data or protected table: {name!r}')
        if name not in PRUNE_SPECS:
            allowed = ', '.join(ALLOWED_BOOKKEEPING_TABLES)
            raise ValueError(f'table {name!r} is not in internal bookkeeping allowlist ({allowed})')
        spec_db = PRUNE_SPECS[name].db
        if db is not None and spec_db != db:
            raise ValueError(
                f'table {name!r} lives in database {spec_db!r}, not {db!r}; run separate commands per database'
            )
        seen_dbs.add(spec_db)
        if name not in validated:
            validated.append(name)
    if len(seen_dbs) > 1:
        raise ValueError(
            f'cannot mix targets across separate databases ({sorted(seen_dbs)}) on one connection; '
            'run --db jobstore and --db workerd separately'
        )
    return tuple(validated)


def prune_prod_jobs(
    connection: Any,
    *,
    db: str = 'jobstore',
    namespace: str = 'batch_pipeline_prod',
    targets: tuple[str, ...] | list[str] | None = None,
    retention_days: int = DEFAULT_RETENTION_DAYS,
    batch_size: int = 1000,
    apply: bool = False,
    confirmation: str = '',
    now: datetime | None = None,
) -> dict[str, Any]:
    """Count or delete aged terminal internal bookkeeping rows in one prod-jobs database."""
    if db not in DB_TARGETS:
        raise ValueError(f'unknown database target {db!r}; expected one of {tuple(DB_TARGETS)}')
    resolved = validate_targets(targets if targets is not None else DB_TARGETS[db], db=db)
    if retention_days < MIN_RETENTION_DAYS:
        raise ValueError(f'retention_days must be >= {MIN_RETENTION_DAYS}, got {retention_days}')
    if batch_size < 1 or batch_size > 10000:
        raise ValueError(f'batch_size must be in [1, 10000], got {batch_size}')
    if apply and confirmation != CONFIRMATION:
        raise ValueError(f'apply requires confirmation {CONFIRMATION}')
    if db == 'jobstore' and (not namespace or not namespace.startswith('batch_pipeline_')):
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
        'db': db,
        'namespace': namespace if db == 'jobstore' else None,
        'mode': 'apply' if apply else 'dry_run',
        'retention_days': retention_days,
        'cutoff': cutoff.isoformat(),
        'batch_size': batch_size,
        'tables': results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--db',
        choices=list(DB_TARGETS),
        default='jobstore',
        help='Database target: jobstore (jobstore_prod: jobs/results/outbox/docs) or workerd (queue_jobs).',
    )
    parser.add_argument('--namespace', default='batch_pipeline_prod')
    parser.add_argument('--retention-days', type=int, default=DEFAULT_RETENTION_DAYS)
    parser.add_argument('--batch-size', type=int, default=1000)
    parser.add_argument('--table', action='append', dest='tables', choices=list(ALLOWED_BOOKKEEPING_TABLES))
    parser.add_argument(
        '--dsn-env',
        default=None,
        help='Environment variable holding Postgres DSN (defaults to BATCH_JOBSTORE_POSTGRES_DSN for jobstore, WORKERD_DATABASE_URL for workerd).',
    )
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--confirmation', default='')
    args = parser.parse_args(argv)

    try:
        targets = validate_targets(args.tables or list(DB_TARGETS[args.db]), db=args.db)
    except ValueError as exc:
        parser.error(str(exc))
    if args.apply and args.confirmation != CONFIRMATION:
        parser.error(f'--apply requires --confirmation {CONFIRMATION}')

    dsn_env = args.dsn_env or DEFAULT_DSN_ENV_BY_DB[args.db]
    dsn = os.getenv(dsn_env, '').strip()
    if not dsn:
        parser.error(f'missing Postgres DSN in environment variable {dsn_env}')

    import psycopg

    with psycopg.connect(dsn) as conn:
        report = prune_prod_jobs(
            conn,
            db=args.db,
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
