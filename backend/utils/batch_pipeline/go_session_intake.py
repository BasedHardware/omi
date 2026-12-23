"""Submit decoded batches to the Go session log while preserving the Go ownership fence."""

from dataclasses import replace
from functools import partial
import hashlib
import logging
import time

from prometheus_client import Counter

from config.batch_pipeline import Priority
from config.batch_pipeline_providers import provider_config
from config.go_batch import (
    external_batch_rollback_active,
    external_session_cohort_contains,
    production_session_cohort,
    record_wal_route_enabled,
    session_cohort_contains,
    session_log_configured,
    session_receipt_lookup_enabled,
    step0_session_cohort_contains,
    sync_target_parity_enabled,
)
from config.policy import BatchUnitPolicy, kill_switch
from config.record_audio import record_identity
from database.batch_account_authority_schema import account_recording_policy_denies
from database.batch_engine_pin import (
    EnginePin,
    GoCohortRefused,
    GoCustodyConflict,
    begin_go_handoff,
    finish_external_go_handback,
    park_external_go_owner,
)
from database.batch_pipeline_privacy import BatchPrivacyBlocked, read_batch_owner_snapshot
from utils.batch_pipeline import go_session
from utils.batch_pipeline.go_record_wal import SYNC_TARGET_REFUSALS, sync_target_refusal
from utils.batch_pipeline.go_transport import GoAdmissionUnavailable
from utils.batch_pipeline.intake_support import (
    next_unit,
    select_intake_route,
    source_decode_context,
    sync_unavailable_response,
    start_response,
    upload_decoder,
)
from utils.capture.batch_coverage import covered_response
from utils.executors import db_executor, run_blocking, sync_executor
from utils.observability import batch_rollout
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


def external_record_enabled(uid: str, policy: BatchUnitPolicy) -> bool:
    return (
        kill_switch('GO_BATCH_EXTERNAL_RECORD_SETTLEMENT_ENABLED', policy_id=policy.policy_id)
        and not step0_session_cohort_contains(uid)
        and external_session_cohort_contains(uid)
    )


def record_wal_enabled(uid, policy):
    return record_wal_route_enabled() and external_record_enabled(uid, policy)


def record_route(uid, policy, target, user, source, device, context, eligible, previous, byok, lane, mode):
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
        and record_wal_enabled(uid, policy)
        and sync_target(target, user, source, device, context or {})
    ):
        return None, target
    return owner, None


# Conversation checks first, then the upload's own state. Closed: the log line carries no identifiers.
_TARGET_CAUSES = (
    *SYNC_TARGET_REFUSALS,
    'other_owner',
    'ineligible',
    'byok',
    'route_closed',
    'outside_time',
    'untrusted_clock',
    'covered',
    'changed',
    'unnamed_record',
    'other',
)
TARGET_REFUSED = Counter(
    'omi_batch_pipeline_go_target_refusals_total',
    'Moved-owner uploads kept out of their conversation, by first failed check',
    ['cause'],
)
for _cause in _TARGET_CAUSES:
    TARGET_REFUSED.labels(_cause)


def count_target_refusal(cause):
    cause = cause if cause in _TARGET_CAUSES else 'other'
    TARGET_REFUSED.labels(cause).inc()
    logger.info('event=go_target_refused cause=%s', cause)


def target_refusal(cause):
    count_target_refusal(cause)
    return sync_unavailable_response('go_record_target')


def record_target_cause(target, source, device, locked, context, eligible, byok) -> str:
    """Which check kept a moved owner's upload out of its marked conversation."""
    if target and target.get('record_lane_owner') != 'batch_sync_v1':
        return 'other_owner'
    if not eligible:
        return 'ineligible'
    if byok:
        return 'byok'
    return sync_target_refusal(target, source, device, locked, context or {}) or 'route_closed'


def moved_owner_route(route, pin, target, source, device, locked, context, eligible, byok, mode):
    """Admit a Go owner's upload that ``record_route`` refused on the ``batch_sync_v1`` marker alone.

    ``sync_record_snapshot`` is the router's own proof that the external Record WAL route is on.
    Python-pinned owners keep ``record_route``: this never decides a first move to Go.
    """
    context = context or {}
    if (
        route[0] != 'batch_sync_v1'
        or not pin.admits_go
        or not eligible
        or byok
        or mode is not LegacySyncMode.DARK
        or not context.get('sync_record_snapshot')
        or not sync_target_parity_enabled()
    ):
        return route
    return route if sync_target_refusal(target, source, device, locked, context) else (None, target)


