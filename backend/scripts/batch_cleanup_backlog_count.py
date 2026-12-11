"""Read-only count of what batch artifact cleanup and the staging reaper would act on (SCA-7909).

Run from backend/ with a read-only identity:

    python -m scripts.batch_cleanup_backlog_count --project based-hardware [--database omi-uc1]

Counts come from Firestore aggregation queries (COUNT), which read index entries, not documents:
one billed read per 1,000 entries counted, at least one per query. ``kind``, ``uri`` and
``erasure_requested`` have no usable index next to the due clocks, so their shares come from a
field-masked sample of the oldest rows in each age bucket (``--sample`` documents per bucket,
default 20). The script also counts each SCA-7909 loop's due backlog in the jobs collection.

It uses the Firestore REST API (gRPC aggregation calls time out on this database), has no write
path, prints every query's rows scanned, and stops after one pass.
"""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
import sys
import time
from typing import Any

import requests

REST = 'https://firestore.googleapis.com/v1/projects/{project}/databases/{database}/documents'
SCOPES = ('https://www.googleapis.com/auth/datastore',)
MAX_SAMPLE = 50
REAPER_GRACE = timedelta(hours=2)  # database.batch_pipeline_staging.ORPHAN_GRACE
# Age buckets by how far past due a row is: (label, older bound, newer bound), in days. The open bucket
# stops at FLOOR_DAYS (receipts expire 45 days after cleanup, so nothing due is that old in practice).
BUCKETS = (('<1d', 1, 0), ('1-7d', 7, 1), ('7-30d', 30, 7), ('>30d', None, 30))
FLOOR_DAYS = 400


