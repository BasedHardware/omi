"""Worker IO telemetry with closed labels and no content or identifiers."""

from contextlib import contextmanager

from prometheus_client import Counter, Histogram

from utils.observability.firestore_request_reads import (
    RequestReadTrace,
    bind_request_read_trace,
    reset_request_read_trace,
)

# Keep the existing maintenance origin intact for before/after comparisons.
MAINTENANCE_LEAVES = ('shadow', 'coordination', 'recover', 'ready_cursor', 'ready_fallback', 'markers', 'held')
MAINTENANCE_READS = Counter(
    'omi_batch_pipeline_maintenance_reads_total',
    'SDK billed-equivalent reads inside each GPU pump maintenance operation, including its drains',
    ['leaf'],
)
for _leaf in MAINTENANCE_LEAVES:
    MAINTENANCE_READS.labels(_leaf)


@contextmanager
def maintenance_reads(leaf: str):
    """Executor contexts share the trace. Stop counting detached work at scope exit."""
    if leaf not in MAINTENANCE_LEAVES:
        raise ValueError('invalid maintenance leaf')
    trace = RequestReadTrace()
    token = bind_request_read_trace(trace)
    try:
        yield
    finally:
        reset_request_read_trace(token)
        with trace.lock:
            trace.closed = True
        try:
            MAINTENANCE_READS.labels(leaf).inc(trace.reads)
        except Exception:
            pass


ADMISSION = Counter('omi_batch_pipeline_admission_receipts_total', 'Client admission receipts', ['outcome'])
STRICT_VAD = Counter('omi_batch_pipeline_strict_vad_shadow_total', 'CPU-only strict VAD comparison', ['outcome'])
STRICT_CPU = Histogram('omi_batch_pipeline_strict_vad_shadow_cpu_seconds', 'Thread CPU consumed by strict VAD shadow')
# Reliability experiment commit_wake, worker end. Compare ``sent`` here with ``received`` on the serving
# backend (omi_batch_pipeline_commit_wake_total): the difference is wakes lost between the two.
COMMIT_WAKE_OUTCOMES = ('queued', 'coalesced', 'sent', 'send_failed', 'dropped_full')
COMMIT_WAKE = Counter(
    'omi_batch_pipeline_commit_wake_sender_total',
    'Owner ids the GPU worker handed to its commit-wake sender, by what became of them',
    ['outcome'],
)
# SCA-6816 step 1 (metrics only): where a synchronous dispatch admission recheck
# spends its wall time on the model thread. One observation per stage per
# recheck; ``lock`` and ``http`` sum across that recheck's calls (parallel
# calls on the overlap path can therefore sum above ``total``). Pod identity
# comes from the scrape; no worker or owner label values.
DISPATCH_ADMISSION_STAGES = ('lock', 'http', 'overlap_wait', 'total')
DISPATCH_ADMISSION_WAIT = Histogram(
    'omi_batch_pipeline_dispatch_admission_wait_seconds',
    'Model-thread wall time of one dispatch admission recheck, by stage',
    ['stage'],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 4.0, 8.0, 15.0, 30.0),
)
# Whether a recheck landed within the proposed local-permit TTL of its flight's
# first admission grant for the same segment and lease (one count per segment).
DISPATCH_RECHECK = Counter(
    'omi_batch_pipeline_dispatch_recheck_total',
    'Dispatch admission rechecks per segment, by age against the proposed permit TTL',
    ['within_ttl'],
)
# Age of a unit's lease-time admission at each GPU submit decision, measured from just before
# that admission request was sent (an upper bound on the decision's age). Observed at every N.
DISPATCH_GRANT_AGE = Histogram(
    'omi_batch_pipeline_dispatch_grant_age_seconds',
    'Lease-time admission age at each GPU submit decision, from before the request was sent',
    buckets=(1.0, 2.0, 5.0, 10.0, 15.0, 30.0, 45.0, 60.0, 90.0, 120.0, 180.0, 300.0, 600.0),
)
# `unknown` (no recorded grant) and `lost` (lease lost at assembly) at every N; the rest only while
# the window is on. `skipped` counts accepted model handoffs only; `launch_lost` is a row sampled at
# assembly that lost its lease by the handoff (already in the age histogram).
DISPATCH_GRANT_WINDOW_OUTCOMES = (
    'skipped',
    'too_old',
    'unknown',
    'lost',
    'launch_lost',
    'converted',
    'left_context_sync',
    'fallback',
)
DISPATCH_GRANT_WINDOW = Counter(
    'omi_batch_pipeline_dispatch_grant_window_total',
    'GPU submit decisions by lease-time grant window outcome, per segment',
    ['outcome'],
)
for _outcome in DISPATCH_GRANT_WINDOW_OUTCOMES:
    DISPATCH_GRANT_WINDOW.labels(_outcome)
