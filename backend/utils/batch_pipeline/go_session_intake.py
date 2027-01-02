"""Submit decoded batches to the Go session log while preserving the Go ownership fence."""

from contextlib import suppress
from dataclasses import replace
from datetime import timezone
from functools import partial
import hashlib
import logging
import time
from typing import Any

from prometheus_client import Counter

from config.batch_pipeline import Priority
from config.batch_pipeline_providers import provider_config
from config.go_batch import (
    external_bucket_contains,
    external_intake_open,
    external_session_cohort_contains,
    go_decision,
    production_session_cohort,
    record_wal_route_enabled,
    session_cohort_contains,
    session_log_configured,
    session_receipt_lookup_enabled,
    step0_session_cohort_contains,
)
from config.go_routing import Decision
from config.policy import BatchUnitPolicy, kill_switch
from config.record_audio import record_identity
from config.rollout_cohorts import valid_uid
from database.batch_account_authority_schema import account_recording_policy_denies
from database.batch_engine_pin import (
    EnginePin,
    GoCohortRefused,
    GoCustodyConflict,
    begin_go_handoff,
    finish_external_go_handback,
    settle_parked_go_owner,
)
from database.batch_pipeline_privacy import BatchPrivacyBlocked, read_batch_owner_snapshot
from utils.batch_pipeline import go_session, go_session_repeats, zero_span_sample
from utils.batch_pipeline.artifact_policy import artifacts_for
from utils.batch_pipeline.go_transport import AdmissionFailure, GoAdmissionUnavailable
from utils.subscription import TRANSCRIPTION_ALLOWANCE_TRANSIENT_REASONS
from utils.batch_pipeline.route_selection import vendor_tier
from utils.batch_pipeline.intake_support import (
    next_unit,
    select_intake_route,
    source_decode_context,
    sync_unavailable_response,
    start_response,
    UnavailableBranch,
    upload_decoder,
)
from utils.capture.batch_coverage import covered_response
from utils.rollout.runtime_percent import warm_go_intake
from utils.executors import db_executor, run_blocking, sync_executor
from utils.observability import batch_rollout
from utils.sync import designed_refusal
from utils.sync.admission_responses import privacy_blocked_response, sync_content_in_progress_response
from utils.sync.legacy_dark import LegacySyncMode
from utils.sync.record_token_lease import receipt_replayed

STEP0_DAILY_ATTEMPTS = 20000
DAY_SECONDS = 24 * 60 * 60
PYTHON_PIN = EnginePin()
logger = logging.getLogger(__name__)
GO_HANDBACK = Counter(
    'omi_batch_pipeline_go_handback_total',
    'External Go Batch handback attempts, by observed result',
    ['outcome'],
)
GO_HANDBACK.labels('complete')
GO_HANDBACK.labels('returned_to_go')
GO_HANDBACK.labels('pending')
# Only these labels may reach logs. Never forward exception text or owner identifiers.
_CUSTODY_CONFLICT_CAUSES = {
    'Go Batch handback epoch changed': 'epoch_changed',
    'owner is outside external Go Batch custody': 'outside_external_custody',
    'upload already has conflicting durable custody': 'durable_receipt_conflict',
}
GO_STEP0_REFUSALS = Counter(
    'omi_batch_pipeline_go_step0_refusals_total',
    'Step 0 Go Batch admission refusals before the Firestore pin read',
    ['reason'],
)
GO_STEP0_REFUSALS.labels('daily_attempt_limit')
GO_STEP0_REFUSALS.labels('counter_unavailable')


RECORD_REFUSALS = Counter(
    'omi_record_wal_handoff_go_refusals_total', 'Go-pinned Record refusals by durable owner', ['owner']
)
_RECORD_OWNERS = ('batch_live_v1', 'batch_sync_v1', 'legacy_final_pass_v1')
for _owner in _RECORD_OWNERS:
    RECORD_REFUSALS.labels(_owner)


def external_record_enabled(uid: str, policy: BatchUnitPolicy, *, established: bool = False) -> bool:
    return (
        kill_switch('GO_BATCH_EXTERNAL_RECORD_SETTLEMENT_ENABLED', policy_id=policy.policy_id)
        and not step0_session_cohort_contains(uid)
        and external_session_cohort_contains(uid, established=established)
    )


