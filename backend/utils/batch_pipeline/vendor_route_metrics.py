"""All-vendor batch routing collectors. Names, labels and owners are frozen by slice A.

Every label value is a closed enum member or a fixed route/state name, so these
collectors add no ``reason_label_debt.json`` entries. No child is pre-initialised:
until a slice records, the labelled collectors export no series (the unlabelled
oldest-age gauge reads 0, which is true: nothing is held). Each slice records only its own
collectors through the helpers below, which never raise on a serving path.
"""

from typing import Any

from prometheus_client import Counter, Gauge

from config.batch_pipeline import Priority
from config.batch_pipeline_vendor_overflow import VENDOR_PRIORITIES
from config.stt_provider_policy import (
    MODULATE_SUPPORTED_LANGUAGES,
    STTServingSurface,
    normalized_stt_language,
    parakeet_supports_language,
)

from utils.batch_pipeline import vendor_route_contracts as contracts
from utils.observability.reasons import (
    DispatchRefusalReason,
    ReasonFamily,
    VendorAttemptOutcome,
    VendorHealthReason,
    VendorHoldOutcome,
    VendorHoldReason,
    VendorRouteReason,
    VendorRouteTableOutcome,
    reason_label,
)

ROUTE_DECISIONS = Counter(contracts.METRIC_ROUTE_DECISIONS, 'Batch vendor route selections', ['route', 'reason'])
TABLE_LOADS = Counter(contracts.METRIC_TABLE_LOADS, 'Route table resolutions by ladder rung', ['outcome'])
GPU_OVERFLOW_ACTIVE = Gauge(
    contracts.METRIC_GPU_OVERFLOW_ACTIVE,
    '1 while this process reads a priority of the GPU ring as past its backlog SLO',
    ['priority'],
)
GPU_BACKLOG_AGE = Gauge(
    contracts.METRIC_GPU_BACKLOG_AGE,
    'Oldest admissible GPU-ring unit age for a priority at the last overflow sample',
    ['priority'],
)
ATTEMPTS = Counter(contracts.METRIC_ATTEMPTS, 'Settled batch vendor attempts', ['provider', 'outcome'])
# A literal name so the alert contract's emitter scan finds it; pinned equal to contracts.METRIC_ATTEMPT_AUDIO.
ATTEMPT_AUDIO = Counter(
    'omi_batch_pipeline_vendor_attempt_audio_seconds_total',
    'Audio seconds sent to a vendor, by settled outcome',
    ['provider', 'outcome'],
)
ATTEMPT_AUDIO_BY_BUCKET = Counter(
    contracts.METRIC_ATTEMPT_AUDIO_BY_BUCKET,
    'Audio seconds sent to a vendor, by language bucket and admission provider reason',
    ['provider', 'language_bucket', 'provider_reason'],
)
VAD_AUDIO = Counter(
    contracts.METRIC_VAD_AUDIO, 'Paid attempt audio with paired VAD measurements', ['provider', 'language_bucket']
)
VAD_SPEECH = Counter(
    contracts.METRIC_VAD_SPEECH, 'Unpadded strict VAD speech in measured paid attempts', ['provider', 'language_bucket']
)
VAD_RETAINED = Counter(
    contracts.METRIC_VAD_RETAINED,
    'Candidate audio after union of speech spans padded by 250 ms on each side, without changing dispatch',
    ['provider', 'language_bucket'],
)
FAILOVERS = Counter(contracts.METRIC_FAILOVERS, 'Batch units moved to another route', ['from_route', 'to_route'])
LATE_RESULTS = Counter(
    contracts.METRIC_LATE_RESULTS, 'Vendor results found after their attempt settled', ['provider', 'outcome']
)
PAID_INTENT_VIOLATIONS = Counter(
    contracts.METRIC_PAID_INTENT_VIOLATIONS, 'Attempt mints refused by the paid-once bounds; must stay 0', ['provider']
)
HOLD_TRANSITIONS = Counter(contracts.METRIC_HOLD_TRANSITIONS, 'vendor_held transitions', ['outcome'])
HELD_UNITS = Gauge(contracts.METRIC_HELD_UNITS, 'Units parked in vendor_held', ['reason'])
# Literal for the alert emitter scan; frozen-name equality is covered by the contract test.
HELD_OLDEST_AGE = Gauge(
    'omi_batch_pipeline_vendor_held_oldest_age_seconds', 'Oldest vendor_held unit age; alert above 2h'
)
HEALTH_DECISIONS = Counter(contracts.METRIC_HEALTH_DECISIONS, 'VendorHealth.allows answers', ['provider', 'reason'])
BREAKER_STATE = Gauge(
    contracts.METRIC_BREAKER_STATE, 'Vendor breaker state, 1 for the current one', ['provider', 'state']
)
AUDIO_HOURS_USED = Gauge(contracts.METRIC_AUDIO_HOURS_USED, 'Vendor audio hours used today, cross-pod', ['provider'])
AUDIO_HOURS_CAP = Gauge(contracts.METRIC_AUDIO_HOURS_CAP, 'Configured vendor daily audio-hour cap', ['provider'])
CAP_HITS = Counter(contracts.METRIC_CAP_HITS, 'Vendor sends refused at a spend cap', ['provider', 'reason'])
# A literal name so the alert contract's emitter scan finds it; pinned equal to contracts.METRIC_OVERFLOW_AUDIO.
OVERFLOW_AUDIO = Counter(
    'omi_batch_pipeline_vendor_overflow_audio_seconds_total',
    'Billed vendor audio seconds for units routed to a vendor over a capable GPU (overflow)',
    ['route'],
)
SHORT_SPEECH_SKIPPED_AUDIO = Counter(
    contracts.METRIC_SHORT_SPEECH_SKIPPED_AUDIO,
    'Unit audio seconds not sent to a vendor because measured speech was under the minimum',
    ['provider'],
)
OVERFLOW_DIVERTED = Counter(
    'omi_batch_pipeline_vendor_overflow_diverted_total',
    'GPU-ring units moved to a vendor slot after waiting past the overflow threshold',
    ['provider', 'priority'],
)
SLOT_WAITS = Counter(
    contracts.METRIC_SLOT_WAITS, 'Provider-stage deliveries that waited for a vendor in-flight slot', ['provider']
)
DISPATCH_BLOCKED = Counter(
    contracts.METRIC_DISPATCH_BLOCKED, 'Units refused before a vendor request because of deleted audio', ['outcome']
)
COLLECTORS = (
    ROUTE_DECISIONS,
    TABLE_LOADS,
    GPU_OVERFLOW_ACTIVE,
    GPU_BACKLOG_AGE,
    ATTEMPTS,
    ATTEMPT_AUDIO,
    ATTEMPT_AUDIO_BY_BUCKET,
    VAD_AUDIO,
    VAD_SPEECH,
    VAD_RETAINED,
    FAILOVERS,
    LATE_RESULTS,
    PAID_INTENT_VIOLATIONS,
    HOLD_TRANSITIONS,
    HELD_UNITS,
    HELD_OLDEST_AGE,
    HEALTH_DECISIONS,
    BREAKER_STATE,
    AUDIO_HOURS_USED,
    AUDIO_HOURS_CAP,
    CAP_HITS,
    OVERFLOW_AUDIO,
    SHORT_SPEECH_SKIPPED_AUDIO,
    OVERFLOW_DIVERTED,
    SLOT_WAITS,
    DISPATCH_BLOCKED,
)

