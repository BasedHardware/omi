"""Project finalization state for the authenticated conversation status route."""

from typing import Any

from database import conversation_finalization_jobs as jobs_db
from database import conversations as conversations_db
from models.finalization_owner import CUSTODY_FIELD


def get_finalization_status(uid: str, conversation_id: str) -> dict[str, Any] | None:
    """Return the authoritative, privacy-safe state for this conversation's job."""
    conversation = conversations_db.get_conversation(uid, conversation_id)
    if not conversation:
        return None
    job_id = conversation.get('finalization_job_id')
    if not isinstance(job_id, str) or not job_id:
        return None
    custody = conversation.get(CUSTODY_FIELD)
    engine = conversation.get('finalization_engine')
    folded = (
        isinstance(custody, dict) and custody.get('generation') == 'conversation_v1' and custody.get('job_id') == job_id
    )
    if engine == 'go' and isinstance(custody, dict):
        job = custody if folded else None
    elif engine == 'python' and folded:
        # Completed handback leaves the public pointer bound to the settled
        # Go receipt. The standalone Python job was never created.
        revision = conversation.get('finalization_revision')
        epoch = conversation.get('finalization_owner_epoch')
        prior_epoch = custody.get('finalization_owner_epoch')
        handed_back = custody.get('handed_back_sync_revision')
        if (
            custody.get('finalization_engine') != 'go'
            or custody.get('processing_trigger') != 'sync_update'
            or custody.get('status') != 'completed'
            or custody.get('fanout_status') != 'completed'
            or type(handed_back) is not int
            or handed_back <= 0
            or handed_back != custody.get('go_fanout_sync_revision')
            or type(revision) is not int
            or revision <= 0
            or revision != custody.get('finalization_revision')
            or type(epoch) is not int
            or type(prior_epoch) is not int
            or prior_epoch <= 0
            or epoch != prior_epoch + 1
        ):
            return None
        job = custody
    else:
        job = jobs_db.get_finalization_job(job_id)
    if not job or job.get('uid') != uid or job.get('conversation_id') != conversation_id:
        return None
    fallback = False
    if engine == 'go':
        from utils.conversations import workerd_finalization_status

        epoch = conversation.get('finalization_owner_epoch')
        revision = conversation.get('finalization_revision')
        if (
            type(epoch) is not int
            or epoch <= 0
            or type(revision) is not int
            or revision <= 0
            or job.get('finalization_engine') != 'go'
            or job.get('finalization_owner_epoch') != epoch
            or job.get('finalization_revision') != revision
            or job.get('processing_trigger') != 'sync_update'
        ):
            return None
        try:
            projection = workerd_finalization_status.read_status(uid, conversation_id, job_id, revision)
        except workerd_finalization_status.StatusUnavailable:
            projection = None
        if projection is not None:
            job = {
                **job,
                'status': projection['status'],
                'attempt_count': projection['attempt_count'],
                'terminal_outcome': projection['terminal_outcome'],
            }
        else:
            fallback = True

    status = str(job.get('status') or 'unknown')
    terminal_outcome = str(job.get('terminal_outcome') or 'unknown')
    if terminal_outcome not in {'success', 'failure', 'stale'}:
        terminal_outcome = 'unknown'
    fanout_status = str(job.get('fanout_status') or 'unknown')
    if fanout_status not in {'pending', 'leased', 'completed', 'fenced'}:
        fanout_status = 'unknown'
    return {
        'job_id': job_id,
        'status': status,
        'terminal': status in jobs_db.TERMINAL_JOB_STATUSES,
        # A queued job may be safely replayed by the reconciler; a leased job
        # is actively owned until its fenced lease expires.
        'retryable': fallback or status == 'queued',
        'attempt_count': int(job.get('attempt_count') or 0),
        'task_retry_count': int(job.get('task_retry_count') or 0),
        'meeting_treatment_eligible': bool(job.get('meeting_treatment_eligible', False)),
        'terminal_outcome': terminal_outcome,
        'fanout_status': fanout_status,
    }
