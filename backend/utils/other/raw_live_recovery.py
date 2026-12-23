"""Publish stored regional packs whose writer stopped before their receipt.

Readers see only published receipts. A writer that stops after its uploads
leaves complete audio that nothing retries. The reservation names the pack, the
stored manifest supplies the writer's exact receipt, and the ordinary publish
transaction applies the deletion and ownership fences. Nothing is uploaded,
rewritten or deleted here.
"""

import hashlib
import json
import time
from datetime import datetime, timedelta, timezone

from google.api_core.exceptions import GoogleAPICallError, NotFound

from database import raw_live_route_writes, raw_live_routes
from utils import encryption
from utils.observability.fallback import record_fallback
from utils.other.audio_frame_table import FRAME_SCHEMA, MAX_MANIFEST_BYTES, io_timeout, receipt_frames
from utils.other.audio_outbox_metrics import (
    RECOVERED_PACKS,
    RegionalPackRecoveryReason as Reason,
    record_unrecovered_pack,
)
from utils.other.audio_manifest_codec import decode_manifest
from utils.other.gcs_read_reuse import discovery_fields

MAX_RECOVERY_SECONDS = 60
# Live audio that storage refused keeps retrying under its first reservation: until its session
# reaches the hold's byte limit, then for live_audio_hold.HOLD_SECONDS. An older reservation with
# nothing stored has no writer left, so it cannot block a merge for ever.
WRITER_MAY_RETURN = timedelta(hours=1)


class UploadPending(RuntimeError):
    """A recent reservation has nothing stored yet, and its writer may still be retrying."""


class _Unrecovered(Exception):
    def __init__(self, reason: Reason):
        super().__init__(reason)
        self.reason = reason


def receipts_after_recovery(bucket, uid, cid, *, deadline, timeout, limit, require=False):
    """Committed receipts, including those this call publishes. No pending route means no storage call.

    ``require`` is for a caller that deletes the source next. It raises when a stored pack stays
    unpublished, or ``UploadPending`` when a recent reservation has nothing stored.
    """
    routes = raw_live_routes.committed_and_pending_routes(
        uid, cid, limit=limit + 1, timeout=io_timeout(deadline, timeout)
    )
    if len(routes) > limit:
        raise TimeoutError('regional raw-live index budget exhausted')
    receipts = [route['receipt'] for route in routes if route.get('receipt')]
    pending = {route['path']: route['reserved_at'] for route in routes if not route.get('receipt')}
    if pending:
        # Leave at least half of the caller's time for its own reads.
        stop = time.monotonic() + io_timeout(deadline, MAX_RECOVERY_SECONDS) / 2
        recovered, failures, unstored = _recover(bucket, uid, cid, pending, stop=stop, timeout=timeout, limit=limit)
        if require and failures:
            raise RuntimeError('stored regional audio could not be published')
        if require and any(pending[path] > datetime.now(timezone.utc) - WRITER_MAY_RETURN for path in unstored):
            raise UploadPending('reserved regional audio may still be uploading')
        receipts.extend(recovered)
    return receipts


def _recover(bucket, uid, cid, pending, *, stop, timeout, limit):
    recovered, failures = [], []
    try:
        stored = _stored_packs(bucket, uid, cid, pending, stop=stop, timeout=timeout, limit=limit)
    except Exception as error:
        stored, failures = {}, [_reason(error)] * len(pending)
    # A pending path with no object holds no audio yet. Only a caller that deletes the source must wait for it.
    for blob in stored.values():
        try:
            receipt = _verified_receipt(bucket, uid, cid, blob, stop=stop, timeout=timeout)
            _publish(uid, cid, receipt)
        except Exception as error:
            failures.append(_reason(error))
            continue
        RECOVERED_PACKS.inc()
        recovered.append(receipt)
    for reason in failures:
        record_unrecovered_pack(reason)
    if failures:
        record_fallback(
            component='audio_custody',
            from_mode='regional_receipt_recovery',
            to_mode='committed_receipts',
            reason='timeout' if Reason.TIMEOUT in failures else 'other',
            outcome='degraded',
        )
    return recovered, failures, pending.keys() - stored.keys()


