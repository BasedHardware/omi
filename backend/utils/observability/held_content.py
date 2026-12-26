"""Held-content ramp signals. Labels are closed sets and never identify a person.

Counters are armed at import so a quiet process still exports zero. Fleet gauges
are NaN until the redrive scheduler publishes one snapshot. Read each gauge
from the replica whose snapshot timestamp is newest. Do not sum() them, and do
not max() the gauge itself: a previous replica can still export an older value.

Pending stock is the census count, not a fleet gauge here:
``omi_batch_pipeline_census_state_units{machine="cap_hold",state="held"}``
(ruling: reuse the census COUNT). When pending holds exist and none has a
positive listed_at, oldest age is the sentinel -1. Age 0 is an empty
population, or a dated hold listed at the snapshot clock.
"""

from collections import deque
from datetime import datetime
import logging
from threading import Lock
import time
from typing import TypeGuard

from prometheus_client import Counter, Gauge, Histogram

from utils.observability.reasons import (
    BacklogChoiceOutcome,
    HeldCopyDeletionOutcome,
    HeldCopyKeptReason,
    HeldRecoverySkipOutcome,
    ReasonFamily,
    StagingRetryOutcome,
    TemporaryFileReason,
    TransitionTailOutcome,
    reason_label,
)

logger = logging.getLogger(__name__)

CAPTURE_KINDS = ('lost', 'byte_mismatch', 'frame_mismatch', 'ack_without_authority')
CHOICE_OUTCOMES = ('ok', 'stale_period_409', 'no_capability', 'intent_only')
RECOVERY_RESULTS = ('attempt', 'completed')
ERASURE_OUTCOMES = ('failure', 'post_delete_publication', 'deferred')
_DEFERRED_WINDOW = 15 * 60
_DEFERRED_LIMIT = 10
_deferred_times: deque[float] = deque(maxlen=_DEFERRED_LIMIT)
_deferred_lock = Lock()
PUBLICATION_RETRY_OUTCOMES = ('retried_ok', 'exhausted', 'staged_unverified', 'source_orphaned')
PUBLICATION_RETRY_CAUSES = ('throttle', 'timeout', 'connection', 'other')
STAGING_RETRY_OUTCOMES = (
    StagingRetryOutcome.RETRIED_OK,
    StagingRetryOutcome.DEFERRED,
    StagingRetryOutcome.EXHAUSTED,
    StagingRetryOutcome.PERMANENT,
    StagingRetryOutcome.RETAINED,
)
STAGING_RETRY = Counter(
    'omi_held_content_staging_retry',
    'Held upload outcomes: deferred has a durable journal; retained still owns volatile PCM after both stores failed',
    ['outcome'],
)
DEFERRED_SECONDS = Counter('omi_held_content_deferred_seconds', 'Held seconds handed to encrypted staging journals')
PCM_CUSTODY_SECONDS = Gauge('omi_held_content_pcm_custody_seconds', 'Process-local pending held PCM seconds')
IDLE_HEARTBEATS = Counter('omi_listen_idle_heartbeats', 'Negotiated text keepalives received by Listen')
LIVE_SLOT_SECONDS = Histogram(
    'omi_held_content_live_slot_seconds',
    'Audio duration per consumed slot at live writer group retirement or standalone receipt',
    ['heartbeat'],
    buckets=(0.005, 0.01, 0.02, 0.1, 0.25, 0.5, 1, 2, 5, 10, 15, 30, 45, 60),
)
HEARTBEAT_MODES = ('other', 'legacy', 'control', 'text')
for _mode in HEARTBEAT_MODES:
    LIVE_SLOT_SECONDS.labels(_mode)
LIVE_STORAGE_QUOTA_REFUSALS = Counter(
    'omi_held_content_live_storage_quota_refusals',
    'Live sessions that hit the monthly held-audio storage quota at least once',
)
for _outcome in STAGING_RETRY_OUTCOMES:
    STAGING_RETRY.labels(outcome=reason_label(ReasonFamily.HELD_CONTENT, _outcome, StagingRetryOutcome))
CHOICE_METHODS = ('get', 'put')
TRANSITION_TAIL_OUTCOMES = (TransitionTailOutcome.COALESCED, TransitionTailOutcome.SEALED)
TRANSITION_TAIL = Counter(
    'omi_held_content_transition_tail',
    'Deferred tiny PCM tails joined by compatible capture or sealed without a neighbour',
    ['outcome'],
)

