"""Bounded fleet counters and cumulative histogram deltas (no invented sums)."""

from collections.abc import Iterable
from threading import Lock
from typing import Any

from prometheus_client import REGISTRY, Counter
from prometheus_client.core import CounterMetricFamily, Metric
from prometheus_client.registry import Collector

from config.fleet_telemetry import REASONS, registry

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
    """Cumulative bucket deltas, labeled event deltas and per-build rollups.

    One collector so none of these families exports ``_created`` children.
    """

    def __init__(self) -> None:
        self._lock = Lock()
        self._counts: dict[tuple[str, str, str, tuple[str, ...]], list[int]] = {}
        self._rollups: dict[tuple[str, str, str], list[int]] = {}
        self._events: dict[tuple[str, str, str, str, tuple[str, ...]], int] = {}

    def describe(self) -> Iterable[Metric]:
        # Avoid schema/file IO when the global registry registers the collector.
        return []

    def add(
        self,
        name: str,
        platform: str,
        channel: str,
        buckets: list[dict[str, Any]],
        labels: tuple[str, ...] = (),
        build_band: str | None = None,
    ) -> None:
        spec = registry()['histograms'][name]
        rollup = spec.get('build_rollup')
        coarse: list[int] = []
        if rollup and build_band is not None:
            by_edge = {bucket['le']: bucket['count'] for bucket in buckets}
            coarse = [by_edge[edge] for edge in rollup] + [buckets[-1]['count']]
        with self._lock:
            key = (name, platform, channel, labels)
            current = self._counts.setdefault(key, [0] * len(buckets))
            for index, bucket in enumerate(buckets):
                current[index] += bucket['count']
            if coarse and build_band is not None:
                totals = self._rollups.setdefault((name, platform, build_band), [0] * len(coarse))
                for index, count in enumerate(coarse):
                    totals[index] += count

    def add_event(self, event: str, outcome: str, platform: str, channel: str, labels: tuple[str, ...], count: int):
        with self._lock:
            key = (event, outcome, platform, channel, labels)
            self._events[key] = self._events.get(key, 0) + count

    def collect(self) -> Iterable[Metric]:
        with self._lock:
            snapshot = {key: list(value) for key, value in self._counts.items()}
            rollups = {key: list(value) for key, value in self._rollups.items()}
            events = dict(self._events)
        spec = registry()
        families: dict[str, tuple[CounterMetricFamily, CounterMetricFamily]] = {}

        def pair(metric: str, labels: list[str]) -> tuple[CounterMetricFamily, CounterMetricFamily]:
            return families.setdefault(
                metric,
                (
                    CounterMetricFamily(
                        metric + '_bucket',
                        'Client cumulative bucket deltas; exact sum unavailable.',
                        labels=labels + ['le'],
                    ),
                    CounterMetricFamily(metric + '_count', 'Client histogram observation deltas.', labels=labels),
                ),
            )

        for (name, platform, channel, values), counts in snapshot.items():
            item = spec['histograms'][name]
            buckets, total = pair('omi_client_' + name, ['platform', 'build_channel', *item.get('labels', [])])
            # GMP drops histogram families without a sum. These are independent
            # counters because bucket deltas cannot recover the measured sum.
            for edge, count in zip(item['buckets'], counts):
                buckets.add_metric([platform, channel, *values, str(edge)], count)
            total.add_metric([platform, channel, *values], counts[-1])
        for (name, platform, band), counts in rollups.items():
            # The build implies its channel, so the rollup carries the build instead.
            buckets, total = pair('omi_client_' + name + '_by_build', ['platform', 'build_band'])
            for edge, count in zip([*spec['histograms'][name]['build_rollup'], '+Inf'], counts):
                buckets.add_metric([platform, band, str(edge)], count)
            total.add_metric([platform, band], counts[-1])
        for pair_ in families.values():
            yield from pair_
        if events:
            # Every labeled event shares one label set (enforced by the contract test).
            names = next(iter(spec['labeled_events'].values()))['labels']
            labeled = CounterMetricFamily(
                'omi_client_labeled_events',
                'Client aggregated deltas for events with bounded labels.',
                labels=['event', 'outcome', 'platform', 'build_channel', *names],
            )
            for (event, outcome, platform, channel, values), count in events.items():
                labeled.add_metric([event, outcome, platform, channel, *values], count)
            yield labeled


HISTOGRAMS = FleetHistograms()
REGISTRY.register(HISTOGRAMS)


def reject(reason):
    if reason not in REASONS:
        raise ValueError('unregistered fleet rejection')
    REJECTED.labels(reason=reason).inc()


def _label_values(item, names):
    return tuple(item['labels'][name] for name in names)


def record_summary(payload, build_band=None):
    """``build_band`` comes from request headers; it labels only the per-build rollups."""
    spec = registry()
    platform, channel = payload['platform'], payload['build_channel']
    labeled = spec.get('labeled_events', {})
    for item in payload['counters']:
        if item['event'] in labeled:
            values = _label_values(item, labeled[item['event']]['labels'])
            HISTOGRAMS.add_event(item['event'], item['outcome'], platform, channel, values, item['count'])
        else:
            EVENTS.labels(item['event'], item['outcome'], platform, channel).inc(item['count'])
    for item in payload['histograms']:
        names = spec['histograms'][item['name']].get('labels', [])
        HISTOGRAMS.add(
            item['name'], platform, channel, item['buckets'], _label_values(item, names), build_band=build_band
        )


def record_upload(outcome, platform, channel):
    spec = registry()
    platform = platform.lower() if isinstance(platform, str) else 'unknown'
    channel = channel.lower() if isinstance(channel, str) else 'unknown'
    UPLOADS.labels(
        outcome,
        platform if platform in spec['platforms'] else 'unknown',
        channel if channel in spec['build_channels'] else 'unknown',
    ).inc()
