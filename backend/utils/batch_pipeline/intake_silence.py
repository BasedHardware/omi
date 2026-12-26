"""Bounded local VAD before batch language probes or STT admission."""

import asyncio
import math

from prometheus_client import Histogram

from config.refactor_modes import default_on
from utils.batch_pipeline.recovery_disposition import inspect_audio
from utils.executors import intake_vad_executor, run_blocking
from utils.observability.fallback import record_fallback

INTAKE_SILENCE_DROP_ENV = 'BATCH_PIPELINE_INTAKE_SILENCE_DROP_ENABLED'
VAD_TIMEOUT_SECONDS = 5.0
# A timed-out run_blocking call cannot stop its worker. Keep the abandoned scan
# bounded by limiting full-unit VAD to at most the request's five seconds of audio.
MAX_VAD_SCAN_SECONDS = 5.0
VAD_SPEECH = Histogram(
    'omi_batch_pipeline_intake_vad_speech_seconds',
    'Strict local VAD speech seconds per successfully measured intake unit',
    buckets=(0, 0.032, 0.25, 1, 5, 30, 120, 600, 1800, 7200),
)


def intake_silence_drop_enabled() -> bool:
    return default_on(INTAKE_SILENCE_DROP_ENV)


async def inspect_intake_audio(item, wav, *, fallback='normal_admission'):
    try:
        inspected = await asyncio.wait_for(
            run_blocking(intake_vad_executor, inspect_audio, item, wav), timeout=VAD_TIMEOUT_SECONDS
        )
    except Exception:
        record_fallback(
            component='sync_dispatch',
            from_mode='strict_vad',
            to_mode=fallback,
            reason='vad_failed',
            outcome='degraded',
        )
        return None
    VAD_SPEECH.observe(math.fsum(span['end'] - span['start'] for span in inspected[2]))
    return inspected


async def silence_duration(item, wav):
    if item.duration_seconds > MAX_VAD_SCAN_SECONDS:
        return None
    inspected = await inspect_intake_audio(item, wav)
    return inspected[1] if inspected is not None and not inspected[2] else None
