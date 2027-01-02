"""Authenticated reference manifests over retained audio; never copies canonical audio.

Pure decoding shared by the CPU admission coordinator and the GPU artifact reader.
Every source is owner/conversation scoped and pinned to a GCS generation. The
batch retention outbox owns only the small manifest, never the retained source.
"""

import audioop
import hashlib
import json
import logging
import struct
from typing import Callable

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from google.api_core.exceptions import PreconditionFailed

from config.policy.kill_switches import kill_switch
from utils.other.private_sync_get_metrics import Reader, object_get_reader
from config.record_wal_storage import canonical_regional_bucket
from config.refactor_modes import default_on
from utils.other.gcs_read_reuse import ReadMemo, REPLACEMENT_CALLS, avoided
from utils.batch_pipeline.audio import audio_unit, with_context
from utils.batch_pipeline import leaf_timings, record_seal_profile, worker_metrics
from utils.observability.fallback import record_fallback
from utils.observability.reasons import FetchDecodeFailureReason
from utils.other.audio_frame_table import FRAME_SCHEMA, gapped_frames, resampled_samples
from utils.other.audio_opus import decode_opus_to_pcm, opus_packet_samples
from utils.other.raw_audio import WAL_FORMAT, decode_capture, decode_capture_frames, wal_packets

logger = logging.getLogger(__name__)

MAGIC = b'OMIRECORD1\n'
MAX_SOURCE_BYTES = 256 * 1024 * 1024
MAX_REFERENCES = 4096
_HEX_DIGITS = frozenset('0123456789abcdef')


def _is_sha256_hex(value: object) -> bool:
    """Return True only for a strict 64-character lowercase hexadecimal SHA-256 string."""
    return isinstance(value, str) and len(value) == 64 and all(ch in _HEX_DIGITS for ch in value)


def batch_timing_store(references: list[dict]) -> str | None:
    """Only homogeneous live PCM custody references prove the batch clock."""
    if references and all(str(ref.get('path') or '').endswith(('.batch.enc', '.batch.bin')) for ref in references):
        return 'batch'
    return None


class InvalidRetainedManifest(ValueError):
    """The stored manifest itself can never materialize; a retry reads the same bytes."""


class RetainedPcmDigestChanged(ValueError):
    """A pinned source's decoded PCM repeatedly disagrees with the manifest digest.

    Raised only after an opted-in confirmation read of the same ref mismatches
    again, so the disagreement is repeatable rather than one transient read.
    Carries no reference, URI or bytes."""


def _expected_pcm16_mono_bytes(samples: int, sample_rate: int, channels: int) -> tuple[int, int]:
    """Return (expected_bytes, tolerance_bytes) for mono 16kHz PCM16 output."""
    if sample_rate == 16000 and channels == 1:
        return samples * 2, 0
    return resampled_samples(samples, sample_rate, 16000) * 2, 2


def _verify_wal_frames_pcm_length(pcm: bytes, metadata: dict, frames: list[dict]) -> None:
    rate = int(metadata['sample_rate'])
    channels = int(metadata['channels'])
    total_samples = sum(int(frame['samples']) for frame in frames)
    expected_bytes, tolerance = _expected_pcm16_mono_bytes(total_samples, rate, channels)
    if not pcm or len(pcm) % 2 or total_samples <= 0 or abs(len(pcm) - expected_bytes) > tolerance:
        raise ValueError('retained decoded PCM length mismatch')


def _verify_wal_stream_pcm_length(raw: bytes, pcm: bytes, metadata: dict) -> None:
    rate = int(metadata['sample_rate'])
    channels = int(metadata['channels'])
    packets = list(wal_packets(raw))
    sequence_count = metadata.get('sequence_count')
    if sequence_count is not None and str(sequence_count).lower() not in {'', 'unknown'}:
        seq_str = str(sequence_count)
        if not (seq_str.isascii() and seq_str.isdigit()) or len(packets) != int(seq_str):
            raise ValueError('retained decoded PCM length mismatch')
    total_samples = sum(opus_packet_samples(packet, rate) for packet in packets)
    expected_bytes, tolerance = _expected_pcm16_mono_bytes(total_samples, rate, channels)
    if not pcm or len(pcm) % 2 or total_samples <= 0 or abs(len(pcm) - expected_bytes) > tolerance:
        raise ValueError('retained decoded PCM length mismatch')


