"""Bounded earlier titles with the same source checks as other prompt context."""

from google.cloud.firestore_v1 import FieldFilter
from database._client import get_firestore_client
from database import conversations, transcript_multipart, transcript_pointer
from utils.conversations.v3.word_floor import BELOW_MINIMUM_REASONS
from utils.other.list_budget import budgeted_stream_list


def earlier_titles(uid, start, end, budget, *, firestore_client=None):
    client = firestore_client or get_firestore_client()
    query = (
        client.collection('users')
        .document(uid)
        .collection('conversations')
        .where(filter=FieldFilter('started_at', '>=', start))
        .where(filter=FieldFilter('started_at', '<', end))
        .order_by('started_at', direction='DESCENDING')
        .limit(32)
        .select(
            [
                'started_at',
                'finished_at',
                'deleted_spans',
                'send_blocked_spans',
                'v3_recording_ids',
                'v3_derived',
                'claims',
                'v3_claims_transferred_to',
                'v3_audio_erased',
                'v3_owner_deleted',
                'v3_audio_purge_pending',
                'v3_recording_text_erased',
                'is_deleted',
                'v3_text_erased',
                'processing_deferred',
                'transcript_segments',
                'transcript_segments_compressed',
                'external_data.merge_metadata',
                'merge_target_job_id',
                'sync_content_revision',
                'sync_live_target',
                'record_lane_owner',
                'pre_pairing_quarantined',
                'capture_time_trust',
                'structured.title',
                'user_title',
                'data_protection_level',
                'deleted',
                'discarded',
                'recording',
                'home_hidden',
                'home_hidden_reason',
                'is_locked',
                'sync_merged_into',
            ]
        )
    )
    from database import conversation_markers
    from database.conversation_revisions import SnapshotRow
    from utils.conversations import generation_disclosure

    rows = []
    for doc in budgeted_stream_list(query, budget):
        row = SnapshotRow({**(doc.to_dict() or {}), 'id': doc.id}, doc)
        if any(
            row.get(k) for k in ('deleted', 'discarded', 'recording', 'home_hidden', 'is_locked', 'sync_merged_into')
        ):
            continue
        if row.get('home_hidden_reason') in BELOW_MINIMUM_REASONS:
            # Listed on Home or not (CONVERSATIONS_V3_HOME_LIST_SHORT), a conversation under the word minimum
            # is not outline context: the prompt and its cache key stay what they were when it was hidden.
            continue
        if row.get('data_protection_level') == 'private':
            continue
        try:
            if 'transcript_segments' in row:
                with transcript_multipart.use_document_budget(budget):
                    row['transcript_segments'] = conversations.decode_transcript_segments_verified(
                        uid, row['transcript_segments'], bool(row.get('transcript_segments_compressed'))
                    )
            row = conversations.prepare_listed_conversation(row, uid, firestore_client=client, read_budget=budget)
            if row and isinstance(row.get('structured'), dict) and row['structured'].get('title'):
                rows.append(row)
        except (
            transcript_pointer.TranscriptSegmentsDecodeError,
            transcript_pointer.TranscriptBlobAbsent,
            transcript_pointer.TranscriptShredded,
            transcript_pointer.MultipartTranscriptUnreadable,
            transcript_multipart.InvalidMultipartTranscript,
            TypeError,
            ValueError,
            KeyError,
        ):
            continue
    removed = conversation_markers.deleted_ids(uid, [r['id'] for r in rows], client=client, budget=budget, compact=True)
    visible = generation_disclosure.context(
        uid, [r for r in rows if r['id'] not in removed], budget=budget, client=client
    )
    return [
        {'started_at': row['started_at'], 'title': row['structured']['title']}
        for row in sorted(visible, key=lambda r: r['started_at'])
    ]


def bound_people(uid, ids, budget, *, firestore_client=None):
    client = firestore_client or get_firestore_client()
    coll = client.collection('users').document(uid).collection('people')
    refs = [coll.document(pid) for pid in ids[:20]]
    if not refs:
        return []
    budget.check()
    docs = list(client.get_all(refs, field_paths=['name', 'is_dismissed'], timeout=budget.rpc_timeout(), retry=None))
    budget.charge(len(refs))
    return [{**(d.to_dict() or {}), 'id': d.id} for d in docs if d.exists]


def profile(uid, budget, *, firestore_client=None):
    client = firestore_client or get_firestore_client()
    budget.check()
    doc = (
        client.collection('users')
        .document(uid)
        .get(field_paths=['ai_user_profile', 'time_zone'], timeout=budget.rpc_timeout(), retry=None)
    )
    budget.charge(1)
    row = doc.to_dict() or {}
    return {**(row.get('ai_user_profile') or {}), '_timezone': row.get('time_zone') or 'UTC'}
