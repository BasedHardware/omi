"""Offline candidate for comparing retained census samples. No live reader or alert changes.

Use raw instant-query matrices at the same end time, never resampled query_range
steps. Keep the instant blind checks independent. A retained pass proves only
what was scraped, not that a publisher is alive or a later pass was ingested.
"""

from collections import defaultdict
from dataclasses import dataclass
import math

from config.batch_census import BY_KEY

PREFIX = 'omi_batch_pipeline_census_'
SNAPSHOT = PREFIX + 'snapshot_timestamp_seconds'
OBSERVED = PREFIX + 'state_observed_at_seconds'
UNITS = PREFIX + 'state_units'
AGE = PREFIX + 'state_oldest_age_seconds'
MAX_AGE = 900
SCOPES = {
    'local': {'job': 'cloud-run-application-metrics', 'namespace': 'backend-sync'},
    'gmp': {
        'project_id': 'based-hardware',
        'cluster': '__run__',
        'job': 'omi-cloud-run-application-metrics',
        'namespace': 'backend-sync',
    },
}


def queries(reader: str) -> dict[str, str]:
    """Four exact families per reader, independent of stock and instance count."""
    labels = ','.join(f'{key}="{value}"' for key, value in SCOPES[reader].items())
    # Include a sample exactly 900s old even with a left-open range selector.
    return {name: f'{name}{{{labels}}}[{MAX_AGE + 1}s]' for name in (SNAPSHOT, OBSERVED, UNITS, AGE)}


@dataclass(frozen=True)
class Snapshot:
    observed_at: float
    scraped_at: float
    stocks: dict[str, tuple[int, float]]  # registry key -> (units, oldest age), absent means unknown


def select(reader: str, matrices: dict, now: float) -> Snapshot | None:
    """Consume saved data.result arrays keyed by family. Reject ambiguous or reset passes.

    Call separately for each reader. Missing responses and identity mismatches
    invalidate the comparison. An empty matrix is a valid no-data response.
    """
    frames = defaultdict(dict)
    identity = 'exported_instance' if reader == 'local' else 'instance'
    for name in queries(reader):
        for series in matrices[name]:
            labels = series['metric'].copy()
            if (
                labels.pop('__name__') != name
                or not SCOPES[reader].items() <= labels.items()
                or not labels.get(identity)
            ):
                raise ValueError('unexpected census source')
            stock = None if name == SNAPSHOT else (labels.pop('machine'), labels.pop('state'))
            # Local instance identifies the bridge, not the producer. Keep it
            # in the scrape key so simultaneous bridges cannot pool gauges.
            bridge = labels.pop('instance', None) if reader == 'local' else None
            source = frozenset(labels.items())
            for scrape, raw in series['values']:
                if now - MAX_AGE <= scrape <= now:
                    frame = frames[source, scrape, bridge]
                    if (name, stock) in frame:
                        raise ValueError('duplicate census sample')
                    frame[name, stock] = float(raw)

    # Pick the producer before inspecting completeness. A later scrape of a
    # lagging replica cannot displace a newer pass on a departed instance.
    clocks = {key: frame[SNAPSHOT, None] for key, frame in frames.items() if (SNAPSHOT, None) in frame}
    if not clocks or any(not 0 <= clock <= t for (_, t, _), clock in clocks.items()):
        return None
    newest = max(clocks.values())
    if newest == 0 or now - newest > MAX_AGE:
        return None
    winners = {source for (source, _, _), clock in clocks.items() if clock == newest}
    if len(winners) != 1:
        return None
    source = winners.pop()
    scrape = max(t for owner, t, _ in frames if owner == source)
    latest = [frame for (owner, t, _), frame in frames.items() if owner == source and t == scrape]
    frame = latest[0]
    if any(other != frame for other in latest[1:]):
        return None  # Bridges disagree at the same timestamp.
    if frame.get((SNAPSHOT, None)) != newest:
        return None  # Same publisher reset or lost its snapshot gauge.
    if any(value > newest for frame in frames.values() for (name, _), value in frame.items() if name == OBSERVED):
        return None  # Newer observations without their snapshot. Never promote the older pass.

    stocks = {}
    for key, entry in BY_KEY.items():
        stock = (entry.machine, entry.state)
        if frame.get((OBSERVED, stock)) != newest:
            continue
        units = frame.get((UNITS, stock), math.nan)
        age = frame.get((AGE, stock), math.nan)
        valid_age = age == 0 if units == 0 else (age == -1 or age >= 0)
        if units.is_integer() and units >= 0 and math.isfinite(age) and valid_age:
            stocks[key] = (int(units), age)
    return Snapshot(newest, scrape, stocks)
