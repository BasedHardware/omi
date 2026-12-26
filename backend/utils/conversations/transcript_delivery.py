"""Read the current owner and source metadata for one conversation delivery attempt."""

import logging
import time

from google.cloud import firestore
from prometheus_client import Counter, Histogram

from database import conversations
from database._client import get_data_plane_firestore_client, run_transactional
from database.conversation_effect_fence import AccountUnavailable, require_active_account
from database.conversation_markers import ConversationMarkersUnavailable, deleted_in
from database.conversation_sources import names_a_document, summary_sources
from utils.conversations import history_gate, media_disclosure, pre_pairing_quarantine
from utils.conversations.v3.word_floor import BELOW_MINIMUM_REASONS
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
    'v3_derived',
    'v3_recording_ids',
    'v3_claims_transferred_to',
    'sync_merged_from',
    'external_data.merge_metadata.source_conversation_ids',
    'external_data.merge_metadata.earlier_source_ids',
    'data_protection_level',
    'capture_time_trust',
    'manual_end',
    'client_device_id',
    'device_key',
    'capture_device_key',
    'owner_uid',
]


_checks = Counter(
    'omi_client_journey_source_checks_total',
    'Fresh delivery checks by result, including retries.',
    ['scope', 'outcome'],
)
_latency = Histogram(
    'omi_client_journey_source_check_seconds', 'Time to decide one delivery check including retry.', ['scope']
)


def _owner_state(transaction, client, uid, rows=None):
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


def _valid(key):
    return isinstance(key, str) and names_a_document(key)


def _source_state(transaction, client, uid, ids, session_id, realtime, rows):
    state = _owner_state(transaction, client, uid)
    if state != 'allowed':
        return state
    owner = client.collection('users').document(uid)
    for key in ids:
        state = _inspect(transaction, owner, uid, key, session_id, realtime, rows, set())
        if state != 'allowed':
            return state
    # Read the pairing metadata once, and only for older captures without a trusted clock.
    anchors = {}
    account = None
    for row in rows.values():
        if row.get('capture_time_trust') != 'untrusted' or row.get('manual_end'):
            continue
        if account is None:
            account = owner.get(
                transaction=transaction,
                field_paths=['paired_pendants', 'first_device_paired_at', 'first_pairing_seen_at', 'created_at'],
            ).to_dict()
        device = tuple(row.get(k) for k in ('client_device_id', 'device_key', 'capture_device_key'))
        if any(key is not None and not isinstance(key, str) for key in device):
            return 'hidden'
        anchors[device] = pre_pairing_quarantine.pairing_anchor_from_snapshot(account, [row], device[0])
        if not media_disclosure.pairing_allows(uid, row, strict=True, anchors=anchors):
            return 'hidden'
    return 'allowed'


def _inspect(transaction, owner, uid, conversation_id, session_id, realtime, rows, ancestors, *, backing=False):
    # Merges can themselves contain older merges. Never accept an incomplete or cyclic chain.
    if not _valid(conversation_id) or conversation_id in ancestors or len(ancestors) >= 16:
        return 'hidden'
    if conversation_id in rows and backing:
        destination = rows[conversation_id].get('sync_merged_into')
        return 'allowed' if not destination or destination in ancestors else 'hidden'
    ref = owner.collection('conversations').document(conversation_id)
    snapshot = ref.get(transaction=transaction, field_paths=_SOURCE_FIELDS)
    row = snapshot.to_dict() or {}
    if row.get('owner_uid') not in (None, uid) or row.get('data_protection_level') in ('private', 'e2ee'):
        return 'hidden'
    if row.get('v3_claims_transferred_to'):
        return 'hidden'
    # A sync absorb sets both flags on its redirect. Only the matching survivor can use it.
    moved = backing and row.get('sync_merged_into') in ancestors
    if (row.get('deleted') and not moved) or deleted_in(transaction, owner, conversation_id, row.get('id')):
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
    if not realtime and row.get('home_hidden_reason') in BELOW_MINIMUM_REASONS:
        return 'hidden'
    if not realtime and not backing and row['status'] in ('in_progress', 'merging', 'processing'):
        return 'held'
    visibility = dict(row, deleted=False, discarded=False) if moved else row
    if not conversations.is_visible_conversation(visibility, hide_home=True, include_recordings=realtime or backing):
        return 'hidden'
    if any(
        row.get(key)
        for key in (
            'is_locked',
            'v3_audio_erased',
            'v3_audio_purge_pending',
        )
    ):
        return 'hidden'
    if row.get('sync_merged_into') and not moved:
        return 'hidden'
    rows[conversation_id] = row
    recordings = row.get('v3_recording_ids', [])
    donors = row.get('sync_merged_from', [])
    merged = media_disclosure.merged_from(row)
    if not isinstance(recordings, list) or not isinstance(donors, list) or merged is None:
        return 'hidden'
    if row.get('v3_derived') and not recordings:
        return 'hidden'
    for key in [*recordings, *donors, *merged]:
        state = _inspect(
            transaction, owner, uid, key, None, realtime, rows, ancestors | {conversation_id}, backing=True
        )
        if state != 'allowed':
            return state
    return 'allowed'


def visible_in(transaction, client, uid, conversation_id, session_id, realtime):
    # The caller checks plan access separately. Keep the source fence inside the write.
    rows = {}
    return _source_state(transaction, client, uid, [conversation_id], session_id, realtime, rows) == 'allowed'


def _read_snapshot(client, read, uid, *args):
    rows = {}
    state = run_transactional(
        client,
        firestore.transactional(read),
        client,
        uid,
        *args,
        rows,
        attempts=1,
        initial_transaction=client.transaction(max_attempts=1, read_only=True)
    )
    if state == 'allowed':
        for row in rows.values():
            if history_gate.hides(uid, row):
                return 'hidden'
    return state


def _check(scope, read, uid, *args, retry_on_error=False):
    if not uid or not names_a_document(uid):
        return False
    with _latency.labels(scope).time():
        for attempt in range(2):
            try:
                client = get_data_plane_firestore_client()
                state = _read_snapshot(client, read, uid, *args)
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
        [conversation_id],
        session_id,
        realtime,
        retry_on_error=retry_on_error,
    )


def summary_allowed(uid, summary):
    # Current recaps name every input in conversation_refs. Legacy free text alone cannot prove origin.
    if not isinstance(summary, dict):
        return False
    try:
        keys = list(summary_sources(summary))
        if not keys or not all(map(_valid, keys)):
            return False
    except (TypeError, ValueError):
        return False
    return _check('conversation', _source_state, uid, sorted(set(keys)), None, False)
