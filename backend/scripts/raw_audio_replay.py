#!/usr/bin/env python3
# LIFECYCLE: permanent
"""Replay playback spans and batch units without the ``chunks/`` PCM copy.

For each listed conversation the production readers build playback parts and
batch units three times over one snapshot of storage: as today, with ``chunks/``
hidden, and with Pusher's PCM packs in ``raw-live/`` hidden too, which leaves
only Listen's original packs. The report compares the last two with the first.

Read-only: the readers receive a storage client that has no write method, and
every list page, object, byte and route document is charged to a budget before
it is requested. Output is aggregate JSON; it never contains an owner,
conversation, path, exception text or audio.

Input is one JSON object per line: {"uid": "...", "conversation_id": "..."}.
Exit status: 0 the original replaced the copy everywhere, 1 it did not,
2 the comparison is incomplete. See docs/runbooks/raw-audio-replay.md.
"""

from __future__ import annotations

import argparse
from collections import Counter
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from dataclasses import dataclass, field
import io
import json
import logging
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace
from typing import Any, Iterable, Iterator
from unittest.mock import patch
import wave

from google.api_core.exceptions import NotFound, PreconditionFailed
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config.audio_archive import derived_audio_bucket
from config.record_drain import RAW_CAPTURE_NO_MANIFEST, UNCOVERED_RAW_INVALID
from config.record_wal_storage import canonical_regional_bucket
from database import conversation_tombstones, conversations as conversations_db, raw_live_routes
from utils import encryption
from utils.batch_pipeline.live import retained_record_units
from utils.batch_pipeline.source_audio import MAGIC, fetch_decode_failure_reason, materialize, read_reference
from utils.other import raw_audio_read, raw_live_source, storage
from utils.other.audio_raw_read_metrics import EXCLUSIONS

RATE = 16000
BOUNDARY_TOLERANCE = RATE // 1000
MAX_LAG = RATE // 20
TODAY = 'nothing'
ARMS = ('chunks', 'chunks_and_pusher_packs')
CODECS = frozenset({'opus', 'flac', 'pcm16', 'pcm8'})
INFO_FIELDS = (
    'name',
    'size',
    'generation',
    'metageneration',
    'metadata',
    'md5_hash',
    'crc32c',
    'time_created',
    'storage_class',
)
REFUSALS = {
    RAW_CAPTURE_NO_MANIFEST: 'raw_manifest_missing',
    UNCOVERED_RAW_INVALID: 'raw_pack_invalid',
    'conflicting retained audio overlap': 'overlap_conflict',
}


class BudgetExhausted(RuntimeError):
    pass


class Inconclusive(RuntimeError):
    """This conversation cannot be compared; the argument is a closed reason."""


class ReadBudget:
    """Charge before every request; the first refusal ends the run."""

    def __init__(self, *, lists: int, objects: int, payload_bytes: int, documents: int, seconds: float):
        self.limits = {'lists': lists, 'objects': objects, 'payload_bytes': payload_bytes, 'documents': documents}
        self.spent = dict.fromkeys(self.limits, 0)
        self.deadline = time.monotonic() + seconds
        self.exhausted = False
        self._lock = threading.Lock()

    def charge(self, **amounts: int) -> None:
        with self._lock:
            if time.monotonic() >= self.deadline or any(
                self.spent[name] + amount > self.limits[name] for name, amount in amounts.items()
            ):
                self.exhausted = True
            # Readers swallow some errors and fall back, so a refusal is sticky.
            if self.exhausted:
                raise BudgetExhausted('read budget exhausted')
            for name, amount in amounts.items():
                self.spent[name] += amount

    def remaining(self, name: str) -> int:
        with self._lock:
            return self.limits[name] - self.spent[name]

    def release(self, **amounts: int) -> None:
        with self._lock:
            for name, amount in amounts.items():
                self.spent[name] -= amount

    def exhaust(self) -> None:
        with self._lock:
            self.exhausted = True
        raise BudgetExhausted('read budget exhausted')

    def timeout(self) -> float:
        return max(0.001, min(60.0, self.deadline - time.monotonic()))