_EVAL_LANGUAGES = frozenset({'zh', 'ja', 'ko', 'hi', 'ar', 'he'})
_PROVIDER_REASONS = frozenset({'none', 'byok', 'unsupported_language'})


def _language_bucket(language: object) -> str:
    code = normalized_stt_language(language.strip()) if isinstance(language, str) else ''
    if not code or code == 'multi':
        return 'other'
    if code == 'en':
        return 'en'
    if code in _EVAL_LANGUAGES:
        return code
    if parakeet_supports_language(STTServingSurface.PRERECORDED, code):
        return 'gpu_supported'
    if code in MODULATE_SUPPORTED_LANGUAGES:
        return 'modulate_tail'
    return 'other'


def _route(value: object) -> str:
    return value if isinstance(value, str) and value in contracts.ROUTES else 'unknown'


def _vendor(value: object) -> str:
    return value if isinstance(value, str) and value in contracts.VENDOR_SERVICES else 'unknown'


# Zero children from import, so increase() sees a new instance's first move: the overflow-pump stall
# alarm (omi-batch-overflow-pump-stalled, SCA-7910) reads "no move in 5 minutes" from this counter.
for _service in sorted(contracts.VENDOR_SERVICES):
    for _priority in VENDOR_PRIORITIES:
        OVERFLOW_DIVERTED.labels(provider=_vendor(_service), priority=Priority(_priority).name.lower())


