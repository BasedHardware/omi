"""Measure historical Listen rollout sample volume without changing production.

Run from backend/ with python3 -m scripts.listen_canary_preflight.
The report is a feasibility check for the proposed bake, not a canary verdict.
It uses the production Prometheus datasource that scrapes Listen pods today.
"""

import argparse
from datetime import datetime, timezone
import json
import math
import os
import sys
from statistics import NormalDist, median
import urllib.parse
import urllib.request

from scripts.finops.auth_http import RedirectRefused, open_authenticated

PROMETHEUS = 'https://monitor.omi.me/api/datasources/proxy/uid/prometheus/api/v1/query_range'
INCUMBENT = (
    'job="backend-listen-metrics",namespace="prod-omi-backend",'
    'pod=~"prod-omi-backend-listen-[a-f0-9]+-[a-z0-9]+",listen_track!="canary"'
)
SIGNALS = {
    'stt_session': (
        'omi_live_session_transcript_outcome_total{outcome="no_transcript"}',
        'omi_live_session_transcript_outcome_total{outcome=~"transcribed|no_transcript"}',
    ),
    'stt_attempt': ('omi_live_stt_terminal_total{outcome="failure"}', 'omi_live_stt_accepted_total'),
    'stt_window_post': (
        'omi_stt_window_posts_total{outcome="error"}',
        'omi_stt_window_posts_total{outcome!="cancelled"}',
    ),
    'stt_provider_leg': (
        'omi_stt_leg_transcript_outcome_total{outcome="no_text"}',
        'omi_stt_leg_transcript_outcome_total{outcome=~"text|no_text"}',
    ),
    'stt_provider_dial': ('omi_stt_provider_connect_total{outcome="failure"}', 'omi_stt_provider_connect_total'),
    'reconnect': (
        'omi_listen_rollout_socket_ends_total{outcome="reconnected"}',
        'omi_listen_rollout_socket_ends_total{outcome=~"reconnected|ended"}',
    ),
    # All closes are a volume ceiling for classified reconnects. Close
    # codes alone cannot establish that the same capture later resumed.
    'observed_socket_closes': ('omi_listen_ws_close_total{code_class="1006"}', 'omi_listen_ws_close_total'),
    'stream_error': (
        'omi_listen_rollout_upgrade_outcomes_total{outcome="server_error"}',
        'omi_listen_rollout_upgrade_outcomes_total',
    ),
}
DAYS = 3
INITIAL_CANARY_PERCENT = 10
PEAK_START = 13 * 60 * 60
PEAK_END = 22 * 60 * 60
DAY = 24 * 60 * 60
Z_99 = NormalDist().inv_cdf(0.99)


def window_counts(payload: dict, start: int, end: int, step: int) -> dict:
    data = payload.get('data', {})
    series = data.get('result', [])
    if payload.get('status') != 'success' or payload.get('warnings') or data.get('resultType') != 'matrix':
        raise ValueError('expected a complete Prometheus response')
    if not series:
        return {}
    if len(series) != 1 or series[0]['metric']:
        raise ValueError('expected one fleet aggregate from Prometheus')
    counts = {}
    for timestamp, raw_count in series[0]['values']:
        count = float(raw_count)
        if (
            not start <= timestamp <= end
            or (timestamp - start) % step
            or timestamp in counts
            or not math.isfinite(count)
            or count < 0
        ):
            raise ValueError('invalid STT outcome sample')
        counts[timestamp] = count
    return counts


def summarize(bad: dict, total: dict, start: int, end: int, step: int) -> dict:
    periods = {'peak': [], 'off_peak': []}
    for timestamp in range(start, end + 1, step):
        end_in_day = timestamp % DAY
        if PEAK_START < end_in_day < PEAK_START + step or PEAK_END < end_in_day < PEAK_END + step:
            continue
        period = 'peak' if PEAK_START + step <= end_in_day <= PEAK_END else 'off_peak'
        periods[period].append(timestamp)

    result = {}
    for period, timestamps in periods.items():
        denominators = [total[t] for t in timestamps if t in total]
        paired = [
            (bad[t], total[t]) for t in timestamps if t in bad and t in total and 0 < total[t] and bad[t] <= total[t]
        ]
        rates = sorted(n / d for n, d in paired)
        pooled_rate = sum(n for n, _ in paired) / sum(d for _, d in paired) if paired else None
        result[period] = {
            'expected_windows': len(timestamps),
            'denominator_windows': len(denominators),
            'numerator_windows': sum(t in bad for t in timestamps),
            'paired_nonzero_windows': len(paired),
            'fleet_median': round(median(denominators), 2) if denominators else None,
            'fleet_max': round(max(denominators), 2) if denominators else None,
            'nominal_candidate_median': (
                round(median(denominators) * INITIAL_CANARY_PERCENT / 100, 2) if denominators else None
            ),
            'nominal_candidate_max': (
                round(max(denominators) * INITIAL_CANARY_PERCENT / 100, 2) if denominators else None
            ),
            'paired_failure_rate': pooled_rate,
            'window_failure_rate_p99': rates[math.ceil(0.99 * len(rates)) - 1] if rates else None,
        }
    result['precision_diagnostic'] = precision_diagnostic(result['off_peak'], result['peak'])
    return result