class Snapshot:
    """One conversation's storage reads, shared by every arm."""

    def __init__(self, client: Any, budget: ReadBudget):
        self.client, self.budget = client, budget
        self.read_failed = False
        self._lists: dict[tuple[str, str], list[SimpleNamespace]] = {}
        self._info: dict[tuple[str, str], SimpleNamespace] = {}
        self._bodies: dict[tuple[str, str], bytes] = {}
        self._routes: dict[Any, Any] = {}

    def check(self) -> None:
        if self.budget.exhausted:
            raise BudgetExhausted('read budget exhausted')
        if self.read_failed:
            raise Inconclusive('read_error')

    @contextmanager
    def _request(self, *, absent_ok: bool = False) -> Iterator[None]:
        try:
            yield
        except BudgetExhausted:
            raise
        except Exception as error:
            # An object no listing named may be absent. Any other failure would
            # otherwise be reported as audio that the original does not hold.
            if not (absent_ok and isinstance(error, NotFound)):
                self.read_failed = True
            raise

    def list(self, bucket: str, prefix: str, fields: str | None) -> list[SimpleNamespace]:
        key = (bucket, prefix)
        if key not in self._lists:
            rows: list[SimpleNamespace] = []
            with self._request():
                self.budget.charge(lists=1)
                options = {'fields': fields} if fields else {}
                listing = self.client.bucket(bucket).list_blobs(
                    prefix=prefix, page_size=1000, timeout=self.budget.timeout(), retry=None, **options
                )
                pages = iter(getattr(listing, 'pages', None) or [listing])
                while True:
                    rows.extend(_info(blob) for blob in next(pages, ()))
                    if not getattr(listing, 'next_page_token', None):
                        break
                    self.budget.charge(lists=1)
            self._info.update({(bucket, row.name): row for row in rows})
            self._lists[key] = rows
        return self._lists[key]

    def info(self, bucket: str, path: str) -> SimpleNamespace:
        key = (bucket, path)
        if key not in self._info:
            with self._request(absent_ok=True):
                self.budget.charge(objects=1)
                blob = self.client.bucket(bucket).blob(path)
                blob.reload(timeout=self.budget.timeout(), retry=None)
            self._info[key] = _info(blob)
        return self._info[key]

    def body(self, bucket: str, path: str) -> bytes:
        key = (bucket, path)
        if key not in self._bodies:
            info = self.info(bucket, path)
            with self._request():
                self.budget.charge(objects=1, payload_bytes=int(info.size or 0))
                self._bodies[key] = (
                    self.client.bucket(bucket)
                    .blob(path, generation=info.generation)
                    .download_as_bytes(if_generation_match=info.generation, timeout=self.budget.timeout(), retry=None)
                )
        return self._bodies[key]

    def route(self, key: Any, read: Any, documents: int) -> Any:
        if key not in self._routes:
            with self._request():
                self.budget.charge(documents=documents)
                self._routes[key] = read()
        return self._routes[key]

    def receipts(self, key: Any, limit: int, read: Any) -> list[Any]:
        """Reserve every document the query may return, then release the unused ones."""
        if key not in self._routes:
            with self._request():
                bound = max(1, min(limit, self.budget.remaining('documents')))
                self.budget.charge(documents=bound)
                rows = read(bound)
                self.budget.release(documents=bound - max(1, len(rows)))
                if len(rows) == bound < limit:
                    # More routes may exist, so this list cannot stand for all of them.
                    self.budget.exhaust()
                self._routes[key] = rows
        return self._routes[key]

    def originals(self) -> list[dict[str, str]]:
        return [
            info.metadata or {}
            for (_, path), info in self._info.items()
            if path.startswith('raw-live/') and not _pusher_pack(path, info)
        ]


def _info(blob: Any) -> SimpleNamespace:
    return SimpleNamespace(**{name: getattr(blob, name, None) for name in INFO_FIELDS})