def record_wal_enabled(uid, policy, *, established: bool = False):
    return record_wal_route_enabled() and external_record_enabled(uid, policy, established=established)


def record_route(
    uid, policy, target, user, source, device, context, eligible, previous, byok, lane, mode, *, established=False
):
    from utils.batch_pipeline.go_record_wal import sync_target

    owner = target.get('record_lane_owner')
    if (context or {}).get('sync_record_snapshot') and not owner:
        return 'batch_sync_v1', None  # The target vanished. Never switch to untargeted admission.
    if (
        owner == 'batch_sync_v1'
        and eligible
        and not previous
        and not byok
        and lane == 'fresh'
        and mode is LegacySyncMode.DARK
        and record_wal_enabled(uid, policy, established=established)
        and sync_target(target, user, source, device, context or {})
    ):
        return None, target
    return owner, None


def count_record_refusal(owner):
    if owner in _RECORD_OWNERS:
        RECORD_REFUSALS.labels(owner).inc()


def record_refusal(owner, branch: UnavailableBranch):
    count_record_refusal(owner)
    return sync_unavailable_response(branch)


def _default_pin_store():
    from database.batch_pipeline_store import FirestoreStore
    from utils.sync.stage import current_stage

    return FirestoreStore(f'batch_pipeline_{current_stage()}')


def owner_pin(uid, store=None):
    from database.batch_engine_pin import owner_reference, read_pin

    if store is None:
        store = _default_pin_store()
    snapshot = owner_reference(store, uid).get(timeout=2, retry=None)
    return read_pin(snapshot.to_dict() or {})


def _reserve_step0_attempt(uid):
    from database.redis_db import bounded_redis, reserve_rate_limit_slot
    from redis.exceptions import RedisError

    day = int(time.time()) // DAY_SECONDS
    owner = hashlib.sha256(uid.encode()).hexdigest()
    try:
        with bounded_redis():
            allowed, _, _ = reserve_rate_limit_slot(
                f'{day}:{owner}', 'batch-session-step0', STEP0_DAILY_ATTEMPTS, DAY_SECONDS
            )
    except RedisError as error:
        GO_STEP0_REFUSALS.labels('counter_unavailable').inc()
        logger.warning('event=go_session_step0_admission outcome=unavailable reason=counter_unavailable')
        raise GoAdmissionUnavailable('Go Batch Step 0 attempt counter unavailable') from error
    if not allowed:
        GO_STEP0_REFUSALS.labels('daily_attempt_limit').inc()
        logger.warning(
            'event=go_session_step0_admission outcome=refused reason=daily_attempt_limit limit=%d',
            STEP0_DAILY_ATTEMPTS,
        )
        raise GoAdmissionUnavailable('Go Batch Step 0 daily attempt limit reached')


def _limited_owner_pin(uid, store):
    # Charge Step 0 before Firestore, including retries and failed pin reads.
    if production_session_cohort() and step0_session_cohort_contains(uid):
        _reserve_step0_attempt(uid)
    return owner_pin(uid, store)


async def admission_pin(uid, store=None, *, record_owner=None):
    """One non-retrying pin read for Step 0 owners and, while intake is open, for every external owner.

    The percent decides only a first move: an owner already ``to_go``/``go`` stays on Go whatever
    the percent says. While intake is paused no read is made; an owner in Go custody then fails the
    Python owner fence and is refused with a retryable 503. Nothing here moves custody.
    """
    step0 = step0_session_cohort_contains(uid)
    if production_session_cohort() and not step0:
        await warm_go_intake()
    if not step0 and not (production_session_cohort() and valid_uid(uid) and external_intake_open()):
        return PYTHON_PIN
    try:
        pin = await run_blocking(db_executor, _limited_owner_pin, uid, store)
    except GoAdmissionUnavailable:
        raise
    except Exception:
        # Outside the bucket a failed read only loses routing. The Python owner fence still refuses a Go owner.
        if step0 or external_bucket_contains(uid):
            raise
        logger.warning('event=go_pin_read outcome=error served=python_fence')
        return PYTHON_PIN
    if go_decision(uid, pin.engine) is not Decision.FINISH_HANDBACK:
        return pin
    if store is None:
        store = await run_blocking(db_executor, _default_pin_store)
    return await _finish_handback(uid, store, pin, record_owner)


