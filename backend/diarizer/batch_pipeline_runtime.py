"""Dedicated GPU process entrypoint: python -m diarizer.batch_pipeline_runtime.

This deployment drains already admitted work; it never admits uploads or enables
a cohort. All storage and model construction happens after the explicit switch.
"""

from database.batch_coalescing_capabilities import advertise
from utils.executors import db_executor, run_blocking

import asyncio
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import logging
import os
from contextlib import nullcontext
import signal
import subprocess
import sys
import threading
import time
from typing import Any, Callable
import urllib.error
import urllib.request

from omi_logging import configure_logging
from prometheus_client import CollectorRegistry, CONTENT_TYPE_LATEST, generate_latest
from prometheus_client.metrics_core import Metric
from prometheus_client.parser import text_string_to_metric_families
from prometheus_client.registry import Collector

from config.record_wal_storage import required_private_archive_bucket
from config.stt_cap_dispatch import execution_admission_configured as cap_dispatch_enabled, offline_enforcement_enabled
from utils.other.private_sync_get_metrics import CALLS, OBJECT_GETS
from utils.observability.stt_cap_dispatch import AUDIO_SECONDS
from utils.observability.fallback import OMI_FALLBACK_TOTAL
from utils.observability.firestore_probe_export import register_probe_collectors
from utils.stt.allowance_metrics import COLLECTORS as ALLOWANCE_WATCH_COLLECTORS
from database.batch_pipeline_upload_metrics import COLLECTORS as UPLOAD_COLLECTORS
from database.guarded_scan import COLLECTORS as SCAN_LOOP_COLLECTORS
from utils.observability import exception_events
from database.batch_pipeline_staging import RESULT_RESERVATION_COLLECTORS
from config.batch_pipeline import WORKER_PROCESSES_MAX, worker_pipeline_depth, worker_processes
from config.go_batch import compute_endpoint
from diarizer.batch_pipeline_mps import MPS_DIRECTORY_ENV, MPS_MEMORY_LIMIT, mps_daemon
from config.batch_pipeline_providers import provider_config
from config.batch_pipeline_leader import leader_lease_enabled
from config.firestore_read_levers import lever_enabled
from database._client import get_data_plane_firestore_client
from database.batch_pipeline_store import FirestoreStore
from database import batch_privacy_write_audit, batch_privacy_write_cache
from database.firestore_document_probe import FIRESTORE_BILLED_READS_BY_ORIGIN
from database.privacy_check_metrics import (
    NEGATIVE_LOOKUPS,
    COMPARISONS,
    OWNER_COMPARISONS,
    OWNER_SHADOW_ERRORS,
    TTL_KILL,
    TTL_SWITCH_READS,
    DECISION_MISMATCH,
    SHADOW_CHECKS,
    MEMO_REQUESTS,
)
from database.batch_pipeline_shadow_hook import shadow_from_env, shadow_parity_collectors
from diarizer.asr_spend import AsrSpend
from diarizer.batch_pipeline import is_fatal_cuda_error
from diarizer.batch_pipeline_phrase_boost import COLLECTORS as PHRASE_BOOST_COLLECTORS
from diarizer.batch_pipeline_flight import COLLECTORS as SINGLE_SPEAKER_ANCHOR_COLLECTORS
from diarizer.batch_pipeline_models import COLLECTORS as TDT_GRAPH_COLLECTORS
from diarizer.batch_pipeline_startup import ChainMemoryProbe, load_worker, synchronize_gpu
from utils.batch_pipeline.artifact_policy import create_artifact_store
from utils.batch_pipeline.capacity import PoolCapacity
from utils.batch_pipeline.commit_wake_sender import sender_from_env as commit_wake_sender_from_env
from utils.batch_pipeline.metrics import QueueMetrics
from utils.batch_pipeline.language_metrics import ROUTES as LANGUAGE_ROUTES
from utils.batch_pipeline.correctness_metrics import TRANSITIONS, DURATION, LABELS
from utils.batch_pipeline.gpu_skip_metrics import register_on as register_gpu_skip_counters
from utils.batch_pipeline.worker_metrics import COLLECTORS as WORKER_IO_COLLECTORS, commit_wake as commit_wake_count
from utils.batch_pipeline.errors import FatalGpuError
from utils.batch_pipeline.merge_wait import COLLECTORS as MERGE_WAIT_COLLECTORS
from utils.batch_pipeline import claimable_ready
from utils.batch_pipeline.leader import CLAIMABLE_CENSUS, PUMP_RECOVERY, WORKER_QUEUE_METRICS, LeaderLease
from utils.batch_pipeline.pump import Pump
from utils.batch_pipeline.result_protocol import REFUSED as RESULT_PROTOCOL_REFUSED
from utils.batch_pipeline.scheduler import Scheduler
from utils.batch_pipeline.stage_timings import StageTimings
from database.batch_pipeline_shadow import ShadowStore
from utils.batch_pipeline.shadow_worker import ShadowRunner
from utils.batch_pipeline.shadow_metrics import COLLECTORS as SHADOW_COLLECTORS
from utils.executors import shutdown_executors
from utils.other.local_storage import create_storage_client
from utils.rollout_cohorts import configure_rollout_runtime
from utils.rollout.runtime_percent import register_runtime_percent

