"""Shadow count of recovery vendor calls that a stricter near-silence gate would have skipped.

The live floor (``quarantine_recovery.speech_floor_close``) closes a unit only when every VAD is under 1 s. Units just
over it still reach a multilingual recognizer, which can invent text on silence. This records what a gate of strict CPU
VAD under 1 s and worker GPU VAD under 3 s would do, once per paid call. It returns nothing, so it cannot close a unit.
Kill switch: ``QUARANTINE_RECOVERY_SILENCE_GATE_SHADOW_ENABLED``.
"""

import logging
import math

from prometheus_client import Counter

from config.refactor_modes import default_on
from utils.batch_pipeline.contracts import bound_vad_receipt

logger = logging.getLogger(__name__)

QUARANTINE_RECOVERY_SILENCE_GATE_SHADOW_ENV = 'QUARANTINE_RECOVERY_SILENCE_GATE_SHADOW_ENABLED'
# Best gate on the 166-unit Dec 2-4 holdout. CPU alone dropped a real 61 s, 183-word unit (CPU 0.03 s, GPU 5.37 s).
CPU_VAD_LIMIT_SECONDS = 1.0
GPU_VAD_LIMIT_SECONDS = 3.0
OUTCOMES = ('would_close', 'keep_cpu', 'keep_gpu', 'missing_signal')
# The omi_batch_pipeline_ prefix keeps the series through the sync-family scrape rules.
SHADOW = Counter(
    'omi_batch_pipeline_quarantine_silence_shadow_total',
    'Quarantine recovery vendor calls by what the CPU<1s and GPU<3s silence gate would have done',
    ['outcome'],
)
SHADOW.labels(outcome='would_close')
SHADOW.labels(outcome='keep_cpu')
SHADOW.labels(outcome='keep_gpu')
SHADOW.labels(outcome='missing_signal')


def _inc_shadow(outcome: str) -> None:
    if outcome == 'would_close':
        SHADOW.labels(outcome='would_close').inc()
    elif outcome == 'keep_cpu':
        SHADOW.labels(outcome='keep_cpu').inc()
    elif outcome == 'keep_gpu':
        SHADOW.labels(outcome='keep_gpu').inc()
    else:
        SHADOW.labels(outcome='missing_signal').inc()


def silence_gate_outcome(cpu_seconds, gpu_seconds):
    """Both measurements must exist: an absent VAD is never read as silence."""
    if any(value is None or not math.isfinite(value) or value < 0 for value in (cpu_seconds, gpu_seconds)):
        return 'missing_signal'
    if cpu_seconds >= CPU_VAD_LIMIT_SECONDS:
        return 'keep_cpu'
    return 'would_close' if gpu_seconds < GPU_VAD_LIMIT_SECONDS else 'keep_gpu'


def observe_silence_gate(job, cpu_seconds) -> None:
    """Count one unit about to be sent to a recognizer; never raises."""
    try:
        if not default_on(QUARANTINE_RECOVERY_SILENCE_GATE_SHADOW_ENV):
            return
        # Read the receipt itself: ``worker_vad_speech`` also answers None for a measured zero.
        receipt = job.get('worker_vad_receipt')
        gpu_seconds = receipt['speech_samples'] / 16000 if bound_vad_receipt(job, receipt) else None
        outcome = silence_gate_outcome(cpu_seconds, gpu_seconds)
        _inc_shadow(outcome)
        cpu, gpu = ('none' if value is None else f'{value:.2f}' for value in (cpu_seconds, gpu_seconds))
        logger.info(
            'event=quarantine_silence_gate_shadow outcome=%s cpu_vad_s=%s gpu_vad_s=%s audio_s=%.1f',
            outcome,
            cpu,
            gpu,
            job['duration_seconds'],
        )
    except Exception:  # noqa: BLE001 - telemetry must never change a recovery decision
        return