def _pusher_pack(path: str, info: SimpleNamespace) -> bool:
    """``commit_pcm_window`` marks its decoded PCM packs; Listen's packs never carry this."""
    return path.startswith('raw-live/') and (info.metadata or {}).get('source_position') == 'unknown'


class ReplayBlob:
    """The attributes and two reads production readers use; there is no write method."""

    def __init__(self, bucket: ReplayBucket, name: str, generation: int | None, info: SimpleNamespace | None = None):
        self.bucket, self.name, self._pinned = bucket, name, generation
        self._load(info or SimpleNamespace(**dict.fromkeys(INFO_FIELDS)))

    def _load(self, info: SimpleNamespace) -> None:
        self.size, self.generation, self.metageneration = info.size, info.generation, info.metageneration
        self.metadata = info.metadata if info.metadata is None else dict(info.metadata)
        self.md5_hash, self.crc32c = info.md5_hash, info.crc32c
        self.time_created, self.storage_class = info.time_created, info.storage_class

    def _current(self, options: dict[str, Any]) -> SimpleNamespace:
        info = self.bucket.client.visible(self.bucket.name, self.name)
        if self._pinned is not None and info.generation != self._pinned:
            raise NotFound('pinned generation is absent')
        for option, value in (
            ('if_generation_match', info.generation),
            ('if_metageneration_match', info.metageneration),
        ):
            if options.get(option) is not None and int(options[option]) != value:
                raise PreconditionFailed('object version changed')
        return info

    def reload(self, **options: Any) -> None:
        self._load(self._current(options))

    def download_as_bytes(self, **options: Any) -> bytes:
        self._current(options)
        return self.bucket.client.snapshot.body(self.bucket.name, self.name)


class ReplayBucket:
    def __init__(self, client: ReplayClient, name: str):
        self.client, self.name = client, name

    def blob(self, name: str, generation: int | None = None) -> ReplayBlob:
        return ReplayBlob(self, name, generation)

    def list_blobs(self, *, prefix: str, fields: str | None = None, **_: Any) -> list[ReplayBlob]:
        if self.client.hides_chunks and prefix.startswith('chunks/'):
            return []
        return [
            ReplayBlob(self, row.name, None, row)
            for row in self.client.snapshot.list(self.name, prefix, fields)
            if not self.client.hides(row.name, row)
        ]


class ReplayClient:
    def __init__(self, snapshot: Snapshot, hidden: str):
        self.snapshot = snapshot
        self.hides_chunks = hidden != TODAY
        self.hides_pusher_packs = hidden == 'chunks_and_pusher_packs'

    def bucket(self, name: str) -> ReplayBucket:
        return ReplayBucket(self, name)

    def hides(self, path: str, info: SimpleNamespace) -> bool:
        return self.hides_pusher_packs and _pusher_pack(path, info)

    def visible(self, bucket: str, path: str) -> SimpleNamespace:
        if self.hides_chunks and path.startswith('chunks/'):
            raise NotFound('hidden from this replay')
        info = self.snapshot.info(bucket, path)
        if self.hides(path, info):
            raise NotFound('hidden from this replay')
        return info

    @contextmanager
    def serving(self) -> Iterator[None]:
        """Point the production readers at this view and nothing else."""
        read_receipt, read_receipts = raw_live_routes.receipt_for_path, raw_live_routes.committed_receipts

        def receipt_for_path(uid: str, path: str, *, timeout: float) -> Any:
            if not canonical_regional_bucket():
                return None
            return self.snapshot.route(path, lambda: read_receipt(uid, path, timeout=timeout), 1)

        def committed_receipts(uid: str, cid: str, *, limit: int, timeout: float) -> list[Any]:
            rows = self.snapshot.receipts(
                (uid, cid), limit, lambda bound: read_receipts(uid, cid, limit=bound, timeout=timeout)
            )
            return [row for row in rows if not self.hides(row['path'], self.snapshot.info(row['bucket'], row['path']))]

        disabled = logging.root.manager.disable
        logging.disable(logging.CRITICAL)
        try:
            with (
                patch.object(storage, '_get_storage_client', lambda: self),
                patch.object(raw_audio_read, 'receipt_for_path', receipt_for_path),
                patch.object(raw_live_routes, 'receipt_for_path', receipt_for_path),
                patch.object(raw_live_routes, 'committed_receipts', committed_receipts),
                # Admission's strict listing would publish lost receipts. A replay writes nothing.
                patch.object(raw_live_source, 'raw_live_receipt_recovery_enabled', lambda: False),
                redirect_stdout(io.StringIO()),
                redirect_stderr(io.StringIO()),
            ):
                yield
        finally:
            logging.disable(disabled)


