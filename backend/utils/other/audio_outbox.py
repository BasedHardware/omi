"""Immutable media + generation-pinned manifest; local disk is never custody.

The media lives in raw-live, so existing playback discovery can recover it even
if the pusher disappears before projecting its legacy chunk/audio_files entry.
Manifests are content addressed and retained; no successful projection deletes
the original. A receipt exists only after BOTH immutable objects commit.
"""

import hashlib
import json
from contextlib import suppress
from dataclasses import asdict, dataclass
from typing import Any

from config.record_wal_storage import new_raw_live_route, raw_live_regional_bucket
from database import raw_live_route_writes, raw_live_routes
from utils.other.raw_live_source import receipt_bucket
from utils.other.private_sync_get_metrics import Reader, object_get_reader
from utils.other import storage
from utils.other.raw_audio import CapturePack, decode_capture
from utils.other.audio_outbox_metrics import CUSTODY_COMMITS, LiveAudioWindow, record_failure
from utils.other.audio_frame_table import FRAME_SCHEMA, MAX_MANIFEST_BYTES, media_name, validate_frames


@dataclass(frozen=True)
class AudioReceipt:
    bucket: str
    path: str
    generation: str
    sha256: str
    manifest_path: str
    manifest_generation: str
    manifest_sha256: str
    pcm_sha256: str | None
    conversation_id: str | None
    start: float
    samples: int
    sample_rate: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AudioProjection:
    """Accepted derivative window; the custody receipt always covers the original."""

    receipt: AudioReceipt
    start: float
    offset_samples: int
    samples: int
    frames: tuple[dict, ...] = ()

    def __post_init__(self):
        if self.offset_samples < 0 or self.samples <= 0 or self.offset_samples + self.samples > self.receipt.samples:
            raise ValueError('projection falls outside its custody receipt')

    @property
    def conversation_id(self) -> str | None:
        return self.receipt.conversation_id

    @property
    def sample_rate(self) -> int:
        return self.receipt.sample_rate


def _load_version(bucket, path, pinned=None):
    generation = int(pinned) if pinned is not None else None
    blob = bucket.blob(path, generation=generation) if generation else bucket.blob(path)
    precondition = {'if_generation_match': generation} if generation else {}
    blob.reload(timeout=10, retry=None, **precondition)
    if not blob.generation:
        raise ValueError('audio custody requires an immutable generation')
    return blob, str(blob.generation)


def verify_held_receipt(uid: str, cid: str, receipt: AudioReceipt) -> None:
    """A metadata retry cannot replace a vanished original or publish a new storage route."""
    if (
        receipt.conversation_id != cid
        or not receipt.path.startswith(f'raw-live/{uid}/{cid}/')
        or not receipt.manifest_path.startswith(f'audio-outbox/{uid}/{cid}/')
    ):
        raise ValueError('held capture owner changed')
    private = storage.get_private_cloud_sync_bucket()
    bucket = receipt_bucket(private, receipt.bucket)
    if (
        bucket.name != private.name
        and raw_live_routes.receipt_for_path(uid, receipt.path, timeout=3) != receipt.to_dict()
    ):
        raise ValueError('held capture route changed')
    for path, generation, digest in (
        (receipt.path, receipt.generation, receipt.sha256),
        (receipt.manifest_path, receipt.manifest_generation, receipt.manifest_sha256),
    ):
        blob, current = _load_version(bucket, path)
        if current != generation or (blob.metadata or {}).get('sha256') != digest:
            raise ValueError('held capture generation or digest changed')