CAPTURE = Counter(
    'omi_held_content_capture',
    'Held capture exceptions: lost audio, byte or frame mismatch, or an acknowledgement without durable authority',
    ['kind'],
)
CHOICE = Counter('omi_held_content_choice', 'Budget-choice route outcomes', ['outcome'])
CHOICE_5XX = Counter('omi_held_content_choice_5xx', 'Budget-choice route server errors')
CHOICE_LATENCY = Histogram(
    'omi_held_content_choice_latency_seconds',
    'Budget-choice route latency so p95 can be computed',
    ['method'],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)
# Pending holds exist, but none has a positive listed_at. Not an age.
UNDATED_OLDEST_AGE_SENTINEL = -1.0
OLDEST_AGE = Gauge(
    'omi_held_content_oldest_age_seconds',
    'Age of the oldest dated pending hold in the redrive fleet snapshot. '
    'Publishes -1 when pending holds exist and none has a positive listed_at; never 0 in that case. '
    'Age 0 is an empty population or a hold listed at the snapshot clock. Read the replica '
    'whose omi_held_content_fleet_snapshot_timestamp_seconds is newest; do not sum() or max() this gauge',
)
RECOVERY = Counter('omi_held_content_recovery', 'Held recovery attempts and completions', ['result'])
RECOVERY_SKIPPED = Counter(
    'omi_held_content_recovery_skipped',
    'Backlog items a processing choice skipped with no recovery attempt, so recovery_total never sees them: '
    'out_of_scope owner or lane, unknown_origin hold metadata, text_out_of_scope, '
    'or not_paid (a Free owner, by design)',
    ['outcome'],
)
BACKLOG_CHOICE_SOURCES = ('manual', 'trial', 'conversion')
RELEASE_DECISIONS = (
    'granted',
    'kill_switch',
    'owner_day',
    'legacy_route',
    'legacy_started',
    'not_idle',
    'fleet_budget',
    'intake_waiting',
)
RELEASE = Counter(
    'omi_held_content_backlog_release',
    'Automatic release decisions per recording; granted is the only one that spends budget. '
    'intake_waiting: a manual or automatic release paused because intake took no held audio',
    ['decision'],
)
for _decision in RELEASE_DECISIONS:
    RELEASE.labels(decision=_decision)
BACKLOG_CHOICE = Counter(
    'omi_processing_backlog_choice',
    'Processing-backlog choices by source: manual is POST /v1/users/processing-backlog/process, trial is a '
    'Stripe trial start (the one automatic grant). A retried idempotency key counts again. '
    'Labels never identify a person',
    ['source', 'outcome'],
)
PACING_OUTCOMES = ('granted', 'deferred', 'refused')
PACING = Counter('omi_held_recovery_pacing_intents', 'Recovery intent budget decisions', ['outcome'])
PACING_AUDIO = Counter('omi_held_recovery_pacing_audio_seconds', 'Audio tokens requested by decision', ['outcome'])
PACING_AGE = Histogram(
    'omi_held_recovery_pacing_deferred_age_seconds',
    'Age since first durable pacing deferral, sampled when a held item is deferred again; not a fleet maximum',
    buckets=(0, 60, 300, 1800, 3600, 21600, 86400, 604800, 2592000),
)
BACKLOG = Gauge(
    'omi_held_content_backlog_items',
    'Processing-backlog items in the redrive fleet snapshot. Read the replica whose '
    'omi_held_content_fleet_snapshot_timestamp_seconds is newest; do not sum() or max() this gauge',
)
FLEET_SNAPSHOT_TIMESTAMP = Gauge(
    'omi_held_content_fleet_snapshot_timestamp_seconds',
    'Unix time of the latest held-content fleet snapshot on this process. '
    'Select sibling gauges from the replica where this equals the max',
)
# The fleet oldest age above includes parked and free stock, so it cannot page on
# a paid hold. This pair is the age of the oldest held item the redrive actually
# examined for an eligible paid owner in its latest sweep: a moving sample over
# the owners the sweep can serve, never the parked stock. 0 means the sweep
# examined paid owners and found nothing older. PromQL must use max_over_time
# because each sweep republishes this over its own small owner rotation.
PAID_OLDEST_AGE = Gauge(
    'omi_held_content_paid_oldest_age_seconds',
    'Oldest held item examined for an eligible paid owner in the latest redrive sweep; 0 when the '
    'sweep examined none. Read with max_over_time: the sample rotates across owners',
)
PAID_OBSERVED_AT = Gauge(
    'omi_held_content_paid_observed_at_seconds',
    'Unix time the paid oldest-age sample was taken. Gate the age on this clock so a stale replica '
    'cannot page for an old hold it has since drained',
)
INTAKE_WAITING_OLDEST_AGE = Gauge(
    'omi_held_content_intake_waiting_oldest_age_seconds',
    'Oldest held item examined in the latest redrive sweep for a release that waits for intake; 0 when the '
    'sweep examined none. These items are left out of omi_held_content_paid_oldest_age_seconds',
)
OWNER_RESULTS = ('eligible', 'not_paid', 'out_of_scope', 'invalid', 'visited')
OWNERS = Counter(
    'omi_cap_hold_redrive_owners',
    'Owners the paid-first discovery examined, counted once per result class. eligible owners are the '
    'ones that took a work slot; visited owners reached a worker run; a successful handoff is a '
    'separate counter. Labels are a closed set and never identify a person',
    ['result'],
)
# A replica without a successful sweep has no measurement. PromQL consumers
# select values using the successful-snapshot timestamp.
for _fleet_gauge in (OLDEST_AGE, BACKLOG, PAID_OLDEST_AGE, PAID_OBSERVED_AT, INTAKE_WAITING_OLDEST_AGE):
    _fleet_gauge.set(float('nan'))