def replays_through_record(target, previous) -> bool:
    """Whether a prior receipt needs the live Record handler, which refuses every other lane."""
    owner = target.get('record_lane_owner')
    if previous.get('record_content_id'):
        return True
    if owner != 'batch_sync_v1' or not sync_target_parity_enabled():
        return bool(owner)
    # Python or Go already accepted these exact bytes: the generic path returns that job's status.
    return bool(target.get('deleted') or target.get('sync_merged_into'))


def count_record_refusal(owner):
    if owner in _RECORD_OWNERS:
        RECORD_REFUSALS.labels(owner).inc()


def record_refusal(owner, branch):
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


async def admission_pin(uid, store=None):
    """Use one non-retrying point read for cohort uploads and none for other owners."""
    if not session_cohort_contains(uid):
        return PYTHON_PIN
    pin = await run_blocking(db_executor, _limited_owner_pin, uid, store)
    if pin.engine != 'to_python':
        return pin
    if store is None:
        store = await run_blocking(db_executor, _default_pin_store)
    return await resume_external_handback(uid, store, pin)


class GoReceiptPagePending(GoAdmissionUnavailable):
    """The epoch drained but the receipt scan has not reached an empty page."""


def pin_unavailable_response(error, *, handback=False):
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


async def prior_go_response(uid, previous, cid, *, store=None):
    """Preserve the original Go handle after crossing the Python custody fence."""
    if previous.get('status') != 'go_session_receipt':
        return sync_content_in_progress_response(previous.get('job_id'))
    if cid:
        try:
            await run_blocking(db_executor, check_replay_target, store, uid, cid, previous)
        except BatchPrivacyBlocked as error:
            return privacy_blocked_response(error)
    elif previous.get('record_content_id'):
        return target_refusal('unnamed_record')
    handle = previous.get('job_id')
    if not isinstance(handle, str) or not go_session.is_handle(handle):
        return sync_unavailable_response('go_status_missing')
    status = await run_blocking(sync_executor, go_session.status, uid, handle)
    if not status or status.get('job_id') != handle:
        return sync_unavailable_response('go_status_missing')
    response = start_response(status)
    receipt_replayed()
    return response


async def enroll_external_owner(uid, store, content_id, pin, previous, mode, policy, *, exclusions):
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
        return await run_blocking(db_executor, begin_go_handoff, store, uid, content_id=content_id), None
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


async def resume_external_handback(uid, store, pin) -> EnginePin:
    """Return only after the external epoch is sealed and Python owns admission."""
    if step0_session_cohort_contains(uid):
        raise GoAdmissionUnavailable('Protected Go Batch owner')
    if pin.engine != 'to_python' and not external_batch_rollback_active():
        raise GoAdmissionUnavailable('External rollback not observed')
    try:
        if pin.engine != 'to_python':
            pin = await run_blocking(db_executor, park_external_go_owner, store, uid)
        # Allow a receipt page and its empty-page proof in one upload. Each
        # call independently checks the parked epoch and persisted cursor.
        for _ in range(2):
            current = await run_blocking(sync_executor, finish_external_go_handback, store, uid, pin.epoch)
            if current.engine == 'python':
                GO_HANDBACK.labels('complete').inc()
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
    except Exception:
        batch_rollout.handback_error.inc()
        raise
    GO_HANDBACK.labels('pending').inc()
    raise GoReceiptPagePending('Go Batch receipt scan incomplete')


