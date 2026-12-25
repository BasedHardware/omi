"""Serve authenticated Go batch handles without falling through to Python status stores."""

import time
from typing import Any

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from google.cloud.firestore_v1 import Client, DocumentReference, Transaction

from config.reliability_experiments import enabled as experiment
from utils.sync.admission_responses import privacy_blocked_response, sync_finalization_retrying
from utils.sync.poll_limit import with_custody_hold_poll_hint
from utils.sync.stage import collection_name
from database.firestore_retry import within

# Go admission uses an opaque handle in this namespace. Python and legacy
# handles keep their existing poll path, including when the Go cohort is empty.


def _go_status_ledger_row(job_id: str, uid: str) -> dict:
    from database._client import get_data_plane_firestore_client
    from google.cloud.firestore_v1 import transactional
    from google.cloud.firestore_v1.base_query import FieldFilter

    client = get_data_plane_firestore_client()
    user = client.collection('users').document(uid)
    query = (
        user.collection(collection_name('sync_content_ledger'))
        .where(filter=FieldFilter('job_id', '==', job_id))
        .limit(2)
    )

    @transactional
    def read(transaction: Transaction) -> dict[str, Any]:
        rows = query.get(transaction=transaction, **within(5.0))
        if len(rows) != 1:
            raise HTTPException(status_code=404, detail='Sync job not found')
        row = rows[0].to_dict() or {}
        if row.get('engine') == 'go' and row.get('status') != 'owner_cancelled':
            blocked = _go_poll_privacy_blocked(client, user, uid, row, transaction)
            if blocked:
                row.setdefault('batch_go', {})['privacy_blocked'] = True
        return row

    return read(client.transaction(read_only=True))


def _go_poll_privacy_blocked(
    client: Client, user: DocumentReference, uid: str, row: dict[str, Any], transaction: Transaction
) -> bool:
    from string import hexdigits

    from database.account_deletion_policy import account_deletion_blocks_access, normalize_account_deletion_status
    from database.batch_pipeline_privacy import privacy_owner_key

    batch_go = row.get('batch_go') or {}
    if batch_go.get('privacy_blocked'):
        return True

    # Python may revoke authority independently of the Go writer. Read the
    # authority at the same Firestore snapshot as the materialized result.
    def read(collection: str, key: str):
        return client.collection(collection).document(key).get(transaction=transaction, **within(5.0))

    marker = read('account_deletions', uid)
    marker_status = normalize_account_deletion_status(
        marker_exists=marker.exists, raw_status=(marker.to_dict() or {}).get('wipe_status')
    )
    if account_deletion_blocks_access(marker_status):
        return True
    authority = read('batch_pipeline_privacy', privacy_owner_key(uid)).to_dict() or {}
    epoch = read('batch_pipeline_privacy_global', 'epoch').to_dict() or {}
    token = authority.get('memo_token')
    if (
        type(authority.get('generation')) is not int
        or authority['generation'] != row.get('privacy_generation')
        or authority.get('memo_schema') != 1
        or not isinstance(token, str)
        or len(token) != 32
        or any(c not in hexdigits for c in token)
        or authority.get('blocked') is not False
        or authority.get('purging') is not False
        or authority.get('memo_blocked', False) is not False
        or epoch.get('frozen') is not False
    ):
        return True
    subjects = batch_go.get('status_subjects') or []
    return any(
        user.collection('deleted_conversations').document(cid).get(transaction=transaction, **within(5.0)).exists
        for cid in subjects
    )


def read_go_sync_job_status(job_id: str, uid: str, *, artifact_retry: bool) -> dict | JSONResponse:
    if len(job_id) > 128 or '/' in job_id:
        raise HTTPException(status_code=404, detail='Sync job not found')
    from utils.batch_pipeline import go_session
    from utils.batch_pipeline.go_engine import GoAdmissionUnavailable

    if go_session.is_handle(job_id):
        try:
            status = go_session.status(uid, job_id)
        except GoAdmissionUnavailable:
            raise sync_finalization_retrying() from None
        if status is None:
            raise HTTPException(status_code=404, detail='Sync job not found')
        return {key: value for key, value in status.items() if key != 'reopenable'}  # for intake only
    row = _go_status_ledger_row(job_id, uid)
    epoch = row.get('engine_epoch')
    if row.get('engine') != 'go' or type(epoch) is not int or epoch < 1 or row.get('job_id') != job_id:
        raise HTTPException(status_code=404, detail='Sync job not found')

    # The materialized view carries the same public fields as intake.py:285-499.
    # Erasure stamps its disposition on this row before any stale view can be served.
    batch_go = row.get('batch_go') or {}
    status = batch_go.get('status')
    cancelled = row.get('status') == 'owner_cancelled'
    if not cancelled and (batch_go.get('privacy_blocked') or (status and status.get('privacy_blocked'))):
        return privacy_blocked_response()
    if not status or not status.get('status'):
        raise sync_finalization_retrying()
    status = {**status, 'job_id': job_id}
    if cancelled:
        total = status['total_segments']
        status.update(
            status='failed',
            reason_code='owner_cancelled',
            result=None,
            poll_after_ms=0,
            processed_segments=0,
            successful_segments=0,
            failed_segments=total,
            errors=[],
        )
        status.pop('retry_after', None)
        status.pop('retry_at', None)

    result = status.get('result')
    if isinstance(result, dict) and 'frame_outcomes_v1' in result and not experiment('batch_frame_outcomes', uid):
        status['result'] = {key: value for key, value in result.items() if key != 'frame_outcomes_v1'}
    if status.get('retry_at') is not None:
        status['retry_after'] = max(0, int(status['retry_at']) - int(time.time()))
    if status.get('reason_code') == 'batch_artifact_missing' and not artifact_retry:
        status.update(status='processing', poll_after_ms=300000)
    return with_custody_hold_poll_hint(status)
