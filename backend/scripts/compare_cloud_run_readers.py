"""Read-only comparison of changed instant alerts through the two Grafana proxies.

Use current group schedules and pre-cutover definitions. Emit counts only. This
models the configured pending hold, not Alertmanager delivery or rule history.
"""

import argparse
from collections import Counter, defaultdict
import json
import math
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.alert_backtest import evaluate, seconds
from scripts.monitoring_gmp_shadow import (
    GRAFANA_LOCAL_URL,
    GRAFANA_MANAGED_URL,
    MONITORING,
    Unproven,
    matrix,
    query_range,
)

PROXIES = {'prometheus': GRAFANA_LOCAL_URL, 'gmp-cloud-run': GRAFANA_MANAGED_URL}


def read_frames(node, ticks):
    """A successful empty matrix is no-data. Warnings, errors and bad samples never are."""
    model = node['model']
    if not model.get('instant') or model.get('range') or node['relativeTimeRange']['to'] != 0:
        raise Unproven('expected an instant query without an end offset')
    url = PROXIES[node['datasourceUid']]
    frames = defaultdict(dict)
    size = max(1, 3600 // ticks.step)
    for i in range(0, len(ticks), size):
        chunk = ticks[i : i + size]
        payload = query_range(url, model['expr'], chunk[0], chunk[-1], ticks.step, os.environ['MONITOR_GRAFANA_TOKEN'])
        if (
            payload.get('status') == 'success'
            and not payload.get('warnings')
            and not payload.get('infos')
            and payload.get('data') == {'resultType': 'matrix', 'result': []}
        ):
            continue
        for key, points in matrix(payload).items():
            for t, value in points.items():
                if not t.is_integer() or int(t) not in chunk:
                    raise Unproven('off-schedule sample')
                frames[int(t)][key] = [value]
    return frames


def decisions(rule, ticks, reader=read_frames):
    if seconds(rule.get('keep_firing_for', '0s')) or rule['noDataState'] not in ('OK', 'Alerting', 'NoData'):
        raise Unproven('unsupported recovery or no-data mode')
    inputs = {a['refId']: reader(a, ticks) for a in rule['data'] if 'expr' in a['model']}
    hold = seconds(rule['for'])
    first, active = {}, set()
    for t in ticks:
        frame = evaluate(rule, {ref: samples.get(t, {}) for ref, samples in inputs.items()})
        if any(not math.isfinite(value) for value in frame.values()):
            raise Unproven('nonfinite decision')
        positive = {k for k, v in frame.items() if v}
        hits = positive
        if not frame and rule['noDataState'] == 'Alerting':
            hits = set(first) or {()}
        first = {k: first.get(k, t) for k in hits}
        previous = active
        active = {k for k, since in first.items() if t - since >= hold}
        yield dict(
            coverage=set(frame), condition=positive, pending=hits - active, firing=active, recovered=previous - active
        )


def compare(before, after, start, end, interval, anchor, reader=read_frames):
    if type(interval) is not int or interval <= 0 or type(anchor) is not int or end <= start:
        raise Unproven('need integer UTC schedule and increasing window')
    for key in ('uid', 'for', 'noDataState', 'isPaused', 'execErrState', 'condition', 'ruleGroup'):
        if before[key] != after[key]:
            raise Unproven('live policy drift at ' + key)
    first = start + (anchor - start) % interval
    warm = (math.ceil(seconds(before['for']) / interval) + 1) * interval
    ticks = range(first - warm, end + 1, interval)
    if first > end:
        raise Unproven('no scheduled ticks')
    counts = Counter()
    for t, a, b in zip(ticks, decisions(before, ticks, reader), decisions(after, ticks, reader), strict=True):
        if t < start:
            continue
        counts['ticks'] += 1
        for field in a:
            counts['before_' + field] += bool(a[field])
            counts['after_' + field] += bool(b[field])
            counts[field + '_diff'] += a[field] != b[field]
        counts['shared_empty'] += not a['coverage'] and not b['coverage']
    return dict(
        uid=before['uid'],
        paused=before['isPaused'],
        no_data=before['noDataState'],
        hold=before['for'],
        interval=interval,
        **counts
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', type=Path, required=True, help='original combined source JSON')
    parser.add_argument('--live', type=Path, required=True, help='live Grafana provisioning rules array')
    parser.add_argument('--schedule', type=Path, required=True, help='UID to interval and anchor (Unix seconds)')
    parser.add_argument('--start', type=int, required=True)
    parser.add_argument('--end', type=int, required=True)
    args = parser.parse_args()
    if not os.environ.get('MONITOR_GRAFANA_TOKEN'):
        parser.error('Grafana read credential required')
    baseline, live, candidate = [
        {r['uid']: r for r in json.loads(path.read_text())}
        for path in (args.baseline, args.live, MONITORING / 'alert-rules.json')
    ]
    schedule = json.loads(args.schedule.read_text())
    changed = [uid for uid, r in candidate.items() if r['data'] != baseline[uid]['data']]
    if not changed or baseline.keys() != candidate.keys():
        parser.error('expected the same UID set and at least one reader change')
    hold = False
    for uid in sorted(changed):
        try:
            row = compare(
                live[uid], candidate[uid], args.start, args.end, schedule[uid]['interval'], schedule[uid]['anchor']
            )
            hold |= bool(row['shared_empty'] or any(v for k, v in row.items() if k.endswith('_diff')))
        except (KeyError, ValueError, TypeError) as error:
            row = {'uid': uid, 'blocked': str(error) if isinstance(error, Unproven) else type(error).__name__}
            hold = True
        print(json.dumps(row), flush=True)
    return int(hold)


if __name__ == '__main__':
    raise SystemExit(main())