def _reason(error) -> Reason:
    if isinstance(error, _Unrecovered):
        return error.reason
    if isinstance(error, TimeoutError):
        return Reason.TIMEOUT
    return Reason.INVALID if isinstance(error, (ValueError, KeyError, TypeError)) else Reason.UNAVAILABLE


def _stored_packs(bucket, uid, cid, pending, *, stop, timeout, limit):
    stored = {}
    listing = bucket.list_blobs(
        prefix=f'raw-live/{uid}/{cid}/', timeout=io_timeout(stop, timeout), retry=None, **discovery_fields()
    )
    for index, blob in enumerate(listing):
        if index >= limit or time.monotonic() >= stop:
            raise TimeoutError('regional raw-live recovery listing budget exhausted')
        if blob.name in pending:
            stored[blob.name] = blob
    return stored


def _read(blob, uid, generation, *, stop, timeout):
    raw = blob.download_as_bytes(if_generation_match=generation, timeout=io_timeout(stop, timeout), retry=None)
    metadata = blob.metadata or {}
    if metadata.get('encrypted') == 'true':
        raw = encryption.decrypt_audio_file(raw, uid)
    raw = decode_manifest(raw, metadata, MAX_MANIFEST_BYTES)  # Plain bytes unless a manifest names an encoding.
    digest = hashlib.sha256(raw).hexdigest()
    if digest != metadata.get('sha256'):
        raise ValueError('stored custody object checksum mismatch')
    return raw, digest


def _verified_receipt(bucket, uid, cid, blob, *, stop, timeout):
    """Rebuild the receipt ``commit_capture`` would have published, from verified bytes only."""
    # Regional writers name the manifest by the media digest, so the pack names its own manifest.
    manifest_blob = bucket.blob(f"audio-outbox/{blob.name.removeprefix('raw-live/')}")
    try:
        manifest_blob.reload(timeout=io_timeout(stop, timeout), retry=None)
    except NotFound:
        raise _Unrecovered(Reason.MISSING_MANIFEST) from None
    if manifest_blob.size is None or manifest_blob.size > MAX_MANIFEST_BYTES:
        raise ValueError('custody manifest exceeds reader bound')
    generation, manifest_generation = int(blob.generation), int(manifest_blob.generation)
    _, digest = _read(blob, uid, generation, stop=stop, timeout=timeout)
    encoded, manifest_digest = _read(manifest_blob, uid, manifest_generation, stop=stop, timeout=timeout)
    manifest = json.loads(encoded)
    capture = manifest['capture']
    if capture['conversation_id'] != cid or not blob.name.removesuffix('.enc').endswith(f'/{digest}.bin'):
        raise ValueError('stored custody pack identity mismatch')
    receipt = {
        'bucket': bucket.name,
        'path': blob.name,
        'generation': str(generation),
        'sha256': digest,
        'manifest_path': manifest_blob.name,
        'manifest_generation': str(manifest_generation),
        'manifest_sha256': manifest_digest,
        'pcm_sha256': capture.get('pcm_sha256'),
        'conversation_id': cid,
        'start': float(capture['capture_start']),
        'samples': sum(int(frame['samples']) for frame in manifest['frames']),
        'sample_rate': int(capture['sample_rate']),
    }
    # The reader's own proof: schema, media binding, frame positions and sample count.
    receipt_frames(bucket, uid, receipt, deadline=stop, unframed=capture.get('frame_schema') != FRAME_SCHEMA)
    return receipt


def _publish(uid, cid, receipt):
    try:
        raw_live_route_writes.publish(uid, cid, receipt)
    except GoogleAPICallError:
        raise
    except Exception as error:
        # Deleted conversation, account deletion, destructive gate or a different receipt.
        raise _Unrecovered(Reason.REFUSED) from error