for _result in OWNER_RESULTS:
    OWNERS.labels(result=_result)

ERASURE = Counter(
    'omi_held_content_erasure',
    'Held erasure failures, deferred cleanup attempts and post-delete publication',
    ['outcome'],
)
COPY_DELETION = Counter(
    'omi_held_content_copy_deletion',
    'Source copies of held audio that their owner asked to delete: erased; failed and retried; held by a legal hold',
    ['outcome'],
)
COPY_KEPT = Counter(
    'omi_held_content_copy_kept',
    'Copies that stay after a deletion, by reason, as changes since this process started. '
    'The summed increase of marked minus cleared is how many wait',
    ['reason', 'change'],
)
COPY_DELETION_OLDEST = Gauge(
    'omi_held_content_copy_deletion_oldest_age_seconds',
    'Age of the oldest requested deletion whose source copy is released and still stored; 0 when there is none. '
    'The target is 24 hours',
)
COPY_DELETION_OLDEST.set(float('nan'))
for _outcome in HeldCopyDeletionOutcome:
    COPY_DELETION.labels(outcome=reason_label(ReasonFamily.HELD_CONTENT, _outcome, HeldCopyDeletionOutcome))
for _outcome in HeldCopyKeptReason:
    for _change in ('marked', 'cleared'):
        COPY_KEPT.labels(reason=reason_label(ReasonFamily.HELD_CONTENT, _outcome, HeldCopyKeptReason), change=_change)
PUBLICATION_RETRY = Counter(
    'omi_held_content_publication_retry',
    'Live cap publication attempts that retried a transient failure, as a Firestore '
    'transaction restart or an immutable GCS upload retry. '
    'retried_ok completed a later upload or fresh transaction; '
    'exhausted spent the bounded budget; '
    'staged_unverified means the staging write landed and a later read failed; '
    'source_orphaned means the flush failed closed after uploading a fragment no row names. '
    'cause separates Firestore throttling (throttle) from transport timeouts (timeout) '
    'and dropped connections (connection). Labels are a closed set and never identify a person',
    ['outcome', 'cause'],
)
TEMPORARY_FILES = Counter(
    'omi_temporary_files',
    'Attempts that a legal hold stopped, or that left a chat voice message or import archive behind. '
    'busy and other are retried, so one file can count more than once',
    ['reason'],
)
COHORT_SOURCE = Gauge('omi_held_content_cohort_source', 'Active held-content cohort source', ['source'])
COHORT_PERCENT = Gauge('omi_held_content_cohort_percent', 'Active held-content cohort percent; 0 denies by percent')
COHORT_REFRESH_FAILURES = Counter(
    'omi_held_content_cohort_refresh_failures',
    'Held-content cohort refresh failures',
    ['reason'],
)

for _outcome in TRANSITION_TAIL_OUTCOMES:
    TRANSITION_TAIL.labels(outcome=reason_label(ReasonFamily.HELD_CONTENT, _outcome, TransitionTailOutcome))
for _kind in CAPTURE_KINDS:
    CAPTURE.labels(kind=_kind)
for _outcome in CHOICE_OUTCOMES:
    CHOICE.labels(outcome=_outcome)
for _method in CHOICE_METHODS:
    CHOICE_LATENCY.labels(method=_method)
for _result in RECOVERY_RESULTS:
    RECOVERY.labels(result=_result)
for _source in BACKLOG_CHOICE_SOURCES:
    for _outcome in BacklogChoiceOutcome:
        BACKLOG_CHOICE.labels(
            source=_source, outcome=reason_label(ReasonFamily.HELD_CONTENT, _outcome, BacklogChoiceOutcome)
        )
