"""C8 batch provider-STT stage: languages Parakeet cannot serve, without legacy sync.

A provider unit is admitted like any batch unit but never joins the GPU DRR
ring. It waits as ``provider_pending`` with ``merge_pending`` set, so
OrderedMerge holds the owner's later captures behind it exactly as it holds a
GPU unit. One at-most-once vendor call through ``utils.stt.pre_recorded``
produces an encrypted result; the unit then takes the same ``result_ready``
transition ``Scheduler.complete`` performs, and OrderedMerge, projection,
privacy and usage stay the single path.

Paid-once per vendor attempt (slice D, ``vendor_route_contracts``): the vendor is
called only by the delivery that wins the CAS ``provider_pending ->
provider_running``, which mints the attempt's token. Every later delivery of a
running unit reconciles that token's deterministic result object and never calls
the vendor again. A vendor-side failure may fail over to one other vendor (a
second attempt, never the same vendor twice once billed); when no permitted
vendor is healthy the unit parks in non-terminal ``vendor_held`` with its audio
and owner order intact and is redriven later. Only exhausted attempts, or our own
failures, settle terminal ``failed_held`` as before. Guarded validated-empty
exhaustion instead enters the bounded quarantine recovery while enabled.
"""

from utils.observability.stt_cap_dispatch import DispatchPath, DispatchReason, record_decision

from dataclasses import dataclass, field, fields
from functools import partial
import asyncio
import io
import logging
import math
import random
import re
import time
from typing import Any, Awaitable, Callable, ClassVar, Literal
from uuid import uuid4
import wave

from google.api_core.exceptions import NotFound

from utils.batch_pipeline import vendor_admission as admission
from config.batch_conversation_speakers import vendor_turns_enabled
from config.batch_language_recovery import enabled as independent_recovery_enabled, language_guarded
from config.batch_pipeline import provider_merge_membership_enabled
from config.batch_pipeline_retention import LIFECYCLE_SECONDS
from config.batch_pipeline_vendor_failover import (
    failover_enabled,
    held_redrive_enabled,
    held_redrive_seconds,
    min_speech_seconds,
)
from database import batch_privacy_cert
from database.batch_pipeline_staging import (
    ResultReservationUnavailable,
    result_attach_retirement_enabled,
    retire_attached_result,
    run_result_attach,
)
from database.batch_pipeline_privacy import STRUCTURAL_REASONS, BatchPrivacyBlocked, BatchPrivacyReason
from database.batch_pipeline_projection_protocol import ProjectionBlocked
from database.batch_pipeline_recovery import deleted_head_update
from database.batch_pipeline_recovery_fence import RetainedCapture, check_record_retention
from database.firestore_transaction_retry import is_transaction_retry_failure
from database.outbox import Claim, OutboxKind, Outcome
from database.batch_pipeline_quarantine_recovery import RecoveryStore
from utils.batch_pipeline import vendor_route_contracts as contracts
from utils.batch_pipeline import vendor_route_metrics as vendor_metrics
from utils.batch_pipeline.contracts import (
    WorkItem,
    WorkResult,
    held_vad_census,
    projection_speech_spans,
    validate_measured_vad,
)
from utils.batch_pipeline.language_metrics import record_vendor_language
from utils.batch_pipeline.recovery_disposition import (
    AUDIO_DURATION_TOLERANCE_SECONDS,
    REASONS,
    STAGES,
    RecoveryFailure,
    at_stage,
    inspect_audio,
    result_outcome,
    silence_payload,
    log_result_held,
)
from utils.batch_pipeline.scheduler import owner_key
from database.batch_pipeline_legacy_period import FIELD as LEGACY_PERIOD_FIELD, legacy_period, stamped_period
from utils.batch_pipeline.input_retention import TERMINAL_SECONDS, age_deleted, staged_enqueue
from config import batch_pipeline_ambient as ambient
from utils.batch_pipeline import dispatch_hold, slot_precheck
from utils.stt import server_text, server_text_send
from utils.batch_pipeline.provider_stt_admission import (
    ELIGIBILITY_SOURCE_FIELD,
    ELIGIBILITY_SOURCE_OBSERVED,
    ELIGIBILITY_SOURCE_DEFERRED,
    ELIGIBILITY_SOURCE_REDRIVE,
    ELIGIBLE_AT_FIELD,
    PENDING,
    SttRoute,
)
from utils.batch_pipeline.provider_attempt_evidence import document as attempt_evidence_document
from utils.batch_pipeline.provider_attempt_evidence import document_key as attempt_evidence_key
from utils.batch_pipeline.provider_attempt_evidence import conversation_key as attempt_evidence_conversation_key
from utils.batch_pipeline.provider_attempt_evidence import linked_conversation_ids as attempt_evidence_conversation_ids
from utils.batch_pipeline.vendor_route_contracts import (
    ATTEMPTS_FIELD,
    CUT_FIELD,
    HOLD_FIELD,
    VENDOR_HELD,
    AttemptRefused,
    VendorAttempt,
    VendorHealth,
    VendorHold,
    check_new_attempt,
)
from utils.observability.reasons import (
    ConsumerReason,
    DispatchRefusalReason,
    RetryReason,
    VendorAttemptOutcome,
    VendorHealthReason,
    VendorHoldOutcome,
    VendorHoldReason,
    VendorRouteTableOutcome,
)
from utils.workers.consumer import Result, Role

logger = logging.getLogger(__name__)

RUNNING = 'provider_running'
# Terminal: the content ledger no longer belongs to this unit's run, so its result can never project.
SUPERSEDED = 'provider_superseded'
STAGE_STATES = frozenset({PENDING, RUNNING, VENDOR_HELD})
# Invalid redirect topology is not evidence of deletion (utils/enrichment/custody.discard_blocked), and a
# lost result-write race is not privacy: keep the unit and its wake. Every other fence releases the unit
# terminally through the store's fence-bypass revoke (quarantine_fenced), because no purge is guaranteed to
# follow (a deleted merge survivor tombstones only the survivor, never the donor this job may name).
_TRANSIENT_FENCES = STRUCTURAL_REASONS | {BatchPrivacyReason.RESULT_LEASE_LOST}
# A running intent older than this without a persisted result is settled as
# failed (abandoned), never re-dispatched under the same token (same bound as
# quarantine recovery). Longer than any one vendor call (Velma 300s, Soniox 120s).
ABANDON_SECONDS = 900.0
# Same wait as batch compute admission's cap deferral (admission.authorize).
FUNDING_RETRY_SECONDS = 60.0
# A unit whose vendors are all at their in-flight bound looks again after 5-10 s (jittered): about
# one vendor call's wall time, so it takes the next free slot without polling hot.
SLOT_RETRY_SECONDS = 5.0


# Services this stage can actually call: Velma batch and Soniox async (the route table decides which
# starts a unit and which is failover). Deepgram is retired.
_CALLABLE_SERVICES = frozenset(contracts.VENDOR_SERVICES)


# --- attempt records -----------------------------------------------------------------------------


def attempts_of(job: dict) -> list[VendorAttempt]:
    """The unit's attempt records. A running unit from before slice D has only ``provider_intent``:
    that intent is attempt 1, so a pre-D running unit reconciles and settles exactly as before."""
    raw = job.get(ATTEMPTS_FIELD)
    if raw is not None:
        return [VendorAttempt.from_dict(entry) for entry in raw]
    intent = job.get('provider_intent')
    if not intent or job.get('state') != RUNNING or intent.get('settled_at') is not None:
        return []
    return [
        VendorAttempt(
            attempt=1,
            service=intent['service'],
            token=intent['token'],
            privacy_generation=intent.get('privacy_generation'),
            started_at=intent['started_at'],
            table_version='pre_d',
        )
    ]


def _exhausted_recovery_state(job: dict) -> str:
    """Only guarded validated-empty answers may spend the bounded recovery intent."""
    attempts = attempts_of(job)
    if (
        independent_recovery_enabled()
        and language_guarded(job)
        and attempts
        and attempts[-1].outcome == VendorAttemptOutcome.EMPTY_VALIDATED
    ):
        return 'held'
    return 'failed_held'


def bounding_attempts(attempts: list[VendorAttempt]) -> list[VendorAttempt]:
    """The records a new attempt is bounded by. Once the records are full, a trailing settled
    unbilled refusal (429, credits, client breaker) processed nothing, so the next attempt takes
    its record: a rate-limit or credit outage longer than a few redrives never exhausts
    ``MAX_ATTEMPT_RECORDS`` and ends the unit terminal. The refusal stays in the attempt metrics."""
    if (
        len(attempts) >= contracts.MAX_ATTEMPT_RECORDS
        and attempts[-1].settled_at is not None
        and attempts[-1].outcome in contracts.UNBILLED_OUTCOMES
    ):
        return attempts[:-1]
    return attempts


def _can_attempt(attempts: list[VendorAttempt], service: str) -> bool:
    try:
        check_new_attempt(bounding_attempts(attempts), service)
    except AttemptRefused:
        return False
    return True


def _settled(attempt: VendorAttempt, outcome: VendorAttemptOutcome, now: float, audio_seconds: float) -> VendorAttempt:
    return VendorAttempt(
        attempt=attempt.attempt,
        service=attempt.service,
        token=attempt.token,
        privacy_generation=attempt.privacy_generation,
        started_at=attempt.started_at,
        table_version=attempt.table_version,
        eligible_at=attempt.eligible_at,
        eligibility_source=attempt.eligibility_source,
        outcome=outcome,
        settled_at=now,
        audio_seconds=audio_seconds if outcome not in contracts.UNBILLED_OUTCOMES else 0.0,
    )


_HOLD_REASONS = {
    VendorHealthReason.FUNDS_REFUSAL: VendorHoldReason.FUNDS_REFUSAL,
    VendorHealthReason.DAILY_CAP_REACHED: VendorHoldReason.CAP_REACHED,
    VendorHealthReason.MONTHLY_BUDGET_REACHED: VendorHoldReason.CAP_REACHED,
    VendorHealthReason.RATE_LIMITED: VendorHoldReason.RATE_LIMITED,
    VendorHealthReason.STATE_UNAVAILABLE: VendorHoldReason.HEALTH_UNAVAILABLE,
}
# An unbilled refusal the vendor itself just answered, read as the health it implies.
_REFUSAL_HEALTH = {
    VendorAttemptOutcome.RATE_LIMITED: VendorHealthReason.RATE_LIMITED,
    VendorAttemptOutcome.CREDIT_REFUSAL: VendorHealthReason.FUNDS_REFUSAL,
    VendorAttemptOutcome.SILENCE: VendorHealthReason.HEALTHY,
}


class _AdmissionRefused(RecoveryFailure):
    """The local gate closed after minting but before the paid request."""


class VendorCallFailure(RecoveryFailure):
    """A vendor call failed with a typed attempt outcome (never a body or a key)."""

    def __init__(self, stage: str, reason: str, outcome: VendorAttemptOutcome):
        super().__init__(stage, reason)
        self.outcome = outcome


