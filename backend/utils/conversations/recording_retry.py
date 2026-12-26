"""User-requested finish of a recording whose saved words already belong to v3 cards."""

from datetime import datetime, timedelta, timezone

from prometheus_client import Counter

from config import historical_tier, listen_reconnect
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


def card_patch(card):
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
        # The ordinary pass writes no notes for a card it reads as covered.
        'summary_covers_through': None,
    }


def _owes_audio(row):
    """Audio the server still has to transcribe. Clearing the failure would drop that debt.

    The finalizer accepts "Go holds it all" only with a reconnect record and a close, which some recordings never got.
    A day after the end no listen session can still hold frames, so then the missing record proves nothing either way.
    A missing close needs the session's own lease: a silent recording can stay open long after its last words.
    """
    day_ago = datetime.now(timezone.utc) - timedelta(days=1)
    producer, end = listen_reconnect.producer(row), row.get('finished_at')
    lease = listen_reconnect.utc(producer.get('lease_expires_at'))
    if lease and lease < day_ago:
        row = {**row, 'record_audio_closed': True}
    elif isinstance(end, datetime) and end < day_ago and not producer:
        row = {**row, listen_reconnect.FIELD: {'version': 1, 'phase': 'ended'}}
    return _record_registration_required(row)


def can_release(row):
    # A summary cannot recover missing audio or replace a registration that the finalizer still owes.
    return bool(
        row.get('recording')
        and row.get('finalization_job_id')
        and row.get('claims')
        and eligible(row)
        and row.get('has_content')
        and row.get('finalization_status') == 'dead_letter'
        and not row.get('record_upload_failed')
        and not _owes_audio(row)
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


def _refused(tx, client, uid, rid, row):
    """Why this recording's failure must stay: another cause, another job, or a deletion."""
    if not can_release(row):
        return True
    job = client.collection(FINALIZATION_JOBS_COLLECTION).document(row['finalization_job_id'])
    job = job.get(transaction=tx).to_dict() or {}
    if (
        job.get('status') != 'dead_letter'
        or job.get('uid') != uid
        or job.get('conversation_id') != rid
        or job.get('finalization_revision') is None
        or job.get('finalization_revision') != row.get('finalization_revision')
        or job.get('last_failure_code') not in SUMMARY_RETRYABLE_FAILURE_CODES
    ):
        return True
    try:
        assert_batch_write_allowed(client, tx, uid, conversation_ids=[rid], live=True, allow_token_mint=False)
    except BatchPrivacyBlocked:
        return True
    return False


def _owes_notes(card):
    return (
        eligible(card)
        and card.get('v3_derived')
        and card.get('v3_process_failed')
        and card.get('v3_process_failure_reason') == 'transcription'
        and not card.get('v3_process_pending')
    )


def _changes(tx, ref, uid, row, now):
    """Return staged updates. The caller commits these with the claim, including in Retry All.

    One card can hold several failed recordings, and any one of them keeps it failed. They are released together:
    apart, each would wait for the others. A recording's failure is cleared only with all its cards at hand, because
    nothing looks for them afterwards.
    """
    client = get_firestore_client()
    if _refused(tx, client, uid, ref.id, row):
        return []
    hold = client.collection(legal_holds.LEGAL_HOLDS_COLLECTION).document(uid).get(transaction=tx)
    if (legal_holds.validate_legal_hold_snapshot(hold) or {}).get('active'):
        return []

    def load(ids):
        snaps = client.get_all([ref.parent.document(i) for i in sorted(ids)], transaction=tx) if ids else []
        return {snap.reference.id: snap.to_dict() or {} for snap in snaps}

    released, blocked, seen, owed, fresh = {ref.id: row}, set(), {ref.id}, {}, {ref.id: row}
    claimed = set()
    while fresh:
        ids = {c['conversation_id'] for r in fresh.values() for c in r.get('claims') or [] if c.get('conversation_id')}
        ids -= claimed
        claimed |= ids
        if len(claimed) > MAX_CARDS:
            return []
        cards = {cid: card for cid, card in load(ids).items() if _owes_notes(card)}
        owed.update(cards)
        linked = load({r for card in cards.values() for r in card.get('v3_recording_ids') or []} - seen)
        seen |= linked.keys()
        failed = {r: source for r, source in linked.items() if policy.transcription_failed(source)}
        fresh = {r: source for r, source in failed.items() if not _refused(tx, client, uid, r, source)}
        released.update(fresh)
        blocked |= {r for r, source in linked.items() if r not in fresh and (r in failed or not eligible(source))}

    tombstones = client.collection('users').document(uid).collection('deleted_conversations')
    marks = client.get_all([tombstones.document(cid) for cid in sorted(owed)], transaction=tx) if owed else []
    deleted = {snap.reference.id for snap in marks if snap.exists}
    writable = {
        cid: c for cid, c in owed.items() if cid not in deleted and not blocked & set(c.get('v3_recording_ids') or [])
    }
    if owed.keys() - deleted and not writable:
        return []  # A recording this can't release still holds every card.
    busy = [leases.lease_ref(client, uid, 'summary-' + cid) for cid in sorted(writable)]
    for snap in client.get_all(busy, transaction=tx) if busy else []:
        if ((snap.to_dict() or {}).get('until') or now) > now:
            return []  # Leave the whole recording retryable while another writer owns a card.
    done = {'finalization_status': 'completed', 'summary_retryable': False}
    return [(ref.parent.document(r), done) for r in released] + [
        (ref.parent.document(cid), card_patch(card)) for cid, card in writable.items()
    ]
