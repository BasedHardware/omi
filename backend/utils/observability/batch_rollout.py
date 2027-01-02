# LIFECYCLE: permanent
"""Application telemetry for the Go Batch rollback guard."""

import math
import os
from contextvars import ContextVar
from enum import StrEnum
from typing import Any, Mapping

from prometheus_client import Counter, Histogram

_REVISION = os.getenv('K_REVISION', '')

INTAKE = Counter(
    'omi_batch_rollout_intake_total',
    'Logical Batch upload admission attempts at the shared Python edge',
    ('engine', 'outcome', 'reason', 'serving_revision', 'refusal_cause'),
)
FAILURES = Counter(
    'omi_batch_rollout_failures_total',
    'Batch engine admission and custody failures',
    ('engine', 'reason', 'serving_revision'),
)
SESSION = Counter(
    'omi_batch_rollout_session_settlements_total',
    'First terminal settlement of a Batch first-summary obligation',
    ('engine', 'outcome', 'serving_revision'),
)
SESSION_ERROR_RECEIPT = 'batch_rollout_session_error_settled'
CLOSED_BUCKETS = (30, 60, 120, 180, 300, 600, 1800, 3600, 14400, 43200, 86400, 172800, 345600, 604800)
CLOSED_TO_SUMMARY = Histogram(
    'omi_batch_rollout_closed_to_summary_seconds',
    'First usable durable Batch summary after the verified capture close clock',
    ('engine', 'serving_revision'),
    buckets=CLOSED_BUCKETS,
)
CLOSE_CLOCK = Counter(
    'omi_batch_rollout_close_clock_total',
    'Close clock evidence at the first usable durable Batch summary',
    ('engine', 'outcome', 'serving_revision'),
)
# External (non-Step 0) Go admission sends after the cohort recheck, and those refused as
# sync-unavailable because the admission deadline passed first: deadline / attempted (SCA-9064).
EXTERNAL_SUBMIT = Counter(
    'omi_go_batch_external_submit_total',
    'External Go Batch admission submits attempted after the cohort recheck, and those not sent by the admission deadline',
    ('outcome', 'serving_revision'),
)
# Fresh sync admissions funded or flagged as BYOK, by engine: Release reads the Python share
# while GO_BATCH_BYOK_SYNC_PERCENT ramps (SCA-4373).
BYOK_INTAKE = Counter(
    'omi_batch_rollout_byok_intake_total',
    'Fresh BYOK sync upload admissions, by engine',
    ('engine', 'serving_revision'),
)
# Private correlation for the duration of a claim only. Never a label.
SUMMARY_COHORT: ContextVar[str | None] = ContextVar('go_summary_cohort', default=None)
SUMMARY_CALLBACK = Counter(
    'omi_go_summary_callback_total',
    'First usable summary commit observations sent to workerd',
    ('outcome', 'serving_revision'),
)
SUMMARY_SOURCE: ContextVar[tuple[str, float] | None] = ContextVar('batch_rollout_summary_source', default=None)

go_intake_ok = INTAKE.labels('go', 'ok', '', _REVISION, '')
python_byok_intake = BYOK_INTAKE.labels('python', _REVISION)
go_byok_intake = BYOK_INTAKE.labels('go', _REVISION)
# Sends that could not leave within the admission deadline after the cohort check (SCA-9064).
go_intake_deadline = INTAKE.labels('go', 'deadline', '', _REVISION, '')
go_external_submit_attempted = EXTERNAL_SUBMIT.labels('attempted', _REVISION)
go_external_submit_deadline = EXTERNAL_SUBMIT.labels('deadline', _REVISION)
go_admission_required = FAILURES.labels('python', 'go_admission_required', _REVISION)
invalid_engine_pin = FAILURES.labels('python', 'invalid_engine_pin', _REVISION)
custody_conflict = FAILURES.labels('python', 'custody_conflict', _REVISION)
handback_error = FAILURES.labels('python', 'handback_error', _REVISION)
# Why a handback attempt raised, from a closed set (no ids): see go_session_intake.handback_failure_reason.
HANDBACK_FAILURES = Counter(
    'omi_batch_handback_failures_total',
    'Handback attempts that raised, by bounded reason',
    ('reason', 'serving_revision'),
)
HANDBACK_FAILURE_REASONS = (
    'timeout',
    'connection',
    'auth',
    'malformed_reply',
    'http_status',
    'missing_receipt',
    'receipt_mismatch',
    'other_workerd',
    'other_local',
)
for _reason in HANDBACK_FAILURE_REASONS:
    HANDBACK_FAILURES.labels(_reason, _REVISION)


