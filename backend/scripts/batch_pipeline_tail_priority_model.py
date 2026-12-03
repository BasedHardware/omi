"""Offline strict-priority queue model using the aggregate HPA fixture as an arrival proxy."""

import heapq
import json
import math
import random
from collections import deque
from pathlib import Path

FIXTURE = Path(__file__).resolve().parents[1] / 'tests/unit/fixtures/batch_pipeline_hpa_retune_replay_3h.json'
PODS = 6
CHAIN_SECONDS_PER_UNIT = 1 / 0.73
PRIORITIES = ('fresh', 'recent', 'deep')


def arrivals(multiplier):
    fixture = json.loads(FIXTURE.read_text())
    column = fixture['columns'].index('chain_10m_per_pod')
    rng = random.Random(42)
    for minute, row in enumerate(fixture['rows']):
        chain_rate = (row[column] or 0) * multiplier
        if chain_rate <= 0:
            continue
        at = rng.expovariate(chain_rate / CHAIN_SECONDS_PER_UNIT)
        while at < 60:
            mix, eligibility = rng.random(), rng.random()
            priority = 0 if mix < 0.12 else 1 if mix < 0.98 else 2
            yield minute * 60 + at, priority, eligibility
            at += rng.expovariate(chain_rate / CHAIN_SECONDS_PER_UNIT)


def replay(events, promoted_share, chain_per_pod):
    ready = [deque() for _ in PRIORITIES]
    waits = [[] for _ in PRIORITIES]
    free = [0.0] * PODS
    service_time = CHAIN_SECONDS_PER_UNIT / chain_per_pod
    promoted = 0

    def dispatch(until):
        while free[0] <= until and any(ready):
            priority = next(i for i, queue in enumerate(ready) if queue)
            ready_at = ready[priority][0]
            start = max(free[0], ready_at)
            if start > until:
                break
            ready[priority].popleft()
            waits[priority].append(start - ready_at)
            heapq.heapreplace(free, start + service_time)

    for at, priority, eligibility in events:
        dispatch(at)
        if priority == 1 and eligibility < promoted_share:
            priority = 0
            promoted += 1
        ready[priority].append(at)
    dispatch(math.inf)
    return promoted, waits


def quantile(values, fraction):
    return sorted(values)[math.ceil(len(values) * fraction) - 1]


def main():
    print(
        'Load  Pod rate  Eligible  Owners  RECENT moved   FRESH units  FRESH p90/max    RECENT p90/max    DEEP p90/max (s)'
    )
    for multiplier, chain_per_pod in ((1, 0.56), (3.7, 0.85)):
        events = list(arrivals(multiplier))
        for eligible, owners in ((0, 0), (0.05, 1), (0.20, 0.5), (0.20, 1), (0.50, 1)):
            share = eligible * owners
            promoted, waits = replay(events, share, chain_per_pod)
            report = ' '.join(f'{quantile(values, 0.90):8.1f}/{max(values):6.1f}' for values in waits)
            print(
                f'{multiplier:4.1f}   {chain_per_pod:.2f}      {eligible:4.0%}    {owners:4.0%}    {share:4.0%} / {promoted:5d} '
                f'{len(waits[0]):9d}    {report}'
            )


if __name__ == '__main__':
    main()
