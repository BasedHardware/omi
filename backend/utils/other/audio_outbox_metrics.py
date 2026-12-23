"""Low-cardinality audio custody signals shared by listen and pusher."""

import time
from enum import StrEnum

from prometheus_client import Counter, Gauge

from utils.observability.reasons import ReasonFamily, reason_label


class RegionalPackRecoveryReason(StrEnum):
    """Why a stored regional pack stayed unpublished."""

    UNKNOWN = 'unknown'
    MISSING_MANIFEST = 'missing_manifest'
    INVALID = 'invalid'
    REFUSED = 'refused'
    TIMEOUT = 'timeout'
    UNAVAILABLE = 'unavailable'


CUSTODY_COMMITS = Counter('omi_audio_custody_commits_total', 'Immutable media and manifest receipts committed')
CUSTODY_MANIFESTS = Counter(
    'omi_audio_custody_manifests_total', 'Committed custody manifests by stored encoding', ['encoding']
)
CUSTODY_MANIFEST_BYTES = Counter(
    'omi_audio_custody_manifest_bytes_total',
    'Committed custody manifest bytes: plain JSON and the stored object',
    ['encoding', 'form'],
)
CUSTODY_FAILURES = Counter(
    'omi_audio_custody_failures_total', 'Audio custody failures; producer remains unacknowledged', ['stage', 'reason']
)
RECOVERED_PACKS = Counter(
    'omi_audio_custody_recovered_packs_total', 'Stored regional packs published after their writer stopped'
)
UNRECOVERED_PACKS = Counter(
    'omi_audio_custody_unrecovered_packs_total',
    'Stored regional packs a recovery attempt could not publish; the audio is kept',
    ['reason'],
)
WOULD_DROP = Counter('omi_audio_custody_would_drop_total', 'Prevented pre-durability audio drops', ['stage'])
BACKPRESSURE = Counter('omi_audio_custody_backpressure_total', 'Producer waits for custody capacity', ['stage'])
LAST_RISK = Gauge(
    'omi_audio_custody_last_risk_timestamp_seconds', 'Latest custody refusal/failure, including before first scrape'
)

BACKGROUND_STT_LAST_RISK = Gauge(
    'omi_listen_background_stt_last_risk_timestamp_seconds',
    'Latest Listen custody risk on a receiver that retired a vendor for background capture',
)

# Failure class vocabulary: 'conflict' is a deterministic projection mismatch
# (content collision at the millisecond-keyed chunk name, or a custody read-back
# verify failure) where retrying replays the same collision; 'transient' is any
# other failure after its bounded retry budget; 'other' is the unlabeled
# default for existing call sites.
CUSTODY_FAILURE_REASONS = frozenset({'other', 'conflict', 'transient', 'invalid_argument'})


def bounded_custody_failure_reason(reason: str) -> str:
    return reason if reason in CUSTODY_FAILURE_REASONS else 'other'


def record_manifest(encoding: str | None, plain: int, stored: int | None) -> None:
    label = 'gzip' if encoding == 'gzip' else 'plain'
    CUSTODY_MANIFESTS.labels(encoding=label).inc()
    CUSTODY_MANIFEST_BYTES.labels(encoding=label, form='plain').inc(plain)
    CUSTODY_MANIFEST_BYTES.labels(encoding=label, form='stored').inc(stored or 0)


def record_unrecovered_pack(reason: str) -> None:
    UNRECOVERED_PACKS.labels(
        reason=reason_label(ReasonFamily.REGIONAL_PACK_RECOVERY, reason, RegionalPackRecoveryReason)
    ).inc()


def record_would_drop(stage: str) -> None:
    WOULD_DROP.labels(stage=stage).inc()
    LAST_RISK.set(time.time())


def record_failure(stage: str, reason: str = 'other') -> None:
    CUSTODY_FAILURES.labels(stage=stage, reason=bounded_custody_failure_reason(reason)).inc()
    LAST_RISK.set(time.time())


# A first refusal must have a scraped zero baseline; dynamically creating a
# child at 1 would hide the first event from increase(...[5m]). Labels are a
# bounded contract, never account/session identifiers.
for _encoding in ('gzip', 'plain'):
    CUSTODY_MANIFESTS.labels(encoding=_encoding).inc(0)
    for _form in ('plain', 'stored'):
        CUSTODY_MANIFEST_BYTES.labels(encoding=_encoding, form=_form).inc(0)
for _reason in RegionalPackRecoveryReason:
    UNRECOVERED_PACKS.labels(
        reason=reason_label(ReasonFamily.REGIONAL_PACK_RECOVERY, _reason, RegionalPackRecoveryReason)
    ).inc(0)
for _stage in ('commit', 'raw_commit', 'projection', 'window_tail'):
    CUSTODY_FAILURES.labels(stage=_stage, reason='other').inc(0)
    CUSTODY_FAILURES.labels(stage=_stage, reason='conflict').inc(0)
    CUSTODY_FAILURES.labels(stage=_stage, reason='transient').inc(0)
    CUSTODY_FAILURES.labels(stage=_stage, reason='invalid_argument').inc(0)
for _stage in (
    'commit',
    'pusher_queue',
    'pusher_budget',
    'pusher_pending',
    'pending_refs',
    'listen_budget',
    'raw_pack',
    'raw_capacity',
    'raw_timeout',
    'raw_held',
    'window_tail',
):
    WOULD_DROP.labels(stage=_stage).inc(0)
    BACKPRESSURE.labels(stage=_stage).inc(0)
