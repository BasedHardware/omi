"""Keep an incomparable desktop upload as one private, transcript-only conversation."""

from datetime import timedelta
import hashlib
import json
import uuid

from google.cloud import firestore

from config.recording_speakers import with_creation_scope_index
from database import conversation_effect_fence as fence, conversations, home_visibility_index, transcript_pointer
from database._client import get_firestore_client
from database.conversation_queue_flow import stage_conversation_flow
from database.desktop_upload import Receipt, eligible
from database.helpers import set_data_protection_level
from utils.conversations.terminal_relevance import stamp_terminal_decision
from utils.observability.queue_flow_transaction import track_queue_transaction


def copy_id(original_id: str, words: list[str]) -> str:
    # The original UUID already scopes the namespace to the account and session.
    digest = hashlib.sha256(json.dumps(words, separators=(',', ':')).encode()).hexdigest()
    return str(uuid.uuid5(uuid.UUID(original_id), digest))


def _matches(uid: str, row: dict, expected: list[str]) -> bool:
    segments = conversations.decode_transcript_segments_verified(
        uid, row.get('transcript_segments') or [], bool(row.get('transcript_segments_compressed'))
    )
    return [word for segment in segments for word in (segment.get('text') or '').split()] == expected


@set_data_protection_level(data_arg_name='payload')
def save(uid: str, original_id: str, receipt: Receipt, payload: dict, words: list[str]) -> bool:
    """Verify both identities and the exact original snapshot, even for a lost response.

    No admission, enrichment, receipt fanout, audio reference or usage event belongs
    to this copy. Use the ordinary recording codec and visibility projection.
    """
    client = get_firestore_client()
    rows = client.collection('users').document(uid).collection('conversations')
    target = rows.document(payload['id'])
    stamp_terminal_decision(payload, path='lifecycle_terminal')

    @track_queue_transaction(firestore.transactional)
    def store(transaction):
        source = rows.document(original_id).get(transaction=transaction)
        original = source.to_dict() or {}
        if not source.exists or not eligible(original, receipt, source.update_time):
            return False
        fence.require_active_account(transaction, client, uid)
        for identity in (original_id, receipt.session_id, payload['id']):
            fence.require_conversation_not_tombstoned(transaction, client, uid, identity)
        if not _matches(uid, original, receipt.words):
            return False
        existing = target.get(transaction=transaction)
        if existing.exists:
            row = existing.to_dict() or {}
            return (
                row.get('desktop_conflict_of') == original_id
                and row.get('status') == 'completed'
                and not any(
                    row.get(k)
                    for k in ('deleted', 'discarded', 'is_locked', 'sync_merged_into', 'has_transcript_corrections')
                )
                and _matches(uid, row, words)
            )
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