def attempt_outcome_for(failure: RecoveryFailure) -> VendorAttemptOutcome:
    """Classify a stage failure. Untyped provider failures are vendor errors; payload and local
    failures are ours and never fail over."""
    if isinstance(failure, VendorCallFailure):
        return failure.outcome
    if failure.stage == 'provider' and failure.reason == 'provider_failed':
        return VendorAttemptOutcome.ERROR_5XX
    if failure.stage == 'response_validation':
        return (
            VendorAttemptOutcome.EMPTY_VALIDATED
            if failure.reason == 'empty_asr'
            else VendorAttemptOutcome.INVALID_RESPONSE
        )
    if failure.stage == 'provider' and failure.reason == 'abandoned_running':
        return VendorAttemptOutcome.ABANDONED
    return VendorAttemptOutcome.LOCAL_FAILURE


def _record_held_vad(job: dict, speech_seconds: float | None) -> None:
    """F2: a terminal failed_held unit carries its strict-VAD speech, as quarantine recovery's do, so
    the T2 observer measures it instead of falling back to the whole duration. Unmeasured stays unset."""
    # Reconciliation has no in-memory call plan. Reuse the intent's pre-call
    # measurement, keeping the greatest evidence across all settlement paths.
    for seconds in (speech_seconds, (job.get('provider_intent') or {}).get('measured_vad_speech_seconds')):
        measured = held_vad_census(job, seconds)
        if measured is not None:
            job['measured_held_vad_speech_seconds'] = measured


class ProviderSttStore:
    """Job-row intent fences. Privacy and content ownership use RecoveryStore's checks."""

    def __init__(self, store: Any, *, stage: str | None = None):
        self.store = store
        self.fence = RecoveryStore(store)
        namespace = getattr(store, 'namespace', 'batch_pipeline_prod')
        inferred_stage = 'test' if namespace.startswith('batch_pipeline_test_') else namespace.rsplit('_', 1)[-1]
        self.stage = stage or (inferred_stage if inferred_stage in {'prod', 'dev', 'test'} else 'prod')

    def read(self, segment_id: str) -> dict:
        return self.store.run(lambda tx: self.fence.checked(tx, segment_id)[0])

    def peek(self, segment_id: str) -> dict:
        """The job row without the privacy fence: a hint for slot_precheck only."""
        return self.store.run(lambda tx: tx.get('jobs', segment_id))

    def start(
        self,
        segment_id: str,
        token: str,
        now: float,
        service: str,
        *,
        table_version: str = 'builtin',
        measured_vad_speech_seconds: float | None = None,
        attempt_vad: dict | None = None,
        vendor_skipped: bool = False,
        legacy_usage_period: str | None = None,
    ):
        """CAS pending -> running, minting attempt N. Returns the job if running (ours or a prior
        intent), else None. Raises ``AttemptRefused`` when the paid-once bounds forbid the mint.

        ``legacy_usage_period`` records a legacy funding decision (SCA-6157) with the intent, so
        projection bills the unit to that month. A recorded decision is never cleared: a later
        mint without one (a failover after the switch went off) keeps the earlier stamp."""
        if service not in _CALLABLE_SERVICES:
            raise ValueError('callable provider service required')

        def commit(tx):
            job, binding = self.fence.checked(tx, segment_id)
            if job.get('result') or tx.get('results', segment_id):
                return None
            if job.get('state') == RUNNING:
                return job
            if job.get('state') != PENDING:
                return None
            attempts = bounding_attempts(attempts_of(job))
            number = check_new_attempt(attempts, service)
            eligible_at = job.get(ELIGIBLE_AT_FIELD)
            eligibility_source = job.get(ELIGIBILITY_SOURCE_FIELD)
            if (
                isinstance(eligible_at, bool)
                or not isinstance(eligible_at, (int, float))
                or not math.isfinite(eligible_at)
                or eligible_at > now
                or eligibility_source == ELIGIBILITY_SOURCE_OBSERVED
            ):
                # A start-time observation is not an eligibility boundary. Keep legacy and
                # otherwise unstamped attempts missing instead of manufacturing a zero wait.
                job.pop(ELIGIBLE_AT_FIELD, None)
                job.pop(ELIGIBILITY_SOURCE_FIELD, None)
                eligible_at = None
                eligibility_source = None
            elif not isinstance(eligibility_source, str) or not eligibility_source:
                eligibility_source = 'unknown'
            if eligible_at is not None:
                eligible_at = float(eligible_at)
            attempt = VendorAttempt(
                number,
                service,
                token,
                binding.privacy_generation,
                now,
                table_version,
                eligible_at=eligible_at,
                eligibility_source=eligibility_source,
            )
            # A failover still owns the same immutable audio. Keep earlier
            # evidence if its next inspection is unavailable or lower.
            prior = (job.get('provider_intent') or {}).get('measured_vad_speech_seconds')
            measurements = [
                validate_measured_vad(value, job['duration_seconds'])
                for value in (prior, measured_vad_speech_seconds)
                if value is not None
            ]
            job['state'] = RUNNING
            job.pop(CUT_FIELD, None)
            job[ATTEMPTS_FIELD] = [entry.to_dict() for entry in attempts] + [attempt.to_dict()]
            # Mirror the current attempt; pre-D workers ignore the additive VAD evidence.
            job['provider_intent'] = {
                'token': token,
                'service': service,
                'privacy_generation': binding.privacy_generation,
                'started_at': now,
                'sent_at': None,
            }
            if eligible_at is not None:
                job['provider_intent']['eligible_at'] = eligible_at
                job['provider_intent']['eligibility_source'] = eligibility_source
            if measurements:
                job['provider_intent']['measured_vad_speech_seconds'] = max(measurements)
            if attempt_vad is not None:
                # Unlike custody evidence (max across attempts), these values
                # describe only the current inspection and must stay paired.
                job['provider_intent']['attempt_vad'] = attempt_vad
            if vendor_skipped:
                # Strict VAD found no speech spans: the stage answers silence locally and never
                # calls the vendor. Reconciliation settles an abandoned intent as that silence.
                job['provider_intent']['vendor_skipped'] = True
            if legacy_usage_period is not None:
                job[LEGACY_PERIOD_FIELD] = legacy_usage_period
            owner_hash = owner_key(job['owner_id'])
            tx.put(
                'provider_attempt_evidence',
                attempt_evidence_key(segment_id, token),
                attempt_evidence_document(
                    self.stage,
                    owner_key=owner_hash,
                    conversation_keys=[
                        attempt_evidence_conversation_key(owner_hash, conversation_id)
                        for conversation_id in attempt_evidence_conversation_ids(job)
                    ],
                    started_at=attempt.started_at,
                    eligible_at=attempt.eligible_at,
                    eligibility_source=attempt.eligibility_source,
                ),
            )
            tx.put('jobs', segment_id, job)
            return job

        return self.store.run(commit)

    def _settle_attempt(self, job: dict, token: str, outcome: VendorAttemptOutcome, now: float, audio: float):
        attempts = attempts_of(job)
        if not attempts or attempts[-1].token != token:
            return None
        attempts[-1] = _settled(attempts[-1], outcome, now, audio)
        job[ATTEMPTS_FIELD] = [entry.to_dict() for entry in attempts]
        return attempts

    def settle(
        self,
        segment_id: str,
        token: str,
        now: float,
        result_uri: str | None = None,
        *,
        outcome: str = 'success',
        failure: dict | None = None,
        attempt_outcome: VendorAttemptOutcome | None = None,
        audio_seconds: float = 0.0,
        failover_to: tuple[str, ...] = (),
        admission_refused: bool = False,
        unsent_only: bool = False,
        measured_held_vad_speech_seconds: float | None = None,
    ) -> Literal['settled', 'failover', False]:
        """Settle the running attempt ``token``: a result, a failover back to pending, or terminal.

        A failure fails over only when the attempt outcome is a vendor-side failover outcome and
        ``check_new_attempt`` still admits one of ``failover_to``; otherwise it is terminal
        failed-held. Guarded validated-empty attempts enter bounded quarantine recovery
        while its kill switch is on. Returns
        ``'failover'`` for the pending transition, ``'settled'`` otherwise, False when the
        attempt is no longer the unit's current one (a late result: nothing is written).
        """
        closed_failure = None
        if result_uri is None:
            if not failure or failure.get('stage') not in STAGES or failure.get('reason') not in REASONS:
                raise ValueError('closed provider failure required')
            closed_failure = {'stage': failure['stage'], 'reason': failure['reason']}
        if attempt_outcome is None:
            attempt_outcome = (
                VendorAttemptOutcome.SILENCE
                if outcome == 'silence'
                else VendorAttemptOutcome.OK if result_uri is not None else VendorAttemptOutcome.LOCAL_FAILURE
            )

        retirement = bool(result_uri) and result_attach_retirement_enabled()

        def commit(tx) -> Literal['settled', 'failover', False]:
            job, _ = self.fence.checked(tx, segment_id)
            if (
                job.get('state') != RUNNING
                or job.get('provider_intent', {}).get('token') != token
                or job.get('result')
                or tx.get('results', segment_id)
            ):
                return False
            if admission_refused:
                if unsent_only and job['provider_intent'].get('sent_at') is not None:
                    return False  # Its own worker sent it after the caller's read.
                # No paid POST. Remove only this mint so it neither spends a vendor nor
                # steers redelivery away from it. Keep prior charges and intent VAD evidence.
                records = job[ATTEMPTS_FIELD]
                if records[-1]['token'] != token:
                    return False
                records.pop()
                job['provider_intent']['settled_at'] = now
                job['state'] = PENDING
                tx.put('jobs', segment_id, job)
                return 'settled'
            attempts = self._settle_attempt(job, token, attempt_outcome, now, audio_seconds)
            owner = tx.get('owners', owner_key(job['owner_id']))
            job['provider_intent']['settled_at'] = now
            if result_uri is None:
                job['provider_intent']['failure'] = closed_failure
                if (
                    attempts is not None
                    and attempt_outcome in contracts.FAILOVER_OUTCOMES
                    and any(_can_attempt(attempts, service) for service in failover_to)
                ):
                    # Back to pending with the audio and merge position intact; the next delivery
                    # picks a healthy unpaid vendor or parks the unit in vendor_held.
                    job['state'] = PENDING
                    tx.put('jobs', segment_id, job)
                    return 'failover'
                job.update(
                    state='quarantined',
                    merge_pending=False,
                    failure='worker_failed',
                    quarantine_reason='worker_failed',
                    quarantined_at=now,
                    recovery_state=_exhausted_recovery_state(job),
                )
                _record_held_vad(job, measured_held_vad_speech_seconds)
            else:
                retire_attached_result(tx, job, segment_id, result_uri, enabled=retirement)
                job.update(state='result_ready', result=WorkResult(segment_id, result_uri, outcome).to_dict())
                if provider_merge_membership_enabled():
                    # As Scheduler.complete stamps it: the merge's head wait orders by ready_at, and
                    # a row without one can never commit past an unready head.
                    job['ready_at'] = now
            owner['revision'] = owner.get('revision', 0) + 1
            tx.put('owners', owner_key(job['owner_id']), owner)
            tx.put('jobs', segment_id, job)
            return 'settled'

        return run_result_attach(self.store.run, commit, result_uri, enabled=retirement)

    def terminal(
        self, segment_id: str, now: float, failure: dict, *, measured_held_vad_speech_seconds: float | None = None
    ) -> bool:
        """Quarantine an exhausted unit; guarded empty answers may enter bounded recovery."""

        def commit(tx):
            job, _ = self.fence.checked(tx, segment_id)
            if job.get('state') != PENDING or job.get('result') or tx.get('results', segment_id):
                return False
            key = owner_key(job['owner_id'])
            owner = tx.get('owners', key)
            job.update(
                state='quarantined',
                merge_pending=False,
                failure='worker_failed',
                quarantine_reason='worker_failed',
                quarantined_at=now,
                recovery_state=_exhausted_recovery_state(job),
            )
            job.setdefault('provider_intent', {})['failure'] = {'stage': failure['stage'], 'reason': failure['reason']}
            _record_held_vad(job, measured_held_vad_speech_seconds)
            owner['revision'] = owner.get('revision', 0) + 1
            tx.put('owners', key, owner)
            tx.put('jobs', segment_id, job)
            return True

        return self.store.run(commit)

    def hold(self, segment_id: str, hold: VendorHold) -> bool:
        """CAS pending -> vendor_held. ``merge_pending`` and the audio stay: owner order holds."""

        def commit(tx):
            job, _ = self.fence.checked(tx, segment_id)
            if job.get('state') != PENDING or job.get('result') or tx.get('results', segment_id):
                return False
            job['state'] = VENDOR_HELD
            job.pop(ELIGIBLE_AT_FIELD, None)
            job.pop(ELIGIBILITY_SOURCE_FIELD, None)
            job[HOLD_FIELD] = hold.to_dict()
            tx.put('jobs', segment_id, job)
            return True

        return self.store.run(commit)

    def redrive(self, segment_id: str, now: float) -> dict | None:
        """CAS vendor_held -> pending (attempts preserved, the hold kept as history). Returns the job."""

        def commit(tx):
            job, _ = self.fence.checked(tx, segment_id)
            if job.get('state') != VENDOR_HELD:
                return None
            hold = dict(job.get(HOLD_FIELD) or {})
            hold['redrives'] = int(hold.get('redrives', 0)) + 1
            job[HOLD_FIELD] = hold
            job['state'] = PENDING
            job[ELIGIBLE_AT_FIELD] = now
            job[ELIGIBILITY_SOURCE_FIELD] = ELIGIBILITY_SOURCE_REDRIVE
            tx.put('jobs', segment_id, job)
            return job

        return self.store.run(commit)

    def invalidate_eligibility(self, segment_id: str, *, eligible_at: float | None = None) -> bool:
        """Clear a parked period, or persist the next period's scheduled eligibility boundary."""

        def commit(tx):
            job, _ = self.fence.checked(tx, segment_id)
            if job.get('state') != PENDING or job.get('result') or tx.get('results', segment_id):
                return False
            if eligible_at is None:
                if ELIGIBLE_AT_FIELD not in job and ELIGIBILITY_SOURCE_FIELD not in job:
                    return True
                job.pop(ELIGIBLE_AT_FIELD, None)
                job.pop(ELIGIBILITY_SOURCE_FIELD, None)
            else:
                job[ELIGIBLE_AT_FIELD] = eligible_at
                job[ELIGIBILITY_SOURCE_FIELD] = ELIGIBILITY_SOURCE_DEFERRED
            tx.put('jobs', segment_id, job)
            return True

        return self.store.run(commit)

    def supersede(self, segment_id: str, now: float) -> bool:
        """Terminal release of a unit whose content run was superseded (ProjectionBlocked).

        Clears ``merge_pending`` and bumps the owner revision in one transaction, as terminal
        quarantine does, so OrderedMerge stops holding the owner's later captures behind it.
        """

        def commit(tx):
            job = tx.get('jobs', segment_id)
            if job.get('state') not in STAGE_STATES or not job.get('merge_pending') or job.get('result'):
                return False
            key = owner_key(job['owner_id'])
            owner = tx.get('owners', key)
            job.update(state=SUPERSEDED, merge_pending=False, superseded_at=now)
            owner['revision'] = owner.get('revision', 0) + 1
            tx.put('owners', key, owner)
            tx.put('jobs', segment_id, job)
            return True

        return self.store.run(commit)

    def retire_deleted(self, segment_id: str, now: float) -> bool:
        """Terminal release of a pending unit whose audio the owner deleted, before any byte of it was sent.

        Raises BatchPrivacyBlocked when the conversation fence already refuses the write; the caller's
        quarantine then releases the unit.
        """

        def commit(tx):
            job, _ = self.fence.checked(tx, segment_id)
            if job.get('state') != PENDING or job.get('result') or tx.get('results', segment_id):
                return False
            key = owner_key(job['owner_id'])
            owner = tx.get('owners', key)
            job.update(deleted_head_update(now))
            owner['revision'] = owner.get('revision', 0) + 1
            tx.put('owners', key, owner)
            tx.put('jobs', segment_id, job)
            return True

        return self.store.run(commit)

    def mark_cut(self, segment_id: str, waiting: bool) -> None:
        """Tell the ordered merge whether this pending unit waits on deleted time, so later audio passes it."""

        def commit(tx):
            job, _ = self.fence.checked(tx, segment_id)
            if job.get('state') == PENDING and bool(job.get(CUT_FIELD)) != waiting:
                job[CUT_FIELD] = waiting
                tx.put('jobs', segment_id, job)

        self.store.run(commit)

    def mark_sent(self, segment_id: str, token: str, now: float) -> bool:
        """Record that the billable request of attempt ``token`` leaves now. False: the attempt is not current.

        An intent that never got here sent nothing, whatever ended it, so it is given back and never billed.
        """

        def commit(tx):
            job, _ = self.fence.checked(tx, segment_id)
            intent = job.get('provider_intent') or {}
            if job.get('state') != RUNNING or intent.get('token') != token:
                return False
            if intent.get('sent_at') is None:
                intent['sent_at'] = now
                tx.put('jobs', segment_id, job)
            return True

        return self.store.run(commit)


