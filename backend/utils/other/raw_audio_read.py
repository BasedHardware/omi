"""Require complete, verified raw coverage before retiring any PCM write."""

from collections.abc import Callable
import hashlib
import json
import threading
import time
from bisect import bisect_right
from collections import Counter
from datetime import datetime
from google.api_core.exceptions import NotFound, PreconditionFailed
from config.record_wal_storage import canonical_regional_bucket, raw_live_regional_bucket
from database.raw_live_routes import receipt_for_path
from utils.other.raw_live_source import receipt_bucket, regional_reads
from database.audio_timeline import chunk_span, span_valid

from utils import encryption
from config.refactor_modes import default_on
from utils.other.gcs_read_reuse import REPLACEMENT_CALLS, ReadMemo, admission_reuse_enabled, avoided, discovery_fields
from utils.other.private_sync_get_metrics import Reader, object_get_reader
from utils.other.raw_audio import WAL_FORMAT, decode_capture, decode_capture_frames
from utils.other.audio_frame_table import (
    FRAME_SCHEMA,
    FRAME_TABLE_REFUSALS,
    broken_pack_refusal,
    committed_frames,
    entries,
    gapped_frames,
    media_name,
    remember_gapped_manifest,
    unframed_frames,
    validate_frames,
    receipt_frames,
    resampled_samples,
    io_timeout,
)
from utils.other.audio_raw_read_metrics import (
    ChecksumMismatch,
    CoverageMismatch,
    DecodeError,
    DecryptError,
    error_result,
    record,
    log_failure,
    exclude,
)
from config.refactor_modes import inventory_manifest_body_cache_enabled, raw_live_gapped_packs_enabled
from config.record_drain import RAW_CAPTURE_NO_MANIFEST, UNCOVERED_RAW_INVALID

# A ``skipped`` reason: readable raw audio left out only because other audio has the same time.
COVERED_BY_TIME = 'covered_by_time'

_index_lock = threading.Lock()
_indexes: dict[tuple, tuple[float, list]] = {}
# Pack writes invalidate their conversation's entry proactively
# (invalidate_pack_index), so the TTL only bounds cross-instance staleness,
# and staleness always fails safe: a missing pack keeps the PCM write (proof
# path) or falls back to PCM (read path). 120 s amortizes the per-read-session
# list over the ~6-60 s flush cadence instead of listing once per flush.
_INDEX_TTL = 120
_MAX_INDEXES = 128


def invalidate_pack_index(bucket, uid: str, conversation_id: str):
    with _index_lock:
        _indexes.pop((getattr(bucket, 'name', ''), uid, conversation_id), None)


def _gapped_unframed(metadata: dict) -> bool:
    """A pack the writer recorded with gaps but without a declared frame schema."""
    if metadata.get('frame_schema') == FRAME_SCHEMA:
        return False
    try:
        return int(metadata['gap_count']) != 0
    except (KeyError, TypeError, ValueError):
        return False


def _custody_manifests(bucket, uid: str, conversation_id: str, *, deadline=None, timeout=10, max_count=10000):
    """Custody manifests written beside this conversation's unframed packs.

    ``commit_capture`` names the manifest directory exactly like the media
    directory, so one prefix listing maps every pack to its own manifest
    without a per-pack list.
    """
    prefix = f'audio-outbox/{uid}/{conversation_id}/'
    owner_prefix = f'audio-outbox/{uid}/'
    manifests = {}
    listing = bucket.list_blobs(prefix=prefix, timeout=io_timeout(deadline, timeout), retry=None, **discovery_fields())
    for index, blob in enumerate(listing):
        if index >= max_count or (deadline is not None and time.monotonic() >= deadline):
            raise TimeoutError('raw capture manifest index budget exhausted')
        if (blob.metadata or {}).get('format') != 'audio-custody-manifest-v1':
            continue
        # Key by the writer's shared name, exactly as media_name derives it from
        # the media path, so a single-segment pack name matches too.
        name = blob.name[len(owner_prefix) :].rsplit('/', 1)[0]
        manifests[name] = None if name in manifests else blob
    return manifests


