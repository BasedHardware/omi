"""Durable quiet checks, separate from processing ownership in the finalization outbox.

A check never changes conversation status or finalization revision. The normal
SERVER_RECOVERY transaction is the only processing admission boundary.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any

from database.quiet_check_retirement import quiet_done_fields, stage_quiet_retirement
from utils.observability.queue_flow_transaction import stage_queue_rows, track_queue_transaction
from google.api_core.exceptions import Cancelled, ServiceUnavailable
from google.cloud import firestore
from prometheus_client import Counter

from database.account_deletion_policy import account_deletion_marker_blocks_access
from database.firestore_transaction_retry import transaction_with_safe_rollback
from database.conversation_epoch import EpochWriter, bump_conversation_epochs
from database.quiet_check_retirement import (
    QUIET_SOURCES as QUIET_SOURCES,
    quiet_check_id,
    stop_quiet_check as stop_quiet_check,
    stop_quiet_check_for_conversation,
)
from database._client import get_firestore_client
from database import (
    conversation_finalization_jobs as jobs_db,
    mobile_batch_guard,
    mobile_late_marker,
    mobile_late_metrics,
)
from database.go_conversation_purge import GO_SESSION_BINDING
from models.conversation_continuity import continuation_timeout
from config.capture_retention import RETAINED_AT
from config.refactor_modes import serving_for, quiet_empty_exit_enabled
from config.server_batch import owned, proven_empty
from config import listen_reconnect
from models.finalization_owner import REFUSAL as FINALIZATION_OWNER_REFUSAL, python_owns_finalization
from utils.conversations.lifecycle_clocks import speech_clock

QUIET_CHECK_KIND = 'listen_quiet_check'
QUIET_CHECK_STATUS = 'waiting_quiet'
# Workers accept desktop rows; job creation stays gated until every quiet-check
# worker serves that acceptance. The arming change adds desktop here with the listeners.
ARM_QUIET_SOURCES = frozenset({'omi', 'phone'})

ARM_OUTCOMES = Counter('listen_quiet_check_arm_total', 'Quiet-check arm attempts by durable outcome', ['outcome'])
ARM_METRICS = {
    'created': ARM_OUTCOMES.labels(outcome='created'),
    'rearmed': ARM_OUTCOMES.labels(outcome='rearmed'),
    'reused': ARM_OUTCOMES.labels(outcome='reused'),
    'refused': ARM_OUTCOMES.labels(outcome='refused'),
}

EMPTY_OUTCOMES = Counter(
    'listen_quiet_check_empty_exit_total', 'Would-be empty exits, including dark observations', ['disposition', 'mode']
)
MOBILE_REVIEW_DISPOSITIONS = ('mobile_archive_review', 'mobile_pending_review')

# Seed both rare series so a first event can be measured from zero.
for _review in MOBILE_REVIEW_DISPOSITIONS:
    EMPTY_OUTCOMES.labels(disposition=_review, mode='serve')


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _client(firestore_client: Any) -> Any:
    return firestore_client if firestore_client is not None else get_firestore_client()


def quiet_timeout(value: Any) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return max(1.0, min(float(value), 14400.0))
    return 120.0


def quiet_deadline(conversation: dict[str, Any], timeout: Any = 120, *, uid: str = '') -> datetime | None:
    finish = speech_clock(uid, conversation)
    if not isinstance(finish, datetime):
        return None
    finish = finish if finish.tzinfo else finish.replace(tzinfo=timezone.utc)
    due = listen_reconnect.deadline(
        conversation, finish + timedelta(seconds=continuation_timeout(conversation, quiet_timeout(timeout))), now=_now()
    )

    until = conversation.get('mobile_batch_wait_until')
    if isinstance(until, datetime) and not conversation.get('has_content') and not conversation.get('photos'):
        return max(due, until)
    return due


def arm_quiet_check(
    uid: str,
    conversation_id: str,
    timeout: float,
    *,
    requires_byok: bool = False,
    mobile_preview: bool = False,
    firestore_client: Any = None,
) -> dict[str, Any] | None:
    """Create one check per conversation, or move its wake earlier on disconnect.

    Arming at session setup also covers a process killed before teardown. An
    empty row can own a check while its recording lease is live; only content
    can subsequently pass SERVER_RECOVERY admission.
    """
    client = _client(firestore_client)
    row_ref = client.collection('users').document(uid).collection('conversations').document(conversation_id)
    job_id = quiet_check_id(uid, conversation_id)
    job_ref = client.collection(jobs_db.FINALIZATION_JOBS_COLLECTION).document(job_id)

    @track_queue_transaction(firestore.transactional)
    def arm(transaction: Any) -> dict[str, Any] | None:
        row = row_ref.get(transaction=transaction).to_dict() or {}
        job = job_ref.get(transaction=transaction).to_dict() or {}
        if RETAINED_AT in row or not python_owns_finalization(row):
            return None
        if row.get('source') not in ARM_QUIET_SOURCES or row.get('status') != 'in_progress':
            return None
        if any(
            row.get(key) for key in ('deleted', 'discarded', 'sync_merged_into', 'is_locked', 'finalization_job_id')
        ):
            return None
        marker = client.collection('account_deletions').document(uid).get(transaction=transaction)
        if account_deletion_marker_blocks_access(
            marker_exists=marker.exists, raw_status=(marker.to_dict() or {}).get('wipe_status')
        ):
            return None
        # A mobile journal can arrive after Finish. Use the existing durable wake
        # and the same hour the sync route allows a fresh recording to bind.
        preview_patch = {}
        if mobile_preview and not row.get('has_content'):
            preview_patch = {'mobile_batch_wait_until': _now() + timedelta(hours=1)}
        deadline = quiet_deadline(row | preview_patch, timeout, uid=uid)
        if deadline is None:
            return None
        requires_keys = bool(requires_byok or row.get('listen_finalization_requires_byok'))
        now = _now()
        # The conversation outlives quiet-job history. A sweep may resume a
        # parked empty capture only once its lease can be evaluated again.
        parked = row.get('closed_batch_lease_review_at') is not None
        if (
            parked
            and not preview_patch
            and not row.get('has_content')
            and not row.get(GO_SESSION_BINDING)
            and mobile_batch_guard.needs_review(transaction, row_ref, row)
        ):
            return None
        if (
            parked
            and jobs_db.recovery_admission_refusal(uid, row, now) == jobs_db.CLOSED_BATCH_EMPTY
            and jobs_db.recording_session_lease_expiry(
                transaction, row_ref.parent.parent.collection('recording_sessions'), uid, conversation_id, row, now
            )
            is None
        ):
            return None
        due = max(now, deadline)
        existing_due = job.get('due_at')
        if job.get('status') == QUIET_CHECK_STATUS and isinstance(existing_due, datetime) and existing_due <= due:
            if (
                preview_patch
                or job.get('quiet_timeout_seconds') != quiet_timeout(timeout)
                or row.get('listen_finalization_requires_byok') != requires_keys
            ):
                transaction.update(
                    row_ref,
                    {
                        **preview_patch,
                        'listen_quiet_timeout_seconds': quiet_timeout(timeout),
                        'listen_finalization_requires_byok': requires_keys,
                    },
                )
                transaction.update(job_ref, {'quiet_timeout_seconds': quiet_timeout(timeout)})
            return job | {'job_id': job_id, 'quiet_timeout_seconds': quiet_timeout(timeout), '_arm_outcome': 'reused'}
        generation = int(job.get('dispatch_generation') or 0) + 1
        updated = {
            'kind': QUIET_CHECK_KIND,
            'status': QUIET_CHECK_STATUS,
            'uid': uid,
            'conversation_id': conversation_id,
            'quiet_timeout_seconds': quiet_timeout(timeout),
            'dispatch_generation': generation,
            'due_at': due,
            'reconcile_after_at': due,
            'created_at': job.get('created_at') or now,
            'updated_at': now,
        }
        transaction.update(
            row_ref,
            {
                'listen_quiet_timeout_seconds': quiet_timeout(timeout),
                'listen_finalization_requires_byok': requires_keys,
                **preview_patch,
                **({'closed_batch_lease_review_at': firestore.DELETE_FIELD} if parked else {}),
            },
        )
        transaction.set(job_ref, updated)
        if job.get('status') != QUIET_CHECK_STATUS:
            stage_queue_rows(transaction, 'conversation_finalization', 'in')
        return updated | {'job_id': job_id, '_arm_outcome': 'rearmed' if job else 'created'}

    result = arm(transaction_with_safe_rollback(client.transaction()))
    outcome = result.pop('_arm_outcome') if result is not None else 'refused'
    ARM_METRICS[outcome].inc()
    if result is None:
        stop_quiet_check_for_conversation(uid, conversation_id, firestore_client=client)
    return result


def _registered_audio(row: dict[str, Any]) -> bool:
    """Live archive writers or revisions mean a recording writer can still own audio."""
    return bool(row.get('listen_audio_writers') or 'listen_audio_revision' in row or row.get('listen_audio_revisions'))


def _empty_delete_metadata_safe(row: dict[str, Any]) -> bool:
    return bool(
        not row.get('has_content')
        and not row.get('photos')
        and not row.get('audio_files')
        and not row.get('record_audio_partial')
        and row.get('server_batch_audio_start') is None
        and row.get('server_batch_audio_end') is None
        and not _registered_audio(row)
    )


def quiet_empty_candidate(row: dict[str, Any]) -> bool:
    """Metadata fence; storage emptiness and lease expiry are separate proofs."""
    return bool(RETAINED_AT not in row and proven_empty(row) and _empty_delete_metadata_safe(row))


def v2_empty_candidate(row: dict[str, Any]) -> bool:
    """Lifecycle V2 empty rows may only delete without registered or owned recording audio.

    Desktop empty rows are never deleted here: extending automatic empty-row deletion
    to Mac recordings has no recorded David yes, so those rows stay open for now.
    """
    return bool(
        RETAINED_AT not in row
        and row.get('source') != 'desktop'
        and _empty_delete_metadata_safe(row)
        and row.get('record_lane_owner') is None
        and 'record_upload_revision' not in row
        and not row.get('record_upload_sessions')
        and not row.get('record_upload_failed')
        and not row.get('server_batch_audio_received')
    )


def evaluate_quiet_check(
    job_id: str, generation: int, *, firestore_client: Any = None, empty_storage_proof: Any = None
) -> dict[str, Any]:
    try:
        result = _evaluate_quiet_check(
            job_id, generation, firestore_client=firestore_client, empty_storage_proof=empty_storage_proof
        )
    except (Cancelled, ServiceUnavailable):
        # Preserve the original RPC failure. Repair would start another transaction
        # during the outage and could advance the generation before redelivery.
        raise
    except Exception:
        ensure_quiet_check_progress(job_id, firestore_client=firestore_client)
        raise
    if result['status'] == 'stale':
        ensure_quiet_check_progress(job_id, firestore_client=firestore_client)
    return result


def _evaluate_quiet_check(
    job_id: str, generation: int, *, firestore_client: Any = None, empty_storage_proof: Any = None
) -> dict[str, Any]:
    """Re-read row + lease transactionally; reserve the next wake before returning.

    A reconnect/content update only defers this obligation. The fresh lease is
    read again in SERVER_RECOVERY admission, closing the evaluate/admit race.
    Duplicate workers may observe ready; they cannot admit a second generation.
    """
    client = _client(firestore_client)
    job_ref = client.collection(jobs_db.FINALIZATION_JOBS_COLLECTION).document(job_id)
    closed_row: dict[str, str] = {}
    marked_pending = False

    @track_queue_transaction(firestore.transactional)
    def evaluate(transaction: Any) -> dict[str, Any]:
        nonlocal marked_pending
        marked_pending = False
        closed_row.clear()
        job = job_ref.get(transaction=transaction).to_dict() or {}
        if not python_owns_finalization(job):
            return {'status': 'done', 'reason': FINALIZATION_OWNER_REFUSAL}
        if job.get('kind') != QUIET_CHECK_KIND or job.get('status') != QUIET_CHECK_STATUS:
            return {'status': 'stale'}
        if isinstance(job.get('dispatch_generation'), bool) or job.get('dispatch_generation') != generation:
            return {'status': 'stale'}
        now = _now()
        row_ref = (
            client.collection('users').document(job['uid']).collection('conversations').document(job['conversation_id'])
        )
        row = row_ref.get(transaction=transaction).to_dict() or {}
        if not row or not python_owns_finalization(row):
            stage_quiet_retirement(transaction, job)
            transaction.update(job_ref, quiet_done_fields(now))
            return {'status': 'done', 'reason': FINALIZATION_OWNER_REFUSAL if row else 'missing_conversation'}
        if RETAINED_AT in row:
            stage_quiet_retirement(transaction, job)
            transaction.update(job_ref, quiet_done_fields(now))
            return {'status': 'done', 'reason': 'retained_without_transcription'}
        deadline = quiet_deadline(row, job.get('quiet_timeout_seconds'), uid=job['uid'])
        lease_expiry = jobs_db.recording_session_lease_expiry(
            transaction,
            row_ref.parent.parent.collection('recording_sessions'),
            job['uid'],
            job['conversation_id'],
            row,
            now,
        )
        active = lease_expiry is not None and lease_expiry > now
        refusal = jobs_db.recovery_admission_refusal(job['uid'], row, now)
        # Empty live generations must keep their obligation until their owner
        # leaves, since content may arrive after the first scheduled wake.
        v2_empty = (
            refusal == 'no_content' and row.get('source') != 'desktop' and serving_for('LIFECYCLE_V2_MODE', job['uid'])
        )
        closed_empty = refusal == jobs_db.CLOSED_BATCH_EMPTY
        enabled_empty_exit = (quiet_empty_exit_enabled() and refusal == 'no_content') or closed_empty
        ready = lease_expiry is not None and not active and deadline is not None and deadline <= now
        # A phone file with no live text is not an empty exit. Hand it to
        # review once, without issuing a storage listing every minute.
        mobile_review = (
            ready
            and (closed_empty or refusal == 'no_content')
            and not row.get(GO_SESSION_BINDING)
            and mobile_batch_guard.needs_review(transaction, row_ref, row)
        )
        end_due = listen_reconnect.end_due(row, now)
        # Quiet checks can publish the close barrier for a drained producer
        # after its lease and grace expire. Keep that wake armed until then.
        awaiting_archive = (
            refusal == jobs_db.SERVER_BATCH_ARCHIVE_UNREADY
            and lease_expiry is not None
            and deadline is not None
            and (not ready or (end_due and not row.get('server_batch_audio_closed')))
        )
        v2_parked = bool(
            enabled_empty_exit
            and v2_empty
            and (lease_expiry is None or (ready and owned(row) and row.get('server_batch_audio_received') is not False))
        )
        # Only an exact owned, closed, token-free empty archive (or the Lifecycle V2
        # serve empty path) may widen base admission. Every path always needs an
        # empty storage proof; the delete transaction repeats it and the metadata fence.
        cleanup_candidate = (
            enabled_empty_exit and row.get('source') != 'desktop' and (closed_empty or quiet_empty_candidate(row))
        )
        v2_candidate = v2_empty and (quiet_empty_candidate(row) or v2_empty_candidate(row))
        proof_passed = bool(
            ready
            and not mobile_review
            and not v2_parked
            and (cleanup_candidate or v2_empty)
            and empty_storage_proof is not None
            and empty_storage_proof(transaction, job['uid'], job['conversation_id'])
        )
        empty_exit = bool(proof_passed and (cleanup_candidate or v2_candidate))
        if refusal == 'no_content' and not mobile_review:
            try:
                EMPTY_OUTCOMES.labels(
                    disposition='delete_empty' if quiet_empty_candidate(row) else 'orphan_repair',
                    mode='serve' if enabled_empty_exit else 'shadow',
                ).inc()
            except Exception:
                pass  # Telemetry cannot alter admission.
        if refusal is not None and not (
            mobile_review
            or closed_empty
            or awaiting_archive
            or (refusal == 'no_content' and (active or v2_empty or empty_exit))
        ):
            stage_quiet_retirement(transaction, job)
            transaction.update(job_ref, quiet_done_fields(now))
            return {'status': 'done', 'reason': refusal}
        unknown_closed_lease = closed_empty and lease_expiry is None and deadline is not None and deadline <= now
        if mobile_review or unknown_closed_lease or v2_parked:
            if mobile_review:
                marked_pending = mobile_late_marker.mark_pending(client, transaction, row_ref, row, now)
            if mobile_review or unknown_closed_lease:
                transaction.update(row_ref, {'closed_batch_lease_review_at': now})
            reason = (
                'record_orphan_repair'
                if lease_expiry is not None and row.get('server_batch_audio_received') is True
                else 'operator_review'
            )
            stage_quiet_retirement(transaction, job)
            transaction.update(
                job_ref,
                {
                    **quiet_done_fields(now),
                    'last_failure_code': reason,
                },
            )
            result = {'status': 'done', 'reason': reason, 'exit': 'record_orphan_repair'}
            if mobile_review and reason == 'operator_review':
                result['mobile_review'] = (
                    'mobile_archive_review' if row.get('mobile_batch_archived') else 'mobile_pending_review'
                )
            return result
        if v2_empty and ready and not proof_passed:
            stage_quiet_retirement(transaction, job)
            transaction.update(
                job_ref,
                {
                    **quiet_done_fields(now),
                    'last_failure_code': 'record_orphan_repair',
                },
            )
            return {'status': 'repair', 'reason': 'record_orphan_repair', 'exit': 'record_orphan_repair'}
        # A storage listing alone cannot authorize deletion. Without empty_exit,
        # the worker hands this generation to repair before calling the lifecycle owner.
        empty = empty_exit or (v2_empty and proof_passed)
        if deadline is None:
            stage_quiet_retirement(transaction, job)
            transaction.update(job_ref, quiet_done_fields(now))
            return {'status': 'done'}
        # Short, bounded retry for a lost admission; live sessions get a minute
        # probe so an expired lease becomes due without waiting for a reconnect.
        due = max(now + timedelta(seconds=60), deadline, lease_expiry if lease_expiry is not None and active else now)
        updated = job | {
            'dispatch_generation': generation + 1,
            'due_at': due,
            'reconcile_after_at': due,
            'updated_at': now,
        }
        if closed_empty and not empty_exit:
            ready = False
        if ready and owned(row) and end_due:
            patch: dict[str, Any] = {'server_batch_audio_closed': True}
            if not listen_reconnect.enabled():
                patch[listen_reconnect.FIELD] = {**listen_reconnect.producer(row), 'phase': 'ended', 'deadline_at': now}
            transaction.update(row_ref, patch)
            closed_row.update(uid=job['uid'], conversation_id=job['conversation_id'])
        transaction.set(job_ref, updated)
        return updated | {
            'job_id': job_id,
            'status': ('empty_ready' if empty else 'ready') if ready else 'deferred',
            **({'empty_exit': 'closed_batch' if closed_empty else 'proven_empty_storage'} if empty_exit else {}),
            'recording_session_id': (row.get('external_data') or {}).get('recording_session_id'),
            'recovery_cutoff': (
                now
                if end_due
                else now - timedelta(seconds=continuation_timeout(row, quiet_timeout(job.get('quiet_timeout_seconds'))))
            ),
        }

    # The owner is read inside the commit, so the epoch is marked once it lands (no pending window).
    with bump_conversation_epochs(None, (), writer=EpochWriter.SERVER_BATCH_AUDIO_CLOSE) as bump:
        result = evaluate(transaction_with_safe_rollback(client.transaction()))
        bump.bind_uid(closed_row.get('uid'))
        bump.add(closed_row.get('conversation_id'))
    if marked_pending:
        mobile_late_metrics.observe('empty_marked')
    # Only the committed transition counts. Firestore can rerun the callback.
    disposition = result.get('mobile_review')
    if disposition:
        try:
            EMPTY_OUTCOMES.labels(disposition=disposition, mode='serve').inc()
        except Exception:
            pass  # Telemetry must not retry a committed transition.
    return result


def ensure_quiet_check_progress(job_id: str, *, firestore_client: Any = None) -> bool:
    """Repair an overdue obligation after any return or exception, without losing work.

    Fresh successor wakes are untouched. A stale delivery must never retire a
    newer waiting generation; instead reserve a bounded successor for replay.
    Missing or malformed references cannot be evaluated and are retired explicitly.
    """
    client = _client(firestore_client)
    ref = client.collection(jobs_db.FINALIZATION_JOBS_COLLECTION).document(job_id)

    @track_queue_transaction(firestore.transactional)
    def repair(transaction: Any) -> bool:
        job = ref.get(transaction=transaction).to_dict() or {}
        if job.get('kind') != QUIET_CHECK_KIND or not python_owns_finalization(job):
            return False
        now = _now()
        reconcile_at = job.get('reconcile_after_at')
        if job.get('status') != QUIET_CHECK_STATUS and 'reconcile_after_at' not in job:
            return False  # Already retired.
        if job.get('status') == QUIET_CHECK_STATUS and isinstance(reconcile_at, datetime) and reconcile_at > now:
            return False  # A fresh successor is already reserved.
        updates: dict[str, Any] = {'updated_at': now}
        generation = job.get('dispatch_generation')
        parsed_generation = 0
        valid_generation = False
        if isinstance(generation, (int, float, str)) and not isinstance(generation, bool):
            try:
                parsed_generation = int(generation)
                valid_generation = parsed_generation >= 1 and str(generation) in {
                    str(parsed_generation),
                    str(float(parsed_generation)),
                }
            except (TypeError, ValueError, OverflowError):
                pass
        if (
            job.get('status') != QUIET_CHECK_STATUS
            or not valid_generation
            or not all(isinstance(job.get(key), str) and job[key] for key in ('uid', 'conversation_id'))
        ):
            updates.update(quiet_done_fields(now, already_terminal=job.get('status') == 'quiet_done'))
            if job.get('status') == QUIET_CHECK_STATUS:
                stage_quiet_retirement(transaction, job)
            updates['last_failure_code'] = 'invalid_or_terminal_quiet_check'
        else:
            due = now + timedelta(seconds=60)
            updates.update(dispatch_generation=parsed_generation + 1, due_at=due, reconcile_after_at=due)
        transaction.update(ref, updates)
        return True

    return repair(transaction_with_safe_rollback(client.transaction()))
