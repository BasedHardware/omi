"""Exact PCM overlap between separately keyed, unbound iOS WAL uploads."""

from datetime import datetime, timedelta, timezone
import hashlib
import json

from google.api_core.exceptions import NotFound

from database.batch_pipeline_artifact_missing import artifact_missing
from utils.batch_pipeline.audio import RATE
from utils.batch_pipeline.contracts import WorkItem
from utils.batch_pipeline.pcm_overlap import pcm, shared_samples, slice_units, trimmable, uncovered_samples
from utils.batch_pipeline.scheduler import owner_key

BUCKET_SECONDS = 3600
MAX_BUCKET_UNITS = 256
TABLE = 'projections'  # Existing owner erasure and expires_at TTL.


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