def _submit_admitted(uid, upload, total_files, lane, journal, byok=False):
    """Recheck the cohort when the queued task runs, then send within the admission deadline (SCA-9064)."""
    # Taken before the check: a stall between the two can only shorten the deadline.
    admit_by = time.time() + go_session.ADMISSION_DEADLINE_SECONDS
    if not session_cohort_contains(uid):
        return None
    backfill = journal.pop('backfill', None)
    if backfill and not backfill.enabled(uid):
        return None
    if 'claim_deadline' in journal:
        admit_by = min(admit_by, journal.pop('claim_deadline'))
    external = bool(journal)  # Step 0 owners send no content journal
    if external:
        batch_rollout.go_external_submit_attempted.inc()
    try:
        return upload.submit(total_files, lane, send_by=admit_by, byok=byok, **journal)
    except go_session.AdmissionNotSent:
        batch_rollout.go_intake_deadline.inc()
        if external:
            batch_rollout.go_external_submit_deadline.inc()
        return None
    except go_session.AdmissionPrivacyBlocked:
        # Same refusal as the Python privacy preflight. No success receipt or reroute.
        raise BatchPrivacyBlocked('recording_privacy_changed') from None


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
    byok=False,
    record_cause=None,
    wal_contained=False,
):
    # Refused owners (E2EE, private cloud sync off) fail closed before staging.
    await run_blocking(db_executor, _refuse_denied_recording_policy, user)
    if record_owned:
        return target_refusal(record_cause)
    if unsupported:
        return sync_unavailable_response('go_unsupported_target')
    if not session_log_configured() or not session_cohort_contains(uid):
        return sync_unavailable_response('go_session_closed')
    if (
        session_receipt_lookup_enabled()
        and content_id
        and not seed.conversation_id
        and not step0_session_cohort_contains(uid)
    ):
        previous = await run_blocking(sync_executor, go_session.committed_receipt, uid, pin.epoch, content_id)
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
    )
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
    upload = await run_blocking(sync_executor, go_session.Upload, uid)
    try:
        iterator = decoder(maximum)
        try:
            while unit := await run_blocking(sync_executor, next_unit, iterator):
                capture = getattr(unit, 'stored_capture_at', None)
                if capture is None:
                    capture = unit.capture_at
                if wal_target is not None:
                    from utils.batch_pipeline.go_record_wal import contains_unit, overlaps_target

                    if not (contains_unit if wal_contained else overlaps_target)(wal_target, unit, capture):
                        return target_refusal(
                            'untrusted_clock' if getattr(unit, 'recovery_id', None) else 'outside_time'
                        )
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
                        'untrusted_capture': bool(getattr(unit, 'recovery_id', None)),
                        **evidence_fields,
                        **(backfill.metadata() if backfill else {}),
                    },
                )
        finally:
            if hasattr(iterator, 'close'):
                await run_blocking(sync_executor, iterator.close)
        if wal_target is not None and not upload and sync_target_parity_enabled():
            return covered_response()  # Nothing is left to send: the same answer as an unmarked target.
        if wal_target is not None:
            from utils.batch_pipeline.go_record_wal import still_owned

            if (
                not upload
                or not record_wal_enabled(uid, policy)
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
                return target_refusal('changed' if upload else 'covered')
        if not upload:
            return covered_response()
        if not session_cohort_contains(uid):
            return sync_unavailable_response('go_cohort_closed')
        journal = {'content_id': content_id} if not step0_session_cohort_contains(uid) else {}
        if backfill:
            if not journal or not backfill.enabled(uid):
                return sync_unavailable_response('go_cohort_closed')
            journal['backfill'] = backfill
            if backfill.generation is not None:
                bucket, journal['claim_deadline'] = await run_blocking(
                    db_executor, store.prepare_go, uid, upload.keys()
                )
                upload.bind_journal(bucket, store.claim_token)
        if journal and not content_id:
            return sync_unavailable_response('go_content_missing')
        try:
            receipt = await run_blocking(sync_executor, _submit_admitted, uid, upload, len(paths), lane, journal, byok)
        except BatchPrivacyBlocked:
            raise
        except Exception as error:
            reason = error.reason if isinstance(error, GoAdmissionUnavailable) else 'unexpected'
            batch_rollout.go_intake_error(reason).inc()
            logger.warning('event=go_session_submit outcome=error reason=%s', reason)
            raise
        if receipt is None:
            return sync_unavailable_response('go_submit_not_sent')
        batch_rollout.go_intake_ok.inc()
        if receipt['disposition'] == 'accepted':  # a cache_hit retry is not a new admission
            batch_rollout.observe_byok_intake('go', byok, user)
    finally:
        await run_blocking(sync_executor, upload.close)
    if wal_target is not None:
        receipt_replayed()
    if evidence is not None and receipt['disposition'] == 'accepted':
        evidence.batch_accepted = True
    return queued_response(receipt['upload_id'], lane, len(paths), len(upload))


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
