"""Additive dispatch provenance, independent of root usage and unit projection."""

from enum import StrEnum

from prometheus_client import Counter, Gauge, Histogram
from config.plan_catalog import allocation_limit
from config.stt_cap_dispatch import execution_admission_configured as enabled
from config.stt_cap_dispatch import recovery_cohort_state
import logging

from utils.observability.reasons import CloudAdmissionReason, ReasonFamily, reason_label

CLOUD_ADMISSION_SHADOW = Counter(
    'omi_cloud_admission_shadow_total',
    'Shadow transcription allowance decisions before cloud admission enforcement',
    ['reason'],
)


def record_cloud_admission_shadow(reason: str) -> None:
    try:
        CLOUD_ADMISSION_SHADOW.labels(
            reason=reason_label(ReasonFamily.CLOUD_ADMISSION, reason, CloudAdmissionReason)
        ).inc()
    except Exception:
        logger.warning('event=cloud_admission_shadow outcome=metric_unavailable')


CLOUD_ADMISSION_REFUSALS = Counter(
    'omi_cloud_admission_enrolled_refusals_total',
    'Refusals of users enrolled in cloud admission, by reason and the answer they received',
    ['reason', 'answer', 'scope'],
)
_REFUSAL_ANSWERS = frozenset({'kept_on_device', '429', 'listen_refused'})


def record_cloud_admission_refusal(reason: str, answer: str, scope: str) -> None:
    try:
        CLOUD_ADMISSION_REFUSALS.labels(
            reason=reason_label(ReasonFamily.CLOUD_ADMISSION, reason, CloudAdmissionReason),
            answer=answer if answer in _REFUSAL_ANSWERS else 'unknown',
            scope=scope if scope in ('named', 'percent', 'full') else 'unknown',
        ).inc()
    except Exception:
        logger.warning('event=cloud_admission_refusal outcome=metric_unavailable')


PHONE_FIRST_UPLOADS = Counter(
    'omi_sync_phone_first_uploads_total',
    'Sync uploads that reached the allowance decision, by plan and X-Omi-Phone-First header; retries count again',
    ['plan', 'header'],
)


def record_phone_first_upload(allowance, phone_first: bool) -> None:
    """Fleet phone-first adoption from the allowance already resolved; counts with the gate off, reads nothing.

    Only Basic carries Basic's finite limit. No resolved limit (a lookup failure) is ``unknown``.
    """
    try:
        limit = 0 if allowance is None else allowance.limit_seconds
        plan = 'unknown' if limit == 0 else 'basic' if limit == allocation_limit('basic', 'transcription') else 'other'
        PHONE_FIRST_UPLOADS.labels(plan=plan, header='present' if phone_first else 'absent').inc()
    except Exception:
        logger.warning('event=sync_phone_first_upload outcome=metric_unavailable')


AUDIO_SECONDS = Counter(
    'omi_stt_cap_provider_audio_seconds',
    'Provider-accepted or cap-suppressed audio; never the legacy monthly usage counter',
    ['path', 'outcome', 'provider', 'allowance'],
)
BATCH_ADMISSION_STAGE_SECONDS = Histogram(
    'omi_batch_compute_admission_stage_seconds',
    'Admission substage wall time including executor wait; bounded stages, no identifiers',
    ['stage'],
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2, 4, 8),
)
CONFIG_ERRORS = Counter('omi_stt_cap_launch_config_errors', 'Invalid subscription launch configuration', ['reason'])
RECONCILIATION = Counter('omi_stt_cap_recovery_reconciliation', 'Held piece reconciliation transitions', ['outcome'])
COHORT_SOURCE = Gauge('omi_stt_cap_cohort_source', 'Active cohort source (one hot)', ['source'])
COHORT_PERCENT = Gauge('omi_stt_cap_cohort_percent', 'Active percentage; explicit UID members are not represented')
COHORT_REFRESH_FAILURES = Counter('omi_stt_cap_cohort_refresh_failures', 'Cohort refresh failures', ['reason'])
RECOVERY_COHORT_NARROWED = Gauge(
    'omi_stt_cap_recovery_cohort_narrowed', 'Recovery-only cohort configuration (one hot)', ['state']
)
for _state in ('unset', 'set', 'malformed'):
    RECOVERY_COHORT_NARROWED.labels(state=_state).set_function(
        lambda state=_state: int(recovery_cohort_state() == state)
    )