for _outcome in HeldRecoverySkipOutcome:
    RECOVERY_SKIPPED.labels(outcome=reason_label(ReasonFamily.HELD_CONTENT, _outcome, HeldRecoverySkipOutcome))
for _outcome in TemporaryFileReason:
    TEMPORARY_FILES.labels(reason=reason_label(ReasonFamily.HELD_CONTENT, _outcome, TemporaryFileReason))
for _outcome in PACING_OUTCOMES:
    PACING.labels(outcome=_outcome)
    PACING_AUDIO.labels(outcome=_outcome)
for _outcome in ERASURE_OUTCOMES:
    ERASURE.labels(outcome=_outcome)
for _outcome in PUBLICATION_RETRY_OUTCOMES:
    for _cause in PUBLICATION_RETRY_CAUSES:
        PUBLICATION_RETRY.labels(outcome=_outcome, cause=_cause)
for _source in ('doc', 'env', 'none'):
    COHORT_SOURCE.labels(source=_source)
for _reason in ('read', 'schedule'):
    COHORT_REFRESH_FAILURES.labels(reason=_reason)


def _inc(counter, **labels) -> None:
    try:
        counter.labels(**labels).inc() if labels else counter.inc()
    except Exception:
        logger.warning('event=held_content_metric outcome=dropped')


def record_temporary_file(reason: TemporaryFileReason) -> None:
    _inc(TEMPORARY_FILES, reason=reason_label(ReasonFamily.HELD_CONTENT, reason, TemporaryFileReason))


def record_transition_tail(outcome: str) -> None:
    if outcome in TRANSITION_TAIL_OUTCOMES:
        _inc(TRANSITION_TAIL, outcome=reason_label(ReasonFamily.HELD_CONTENT, outcome, TransitionTailOutcome))


def record_capture(kind: str) -> None:
    if kind in CAPTURE_KINDS:
        _inc(CAPTURE, kind=kind)


def record_idle_heartbeat() -> None:
    _inc(IDLE_HEARTBEATS)


def record_live_slot(seconds: float, mode: str) -> None:
    try:
        LIVE_SLOT_SECONDS.labels(mode if mode in HEARTBEAT_MODES else 'other').observe(seconds)
    except Exception:
        logger.warning('event=held_content_metric outcome=dropped')


def record_live_storage_quota_refusal() -> None:
    _inc(LIVE_STORAGE_QUOTA_REFUSALS)


def record_choice(outcome: str) -> None:
    if outcome in CHOICE_OUTCOMES:
        _inc(CHOICE, outcome=outcome)


def record_choice_server_error() -> None:
    _inc(CHOICE_5XX)


def finish_choice(method: str, started: float, outcome: str | None) -> None:
    try:
        if method in CHOICE_METHODS:
            CHOICE_LATENCY.labels(method=method).observe(max(0.0, time.perf_counter() - started))
    except Exception:
        logger.warning('event=held_content_metric outcome=dropped')
    if outcome:
        record_choice(outcome)


def record_recovery(result: str) -> None:
    if result in RECOVERY_RESULTS:
        _inc(RECOVERY, result=result)


def record_recovery_skipped(outcome: str) -> None:
    _inc(RECOVERY_SKIPPED, outcome=reason_label(ReasonFamily.HELD_CONTENT, outcome, HeldRecoverySkipOutcome))


def record_release(decision: str) -> None:
    if decision in RELEASE_DECISIONS:
        _inc(RELEASE, decision=decision)


def record_backlog_choice(source: str, outcome: str) -> None:
    if source in BACKLOG_CHOICE_SOURCES:
        _inc(
            BACKLOG_CHOICE,
            source=source,
            outcome=reason_label(ReasonFamily.HELD_CONTENT, outcome, BacklogChoiceOutcome),
        )


def record_pacing(outcome: str, seconds: float, deferred_age: float = 0) -> None:
    if outcome not in PACING_OUTCOMES:
        return
    try:
        PACING.labels(outcome=outcome).inc()
        PACING_AUDIO.labels(outcome=outcome).inc(seconds)
        if outcome != 'granted':
            PACING_AGE.observe(max(0, deferred_age))
    except Exception:
        logger.warning('event=held_content_metric outcome=dropped')


def record_erasure(outcome: str) -> None:
    if outcome in ERASURE_OUTCOMES:
        _inc(ERASURE, outcome=outcome)


def record_copy_deletion(outcome: str) -> None:
    _inc(COPY_DELETION, outcome=reason_label(ReasonFamily.HELD_CONTENT, outcome, HeldCopyDeletionOutcome))