def _ts(value: datetime) -> dict:
    return {'timestampValue': value.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%fZ')}


def _num(value: float) -> dict:
    return {'doubleValue': value}


def _filter(field: str, op: str, value: dict) -> dict:
    return {'fieldFilter': {'field': {'fieldPath': field}, 'op': op, 'value': value}}


def _where(filters: list[dict]) -> dict:
    return filters[0] if len(filters) == 1 else {'compositeFilter': {'op': 'AND', 'filters': filters}}


class TooLarge(Exception):
    pass


class Reader:
    """Firestore REST reads only: runAggregationQuery and field-masked runQuery."""

    def __init__(self, project: str, database: str, session: Any):
        self.base = REST.format(project=project, database=database)
        self.session = session
        self.reads = 0
        self.splits = 0

    def count_window(self, collection: str, field: str, older: datetime, newer: datetime, depth: int = 0) -> int:
        """COUNT of ``older < field <= newer``; a window too large to count in time is halved (to 1 h)."""
        filters = [
            _filter(field, 'LESS_THAN_OR_EQUAL', _ts(newer)),
            _filter(field, 'GREATER_THAN', _ts(older)),
        ]
        try:
            return self.count(collection, filters)
        except TooLarge:
            if newer - older <= timedelta(hours=1) or depth >= 12:
                raise
            middle = older + (newer - older) / 2
            self.splits += 1
            return self.count_window(collection, field, older, middle, depth + 1) + self.count_window(
                collection, field, middle, newer, depth + 1
            )

    def count(self, collection: str, filters: list[dict]) -> int:
        body = {
            'structuredAggregationQuery': {
                'structuredQuery': {'from': [{'collectionId': collection}], 'where': _where(filters)},
                'aggregations': [{'alias': 'n', 'count': {}}],
            }
        }
        try:
            response = self.session.post(f'{self.base}:runAggregationQuery', json=body, timeout=90)
        except requests.exceptions.Timeout:
            self.reads += 1
            raise TooLarge()
        if response.status_code in (503, 504):  # The aggregation ran out of time on this many entries.
            self.reads += 1
            raise TooLarge()
        response.raise_for_status()
        rows = [row for row in response.json() if 'result' in row]
        value = int(rows[0]['result']['aggregateFields']['n']['integerValue']) if rows else 0
        self.reads += max(1, -(-value // 1000))
        return value

    def sample(self, collection: str, filters: list[dict], order: str, fields: list[str], limit: int) -> list[dict]:
        body = {
            'structuredQuery': {
                'from': [{'collectionId': collection}],
                'where': _where(filters),
                'orderBy': [{'field': {'fieldPath': order}, 'direction': 'ASCENDING'}],
                'select': {'fields': [{'fieldPath': name} for name in fields]},
                'limit': limit,
            }
        }
        response = self.session.post(f'{self.base}:runQuery', json=body, timeout=120)
        response.raise_for_status()
        docs = [row['document'].get('fields', {}) for row in response.json() if 'document' in row]
        self.reads += max(1, len(docs))
        return docs


def _shares(docs: list[dict]) -> str:
    if not docs:
        return '-'
    kinds = Counter(doc.get('kind', {}).get('stringValue', '?') for doc in docs)
    no_uri = sum('uri' not in doc for doc in docs)
    erasure = sum(doc.get('erasure_requested', {}).get('booleanValue') is True for doc in docs)
    kind_text = ' '.join(f'{name}:{count}' for name, count in sorted(kinds.items()))
    return f'n={len(docs)} kind[{kind_text}] no_uri={no_uri} erasure_requested={erasure}'


def artifact_table(reader: Reader, namespace: str, now: datetime, sample: int) -> list[tuple]:
    rows = []
    collection = f'{namespace}_artifacts'
    for name, field, due in (
        ('cleanup', 'cleanup_after', now),
        ('reaper', 'write_pending_until', now - REAPER_GRACE),
    ):
        total = 0
        for label, older, newer in BUCKETS:
            older_at = due - timedelta(days=FLOOR_DAYS if older is None else older)
            newer_at = due - timedelta(days=newer)
            # One day at a time (the open bucket: one day at a time to 60 days, then the rest at once),
            # so no single aggregation runs out of time; each window is printed as it is counted.
            count = 0
            edge = newer_at
            while edge > older_at:
                days_late = (due - edge).days
                step = edge - older_at if days_late >= 60 else timedelta(days=1)
                start = max(older_at, edge - step)
                window = reader.count_window(collection, field, start, edge)
                print(
                    f'  {name} {start:%Y-%m-%d %H:%M} .. {edge:%Y-%m-%d %H:%M}: {window}', file=sys.stderr, flush=True
                )
                count += window
                edge = start
            total += count
            filters = [
                _filter(field, 'LESS_THAN_OR_EQUAL', _ts(newer_at)),
                _filter(field, 'GREATER_THAN', _ts(older_at)),
            ]
            docs = (
                reader.sample(collection, filters, field, ['kind', 'uri', 'erasure_requested'], sample)
                if count and sample
                else []
            )
            rows.append((name, label, count, _shares(docs)))
        rows.append((name, 'total', total, ''))
    return rows


def job_table(reader: Reader, namespace: str, now: float) -> list[tuple]:
    collection = f'{namespace}_jobs'
    queries = (
        ('batch_retry_recovery', [('state', 'retry'), ('available_at', now)]),
        ('batch_lease_recovery', [('state', 'leased'), ('lease_until', now)]),
        ('record_recovery_promotion', [('state', 'record_recovery_waiting'), ('available_at', now)]),
        ('record_seal_sweeper (record_pending)', [('state', 'record_pending')]),
        (
            'vendor_overflow_pump',
            [('state', 'ready'), ('compute_decision.outcome', 'unattempted'), ('overflow_due_at', now)],
        ),
    )
    rows = []
    for name, terms in queries:
        filters = [
            (
                _filter(field, 'EQUAL', {'stringValue': value})
                if isinstance(value, str)
                else _filter(field, 'LESS_THAN_OR_EQUAL', _num(value))
            )
            for field, value in terms
        ]
        rows.append((name, 'due', reader.count(collection, filters), ''))
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--project', required=True)
    parser.add_argument('--database', default=None, help='default: the operator database for the project')
    parser.add_argument('--namespace', default='batch_pipeline_prod')
    parser.add_argument('--sample', type=int, default=20, help=f'documents per bucket, 0-{MAX_SAMPLE}')
    parser.add_argument('--skip-jobs', action='store_true')
    args = parser.parse_args(argv)
    if not 0 <= args.sample <= MAX_SAMPLE:
        parser.error(f'--sample must be 0-{MAX_SAMPLE}')

    import google.auth
    from google.auth.transport.requests import AuthorizedSession

    database = args.database
    if database is None:
        from database.operator_firestore import operator_firestore_database

        database = operator_firestore_database(args.project)
    credentials, _ = google.auth.default(scopes=list(SCOPES))
    reader = Reader(args.project, database, AuthorizedSession(credentials))
    now = datetime.now(timezone.utc)
    started = time.monotonic()
    rows = artifact_table(reader, args.namespace, now, args.sample)
    if not args.skip_jobs:
        rows += job_table(reader, args.namespace, now.timestamp())
    print(f'read_at={now.isoformat()} project={args.project} database={database} namespace={args.namespace}')
    print(f'{"scan":<38} {"overdue":<7} {"rows":>9}  head sample')
    for name, label, count, shares in rows:
        print(f'{name:<38} {label:<7} {count:>9}  {shares}')
    print(
        f'rows_scanned_billed_reads={reader.reads} window_splits={reader.splits} '
        f'seconds={time.monotonic() - started:.1f}'
    )
    return 0


if __name__ == '__main__':
    sys.exit(main())
