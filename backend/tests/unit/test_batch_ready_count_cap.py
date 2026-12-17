"""SCA-6363: every capped ready count keeps its caller's decision, including equality, and the HPA's replicas.

Each cap is pinned to its caller's threshold constant, so a later threshold change cannot undercut it, and
each caller's decision is compared on the capped count against the true count just below, at and above
the threshold and the cap.
"""

from __future__ import annotations

import itertools
import math
import shutil
import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import yaml
from prometheus_client import CollectorRegistry

from config import batch_ready_count_cap as cap_config
from config.backlog_release import IDLE_MAX_DEEP_READY, IDLE_MAX_FRESH_RECENT_READY
from config.batch_pipeline import Priority
from config.batch_pipeline_vendor_overflow import MIN_READY_UNITS_DEFAULT, MIN_READY_UNITS_MAX
from database.batch_pipeline_store import ready_for_capacity
from tests.unit.test_batch_pipeline_scheduler import MemoryStore
from utils import backlog_release
from utils.batch_pipeline import fresh_class, gpu_overflow
from utils.batch_pipeline import metrics as metrics_module
from utils.batch_pipeline.metrics import READY_UNCAPPED_SAMPLE_SECONDS, QueueMetrics

CHART = Path(__file__).resolve().parents[2] / 'charts' / 'batch-pipeline-worker'
NOW = 1_793_664_000.0


@pytest.fixture(autouse=True)
def switch_on(monkeypatch):
    monkeypatch.delenv(cap_config.KILL_SWITCH_ENV, raising=False)
    monkeypatch.delenv(cap_config.HPA_CAP_ENV, raising=False)


def capped(true_count: int, cap: int | None) -> int:
    """What a limited count() answers: the true count, never more than the cap."""
    return true_count if cap is None else min(true_count, cap)


def around(*points: int) -> list[int]:
    """Every value within two of each point, plus zero and a backlog far above any cap."""
    return sorted({0, 821_000, *(v for p in points for v in range(max(0, p - 2), p + 3))})


# --- the helper --------------------------------------------------------------------------------------


@pytest.mark.parametrize('threshold,cap', [(0, 1), (1, 2), (64, 65), (299.5, 300), (300, 301), (0.5, 1)])
def test_above_is_the_smallest_integer_strictly_above_the_threshold(threshold, cap):
    assert cap_config.above(threshold) == cap


@pytest.mark.parametrize('threshold', [float('nan'), float('inf'), None, True, '64'])
def test_above_refuses_a_threshold_it_cannot_order(threshold):
    with pytest.raises(ValueError):
        cap_config.above(threshold)


@pytest.mark.parametrize('threshold', [0, 1, 2.5, 32, 64, 300, 600, 100_000])
def test_a_cap_above_the_threshold_keeps_every_comparison_operator(threshold):
    cap = cap_config.above(threshold)
    for true_count in around(int(threshold), cap):
        seen = capped(true_count, cap)
        for compare in (
            lambda a, b: a < b,
            lambda a, b: a <= b,
            lambda a, b: a > b,
            lambda a, b: a >= b,
            lambda a, b: a == b,
        ):
            assert compare(seen, threshold) is compare(true_count, threshold), (threshold, true_count)


def test_kill_switch_ignores_every_cap(monkeypatch):
    assert cap_config.effective(65) == 65 and cap_config.effective(None) is None
    monkeypatch.setenv(cap_config.KILL_SWITCH_ENV, 'false')
    assert cap_config.effective(65) is None


@pytest.mark.parametrize('cap', [0, -1, True, 1.5, '65'])
def test_a_malformed_cap_is_refused_not_ignored(cap):
    with pytest.raises(ValueError, match='positive integer count cap'):
        cap_config.effective(cap)


@pytest.mark.parametrize('raw,expected', [('', None), ('1968', 1968), ('0', None), ('-5', None), ('x', None)])
def test_hpa_cap_env_parses_only_a_positive_integer(monkeypatch, raw, expected):
    monkeypatch.setenv(cap_config.HPA_CAP_ENV, raw)
    assert cap_config.hpa_cap() == expected


# --- the store ---------------------------------------------------------------------------------------


def capacity_client(value):
    client = MagicMock()
    query = client.collection.return_value
    query.where.return_value = query
    query.limit.return_value = query
    query.count.return_value.get.return_value = [[type('Count', (), {'value': value})()]]
    return client, query