def _verify_opus_chunk_pcm_length(raw: bytes, pcm: bytes, metadata: dict) -> None:
    if len(raw) < 8:
        raise ValueError('retained decoded PCM length mismatch')
    packet_count, original_pcm_len = struct.unpack_from('<II', raw, 0)
    offset = 8
    raw_decoded_bytes = 0
    for _ in range(packet_count):
        if offset + 2 > len(raw):
            raise ValueError('retained decoded PCM length mismatch')
        pkt_len = struct.unpack_from('<H', raw, offset)[0]
        offset += 2
        if offset + pkt_len > len(raw):
            raise ValueError('retained decoded PCM length mismatch')
        raw_decoded_bytes += opus_packet_samples(raw[offset : offset + pkt_len], 16000) * 2
        offset += pkt_len
    if offset != len(raw) or raw_decoded_bytes <= 0 or not pcm or len(pcm) % 2:
        raise ValueError('retained decoded PCM length mismatch')
    if original_pcm_len > 0:
        if original_pcm_len % 2 or original_pcm_len > raw_decoded_bytes or len(pcm) != original_pcm_len:
            raise ValueError('retained decoded PCM length mismatch')
    elif len(pcm) != raw_decoded_bytes:
        raise ValueError('retained decoded PCM length mismatch')
    v2_samples = metadata.get('v2_samples')
    if v2_samples is not None and str(v2_samples).lower() not in {'', 'unknown'}:
        v2_str = str(v2_samples)
        if not (v2_str.isascii() and v2_str.isdigit()) or len(pcm) != int(v2_str) * 2:
            raise ValueError('retained decoded PCM length mismatch')


