"""Storage proof for one mobile retry under an exclusive record repair lease.

The caller owns the authenticated session, generation and lease checks. This
leaf never commits a job, changes the record, or acknowledges the upload.
"""

import base64
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import tempfile
import time
from typing import Callable

from fastapi import HTTPException
import google_crc32c

from config.record_gap_fill import PIECE_SECONDS
from config.record_partial import MAX_SOURCES, partial_barrier
from config.record_wal_duplicate import has_retained_custody
from database.audio_timeline import span_blob_metadata
from utils import encryption
from utils.batch_pipeline import record_gap_fill as gap, record_retry_spans as spans
from utils.batch_pipeline.live import OWNER
from utils.batch_pipeline.record_partial_audio import digest, inventory_digest, union
from utils.batch_pipeline.record_wal_handoff import MAX_FILES, MAX_FILE_BYTES, inspect_files
from utils.other import storage
from utils.other.owned_paths import is_sync_path_segment, owned_scratch_path
from utils.other.private_sync_get_metrics import Reader, object_get_reader
from utils.sync.content_id import sync_content_id_from_claims
from utils.sync.input_limits import validate_backfill_paths

# mobile_batch_buffer.dart writes a double frame-size token for opusFS320.
_NAME = re.compile(
    r'audio_omimobilebatch(?:phonemic)?[0-9a-f]{32}_'
    r'(?:(?:pcm16|pcm8|opus)_16000_1_fs160|opus_fs320_16000_1_fs320)_'
    r'([0-9]{10}(?:\.[0-9]{1,6})?)\.bin'
)
_RENDITION = 'record-retry-v1'


@dataclass(frozen=True)
class RetryReceipt:
    bucket: str
    path: str
    generation: int
    metageneration: int
    size: int
    sha256: str


@dataclass(frozen=True)
class RetryAudio:
    audio_start: float
    audio_end: float
    originals: tuple[RetryReceipt, ...]
    chunks: tuple[RetryReceipt, ...]
    proof_sha256: str
    audio_spans: list[dict]

    @property
    def start_frame(self) -> int:
        return round(self.audio_start * gap.RATE)

    @property
    def end_frame(self) -> int:
        last = self.audio_spans[-1]
        return spans.frame_start(last['capture'], self.audio_start) + last['samples']