logger = logging.getLogger(__name__)


class RuntimeState:
    def __init__(self):
        self.ready = False
        self.stopping = False
        self.fatal = False
        self.ticked_at = time.monotonic()

    def healthy(self) -> bool:
        return time.monotonic() - self.ticked_at < 60


class SynchronizedWorker:
    def __init__(
        self,
        worker: Any,
        synchronize: Callable[[], None] = synchronize_gpu,
        on_fatal: Callable[[], None] | None = None,
        memory_probe: Any = None,
        timings: StageTimings | None = None,
        asr_spend: AsrSpend | None = None,
    ):
        self.worker = worker
        self.synchronize = synchronize
        self.on_fatal = on_fatal
        self.memory_probe = memory_probe
        self.timings = timings or StageTimings()
        self.asr_spend = asr_spend
        self._unavailable = False

    def process_batch(self, items, **kwargs):
        return self._process(items, self.worker.process_batch, **kwargs)

    def prepare_first(self, items):
        prepare = getattr(self.worker, 'prepare_first', None)
        return prepare(items) if prepare is not None else None

    def offer_vad(self, prepared, valid):
        offer = getattr(self.worker, 'offer_vad', None)
        if offer:
            offer(prepared, valid)

    def dispatch_vad_candidate(self):
        candidate = getattr(self.worker, 'dispatch_vad_candidate', None)
        return candidate() if candidate else None

    def run_prepared_vad(self, candidate, pending):
        return self.worker.run_prepared_vad(candidate, pending, self.synchronize)

    def process_batch_deferred(self, items, dispatch_receipts=None, **kwargs):
        process = getattr(self.worker, 'process_batch_deferred', self.worker.process_batch)
        if dispatch_receipts is not None:
            # SCA-5987 PR B: Pump hands receipts only to a wrapper that names this parameter.
            kwargs['dispatch_receipts'] = dispatch_receipts
        return self._process(items, process, **kwargs)

    def _process(self, items, process, **kwargs):
        if self._unavailable:
            raise FatalGpuError('GPU chain unavailable; restart required')
        pending = None
        try:
            baseline = self.memory_probe.begin() if self.memory_probe else None
            with self.asr_spend.flight() if self.asr_spend is not None else nullcontext():
                try:
                    pending = process(items, **kwargs)
                    return pending
                finally:
                    # Python completion is not CUDA completion. Never publish before
                    # quiescence, even for a dedicated GPU with no live reservation.
                    # Profiling times the existing synchronize; it adds no new one.
                    self.timings.call('cuda_sync', self.synchronize)
                    if self.memory_probe:
                        sample = self.memory_probe.finish(baseline)
                        logger.info(
                            'event=batch_chain_memory items=%d audio_seconds=%.3f sample=%s',
                            len(items),
                            sum(item.duration_seconds for item in items),
                            sample,
                        )
        except Exception as error:
            # Synchronization can fail after compute handed off writes. Fatal
            # CUDA must not leave those writes running beyond the receipt.
            # Keep the poisoned GPU slot held until that fatal drain completes.
            close = getattr(pending, 'close', None)
            if callable(close):
                close()
            if is_fatal_cuda_error(error):
                self._unavailable = True
                if self.on_fatal:
                    self.on_fatal()
                raise FatalGpuError('fatal CUDA error; restart GPU chain') from error
            raise