def decode_source(raw: bytes, ref: dict, owner_key: bytes, *, frames: list[dict] | None = None) -> bytes:
    ref.pop('_retained_opus_verified', None)
    ref.pop('_raw_sha256', None)
    want_raw_sha256 = ref.pop('_want_raw_sha256', None) is True
    if not raw or len(raw) > MAX_SOURCE_BYTES:
        raise ValueError('invalid retained audio size')
    metadata = ref.get('metadata') or {}
    path = ref['path']
    encrypted = path.endswith('.enc') or metadata.get('encrypted') == 'true'
    if encrypted:
        decoded, offset = bytearray(), 0
        aes = AESGCM(owner_key)
        with leaf_timings.measure('decrypt'):
            while offset < len(raw):
                if offset + 4 > len(raw):
                    raise ValueError('truncated encrypted audio length')
                size = struct.unpack_from('>I', raw, offset)[0]
                offset += 4
                if not 28 <= size <= MAX_SOURCE_BYTES or offset + size > len(raw):
                    raise ValueError('invalid encrypted audio frame')
                decoded.extend(aes.decrypt(raw[offset : offset + 12], raw[offset + 12 : offset + size], None))
                offset += size
        raw = bytes(decoded)
    if path.startswith('raw-live/'):
        expected_sha256 = metadata.get('sha256')
        if (
            not isinstance(expected_sha256, str)
            or not expected_sha256
            or hashlib.sha256(raw).hexdigest() != expected_sha256
        ):
            raise ValueError('retained capture checksum mismatch')
        if metadata.get('format') == WAL_FORMAT:
            if frames is not None:
                # A gapped pack's retained zero-sample frames are not decodable
                # packets; walking the writer's own frame table keeps every sample
                # at its capture position instead of failing on the diagnostic row.
                pcm = leaf_timings.call('decode', decode_capture_frames, raw, metadata, frames, 16000)
                _verify_wal_frames_pcm_length(pcm, metadata, frames)
                ref['_retained_opus_verified'] = {'source_kind': 'raw_live_frames', 'pcm_bytes': len(pcm)}
                return pcm
            pcm = leaf_timings.call('decode', decode_capture, raw, metadata, 16000)
            _verify_wal_stream_pcm_length(raw, pcm, metadata)
            ref['_retained_opus_verified'] = {'source_kind': 'raw_live_wal', 'pcm_bytes': len(pcm)}
            return pcm
        return leaf_timings.call('decode', decode_capture, raw, metadata, 16000)
    if '.opus' in path:
        has_meta_sha256 = 'sha256' in metadata
        has_ref_raw_sha256 = 'raw_sha256' in ref
        actual_sha256 = (
            hashlib.sha256(raw).hexdigest() if (has_meta_sha256 or has_ref_raw_sha256 or want_raw_sha256) else None
        )
        if has_meta_sha256:
            expected_sha256 = metadata['sha256']
            if not _is_sha256_hex(expected_sha256) or expected_sha256 != actual_sha256:
                raise ValueError('retained capture checksum mismatch')
        if has_ref_raw_sha256:
            expected_raw_sha256 = ref['raw_sha256']
            if not _is_sha256_hex(expected_raw_sha256) or expected_raw_sha256 != actual_sha256:
                raise ValueError('retained capture checksum mismatch')
        pcm = leaf_timings.call('decode', decode_opus_to_pcm, raw, sample_rate=16000)
        if has_meta_sha256 or has_ref_raw_sha256:
            _verify_opus_chunk_pcm_length(raw, pcm, metadata)
            ref['_retained_opus_verified'] = {'source_kind': 'opus_chunk', 'pcm_bytes': len(pcm)}
        if want_raw_sha256:
            ref['_raw_sha256'] = actual_sha256
        return pcm
    rate = int(ref.get('sample_rate', 16000))
    if len(raw) % 2 or not 8000 <= rate <= 48000:
        raise ValueError('invalid retained PCM')
    return leaf_timings.call('decode', audioop.ratecv, raw, 2, 1, rate, 16000, None)[0] if rate != 16000 else raw


def validate_reference(ref: dict, uid: str, conversation_id: str, allowed_buckets: set[str]) -> None:
    if not ref.get('bucket') or ref['bucket'] not in allowed_buckets:
        # The allowed set is deploy configuration, not the manifest: stay retryable.
        raise ValueError('retained audio reference is outside admitted source')
    path = ref.get('path', '')
    if (
        not isinstance(path, str)
        or not path.startswith((f'chunks/{uid}/{conversation_id}/', f'raw-live/{uid}/{conversation_id}/'))
        or (ref['bucket'] == canonical_regional_bucket() and not path.startswith(f'raw-live/{uid}/{conversation_id}/'))
        or any(part in {'.', '..'} for part in path.split('/'))
        or not str(ref.get('generation', '')).isdigit()
        or int(ref['generation']) <= 0
    ):
        raise InvalidRetainedManifest('retained audio reference is outside admitted source')


def listed_reference(chunk, default_bucket):
    ref = {
        'path': chunk['path'],
        'bucket': chunk.get('bucket', default_bucket),
        'generation': int(chunk['generation']),
    }
    if chunk.get('span'):
        ref['sample_rate'] = int(chunk['span'].get('sample_rate', 16000))
    return ref


def download_version(blob, generation, metageneration, timeout):
    return leaf_timings.call(
        'download',
        blob.download_as_bytes,
        if_generation_match=generation,
        **({'if_metageneration_match': metageneration} if metageneration else {}),
        timeout=timeout,
        retry=None,
    )