class Timeline:
    """Decoded samples on the absolute 16 kHz grid, stored by whole second."""

    def __init__(self) -> None:
        self.seconds: dict[int, tuple[np.ndarray, np.ndarray]] = {}

    def add(self, first: int, pcm: bytes) -> None:
        samples = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype='<i2')
        offset = 0
        while offset < len(samples):
            second, at = divmod(first + offset, RATE)
            part = samples[offset : offset + RATE - at]
            values, covered = self.seconds.setdefault(second, (np.zeros(RATE, np.int16), np.zeros(RATE, np.bool_)))
            window = slice(at, at + len(part))
            values[window] = np.where(covered[window], values[window], part)
            covered[window] = True
            offset += len(part)


@dataclass
class Rendition:
    timeline: Timeline = field(default_factory=Timeline)
    units: list[tuple[int, int]] = field(default_factory=list)
    failures: Counter[str] = field(default_factory=Counter)


def _sample(seconds: float) -> int:
    return round(seconds * RATE)


def playback_rendition(uid: str, conversation_id: str, max_seconds: float) -> Rendition:
    result = Rendition()
    chunks = storage.list_audio_chunks(uid, conversation_id, source_identity=True)
    by_timestamp = {chunk['timestamp']: chunk for chunk in chunks}
    files = conversations_db.create_audio_files_from_chunks(uid, conversation_id, listed_chunks=chunks)
    if sum(item.duration for item in files) > max_seconds:
        raise Inconclusive('too_long')

    def merge(timestamps: list[float]) -> bytes:
        return storage.download_audio_chunks_and_merge(
            uid, conversation_id, timestamps, sample_rate=RATE, listed_chunks=chunks, strict_sources=True
        )

    for item in files:
        assert item.started_at is not None
        start = item.started_at.timestamp()
        result.units.append((_sample(start), _sample(start + item.duration)))
        failed = False
        if item.chunk_spans:
            try:
                result.timeline.add(
                    _sample(by_timestamp[item.chunk_timestamps[0]]['timestamp']), merge(item.chunk_timestamps)
                )
                continue
            except Exception:
                failed = True
        # One unreadable source refuses the whole part, and a spanless part is
        # padded with silence. Place each source alone so neither hides a hole.
        unreadable = 0
        for timestamp in item.chunk_timestamps:
            try:
                result.timeline.add(_sample(timestamp), merge([timestamp]))
            except Exception:
                unreadable += 1
        if failed or unreadable:
            result.failures['source_unreadable'] += max(1, unreadable)
    return result


def _batch_failure(error: Exception) -> str:
    return REFUSALS.get(str(error)) or fetch_decode_failure_reason(error)


