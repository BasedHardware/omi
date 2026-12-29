"""Offline join of memory_reuse_unit JSONL and a minimized gateway attempt export."""

import argparse
import json
from collections import Counter, defaultdict
from collections.abc import Iterable
from typing import Any, TypedDict

COMPLETED = {'checkpoint_hit', 'checkpoint_written', 'synthesized', 'settled', 'fixture_pass'}
TOKENS = ('uncached_input_tokens', 'cached_input_tokens', 'cache_write_tokens', 'output_tokens')
MEMORY = {'memory-l1', 'memories', 'memory-l2'}
Row = dict[str, Any]


class Report(TypedDict):
    groups: dict[str, Counter[str]]
    pricing: dict[str, Counter[str]]
    unmatched_attempts: int


def cohort(lane: str, decisions: dict[str, int]) -> str:
    if lane == 'memory-l2':
        return 'split' if decisions else 'unsplit'
    if sum(decisions.values()) > 1:
        raise ValueError('ambiguous decision')
    return next(iter(decisions), 'no_decision')


def _attempt(row: Row, memory: bool) -> Counter[str]:
    usage = row['usage_status'] == 'confirmed' and (not memory or row.get('billable_usage_complete') is True)
    cost = row['estimated_cost_micro_usd']
    priced = row['cost_status'] == 'estimated' and cost is not None and bool(row['rate_card_id'])
    retry = row['retry_ordinal'] > 1
    fallback = bool(row['fallback_reason']) or row.get('flex_fallback') is True
    counts = Counter(
        attempts=1,
        retries=int(retry),
        fallback_attempts=int(fallback),
        standard_after_flex=int(row.get('flex_fallback') is True),
        errors=int(row['outcome'] != 'success'),
        unknown_usage=int(not usage),
        unknown_price=int(not priced),
        unknown_fallback=int(memory and type(row.get('flex_fallback')) is not bool),
    )
    if usage:
        counts.update({key: row[key] for key in TOKENS})
    if priced:
        counts['estimated_micro_usd'] = cost
        if retry:
            counts['retry_micro_usd'] = cost
        if fallback:
            counts['fallback_micro_usd'] = cost
    return counts


def _request(rows: list[Row], lane: str, group: str, pricing: dict[str, Counter[str]]) -> Counter[str]:
    if not rows:
        return Counter(missing_requests=1)
    memory = lane in MEMORY
    invocations: dict[str, list[Row]] = defaultdict(list)
    counts = Counter[str]()
    for row in rows:
        if row['lane_id'] != 'omi:auto:' + lane or row['caller'] != 'backend':
            raise ValueError('unexpected attempt attribution')
        invocations[row['invocation_id']].append(row)
        if row['payer'] != 'omi':
            counts['excluded_attempts'] += 1
            continue
        price = '/'.join(
            [group, row['configured_model'], row['traffic_type'] or 'unknown', row['rate_card_id'] or 'unknown']
        )
        attempt = _attempt(row, memory)
        counts.update(attempt)
        pricing[price].update(attempt)
    counts['additional_invocations'] = len(invocations) - 1
    for invocation, events in invocations.items():
        expected = {f'{invocation}:{i+1}' for i in range(len(events))}
        if {e['attempt_id'] for e in events} != expected or (
            memory and any(e.get('invocation_attempts') != len(events) for e in events)
        ):
            counts['ordinal_gaps'] += 1
    if not any(row['outcome'] == 'success' for row in rows):
        counts['no_success'] += 1
    return counts


def aggregate(units: Iterable[Row], attempts: Iterable[Row]) -> Report:
    by_request: dict[str, list[Row]] = defaultdict(list)
    attempt_ids = set()
    for row in attempts:
        if row['attempt_id'] in attempt_ids:
            raise ValueError('duplicate attempt')
        attempt_ids.add(row['attempt_id'])
        by_request[row['request_id']].append(row)

    unit_ids = set()
    claimed = set()
    groups: dict[str, Counter[str]] = defaultdict(Counter)
    pricing: dict[str, Counter[str]] = defaultdict(Counter)
    gaps = (
        'unlinked',
        'missing_requests',
        'excluded_attempts',
        'unknown_usage',
        'unknown_price',
        'unknown_fallback',
        'ordinal_gaps',
        'no_success',
    )
    for unit in units:
        if unit['unit'] in unit_ids:
            raise ValueError('duplicate unit')
        unit_ids.add(unit['unit'])
        lane, decisions, quality = unit['lane'], unit['decisions'], unit['quality']
        arm = 'on' if unit['enabled'] else 'off'
        group = '/'.join([arm, lane, cohort(lane, decisions), quality])
        requests = unit['requests']
        counts = Counter(
            units=1,
            completed=int(quality in COMPLETED),
            committed=unit['committed'],
            reviews=unit['reviews'],
            requests=len(requests),
            unlinked=unit['unlinked'],
        )
        counts.update({'decision_' + name: n for name, n in decisions.items()})
        # The plan is independent of both gateway correlation and successful writes.
        # A mixed batch can settle entirely as reviews after a real dispatch.
        expected = 0 if quality == 'checkpoint_hit' and lane == 'memory-l1' else 1
        if lane == 'memory-l2':
            planned = unit.get('planned_no_call_reviews', 0)
            dispatches = unit.get('dispatches', 0)
            counts['planned_no_call_reviews'] = planned
            counts['dispatches'] = dispatches
            if planned > 0 and planned == unit.get('intake_size') and unit.get('dispatches') == 0:
                expected = 0
                counts['no_call_units'] = 1
            else:
                expected = max(1, dispatches)
        counts['missing_requests'] = max(0, expected - len(requests))
        for request in requests:
            if request in claimed:
                raise ValueError('request claimed twice')
            claimed.add(request)
            counts.update(_request(by_request.pop(request, []), lane, group, pricing))
        counts['incomplete_units'] = int(any(counts[key] for key in gaps))
        groups[group].update(counts)
    return {'groups': dict(groups), 'pricing': dict(pricing), 'unmatched_attempts': sum(map(len, by_request.values()))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('units', type=argparse.FileType('r'))
    parser.add_argument('attempts', type=argparse.FileType('r'))
    args = parser.parse_args()
    report = aggregate(map(json.loads, args.units), map(json.loads, args.attempts))
    print(json.dumps(report, indent=2, sort_keys=True))
    return int(
        not report['groups']
        or bool(report['unmatched_attempts'])
        or any(group['incomplete_units'] or group['completed'] != group['units'] for group in report['groups'].values())
    )


if __name__ == '__main__':
    raise SystemExit(main())
