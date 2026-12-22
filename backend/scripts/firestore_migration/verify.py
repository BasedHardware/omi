#!/usr/bin/env python3
"""Verify a Firestore copy against its source, per collection group (SCA-6184).

For every collection group it compares the ``count()`` on both sides and a
hash of document fields for a spread sample. ``--full`` compares every
document instead. With ``--source-read-time`` (the PITR snapshot time of the
export), the source is read as of that instant, so the check is exact even
while the source keeps taking writes.

Collection groups come from ``--groups``, or are discovered: groups named by
the source's index and field configuration, root collections, and
subcollections found under sampled documents down to ``--discover-depth``.
Discovery can miss a subcollection that no sampled document has, so pass
known groups explicitly for the production run.

Read-only on both databases. Prints documents and count queries read. Exits 1
on any count or content mismatch.

Document metadata (create/update time) is not compared: import resets it
(see the run's ``timestamp-audit.md``). Reference values are compared with the
database id stripped, and references on the target that still name the source
database are counted separately. The Python client refuses to read those
(``WRONG_APP_REFERENCE``).

    python -m scripts.firestore_migration.verify --project based-hardware-dev \
        --source '(default)' --target rehearsal-uc1 --source-read-time 2026-12-03T10:00:00Z
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Iterable, Iterator, Mapping

from scripts.firestore_migration.copy_config import collection_group_of, list_composite, list_field_overrides
from scripts.firestore_migration.rest import Api, FirestoreRestError, database_path

NAME_ORDER = [{'field': {'fieldPath': '__name__'}, 'direction': 'ASCENDING'}]
COUNT_RETRYABLE = frozenset({429, 503})
BATCH_GET = 100
PAGE = 500


def rebase_name(name: str, source_db: str, target_db: str) -> str:
    prefix = source_db + '/documents/'
    if not name.startswith(prefix):
        raise ValueError(f'{name} is not a document of {source_db}')
    return target_db + '/documents/' + name[len(prefix) :]


def reference_database(reference: str) -> str:
    parts = reference.split('/')
    return '/'.join(parts[:4]) if len(parts) >= 4 else reference


def canonical(value: Any, own_db: str, foreign: list[str]) -> Any:
    """Field values with reference database ids stripped; collect references to another database."""

    if isinstance(value, dict):
        if 'referenceValue' in value and len(value) == 1:
            reference = value['referenceValue']
            if reference_database(reference) != own_db:
                foreign.append(reference)
            parts = reference.split('/', 4)
            return {'referenceValue': parts[4] if len(parts) == 5 else reference}
        return {key: canonical(item, own_db, foreign) for key, item in value.items()}
    if isinstance(value, list):
        return [canonical(item, own_db, foreign) for item in value]
    return value


def document_hash(document: Mapping[str, Any], own_db: str, foreign: list[str]) -> str:
    fields = canonical(document.get('fields', {}), own_db, foreign)
    return hashlib.sha256(json.dumps(fields, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def count_references(value: Any) -> int:
    if isinstance(value, dict):
        if 'referenceValue' in value and len(value) == 1:
            return 1
        return sum(count_references(item) for item in value.values())
    if isinstance(value, list):
        return sum(count_references(item) for item in value)
    return 0


@dataclass
class GroupResult:
    group: str
    source_count: int | None = None
    target_count: int | None = None
    compared: int = 0
    missing_in_target: int = 0
    mismatched: int = 0
    references_seen: int = 0
    foreign_references_in_target: int = 0
    stale_source_references_in_target: int = 0
    source_docs_read: int = 0
    target_docs_read: int = 0
    count_queries: int = 0
    examples: list[str] = field(default_factory=list)
    error: str | None = None

    @property
    def ok(self) -> bool:
        return (
            self.error is None
            and self.source_count == self.target_count
            and not self.missing_in_target
            and not self.mismatched
            and not self.stale_source_references_in_target
        )


def group_query(group: str) -> dict[str, Any]:
    return {'from': [{'collectionId': group, 'allDescendants': True}], 'orderBy': NAME_ORDER}


def with_read_time(body: dict[str, Any], read_time: str | None) -> dict[str, Any]:
    if read_time:
        body['readTime'] = read_time
    return body


def partition_cursors(api: Api, database: str, group: str, count: int, read_time: str | None) -> list[dict[str, Any]]:
    if count <= 1:
        return []
    cursors: list[dict[str, Any]] = []
    body = with_read_time({'structuredQuery': group_query(group), 'partitionCount': str(count)}, read_time)
    while True:
        page = api.request('POST', f'{database}/documents:partitionQuery', body=body)
        cursors.extend(page.get('partitions', []))
        token = page.get('nextPageToken')
        if not token:
            return cursors
        body['pageToken'] = token


def segments(cursors: list[dict[str, Any]]) -> list[tuple[dict[str, Any] | None, dict[str, Any] | None]]:
    bounds: list[dict[str, Any] | None] = [None, *cursors, None]
    return list(zip(bounds[:-1], bounds[1:]))


def bounded_query(group: str, start: dict[str, Any] | None, end: dict[str, Any] | None) -> dict[str, Any]:
    query = group_query(group)
    if start is not None:
        query['startAt'] = {'values': start['values'], 'before': True}
    if end is not None:
        query['endAt'] = {'values': end['values'], 'before': True}
    return query


def count_segment(api: Api, database: str, query: dict[str, Any], read_time: str | None) -> int:
    body = with_read_time(
        {'structuredAggregationQuery': {'structuredQuery': query, 'aggregations': [{'alias': 'n', 'count': {}}]}},
        read_time,
    )
    rows = api.request('POST', f'{database}/documents:runAggregationQuery', body=body, retryable=COUNT_RETRYABLE)
    for row in rows:
        result = row.get('result')
        if result:
            return int(result['aggregateFields']['n']['integerValue'])
    return 0


def count_group(api: Api, database: str, group: str, read_time: str | None, result: GroupResult) -> int:
    """count() of a collection group, split into partitions when one query exceeds its deadline."""

    for partitions in (1, 32, 512):
        try:
            total = 0
            for start, end in segments(partition_cursors(api, database, group, partitions, read_time)):
                result.count_queries += 1
                total += count_segment(api, database, bounded_query(group, start, end), read_time)
            return total
        except FirestoreRestError as error:
            if error.status not in (504, 400) or 'eadline' not in str(error):
                raise
    raise FirestoreRestError(f'count of {group} exceeded its deadline at 512 partitions')


def run_query(api: Api, database: str, query: dict[str, Any], read_time: str | None) -> list[Mapping[str, Any]]:
    rows = api.request(
        'POST', f'{database}/documents:runQuery', body=with_read_time({'structuredQuery': query}, read_time)
    )
    return [row['document'] for row in rows if 'document' in row]


def scan(
    api: Api,
    database: str,
    group: str,
    start: dict[str, Any] | None,
    end: dict[str, Any] | None,
    read_time: str | None,
    limit: int | None,
) -> Iterator[Mapping[str, Any]]:
    """Documents of one segment in name order; ``limit`` caps the total."""

    taken = 0
    cursor = start
    first = True
    while limit is None or taken < limit:
        query = bounded_query(group, None, end)
        if cursor is not None:
            query['startAt'] = {'values': cursor['values'], 'before': first}
        page_size = PAGE if limit is None else min(PAGE, limit - taken)
        query['limit'] = page_size
        documents = run_query(api, database, query, read_time)
        yield from documents
        taken += len(documents)
        if len(documents) < page_size:
            return
        cursor = {'values': [{'referenceValue': documents[-1]['name']}]}
        first = False


def batch_get(api: Api, database: str, names: list[str]) -> dict[str, Mapping[str, Any] | None]:
    found: dict[str, Mapping[str, Any] | None] = {}
    for offset in range(0, len(names), BATCH_GET):
        chunk = names[offset : offset + BATCH_GET]
        rows = api.request('POST', f'{database}/documents:batchGet', body={'documents': chunk})
        for row in rows:
            if 'found' in row:
                found[row['found']['name']] = row['found']
            elif 'missing' in row:
                found[row['missing']] = None
    return found


def compare_documents(
    source_docs: list[Mapping[str, Any]], api: Api, source_db: str, target_db: str, result: GroupResult
) -> None:
    if not source_docs:
        return
    names = [rebase_name(doc['name'], source_db, target_db) for doc in source_docs]
    target = batch_get(api, target_db, names)
    result.target_docs_read += len(names)
    for doc, name in zip(source_docs, names):
        result.compared += 1
        result.references_seen += count_references(doc.get('fields', {}))
        other = target.get(name)
        if other is None:
            result.missing_in_target += 1
            if len(result.examples) < 5:
                result.examples.append(f'missing {name}')
            continue
        foreign: list[str] = []
        target_hash = document_hash(other, target_db, foreign)
        result.foreign_references_in_target += len(foreign)
        stale = [reference for reference in foreign if reference_database(reference) == source_db]
        result.stale_source_references_in_target += len(stale)
        if stale and len(result.examples) < 5:
            result.examples.append(f'stale source reference in {name}: {stale[0]}')
        if document_hash(doc, source_db, []) != target_hash:
            result.mismatched += 1
            if len(result.examples) < 5:
                result.examples.append(f'mismatch {name}')


def verify_group(
    api_factory: Callable[[], Api],
    group: str,
    source_db: str,
    target_db: str,
    read_time: str | None,
    samples: int,
    per_sample: int,
    full: bool,
) -> GroupResult:
    result = GroupResult(group)
    api = api_factory()
    try:
        result.source_count = count_group(api, source_db, group, read_time, result)
        result.target_count = count_group(api, target_db, group, None, result)
        if full:
            parts = max(1, min(256, (result.source_count or 0) // 50_000))
            bounds = segments(partition_cursors(api, source_db, group, parts, read_time))
            limit = None
        else:
            bounds = segments(partition_cursors(api, source_db, group, samples, read_time))
            limit = per_sample
        for start, end in bounds:
            batch: list[Mapping[str, Any]] = []
            for doc in scan(api, source_db, group, start, end, read_time, limit):
                batch.append(doc)
                if len(batch) >= PAGE:
                    result.source_docs_read += len(batch)
                    compare_documents(batch, api, source_db, target_db, result)
                    batch = []
            result.source_docs_read += len(batch)
            compare_documents(batch, api, source_db, target_db, result)
    except FirestoreRestError as error:
        result.error = str(error)[:500]
    return result


def list_collection_ids(api: Api, parent: str) -> list[str]:
    ids: list[str] = []
    body: dict[str, Any] = {'pageSize': 1000}
    while True:
        page = api.request('POST', f'{parent}:listCollectionIds', body=body)
        ids.extend(page.get('collectionIds', []))
        token = page.get('nextPageToken')
        if not token:
            return ids
        body['pageToken'] = token


def discover_groups(api: Api, database: str, depth: int, samples: int) -> set[str]:
    groups = {collection_group_of(index['name']) for index in list_composite(api, database)}
    groups |= {collection_group_of(name) for name in list_field_overrides(api, database)}
    groups.discard('__default__')
    groups |= set(list_collection_ids(api, f'{database}/documents'))
    frontier = set(groups)
    for _ in range(depth):
        found: set[str] = set()
        for group in sorted(frontier):
            try:
                docs = run_query(api, database, {**group_query(group), 'limit': samples}, None)
            except FirestoreRestError:
                continue
            for doc in docs:
                found |= set(list_collection_ids(api, doc['name']))
        frontier = found - groups
        groups |= found
        if not frontier:
            break
    return groups


def summarize(results: Iterable[GroupResult]) -> dict[str, Any]:
    rows = list(results)
    return {
        'groups': len(rows),
        'groups_failed': sum(1 for row in rows if not row.ok),
        'source_docs': sum(row.source_count or 0 for row in rows),
        'target_docs': sum(row.target_count or 0 for row in rows),
        'compared': sum(row.compared for row in rows),
        'missing_in_target': sum(row.missing_in_target for row in rows),
        'mismatched': sum(row.mismatched for row in rows),
        'references_seen': sum(row.references_seen for row in rows),
        'foreign_references_in_target': sum(row.foreign_references_in_target for row in rows),
        'stale_source_references_in_target': sum(row.stale_source_references_in_target for row in rows),
        'source_docs_read': sum(row.source_docs_read for row in rows),
        'target_docs_read': sum(row.target_docs_read for row in rows),
        'count_queries': sum(row.count_queries for row in rows),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--project', required=True)
    parser.add_argument('--target-project', help='defaults to --project')
    parser.add_argument('--source', required=True)
    parser.add_argument('--target', required=True)
    parser.add_argument('--source-read-time', help='RFC3339 instant to read the source at (the export snapshot time)')
    parser.add_argument('--groups', help='comma-separated collection groups; default discovers them')
    parser.add_argument('--discover-depth', type=int, default=3)
    parser.add_argument('--discover-samples', type=int, default=5)
    parser.add_argument('--samples', type=int, default=20, help='spread sample points per group')
    parser.add_argument('--per-sample', type=int, default=5, help='documents read at each sample point')
    parser.add_argument('--full', action='store_true', help='compare every document')
    parser.add_argument('--workers', type=int, default=16)
    parser.add_argument('--json', dest='json_out')
    args = parser.parse_args(argv)

    source_db = database_path(args.project, args.source)
    target_db = database_path(args.target_project or args.project, args.target)
    if source_db == target_db:
        parser.error('source and target are the same database')

    local = threading.local()

    def api_factory() -> Api:
        if not hasattr(local, 'api'):
            local.api = Api()
        return local.api

    started = time.monotonic()
    if args.groups:
        groups = sorted({group.strip() for group in args.groups.split(',') if group.strip()})
    else:
        groups = sorted(discover_groups(Api(), source_db, args.discover_depth, args.discover_samples))
    print(f'{len(groups)} collection groups: {", ".join(groups)}', flush=True)

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        results = list(
            pool.map(
                lambda group: verify_group(
                    api_factory,
                    group,
                    source_db,
                    target_db,
                    args.source_read_time,
                    args.samples,
                    args.per_sample,
                    args.full,
                ),
                groups,
            )
        )

    for row in results:
        state = 'ok' if row.ok else 'FAIL'
        print(
            f'{state:4} {row.group}: count {row.source_count} -> {row.target_count}, compared {row.compared}, '
            f'missing {row.missing_in_target}, mismatched {row.mismatched}, refs {row.references_seen}'
            f'{", foreign refs " + str(row.foreign_references_in_target) if row.foreign_references_in_target else ""}'
            f'{", STALE source refs " + str(row.stale_source_references_in_target) if row.stale_source_references_in_target else ""}'
            f'{", error " + row.error if row.error else ""}'
        )
        for example in row.examples:
            print(f'     {example}')
    summary = summarize(results)
    summary['seconds'] = round(time.monotonic() - started, 1)
    print('summary ' + json.dumps(summary, sort_keys=True))
    print(
        f"rows scanned: source {summary['source_docs_read']} docs, target {summary['target_docs_read']} docs, "
        f"{summary['count_queries']} count queries"
    )
    if args.json_out:
        with open(args.json_out, 'w') as handle:
            json.dump({'summary': summary, 'groups': [asdict(row) for row in results]}, handle, indent=2)
    return 0 if summary['groups_failed'] == 0 else 1


if __name__ == '__main__':
    raise SystemExit(main())