def batch_rendition(client: ReplayClient, uid: str, conversation_id: str) -> Rendition:
    """List, cut and materialize units with batch admission's own arguments."""
    result = Rendition()
    key = encryption.derive_key(uid)
    allowed = {storage.private_cloud_sync_bucket, derived_audio_bucket(), canonical_regional_bucket() or ''} - {''}

    def fetch(ref: dict[str, Any]) -> bytes:
        return read_reference(client, ref, uid, conversation_id, allowed, key, source_metadata=True)

    try:
        chunks = storage.list_audio_chunks(
            uid, conversation_id, max_count=4096, require_archive=True, source_metadata=True, strict_raw=True
        )
        # Admission is all or nothing: one refused source refuses every unit.
        units = list(retained_record_units(uid, conversation_id, chunks, client, key, record_source_proof=True))
    except Exception as error:
        result.failures[_batch_failure(error)] += 1
        return result
    for start, duration, references in units:
        first = _sample(start)
        result.units.append((first, first + _sample(duration)))
        item = SimpleNamespace(
            owner_id=uid, conversation_id=conversation_id, capture_at=start, duration_seconds=duration
        )
        body = {
            'owner_id': uid,
            'conversation_id': conversation_id,
            'capture_at': start,
            'context': {},
            'references': references,
        }
        try:
            with wave.open(io.BytesIO(materialize(MAGIC + json.dumps(body).encode(), item, fetch))) as stream:
                pcm = stream.readframes(stream.getnframes())
        except Exception as error:
            result.failures[_batch_failure(error)] += 1
            continue
        for ref in references:
            at, count = ref['start_frame'], ref['frames']
            result.timeline.add(first + at, pcm[at * 2 : (at + count) * 2])
    return result


def _best_lag(today: np.ndarray, replayed: np.ndarray) -> int:
    size = 2 * RATE
    spectrum = np.fft.rfft(today, size) * np.conj(np.fft.rfft(replayed, size))
    correlation = np.fft.irfft(spectrum, size)
    lags = np.arange(-MAX_LAG, MAX_LAG + 1)
    return int(lags[int(np.argmax(correlation[lags]))])


def _error(today: np.ndarray, replayed: np.ndarray, lag: int) -> float:
    left, right = today[max(0, lag) : RATE + min(0, lag)], replayed[max(0, -lag) : RATE - max(0, lag)]
    return float(np.mean((left - right) ** 2))


def _changed_units(today: list[tuple[int, int]], replayed: list[tuple[int, int]]) -> int:
    left, right = sorted(today), sorted(replayed)
    i = j = matched = 0
    while i < len(left) and j < len(right):
        if all(abs(a - b) <= BOUNDARY_TOLERANCE for a, b in zip(left[i], right[j], strict=True)):
            i, j, matched = i + 1, j + 1, matched + 1
        elif left[i] <= right[j]:
            i += 1
        else:
            j += 1
    return max(len(left), len(right)) - matched


def compare(today: Rendition, replayed: Rendition) -> Counter[str]:
    counts: Counter[str] = Counter(
        {
            'units_today': len(today.units),
            'units_replayed': len(replayed.units),
            'changed_units': _changed_units(today.units, replayed.units),
        }
    )
    empty = (np.zeros(RATE, np.int16), np.zeros(RATE, np.bool_))
    max_shift = 0
    for second in today.timeline.seconds.keys() | replayed.timeline.seconds.keys():
        left, left_covered = today.timeline.seconds.get(second, empty)
        right, right_covered = replayed.timeline.seconds.get(second, empty)
        both = left_covered & right_covered
        shared = int(both.sum())
        counts['today_samples'] += int(left_covered.sum())
        counts['replayed_samples'] += int(right_covered.sum())
        counts['missing_samples'] += int((left_covered & ~right_covered).sum())
        counts['extra_samples'] += int((right_covered & ~left_covered).sum())
        differing = int((left[both] != right[both]).sum())
        if not differing:
            continue
        counts['different_samples'] += differing
        a, b = np.where(both, left, 0).astype(np.float64), np.where(both, right, 0).astype(np.float64)
        aligned = _error(a, b, 0)
        lag = _best_lag(a, b)
        if lag and _error(a, b, lag) < aligned / 2:
            counts['shifted_samples'] += shared
            max_shift = max(max_shift, abs(lag))
        elif aligned > 0.01 * float(np.mean(a**2)) + 1:
            # More than one percent of the energy differs at the same position.
            counts['degraded_samples'] += shared
    counts['max_shift_samples'] = max_shift
    return counts


def _group(snapshot: Snapshot) -> tuple[str, str]:
    originals = snapshot.originals()
    codecs = {row.get('codec') if row.get('codec') in CODECS else 'other' for row in originals}
    codec = 'none' if not codecs else str(codecs.pop()) if len(codecs) == 1 else 'mixed'
    if not originals:
        return codec, 'unknown'
    return codec, 'continuous' if all(row.get('gap_count') == '0' for row in originals) else 'gapped'