@object_get_reader(Reader.PLAYBACK_INVENTORY)
def list_packs(
    bucket,
    uid: str,
    conversation_id: str,
    *,
    fresh=False,
    deadline=None,
    timeout=10,
    max_count=10000,
    strict=False,
    reuse_manifest_bodies=False,
    source_metadata=False,
    memo: ReadMemo | None = None,
    refusals: list | None = None,
    skipped: list | None = None,
    regional_map: Callable = map,
    covered: Callable[[float, float], bool] | None = None,
):
    """``refusals``: a pack ``strict`` would raise on is appended (span or None) and skipped instead,
    so the caller can raise only when that pack is needed for uncovered coverage.
    ``skipped``: every pack left out, whatever the reason, for a caller about to delete the originals.
    ``covered``: leaves out a pack whose whole capture interval it accepts, before reading its manifest."""
    key = (getattr(bucket, 'name', ''), uid, conversation_id)
    strict_cache = strict or refusals is not None
    with _index_lock:
        cached = _indexes.get(key)
        if not source_metadata and not fresh and not strict_cache and cached and cached[0] > time.monotonic():
            return cached[1]
    packs = []
    gapped_enabled = raw_live_gapped_packs_enabled()
    manifests = None
    if fresh or strict_cache or deadline is not None:
        memo = None
    # Only this call's own exhausted _custody_manifests LIST can supply
    # the unique live version. Never substitute a remembered manifest key.
    reuse_manifest_bodies = inventory_manifest_body_cache_enabled() and (
        (memo is None and default_on('PRIVATE_SYNC_LISTED_BODY_REUSE_ENABLED'))
        or (reuse_manifest_bodies and not fresh and not strict and deadline is None)
    )
    regional = canonical_regional_bucket()
    legacy = (
        ()
        if regional and getattr(bucket, 'name', None) == regional
        else bucket.list_blobs(
            prefix=f'raw-live/{uid}/{conversation_id}/',
            timeout=io_timeout(deadline, timeout),
            retry=None,
            **discovery_fields(),
        )
    )

    def project(source_bucket, blob, receipt):
        nonlocal manifests
        metadata = blob.metadata or {}

        def skip(reason, metadata=metadata, blob=blob, source_bucket=source_bucket):
            exclude(reason)
            if skipped is not None:
                skipped.append(
                    {
                        'reason': reason,
                        'start': metadata.get('capture_start'),
                        'end': metadata.get('capture_end'),
                        'sample_rate': metadata.get('sample_rate'),
                        'pcm_sha256': metadata.get('pcm_sha256'),
                        'path': blob.name,
                        'generation': getattr(blob, 'generation', None),
                        'bucket': source_bucket.name,
                    }
                )

        if metadata.get('clock_source') == 'arrival_estimate':
            # Legacy pusher clocks cannot position independent raw packs on a
            # capture timeline. Keep them recoverable by immutable receipt;
            # ordinary playback uses the legacy continuous PCM projection.
            skip('arrival_clock')
            return []
        start = end = None
        try:
            start, end = float(metadata['capture_start']), float(metadata['capture_end'])
            framed = metadata.get('frame_schema') == FRAME_SCHEMA
            gapped = not framed and int(metadata['gap_count']) != 0
            if gapped and not gapped_enabled:
                skip('disabled')
                return []
            if not span_valid(start, end):
                skip('bounds')
                return []
            if covered is not None and covered(start, end):
                return []
            if int(metadata['channels']) != 1:
                skip('channels')
                return []
            if metadata['codec'] not in {'opus', 'flac', 'pcm16', 'pcm8'}:
                skip('codec')
                return []
            if metadata.get('source_layout', 'mono') != 'mono':
                skip('layout')
                return []
            source = {
                'timestamp': start,
                'path': blob.name,
                'size': blob.size,
                'is_batch': False,
                'span': {'start': start, 'samples': round((end - start) * 16000), 'sample_rate': 16000},
                'raw_end': end,
                'generation': getattr(blob, 'generation', None),
                'pcm_sha256': metadata.get('pcm_sha256'),
            }
            if skipped is not None:
                source['capture_codec'] = metadata['codec']
                source['capture_session'] = metadata.get('capture_session_id') or blob.name
                source['capture_rate'] = metadata.get('sample_rate')
            if source_metadata:
                source.update(
                    metadata=dict(metadata),
                    metageneration=getattr(blob, 'metageneration', None),
                    source_metadata_reuse=True,
                    storage_class=getattr(blob, 'storage_class', None),
                )
            created = getattr(blob, 'time_created', None)
            if isinstance(created, datetime):
                source['raw_created_at'] = created.timestamp()
            if receipt is not None:
                source['bucket'] = source_bucket.name
                frames, rate = receipt_frames(
                    source_bucket, uid, receipt, deadline=deadline, memo=memo, unframed=not framed
                )
                return entries(frames, rate, source, allow_empty=not framed)
            elif framed:
                frames, rate = committed_frames(bucket, blob, uid, deadline=deadline, memo=memo)
                if sum(frame['gap_before'] for frame in frames) != int(metadata['gap_count']):
                    raise CoverageMismatch('capture gap count differs from frame table')
                return entries(frames, rate, source)
            elif gapped:
                # The writer kept the exact frame positions in the custody
                # manifest even though the media metadata omits the frame
                # schema. Without it the pack's internal gaps are unknowable,
                # so an unresolvable manifest stays excluded rather than being
                # decoded as one continuous stream.
                if manifests is None:
                    manifests = _custody_manifests(
                        bucket, uid, conversation_id, deadline=deadline, timeout=timeout, max_count=max_count
                    )
                manifest = manifests.get(media_name(blob.name, uid))
                if manifest is None:
                    code = 'ambiguous_manifest' if media_name(blob.name, uid) in manifests else 'missing_manifest'
                    skip(code)
                    if strict:
                        raise ValueError(RAW_CAPTURE_NO_MANIFEST)
                    if refusals is not None:
                        refusals.append(_refusal(start, end, RAW_CAPTURE_NO_MANIFEST, code))
                    return []
                frames, rate = unframed_frames(
                    bucket,
                    blob,
                    uid,
                    manifest.name,
                    deadline=deadline,
                    listed_manifest=manifest,
                    reuse_inventory_body=reuse_manifest_bodies,
                    memo=memo,
                    expected_gap_count=int(metadata['gap_count']),
                )
                # Only a fresh, complete inventory establishes a unique address.
                # Retained admission rechecks both versions before using it.
                if (
                    fresh
                    and source_metadata
                    and reuse_manifest_bodies
                    and admission_reuse_enabled()
                    and type(manifest.generation) is int
                    and manifest.generation > 0
                    and type(getattr(manifest, 'metageneration', None)) is int
                    and manifest.metageneration > 0
                ):
                    source['admission_manifest'] = (manifest.name, manifest.generation, manifest.metageneration)
                remember_gapped_manifest(memo, bucket, blob, uid, manifest)
                return entries(frames, rate, source, allow_empty=True)
            else:
                return [source]
        except (KeyError, ValueError, TypeError, NotFound) as error:
            skip('invalid')
            if strict:
                raise
            if refusals is not None:
                code = FRAME_TABLE_REFUSALS.get(str(error))
                refusals.append(_refusal(start, end, UNCOVERED_RAW_INVALID, code, broken=broken_pack_refusal(error)))
            return []

    def extend(items):
        if len(packs) + len(items) > max_count:
            raise TimeoutError('raw capture index budget exhausted')
        packs.extend(items)

    count = 0
    for blob in legacy:
        count += 1
        if count > max_count:
            raise TimeoutError('raw capture index budget exhausted')
        io_timeout(deadline)
        extend(project(bucket, blob, None))

    def project_receipt(read):
        return project(*read())

    # Playback maps only strict, fresh reads with no shared memo or diagnostics.
    # Reduce in route order to preserve tie-breaking for identical timestamps.
    reads = regional_reads(bucket, uid, conversation_id, deadline=deadline, timeout=timeout, limit=max_count - count)
    for items in regional_map(project_receipt, reads):
        io_timeout(deadline)
        extend(items)
    result = sorted(packs, key=lambda item: item['timestamp'])
    if source_metadata or skipped is not None or covered is not None:
        return result
    with _index_lock:
        if len(_indexes) >= _MAX_INDEXES:
            _indexes.pop(next(iter(_indexes)))
        _indexes[key] = (time.monotonic() + _INDEX_TTL, result)
    return result