def commit_capture(
    uid: str,
    raw: bytes,
    name: str,
    metadata: dict[str, Any],
    frames: list[dict],
    *,
    data_protection_level: str | None = None,
    observation: LiveAudioWindow | None = None,
    merge_copy: bool = False,
) -> AudioReceipt:
    """Return an audio-only receipt, never a transcript-commit certificate."""
    try:
        metadata = {**metadata, 'custody_schema': 'audio_custody_v1'}
        protection = data_protection_level or storage.users_db.get_data_protection_level(uid)
        framed = metadata.get('frame_schema') == FRAME_SCHEMA
        digest = hashlib.sha256(raw).hexdigest()
        suffix = '.enc' if protection == 'enhanced' else ''
        media_path = f'raw-live/{uid}/{name}/{digest}.bin{suffix}'
        if observation is not None:
            # A storage thread can outlive its caller. Identify the expected
            # route before the first write, even if the receipt never returns.
            with suppress(Exception):
                observation.expect_path(media_path)
        private = storage.get_private_cloud_sync_bucket()
        bucket = private
        cid = metadata.get('conversation_id')
        prior = None
        if cid and raw_live_regional_bucket():

            def choose_bucket():
                regional = new_raw_live_route(uid)
                # A retry of a pack created before route reservations stays
                # with the existing create-only media, even before an ACK.
                if regional and not private.blob(media_path).exists(timeout=10, retry=None):
                    return regional
                return private.name

            route = (
                raw_live_route_writes.existing_for_merge(uid, media_path, private.name)
                if merge_copy
                else raw_live_route_writes.reserve(uid, cid, media_path, choose_bucket)
            )
            bucket = receipt_bucket(private, route['bucket'])
            prior = route.get('receipt')
        routed = bucket.name != private.name
        if observation is not None:
            observation.bucket_mode = 'regional' if routed else 'private'
            if prior:
                observation.stored = True
        identity = digest if framed or routed else None
        if framed or routed:
            validate_frames(frames, int(metadata['sample_rate']), allow_empty=not framed)
        if framed:
            metadata['custody_manifest_path'] = f'audio-outbox/{uid}/{name}/{identity}.bin{suffix}'
        destination = {'bucket': bucket} if routed else {}
        # A published retry checks both exact generations and the new manifest
        # bytes before reusing the receipt. It never writes a replacement.
        path = (
            prior['path']
            if prior
            else storage.archive_capture_bytes(
                uid, raw, 'raw-live', name, metadata, data_protection_level=protection, **destination
            )
        )
        blob, generation = _load_version(bucket, path, prior['generation'] if prior else None)
        if (blob.metadata or {}).get('sha256') != digest:
            raise ValueError('audio custody media digest mismatch')
        manifest = {
            'schema': 'audio_custody_v1',
            'media': {'bucket': bucket.name, 'path': path, 'generation': generation, 'sha256': digest},
            'capture': metadata,
            'frames': frames,
            # This is a checkpoint of captured frames, not a claim that the
            # device stopped recording or that no unseen frames exist.
            'capture_end_checkpoint': frames[-1] if frames else None,
        }
        payload = json.dumps(manifest, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
        if (framed or routed) and len(payload) > MAX_MANIFEST_BYTES:
            raise ValueError('frame manifest exceeds reader bound; producer remains unacknowledged')
        if prior:
            manifest_path = prior['manifest_path']
        else:
            manifest_path = storage.archive_capture_bytes(
                uid,
                payload,
                'audio-outbox',
                name,
                {
                    'format': 'audio-custody-manifest-v1',
                    'custody_schema': 'audio_custody_v1',
                    'conversation_id': metadata.get('conversation_id'),
                },
                data_protection_level=protection,
                **destination,
                **({'manifest_identity': identity} if identity is not None else {}),
            )
        manifest_blob, manifest_generation = _load_version(
            bucket, manifest_path, prior['manifest_generation'] if prior else None
        )
        # The reader bounds stored bytes before decrypting. Check the actual
        # immutable object's size too, including any encryption envelope.
        if (framed or routed) and (manifest_blob.size is None or manifest_blob.size > MAX_MANIFEST_BYTES):
            raise ValueError('frame manifest exceeds reader bound; producer remains unacknowledged')
        manifest_digest = hashlib.sha256(payload).hexdigest()
        if (manifest_blob.metadata or {}).get('sha256') != manifest_digest:
            raise ValueError('audio custody manifest digest mismatch')
        receipt = AudioReceipt(
            bucket=bucket.name,
            path=path,
            generation=generation,
            sha256=digest,
            manifest_path=manifest_path,
            manifest_generation=manifest_generation,
            manifest_sha256=manifest_digest,
            pcm_sha256=metadata.get('pcm_sha256'),
            conversation_id=metadata.get('conversation_id'),
            start=float(metadata['capture_start']),
            samples=sum(int(frame['samples']) for frame in frames),
            sample_rate=int(metadata['sample_rate']),
        )
        if routed and merge_copy:
            if prior != receipt.to_dict():
                raise ValueError('raw-live custody receipt changed')
        elif routed:
            # Publish discovery only when both exact generations are durable.
            raw_live_route_writes.publish(uid, cid, receipt.to_dict())
        if observation is not None:
            observation.stored = True
        CUSTODY_COMMITS.inc()
        if metadata.get('conversation_id'):
            storage.invalidate_pack_index(private, uid, str(metadata['conversation_id']))
        return receipt
    except Exception:
        record_failure('commit')
        raise


@object_get_reader(Reader.RECEIPT_READBACK)
def _read_capture(uid: str, receipt: AudioReceipt) -> tuple[bytes, dict, dict]:
    """Read and verify both immutable generations before decoding or copying a capture."""
    bucket = receipt_bucket(storage.get_private_cloud_sync_bucket(), receipt.bucket)
    if not receipt.path.startswith(f'raw-live/{uid}/'):
        raise ValueError('audio receipt owner mismatch')
    if not receipt.manifest_path.startswith(f'audio-outbox/{uid}/'):
        raise ValueError('audio manifest owner mismatch')
    manifest_blob = bucket.blob(receipt.manifest_path, generation=int(receipt.manifest_generation))
    manifest_blob.reload(timeout=10, retry=None)
    manifest_raw = manifest_blob.download_as_bytes(
        if_generation_match=int(receipt.manifest_generation), timeout=10, retry=None
    )
    if (manifest_blob.metadata or {}).get('encrypted') == 'true':
        manifest_raw = storage.encryption.decrypt_audio_file(manifest_raw, uid)
    if hashlib.sha256(manifest_raw).hexdigest() != receipt.manifest_sha256:
        raise ValueError('audio manifest checksum mismatch')
    manifest = json.loads(manifest_raw)
    if manifest.get('media') != {
        'bucket': receipt.bucket,
        'path': receipt.path,
        'generation': receipt.generation,
        'sha256': receipt.sha256,
    }:
        raise ValueError('audio manifest media mismatch')
    blob = bucket.blob(receipt.path, generation=int(receipt.generation))
    blob.reload(timeout=10, retry=None)
    raw = blob.download_as_bytes(if_generation_match=int(receipt.generation), timeout=10, retry=None)
    if (blob.metadata or {}).get('encrypted') == 'true':
        raw = storage.encryption.decrypt_audio_file(raw, uid)
    if hashlib.sha256(raw).hexdigest() != receipt.sha256:
        raise ValueError('audio receipt checksum mismatch')
    return raw, blob.metadata or {}, manifest


def copy_framed_capture(uid: str, receipt: AudioReceipt, target_id: str) -> AudioReceipt:
    """Keep the original codec and frame clock, with media and manifest owned by the merge target."""
    raw, metadata, manifest = _read_capture(uid, receipt)
    owner, relative_name = media_name(receipt.path, uid).split('/', 1)
    capture = manifest['capture']
    if (
        owner != receipt.conversation_id
        or capture['conversation_id'] != owner
        or capture.get('frame_schema') != FRAME_SCHEMA
    ):
        raise ValueError('framed capture identity mismatch')
    return commit_capture(
        uid,
        raw,
        f'{target_id}/{relative_name}',
        {**capture, 'conversation_id': target_id},
        manifest['frames'],
        data_protection_level='enhanced' if metadata.get('encrypted') == 'true' else 'standard',
        merge_copy=True,
    )


def read_pcm(uid: str, receipt: AudioReceipt) -> bytes:
    """Hydrate only the pinned generation and verify actual decoded PCM bytes."""
    raw, metadata, _ = _read_capture(uid, receipt)
    pcm = decode_capture(raw, metadata, output_rate=receipt.sample_rate)
    if receipt.pcm_sha256 is None or hashlib.sha256(pcm).hexdigest() != receipt.pcm_sha256:
        raise ValueError('audio receipt PCM checksum mismatch')
    return pcm


def commit_pcm_window(
    uid: str,
    pcm: bytes,
    conversation_id: str | None,
    start: float,
    sample_rate: int,
    source_root: str,
    first_sequence: int,
    frames: list[dict[str, Any]],
    *,
    data_protection_level: str | None = None,
    clock_source: str = 'server_projected',
    framed: bool = False,
    observation: LiveAudioWindow | None = None,
) -> AudioReceipt:
    """Commit one immutable media+manifest pair for a window of PCM frames.

    ``frames`` are the caller's per-frame checkpoints (sequence, offsets,
    digests), pinned verbatim into the manifest; ``first_sequence`` names the
    window content-addressably like the single-frame path does.
    """
    if not pcm or len(pcm) % 2:
        raise ValueError('audio outbox requires sample-aligned PCM16')
    pack = CapturePack('pcm16', sample_rate)
    if framed:
        if validate_frames(frames, sample_rate) * 2 != len(pcm):
            raise ValueError('frame sample count differs from captured PCM')
        offset = 0
        for frame in frames:
            count = frame['samples'] * 2
            payload = pcm[offset : offset + count]
            if frame.get('byte_offset', offset) != offset or hashlib.sha256(payload).hexdigest() != frame['sha256']:
                raise ValueError('frame bytes differ from captured PCM')
            pack.append(payload, conversation_id, frame['start'], frame['samples'])
            offset += count
    else:
        pack.append(pcm, conversation_id, start, len(pcm) // 2)
    raw, metadata = pack.encoded(preserve_pcm=True, compact_custody_pcm=True)
    if framed:
        metadata.update(frame_schema=FRAME_SCHEMA, gap_count=sum(frame['gap_before'] for frame in frames))
    metadata.update(
        capture_session_id=source_root,
        channel_index=0,
        clock_source=clock_source,
        source_position='unknown',
        consent_state='private_cloud_sync_enabled',
    )
    owner = conversation_id or 'unlinked'
    return commit_capture(
        uid,
        raw,
        f'{owner}/{int(start // 3600)}/0/{source_root}/{first_sequence}',
        metadata,
        frames,
        data_protection_level=data_protection_level,
        observation=observation,
    )


def commit_pcm(
    uid: str,
    pcm: bytes,
    conversation_id: str | None,
    timestamp: float,
    sample_rate: int,
    source_root: str,
    sequence: int,
    *,
    data_protection_level: str | None = None,
    clock_source: str = 'server_projected',
) -> AudioReceipt:
    frames = [
        {
            'sequence': sequence,
            'start': timestamp,
            'samples': len(pcm) // 2,
            'sha256': hashlib.sha256(pcm).hexdigest(),
            'gap_before': False,
        }
    ]
    return commit_pcm_window(
        uid,
        pcm,
        conversation_id,
        timestamp,
        sample_rate,
        source_root,
        sequence,
        frames,
        data_protection_level=data_protection_level,
        clock_source=clock_source,
    )