def python_scheduler_enabled() -> bool:
    # Restart-only. Unknown values keep the existing Python queue draining.
    return os.getenv('BATCH_PIPELINE_PYTHON_SCHEDULER_ENABLED', '').strip().lower() not in {'0', 'false', 'off'}


def health_server(
    state: RuntimeState, registry: CollectorRegistry, port: int, host: str = '0.0.0.0'
) -> ThreadingHTTPServer:
    if python_scheduler_enabled():
        register_runtime_percent(registry)  # Scrapes refresh the rollout document in Firestore.
    register_probe_collectors(registry)  # Every child exports before the pod's merge_metrics.
    registry.register(FIRESTORE_BILLED_READS_BY_ORIGIN)
    registry.register(OBJECT_GETS)
    registry.register(CALLS)
    registry.register(LANGUAGE_ROUTES)
    registry.register(RESULT_PROTOCOL_REFUSED)
    registry.register(OMI_FALLBACK_TOTAL)
    for collector in WORKER_IO_COLLECTORS:
        registry.register(collector)
    for collector in SHADOW_COLLECTORS:
        registry.register(collector)
    for collector in MERGE_WAIT_COLLECTORS:
        registry.register(collector)
    if cap_dispatch_enabled() or offline_enforcement_enabled('batch'):
        registry.register(AUDIO_SECONDS)
    for collector in ALLOWANCE_WATCH_COLLECTORS:  # batch_gpu observations live in the default registry
        registry.register(collector)
    for collector in UPLOAD_COLLECTORS:
        registry.register(collector)
    for collector in RESULT_RESERVATION_COLLECTORS:
        registry.register(collector)
    TRANSITIONS.labels('empty_asr_attempt', 'gpu_worker')  # Distinguish zero events from an incomplete canary scrape.
    registry.register(TRANSITIONS)
    registry.register(DURATION)
    registry.register(LABELS)
    for collector in (
        NEGATIVE_LOOKUPS,
        COMPARISONS,
        OWNER_COMPARISONS,
        OWNER_SHADOW_ERRORS,
        TTL_KILL,
        TTL_SWITCH_READS,
        DECISION_MISMATCH,
        SHADOW_CHECKS,
        MEMO_REQUESTS,
        batch_privacy_write_cache.TOKENLESS,
        batch_privacy_write_cache.TOKENLESS_SHADOW,
        batch_privacy_write_audit.AUDIT_BY_ROLE,
        batch_privacy_write_audit.AUDIT,
        batch_privacy_write_audit.INCOMPLETE,
    ):
        registry.register(collector)
    register_gpu_skip_counters(registry)  # diarization decisions + per-unit FP32-parity counters
    for collector in PHRASE_BOOST_COLLECTORS:  # Parakeet per-owner phrase boosting LRU and recaptures.
        registry.register(collector)
    # Kernel fast path (SCA-5987): TDT graph captures and the two-anchor single-speaker bypass.
    for collector in (*TDT_GRAPH_COLLECTORS, *SINGLE_SPEAKER_ANCHOR_COLLECTORS):
        registry.register(collector)
    for collector in SCAN_LOOP_COLLECTORS:  # Lease/retry recovery under the PUMP_RECOVERY lease (SCA-7909).
        registry.register(collector)
    for collector in shadow_parity_collectors():  # Caller denominator/freshness also export in primary-only mode.
        registry.register(collector)
    # Repeating `event=... exception_type=...` warnings feed omi-error-loop-repeating (SCA-8084).
    exception_events.install()
    registry.register(exception_events.EXCEPTION_EVENTS)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == '/metrics':
                body, status, content_type = generate_latest(registry), 200, CONTENT_TYPE_LATEST
            elif self.path in {'/health', '/ready'}:
                ok = state.healthy() and (self.path == '/health' or (state.ready and not state.stopping))
                body, status, content_type = (b'ok' if ok else b'unavailable'), (200 if ok else 503), 'text/plain'
            else:
                body, status, content_type = b'not found', 404, 'text/plain'
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            pass  # Probe paths never become per-request logs.

    server = ThreadingHTTPServer((host, port), Handler)
    threading.Thread(target=server.serve_forever, name='batch-health', daemon=True).start()
    return server


