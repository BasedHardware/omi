"""Content-free wall timings for the dedicated worker's serialized chain."""

from contextlib import contextmanager
import time

from prometheus_client import CollectorRegistry, Histogram

from config.batch_pipeline import stage_profiling_enabled

STAGES = frozenset(
    {
        'pump_cycle',
        'maintenance',
        'pull',
        'pull_queue',
        'pull_firestore',
        'pull_go',
        'admission',
        'dispatch_admission',
        'dispatch_vad',
        'dispatch_refresh',
        'worker_flight',
        'worker_flight_deep',
        'publication',
        'renew',
        'ordered_merge',
        'projection',
        'fetch_decode',
        'vad',
        'windows',
        'asr',
        'asr_recovery',
        'flight_segment',
        'flight_diarize',
        'diarize',
        'persist',
        'persist_settle',
        'strict_vad_shadow',
        'cuda_sync',
        # Contiguous phases of one GPU chain group (``diarizer.batch_pipeline._process``).
        # Each contains its leaf stages; phase minus leaves is the untimed host work
        # that still holds the GPU lock.
        'prefetch_wait',
        'chain_vad_phase',
        'chain_asr_phase',
        'chain_assemble_phase',
        'chain_diarize_phase',
    }
)


class StageTimings:
    """Per-stage wall-clock histogram; a disabled or unwired instance is a no-op.

    ``BATCH_PIPELINE_STAGE_PROFILING_ENABLED`` gates histogram creation once at
    construction (see ``config.batch_pipeline.stage_profiling_enabled``); the
    dedicated runtime passes its explicit ``CollectorRegistry`` so samples are
    exposed only on the worker's own ``/metrics`` endpoint.
    """

    def __init__(self, registry: CollectorRegistry | None = None):
        self.duration = (
            Histogram(
                'omi_batch_pipeline_stage_seconds',
                'Wall time including executor wait; pump_cycle and worker_flight contain child stages',
                ['stage'],
                buckets=(
                    0.00001,
                    0.00005,
                    0.0001,
                    0.0005,
                    0.001,
                    0.0025,
                    0.005,
                    0.01,
                    0.05,
                    0.1,
                    0.5,
                    1,
                    2,
                    5,
                    10,
                    20,
                    40,
                    80,
                    160,
                    320,
                ),
                registry=registry,
            )
            if registry is not None and stage_profiling_enabled()
            else None
        )

    def phases(self):
        """Return a contiguous phase clock: each ``mark`` observes time since the previous mark."""
        return _PhaseClock(self)

    def observe(self, stage: str, seconds: float) -> None:
        if stage not in STAGES:
            raise ValueError('worker timing stage must be static')
        histogram = self.duration
        if histogram is None:
            return
        try:
            histogram.labels(stage).observe(max(0.0, seconds))
        except Exception:
            pass  # Telemetry cannot invalidate compute or a durable transition.

    def call(self, stage, function, *args, **kwargs):
        with self.measure(stage):
            return function(*args, **kwargs)

    @contextmanager
    def measure(self, stage: str):
        if stage not in STAGES:
            raise ValueError('worker timing stage must be static')
        histogram = self.duration
        if histogram is None:
            yield
            return
        try:
            started = time.perf_counter()
        except Exception:
            yield
            return
        try:
            yield
        finally:
            try:
                histogram.labels(stage).observe(max(0.0, time.perf_counter() - started))
            except Exception:
                pass  # Telemetry cannot invalidate compute or a durable transition.


class _PhaseClock:
    """Back-to-back phase timer; disabled profiling never reads the clock."""

    def __init__(self, timings: StageTimings):
        self._timings = timings
        self._last = self._now() if timings.duration is not None else None

    @staticmethod
    def _now():
        try:
            return time.perf_counter()
        except Exception:
            return None

    def mark(self, stage: str) -> None:
        if stage not in STAGES:
            raise ValueError('worker timing stage must be static')
        if self._timings.duration is None:
            return
        now = self._now()
        if now is not None and self._last is not None:
            self._timings.observe(stage, now - self._last)
        self._last = now
