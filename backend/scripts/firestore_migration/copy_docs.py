#!/usr/bin/env python3
"""Copy every document of a Firestore database at one read time into another database (SCA-6184).

Managed export/import moves about 0.75-1.45k docs/s into a fresh database whatever we change (measured in
dev, 2026-12-03), so it cannot move prod in a night. This copier reads the source at one PITR read time and
writes the target with batchWrite. In dev it reached ~9.5k docs/s from one process and ~14.7k from four once
the target's key ranges were warm.

Each collection group from ``--groups-file`` is split into segments with partitionQuery at the read time. The
segment plan is written to ``--plan`` once and read by every shard (``--shard K/N``, or Cloud Run's
CLOUD_RUN_TASK_INDEX/COUNT), so the shards together cover the plan exactly once. A worker scans its segment in
name order at the read time, rebases each document name and every reference to the source database onto
the target, and writes full documents (overwrite, no field mask). Like import, target create/update times
are new. In-flight batchWrites are throttled by an additive-increase/multiplicative-decrease limit on the
share of retryable write statuses: a cold target answers too many writes with ABORTED.

``--delete-extras`` also lists, per segment, target documents that do not exist in the source at the read time
(a re-copy over an earlier copy) and reports their count and a sample; it deletes nothing on its own. Deleting
them needs ``--apply-deletes`` plus ``--max-deletes``, and is meant only while nothing else writes the target
(the freeze). A segment deletes nothing and fails when its extras would pass the cap, or when any of them was
written to the target after the read time (another writer); each delete carries the scanned updateTime as a
precondition, so a document changed after the scan is not deleted. Run the report first and
compare its count with what the freeze should have removed. Batches are bounded by count and bytes. Finished
segments are appended to ``--done-file``, whose first line names the plan; a rerun skips them, and a done file
from another plan is refused. The source is only read.

    python -m scripts.firestore_migration.copy_docs --project based-hardware-dev --source '(default)' \
        --target rh-copy --read-time 2026-12-02T22:25:00Z --groups-file groups.txt \
        --plan plan.json --done-file done.txt [--shard 0/4] [--delete-extras [--apply-deletes --max-deletes N]]

Prints rows scanned (source documents read), documents written and deleted, and the write rate every 30s.
Exits 1 when any document or segment failed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any, Callable, Iterator, Mapping

from scripts.firestore_migration.rest import Api, FirestoreRestError, database_path
from scripts.firestore_migration.verify import PAGE, bounded_query, partition_cursors, run_query, scan, segments

WRITE_BATCH = 500
# batchWrite's request limit is 10 MiB; JSON is larger than the wire form, so a JSON budget under it is safe.
# Some rows sit at the 1 MiB document ceiling (conversations), so 500 of them would not fit in one call.
WRITE_BYTES = 8 * 1024 * 1024
# DEADLINE_EXCEEDED, RESOURCE_EXHAUSTED, ABORTED, INTERNAL, UNAVAILABLE
RETRY_CODES = frozenset({4, 8, 10, 13, 14})
WRITE_ATTEMPTS = 8


def rebase_value(value: Any, source_db: str, target_db: str) -> Any:
    """A Firestore value with references to the source database pointed at the target; others unchanged."""

    if isinstance(value, dict):
        if len(value) == 1 and isinstance(value.get('referenceValue'), str):
            reference = value['referenceValue']
            prefix = source_db + '/documents/'
            if reference.startswith(prefix):
                return {'referenceValue': target_db + '/documents/' + reference[len(prefix) :]}
            return value
        return {key: rebase_value(item, source_db, target_db) for key, item in value.items()}
    if isinstance(value, list):
        return [rebase_value(item, source_db, target_db) for item in value]
    return value


def rebase_name(name: str, source_db: str, target_db: str) -> str:
    prefix = source_db + '/documents/'
    if not name.startswith(prefix):
        raise ValueError(f'{name} is not a document of {source_db}')
    return target_db + '/documents/' + name[len(prefix) :]


def target_write(document: Mapping[str, Any], source_db: str, target_db: str) -> dict[str, Any]:
    return {
        'update': {
            'name': rebase_name(document['name'], source_db, target_db),
            'fields': rebase_value(document.get('fields', {}), source_db, target_db),
        }
    }


def write_name(write: Mapping[str, Any]) -> str:
    return write['update']['name'] if 'update' in write else write['delete']


class Throttle:
    """An in-flight batchWrite limit, judged once per window on the share of retried writes.

    Above ``high`` it backs off by a quarter; below ``low`` it grows by a fifth (at least one), up to
    ``maximum``. Retries cost only a resend, so a few percent is healthy: a fixed 32 writers ran clean at
    ~4% retried on a cold dev target, while 128 thrashed with most writes ABORTED.
    """

    def __init__(
        self,
        start: int,
        maximum: int,
        *,
        window: float = 15.0,
        low: float = 0.05,
        high: float = 0.15,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.limit = max(1, min(start, maximum))
        self.maximum = maximum
        self.window, self.low, self.high, self.clock = window, low, high, clock
        self.in_flight = 0
        self.ok = 0
        self.retried = 0
        self.window_start = clock()
        self.cond = threading.Condition()

    def acquire(self) -> None:
        with self.cond:
            while self.in_flight >= self.limit:
                self.cond.wait(1.0)
            self.in_flight += 1

    def release(self, ok: int, retried: int) -> None:
        with self.cond:
            self.in_flight -= 1
            self.ok += ok
            self.retried += retried
            self._adjust()
            self.cond.notify_all()

    def _adjust(self) -> None:
        now = self.clock()
        total = self.ok + self.retried
        if now - self.window_start < self.window or not total:
            return
        ratio = self.retried / total
        if ratio > self.high:
            self.limit = max(1, self.limit * 3 // 4)
        elif ratio < self.low:
            self.limit = min(self.maximum, self.limit + max(1, self.limit // 5))
        self.ok = self.retried = 0
        self.window_start = now


@dataclass
class Stats:
    read: int = 0
    written: int = 0
    deleted: int = 0
    retried: int = 0
    names_read: int = 0
    segments_done: int = 0
    extras_found: int = 0
    extras_sample: list[str] = field(default_factory=list)
    codes: dict[int, int] = field(default_factory=dict)
    failed: list[str] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    def add(self, **counts: int) -> None:
        with self.lock:
            for key, value in counts.items():
                setattr(self, key, getattr(self, key) + value)


def write_batch(
    api: Api,
    target_db: str,
    writes: list[dict[str, Any]],
    stats: Stats,
    throttle: Throttle,
    *,
    attempts: int = WRITE_ATTEMPTS,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """batchWrite, retrying only the writes the server answered with a retryable status."""

    pending = writes
    for attempt in range(1, attempts + 1):
        throttle.acquire()
        try:
            response = api.request('POST', f'{target_db}/documents:batchWrite', body={'writes': pending})
        except FirestoreRestError:
            throttle.release(0, len(pending))
            raise
        statuses = response.get('status') or [{} for _ in pending]
        retry: list[dict[str, Any]] = []
        written = deleted = 0
        for write, status in zip(pending, statuses):
            code = status.get('code', 0)
            if code:
                with stats.lock:
                    stats.codes[code] = stats.codes.get(code, 0) + 1
            if code in RETRY_CODES:
                retry.append(write)
            elif code:
                with stats.lock:
                    stats.failed.append(f'{write_name(write)}: {status}')
            elif 'update' in write:
                written += 1
            else:
                deleted += 1
        throttle.release(written + deleted, len(retry))
        stats.add(written=written, deleted=deleted, retried=len(retry))
        if not retry:
            return
        pending = retry
        sleep(min(30.0, 0.5 * 2**attempt) * (0.5 + random.random() / 2))
    with stats.lock:
        stats.failed.extend(f'{write_name(w)}: retries exhausted' for w in pending)


def scan_names(api: Api, database: str, group: str, start, end, read_time: str | None) -> Iterator[tuple[str, str]]:
    """(name, updateTime) of each document of one segment in name order (keys only)."""

    cursor, first = start, True
    while True:
        query = bounded_query(group, None, end)
        query['select'] = {'fields': [{'fieldPath': '__name__'}]}
        if cursor is not None:
            query['startAt'] = {'values': cursor['values'], 'before': first}
        query['limit'] = PAGE
        documents = run_query(api, database, query, read_time)
        for document in documents:
            yield document['name'], document.get('updateTime', '')
        if len(documents) < PAGE:
            return
        cursor = {'values': [{'referenceValue': documents[-1]['name']}]}
        first = False


def extras_in_target(
    source_names: set[str], target_docs: Iterator[tuple[str, str]], source_db: str, target_db: str
) -> list[tuple[str, str]]:
    """(name, updateTime) of target documents of a segment that the source does not have at the read time."""

    wanted = {rebase_name(name, source_db, target_db) for name in source_names}
    return [(name, updated) for name, updated in target_docs if name not in wanted]


def instant(value: str) -> datetime:
    """An RFC 3339 timestamp (Firestore gives up to nanoseconds) as an aware datetime, to microseconds."""

    head, _, tail = value.rstrip('Z').partition('.')
    fraction = (tail + '000000')[:6]
    return datetime.fromisoformat(f'{head}.{fraction}+00:00')


@dataclass
class Plan:
    source: str
    target: str
    read_time: str
    groups: list[str]
    segments: list[list[Any]]  # [group, start cursor or None, end cursor or None]

    def fingerprint(self) -> str:
        return hashlib.sha256(json.dumps(asdict(self), sort_keys=True).encode()).hexdigest()[:16]


def load_or_make_plan(
    path: str | None,
    api: Api,
    source_db: str,
    target_db: str,
    read_time: str,
    groups: list[tuple[str, int]],
    docs_per_partition: int,
) -> Plan:
    names = sorted(group for group, _ in groups)
    if path and os.path.exists(path):
        with open(path) as handle:
            stored = json.load(handle)
        plan = Plan(
            stored['source'], stored['target'], stored['read_time'], stored.get('groups', []), stored['segments']
        )
        if (plan.source, plan.target, plan.read_time) != (source_db, target_db, read_time):
            raise SystemExit(
                f'plan {path} is for {plan.source} -> {plan.target} at {plan.read_time}, '
                f'not {source_db} -> {target_db} at {read_time}'
            )
        if sorted(plan.groups) != names:
            raise SystemExit(f'plan {path} was built from other collection groups than --groups-file; make a new plan')
        if not plan.segments:
            raise SystemExit(f'plan {path} has no segments')
        return plan
    work: list[list[Any]] = []
    for group, count in sorted(groups, key=lambda g: -g[1]):
        partitions = max(1, min(4096, count // docs_per_partition))
        for start, end in segments(partition_cursors(api, source_db, group, partitions, read_time)):
            work.append([group, start, end])
    random.Random(7).shuffle(work)  # spread concurrent writes across groups and key ranges
    if not work:
        raise SystemExit('the plan has no segments: --groups-file lists no collection groups')
    plan = Plan(source_db, target_db, read_time, names, work)
    if path:
        temporary = f'{path}.{os.getpid()}.tmp'
        with open(temporary, 'w') as handle:
            json.dump(asdict(plan), handle)
        os.replace(temporary, path)  # shards started together never read a half-written plan
    return plan


def shard_indexes(total: int, shard: int, shards: int) -> list[int]:
    if not 0 <= shard < shards:
        raise ValueError(f'shard {shard} is not in 0..{shards - 1}')
    return [index for index in range(total) if index % shards == shard]


def parse_shard(value: str | None) -> tuple[int, int]:
    if value:
        k, n = value.split('/')
        return int(k), int(n)
    return int(os.environ.get('CLOUD_RUN_TASK_INDEX', 0)), int(os.environ.get('CLOUD_RUN_TASK_COUNT', 1))


def read_done(path: str | None, fingerprint: str) -> set[int]:
    """Finished segment indexes of this plan. The file's first line names the plan it belongs to; a done file
    from another plan (another read time, target or group list) is refused rather than skipping its indexes."""

    if not path:
        return set()
    header = f'# plan {fingerprint}\n'
    try:
        with open(path, 'x') as handle:  # exclusive: shards starting together write the header once
            handle.write(header)
    except FileExistsError:
        pass
    with open(path) as handle:
        lines = handle.readlines()
    if not lines or lines[0] != header:
        found = lines[0].strip() if lines else 'an empty file'
        raise SystemExit(f'done file {path} belongs to {found}, not plan {fingerprint}; use a new done file')
    return {int(line) for line in lines[1:] if line.strip()}


class DeleteBudget:
    """A cap on deletes across all segments of a process, reserved before any delete is sent."""

    def __init__(self, maximum: int):
        self.maximum = maximum
        self.reserved = 0
        self.lock = threading.Lock()

    def reserve(self, count: int) -> bool:
        with self.lock:
            if self.reserved + count > self.maximum:
                return False
            self.reserved += count
            return True


def copy_segment(
    api: Api,
    plan: Plan,
    segment: list[Any],
    stats: Stats,
    throttle: Throttle,
    find_extras: bool,
    deletes: DeleteBudget | None,
) -> None:
    """Copy one segment. With ``find_extras``, list target names in the segment the source lacks; with a delete
    budget as well, delete them."""

    group, start, end = segment
    source_names: set[str] = set()
    batch: list[dict[str, Any]] = []
    batch_bytes = 0
    for document in scan(api, plan.source, group, start, end, plan.read_time, None):
        write = target_write(document, plan.source, plan.target)
        size = len(json.dumps(write, separators=(',', ':')))
        if batch and (len(batch) == WRITE_BATCH or batch_bytes + size > WRITE_BYTES):
            write_batch(api, plan.target, batch, stats, throttle)
            batch, batch_bytes = [], 0
        batch.append(write)
        batch_bytes += size
        if find_extras:
            source_names.add(document['name'])
        stats.add(read=1)
    if batch:
        write_batch(api, plan.target, batch, stats, throttle)
    if not find_extras:
        return

    def rebased(cursor):
        return None if cursor is None else rebase_value(cursor, plan.source, plan.target)

    def counted(docs: Iterator[tuple[str, str]]) -> Iterator[tuple[str, str]]:
        for doc in docs:
            stats.add(names_read=1)
            yield doc

    target_docs = scan_names(api, plan.target, group, rebased(start), rebased(end), None)
    extras = extras_in_target(source_names, counted(target_docs), plan.source, plan.target)
    if not extras:
        return
    with stats.lock:
        stats.extras_found += len(extras)
        room = 20 - len(stats.extras_sample)
        stats.extras_sample.extend(name for name, _ in extras[: max(0, room)])
    if deletes is None:
        return  # report only
    # A leftover from an earlier copy was last written to the target before this snapshot's read time. A target
    # document written after it came from some other writer (the target is not quiet), so delete nothing here.
    cutoff = instant(plan.read_time)
    newer = [name for name, updated in extras if not updated or instant(updated) >= cutoff]
    if newer:
        raise ValueError(
            f'{len(newer)} target-only documents were written after the read time (e.g. {newer[0]}); '
            'something else writes the target, nothing deleted here'
        )
    if not deletes.reserve(len(extras)):
        raise ValueError(f'{len(extras)} extras would pass --max-deletes {deletes.maximum}; nothing deleted here')
    for offset in range(0, len(extras), WRITE_BATCH):
        # The precondition refuses the delete if the document changed after the scan (FAILED_PRECONDITION).
        writes = [
            {'delete': name, 'currentDocument': {'updateTime': updated}}
            for name, updated in extras[offset : offset + WRITE_BATCH]
        ]
        write_batch(api, plan.target, writes, stats, throttle)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--project', required=True)
    parser.add_argument('--target-project', help='defaults to --project')
    parser.add_argument('--source', required=True, help="source database id, e.g. '(default)'")
    parser.add_argument('--target', required=True, help='target database id')
    parser.add_argument('--read-time', required=True, help='RFC 3339; a whole minute when older than 1h (PITR)')
    parser.add_argument('--groups-file', required=True, help='one collection group per line, doc count after it')
    parser.add_argument('--plan', help='segment plan: written if missing, else read, so every shard shares it')
    parser.add_argument('--done-file', help='finished segment indexes are appended here and skipped on rerun')
    parser.add_argument('--shard', help='K/N; default CLOUD_RUN_TASK_INDEX/CLOUD_RUN_TASK_COUNT or 0/1')
    parser.add_argument('--docs-per-partition', type=int, default=5000)
    parser.add_argument('--workers', type=int, default=64, help='scan threads and the in-flight write ceiling')
    parser.add_argument('--start-concurrency', type=int, default=16, help='initial in-flight batchWrite limit')
    parser.add_argument(
        '--delete-extras', action='store_true', help='list target docs missing from the source (report only)'
    )
    parser.add_argument('--apply-deletes', action='store_true', help='with --delete-extras: delete them')
    parser.add_argument(
        '--max-deletes',
        type=int,
        help='required with --apply-deletes: a segment whose extras would pass this total deletes nothing and fails',
    )
    parser.add_argument('--max-segments', type=int, help='copy at most this many segments (smoke test)')
    parser.add_argument('--allow-default-target', action='store_true', help="allow writing a '(default)' target")
    parser.add_argument('--json', dest='json_out')
    args = parser.parse_args(argv)

    source_db = database_path(args.project, args.source)
    target_db = database_path(args.target_project or args.project, args.target)
    if source_db == target_db:
        parser.error('source and target are the same database')
    if args.target == '(default)' and not args.allow_default_target:
        parser.error("refusing to write a '(default)' target without --allow-default-target")
    if args.apply_deletes and not (args.delete_extras and args.max_deletes is not None):
        parser.error('--apply-deletes needs --delete-extras and --max-deletes')
    groups: list[tuple[str, int]] = []
    with open(args.groups_file) as handle:
        for line in handle:
            parts = line.split()
            if not parts:
                continue
            if len(parts) < 2 or not parts[1].isdigit():
                parser.error(f'--groups-file line {line.strip()!r} needs a document count (it sizes the partitions)')
            groups.append((parts[0], int(parts[1])))
    shard, shards = parse_shard(args.shard)

    started = time.monotonic()
    plan = load_or_make_plan(args.plan, Api(), source_db, target_db, args.read_time, groups, args.docs_per_partition)
    done = read_done(args.done_file, plan.fingerprint())
    pending = [i for i in shard_indexes(len(plan.segments), shard, shards) if i not in done]
    if args.max_segments is not None:
        pending = pending[: args.max_segments]
    print(
        f'{len(plan.groups)} groups, {len(plan.segments)} segments in plan {plan.fingerprint()}; shard {shard}/{shards}: '
        f'{len(pending)} to copy, {len(done)} already done',
        flush=True,
    )

    local = threading.local()

    def api() -> Api:
        if not hasattr(local, 'api'):
            local.api = Api()
        return local.api

    stats = Stats()
    throttle = Throttle(args.start_concurrency, args.workers)
    deletes = DeleteBudget(args.max_deletes) if args.apply_deletes else None
    stop = threading.Event()
    done_lock = threading.Lock()

    def report() -> None:
        last_t, last_w = time.monotonic(), 0
        while not stop.wait(30):
            now, written = time.monotonic(), stats.written
            print(
                f'{time.strftime("%H:%M:%S")} read {stats.read} written {written} deleted {stats.deleted} '
                f'({(written - last_w) / (now - last_t):.0f}/s now, {written / (now - started):.0f}/s avg) '
                f'segments {stats.segments_done}/{len(pending)} limit {throttle.limit} retried {stats.retried} '
                f'failed {len(stats.failed)} codes {dict(stats.codes)}',
                flush=True,
            )
            last_t, last_w = now, written

    def run(index: int) -> None:
        failed_before = len(stats.failed)
        copy_segment(api(), plan, plan.segments[index], stats, throttle, args.delete_extras, deletes)
        stats.add(segments_done=1)
        if args.done_file and len(stats.failed) == failed_before:
            with done_lock, open(args.done_file, 'a') as handle:
                handle.write(f'{index}\n')

    reporter = threading.Thread(target=report, daemon=True)
    reporter.start()
    errors: list[str] = []
    with ThreadPoolExecutor(args.workers) as pool:
        futures = {pool.submit(run, index): index for index in pending}
        for future in as_completed(futures):
            try:
                future.result()
            except Exception as error:  # noqa: BLE001 - record every segment failure; the summary must still print
                errors.append(f'segment {futures[future]} ({plan.segments[futures[future]][0]}): {error!r}')
    stop.set()
    seconds = time.monotonic() - started
    summary = {
        'source': source_db,
        'target': target_db,
        'read_time': args.read_time,
        'shard': f'{shard}/{shards}',
        'segments': len(pending),
        'segments_done': stats.segments_done,
        'docs_read': stats.read,
        'docs_written': stats.written,
        'docs_deleted': stats.deleted,
        'extras_found': stats.extras_found,
        'extras_sample': stats.extras_sample,
        'deletes_applied': args.apply_deletes,
        'target_names_read': stats.names_read,
        'writes_retried': stats.retried,
        'write_status_codes': stats.codes,
        'docs_failed': len(stats.failed),
        'segment_errors': len(errors),
        'seconds': round(seconds, 1),
        'docs_per_s': round(stats.written / seconds) if seconds else None,
        'final_limit': throttle.limit,
    }
    print('summary ' + json.dumps(summary, sort_keys=True))
    print(
        f'rows scanned: source {stats.read} docs at {args.read_time}, target {stats.names_read} names; '
        f'writes {stats.written + stats.deleted}'
    )
    for line in (errors + stats.failed)[:20]:
        print('ERROR', line, file=sys.stderr)
    if args.json_out:
        with open(args.json_out, 'w') as handle:
            json.dump({'summary': summary, 'errors': errors, 'failed': stats.failed[:1000]}, handle, indent=2)
    return 1 if errors or stats.failed else 0


if __name__ == '__main__':
    raise SystemExit(main())
