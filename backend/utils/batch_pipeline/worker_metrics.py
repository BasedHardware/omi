"""Worker IO telemetry with closed labels and no content or identifiers."""

from prometheus_client import Counter, Histogram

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
RETAINED_OPUS_DIGEST_ACCEPTED_SOURCES = ('raw_live_wal', 'raw_live_frames', 'opus_chunk')
RETAINED_OPUS_DIGEST_ACCEPTED = Counter(
    'omi_batch_pipeline_retained_opus_pcm_digest_accepted_total',
    'Retained Opus decodes accepted via verified raw sha256 and exact PCM length despite pcm_sha256 mismatch',
    ['source_kind'],
)
for _source_kind in RETAINED_OPUS_DIGEST_ACCEPTED_SOURCES:
    RETAINED_OPUS_DIGEST_ACCEPTED.labels(_source_kind)
COLLECTORS = (
    ADMISSION,
    STRICT_VAD,
    STRICT_CPU,
    COMMIT_WAKE,
    DISPATCH_ADMISSION_WAIT,
    DISPATCH_RECHECK,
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