def record_copy_kept(before: str | None, now: str | None) -> None:
    """One copy whose reason to stay changed. None means that it has none."""
    for reason, change in ((before, 'cleared'), (now, 'marked')):
        if reason:
            label = reason_label(ReasonFamily.HELD_CONTENT, reason, HeldCopyKeptReason)
            _inc(COPY_KEPT, reason=label, change=change)


def publish_copy_deletion_oldest(asked_at: datetime | None) -> None:
    COPY_DELETION_OLDEST.set(max(0.0, time.time() - asked_at.timestamp()) if asked_at else 0.0)


def record_deferred_erasure() -> None:
    """Log once per group of ten deferrals in fifteen minutes on a worker."""
    record_erasure('deferred')
    with _deferred_lock:
        now = time.monotonic()
        _deferred_times.append(now)
        if len(_deferred_times) < _DEFERRED_LIMIT or now - _deferred_times[0] > _DEFERRED_WINDOW:
            return
        _deferred_times.clear()
    logger.error('event=cap_hold_erasure outcome=deferred_threshold attempts=10 window_seconds=900')


def record_publication_retry(outcome: str, cause: str = 'other') -> None:
    if outcome in PUBLICATION_RETRY_OUTCOMES and cause in PUBLICATION_RETRY_CAUSES:
        _inc(PUBLICATION_RETRY, outcome=outcome, cause=cause)


def record_staging_retry(outcome: str) -> None:
    if outcome in STAGING_RETRY_OUTCOMES:
        _inc(STAGING_RETRY, outcome=reason_label(ReasonFamily.HELD_CONTENT, outcome, StagingRetryOutcome))


def record_deferred_seconds(seconds: float) -> None:
    try:
        DEFERRED_SECONDS.inc(seconds)
    except Exception:
        logger.warning('event=held_content_metric outcome=dropped')


def _is_count(value: object) -> TypeGuard[int]:
    return type(value) is int and value >= 0


def record_owner_result(result: str, count: int = 1) -> None:
    if result in OWNER_RESULTS and count > 0:
        try:
            OWNERS.labels(result=result).inc(count)
        except Exception:
            logger.warning('event=held_content_metric outcome=dropped')


def _oldest_age(listed_at: float | None, moment: float) -> float:
    if listed_at is None:
        return 0.0
    return UNDATED_OLDEST_AGE_SENTINEL if listed_at <= 0 else max(0.0, moment - float(listed_at))


def publish_paid_oldest(listed_at: float | None, *, waiting_at: float | None = None, now: float | None = None) -> None:
    """Publish the oldest held item the latest sweep examined for a paid owner.

    ``None`` means the sweep examined no held audio for an eligible paid owner,
    which is a real zero for this sample, not a missing one: the rotation covers
    every paid choice well inside an hour, so a stale batch does not hide a hold.
    ``waiting_at`` is the oldest item of a release that waits for intake. The redrive
    cannot move it, so it has its own number and never raises the paid one.
    """
    moment = time.time() if now is None else now
    try:
        INTAKE_WAITING_OLDEST_AGE.set(_oldest_age(waiting_at, moment))
        PAID_OLDEST_AGE.set(_oldest_age(listed_at, moment))
        PAID_OBSERVED_AT.set(moment)
    except Exception:
        logger.warning('event=held_content_metric outcome=dropped')


def publish_fleet(snapshot: dict, *, now: float | None = None) -> None:
    """Publish one scheduler snapshot.

    An empty population reports age 0. When pending holds remain and none has a
    positive ``listed_at``, oldest age is ``UNDATED_OLDEST_AGE_SENTINEL`` (-1),
    never 0. A dated hold listed at or after ``now`` is a real age of 0. The
    pending count is the census stock, not this snapshot.
    """
    moment = time.time() if now is None else now
    body = snapshot or {}
    backlog = body.get('backlog_items')
    has_pending = body.get('has_pending')
    if not (_is_count(backlog) and type(has_pending) is bool):
        logger.warning('event=held_content_metric outcome=invalid_snapshot')
        return
    listed = body.get('oldest_listed_at')
    if not has_pending:
        age = 0.0
    elif isinstance(listed, bool) or not isinstance(listed, (int, float)) or listed <= 0:
        age = UNDATED_OLDEST_AGE_SENTINEL
    else:
        age = max(0.0, moment - float(listed))
    try:
        OLDEST_AGE.set(age)
        BACKLOG.set(backlog)
        FLEET_SNAPSHOT_TIMESTAMP.set(moment)
    except Exception:
        logger.warning('event=held_content_metric outcome=dropped')
