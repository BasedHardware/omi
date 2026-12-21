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
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import census_age_retirement
from scripts.alert_backtest import evaluate, seconds
from scripts.monitoring_gmp_shadow import (
    GRAFANA_LOCAL_URL,
    GRAFANA_MANAGED_URL,
    MONITORING,
    Unproven,
    matrix,
    query_range,
)
from scripts.provision_monitoring_alerts import comparable, index_rules

PROXIES = {'prometheus': GRAFANA_LOCAL_URL, 'gmp-cloud-run': GRAFANA_MANAGED_URL}


def query_chunks(node, chunk, *, split=True):
    """Retry one 502 as two disjoint ranges. Never swallow a missing tick or warning."""
    side = node['datasourceUid']
    where = f"{side}/{node['refId']} {chunk[0]}..{chunk[-1]}"
    try:
        payload = query_range(
            PROXIES[side], node['model']['expr'], chunk[0], chunk[-1], chunk.step, os.environ['MONITOR_GRAFANA_TOKEN']
        )
        data = payload.get('data') or {}
        if payload.get('status') == 'success' and not payload.get('warnings') and not payload.get('infos'):
            if data.get('resultType') == 'matrix' and data.get('result') == []:
                return
            if data.get('resultType') == 'matrix' and 'result' in data and data['result'] is None:
                raise Unproven('null matrix result')
        yield chunk, matrix(payload)
    except Unproven as error:
        if split and len(chunk) > 1 and str(error) == 'query HTTP status 502':
            print(f'{where}: 502, splitting once', file=sys.stderr)
            mid = len(chunk) // 2
            yield from query_chunks(node, chunk[:mid], split=False)
            yield from query_chunks(node, chunk[mid:], split=False)
            return
        raise Unproven(f'{where}: {error}') from None


