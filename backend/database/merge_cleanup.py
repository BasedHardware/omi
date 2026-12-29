"""Finish a sealed merge separately from its remaining source work.

Only the leased fifth delivery (or its expiry) can enter this state. The
finalization replay clock drives one attempt per day, even across rollback.
"""

from datetime import datetime, timedelta, timezone
from typing import Any

from google.cloud import firestore
from prometheus_client import Counter

from database import archive_links
from database.account_deletion_policy import account_deletion_marker_blocks_access
from database.conversation_finalization_schema import FINALIZATION_HISTORY_TTL
from models.finalization_owner import python_owns_finalization
from utils.conversations import terminal_settled
from utils.conversations.terminal_relevance import stamp_terminal_decision
from utils.observability.queue_flow_transaction import stage_queue_rows, track_queue_transaction

OWED = 'cleanup_owed'
DELETED = 'merge_owner_deleted_at'
SINCE = 'merge_cleanup_owed_at'
INTERVAL = timedelta(days=1)
MAX_RESULTS = 16
REASONS = ('error', 'refused_listing', 'refused_claims', 'refused_destination', 'refused_merge')
OUTCOMES = Counter('omi_sync_merge_cleanup_total', 'Sealed merge work by outcome', ['reason'])


def destination(client, tx, uid, target):
    """Only this owner's rows, marks and completed transfers can establish a successor."""
    user = client.collection('users').document(uid)
    seen = set()
    for _ in range(MAX_RESULTS):
        if not isinstance(target, str) or not target or '/' in target or target in seen:
            return 'uncertain', None
        seen.add(target)
        row = user.collection('conversations').document(target).get(transaction=tx)
        mark = user.collection('deleted_conversations').document(target).get(transaction=tx)
        data = row.to_dict() or {}
        moved = (mark.to_dict() or {}).get('sync_merged_into')
        if mark.exists and not moved:
            return 'deleted', target
        if data.get('status') == 'merging':
            return 'merging', target
        link = data.get('sync_merged_into')
        if moved and link and moved != link:
            return 'uncertain', None
        if link or moved:
            target = link or moved
        elif row.exists:
            return ('live' if data.get('status') == 'completed' and not data.get('deleted') else 'uncertain'), target
        else:
            try:
                target = archive_links.manual_target(client, uid, target, tx, sure=True)
            except archive_links.UnresolvedRedirect:
                return 'uncertain', None
            if not target:
                return 'missing', None
    return 'uncertain', None


def _release(row, uid, target, now):
    if row.get('status') == 'merging':
        terminal = {**row, 'status': 'completed'}
        stamp_terminal_decision(terminal, path='lifecycle_terminal')
        patch: dict[str, Any] = dict(
            status='completed',
            merge_job_id=firestore.DELETE_FIELD,
            relevance_decision=terminal['relevance_decision'],
            **terminal_settled.settle(row, now=now, enabled=terminal_settled.serving(uid))
        )
    else:
        # Another lifecycle writer has already chosen the status. Undo only our own seal.
        patch = {'merge_job_id': firestore.DELETE_FIELD}
    if row.get('transcript_corrections_moved_to') == target:
        patch.update(
            transcript_corrections_moved_to=firestore.DELETE_FIELD, record_audio_removal_pending=firestore.DELETE_FIELD
        )
    if row.get('dream_duplicate_of') == target:
        patch.update(dream_duplicate=firestore.DELETE_FIELD, dream_duplicate_of=firestore.DELETE_FIELD)
    return patch


def reserve(tx, ref, job, now, reason):
    """Make a crash before the atomic return visible. Old workers cannot claim this status."""
    patch = dict(
        status=OWED,
        phase='source_review',
        cleanup_reason=reason if reason in REASONS else 'error',
        lease_epoch=job['lease_epoch'] + 1,
        updated_at=now,
        reconcile_after_at=now + INTERVAL,
        **{SINCE: job.get(SINCE, now)}
    )
    tx.update(ref, patch)
    return job | patch | dict(job_id=ref.id, recovery=OWED)


