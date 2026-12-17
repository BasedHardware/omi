"""One scrape endpoint for backend-sync's two supervised processes."""

import asyncio
import os
import socket
from collections.abc import Iterator
from contextlib import ExitStack
from pathlib import Path

from prometheus_client import CollectorRegistry, REGISTRY, generate_latest, start_http_server
from prometheus_client.metrics_core import Metric
from prometheus_client.multiprocess import MultiProcessCollector
from prometheus_client.parser import text_string_to_metric_families
from prometheus_client.registry import Collector
from prometheus_client.samples import Sample

from utils.executors import cleanup_executor, run_blocking

# In-flight work and configured capacity are disjoint across workers. Stock,
# store snapshots, one-hot config, and custom collectors have one local owner.
# A process-local breaker is open for the instance if any live worker opened it.
_SUM_GAUGES = frozenset(
    {
        'omi_executor_task_active',
        'omi_executor_task_queued',
        'omi_executor_max_workers',
        'omi_pinecone_mutations_inflight',
        'backend_listen_active_ws_connections',
        'omi_live_stt_open_streams',
        'omi_listen_live_no_audio_sessions',
        'omi_held_content_pcm_custody_seconds',
        'omi_stt_shape_posts_inflight',
        'omi_stt_window_sessions_active',
        'omi_stt_window_sessions_capacity',
        'omi_stt_managed_legs_open',
        'pusher_sessions_degraded',
        'process_resident_memory_bytes',
        'process_virtual_memory_bytes',
        'process_open_fds',
        # SCA-3508 (c') drain: per-process series (the pod label carries the pid), so a sum is a union.
        'bpp_global_epoch_seen',
        'bpp_cert_inflight',
    }
)

_MAX_GAUGES = frozenset(
    {
        'llm_gateway_circuit_open',
        'omi_stt_provider_circuit_open',
        'omi_prerecorded_vendor_breaker_open',
    }
)

_AGE_CLOCK = 'omi_batch_pipeline_census_state_age_observed_at_seconds'
_AGE_BUCKETS = 'omi_batch_pipeline_census_state_units_older_than'


def _hourly_census_families(workers: list[dict[str, Metric]]) -> Iterator[Metric]:
    """Scheduler requests can land on either worker. Select each stock as one group."""
    newest: dict[tuple[str, str], tuple[Sample, list[Sample]]] = {}
    metrics: dict[str, Metric] = {}
    for worker in workers:
        clock, buckets = worker.get(_AGE_CLOCK), worker.get(_AGE_BUCKETS)
        if not clock or not buckets:
            continue
        by_stock: dict[tuple[str, str], list[Sample]] = {}
        for sample in buckets.samples:
            stock = sample.labels['machine'], sample.labels['state']
            by_stock.setdefault(stock, []).append(sample)
        for sample in clock.samples:
            stock = sample.labels['machine'], sample.labels['state']
            if stock in by_stock and (stock not in newest or sample.value > newest[stock][0].value):
                newest[stock] = sample, by_stock[stock]
        for family in (clock, buckets):
            metrics.setdefault(family.name, Metric(family.name, family.documentation, 'gauge'))
    for sample, stock_buckets in newest.values():
        metrics[_AGE_CLOCK].add_sample(sample.name, sample.labels, sample.value)
        for bucket in stock_buckets:
            metrics[_AGE_BUCKETS].add_sample(bucket.name, bucket.labels, bucket.value)
    yield from metrics.values()


async def _send_worker_metrics(_reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        async with asyncio.timeout(1):
            writer.write(await run_blocking(cleanup_executor, generate_latest, REGISTRY))
            await writer.drain()
            writer.close()
            await writer.wait_closed()
    except (ConnectionError, TimeoutError):
        writer.transport.abort()
    finally:
        writer.close()


async def start_worker_metrics(directory: str) -> asyncio.Server:
    address = Path(directory) / f'{os.getpid()}.sock'
    return await asyncio.start_unix_server(_send_worker_metrics, path=address)


def remove_worker_socket(directory: str, pid: int) -> None:
    root = Path(directory)
    (root / f'{pid}.sock').unlink(missing_ok=True)
    # Gauge values come from live registries. Only the event files survive exit.
    for path in root.glob(f'gauge_*_{pid}.db'):
        path.unlink(missing_ok=True)


def _scrape(address: Path) -> list[Metric]:
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(1)
            connection.connect(str(address))
            with connection.makefile('r', encoding='utf-8') as stream:
                return list(text_string_to_metric_families(stream.read()))
    except (OSError, ValueError):
        # A scrape can race worker exit. Persistent event metrics still include it.
        return []


class WorkerGroupCollector(Collector):
    def __init__(self, directory: str):
        self.directory = Path(directory)

    def collect(self) -> Iterator[Metric]:
        # Unlike gauges, event metrics must never regress when a worker exits.
        files = [
            str(path)
            for pattern in ('counter_*.db', 'histogram_*.db', 'summary_*.db')
            for path in sorted(self.directory.glob(pattern))
        ]
        persisted = {family.name: family for family in MultiProcessCollector.merge(files)}
        yield from persisted.values()

        addresses = sorted(self.directory.glob('*.sock'))
        try:
            leader = self.directory.joinpath('maintenance.owner').read_text().strip()
        except FileNotFoundError:
            leader = ''
        addresses.sort(key=lambda path: path.stem != leader)

        owned: dict[str, Metric] = {}
        aggregated: dict[str, Metric] = {}
        hourly: list[dict[str, Metric]] = []
        values: dict[tuple[str, str, tuple[tuple[str, str], ...]], float] = {}
        for address in addresses:
            worker_hourly = {}
            for family in _scrape(address):
                if family.name in persisted:
                    continue
                if family.name in {_AGE_CLOCK, _AGE_BUCKETS}:
                    worker_hourly[family.name] = family
                    continue
                take_max = family.name in _MAX_GAUGES
                if family.type != 'gauge' or (not take_max and family.name not in _SUM_GAUGES):
                    owned.setdefault(family.name, family)
                    continue
                aggregated.setdefault(family.name, Metric(family.name, family.documentation, 'gauge'))
                for sample in family.samples:
                    key = family.name, sample.name, tuple(sorted(sample.labels.items()))
                    if take_max:
                        values[key] = max(values.get(key, sample.value), sample.value)
                    else:
                        values[key] = values.get(key, 0) + sample.value
            hourly.append(worker_hourly)
        for (family_name, sample_name, labels), value in values.items():
            aggregated[family_name].add_sample(sample_name, dict(labels), value)

        yield from owned.values()
        yield from aggregated.values()
        yield from _hourly_census_families(hourly)


def worker_group_registry(directory: str) -> CollectorRegistry:
    registry = CollectorRegistry()
    registry.register(WorkerGroupCollector(directory))
    return registry


def start_scrape_server(directory: str, port: int, cleanup: ExitStack) -> None:
    server, thread = start_http_server(port, addr='127.0.0.1', registry=worker_group_registry(directory))
    cleanup.callback(thread.join, 1)
    cleanup.callback(server.server_close)
    cleanup.callback(server.shutdown)
