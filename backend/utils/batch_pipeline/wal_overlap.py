"""Exact PCM overlap between separately keyed, unbound iOS WAL uploads."""

from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import wave

from google.api_core.exceptions import NotFound

from database.batch_pipeline_artifact_missing import artifact_missing
from utils.batch_pipeline.audio import RATE, audio_unit
from utils.batch_pipeline.contracts import WorkItem
from utils.batch_pipeline.scheduler import owner_key
from utils.sync.capture_clock import is_early_capture_time, is_implausible_future_capture_time

# Filename clocks have whole-second precision. Compare nearby placements
# only, using nonconstant, unique stereo-independent canonical mono PCM.
CLOCK_SLOP = RATE
ANCHOR = RATE // 4
BUCKET_SECONDS = 3600
MAX_BUCKET_UNITS = 256
TABLE = 'projections'  # Existing owner erasure and expires_at TTL.


def eligible(context, *, device, platform, conversation, record, sampled, group, decode, platforms=('ios',)):
    return bool(
        platform in platforms
        and device
        and not (conversation or record or sampled or group or decode is not None)
        and not any(
            (context or {}).get(key)
            for key in (
                'capture_clock_policy',
                'capture_evidence_claims',
                'recording_session_id',
                'capture_source_conversation_id',
            )
        )
    )


def trimmable(unit, now):
    """Only a unit placed by its own trusted clock, with no stored proof of its own, may be compared."""
    return not (
        unit.stored_capture_at is not None
        or unit.coverage_runs
        or unit.recovery_id
        or is_early_capture_time(unit.capture_at)
        or is_implausible_future_capture_time(unit.capture_at, now=now)
    )


def pcm(wav):
    with wave.open(io.BytesIO(wav), 'rb') as stream:
        if (stream.getnchannels(), stream.getsampwidth(), stream.getframerate()) != (1, 2, RATE):
            raise ValueError('expected canonical WAL audio')
        return stream.readframes(stream.getnframes())


def _extent(left, left_at, right, right_at, limit, *, backward=False):
    """Binary-search the last exactly equal sample in the aligned edge."""
    low, high = 0, limit
    while low < high:
        size = (low + high + 1) // 2
        if backward:
            equal = left[left_at - 2 * size : left_at] == right[right_at - 2 * size : right_at]
        else:
            equal = left[left_at : left_at + 2 * size] == right[right_at : right_at + 2 * size]
        if equal:
            low = size
        else:
            high = size - 1
    return low


