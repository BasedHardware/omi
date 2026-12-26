"""Read the current owner and source metadata for one conversation delivery attempt."""

import logging

from database import conversations
from database._client import get_data_plane_firestore_client, run_in_transaction
from database.conversation_effect_fence import AccountUnavailable, require_active_account
from database.conversation_markers import ConversationMarkersUnavailable, deleted_in
from database.conversation_sources import names_a_document
from utils.conversations import history_gate

logger = logging.getLogger(__name__)

_SOURCE_FIELDS = [
    'id',
    'status',
    'created_at',
    'started_at',
    'finished_at',
    'deleted',
    'discarded',
    'is_locked',
    'recording',
    'home_hidden',
    'home_hidden_reason',
    'pre_pairing_quarantined',
    'pre_pairing_quarantine_hold',
    'dream_duplicate_of',
    'sync_merged_into',
    'sync_bridge_pending',
    'sync_processing_hold.held',
    'record_projection_revision',
    'record_upload_failed',
    'record_audio_partial',
    'record_lane_owner',
    'summary_blocked_reason',
    'relevance_decision',
    'sync_relevance_user_kept',
    'has_photos',
    'starred',
    'folder_user_set',
    'structured.title_provenance',
    'external_data.from_segments_client_session_id',
    'v3_audio_erased',
    'v3_audio_purge_pending',
    'deleted_spans',
]


def owner_present_in(transaction, client, uid) -> bool:
    try:
        require_active_account(transaction, client, uid)
    except AccountUnavailable:
        return False
    owner = client.collection('users').document(uid)
    account = owner.get(transaction=transaction, field_paths=['deleted'])
    return account.exists and not (account.to_dict() or {}).get('deleted')


def account_allowed(uid: str) -> bool:
    try:
        if not uid or not names_a_document(uid):
            return False
        client = get_data_plane_firestore_client()
        return run_in_transaction(client, owner_present_in, client, uid)
    except Exception as error:
        logger.warning('Delivery account unavailable type=%s', type(error).__name__)
        return False


def visible_in(transaction, client, uid, conversation_id, session_id, realtime):
    if not conversation_id or not names_a_document(conversation_id) or not owner_present_in(transaction, client, uid):
        return False
    owner = client.collection('users').document(uid)
    ref = owner.collection('conversations').document(conversation_id)
    snapshot = ref.get(transaction=transaction, field_paths=_SOURCE_FIELDS)
    row = snapshot.to_dict() or {}
    if (
        not snapshot.exists
        or not row.get('status')
        or not conversations.is_visible_conversation(row, hide_home=True, include_recordings=realtime)
    ):
        return False
    if any(
        row.get(key)
        for key in (
            'is_locked',
            'sync_merged_into',
            'pre_pairing_quarantine_hold',
            'v3_audio_erased',
            'v3_audio_purge_pending',
            'deleted_spans',
        )
    ) or (row.get('sync_processing_hold') or {}).get('held'):
        return False
    session = (row.get('external_data') or {}).get('from_segments_client_session_id')
    if session_id is not None and session != session_id:
        return False
    if session is not None and (not isinstance(session, str) or not names_a_document(session)):
        return False
    return (
        not deleted_in(transaction, owner, conversation_id, row.get('id'))
        and (not session or session == conversation_id or not deleted_in(transaction, owner, session))
        and not history_gate.hides(uid, row)
    )


def allowed(
    uid: str,
    conversation_id: str | None,
    session_id: str | None = None,
    retry_on_error: bool = False,
    realtime: bool = False,
) -> bool:
    if not uid or not names_a_document(uid) or not conversation_id:
        return False
    try:
        client = get_data_plane_firestore_client()
        return run_in_transaction(client, visible_in, client, uid, conversation_id, session_id, realtime)
    except Exception as error:
        if retry_on_error:
            raise ConversationMarkersUnavailable('Delivery source unavailable') from error
        logger.warning('Conversation delivery source unavailable type=%s', type(error).__name__)
        return False