def _exclusions() -> Counter[str]:
    return Counter(
        {
            sample.labels['reason']: int(sample.value)
            for metric in EXCLUSIONS.collect()
            for sample in metric.samples
            if sample.name.endswith('_total')
        }
    )


GroupKey = tuple[str, str, str, str]


@dataclass
class Comparison:
    key: GroupKey
    counts: Counter[str]
    failures_today: Counter[str]
    failures_replayed: Counter[str]


class Report:
    def __init__(self) -> None:
        self.rows: dict[GroupKey, Comparison] = {}
        self.conversations: Counter[str] = Counter()
        self.exclusions: Counter[str] = Counter()

    def add(self, item: Comparison) -> None:
        total = self.rows.setdefault(item.key, Comparison(item.key, Counter(), Counter(), Counter()))
        shift = max(total.counts['max_shift_samples'], item.counts['max_shift_samples'])
        total.counts.update(item.counts)
        total.counts['max_shift_samples'] = shift
        total.counts['conversations'] += 1
        total.counts['conversations_identical'] += not item.failures_replayed and not any(
            item.counts[name] for name in ('missing_samples', 'extra_samples', 'different_samples', 'changed_units')
        )
        total.failures_today.update(item.failures_today)
        total.failures_replayed.update(item.failures_replayed)

    @property
    def identical(self) -> bool:
        return all(row.counts['conversations_identical'] == row.counts['conversations'] for row in self.rows.values())

    def output(self, budget: ReadBudget) -> dict[str, Any]:
        results = []
        for key in sorted(self.rows):
            hidden, surface, codec, gaps = key
            row = self.rows[key].counts
            results.append(
                {
                    'hidden': hidden,
                    'surface': surface,
                    'codec': codec,
                    'gaps': gaps,
                    **{
                        name: row[name]
                        for name in (
                            'conversations',
                            'conversations_identical',
                            'units_today',
                            'units_replayed',
                            'changed_units',
                            'max_shift_samples',
                        )
                    },
                    **{
                        f'{name}_seconds': round(row[f'{name}_samples'] / RATE, 4)
                        for name in ('today', 'replayed', 'missing', 'extra', 'different', 'shifted', 'degraded')
                    },
                    'decode_failures_today': dict(sorted(self.rows[key].failures_today.items())),
                    'decode_failures_replayed': dict(sorted(self.rows[key].failures_replayed.items())),
                }
            )
        incomplete = self.conversations.total() - self.conversations['compared'] - self.conversations['no_audio']
        return {
            'complete': not incomplete and self.conversations['compared'] > 0,
            'conversations': dict(sorted(self.conversations.items())),
            'reads': budget.spent,
            'pack_exclusions': dict(sorted((+self.exclusions).items())),
            'results': results,
        }


def replay_conversation(
    client: Any, budget: ReadBudget, report: Report, uid: str, conversation_id: str, max_seconds: float
) -> str:
    snapshot = Snapshot(client, budget)
    # A deleted recording's objects can outlive its row until the purge runs.
    if snapshot.route('tombstone', lambda: conversation_tombstones.is_deleted(uid, conversation_id), 1):
        raise Inconclusive('deleted')

    def render(hidden: str) -> dict[str, Rendition]:
        view = ReplayClient(snapshot, hidden)
        # The process-wide pack index would carry one arm's listing into the next.
        raw_audio_read.invalidate_pack_index(view.bucket(storage.private_cloud_sync_bucket), uid, conversation_id)
        with view.serving():
            before = _exclusions()
            storage.list_audio_chunks(uid, conversation_id, source_identity=True)
            excluded = _exclusions() - before
            snapshot.check()
            renditions = {
                'playback': playback_rendition(uid, conversation_id, max_seconds),
                'batch': batch_rendition(view, uid, conversation_id),
            }
        snapshot.check()
        if hidden == 'chunks':
            exclusions.update(excluded)
        return renditions

    exclusions: Counter[str] = Counter()
    today = render(TODAY)
    if not any(rendition.units or rendition.failures for rendition in today.values()):
        return 'no_audio'
    compared: list[Comparison] = []
    for hidden in ARMS:
        # Compare before the next arm so at most two renditions are in memory.
        for surface, rendition in render(hidden).items():
            counts = compare(today[surface], rendition)
            key = (hidden, surface, *_group(snapshot))
            compared.append(Comparison(key, counts, today[surface].failures, rendition.failures))
    # Publish only a conversation whose every arm finished inside the budget.
    for item in compared:
        report.add(item)
    report.exclusions.update(exclusions)
    return 'compared'


