"""Classify a sealed merge for review. Only the job changes."""

from datetime import timedelta

from google.cloud import firestore
from prometheus_client import Counter

from database import archive_links
from database.conversation_finalization_schema import (
    MERGE_CLEANUP_OWED_AT as SINCE,
    MERGE_OWNER_DELETED_AT as DELETED,
    MERGE_RESULT_MISSING_AT as MISSING,
)

OWED = 'cleanup_owed'
INTERVAL = timedelta(hours=6)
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
        marker = mark.to_dict() or {}
        moved = marker.get('sync_merged_into')
        if mark.exists and not moved:
            if marker.get('kept_by_merge'):
                return 'uncertain', None
            return 'deleted', target
        if data.get('status') == 'merging':
            return 'merging', target
        link = data.get('sync_merged_into')
        if moved and link and moved != link:
            return 'uncertain', None
        if link or moved:
            target = link or moved
        elif row.exists:
            live = data.get('status') == 'completed' and not data.get('deleted') and not data.get('is_locked')
            return ('live' if live else 'uncertain'), target
        else:
            try:
                target = archive_links.manual_target(client, uid, target, tx, sure=True)
            except archive_links.UnresolvedRedirect:
                return 'uncertain', None
            if not target:
                return 'missing', None
    return 'uncertain', None


def reserve(client, tx, ref, job, now, reason):
    """The first transition alone authorizes a notice. Keep the phase for older archive readers."""
    first = job['status'] != OWED
    state, result = destination(client, tx, job['uid'], job['merge_target_id'])
    since = job.get(SINCE, now)
    patch = dict(
        status=OWED,
        phase='source_cleanup',
        cleanup_reason=reason if reason in REASONS else 'error',
        lease_epoch=job['lease_epoch'] + int(first),
        updated_at=now,
        reconcile_after_at=firestore.DELETE_FIELD if state == 'deleted' else now + INTERVAL,
        **{SINCE: since}
    )
    patch['cleanup_result'] = state
    if state == 'deleted':
        patch[DELETED] = job.get(DELETED, now)
    if state == 'missing':
        patch[MISSING] = job.get(MISSING, now)
    elif MISSING in job:
        patch[MISSING] = firestore.DELETE_FIELD
    tx.update(ref, patch)
    return job | patch | dict(job_id=ref.id, recovery=OWED, first_review=first, result_id=result)
