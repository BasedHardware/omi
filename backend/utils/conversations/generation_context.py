"""Bound source checks for already released facts and tasks without reading whole transcripts on clean accounts."""

from database import conversation_markers
from database._client import get_firestore_client
from database.conversation_revisions import SnapshotRow
from database.generation_sources import flagged
from utils.conversations import recording_intervals


def clean(uid, client):
    if conversation_markers.has_markers(uid, client=client) or flagged(uid, client=client):
        return False
    return not any(
        recording_intervals.probe(uid, field, 2.0, client=client) for field in recording_intervals.PROBE_FIELDS
    )


def released(uid, ids, *, tasks, fields):
    from database import conversations, transcript_multipart, transcript_pointer

    client = get_firestore_client()
    # For a short list the direct projection is cheaper than four empty queries.
    if len(ids) > 4 and clean(uid, client):
        return set(ids), []
    removed = conversation_markers.deleted_ids(uid, ids, client=client, compact=True)
    coll = client.collection('users').document(uid).collection('conversations')
    refs = [coll.document(key) for key in ids if key not in removed]
    mask = [
        *fields,
        'is_locked',
        'processing_deferred',
        'recording',
        'claims',
        'v3_derived',
        'started_at',
        'finished_at',
        'recorded_start',
        'transcript_segments',
        'transcript_segments_compressed',
        'owner_uid',
        'external_data.merge_metadata',
        'merge_target_job_id',
        'sync_live_target',
        'sync_merged_from',
        'record_lane_owner',
        'pre_pairing_quarantined',
        'capture_time_trust',
        'client_device_id',
        'device_key',
        'capture_device_key',
        'manual_end',
        'home_hidden_reason',
    ]
    retained, rows = set(), []
    for start in range(0, len(refs), 100):
        for doc in client.get_all(refs[start : start + 100], field_paths=mask, timeout=2.0, retry=None):
            if not doc.exists:
                # A released memory has its own lifecycle. Missing historical provenance is not a deletion.
                if not tasks:
                    retained.add(doc.id)
                continue
            row = SnapshotRow(dict(doc.to_dict() or {}, id=doc.id), doc)
            if not tasks:
                row.pop('is_locked', None)
                row.pop('processing_deferred', None)
            try:
                row['transcript_segments'] = conversations.decode_transcript_segments_verified(
                    uid, row.get('transcript_segments', []), bool(row.get('transcript_segments_compressed'))
                )
            except (
                transcript_pointer.TranscriptSegmentsDecodeError,
                transcript_pointer.TranscriptPointerError,
                transcript_multipart.InvalidMultipartTranscript,
                ValueError,
                TypeError,
            ):
                continue
            rows.append(row)
    return retained, rows