def replay(
    client: Any, conversations: Iterable[tuple[str, str]], budget: ReadBudget, *, max_seconds: float = 4 * 3600
) -> Report:
    report = Report()
    for uid, conversation_id in conversations:
        try:
            outcome = 'not_reached' if budget.exhausted else ''
            outcome = outcome or replay_conversation(client, budget, report, uid, conversation_id, max_seconds)
        except BudgetExhausted:
            outcome = 'budget_exhausted'
        except Inconclusive as error:
            outcome = str(error)
        except Exception:
            # The reader's message can name an object, so report only that it failed.
            outcome = 'budget_exhausted' if budget.exhausted else 'reader_error'
        report.conversations[outcome] += 1
    return report


def read_conversations(lines: Iterable[str], limit: int) -> list[tuple[str, str]]:
    rows: dict[tuple[str, str], None] = {}
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            identity = (row['uid'], row['conversation_id'])
        except (ValueError, TypeError, KeyError):
            raise ValueError(f'line {number} is not a conversation object') from None
        if any(not isinstance(part, str) or not part or part in {'.', '..'} or '/' in part for part in identity):
            raise ValueError(f'line {number} has an invalid identity')
        rows[identity] = None
        if len(rows) > limit:
            raise ValueError('more conversations than --max-conversations')
    return list(rows)


def _positive(value: str) -> int:
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError('must be positive')
    return number


def main(argv: list[str] | None = None, *, client: Any = None) -> int:
    parser = argparse.ArgumentParser(description='Compare audio readers with and without the chunks/ PCM copy.')
    parser.add_argument('conversations', help='JSON lines file of uid and conversation_id, or - for stdin.')
    parser.add_argument('--max-conversations', type=_positive, default=50)
    parser.add_argument('--max-lists', type=_positive, default=500, help='Storage list pages for the whole run.')
    parser.add_argument('--max-objects', type=_positive, default=10_000, help='Object metadata and payload GETs.')
    parser.add_argument('--max-bytes', type=_positive, default=2 * 1024**3, help='Payload bytes for the whole run.')
    parser.add_argument('--max-documents', type=_positive, default=2_000, help='Tombstone and route documents.')
    parser.add_argument('--max-seconds', type=_positive, default=1800, help='Wall time for the whole run.')
    parser.add_argument('--max-audio-seconds', type=_positive, default=4 * 3600, help='Longest conversation compared.')
    args = parser.parse_args(argv)
    try:
        lines = sys.stdin if args.conversations == '-' else Path(args.conversations).read_text().splitlines()
        conversations = read_conversations(lines, args.max_conversations)
    except (OSError, ValueError) as error:
        # An OSError repeats the path the operator typed; line errors carry no value.
        parser.error(str(error))
    budget = ReadBudget(
        lists=args.max_lists,
        objects=args.max_objects,
        payload_bytes=args.max_bytes,
        documents=args.max_documents,
        seconds=args.max_seconds,
    )
    report = replay(
        client or storage.get_private_cloud_sync_bucket().client,
        conversations,
        budget,
        max_seconds=args.max_audio_seconds,
    )
    output = report.output(budget)
    print(json.dumps(output, indent=2, sort_keys=True))
    return 2 if not output['complete'] else 0 if report.identical else 1


if __name__ == '__main__':
    raise SystemExit(main())