def _refusal(start, end, reason, code=None, broken=None):
    """``code``: why the pack's frames cannot be placed. None: anything else, which ``broken`` names."""
    # A pack without valid capture bounds was never a placeable source in any
    # listing mode, so it cannot leave a hole in the units: stay tolerant.
    if start is None or end is None or not span_valid(start, end):
        return None
    span = {'start': start, 'samples': round((end - start) * 16000), 'sample_rate': 16000}
    return {'timestamp': start, 'raw_end': end, 'span': span, 'reason': reason, 'code': code, 'broken': broken}


def raise_uncovered_refusals(refusals, chunks, gaps=None):
    """Strict admission: a skipped pack refuses only when encoded chunks leave part of it uncovered.

    ``gaps``: receives those parts of a pack whose frames cannot be placed, instead of the refusal.
    """
    for refusal in refusals:
        uncovered = uncovered_raw_packs([refusal], chunks) if refusal is not None else []
        if not uncovered:
            continue
        if gaps is None or refusal['code'] is None:
            error = ValueError(refusal['reason'])
            setattr(error, 'refusal_code', refusal['code'] or refusal['broken'])
            raise error
        gaps.extend(uncovered)


def _separate_merge_captures(packs, chunks, skipped):
    """Keep a capture together when a spanless projection splits it differently.

    One chunk start can hide just one run of a gapped pack. Copying the rest independently
    would duplicate them in the result. With a second, arrival-clock recording, even whole
    packs can fall between chunk starts. Require proof for those in the same session too.
    """
    stamps = [chunk['timestamp'] for chunk in chunks if not chunk_span(chunk)]
    if not stamps:
        return packs
    by_session = any(item['reason'] == 'arrival_clock' for item in skipped)
    key = 'capture_session' if by_session else 'path'
    affected = {pack[key] for pack in packs if any(pack['timestamp'] <= t < pack['raw_end'] for t in stamps)}
    # Entries are in capture order. The final native offset includes every frame, even
    # when measured chunks already cover some runs and the merge only checks the others.
    frame_samples = {
        pack['path']: pack['raw_capture_offset_samples'] + pack['raw_capture_samples']
        for pack in packs
        if 'raw_capture_samples' in pack
    }
    remaining = []
    for pack in packs:
        if pack[key] in affected:
            skipped.append(
                {
                    'reason': 'unmeasured_chunk',
                    'start': pack['timestamp'],
                    'end': pack['raw_end'],
                    'run': pack,
                    'frame_samples': frame_samples.get(pack['path']),
                }
            )
        else:
            remaining.append(pack)
    return remaining