# Prometheus-adapter drops a sampler series older than 60s
# (charts/batch-pipeline-worker/prometheus-adapter-rules.yaml); sample well inside it.
METRICS_SAMPLE_SECONDS = 15


async def supervise(
    pump: Any,
    state: RuntimeState,
    stop_event: asyncio.Event,
    sample_queue: bool = True,
    *,
    worker_sampler_lease: LeaderLease | None = None,
) -> None:
    async def tick():
        while True:
            state.ticked_at = time.monotonic()
            await asyncio.sleep(5)

    async def sample():
        # Independent of run_once: a replica inside a multi-minute GPU batch
        # still refreshes its queue gauges, so the HPA never goes blind when
        # every replica is busy. Failures retain the last sample and freshness.
        while True:
            started = time.monotonic()
            try:
                await pump.sample_metrics()
            except Exception as error:
                logger.warning('event=batch_queue_metrics outcome=retry exception_type=%s', type(error).__name__)
            await asyncio.sleep(max(0, METRICS_SAMPLE_SECONDS - (time.monotonic() - started)))

    async def renew_sampler_lease(lease: LeaderLease):
        while True:
            await asyncio.sleep(min(METRICS_SAMPLE_SECONDS, lease.ttl_seconds / 3))
            # Keep the 30 s lease alive across both slow Firestore reads and the
            # 15 s sample sleep (whose interval equals the lease half-TTL).
            if lever_enabled('batch_metrics_oldest_leader') and leader_lease_enabled() and lease.is_current_holder():
                await run_blocking(db_executor, lease.acquire)

    tasks = [asyncio.create_task(tick())]
    if sample_queue and callable(getattr(pump, 'sample_metrics', None)):
        tasks.append(asyncio.create_task(sample()))
        if worker_sampler_lease is not None:
            tasks.append(asyncio.create_task(renew_sampler_lease(worker_sampler_lease)))
    state.ready = True
    try:
        await pump.run(stop_event)
        if state.fatal:
            raise RuntimeError('GPU chain quarantined; process restart required')
    finally:
        state.ready = False
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        claimable = getattr(getattr(pump, 'metrics', None), 'claimable', None)
        if claimable is not None:
            await run_blocking(db_executor, claimable.release)
        if worker_sampler_lease is not None:
            await run_blocking(db_executor, worker_sampler_lease.release)


# SIGTERM stops new pulls at once and lets the current chain finish. A chain
# still running after this many seconds is abandoned: its leases are refunded
# (no attempt charge, claimable at once) and the process exits without waiting
# for CUDA. The chart's terminationGracePeriodSeconds (480) leaves room for that.
DRAIN_DEADLINE_SECONDS = 360


async def abandon_after(seconds: float, pump: Callable[[], Any], exit: Callable[[int], None] = os._exit) -> None:
    """Refund what the pump still holds, then exit; cancelled if the drain finishes first."""
    await asyncio.sleep(seconds)
    current = pump()
    refunded = await current.refund_held() if current is not None else 0
    logger.warning('event=batch_worker_drain outcome=deadline refunded=%d', refunded)
    # os._exit: the abandoned chain's executor thread cannot be joined, and an
    # ordinary interpreter exit would wait for it.
    exit(0)


