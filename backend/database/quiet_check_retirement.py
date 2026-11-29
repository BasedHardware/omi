"""Quiet-check identity and retirement, independent of finalization admission."""

import logging
import os
from datetime import datetime, timezone
from hashlib import sha256
from collections.abc import Mapping
from typing import Any, Literal

from google.cloud import firestore
from prometheus_client import Counter

from config.refactor_modes import planned_cohort
from database._client import get_firestore_client
from utils.metric_collectors import reuse_or_create
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

QuietOutcome = Literal['content', 'empty']

# SCA-5312 ramp readback. One increment per committed transition of a quiet
# check into ``quiet_done``, counted by whichever write wins that transition
# and only when its caller names the outcome. Labels are closed sets; never a
# uid, digest or bucket. Reload-safe: isolated tests load this module fresh.
LIFECYCLE_V2_QUIET_OUTCOMES = reuse_or_create(
    Counter,
    'omi_lifecycle_v2_quiet_outcomes_total',
    'Committed terminal quiet-check decisions by planned lifecycle-v2 arm, outcome and reader',
    ['arm', 'outcome', 'reader'],
)
LIFECYCLE_V2_PLANNED_PERCENT = 1.0  # First ramp step; arms exist while the mode is shadow/0%.
QUIET_OUTCOME_READERS = frozenset(
    {'backend', 'backend-sync', 'backend-sync-backfill', 'backend-integration', 'backend-listen', 'pusher'}
)


def record_quiet_outcome(uid: str, outcome: QuietOutcome) -> None:
    """Count one committed transition into ``quiet_done``. Telemetry cannot alter admission.

    Call only after the transaction that took the transition has committed.
    """
    try:
        # Cloud Run names itself in K_SERVICE; GKE listen/pusher in DD_SERVICE.
        service = (os.environ.get('K_SERVICE') or os.environ.get('DD_SERVICE') or '').strip()
        LIFECYCLE_V2_QUIET_OUTCOMES.labels(
            arm=(
                'cohort'
                if planned_cohort('LIFECYCLE_V2_MODE', uid, planned_percent=LIFECYCLE_V2_PLANNED_PERCENT)
                else 'control'
            ),
            outcome='empty' if outcome == 'empty' else 'content',
            reader=service if service in QUIET_OUTCOME_READERS else 'other',
        ).inc()
    except Exception:
        pass


def quiet_check_id(uid: str, conversation_id: str) -> str:
    return 'quiet-' + sha256(f'{uid}\0{conversation_id}'.encode()).hexdigest()


def _retire(transaction: Any, ref: Any, *, failure_code: str | None = None) -> None:
    updates: dict[str, Any] = {
        'status': 'quiet_done',
        'reconcile_after_at': firestore.DELETE_FIELD,
        'updated_at': datetime.now(timezone.utc),
    }
    if failure_code is not None:
        updates['last_failure_code'] = failure_code
    transaction.update(ref, updates)


def _record_deferred_retirement(operation: str) -> None:
    try:
        record_fallback(
            component='conversation_finalization',
            from_mode='inline',
            to_mode='durable_queued',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )
    except Exception:
        # Telemetry is never allowed to change the committed owner result.
        logger.warning('event=quiet_check_retirement outcome=telemetry_failed')
    logger.exception('event=quiet_check_retirement outcome=deferred operation=%s', operation)