def test_store_limits_the_aggregation_to_the_cap():
    client, query = capacity_client(65)
    assert ready_for_capacity(client, 'synthetic', 1, NOW, cap=65) == 65
    query.limit.assert_called_once_with(65)
    assert query.count.call_count == 1


def test_store_without_a_cap_counts_everything():
    client, query = capacity_client(821_000)
    assert ready_for_capacity(client, 'synthetic', 1, NOW) == 821_000
    query.limit.assert_not_called()


def test_kill_switch_off_restores_the_uncapped_count(monkeypatch):
    monkeypatch.setenv(cap_config.KILL_SWITCH_ENV, 'false')
    client, query = capacity_client(821_000)
    assert ready_for_capacity(client, 'synthetic', 1, NOW, cap=65) == 821_000
    query.limit.assert_not_called()


def test_store_refuses_an_answer_above_its_own_limit():
    client, _ = capacity_client(66)
    with pytest.raises(ValueError, match='nonnegative integer'):
        ready_for_capacity(client, 'synthetic', 1, NOW, cap=65)


# --- fresh_class gate: closes at limit, reopens under limit / 2 ---------------------------------------


class CappedStore:
    """Answers ready_for_capacity as a limited count() over ``counts`` would, and records each cap."""

    def __init__(self, counts=None, *, honour_cap=True):
        self.counts = dict(counts or {})
        self.caps = []
        self.honour_cap = honour_cap

    def ready_for_capacity(self, priority, now, cap=None, since=None):
        self.caps.append((priority, cap))
        true_count = self.counts.get(int(priority), 0)
        return capped(true_count, cap) if self.honour_cap else true_count


def test_fresh_class_cap_is_pinned_to_its_threshold():
    assert fresh_class.count_cap(fresh_class.MAX_READY_UNITS) == fresh_class.MAX_READY_UNITS + 1
    store = CappedStore()
    fresh_class.Gate().open(store, NOW)
    assert store.caps == [(int(Priority.FRESH), fresh_class.MAX_READY_UNITS + 1)]