def _moved_edits(user, tx, uid, source, result):
    """Leave edits and their Undo journals on the result. Never replay them on a later merge of this source."""
    from database import review_store

    overlays = user.collection('transcript_corrections')
    original = overlays.document(source)

    def changes(ref):
        data = review_store.require_doc(uid, ref.get(transaction=tx).to_dict())
        return {entry['change_id'] for entry in data['source']}

    if not changes(original) <= changes(overlays.document(result)):
        raise review_store.ReviewConflict('merge edit transfer is incomplete')
    return original, review_store.encode_doc(uid, {'source': []})


def end(client, job):
    """Recheck ownership and the last result together. A return neither hides nor erases any source."""
    from database import conversation_merge_jobs as jobs

    ref = client.collection(jobs.COLLECTION).document(job['job_id'])

    @track_queue_transaction(firestore.transactional)
    def commit(tx) -> dict[str, Any] | None:
        current = ref.get(transaction=tx).to_dict() or {}
        if (
            current.get('kind') != jobs.KIND
            or current.get('status') != OWED
            or current.get('phase') != 'source_review'
            or current.get(DELETED)
            or any(
                current.get(key) != job[key] for key in ('uid', 'lease_epoch', 'merge_target_id', 'conversation_ids')
            )
        ):
            return None
        uid, target = current['uid'], current['merge_target_id']
        deleting = client.collection('account_deletions').document(uid).get(transaction=tx)
        if account_deletion_marker_blocks_access(
            marker_exists=deleting.exists, raw_status=(deleting.to_dict() or {}).get('wipe_status')
        ):
            return None
        state, result = destination(client, tx, uid, target)
        now = datetime.now(timezone.utc)
        if state not in ('live', 'missing'):
            if state == 'deleted':
                tx.update(ref, {DELETED: current[SINCE], 'reconcile_after_at': firestore.DELETE_FIELD})
            return dict(status=OWED, result_state=state)
        user = client.collection('users').document(uid)
        changes, overlays = [], []
        changed = 0
        for cid in current['conversation_ids']:
            source = user.collection('conversations').document(cid)
            snapshot = source.get(transaction=tx)
            row = snapshot.to_dict() or {}
            if not snapshot.exists or row.get('deleted'):
                continue
            if row.get('merge_job_id') != ref.id or not python_owns_finalization(row):
                changed += 1
                continue
            if user.collection('deleted_conversations').document(cid).get(transaction=tx).exists:
                continue
            patch = _release(row, uid, target, now)
            if row.get('transcript_corrections_moved_to') != target:
                changed += 1
            elif result and row.get('has_transcript_corrections'):
                overlays.append(_moved_edits(user, tx, uid, cid, result))
                patch.update(
                    has_transcript_corrections=firestore.DELETE_FIELD,
                    has_user_transcript_corrections=firestore.DELETE_FIELD,
                    transcript_correction_overlay=firestore.DELETE_FIELD,
                )
            changes.append((source, patch))
        for source, patch in changes:
            tx.update(source, patch)
        for overlay, empty in overlays:
            tx.set(overlay, empty)
        status = 'completed' if result else 'dead_letter'
        stage_queue_rows(tx, 'conversation_finalization', 'done', accepted_at=current.get('created_at'))
        # No earlier job may reclaim a returned source. A missing result proves no successful merge.
        terminal = dict(
            status=status,
            phase='sources_returned' if result else 'rolled_back',
            updated_at=now,
            expires_at=now + FINALIZATION_HISTORY_TTL,
            reconcile_after_at=firestore.DELETE_FIELD,
            **{SINCE: firestore.DELETE_FIELD}
        )
        if not result:
            terminal['failure_code'] = 'merge_target_unproven'
        tx.update(ref, terminal)
        return dict(status=status, result_state=state, result_id=result, returned=len(changes), changed=changed)

    outcome = commit(client.transaction())
    if outcome:
        OUTCOMES.labels(outcome['result_state']).inc()
        if 'returned' in outcome:
            OUTCOMES.labels(job['cleanup_reason']).inc()
            OUTCOMES.labels('binding_changed').inc(outcome['changed'])
            if outcome['result_id'] and outcome['returned']:
                OUTCOMES.labels('visible_merges').inc()
                OUTCOMES.labels('visible_sources').inc(outcome['returned'])
    return outcome
