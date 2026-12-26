"""Cross-path PCM proof for native iOS batch recordings and unbound receipts."""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import logging
import time
import wave

from google.api_core.exceptions import GoogleAPICallError

from config.batch_pipeline_record_wal_handoff import live_receipt_overlap_enabled as enabled
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.batch_pipeline_reads import read_snapshot
from utils.batch_pipeline.artifact_reads import ArtifactReadBudget, ArtifactReadLimit
from utils.batch_pipeline.audio import RATE
from utils.batch_pipeline.contracts import ProjectionBinding, WorkItem, WorkResult
from utils.batch_pipeline.input_retention import artifact_missing
from utils.batch_pipeline.scheduler import owner_key
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)
TABLE = 'projections'  # Existing job-dependent conversation and owner purge.
BUCKET_SECONDS = 900
SLOTS = 4
MAX_HINTS_PER_BUCKET = 128
CANDIDATE_SLACK_SECONDS = 60
MAX_UNITS = 4
MAX_COMPARISONS = 8
MAX_UNIT_SECONDS = 3600
ANCHOR_BYTES = 2 * RATE  # One second of non-repeating canonical mono PCM.
MAX_ANCHORS = 24
MAX_RANGES = 24
TRANSCRIBED_OWNER_STATES = frozenset({'result_ready', 'committed'})


class OverlapChanged(RuntimeError):
    """The opposite path changed during proof. Re-prepare before admission."""


def live_candidate(row, binding):
    # Streaming STT has already heard the samples. The older Finish shortcut
    # can also send raw references independently of the canonical batch job.
    return (
        row.get('server_batch_only') is True
        and row.get('client_platform') == 'ios'
        and bool(row.get('client_device_id'))
        and row.get('client_device_id') == binding.client_device_id
        and (row.get('source') or 'omi') == binding.source
        and not row.get('is_locked')
        and row.get('capture_time_trust') != 'untrusted'
        and not (row.get('recording') and row.get('v3_manual_end_requested') and not row.get('v3_native_manual_stop'))
    )


def _pcm(body, seconds):
    with wave.open(io.BytesIO(body), 'rb') as stream:
        frames = stream.getnframes()
        if (
            (stream.getnchannels(), stream.getsampwidth(), stream.getframerate()) != (1, 2, RATE)
            or not 0 < frames <= RATE * MAX_UNIT_SECONDS
            or abs(frames - seconds * RATE) > 1
        ):
            raise ValueError('invalid overlap proof audio')
        data = stream.readframes(frames)
    if len(data) != frames * 2:
        raise ValueError('truncated overlap proof audio')
    return data


def _equal_extent(left, right, left_at, right_at, limit, *, backwards=False):
    low, high = 0, limit
    while low < high:
        n = (low + high + 1) // 2
        if backwards:
            same = left[left_at - 2 * n : left_at] == right[right_at - 2 * n : right_at]
        else:
            same = left[left_at : left_at + 2 * n] == right[right_at : right_at + 2 * n]
        if same:
            low = n
        else:
            high = n - 1
    return 2 * low