async def run_process(store: Any, artifacts: Any, registry: CollectorRegistry, state: RuntimeState) -> None:
    local = python_scheduler_enabled()
    go_endpoint = compute_endpoint()
    if not local and go_endpoint is None:
        raise ValueError('disabling the Python scheduler requires Go compute')
    if local:
        try:
            await run_blocking(db_executor, advertise, store)
        except Exception:
            logger.warning('event=batch_coalescing outcome=capability_unavailable')
    config = provider_config()
    if config.pool_kind != 'dedicated_batch':
        raise ValueError('worker deployment requires the dedicated batch GPU pool')
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    pump = None
    deadline = None

    def stop():
        nonlocal deadline
        state.stopping = True
        stop_event.set()
        if deadline is None:
            deadline = loop.create_task(abandon_after(DRAIN_DEADLINE_SECONDS, lambda: pump))

    def fatal():
        state.fatal = True
        loop.call_soon_threadsafe(stop)

    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop)
    try:
        # Startup models off the event loop. Readiness remains closed until the
        # entire BF16 ASR / FP32 segmentation chain and graph policy are ready.
        worker = await asyncio.to_thread(load_worker, artifacts)
        # One shared stage-timing instance spans the worker chain, its CUDA
        # quiescence and the pump; samples land on the worker's own registry.
        timings = StageTimings(registry)
        worker.timings = timings
        from utils.batch_pipeline.compute_client import shadow_from_env

        # Lazy client creation keeps a dark rollout independent of API config.
        def shadow_recover(segment):
            return shadow_from_env().shadow_recover(segment)

        pump_leader = worker_sampler_lease = metrics = None
        if local:
            pump_leader = LeaderLease(store, PUMP_RECOVERY, ttl_seconds=30)
            worker_sampler_lease = LeaderLease(store, WORKER_QUEUE_METRICS, ttl_seconds=30)
            metrics = QueueMetrics(
                registry,
                worker_release=os.environ.get('BATCH_PIPELINE_WORKER_RELEASE', 'unscoped'),
                namespace=os.environ.get('POD_NAMESPACE', 'unscoped'),
                capacity_sampling=True,
                live_ready_leader=pump_leader,
                worker_sampler_leader=worker_sampler_lease,
                claimable_leader=LeaderLease(store, CLAIMABLE_CENSUS, ttl_seconds=claimable_ready.CENSUS_TTL),
                # With queue election bypassed, the pump leader samples the uncapped count.
                uncapped_leader=pump_leader,
                # Keep queue freshness inside the adapter's 60s window. Lease
                # checks and the per-pod heartbeat still run every 15s.
                oldest_min_refresh_seconds=2 * METRICS_SAMPLE_SECONDS,
                retry_min_refresh_seconds=90,
                lifecycle_refresh_seconds=480,
            )
        pump_factory = Pump
        if go_endpoint is not None:
            from utils.batch_pipeline.remote_scheduler import mixed_pump_factory

            pump_factory = mixed_pump_factory(artifacts, *go_endpoint)
        pump = pump_factory(
            Scheduler(store, metrics=metrics) if local else None,
            SynchronizedWorker(
                worker, on_fatal=fatal, memory_probe=ChainMemoryProbe(), timings=timings, asr_spend=AsrSpend(registry)
            ),
            metrics=metrics,
            timings=timings,
            batch_size=config.batch_size,
            flights=worker_pipeline_depth(),
            capacity=lambda: PoolCapacity(
                observed_at=time.time(), available_slots=config.batch_size, max_item_seconds=config.max_unit_seconds
            ),
            # One replica runs recovery/drain per tick; a holder stuck in a long
            # GPU batch hands over after the TTL. Fails open on store errors.
            leader=pump_leader,
            inline_metrics=False,  # supervise() samples on its own task.
            shadow=ShadowRunner(ShadowStore(store), shadow_recover, process_index=process_index()) if local else None,
            # Reliability experiment commit_wake: the hook decides per owner and sends nothing while it is off.
            on_committed=commit_wake_sender_from_env(count=commit_wake_count) if local else None,
        )
        # One child per pod publishes the local heartbeat and contends for the
        # fleet sampler. The pod supervisor restarts the pod if that child exits.
        await supervise(
            pump,
            state,
            stop_event,
            sample_queue=local and os.getenv(PROCESS_INDEX_ENV, '0') == '0',
            worker_sampler_lease=worker_sampler_lease,
        )
    finally:
        if deadline is not None:
            deadline.cancel()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.remove_signal_handler(sig)


# Several pump processes per GPU (BATCH_PIPELINE_WORKER_PROCESSES): one
# process's CPU, IO and Python time inside its chain leaves the device idle, and
# a sibling's kernels fill that gap. Each child is the unchanged single-process
# runtime with its own models, leases and fences, exactly like another replica;
# it serves probes and metrics on loopback only. The parent owns the pod's port.
PROCESS_INDEX_ENV = 'BATCH_PIPELINE_WORKER_PROCESS_INDEX'


def process_index() -> int | None:
    """This child's index under the per-pod supervisor; None in a single-process pod."""
    raw = os.getenv(PROCESS_INDEX_ENV)
    return int(raw) if raw is not None and raw.isdigit() else None


CHILD_PORT_BASE = 8081
CHILD_PROBE_SECONDS = 5


