"""Read the current owner and source metadata for one conversation delivery attempt."""

from datetime import datetime
from functools import partial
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
    'early_recording_opened',
    'has_user_transcript_corrections',
    'sync_content_revision',
    'transcript_revision',
    'merge_target_job_id',
    'merge_cleaned_source_ids',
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


def _source_state(transaction, client, uid, ids, session_id, realtime, rows, *, segments=None, summary=None):
    state = _owner_state(transaction, client, uid)
    if state != 'allowed':
        return state
    owner = client.collection('users').document(uid)
    if summary is not None:
        ref = owner.collection('daily_summaries').document(summary['id'])
        current = ref.get(transaction=transaction)
        if not current.exists:
            return 'no_row'
        stored = current.to_dict() or {}
        if any(stored.get(key) != value for key, value in summary.items() if key != 'id'):
            return 'hidden'
        if stored.get('regenerated_at') != summary.get('regenerated_at'):
            return 'hidden'
    for key in ids:
        state = _inspect(transaction, client, owner, uid, key, session_id, realtime, rows, set(), segments=segments)
        if state != 'allowed':
            return state
    # Read the pairing metadata once, and only for older captures without a trusted clock.
    anchors = {}
    account = None
    for row in rows.values():
        if (
            row.get('capture_time_trust') != 'untrusted'
            or row.get('manual_end')
            or pre_pairing_quarantine.is_opened(row)
        ):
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


def _cleaned_sources(transaction, client, uid, target, row):
    # Prior durable merges already have a job binding both ends. Never infer cleanup from absence.
    receipt = row.get('merge_cleaned_source_ids')
    cleaned = set(receipt) if isinstance(receipt, list) and all(map(_valid, receipt)) else set()
    job_id = row.get('merge_target_job_id')
    if _valid(job_id):
        job = (
            client.collection('conversation_finalization_jobs')
            .document(job_id)
            .get(
                transaction=transaction,
                field_paths=['kind', 'uid', 'merge_target_id', 'status', 'phase', 'conversation_ids'],
            )
            .to_dict()
            or {}
        )
        ids = job.get('conversation_ids')
        if (
            job.get('kind') == 'conversation_merge'
            and job.get('uid') == uid
            and job.get('merge_target_id') == target
            and isinstance(ids, list)
            and (job.get('status') == 'completed' or job.get('phase') == 'source_cleanup')
        ):
            cleaned.update(ids)
    return cleaned


def _inspect(
    transaction,
    client,
    owner,
    uid,
    conversation_id,
    session_id,
    realtime,
    rows,
    ancestors,
    *,
    backing=False,
    segments=None
):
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
    overlapping = set()
    seen = {conversation_id}
    for claim in claims:
        child = claim.get('conversation_id') if isinstance(claim, dict) else None
        if not isinstance(child, str) or not names_a_document(child):
            return 'hidden'
        if child not in seen and deleted_in(transaction, owner, child):
            return 'deleted'
        if (
            realtime
            and (row.get('recording') or segments is not None)
            and child != conversation_id
            and child not in ancestors
        ):
            if media_disclosure.overlaps_claim(claim, row, segments):
                overlapping.add(child)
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
    revision = getattr(snapshot, 'update_time', None)
    row['_update_time'] = revision if isinstance(revision, datetime) else None
    rows[conversation_id] = row
    recordings = row.get('v3_recording_ids', [])
    if recordings is None and not row.get('v3_derived'):
        recordings = []
    donors = row.get('sync_merged_from', [])
    merged = media_disclosure.merged_from(row)
    if not isinstance(recordings, list) or not isinstance(donors, list) or merged is None:
        return 'hidden'
    if row.get('v3_derived') and not recordings:
        return 'hidden'
    cleaned = None
    for key in [*recordings, *donors, *merged]:
        state = _inspect(
            transaction, client, owner, uid, key, None, realtime, rows, ancestors | {conversation_id}, backing=True
        )
        if state == 'no_row' and key in merged and key not in recordings and key not in donors and key not in rows:
            if cleaned is None:
                cleaned = _cleaned_sources(transaction, client, uid, conversation_id, row)
            if key in cleaned:
                continue
        if state != 'allowed':
            return state
    for child in overlapping:
        # A derived child legitimately links back to this already checked recording.
        state = _inspect(transaction, client, owner, uid, child, None, True, rows, ancestors, backing=True)
        if state != 'allowed':
            return state
    return 'allowed'


def visible_in(transaction, client, uid, conversation_id, session_id, realtime):
    # The caller checks plan access separately. Keep the source fence inside the write.
    rows = {}
    return _source_state(transaction, client, uid, [conversation_id], session_id, realtime, rows) == 'allowed'


def _read_snapshot(client, read, uid, versions, *args):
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
        if versions is not None:
            current = {
                key: (
                    row['_update_time'],
                    row.get('transcript_revision'),
                    row.get('sync_content_revision'),
                    row.get('has_user_transcript_corrections'),
                    row.get('v3_recording_ids'),
                )
                for key, row in rows.items()
            }
            if versions and versions != current:
                return 'hidden'
            versions.update(current)
    return state


def _check(scope, read, uid, *args, retry_on_error=False, versions=None):
    if not uid or not names_a_document(uid):
        return False
    with _latency.labels(scope).time():
        for attempt in range(2):
            try:
                client = get_data_plane_firestore_client()
                state = _read_snapshot(client, read, uid, versions, *args)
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
    segments=None,
    versions=None,
) -> bool:
    if not conversation_id:
        live_delivery_metrics.outcome('no_row')
        _checks.labels('realtime' if realtime else 'conversation', 'no_row').inc()
        if retry_on_error:
            raise ConversationMarkersUnavailable('Delivery source missing')
        return False
    return _check(
        'realtime' if realtime else 'conversation',
        partial(_source_state, segments=segments),
        uid,
        [conversation_id],
        session_id,
        realtime,
        retry_on_error=retry_on_error,
        versions=versions,
    )


def summary_allowed(uid, summary, versions=None):
    # Reference entries are required. A task or decision may have no associated card.
    if not isinstance(summary, dict) or not _valid(summary.get('id')):
        return False
    for field in (
        'conversation_refs',
        'highlights',
        'action_items',
        'decisions_made',
        'unresolved_questions',
        'knowledge_nuggets',
        'locations',
    ):
        items = summary.get(field)
        if items is None:
            continue
        if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
            return False
        if field == 'conversation_refs' and not all(_valid(item.get('id')) for item in items):
            return False
        if field == 'highlights':
            for item in items:
                ids = item.get('conversation_ids')
                if ids is not None and (not isinstance(ids, list) or not all(map(_valid, ids))):
                    return False
    keys = [key for key in summary_sources(summary) if key is not None]
    if not keys or not all(map(_valid, keys)):
        return False
    return _check(
        'conversation', partial(_source_state, summary=summary), uid, sorted(set(keys)), None, False, versions=versions
    )