def shared_range_pairs(incoming, prior):
    """Return exact aligned incoming/prior frame ranges; clocks never determine alignment."""
    short, long = (incoming, prior) if len(incoming) <= len(prior) else (prior, incoming)
    last = (len(short) - ANCHOR_BYTES) // 2
    if last < 0:
        return ()
    count = min(MAX_ANCHORS, max(2, last // (RATE // 2) + 2))
    ranges, delta, end = set(), None, 0
    for frame in range(count):
        at = 2 * (last * frame // (count - 1))
        if at < end:
            continue
        needle = short[at : at + ANCHOR_BYTES]
        if needle == needle[:2] * RATE:
            continue
        other = long.find(needle)
        if other < 0:
            continue
        if other % 2 or long.find(needle, other + 1) >= 0 or short.find(needle) != at:
            return ()
        if short.find(needle, at + 1) >= 0 or (delta is not None and other - at != delta):
            return ()
        delta = other - at
        prefix = _equal_extent(short, long, at, other, min(at, other) // 2, backwards=True)
        tail = _equal_extent(short, long, at, other, min(len(short) - at, len(long) - other) // 2)
        end = at + tail
        short_range = ((at - prefix) // 2, (at + tail) // 2)
        long_range = ((other - prefix) // 2, (other + tail) // 2)
        ranges.add((short_range, long_range) if short is incoming else (long_range, short_range))
    return tuple(sorted(ranges))


def shared_ranges(incoming, prior):
    """Return exact incoming frame ranges for callers that do not need the prior offsets."""
    return tuple(sorted({incoming_range for incoming_range, _ in shared_range_pairs(incoming, prior)}))


def _union(ranges):
    merged = []
    for start, end in sorted(ranges):
        if merged and merged[-1] >= start:
            merged[-1] = max(merged[-1], end)
        else:
            merged.extend((start, end))
    return tuple(merged) if len(merged) <= 2 * MAX_RANGES else ()


def _valid_mask(ranges, frames):
    if not ranges:
        return ()
    if not isinstance(ranges, (list, tuple)) or len(ranges) % 2 or len(ranges) > 2 * MAX_RANGES:
        return None
    out, previous_end = [], 0
    for index in range(0, len(ranges), 2):
        start, end = ranges[index : index + 2]
        if (
            type(start) is not int
            or type(end) is not int
            or start < previous_end
            or start < 0
            or end <= start
            or end > frames
        ):
            return None
        out.append((start, end))
        previous_end = end
    return tuple(out)


def _unmasked_incoming_ranges(pairs, prior_mask):
    incoming_ranges = []
    for incoming, prior in pairs:
        offset = incoming[0] - prior[0]
        remaining = [prior]
        for masked_start, masked_end in prior_mask:
            next_ranges = []
            for start, end in remaining:
                if masked_end <= start or masked_start >= end:
                    next_ranges.append((start, end))
                    continue
                if start < masked_start:
                    next_ranges.append((start, masked_start))
                if masked_end < end:
                    next_ranges.append((masked_end, end))
            remaining = next_ranges
            if not remaining:
                break
        incoming_ranges.extend((start + offset, end + offset) for start, end in remaining)
    return tuple(incoming_ranges)


def _buckets(item, slack=0):
    first = int((item.capture_at - slack) // BUCKET_SECONDS)
    last = int((item.capture_at + item.duration_seconds + slack) // BUCKET_SECONDS)
    return range(first, last + 1)


def _transcription_result(job):
    result = job.get('result')
    if not isinstance(result, dict):
        return False
    segment_id = result.get('segment_id')
    result_uri = result.get('result_uri')
    outcome = result.get('outcome', 'success')
    language_receipt = result.get('language_receipt')
    worker_image_digest = result.get('worker_image_digest')
    if (
        not isinstance(segment_id, str)
        or not isinstance(result_uri, str)
        or not isinstance(outcome, str)
        or (language_receipt is not None and not isinstance(language_receipt, dict))
        or (worker_image_digest is not None and not isinstance(worker_image_digest, str))
    ):
        return False
    try:
        parsed = WorkResult(
            segment_id,
            result_uri,
            outcome,
            language_receipt,
            worker_image_digest,
        )
    except (TypeError, ValueError):
        return False
    return parsed.segment_id == job.get('segment_id')


def _hint_key(scope, bucket, kind):
    return f'ios-overlap-index-v2-{scope}-{bucket}-{kind}'


def _hint_entries(row):
    entries = row.get('entries')
    if isinstance(entries, list):
        return tuple(entry for entry in entries if isinstance(entry, dict))
    # Reader compatibility with v1 single-entry slot rows during reader-first rollout.
    return (row,) if row.get('segment_id') else ()


def _candidate(job, binding, kind):
    prior = job.get('projection_binding') or {}
    return (
        job.get('owner_id') == binding.owner_id
        and job.get('privacy_generation') == binding.privacy_generation
        and job.get('state') in TRANSCRIBED_OWNER_STATES
        and _transcription_result(job)
        and not artifact_missing(job)
        and job.get('audio_uri', '').startswith('gs://')
        and prior.get('client_platform') == 'ios'
        and prior.get('client_device_id') == binding.client_device_id
        and prior.get('source') == binding.source
        and bool(prior.get('is_locked')) == binding.is_locked
        and prior.get('content_id') != binding.content_id
        and (
            bool(prior.get('native_record')) and bool(prior.get('target_conversation_id'))
            if kind == 'live'
            else not prior.get('target_conversation_id') and job.get('capture_time_trust') == 'untrusted'
        )
    )


@dataclass
class Proof:
    binding: ProjectionBinding
    opposite: str
    observed: dict
    pending: dict
    dependencies: dict
    clock: datetime

    def commit(self, tx, *, record_row):
        if self.binding.native_record and not live_candidate(record_row, self.binding):
            raise OverlapChanged()
        for key, row in self.observed.items():
            if tx.get(TABLE, key) != row:
                raise OverlapChanged()
        ids = {job.conversation_id for job in self.dependencies.values()}
        ids.update(entry['conversation_id'] for row in self.pending.values() for entry in row['entries'])
        tx.check_privacy(self.binding.owner_id, ids - {None}, expected_generation=self.binding.privacy_generation)
        for segment_id, item in self.dependencies.items():
            job = tx.get('jobs', segment_id)
            if not _candidate(job, self.binding, self.opposite) or item.audio_uri != job.get('audio_uri'):
                raise OverlapChanged()
        current = {key: tx.get(TABLE, key) for key in self.pending}
        writes = {}
        for key, row in self.pending.items():
            prior = current[key]
            if prior and (
                prior.get('owner_id') != self.binding.owner_id
                or prior.get('owner_key') != owner_key(self.binding.owner_id)
            ):
                raise OverlapChanged()
            old_entries = prior.get('entries', []) if prior else []
            if not isinstance(old_entries, list):
                raise OverlapChanged()
            entries = {}
            for entry in old_entries:
                if not isinstance(entry, dict):
                    continue
                segment_id = entry.get('segment_id')
                expires_at = entry.get('expires_at')
                if isinstance(segment_id, str) and isinstance(expires_at, datetime) and expires_at > self.clock:
                    entries[segment_id] = entry
            for entry in row['entries']:
                segment_id = entry['segment_id']
                if segment_id in entries:
                    entries[segment_id] = entry
                elif len(entries) < MAX_HINTS_PER_BUCKET:
                    entries[segment_id] = entry
            writes[key] = {
                'owner_id': self.binding.owner_id,
                'owner_key': owner_key(self.binding.owner_id),
                'entries': sorted(entries.values(), key=lambda entry: entry['segment_id']),
            }
        for key, row in writes.items():
            tx.put(TABLE, key, row)


def _snapshot(store, read, budget):
    return read_snapshot(store, read, budget)


def prepare(store, artifacts, items, binding, now, *, kind):
    """Read bounded hints and raw PCM before atomically publishing admission."""
    if not enabled() or binding.client_platform != 'ios' or not binding.client_device_id:
        return items, None
    watch = [
        item
        for item in items
        if 0 < item.duration_seconds <= MAX_UNIT_SECONDS
        and (kind == 'live' or (item.capture_time_trust == 'untrusted' and not item.source_reuse_key))
    ][:MAX_UNITS]
    if not watch:
        return items, None
    partition = json.dumps(
        [binding.owner_id, binding.client_device_id, binding.source, binding.is_locked, binding.privacy_generation],
        separators=(',', ':'),
    )
    scope = hashlib.sha256(partition.encode()).hexdigest()
    opposite = 'receipt' if kind == 'live' else 'live'
    clock = datetime.fromtimestamp(now, timezone.utc)
    candidates_by_item, pending = {}, {}
    for item in watch:
        candidate_keys = []
        for bucket in _buckets(item, CANDIDATE_SLACK_SECONDS):
            candidate_keys.append(_hint_key(scope, bucket, opposite))
            candidate_keys.extend(f'ios-overlap-{scope}-{bucket}-{opposite}-{slot}' for slot in range(SLOTS))
        candidates_by_item[item.segment_id] = candidate_keys
        for bucket in _buckets(item):
            key = _hint_key(scope, bucket, kind)
            row = pending.setdefault(
                key,
                {'entries': []},
            )
            row['entries'].append(
                {
                    'segment_id': item.segment_id,
                    'conversation_id': item.conversation_id,
                    'expires_at': clock + timedelta(days=2),
                }
            )
    keys = dict.fromkeys(key for group in candidates_by_item.values() for key in group)
    budget = ArtifactReadBudget(time.monotonic() + 5, 160 * 1024 * 1024, 128)
    try:
        observed = _snapshot(store, lambda tx: {key: tx.get(TABLE, key) for key in keys}, budget)
    except (ArtifactReadLimit, GoogleAPICallError) as error:
        record_skipped(error)
        return items, None
    proof = Proof(binding, opposite, observed, pending, {}, clock)
    updates = {}
    comparisons = 0
    for item in watch:
        seen = set()
        match = None
        data = None
        for key in candidates_by_item[item.segment_id]:
            for row in _hint_entries(observed[key]):
                expires_at = row.get('expires_at')
                segment = row.get('segment_id')
                if (
                    not isinstance(expires_at, datetime)
                    or expires_at <= clock
                    or not isinstance(segment, str)
                    or segment in seen
                ):
                    continue
                seen.add(segment)
                if comparisons >= MAX_COMPARISONS:
                    match = None
                    break
                comparisons += 1
                try:
                    job = _snapshot(store, lambda tx: tx.get('jobs', segment), budget)
                    if not _candidate(job, binding, opposite):
                        continue
                    other = WorkItem.from_dict(job)
                    if (
                        not 0 < other.duration_seconds <= MAX_UNIT_SECONDS
                        or other.capture_at > item.capture_at + item.duration_seconds + CANDIDATE_SLACK_SECONDS
                        or item.capture_at > other.capture_at + other.duration_seconds + CANDIDATE_SLACK_SECONDS
                    ):
                        continue
                    if data is None:
                        data = _pcm(artifacts.fetch_audio(item, read_budget=budget), item.duration_seconds)
                    prior_pcm = _pcm(artifacts.fetch_audio(other, read_budget=budget), other.duration_seconds)
                    prior_mask = _valid_mask(other.live_receipt_overlap_samples, len(prior_pcm) // 2)
                    if prior_mask is None:
                        continue
                    shared = _unmasked_incoming_ranges(shared_range_pairs(data, prior_pcm), prior_mask)
                except (
                    ArtifactReadLimit,
                    GoogleAPICallError,
                    BatchPrivacyBlocked,
                    ValueError,
                    wave.Error,
                    EOFError,
                ) as error:
                    record_skipped(error)
                    continue
                if shared:
                    if match is not None:
                        # Two copies could represent different instances of identical audio.
                        match = None
                        break
                    match = other, shared
            if comparisons >= MAX_COMPARISONS:
                break
        if match is not None:
            other, ranges = match
            mask = _union(ranges)
            if mask:
                proof.dependencies[other.segment_id] = other
                updates[item.segment_id] = replace(item, live_receipt_overlap_samples=mask)
    return [updates.get(item.segment_id, item) for item in items], proof


def record_skipped(error):
    record_fallback(component='sync_dispatch', from_mode='none', to_mode='none', reason='other', outcome='degraded')
    logger.info(
        'event=batch_ios_live_receipt_overlap outcome=proof_unavailable exception_type=%s', type(error).__name__
    )