def _covered_by_time(packs, raw_chunks):
    """One entry for each pack that isn't listed whole. Other audio has its time, which doesn't prove the same sound."""

    def listed(items):
        samples = Counter()
        for item in items:
            samples[item.get('bucket'), item['path']] += item['span']['samples']
        return samples

    stored, visible = listed(packs), listed(raw_chunks)
    first = {}
    for pack in packs:
        first.setdefault((pack.get('bucket'), pack['path']), pack)
    return [
        {
            'reason': COVERED_BY_TIME,
            'start': pack['timestamp'],
            'end': pack['raw_end'],
            'seconds': (stored[key] - visible[key]) / 16000,
            'run': pack,
        }
        for key, pack in first.items()
        if visible[key] < stored[key]
    ]


def raw_chunks_for_listing(
    bucket,
    uid,
    conversation_id,
    chunks,
    *,
    enabled,
    include_raw=False,
    timeout=None,
    deadline=None,
    max_count=None,
    require_archive=False,
    list_raw=list_packs,
    source_metadata=False,
    memo=None,
    on_archive_error=None,
    strict_raw=False,
    skipped=None,
    raw_gaps=None,
):
    """Playback may fall back; independent replay proof requires a fresh complete inventory."""
    if not enabled:
        return []
    # Including every raw pack needs every pack; otherwise only an uncovered refusal does.
    refusals = [] if strict_raw and not include_raw else None
    strict = {'strict': True} if strict_raw and include_raw else {'refusals': refusals} if strict_raw else {}
    try:
        packs = (
            list_raw(
                bucket,
                uid,
                conversation_id,
                fresh=True,
                deadline=deadline,
                timeout=timeout or 10,
                max_count=max_count or 10000,
                **({'source_metadata': True} if source_metadata else {}),
                **({'skipped': skipped} if skipped is not None else {}),
                **strict,
            )
            if include_raw or require_archive
            else list_raw(bucket, uid, conversation_id, **({'memo': memo} if memo is not None else {}), **strict)
        )
        if skipped is not None and not include_raw:
            packs = _separate_merge_captures(packs, chunks, skipped)
        raw_chunks = packs if include_raw else uncovered_raw_packs(packs, chunks)
        if skipped is not None and not include_raw:
            skipped.extend(_covered_by_time(packs, raw_chunks))
        if refusals:
            raise_uncovered_refusals(refusals, chunks, raw_gaps)
        if max_count is not None and len(chunks) + len(raw_chunks) > max_count:
            raise TimeoutError('speaker audio listing budget exhausted')
        return raw_chunks
    except Exception:
        if require_archive or include_raw:
            raise
        if on_archive_error is not None:
            on_archive_error()
        log_failure('other')
        return []