def _late_outcome(value: object) -> str:
    return value if isinstance(value, str) and value in contracts.LATE_RESULT_OUTCOMES else 'unknown'


def route_decision(route: str, reason: VendorRouteReason | str) -> None:
    try:
        ROUTE_DECISIONS.labels(
            route=_route(route), reason=reason_label(ReasonFamily.VENDOR_ROUTE, reason, VendorRouteReason)
        ).inc()
    except Exception:
        pass


def overflow_attempt(stt_route: Any, service: str, audio_seconds: float) -> None:
    """Billed vendor audio for a unit whose route chose a vendor over a capable GPU.

    ``provider_reason == 'none'`` marks exactly that choice (``route_selection._as_stt_route``):
    a vendor serving a language the GPU cannot is ``unsupported_language`` and BYOK is ``byok``.
    Under an ordered GPU-first table it is GPU-saturation overflow; the $50/day overflow-spend
    alert reads this counter.
    """
    try:
        if audio_seconds > 0 and getattr(stt_route, 'provider_reason', None) == 'none':
            OVERFLOW_AUDIO.labels(route=_route(service)).inc(audio_seconds)
    except Exception:
        pass


def table_load(outcome: VendorRouteTableOutcome | str) -> None:
    try:
        TABLE_LOADS.labels(outcome=reason_label(ReasonFamily.VENDOR_ROUTE, outcome, VendorRouteTableOutcome)).inc()
    except Exception:
        pass


def gpu_overflow(active: bool, backlog_age_seconds: float, priority: int = Priority.FRESH) -> None:
    try:
        if priority not in VENDOR_PRIORITIES:
            return
        label = Priority(priority).name.lower()
        GPU_OVERFLOW_ACTIVE.labels(priority=label).set(1 if active else 0)
        GPU_BACKLOG_AGE.labels(priority=label).set(max(0.0, backlog_age_seconds))
    except Exception:
        pass


def overflow_diverted(provider: str, priority: int) -> None:
    try:
        if priority not in VENDOR_PRIORITIES:
            return
        OVERFLOW_DIVERTED.labels(provider=_vendor(provider), priority=Priority(priority).name.lower()).inc()
    except Exception:
        pass


def slot_wait(provider: str) -> None:
    try:
        SLOT_WAITS.labels(provider=_vendor(provider)).inc()
    except Exception:
        pass


def dispatch_blocked(outcome: DispatchRefusalReason) -> None:
    try:
        DISPATCH_BLOCKED.labels(outcome=reason_label(ReasonFamily.VENDOR_ROUTE, outcome, DispatchRefusalReason)).inc()
    except Exception:
        pass


def paid_vad(provider: str, intent: dict, language: object) -> None:
    """Count the same measured population in all three series, including after a restart.

    A legacy or malformed intent contributes to none of them. The caller owns the
    winning settlement and excludes local silence and unbilled refusals.
    """
    try:
        measurement = intent.get('attempt_vad')
        if not measurement or intent.get('vendor_skipped'):
            return
        audio, speech, retained = (measurement[k] for k in ('audio', 'speech', 'retained'))
        if any(type(value) not in (int, float) for value in (audio, speech, retained)):
            return
        if not 0 < speech <= retained <= audio <= 7200:
            return
        labels = (_vendor(provider), _language_bucket(language))
        VAD_AUDIO.labels(*labels).inc(audio)
        VAD_SPEECH.labels(*labels).inc(speech)
        VAD_RETAINED.labels(*labels).inc(retained)
    except Exception:
        pass