def precision_diagnostic(off_peak: dict, peak: dict) -> dict | None:
    """Optimistic binomial planning estimate, not a production guard verdict.

    Uses the busiest historical window at nominal 10/90%. Repeated outcomes
    within one session and unequal routing of long-lived sockets can reduce
    usable information. Do not impute missing observations. Also give the exact
    zero-failure upper bound, since the normal approximation can understate
    uncertainty for rare outcomes.
    """
    rate = off_peak['paired_failure_rate']
    fleet = peak['fleet_max']
    if (
        rate is None
        or not fleet
        or off_peak['paired_nonzero_windows'] != off_peak['expected_windows']
        or peak['paired_nonzero_windows'] != peak['expected_windows']
    ):
        return None
    share = INITIAL_CANARY_PERCENT / 100
    candidate_count = math.floor(fleet * share)
    variance = rate * (1 - rate)
    delta = off_peak['window_failure_rate_p99'] - rate
    return {
        'off_peak_window_p99_above_pooled_rate': delta,
        'best_peak_99pct_half_width_at_nominal_split': (
            Z_99 * math.sqrt(variance / (fleet * share * (1 - share))) if variance else None
        ),
        'equal_per_arm_floor_for_off_peak_delta': (
            math.ceil(2 * Z_99**2 * variance / delta**2) if delta > 0 and variance else None
        ),
        'zero_failure_candidate_99pct_upper_bound': 1 - 0.01 ** (1 / candidate_count) if candidate_count else None,
    }


def query_for(selector: str, minutes: int) -> str:
    metric, _, filters = selector.partition('{')
    matchers = ','.join(filter(None, (INCUMBENT, filters.removesuffix('}'))))
    if metric == 'omi_listen_rollout_socket_ends_total':
        # The shared counters are replicated across pods, with a settlement delay.
        series = f'max by (backend,revision,outcome) ({metric}{{{matchers},backend="a"}})'
        return f'sum(increase(({series})[{minutes}m:15s] offset -150s))'
    return f'sum(increase({metric}{{{matchers}}}[{minutes}m]))'


def read_counts(token: str, query: str, start: int, end: int, step: int) -> dict:
    params = urllib.parse.urlencode({'query': query, 'start': start, 'end': end, 'step': step})
    request = urllib.request.Request(f'{PROMETHEUS}?{params}', headers={'Authorization': f'Bearer {token}'})
    with open_authenticated(request, timeout=45) as response:
        return window_counts(json.load(response), start, end, step)


def measure(token: str, observed_at: datetime) -> dict:
    report = {
        'observed_at': observed_at.isoformat(),
        'datasource': 'production Prometheus via Grafana',
        'history_days': DAYS,
        'initial_share_percent': INITIAL_CANARY_PERCENT,
        'windows': {},
    }
    for minutes in (30, 20):
        step = minutes * 60
        # Leave time for ingestion and include only complete, aligned windows.
        end = (int(observed_at.timestamp()) - 270) // step * step
        start = end - DAYS * DAY + step
        bounds = {
            'start': datetime.fromtimestamp(start - step, timezone.utc).isoformat(),
            'end': datetime.fromtimestamp(end, timezone.utc).isoformat(),
        }
        signals = {}
        for name, selectors in SIGNALS.items():
            numerator, denominator = (query_for(selector, minutes) for selector in selectors)
            bad = read_counts(token, numerator, start, end, step)
            total = read_counts(token, denominator, start, end, step)
            signals[name] = {
                'numerator': numerator,
                'denominator': denominator,
                **summarize(bad, total, start, end, step),
            }
        report['windows'][str(minutes)] = {**bounds, 'signals': signals}
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    token = os.environ.get('OMI_PROMETHEUS_TOKEN')
    if not token:
        parser.error('OMI_PROMETHEUS_TOKEN must contain a read-only production Grafana token')
    try:
        report = measure(token, datetime.now(timezone.utc))
    except (OSError, KeyError, ValueError, TypeError, RedirectRefused) as error:
        print(f'Listen sample report unavailable ({type(error).__name__})', file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