def read_frames(node, ticks):
    """A successful empty matrix is no-data. Warnings, errors and bad samples never are."""
    model = node['model']
    if not model.get('instant') or model.get('range') or node['relativeTimeRange']['to'] != 0:
        raise Unproven('expected an instant query without an end offset')
    frames = defaultdict(dict)
    # A single hour of the chat warning scans three days of counters and
    # intermittently returns 502. Bound the query size without dropping ticks.
    chunk_seconds = 900 if '[3d]' in model['expr'] else 3600
    size = max(1, chunk_seconds // ticks.step)
    for i in range(0, len(ticks), size):
        chunk = ticks[i : i + size]
        for part, series in query_chunks(node, chunk):
            for key, points in series.items():
                for t, value in points.items():
                    if not t.is_integer() or int(t) not in part:
                        raise Unproven('off-schedule sample')
                    frames[int(t)][key] = [value]
    return frames


def decisions(rule, ticks, reader=read_frames):
    if seconds(rule.get('keep_firing_for', '0s')) or rule['noDataState'] not in (
        'OK',
        'Alerting',
        'NoData',
        'KeepLast',
    ):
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
        elif not frame and rule['noDataState'] == 'KeepLast':
            # Grafana v13.1.3 resultKeepLast still honors an existing pending
            # timer. No fresh condition, new instance or recovery on this tick.
            hits = set(first)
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
        if (
            key == 'noDataState'
            and before['uid'] in census_age_retirement.reviewed()
            and (before[key], after[key]) == ('OK', 'KeepLast')
        ):
            continue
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
        counts['live_only_firing'] += bool(a['firing'] - b['firing'])
        counts['candidate_only_firing'] += bool(b['firing'] - a['firing'])
    # Report delivery drift independently so a route mismatch cannot hide
    # decision results or turn into a pass when all firing ticks match.
    old, new = comparable(before), comparable(after)
    return dict(
        route_diff=any(old.get(k) != new.get(k) for k in ('labels', 'notification_settings')),
        uid=before['uid'],
        paused=before['isPaused'],
        no_data=before['noDataState'],
        candidate_no_data=after['noDataState'],
        hold=before['for'],
        interval=interval,
        **counts,
    )


def live_rules(payload):
    if isinstance(payload, list):
        return index_rules(payload)
    # Grafana's grouped file export omits zero durations and moves ruleGroup
    # to the parent. The provisioning API array remains strict.
    rules = []
    for group in payload['groups']:
        for rule in group['rules']:
            rules.append({'for': '0s', 'keep_firing_for': '0s', **rule, 'ruleGroup': group['name']})
    return index_rules(rules)


# Raw input presence is distinct from the alert result. Probe the exact
# selectors (including numerator and denominator) before arithmetic or joins.
CONTROL_METRICS = re.compile(
    r'\bomi_(?:sync_dispatch_attempts_total|sync_transcription_job_total|batch_held_oldest_age_seconds|'
    r'batch_timeliness_observed_at_seconds|client_device_signal_(?:hourly_owners|baseline_owners|'
    r'hour_start_seconds|reporting_owners))\b(?:\{[^}]*\})?'
)


def selectors(rule):
    uid = rule['uid']
    if uid.startswith('omi-census-age-'):
        # Count usable ages, not an undated stock or the old synthetic zero.
        expr = rule['data'][0]['model']['expr']
        if rule['noDataState'] == 'OK' and expr.endswith(' or vector(0)'):
            return [expr.removesuffix(' or vector(0)') + ' >= 0']
        if rule['noDataState'] == 'KeepLast' and ' >= 0' in expr and 'or vector' not in expr:
            return [expr]
        raise Unproven('unexpected census age expression')
    if uid not in ('bfobs1syncenq01', 'omi-sync-total-failure-share-ceiling', 'omi-batch-idle-50d') and not (
        uid.startswith('omi-device-') and uid.endswith('-prom')
    ):
        return []
    found = sorted({s for node in rule['data'] for s in CONTROL_METRICS.findall(node['model'].get('expr', ''))})
    if not found:
        raise Unproven('no control selectors')
    return found


def controls(rule, ticks):
    for selector in selectors(rule):
        node = rule['data'][0]
        # A zero reporting-owner gauge suppresses both per-signal families.
        expr = selector + ' > 0' if selector.startswith('omi_client_device_signal_reporting_owners') else selector
        probe = dict(node, model=dict(node['model'], expr=f'count({expr})'))
        row = dict(uid=rule['uid'], datasource=node['datasourceUid'], control=expr, ticks=len(ticks))
        try:
            row['present'] = len(read_frames(probe, ticks))
        except Unproven as error:
            row['blocked'] = str(error)
        yield row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', type=Path, required=True, help='original combined source JSON')
    parser.add_argument('--live', type=Path, required=True, help='live Grafana provisioning array or grouped export')
    parser.add_argument('--schedule', type=Path, required=True, help='UID to interval and anchor (Unix seconds)')
    parser.add_argument('--start', type=int, required=True)
    parser.add_argument('--end', type=int, required=True)
    parser.add_argument('--controls', action='store_true', help='probe empty readers and census ages before fallback')
    args = parser.parse_args()
    if not os.environ.get('MONITOR_GRAFANA_TOKEN'):
        parser.error('Grafana read credential required')
    baseline = index_rules(json.loads(args.baseline.read_text()))
    live = live_rules(json.loads(args.live.read_text()))
    candidate = index_rules(json.loads((MONITORING / 'alert-rules.json').read_text()))
    schedule = json.loads(args.schedule.read_text())
    ages = census_age_retirement.reviewed().keys()
    if candidate.keys() != baseline.keys() | ages:
        parser.error('expected the original UID set plus the active census age rules')
    changed = [uid for uid, r in candidate.items() if uid in ages or r['data'] != baseline[uid]['data']]
    if not changed:
        parser.error('expected at least one reader change')
    hold = False
    live_ages = {uid for uid in live if uid.startswith('omi-census-age-')}
    for uid in sorted(live_ages | ages):
        if uid not in ages or live.get(uid, {}).get('isPaused') is not False or candidate[uid]['isPaused']:
            print(json.dumps({'uid': uid, 'blocked': 'paused, missing or unreviewed census age rule'}))
            hold = True
    for uid in sorted(changed):
        try:
            if args.controls:
                if not selectors(candidate[uid]):
                    continue
                interval = schedule[uid]['interval']
                if type(interval) is not int or interval <= 0 or args.end <= args.start:
                    raise Unproven('invalid control interval or window')
                first = args.start + (schedule[uid]['anchor'] - args.start) % interval
                ticks = range(first, args.end + 1, interval)
                if not ticks:
                    raise Unproven('no control ticks')
                for rule in (live[uid], candidate[uid]):
                    if not selectors(rule):
                        raise Unproven('no control selectors')
                    for control in controls(rule, ticks):
                        print(json.dumps(control), flush=True)
                        hold |= not control.get('present') or (uid in ages and control['present'] != len(ticks))
                continue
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
