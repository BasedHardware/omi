"""Transactional retirement of superseded v3 Firestore transcript parts."""

from utils.observability.queue_flow_transaction import stage_queue_rows, track_queue_transaction
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
import logging
import re
from typing import Any

from google.api_core.exceptions import GoogleAPICallError
from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

from config.conversations_v3 import multipart_backfill_bound
from database import transcript_multipart
from database.account_deletion_marker import account_deletion_document
from database.account_deletion_policy import account_deletion_marker_blocks_access
from database._client import get_data_plane_firestore_client
from utils.encryption import decrypt, encrypt

logger = logging.getLogger(__name__)

TRACKED_FIELD = 'transcript_part_retirement_tracked'
PLANNED_FIELD = '_v3_retire_transcript_parts'
MARKER_ID = '_retirement'
DUE_FIELD = 'transcript_retirement_oldest_at'
CHECKPOINT_COLLECTION = 'v3_transcript_retirement_checkpoints'
CHECKPOINT_ID = 'discovery'
_CURSOR_ENCRYPTION_SCOPE = 'v3-transcript-retirement-discovery'
MAX_QUEUED_PARTS = 128
MARKER_WRITE_BYTES = 32 * 1024
MAX_MARKERS_PER_SWEEP = 8
MAX_PARTS_PER_MARKER = 32
GRACE = timedelta(minutes=2)
_PART_ID = re.compile(r'[0-9a-f]{64}')


class TranscriptRetirementQueueFull(transcript_multipart.InvalidMultipartTranscript):
    """One more edit would queue more than MAX_QUEUED_PARTS superseded parts."""


def live_ids(value: Any, *, cid: str | None = None) -> frozenset[str]:
    if transcript_multipart.is_multipart(value):
        manifest = transcript_multipart.Manifest.parse(value)
        if cid is not None and manifest.conversation_id != cid:
            raise transcript_multipart.InvalidMultipartTranscript(
                'transcript retirement parent does not match manifest'
            )
        return frozenset(manifest.parts)
    if isinstance(value, dict):
        # Unknown pointer formats cannot establish that a recorded child is unreferenced.
        raise transcript_multipart.InvalidMultipartTranscript('unsupported transcript format for part retirement')
    return frozenset()


def live_fingerprint(ids: frozenset[str]) -> str:
    identity = sha256(''.join(sorted(ids)).encode()).hexdigest()
    return f'{transcript_multipart.ENCRYPTED_BODY_CODEC}:{identity}'


def superseded(prior: Any, following: Any) -> frozenset[str]:
    if not transcript_multipart.is_multipart(prior):
        return frozenset()
    return live_ids(prior) - live_ids(following)


def _queued(data: dict[str, Any]) -> dict[str, datetime]:
    queued = data.get('parts')
    if (
        not isinstance(queued, dict)
        or not 0 < len(queued) <= MAX_QUEUED_PARTS
        or any(
            not isinstance(key, str)
            or _PART_ID.fullmatch(key) is None
            or not isinstance(stamp, datetime)
            or stamp.utcoffset() is None
            for key, stamp in queued.items()
        )
    ):
        raise transcript_multipart.InvalidMultipartTranscript('invalid transcript retirement marker')
    if data.get(DUE_FIELD) != min(queued.values()):
        raise transcript_multipart.InvalidMultipartTranscript('invalid transcript retirement schedule')
    return queued


@dataclass(frozen=True)
class RetirementMarker:
    ref: Any
    payload: dict[str, Any]
    new_parts: int

    def stage(self, tx):
        tx.set(self.ref, self.payload)
        stage_queue_rows(tx, 'transcript_part_retirement', 'in', self.new_parts)


def plan_marker(transaction, card, retiring: frozenset[str]):
    """Read one marker before the transaction's first write and refresh every retiring ID."""
    marker = card.collection(transcript_multipart.COLLECTION).document(MARKER_ID)
    snapshot = marker.get(transaction=transaction, retry=None)
    prior = _queued(snapshot.to_dict() or {}) if snapshot.exists else {}
    if len(prior.keys() | retiring) > MAX_QUEUED_PARTS:
        raise TranscriptRetirementQueueFull('transcript retirement queue is full')
    retained = {key: stamp for key, stamp in prior.items() if key not in retiring}
    oldest = min(retained.values()) if retained else firestore.SERVER_TIMESTAMP
    # Every re-retirement gets a new server commit timestamp even if the ID is in the marker.
    return RetirementMarker(
        marker,
        {
            'parts': {**retained, **dict.fromkeys(retiring, firestore.SERVER_TIMESTAMP)},
            DUE_FIELD: oldest,
        },
        len(retiring - prior.keys()),
    )


