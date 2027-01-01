#!/usr/bin/env python3
"""Repair the conversation search index after failed writes. Dry-run by default; prints totals only.

In apply mode, cleanup skips entries already absent for the requested owner. Every other item is
synced to the current state of its source document through
``sync_conversation_index_after_write``, the same function the request path uses. The source document
always decides the action, never the input file: a missing or deleted source, or an account that opted out of
plaintext indexing, removes the entry, and a live source writes it. Running an item twice is harmless.

Input: one JSON object per line, ``{"uid": "...", "conversation_id": "...", "phase": "priority"}``. Phases run in
the order ``priority``, ``cleanup``, ``refresh``, and in file order inside a phase. A repeated item runs once, in
its earliest phase.

PRIVATE INPUT: the input file must live only on the operator host. Never put it, or any line of it, in a
repository, log, issue or pull request. Delete it (and the checkpoint) after the run. This script never prints an
identifier; the checkpoint holds SHA-256 item hashes and outcomes only.

``--project`` and ``--database`` name the Firestore that holds the source documents. The run refuses to start unless
they are the production database and the clients it resolved read exactly that one, because every item is missing from
any other. The backend
client settings (FIRESTORE_DATABASE_ID and the active credentials) choose the clients; the flags only check them.

Firestore reads are capped at three per item and stop before ``--max-firestore-reads``. With ``--apply``, each item's
reads are recorded in the checkpoint before they happen and count against that cap on every resume, including those of
an interrupted item. A dry-run never writes the checkpoint and never opens a Typesense connection.

The run stops, and can be resumed with the same input and checkpoint, on: consecutive Typesense timeouts, the error
rate, live search p95, live index-write timeouts, unreadable live metrics, or the read cap. Failed items are not
marked complete, so a resume retries them. ``--apply`` always checks the live metrics (Managed Prometheus, with the
token of the active ``gcloud`` account); a dry-run checks them only with ``--health-check gmp``.

TYPESENSE_HOST and TYPESENSE_API_KEY must be set even for a dry-run, because the sync skips unconfigured
environments. TYPESENSE_HOST_PORT and TYPESENSE_PROTOCOL are read as in the backend.

Example, from backend/:
  python scripts/repair_conversation_search_index.py --project based-hardware --database omi-uc1 \\
      --input /private/items.jsonl
  python scripts/repair_conversation_search_index.py --project based-hardware --database omi-uc1 \\
      --input /private/items.jsonl --checkpoint /private/items.checkpoint --apply

Exit status: 0 complete with no errors, 1 complete with errors to retry, 2 refused to start, 3 stopped early.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import asdict, dataclass
import fcntl
import hashlib
import json
import logging
import math
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Callable, Iterator, Mapping, Optional, Sequence, TextIO, cast
import urllib.parse
import urllib.request
import warnings

import typesense

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from database._client import data_plane_db, get_firestore_client
from database.operator_firestore import operator_firestore_database
from utils.conversations import recording_intervals, typesense_index
from utils.retrieval.lexical_recall import is_typesense_transient_error
from utils.staging_fence import PROD_FIRESTORE_PROJECT

PHASES = ('priority', 'cleanup', 'refresh')
CLEANUP_PHASE = PHASES.index('cleanup')
READS_PER_ITEM = 3  # Account, conversation and deletion marker.
PROGRESS_EVERY_ITEMS = 1_000
CHECKPOINT_VERSION = 2

GMP_QUERY_URL = 'https://monitoring.googleapis.com/v1/projects/{project}/location/global/prometheus/api/v1/query'
# The only latency histogram for index-backed search; the REST search route exports none.
SEARCH_P95_QUERY = (
    'histogram_quantile(0.95, sum by (le) '
    '(increase(omi_mcp_tool_duration_seconds_bucket{tool="search_conversations"}[10m])))'
)
# Calls that reached the search handler, so each also has a latency observation.
SEARCH_CALLS_QUERY = (
    'sum(increase(omi_mcp_tool_calls_total{tool="search_conversations",error_category=~"none|internal"}[10m]))'
)
# A counter child exists only after its first event. Falling back to the parent metric makes "no timeouts yet" read
# as 0 while missing telemetry still reads as no data.
WRITE_TIMEOUTS_QUERY = (
    'sum(increase(omi_fallback_total{from_mode="conversation_index_dual_write",reason="timeout"}[10m]))'
    ' or (0 * sum(increase(omi_fallback_total[10m])))'
)


class ReplayRefused(Exception):
    """The run cannot start. Messages never carry input content."""


@dataclass(frozen=True)
class Item:
    uid: str
    conversation_id: str
    phase: int
    cleanup_only: bool = True

    @property
    def key(self) -> str:
        return hashlib.sha256(f'{self.uid}\0{self.conversation_id}'.encode()).hexdigest()


@dataclass(frozen=True)
class Target:
    """The Firestore database that holds the source documents."""

    project: str
    database: str


@dataclass(frozen=True)
class Health:
    # None means no search ran in the window; there is nothing to protect or measure.
    search_p95_sec: Optional[float]
    write_timeouts_10m: float


@dataclass(frozen=True)
class Limits:
    max_firestore_reads: int = 120_000
    max_writes_per_sec: float = 5.0
    max_consecutive_timeouts: int = 3
    max_error_rate: float = 0.01
    # The error rate is measured over at least this many items, so one early error cannot stop the run.
    min_error_rate_items: int = 100
    max_search_p95_sec: float = 6.0
    max_write_timeouts_10m: float = 15.0
    health_every_items: int = 100
    health_every_sec: float = 60.0


@dataclass
class Totals:
    items: int = 0
    processed: int = 0
    skipped_checkpoint: int = 0
    skipped_unindexable: int = 0
    already_gone: int = 0
    deleted: int = 0
    upserted: int = 0
    errors: int = 0
    timeouts: int = 0
    firestore_reads: int = 0
    firestore_reads_before: int = 0
    stop_reason: str = ''

    def report(self, target: Target, *, apply: bool) -> dict[str, Any]:
        values = asdict(self)
        if not apply:
            values['would_delete'] = values.pop('deleted')
            values['would_upsert'] = values.pop('upserted')
        return {'mode': 'apply' if apply else 'dry_run', **asdict(target), **values}


HealthProbe = Callable[[], Health]


def verify_target(target: Target, clients: Sequence[Any]) -> None:
    """Refuse any database but production, named or resolved: its documents would all look missing."""
    if os.getenv('FIRESTORE_EMULATOR_HOST'):
        raise ReplayRefused('the Firestore emulator is configured')
    production = Target(PROD_FIRESTORE_PROJECT, operator_firestore_database(PROD_FIRESTORE_PROJECT))
    if target != production:
        raise ReplayRefused(f'the source must be {production.project}/{production.database}')
    for client in clients:
        resolved = Target(str(client.project), str(getattr(client, '_database')))
        if resolved != target:
            raise ReplayRefused(
                f'resolved Firestore {resolved.project}/{resolved.database}, expected {target.project}/{target.database}'
            )


def load_items(path: Path) -> list[Item]:
    """Read, validate, deduplicate and order the private input."""
    kept: dict[tuple[str, str], Item] = {}
    order: dict[tuple[str, str], int] = {}
    with path.open(encoding='utf-8') as source:
        for number, line in enumerate(source, start=1):
            if not line.strip():
                continue
            item = _parse_item(line)
            if item is None:
                raise ReplayRefused(f'input line {number} is not a valid item')
            pair = (item.uid, item.conversation_id)
            previous = kept.get(pair)
            if previous is None or item.phase < previous.phase:
                order[pair] = number
            # Preserve the earliest phase and its position, even when a later phase requires a full sync.
            phase = item.phase if previous is None else min(previous.phase, item.phase)
            cleanup_only = item.phase == CLEANUP_PHASE and (previous is None or previous.cleanup_only)
            kept[pair] = Item(item.uid, item.conversation_id, phase, cleanup_only)
    return sorted(kept.values(), key=lambda item: (item.phase, order[(item.uid, item.conversation_id)]))


def _parse_item(line: str) -> Optional[Item]:
    try:
        raw: Any = json.loads(line)
    except ValueError:
        return None
    if not isinstance(raw, dict):
        return None
    row = cast(dict[str, Any], raw)
    uid, conversation_id, phase = row.get('uid'), row.get('conversation_id'), row.get('phase')
    if not _is_document_id(uid) or not _is_document_id(conversation_id) or phase not in PHASES:
        return None
    return Item(cast(str, uid), cast(str, conversation_id), PHASES.index(phase))


def _is_document_id(value: object) -> bool:
    """A slash would address another document, and a backtick cannot be quoted in an index filter."""
    return (
        isinstance(value, str)
        and bool(value)
        and value == value.strip()
        and value not in {'.', '..'}
        and not any(char in value for char in '/`\0')
    )


class Checkpoint:
    """Append-only item hashes: one read reservation, then one outcome, per attempt."""

    def __init__(self, path: Path, items: Sequence[Item], target: Target, *, writable: bool) -> None:
        self.completed: set[str] = set()
        self.reads = 0
        self._file: Optional[TextIO] = None
        digest = hashlib.sha256('\n'.join(item.key for item in items).encode()).hexdigest()
        self._header = {'version': CHECKPOINT_VERSION, 'input': digest, **asdict(target)}
        if writable:
            descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_APPEND, 0o600)
            self._file = os.fdopen(descriptor, 'a+', encoding='utf-8')
            try:
                fcntl.flock(self._file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                self.close()
                raise ReplayRefused('checkpoint is in use by another run') from None
        try:
            self._load(path)
        except ReplayRefused:
            self.close()
            raise

    def _load(self, path: Path) -> None:
        text = path.read_text(encoding='utf-8') if path.exists() else ''
        # A crash can tear only the last line; its item is simply synced again.
        body, _, torn = text.rpartition('\n')
        if torn and self._file is not None:
            self._file.truncate(len(text.encode()) - len(torn.encode()))
        lines = body.splitlines()
        if not lines:
            self._append(self._header)
            return
        try:
            header = json.loads(lines[0])
            records = [json.loads(line) for line in lines[1:]]
            if header != self._header:
                raise ReplayRefused('checkpoint belongs to a different input or database')
            reserved = 0
            for record in records:
                if 'reserved' in record:
                    reserved = int(record['reserved'])
                    self.reads += reserved
                    continue
                # The outcome settles its reservation; an interrupted attempt has none and stays charged in full.
                self.reads += int(record['reads']) - reserved
                if record['outcome'] != 'error':
                    self.completed.add(str(record['item']))
        except (KeyError, TypeError, ValueError):
            raise ReplayRefused('checkpoint is not readable') from None

    def reserve(self, item: Item) -> None:
        """Durably charge one item's reads before any of them happens."""
        self._append({'item': item.key, 'reserved': READS_PER_ITEM})

    def record(self, item: Item, outcome: str, reads: int) -> None:
        self._append({'item': item.key, 'outcome': outcome, 'reads': reads})

    def _append(self, record: Mapping[str, object]) -> None:
        if self._file is None:
            return
        self._file.write(json.dumps(record) + '\n')
        self._file.flush()
        os.fsync(self._file.fileno())

    def close(self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None


class ReadMeter:
    """Counts document reads and refuses any read past the limit."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.count = 0
        self.failed = False

    def take(self) -> None:
        if self.count >= self.limit:
            raise RuntimeError('firestore read cap reached')
        self.count += 1


class MeteredFirestore:
    """The document-read surface the index sync uses, with every read metered."""

    def __init__(self, target: Any, meter: ReadMeter) -> None:
        self._target = target
        self._meter = meter

    def collection(self, name: str) -> MeteredFirestore:
        return MeteredFirestore(self._target.collection(name), self._meter)

    def document(self, name: str) -> MeteredFirestore:
        return MeteredFirestore(self._target.document(name), self._meter)

    def get(self, *args: Any, **kwargs: Any) -> Any:
        try:
            self._meter.take()
            snapshot = self._target.get(*args, **kwargs)
            row = snapshot.to_dict() or {}
            # The bounded replay cannot authorize additional source, pairing or multipart reads.
            if (
                row.get('v3_recording_ids')
                or row.get('claims')
                or row.get('capture_time_trust') == 'untrusted'
                or isinstance(row.get('transcript_segments'), dict)
                or row.get('transcript_segments_compressed')
                or recording_intervals.needs_evidence(row)
            ):
                raise RuntimeError('Disclosure requires additional reads')
            return snapshot
        except Exception:
            self._meter.failed = True
            raise


class ObservedIndex:
    """Records the index operation one sync chose, and performs it only when given a real client."""

    def __init__(self, client: Any = None, clock: Callable[[], float] = time.monotonic) -> None:
        self._client = client
        self._clock = clock
        self.sent_at: Optional[float] = None
        self.operation: Optional[str] = None
        self.error: Optional[Exception] = None

    @property
    def collections(self) -> Mapping[str, Any]:
        return {typesense_index.CONVERSATION_TYPESENSE_COLLECTION: self}

    @property
    def documents(self) -> ObservedIndex:
        return self

    def reset(self) -> None:
        self.operation = None
        self.error = None

    def needs_cleanup(self, item: Item) -> bool:
        self.sent_at = self._clock()
        try:
            documents = self._client.collections[typesense_index.CONVERSATION_TYPESENSE_COLLECTION].documents
            doc = documents[item.conversation_id].retrieve()
            if not isinstance(doc, dict):
                raise TypeError('unexpected index response')
            owner = cast(dict[str, Any], doc).get('userId')
            return not (isinstance(owner, str) and owner and owner != item.uid)
        except Exception as exc:  # noqa: BLE001 - every lookup failure must settle as absent or retryable
            if not typesense_index._is_object_not_found(exc):  # pyright: ignore[reportPrivateUsage]
                self.error = exc
            return False

    def upsert(self, document: Mapping[str, Any]) -> Any:
        return self._perform('upsert', document)

    def delete(self, params: Mapping[str, Any]) -> Any:
        return self._perform('delete', params)

    def _perform(self, operation: str, argument: Mapping[str, Any]) -> Any:
        self.operation = operation
        if self._client is None:
            return {}
        documents = self._client.collections[typesense_index.CONVERSATION_TYPESENSE_COLLECTION].documents
        self.sent_at = self._clock()
        try:
            return getattr(documents, operation)(argument)
        except Exception as exc:
            self.error = exc
            raise


@contextmanager
def _index_client(index: ObservedIndex) -> Iterator[None]:
    # The module resolves its client through this function on every call; it is the seam its own tests replace.
    original = getattr(typesense_index, '_typesense_client')
    setattr(typesense_index, '_typesense_client', lambda: index)
    try:
        yield
    finally:
        setattr(typesense_index, '_typesense_client', original)


@contextmanager
def silenced_logs() -> Iterator[None]:
    """Drop every log record and warning: library and index messages can name the item they failed on."""
    previous = logging.root.manager.disable
    logging.disable(sys.maxsize)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            yield
    finally:
        logging.disable(previous)


def _health_stop(probe: HealthProbe, limits: Limits) -> Optional[str]:
    try:
        health = probe()
    except Exception:
        # Writing without sight of the live service is the case this guard exists for.
        return 'health_unavailable'
    if health.search_p95_sec is not None and health.search_p95_sec > limits.max_search_p95_sec:
        return 'search_p95'
    if health.write_timeouts_10m > limits.max_write_timeouts_10m:
        return 'index_write_timeouts'
    return None


def replay(
    items: Sequence[Item],
    *,
    firestore_client: Any,
    policy_client: Any,
    typesense_client: Any = None,
    apply: bool = False,
    checkpoint: Optional[Checkpoint] = None,
    health_probe: Optional[HealthProbe] = None,
    limits: Limits = Limits(),
    progress: Callable[[Totals], None] = lambda totals: None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> Totals:
    """Sync items one at a time until done or a limit stops the run."""
    if apply and (typesense_client is None or checkpoint is None or health_probe is None):
        raise ReplayRefused('apply needs an index client, a checkpoint and a health check')
    if not typesense_index.conversation_index_writes_enabled():
        raise ReplayRefused('conversation index writes are unconfigured or disabled')
    done = checkpoint.completed if checkpoint else set[str]()
    reads_before = checkpoint.reads if checkpoint and apply else 0
    totals = Totals(items=len(items), firestore_reads_before=reads_before)
    meter = ReadMeter(max(0, limits.max_firestore_reads - reads_before))
    index = ObservedIndex(typesense_client if apply else None, clock)
    firestore = MeteredFirestore(firestore_client, meter)
    policy = MeteredFirestore(policy_client, meter)
    consecutive_timeouts = 0
    next_health_at = clock()
    items_since_health = 0

    def pace() -> None:
        if index.sent_at is not None:
            wait = index.sent_at + 1 / limits.max_writes_per_sec - clock()
            if wait > 0:
                sleep(wait)

    try:
        with silenced_logs(), _index_client(index):
            for item in items:
                if item.key in done:
                    totals.skipped_checkpoint += 1
                    continue
                if meter.count + READS_PER_ITEM > meter.limit:
                    totals.stop_reason = 'firestore_read_cap'
                    break
                if health_probe and (clock() >= next_health_at or items_since_health >= limits.health_every_items):
                    stop = _health_stop(health_probe, limits)
                    if stop:
                        totals.stop_reason = stop
                        break
                    next_health_at = clock() + limits.health_every_sec
                    items_since_health = 0
                index.reset()
                pace()
                cleanup = (
                    apply
                    and item.phase == CLEANUP_PHASE
                    and item.cleanup_only
                    # The SDK inserts the ID directly into the retrieval URL.
                    and urllib.parse.quote(item.conversation_id, safe='') == item.conversation_id
                )
                needs_sync = not cleanup or index.needs_cleanup(item)
                if cleanup and needs_sync:
                    pace()  # Wait before reading the source so it stays fresh until the write.
                if checkpoint and apply:
                    # Each v2 outcome settles one reservation, including zero-read attempts.
                    checkpoint.reserve(item)

                meter.failed = False
                reads_at_start = meter.count
                synced = False
                if needs_sync:
                    synced = typesense_index.sync_conversation_index_after_write(
                        item.uid,
                        item.conversation_id,
                        firestore_client=firestore,
                        db_client=policy,
                        record_retry=False,  # the checkpoint already keeps failed items for a resume
                    )
                reads = meter.count - reads_at_start
                timed_out = index.error is not None and not synced and is_typesense_transient_error(index.error)
                if not needs_sync and index.error is None:
                    outcome = 'already_gone'
                    totals.already_gone += 1
                elif synced and index.operation == 'delete':
                    outcome = 'deleted'
                    totals.deleted += 1
                elif synced and index.operation == 'upsert':
                    outcome = 'upserted'
                    totals.upserted += 1
                elif index.operation is None and reads == READS_PER_ITEM and not meter.failed:
                    # Read cleanly, but the source has no usable creation time; a retry cannot change that.
                    outcome = 'unindexable'
                    totals.skipped_unindexable += 1
                else:
                    outcome = 'error'
                    totals.errors += 1
                    totals.timeouts += timed_out
                totals.processed += 1
                totals.firestore_reads = meter.count
                items_since_health += 1
                if checkpoint and apply:
                    checkpoint.record(item, outcome, reads)
                if cleanup or index.operation:
                    consecutive_timeouts = consecutive_timeouts + 1 if timed_out else 0
                if consecutive_timeouts >= limits.max_consecutive_timeouts:
                    totals.stop_reason = 'consecutive_timeouts'
                    break
                if totals.errors / max(totals.processed, limits.min_error_rate_items) > limits.max_error_rate:
                    totals.stop_reason = 'error_rate'
                    break
                if totals.processed % PROGRESS_EVERY_ITEMS == 0:
                    progress(totals)
            else:
                totals.stop_reason = 'complete'
    except KeyboardInterrupt:
        totals.stop_reason = 'interrupted'
    totals.firestore_reads = meter.count
    return totals


def parse_vector(payload: Any) -> Optional[float]:
    """The single value of an instant PromQL query; None when there is no series or no observation."""
    if payload['status'] != 'success' or payload['data']['resultType'] != 'vector':
        raise ValueError('unexpected metrics response')
    rows = payload['data']['result']
    if not rows:
        return None
    if len(rows) != 1:
        raise ValueError('unexpected metrics series')
    value = float(rows[0]['value'][1])
    return None if math.isnan(value) else value


def _gmp_query(project: str, token: str, query: str) -> Optional[float]:
    request = urllib.request.Request(
        GMP_QUERY_URL.format(project=project) + '?' + urllib.parse.urlencode({'query': query}),
        headers={'Authorization': 'Bearer ' + token},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return parse_vector(json.load(response))


def gmp_probe(project: str) -> Health:
    """Read both live guards from Managed Prometheus. Raises when the telemetry itself is missing."""
    # A new token each time: the run can outlast one token.
    token = subprocess.run(
        ['gcloud', 'auth', 'print-access-token', '--quiet'], check=True, capture_output=True, text=True, timeout=60
    ).stdout.strip()
    write_timeouts = _gmp_query(project, token, WRITE_TIMEOUTS_QUERY)
    if write_timeouts is None:
        raise ValueError('index write telemetry is missing')
    search_p95 = _gmp_query(project, token, SEARCH_P95_QUERY)
    if search_p95 is None and (_gmp_query(project, token, SEARCH_CALLS_QUERY) or 0) > 0:
        raise ValueError('search latency telemetry is missing')
    return Health(search_p95_sec=search_p95, write_timeouts_10m=write_timeouts)


def build_typesense_client(timeout_sec: float) -> Any:
    """One attempt per write: SDK retries would multiply load on a slow host and hide its timeouts."""
    return typesense.Client(
        {
            'nodes': [
                {
                    'host': os.getenv('TYPESENSE_HOST'),
                    'port': os.getenv('TYPESENSE_HOST_PORT'),
                    'protocol': os.getenv('TYPESENSE_PROTOCOL', 'https'),
                }
            ],
            'api_key': os.getenv('TYPESENSE_API_KEY'),
            'connection_timeout_seconds': timeout_sec,
            'num_retries': 0,
            'retry_interval_seconds': 0,
        }
    )


def _positive_float(value: str) -> float:
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError('must be a positive number')
    return number


def _positive_int(value: str) -> int:
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError('must be a positive integer')
    return number


def build_parser() -> argparse.ArgumentParser:
    defaults = Limits()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--input', type=Path, required=True, help='private JSONL file; keep on this host, then delete')
    parser.add_argument('--project', required=True, help='Firestore project that must hold the source documents')
    parser.add_argument('--database', required=True, help='Firestore database that must hold the source documents')
    parser.add_argument('--checkpoint', type=Path, help='resume file (hashes only); required with --apply')
    parser.add_argument('--apply', action='store_true', help='write to the index; without it nothing is written')
    parser.add_argument('--max-firestore-reads', type=_positive_int, default=defaults.max_firestore_reads)
    parser.add_argument('--max-writes-per-sec', type=_positive_float, default=defaults.max_writes_per_sec)
    parser.add_argument('--write-timeout-sec', type=_positive_float, default=5.0)
    parser.add_argument('--max-consecutive-timeouts', type=_positive_int, default=defaults.max_consecutive_timeouts)
    parser.add_argument('--max-error-rate', type=_positive_float, default=defaults.max_error_rate)
    parser.add_argument('--min-error-rate-items', type=_positive_int, default=defaults.min_error_rate_items)
    parser.add_argument('--health-check', choices=('gmp', 'none'), help='default: gmp with --apply, otherwise none')
    parser.add_argument('--gmp-project', default='based-hardware')
    parser.add_argument('--max-search-p95-sec', type=_positive_float, default=defaults.max_search_p95_sec)
    parser.add_argument('--max-write-timeouts-10m', type=_positive_float, default=defaults.max_write_timeouts_10m)
    parser.add_argument('--health-every-items', type=_positive_int, default=defaults.health_every_items)
    parser.add_argument('--health-every-sec', type=_positive_float, default=defaults.health_every_sec)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    apply = bool(args.apply)
    if apply and args.checkpoint is None:
        parser.error('--apply requires --checkpoint')
    if apply and args.health_check == 'none':
        parser.error('--apply requires the live health check')
    limits = Limits(
        max_firestore_reads=args.max_firestore_reads,
        max_writes_per_sec=args.max_writes_per_sec,
        max_consecutive_timeouts=args.max_consecutive_timeouts,
        max_error_rate=args.max_error_rate,
        min_error_rate_items=args.min_error_rate_items,
        max_search_p95_sec=args.max_search_p95_sec,
        max_write_timeouts_10m=args.max_write_timeouts_10m,
        health_every_items=args.health_every_items,
        health_every_sec=args.health_every_sec,
    )

    target = Target(args.project, args.database)

    def show(totals: Totals) -> None:
        print(json.dumps(totals.report(target, apply=apply)), flush=True)

    checkpoint: Optional[Checkpoint] = None
    try:
        items = load_items(args.input)
        firestore_client = get_firestore_client()
        verify_target(target, (firestore_client, data_plane_db))
        if args.checkpoint is not None:
            checkpoint = Checkpoint(args.checkpoint, items, target, writable=apply)
        totals = replay(
            items,
            firestore_client=firestore_client,
            policy_client=data_plane_db,
            typesense_client=build_typesense_client(args.write_timeout_sec) if apply else None,
            apply=apply,
            checkpoint=checkpoint,
            health_probe=(lambda: gmp_probe(args.gmp_project)) if apply or args.health_check == 'gmp' else None,
            limits=limits,
            progress=show,
        )
    except ReplayRefused as exc:
        print(f'refused: {exc}', file=sys.stderr)
        return 2
    except Exception as exc:
        # The message or traceback could name an item, so only the type is shown.
        print(f'refused: {type(exc).__name__}', file=sys.stderr)
        return 2
    finally:
        if checkpoint is not None:
            checkpoint.close()
    show(totals)
    if totals.stop_reason != 'complete':
        return 3
    return 1 if totals.errors else 0


if __name__ == '__main__':
    raise SystemExit(main())
