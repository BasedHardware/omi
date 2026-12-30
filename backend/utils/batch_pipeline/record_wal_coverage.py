"""WAL upload identity and byte coverage against the retained recording."""

from dataclasses import fields
import hashlib
import io
import json
import os
import wave

from utils.batch_pipeline.contracts import WorkItem


def _pcm(wav):
    with wave.open(io.BytesIO(wav), 'rb') as stream:
        return stream.readframes(stream.getnframes())


def upload_identity(paths):
    """Count and total bytes on disk; the byte hash itself is ``content_id``.

    ``compute_sync_content_id`` already HMACs the basename and the SHA-256 of
    every uploaded file, so a memo keyed on it can never move to different
    bytes. Carrying the count and the sizes beside it makes that property
    legible at the key, and keeps it true for any adapter that supplies its own
    content id. Both are free: the files are already on temp disk.
    """
    total = 0
    for path in paths:
        try:
            total += os.path.getsize(path)
        except OSError:
            # A file removed under us makes this identity useless for a memo:
            # the caller treats a missing size as "no identity" and checks in full.
            return None
    return (len(paths), total)


def coverage_wait_key(uid, conversation_id, content_id, jobs, upload_identity):
    # content_id already hashes each uploaded basename (capture timestamp and
    # codec) plus its bytes, without decoding. record_identity is stable for the
    # conversation, NOT a revision: hash the current jobs too, so added units or
    # changed artifact references/timing invalidate immediately. The audio_uri
    # pins an immutable GCS generation. Its retained manifest, if any, also
    # pins source generations and authenticates the decoded PCM by digest. A
    # replacement at the same object name needs a new URI in the job. Existing reads
    # supply all inputs; no extra Firestore lookup or local file read is needed.
    # ``upload_identity`` keeps the key sensitive to the upload as well: a second,
    # different WAL for the same record must never inherit this one's miss.
    payload = json.dumps([uid, conversation_id, content_id, upload_identity, jobs], sort_keys=True, default=str)
    return hashlib.sha256(payload.encode()).hexdigest()


def covered_units(units, jobs, artifacts, unproven):
    # Input bundles and raw captures can have different chunk boundaries. Match
    # their actual sample intervals and bytes, never just timestamps or text.
    record = [
        WorkItem(**{field.name: job[field.name] for field in fields(WorkItem) if field.name in job})
        for job in sorted(jobs, key=lambda job: (job['capture_at'], job['segment_id']))
    ]
    # A long recording can have 128 units. Keep one source unit at a time and
    # fetch only intersections, rather than retaining many hours of decoded PCM.
    for unit in units:
        pcm = _pcm(unit.wav)
        consumed = 0
        for item in record:
            cursor = unit.capture_at + consumed / 32000
            if (
                item.capture_at + item.duration_seconds <= cursor
                or item.capture_at >= unit.capture_at + unit.duration_seconds
            ):
                continue
            offset = round((cursor - item.capture_at) * 16000) * 2
            if offset < 0:
                # The WAL has audio before (or between) the record's units.
                return unproven('wal_audio_outside_record')
            source = _pcm(artifacts.fetch_audio(item))
            length = min(len(source) - offset, len(pcm) - consumed)
            if length <= 0:
                return unproven('record_unit_exhausted')
            if memoryview(source)[offset : offset + length] != memoryview(pcm)[consumed : consumed + length]:
                return unproven('audio_bytes_differ')
            consumed += length
            del source
            if consumed == len(pcm):
                break
        if consumed != len(pcm):
            # The record ends (or has no unit) before this WAL unit does.
            return unproven('wal_audio_past_record')
    return True