def attempt(
    provider: str,
    outcome: VendorAttemptOutcome | str,
    audio_seconds: float,
    *,
    language: object = '',
    provider_reason: object = 'none',
    route: object | None = None,
) -> None:
    try:
        if route is not None:
            if not language:
                language = getattr(route, 'language', '') or ''
            if provider_reason == 'none':
                provider_reason = getattr(route, 'provider_reason', 'none') or 'none'
        ATTEMPTS.labels(
            provider=_vendor(provider), outcome=reason_label(ReasonFamily.VENDOR_ROUTE, outcome, VendorAttemptOutcome)
        ).inc()
        if audio_seconds > 0:
            ATTEMPT_AUDIO.labels(
                provider=_vendor(provider),
                outcome=reason_label(ReasonFamily.VENDOR_ROUTE, outcome, VendorAttemptOutcome),
            ).inc(audio_seconds)
            ATTEMPT_AUDIO_BY_BUCKET.labels(
                provider=_vendor(provider),
                language_bucket=_language_bucket(language),
                provider_reason=(
                    provider_reason
                    if isinstance(provider_reason, str) and provider_reason in _PROVIDER_REASONS
                    else 'other'
                ),
            ).inc(audio_seconds)
    except Exception:
        pass


def failover(from_route: str, to_route: str) -> None:
    try:
        FAILOVERS.labels(from_route=_route(from_route), to_route=_route(to_route)).inc()
    except Exception:
        pass


def late_result(provider: str, outcome: str) -> None:
    try:
        LATE_RESULTS.labels(provider=_vendor(provider), outcome=_late_outcome(outcome)).inc()
    except Exception:
        pass


def paid_intent_violation(provider: str) -> None:
    try:
        PAID_INTENT_VIOLATIONS.labels(provider=_vendor(provider)).inc()
    except Exception:
        pass


def hold_transition(outcome: VendorHoldOutcome | str) -> None:
    try:
        HOLD_TRANSITIONS.labels(outcome=reason_label(ReasonFamily.VENDOR_ROUTE, outcome, VendorHoldOutcome)).inc()
    except Exception:
        pass


def held_units(counts: dict, oldest_age_seconds: float) -> None:
    """Leader/sweep snapshot: every hold reason is set, so a drained reason reads 0, not stale."""
    try:
        for reason in VendorHoldReason:
            HELD_UNITS.labels(reason=reason_label(ReasonFamily.VENDOR_ROUTE, reason, VendorHoldReason)).set(
                counts.get(reason, 0)
            )
        HELD_OLDEST_AGE.set(max(0.0, oldest_age_seconds))
    except Exception:
        pass


def health_decision(provider: str, reason: VendorHealthReason | str) -> None:
    try:
        HEALTH_DECISIONS.labels(
            provider=_vendor(provider), reason=reason_label(ReasonFamily.VENDOR_ROUTE, reason, VendorHealthReason)
        ).inc()
    except Exception:
        pass


def breaker_state(provider: str, state: str) -> None:
    try:
        for candidate in contracts.BREAKER_STATES:
            BREAKER_STATE.labels(provider=_vendor(provider), state=candidate).set(1 if candidate == state else 0)
    except Exception:
        pass


def audio_hours(provider: str, used: float, cap: float | None) -> None:
    try:
        AUDIO_HOURS_USED.labels(provider=_vendor(provider)).set(used)
        if cap is not None:
            AUDIO_HOURS_CAP.labels(provider=_vendor(provider)).set(cap)
    except Exception:
        pass


def cap_hit(provider: str, reason: VendorHealthReason | str) -> None:
    try:
        CAP_HITS.labels(
            provider=_vendor(provider), reason=reason_label(ReasonFamily.VENDOR_ROUTE, reason, VendorHealthReason)
        ).inc()
    except Exception:
        pass


def short_speech_skip(provider: str, audio_seconds: float) -> None:
    """Count the unbilled audio of a unit answered as silence below the speech minimum."""
    try:
        if audio_seconds > 0:
            SHORT_SPEECH_SKIPPED_AUDIO.labels(provider=_vendor(provider)).inc(audio_seconds)
    except Exception:
        pass