@object_get_reader(Reader.BATCH_SOURCE)
def read_reference(
    client,
    ref: dict,
    uid: str,
    conversation_id: str,
    allowed_buckets: set[str],
    key: bytes,
    *,
    source_metadata=False,
    read_budget=None,
    listed_source=None,
    frames=None,
    record_source_proof=False,
    record_raw_sha256=False,
    report_payload_bytes=False,
    retry_stale_metadata=False,
    memo=None,
    fragment_memo: ReadMemo | None = None,
    pending_download=None,
) -> bytes:
    validate_reference(ref, uid, conversation_id, allowed_buckets)
    generation = int(ref['generation'])
    blob = client.bucket(ref['bucket']).blob(ref['path'], generation=generation)
    if read_budget is not None:
        read_budget.begin()
    # Data generation alone does not fence metadata-only updates (sample rate,
    # encryption/checksum metadata). Only a versioned listing can replace the GET.
    reuse_metadata = default_on('BATCH_SOURCE_VERIFIED_METADATA_REUSE_ENABLED')
    listed = listed_source or {}
    size = listed.get('size')
    metageneration = listed.get('metageneration')
    use_listing = (
        reuse_metadata
        and size is not None
        and (not source_metadata or 'metadata' in listed)
        and type(metageneration) is int
        and metageneration > 0
    )
    record_source_proof = record_source_proof and reuse_metadata

    def reload_source():
        record_seal_profile.metadata_reload()
        leaf_timings.call(
            'download_metadata',
            blob.reload,
            if_generation_match=generation,
            timeout=read_budget.timeout(30) if read_budget is not None else 30,
            retry=None,
        )
        return blob.size, getattr(blob, 'metageneration', None), (blob.metadata or {}) if source_metadata else {}

    def download(size, metageneration):
        if not size or not 0 < size <= MAX_SOURCE_BYTES:
            raise ValueError('retained audio source exceeds size budget')
        if read_budget is not None:
            read_budget.reserve(size)
        timeout = read_budget.timeout(60) if read_budget is not None else 60
        return download_version(blob, generation, metageneration, timeout)

    fragment_key = None
    fragment_hit = False
    if (
        fragment_memo is not None
        and use_listing
        and listed.get('storage_class') == 'COLDLINE'
        and listed.get('raw_offset_samples') is not None
        and listed.get('source_metadata_reuse') is True
        and read_budget is None
        and not retry_stale_metadata
        and type(size) is int
        and 0 < size <= MAX_SOURCE_BYTES
    ):
        # Only encoded bytes are immutable. Resolve the independent frame
        # manifest and verify/decode again before selecting each slice.
        fragment_key = (ref['bucket'], ref['path'], generation, metageneration, size)
    if use_listing:
        metadata = listed.get('metadata') or {}
        raw = fragment_memo.get(fragment_key) if fragment_memo is not None and fragment_key is not None else None
        try:
            if raw is None:
                raw = pending_download.result() if pending_download is not None else download(size, metageneration)
            else:
                avoided('coldline_fragment', 'payload', payload_bytes=len(raw))
                fragment_hit = True
        except PreconditionFailed:
            # Seal and ACK callers must refuse raced inventory proof. Only a
            # materializer with an authenticated decoded-PCM digest may retry.
            if not retry_stale_metadata:
                raise
            if read_budget is not None:
                # A failed precondition returns no object body.
                read_budget.release_reserved(size)
            REPLACEMENT_CALLS.labels('source_metadata', 'payload').inc()
            size, metageneration, metadata = reload_source()
            raw = download(size, metageneration)
        else:
            if not fragment_hit and listed.get('source_metadata_reuse'):
                avoided('source_metadata', 'metadata')
    else:
        size, metageneration, metadata = reload_source()
        raw = download(size, metageneration if record_source_proof else None)
    if source_metadata:
        ref['metadata'] = metadata
        if 'sample_rate' not in ref:
            ref['sample_rate'] = int(metadata.get('record_sample_rate', 16000))
    if record_source_proof and type(metageneration) is int and metageneration > 0:
        ref['source_size'] = size
        ref['source_metageneration'] = metageneration
    if report_payload_bytes:
        ref['_gcs_payload_bytes'] = len(raw)
    if not fragment_hit:
        record_seal_profile.received(len(raw))
    if read_budget is not None:
        read_budget.record_received(len(raw))
        read_budget.timeout(60)
    if frames is None and ref['path'].startswith('raw-live/') and metadata:
        # A gapped, unframed omi-wal pack has no declared frame schema, so the
        # ordinary decoder would try to decode its retained zero-sample
        # diagnostic rows. Resolve the writer's own frame table and decode
        # through it. A gapped flac/pcm16 pack encodes the captured PCM
        # contiguously, so the ordinary decoder already returns its samples.
        if (
            metadata.get('format') == WAL_FORMAT
            and metadata.get('frame_schema') != FRAME_SCHEMA
            and int(metadata.get('gap_count') or 0) != 0
        ):
            frames, _ = gapped_frames(
                client.bucket(ref['bucket']),
                blob,
                uid,
                metadata=metadata,
                memo=memo,
                reuse_inventory_body=use_listing and listed.get('source_metadata_reuse') is True,
            )
    want_opus_verified = ref.pop('_want_opus_verified', None) is True
    ref.pop('_raw_sha256', None)
    ref.pop('_want_raw_sha256', None)
    if record_raw_sha256 and '.opus' in ref['path'] and not ref['path'].startswith('raw-live/'):
        ref['_want_raw_sha256'] = True
    with record_seal_profile.inventory_read('decode_source'):
        pcm = decode_source(raw, ref, key, frames=frames)
    if fragment_memo is not None and fragment_key is not None and not fragment_hit and len(raw) == size:
        fragment_memo.put(fragment_key, raw, len(raw) + len(ref['path']))
    if not want_opus_verified:
        ref.pop('_retained_opus_verified', None)
    raw_sha256 = ref.pop('_raw_sha256', None)
    if record_raw_sha256 and _is_sha256_hex(raw_sha256):
        ref['raw_sha256'] = raw_sha256
    return pcm


