"""Project finalization state for the authenticated conversation status route."""

from typing import Any

from database import conversation_finalization_jobs as jobs_db
from models.finalization_owner import CUSTODY_FIELD, completed_go_handback


def project(uid: str, conversation_id: str, conversation: dict[str, Any] | None) -> dict[str, Any] | None:
    """Return the authoritative, privacy-safe state for this conversation's job."""
    if not conversation:
        return None
    custody = conversation.get(CUSTODY_FIELD)
    engine = conversation.get('finalization_engine')
    job_id = conversation.get('finalization_job_id')
    if (
        'finalization_job_id' not in conversation
        and engine == 'go'
        and conversation.get('status') == 'completed'
        and conversation.get('finalization_status') == 'dead_letter'
        and isinstance(custody, dict)
        and custody.get('status') == 'dead_letter'
        and custody.get('terminal_outcome') == 'failure'
        and custody.get('last_failure_code') == 'conversation_unreadable'
    ):
        revision = conversation.get('finalization_revision')
        if type(revision) is int and revision > 0:
            job_id = jobs_db.derive_job_id(uid, conversation_id, revision)
    if not isinstance(job_id, str) or not job_id:
        return None
    folded = (
        isinstance(custody, dict) and custody.get('generation') == 'conversation_v1' and custody.get('job_id') == job_id
    )
    if engine == 'go' and isinstance(custody, dict):
        job = custody if folded else None
    elif engine == 'python' and isinstance(custody, dict) and folded:
        job = completed_go_handback(uid, conversation_id, conversation)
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
