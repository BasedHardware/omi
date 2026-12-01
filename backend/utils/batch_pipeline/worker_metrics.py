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
COLLECTORS = (ADMISSION, STRICT_VAD, STRICT_CPU, COMMIT_WAKE)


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