class WorkerProcess:
    def __init__(self, index: int, port: int, process: Any):
        self.index = index
        self.port = port
        self.process = process

    @classmethod
    def spawn(cls, index: int) -> 'WorkerProcess':
        port = CHILD_PORT_BASE + index
        env = {**os.environ, PROCESS_INDEX_ENV: str(index), 'PORT': str(port)}
        return cls(index, port, subprocess.Popen([sys.executable, '-m', 'diarizer.batch_pipeline_runtime'], env=env))

    def poll(self) -> int | None:
        return self.process.poll()

    def terminate(self) -> None:
        if self.process.poll() is None:
            self.process.send_signal(signal.SIGTERM)

    def get(self, path: str) -> tuple[int, bytes]:
        try:
            with urllib.request.urlopen(f'http://127.0.0.1:{self.port}{path}', timeout=CHILD_PROBE_SECONDS) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            return error.code, b''
        except OSError:
            return 0, b''


# Live speaker embedding (SCA-5987): with this port set, the supervisor also runs
# diarizer.live_embedding_app as one more MPS client of the pod's daemon. It is a
# child like the pumps: its exit restarts the pod, and pod /health, /ready and
# /metrics include it, so the Service that sends it callers' traffic only lists
# a pod once its model has loaded. It needs the MPS daemon and a device cap.
LIVE_EMBEDDING_PORT_ENV = 'BATCH_PIPELINE_LIVE_EMBEDDING_PORT'
LIVE_EMBEDDING_MEMORY_ENV = 'BATCH_PIPELINE_LIVE_EMBEDDING_MEMORY_LIMIT'
# Serving on after SIGTERM while the endpoint removal reaches every caller's node.
LIVE_EMBEDDING_DRAIN_SECONDS = 10.0


def live_embedding_config() -> tuple[int, str, float] | None:
    """(port, device cap, drain seconds), or None when the pod serves no embedding."""
    raw = os.getenv(LIVE_EMBEDDING_PORT_ENV, '').strip()
    if not raw:
        return None
    port = int(raw)
    if not CHILD_PORT_BASE + WORKER_PROCESSES_MAX <= port <= 65535:
        raise RuntimeError(f'{LIVE_EMBEDDING_PORT_ENV} must not collide with the pump ports')
    limit = os.getenv(LIVE_EMBEDDING_MEMORY_ENV, '').strip().upper()
    if not MPS_MEMORY_LIMIT.fullmatch(limit):
        raise RuntimeError(f'{LIVE_EMBEDDING_MEMORY_ENV} must cap the embedding client, like 2560M')
    return port, limit, LIVE_EMBEDDING_DRAIN_SECONDS


class EmbeddingProcess(WorkerProcess):
    """The live embedding server; SIGTERM waits ``drain_seconds`` so endpoints drop the pod first."""

    def __init__(self, index: int, port: int, process: Any, drain_seconds: float = 0.0):
        super().__init__(index, port, process)
        self.drain_seconds = drain_seconds
        self._stop: threading.Timer | None = None

    @classmethod
    def spawn_server(cls, index: int, port: int, limit: str, drain_seconds: float) -> 'EmbeddingProcess':
        env = {key: value for key, value in os.environ.items() if key != PROCESS_INDEX_ENV}
        env.update(
            {
                'PORT': str(port),
                # MPS enforces the device cap per client; the app bounds torch's allocator to match.
                'CUDA_MPS_PINNED_DEVICE_MEM_LIMIT': f'0={limit}',
                'LIVE_EMBEDDING_MEMORY_LIMIT': limit,
            }
        )
        process = subprocess.Popen([sys.executable, '-m', 'diarizer.live_embedding_app'], env=env)
        logger.info('event=live_embedding outcome=spawned port=%d limit=%s', port, limit)
        return cls(index, port, process, drain_seconds)

    def terminate(self) -> None:
        if self.process.poll() is not None or self._stop is not None:
            return
        self._stop = threading.Timer(self.drain_seconds, super().terminate)
        self._stop.daemon = True
        self._stop.start()


