"""Collect aggregate Listen off-peak rollout evidence from read-only Prometheus."""

import argparse
from itertools import product
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlencode
from urllib.request import Request

from scripts.finops.auth_http import RedirectRefused, open_authenticated
from scripts.listen_canary_guard import STAGES
from scripts.listen_canary_preflight import INCUMBENT, PROMETHEUS, SIGNALS, read_counts
from utils.observability.listen_rollout import (
    DISPATCHES,
    END_OUTCOMES,
    FRESHNESS_METRIC,
    REPORTING_OFFSET_SECONDS,
    SESSION_OUTCOMES,
    TERMINALS,
    UPGRADE_OUTCOMES,
)

STEP = 15
CLOSE = 300
SETTLED_OFFSET = REPORTING_OFFSET_SECONDS
INGESTION = 120
MAX_ROLL_SECONDS = 4 * 3600
JOB = ','.join(INCUMBENT.split(',')[:2])
FLEET = JOB + ',pod=~"prod-omi-backend-listen-(slot-b-)?[a-z0-9]+-[a-z0-9]+"'
ENDS = 'omi_listen_rollout_socket_ends_total'
UPGRADES = 'omi_listen_rollout_upgrade_outcomes_total'
ERRORS = 'omi_listen_rollout_accounting_errors_total'
OBSERVED = 'omi_listen_rollout_observed_ends_total'
BRANCHES = 'omi_listen_rollout_session_branches_total'
ACTIVE = 'backend_listen_active_ws_connections'
PAD = STEP * 2


def instant(value):
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None or parsed.microsecond:
        raise ValueError('expected whole-second timezone-qualified bounds')
    return int(parsed.timestamp())


