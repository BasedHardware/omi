"""Transactional retirement of superseded v3 Firestore transcript parts."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
import logging
import re
from threading import Lock
from typing import Any

from google.api_core.exceptions import GoogleAPICallError
from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

from config.conversations_v3 import multipart_backfill_bound, multipart_transcript_write_enabled
from database import transcript_multipart
from database.account_deletion_marker import account_deletion_document
from database.account_deletion_policy import account_deletion_marker_blocks_access
from database._client import get_data_plane_firestore_client

logger = logging.getLogger(__name__)

TRACKED_FIELD = 'transcript_part_retirement_tracked'
PLANNED_FIELD = '_v3_retire_transcript_parts'
MARKER_ID = '_retirement'
DUE_FIELD = 'transcript_retirement_oldest_at'
MAX_QUEUED_PARTS = 128
MARKER_WRITE_BYTES = 32 * 1024
MAX_MARKERS_PER_SWEEP = 8
MAX_PARTS_PER_MARKER = 32
GRACE = timedelta(minutes=2)
_PART_ID = re.compile(r'[0-9a-f]{64}')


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


def plan_marker(transaction, card, retiring: frozenset[str]):
    """Read one marker before the transaction's first write and refresh every retiring ID."""
    marker = card.collection(transcript_multipart.COLLECTION).document(MARKER_ID)
    snapshot = marker.get(transaction=transaction, retry=None)
    prior = _queued(snapshot.to_dict() or {}) if snapshot.exists else {}
    if len(prior.keys() | retiring) > MAX_QUEUED_PARTS:
        raise transcript_multipart.InvalidMultipartTranscript('transcript retirement queue is full')
    retained = {key: stamp for key, stamp in prior.items() if key not in retiring}
    oldest = min(retained.values()) if retained else firestore.SERVER_TIMESTAMP
    # Every re-retirement gets a new server commit timestamp even if the ID is in the marker.
    return marker, {
        'parts': {**retained, **dict.fromkeys(retiring, firestore.SERVER_TIMESTAMP)},
        DUE_FIELD: oldest,
    }


@dataclass(frozen=True)
class Replacement:
    part_writes: dict[str, str | bytes]
    marker_update: tuple[Any, dict[str, Any]] | None

    def stage(self, tx, card) -> None:
        parts = card.collection(transcript_multipart.COLLECTION)
        for key, blob in self.part_writes.items():
            tx.set(parts.document(key), {'blob': blob})
        if self.marker_update is not None:
            tx.set(*self.marker_update)


def plan_replacement(tx, card, uid, prior, segments, payload, *, firestore_client, deletion=None) -> Replacement | None:
    """Plan a direct edit with the same manifest and retirement fence as v3 publication."""
    old = prior.get('transcript_segments')
    if not transcript_multipart.is_multipart(old) or 'transcript_segments' not in payload:
        return None
    if not multipart_transcript_write_enabled(uid) or multipart_backfill_bound(prior):
        raise transcript_multipart.InvalidMultipartTranscript('multipart transcript edit unavailable')
    previous = live_ids(old, cid=card.id)
    if prior.get(TRACKED_FIELD) != live_fingerprint(previous):
        raise transcript_multipart.InvalidMultipartTranscript('multipart transcript lineage unavailable')

    marker = account_deletion_document(uid, firestore_client=firestore_client)
    if deletion is None:
        deletion = marker.get(transaction=tx)
    elif deletion.reference.path != marker.path:
        raise transcript_multipart.InvalidMultipartTranscript('multipart transcript account fence does not match owner')
    if account_deletion_marker_blocks_access(
        marker_exists=deletion.exists, raw_status=(deletion.to_dict() or {}).get('wipe_status')
    ):
        raise transcript_multipart.InvalidMultipartTranscript('multipart transcript owner unavailable')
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


def _sweep_marker(client, ref) -> int:
    path = ref.path.split('/')
    if (
        len(path) != 6
        or path[::2] != ['users', 'conversations', transcript_multipart.COLLECTION]
        or path[5] != MARKER_ID
    ):
        return 0
    parent = client.collection('users').document(path[1]).collection('conversations').document(path[3])
    deletion_ref = account_deletion_document(path[1], firestore_client=client)

    @firestore.transactional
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
            return 0
        try:
            queued = _queued(marker.to_dict() or {})
            live = live_ids(row.get('transcript_segments'), cid=parent.id)
        except transcript_multipart.InvalidMultipartTranscript:
            return 0
        if row.get(TRACKED_FIELD) != live_fingerprint(live):
            return 0
        read_time = marker.read_time
        if read_time is None:
            return 0
        due = sorted((stamp, key) for key, stamp in queued.items() if stamp <= read_time - GRACE)
        processed = {key for _, key in due[:MAX_PARTS_PER_MARKER]}
        if not processed:
            return 0
        removed = processed - live
        for key in sorted(removed):
            tx.delete(ref.parent.document(key))
        remaining = {key: stamp for key, stamp in queued.items() if key not in processed}
        if remaining:
            tx.set(ref, {'parts': remaining, DUE_FIELD: min(remaining.values())})
        else:
            tx.delete(ref)
        return len(removed)

    return sweep(client.transaction(max_attempts=1))


class SweepProgress:
    """An in-process discovery hint. Transactions revalidate every deletion."""

    def __init__(self) -> None:
        self.after: firestore.DocumentSnapshot | None = None
        self.lock = Lock()

    def clear(self) -> None:
        with self.lock:
            self.after = None


def sweep_due_parts(now: datetime, *, firestore_client=None, progress: SweepProgress | None = None) -> int:
    """Run one bounded discovery page followed by at most one attempt per marker."""
    client = firestore_client or get_data_plane_firestore_client()
    progress = progress if progress is not None else SweepProgress()
    with progress.lock:
        query = (
            client.collection_group(transcript_multipart.COLLECTION)
            .where(filter=FieldFilter(DUE_FIELD, '<=', now - GRACE))
            .order_by(DUE_FIELD)
            .order_by('__name__')
            .limit(MAX_MARKERS_PER_SWEEP)
            .select([DUE_FIELD])
        )
        if progress.after is not None:
            query = query.start_after(progress.after)
        found = list(query.stream(timeout=10, retry=None))
        progress.after = found[-1] if len(found) == MAX_MARKERS_PER_SWEEP else None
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
    return removed