# --- vendor calls --------------------------------------------------------------------------------

# Typed client failures -> attempt outcomes. Unbilled outcomes (contracts.UNBILLED_OUTCOMES) leave
# the vendor unspent; a breaker refusal never sent a POST.
_MODULATE_OUTCOMES = {
    'breaker_open': VendorAttemptOutcome.RATE_LIMITED,
    'credit_refusal': VendorAttemptOutcome.CREDIT_REFUSAL,
    'rate_limited': VendorAttemptOutcome.RATE_LIMITED,
    'error_5xx': VendorAttemptOutcome.ERROR_5XX,
    'timeout': VendorAttemptOutcome.TIMEOUT,
    'invalid_response': VendorAttemptOutcome.INVALID_RESPONSE,
    'error': VendorAttemptOutcome.ERROR_5XX,
}
_SONIOX_OUTCOMES = {
    # Our own admission (surface policy, duration bound) refused before any request.
    'refused': VendorAttemptOutcome.LOCAL_FAILURE,
    'credit_refusal': VendorAttemptOutcome.CREDIT_REFUSAL,
    'rate_limited': VendorAttemptOutcome.RATE_LIMITED,
    'error_5xx': VendorAttemptOutcome.ERROR_5XX,
    'timeout': VendorAttemptOutcome.TIMEOUT,
    'invalid_response': VendorAttemptOutcome.INVALID_RESPONSE,
    'error': VendorAttemptOutcome.ERROR_5XX,
}


def _vendor_skipped(intent: dict) -> bool:
    """True when the stage answered this intent's unit as local silence without a vendor call.

    New intents carry ``vendor_skipped``. An intent minted by an older worker has only the
    strict-VAD measurement: spans are validated with ``start < end``, so 0 measured speech
    seconds means no spans, the same condition ``_call_sync`` uses to skip the vendor.
    """
    return bool(intent.get('vendor_skipped')) or intent.get('measured_vad_speech_seconds') == 0


def _speech_seconds(inspected: tuple | None) -> float | None:
    """Strict-VAD speech seconds from ``inspect_audio``'s (pcm, duration, spans), or None."""
    if not inspected:
        return None
    try:
        return float(sum(span['end'] - span['start'] for span in inspected[2]))
    except (KeyError, TypeError, ValueError, IndexError):
        return None


def _skips_vendor(inspected: tuple | None) -> bool:
    """True when this inspected unit is answered as local silence without a vendor call.

    Strict VAD found no speech spans, or found less speech than ``min_speech_seconds()``
    (``BATCH_VENDOR_MIN_SPEECH_SECONDS``, default 2 s; 0 restores the no-spans-only rule). The intent records ``vendor_skipped`` so a short-speech skip
    stays distinguishable from true silence (speech > 0).
    """
    if not inspected:
        return False
    if not inspected[2]:
        return True
    threshold = min_speech_seconds()
    speech = _speech_seconds(inspected)
    return threshold > 0 and speech is not None and speech < threshold


def _vad_measurement(inspected: tuple) -> dict | None:
    """Paired strict-VAD seconds for the paid-attempt VAD series; the vendor always gets the full unit."""
    try:
        _, duration, spans = inspected
        rate, pad = 16000, 4000  # 250 ms padding at 16 kHz
        samples = round(duration * rate)
        retained = speech = previous = 0
        for span in spans:
            start, end = round(span['start'] * rate), min(samples, round(span['end'] * rate))
            if not previous <= start < end:
                raise ValueError('invalid sample interval')
            # Padded windows only grow rightward; count each sample of their union once.
            retained += min(samples, end + pad) - max(0, start - pad, min(samples, previous + pad) if previous else 0)
            previous, speech = end, speech + end - start
        return {'audio': samples / rate, 'speech': speech / rate, 'retained': retained / rate}
    except (KeyError, IndexError, TypeError, ValueError, OverflowError):
        return None


def _wav(pcm: bytes) -> bytes:
    output = io.BytesIO()
    with wave.open(output, 'wb') as clean:
        clean.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
        clean.writeframes(pcm)
    return output.getvalue()