async def _finish_handback(uid, store, pin, record_owner):
    """The pin the owner moved on to, or for a ``batch_live_v1`` upload the parked pin when it cannot move yet.

    That recording settles in Python under its own per-recording Go fence, so it need not wait for the
    rest of the owner's Go work. The caller must pass a parked pin on as ``replay_pin``. Any other
    upload still waits.
    """
    try:
        return await resume_external_handback(uid, store, pin)
    except BatchPrivacyBlocked:
        raise
    except Exception:
        if record_owner != 'batch_live_v1' or step0_session_cohort_contains(uid):
            raise
        return pin


class GoIntakePaused(GoAdmissionUnavailable):
    """Go custody while intake is paused: a retryable 503, never a Python pin."""


async def record_upload_pin(uid, store=None, *, record_owner=None):
    """The routing pin for an upload that targets a Record conversation, whatever the intake state.

    Ordinary uploads while paused meet the Python owner fence, which reads the same pin inside its
    transaction and answers go_intake_paused. A Record upload skips that fence, so it reads the pin here
    and gets the same decision: an owner in Go custody waits (503) while paused and continues in Go when
    open, at any percent; a parked owner finishes its handback.
    """
    if not production_session_cohort() or not valid_uid(uid) or step0_session_cohort_contains(uid):
        return PYTHON_PIN
    await warm_go_intake()
    try:
        pin = await run_blocking(db_executor, owner_pin, uid, store)
    except GoAdmissionUnavailable:
        raise
    except Exception:
        # Unreadable: a Go owner must not be sent to Python on a guess.
        raise GoIntakePaused('Go Batch owner pin unreadable') from None
    decision = go_decision(uid, pin.engine)
    if decision is Decision.WAIT_AND_RETRY:
        raise GoIntakePaused('Go Batch intake is paused')
    if decision is Decision.FINISH_HANDBACK:
        store = store or await run_blocking(db_executor, _default_pin_store)
        return await _finish_handback(uid, store, pin, record_owner)
    return pin if decision is Decision.CONTINUE_IN_GO else PYTHON_PIN


class GoReceiptPagePending(GoAdmissionUnavailable):
    """The epoch drained but the receipt scan has not reached an empty page."""


def pin_unavailable_response(error, *, handback=False):
    if isinstance(error, GoIntakePaused):
        return sync_unavailable_response('go_intake_paused')
    if isinstance(error, go_session.GoEpochDraining):
        return sync_unavailable_response('go_epoch_draining')
    if isinstance(error, GoReceiptPagePending):
        return sync_unavailable_response('go_receipt_page')
    return sync_unavailable_response('go_handback_unavailable' if handback else 'go_pin_unavailable')


def check_replay_target(store, uid, cid, receipt):
    """Projected Go receipts lack a Record binding. Check the original target even after rollback."""

    def read(tx):
        snapshots = {}
        generation = read_batch_owner_snapshot(
            tx.client,
            tx.transaction,
            uid,
            conversation_ids=(cid,),
            expected_generation=None,
            snapshots=snapshots,
            read_budget=tx.read_budget,
        )
        _refuse_denied_recording_policy(snapshots['user'])
        # The privacy walk permits new documents and follows server merges.
        # Neither proves that the original upload target is still present.
        target = snapshots['conversations'][cid]
        if not target or target.get('deleted') or target.get('sync_merged_into'):
            raise BatchPrivacyBlocked('conversation_deleted', conversation_id=cid)
        if target.get('private_cloud_sync_enabled') is False:
            raise BatchPrivacyBlocked('recording_privacy_changed', conversation_id=cid)

        binding = receipt.get('record_content_id')
        if binding or target.get('record_lane_owner') == 'batch_live_v1':
            if binding != record_identity(uid, cid)[0] or receipt.get('privacy_generation') != generation:
                raise BatchPrivacyBlocked('recording_privacy_changed', conversation_id=cid)

    (store or _default_pin_store()).run_read_only(read)


