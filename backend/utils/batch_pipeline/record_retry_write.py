"""One create-only PCM write while a pessimistic transaction holds deletion fences.

This serializes a live writer with purge intent. A provider request that
outlives its client (crash or timeout) still requires purge-side verification.
"""

import math
import time

from google.api_core.exceptions import PreconditionFailed
from google.cloud import firestore

from database import record_retry_partial as fence
from database.audio_timeline import span_blob_metadata
from database.batch_pipeline_store import FirestoreTransaction
from database.legal_holds import external_write_fence
from utils import encryption
from utils.batch_pipeline.record_gap_fill import RATE, gap_fill_chunk_path
from utils.batch_pipeline.record_orphan_repair import row_state
from utils.batch_pipeline.record_retry_partial import capture_digest
from utils.batch_pipeline.record_retry_next import Candidate as Continuation

# Keep encryption, listing, proof verification and all retries outside the lock.
_ATTEMPT_SECONDS = 4.0
_PUT_SECONDS = 2.0


def _still_current(store, tx, candidate):
    c = candidate
    subsequent = isinstance(c, Continuation)
    view = FirestoreTransaction(store.client, store.namespace, tx)
    # Explicitly lock the tombstone even when the ordinary privacy check can
    # use a negative cache. The purge publishes this intent before listing.
    tombstone = store.client.collection('users').document(c.uid).collection('deleted_conversations').document(c.cid)
    if tombstone.get(transaction=tx, timeout=1, retry=None).exists:
        return False
    current = fence.read_authority(
        view, c.uid, c.cid, c.session_id, c.source, c.device_id, c.content_id, expected=c, subsequent=subsequent
    )
    if not current:
        return False
    row, session, _, _, _, job = current
    if row_state(session) != c.session_digest:
        return False
    if subsequent:
        return row_state(row) == c.row_digest and row_state(job) == c.coordinator_digest
    return job is None and capture_digest(row) == c.row_digest


def create_retry_chunk(
    store, candidate, pcm, uid, conversation_id, timestamp, protection_level, metadata, *, bucket, deadline
):
    """One guarded create. Neither success nor a collision conveys custody."""
    if (
        not pcm
        or len(pcm) % 2
        or candidate.uid != uid
        or candidate.cid != conversation_id
        or protection_level != 'enhanced'
        or candidate.protection != protection_level
        or metadata.get('content_id') != candidate.content_id
        or not math.isfinite(deadline)
        or time.monotonic() + _PUT_SECONDS > deadline
        or not candidate.started_at.timestamp() <= timestamp < candidate.finished_at.timestamp()
        or timestamp + len(pcm) / (2 * RATE) > candidate.finished_at.timestamp()
    ):
        raise ValueError('invalid retry chunk scope')
    path = gap_fill_chunk_path(uid, conversation_id, timestamp, protection_level)
    payload = encryption.encrypt_audio_chunk(pcm, uid)
    # The pinned SDK switches above 8 MiB to resumable transfers, which
    # can issue a delete on checksum failure. This path is create-only.
    if len(payload) > 8 * 1024 * 1024:
        raise ValueError('retry chunk would require resumable storage')
    blob = bucket.blob(path)
    blob.metadata = {
        **metadata,
        **span_blob_metadata({'start': timestamp, 'samples': len(pcm) // 2, 'sample_rate': RATE}),
        'canonical': 'false',
        'codec': 'pcm16',
        'record_sample_rate': str(RATE),
    }
    until = min(deadline, time.monotonic() + _ATTEMPT_SECONDS)
    client = store.client

    @firestore.transactional
    def create(tx):
        with external_write_fence(uid, firestore_client=client, transaction=tx):
            if not _still_current(store, tx, candidate):
                raise ValueError('retry authority changed before storage')
            if (
                time.monotonic() + _PUT_SECONDS > until
                or time.time() + _PUT_SECONDS >= candidate.lease_expires_at.timestamp()
            ):
                raise TimeoutError('retry write fence expired')
            try:
                blob.upload_from_string(
                    payload,
                    content_type='application/octet-stream',
                    if_generation_match=0,
                    timeout=_PUT_SECONDS,
                    retry=None,
                )
            except PreconditionFailed:
                return None
            return path

    # A lost response does not prove failure. Never replay the transaction
    # here. The phone may submit again and prove the immutable generation.
    return create(client.transaction(max_attempts=1))
