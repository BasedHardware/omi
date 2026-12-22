"""Run the batch HPA GPU stage busy adapter rule through real PromQL (SCA-5987).

The rule must size on GPU leaf time of non-deep flights, keep the worker_flight
lock backstop, exclude pods without a successful recent scrape, and fail
to maxReplicas (1.0 s/s per fresh pod) when the GPU timers vanish or stall.
"""

import argparse
from pathlib import Path
import subprocess
import sys
import tempfile

import yaml

BACKEND = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND))
from scripts.diff_prod_adapter import BATCH_PIPELINE_GPU_STAGE_RULE

SCOPE = 'namespace="prod"'
JOBS = ('batch-pipeline-worker-metrics', 'prod/prod-omi-incluster-guards-batch')


def _process(pod, process, stages, scrape='1x20', jobs=JOBS, empty_after=None):
    """Counters for one worker process, scraped by both jobs; rates are seconds per second.

    empty_after=N: the target stays up but its scrapes carry no stage counters
    after minute N (Prometheus writes staleness markers).
    """
    rows = []
    for job in jobs:
        labels = f'{SCOPE},pod="{pod}",job="{job}",worker_process="{process}"'
        for stage, per_second in stages.items():
            values = '0x20' if per_second is None else f'0+{per_second * 60:g}x20'
            if empty_after is not None:
                values = values.replace('x20', f'x{empty_after}') + ' stale'
            rows.append(
                {'series': f'omi_batch_pipeline_stage_seconds_sum{{{labels},stage="{stage}"}}', 'values': values}
            )
    # Prometheus emits one up per target, independent of worker_process and QueueMetrics.
    if process == 0 and scrape is not None:
        rows.append({'series': f'up{{{SCOPE},pod="{pod}",job="{JOBS[0]}"}}', 'values': scrape})
    return rows


def _gpu(vad, asr, diarize, flight, deep=0.0):
    return {'vad': vad, 'asr': asr, 'diarize': diarize, 'worker_flight': flight, 'worker_flight_deep': deep}


def _case(name, rows, expected):
    # Compare in milli-seconds per second: float products are not bit-exact.
    samples = [] if expected is None else [{'labels': '{' + SCOPE + '}', 'value': round(expected * 1000)}]
    expr = 'round(1000 * (' + BATCH_PIPELINE_GPU_STAGE_RULE['metricsQuery'].replace('<<.LabelMatchers>>', SCOPE) + '))'
    return {
        'name': name,
        'interval': '1m',
        'input_series': rows,
        'promql_expr_test': [{'expr': expr, 'eval_time': '15m', 'exp_samples': samples}],
    }


def tests():
    daytime = _gpu(0.15, 0.15, 0.15, 0.6)  # GPU share 0.75 (prod 12-17 daytime 0.74-0.77)
    busier = _gpu(0.2, 0.2, 0.2, 0.7)
    return [
        # 0.45 GPU s/s per pod; one series per pod across scrape jobs, the busier process wins.
        _case(
            'daytime sizes on GPU leaf time, deduplicated per pod',
            _process('a', 0, daytime) + _process('a', 1, _gpu(0.1, 0.1, 0.1, 0.4)) + _process('b', 0, busier),
            0.45 + 0.6,
        ),
        # Idle-only deep release buys no GPU, exactly as worker_flight reads it.
        _case('deep-only flights read zero', _process('a', 0, _gpu(0.15, 0.15, 0.15, 0.0, deep=0.6)), 0),
        # Mixed: leaf time splits by flight time, 0.6 x 0.3 / 0.6.
        _case('mixed flights count only the non-deep share', _process('a', 0, _gpu(0.2, 0.2, 0.2, 0.3, deep=0.3)), 0.3),
        # Host work under the lock (GPU share 0.3): 0.66 x 0.9 beats GPU 0.27.
        _case('lock backstop keeps saturation visible', _process('a', 0, _gpu(0.09, 0.09, 0.09, 0.9)), 0.594),
        _case('idle fleet reads zero', _process('a', 0, _gpu(None, None, None, None)), 0),
        # Fail to max: GPU timers stop advancing while flights run -> 1.0 per fresh pod.
        _case(
            'stalled GPU timers fail to one saturated chain per fresh pod',
            _process('a', 0, _gpu(None, None, None, 0.6)) + _process('b', 0, _gpu(None, None, None, 0.1)),
            2,
        ),
        _case(
            'missing GPU timers fail to one saturated chain per fresh pod',
            _process('a', 0, {'worker_flight': 0.6}) + _process('b', 0, {'worker_flight': 0.2}),
            2,
        ),
        _case(
            'fleet GPU share under 5% fails to max',
            _process('a', 0, _gpu(0.01, 0.01, 0.005, 0.6)) + _process('b', 0, _gpu(0.004, 0.003, 0.003, 0.2)),
            2,
        ),
        # Old counters remain in the rate window after scrape failure.
        _case(
            'failed scrape is excluded',
            _process('a', 0, daytime) + _process('b', 0, busier, scrape='0x20'),
            0.45,
        ),
        # A reachable scrape that stops exposing the counters: up stays 1, but the
        # 10m rate window still holds the old samples, so it must not count.
        _case(
            'reachable empty scrape is excluded',
            _process('a', 0, daytime) + _process('b', 0, busier, empty_after=10),
            0.45,
        ),
        _case('last successful scrape is 60s old', _process('a', 0, daytime, scrape='1x14'), None),
        _case(
            'stale GPU counters cannot mask a live pod missing timers',
            _process('a', 0, {'worker_flight': 0.6}) + _process('b', 0, busier, scrape='0x20'),
            1,
        ),
        _case(
            'unrelated scrape and stale queue metrics cannot qualify a pod',
            _process('a', 0, daytime, scrape=None)
            + [
                {'series': f'up{{{SCOPE},pod="a",job="other"}}', 'values': '1x20'},
                {'series': f'omi_batch_pipeline_metrics_refreshed_at_seconds{{{SCOPE},pod="a"}}', 'values': '0+60x20'},
            ],
            None,
        ),
        # No fresh pod at all: unavailable, never zero (the HPA holds; claimable still scales up).
        _case('no fresh pod is unavailable', _process('a', 0, daytime, scrape='0x20'), None),
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--promtool', required=True, type=Path)
    tool = parser.parse_args().promtool.resolve()
    with tempfile.TemporaryDirectory(prefix='batch-gpu-stage-busy-promql-') as directory:
        root = Path(directory)
        (root / 'tests.yml').write_text(yaml.safe_dump({'evaluation_interval': '1m', 'tests': tests()}))
        subprocess.run([str(tool), 'test', 'rules', 'tests.yml'], cwd=root, check=True)


if __name__ == '__main__':
    main()