# Go's reason_code for an upload whose every chunk lapsed unfunded (6-day allowance deadline).
ALLOWANCE_EXPIRED = 'allowance_expired'


async def prior_go_response(uid, previous, cid, *, store=None, pin=None, readmit_expired=False):
    """Preserve the original Go handle after crossing the Python custody fence.

    With the ``pin`` of an owner back in Go, None when Go would transcribe this failed file again: the ledger
    row would repeat the old failure for good, so the retry goes to admission at the owner's current epoch.

    With ``readmit_expired`` an upload that has no conversation or Record target and whose
    every chunk lapsed unfunded answers None: the phone still has the audio, so the caller
    takes the re-upload as a new attempt. An owner the given ``pin`` puts in Go keeps the old
    receipt. Any other status, or none, replays as before.
    """
    if previous.get('status') != 'go_session_receipt':
        return sync_content_in_progress_response(previous.get('job_id'))
    if cid:
        try:
            await run_blocking(db_executor, check_replay_target, store, uid, cid, previous)
        except BatchPrivacyBlocked as error:
            return privacy_blocked_response(error)
    elif previous.get('record_content_id'):
        return sync_unavailable_response('go_record_target')
    handle = previous.get('job_id')
    if not isinstance(handle, str) or not go_session.is_handle(handle):
        return sync_unavailable_response('go_status_missing')
    try:
        status = await run_blocking(sync_executor, go_session.status, uid, handle, replay=True)
    except go_session.AdmissionPrivacyBlocked:
        return privacy_blocked_response()
    if not status or status.get('job_id') != handle:
        return sync_unavailable_response('go_status_missing')
    if pin and pin.admits_go and status.get('reopenable') is True and pin.follows_receipt(previous):
        return None
    if (
        readmit_expired
        and not (pin and pin.admits_go)
        and not cid
        and status.get('status') == 'failed'
        and status.get('reason_code') == ALLOWANCE_EXPIRED
    ):
        return None
    response = start_response(status)
    receipt_replayed()
    return response


async def enroll_external_owner(
    uid, store, content_id, pin, previous, mode, policy, *, exclusions, mobile_wal_ids: tuple[str, ...] = ()
):
    if (
        pin.engine != 'python'
        or previous
        or not policy.batch_enabled
        or mode is not LegacySyncMode.DARK
        or any(exclusions)
        or not session_log_configured()
        # The durable pin also routes future Record retries, even for a backfill.
        or not external_record_enabled(uid, policy)
    ):
        return pin, None
    try:
        extra = {'mobile_wal_ids': mobile_wal_ids} if mobile_wal_ids else {}
        return await run_blocking(db_executor, begin_go_handoff, store, uid, content_id=content_id, **extra), None
    except GoCohortRefused as error:
        # Keep attribution local to this attempt. The transaction fence still decides custody.
        return pin, error.cause


def python_intake_reason(uid, pin, mode, batch_enabled, **exclusions: bool) -> str:
    """Why an upload stays on Python: the first ``enroll_external_owner`` exclusion that holds.

    Keyword order is the precedence. Bounded label values for ``omi_batch_rollout_intake_total``.
    """
    for reason, excluded in exclusions.items():
        if excluded:
            return reason
    if pin.engine != 'python':
        return 'handback'
    if mode is not LegacySyncMode.DARK:
        return 'legacy_mode'
    if not batch_enabled:
        return 'batch_disabled'
    if not session_log_configured():
        return 'session_closed'
    if step0_session_cohort_contains(uid):
        return 'step0'
    if not external_session_cohort_contains(uid):
        return 'cohort'
    return 'other'


_HANDBACK_REASONS = {
    'timeout': 'timeout',
    'connect': 'connection',
    'transport': 'connection',
    'identity': 'auth',
    'unauthorized': 'auth',
    'forbidden': 'auth',
    'receipt_body': 'malformed_reply',
    'receipt_mismatch': 'receipt_mismatch',
    'http': 'http_status',
    'missing': 'missing_receipt',
    'gone': 'missing_receipt',
}