def handback_failure(reason: str) -> None:
    HANDBACK_FAILURES.labels(reason, _REVISION).inc()


for _engine in ('go', 'python'):
    CLOSED_TO_SUMMARY.labels(_engine, _REVISION)
    for _outcome in ('observed', 'missing_clock', 'finish_mismatch', 'invalid_clock'):
        CLOSE_CLOCK.labels(_engine, _outcome, _REVISION)
    for _outcome in ('ok', 'error'):
        SESSION.labels(_engine, _outcome, _REVISION)


def go_intake_error(reason: str):
    """Go admission failures by closed transport or validation reason."""
    return INTAKE.labels('go', 'error', reason, _REVISION, '')


class RefusalCause(StrEnum):
    READINESS = 'readiness'
    GRANT_EXPIRED = 'grant_expired'
    TRANSPORT = 'transport'
    PRIOR_CUSTODY = 'prior_custody'
    PIN_STATE = 'pin_state'
    COALESCING_RECEIPT = 'coalescing_receipt'
    ACCOUNT_POLICY = 'account_policy'
    OTHER = 'other'


def python_intake(outcome: str, reason: str, refusal_cause: RefusalCause | None = None):
    """Python admissions by why the upload stayed on Python (``intake.python_intake_reason``)."""
    cause = ''
    if outcome == 'ok' and reason == 'other':
        cause = refusal_cause.value if isinstance(refusal_cause, RefusalCause) else RefusalCause.OTHER.value
    return INTAKE.labels('python', outcome, reason, _REVISION, cause)


# A rare first refusal must be visible as an increase from zero across scrapes.
for _cause in RefusalCause:
    python_intake('ok', 'other', _cause)


def summary_cohort(payload: Mapping[str, Any]) -> str | None:
    if payload.get('go_summary_cohort') is not True or payload.get('effects_only') or payload.get('summary_seen'):
        return None
    session_id = payload.get('go_session_summary')
    return session_id if isinstance(session_id, str) else None


def summary_source(payload: Mapping[str, Any]) -> tuple[str, float] | None:
    engine = payload.get('batch_rollout_engine')
    accepted = payload.get('batch_rollout_accepted_at')
    if (
        engine not in ('python', 'go')
        or accepted is None
        or type(accepted) not in (float, int)
        or not math.isfinite(accepted)
        or accepted <= 0
        or payload.get('effects_only')
        or payload.get('summary_seen')
        or payload.get('summary_seen_by')
    ):
        return None
    return engine, accepted


def observe_byok_intake(engine: str, request_keys: bool, user: Mapping[str, Any]) -> None:
    """Count a fresh admission in the BYOK refusals' population: request keys, or BYOK active or unknown."""
    byok = user.get('byok', {})
    if request_keys or not isinstance(byok, Mapping) or byok.get('active', False) is not False:
        BYOK_INTAKE.labels(engine, _REVISION).inc()


def observe_summary_callback(outcome: str) -> None:
    SUMMARY_CALLBACK.labels(outcome, _REVISION).inc()


def observe_session(engine: str, outcome: str) -> None:
    SESSION.labels(engine, outcome, _REVISION).inc()


def observe_closed_to_summary(engine: str, outcome: str, seconds: float | None) -> None:
    CLOSE_CLOCK.labels(engine, outcome, _REVISION).inc()
    if seconds is not None:
        CLOSED_TO_SUMMARY.labels(engine, _REVISION).observe(seconds)