logger = logging.getLogger(__name__)


def record_reconciliation(outcome: str, hold_id: str, piece: str) -> None:
    if not enabled():
        return
    if outcome not in {'cleared_noncall', 'reconciled_ingested', 'redispatched', 'failed', 'settled_empty'}:
        raise ValueError('unknown reconciliation outcome')
    RECONCILIATION.labels(outcome=outcome).inc()
    logger.info('event=stt_cap_recovery_reconciliation outcome=%s hold_id=%s piece=%r', outcome, hold_id, piece)


def record_audio(path, outcome, provider, seconds, exhausted=False):
    provider = getattr(provider, 'value', provider)
    provider = provider if provider in {'deepgram', 'modulate', 'soniox', 'parakeet'} else 'unknown'
    if seconds > 0:
        AUDIO_SECONDS.labels(path, outcome, provider, 'exhausted' if exhausted else 'other').inc(seconds)


class DispatchPath(StrEnum):
    SYNC_V1 = 'sync_v1'
    SYNC_V2 = 'sync_v2'
    SYNC_SEGMENT = 'sync_segment'
    LANGUAGE_PROBE = 'sync_language_probe'
    EMPTY_RETRY = 'sync_empty_retry'
    MULTILINGUAL = 'sync_multilingual'
    BATCH_GPU = 'batch_gpu'
    BATCH_INTAKE = 'batch_intake'
    BATCH_PROVIDER = 'batch_provider'
    SPEECH_REDRIVE = 'batch_speech_redrive'
    QUARANTINE = 'batch_quarantine'


class DispatchReason(StrEnum):
    SCOPE_DISABLED = 'scope_disabled'
    CONSENT_DENIED = 'consent_denied'
    ALLOWANCE_EXHAUSTED = 'allowance_exhausted'
    BUDGET_EXHAUSTED = 'budget_exhausted'
    ALLOWANCE_UNAVAILABLE = 'allowance_unavailable'
    ACCESS_DENIED = 'access_denied'
    # The owner is on the no-server-text list (utils.stt.server_text).
    SERVER_TEXT_OFF = 'server_text_off'
    ENTITLED = 'entitled'
    BYOK = 'byok'
    # Pre-rollover batch stock billed to its capture month (SCA-6157).
    LEGACY_PERIOD = 'legacy_period'


DISPATCH_DECISIONS = Counter(
    'omi_stt_cap_dispatch_decisions',
    'Allowance decisions before offline provider spend; bounded labels, no account identifiers',
    ['path', 'outcome', 'reason'],
)


def record_decision(path: DispatchPath, allowed: bool, reason: DispatchReason) -> bool:
    # Enforce closed enums at the emitter; never label raw policy/error strings.
    DISPATCH_DECISIONS.labels(
        DispatchPath(path).value, 'allowed' if allowed else 'held', DispatchReason(reason).value
    ).inc()
    return allowed


def allowance_decision_reason(allowance) -> DispatchReason:
    return (
        DispatchReason.ENTITLED
        if allowance.managed
        else {
            'plan_allowance_exhausted': DispatchReason.ALLOWANCE_EXHAUSTED,
            'unlimited_v2_backfill_day_tx_hours_cap': DispatchReason.ALLOWANCE_EXHAUSTED,
            'allowance_unavailable': DispatchReason.ALLOWANCE_UNAVAILABLE,
            'usage_invalid': DispatchReason.ALLOWANCE_UNAVAILABLE,
        }.get(allowance.reason, DispatchReason.ACCESS_DENIED)
    )


def record_allowance_decision(path: DispatchPath, allowance) -> bool:
    return record_decision(path, allowance.managed, allowance_decision_reason(allowance))
