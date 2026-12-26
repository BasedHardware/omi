"""Keep an incomparable desktop upload as one private, transcript-only conversation."""

from datetime import datetime, timedelta
import hashlib
import json
import uuid

from google.cloud import firestore

from config.recording_speakers import with_creation_scope_index
from database import conversation_effect_fence as fence, conversations, home_visibility_index, transcript_pointer
from database.conversation_tombstones import upload_session_retired
from database.conversation_revisions import firestore_revision_datetime
from database.conversation_queue_flow import stage_conversation_flow
from models.finalization_owner import python_owns_finalization
from database.helpers import set_data_protection_level
from utils.conversations.terminal_relevance import stamp_terminal_decision
from utils.observability.queue_flow_transaction import track_queue_transaction


def copy_id(original_id: str, words: tuple[str, ...]) -> str:
    # The original UUID already scopes the namespace to the account and session.
    digest = hashlib.sha256(json.dumps(words, separators=(',', ':')).encode()).hexdigest()
    return str(uuid.uuid5(uuid.UUID(original_id), digest))


def _matches(uid: str, row: dict, expected: tuple[str, ...]) -> bool:
    if (
        row.get('status') != 'completed'
        or not conversations.is_visible_conversation(row, hide_home=True)
        or any(row.get(k) for k in ('is_locked', 'sync_merged_into', 'has_transcript_corrections', 'sync_live_target'))
        or (row.get('sync_processing_hold') or {}).get('held')
        or any(row.get(k) for k in ('deleted_spans', 'v3_audio_erased', 'v3_audio_purge_pending'))
        or row.get('finalization_status') in ('queued', 'leased')
    ):
        return False
    segments = conversations.decode_transcript_segments_verified(
        uid, row.get('transcript_segments') or [], bool(row.get('transcript_segments_compressed'))
    )
    return conversations.upload_transcript_words(segments) == expected


@set_data_protection_level(data_arg_name='payload')
def save(
    uid: str,
    original_id: str,
    session_id: str,
    revision: datetime,
    original_words: tuple[str, ...],
    payload: dict,
    words: tuple[str, ...],
) -> bool:
    """Verify both identities and the exact original snapshot, even for a lost response.

    No admission, enrichment, receipt fanout, audio reference or usage event belongs
    to this copy. Use the ordinary recording codec and visibility projection.
    """
    client = conversations.db
    rows = client.collection('users').document(uid).collection('conversations')
    target = rows.document(payload['id'])
    stamp_terminal_decision(payload, path='lifecycle_terminal')

    @track_queue_transaction(firestore.transactional)
    def store(transaction):
        source = rows.document(original_id).get(transaction=transaction)
        original = source.to_dict() or {}
        metadata = original.get('external_data') or {}
        if (
            not source.exists
            or not python_owns_finalization(original)
            or firestore_revision_datetime(source.update_time) != revision
            or (original_id != session_id and metadata.get('from_segments_client_session_id') != session_id)
            or original.get('desktop_conflict_of')
            or (original.get('sync_content_revision') or 0) != metadata.get('from_segments_own_key_revision', 0)
        ):
            return False
        fence.require_active_account(transaction, client, uid)
        owner = client.collection('users').document(uid).get(transaction=transaction, field_paths=['deleted'])
        if not owner.exists or (owner.to_dict() or {}).get('deleted'):
            return False
        for identity in (original_id, session_id, payload['id']):
            fence.require_conversation_not_tombstoned(transaction, client, uid, identity)
        if upload_session_retired(client.collection('users').document(uid), transaction, session_id):
            return False
        if not _matches(uid, original, original_words):
            return False
        existing = target.get(transaction=transaction)
        if existing.exists:
            row = existing.to_dict() or {}
            return row.get('desktop_conflict_of') == original_id and _matches(uid, row, words)
        start = original.get('started_at') or original.get('created_at')
        if not start:
            return False
        end = start + timedelta(seconds=max(seg['end'] for seg in payload['transcript_segments']))
        data = {
            **payload,
            'created_at': start,
            'started_at': start,
            'finished_at': max(original.get('finished_at') or end, end),
            'desktop_conflict_of': original_id,
            'external_data': {
                'from_segments_client_session_id': session_id,
                'from_segments_transcript_only': True,
                'from_segments_own_key_revision': 0,
            },
            'has_content': True,
        }
        if original.get('data_protection_level') == 'enhanced':
            data['data_protection_level'] = 'enhanced'
        encoded = conversations.encode_conversation_for_write(
            uid=uid, conversation_data=data, level=data['data_protection_level']
        )
        stamped = home_visibility_index.stamp(with_creation_scope_index(encoded))
        stage_conversation_flow(transaction, {}, stamped)
        transaction.create(target, stamped)
        return True

    try:
        return transcript_pointer.run_preloaded_transactional(client, store)
    except (
        fence.ConversationEffectFenced,
        transcript_pointer.TranscriptSegmentsDecodeError,
        transcript_pointer.TranscriptBlobAbsent,
        transcript_pointer.TranscriptShredded,
    ):
        return False