_EXACT_FETCH_DECODE_REASONS: dict[str, FetchDecodeFailureReason] = {
    'staging requires 16kHz mono PCM16 WAV': FetchDecodeFailureReason.STAGED_AUDIO_INVALID,
    'invalid staged audio length': FetchDecodeFailureReason.STAGED_AUDIO_INVALID,
    'truncated staged WAV': FetchDecodeFailureReason.STAGED_AUDIO_INVALID,
    'retained PCM digest changed': FetchDecodeFailureReason.RETAINED_PCM_DIGEST_CHANGED,
    'retained decoded PCM length mismatch': FetchDecodeFailureReason.RETAINED_PCM_LENGTH_MISMATCH,
    'retained capture checksum mismatch': FetchDecodeFailureReason.RETAINED_CAPTURE_CHECKSUM_MISMATCH,
    'invalid retained audio size': FetchDecodeFailureReason.RETAINED_AUDIO_SIZE_INVALID,
    'truncated encrypted audio length': FetchDecodeFailureReason.ENCRYPTED_AUDIO_TRUNCATED,
    'invalid encrypted audio frame': FetchDecodeFailureReason.ENCRYPTED_AUDIO_FRAME_INVALID,
    'invalid retained PCM': FetchDecodeFailureReason.RETAINED_PCM_INVALID,
    'retained audio reference is outside admitted source': FetchDecodeFailureReason.RETAINED_SOURCE_BUCKET_REJECTED,
    'retained audio source exceeds size budget': FetchDecodeFailureReason.RETAINED_SOURCE_SIZE_BUDGET,
    'truncated WAL length': FetchDecodeFailureReason.WAL_PACKET_INVALID,
    'invalid WAL packet': FetchDecodeFailureReason.WAL_PACKET_INVALID,
    'capture PCM is not sample-aligned': FetchDecodeFailureReason.CAPTURE_DECODE_INVALID,
    'capture format cannot serve playback': FetchDecodeFailureReason.CAPTURE_DECODE_INVALID,
    'capture decoder produced no PCM': FetchDecodeFailureReason.CAPTURE_DECODE_INVALID,
    'frame decode requires the omi-wal container': FetchDecodeFailureReason.CAPTURE_DECODE_INVALID,
    'capture frame exceeds its container': FetchDecodeFailureReason.CAPTURE_DECODE_INVALID,
    'capture frame differs from its manifest': FetchDecodeFailureReason.CAPTURE_DECODE_INVALID,
    'capture frame decoded to a different sample count': FetchDecodeFailureReason.CAPTURE_DECODE_INVALID,
    'invalid capture frame table': FetchDecodeFailureReason.CAPTURE_DECODE_INVALID,
    'invalid capture frame': FetchDecodeFailureReason.CAPTURE_DECODE_INVALID,
    'capture frames overlap': FetchDecodeFailureReason.CAPTURE_DECODE_INVALID,
    'capture gap marker differs from frame positions': FetchDecodeFailureReason.CAPTURE_DECODE_INVALID,
    'frame manifest owner mismatch': FetchDecodeFailureReason.CAPTURE_DECODE_INVALID,
    'frame manifest requires generation': FetchDecodeFailureReason.CAPTURE_DECODE_INVALID,
    'frame manifest exceeds read bound': FetchDecodeFailureReason.CAPTURE_DECODE_INVALID,
    'frame manifest checksum mismatch': FetchDecodeFailureReason.CAPTURE_DECODE_INVALID,
    'unknown capture frame schema': FetchDecodeFailureReason.CAPTURE_DECODE_INVALID,
    'capture frame media mismatch': FetchDecodeFailureReason.CAPTURE_DECODE_INVALID,
    'regional raw-live manifest requires a committed route': FetchDecodeFailureReason.CAPTURE_DECODE_INVALID,
    'capture pack owner mismatch': FetchDecodeFailureReason.CAPTURE_DECODE_INVALID,
    'gapped capture has no unique custody manifest': FetchDecodeFailureReason.CAPTURE_DECODE_INVALID,
    'frame receipt owner mismatch': FetchDecodeFailureReason.CAPTURE_DECODE_INVALID,
    'frame receipt media mismatch': FetchDecodeFailureReason.CAPTURE_DECODE_INVALID,
    'frame receipt sample mismatch': FetchDecodeFailureReason.CAPTURE_DECODE_INVALID,
    'invalid Opus packet header': FetchDecodeFailureReason.OPUS_PACKET_INVALID,
    'truncated Opus frame-count header': FetchDecodeFailureReason.OPUS_PACKET_INVALID,
    'invalid Opus packet duration': FetchDecodeFailureReason.OPUS_PACKET_INVALID,
    'stored batch artifact exceeds bounded payload size': FetchDecodeFailureReason.STAGED_ARTIFACT_SIZE_INVALID,
    'invalid batch artifact envelope': FetchDecodeFailureReason.STAGED_ARTIFACT_ENVELOPE_INVALID,
    'artifact must be an owner/segment-bound generation-pinned staging reference': FetchDecodeFailureReason.STAGED_ARTIFACT_REFERENCE_INVALID,
    'retained audio requires a registered conversation': FetchDecodeFailureReason.RETAINED_CONVERSATION_MISSING,
    'decoded duration differs from admitted capture': FetchDecodeFailureReason.DECODED_DURATION_MISMATCH,
}