@pytest.mark.parametrize('limit', [fresh_class.MAX_READY_UNITS, 1, 2, 3, 64, 601])
def test_fresh_class_gate_answers_the_same_on_capped_and_true_counts(limit):
    values = around(limit // 2, (limit + 1) // 2, limit, fresh_class.count_cap(limit))
    # Every pair of consecutive counts covers both the closed and the open (paused) comparison.
    for first, second in itertools.product(values, repeat=2):
        answers = []
        for honour in (True, False):
            gate, store = fresh_class.Gate(limit), CappedStore(honour_cap=honour)
            seen = []
            for step, waiting in enumerate((first, second)):
                store.counts[int(Priority.FRESH)] = waiting
                seen.append(gate.open(store, NOW + step * fresh_class.REFRESH_SECONDS))
            answers.append(seen)
        assert answers[0] == answers[1], (limit, first, second)


# --- backlog release IdleGate: FRESH + RECENT < 64 and DEEP < 32 --------------------------------------


def test_idle_gate_caps_are_pinned_to_their_thresholds():
    store = CappedStore()
    assert backlog_release.IdleGate(store.ready_for_capacity, clock=lambda: NOW).idle() is True
    assert store.caps == [
        (int(Priority.FRESH), IDLE_MAX_FRESH_RECENT_READY + 1),
        (int(Priority.RECENT), IDLE_MAX_FRESH_RECENT_READY + 1),
        (int(Priority.DEEP), IDLE_MAX_DEEP_READY + 1),
    ]


def test_idle_gate_answers_the_same_on_capped_and_true_counts():
    ahead = around(0, IDLE_MAX_FRESH_RECENT_READY // 2, IDLE_MAX_FRESH_RECENT_READY, IDLE_MAX_FRESH_RECENT_READY + 1)
    deep = around(IDLE_MAX_DEEP_READY, IDLE_MAX_DEEP_READY + 1)
    for fresh, recent, deep_count in itertools.product(ahead, ahead, deep):
        counts = {int(Priority.FRESH): fresh, int(Priority.RECENT): recent, int(Priority.DEEP): deep_count}
        answers = [
            backlog_release.IdleGate(CappedStore(counts, honour_cap=h).ready_for_capacity, clock=lambda: NOW).idle()
            for h in (True, False)
        ]
        assert answers[0] is answers[1], counts
        assert answers[1] is (fresh + recent < IDLE_MAX_FRESH_RECENT_READY and deep_count < IDLE_MAX_DEEP_READY)


# --- GPU overflow saturation: enters at waiting >= units, stays while waiting * 2 >= units ------------


class Clock:
    def __init__(self):
        self.now = NOW

    def __call__(self):
        return self.now


def overflow_answers(units, sequence, *, honour, monkeypatch):
    """Saturation answers for (age, true waiting) readings, the sample answering as a limited count."""
    monkeypatch.setenv('BATCH_VENDOR_OVERFLOW_MIN_READY_UNITS', str(units))
    clock, readings, caps = Clock(), list(sequence), []

    def sample(now, cap):
        caps.append(cap)
        age, waiting = readings.pop(0)
        return now - age, capped(waiting, cap) if honour else waiting

    overflow = gpu_overflow.GpuOverflow(sample, clock=clock, monotonic=clock, submit=lambda fn: fn())
    answers = []
    for _ in sequence:
        answers.append(overflow.saturated())
        clock.now += gpu_overflow.REFRESH_SECONDS
    return answers, caps


def test_gpu_overflow_cap_is_pinned_to_the_configured_threshold(monkeypatch):
    for units in (1, MIN_READY_UNITS_DEFAULT, MIN_READY_UNITS_MAX, 7):
        _, caps = overflow_answers(units, [(5000.0, 0)], honour=True, monkeypatch=monkeypatch)
        assert caps == [units + 1] == [gpu_overflow.count_cap(units)]


@pytest.mark.parametrize('units', [1, 2, 3, 7, MIN_READY_UNITS_DEFAULT])
def test_gpu_overflow_answers_the_same_on_capped_and_true_counts(monkeypatch, units):
    values = around((units + 1) // 2, units, gpu_overflow.count_cap(units))
    old = 5000.0  # past the enter and exit thresholds, so the count decides
    for first, second in itertools.product(values, repeat=2):
        sequence = [(old, first), (old, second)]
        honoured, _ = overflow_answers(units, sequence, honour=True, monkeypatch=monkeypatch)
        raw, _ = overflow_answers(units, sequence, honour=False, monkeypatch=monkeypatch)
        assert honoured == raw, (units, first, second)


def test_gpu_overflow_store_binding_passes_the_cap(monkeypatch):
    monkeypatch.setattr(gpu_overflow, '_overflows', {})
    monkeypatch.setattr(gpu_overflow, '_submit', lambda fn: fn())
    store = CappedStore({int(Priority.FRESH): 821_000})
    store.oldest_admissible_ready = lambda priority, now: now - 5000.0
    assert gpu_overflow.saturated(store) is True
    assert store.caps == [(int(Priority.FRESH), MIN_READY_UNITS_DEFAULT + 1)]


# --- HPA gauge: replica parity against the rendered chart ---------------------------------------------


def hpa_replicas(total: float, current: int, target: float, tolerance: float, low: int, high: int) -> int:
    """autoscaling/v2 External AverageValue: keep ``current`` inside the tolerance band, else
    ceil(total / target); then clamp to [minReplicas, maxReplicas] (replica_calculator.go)."""
    ratio = total / (target * current)
    desired = current if abs(1.0 - ratio) <= tolerance else math.ceil(total / target)
    return min(max(desired, low), high)


def adapter_total(per_priority: dict[str, int]) -> int:
    """The adapter rule: max per priority across worker samplers, then the sum of the three classes."""
    return sum(max(samples) for samples in per_priority.values())


def gauge_value(true_count: int, cap: int) -> int:
    return min(true_count, cap)


def assert_replica_parity(cap: int, *, low: int, high: int, target: int) -> None:
    assert cap >= 2 * high * target
    counts = sorted({0, 1, target, high * target - 1, high * target, high * target + 1, cap - 1, cap, cap + 1, 821_000})
    tolerances = (0.0, 0.1, 0.5, 0.99)  # 0.1 is the controller default; the cap holds for any tolerance < 1
    for fresh, recent, deep in itertools.product(counts, repeat=3):
        true_total = adapter_total({'fresh': [fresh], 'recent': [recent], 'deep': [deep]})
        seen_total = adapter_total(
            {'fresh': [gauge_value(fresh, cap)], 'recent': [gauge_value(recent, cap)], 'deep': [gauge_value(deep, cap)]}
        )
        for current in range(low, high + 2):  # high + 1: a live count above a lowered maximum
            for tolerance in tolerances:
                assert hpa_replicas(seen_total, current, target, tolerance, low, high) == hpa_replicas(
                    true_total, current, target, tolerance, low, high
                ), (fresh, recent, deep, current, tolerance)


def test_hpa_parity_at_the_committed_prod_values():
    values = yaml.safe_load((CHART / 'prod_omi_batch-pipeline-worker_values.yaml').read_text())
    defaults = yaml.safe_load((CHART / 'values.yaml').read_text())
    low, high = values['autoscaling']['minReplicas'], values['autoscaling']['maxReplicas']
    target = int(
        values['autoscaling'].get('targetQueuedUnitsPerWorker', defaults['autoscaling']['targetQueuedUnitsPerWorker'])
    )
    assert_replica_parity(2 * high * target, low=low, high=high, target=target)


def test_a_cap_at_the_bare_saturation_point_would_break_parity_through_the_tolerance_band():
    # Why the chart doubles maxReplicas x target: at exactly 24 x 41 an HPA at 22 replicas sees a ratio
    # of 24/22, inside the 10% band, and stays at 22 while the true backlog drives it to 24.
    high, target = 24, 41
    recent = 821_000  # FRESH and DEEP empty
    assert hpa_replicas(min(recent, high * target), 22, target, 0.1, 12, high) == 22
    assert hpa_replicas(recent, 22, target, 0.1, 12, high) == high


def render(*arguments, namespace='synthetic'):
    helm = shutil.which('helm')
    if helm is None:
        pytest.skip('Helm unavailable; render check runs on the packaging host')
    result = subprocess.run(
        [helm, 'template', 'synthetic-worker', str(CHART), '--namespace', namespace, *arguments],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    return [doc for doc in yaml.safe_load_all(result.stdout) if doc]


PROD = (
    '-f',
    str(CHART / 'prod_omi_batch-pipeline-worker_values.yaml'),
    '--set-string',
    'image.digest=sha256:' + 'b' * 64,
)
DEV = (
    *(
        f'--set={setting}'
        for setting in (
            'enabled=true',
            'image.repository=synthetic/worker',
            'image.digest=sha256:' + 'a' * 64,
            'serviceAccountName=synthetic-worker',
            'gcpServiceAccount=synthetic-worker@example.invalid',
            'nodeSelector.env=dev',
            'stage=dev',
            'namespace=batch_pipeline_dev',
            'bucket=synthetic-batch',
            'secretName=synthetic-secret',
            'dataPlaneProject=demo-synthetic',
            'autoscaling.enabled=true',
        )
    ),
)


@pytest.mark.parametrize(
    'arguments,namespace',
    [
        (PROD, 'prod-omi-backend'),
        ((*PROD, '--set', 'borrowedNodePools.enabled=true'), 'prod-omi-backend'),
        (DEV, 'synthetic'),
        (
            (*DEV, '--set', 'autoscaling.balancedPools.enabled=true', '--set', 'autoscaling.minReplicas=2'),
            'synthetic',
        ),
    ],
    ids=['prod', 'prod-borrowed', 'dev', 'dev-balanced'],
)
def test_rendered_cap_keeps_every_rendered_hpa_at_the_same_replicas(arguments, namespace):
    docs = render(*arguments, namespace=namespace)
    workers = [
        doc
        for doc in docs
        if doc['kind'] == 'Deployment' and doc['spec']['template']['spec']['containers'][0]['name'] == 'worker'
    ]
    caps = set()
    for deployment in workers:
        env = {v['name']: v.get('value') for v in deployment['spec']['template']['spec']['containers'][0]['env']}
        assert env[cap_config.KILL_SWITCH_ENV] == 'true'
        caps.add(env[cap_config.HPA_CAP_ENV])
    assert len(caps) == 1
    cap = int(caps.pop())
    worker_names = {worker['metadata']['name'] for worker in workers}
    queue_metric = (
        'omi_batch_pipeline_claimable_ready_units'
        if namespace == 'prod-omi-backend'
        else 'omi_batch_pipeline_admissible_ready_units'
    )
    required_caps = []
    for doc in docs:
        if doc['kind'] != 'HorizontalPodAutoscaler' or doc['spec']['scaleTargetRef']['name'] not in worker_names:
            continue
        hpa = doc['spec']
        ready = next(m['external'] for m in hpa['metrics'] if m['external']['metric']['name'] == queue_metric)
        assert ready['target']['type'] == 'AverageValue'
        target = int(ready['target']['averageValue'])
        low, high = hpa['minReplicas'], hpa['maxReplicas']
        assert_replica_parity(cap, low=low, high=high, target=target)
        # SCA-9157: a fixed phrase-boost sibling takes its workers out of this HPA's ceiling; the cap
        # stays at the fleet ceiling so the primary's pod template never changes when it turns on or off.
        boosted = next(
            (d['spec']['replicas'] for d in workers if d['metadata']['name'] == hpa['scaleTargetRef']['name'] + '-pb'),
            0,
        )
        required_caps.append(2 * (high + boosted) * target)
    assert cap == max(required_caps)


def test_prod_renders_the_committed_cap():
    docs = render(*PROD, namespace='prod-omi-backend')
    primary = next(d for d in docs if d['kind'] == 'Deployment' and d['metadata']['name'] == 'synthetic-worker')
    env = {v['name']: v.get('value') for v in primary['spec']['template']['spec']['containers'][0]['env']}
    assert env[cap_config.HPA_CAP_ENV] == str(2 * 12 * 41)


def test_kill_switch_renders_false_on_the_worker():
    docs = render(*PROD, '--set', 'worker.readyCountCapEnabled=false', namespace='prod-omi-backend')
    primary = next(d for d in docs if d['kind'] == 'Deployment' and d['metadata']['name'] == 'synthetic-worker')
    env = {v['name']: v.get('value') for v in primary['spec']['template']['spec']['containers'][0]['env']}
    assert env[cap_config.KILL_SWITCH_ENV] == 'false'


def test_autoscaling_off_renders_no_cap():
    docs = render(*DEV[:-1], namespace='synthetic')
    primary = next(d for d in docs if d['kind'] == 'Deployment' and d['metadata']['name'] == 'synthetic-worker')
    env = {v['name']: v.get('value') for v in primary['spec']['template']['spec']['containers'][0]['env']}
    assert env[cap_config.HPA_CAP_ENV] == ''


# --- the gauge itself ---------------------------------------------------------------------------------


class SamplerStore(MemoryStore):
    def __init__(self, counts):
        super().__init__()
        self.counts = counts
        self.calls = []

    def ready_for_capacity(self, priority, now, cap=None):
        self.calls.append(cap)
        return capped(self.counts[priority], cap)


SCOPE = {'worker_release': 'synthetic', 'namespace': 'synthetic'}


def gauge(registry, name, priority):
    return registry.get_sample_value(name, {**SCOPE, 'priority': priority})


def test_gauge_is_capped_flagged_and_sampled_uncapped_every_five_minutes(monkeypatch):
    monkeypatch.setenv(cap_config.HPA_CAP_ENV, '1968')
    clock = {'now': 1000.0}
    monkeypatch.setattr(metrics_module.time, 'monotonic', lambda: clock['now'])
    registry = CollectorRegistry()
    metrics = QueueMetrics(registry, worker_release='synthetic', namespace='synthetic', capacity_sampling=True)
    store = SamplerStore([5, 821_000, 1968])

    metrics.refresh(store, 100)  # the first sample is the uncapped one
    assert store.calls == [None, None, None]
    assert [gauge(registry, 'omi_batch_pipeline_admissible_ready_units', p) for p in ('fresh', 'recent', 'deep')] == [
        5,
        1968,
        1968,
    ]
    assert [
        gauge(registry, 'omi_batch_pipeline_admissible_ready_units_capped', p) for p in ('fresh', 'recent', 'deep')
    ] == [0, 1, 1]
    assert gauge(registry, 'omi_batch_pipeline_admissible_ready_units_uncapped', 'recent') == 821_000

    store.calls.clear()
    clock['now'] += READY_UNCAPPED_SAMPLE_SECONDS - 1
    metrics.refresh(store, 200)
    assert store.calls == [1968, 1968, 1968]
    assert gauge(registry, 'omi_batch_pipeline_admissible_ready_units', 'recent') == 1968
    assert gauge(registry, 'omi_batch_pipeline_admissible_ready_units_capped', 'recent') == 1
    assert gauge(registry, 'omi_batch_pipeline_admissible_ready_units_uncapped', 'recent') == 821_000  # still fresh

    store.calls.clear()
    clock['now'] += 1
    metrics.refresh(store, 300)
    assert store.calls == [None, None, None]

    clock['now'] += READY_UNCAPPED_SAMPLE_SECONDS + metrics_module.QUEUE_SAMPLE_FRESH_SECONDS
    assert gauge(registry, 'omi_batch_pipeline_admissible_ready_units_uncapped', 'recent') is None  # expired


def test_gauge_without_a_rendered_cap_stays_uncapped(monkeypatch):
    registry = CollectorRegistry()
    metrics = QueueMetrics(registry, worker_release='synthetic', namespace='synthetic', capacity_sampling=True)
    store = SamplerStore([5, 821_000, 0])
    metrics.refresh(store, 100)
    metrics.refresh(store, 200)
    assert store.calls == [None] * 6
    assert gauge(registry, 'omi_batch_pipeline_admissible_ready_units', 'recent') == 821_000
    assert gauge(registry, 'omi_batch_pipeline_admissible_ready_units_capped', 'recent') == 0


def test_kill_switch_off_restores_the_uncapped_gauge(monkeypatch):
    monkeypatch.setenv(cap_config.HPA_CAP_ENV, '1968')
    monkeypatch.setenv(cap_config.KILL_SWITCH_ENV, 'false')
    registry = CollectorRegistry()
    metrics = QueueMetrics(registry, worker_release='synthetic', namespace='synthetic', capacity_sampling=True)
    store = SamplerStore([5, 821_000, 0])
    metrics.refresh(store, 100)
    metrics.refresh(store, 200)
    assert store.calls == [None] * 6
    assert gauge(registry, 'omi_batch_pipeline_admissible_ready_units', 'recent') == 821_000
    assert gauge(registry, 'omi_batch_pipeline_admissible_ready_units_capped', 'recent') == 0


class Lease:
    def __init__(self, held):
        self.held = held

    def is_current_holder(self):
        return self.held


def test_only_the_lease_holder_takes_the_uncapped_sample(monkeypatch):
    # Every worker pod samples the capped count; one pod (the pump leader) pays for the uncapped one.
    monkeypatch.setenv(cap_config.HPA_CAP_ENV, '1968')
    clock = {'now': 1000.0}
    monkeypatch.setattr(metrics_module.time, 'monotonic', lambda: clock['now'])
    pods = []
    for held in (True, False):
        registry = CollectorRegistry()
        lease = Lease(held)
        metrics = QueueMetrics(
            registry, worker_release='synthetic', namespace='synthetic', capacity_sampling=True, uncapped_leader=lease
        )
        pods.append((registry, metrics, lease, SamplerStore([5, 821_000, 0])))
    for registry, metrics, _, store in pods:
        metrics.refresh(store, 100)
        assert gauge(registry, 'omi_batch_pipeline_admissible_ready_units', 'recent') == 1968
    (leader_registry, _, leader_lease, leader_store), (follower_registry, follower, _, follower_store) = pods
    assert leader_store.calls == [None, None, None]
    assert follower_store.calls == [1968, 1968, 1968]
    assert gauge(leader_registry, 'omi_batch_pipeline_admissible_ready_units_uncapped', 'recent') == 821_000
    assert gauge(follower_registry, 'omi_batch_pipeline_admissible_ready_units_uncapped', 'recent') is None

    # A leader that loses the lease stops paying, and its last uncapped sample ages out.
    leader_lease.held = False
    clock['now'] += READY_UNCAPPED_SAMPLE_SECONDS
    leader_store.calls.clear()
    pods[0][1].refresh(leader_store, 400)
    assert leader_store.calls == [1968, 1968, 1968]
    clock['now'] += metrics_module.QUEUE_SAMPLE_FRESH_SECONDS
    assert gauge(leader_registry, 'omi_batch_pipeline_admissible_ready_units_uncapped', 'recent') is None