RETAINED_OPUS_DIGEST_ACCEPTED_SOURCES = ('raw_live_wal', 'raw_live_frames', 'opus_chunk')
RETAINED_OPUS_DIGEST_ACCEPTED = Counter(
    'omi_batch_pipeline_retained_opus_pcm_digest_accepted_total',
    'Retained Opus decodes accepted via verified raw sha256 and exact PCM length despite pcm_sha256 mismatch',
    ['source_kind'],
)
for _source_kind in RETAINED_OPUS_DIGEST_ACCEPTED_SOURCES:
    RETAINED_OPUS_DIGEST_ACCEPTED.labels(_source_kind)
VOCABULARY_REQUESTS = Counter(
    'omi_batch_pipeline_phrase_boost_requests_total', 'Authorization calls requesting a vocabulary'
)
COLLECTORS = (
    VOCABULARY_REQUESTS,
    MAINTENANCE_READS,
    ADMISSION,
    STRICT_VAD,
    STRICT_CPU,
    COMMIT_WAKE,
    DISPATCH_ADMISSION_WAIT,
    DISPATCH_RECHECK,
    DISPATCH_GRANT_AGE,
    DISPATCH_GRANT_WINDOW,
    RETAINED_OPUS_DIGEST_ACCEPTED,
)


def admission(outcome):
    if outcome not in {'received', 'timeout', 'transport', 'invalid_receipt', 'unconfigured'}:
        raise ValueError('invalid admission outcome')
    try:
        ADMISSION.labels(outcome).inc()
    except Exception:
        pass


def strict_vad(silent, nonempty, asr_empty=False):
    if asr_empty:
        # A second observation of the same sampled unit must not double-weight
        # the original qualification denominator or disagreement counters.
        outcomes = ['strict_silent_asr_empty'] if silent else []
    else:
        outcomes = ['unavailable'] if silent is None else ['evaluated']
        if silent:
            outcomes.append('strict_silent')
            if nonempty:
                outcomes.append('strict_silent_pyannote_nonempty')
    try:
        for outcome in outcomes:
            STRICT_VAD.labels(outcome).inc()
    except Exception:
        pass


def commit_wake(outcome, amount=1):
    if outcome not in COMMIT_WAKE_OUTCOMES:
        raise ValueError('invalid commit wake outcome')
    try:
        COMMIT_WAKE.labels(outcome).inc(amount)
    except Exception:
        pass


def dispatch_admission_wait(waits):
    """Observe every stage once; telemetry failure never reaches admission."""
    try:
        for stage in DISPATCH_ADMISSION_STAGES:
            DISPATCH_ADMISSION_WAIT.labels(stage).observe(max(0.0, waits.get(stage, 0.0)))
    except Exception:
        pass


def dispatch_grant_age(seconds):
    try:
        DISPATCH_GRANT_AGE.observe(max(0.0, seconds))
    except Exception:
        pass


def dispatch_grant_window(outcome, amount=1):
    if outcome not in DISPATCH_GRANT_WINDOW_OUTCOMES:
        raise ValueError('invalid dispatch grant window outcome')
    try:
        if amount:
            DISPATCH_GRANT_WINDOW.labels(outcome).inc(amount)
    except Exception:
        pass


def dispatch_recheck(within_ttl, amount=1):
    try:
        DISPATCH_RECHECK.labels('true' if within_ttl else 'false').inc(amount)
    except Exception:
        pass


def record_retained_opus_digest_accepted(source_kind: str) -> None:
    if source_kind not in RETAINED_OPUS_DIGEST_ACCEPTED_SOURCES:
        raise ValueError('invalid retained opus digest source')
    try:
        RETAINED_OPUS_DIGEST_ACCEPTED.labels(source_kind).inc()
    except Exception:
        pass