@dataclass(frozen=True)
class Replacement:
    part_writes: dict[str, str | bytes]
    marker_update: RetirementMarker | None

    def stage(self, tx, card) -> None:
        parts = card.collection(transcript_multipart.COLLECTION)
        for key, blob in self.part_writes.items():
            tx.set(parts.document(key), {'blob': blob})
        if self.marker_update is not None:
            self.marker_update.stage(tx)


def plan_replacement(
    tx,
    card,
    uid,
    prior,
    segments,
    payload,
    *,
    firestore_client,
    deletion=None,
    preserve_unchanged=False,
) -> Replacement | None:
    """Plan a direct edit with the same manifest and retirement fence as v3 publication.

    CONVERSATIONS_V3_MULTIPART_WRITES is not asked: it only stops new promotions. Go stores a transcript in
    parts from its own setting, and the owner must be able to edit it, and processing to finish it, here.
    """
    old = prior.get('transcript_segments')
    if not transcript_multipart.is_multipart(old) or 'transcript_segments' not in payload:
        return None
    if multipart_backfill_bound(prior):
        raise transcript_multipart.InvalidMultipartTranscript('multipart transcript edit unavailable')
    previous = live_ids(old, cid=card.id)
    if prior.get(TRACKED_FIELD) != live_fingerprint(previous):
        raise transcript_multipart.InvalidMultipartTranscript('multipart transcript lineage unavailable')

    candidate = transcript_multipart.prepare_write(
        uid,
        {
            'id': card.id,
            'transcript_segments': segments,
            'data_protection_level': payload.get('data_protection_level', prior.get('data_protection_level')),
        },
        {transcript_multipart.PRIOR_FIELD: old},
        payload,
    )
    if preserve_unchanged and candidate is not None and not candidate['writes'] and candidate['manifest'] == old:
        payload.pop('transcript_segments')
        payload.pop('transcript_segments_compressed', None)
        return None
    marker = account_deletion_document(uid, firestore_client=firestore_client)
    if deletion is None:
        deletion = marker.get(transaction=tx)
    elif deletion.reference.path != marker.path:
        raise transcript_multipart.InvalidMultipartTranscript('multipart transcript account fence does not match owner')
    if account_deletion_marker_blocks_access(
        marker_exists=deletion.exists, raw_status=(deletion.to_dict() or {}).get('wipe_status')
    ):
        raise transcript_multipart.InvalidMultipartTranscript('multipart transcript owner unavailable')
    writes = candidate['writes'] if candidate is not None else {}
    if sum(len(blob) for blob in writes.values()) > 2 * 1024 * 1024:
        raise transcript_multipart.InvalidMultipartTranscript('multipart transcript edit exceeds its write budget')
    if candidate is not None:
        payload['transcript_segments'] = candidate['manifest']
    following = live_ids(payload['transcript_segments'], cid=card.id)
    payload[TRACKED_FIELD] = live_fingerprint(following)
    payload['transcript_parts_present'] = True
    retiring = previous - following
    marker = plan_marker(tx, card, retiring) if retiring else None
    return Replacement(writes, marker)


def _marker_scope(path: str) -> list[str] | None:
    fields = path.split('/')
    if (
        len(fields) != 6
        or fields[::2] != ['users', 'conversations', transcript_multipart.COLLECTION]
        or fields[5] != MARKER_ID
        or not all(fields)
    ):
        return None
    return fields