_PREFIX_FETCH_DECODE_REASONS: tuple[tuple[str, FetchDecodeFailureReason], ...] = (
    ('Opus data too short:', FetchDecodeFailureReason.OPUS_STREAM_TRUNCATED),
    ('Truncated Opus data:', FetchDecodeFailureReason.OPUS_STREAM_TRUNCATED),
    ('Opus packet count ', FetchDecodeFailureReason.OPUS_PACKET_INVALID),
    ('Invalid PCM16 length in Opus header:', FetchDecodeFailureReason.OPUS_PACKET_INVALID),
    ('Opus header length ', FetchDecodeFailureReason.RETAINED_PCM_LENGTH_MISMATCH),
    ('Opus header claims ', FetchDecodeFailureReason.RETAINED_PCM_LENGTH_MISMATCH),
)


def fetch_decode_failure_reason(exc: BaseException) -> str:
    """Classify fetch_decode errors into bounded observability reason tokens."""
    if isinstance(exc, InvalidRetainedManifest):
        return FetchDecodeFailureReason.INVALID_RETAINED_MANIFEST.value
    if isinstance(exc, RetainedPcmDigestChanged):
        return FetchDecodeFailureReason.RETAINED_PCM_DIGEST_CHANGED.value
    if not isinstance(exc, ValueError):
        return FetchDecodeFailureReason.UNCLASSIFIED.value
    message = str(exc)
    reason = _EXACT_FETCH_DECODE_REASONS.get(message)
    if reason is not None:
        return reason.value
    for prefix, prefix_reason in _PREFIX_FETCH_DECODE_REASONS:
        if message.startswith(prefix):
            return prefix_reason.value
    return FetchDecodeFailureReason.UNCLASSIFIED.value