def finish_audio_listing(chunks, raw_chunks, source_identity):
    chunks.extend(raw_chunks)
    if source_identity or raw_chunks:
        for chunk in chunks:
            span = chunk.get('span')
            if span and span['start'] != chunk['timestamp']:
                # Preserve the sample clock after encoded coverage replaces raw
                # fragments and across archive kill-switch changes.
                chunk['legacy_timestamp'] = chunk['timestamp']
                chunk['timestamp'] = span['start']
    return sorted(chunks, key=lambda item: item['timestamp'])


def _read_pack(
    bucket, path: str, uid: str, download_kwargs=None, sample_rate: int = 16000, *, frames=None, memo=None
) -> bytes:
    download_kwargs = {'timeout': 10, 'retry': None, **(download_kwargs or {})}
    generation = download_kwargs.get('if_generation_match')
    regional = canonical_regional_bucket()
    if raw_live_regional_bucket() or (regional and bucket.name == regional):
        timeout = download_kwargs.get('timeout')
        timeout = 10 if timeout is None else timeout
        deadline = time.monotonic() + timeout
        receipt = receipt_for_path(uid, path, timeout=timeout)
        if receipt is not None:
            if receipt['path'] != path:
                raise ValueError('regional raw-live media path mismatch')
            bucket = receipt_bucket(bucket, receipt['bucket'])
            if generation and int(generation) != int(receipt['generation']):
                raise ValueError('regional raw-live media generation mismatch')
            generation = int(receipt['generation'])
            download_kwargs['if_generation_match'] = generation
        elif bucket.name == regional:
            raise ValueError('regional raw-live media has no committed route')
        # A legacy object also spent part of its read budget checking the route.
        download_kwargs['timeout'] = io_timeout(deadline)
    else:
        receipt = None
    blob = bucket.blob(path, generation=int(generation)) if generation else bucket.blob(path)
    try:
        return _decode_pack(bucket, blob, uid, download_kwargs, sample_rate, frames=frames, memo=memo, receipt=receipt)
    except Exception as error:
        record(error_result(error), (blob.metadata or {}).get('codec'))
        raise


