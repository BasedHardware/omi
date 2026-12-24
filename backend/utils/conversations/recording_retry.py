"""User-requested finish of a recording whose saved words already belong to v3 cards."""

from datetime import datetime

from prometheus_client import Counter

from config import historical_tier
from database import conversations_v3_leases as leases, legal_holds
from database._client import get_firestore_client
from database.batch_pipeline_privacy import BatchPrivacyBlocked, assert_batch_write_allowed
from database.conversation_finalization_jobs import FINALIZATION_JOBS_COLLECTION
from database.conversation_terminal_title import SUMMARY_RETRYABLE_FAILURE_CODES
from models.finalization_owner import python_owns_finalization
from models.pre_pairing_quarantine import is_pre_pairing_quarantined
from utils.conversations.finalizer import _record_registration_required  # pyright: ignore[reportPrivateUsage]
from utils.conversations.v3 import policy

RETRIES = Counter('omi_recording_retry_total', 'Recording retry admission decisions', ['reason'])
MAX_CARDS = 200


def eligible(row):
    return (
        row.get('status') == 'completed'
        and not any(
            row.get(k) for k in ('deleted', 'is_deleted', 'sync_merged_into', 'discarded', 'is_locked', 'backfilled')
        )
        and row.get('data_protection_level') not in ('private', 'e2ee')
        and not historical_tier.is_historical(row)
        and not is_pre_pairing_quarantined(row)
        and python_owns_finalization(row)
    )


def card_patch(card, rid):
    patch = {'v3_process_failed': False, 'v3_process_failure_reason': None, 'summary_retryable': False}
    end, through = card.get('finished_at'), card.get('summary_covers_through')
    if card.get('v3_notes_written') and isinstance(end, datetime) and isinstance(through, datetime) and through >= end:
        return {**patch, 'tile_state': 'done', 'v3_process_pending': False}
    return {
        **patch,
        'tile_state': 'writing',
        'v3_process_pending': True,
        'v3_process_attempts': 0,
        'v3_process_retry_after': None,
        # The background processor reuses coverage even without a notes receipt.
        'summary_covers_through': None,
        'v3_retry_recording': rid,
    }


def can_release(row):
    # A completed recording owes no summary itself. A summary cannot recover
    # missing audio or replace a registration that the finalizer still owes.
    return bool(
        row.get('recording')
        and row.get('finalization_job_id')
        and row.get('claims')
        and eligible(row)
        and row.get('has_content')
        and row.get('finalization_status') == 'dead_letter'
        and not row.get('record_upload_failed')
        and not _record_registration_required(row)
    )


def release(tx, ref, uid, row, now, limited):
    # A release consumes the dead letter. Count previous same-generation presses too,
    # but don't permanently lock out someone who tried the old broken endpoint.
    if limited:
        RETRIES.labels('limit').inc()
        return []
    changes = _changes(tx, ref, uid, row, now)
    RETRIES.labels('released' if changes else 'not_retryable').inc()
    return changes


def _changes(tx, ref, uid, row, now):
    """Return staged updates. The caller commits these with the claim, including in Retry All."""
    client = get_firestore_client()
    rid = ref.id
    job_id = row.get('finalization_job_id')
    if not can_release(row):
        return []
    job = client.collection(FINALIZATION_JOBS_COLLECTION).document(job_id).get(transaction=tx).to_dict() or {}
    if (
        job.get('status') != 'dead_letter'
        or job.get('uid') != uid
        or job.get('conversation_id') != rid
        or job.get('finalization_revision') is None
        or job.get('finalization_revision') != row.get('finalization_revision')
        or job.get('last_failure_code') not in SUMMARY_RETRYABLE_FAILURE_CODES
    ):
        return []
    try:
        assert_batch_write_allowed(client, tx, uid, conversation_ids=[rid], live=True, allow_token_mint=False)
    except BatchPrivacyBlocked:
        return []
    hold = client.collection(legal_holds.LEGAL_HOLDS_COLLECTION).document(uid).get(transaction=tx)
    if (legal_holds.validate_legal_hold_snapshot(hold) or {}).get('active'):
        return []

    ids = {c['conversation_id'] for c in row.get('claims') or [] if c.get('conversation_id')}
    if not ids or len(ids) > MAX_CARDS:
        return []
    cards = {}
    for snap in client.get_all([ref.parent.document(cid) for cid in ids], transaction=tx):
        card = snap.to_dict() or {}
        if (
            eligible(card)
            and card.get('v3_derived')
            and not card.get('home_hidden')
            and card.get('v3_process_failed')
            and card.get('v3_process_failure_reason') == 'transcription'
            and not card.get('v3_process_pending')
            and rid in (card.get('v3_recording_ids') or [])
        ):
            cards[snap.reference.id] = card
    if not cards:
        return []
    tombstones = client.collection('users').document(uid).collection('deleted_conversations')
    deleted = {
        s.reference.id for s in client.get_all([tombstones.document(cid) for cid in cards], transaction=tx) if s.exists
    }
    others = {r for card in cards.values() for r in card['v3_recording_ids']} - {rid}
    blocked = set()
    if others:
        for snap in client.get_all([ref.parent.document(r) for r in others], transaction=tx):
            source = snap.to_dict() or {}
            if not eligible(source) or policy.transcription_failed(source):
                blocked.add(snap.reference.id)
    candidates = [
        cid for cid, card in cards.items() if cid not in deleted and not blocked.intersection(card['v3_recording_ids'])
    ]
    if not candidates:
        return []
    for snap in client.get_all([leases.lease_ref(client, uid, 'summary-' + cid) for cid in candidates], transaction=tx):
        if ((snap.to_dict() or {}).get('until') or now) > now:
            return []  # Leave the whole recording retryable while another writer owns a card.
    return [(ref, {'finalization_status': 'completed', 'summary_retryable': False})] + [
        (ref.parent.document(cid), card_patch(cards[cid], rid)) for cid in candidates
    ]