class SupervisorState:
    def __init__(self, children: list):
        self.children = children
        self.stopping = False
        self.ticked_at = time.monotonic()

    def probe(self, children: list, path: str) -> list[tuple[int, bytes]]:
        # Concurrent, so one pod probe costs one child round trip, not N,
        # inside the kubelet's probe timeout.
        if not children:
            return []
        with ThreadPoolExecutor(max_workers=len(children)) as pool:
            return list(pool.map(lambda child: child.get(path), children))

    def healthy(self) -> bool:
        # A child that already exited is the supervisor's to handle; a running
        # child whose event loop stalls fails liveness exactly as one process would.
        running = [child for child in self.children if child.poll() is None]
        ticking = time.monotonic() - self.ticked_at < 60
        return ticking and all(status == 200 for status, _ in self.probe(running, '/health'))

    def ready(self) -> bool:
        # The pod takes no traffic of its own, but readiness gates rollout:
        # open only once every child has loaded its whole chain. A child's own
        # /ready already requires its event loop to tick.
        if self.stopping or time.monotonic() - self.ticked_at >= 60:
            return False
        if any(child.poll() is not None for child in self.children):
            return False
        return all(status == 200 for status, _ in self.probe(self.children, '/ready'))


class _Families(Collector):
    def __init__(self, families: list[Metric]):
        self.families = families

    def collect(self) -> list[Metric]:
        return self.families


def merge_metrics(pages: list[tuple[int, bytes]]) -> bytes:
    """One exposition for the pod: each child's series gain ``worker_process``.

    Queue gauges come only from the sampling child, and the HPA rules take a max
    per pod, so neither queue depth nor chain occupancy multiplies by the count.
    """
    merged: dict[str, Metric] = {}
    for index, page in pages:
        for family in text_string_to_metric_families(page.decode()):
            target = merged.setdefault(family.name, Metric(family.name, family.documentation, family.type, family.unit))
            target.samples.extend(
                sample._replace(labels={**sample.labels, 'worker_process': str(index)}) for sample in family.samples
            )
    registry = CollectorRegistry(auto_describe=False)
    registry.register(_Families(list(merged.values())))
    return generate_latest(registry)


def pod_server(state: SupervisorState, port: int) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == '/metrics':
                pages = zip(state.children, state.probe(state.children, '/metrics'))
                # An unreachable child drops out of one scrape; its series go
                # stale and the adapter's freshness gate treats them as missing.
                body = merge_metrics([(child.index, page) for child, (status, page) in pages if status == 200])
                status, content_type = 200, CONTENT_TYPE_LATEST
            elif self.path in {'/health', '/ready'}:
                ok = state.healthy() if self.path == '/health' else state.ready()
                body, status, content_type = (b'ok' if ok else b'unavailable'), (200 if ok else 503), 'text/plain'
            else:
                body, status, content_type = b'not found', 404, 'text/plain'
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            pass  # Probe paths never become per-request logs.

    server = ThreadingHTTPServer(('0.0.0.0', port), Handler)
    threading.Thread(target=server.serve_forever, name='batch-pod-health', daemon=True).start()
    return server


def supervise_processes(
    count: int,
    port: int,
    spawn: Callable[[int], Any] = WorkerProcess.spawn,
    poll_seconds: float = 1.0,
    extra: Callable[[int], Any] | None = None,
) -> int:
    """Run ``count`` worker processes until SIGTERM or the first child exit.

    SIGTERM reaches every child, and each drains its own chain. Any child that
    exits unrequested, including a fatal-CUDA quarantine, drains its siblings
    and returns non-zero so Kubernetes replaces the whole pod and its GPU state.
    """
    stop = threading.Event()
    handlers = {sig: signal.signal(sig, lambda *_: stop.set()) for sig in (signal.SIGTERM, signal.SIGINT)}
    state = SupervisorState([])
    server = None
    exited = None
    try:
        for index in range(count):
            state.children.append(spawn(index))
        if extra is not None:
            state.children.append(extra(count))
        server = pod_server(state, port)
        while not stop.is_set() and exited is None:
            state.ticked_at = time.monotonic()
            exited = next((child for child in state.children if child.poll() is not None), None)
            if exited is None:
                stop.wait(poll_seconds)
    finally:
        state.stopping = True
        if exited is not None:
            logger.error(
                'event=batch_worker_process outcome=exited index=%d returncode=%s', exited.index, exited.poll()
            )
        for child in state.children:
            child.terminate()
        # Keep liveness ticking: the drain is bounded by each child's chain and
        # the pod's termination grace, never by a supervisor deadline.
        while any(child.poll() is None for child in state.children):
            state.ticked_at = time.monotonic()
            time.sleep(poll_seconds)
        if server is not None:
            server.shutdown()
            server.server_close()
        for sig, handler in handlers.items():
            signal.signal(sig, handler)
    if exited is not None:
        return exited.poll() or 1  # An unrequested clean exit still restarts the pod.
    drained = [child.poll() for child in state.children]
    return next((code for code in drained if code not in (0, -signal.SIGTERM)), 0)