def _decode_pack(
    bucket, blob, uid: str, download_kwargs, sample_rate: int, *, frames=None, memo=None, receipt=None
) -> bytes:
    deadline = time.monotonic() + download_kwargs.get('timeout', 10)
    blob.reload(**(download_kwargs or {}))
    metadata = blob.metadata or {}
    supplied_frames = frames is not None
    if receipt is not None and metadata.get('sha256') != receipt['sha256']:
        raise ChecksumMismatch('regional raw-live media digest mismatch')
    if receipt is not None and not supplied_frames:
        unframed = metadata.get('frame_schema') != FRAME_SCHEMA
        frames, rate = receipt_frames(bucket, uid, receipt, deadline=deadline, memo=memo, unframed=unframed)
        expected = resampled_samples(sum(int(frame['samples']) for frame in frames), rate, sample_rate) * 2
    elif supplied_frames:
        rate = int(metadata['sample_rate'])
        expected = resampled_samples(validate_frames(frames, rate, allow_empty=True), rate, sample_rate) * 2
    elif metadata.get('frame_schema') == FRAME_SCHEMA:
        frames, rate = committed_frames(bucket, blob, uid, deadline=deadline, memo=memo)
        expected = resampled_samples(validate_frames(frames, rate), rate, sample_rate) * 2
    elif _gapped_unframed(metadata) and raw_live_gapped_packs_enabled():
        # A gapped pack's decoded length is the sum of its recorded frames, not
        # its wall span. The manifest is the only truthful source for both.
        frames, rate = gapped_frames(bucket, blob, uid, deadline=deadline, memo=memo)
        expected = resampled_samples(sum(int(frame['samples']) for frame in frames), rate, sample_rate) * 2
    else:
        expected = round((float(metadata['capture_end']) - float(metadata['capture_start'])) * sample_rate) * 2
    payload_kwargs = {**download_kwargs, 'timeout': io_timeout(deadline)}
    memo_key = None
    if memo is not None and not supplied_frames and default_on('PRIVATE_SYNC_REQUEST_READ_MEMO_ENABLED'):
        generation = getattr(blob, 'generation', None)
        metageneration = getattr(blob, 'metageneration', None)
        digest = metadata.get('sha256')
        if type(generation) is int and generation > 0 and type(metageneration) is int and metageneration > 0 and digest:
            # A pack's manifest may change independently of the pack metadata.
            frame_digest = hashlib.sha256(json.dumps(frames, sort_keys=True).encode()).digest() if frames else None
            memo_key = (bucket.name, uid, blob.name, generation, metageneration, digest, sample_rate, frame_digest)
            cached = memo.get(memo_key)
            if cached is not None:
                pcm, encoded_size = cached
                avoided('pack_memo', 'payload', payload_bytes=encoded_size)
                return pcm
            payload_kwargs.update(if_generation_match=generation, if_metageneration_match=metageneration)
    try:
        raw = blob.download_as_bytes(**payload_kwargs)
    except PreconditionFailed:
        if memo_key is None:
            raise
        # The optimization added a version fence. Retry the ordinary read once
        # with fresh metadata and the original caller's generation constraint.
        REPLACEMENT_CALLS.labels('pack_memo', 'payload').inc()
        pinned = download_kwargs.get('if_generation_match')
        fresh_blob = bucket.blob(blob.name, generation=int(pinned)) if pinned else bucket.blob(blob.name)
        return _decode_pack(
            bucket, fresh_blob, uid, {**download_kwargs, 'timeout': io_timeout(deadline)}, sample_rate, receipt=receipt
        )
    encoded_size = len(raw)
    if metadata.get('encrypted') == 'true':
        try:
            raw = encryption.decrypt_audio_file(raw, uid)
        except Exception as error:
            raise DecryptError('capture decrypt failed') from error
    if hashlib.sha256(raw).hexdigest() != metadata.get('sha256'):
        raise ChecksumMismatch('capture checksum mismatch')
    try:
        if frames is not None and metadata.get('format') == WAL_FORMAT:
            # Only the omi-wal container carries per-packet byte ranges. A
            # gapped flac/pcm16 pack encodes the captured PCM contiguously, so
            # the ordinary decoder already returns exactly the recorded samples.
            pcm = decode_capture_frames(raw, metadata, frames, sample_rate)
        else:
            pcm = decode_capture(raw, metadata, sample_rate)
    except Exception as error:
        raise DecodeError('capture decode failed') from error
    if abs(len(pcm) - expected) > 2:
        raise CoverageMismatch('capture sample coverage mismatch')
    if memo is not None and memo_key is not None:
        memo.put(memo_key, (pcm, encoded_size), len(pcm))
    return pcm


