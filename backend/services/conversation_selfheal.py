"""One bounded tick of the conversation self-heal sweep.

``SELFHEAL_MODE`` selects ``off | detect | nudge | heal | pilot`` (default ``off``; an
unrecognized value fails closed to ``off``). ``detect`` scans and reports
only, ``nudge`` adds the wedge pushes, ``heal`` also admits at most
``MAX_HEAL_ADMISSIONS_PER_TICK`` durable SERVER_RECOVERY finalizations.
``SELFHEAL_DRY_RUN=true`` suppresses every user-data mutation and push while
logging the action preview each row would have produced, and never advances
the persisted sweep cursor.

The optional job uses a ``status == 'in_progress'`` collection-group window;
the candidate-query lever pushes its admission cutoff into that scan. The
always-on fast reconciler retains the indexed content-bearing due window.
Both scan at most ``MAX_SCAN`` rows rotating on a Firestore CAS cursor. Every reported
count describes that scanned window, never the whole fleet.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Mapping

from config.capture_retention import RETAINED_AT
import database.conversation_finalization_jobs as jobs_db
import database.conversations as conversations_db
import database.home_feed as home_feed_db
from database.account_deletion_marker import account_deletion_blocks_user_work
from services.capture_wedge import run_capture_wedge_check
from utils.conversations import lifecycle
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.conversations.recovery import (
    raw_transcript_bytes,
    recovery_audio_file_ids,
    recovery_terminal_minimum_output,
    structured_is_rich,
    verified_recovery_discard,
)
from services import selfheal_pilot as pilot

logger = logging.getLogger(__name__)

SELFHEAL_MODES = frozenset({'off', 'detect', 'nudge', 'heal', 'pilot'})
STALE_AFTER = timedelta(hours=2)
PAGE_AGE = timedelta(hours=12)
PAGE_SIZE = 100
MAX_SCAN = 2000
MAX_ELIGIBLE_PER_TICK = 25
MAX_HEAL_ADMISSIONS_PER_TICK = 10
PENDING_VERIFICATION_TTL = timedelta(hours=1)
_ENQUEUED_ROUTES = frozenset({'cloud_tasks', 'queued'})
_ADMISSION_REFUSAL_REASONS = frozenset(
    {
        'missing',
        'no_content',
        'deferred',
        'completed',
        'dead_letter',
        'terminal',
        'duplicate_finalization',
        'already_finalizing',
        'restart_replays_state',
        'reprocess_requires_new_generation',
        'invalid_transition',
        'refused_no_cutoff',
        'refused_status',
        'refused_tombstoned',
        'refused_deferred',
        'refused_locked',
        'refused_local_pending',
        'refused_terminal_no_derived',
        'refused_source',
        'refused_protected_content',
        'refused_has_job',
        'refused_no_finished_at',
        'refused_not_stale',
        'refused_not_quiet',
        'refused_active_recording_session',
        'refused_account_deleting',
        'refused_recording_lease_unknown',
        'refused_no_content',
        f'refused_{jobs_db.SERVER_BATCH_ARCHIVE_UNREADY}',
        'refused_oversized_audio_files',
    }
)


def selfheal_mode() -> str:
    """Configured sweep mode; an unrecognized value fails closed to ``off``."""
    mode = (os.getenv('SELFHEAL_MODE') or 'off').strip().lower()
    if mode == 'pilot' and not pilot.enabled():
        return 'off'
    return mode if mode in SELFHEAL_MODES else 'off'


def selfheal_dry_run() -> bool:
    return (os.getenv('SELFHEAL_DRY_RUN') or '').strip().lower() in {'1', 'true', 'yes'}


def selfheal_uid_allowlist() -> frozenset[str] | None:
    """UID allowlist restricting nudge/heal; ``None`` when unset (detect scans all)."""
    raw = os.getenv('SELFHEAL_UID_ALLOWLIST') or ''
    entries = frozenset(part.strip() for part in raw.split(',') if part.strip())
    return entries or None


def _emit(event: str, **fields: Any) -> None:
    sys.stdout.write(json.dumps({'event': event, **fields}, default=str) + '\n')
    sys.stdout.flush()


def _log_action(outcome: str, *, reason: str, uid: str, conversation_id: str | None = None) -> None:
    fields: dict[str, Any] = {'outcome': outcome, 'reason': reason, 'uid': uid}
    if conversation_id is not None:
        fields['conversation_id'] = conversation_id
    _emit('selfheal_action', **fields)


def _row_has_content(uid: str, data: Mapping[str, Any]) -> bool:
    return bool(data.get('audio_files') or conversations_db.raw_conversation_has_content(uid, dict(data)))


def _verify_pending_attempts(
    pending: list[dict[str, Any]],
    *,
    firestore_client: Any,
    conversation_reader: Callable[[str, str], dict[str, Any] | None],
    job_reader: Callable[..., dict[str, Any] | None] = jobs_db.get_finalization_job,
    counters: dict[str, Any],
    now: datetime,
    verification_refusals: list[tuple[dict[str, Any], str]] | None = None,
    result_callback: Callable[[dict[str, Any], str, Mapping[str, Any] | None, str | None], None] | None = None,
) -> list[dict[str, Any]]:
    """Re-check prior-tick admissions; return the still-in-flight entries.

    A completed job must land on a completed, non-deleted conversation still
    bound to this job id, with no transcript shrinkage and every audio id
    recorded at admission still present, and rich structured output. Benign
    growth (appended segments, extra audio ids) passes. Any deviation is a
    refused verification — logged critical for paging — and the entry is
    dropped with no re-admission; a conversation that has not reached
    ``completed`` stays pending only within the verification TTL. Expiry
    releases verification capacity, never clears job ownership or creates a
    second recovery generation. Durable job reconciliation owns replay.
    """
    remaining: list[dict[str, Any]] = []
    for entry in pending:
        entry = dict(entry)
        uid = entry['uid']
        conversation_id = entry['conversation_id']
        job_id = entry['job_id']
        try:
            if account_deletion_blocks_user_work(uid):
                remaining.append(entry)
                counters['skipped'] += 1
                continue
        except Exception as error:
            counters['errors'] += 1
            remaining.append(entry)
            logger.error('selfheal deletion fence failed type=%s', type(error).__name__)
            continue
        try:
            job = job_reader(job_id, firestore_client=firestore_client)
        except Exception as error:
            counters['errors'] += 1
            _keep_or_expire_pending(entry, None, now, remaining, counters, 'verify_job_read_timeout')
            logger.error('selfheal verify job read failed type=%s', type(error).__name__)
            continue
        if job is None:
            _log_action('skipped', reason='missing_job', uid=uid, conversation_id=conversation_id)
            counters['skipped'] += 1
            continue
        status = str(job.get('status') or '')
        if status == 'blocked_byok':
            _expire_pending(entry, 'blocked_byok', counters)
            if result_callback is not None:
                result_callback(entry, 'failed', None, 'blocked_byok')
            continue
        if status == 'leased':
            lease_expires_at = _utc_datetime(job.get('lease_expires_at'))
            if lease_expires_at is not None:
                # Pilot leases are reclaimable. Only a terminal job settles liability.
                if lease_expires_at <= now and result_callback is None:
                    _expire_pending(entry, 'expired_lease', counters)
                else:
                    remaining.append(entry)
            else:
                _keep_or_expire_pending(entry, job, now, remaining, counters, 'verify_lease_timeout')
            continue
        if status == 'queued':
            _keep_or_expire_pending(entry, job, now, remaining, counters, 'verify_queued_timeout')
            continue
        if status != 'completed':
            _refuse_verification(entry, 'dead_letter', counters, verification_refusals)
            if result_callback is not None:
                result_callback(entry, 'failed', None, 'dead_letter')
            continue
        try:
            conversation = conversation_reader(uid, conversation_id)
        except Exception as error:
            counters['errors'] += 1
            _keep_or_expire_pending(entry, job, now, remaining, counters, 'verify_conversation_read_timeout')
            logger.error('selfheal verify conversation read failed type=%s', type(error).__name__)
            continue
        if conversation is None:
            _log_action('skipped', reason='missing_conversation', uid=uid, conversation_id=conversation_id)
            counters['skipped'] += 1
            if result_callback is not None:
                result_callback(entry, 'failed', None, 'missing_conversation')
            continue
        if conversation.get('deleted'):
            _refuse_verification(entry, 'verify_deleted', counters, verification_refusals)
            if result_callback is not None:
                result_callback(entry, 'failed', None, 'verify_deleted')
            continue
        conv_status = getattr(conversation.get('status'), 'value', conversation.get('status'))
        if conv_status != 'completed':
            if _keep_or_expire_pending(entry, job, now, remaining, counters, 'verify_not_completed_timeout'):
                _log_action('skipped', reason='verify_not_completed', uid=uid, conversation_id=conversation_id)
                counters['skipped'] += 1
            else:
                counters['verification_timeouts'] += 1
            continue
        if str(conversation.get('finalization_job_id') or '') != job_id:
            _refuse_verification(entry, 'verify_job_binding', counters, verification_refusals)
            if result_callback is not None:
                result_callback(entry, 'failed', None, 'verify_job_binding')
            continue
        recorded_ids = {str(value) for value in job.get('selfheal_audio_file_ids') or []}
        current_ids = set(recovery_audio_file_ids(conversation) or [])
        preserved = (
            raw_transcript_bytes(conversation) >= int(job.get('selfheal_transcript_bytes') or 0)
            and recorded_ids <= current_ids
        )
        terminal_minimum = recovery_terminal_minimum_output(conversation)
        # A zero-preview capture is handed to the batch pipeline, which writes its notes later.
        batch_handoff = job.get('finalization_outcome') == 'server_batch_capture'
        valid_output = (
            structured_is_rich(conversation.get('structured'))
            or verified_recovery_discard(conversation.get('discarded'), conversation.get('relevance_decision'))
            or terminal_minimum
            or batch_handoff
        )
        if preserved and valid_output:
            _log_action(
                'verified',
                reason='kept_minimum' if terminal_minimum else 'batch_handoff' if batch_handoff else 'ok',
                uid=uid,
                conversation_id=conversation_id,
            )
            counters['verified'] += 1
            if result_callback is not None:
                result_callback(entry, 'healed', conversation, None)
        else:
            reason = 'verify_content_mismatch' if not preserved else 'verify_not_rich'
            _refuse_verification(
                entry,
                reason,
                counters,
                verification_refusals,
            )
            if result_callback is not None:
                result_callback(entry, 'failed', conversation, reason)
    return remaining


def _utc_datetime(value: Any) -> datetime | None:
    if not isinstance(value, datetime):
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def _expire_pending(entry: dict[str, Any], reason: str, counters: dict[str, Any]) -> None:
    _log_action('expired', reason=reason, uid=entry['uid'], conversation_id=entry['conversation_id'])
    counters['expired'] += 1


def _keep_or_expire_pending(
    entry: dict[str, Any],
    job: Mapping[str, Any] | None,
    now: datetime,
    remaining: list[dict[str, Any]],
    counters: dict[str, Any],
    reason: str,
) -> bool:
    # Never use updated_at: replay/lease renewals must not reset the TTL.
    admitted_at = _utc_datetime(entry.get('admitted_at')) or _utc_datetime((job or {}).get('created_at')) or now
    entry['admitted_at'] = admitted_at
    if admitted_at <= now - PENDING_VERIFICATION_TTL:
        _expire_pending(entry, reason, counters)
        return False
    remaining.append(entry)
    return True


def _refuse_verification(
    entry: dict[str, Any],
    reason: str,
    counters: dict[str, Any],
    verification_refusals: list[tuple[dict[str, Any], str]] | None = None,
) -> None:
    _log_action('refused', reason=reason, uid=entry['uid'], conversation_id=entry['conversation_id'])
    counters['refused'] += 1
    if verification_refusals is not None:
        verification_refusals.append((entry, reason))
    else:
        _page_verification_refusal(entry, reason)


def _page_verification_refusal(entry: dict[str, Any], reason: str) -> None:
    logger.critical(
        'selfheal verification failed uid=%s conversation=%s reason=%s',
        entry['uid'],
        entry['conversation_id'],
        reason,
    )


def _evaluate_row(
    row: Mapping[str, Any],
    *,
    now: datetime,
    stale_cutoff: datetime,
    page_cutoff: datetime,
    counters: dict[str, Any],
) -> str | None:
    """Update window counters and return the bounded eligibility reason or None.

    ``None`` means the row is a recovery candidate. Age is evaluated before any
    transcript decode: only stale (>=2h) rows pay for the content check, and
    the backlog counters describe stale content-bearing rows exclusively —
    a young row or an empty stub never moves ``content_holding`` or
    ``oldest_age_seconds``.
    """
    uid = row['uid']
    data = row['data']
    if RETAINED_AT in data:
        return 'retained_without_transcription'
    finished_at = data.get('finished_at')
    if isinstance(finished_at, datetime):
        finished_at = finished_at if finished_at.tzinfo else finished_at.replace(tzinfo=timezone.utc)
    s_cut = stale_cutoff if stale_cutoff.tzinfo else stale_cutoff.replace(tzinfo=timezone.utc)
    stale = isinstance(finished_at, datetime) and finished_at <= s_cut
    has_content = False
    if stale:
        has_content = _row_has_content(uid, data)
        if has_content:
            counters['content_holding'] += 1
            now_dt = now if now.tzinfo else now.replace(tzinfo=timezone.utc)
            counters['oldest_age_seconds'] = max(counters['oldest_age_seconds'], (now_dt - finished_at).total_seconds())
            if finished_at <= (page_cutoff if page_cutoff.tzinfo else page_cutoff.replace(tzinfo=timezone.utc)):
                counters['content_holding_over_12h'] += 1
    refusal = jobs_db.recovery_admission_refusal(uid, data, stale_cutoff)
    if refusal in (None, jobs_db.CLOSED_BATCH_EMPTY):
        return refusal
    if has_content and refusal not in {'not_stale', 'no_finished_at', 'status', 'no_content'}:
        counters['skipped'] += 1
        _log_action('skipped', reason=refusal, uid=uid, conversation_id=row['conversation_id'])
    return refusal


def _prepare_pilot_cohort(
    *,
    firestore_client: Any,
    now: datetime,
    scan_fn: Callable[..., dict[str, Any]],
) -> tuple[bool, str | None, int]:
    """Scan the bounded in-progress population and persist its 5,000 oldest eligible rows."""
    acquired = pilot.acquire_scan(now=now, firestore_client=firestore_client)
    if acquired is None:
        state = pilot.get_state(firestore_client=firestore_client)
        return bool(state and state.get('status') == 'prepared'), 'scan_in_progress', 0
    owner, generation = acquired
    cutoff = now - STALE_AFTER
    histogram: dict[str, int] = {}
    heap: list[tuple[float, str, int, dict[str, Any]]] = []
    scanned_total = 0
    cursor: str | None = None
    sequence = 0
    exhausted = False
    while scanned_total < pilot.PILOT_MAX_SCAN:
        page_limit = min(pilot.PILOT_BATCH_SCAN, pilot.PILOT_MAX_SCAN - scanned_total)
        scan = scan_fn(
            page_size=PAGE_SIZE,
            max_scan=page_limit,
            resume_after_path=cursor,
            finished_before=None,
            firestore_client=firestore_client,
        )
        rows = list(scan.get('rows') or [])
        scanned = int(scan.get('scanned') or 0)
        scanned_total += scanned
        for row in rows:
            try:
                if account_deletion_blocks_user_work(row['uid']):
                    histogram['account_deleting'] = histogram.get('account_deleting', 0) + 1
                    continue
            except Exception:
                histogram['deletion_fence_unavailable'] = histogram.get('deletion_fence_unavailable', 0) + 1
                continue
            refusal = jobs_db.recovery_admission_refusal(
                row['uid'], row['data'], cutoff, allow_pilot_clock_fallback=True
            )
            if refusal is not None:
                histogram[refusal] = histogram.get(refusal, 0) + 1
                continue
            clock = pilot.recovery_clock(row['uid'], row['data'], allow_fallback=True)
            if clock is None:
                histogram['no_finished_at'] = histogram.get('no_finished_at', 0) + 1
                continue
            candidate = {
                'uid': row['uid'],
                'conversation_id': row['conversation_id'],
                'path': row['path'],
                'sort_clock': clock,
                'home_visible_before': home_feed_db.is_home_visible(row['data']),
            }
            sequence += 1
            pilot.retain_oldest_candidate(heap, candidate, limit=pilot.PILOT_MAX_ROWS, sequence=sequence)
        if not pilot.renew_scan(owner, generation, now=datetime.now(timezone.utc), firestore_client=firestore_client):
            return False, 'scan_lease_lost', scanned_total
        exhausted = bool(scan.get('exhausted'))
        if exhausted:
            break
        next_cursor = scan.get('resume_after_path')
        if not isinstance(next_cursor, str) or not next_cursor or next_cursor == cursor or scanned <= 0:
            return False, 'scan_no_progress', scanned_total
        cursor = next_cursor
    if not exhausted:
        return False, 'scan_limit', scanned_total
    candidates = pilot.ordered_candidates(heap)
    boundary = candidates[-1] if candidates else None
    prepared = pilot.write_prepared_cohort(
        owner,
        generation,
        candidates,
        boundary_clock=boundary['sort_clock'] if boundary else None,
        scanned=scanned_total,
        refusal_histogram=histogram,
        now=now,
        firestore_client=firestore_client,
    )
    return prepared, None if prepared else 'scan_lease_lost', scanned_total


def _run_pilot_tick(
    *,
    firestore_client: Any,
    now: datetime,
    dry_run: bool,
    scan_fn: Callable[..., dict[str, Any]],
    request_finalization_fn: Callable[..., dict[str, Any]],
    conversation_reader: Callable[[str, str], dict[str, Any] | None],
    job_reader: Callable[..., dict[str, Any] | None],
) -> dict[str, Any]:
    """Run only the one-time pilot. Unknown cost, unreadable state, or a cap stops it."""
    counters: dict[str, Any] = {
        'scanned': 0,
        'admitted': 0,
        'healed': 0,
        'failed': 0,
        'refused': 0,
        'errors': 0,
        'stop_reason': None,
    }
    if dry_run:
        counters['stop_reason'] = 'dry_run'
        _emit('selfheal_pilot_tick', **counters, flag_enabled=pilot.enabled(), dry_run=True)
        return counters
    ceilings = pilot.cost_ceiling_by_type()
    row_ceiling = pilot.cost_total(ceilings)
    if ceilings is None or row_ceiling is None or row_ceiling > pilot.PILOT_MAX_SPEND_USD:
        counters['stop_reason'] = 'spend_meter_unpriced'
        counters['refused'] = 1
        _emit('selfheal_pilot_tick', **counters, flag_enabled=pilot.enabled(), dry_run=False)
        return counters
    try:
        state = pilot.get_state(firestore_client=firestore_client)
    except Exception:
        counters['stop_reason'] = 'spend_meter_unreadable'
        counters['errors'] = 1
        _emit('selfheal_pilot_tick', **counters, flag_enabled=pilot.enabled(), dry_run=False)
        return counters
    if not state or state.get('status') not in {'prepared', 'halted', 'complete'}:
        try:
            prepared, reason, scanned = _prepare_pilot_cohort(
                firestore_client=firestore_client, now=now, scan_fn=scan_fn
            )
            counters['scanned'] = scanned
        except Exception as error:
            counters['errors'] += 1
            logger.exception('selfheal pilot preparation failed type=%s', type(error).__name__)
            prepared, reason = False, 'scan_failed'
        if not prepared:
            counters['stop_reason'] = reason or 'scan_failed'
            _emit('selfheal_pilot_tick', **counters, flag_enabled=pilot.enabled(), dry_run=False)
            return counters
    try:
        state = pilot.get_state(firestore_client=firestore_client)
        if not state:
            raise RuntimeError('pilot state is missing')
        candidates = pilot.get_candidates(firestore_client=firestore_client)
    except Exception:
        counters['stop_reason'] = 'spend_meter_unreadable'
        counters['errors'] += 1
        _emit('selfheal_pilot_tick', **counters, flag_enabled=pilot.enabled(), dry_run=False)
        return counters

    def record_verification(
        entry: dict[str, Any], outcome: str, conversation: Mapping[str, Any] | None, reason: str | None
    ) -> None:
        visible = home_feed_db.is_home_visible(conversation) if conversation is not None else None
        pilot.record_result(
            entry['path'],
            outcome=outcome,
            home_visible_after=visible,
            now=datetime.now(timezone.utc),
            firestore_client=firestore_client,
        )
        counters['healed' if outcome == 'healed' else 'failed'] += 1

    pending = [
        {
            'uid': row['uid'],
            'conversation_id': row['conversation_id'],
            'path': row['path'],
            'job_id': row.get('job_id'),
            'admitted_at': row.get('admitted_at'),
        }
        for row in candidates
        if row.get('status') == 'admitted' and row.get('job_id')
    ]
    if pending:
        verification_counters = {
            'verified': 0,
            'refused': 0,
            'skipped': 0,
            'errors': 0,
            'expired': 0,
            'verification_timeouts': 0,
        }
        _verify_pending_attempts(
            pending,
            firestore_client=firestore_client,
            conversation_reader=conversation_reader,
            job_reader=job_reader,
            counters=verification_counters,
            now=now,
            result_callback=record_verification,
        )
        counters['errors'] += verification_counters['errors']

    try:
        state = pilot.get_state(firestore_client=firestore_client)
        if not state:
            raise RuntimeError('pilot state is missing')
    except Exception:
        counters['stop_reason'] = 'spend_meter_unreadable'
        counters['errors'] += 1
        _emit(
            'selfheal_pilot_tick',
            **counters,
            flag_enabled=pilot.enabled(),
            dry_run=False,
            max_rows=pilot.PILOT_MAX_ROWS,
            max_spend_usd=pilot.PILOT_MAX_SPEND_USD,
        )
        return counters

    state_status = str(state.get('status') or '')
    if state_status in {'halted', 'complete'}:
        counters['stop_reason'] = state.get('halt_reason') or state_status
        _emit(
            'selfheal_pilot_tick',
            **counters,
            flag_enabled=pilot.enabled(),
            dry_run=False,
            max_rows=pilot.PILOT_MAX_ROWS,
            max_spend_usd=pilot.PILOT_MAX_SPEND_USD,
        )
        return counters

    new_admissions = 0
    # Resume reservations before a full ramp window can block new selections.
    for row in sorted(candidates, key=lambda item: item.get('status') != 'admitting'):
        if row.get('status') not in {'selected', 'admitting'}:
            continue
        if new_admissions >= MAX_HEAL_ADMISSIONS_PER_TICK:
            break
        try:
            current = conversation_reader(row['uid'], row['conversation_id'])
        except Exception as error:
            counters['errors'] += 1
            logger.error('selfheal pilot candidate read failed type=%s', type(error).__name__)
            counters['stop_reason'] = 'candidate_read_unavailable'
            break
        if current is None and row.get('status') == 'admitting':
            counters['stop_reason'] = 'admission_binding_unavailable'
            break
        if current is None:
            pilot.refuse_candidate(
                row['path'], 'missing', now=datetime.now(timezone.utc), firestore_client=firestore_client
            )
            counters['refused'] += 1
            continue
        if row.get('status') == 'selected':
            try:
                deletion_blocked = account_deletion_blocks_user_work(row['uid'])
            except Exception:
                deletion_blocked = True
            refusal = (
                'account_deleting'
                if deletion_blocked
                else jobs_db.recovery_admission_refusal(
                    row['uid'], current, now - STALE_AFTER, allow_pilot_clock_fallback=True
                )
            )
            if refusal:
                pilot.refuse_candidate(
                    row['path'], refusal, now=datetime.now(timezone.utc), firestore_client=firestore_client
                )
                counters['refused'] += 1
                continue
        try:
            latest_state = pilot.get_state(firestore_client=firestore_client)
            if not latest_state:
                raise RuntimeError('pilot state is missing')
        except Exception:
            counters['stop_reason'] = 'spend_meter_unreadable'
            counters['errors'] += 1
            break
        if latest_state.get('status') != 'prepared':
            counters['stop_reason'] = latest_state.get('halt_reason') or 'spend_meter_unreadable'
            break
        if row.get('status') == 'selected':
            if not pilot.valid_meter(latest_state):
                counters['stop_reason'] = 'spend_meter_unreadable'
                break
            stop = pilot.admission_stop_reason(
                admitted_count=int(latest_state.get('admitted_count') or 0),
                spent_usd=float(latest_state['spent_usd']),
                reserved_usd=float(latest_state['reserved_usd']),
                next_row_ceiling_usd=row_ceiling,
                state_readable=True,
            )
            if stop:
                counters['stop_reason'] = stop
                break
            reserved, reason = pilot.try_reserve_admission(
                row['path'], ceilings, now=datetime.now(timezone.utc), firestore_client=firestore_client
            )
            if not reserved:
                counters['stop_reason'] = reason or 'spend_meter_unavailable'
                break
        try:
            result = request_finalization_fn(
                row['uid'],
                row['conversation_id'],
                has_byok_keys=False,
                trigger=ProcessingTrigger.SERVER_RECOVERY,
                require_cloud_tasks=True,
                recovery_cutoff=now - STALE_AFTER,
                allow_pilot_clock_fallback=True,
                selfheal_pilot_id=pilot.PILOT_ID,
                firestore_client=firestore_client,
            )
        except lifecycle.FinalizationDispatchUnavailable:
            # Dispatch can fail after the job commit. Recover it on the next tick.
            counters['stop_reason'] = 'dispatch_unavailable'
            break
        except Exception as error:
            counters['errors'] += 1
            logger.error('selfheal pilot admission failed type=%s', type(error).__name__)
            counters['stop_reason'] = 'admission_unavailable'
            break
        route = str(result.get('route') or '')
        status = str(result.get('status') or '')
        job_id = result.get('job_id')
        if job_id and route in _ENQUEUED_ROUTES | {'noop'}:
            if result.get('selfheal_pilot_id') != pilot.PILOT_ID:
                pilot.settle_admission_refusal(
                    row['path'],
                    'existing_job_without_pilot_attribution',
                    now=datetime.now(timezone.utc),
                    firestore_client=firestore_client,
                )
                counters['refused'] += 1
                continue
            pilot.confirm_admission(
                row['path'], job_id=job_id, now=datetime.now(timezone.utc), firestore_client=firestore_client
            )
            counters['admitted'] += int(bool(result.get('created')))
            new_admissions += 1
            if status == 'blocked_byok':
                pilot.record_result(
                    row['path'],
                    outcome='failed',
                    home_visible_after=bool(row.get('home_visible_before')),
                    now=datetime.now(timezone.utc),
                    firestore_client=firestore_client,
                )
                counters['failed'] += 1
        elif route == 'noop':
            reason = status if status in _ADMISSION_REFUSAL_REASONS else 'unknown'
            pilot.settle_admission_refusal(
                row['path'], reason, now=datetime.now(timezone.utc), firestore_client=firestore_client
            )
            counters['refused'] += 1
        else:
            counters['stop_reason'] = 'dispatch_unavailable'
            break
    _emit(
        'selfheal_pilot_tick',
        **counters,
        flag_enabled=pilot.enabled(),
        dry_run=False,
        max_rows=pilot.PILOT_MAX_ROWS,
        max_spend_usd=pilot.PILOT_MAX_SPEND_USD,
    )
    return counters


def run_selfheal_tick(
    *,
    firestore_client: Any = None,
    now: datetime | None = None,
    mode: str | None = None,
    dry_run: bool | None = None,
    uid_allowlist: frozenset[str] | None = None,
    use_configured_uid_allowlist: bool = True,
    stale_after: timedelta = STALE_AFTER,
    content_due_scan: bool = False,
    scan_fn: Callable[..., dict[str, Any]] = jobs_db.scan_in_progress_conversations,
    cursor_getter: Callable[..., dict[str, Any]] = jobs_db.get_in_progress_content_sweep_cursor,
    cursor_advancer: Callable[..., bool] = jobs_db.advance_in_progress_content_sweep_cursor,
    request_finalization_fn: Callable[..., dict[str, Any]] = lifecycle.request_finalization,
    conversation_reader: Callable[[str, str], dict[str, Any] | None] | None = None,
    job_reader: Callable[..., dict[str, Any] | None] = jobs_db.get_finalization_job,
    wedge_runner: Callable[..., dict[str, int]] | None = None,
) -> dict[str, Any]:
    """Run one bounded sweep plus the wedge check; return the emitted counters."""
    now = now if now and now.tzinfo else (now.replace(tzinfo=timezone.utc) if now else datetime.now(timezone.utc))
    mode = mode if mode is not None else selfheal_mode()
    if mode == 'pilot' and not pilot.enabled():
        mode = 'off'
    dry_run = selfheal_dry_run() if dry_run is None else dry_run
    allowlist = selfheal_uid_allowlist() if uid_allowlist is None and use_configured_uid_allowlist else uid_allowlist
    wedge = wedge_runner or run_capture_wedge_check
    reader = conversation_reader or (
        lambda uid, cid: conversations_db.get_conversation_raw_snapshot(uid, cid, firestore_client=firestore_client)
    )
    counters: dict[str, Any] = {
        'scanned': 0,
        'content_holding': 0,
        'oldest_age_seconds': 0.0,
        'content_holding_over_12h': 0,
        'skipped': 0,
        'enqueued': 0,
        'verified': 0,
        'refused': 0,
        'errors': 0,
        'nudged': 0,
        'undeliverable': 0,
        'expired': 0,
        'verification_timeouts': 0,
    }
    exhausted = False

    if mode == 'pilot':
        return _run_pilot_tick(
            firestore_client=firestore_client,
            now=now,
            dry_run=dry_run,
            scan_fn=scan_fn,
            request_finalization_fn=request_finalization_fn,
            conversation_reader=reader,
            job_reader=job_reader,
        )

    if mode != 'off':
        stale_cutoff = now - stale_after
        page_cutoff = now - PAGE_AGE
        try:
            cursor = cursor_getter(firestore_client=firestore_client)
            verification_refusals: list[tuple[dict[str, Any], str]] = []
            pending = _verify_pending_attempts(
                list(cursor.get('pending_verifications') or []),
                firestore_client=firestore_client,
                conversation_reader=reader,
                job_reader=job_reader,
                counters=counters,
                now=now,
                verification_refusals=verification_refusals,
            )
            scan = scan_fn(
                page_size=PAGE_SIZE,
                max_scan=MAX_SCAN,
                finished_before=stale_cutoff,
                resume_after_path=cursor.get('resume_after_path'),
                firestore_client=firestore_client,
                **({'content_due_before': stale_cutoff} if content_due_scan else {}),
            )
            counters['scanned'] = int(scan.get('scanned') or 0)
            exhausted = bool(scan.get('exhausted'))
            resume_after_path = scan.get('resume_after_path')
            eligible: list[Mapping[str, Any]] = []
            for row in scan.get('rows') or []:
                try:
                    if account_deletion_blocks_user_work(row['uid']):
                        counters['skipped'] += 1
                        continue
                except Exception as error:
                    counters['errors'] += 1
                    logger.error('selfheal deletion fence failed type=%s', type(error).__name__)
                    continue
                refusal = _evaluate_row(
                    row, now=now, stale_cutoff=stale_cutoff, page_cutoff=page_cutoff, counters=counters
                )
                if refusal in (None, jobs_db.CLOSED_BATCH_EMPTY):
                    if len(eligible) < MAX_ELIGIBLE_PER_TICK:
                        eligible.append({**row, 'closed_batch_empty': True} if refusal else row)
                    elif content_due_scan or mode == 'heal':
                        # Resume after the considered window instead of the
                        # scan tail, so an eligible row behind the cap comes
                        # first next tick. Later rows still feed the counters.
                        resume_after_path = eligible[-1]['path']
                        exhausted = False
            pending_before = len(pending)
            pending, deferred_at = _act_on_eligible(
                eligible,
                pending,
                mode=mode,
                dry_run=dry_run,
                uid_allowlist=allowlist,
                stale_cutoff=stale_cutoff,
                require_expired_recording_lease=content_due_scan,
                request_finalization_fn=request_finalization_fn,
                firestore_client=firestore_client,
                counters=counters,
                now=now,
            )
            if deferred_at is not None:
                # Capacity deferred the rest: resume after the last row acted on.
                resume_after_path = (
                    eligible[deferred_at - 1]['path'] if deferred_at else cursor.get('resume_after_path')
                )
                exhausted = False
            if dry_run:
                # A read-only preview must still page a real safety violation.
                for entry, reason in verification_refusals:
                    _page_verification_refusal(entry, reason)
            else:
                try:
                    advanced = cursor_advancer(
                        int(cursor.get('generation') or 0),
                        resume_after_path,
                        pending_verifications=pending,
                        firestore_client=firestore_client,
                    )
                    if not advanced:
                        new_jobs = [entry['job_id'] for entry in pending[pending_before:]]
                        if new_jobs:
                            counters['errors'] += 1
                            logger.critical(
                                'selfheal sweep cursor CAS lost with %d unverified jobs; '
                                'manual audit required job_ids=%s',
                                len(new_jobs),
                                new_jobs,
                            )
                        else:
                            logger.warning('selfheal sweep cursor CAS lost; another tick advanced it')
                    else:
                        # Only the CAS winner removed these entries. Page every
                        # refusal once, rather than once per observing replica.
                        for entry, reason in verification_refusals:
                            _page_verification_refusal(entry, reason)
                    if advanced and counters['verification_timeouts']:
                        # Only the writer that actually released the slots pages;
                        # startup ticks on other replicas can read the same backlog.
                        logger.critical(
                            'selfheal verification timed out for %d completed jobs with non-completed conversations; '
                            'verification slots released, job ownership preserved; audit selfheal_action timeout events',
                            counters['verification_timeouts'],
                        )
                except Exception as error:
                    counters['errors'] += 1
                    logger.error('selfheal sweep cursor advance failed type=%s', type(error).__name__)
        except Exception as error:
            counters['errors'] += 1
            logger.exception('selfheal sweep failed type=%s', type(error).__name__)

        try:
            wedge_counts = wedge(
                mode=mode,
                dry_run=dry_run,
                uid_allowlist=allowlist,
                now=now,
                firestore_client=firestore_client,
            )
            counters['nudged'] += int(wedge_counts.get('nudged') or 0)
            counters['undeliverable'] += int(wedge_counts.get('undeliverable') or 0)
            counters['errors'] += int(wedge_counts.get('errors') or 0)
        except Exception as error:
            counters['errors'] += 1
            logger.exception('selfheal wedge check failed type=%s', type(error).__name__)

    _emit(
        'selfheal_tick',
        scanned=counters['scanned'],
        content_holding=counters['content_holding'],
        oldest_age_seconds=counters['oldest_age_seconds'],
        content_holding_over_12h=counters['content_holding_over_12h'],
        skipped=counters['skipped'],
        enqueued=counters['enqueued'],
        verified=counters['verified'],
        refused=counters['refused'],
        errors=counters['errors'],
        nudged=counters['nudged'],
        undeliverable=counters['undeliverable'],
        mode=mode,
        exhausted=exhausted,
        dry_run=dry_run,
        expired=counters['expired'],
    )
    counters['mode'] = mode
    counters['exhausted'] = exhausted
    counters['dry_run'] = dry_run
    return counters


def _act_on_eligible(
    eligible: list[Mapping[str, Any]],
    pending: list[dict[str, Any]],
    *,
    mode: str,
    dry_run: bool,
    uid_allowlist: frozenset[str] | None,
    stale_cutoff: datetime,
    require_expired_recording_lease: bool = False,
    request_finalization_fn: Callable[..., dict[str, Any]],
    firestore_client: Any,
    counters: dict[str, Any],
    now: datetime,
) -> tuple[list[dict[str, Any]], int | None]:
    """Admit eligible rows in heal mode; preview or skip them otherwise.

    Returns the pending-verification list to persist on the sweep cursor and
    the index of the first row deferred by the admission or verification cap.
    A refused row is acted on, so the cursor passes it.
    """
    if mode != 'heal':
        for row in eligible:
            _log_action('skipped', reason=f'mode_{mode}', uid=row['uid'], conversation_id=row['conversation_id'])
            counters['skipped'] += 1
        return pending, None

    admitted = 0
    deferred_at: int | None = None
    for index, row in enumerate(eligible):
        try:
            if account_deletion_blocks_user_work(row['uid']):
                _log_action(
                    'skipped', reason='account_deleting', uid=row['uid'], conversation_id=row['conversation_id']
                )
                counters['skipped'] += 1
                continue
        except Exception as error:
            counters['errors'] += 1
            _log_action(
                'skipped', reason='deletion_fence_unavailable', uid=row['uid'], conversation_id=row['conversation_id']
            )
            logger.error('selfheal deletion fence failed type=%s', type(error).__name__)
            continue
        if admitted >= MAX_HEAL_ADMISSIONS_PER_TICK:
            deferred_at = index if deferred_at is None else deferred_at
            _log_action(
                'skipped',
                reason='admission_cap',
                uid=row['uid'],
                conversation_id=row['conversation_id'],
            )
            counters['skipped'] += 1
            continue
        if uid_allowlist is not None and row['uid'] not in uid_allowlist:
            _log_action('skipped', reason='allowlist', uid=row['uid'], conversation_id=row['conversation_id'])
            counters['skipped'] += 1
            continue
        if dry_run:
            _log_action(
                'dry_run',
                reason='would_admit',
                uid=row['uid'],
                conversation_id=row['conversation_id'],
            )
            continue
        if row.get('closed_batch_empty'):
            from utils.conversations import quiet_finalization

            try:
                if quiet_finalization.arm(
                    row['uid'],
                    row['conversation_id'],
                    row['data'].get('listen_quiet_timeout_seconds', 120),
                    firestore_client=firestore_client,
                ):
                    admitted += 1
            except Exception as error:
                counters['errors'] += 1
                logger.warning('selfheal closed empty quiet arm failed type=%s', type(error).__name__)
            continue
        if len(pending) >= jobs_db.SELFHEAL_MAX_PENDING_VERIFICATIONS:
            deferred_at = index if deferred_at is None else deferred_at
            _log_action(
                'skipped',
                reason='verification_capacity',
                uid=row['uid'],
                conversation_id=row['conversation_id'],
            )
            counters['skipped'] += 1
            continue
        try:
            result = request_finalization_fn(
                row['uid'],
                row['conversation_id'],
                has_byok_keys=False,
                trigger=ProcessingTrigger.SERVER_RECOVERY,
                require_cloud_tasks=True,
                recovery_cutoff=stale_cutoff,
                firestore_client=firestore_client,
                **({'require_expired_recording_lease': True} if require_expired_recording_lease else {}),
            )
        except lifecycle.FinalizationDispatchUnavailable:
            _log_action(
                'refused',
                reason='dispatch_unavailable',
                uid=row['uid'],
                conversation_id=row['conversation_id'],
            )
            counters['refused'] += 1
            continue
        except Exception as error:
            counters['errors'] += 1
            _log_action(
                'refused',
                reason='admission_error',
                uid=row['uid'],
                conversation_id=row['conversation_id'],
            )
            logger.error(
                'selfheal admission failed uid=%s conversation=%s type=%s',
                row['uid'],
                row['conversation_id'],
                type(error).__name__,
            )
            continue
        route = str(result.get('route') or '')
        status = str(result.get('status') or '')
        if result.get('created') and result.get('job_id') and (status == 'blocked_byok' or result.get('requires_byok')):
            admitted += 1
            _log_action('skipped', reason='blocked_byok', uid=row['uid'], conversation_id=row['conversation_id'])
            counters['skipped'] += 1
            continue
        if result.get('created') and result.get('job_id') and route in _ENQUEUED_ROUTES:
            admitted += 1
            counters['enqueued'] += 1
            _log_action('enqueued', reason='ok', uid=row['uid'], conversation_id=row['conversation_id'])
            pending.append(
                {
                    'uid': row['uid'],
                    'conversation_id': row['conversation_id'],
                    'job_id': result['job_id'],
                    'admitted_at': now,
                }
            )
        elif route == 'noop':
            reason = status if status in _ADMISSION_REFUSAL_REASONS else 'unknown'
            _log_action('refused', reason=reason, uid=row['uid'], conversation_id=row['conversation_id'])
            counters['refused'] += 1
        else:
            _log_action(
                'skipped',
                reason='route',
                uid=row['uid'],
                conversation_id=row['conversation_id'],
            )
            counters['skipped'] += 1
    return pending, deferred_at