def _accept_verified_opus_digest_mismatch(loaded: dict, source: bytes) -> str | None:
    if not kill_switch('BATCH_PIPELINE_RETAINED_OPUS_DIGEST_TOLERANCE_ENABLED', log=False):
        return None
    verified = loaded.get('_retained_opus_verified')
    if not isinstance(verified, dict):
        return None
    source_kind = verified.get('source_kind')
    pcm_bytes = verified.get('pcm_bytes')
    if (
        source_kind not in worker_metrics.RETAINED_OPUS_DIGEST_ACCEPTED_SOURCES
        or type(pcm_bytes) is not int
        or pcm_bytes <= 0
        or pcm_bytes != len(source)
        or len(source) % 2
    ):
        return None
    expected_frames = loaded.get('source_frames')
    if expected_frames is not None and (type(expected_frames) is not int or expected_frames * 2 != len(source)):
        return None
    return source_kind


def _record_opus_digest_accepted(source_kind: str, pcm_bytes: int) -> None:
    worker_metrics.record_retained_opus_digest_accepted(source_kind)
    record_fallback(
        component='audio_custody',
        from_mode='pcm_sha256',
        to_mode='raw_sha256',
        reason='retained_digest_changed',
        outcome='recovered',
        log=logger,
    )
    logger.warning(
        'event=batch_retained_opus_pcm_digest_accepted source_kind=%s pcm_bytes=%d',
        source_kind,
        pcm_bytes,
    )


def _well_formed(ref: dict) -> bool:
    return isinstance(ref.get('pcm_sha256'), str) and isinstance(ref.get('path', ''), str)


