"""Check raw GMP samples against independent serving revisions and Cloud Run instance counts."""

import argparse
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

from utils.observability import memory_call_reuse

JOB = 'omi-cloud-run-application-metrics'
SERVICES = ('backend', 'backend-integration', 'backend-sync', 'backend-sync-backfill')
EXPECTED = {
    (sample.name, sample.labels['lane'], sample.labels.get('reason') or sample.labels.get('outcome'))
    for counter in (memory_call_reuse.SKIPPED, memory_call_reuse.DECISIONS)
    for family in counter.collect()
    for sample in family.samples
    if sample.name.endswith('_total')
}


def _targets(inventory, stamp):
    # The deployment inventory is independent of the potentially sparse monitoring series.
    minute = str(stamp)
    revisions = inventory['revisions'].get(minute)
    counts = inventory['counts'].get(minute)
    if not revisions or not counts or set(revisions) != counts.keys():
        return {}
    if any(not revision or type(n) is not int or n < 0 for revision, n in counts.items()):
        return {}
    return counts


def check(matrix, inventory, service, start, minutes):
    """Check [start, end), optionally using three minutes of evidence either side."""
    if minutes < 1 or start % 60 or matrix['status'] != 'success' or matrix['data']['resultType'] != 'matrix':
        raise ValueError('expected whole minutes and a raw Prometheus matrix')
    if matrix.get('warnings') or inventory['service'] != service:
        raise ValueError('partial query or wrong inventory')
    expected = {i: _targets(inventory, start + i * 60) for i in range(-3, minutes + 3)}
    bad = set()
    seen = defaultdict(set)
    workers = defaultdict(lambda: defaultdict(dict))
    for row in matrix['data']['result']:
        labels = row['metric']
        if labels.get('namespace') != service or labels.get('job') != JOB:
            raise ValueError('export exactly one service and job')
        revision = labels.get('revision_name')
        instance = labels.get('instance')
        name = labels['__name__']
        key = 'up' if name == 'up' else (name, labels.get('lane'), labels.get('reason') or labels.get('outcome'))
        for timestamp, value in row['values']:
            minute = int((timestamp - start) // 60)
            if minute not in expected:
                continue
            if not revision or not instance or not expected[minute].get(revision):
                bad.add(minute)
                continue
            scrape = workers[revision, instance][timestamp]
            number = float(value)
            if key in scrape or not math.isfinite(number) or number < 0:
                bad.add(minute)
            scrape[key] = number

    pairs = Counter()
    for (revision, instance), scrapes in workers.items():
        previous = None
        for stamp, values in sorted(scrapes.items()):
            minute = int((stamp - start) // 60)
            if values.pop('up', None) != 1 or values.keys() != EXPECTED:
                bad.add(minute)
                previous = None
                continue
            if previous:
                last, counters = previous
                first = int((last - start) // 60)
                span = range(first, minute + 1)
                # Do not bridge resets, interpolated points, missing inventory or scrape gaps.
                if (
                    105 <= stamp - last <= 135
                    and all(values[key] >= counters[key] for key in EXPECTED)
                    and all(expected[i].get(revision) for i in span)
                ):
                    for i in span:
                        seen[i, revision].add(instance)
                    if 0 <= minute < minutes:
                        pairs[revision] += 1
                else:
                    bad.update(i for i in span if expected[i].get(revision))
            previous = stamp, values
        for stamp in scrapes:
            minute = int((stamp - start) // 60)
            if instance not in seen[minute, revision]:
                bad.add(minute)

    result = Counter()
    unknown = []
    for i in range(minutes):
        counts = expected[i]
        if i in bad or not counts or any(len(seen[i, revision]) != n for revision, n in counts.items()):
            result['unknown'] += 1
            unknown.append(start + i * 60)
        elif any(counts.values()):
            result['covered'] += 1
        else:
            result['verified_idle'] += 1
    return {'minutes': dict(result), 'pairs_ending_in_window': dict(pairs), 'unknown_utc_seconds': unknown}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('matrix', type=Path)
    parser.add_argument('inventory', type=Path)
    parser.add_argument('service', choices=SERVICES)
    parser.add_argument('start', type=int)
    parser.add_argument('minutes', type=int)
    args = parser.parse_args()
    report = check(
        json.loads(args.matrix.read_text()),
        json.loads(args.inventory.read_text()),
        args.service,
        args.start,
        args.minutes,
    )
    print(json.dumps(report))
    return int(bool(report['unknown_utc_seconds']))


if __name__ == '__main__':
    raise SystemExit(main())