@object_get_reader(Reader.PLAYBACK_MEDIA)
def read_pack(
    bucket, path: str, uid: str, download_kwargs=None, sample_rate: int = 16000, *, frames=None, memo=None
) -> bytes:
    pcm = _read_pack(bucket, path, uid, download_kwargs, sample_rate, frames=frames, memo=memo)
    record('ok')
    return pcm


def pcm_for_span(bucket, uid: str, conversation_id: str, span, *, expected_sha256: str | None = None, memo=None):
    if not span or span['sample_rate'] != 16000 or not expected_sha256:
        # Historical PCM often has no raw identity. This optional lookup is
        # not a raw read attempt until a covering raw candidate is found.
        return None
    start = float(span['start'])
    count = int(span['samples']) * 2
    matched = False
    try:
        packs = list_packs(bucket, uid, conversation_id)
    except Exception as error:
        record(error_result(error))
        raise
    for pack in packs:
        if pack['timestamp'] <= start + 0.0001 and pack['raw_end'] >= start + count / 32000 - 0.0001:
            matched = True
            pcm = _read_pack(bucket, pack['path'], uid, memo=memo)
            offset = (pack.get('raw_offset_samples', 0) + round((start - pack['timestamp']) * 16000)) * 2
            selected = pcm[offset : offset + count]
            if len(selected) == count and hashlib.sha256(selected).hexdigest() == expected_sha256:
                record('ok')
                return selected
    if matched:
        record('identity_mismatch')
    return None


def pcm_for_projection(bucket, uid: str, metadata: dict, sample_rate: int, *, memo=None):
    """A framed projection points to disjoint spans, never a synthetic wall interval."""
    try:
        receipt = json.loads(metadata['framed_receipt'])
        if sample_rate != receipt['sample_rate']:
            return None
        receipt_frames(bucket, uid, receipt, memo=memo)
    except Exception as error:
        record(error_result(error))
        raise
    # The shared raw read boundary records decode failures with its loaded codec.
    pcm = _read_pack(
        receipt_bucket(bucket, receipt['bucket']),
        receipt['path'],
        uid,
        {'if_generation_match': int(receipt['generation'])},
        sample_rate,
        memo=memo,
    )
    if hashlib.sha256(pcm).hexdigest() != receipt['pcm_sha256'] or receipt['pcm_sha256'] != metadata.get('pcm_sha256'):
        record('identity_mismatch')
        return None
    record('ok')
    return pcm


def _measured_union(chunks: list[dict]) -> tuple[list[tuple[int, int]], list[float]]:
    """Merged 16 kHz sample intervals of the measured chunks, and the starts of the spanless ones."""
    covered: list[tuple[int, int]] = []
    unknown = []
    for item in chunks:
        span = chunk_span(item)
        if span and span_valid(span['start'], span['start'] + span['samples'] / span['sample_rate']):
            covered.append(
                (round(span['start'] * 16000), round((span['start'] + span['samples'] / span['sample_rate']) * 16000))
            )
        else:
            unknown.append(item['timestamp'])
    union: list[tuple[int, int]] = []
    for start, end in sorted(covered):
        if union and start <= union[-1][1]:
            union[-1] = (union[-1][0], max(union[-1][1], end))
        else:
            union.append((start, end))
    return union, unknown


def covers_interval(chunks: list[dict]) -> Callable[[float, float], bool]:
    """Whether measured chunks hold every sample of an interval. Spanless chunks prove nothing."""
    union, _ = _measured_union(chunks)
    ends = [end for _, end in union]

    def covered(start: float, end: float) -> bool:
        first = round(start * 16000)
        last = max(round(end * 16000), first + round((end - start) * 16000))
        index = bisect_right(ends, first)
        return index < len(union) and union[index][0] <= first and last <= union[index][1]

    return covered