def _timeout(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if not math.isfinite(remaining) or remaining <= 0:
        raise TimeoutError('record retry lease expiring')
    return min(remaining, 10)


def _read(bucket, path, uid, data, required, deadline, *, original_for=None, require_link=False):
    blob = bucket.blob(path)
    blob.reload(timeout=_timeout(deadline), retry=None)
    generation = int(blob.generation or 0)
    meta = int(blob.metageneration or 0)
    attrs = blob.metadata or {}
    if (
        generation <= 0
        or meta <= 0
        or blob.size != len(data) + 32
        or any(attrs.get(k) != value for k, value in required.items())
    ):
        raise ValueError('retry object metadata mismatch')
    if original_for is not None:
        # The first archive may predate server-side session resolution. No
        # other conversation binding may be present, even in later links.
        links = json.loads(attrs.get('conversation_ids', '[]'))
        if (
            attrs.get('conversation_id') not in (None, 'unknown', original_for)
            or not isinstance(links, list)
            or any(link != original_for for link in links)
            # A late original must be reachable by conversation erasure before any chunk is written.
            or (require_link and attrs.get('conversation_id') != original_for and original_for not in links)
        ):
            raise ValueError('retry original belongs to another record')
    stored = blob.download_as_bytes(
        if_generation_match=generation,
        if_metageneration_match=meta,
        timeout=_timeout(deadline),
        retry=None,
        raw_download=True,
    )
    checksum = base64.b64encode(google_crc32c.value(stored).to_bytes(4, 'big')).decode()
    if len(stored) != blob.size or checksum != blob.crc32c:
        raise ValueError('retry object checksum mismatch')
    plaintext, consumed = encryption.decrypt_audio_chunk(stored, uid)
    if consumed != len(stored) or plaintext != data:
        raise ValueError('retry object payload mismatch')
    return RetryReceipt(bucket.name, path, generation, meta, len(data), hashlib.sha256(data).hexdigest())


@dataclass(frozen=True, repr=False)
class _Piece:
    name: str
    capture: float
    raw: bytes
    sha: str
    pcm: bytes


def _source(path: Path, scratch: Path, remaining: int, raw_budget: int) -> _Piece:
    name = path.name
    # Decode a private copy: the sync decoder consumes its input, and this
    # upload must remain intact for the ordinary caller even on refusal.
    with path.open('rb') as stream:
        raw = stream.read(min(path.stat().st_size, raw_budget) + 1)
    if len(raw) > raw_budget or len(raw) != path.stat().st_size:
        raise ValueError('oversized retry file')
    sha = hashlib.sha256(raw).hexdigest()
    copy = scratch / name.replace('_opus_fs320_', '_opus_')
    copy.write_bytes(raw)
    # Only the structural inspector needs the legacy seven-token spelling.
    entries = inspect_files([str(copy)])
    if not entries or entries[0]['sample_count'] > remaining:
        raise ValueError('record retry sample budget exceeded')
    expected = entries[0]
    copy = copy.rename(scratch / name)
    (unit,) = gap.source_units([str(copy)])
    pcm = gap.wav_pcm(unit.wav)
    if (
        unit.capture_at != expected['capture_start']
        or unit.source_frames != expected['sample_count']
        or not pcm
        or len(pcm) != 2 * expected['sample_count']
    ):
        raise ValueError('incomplete record retry decode')
    return _Piece(name, unit.capture_at, raw, sha, pcm)


def _decode(uid: str, paths: list[str], content_id: str) -> list[_Piece]:
    if not is_sync_path_segment(uid) or not 0 < len(paths) <= MAX_FILES:
        raise ValueError('invalid retry owner or file count')
    files = [Path(path) for path in paths]
    for path in files:
        owned_scratch_path(str(path))
        if not _NAME.fullmatch(path.name) or path.is_symlink() or not path.is_file():
            raise ValueError('unsupported record retry file')
    if len({path.name for path in files}) != len(files) or sum(p.stat().st_size for p in files) > MAX_FILE_BYTES:
        raise ValueError('invalid record retry bundle')
    validate_backfill_paths(paths)
    samples = 0
    raw_budget = MAX_FILE_BYTES
    pieces: list[_Piece] = []
    with tempfile.TemporaryDirectory() as tmp:
        for path in sorted(files, key=lambda p: gap.get_timestamp_from_path(str(p))):
            piece = _source(path, Path(tmp), PIECE_SECONDS * gap.RATE - samples, raw_budget)
            raw_budget -= len(piece.raw)
            samples += len(piece.pcm) // 2
            pieces.append(piece)
    if sync_content_id_from_claims(uid, ((p.name, p.sha) for p in pieces)) != content_id:
        raise ValueError('record retry upload changed')
    if not spans.valid_spans(_spans(pieces), pieces[0].capture, _end(pieces)):
        raise ValueError('overlapping or invalid retry file spans')
    return pieces


def _spans(pieces):
    return [{'capture': p.capture, 'samples': len(p.pcm) // 2} for p in pieces]


def _end(pieces):
    return pieces[-1].capture + (len(pieces[-1].pcm) // 2) / gap.RATE


def validate_retry_audio(uid: str, paths: list[str], *, content_id: str) -> tuple[float, float] | None:
    """CPU-only screen before requesting a lease. No remote storage or admission."""
    try:
        pieces = _decode(uid, paths, content_id)
    except (ValueError, OSError, HTTPException):
        return None
    start = pieces[0].capture
    return start, _end(pieces)


def _original(bucket, uid: str, cid: str, piece: _Piece, deadline: float, *, require_link=False) -> RetryReceipt:
    name, raw, sha = piece.name, piece.raw, piece.sha
    return _read(
        bucket,
        f'raw-mobile-batch/{uid}/{name}/{sha}.bin.enc',
        uid,
        raw,
        {
            'sha256': sha,
            'encrypted': 'true',
            'consent_state': 'private_cloud_sync_enabled',
            'consent_scope': 'cloud_audio_storage',
        },
        deadline,
        original_for=cid,
        require_link=require_link,
    )


def _check_coverage(row, content_id, start, first, last):
    if not {'record_audio_partial', 'record_retry_partial', 'record_retry_coverage'} & row.keys():
        return []
    coverage = row.get('record_retry_coverage')
    if not isinstance(coverage, list) or not 0 < len(coverage) <= MAX_SOURCES:
        raise ValueError('invalid record retry coverage')
    for span in coverage:
        if not isinstance(span, dict) or type(span.get('start')) is not int or type(span.get('end')) is not int:
            raise ValueError('invalid record retry span')
        if not 0 <= span['start'] < span['end'] or span['start'] < last and first < span['end']:
            raise ValueError('invalid or overlapping record retry span')

    # The caller can widen the original retry window for a missing tail.
    # The barrier belongs to the current row, whose start must never move.
    current_start = row.get('record_retry_current_start')
    current_end = row.get('record_retry_current_end')
    previous = row.get('record_retry_partial')
    barrier = row.get('record_audio_partial')
    if (
        not isinstance(current_start, datetime)
        or not isinstance(current_end, datetime)
        or current_start.utcoffset() is None
        or current_end.utcoffset() is None
        or not row['started_at'] <= current_start < current_end <= row['finished_at']
        or start < current_start.timestamp()
        or not isinstance(barrier, dict)
        or not isinstance(barrier.get('reason'), str)
        or type(barrier.get('upload_revision')) is not int
        or type(row.get('record_upload_revision')) is not int
        or row['record_upload_revision'] < 0
        or not partial_barrier({**row, 'finished_at': current_end})
        or not isinstance(previous, dict)
        or type(previous.get('version')) is not int
        or previous['version'] != 1
        or type(previous.get('privacy_generation')) is not int
        or type(row.get('privacy_generation')) is not int
        or row['privacy_generation'] < 0
        or previous['privacy_generation'] != row['privacy_generation']
    ):
        raise ValueError('invalid previous record retry')
    for key in ('proof_sha256', 'content_id'):
        if not isinstance(previous.get(key), str) or not re.fullmatch('[0-9a-f]{64}', previous[key]):
            raise ValueError('invalid previous retry identity')
    proof = previous['proof_sha256']
    left, right = previous.get('audio_start'), previous.get('audio_end')
    covered = union(coverage)
    if (
        previous['content_id'] == content_id
        or barrier.get('retry_proof_sha256', proof) != proof
        or not isinstance(left, (int, float))
        or isinstance(left, bool)
        or not isinstance(right, (int, float))
        or isinstance(right, bool)
        or not row['started_at'].timestamp() <= left < right <= row['finished_at'].timestamp()
        # Compare the committed marker at Firestore precision. Odd sample
        # counts can end between two microseconds at 16 kHz.
        or datetime.fromtimestamp(left, timezone.utc) < current_start
        or datetime.fromtimestamp(right, timezone.utc) > current_end
        or not spans.proven(previous, covered, left)
    ):
        raise ValueError('previous retry proof inconsistent with coverage')
    return covered


def _inventory(bucket, uid, cid, start, end, expected, coverage, deadline, origin):
    chunks = storage.list_audio_chunks(
        uid,
        cid,
        max_count=MAX_SOURCES,
        include_raw=True,
        require_archive=True,
        strict_raw=True,
        strict_refresh=True,
        source_metadata=True,
        deadline=deadline,
        timeout=_timeout(deadline),
    )
    present = {}
    prior = []
    stored_ranges = []
    for chunk in chunks:
        path = chunk['path']
        span = chunk.get('span')
        if not span or span['start'] != chunk['timestamp'] or not math.isfinite(span['start']):
            raise ValueError('unknown retained span')
        if path in expected:
            if chunk.get('bucket', bucket.name) != bucket.name or path in present:
                raise ValueError('ambiguous retained retry')
            present[path] = int(chunk['generation'])
        elif span['start'] < end and span['start'] + span['samples'] / span['sample_rate'] > start:
            raise ValueError('overlapping retained audio')
        else:
            prior.append(chunk)
            if span['sample_rate'] == gap.RATE and int(chunk.get('generation') or 0) > 0:
                left = spans.frame_start(span['start'], origin)
                stored_ranges.append((left, left + span['samples']))
    # Extra objects could belong to a writer that crashed before commit.
    # Only this packet may prove its own interrupted writes by exact readback.
    if (
        len(stored_ranges) != len(prior)
        or union(stored_ranges) != coverage
        or sum(right - left for left, right in stored_ranges) != sum(item['end'] - item['start'] for item in coverage)
    ):
        raise ValueError('committed retry inventory mismatch')
    if len(chunks) + len(expected) - len(present) > MAX_SOURCES:
        raise ValueError('retry source budget exceeded')
    return present, inventory_digest(sorted(prior, key=lambda chunk: chunk['path']))


@object_get_reader(Reader.SYNC_RECOVERY)
def retain_retry_audio(
    uid: str,
    cid: str,
    row: dict,
    paths: list[str],
    *,
    content_id: str,
    check_authority: Callable[[], bool],
    create_chunk: Callable,
    deadline: float,
    require_link: bool = False,
) -> RetryAudio:
    """Prove each file independently. A gap is never a claim of stored audio.

    check_authority must freshly fence this exact owner's session, consent,
    protection, privacy generation, and both producer leases. Leave the write
    margin after deadline. A later call must CAS the result before admission.
    """

    def guard():
        _timeout(deadline)
        if check_authority() is not True:
            raise ValueError('record retry authority changed')
        _timeout(deadline)

    started, finished = row.get('started_at'), row.get('finished_at')
    if (
        not all(is_sync_path_segment(value) for value in (uid, cid))
        or row.get('id') != cid
        or row.get('uid', uid) != uid
        or row.get('record_lane_owner') != OWNER
        or row.get('private_cloud_sync_enabled') is not True
        or row.get('data_protection_level') != 'enhanced'
        or has_retained_custody(row)
        or any(
            row.get(key)
            for key in (
                'deleted',
                'discarded',
                'sync_merged_into',
                'uses_custom_stt',
                'record_audio_closed',
            )
        )
        or not isinstance(started, datetime)
        or not isinstance(finished, datetime)
        or started.utcoffset() is None
        or finished.utcoffset() is None
        or started >= finished
        or not 0 < len(paths) <= MAX_FILES
    ):
        raise ValueError('invalid record retry context')
    guard()
    decoded = _decode(uid, paths, content_id)
    start = decoded[0].capture
    end = _end(decoded)
    file_spans = _spans(decoded)
    marker = row.get('record_retry_partial')
    origin = marker.get('audio_start') if isinstance(marker, dict) else start
    if not isinstance(origin, (float, int)) or isinstance(origin, bool) or not 0 < origin < 1e11:
        raise ValueError('invalid previous retry proof')
    first = spans.frame_start(start, origin)
    last = spans.frame_start(decoded[-1].capture, origin) + file_spans[-1]['samples']
    coverage = _check_coverage(row, content_id, start, first, last)
    if start < started.timestamp() or end > finished.timestamp():
        raise ValueError('record retry outside recording')
    bucket = storage.get_private_cloud_sync_bucket()
    originals = [_original(bucket, uid, cid, piece, deadline, require_link=require_link) for piece in decoded]
    pieces = {
        gap.gap_fill_chunk_path(uid, cid, piece.capture, 'enhanced'): (piece.capture, piece.pcm, original)
        for piece, original in zip(decoded, originals, strict=True)
    }
    if len(pieces) != len(decoded):
        raise ValueError('duplicate retry chunk')
    del decoded
    present, prior = _inventory(bucket, uid, cid, start, end, pieces, coverage, deadline, origin)
    chunks: list[RetryReceipt] = []
    for path, (capture, pcm, original) in pieces.items():
        tags = {
            'source': 'phone_wal',
            'rendition': _RENDITION,
            'original_sha256': original.sha256,
            'original_generation': str(original.generation),
            'content_id': content_id,
        }
        if path not in present:
            guard()
            create_chunk(pcm, uid, cid, capture, 'enhanced', tags, bucket=bucket, deadline=deadline)
        # A precondition failure is never evidence. Read back the same
        # generation-bound bytes and metadata on both creation and replay.
        required = {
            **tags,
            **span_blob_metadata({'start': capture, 'samples': len(pcm) // 2, 'sample_rate': gap.RATE}),
            'codec': 'pcm16',
            'canonical': 'false',
        }
        receipt = _read(bucket, path, uid, pcm, required, deadline)
        if present.get(path, receipt.generation) != receipt.generation:
            raise ValueError('retained retry generation changed')
        chunks.append(receipt)
    if _inventory(bucket, uid, cid, start, end, pieces, coverage, deadline, origin) != (
        {r.path: r.generation for r in chunks},
        prior,
    ):
        raise ValueError('incomplete retained proof')
    for receipt in originals + chunks:
        bucket.blob(receipt.path).reload(
            if_generation_match=receipt.generation,
            if_metageneration_match=receipt.metageneration,
            timeout=_timeout(deadline),
            retry=None,
        )
    guard()
    proof = digest([uid, cid, file_spans, [asdict(r) for r in originals], [asdict(r) for r in chunks]])
    return RetryAudio(start, end, tuple(originals), tuple(chunks), proof, file_spans)