async def _vendor_words(
    service: str, wav: bytes, duration: float, language: str | None, terms=None, *, language_hint: str | None = None
) -> Any:
    """One vendor call; failures become ``VendorCallFailure``. ``terms`` reach Modulate only (no fee)."""
    if service == 'modulate':
        from utils.stt.modulate_batch import ModulateBatchError, modulate_batch_async

        try:
            return await modulate_batch_async(
                wav, language=language, language_hint=language_hint, mark_fallback=True, custom_terms=terms
            )
        except ModulateBatchError as error:
            if error.kind == 'admission_refused' and not error.posted:
                raise _AdmissionRefused('provider', 'operation_failed') from None
            raise VendorCallFailure('provider', 'provider_failed', _MODULATE_OUTCOMES[error.kind]) from None
    if service == 'soniox':
        from utils.http_client import get_batch_vendor_client, get_batch_vendor_semaphore
        from utils.stt import soniox_batch

        try:
            return await soniox_batch.transcribe_async(
                wav,
                duration,
                language=language,
                failover=True,
                client=get_batch_vendor_client(),
                semaphore=get_batch_vendor_semaphore(),
                mark_fallback=True,
            )
        except soniox_batch.SonioxBatchError as error:
            if error.kind == 'admission_refused' and not error.submitted:
                raise _AdmissionRefused('provider', 'operation_failed') from None
            outcome = _SONIOX_OUTCOMES[error.kind]
            if error.submitted and outcome in contracts.UNBILLED_OUTCOMES:
                # The paid transcription exists (a later poll was refused): billed, so Soniox is
                # never submitted twice for this unit.
                outcome = VendorAttemptOutcome.ERROR_5XX
            raise VendorCallFailure('provider', 'provider_failed', outcome) from None
    raise VendorCallFailure('provider', 'provider_failed', VendorAttemptOutcome.LOCAL_FAILURE)


# What the vendor clients say about a word beyond its text; never stored in a result.
_VENDOR_MARKS = frozenset({'speaker_fallback', 'language'})
_VOICE_LABEL = re.compile(r'SPEAKER_[0-9]{2,3}')


def vendor_turns(words: list[dict], duration: float, *, fallback: bool = False) -> list[dict]:
    """Pyannote-shaped turns from the vendor's labelled utterances.

    Only positive-duration records with a valid label carry voice; touching
    records of one label merge, so pauses never enter a voice clip. A response
    with any defaulted speaker is no diarization at all: its words-only labels
    could join two people into one voice. Past the centroid label budget, the
    labels with the least speech keep their text but carry no voice evidence.
    """
    from utils.batch_pipeline.voice_centroids import MAX_LABELS

    if fallback:
        return []
    turns: list[dict] = []
    for word in words:
        label = word.get('speaker')
        start, end = float(word['timestamp'][0]), min(float(word['timestamp'][1]), duration)
        if not isinstance(label, str) or not _VOICE_LABEL.fullmatch(label) or not 0 <= start < end:
            continue
        if turns and turns[-1]['speaker'] == label and start <= turns[-1]['end']:
            turns[-1]['end'] = max(turns[-1]['end'], end)
        else:
            turns.append({'start': start, 'end': end, 'speaker': label})
    seconds: dict[str, float] = {}
    for turn in turns:
        seconds[turn['speaker']] = seconds.get(turn['speaker'], 0.0) + turn['end'] - turn['start']
    if len(seconds) > MAX_LABELS:
        kept = set(sorted(seconds, key=lambda label: (-seconds[label], label))[:MAX_LABELS])
        turns = [turn for turn in turns if turn['speaker'] in kept]
    return turns


async def transcribe_async(item: WorkItem, language: str | None, inspected: tuple, *, service: str) -> dict:
    """One vendor call, awaited on the event loop: Velma batch has no submit/poll mode, so the
    open request holds a socket, never an executor thread. No client retry (one paid POST)."""
    from utils.batch_pipeline.word_validation import validate_words
    from utils.dream_vocabulary import batch_custom_terms
    from utils.stt.allowance_session import Operation, current, track
    from utils.stt.modulate_batch import single_language_hint_for_user_async

    pcm, duration, spans = inspected
    if service not in _CALLABLE_SERVICES:
        raise VendorCallFailure('provider', 'provider_failed', VendorAttemptOutcome.LOCAL_FAILURE)
    scope = current.get()
    if scope is None or scope.uid != item.owner_id or scope.operation != f'batch-unit:{item.segment_id}':
        scope = Operation(item.owner_id, 'batch_provider', operation=f'batch-unit:{item.segment_id}', seconds=duration)
    terms = await batch_custom_terms(item.owner_id) if service == 'modulate' else None
    hint = (
        await single_language_hint_for_user_async(item.owner_id, language, component='stt_prerecorded')
        if service == 'modulate'
        else None
    )
    try:
        async with track(scope):
            await scope.reserve_async(service)
            with server_text_send.sound_of(item.owner_id):
                response = await _vendor_words(service, _wav(pcm), duration, language, terms, language_hint=hint)
    except (RecoveryFailure, BatchPrivacyBlocked):
        raise
    except Exception:
        raise VendorCallFailure('provider', 'provider_failed', VendorAttemptOutcome.ERROR_5XX) from None

    def validate_response():
        if not isinstance(response, tuple) or len(response) != 2:
            raise ValueError('response shape')
        raw, detected = response
        if not isinstance(detected, str) or not detected:
            raise ValueError('response language')
        fallback = any(word.get('speaker_fallback') for word in raw)
        words = validate_words(
            [{**{k: v for k, v in word.items() if k not in _VENDOR_MARKS}, 'word': word['text']} for word in raw],
            duration,
        )
        if not words:
            raise RecoveryFailure('response_validation', 'empty_asr')
        return words, detected, fallback

    words, detected, fallback = at_stage('response_validation', 'invalid_response', validate_response)
    record_vendor_language(service, language, response[0])
    payload = {
        'audio_seconds': duration,
        'speech_seconds': sum(span['end'] - span['start'] for span in spans),
        'speech_spans': spans,
        'words': words,
        # The vendor's own unit-local turns (diarization was requested); the kill
        # switch restores words-only units at projection too.
        'diarization': {'turns': vendor_turns(words, duration, fallback=fallback) if vendor_turns_enabled() else []},
        'words_provider': service,
        'language': detected,
        'recovery_version': 1,
    }
    at_stage('payload_validation', 'invalid_payload', lambda: projection_speech_spans(payload, duration))
    return payload


def transcribe(item: WorkItem, language: str | None, inspected: tuple, *, service: str) -> dict:
    """Synchronous seam for callers without an event loop (pull consumers, offline tools)."""
    return asyncio.run(transcribe_async(item, language, inspected, service=service))


UnitOutcomeName = Literal['done', 'deferred', 'discarded', 'retry']


@dataclass(frozen=True)
class UnitOutcome:
    """Transport-free result; the queue consumer maps it onto contract (a)'s Result."""

    outcome: UnitOutcomeName
    reason: str  # ConsumerReason value, or a RetryReason value for 'retry'
    available_at: float | None = None
    provider_reason: str = 'none'  # ProviderSttReason value, for metrics only
    defer_cause: str | None = None


@dataclass(frozen=True)
class _Call:
    """A minted attempt awaiting its one vendor call (between ``prepare`` and ``finish``)."""

    segment_id: str
    item: WorkItem
    route: SttRoute
    token: str
    service: str
    inspected: tuple | None
    intent: dict
    failure: dict | None  # inspection failed: no vendor call, settle terminal
    failover_to: tuple[str, ...]
    slot_lease: float | None
    allowance_period: str | None = None
    # Decided once in ``_prepare`` and recorded on the intent as ``vendor_skipped``.
    skip_vendor: bool = False
    dispatch_job: dict | None = None
    # The dispatch checks that refused a request of this call; the last one decides.
    dispatch_refusals: list[dispatch_hold.DispatchBlocked] = field(default_factory=list)
    billable_requests: list[str] = field(default_factory=list)  # the attempt's token, once per one that left


async def _drain_slot_task(task: asyncio.Future) -> Any:
    """Observe executor completion even if the caller is cancelled again during cleanup."""
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            continue
    return task.result()


def _default_allowed(owner_id: str, seconds: float, service: str) -> tuple[bool, str]:
    from utils.stt_cap_dispatch import sync_admission

    return sync_admission(owner_id, seconds, service, lane='batch', path=DispatchPath.BATCH_PROVIDER)


# An exhausted allowance or usage budget lasts until the plan changes, so a refused unit
# parks for the same hold window GPU compute admission uses (admission.authorize).
# Re-checking every FUNDING_RETRY_SECONDS made each refused unit a new Cloud Task per minute;
# on 2026-11-12 those loops took most of the provider-stt queue's 10/s and starved
# entitled owners' units for a week. Transient denials keep the short retry.
_DURABLE_DENIALS = frozenset(
    reason.value
    for reason in (
        DispatchReason.ALLOWANCE_EXHAUSTED,
        DispatchReason.BUDGET_EXHAUSTED,
        DispatchReason.SERVER_TEXT_OFF,
    )
)


# Kept audio has no last day, so its hold keeps the configured window (#27930). For session-staging/ audio the
# pipeline treats one day before deletion as the end (input_retention.TERMINAL_SECONDS). Inside the last day
# before that, the hold re-checks at this interval whatever the configured window, and a longer window is cut
# so the next re-check lands no later than the start of that day. A renewal in the last day is
# then seen as soon as it was when the window was 2 h.
NEAR_EXPIRY_WINDOW_SECONDS = 86400.0
NEAR_EXPIRY_RECHECK_SECONDS = 7200.0


def _hold_before_expiry(wait: float, job: dict | None, now: float | None) -> float:
    if job is None or now is None or wait <= NEAR_EXPIRY_RECHECK_SECONDS or not age_deleted(job):
        return wait
    staged = staged_enqueue(job)
    if staged is None:
        return wait
    until_last_day = staged + TERMINAL_SECONDS - NEAR_EXPIRY_WINDOW_SECONDS - now
    return min(wait, max(NEAR_EXPIRY_RECHECK_SECONDS, until_last_day))


def funding_retry_seconds(
    decision: bool | tuple[bool, str], *, job: dict | None = None, now: float | None = None
) -> float | None:
    """None when funded; otherwise how long the refused unit waits before re-checking."""
    permitted, reason = decision if isinstance(decision, tuple) else (bool(decision), None)
    if permitted:
        return None
    if reason in _DURABLE_DENIALS:
        from config.batch_pipeline import allowance_hold_retry_seconds

        return _hold_before_expiry(float(allowance_hold_retry_seconds()), job, now)
    return FUNDING_RETRY_SECONDS


def _default_health() -> VendorHealth:
    # Offline callers and tests: no vendor is refused before its call. Serving passes
    # route_selection.serving_health() (_service_stage): slice C with the served table's caps.
    return contracts.AlwaysHealthy()


def _default_armed() -> bool:
    """Whether a configured route table is served. Until then the stage keeps pre-D semantics.

    Failover back to ``provider_pending`` and ``vendor_held`` are transitions a pre-D worker
    mishandles (it would re-call the admitted vendor, or ack a held unit and strand it). They arm
    only once the lead serves a configured table, which happens after every provider-STT worker runs
    this build. Before rolling back past it: unset the table, then wait until no `vendor_held` unit and
    no `provider_pending` unit with a settled attempt (a failover awaiting its immediate redelivery)
    remains; a pre-D worker ignores `provider_attempts` and would re-call the admitted vendor.
    """
    # Deferred: route_selection imports this module.
    from utils.batch_pipeline.route_selection import current_table

    return current_table()[1] in (VendorRouteTableOutcome.CONFIGURED, VendorRouteTableOutcome.LAST_VALID)