def iso(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat()


def ceil_step(seconds):
    return (seconds + STEP - 1) // STEP * STEP


def off_peak(start, end):
    first_peak = start - start % 86400 + 13 * 3600
    return all(end <= peak or start >= peak + 9 * 3600 for peak in (first_peak, first_peak + 86400))


def load_manifest(value):
    pattern = {
        'control_sha': r'[0-9a-f]{40}',
        'image_source_sha': r'[0-9a-f]{40}',
        'image_digest': r'sha256:[0-9a-f]{64}',
        'run_url': r'https://github\.com/BasedHardware/omi/actions/runs/[0-9]+',
    }
    provenance = {key: value[key] for key in pattern}
    if any(not re.fullmatch(rule, provenance[key]) for key, rule in pattern.items()):
        raise ValueError('invalid rollout provenance')
    helm = value['helm_revision']
    if type(helm) is not int or helm <= 0:
        raise ValueError('expected positive Helm revision')
    provenance['helm_revision'] = helm
    dispatch, drain, start, end = (instant(value[key]) for key in ('dispatch', 'drain_end', 'start', 'end'))
    if (
        not 0 < drain - dispatch <= MAX_ROLL_SECONDS
        or not dispatch <= start < end <= dispatch + MAX_ROLL_SECONDS
        or not CLOSE <= end - start <= 1800
        or start % CLOSE
        or end % CLOSE
        or not off_peak(dispatch, max(end, drain))
    ):
        raise ValueError('expected bounded off-peak dispatch and UTC five-minute aligned evidence window')
    arms = value['arms']
    if not arms or arms.keys() - {'a', 'b'} or any(not re.fullmatch(r'[a-z0-9]{1,40}', r) for r in arms.values()):
        raise ValueError('expected a pinned pod-template hash for each serving slot')
    pods = {}
    for row in value['pods']:
        pod, backend, revision = (row[key] for key in ('pod', 'backend', 'revision'))
        prefix = 'prod-omi-backend-listen-' if backend == 'a' else 'prod-omi-backend-listen-slot-b-'
        ready, retired = instant(row['ready']), instant(row['retired']) if row.get('retired') else sys.maxsize
        if (
            backend not in ('a', 'b')
            or not re.fullmatch(r'[a-z0-9]{1,40}', revision)
            or not re.fullmatch(re.escape(prefix + revision) + r'-[a-z0-9]+', pod)
            or pod in pods
            or ready >= retired
        ):
            raise ValueError('invalid serving pod interval')
        pods[pod] = (backend, revision, ready, retired)
    if not pods or len(pods) > 250:
        raise ValueError('expected a bounded serving pod inventory')
    return provenance, (dispatch, drain, start, end), arms, pods


def read_series(token, query, start, end, labels):
    params = urlencode({'query': query, 'start': start, 'end': end, 'step': STEP})
    request = Request(f'{PROMETHEUS}?{params}', headers={'Authorization': f'Bearer {token}'})
    with open_authenticated(request, timeout=30) as response:
        payload = json.load(response)
    if payload.get('status') != 'success' or payload.get('warnings') or payload['data']['resultType'] != 'matrix':
        raise ValueError('incomplete Prometheus response')
    result = {}
    for item in payload['data']['result']:
        key = tuple(item['metric'][label] for label in labels)
        if key in result:
            raise ValueError('duplicate metric identity in Prometheus response')
        result[key] = samples = {}
        for timestamp, raw in item['values']:
            number = float(raw)
            if not start <= timestamp <= end or timestamp % STEP or timestamp in samples or not math.isfinite(number):
                raise ValueError('invalid Prometheus sample')
            samples[timestamp] = number
    return result


def aggregate(metric, matchers, window, labels=()):
    grouping = ' by (' + ','.join(labels) + ')' if labels else ''
    return f'sum{grouping}(increase({metric}{{{matchers}}}[{window}s]))'


def identity_selector(backend, revision):
    pattern = f'prod-omi-backend-listen-{"slot-b-" if backend == "b" else ""}{revision}-[a-z0-9]+'
    return f'{JOB},pod=~"{pattern}"'


def snapshot_query(filters=''):
    return (
        f'sum by (outcome) (max by (backend,revision,outcome) ({ENDS}{{{FLEET}{filters}}} '
        f'and on(pod) (time() - {FRESHNESS_METRIC}{{{FLEET}}} <= {PAD})))'
    )


def coverage(up, refreshed, pods, start, end, arm=None):
    counts = {}
    complete = True
    for t in range(start, end + 1, STEP):
        expected = {
            pod: (slot, revision)
            for pod, (slot, revision, ready, retired) in pods.items()
            if ready <= t < retired and (arm is None or (slot, revision) == arm)
        }
        complete &= bool(expected)
        for pod, (slot, revision) in expected.items():
            row = counts.setdefault((slot, revision), {'expected': 0, 'fresh': 0})
            row['expected'] += 1
            up_at = up.get((pod,), {}).get(t)
            refresh_at = refreshed.get((pod, slot, revision), {}).get(t)
            good = up_at is not None and 0 <= t - up_at <= PAD and refresh_at is not None and 0 <= t - refresh_at <= PAD
            row['fresh'] += good
            complete &= good
        if arm is None:
            for (pod,), samples in up.items():
                observed = samples.get(t)
                if observed is not None and 0 <= t - observed <= PAD:
                    # A final scrape or a scrape before readiness can straddle the inventory edge.
                    interval = pods.get(pod)
                    complete &= interval is not None and interval[2] - PAD <= t < interval[3] + PAD
    rows = [{'backend': slot, 'revision': rev, **count} for (slot, rev), count in sorted(counts.items())]
    return complete, rows


def outcome_counts(series, start, end):
    counts = {}
    for outcome in END_OUTCOMES:
        samples = series.get((outcome,), {})
        points = [samples.get(t + SETTLED_OFFSET) for t in range(start, end + 1, STEP)]
        if any(point is None or point < 0 or point != int(point) for point in points) or any(
            a > b for a, b in zip(points, points[1:])
        ):
            return None
        counts[outcome] = int(points[-1] - points[0])
    return counts


def counter_deltas(series, pods, start, end, label_values):
    expected = set(product(pods, *label_values))
    if not expected or series.keys() != expected:
        return None
    counts = {}
    timestamps = range(start, end + 1, STEP)
    for (_, *labels), samples in series.items():
        points = [samples.get(t) for t in timestamps]
        if any(p is None or p < 0 or not p.is_integer() for p in points):
            return None
        if any(a > b for a, b in zip(points, points[1:])):
            return None
        key = tuple(labels)
        counts[key] = counts.get(key, 0) + int(points[-1] - points[0])
    return counts


def classification_coverage(counts):
    total = sum(counts.values())
    unknown = counts['unclassified'] + counts['planned_unclassified']
    return (total - unknown) / total if total else None


def population(counts):
    if counts is None:
        return None
    return {
        'bad': counts['reconnected'],
        'total': counts['reconnected'] + counts['ended'],
        'coverage': classification_coverage(counts),
    }


def collect(token, manifest, observed_at):
    provenance, (dispatch, drain, start, end), arms, pods = load_manifest(manifest)
    fleet_start, fleet_end = dispatch // STEP * STEP, ceil_step(drain)
    evidence_start = min(start, fleet_start - CLOSE)
    evidence_end = max(end, fleet_end) + SETTLED_OFFSET
    if observed_at < evidence_end + INGESTION:
        raise ValueError('wait for the attribution window and scrape ingestion before collecting')
    with ThreadPoolExecutor(max_workers=6) as executor:

        def query(expression, first, last, *labels):
            return executor.submit(read_series, token, expression, first, last, labels)

        up = query(f'timestamp(up{{{FLEET}}}) and on(pod) (up{{{FLEET}}} == 1)', evidence_start, evidence_end, 'pod')
        fresh = query(FRESHNESS_METRIC + f'{{{FLEET}}}', evidence_start, evidence_end, 'pod', 'backend', 'revision')
        errors = executor.submit(
            read_counts,
            token,
            aggregate(ERRORS, FLEET, CLOSE),
            evidence_start + CLOSE,
            evidence_end,
            STEP,
        )
        fleet = query(snapshot_query(), fleet_start - CLOSE + SETTLED_OFFSET, fleet_end + SETTLED_OFFSET, 'outcome')
        arm_jobs = {}
        stt_jobs = {}
        for slot, revision in arms.items():
            selector = identity_selector(slot, revision)
            stt_jobs[slot] = {}
            for signal in (
                'stt_session',
                'stt_attempt',
                'stt_window_post',
                'stt_provider_leg',
                'stt_provider_dial',
                'observed_socket_closes',
            ):
                queries = []
                for metric_selector in SIGNALS[signal]:
                    metric, _, labels = metric_selector.partition('{')
                    matchers = ','.join(filter(None, (selector, labels.removesuffix('}'))))
                    queries.append(query(aggregate(metric, matchers, end - start), end, end))
                stt_jobs[slot][signal] = queries
            arm_jobs[slot] = (
                query(
                    f'{UPGRADES}{{{selector},backend="{slot}",revision="{revision}"}}',
                    start,
                    end,
                    'pod',
                    'outcome',
                ),
                query(
                    snapshot_query(f',backend="{slot}",revision="{revision}"'),
                    start + SETTLED_OFFSET,
                    end + SETTLED_OFFSET,
                    'outcome',
                ),
                query(
                    f'{BRANCHES}{{{selector}}}',
                    start,
                    end,
                    'pod',
                    'dispatch',
                    'terminal',
                    'outcome',
                ),
                query(f'{OBSERVED}{{{selector}}}', start, end, 'pod'),
                query(f'{ACTIVE}{{{selector}}}', end - CLOSE + STEP, end, 'pod'),
            )

    up, fresh, errors = up.result(), fresh.result(), errors.result()
    fleet_coverage, revisions = coverage(up, fresh, pods, evidence_start, evidence_end)
    errors_complete = all(errors.get(t) == 0 for t in range(evidence_start + CLOSE, evidence_end + 1, STEP))
    maxima = []
    fleet_gaps = 0
    samples = fleet.result()
    for t in range(fleet_start, fleet_end + 1, STEP):
        counts = outcome_counts(samples, t - CLOSE, t)
        if counts is None:
            fleet_gaps += 1
            continue
        resumed = counts['reconnected'] + counts['planned_reconnected']
        eligible = resumed + counts['ended'] + counts['planned_drain']
        classifiable = classification_coverage(counts)
        if not eligible or classifiable is None or classifiable < 0.95:
            fleet_gaps += 1
            continue
        maxima.append((1000 * resumed / eligible, t, resumed, eligible))
    maximum = None
    if maxima and not fleet_gaps and fleet_coverage and errors_complete:
        rate, t, resumed, eligible = max(maxima)
        maximum = {'rate': rate, 'window_end': iso(t), 'reconnects': resumed, 'classifiable_ends': eligible}

    report = {
        **provenance,
        'observed_at': iso(observed_at),
        'dispatch': iso(dispatch),
        'drain_end': iso(drain),
        'window': {'start': iso(start), 'end': iso(end)},
        'close_window': {'start': iso(end - CLOSE), 'end': iso(end)},
        'evaluation_step_seconds': STEP,
        'freshness_limit_seconds': PAD,
        'socket_settlement_offset_seconds': SETTLED_OFFSET,
        'fleet_revision_scrapes': revisions,
        'fleet_coverage_complete': fleet_coverage,
        'accounting_errors_clear': errors_complete,
        'fleet_incomplete_five_minute_windows': fleet_gaps,
        'fleet_max_five_minute_reconnects_per_1000': maximum,
        'arms': {},
    }
    qualifying = maximum is not None
    for slot, (upgrades, ends, branches, observed, exposure) in arm_jobs.items():
        revision = arms[slot]
        fresh_arm, ready = coverage(up, fresh, pods, start, end, (slot, revision))
        # Arms must be concurrently pinned to their intended revisions.
        fresh_arm &= not any(
            other_slot == slot and other_revision != revision and ready_at <= end and retired_at > start
            for other_slot, other_revision, ready_at, retired_at in pods.values()
        )
        stable_pods = {
            pod
            for pod, (backend, rev, ready_at, retired_at) in pods.items()
            if (backend, rev) == (slot, revision) and ready_at <= start and end < retired_at
        }
        upgrade_counts = counter_deltas(upgrades.result(), stable_pods, start, end, (UPGRADE_OUTCOMES,))
        upgrade = {kind: upgrade_counts.get((kind,)) if upgrade_counts else None for kind in UPGRADE_OUTCOMES}
        upgrade_total = sum(upgrade_counts.values()) if upgrade_counts is not None else None
        end_series = ends.result()
        counts = outcome_counts(end_series, start, end)
        closes = outcome_counts(end_series, end - CLOSE, end)
        reconnect = population(counts)
        branch_counts = counter_deltas(
            branches.result(), stable_pods, start, end, (DISPATCHES, TERMINALS, SESSION_OUTCOMES)
        )
        branch_rows = [
            {'dispatch': dispatch, 'terminal': terminal, 'outcome': outcome, 'count': count}
            for (dispatch, terminal, outcome), count in sorted((branch_counts or {}).items())
        ]
        stt = {
            kind: sum(row['count'] for row in branch_rows if row['outcome'] == kind)
            for kind in ('transcribed', 'no_transcript')
        }
        observed_counts = counter_deltas(observed.result(), stable_pods, start, end, ())
        exposure_series = exposure.result()
        socket_minutes = None
        if exposure_series.keys() == {(pod,) for pod in stable_pods} and all(
            len(points) == CLOSE // STEP for points in exposure_series.values()
        ):
            socket_minutes = sum(sum(points.values()) for points in exposure_series.values()) * STEP / 60
        qualifying &= bool(
            fresh_arm
            and upgrade_total
            and reconnect
            and reconnect['total']
            and reconnect['coverage'] is not None
            and reconnect['coverage'] >= 0.95
            and sum(stt.values())
            and socket_minutes
            and closes
            and population(closes)['total']
            and observed_counts
            and observed_counts[()]
        )
        report['arms'][slot] = {
            'revision': revision,
            'scrapes': ready,
            'fresh_scrape_coverage_complete': fresh_arm,
            'upgrade_outcomes': upgrade,
            'stream_errors': {'bad': upgrade['server_error'], 'total': upgrade_total},
            'socket_end_outcomes': counts,
            'observed_socket_ends': observed_counts.get(()) if observed_counts else None,
            'reconnects': reconnect,
            'stt_session': {'bad': stt['no_transcript'], 'total': sum(stt.values())},
            'stt_session_branches': branch_rows,
            'existing_signals': {
                signal: dict(zip(('bad', 'total'), (job.result().get((), {}).get(end) for job in jobs)))
                for signal, jobs in stt_jobs[slot].items()
            },
            'close_exposure': {
                'socket_minutes': socket_minutes,
                'unplanned_closes': population(closes)['total'] if closes else None,
                'socket_end_outcomes': closes,
            },
        }
    report['telemetry_complete'] = bool(qualifying)
    stage = manifest.get('guard_stage')
    if stage is not None:
        candidate = stage['candidate']
        share = stage['share']
        capacity = stage['capacity_healthy']
        if (
            set(arms) != {'a', 'b'}
            or candidate not in arms
            or type(capacity) is not bool
            or type(share) is not int
            or share not in {stage.share for stage in STAGES}
        ):
            raise ValueError('invalid guard stage metadata')
        if qualifying:

            def guard_arm(slot):
                arm = report['arms'][slot]
                return {
                    'slot': slot,
                    'stt': arm['stt_session'],
                    'closes': {field: arm['close_exposure'][field] for field in ('socket_minutes', 'unplanned_closes')},
                    'stream_errors': arm['stream_errors'],
                    'reconnects': {field: arm['reconnects'][field] for field in ('bad', 'total')},
                }

            report['guard_evidence'] = {
                'share': share,
                'stt_window': report['window'],
                'close_window': report['close_window'],
                'candidate': guard_arm(candidate),
                'incumbent': guard_arm('b' if candidate == 'a' else 'a'),
                'capacity_healthy': capacity,
                'telemetry_complete': True,
            }
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path, help='release provenance and serving pod timeline JSON')
    args = parser.parse_args()
    token = os.environ.get('OMI_PROMETHEUS_TOKEN')
    if not token:
        parser.error('OMI_PROMETHEUS_TOKEN must contain a read-only production Grafana token')
    try:
        report = collect(token, json.loads(args.manifest.read_text()), int(datetime.now(timezone.utc).timestamp()))
    except (OSError, TypeError, ValueError, KeyError, RedirectRefused) as error:
        print(f'Listen rollout evidence unavailable ({type(error).__name__})', file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2))
    return 0 if report['telemetry_complete'] else 2


if __name__ == '__main__':
    sys.exit(main())
