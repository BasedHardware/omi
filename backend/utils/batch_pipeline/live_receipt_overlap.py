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
from utils.batch_pipeline.contracts import ProjectionBinding, WorkItem
from utils.batch_pipeline.input_retention import artifact_missing
from utils.batch_pipeline.scheduler import owner_key
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)
TABLE = 'projections'  # Existing job-dependent conversation and owner purge.
BUCKET_SECONDS = 900
SLOTS = 4
CANDIDATE_SLACK_SECONDS = 60
MAX_UNITS = 4
MAX_COMPARISONS = 8
MAX_UNIT_SECONDS = 3600
ANCHOR_BYTES = 2 * RATE  # One second of non-repeating canonical mono PCM.
MAX_ANCHORS = 24
MAX_RANGES = 24
ACTIVE_OWNER_STATES = frozenset(
    {'ready', 'retry', 'leased', 'provider_pending', 'provider_running', 'result_ready', 'committed'}
)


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


def shared_ranges(incoming, prior):
    """Return exact incoming frame ranges. Clocks never determine alignment."""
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
        origin = at if short is incoming else other
        ranges.add(((origin - prefix) // 2, (origin + tail) // 2))
    return tuple(sorted(ranges))


def _union(ranges):
    merged = []
    for start, end in sorted(ranges):
        if merged and merged[-1] >= start:
            merged[-1] = max(merged[-1], end)
        else:
            merged.extend((start, end))
    return tuple(merged) if len(merged) <= 2 * MAX_RANGES else ()


def _buckets(item, slack=0):
    first = int((item.capture_at - slack) // BUCKET_SECONDS)
    last = int((item.capture_at + item.duration_seconds + slack) // BUCKET_SECONDS)
    return range(first, last + 1)


def _candidate(job, binding, kind):
    prior = job.get('projection_binding') or {}
    return (
        job.get('owner_id') == binding.owner_id
        and job.get('privacy_generation') == binding.privacy_generation
        and job.get('state') in ACTIVE_OWNER_STATES
        and not artifact_missing(job)
        and not job.get('live_receipt_overlap_samples')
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

    def commit(self, tx, *, record_row):
        if self.binding.native_record and not live_candidate(record_row, self.binding):
            raise OverlapChanged()
        for key, row in self.observed.items():
            if tx.get(TABLE, key) != row:
                raise OverlapChanged()
        ids = {job.conversation_id for job in self.dependencies.values()}
        ids.update(row['conversation_id'] for row in self.pending.values())
        tx.check_privacy(self.binding.owner_id, ids - {None}, expected_generation=self.binding.privacy_generation)
        for segment_id, item in self.dependencies.items():
            job = tx.get('jobs', segment_id)
            if not _candidate(job, self.binding, self.opposite) or item.audio_uri != job.get('audio_uri'):
                raise OverlapChanged()
        for key, row in self.pending.items():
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
        candidates_by_item[item.segment_id] = [
            f'ios-overlap-{scope}-{bucket}-{opposite}-{slot}'
            for bucket in _buckets(item, CANDIDATE_SLACK_SECONDS)
            for slot in range(SLOTS)
        ]
        slot = int(hashlib.sha256(item.segment_id.encode()).hexdigest()[:8], 16) % SLOTS
        for bucket in _buckets(item):
            pending[f'ios-overlap-{scope}-{bucket}-{kind}-{slot}'] = {
                'owner_id': item.owner_id,
                'owner_key': owner_key(item.owner_id),
                'segment_id': item.segment_id,
                'conversation_id': item.conversation_id,
                'expires_at': clock + timedelta(days=2),
            }
    keys = dict.fromkeys(key for group in candidates_by_item.values() for key in group)
    budget = ArtifactReadBudget(time.monotonic() + 5, 160 * 1024 * 1024, 128)
    try:
        observed = _snapshot(store, lambda tx: {key: tx.get(TABLE, key) for key in keys}, budget)
    except (ArtifactReadLimit, GoogleAPICallError) as error:
        record_skipped(error)
        return items, None
    proof = Proof(binding, opposite, observed, pending, {})
    updates = {}
    comparisons = 0
    for item in watch:
        seen = set()
        match = None
        data = None
        for key in candidates_by_item[item.segment_id]:
            row = observed[key]
            if not row or row['expires_at'] <= clock or row['segment_id'] in seen:
                continue
            segment = row['segment_id']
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
                prior = _pcm(artifacts.fetch_audio(other, read_budget=budget), other.duration_seconds)
                shared = shared_ranges(data, prior)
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