def _default_failover_routes(language: str | None) -> tuple[str, ...]:
    """Vendor routes the served route table (slice B) lists for the language, in row order.

    The builtin table (today's routing; also the kill-switch target) lists Modulate only, so no
    unit fails over until a configured table names a second vendor.
    """
    from utils.batch_pipeline.route_selection import current_table

    table, _ = current_table()
    return tuple(
        option.route
        for option in contracts.capable_options(table, language)
        if option.route in contracts.VENDOR_SERVICES
    )


class ProviderSttStage:
    def __init__(
        self,
        store: Any,
        artifacts: Any,
        *,
        stt: Callable[..., dict] = transcribe,
        stt_async: Callable[..., Awaitable[dict]] | None = None,
        allowed: Callable[[str, float, str], bool | tuple[bool, str]] = _default_allowed,
        inspect: Callable[[WorkItem, bytes], tuple] = inspect_audio,
        clock: Callable[[], float] = time.time,
        health: VendorHealth | None = None,
        failover_routes: Callable[[str | None], tuple[str, ...]] = _default_failover_routes,
        armed: Callable[[], bool] = _default_armed,
        stage: str | None = None,
    ):
        self.protocol = ProviderSttStore(store, stage=stage)
        self.artifacts, self.stt, self.allowed, self.inspect, self.clock = artifacts, stt, allowed, inspect, clock
        # An injected sync seam (tests, simulation) also serves the async driver.
        self.stt_async = stt_async if stt_async is not None else (transcribe_async if stt is transcribe else None)
        self.health = health if health is not None else _default_health()
        self.failover_routes = failover_routes
        self.armed = armed
        self.slot_streak: int | None = None  # the consumer sets it: slot_precheck.unfenced_streak of the claim
        self.dispatch_streak = 0  # the consumer sets it: dispatch_hold.previous of the claim

    # -- drivers ----------------------------------------------------------------------------------

    def run(self, segment_id: str) -> UnitOutcome:
        """One delivery, synchronously (vendor call through the sync seam)."""
        plan = self._guarded(segment_id, self._prepare, segment_id)
        if isinstance(plan, UnitOutcome):
            return plan
        started = time.monotonic()
        try:
            response = self._call_sync(plan)
            latency = time.monotonic() - started
        finally:
            self._release_call_slot(plan)
        return self._guarded(segment_id, self._finish, plan, response, latency)

    async def run_async(self, segment_id: str, run_sync: Callable[..., Awaitable[Any]]) -> UnitOutcome:
        """One delivery: Firestore/GCS/VAD work through ``run_sync`` (an executor), the vendor call
        awaited on the event loop, so a long vendor answer never holds an executor thread."""
        preparation = asyncio.ensure_future(run_sync(self._guarded, segment_id, self._prepare, segment_id))
        try:
            plan = await asyncio.shield(preparation)
        except asyncio.CancelledError:
            # The executor can still return a plan after the waiter is cancelled. It never reaches the vendor.
            plan = await _drain_slot_task(preparation)
            if isinstance(plan, _Call) and plan.slot_lease is not None:
                release = asyncio.ensure_future(run_sync(self._release_call_slot, plan))
                try:
                    await asyncio.shield(release)
                except asyncio.CancelledError:
                    await _drain_slot_task(release)
            raise
        if isinstance(plan, UnitOutcome):
            return plan
        invocation = asyncio.create_task(self._invoke_async(plan, run_sync))
        try:
            response, latency = await asyncio.shield(invocation)
        except asyncio.CancelledError:
            # A paid invocation can still be processing after the request waiter is cancelled.
            await _drain_slot_task(invocation)
            raise
        return await run_sync(self._guarded, segment_id, self._finish, plan, response, latency)

    async def _invoke_async(self, plan: _Call, run_sync: Callable[..., Awaitable[Any]]) -> tuple:
        started = time.monotonic()
        try:
            return await self._call_async(plan), time.monotonic() - started
        finally:
            if plan.slot_lease is not None:
                await run_sync(self._release_call_slot, plan)

    def _guarded(self, segment_id: str, fn: Callable[..., Any], *args) -> Any:
        try:
            return fn(*args)
        except BatchPrivacyBlocked as error:
            if error.reason in STRUCTURAL_REASONS:
                vendor_metrics.dispatch_blocked(DispatchRefusalReason.UNAVAILABLE)
                return self._dispatch_wait(DispatchRefusalReason.UNAVAILABLE)
            if error.reason in _TRANSIENT_FENCES:
                # Keep the row: the GPU ring likewise re-checks a blocked head on every pull.
                return UnitOutcome('deferred', 'not_due', self.clock() + FUNDING_RETRY_SECONDS)
            # Ack the row only once the job no longer holds the owner's merge (the revoke rechecks the fence).
            try:
                revoked = self.protocol.store.quarantine_fenced(segment_id, self.clock())
                if not revoked and self.protocol.peek(segment_id).get('state') in STAGE_STATES:
                    return UnitOutcome('retry', 'dependency_warming')
            except Exception:
                return UnitOutcome('retry', 'dependency_warming')
            return UnitOutcome('discarded', 'privacy_blocked')
        except RetainedCapture:
            return UnitOutcome('deferred', 'not_due', self.clock() + FUNDING_RETRY_SECONDS)
        except ProjectionBlocked:
            # Closing the row alone would leave merge_pending set and stall the owner's later units.
            try:
                self.protocol.supersede(segment_id, self.clock())
            except BatchPrivacyBlocked:
                return UnitOutcome('discarded', 'privacy_blocked')
            except Exception:
                return UnitOutcome('retry', 'dependency_warming')
            self._log('superseded', 'projection_blocked')
            return UnitOutcome('discarded', 'superseded')
        except Exception as error:
            if not is_transaction_retry_failure(error):
                raise
            # The provider intent and any result artifact stay durable. Release only
            # the outbox lease so redelivery can resume the same provider attempt.
            return UnitOutcome('retry', 'dependency_warming')

    def _check_dispatch(self, plan: _Call, billable: bool) -> None:
        """Runs inside each audio-bearing vendor request, after every wait and before its first byte."""
        measured = plan.inspected[1] if plan.inspected else 0.0
        refusal = dispatch_hold.refusal(self.protocol.store, plan.item, plan.dispatch_job or {}, seconds=measured)
        if refusal is None and billable:
            try:
                sent = self.protocol.mark_sent(plan.segment_id, plan.token, self.clock())
            except Exception:
                sent = False
            refusal = None if sent else dispatch_hold.DispatchBlocked(DispatchRefusalReason.UNAVAILABLE)
        if refusal is not None:
            plan.dispatch_refusals.append(refusal)
            raise refusal
        if billable:
            plan.billable_requests.append(plan.token)

    def _refused_dispatch(self, segment_id: str, refusal: DispatchRefusalReason, job: dict) -> UnitOutcome:
        """Settle a pending unit's refused send: deleted audio leaves the queue, anything undecided waits."""
        if refusal == DispatchRefusalReason.DELETED:
            if not self.protocol.retire_deleted(segment_id, self.clock()):
                return UnitOutcome('done', 'superseded')
            self._log('discarded', 'audio_deleted')
            return UnitOutcome('discarded', 'privacy_blocked')
        if refusal != DispatchRefusalReason.UNAVAILABLE and not job.get(CUT_FIELD):
            self.protocol.mark_cut(segment_id, True)
        return self._dispatch_wait(refusal)

    def _dispatch_wait(self, refusal: DispatchRefusalReason) -> UnitOutcome:
        """Wait longer after each refusal in a row."""
        return UnitOutcome(
            'deferred',
            'not_due',
            self.clock() + dispatch_hold.wait_seconds(self.dispatch_streak),
            defer_cause=dispatch_hold.cause(refusal, self.dispatch_streak),
        )

    def _give_back(
        self, segment_id: str, token: str, refusal: DispatchRefusalReason, *, unsent_only: bool = False
    ) -> UnitOutcome | None:
        """Remove an attempt whose request never left, so the unit is pending and unbilled. None when done.

        When the write fails the intent stays unsent, so a later delivery tries again (``_reconcile``).
        ``unsent_only``: the caller is not the attempt's own worker, which may still send it.
        """
        try:
            settled = self.protocol.settle(
                segment_id,
                token,
                self.clock(),
                failure={'stage': 'provider', 'reason': 'operation_failed'},
                admission_refused=True,
                unsent_only=unsent_only,
            )
        except ProjectionBlocked:
            raise
        except Exception as error:
            if isinstance(error, BatchPrivacyBlocked) and error.reason not in _TRANSIENT_FENCES:
                raise
            logger.warning('event=batch_provider_give_back outcome=retry exception_type=%s', type(error).__name__)
            return self._dispatch_wait(refusal)
        return None if settled else UnitOutcome('done', 'superseded')

    def _call_sync(self, plan: _Call) -> dict | RecoveryFailure:
        if plan.failure is not None or plan.inspected is None:
            failure = plan.failure or {'stage': 'provider', 'reason': 'operation_failed'}
            return RecoveryFailure(failure['stage'], failure['reason'])
        if plan.skip_vendor or not plan.inspected[2]:
            return silence_payload(plan.inspected[1])
        # SCA-3508 (c'): privacy check before the vendor call; a refusal raises BatchPrivacyBlocked. Inside the
        # scope each vendor request rechecks once the permit is 5 s old; the drain count holds until it ends.
        try:
            permit = batch_privacy_cert.precall_for_item(self.protocol.store, plan.item)
        except Exception:
            return _AdmissionRefused('provider', 'operation_failed')
        from utils.stt.allowance_session import Operation, current

        scope = Operation(
            plan.item.owner_id,
            'batch_provider',
            operation=f'batch-unit:{plan.segment_id}',
            seconds=plan.item.duration_seconds,
            billing_period=plan.allowance_period,
        )
        scope_token = current.set(scope)
        try:
            with permit, admission.attempt(plan.token, dispatch_check=partial(self._check_dispatch, plan)):
                return self.stt(plan.item, plan.route.language, plan.inspected, service=plan.service)
        except BatchPrivacyBlocked:
            raise
        except RecoveryFailure as error:
            return error
        except Exception as error:
            if error is permit.denied:
                raise  # authority could not be verified at dispatch: as at the pre-call
            return RecoveryFailure('provider', 'operation_failed')
        finally:
            scope.closed = True
            current.reset(scope_token)

    async def _call_async(self, plan: _Call) -> dict | RecoveryFailure:
        vendor_input = plan.inspected
        if (
            self.stt_async is None
            or plan.failure is not None
            or not plan.inspected
            or vendor_input is None
            or plan.skip_vendor
            or not plan.inspected[2]
        ):
            return self._call_sync(plan)
        from utils.executors import db_executor, run_blocking

        # Off the event loop; each vendor request rechecks once the permit is 5 s old.
        try:
            permit = await run_blocking(
                db_executor, batch_privacy_cert.precall_for_item, self.protocol.store, plan.item
            )
        except Exception:
            return _AdmissionRefused('provider', 'operation_failed')
        from utils.stt.allowance_session import Operation, current

        scope = Operation(
            plan.item.owner_id,
            'batch_provider',
            operation=f'batch-unit:{plan.segment_id}',
            seconds=plan.item.duration_seconds,
            billing_period=plan.allowance_period,
        )
        scope_token = current.set(scope)
        try:
            # The vendor call runs on this event loop (no executor thread), so the
            # permit's drain count ends only when the call itself has ended.
            with permit, admission.attempt(plan.token, dispatch_check=partial(self._check_dispatch, plan)):
                return await self.stt_async(plan.item, plan.route.language, vendor_input, service=plan.service)
        except BatchPrivacyBlocked:
            raise
        except RecoveryFailure as error:
            return error
        except Exception as error:
            if error is permit.denied:
                raise  # authority could not be verified at dispatch: as at the pre-call
            return RecoveryFailure('provider', 'operation_failed')
        finally:
            scope.closed = True
            current.reset(scope_token)

    # -- phases -----------------------------------------------------------------------------------

    def _prepare(self, segment_id: str) -> UnitOutcome | _Call:
        slots: dict[str, float] = {}
        try:
            plan = self._prepare_call(segment_id, slots)
            if isinstance(plan, _Call):
                slots.pop(plan.service, None)  # the driver now owns this generation
            return plan
        finally:
            for service, lease in slots.items():
                self._release_slot(segment_id, service, lease)

    def _prepare_call(self, segment_id: str, slots: dict[str, float]) -> UnitOutcome | _Call:
        streak = self.slot_streak
        if streak is not None and slot_precheck.may_skip_fence(streak):
            waiting = self._still_full(segment_id, streak)
            if waiting is not None:
                return waiting
        job = self.protocol.read(segment_id)
        if job.get('state') not in STAGE_STATES:
            return UnitOutcome('done', 'superseded')
        item = WorkItem(**{field.name: job[field.name] for field in fields(WorkItem) if field.name in job})
        route = SttRoute(**job['stt_route'])
        if job['state'] == RUNNING:
            return self._reconcile(segment_id, job, item, route)
        redriven = job['state'] == VENDOR_HELD
        if redriven:
            waiting = self._held(segment_id, job)
            if waiting is not None:
                return waiting
            job = self.protocol.read(segment_id)
            if job.get('state') != PENDING:
                return UnitOutcome('done', 'superseded')
        # Pre-rollover stock bills its capture month, never this month's allowance (SCA-6157).
        legacy = legacy_period(job)
        # Neither waiver below lifts the no-server-text list: its owners always take the check, which refuses.
        stopped = server_text.refused(item.owner_id)
        # A BYOK unit was funded at admission; the keyless re-check would hold it forever.
        if route.provider_reason == 'byok' and not stopped:
            record_decision(DispatchPath.BATCH_PROVIDER, True, DispatchReason.BYOK)
        elif legacy is not None and not stopped:
            record_decision(DispatchPath.BATCH_PROVIDER, True, DispatchReason.LEGACY_PERIOD)
        else:
            funding_now = self.clock()
            decision = self.allowed(item.owner_id, item.duration_seconds, route.provider_service)
            wait = funding_retry_seconds(decision, job=job, now=funding_now)
            if wait is not None:
                retry_at = funding_now + wait
                self.protocol.invalidate_eligibility(segment_id, eligible_at=retry_at)
                durable_hold = isinstance(decision, tuple) and decision[1] in _DURABLE_DENIALS
                return UnitOutcome(
                    'deferred', 'not_due', retry_at, defer_cause='funding_hold' if durable_hold else None
                )
        attempts = attempts_of(job)
        candidates = self._candidates(route)
        open_services = [service for service in candidates if _can_attempt(attempts, service)]
        if open_services and not any(
            self._take_slot(
                service,
                segment_id,
                slots,
                idle_only=ambient.late(job),
                rank=admission.rank(job),
                adopt=bool(job.get('vendor_overflow')) and service == route.provider_service and not attempts,
            )
            for service in open_services
        ):
            # Every vendor this unit may use is full: wait for a slot before reading its audio, so
            # a slot wait costs no download, decode or inspection.
            return self._slot_wait(open_services[0])
        # Before the download, the inspection and any fleet reservation: a blocked unit costs none of them.
        refusal = dispatch_hold.refusal(self.protocol.store, item, job)
        if refusal is not None:
            vendor_metrics.dispatch_blocked(refusal.outcome)
            if not refusal.inside_live:
                return self._refused_dispatch(segment_id, refusal.outcome, job)
        elif job.get(CUT_FIELD):
            # It may answer again, so the owner's later audio stops passing it before the download.
            self.protocol.mark_cut(segment_id, False)
        edge = refusal
        if refusal is not None:
            # Still deleted at the longest length the decoder accepts? If not, live audio may follow the cut.
            longest = item.duration_seconds + AUDIO_DURATION_TOLERANCE_SECONDS
            edge = dispatch_hold.refusal(self.protocol.store, item, job, seconds=longest)
            if edge is not None and not edge.inside_live and edge.outcome != DispatchRefusalReason.SPAN_OVERLAP:
                return self._refused_dispatch(segment_id, edge.outcome, job)
        inspected, failure = None, None
        if edge is None or not edge.inside_live:
            try:
                inspected = self.inspect(item, self.artifacts.fetch_audio(item))
            except RecoveryFailure as error:
                failure = {'stage': error.stage, 'reason': error.reason}
            except NotFound:
                if refusal is None:
                    raise
                # Erased with the deletion: no live audio is left to wait for.
            if refusal is not None and inspected is not None:
                # Its declared time is deleted. The decoded length says whether live audio follows the cut.
                refusal = dispatch_hold.refusal(self.protocol.store, item, job, seconds=inspected[1])
                if refusal is not None and not refusal.inside_live:
                    return self._refused_dispatch(segment_id, refusal.outcome, job)
        if refusal is not None and failure is None:
            # The recording lives on without this piece, so its upload must still complete:
            # answer it with no words and no vendor call, as silence is.
            inspected = (b'', item.duration_seconds, [])
        # Download/inspection can queue behind other work. Recheck before the
        # one durable provider intent; denial must leave it unspent.
        if (route.provider_reason != 'byok' and legacy is None) or server_text.refused(item.owner_id):
            funding_now = self.clock()
            decision = self.allowed(item.owner_id, item.duration_seconds, route.provider_service)
            wait = funding_retry_seconds(decision, job=job, now=funding_now)
            if wait is not None:
                retry_at = funding_now + wait
                self.protocol.invalidate_eligibility(segment_id, eligible_at=retry_at)
                durable_hold = isinstance(decision, tuple) and decision[1] in _DURABLE_DENIALS
                return UnitOutcome(
                    'deferred', 'not_due', retry_at, defer_cause='funding_hold' if durable_hold else None
                )
        if not open_services:
            # Only after a failover back to pending: every permitted vendor is spent or forbidden.
            reason = (job.get('provider_intent') or {}).get('failure') or {
                'stage': 'provider',
                'reason': 'provider_failed',
            }
            speech = _speech_seconds(inspected) if failure is None else None
            if self.protocol.terminal(segment_id, self.clock(), reason, measured_held_vad_speech_seconds=speech):
                self._log('failed_held', reason['reason'])
            return UnitOutcome('done', 'processed', provider_reason='provider_failed')
        skip_vendor = failure is None and _skips_vendor(inspected)
        measurement = _vad_measurement(inspected) if inspected is not None and not skip_vendor else None
        token = uuid4().hex
        if failure is not None or inspected is None or skip_vendor or (not admission.epoch() and not self._armed()):
            # No vendor call (invalid audio, or strict-VAD silence), or routing not armed: the
            # admitted vendor, no health gate, no hold (pre-D semantics). It still needs its slot.
            service = open_services[0]
            if not self._take_slot(service, segment_id, slots, idle_only=ambient.late(job), rank=admission.rank(job)):
                return self._slot_wait(service)
        else:
            # A vendor that just refused unbilled (429, credits, client breaker) is not re-called on
            # the immediate failover delivery: another vendor, or vendor_held until the redrive.
            last = attempts[-1] if attempts else None
            refused = last if last and last.outcome in contracts.UNBILLED_OUTCOMES and not redriven else None
            service = self._healthy(segment_id, job, open_services, slots, refused, token=token)
            if isinstance(service, UnitOutcome):
                return service
        try:
            started = self.protocol.start(
                segment_id,
                token,
                self.clock(),
                service,
                measured_vad_speech_seconds=_speech_seconds(inspected) if failure is None and refusal is None else None,
                # Same condition _call_sync uses to answer silence without a vendor call.
                attempt_vad=measurement,
                vendor_skipped=skip_vendor,
                legacy_usage_period=legacy,
            )
        except AttemptRefused:
            # Read-to-mint race on the attempt list; never mint past the bounds. Re-evaluate later.
            vendor_metrics.paid_intent_violation(service)
            return UnitOutcome('deferred', 'not_due', self.clock() + FUNDING_RETRY_SECONDS)
        if started is None:
            return UnitOutcome('done', 'superseded')
        if started['provider_intent']['token'] != token:
            return self._reconcile(segment_id, started, item, route)
        if service != route.provider_service:
            vendor_metrics.failover(route.provider_service, service)

        def read_intake(tx):
            # Recheck after the intent CAS on the final read before handing
            # the plan to either vendor driver. Tag writes also require drain.
            check_record_retention(tx, started)
            binding = started.get('projection_binding') or {}
            return tx.get('intakes', binding.get('job_id', 'missing')) or {}

        intake = self.protocol.store.run(read_intake)
        return _Call(
            segment_id,
            item,
            route,
            token,
            service,
            inspected,
            started['provider_intent'],
            failure,
            tuple(candidates),
            slots.get(service),
            allowance_period=legacy or stamped_period(started) or intake.get('usage_period'),
            skip_vendor=skip_vendor,
            dispatch_job=started,
        )

    def _finish(self, plan: _Call, response: dict | RecoveryFailure, latency: float | None = None) -> UnitOutcome:
        segment_id, item, route, token = plan.segment_id, plan.item, plan.route, plan.token
        duration = item.duration_seconds
        refusal = plan.dispatch_refusals[-1] if plan.dispatch_refusals else None
        refused = isinstance(response, _AdmissionRefused)
        if refused and refusal is not None:
            waiting = self._give_back(segment_id, token, refusal.outcome)
            if refusal.inside_live and waiting is None:
                # The next delivery answers it without words before any vendor step.
                return UnitOutcome('deferred', 'not_due', self.clock())
            vendor_metrics.dispatch_blocked(refusal.outcome)
            return waiting or self._refused_dispatch(segment_id, refusal.outcome, {})
        if isinstance(response, dict):
            try:
                result_outcome(response)
            except RecoveryFailure as error:
                response = error
        if not isinstance(response, dict):
            failure = {'stage': response.stage, 'reason': response.reason}
            # A failed inspection never reached a vendor: ours, terminal, unbilled audio.
            outcome = attempt_outcome_for(response) if plan.failure is None else VendorAttemptOutcome.LOCAL_FAILURE
            audio = duration if plan.billable_requests else 0.0
            failover_to = plan.failover_to if failover_enabled() and self._armed() else ()
            settled = self.protocol.settle(
                segment_id,
                token,
                self.clock(),
                failure=failure,
                admission_refused=refused,
                attempt_outcome=outcome,
                audio_seconds=audio,
                failover_to=failover_to,
                measured_held_vad_speech_seconds=_speech_seconds(plan.inspected) if plan.failure is None else None,
            )
            if not settled:
                vendor_metrics.late_result(plan.service, 'ignored')
                return UnitOutcome('done', 'superseded')
            if refused:
                return UnitOutcome('deferred', 'not_due', self.clock() + FUNDING_RETRY_SECONDS)
            billed = 0.0 if outcome in contracts.UNBILLED_OUTCOMES else audio
            vendor_metrics.attempt(plan.service, outcome, billed, route=route)
            if billed > 0 and outcome != VendorAttemptOutcome.LOCAL_FAILURE:
                vendor_metrics.paid_vad(plan.service, plan.intent, route.language)
            vendor_metrics.overflow_attempt(route, plan.service, billed)
            if plan.failure is None:
                self._record_attempt(plan.service, outcome, latency, duration)
            if settled == 'failover':
                self._log('failover', failure['reason'])
                # Immediate redelivery picks the next healthy unpaid vendor, or parks in vendor_held.
                return UnitOutcome('deferred', 'not_due', self.clock())
            self._log('failed_held', failure['reason'])
            return UnitOutcome('done', 'processed', provider_reason='provider_failed')
        # A storage/commit failure leaves the intent running; the deterministic
        # encrypted object is reconciled by a later delivery without a vendor call.
        silence = response.get('outcome') == 'silence'
        outcome = VendorAttemptOutcome.SILENCE if silence else VendorAttemptOutcome.OK
        stage = 'persist'
        try:
            uri = self.artifacts.persist_recovery_result(item, response, token)
            stage = 'settle'
            settled = self.protocol.settle(
                segment_id,
                token,
                self.clock(),
                uri,
                outcome=result_outcome(response),
                attempt_outcome=outcome,
                audio_seconds=0.0 if silence else duration,
            )
        except BatchPrivacyBlocked:
            raise
        except Exception as error:
            log_result_held('provider', stage, exception_type=type(error).__name__)
            return UnitOutcome('retry', 'dependency_warming', provider_reason=route.provider_reason)
        if settled:
            vendor_metrics.attempt(plan.service, outcome, 0.0 if silence else duration, route=route)
            vendor_metrics.overflow_attempt(route, plan.service, 0.0 if silence else duration)
            if silence and plan.skip_vendor and plan.inspected and plan.inspected[2]:
                vendor_metrics.short_speech_skip(plan.service, duration)
            if not silence:
                vendor_metrics.paid_vad(plan.service, plan.intent, route.language)
                self._record_attempt(plan.service, outcome, latency, duration)
        else:
            log_result_held('provider', 'settle', reason='refused')
            # The attempt was settled elsewhere (abandoned, then failed over): never overwrite.
            vendor_metrics.late_result(plan.service, 'ignored')
        self._log('settled' if settled else 'superseded', 'none')
        return UnitOutcome('done', 'processed' if settled else 'superseded', provider_reason=route.provider_reason)

    # -- helpers ----------------------------------------------------------------------------------

    def _candidates(self, route: SttRoute) -> list[str]:
        """The admitted vendor first, then the table's other vendors when failover is on."""
        primary = route.provider_service
        candidates = [primary] if primary in _CALLABLE_SERVICES else []
        if failover_enabled() and self._armed():
            try:
                listed = self.failover_routes(route.language)
            except Exception:
                listed = ()
            candidates += [service for service in listed if service in _CALLABLE_SERVICES and service not in candidates]
        return candidates

    def _healthy(
        self,
        segment_id: str,
        job: dict,
        services: list[str],
        slots: dict[str, float],
        just_refused: VendorAttempt | None = None,
        *,
        token: str | None = None,
    ) -> str | UnitOutcome:
        """The first healthy service with a free in-flight slot; else wait for a slot, or park the
        unit in vendor_held waiting for the refused ones."""
        refused: list[tuple[str, VendorHealthReason]] = []
        full: list[str] = []
        for service in services:
            if just_refused is not None and service == just_refused.service:
                allowed, reason = False, _REFUSAL_HEALTH[just_refused.outcome]
            else:
                try:
                    # The slot first: a full vendor is not unhealthy (try the next one, else wait for
                    # a slot), and the half-open probe ``allows`` may hand out must lead to a call.
                    if not self._take_slot(
                        service, segment_id, slots, idle_only=ambient.late(job), rank=admission.rank(job)
                    ):
                        full.append(service)
                        continue
                    allowed, reason = self.health.allows(service)
                    reserve = getattr(self.health, 'reserve', None)
                    if allowed and reserve is not None:
                        # Slice C: count the unit against the vendor's daily cap and month budget
                        # before the mint (never inside a retried transaction body). A cap is
                        # unhealthy, not an error: try the next vendor, else hold. The slot is
                        # taken first, so a unit waiting for a slot never spends the cap.
                        allowed, reason = reserve(
                            service,
                            float(job.get('duration_seconds') or 0.0),
                            **({'token': token} if admission.epoch() else {}),
                        )
                except Exception:
                    allowed, reason = False, VendorHealthReason.STATE_UNAVAILABLE
            if allowed:
                return service
            self._release_slot(segment_id, service, slots.pop(service, None))
            refused.append((service, reason))
        now = self.clock()
        if full:
            return self._slot_wait(full[0])
        previous = job.get(HOLD_FIELD) or {}
        hold = VendorHold(
            reason=_HOLD_REASONS.get(refused[0][1], VendorHoldReason.NO_HEALTHY_VENDOR),
            held_at=float(previous.get('held_at', now)) if previous else now,
            redrive_at=now + held_redrive_seconds(),
            redrives=int(previous.get('redrives', 0)) if previous else 0,
            waiting_for=tuple(service for service, _ in refused),
        )
        if not self.protocol.hold(segment_id, hold):
            return UnitOutcome('done', 'superseded')
        vendor_metrics.hold_transition(VendorHoldOutcome.HELD)
        self._log('vendor_held', hold.reason.value)
        return UnitOutcome('deferred', 'not_due', hold.redrive_at, defer_cause='vendor_hold')

    def _held(self, segment_id: str, job: dict) -> UnitOutcome | None:
        """A held unit's delivery: redrive when due (or early when a waited-for vendor is back);
        otherwise defer to ``redrive_at``. Returns None once the unit is pending again."""
        now = self.clock()
        try:
            hold = VendorHold.from_dict(job[HOLD_FIELD])
        except (KeyError, TypeError, ValueError):
            hold = None  # malformed hold: redrive now rather than park it unmeasured
        if hold is not None:
            if not held_redrive_enabled():
                # Parked: no redrive and no new redrive_at, so the hold goes stale after the grace
                # and guards measure it as a wedge instead of excluding it.
                return UnitOutcome(
                    'deferred', 'not_due', max(hold.redrive_at, now) + held_redrive_seconds(), defer_cause='vendor_hold'
                )
            early = any(self._allows_quietly(service) for service in hold.waiting_for)
            if now < hold.redrive_at and not early:
                return UnitOutcome('deferred', 'not_due', hold.redrive_at, defer_cause='vendor_hold')
        if self.protocol.redrive(segment_id, now) is None:
            return UnitOutcome('done', 'superseded')
        vendor_metrics.hold_transition(VendorHoldOutcome.REDRIVEN)
        self._log('redriven', hold.reason.value if hold else 'malformed_hold')
        return None

    def _still_full(self, segment_id: str, streak: int) -> UnitOutcome | None:
        """slot_precheck: wait again while every vendor this pending unit may use is full, else None."""
        full = getattr(self.health, 'slots_full', None)
        if full is None:
            return None
        try:
            job = self.protocol.peek(segment_id)
            if job.get('state') != PENDING:
                return None
            attempts = attempts_of(job)
            services = [s for s in self._candidates(SttRoute(**job['stt_route'])) if _can_attempt(attempts, s)]
        except Exception:
            return None
        if services and all(full(service, segment_id) for service in services):
            return self._slot_wait(services[0], slot_precheck.unfenced_cause(streak))
        return None

    def _slot_wait(self, service: str, cause: str = slot_precheck.SLOT_WAIT_CAUSE) -> UnitOutcome:
        """Every vendor with capacity for this unit is busy: keep it pending (not held, not failed)
        and look again shortly; the overflow pump only moves units into free slots."""
        vendor_metrics.slot_wait(service)
        return UnitOutcome(
            'deferred',
            'not_due',
            self.clock() + SLOT_RETRY_SECONDS * (1 + random.random()),
            defer_cause=cause,
        )

    def _armed(self) -> bool:
        try:
            return bool(self.armed())
        except Exception:
            return False

    def _take_slot(
        self,
        service: str,
        segment_id: str,
        slots: dict[str, float],
        *,
        adopt: bool = False,
        idle_only: bool = False,
        rank: int = 2,
    ) -> bool:
        acquire = getattr(self.health, 'acquire_slot', None)
        if acquire is None:
            return True
        lease = acquire(
            service,
            segment_id,
            adopt=adopt,
            expected_lease=slots.get(service),
            **({'rank': rank} if admission.epoch() else {}),
            **({'idle_only': True} if idle_only else {}),
        )
        if lease:
            slots[service] = lease
        return lease is not None

    def _release_slot(self, segment_id: str, service: str, lease: float | None) -> None:
        if lease is not None:
            getattr(self.health, 'release_reservation')(service, segment_id, lease)

    def _release_call_slot(self, plan: _Call) -> None:
        self._release_slot(plan.segment_id, plan.service, plan.slot_lease)

    def _allows_quietly(self, service: str) -> bool:
        # Never the half-open probe (slice C ``peek``): it belongs to the mint in ``_healthy``; one
        # spent here makes no call, so an open breaker would never close and holds never drain.
        try:
            return bool(getattr(self.health, 'peek', self.health.allows)(service)[0])
        except Exception:
            return False

    def _record_attempt(
        self, service: str, outcome: VendorAttemptOutcome, latency: float | None, audio: float | None = None
    ) -> None:
        """Feed a settled vendor attempt to slice C's breaker windows, when the health has them."""
        record = getattr(self.health, 'record_attempt', None) if self._armed() else None
        if record is None:
            return
        try:
            record(service, outcome, latency_seconds=latency, audio_seconds=audio)
        except Exception:
            pass

    def _reconcile(self, segment_id: str, job: dict, item: WorkItem, route: SttRoute) -> UnitOutcome:
        intent = job['provider_intent']
        sent = item.duration_seconds
        recovered = self.artifacts.recover_result(item, intent['token'])
        if recovered is not None:
            uri, payload = recovered
            outcome = result_outcome(payload)
            silence = outcome == 'silence'
            try:
                settled = self.protocol.settle(
                    segment_id,
                    intent['token'],
                    self.clock(),
                    uri,
                    outcome=outcome,
                    attempt_outcome=VendorAttemptOutcome.SILENCE if silence else VendorAttemptOutcome.OK,
                    audio_seconds=0.0 if silence else sent,
                )
            except ResultReservationUnavailable:
                pass  # Continue through missing-result reconciliation.
            else:
                if settled:
                    vendor_metrics.late_result(intent['service'], 'reconciled')
                    if not silence:
                        vendor_metrics.paid_vad(intent['service'], intent, route.language)
                    # A billed result saved before a failed settle is still overflow spend.
                    vendor_metrics.overflow_attempt(route, intent['service'], 0.0 if silence else sent)
                    if intent.get('vendor_skipped') and (intent.get('measured_vad_speech_seconds') or 0) > 0:
                        # A short-speech skip whose silence result was saved before its settle failed:
                        # count the unbilled audio once, as the direct and abandoned-intent paths do.
                        vendor_metrics.short_speech_skip(intent['service'], item.duration_seconds)
                return UnitOutcome('done', 'processed' if settled else 'superseded')
        owned_since = intent.get('sent_at') or intent['started_at']
        age = self.clock() - owned_since
        if age > ABANDON_SECONDS and _vendor_skipped(intent):
            return self._settle_skipped_silence(segment_id, intent, item, route)
        if age > ABANDON_SECONDS and 'sent_at' in intent and intent['sent_at'] is None:
            # Refused, failed or lost before its billable request. An older intent has no such mark.
            unavailable = DispatchRefusalReason.UNAVAILABLE
            waiting = self._give_back(segment_id, intent['token'], unavailable, unsent_only=True)
            if waiting is not None and waiting.reason == 'superseded':
                return self._dispatch_wait(unavailable)  # Read it again: it may have been sent just now.
            return waiting or UnitOutcome('deferred', 'not_due', self.clock())
        if age > ABANDON_SECONDS:
            failure = {'stage': 'provider', 'reason': 'abandoned_running'}
            # No strict-VAD speech means _call_sync answered silence locally: no vendor call, so
            # nothing was sent or billed (attempt audio, vendor audio metrics and overflow spend).
            sent = 0.0 if intent.get('measured_vad_speech_seconds') == 0 else sent
            now, staged_at = self.clock(), staged_enqueue(job)
            # A paid failover needs the original input: kept (#27930), or inside its lifecycle after job-side repair.
            kept = staged_at is not None and not age_deleted(job)
            has_input = kept or now - (staged_at or job.get('enqueued_at', now)) < LIFECYCLE_SECONDS
            can_fail_over = has_input and failover_enabled() and self._armed()
            settled = self.protocol.settle(
                segment_id,
                intent['token'],
                now,
                failure=failure,
                attempt_outcome=VendorAttemptOutcome.ABANDONED,
                audio_seconds=sent,
                failover_to=tuple(self._candidates(route)) if can_fail_over else (),
            )
            if not settled:
                return UnitOutcome('done', 'superseded')
            vendor_metrics.attempt(intent['service'], VendorAttemptOutcome.ABANDONED, sent, route=route)
            if sent > 0:
                vendor_metrics.paid_vad(intent['service'], intent, route.language)
            vendor_metrics.overflow_attempt(route, intent['service'], sent)
            self._record_attempt(intent['service'], VendorAttemptOutcome.ABANDONED, None)
            if settled == 'failover':
                self._log('failover', 'abandoned_running')
                return UnitOutcome('deferred', 'not_due', self.clock())
            self._log('failed_held', 'abandoned_running')
            return UnitOutcome('done', 'processed', provider_reason='provider_failed')
        return UnitOutcome('deferred', 'lease_held', owned_since + ABANDON_SECONDS)

    def _settle_skipped_silence(self, segment_id: str, intent: dict, item: WorkItem, route: SttRoute) -> UnitOutcome:
        """An abandoned intent whose strict VAD found no speech never reached the vendor.

        Its result is the same local silence the first delivery computed before its save failed:
        persist and settle that silence under the intent's token. It is not an ABANDONED vendor
        attempt, so it records no health failure (a burst cannot open a healthy vendor's breaker)
        and bills no audio.
        """
        stage = 'persist'
        try:
            payload = silence_payload(item.duration_seconds)
            uri = self.artifacts.persist_recovery_result(item, payload, intent['token'])
            stage = 'settle'
            settled = self.protocol.settle(
                segment_id,
                intent['token'],
                self.clock(),
                uri,
                outcome=result_outcome(payload),
                attempt_outcome=VendorAttemptOutcome.SILENCE,
                audio_seconds=0.0,
            )
        except BatchPrivacyBlocked:
            raise
        except Exception as error:
            log_result_held('provider', stage, exception_type=type(error).__name__)
            return UnitOutcome('retry', 'dependency_warming', provider_reason=route.provider_reason)
        if settled:
            vendor_metrics.attempt(intent['service'], VendorAttemptOutcome.SILENCE, 0.0, route=route)
            if (intent.get('measured_vad_speech_seconds') or 0) > 0:
                # A short-speech skip (spans under the threshold), not true silence.
                vendor_metrics.short_speech_skip(intent['service'], item.duration_seconds)
        self._log('settled' if settled else 'superseded', 'skipped_silence')
        return UnitOutcome('done', 'processed' if settled else 'superseded', provider_reason=route.provider_reason)

    @staticmethod
    def _log(outcome: str, reason: str) -> None:
        try:
            logger.info('event=batch_provider_stt outcome=%s reason=%s', outcome, reason)
        except Exception:
            pass


