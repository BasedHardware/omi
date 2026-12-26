"""Only offline manifests, synthetic aggregate counters and fake operator commands."""

from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
import json
from math import ceil
import os
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock

from prometheus_client import CollectorRegistry, generate_latest
import pytest
import yaml

from diarizer import asr_spend
from scripts import phrase_boost_canary as ops, phrase_boost_gate as gate
from scripts.diff_prod_adapter import canary_overlay, canary_rules, CANARY_TARGETS
from scripts.integration_canary_metrics import Refused
from utils.batch_pipeline import worker_metrics

CHART = Path(__file__).resolve().parents[2] / 'charts' / 'batch-pipeline-worker'
START = 1797890000


def render(enabled, *extra):
    helm = shutil.which('helm')
    if not helm:
        pytest.skip('needs Helm')
    result = subprocess.run(
        [
            helm,
            'template',
            ops.MAIN,
            str(CHART),
            '-n',
            ops.NS,
            '-f',
            str(CHART / 'prod_omi_batch-pipeline-worker_values.yaml'),
            '--set-string',
            'image.digest=sha256:' + 'b' * 64,
            '--set-string',
            f'phraseBoostCanary.startedAt={START}',
            '--set',
            f'phraseBoostCanary.enabled={str(enabled).lower()}',
            *extra,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return {
        (obj['kind'], obj['metadata']['name']): obj['spec']
        for obj in yaml.safe_load_all(result.stdout)
        if obj and 'spec' in obj
    }


HPA = ('HorizontalPodAutoscaler', ops.MAIN)
PRIMARY = ('Deployment', ops.MAIN)
TRIAL = ('Deployment', ops.PB)


def env(spec):
    return {entry['name']: entry.get('value') for entry in spec['template']['spec']['containers'][0]['env']}


def running_status():
    return {
        'conditions': [{'type': 'Ready', 'status': 'True'}],
        'containerStatuses': [
            {'name': 'worker', 'ready': True, 'containerID': 'test', 'restartCount': 0, 'state': {'running': {}}}
        ],
    }


def test_single_canary_same_processes_hardware_and_image_no_surge_and_restoration():
    off = render(False)
    reserve = render(True, '--set', 'phraseBoostCanary.reserved=true')
    on = render(True)
    assert TRIAL not in off and env(off[PRIMARY])[ops.FLAG] == 'true'
    assert reserve[TRIAL]['replicas'] == 0 and reserve[HPA] == on[HPA]
    assert on[TRIAL]['replicas'] == 1 and ('HorizontalPodAutoscaler', ops.PB) not in on
    assert on[PRIMARY]['replicas'] + 1 == off[PRIMARY]['replicas']
    assert ops.settings(on[PRIMARY]['template']['spec'], False, START) == ops.settings(
        on[TRIAL]['template']['spec'], True, START
    )
    for (kind, name), spec in on.items():
        if kind == 'Deployment' and name.startswith(ops.MAIN):
            assert env(spec)[ops.FLAG] == ('true' if name == ops.PB else 'false')
            assert spec['strategy']['rollingUpdate']['maxSurge'] == 0
    assert ops.scale_plan(deepcopy(off[HPA]), True) == on[HPA]
    assert ops.scale_plan(deepcopy(on[HPA]), False) == off[HPA]
    assert render(False) == off


@pytest.mark.parametrize(
    'option',
    [
        'autoscaling.useGpuStageBusy=false',
        'autoscaling.targetQueuedUnitsPerWorker=40',
        'autoscaling.scheduledFloor=false',
        'autoscaling.minReplicas=1',
        'borrowedNodePools.enabled=true',
    ],
)
def test_unqualified_scaling_refused(option):
    with pytest.raises(subprocess.CalledProcessError) as error:
        render(True, '--set', option)
    assert 'phraseBoostCanary' in error.value.stderr


def test_every_rendered_metric_and_competing_demands_preserve_fleet():
    off, on = render(False)[HPA], render(True)[HPA]
    source = CHART.parent / 'monitoring/prometheus-adapter/prod_omi_prometheus_adapter.yaml'
    external = yaml.safe_load(source.read_text())['rules']['external']
    overlay = canary_overlay(external)
    assert overlay[:-3] == external
    for metric, alias in zip(on['metrics'], overlay[-3:]):
        assert metric['external']['metric']['name'] == alias['name']['as']

    def recommendation(spec, demand, reserve):
        requested = [
            ceil(x / float(m['external']['target']['averageValue'])) - reserve for x, m in zip(demand, spec['metrics'])
        ]
        return min(spec['maxReplicas'], max(spec['minReplicas'], *requested))

    for queue in (0, 1, 123, 246, 247, 329, 492, 984):
        for busy in (0, 2.2, 4.2, 5.65, 9):
            for floor in (0, 6, 10):
                demand = (queue, busy, floor)
                assert recommendation(on, demand, 1) + 1 == recommendation(off, demand, 0)


def test_promql_subtracts_a_slot_and_keeps_fleet_tolerance_and_missing_data(tmp_path):
    tool = os.getenv('PROMTOOL_BIN') or shutil.which('promtool')
    if not tool:
        pytest.skip('needs promtool')
    namespace = f'namespace="{ops.NS}"'
    replicas = f'kube_deployment_spec_replicas{{{namespace},deployment="{ops.MAIN}"}}'
    checks = []
    for (base, unit), alias in zip(CANARY_TARGETS, canary_rules()):
        # Feed each generated wrapper whole-fleet demand at the pinned query boundary.
        expr = alias['metricsQuery'].replace(base['metricsQuery'], 'demand')
        for raw in [0, 6, 8.5, 11, 11.5, 20]:
            expected = 9 if raw == 11 else max(raw - 1, 0)
            checks.append(
                {
                    'interval': '1m',
                    'input_series': [
                        {'series': replicas, 'values': '9'},
                        {'series': f'demand{{{namespace}}}', 'values': str(raw * unit / 1000)},
                    ],
                    'promql_expr_test': [
                        {
                            'expr': expr,
                            'eval_time': '0m',
                            'exp_samples': [{'labels': '{' + namespace + '}', 'value': expected * unit / 1000}],
                        }
                    ],
                }
            )
        checks.append(
            {
                'input_series': [{'series': replicas, 'values': '9'}],
                'promql_expr_test': [
                    {
                        'expr': alias['metricsQuery'].replace('<<.LabelMatchers>>', namespace),
                        'eval_time': '0m',
                        'exp_samples': [],
                    }
                ],
            }
        )
    fixture = tmp_path / 'rules.yaml'
    fixture.write_text(yaml.safe_dump({'tests': checks}))
    subprocess.run([tool, 'test', 'rules', str(fixture)], check=True)


def test_audio_is_counted_once_only_for_timed_nonrefused_work():
    event = SimpleNamespace(record=lambda _: None, query=lambda: True, elapsed_time=lambda _: 120)
    torch = SimpleNamespace(cuda=SimpleNamespace(current_stream=lambda d: d, Event=lambda **_: event))
    model = SimpleNamespace(device='cuda')
    registry = CollectorRegistry()
    spend = asr_spend.AsrSpend(registry)
    with spend.flight(), asr_spend.windows('primary', ['a', 'b']):
        with asr_spend.measure(torch, model, 2, audio_seconds=3.5):
            pass
        with asr_spend.measure(None, model, 2, audio_seconds=7):
            pass
        with pytest.raises(asr_spend.ReceiptRefused), asr_spend.measure(torch, model, 2, audio_seconds=5):
            raise asr_spend.ReceiptRefused([])
    assert registry.get_sample_value(gate.ASR + 'audio_seconds_total', {'stage': 'primary'}) == 3.5


def evidence():
    return (
        Counter(
            hit=1,
            miss=297,
            failed=2,
            requests=12,
            windows=400,
            failures=2,
            empty=1,
            audio_seconds=1000,
            gpu_seconds=10.6,
        ),
        Counter(windows=800, failures=4, empty=2, audio_seconds=1000, gpu_seconds=10),
        {'loaded': 19, 'failed': 1, 'reads': 100},
    )


def test_gate_stops_early_extends_only_if_short_and_never_widens():
    canary, control, loads = evidence()
    assert gate.decision(380, canary, control, loads) == 'clean'
    assert gate.decision(900, canary, Counter(), loads) == 'missing_evidence'
    assert gate.decision(900, canary, control, {}) == 'missing_evidence'
    assert gate.decision(14400, canary, control, loads) == 'cutoff'
    canary.update(unboosted=100000)
    canary['miss'] -= 1
    assert gate.decision(14399, canary, control, loads) == 'sampling'
    assert gate.decision(14400, canary, Counter(), {}) == 'cutoff'
    assert gate.decision(1, canary, control, loads) == 'read_budget'
    assert gate.decision(500, canary, control, dict(loads, failed=2)) == 'failed_loads'


@pytest.mark.parametrize(
    'change,status',
    [
        (dict(audio_seconds=999), 'gpu'),
        (dict(failures=3), 'failures'),
        (dict(empty=2), 'empty'),
        (dict(hit=0, failed=3), 'no_hits'),
        (dict(untimed=1), 'incomplete_gpu_timing'),
    ],
)
def test_gate_breaches(change, status):
    canary, control, loads = evidence()
    for key, value in change.items():
        canary[key] = value
    assert gate.decision(600, canary, control, loads) == status


def page(active):
    return (
        'omi_batch_pipeline_correctness_transitions_total{event="empty_asr_attempt",source="gpu_worker"} 0\n'
        f'{gate.REQUESTS} {active}\n'
        + ''.join(
            f'{gate.BOOST}{key} {n}\n'
            for key, n in [
                ('active', active),
                ('reallocations_total', 0),
                ('owner_mismatches_total', 0),
            ]
        )
    )


def test_gate_requires_the_worker_io_request_counter():
    registry = CollectorRegistry()
    for collector in worker_metrics.COLLECTORS:
        registry.register(collector)
    metrics = page(1).replace(f'{gate.REQUESTS} 1\n', '')
    with pytest.raises(Refused, match='incomplete_worker_scrape'):
        gate.worker(metrics, 1, True)
    values = gate.worker(metrics + generate_latest(registry).decode(), 1, True)
    assert values['requests'] == registry.get_sample_value(gate.REQUESTS)


def test_absolute_stops_do_not_wait_for_a_sample():
    assert gate.worker(page(0), 1, False)['requests'] == 0
    for metric in ('reallocations_total', 'owner_mismatches_total', 'requests_total', 'active'):
        with pytest.raises(Refused):
            gate.worker(page(0).replace(metric + ' 0', metric + ' 1'), 1, False)
    with pytest.raises(Refused):
        gate.worker(page(1), 2, True)


def owner_rule(opened):
    return {
        'active': True,
        'rollout_percentage': 100,
        'updated_at': datetime.fromtimestamp(START + opened, timezone.utc).isoformat(),
    }


def run_observer(monkeypatch, frames, opened, reads=100):
    frames = iter(frames)
    durations = []
    now, rows = next(frames)

    def advance(_):
        nonlocal now, rows
        now, rows = next(frames)

    def server(duration):
        durations.append(duration)
        return {'loaded': 19, 'failed': 1, 'reads': reads}

    monkeypatch.setattr(ops, 'time', SimpleNamespace(time=lambda: START + now, sleep=advance))
    monkeypatch.setattr(ops, 'snapshot', lambda _: rows)
    monkeypatch.setattr(ops, 'active_rule', lambda: owner_rule(opened) if now >= opened else {'active': False})
    monkeypatch.setattr(ops, 'server', server)
    return ops.observe(START), durations


def test_control_scale_in_retains_observed_work_and_replacement_starts_at_zero(monkeypatch, capsys):
    canary, control, _ = evidence()
    old = Counter(windows=800, failures=4, empty=2, audio_seconds=1000, gpu_seconds=5)
    new = Counter(windows=9000, audio_seconds=9000, gpu_seconds=900)
    frames = [
        (5, {'pb': (True, Counter()), 'a': (False, Counter()), 'b': (False, Counter())}),
        (120, {'pb': (True, Counter(hit=1)), 'a': (False, old), 'b': (False, control)}),
        (240, {'pb': (True, Counter(hit=1, miss=1)), 'c': (False, new), 'b': (False, control)}),
        (360, {'pb': (True, canary), 'c': (False, new + control), 'b': (False, control)}),
    ]
    # Dropping a's cheap windows or importing c's prior work would pass the GPU gate.
    assert run_observer(monkeypatch, frames, opened=10)[0] == 'gpu'
    report = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert report['control'] == old + control + control


def test_read_projection_excludes_idle_ready_time(monkeypatch):
    canary, control, _ = evidence()
    idle = {'pb': (True, Counter()), 'a': (False, Counter())}
    frames = [(5, idle), (600, idle), (725, {'pb': (True, canary), 'a': (False, control)})]
    # 4,200 reads in 120 admitted seconds project to 3,024,000 per day.
    assert run_observer(monkeypatch, frames, opened=605, reads=4200) == ('read_budget', [120])


def test_waiting_for_admission_does_not_reset_the_evaluation_deadline(monkeypatch):
    idle = {'pb': (True, Counter()), 'a': (False, Counter())}
    assert run_observer(monkeypatch, [(5, idle), (900, idle)], opened=901) == ('missing_admission', [])


@pytest.mark.parametrize('stop', ['breach', 'cutoff', 'clean'])
def test_autonomous_stop_orders_real_rollback_commands_without_surge(monkeypatch, stop):
    on = render(True)
    primary, trial = on[PRIMARY], on[TRIAL]
    trial['replicas'] = 0
    events = []
    elapsed = 5
    active = False
    reads = 0

    def command(*args, **kwargs):
        nonlocal active, reads
        if args[0] == 'get':
            if args[1] == 'deployment':
                return json.dumps({'spec': trial if args[2] == ops.PB else primary})
            if args[1] == 'pods':
                count = trial['replicas'] if args[3].endswith(ops.PB) else 2
                return json.dumps(
                    {
                        'items': [
                            {
                                'metadata': {'name': 'test', 'uid': 'fresh'},
                                'status': running_status(),
                                'spec': trial['template']['spec'],
                            }
                        ]
                        * count
                    }
                )
            if args[1] == 'hpa':
                return json.dumps({'spec': on[HPA], 'metadata': {'resourceVersion': '1'}})
        if args[0] == 'patch':
            patch = json.loads(args[-1])['spec']
            if args[1] == 'hpa':
                assert patch['maxReplicas'] == 12 and trial['replicas'] == 0
                events.append('restore')
            else:
                assert patch['template']['spec']['containers'][0]['env'] == [{'name': ops.FLAG, 'value': 'false'}]
                events.append('off_and_drain')
                trial['replicas'] = 0
                for e in trial['template']['spec']['containers'][0]['env']:
                    if e['name'] == ops.FLAG:
                        e['value'] = 'false'
        elif args[0] == 'scale':
            assert trial['replicas'] == 0 and not active
            trial['replicas'] = 1
            events.append('restart')
        else:
            assert args[0] == 'rollout'

    def rule(*args):
        nonlocal active
        if args[0] == 'set':
            assert args[2] == '--inactive'
            events.append('deactivate')
            active = False
        return json.dumps(owner_rule(10) if active else {'active': False})

    def live(_):
        nonlocal active
        if stop == 'breach':
            active = True
            return gate.worker(page(1).replace('reallocations_total 0', 'reallocations_total 1'), 1, True)
        canary, control, _ = evidence()
        return {'pb': (True, canary if active else Counter()), 'primary': (False, control if active else Counter())}

    def scrape(_, boosted, **kwargs):
        nonlocal reads
        assert not boosted
        events.append('probe')
        reads += 1
        return Counter(windows=reads, gpu_seconds=reads)

    def sleep(_):
        nonlocal active, elapsed
        if not events:
            active = True
            elapsed = 14400 if stop == 'cutoff' else 400

    monkeypatch.setattr(ops, 'time', SimpleNamespace(time=lambda: START + elapsed, sleep=sleep, monotonic=lambda: 0))
    monkeypatch.setattr(ops, 'kubectl', command)
    monkeypatch.setattr(ops, 'rule', rule)
    monkeypatch.setattr(ops, 'snapshot', live)
    monkeypatch.setattr(ops, 'scrape', scrape)
    monkeypatch.setattr(ops, 'server', lambda elapsed: evidence()[2])
    if stop == 'clean':
        ops.execute('watch', START, 3)
    else:
        with pytest.raises(Refused, match='cutoff|reallocations'):
            ops.execute('watch', START, 3)
    assert events == ['deactivate', 'off_and_drain', 'restart', 'probe', 'probe', 'off_and_drain', 'restore']


@pytest.fixture
def cluster(monkeypatch):
    """Serve Kubernetes reads from one snapshot and record writes without reconciling them."""
    state = SimpleNamespace(
        deployments={ops.PB: {'replicas': 0}},
        pods={ops.PB: []},
        rule=Mock(return_value=json.dumps({'active': False})),
        writes=[],
    )

    def command(verb, resource, *args):
        if verb != 'get':
            state.writes.append((verb, resource, *args))
            return ''
        if resource == 'deployment':
            return json.dumps({'spec': state.deployments[args[0]]})
        if resource == 'pods':
            assert args[0] == '-l' and args[1].startswith(ops.INSTANCE + '=')
            return json.dumps({'items': state.pods[args[1].split('=', 1)[1]]})
        assert resource == 'hpa' and args[0] == ops.MAIN
        return json.dumps(
            {
                'spec': state.hpa,
                'metadata': {'resourceVersion': '17'},
                'status': {'currentMetrics': state.hpa['metrics']},
            }
        )

    def scrape(pod, boosted, **kwargs):
        enabled = env({'template': pod})[ops.FLAG] == 'true'
        return gate.worker(page(int(enabled)), 1, boosted)

    monkeypatch.setattr(ops, 'time', SimpleNamespace(time=lambda: START + 7200, monotonic=lambda: 0))
    monkeypatch.setattr(ops, 'rule', state.rule)
    monkeypatch.setattr(ops, 'kubectl', command)
    monkeypatch.setattr(ops, 'scrape', scrape)
    return state


def test_cleanup_requires_full_pool_for_two_hours(cluster):
    off = render(False)
    main = off[PRIMARY]
    control = {
        'spec': main['template']['spec'],
        'metadata': {},
        'status': {'conditions': [{'type': 'Ready', 'status': 'True'}]},
    }
    cluster.rule.return_value = json.dumps(owner_rule(0))
    cluster.pods[ops.MAIN] = [control] * 3
    cluster.deployments[ops.MAIN] = main
    cluster.hpa = off[HPA]
    with pytest.raises(Refused, match='hold_two_hours'):
        ops.execute('cleanup', START + 1, 0)
    assert not cluster.writes
    ops.execute('cleanup', START, 0)
    assert cluster.writes == [('delete', 'deployment/' + ops.PB, 'podmonitoring/' + ops.PB, '--ignore-not-found')]


def test_rollback_parks_worker_even_when_rule_writer_fails(cluster):
    cluster.rule.side_effect = [json.dumps(owner_rule(0)), TimeoutError]
    with pytest.raises(TimeoutError):
        ops.rollback()
    assert cluster.rule.call_args.args[:3] == ('set', ops.RULE, '--inactive')
    (stop,) = cluster.writes
    assert stop[:3] == ('patch', 'deployment', ops.PB)
    spec = json.loads(stop[-1])['spec']
    assert spec['replicas'] == 0 and env(spec)[ops.FLAG] == 'false'


def test_slot_exchange_refuses_even_one_terminating_canary(cluster):
    cluster.pods[ops.PB] = [{'metadata': {'deletionTimestamp': 'now'}}]
    with pytest.raises(Refused, match='slot_still_occupied'):
        ops.exchange(False)
    assert not cluster.writes


def test_live_scrape_counts_only_comparable_primary_rows():
    metrics = page(1) + """
omi_batch_asr_windows_total{stage="primary",outcome="unknown",timing="cuda"} 2
omi_batch_asr_windows_total{stage="primary",outcome="words",timing="cuda"} 398
omi_batch_asr_windows_total{stage="recovery",outcome="unknown",timing="cuda"} 10
omi_batch_asr_audio_seconds_total{stage="primary"} 1000
omi_batch_asr_gpu_seconds_total{stage="primary",outcome="words"} 10
omi_batch_asr_phrase_boost_lookups_total{outcome="unboosted"} 100000
omi_batch_asr_phrase_boost_lookups_total{outcome="failed"} 2
omi_batch_asr_phrase_boost_lookups_total{outcome="miss"} 297
omi_batch_asr_phrase_boost_lookups_total{outcome="hit"} 1
"""
    values = gate.worker(metrics, 1, True)
    assert values['windows'] == 400 and values['failures'] == 2
    assert values['audio_seconds'] == 1000 and values['gpu_seconds'] == 10
    assert values['hit'] + values['miss'] + values['failed'] == 300


def test_reservation_transfers_exactly_one_existing_slot(cluster):
    cluster.pods[ops.MAIN] = [{}] * 10
    cluster.deployments[ops.MAIN] = {'replicas': 10}
    cluster.hpa = render(False)[HPA]
    ops.execute('reserve', 0, 10)
    assert json.loads(cluster.writes[0][-1]) == {'metadata': {'resourceVersion': '17'}, 'spec': render(True)[HPA]}
    assert cluster.writes[1] == ('scale', 'deployment', ops.MAIN, '--current-replicas=10', '--replicas=9')
    with pytest.raises(Refused, match='slot_not_drained'):
        ops.execute('watch', int(ops.time.time()), 10)
    assert len(cluster.writes) == 2


def test_snapshot_detects_runtime_drift_before_admission(cluster):
    on = render(True)
    main, trial = on[PRIMARY], on[TRIAL]
    controls = [deepcopy(main['template']) for _ in range(2)]
    canary = deepcopy(trial['template'])
    for i, pod in enumerate(controls + [canary]):
        pod['metadata']['uid'] = str(i)
        pod['status'] = running_status()
    cluster.pods = {ops.MAIN: controls, ops.PB: [canary]}
    cluster.deployments = {ops.MAIN: main, ops.PB: trial}
    cluster.hpa = on[HPA]
    assert len(ops.snapshot(START)) == 3
    canary['spec']['containers'][0]['image'] = 'test@sha256:' + 'a' * 64
    with pytest.raises(Refused, match='pod_drift'):
        ops.snapshot(START)