def handback_failure_reason(error) -> str:
    """A closed reason for a handback that raised: never an id, a message or a status text."""
    if isinstance(error, GoAdmissionUnavailable):
        return _HANDBACK_REASONS.get(str(getattr(error, 'reason', '')), 'other_workerd')
    return 'other_local'


async def resume_external_handback(uid, store, pin) -> EnginePin:
    """Move on an owner an operator already parked. Serving never starts this: a percent change parks nobody.

    While intake is open an owner Go would take now returns to Go at the next epoch, without waiting for
    the old one to drain. Otherwise the owner is handed back to Python once Go has drained.
    """
    if step0_session_cohort_contains(uid):
        raise GoAdmissionUnavailable('Protected Go Batch owner')
    if pin.engine != 'to_python':
        raise GoAdmissionUnavailable('Go Batch owner is not parked')
    advance = partial(
        settle_parked_go_owner if external_intake_open() else finish_external_go_handback, store, uid, pin.epoch
    )
    try:
        # Allow a receipt page and its empty-page proof in one upload. Each
        # call independently checks the parked epoch and persisted cursor.
        for _ in range(2):
            current = await run_blocking(sync_executor, advance)
            if current.engine != 'to_python':
                GO_HANDBACK.labels('complete' if current.engine == 'python' else 'returned_to_go').inc()
                return current
    except go_session.GoEpochDraining:
        GO_HANDBACK.labels('pending').inc()
        raise
    except GoCustodyConflict as error:
        batch_rollout.custody_conflict.inc()
        cause = _CUSTODY_CONFLICT_CAUSES.get(str(error), 'unknown')
        logger.warning('event=go_custody_conflict cause=%s', cause)
        raise GoAdmissionUnavailable('Go Batch custody conflict') from error
    except GoCohortRefused as error:
        raise GoAdmissionUnavailable('Go Batch owner cannot hand back') from error
    except BatchPrivacyBlocked:
        raise
    except Exception as error:
        batch_rollout.handback_error.inc()
        reason = handback_failure_reason(error)
        batch_rollout.handback_failure(reason)
        logger.warning('event=go_handback_failed reason=%s error_class=%s', reason, type(error).__name__)
        raise
    GO_HANDBACK.labels('pending').inc()
    raise GoReceiptPagePending('Go Batch receipt scan incomplete')


def _submit_admitted(uid, upload, total_files, lane, journal, byok=False, allowance_claim=None):
    """Recheck the cohort when the queued task runs, then send within the admission deadline (SCA-9064)."""
    # Taken before the check: a stall between the two can only shorten the deadline.
    admit_by = time.time() + go_session.ADMISSION_DEADLINE_SECONDS
    # Every owner reaching here is in Go custody already: only the pause applies.
    if not session_cohort_contains(uid, established=True):
        return None
    backfill = journal.pop('backfill', None)
    if backfill and not backfill.enabled(uid):
        return None
    grant = allowance_claim() if callable(allowance_claim) else allowance_claim
    external = bool(journal)  # Step 0 owners send no content journal
    if external:
        batch_rollout.go_external_submit_attempted.inc()
    try:
        return upload.submit(total_files, lane, send_by=admit_by, byok=byok, grant=grant, **journal)
    except go_session.AdmissionNotSent:
        batch_rollout.go_intake_deadline.inc()
        if external:
            batch_rollout.go_external_submit_deadline.inc()
        return None
    except go_session.AdmissionPrivacyBlocked:
        # Same refusal as the Python privacy preflight. No success receipt or reroute.
        raise BatchPrivacyBlocked('recording_privacy_changed') from None


async def capture_facts(intake_context, client_platform) -> dict:
    """What Python's projection writes on a new conversation: the device platform and the resolved place."""
    from models.geolocation import Geolocation
    from utils.conversations.location import async_resolve_geolocation

    facts = {'client_platform': client_platform} if client_platform and len(client_platform) <= 64 else {}
    if place := (intake_context or {}).get('geolocation'):
        resolved = await async_resolve_geolocation(Geolocation.model_validate(place))
        if resolved is None:
            return facts
        if resolved.captured_at and resolved.captured_at.tzinfo is None:
            # Firestore stores a naive time as UTC, and workerd requires the zone.
            resolved = resolved.model_copy(update={'captured_at': resolved.captured_at.replace(tzinfo=timezone.utc)})
        facts['geolocation'] = resolved.model_dump(mode='json')
    return facts