def restore_quiet_check_in_transaction(
    transaction: Any, client: Any, uid: str, conversation_id: str, conversation: dict[str, Any]
) -> None:
    """Restore existing custody atomically with a processing-to-live rollback.

    The caller has read the owner and supplies its proposed live state.
    Only a previously owed quiet job is restored; indexed replay picks it up
    immediately and a new generation fences deliveries from before admission.
    """
    if (
        conversation.get('status') != 'in_progress'
        or conversation.get('source') not in {'omi', 'phone'}
        or any(
            conversation.get(key)
            for key in ('deleted', 'discarded', 'is_locked', 'sync_merged_into', 'finalization_job_id')
        )
    ):
        return
    ref = client.collection('conversation_finalization_jobs').document(quiet_check_id(uid, conversation_id))
    job = ref.get(transaction=transaction).to_dict() or {}
    if job.get('kind') != 'listen_quiet_check':
        return
    now = datetime.now(timezone.utc)
    transaction.update(
        ref,
        {
            'status': 'waiting_quiet',
            'dispatch_generation': int(job.get('dispatch_generation') or 0) + 1,
            'due_at': now,
            'reconcile_after_at': now,
            'updated_at': now,
        },
    )


def stop_quiet_check(
    job_id: str,
    generation: int,
    *,
    failure_code: str | None = None,
    firestore_client: Any = None,
    quiet_outcome: QuietOutcome | None = None,
) -> bool:
    """A delivered worker may retire only its own generation.

    Returns whether this call committed the transition into ``quiet_done``.
    False means the generation fence failed (a successor already owns the
    check), the job is not a quiet check, or it was already retired (for
    example by a concurrent worker's empty deletion), so the caller did not
    take the terminal transition. The write itself is unchanged.

    ``quiet_outcome`` names a terminal decision for the outcomes counter; it
    is counted once, after commit, and only when this call took the transition.
    """
    client = firestore_client if firestore_client is not None else get_firestore_client()
    ref = client.collection('conversation_finalization_jobs').document(job_id)

    @firestore.transactional
    def stop(transaction: Any) -> tuple[bool, Any]:
        job = ref.get(transaction=transaction).to_dict() or {}
        if job.get('kind') == 'listen_quiet_check' and job.get('dispatch_generation') == generation:
            transitioned = job.get('status') != 'quiet_done'
            _retire(transaction, ref, failure_code=failure_code)
            return transitioned, job.get('uid')
        return False, None

    # The callable reruns on contention; only the committed attempt's result returns.
    transitioned, uid = stop(client.transaction())
    if transitioned and quiet_outcome is not None and isinstance(uid, str):
        record_quiet_outcome(uid, quiet_outcome)
    return bool(transitioned)


def stop_quiet_check_for_conversation(
    uid: str, conversation_id: str, *, firestore_client: Any = None, quiet_outcome: QuietOutcome | None = None
) -> bool:
    """Retire immediately after a lifecycle commit, fenced against a live reopen.

    Read the latest job and conversation together: an old post-commit cleanup
    must not cancel a successor armed after a concurrent reopen. Missing jobs
    are never created. A missing/merged/hidden/non-live owner owes no quiet wake.

    ``quiet_outcome`` is passed only by lifecycle commits that are a quiet
    check's terminal decision (its SERVER_RECOVERY admission or empty
    deletion). It is counted once, after commit, only when this retirement
    moved the check out of a non-``quiet_done`` status.
    """
    try:
        client = firestore_client if firestore_client is not None else get_firestore_client()
        ref = client.collection('conversation_finalization_jobs').document(quiet_check_id(uid, conversation_id))
        # Most completed sync rows never owned a quiet check. Avoid a transaction
        # for them; the authoritative reads below still fence every actual retirement.
        if (ref.get().to_dict() or {}).get('kind') != 'listen_quiet_check':
            return False

        @firestore.transactional
        def stop(transaction: Any) -> tuple[bool, bool]:
            job = ref.get(transaction=transaction).to_dict() or {}
            if job.get('kind') != 'listen_quiet_check':
                return False, False
            if job.get('status') == 'quiet_done' and 'reconcile_after_at' not in job:
                return False, False
            row_ref = client.collection('users').document(uid).collection('conversations').document(conversation_id)
            row = row_ref.get(transaction=transaction).to_dict() or {}
            if row.get('status') == 'in_progress' and not any(
                row.get(key) for key in ('deleted', 'discarded', 'sync_merged_into', 'finalization_job_id')
            ):
                return False, False
            _retire(transaction, ref)
            return True, job.get('status') != 'quiet_done'

        # The callable reruns on contention; only the committed attempt's result returns.
        retired, transitioned = stop(client.transaction())
        if transitioned and quiet_outcome is not None:
            record_quiet_outcome(uid, quiet_outcome)
        return retired
    except Exception:
        # Cleanup must not invalidate an already-committed owner transition.
        # Keep the durable index for the independent quiet replay backstop.
        _record_deferred_retirement('stop_quiet_check_for_conversation')
        return False


