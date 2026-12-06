"""Operator CLI for the Firestore CDC copy (SCA-6184 Path B).

Run from backend/:  python -m scripts.firestore_migration.cdc.cli <command> ...

  ensure-log   create the BigQuery change-log dataset and table
  reconcile    re-copy every path logged in [--since, --until) from source to target
  copy         copy named paths now (operator fix-up)
  compare      exact compare: logged paths since T, named paths, or whole collection groups
  lag          event-to-copied lag percentiles and outcome counts from the log
  backlog      undelivered messages and oldest-unacked age of the trigger's subscription
  preflight    list Firestore Eventarc triggers; fail if both copy directions are live
  dlq-replay   drain the trigger's dead-letter subscription: copy, log, then ack each event

Every command that reads Firestore prints ``rows_scanned``. Commands that write
require ``--confirm-target`` equal to the target as ``project/database``.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time
from typing import Any, Optional, Sequence

from .changelog import BigQueryChangeLog, parse_time
from .docio import Copier, CopyResult, GapicDocStore
from .paths import Database, parse_database
from .reconcile import compare_paths, compare_streams, reconcile_paths


def _db(value: str) -> Database:
    try:
        return parse_database(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _time(value: str) -> dt.datetime:
    """RFC 3339, or a duration ago such as ``2h``, ``90m`` or ``1d``."""
    ago = value.lstrip('-')
    if ago[:-1].replace('.', '', 1).isdigit() and ago[-1:] in ('s', 'm', 'h', 'd'):
        unit = {'s': 1, 'm': 60, 'h': 3600, 'd': 86400}[ago[-1]]
        return dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=float(ago[:-1]) * unit)
    try:
        return parse_time(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f'bad time {value!r} (RFC 3339, or a duration ago like 2h)') from exc


def _log(args: argparse.Namespace) -> BigQueryChangeLog:
    project = args.log_project or args.source.project
    return BigQueryChangeLog(project, args.log_dataset, args.log_table, location=args.log_location)


def _add_log_args(p: argparse.ArgumentParser) -> None:
    p.add_argument('--log-project', help='BigQuery project (default: the source project)')
    p.add_argument('--log-dataset', default='fs_migrate_cdc')
    p.add_argument('--log-table', default='changes')
    p.add_argument('--log-location', default='US')


def _add_pair(p: argparse.ArgumentParser) -> None:
    p.add_argument('--source', type=_db, required=True, help='project/database to copy from')
    p.add_argument('--target', type=_db, required=True, help='project/database to copy to')
    p.add_argument(
        '--keep-source-references',
        dest='rewrite_references',
        action='store_false',
        help='leave reference values naming the source db (default: point them at the target, as import does)',
    )


def _check_confirm(args: argparse.Namespace) -> None:
    if getattr(args, 'dry_run', False):
        return
    want = f'{args.target.project}/{args.target.database}'
    if args.confirm_target != want:
        sys.exit(f'refusing to write: --confirm-target must be {want!r} (project/database)')


def _print_copy(prefix: str, result: CopyResult, log_rows: Optional[int] = None) -> None:
    head = f'{prefix}: '
    if log_rows is not None:
        head += f'log_paths={log_rows} '
    print(
        head + f'rows_scanned={result.read} written={result.written} deleted={result.deleted} '
        f'rechecked={result.rechecked} failed={len(result.failed)} transient={len(result.transient)}',
        flush=True,
    )
    for path, why in list(result.failed.items())[:20] + list(result.transient.items())[:20]:
        print(f'  {path}: {why}')


def cmd_ensure_log(args: argparse.Namespace) -> int:
    log = BigQueryChangeLog(args.log_project, args.log_dataset, args.log_table, location=args.log_location)
    log.ensure()
    print(f'change log ready: {args.log_project}.{args.log_dataset}.{args.log_table}')
    return 0


def cmd_reconcile(args: argparse.Namespace) -> int:
    _check_confirm(args)
    log = _log(args)
    started = time.monotonic()
    paths = log.paths_since(args.source.name, args.target.name, args.since, args.until)
    print(
        f'reconcile {args.source} -> {args.target}: log_paths={len(paths)} since={args.since.isoformat()} '
        f'until={(args.until or "now")} query_s={time.monotonic() - started:.1f}',
        flush=True,
    )
    if args.dry_run:
        print('dry run: no reads or writes')
        return 0
    copier = Copier(GapicDocStore(), args.source, args.target, rewrite_references=args.rewrite_references)
    last = [time.monotonic()]

    def progress(done: int, total: CopyResult) -> None:
        if time.monotonic() - last[0] >= 10:
            last[0] = time.monotonic()
            _print_copy(f'  progress {done}/{len(paths)}', total)

    result = reconcile_paths(copier, paths, workers=args.workers, progress=progress)
    _print_copy('reconcile done', result, log_rows=len(paths))
    print(f'elapsed_s={time.monotonic() - started:.1f}')
    return 1 if (result.failed or result.transient) else 0


def cmd_copy(args: argparse.Namespace) -> int:
    _check_confirm(args)
    paths = list(args.path or [])
    if args.paths_file:
        with open(args.paths_file) as fh:
            paths += [line.strip() for line in fh if line.strip()]
    copier = Copier(GapicDocStore(), args.source, args.target, rewrite_references=args.rewrite_references)
    result = reconcile_paths(copier, paths, workers=args.workers)
    _print_copy('copy', result)
    return 1 if (result.failed or result.transient) else 0


def cmd_compare(args: argparse.Namespace) -> int:
    store = GapicDocStore()
    started = time.monotonic()
    total_mismatch = 0
    if args.collection_group:
        for group in args.collection_group:
            res = compare_streams(
                store.list_group(args.source, group),
                store.list_group(args.target, group),
                source=args.source,
                target=args.target,
                references_rewritten=args.rewrite_references,
            )
            print(f'[group {group}]', end=' ')
            res.report()
            total_mismatch += res.mismatches
    else:
        paths = list(args.path or [])
        if args.paths_file:
            with open(args.paths_file) as fh:
                paths += [line.strip() for line in fh if line.strip()]
        if args.since:
            paths += _log(args).paths_since(args.source.name, args.target.name, args.since, args.until)
            print(f'log paths since {args.since.isoformat()}: {len(paths)}')
        res = compare_paths(
            store, args.source, args.target, paths, workers=args.workers, references_rewritten=args.rewrite_references
        )
        res.report()
        total_mismatch += res.mismatches
    print(f'elapsed_s={time.monotonic() - started:.1f} mismatches={total_mismatch}')
    return 1 if total_mismatch else 0


def cmd_lag(args: argparse.Namespace) -> int:
    summary = _log(args).lag_summary(args.source.name, args.since, args.until)
    print(json.dumps(summary, indent=2, default=str))
    return 0


def _session() -> Any:
    import google.auth
    from google.auth.transport.requests import AuthorizedSession

    credentials, _ = google.auth.default(scopes=['https://www.googleapis.com/auth/cloud-platform'])
    return AuthorizedSession(credentials)


def cmd_backlog(args: argparse.Namespace) -> int:
    project, _, sub = args.subscription.removeprefix('projects/').partition('/subscriptions/')
    session = _session()
    end = dt.datetime.now(dt.timezone.utc)
    start = end - dt.timedelta(minutes=10)
    out: dict[str, Any] = {'subscription': sub}
    for metric in ('num_undelivered_messages', 'oldest_unacked_message_age'):
        r = session.get(
            f'https://monitoring.googleapis.com/v3/projects/{project}/timeSeries',
            params={
                'filter': f'metric.type="pubsub.googleapis.com/subscription/{metric}" '
                f'AND resource.labels.subscription_id="{sub}"',
                'interval.startTime': start.isoformat().replace('+00:00', 'Z'),
                'interval.endTime': end.isoformat().replace('+00:00', 'Z'),
            },
            timeout=60,
        )
        r.raise_for_status()
        series = r.json().get('timeSeries', [])
        points = series[0]['points'] if series else []
        out[metric] = int(points[0]['value'].get('int64Value', 0)) if points else None
        out[f'{metric}_at'] = points[0]['interval']['endTime'] if points else None
    print(json.dumps(out))
    return 0


def firestore_triggers(session: Any, project: str) -> list[dict[str, Any]]:
    triggers: list[dict[str, Any]] = []
    token = None
    while True:
        params = {'pageToken': token} if token else {}
        r = session.get(
            f'https://eventarc.googleapis.com/v1/projects/{project}/locations/-/triggers', params=params, timeout=60
        )
        r.raise_for_status()
        data = r.json()
        for trig in data.get('triggers', []):
            filters = {f['attribute']: f['value'] for f in trig.get('eventFilters', [])}
            if filters.get('type', '').startswith('google.cloud.firestore.document.v1.'):
                triggers.append(
                    {
                        'name': trig['name'],
                        'type': filters['type'],
                        'database': filters.get('database'),
                        'document': filters.get('document'),
                        'destination': trig.get('destination', {}).get('cloudRun', {}).get('service'),
                        'subscription': trig.get('transport', {}).get('pubsub', {}).get('subscription'),
                    }
                )
        token = data.get('nextPageToken')
        if not token:
            return triggers


def check_directions(triggers: Sequence[dict[str, Any]], a: str, b: str, worker_prefix: str) -> Optional[str]:
    """An error when CDC triggers copy both ways at once (each copy would re-trigger the other)."""
    live = {t['database'] for t in triggers if (t.get('destination') or '').startswith(worker_prefix)}
    if a in live and b in live:
        return f'CDC triggers exist on both {a} and {b}; delete one direction first'
    return None


def cmd_dlq_replay(args: argparse.Namespace) -> int:
    from .dlq import replay_dlq

    _check_confirm(args)
    copier = Copier(GapicDocStore(), args.source, args.target, rewrite_references=args.rewrite_references)
    result = replay_dlq(_session(), args.subscription, copier, _log(args).insert)
    print(
        f'dlq-replay: pulled={result.pulled} rows_scanned={result.copied + result.failed} copied={result.copied} '
        f'failed={result.failed} ignored={result.ignored} unparseable_left_in_dlq={result.unparseable}'
    )
    return 1 if (result.failed or result.unparseable) else 0


def cmd_preflight(args: argparse.Namespace) -> int:
    triggers = firestore_triggers(_session(), args.project)
    for t in triggers:
        print(json.dumps(t))
    error = check_directions(triggers, args.database_a, args.database_b, args.worker_prefix)
    if error:
        print(f'FAIL: {error}')
        return 1
    print('preflight ok')
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='cdc', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest='command', required=True)

    p = sub.add_parser('ensure-log')
    p.add_argument('--log-project', required=True)
    p.add_argument('--log-dataset', default='fs_migrate_cdc')
    p.add_argument('--log-table', default='changes')
    p.add_argument('--log-location', default='US')
    p.set_defaults(func=cmd_ensure_log)

    p = sub.add_parser('reconcile')
    _add_pair(p)
    _add_log_args(p)
    p.add_argument('--since', type=_time, required=True)
    p.add_argument('--until', type=_time)
    p.add_argument('--workers', type=int, default=16)
    p.add_argument('--dry-run', action='store_true', help='count logged paths only')
    p.add_argument('--confirm-target')
    p.set_defaults(func=cmd_reconcile)

    p = sub.add_parser('copy')
    _add_pair(p)
    p.add_argument('--path', action='append')
    p.add_argument('--paths-file')
    p.add_argument('--workers', type=int, default=8)
    p.add_argument('--confirm-target')
    p.set_defaults(func=cmd_copy)

    p = sub.add_parser('compare')
    _add_pair(p)
    _add_log_args(p)
    p.add_argument('--since', type=_time)
    p.add_argument('--until', type=_time)
    p.add_argument('--path', action='append')
    p.add_argument('--paths-file')
    p.add_argument('--collection-group', action='append', help='stream whole groups from both sides')
    p.add_argument('--workers', type=int, default=16)
    p.set_defaults(func=cmd_compare)

    p = sub.add_parser('lag')
    p.add_argument('--source', type=_db, required=True)
    _add_log_args(p)
    p.add_argument('--since', type=_time, required=True)
    p.add_argument('--until', type=_time)
    p.set_defaults(func=cmd_lag)

    p = sub.add_parser('backlog')
    p.add_argument('--subscription', required=True, help='projects/P/subscriptions/S (from preflight)')
    p.set_defaults(func=cmd_backlog)

    p = sub.add_parser('dlq-replay')
    _add_pair(p)
    _add_log_args(p)
    p.add_argument('--subscription', required=True, help='projects/P/subscriptions/<the DLQ topic subscription>')
    p.add_argument('--confirm-target')
    p.set_defaults(func=cmd_dlq_replay)

    p = sub.add_parser('preflight')
    p.add_argument('--project', required=True)
    p.add_argument('--database-a', required=True, help='e.g. (default)')
    p.add_argument('--database-b', required=True, help='e.g. omi-uc1')
    p.add_argument('--worker-prefix', default='fs-migrate-cdc')
    p.set_defaults(func=cmd_preflight)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == '__main__':
    raise SystemExit(main())
