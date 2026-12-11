"""Build Pusher guard evidence from exact gateway cohorts and pod scrape readbacks."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
import math
import re

from scripts.canary_statistics import Population
from scripts.pusher_canary_guard import (
    CUSTODY_COUNTERS,
    MAX_STAGE_SECONDS,
    OUTCOME_SETTLEMENT_SECONDS,
    Minute,
    PodMinute,
)
from scripts.pusher_canary_routes import RouteSnapshot

DNS_LABEL = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?')
OUTCOMES = ('success', 'upgrade_failure', 'early_upstream_failure')
METRIC_RANGE = Callable[[str, int, int, int], dict]


@dataclass(frozen=True)
class Pod:
    name: str
    uid: str
    memory_limit_bytes: int


def gateway_populations(
    snapshot: RouteSnapshot,
    start: int,
    end: int,
    read_at: int,
    gateway_uids: frozenset[str],
    reports: Mapping[str, dict],
) -> tuple[Population, Population]:
    """Return incumbent and candidate attempts from one acknowledged admission window."""
    route = snapshot.route
    if (
        not route.share
        or start % 60
        or end % 60
        or not 0 < end - start <= MAX_STAGE_SECONDS
        or not end + OUTCOME_SETTLEMENT_SECONDS <= read_at < route.lease_until
        or not gateway_uids
        or reports.keys() != gateway_uids
    ):
        raise ValueError('incomplete or expired gateway cohort')

    totals = {slot: [0, 0] for slot in (route.stable, route.candidate)}
    for report in reports.values():
        if (
            report['dispatch'] != route.dispatch
            or report['share'] != route.share
            or report['resource_version'] != snapshot.version
            or not 0 < report['observed_at'] <= start
            or report['start'] != start
            or report['end'] != end
        ):
            raise ValueError('gateway cohort differs from the acknowledged stage')
        for minute, slots in report['minutes'].items():
            timestamp = int(minute)
            if not start <= timestamp < end or timestamp % 60 or slots.keys() != totals.keys():
                raise ValueError('unexpected gateway admission cohort')
            for slot, counts in slots.items():
                if counts.keys() != {'attempts', *OUTCOMES} or any(
                    type(count) is not int or count < 0 for count in counts.values()
                ):
                    raise ValueError('invalid gateway outcomes')
                if counts['attempts'] != sum(counts[outcome] for outcome in OUTCOMES):
                    raise ValueError('gateway admissions have unsettled outcomes')
                totals[slot][0] += counts['upgrade_failure'] + counts['early_upstream_failure']
                totals[slot][1] += counts['attempts']
    return Population(*totals[route.stable]), Population(*totals[route.candidate])


def matrix(result: dict, pods: set[str], timestamps: range) -> dict[tuple[str, int], float]:
    data = result['data']
    if result['status'] != 'success' or result.get('warnings') or data['resultType'] != 'matrix':
        raise ValueError('Pusher telemetry query did not return a complete matrix')
    samples = {}
    for series in data['result']:
        pod = series['metric']['pod']
        for timestamp, text in series['values']:
            key = (pod, timestamp)
            value = float(text)
            if key in samples or not math.isfinite(value) or value < 0:
                raise ValueError('Pusher telemetry is ambiguous or invalid')
            samples[key] = value
    if samples.keys() != {(pod, timestamp) for pod in pods for timestamp in timestamps}:
        raise ValueError('Pusher telemetry does not cover every expected pod and minute')
    return samples


def pod_minutes(
    read_range: METRIC_RANGE,
    namespace: str,
    incumbent: tuple[Pod, ...],
    candidate: tuple[Pod, ...],
    start: int,
    end: int,
    ready_floors: tuple[int, int],
) -> tuple[Minute, ...]:
    """Check the same scrape window for both pinned sets of Pusher pods."""
    members = (*incumbent, *candidate)
    names = {pod.name for pod in members}
    if (
        not DNS_LABEL.fullmatch(namespace)
        or not incumbent
        or not candidate
        or len(names) != len(members)
        or len({pod.uid for pod in members}) != len(members)
        or not all(DNS_LABEL.fullmatch(pod.name) and pod.uid and pod.memory_limit_bytes > 0 for pod in members)
        or start % 60
        or end % 60
        or not 0 < end - start <= MAX_STAGE_SECONDS
        or any(type(floor) is not int or floor < 1 for floor in ready_floors)
    ):
        raise ValueError('Pusher pod membership or bake window is invalid')

    timestamps = range(start + 60, end + 1, 60)
    pod_labels = f'namespace="{namespace}",pod=~"{"|".join(sorted(names))}"'
    app_labels = f'{pod_labels},job="pusher-metrics"'

    def read(expr: str) -> dict[tuple[str, int], float]:
        return matrix(read_range(expr, timestamps.start, end, 60), names, timestamps)

    gauges = {
        'ready': f'pusher_ready{{{app_labels}}}',
        'sockets': f'pusher_active_ws_connections{{{app_labels}}}',
        'storage': f'omi_executor_task_queued{{{app_labels},executor="storage"}}',
        'memory': f'container_memory_working_set_bytes{{{pod_labels},container!="",image!=""}}',
    }
    values = {key: read(f'sum by (pod) ({series})') for key, series in gauges.items()}
    counters = {}
    for family in sorted(CUSTODY_COUNTERS):
        labels = f'{app_labels},queue=~"private.*|audio.*"' if family == 'pusher_queue_drops_total' else app_labels
        series = f'{family}{{{labels}}}'
        counters[family] = series
        resets = read(f'max by (pod) (resets({series}[2m]))')
        if any(resets.values()):
            raise ValueError('Pusher custody counter reset during the observation window')
    deltas = {}
    for family, series in counters.items():
        previous = f'{series} offset 1m'
        changed = f'(({series} unless {previous}) or ({previous} unless {series}))'
        # Read the difference at adjacent aligned boundaries. increase([1m])
        # can skip an event between the last scrape on one side and the first on
        # the other. Reject changed labels and resets before summing any delta.
        deltas[family] = read(f'sum by (pod) ({series} - {previous}) unless on (pod) count by (pod) ({changed})')
    ages = [read(f'time() - min by (pod) (timestamp({series}))') for series in (*gauges.values(), *counters.values())]
    ages.extend(read(f'time() - 60 - min by (pod) (timestamp({series} offset 1m))') for series in counters.values())

    def observation(pod: Pod, timestamp: int) -> PodMinute:
        key = (pod.name, timestamp)
        return PodMinute(
            pod.uid,
            max(age[key] for age in ages),
            values['sockets'][key],
            values['storage'][key],
            values['memory'][key] / pod.memory_limit_bytes,
            {name: samples[key] for name, samples in deltas.items()},
        )

    return tuple(
        Minute(
            timestamp,
            tuple(observation(pod, timestamp) for pod in incumbent),
            tuple(observation(pod, timestamp) for pod in candidate),
            all(
                sum(values['ready'][pod.name, timestamp] == 1 for pod in arm) >= floor
                for arm, floor in zip((incumbent, candidate), ready_floors, strict=True)
            ),
        )
        for timestamp in timestamps
    )