def shared_samples(incoming, prior, offset):
    """Return exact, unambiguous incoming sample ranges near the clock overlap."""
    incoming_count, prior_count = len(incoming) // 2, len(prior) // 2
    first = max(0, -offset - CLOCK_SLOP)
    last = min(prior_count - ANCHOR, incoming_count - ANCHOR - offset + CLOCK_SLOP)
    if first > last:
        return []
    matches = []
    # Start at both edges of the possible overlap. For the interior, walk
    # with a half-anchor step so boundaries need not share a sample phase.
    prior_at = first
    while prior_at <= last:
        lo = max(0, prior_at + offset - CLOCK_SLOP)
        hi = min(incoming_count, prior_at + offset + CLOCK_SLOP + ANCHOR)
        needle = prior[2 * prior_at : 2 * (prior_at + ANCHOR)]
        if needle != needle[:2] * ANCHOR:
            position = incoming.find(needle, 2 * lo, 2 * hi)
            if (
                position >= 0
                and position % 2 == 0
                and incoming.find(needle, position + 1, 2 * hi) == -1
                and prior.find(needle, 2 * max(0, prior_at - 2 * CLOCK_SLOP), 2 * prior_at + len(needle) - 1) == -1
                and prior.find(needle, 2 * prior_at + 1, 2 * (prior_at + 2 * CLOCK_SLOP + ANCHOR)) == -1
            ):
                start = position // 2
                if matches and start - prior_at != matches[0][2]:
                    return []  # Multiple alignments cannot prove shared custody.
                prefix = _extent(incoming, position, prior, 2 * prior_at, min(start, prior_at), backward=True)
                tail = _extent(
                    incoming,
                    position,
                    prior,
                    2 * prior_at,
                    min(incoming_count - start, prior_count - prior_at),
                )
                matches.append((start - prefix, start + tail, start - prior_at))
                end = prior_at + tail
                if end > last:
                    break
                prior_at = end
                continue
        if prior_at == last:
            break
        prior_at = min(last, prior_at + ANCHOR // 2)
    return [(start, end) for start, end, _ in matches]


def uncovered_samples(count, matches):
    cursor = 0
    ranges = []
    for start, end in sorted(matches):
        if start > cursor:
            ranges.append((cursor, start))
        cursor = max(cursor, end)
    if cursor < count:
        ranges.append((cursor, count))
    return ranges


def slice_units(unit, ranges):
    data = pcm(unit.wav)
    for start, end in ranges:
        if not 0 <= start < end <= len(data) // 2:
            raise ValueError('WAL overlap repair range outside original audio')
        yield audio_unit(unit.capture_at + start / RATE, data[2 * start : 2 * end])


def replay(iterator, cuts):
    try:
        for index, unit in enumerate(iterator):
            ranges = cuts.get(str(index))
            if ranges is None:
                yield unit
            else:
                yield from slice_units(unit, zip(ranges[::2], ranges[1::2]))
    finally:
        close = getattr(iterator, 'close', None)
        if close is not None:
            close()


class OverlapChanged(RuntimeError):
    """A competing admission won the overlap window. Retry with fresh evidence."""


class IntakeOverlap:
    def __init__(self, store, artifacts, uid, device, source, locked, generation, content_id, now):
        self.store = store
        self.artifacts = artifacts
        self.uid = uid
        self.generation = generation
        self.content_id = content_id
        scope = json.dumps([uid, device, source, locked, generation], separators=(',', ':'))
        self.scope = hashlib.sha256(scope.encode()).hexdigest()
        self.now = datetime.fromtimestamp(now, timezone.utc)
        self.rows = {}
        self.pending = {}
        self.dependencies = {}
        self.prior_pcm = {}
        self.cuts = {}

    def _buckets(self, start, end):
        first = int(start // BUCKET_SECONDS)
        last = int(end // BUCKET_SECONDS)
        return [f'wal-overlap-{self.scope}-{hour}' for hour in range(first, last + 1)]

    def _read(self, keys):
        def read(tx):
            return {key: tx.get(TABLE, key) for key in keys}

        if keys:
            self.rows.update(self.store.run(read))

    def _prior(self, entry):
        sid, capture_at, duration = entry['segment_id'], entry['capture_at'], entry['duration_seconds']
        if sid not in self.prior_pcm:
            job = self.store.run(lambda tx: tx.get('jobs', sid))
            if (
                job.get('owner_id') != self.uid
                or job.get('privacy_generation') != self.generation
                or (job.get('projection_binding') or {}).get('content_id') == self.content_id
                or job.get('capture_at') != capture_at
                or job.get('duration_seconds') != duration
                or job.get('state') == 'erased'
                or artifact_missing(job)
                or not str(job.get('audio_uri', '')).startswith('gs://')
            ):
                return None
            item = WorkItem.from_dict(job)
            try:
                data = pcm(self.artifacts.fetch_audio(item))
            except NotFound:
                return None  # Ordinary retention or erasure removed the proof.
            if len(self.prior_pcm) == 2:
                self.prior_pcm.pop(next(iter(self.prior_pcm)))
            self.prior_pcm[sid] = (data, item)
        return self.prior_pcm[sid]

    def trim(self, unit, index):
        if not trimmable(unit, self.now.timestamp()):
            return [unit]
        start, end = unit.capture_at, unit.capture_at + unit.duration_seconds
        keys = self._buckets(start - 1, end + 1)
        self._read([key for key in keys if key not in self.rows])
        matches, seen = [], set()
        data = pcm(unit.wav)
        for key in keys:
            row = self.rows[key]
            if not row or row['expires_at'] <= self.now:
                continue
            for entry in row['units']:
                sid, capture_at, duration = entry['segment_id'], entry['capture_at'], entry['duration_seconds']
                if sid in seen or capture_at >= end + 1 or capture_at + duration <= start - 1:
                    continue
                seen.add(sid)
                prior = self._prior(entry)
                if prior is None:
                    continue
                prior_data, item = prior
                shared = shared_samples(data, prior_data, round((capture_at - start) * RATE))
                if shared:
                    self.dependencies[sid] = item
                    matches.extend(shared)
        if not matches:
            return [unit]
        ranges = uncovered_samples(len(data) // 2, matches)
        self.cuts[str(index)] = [value for span in ranges for value in span]
        return list(slice_units(unit, ranges))

    def prepare(self, iterator):
        try:
            for index, unit in enumerate(iterator):
                yield from self.trim(unit, index)
        finally:
            iterator.close()

    def note(self, item):
        start, end = item.capture_at, item.capture_at + item.duration_seconds
        for key in self._buckets(start, end):
            if key in self.rows:
                self.pending.setdefault(key, []).append(
                    {'segment_id': item.segment_id, 'capture_at': start, 'duration_seconds': item.duration_seconds}
                )

    def commit(self, tx):
        for key, row in self.rows.items():
            if tx.get(TABLE, key) != row:
                raise OverlapChanged()
        ids = {item.conversation_id for item in self.dependencies.values()} - {None}
        tx.check_privacy(self.uid, ids, expected_generation=self.generation)
        for sid, item in self.dependencies.items():
            job = tx.get('jobs', sid)
            if job.get('audio_uri') != item.audio_uri or job.get('state') == 'erased' or artifact_missing(job):
                raise OverlapChanged()
        for key, units in self.pending.items():
            row = self.rows[key]
            entries = (row['units'] if row and row['expires_at'] > self.now else []) + units
            # Keep the latest admissions. Eviction removes only a candidate for
            # future PCM proof, never the job, its audio, or its saved repair cuts.
            tx.put(
                TABLE,
                key,
                {
                    'owner_id': self.uid,
                    'owner_key': owner_key(self.uid),
                    'expires_at': self.now + timedelta(days=2),
                    'units': entries[-MAX_BUCKET_UNITS:],
                },
            )