def uncovered_raw_packs(packs: list[dict], chunks: list[dict]) -> list[dict]:
    """Project only uncovered raw intervals; never infer coverage from blob size."""
    union, unknown = _measured_union(chunks)
    ends = [end for _, end in union]
    result = []
    # A reconnect can commit a second raw receipt before projection detects a
    # conflict. Prefer the earlier immutable media creation time, regardless of
    # prefix-list order or the new window's start/end; retain only its new tail.
    for pack in sorted(packs, key=lambda item: (item.get('raw_created_at') is None, item.get('raw_created_at', 0))):
        # Keep historical selection for spanless legacy entries: their encoded
        # size is not proof of sample coverage.
        if any(pack['timestamp'] <= stamp < pack['raw_end'] for stamp in unknown):
            continue
        original_start = round(pack['timestamp'] * 16000)
        original_end = original_start + pack['span']['samples']
        cursor = original_start
        remaining = []
        index = bisect_right(ends, cursor)
        while index < len(union) and union[index][0] < original_end and cursor < original_end:
            lo, hi = union[index]
            if lo > cursor:
                remaining.append((cursor, min(lo, original_end)))
            cursor = max(cursor, hi)
            index += 1
        if cursor < original_end:
            remaining.append((cursor, original_end))
        for start, end in remaining:
            item = dict(pack)
            if start != original_start or end != original_end:
                item.update(
                    timestamp=start / 16000,
                    raw_end=end / 16000,
                    raw_source_start=pack['timestamp'],
                    span={'start': start / 16000, 'samples': end - start, 'sample_rate': 16000},
                )
                if 'raw_offset_samples' in pack:
                    item['raw_offset_samples'] = pack['raw_offset_samples'] + start - original_start
                    if 'raw_capture_rate' in pack:
                        rate = pack['raw_capture_rate']
                        capture_start = pack['raw_capture_offset_samples']
                        capture_end = capture_start + pack['raw_capture_samples']
                        # Only quantize cut edges. A rounded rendition length
                        # cannot reconstruct the original capture endpoints.
                        if start != original_start:
                            capture_start = min(
                                capture_end, max(capture_start, round(item['raw_offset_samples'] * rate / 16000))
                            )
                        if end != original_end:
                            capture_end = max(
                                capture_start,
                                min(
                                    capture_end,
                                    round((pack['raw_offset_samples'] + end - original_start) * rate / 16000),
                                ),
                            )
                        item.update(
                            raw_capture_offset_samples=capture_start,
                            raw_capture_samples=capture_end - capture_start,
                        )
                    item.pop('raw_source_start', None)
            result.append(item)
        # Claim this pack's interval for subsequent raw packs, just as encoded
        # spans already claim theirs. No stored bytes or frame times change.
        merged = []
        for lo, hi in sorted([*union, (original_start, original_end)]):
            if merged and lo <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], hi))
            else:
                merged.append((lo, hi))
        union = merged
        ends = [hi for _, hi in union]
    return sorted(result, key=lambda item: item['timestamp'])


def select_raw_pcm(pcm: bytes, chunk: dict, sample_rate: int) -> bytes:
    """A listing fragment selects exact samples from the unchanged source pack."""
    if 'raw_source_start' not in chunk and 'raw_offset_samples' not in chunk:
        return pcm
    span = chunk['span']
    # Upsampling can put a 16 kHz cut between two source sample boundaries.
    # Keep that rendition's exact bounds as well as the native capture bounds.
    if 'raw_capture_rate' in chunk and sample_rate != 16000:
        rate = chunk['raw_capture_rate']
        start = resampled_samples(chunk['raw_capture_offset_samples'], rate, sample_rate)
        end = resampled_samples(chunk['raw_capture_offset_samples'] + chunk['raw_capture_samples'], rate, sample_rate)
        selected = pcm[start * 2 : end * 2]
        if len(selected) != (end - start) * 2:
            raise ValueError('raw playback fragment has incomplete sample coverage')
        return selected
    offset = (
        round(chunk['raw_offset_samples'] * sample_rate / 16000)
        if 'raw_offset_samples' in chunk
        else round((chunk['timestamp'] - chunk['raw_source_start']) * sample_rate)
    ) * 2
    count = round(span['samples'] * sample_rate / span['sample_rate']) * 2
    selected = pcm[offset : offset + count]
    if len(selected) != count:
        raise ValueError('raw playback fragment has incomplete sample coverage')
    return selected
