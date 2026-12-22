"""When sync speech may stop waiting on an open capture.

Something can still finish an open row only while it holds a recording lease or a
finalization job. A Conversations v3 recording is never a card and never owes a
summary: it is the builder's input, so nothing waits for it to finish. Any other
abandoned row is offered to the ordinary SERVER_RECOVERY admission, and parked
recoverably when that refuses.
"""

import logging
from datetime import datetime, timedelta, timezone

from database import conversation_finalization_jobs as jobs_db
from database import conversations as conversations_db
from database._client import get_firestore_client
from utils.conversations import lifecycle
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.conversations.v3 import policy as v3_policy
from utils.conversations.v3 import triggers as v3_triggers
from utils.enrichment import age_gate
from utils.observability.delivery import sync_defer, sync_result
from utils.sync import bridge_pending

logger = logging.getLogger(__name__)


def finishing(uid: str, conversation_id: str, row: dict | None = None) -> bool:
    """True while this open capture is still recording or being finalized."""
    row = row or conversations_db.get_conversation(uid, conversation_id) or {}
    if row.get('status') == 'processing' and row.get('finalization_job_id'):
        return True
    now = datetime.now(timezone.utc)
    sessions = get_firestore_client().collection('users').document(uid).collection('recording_sessions')
    lease = jobs_db.recording_session_lease_expiry(None, sessions, uid, conversation_id, row, now)
    if lease is not None and lease > now:
        return True
    if v3_policy.flag(row, 'recording'):
        return False  # Recovery refuses a recording by design; only its socket ends it.
    try:
        intent = lifecycle.request_finalization(
            uid,
            conversation_id,
            has_byok_keys=False,
            trigger=ProcessingTrigger.SERVER_RECOVERY,
            require_cloud_tasks=True,
            recovery_cutoff=now - timedelta(seconds=bridge_pending.MAX_WAIT_SECONDS),
            require_expired_recording_lease=True,
        )
    except Exception as error:  # noqa: BLE001 - an unknown outcome waits one more window
        logger.warning('event=capture_deadline outcome=error exception_type=%s', type(error).__name__)
        return True
    status = intent.get('status')
    logger.info('event=capture_deadline outcome=%s', status)
    return (bool(intent.get('job_id')) and status != 'dead_letter') or status == 'refused_not_stale'


def wait(uid: str, conversation_id: str, row: dict, context: dict | None):
    """Settle what the live finalizer of an open row will never do for sync speech."""
    if row.get('status') == 'in_progress' and v3_policy.flag(row, 'recording'):
        v3_triggers.changed(uid, conversation_id, source='finalize')
        if context is not None:
            context['hold_skipped'] = True  # Settled: a recording owes no summary.
        return sync_result('no_op')
    now = bridge_pending.current_time()
    since = (context or {}).get('deferred_since')
    reason = 'open_live_target'
    if isinstance(since, (int, float)) and now - since >= bridge_pending.MAX_WAIT_SECONDS:
        if not finishing(uid, conversation_id, row):
            reason = age_gate.UNCLOSABLE
    if context is not None:
        context['defer_until'] = now + bridge_pending.MAX_WAIT_SECONDS
    return sync_defer(context, reason)