def allowance_claim(allowance, period):
    """``('funded'|seconds, 'YYYY-MM')``: the edge's allowance decision Go admission obeys, or None.

    ``funded`` is managed with no limit (paid unlimited, promo, reviewer, grace). Seconds is
    what the owner may still have transcribed (free, Plus, support credit), and zero is a
    definite refusal Go holds on. Only BYOK and a path that resolved nothing sign nothing, and
    then Go reads the plan itself as before. An answer the edge could not resolve is a retryable
    error: Go must not work it out. ``period`` was taken before the allowance was read.

    Seconds are what was left before the work Go reserved under this claim: Go takes off its
    own reservations, so the seconds it settled and published are added back, once.
    """
    if allowance is None or allowance.reason == 'byok':
        return None
    if not kill_switch('BATCH_FREE_MONTHLY_GRANT_ENABLED', log=False):
        return None
    return signed_allowance(allowance, period)


def signed_allowance(allowance, period):
    """The claim itself, for an upload or for the release of audio Go holds."""
    if not allowance.managed:
        if allowance.reason in TRANSCRIPTION_ALLOWANCE_TRANSIENT_REASONS:
            raise GoAdmissionUnavailable('allowance unresolved; retry')
        return 0, period
    remaining = allowance.remaining_seconds
    if remaining is None:
        return 'funded', period
    if isinstance(remaining, bool) or not isinstance(remaining, int) or remaining <= 0:
        return 0, period
    if allowance.go_published_seconds is None:
        # Signing without it would take Go's own seconds off twice and hold audio that fits.
        raise GoAdmissionUnavailable('allowance unresolved; retry')
    return remaining + max(0, allowance.go_published_seconds), period


def _refuse_denied_recording_policy(user):
    if account_recording_policy_denies(user):
        raise BatchPrivacyBlocked('recording_policy_changed')


