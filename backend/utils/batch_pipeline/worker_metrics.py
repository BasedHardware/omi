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
# SCA-5987 PR B: speculative dispatch receipts. One count per eligible segment-check
# (one segment at one gate), and per never-eligible segment for the last two outcomes.
DISPATCH_RECEIPT_OUTCOMES = (
    'used',
    'expired',
    'converted',
    'stale',
    'lost',
    'missing',
    'error',
    'unacknowledged',
    'sync_required',
    'fallback',
    'left_context_sync',
    'go_flight',
)
DISPATCH_RECEIPTS = Counter(
    'omi_batch_pipeline_dispatch_receipts_total',
    'Speculative dispatch receipt outcomes at the ASR handoff, per segment',
    ['outcome'],
)
# Age at the worker's call into model.transcribe of every receipt-backed row that launched.
# Hard bound 2.0 s inclusive: _count - bucket{le='2.0'} must stay 0.
DISPATCH_RECEIPT_AGE = Histogram(
    'omi_batch_pipeline_dispatch_receipt_age_seconds',
    'Receipt age at ASR handoff for launched receipt-backed rows',
    buckets=(0.25, 0.5, 1.0, 1.5, 1.9, 2.0, 2.5),
)
DISPATCH_RECEIPT_REQUESTS = Counter(
    'omi_batch_pipeline_dispatch_receipt_requests_total',
    'Speculative authorize-compute HTTP requests sent',
)
for _outcome in DISPATCH_RECEIPT_OUTCOMES:
    DISPATCH_RECEIPTS.labels(_outcome)
# SCA-5987 PR C: the coverage curve. Receipt age at microbatch assembly for every answered
# outcome (the handoff histogram above sees only `used`), and every speculative round trip.
DISPATCH_RECEIPT_ASSEMBLY_OUTCOMES = ('used', 'stale', 'expired', 'left_context_sync')
RECEIPT_COVERAGE_BUCKETS = (0.25, 0.5, 1.0, 1.5, 2.0, 2.5, 5.0, 10.0, 15.0, 30.0, 60.0)
DISPATCH_RECEIPT_ASSEMBLY_AGE = Histogram(
    'omi_batch_pipeline_dispatch_receipt_assembly_age_seconds',
    'Answered receipt age at microbatch assembly, by outcome',
    ['outcome'],
    buckets=RECEIPT_COVERAGE_BUCKETS,
)
DISPATCH_RECEIPT_RTT = Histogram(
    'omi_batch_pipeline_dispatch_receipt_rtt_seconds',
    'Speculative authorize-compute round trip, observed on completion even after the wait or close',
    buckets=RECEIPT_COVERAGE_BUCKETS,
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
COLLECTORS = (
    ADMISSION,
    STRICT_VAD,
    STRICT_CPU,
    COMMIT_WAKE,
    DISPATCH_ADMISSION_WAIT,
    DISPATCH_RECHECK,
    DISPATCH_RECEIPTS,
    DISPATCH_RECEIPT_AGE,
    DISPATCH_RECEIPT_REQUESTS,
    DISPATCH_RECEIPT_ASSEMBLY_AGE,
    DISPATCH_RECEIPT_RTT,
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


def dispatch_receipt(outcome, amount=1):
    if outcome not in DISPATCH_RECEIPT_OUTCOMES:
        raise ValueError('invalid dispatch receipt outcome')
    try:
        if amount:
            DISPATCH_RECEIPTS.labels(outcome).inc(amount)
    except Exception:
        pass


def dispatch_receipt_age(seconds):
    try:
        DISPATCH_RECEIPT_AGE.observe(max(0.0, seconds))
    except Exception:
        pass


def dispatch_receipt_assembly_age(outcome, seconds):
    if outcome not in DISPATCH_RECEIPT_ASSEMBLY_OUTCOMES:
        raise ValueError('invalid receipt assembly outcome')
    try:
        DISPATCH_RECEIPT_ASSEMBLY_AGE.labels(outcome).observe(max(0.0, seconds))
    except Exception:
        pass


def dispatch_receipt_rtt(seconds):
    try:
        DISPATCH_RECEIPT_RTT.observe(max(0.0, seconds))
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


def dispatch_receipt_request():
    try:
        DISPATCH_RECEIPT_REQUESTS.inc()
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
