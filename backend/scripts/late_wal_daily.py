"""Reduce one closed UTC cohort from a private metadata stream. See docs/runbooks/late-wal-daily.md."""

from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, time, timezone
from itertools import groupby
from typing import Iterable

HOUR = 3_600_000
AGES = (1, 24)
REFUSALS = ('409', '503')
PHONE = ('phone_stopped', 'phone_daily')
STOP_REASONS = ('temporary_503', 'privacy', 'byok', 'account_sync_disabled', 'unknown')
SOURCE = {
    'completed': 'completed',
    '409': 'responses',
    '503': 'responses',
    '2xx': 'responses',
    'received': 'receipts',
    'covered': 'coverage',
    'text': 'text',
}
STAGES = {
    'refused': set(),
    'later_2xx': set(),
    'no_2xx_after_last_refusal': set(),
    'received': {'receipts'},
    'fully_covered': {'receipts', 'coverage'},
    'new_text': {'receipts', 'coverage', 'text'},
}


def _check(condition: bool) -> None:
    if not condition:
        raise ValueError('incomplete or invalid input')


def _integer(value: object) -> bool:
    return type(value) is int and 0 <= value < 2**63


def _object(items):
    out = dict(items)
    _check(len(out) == len(items))
    return out


def _events(lines, header, phones):
    # Installations are distinct from authenticated owners. Stream both phone feeds in
    # installation order so a change of profile cannot increase the installation count.
    last_install = 0
    seen = set()
    previous = (0, 0)
    count = 0
    for count, line in enumerate(lines, 1):
        event = json.loads(line, object_pairs_hook=_object)
        _check(isinstance(event, dict))
        kind = event['kind']
        if kind in PHONE:
            install = event['installation']
            _check(kind in header['sources'] and _integer(install) and install > 0 and install >= last_install)
            if install != last_install:
                seen.clear()
                last_install = install
            labels = {kind}
            if kind == 'phone_stopped':
                _check(set(event) <= {'kind', 'installation', 'deadline_ms', 'reason'})
                _check(type(event['deadline_ms']) is int and event['deadline_ms'] == -1)
                reason = event.get('reason')
                labels.add(reason if reason in STOP_REASONS else 'unknown')
            else:
                _check(set(event) == {'kind', 'installation'})
            phones.update(labels - seen)
            seen.update(labels)
            continue
        _check(SOURCE[kind] in header['sources'])
        fields = {'owner', 'card', 'at_ms'}
        if kind != 'completed':
            fields.update(('session', 'span'))
        _check(set(event) == fields | {'kind'} and all(_integer(event[k]) and event[k] > 0 for k in fields))
        _check(header['from_ms'] <= event['at_ms'] < header['until_ms'])
        key = event['owner'], event['card']
        _check(previous <= key)
        previous = key
        yield event
    _check(count == header['rows'])


def _chain(events, refused):
    """Receipt evidence is independent of HTTP. Each later proof must concern this exact span."""
    yield 'refused'
    latest_success = max(events['2xx'], default=0)
    if latest_success > min(refused):
        yield 'later_2xx'
    if latest_success <= max(refused):
        yield 'no_2xx_after_last_refusal'
    after = min(refused)
    for kind, stage in [('received', 'received'), ('covered', 'fully_covered'), ('text', 'new_text')]:
        proof = min((ms for ms in events[kind] if ms > after), default=None)
        if proof is None:
            break
        yield stage
        after = proof


def _card(events, start):
    times = set()
    spans = defaultdict(lambda: defaultdict(list))
    for event in events:
        if event['kind'] == 'completed':
            times.add(event['at_ms'])
        else:
            spans[event['session'], event['span']][event['kind']].append(event['at_ms'])
    _check(len(times) == 1)
    completed = times.pop()
    _check(start <= completed < start + 24 * HOUR)
    counts = Counter()
    for history in spans.values():
        for hours in AGES:
            cutoff = completed + hours * HOUR
            for reason, codes in [('either', REFUSALS), ('409', ('409',)), ('503', ('503',))]:
                refused = [ms for code in codes for ms in history[code] if ms >= cutoff]
                if refused:
                    counts.update((hours, reason, stage) for stage in _chain(history, refused))
    return counts


def report(lines: Iterable[str]) -> dict:
    stream = iter(lines)
    header = json.loads(next(stream, ''), object_pairs_hook=_object)
    _check(isinstance(header, dict) and set(header) == {'day', 'from_ms', 'until_ms', 'rows', 'sources'})
    _check(all(_integer(header[k]) for k in ('from_ms', 'until_ms', 'rows')))
    _check(header['from_ms'] < header['until_ms'])
    sources = header['sources']
    _check(isinstance(sources, list) and set(sources) <= set(SOURCE.values()).union(PHONE))
    day = date.fromisoformat(header['day'])
    start = int(datetime.combine(day, time(), tzinfo=timezone.utc).timestamp()) * 1000
    end = start + 24 * HOUR
    owners, cards, spans, phones = Counter(), Counter(), Counter(), Counter()
    # Sorted ordinals bound memory to one conversation and the fixed set of stages per owner.
    for _, group in groupby(_events(stream, header, phones), lambda row: row['owner']):
        seen = {'completed'}
        for _, events in groupby(group, lambda row: row['card']):
            matches = _card(events, start)
            cards['completed'] += 1
            cards.update(matches.keys())
            spans.update(matches)
            seen.update(matches.keys())
        owners.update(seen)

    cohort = 'completed' in sources and header['from_ms'] <= start and header['until_ms'] >= end
    result = {
        'day': day.isoformat(),
        'until_ms': header['until_ms'],
        'completed': {'owners': owners['completed'], 'cards': cards['completed']} if cohort else None,
        'phone_daily': phones['phone_daily'] if 'phone_daily' in sources else None,
        'phone_stopped': phones['phone_stopped'] if 'phone_stopped' in sources else None,
        'phone_stopped_by_reason': (
            {reason: phones[reason] for reason in STOP_REASONS} if 'phone_stopped' in sources else None
        ),
    }
    for hours in AGES:
        label = f'at_least_{hours}h'
        if not cohort or 'responses' not in sources or header['until_ms'] < end + hours * HOUR:
            result[label] = None
            continue
        window = {}
        for reason in ('either', *REFUSALS):
            window[reason] = {}
            for stage, required in STAGES.items():
                key = (hours, reason, stage)
                window[reason][stage] = (
                    {'owners': owners[key], 'cards': cards[key], 'spans': spans[key]}
                    if required.issubset(sources)
                    else None
                )
        result[label] = window
    return result


def main() -> int:
    try:
        result = report(sys.stdin)
    except (ValueError, KeyError, TypeError, OverflowError, RecursionError, OSError):
        print('Invalid or incomplete late WAL cohort. No counts emitted.', file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