def _sweep_marker(client, ref) -> int:
    path = _marker_scope(ref.path)
    if path is None:
        return 0
    parent = client.collection('users').document(path[1]).collection('conversations').document(path[3])
    deletion_ref = account_deletion_document(path[1], firestore_client=client)

    @track_queue_transaction(firestore.transactional)
    def sweep(tx):
        snapshots = {
            snap.reference.path: snap
            for snap in client.get_all([ref, parent, deletion_ref], transaction=tx, retry=None)
        }
        if len(snapshots) != 3:
            return 0
        marker, card, deletion = (snapshots[item.path] for item in (ref, parent, deletion_ref))
        row = card.to_dict() or {}
        if (
            not marker.exists
            or not isinstance(row.get(TRACKED_FIELD), str)
            or row.get('deleted')
            or account_deletion_marker_blocks_access(
                marker_exists=deletion.exists, raw_status=(deletion.to_dict() or {}).get('wipe_status')
            )
        ):
            if marker.exists:
                stage_queue_rows(tx, 'transcript_part_retirement', 'noop')
            return 0
        try:
            queued = _queued(marker.to_dict() or {})
            live = live_ids(row.get('transcript_segments'), cid=parent.id)
        except transcript_multipart.InvalidMultipartTranscript:
            if marker.exists:
                stage_queue_rows(tx, 'transcript_part_retirement', 'noop')
            return 0
        if row.get(TRACKED_FIELD) != live_fingerprint(live):
            if marker.exists:
                stage_queue_rows(tx, 'transcript_part_retirement', 'noop')
            return 0
        read_time = marker.read_time
        if read_time is None:
            if marker.exists:
                stage_queue_rows(tx, 'transcript_part_retirement', 'noop')
            return 0
        due = sorted((stamp, key) for key, stamp in queued.items() if stamp <= read_time - GRACE)
        # When every queued part would be deleted, reserve a delete for
        # the marker itself. Leave one part queued for the next sweep.
        if len(due) == len(queued) == MAX_PARTS_PER_MARKER and not live.intersection(queued):
            due.pop()
        processed = {key for _, key in due[:MAX_PARTS_PER_MARKER]}
        if not processed:
            if marker.exists:
                stage_queue_rows(tx, 'transcript_part_retirement', 'noop')
            return 0
        removed = processed - live
        for key in sorted(removed):
            tx.delete(ref.parent.document(key))
        remaining = {key: stamp for key, stamp in queued.items() if key not in processed}
        if remaining:
            tx.set(ref, {'parts': remaining, DUE_FIELD: min(remaining.values())})
        else:
            tx.delete(ref)
        stage_queue_rows(tx, 'transcript_part_retirement', 'done', len(processed))
        return len(removed)

    return sweep(client.transaction(max_attempts=1))


def sweep_due_parts(now: datetime, *, firestore_client=None, raise_on_error=False) -> int:
    """Discover one page through the shared cursor, then independently fence each deletion."""
    client = firestore_client or get_data_plane_firestore_client()
    checkpoint = client.collection(CHECKPOINT_COLLECTION).document(CHECKPOINT_ID)

    @firestore.transactional
    def discover(tx):
        saved = checkpoint.get(transaction=tx, timeout=10, retry=None).to_dict() or {}
        query = (
            client.collection_group(transcript_multipart.COLLECTION)
            .where(filter=FieldFilter(DUE_FIELD, '<=', now - GRACE))
            .order_by(DUE_FIELD)
            .order_by('__name__')
            .limit(MAX_MARKERS_PER_SWEEP)
            .select([DUE_FIELD])
        )
        if saved:
            stamp, token = saved.get('due_at'), saved.get('sealed_ref')
            path = decrypt(token, _CURSOR_ENCRYPTION_SCOPE) if isinstance(token, str) and len(token) <= 9000 else ''
            fields = path.split('/')
            if (
                not isinstance(stamp, datetime)
                or stamp.utcoffset() is None
                or path == token
                or len(fields) < 2
                or len(fields) % 2
                or fields[-2] != transcript_multipart.COLLECTION
                or any(not item or item in ('.', '..') for item in fields)
            ):
                tx.set(checkpoint, {})
                return None
            query = query.start_after([stamp, client.document(path)])
        found = list(query.stream(transaction=tx, timeout=10, retry=None))
        if len(found) == MAX_MARKERS_PER_SWEEP:
            last = found[-1]
            tx.set(
                checkpoint,
                {
                    'due_at': last.get(DUE_FIELD),
                    'sealed_ref': encrypt(last.reference.path, _CURSOR_ENCRYPTION_SCOPE),
                },
            )
        elif saved:
            tx.set(checkpoint, {})
        return found

    try:
        found = discover(client.transaction(max_attempts=1))
    except GoogleAPICallError:
        if raise_on_error:
            raise
        logger.warning('event=v3_transcript_retirement phase=discovery outcome=unconfirmed')
        return 0
    except ValueError as error:
        if raise_on_error or not isinstance(error.__cause__, GoogleAPICallError):
            raise
        logger.warning('event=v3_transcript_retirement phase=discovery outcome=unconfirmed')
        return 0
    if found is None:
        # Commit the cursor reset, but don't count a skipped scan as a clean pass.
        if raise_on_error:
            raise RuntimeError('invalid transcript retirement checkpoint')
        return 0
    removed = 0
    failures = 0
    for marker in found:
        try:
            removed += _sweep_marker(client, marker.reference)
        except GoogleAPICallError:
            failures += 1
    logger.info(
        'event=v3_transcript_retirement markers_scanned=%d child_deletes=%d failed_attempts=%d',
        len(found),
        removed,
        failures,
    )
    if failures and raise_on_error:
        raise RuntimeError('transcript part retirement failed for one or more markers')
    return removed