def materialize(
    body: bytes,
    item,
    fetch: Callable[[dict], bytes],
    *,
    confirm_mismatch: Callable[[dict], bytes] | None = None,
) -> bytes:
    try:
        manifest = json.loads(body[len(MAGIC) :])
    except ValueError:
        raise InvalidRetainedManifest('retained audio manifest is not JSON') from None
    references = manifest.get('references') if isinstance(manifest, dict) else None
    if (
        not isinstance(references, list)
        or not isinstance(manifest.get('context'), dict)
        or not all(isinstance(ref, dict) and _well_formed(ref) for ref in references)
    ):
        raise InvalidRetainedManifest('malformed retained audio manifest')
    if (
        manifest.get('owner_id') != item.owner_id
        or manifest.get('conversation_id') != item.conversation_id
        or manifest.get('capture_at') != item.capture_at
        or not 1 <= len(references) <= MAX_REFERENCES
    ):
        raise InvalidRetainedManifest('retained audio manifest binding mismatch')
    pcm = bytearray(round(item.duration_seconds * 16000) * 2)
    previous = 0
    previous_key, previous_memo_key, previous_source_frames, previous_raw_sha256, previous_source = (
        None,
        None,
        None,
        None,
        b'',
    )
    memo = ReadMemo() if default_on('PRIVATE_SYNC_REQUEST_READ_MEMO_ENABLED') else None
    for ref in references:
        source_key = tuple(ref.get(name) for name in ('bucket', 'path', 'generation', 'pcm_sha256'))
        pinned = all(value is not None for value in source_key)
        memo_key = None
        cached = None
        if memo is not None and pinned:
            # Authenticated manifest entries may share bytes but differ in decode
            # settings. The output digest also binds historical entries with no
            # stored source metageneration to the verified PCM for this operation.
            memo_key = json.dumps(
                [
                    *source_key,
                    ref.get('source_metageneration'),
                    ref.get('sample_rate'),
                    ref.get('source_frames'),
                    ref.get('metadata'),
                    ref.get('raw_sha256'),
                ],
                sort_keys=True,
            )
            cached = memo.get(memo_key)
        if cached is not None:
            source, encoded_size = cached
            if source_key != previous_key:
                avoided('batch_pack_memo', 'payload', payload_bytes=encoded_size)
        elif pinned and (
            memo_key == previous_memo_key
            if memo is not None
            else (
                source_key == previous_key
                and ref.get('source_frames') == previous_source_frames
                and ref.get('raw_sha256') == previous_raw_sha256
            )
        ):
            source = previous_source
        else:
            loaded = dict(ref)
            loaded.pop('_retained_opus_verified', None)
            loaded.pop('_want_raw_sha256', None)
            loaded.pop('_raw_sha256', None)
            loaded['_want_opus_verified'] = True
            source = fetch(loaded)
            loaded.pop('_want_opus_verified', None)
            if hashlib.sha256(source).hexdigest() != ref['pcm_sha256']:
                accepted_kind = _accept_verified_opus_digest_mismatch(loaded, source)
                if accepted_kind is not None:
                    _record_opus_digest_accepted(accepted_kind, len(source))
                elif confirm_mismatch is None:
                    raise ValueError('retained PCM digest changed')
                else:
                    # One bounded re-read of the same pinned ref; a second mismatch
                    # is a repeatable disagreement, not a transient read.
                    loaded = dict(ref)
                    loaded.pop('_retained_opus_verified', None)
                    loaded.pop('_want_raw_sha256', None)
                    loaded.pop('_raw_sha256', None)
                    loaded['_want_opus_verified'] = True
                    source = confirm_mismatch(loaded)
                    loaded.pop('_want_opus_verified', None)
                    if hashlib.sha256(source).hexdigest() != ref['pcm_sha256']:
                        accepted_kind = _accept_verified_opus_digest_mismatch(loaded, source)
                        if accepted_kind is not None:
                            _record_opus_digest_accepted(accepted_kind, len(source))
                        else:
                            raise RetainedPcmDigestChanged('retained PCM digest changed')
            if memo is not None and memo_key is not None:
                memo.put(memo_key, (source, loaded.get('_gcs_payload_bytes', 0)), len(source) + len(memo_key))
        previous_key, previous_memo_key, previous_source_frames, previous_raw_sha256, previous_source = (
            source_key if pinned else None,
            memo_key,
            ref.get('source_frames') if pinned else None,
            ref.get('raw_sha256') if pinned else None,
            source,
        )
        start, offset, frames = ref.get('start_frame'), ref.get('offset_frame'), ref.get('frames')
        if any(type(v) is not int for v in (start, offset, frames)) or start < previous or offset < 0 or frames <= 0:
            raise InvalidRetainedManifest('invalid retained audio slice')
        if (offset + frames) * 2 > len(source) or (start + frames) * 2 > len(pcm):
            raise InvalidRetainedManifest('retained audio slice exceeds capture')
        pcm[start * 2 : (start + frames) * 2] = source[offset * 2 : (offset + frames) * 2]
        previous = start + frames
    return with_context(audio_unit(item.capture_at, bytes(pcm)).wav, manifest['context'])