def configure_worker_logging() -> None:
    """Send INFO to stdout and WARNING+ to stderr, with the shared quiet HTTP-client levels.

    basicConfig wrote every INFO line to stderr, which GKE stores as ERROR, and that
    stream has no INFO exclusion: about 6 GiB/day, nearly half of it one httpx line per
    workerd-intake POST (SCA-3664). Text format keeps every textPayload filter matching.
    BATCH_WORKER_SPLIT_LOGGING_ENABLED=false restores basicConfig.
    """
    if os.getenv('BATCH_WORKER_SPLIT_LOGGING_ENABLED', 'true').strip().lower() == 'false':
        logging.basicConfig(level=logging.INFO)
        return
    configure_logging('batch-pipeline-worker', default_format='text')


def main() -> None:
    configure_worker_logging()
    if os.getenv('BATCH_PIPELINE_WORKER_ENABLED', 'false').lower() != 'true':
        logger.info('event=batch_worker outcome=disabled')
        return
    processes = worker_processes()
    if processes > 1 and PROCESS_INDEX_ENV not in os.environ:
        logger.info('event=batch_worker outcome=supervising processes=%d', processes)
        embedding = live_embedding_config()
        with mps_daemon(processes) as mps_env:
            # Sharing the L4 without MPS would time-slice the live server behind whole pump kernels.
            if embedding is not None and not mps_env:
                raise RuntimeError('live embedding requires the pod MPS daemon; unset its port to serve none')
            previous = {key: os.environ.pop(key) for key in MPS_DIRECTORY_ENV if key in os.environ}
            try:
                os.environ.update(mps_env)
                extra = {}
                if embedding is not None:
                    extra['extra'] = lambda index: EmbeddingProcess.spawn_server(index, *embedding)
                code = supervise_processes(processes, int(os.getenv('PORT', '8080')), **extra)
            finally:
                for key in MPS_DIRECTORY_ENV:
                    os.environ.pop(key, None)
                os.environ.update(previous)
        raise SystemExit(code)
    if PROCESS_INDEX_ENV not in os.environ and live_embedding_config() is not None:
        raise RuntimeError('live embedding runs under the multi-process supervisor; set processes >= 2')
    # Namespace validation is mandatory before either cloud client is touched.
    namespace = os.environ['BATCH_PIPELINE_NAMESPACE']
    store = FirestoreStore(namespace)
    if not os.getenv('FIRESTORE_EMULATOR_HOST') and not os.getenv('OMI_FIRESTORE_DATA_PLANE_PROJECT'):
        raise RuntimeError('explicit customer data-plane project required')
    # Retained audio lives here: a worker without it must not start and lease work.
    required_private_archive_bucket()
    # Keep the validated lazy store for legacy Go artifact authorization.
    # Session-staged Go audio and results use generation-pinned storage directly.
    if python_scheduler_enabled():
        store = shadow_from_env(FirestoreStore(namespace, firestore_client=get_data_plane_firestore_client()))
        # The worker evaluates live-reuse admission (sync_live_dedupe_active_for)
        # on admitted work items; bind the cached cohort resolver before pumping.
        configure_rollout_runtime()
    artifacts = create_artifact_store(
        store,
        create_storage_client(),
        os.environ['BUCKET_BATCH_PIPELINE'],
        os.environ.get('ENCRYPTION_SECRET', '').encode(),
    )
    state = RuntimeState()
    registry = CollectorRegistry()
    # A supervised child is reachable only through the parent's pod port.
    host = '127.0.0.1' if PROCESS_INDEX_ENV in os.environ else '0.0.0.0'
    server = health_server(state, registry, int(os.getenv('PORT', '8080')), host)
    try:
        asyncio.run(run_process(store, artifacts, registry, state))
    finally:
        state.stopping = True
        server.shutdown()
        server.server_close()
        shutdown_executors()


if __name__ == '__main__':
    main()
