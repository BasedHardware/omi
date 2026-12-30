"""Bounded fleet counters and cumulative histogram deltas (no invented sums)."""

from collections.abc import Callable, Iterable
from threading import Lock
from typing import Any

from prometheus_client import REGISTRY, Counter
from prometheus_client.core import CounterMetricFamily, Metric
from prometheus_client.registry import Collector

from config.fleet_telemetry import REASONS, registry
from utils.product_metrics import extract_app_build

EVENTS = Counter(
    'omi_client_events_total', 'Client aggregated event deltas.', ['event', 'outcome', 'platform', 'build_channel']
)
REJECTED = Counter('omi_client_telemetry_rejected_total', 'Rejected fleet beacon requests.', ['reason'])
UPLOADS = Counter(
    'omi_sync_upload_total',
    'Server-observed upload attempts: 202 is accepted, not completed.',
    ['outcome', 'platform', 'build_channel'],
)


class FleetHistograms(Collector):
    def __init__(self, dimensions: tuple[str, ...], edges: Callable[[str], list]) -> None:
        self._lock = Lock()
        self._dimensions = dimensions
        self._edges = edges
        self._counts: dict[tuple[str, tuple[str, ...]], list[int]] = {}

    def describe(self) -> Iterable[Metric]:
        # Avoid schema/file IO when the global registry registers the collector.
        return []

    def add(self, name: str, labels: tuple[str, ...], counts: list[int]) -> None:
        with self._lock:
            current = self._counts.setdefault((name, labels), [0] * len(counts))
            for index, count in enumerate(counts):
                current[index] += count

    def observe(self, name: str, labels: tuple[str, ...], value: float) -> None:
        self.add(name, labels, [int(edge == '+Inf' or value <= edge) for edge in self._edges(name)])

    def collect(self) -> Iterable[Metric]:
        with self._lock:
            snapshot = {key: list(value) for key, value in self._counts.items()}
        families: dict[str, tuple[CounterMetricFamily, CounterMetricFamily]] = {}
        for (name, labels), counts in snapshot.items():
            buckets, total = families.setdefault(
                name,
                (
                    CounterMetricFamily(
                        'omi_client_' + name + '_bucket',
                        'Client cumulative bucket deltas; exact sum unavailable.',
                        labels=[*self._dimensions, 'le'],
                    ),
                    CounterMetricFamily(
                        'omi_client_' + name + '_count',
                        'Client histogram observation deltas.',
                        labels=self._dimensions,
                    ),
                ),
            )
            # GMP drops histogram families without a sum. These are independent
            # counters because bucket deltas cannot recover the measured sum.
            for edge, count in zip(self._edges(name), counts):
                buckets.add_metric([*labels, str(edge)], count)
            total.add_metric(labels, counts[-1])
        for pair in families.values():
            yield from pair


BASE_DIMENSIONS = ('platform', 'build_channel')
BACKLOG_DIMENSIONS = (*BASE_DIMENSIONS, 'build_band')
RING_DIMENSIONS = (*BASE_DIMENSIONS, 'drain_cohort', 'fw_band')
HISTOGRAMS = FleetHistograms(BASE_DIMENSIONS, lambda name: registry()['histograms'][name]['buckets'])
BACKLOG = FleetHistograms(
    BACKLOG_DIMENSIONS,
    lambda name: registry()['sync_backlog']['amounts'][name.removeprefix('sync_backlog_')],
)
RING = FleetHistograms(
    RING_DIMENSIONS,
    lambda name: registry()['sync_backlog']['ring']['observations'][name.removeprefix('pendant_ring_')],
)
for collector in (HISTOGRAMS, BACKLOG, RING):
    REGISTRY.register(collector)
BACKLOG_SNAPSHOTS = Counter(
    'omi_client_sync_backlog_snapshots_total',
    'Accepted client sync backlog snapshots.',
    BACKLOG_DIMENSIONS,
)
RING_PASSES = Counter(
    'omi_client_pendant_ring_transfer_pass_total',
    'Ring transfer passes reported by clients.',
    [*RING_DIMENSIONS, 'outcome'],
)
# One report per installation and UTC day, so phones and reports count phone-days. States can overlap.
UPLOAD_FILE_REPORTS = Counter(
    'omi_client_upload_files_reports_total', 'Phones that reported their refused recording files.', BASE_DIMENSIONS
)
UPLOAD_FILES = Counter(
    'omi_client_upload_files_total', 'Recording files reported by phones, by state.', [*BASE_DIMENSIONS, 'state']
)
UPLOAD_FILE_PHONES = Counter(
    'omi_client_upload_files_phones_total',
    'Phones that reported at least one recording file in a state.',
    [*BASE_DIMENSIONS, 'state'],
)


def reject(reason):
    if reason not in REASONS:
        raise ValueError('unregistered fleet rejection')
    REJECTED.labels(reason=reason).inc()


def record_summary(payload, headers=None):
    platform, channel = payload['platform'], payload['build_channel']
    for item in payload['counters']:
        EVENTS.labels(item['event'], item['outcome'], platform, channel).inc(item['count'])
    for item in payload['histograms']:
        HISTOGRAMS.add(item['name'], (platform, channel), [bucket['count'] for bucket in item['buckets']])
    if 'sync_backlog' in payload:
        record_sync_backlog(payload['sync_backlog'], platform, channel, headers)


def record_sync_backlog(snapshot: dict[str, Any], platform: str, channel: str, headers) -> None:
    spec = registry()['sync_backlog']
    build = extract_app_build(headers, build_allowlist=frozenset(spec['builds']))
    backlog_labels = (platform, channel, build)
    for key in spec['amounts'].keys() & snapshot.keys():
        BACKLOG.observe('sync_backlog_' + key, backlog_labels, snapshot[key])
    ring = snapshot.get('ring')
    if ring is not None:
        labels = (platform, channel, ring['drain_cohort'], ring['fw_band'])
        for key in spec['ring']['observations'].keys() & ring.keys():
            RING.observe('pendant_ring_' + key, labels, ring[key])
        for outcome, count in ring.get('passes', {}).items():
            RING_PASSES.labels(*labels, outcome).inc(count)
    if 'upload_files' in snapshot:
        UPLOAD_FILE_REPORTS.labels(platform, channel).inc()
        for state, count in snapshot['upload_files'].items():
            if count:
                UPLOAD_FILES.labels(platform, channel, state).inc(count)
                UPLOAD_FILE_PHONES.labels(platform, channel, state).inc()
    BACKLOG_SNAPSHOTS.labels(*backlog_labels).inc()


def record_upload(outcome, platform, channel):
    spec = registry()
    platform = platform.lower() if isinstance(platform, str) else 'unknown'
    channel = channel.lower() if isinstance(channel, str) else 'unknown'
    UPLOADS.labels(
        outcome,
        platform if platform in spec['platforms'] else 'unknown',
        channel if channel in spec['build_channels'] else 'unknown',
    ).inc()