# --- queue consumer (contract (a): kind provider_stt, role workers) -----------------------------

RETRY_SECONDS = 30.0


def _service_stage() -> ProviderSttStage:
    # Deferred: the batch store namespace and artifact bucket are resolved per host stage.
    from database.batch_pipeline_shadow_hook import shadow_from_env
    from database.batch_pipeline_store import FirestoreStore
    from utils.batch_pipeline.artifact_policy import artifacts_for
    from utils.batch_pipeline.route_selection import serving_health
    from utils.sync.stage import current_stage

    stage = current_stage()
    store = shadow_from_env(FirestoreStore(f'batch_pipeline_{stage}'))  # A2 seam: provider-STT writes
    # The vendor health admission selection also uses: slice C reading the served table's caps.
    return ProviderSttStage(store, artifacts_for(store), health=serving_health(), stage=stage)


class ProviderSttConsumer:
    """Push consumer: one outbox row per provider unit, keyed by its segment id."""

    kind: ClassVar[OutboxKind] = OutboxKind.PROVIDER_STT
    role: ClassVar[Role] = Role.WORKERS
    # No heartbeat: one vendor call per delivery. Longer than the 1500s dispatch deadline.
    lease_seconds: ClassVar[float] = 1800.0
    heartbeat_seconds: ClassVar[float] = 0.0

    def __init__(
        self,
        stage_factory: Callable[[], ProviderSttStage] = _service_stage,
        clock=time.time,
        *,
        settled: Callable[[str], None] | None = None,
        pump: Callable[[ProviderSttStage], Any] | None = None,
    ):
        self.stage_factory, self.clock = stage_factory, clock
        # Called with the owner id after a delivery that changed the owner's merge order (a result,
        # or a terminal unit leaving it), so the host can wake that owner's ordered merge. Only the
        # serving route passes one; a hint, never a dependency of the delivery.
        self.settled = settled
        # Called with the stage after every delivery (one may have freed a vendor slot): the
        # serving route passes the GPU-overflow pump, which paces itself fleet-wide. A hint too.
        self.pump = pump

    def _wake_merge(self, owner_id: str, unit: UnitOutcome) -> None:
        # A unit that settled, was deleted or waits on deleted time no longer holds the owner's later audio.
        passed = unit.outcome == 'discarded' or (unit.defer_cause or '').startswith('dispatch_span_')
        if self.settled is None or not (passed or (unit.outcome, unit.reason) == ('done', 'processed')):
            return
        try:
            self.settled(owner_id)
        except Exception as error:
            logger.warning(
                'event=batch_provider_stt action=merge_wake outcome=failed exception_type=%s', type(error).__name__
            )

    def _segment(self, claim: Claim) -> str | None:
        segment_id = claim.payload.get('segment_id')
        if not isinstance(segment_id, str) or not segment_id or segment_id != claim.row_id:
            return None
        return segment_id

    def _result(self, unit: UnitOutcome) -> Result:
        if unit.outcome == 'retry':
            return Result(Outcome.RETRY, RetryReason(unit.reason), self.clock() + RETRY_SECONDS)
        outcome = {'done': Outcome.DONE, 'deferred': Outcome.DEFERRED, 'discarded': Outcome.DISCARDED}[unit.outcome]
        return Result(outcome, ConsumerReason(unit.reason), unit.available_at, defer_cause=unit.defer_cause)

    def process(self, claim: Claim, heartbeat: Callable[[], bool]) -> Result:
        segment_id = self._segment(claim)
        if segment_id is None:
            # A malformed row can never succeed; close it rather than re-wake it forever.
            return Result(Outcome.DISCARDED, ConsumerReason.UNKNOWN)
        stage = self.stage_factory()
        stage.slot_streak = slot_precheck.unfenced_streak(claim)
        stage.dispatch_streak = dispatch_hold.previous(claim)
        return self._result(stage.run(segment_id))

    async def process_async(
        self, claim: Claim, heartbeat: Callable[[], bool], run_sync: Callable[..., Awaitable[Any]]
    ) -> Result:
        segment_id = self._segment(claim)
        if segment_id is None:
            return Result(Outcome.DISCARDED, ConsumerReason.UNKNOWN)
        stage = await run_sync(self.stage_factory)
        stage.slot_streak = slot_precheck.unfenced_streak(claim)
        stage.dispatch_streak = dispatch_hold.previous(claim)
        unit = await stage.run_async(segment_id, run_sync)
        self._wake_merge(claim.owner_id, unit)
        if self.pump is not None:
            try:
                await run_sync(self.pump, stage)
            except Exception as error:
                logger.warning(
                    'event=batch_provider_stt action=overflow_pump outcome=failed exception_type=%s',
                    type(error).__name__,
                )
        return self._result(unit)