async def admit_session_upload(
    uid,
    paths,
    decoder,
    pin,
    context,
    seed,
    policy,
    language,
    source,
    device,
    locked,
    lane,
    evidence,
    *,
    intake_context,
    store,
    vendor_table,
    unsupported,
    record_owned,
    user,
    content_id=None,
    backfill=None,
    wal_target=None,
    v3_required=False,
    byok=False,
    client_platform=None,
    allowance_claim=None,
    trim_repeats: object = True,  # object: intake.py unpacks an optional backfill into these keywords
):
    arguments = dict(locals())
    # Refused owners (E2EE, private cloud sync off) fail closed before staging.
    await run_blocking(db_executor, _refuse_denied_recording_policy, user)
    if record_owned:
        return sync_unavailable_response('go_record_target')
    if unsupported:
        return sync_unavailable_response('go_unsupported_target')
    if not session_log_configured() or not session_cohort_contains(uid, established=True):
        return sync_unavailable_response('go_intake_paused' if not external_intake_open() else 'go_session_closed')
    if (
        session_receipt_lookup_enabled()
        and content_id
        and not seed.conversation_id
        and not step0_session_cohort_contains(uid)
    ):
        try:
            previous = await run_blocking(sync_executor, go_session.committed_receipt, uid, pin.epoch, content_id)
        except go_session.AdmissionPrivacyBlocked:
            return privacy_blocked_response()
        if previous is not None:
            return start_response(previous)
    route, provider, _ = select_intake_route(
        language,
        uid=uid,
        byok=byok,
        policy=policy,
        mode=LegacySyncMode.DARK,
        vendor_table=vendor_table,
        store=store,
        priority=int(seed.priority),
        sync_predecessor=False,
        tier=vendor_tier(user.get('subscription')),
    )
    repeats = spare_directory = None
    spares: list[str] = []
    if (
        trim_repeats
        and content_id
        and backfill is None
        and wal_target is None
        and decoder is None
        and not seed.conversation_id
        and not step0_session_cohort_contains(uid)
    ):
        # Any of these may be the retry of a trimmed upload, with or without its first headers.
        repeats = go_session_repeats.Repeats(
            uid,
            device=device,
            source=source,
            locked=locked,
            epoch=pin.epoch,
            generation=context.generation,
            content_id=content_id,
            artifacts=partial(artifacts_for, store),
            conversations=go_session_repeats.conversation_row,
            compare=go_session_repeats.eligible(uid, intake_context, device=device, platform=client_platform),
        )

    async def resend_whole(trimmed):
        trimmed.resent()
        whole: dict[str, Any] = {**arguments, 'paths': spares, 'trim_repeats': False}
        return await admit_session_upload(**whole)

    if decoder is None:
        from utils.capture.batch_coverage import decode_for_intake

        decoder = partial(
            decode_for_intake,
            paths,
            uid=uid,
            context=source_decode_context(
                intake_context, device, source, locked, False, seed.conversation_id, False, None
            ),
            decoder=upload_decoder(uid, device, intake_context),
        )
    maximum = min(provider_config().max_unit_seconds, go_session.MAX_ADMISSION_UNIT_SECONDS)
    zero_spans = []
    upload = await run_blocking(sync_executor, go_session.Upload, uid)
    try:
        if repeats is not None and repeats.comparing:
            try:  # Decoding deletes its inputs.
                spare_directory, spares = await run_blocking(sync_executor, go_session_repeats.spare_inputs, paths)
            except OSError as error:
                logger.warning('event=go_repeat_trim outcome=unsure exception_type=%s', type(error).__name__)
                repeats.comparing = False
        iterator = decoder(maximum)
        if repeats is not None:
            iterator = repeats.prepare(iterator)
        try:
            while unit := await run_blocking(sync_executor, next_unit, iterator):
                if (
                    repeats is not None
                    and repeats.covered
                    and not repeats.by_receipt
                    and len(upload) >= go_session.MAX_UPLOAD_CHUNKS
                ):
                    return await resend_whole(repeats)  # Trimming cut it into more pieces than one upload may have.
                capture = getattr(unit, 'stored_capture_at', None)
                if capture is None:
                    capture = unit.capture_at
                if wal_target is not None:
                    from utils.batch_pipeline.go_record_wal import overlaps_target

                    if not overlaps_target(wal_target, unit, capture):
                        return sync_unavailable_response('go_record_target')
                evidence_fields = {}
                if provider:
                    from config.batch_pipeline_vendor_failover import min_speech_seconds
                    from utils.batch_pipeline.recovery_disposition import inspect_audio

                    item = replace(seed, capture_at=capture, duration_seconds=unit.duration_seconds)
                    _, _, spans = await run_blocking(sync_executor, inspect_audio, item, unit.wav)
                    seconds = sum(span['end'] - span['start'] for span in spans)
                    evidence_fields = {
                        'vendor_spans': spans,
                        'vendor_skip': not spans or seconds < min_speech_seconds(),
                    }
                recovery_id = getattr(unit, 'recovery_id', None)
                if evidence_fields.get('vendor_spans') == [] and not (
                    byok or locked or recovery_id or wal_target or backfill
                ):
                    zero_spans.append((capture, unit.duration_seconds))
                await run_blocking(
                    sync_executor,
                    upload.add,
                    unit.wav,
                    capture,
                    route.provider_service if provider else 'gpu',
                    {
                        'engine_epoch': pin.epoch,
                        'privacy_generation': context.generation,
                        'language': language or 'multi',
                        'source': source,
                        'client_device_id': device or '',
                        'conversation_id': seed.conversation_id or '',
                        'is_locked': locked,
                        'fresh': seed.priority == Priority.FRESH,
                        'untrusted_capture': bool(recovery_id),
                        # SCA-10804: hold this field until serving workerd includes 14ce0baf68.
                        **evidence_fields,
                        **(backfill.metadata() if backfill else {}),
                    },
                )
        finally:
            if hasattr(iterator, 'close'):
                await run_blocking(sync_executor, iterator.close)
        if wal_target is not None:
            from utils.batch_pipeline.go_record_wal import still_owned

            if (
                not upload
                or not record_wal_enabled(uid, policy, established=True)
                or not await run_blocking(
                    db_executor,
                    still_owned,
                    store,
                    uid,
                    seed.conversation_id,
                    content_id,
                    pin,
                    context.generation,
                    wal_target,
                )
            ):
                return sync_unavailable_response('go_record_target')
        if repeats is not None and repeats.covered:
            if repeats.unfinished:
                return sync_unavailable_response('go_receipt_unfinished')
            if not repeats.by_receipt and (
                len(repeats.covered.union(upload.keys())) > go_session.MAX_UPLOAD_CHUNKS
                or not upload.fits_one_request()
            ):
                # One request or none: staged parts could not be withdrawn if a covered chunk went away.
                return await resend_whole(repeats)
            repeats.record(upload)
        if not upload and not upload.covered:
            return covered_response(disposition='unproved')
        facts = await capture_facts(intake_context, client_platform)
        from utils.conversations.v3 import triggers as v3_triggers

        # Same v3 admission as Python's projection, or admitted owners get legacy duplicates.
        if await run_blocking(db_executor, v3_triggers.admits_new, uid, {'source': source or 'omi'}):
            facts['v3'] = True
        elif v3_required:
            return sync_unavailable_response('go_v3_closed')
        if backfill:
            facts |= backfill.capture_facts()
        if facts:
            upload.bind_capture(facts)
        if not session_cohort_contains(uid, established=True):
            return sync_unavailable_response('go_cohort_closed')
        journal = {'content_id': content_id} if not step0_session_cohort_contains(uid) else {}
        if backfill:
            if not journal or not backfill.enabled(uid):
                return sync_unavailable_response('go_cohort_closed')
            journal['backfill'] = backfill
        if journal and not content_id:
            return sync_unavailable_response('go_content_missing')
        try:
            receipt = await run_blocking(
                sync_executor, _submit_admitted, uid, upload, len(paths), lane, journal, byok, allowance_claim
            )
        except BatchPrivacyBlocked:
            raise
        except go_session.AdmissionPrivacyPending:
            # A designed wait: neither an intake failure nor the final answer a settled deletion gets.
            designed_refusal.mark_designed_refusal('go_privacy_pending')
            return sync_unavailable_response('go_privacy_pending')
        except Exception as error:
            reason = error.reason if isinstance(error, GoAdmissionUnavailable) else 'unexpected'
            if repeats is not None and upload.covered and reason is AdmissionFailure.INVALID_COVERED_CHANGED:
                return await resend_whole(repeats)  # A definitive 422: nothing of this attempt was admitted.
            batch_rollout.go_intake_error(reason).inc()
            logger.warning('event=go_session_submit outcome=error reason=%s', reason)
            raise
        if receipt is None:
            return sync_unavailable_response('go_submit_not_sent')
        batch_rollout.go_intake_ok.inc()
        if repeats is not None and upload.covered:
            repeats.accepted()
        if receipt['disposition'] == 'accepted':  # a cache_hit retry is not a new admission
            batch_rollout.observe_byok_intake('go', byok, user)
            with suppress(Exception):  # An observation failure must not turn acceptance into a retry.
                for capture, duration in zero_spans:
                    zero_span_sample.observe(uid, seed.conversation_id, language or 'multi', capture, duration)
    finally:
        await run_blocking(sync_executor, upload.close)
        if spare_directory is not None:
            await run_blocking(sync_executor, go_session_repeats.drop_spares, spare_directory)
    if wal_target is not None:
        receipt_replayed()
    if evidence is not None and receipt['disposition'] == 'accepted':
        evidence.batch_accepted = True
    return queued_response(receipt['upload_id'], lane, len(paths), len(upload) + len(upload.covered))


def queued_response(handle: str, lane: str, files: int, segments: int):
    return start_response(
        {
            'job_id': handle,
            'status': 'queued',
            'total_files': files,
            'total_segments': segments,
            'poll_after_ms': 3000,
            'lane': lane,
        }
    )