# Intent statuses that admit nothing; request_finalization routes them to noop.
NOOP_INTENT_STATUSES = frozenset({'missing', 'no_content', 'deferred', 'completed', 'dead_letter'})


def intent_admitted(intent: Mapping[str, Any]) -> bool:
    return intent.get('job_id') is not None and intent.get('status') not in NOOP_INTENT_STATUSES


def retire_quiet_check_after_intent(
    uid: str,
    conversation_id: str,
    intent: Mapping[str, Any],
    *,
    quiet_outcome: QuietOutcome | None = None,
    firestore_client: Any = None,
) -> None:
    """Post-commit quiet retirement; only an admitted intent may count ``quiet_outcome``."""
    stop_quiet_check_for_conversation(
        uid,
        conversation_id,
        firestore_client=firestore_client,
        quiet_outcome=quiet_outcome if intent_admitted(intent) else None,
    )


def stop_quiet_checks_for_job(job_id: str, *, firestore_client: Any = None) -> None:
    """Converge quiet debt when a terminal worker knows only its outbox ID."""
    try:
        client = firestore_client if firestore_client is not None else get_firestore_client()
        job = client.collection('conversation_finalization_jobs').document(job_id).get().to_dict() or {}
        uid = job.get('uid')
        if not isinstance(uid, str) or not uid:
            return
        conversation_id = job.get('conversation_id')
        conversation_ids = [conversation_id] if isinstance(conversation_id, str) else []
        if job.get('kind') == 'conversation_merge' and isinstance(job.get('conversation_ids'), list):
            conversation_ids = job['conversation_ids']
        for cid in conversation_ids:
            if isinstance(cid, str) and cid:
                stop_quiet_check_for_conversation(uid, cid, firestore_client=client)
    except Exception:
        # Cleanup must not invalidate an already-committed owner transition.
        # Keep the durable index for the independent quiet replay backstop.
        _record_deferred_retirement('stop_quiet_checks_for_job')


def stop_quiet_checks_for_account(uid: str, *, firestore_client: Any = None, page_size: int = 450) -> None:
    """Retire global quiet jobs after recursive account erasure, in bounded pages.

    The existing UID single-field index suffices. Filter kind locally so normal
    finalization jobs keep their own retention/ownership policy. Latest-owner
    transactions still protect a concurrently reopened conversation.
    """
    try:
        client = firestore_client if firestore_client is not None else get_firestore_client()
        query = (
            client.collection('conversation_finalization_jobs')
            .where('uid', '==', uid)
            .select(['kind', 'conversation_id'])
            .limit(max(1, min(450, page_size)))
        )
        cursor = None
        while True:
            page = list((query.start_after(cursor) if cursor is not None else query).stream())
            if not page:
                return
            for snapshot in page:
                row = snapshot.to_dict() or {}
                cid = row.get('conversation_id')
                if row.get('kind') == 'listen_quiet_check' and isinstance(cid, str) and cid:
                    stop_quiet_check_for_conversation(uid, cid, firestore_client=client)
            cursor = page[-1]
    except Exception:
        # Cleanup must not invalidate an already-committed owner transition.
        # Keep the durable index for the independent quiet replay backstop.
        _record_deferred_retirement('stop_quiet_checks_for_account')
