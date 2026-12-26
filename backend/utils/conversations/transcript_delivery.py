"""Read the current owner and source metadata for one conversation delivery attempt."""

import logging
import time

from prometheus_client import Counter, Histogram

from database import conversations
from database._client import get_data_plane_firestore_client, run_in_transaction
from database.conversation_effect_fence import AccountUnavailable, require_active_account
from database.conversation_markers import ConversationMarkersUnavailable, deleted_in
from database.conversation_sources import names_a_document
from utils.conversations import history_gate
from utils import live_delivery_metrics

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
    'send_blocked_spans',
    'claims',
]


_checks = Counter(
    'omi_client_journey_source_checks_total',
    'Fresh delivery checks by result, including retries.',
    ['scope', 'outcome'],
)
_latency = Histogram(
    'omi_client_journey_source_check_seconds', 'Time to decide one delivery check including retry.', ['scope']
)


def _owner_state(transaction, client, uid):
    try:
        require_active_account(transaction, client, uid)
    except AccountUnavailable:
        return 'deleted'
    owner = client.collection('users').document(uid)
    account = owner.get(transaction=transaction, field_paths=['deleted'])
    if not account.exists:
        return 'no_row'
    return 'deleted' if (account.to_dict() or {}).get('deleted') else 'allowed'


def owner_present_in(transaction, client, uid) -> bool:
    return _owner_state(transaction, client, uid) == 'allowed'


def _source_state(transaction, client, uid, conversation_id, session_id, realtime):
    state = _owner_state(transaction, client, uid)
    if state != 'allowed':
        return state
    if not conversation_id or not names_a_document(conversation_id):
        return 'hidden'
    owner = client.collection('users').document(uid)
    ref = owner.collection('conversations').document(conversation_id)
    snapshot = ref.get(transaction=transaction, field_paths=_SOURCE_FIELDS)
    row = snapshot.to_dict() or {}
    if row.get('deleted') or deleted_in(transaction, owner, conversation_id, row.get('id')):
        return 'deleted'
    session = (row.get('external_data') or {}).get('from_segments_client_session_id')
    for key in (session, session_id if session_id != session else None):
        if key is None or key == conversation_id:
            continue
        if not isinstance(key, str) or not names_a_document(key):
            return 'hidden'
        if deleted_in(transaction, owner, key):
            return 'deleted'
    if not snapshot.exists:
        return 'no_row'
    if row.get('send_blocked_spans') or row.get('deleted_spans'):
        return 'hidden'
    # A large recording can retain a claim when only the child's marker fits.
    claims = row.get('claims') or []
    if not isinstance(claims, list):
        return 'hidden'
    seen = {conversation_id}
    for claim in claims:
        child = claim.get('conversation_id') if isinstance(claim, dict) else None
        if not isinstance(child, str) or not names_a_document(child):
            return 'hidden'
        if child not in seen and deleted_in(transaction, owner, child):
            return 'deleted'
        seen.add(child)
    if not isinstance(row.get('status'), str) or not row['status'].strip():
        return 'no_status'
    if session_id is not None and session != session_id:
        return 'hidden'
    if (
        row.get('pre_pairing_quarantine_hold')
        or (row.get('sync_processing_hold') or {}).get('held')
        or row.get('sync_bridge_pending')
    ):
        return 'held'
    if not realtime and row['status'] in ('in_progress', 'merging', 'processing'):
        return 'held'
    if not conversations.is_visible_conversation(row, hide_home=True, include_recordings=realtime):
        return 'hidden'
    if any(
        row.get(key)
        for key in (
            'is_locked',
            'sync_merged_into',
            'v3_audio_erased',
            'v3_audio_purge_pending',
        )
    ):
        return 'hidden'
    return 'hidden' if history_gate.hides(uid, row) else 'allowed'


def visible_in(transaction, client, uid, conversation_id, session_id, realtime):
    return _source_state(transaction, client, uid, conversation_id, session_id, realtime) == 'allowed'


def _check(scope, read, uid, *args, retry_on_error=False):
    if not uid or not names_a_document(uid):
        return False
    with _latency.labels(scope).time():
        for attempt in range(2):
            try:
                client = get_data_plane_firestore_client()
                state = run_in_transaction(client, read, client, uid, *args)
            except Exception as error:
                _checks.labels(scope, 'read_failed').inc()
                if attempt:
                    live_delivery_metrics.outcome('read_failed')
                    if retry_on_error:
                        raise ConversationMarkersUnavailable('Delivery source unavailable') from error
                    logger.warning('Delivery source unavailable type=%s', type(error).__name__)
                    return False
            else:
                _checks.labels(scope, state).inc()
                if retry_on_error and state in ('no_row', 'no_status', 'held'):
                    raise ConversationMarkersUnavailable('Delivery source pending')
                if attempt or scope != 'realtime' or state not in ('no_row', 'no_status'):
                    if state != 'allowed':
                        live_delivery_metrics.outcome(state)
                    return state == 'allowed'
            # Outside the transaction. Only repeat the read, never the outbound request.
            time.sleep(0.05)
    return False


def account_allowed(uid: str) -> bool:
    return _check('account', _owner_state, uid)


def allowed(
    uid: str,
    conversation_id: str | None,
    session_id: str | None = None,
    retry_on_error: bool = False,
    realtime: bool = False,
) -> bool:
    if not conversation_id:
        live_delivery_metrics.outcome('no_row')
        _checks.labels('realtime' if realtime else 'conversation', 'no_row').inc()
        if retry_on_error:
            raise ConversationMarkersUnavailable('Delivery source missing')
        return False
    return _check(
        'realtime' if realtime else 'conversation',
        _source_state,
        uid,
        conversation_id,
        session_id,
        realtime,
        retry_on_error=retry_on_error,
    )
