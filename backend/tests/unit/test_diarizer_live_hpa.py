"""The live speaker-embedding diarizer HPA must have a metric that is always served.

From 2026-12-06 16:09Z prod-omi-diarizer read ScalingActive=False
FailedGetExternalMetric diarizer_request_latency_p99 and sat at 1 replica: its
only metric came from a load-balancer series that the adapter no longer
matched once the Gateway replaced the ILB. A Resource CPU metric is served by
metrics-server and cannot go blind that way. These pins keep it on the live
release, off the batch release (which stacks on the same base values), and keep
the target above the measured steady state so the fix adds no replicas by itself.
"""

from __future__ import annotations

import math
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
CHART_DIR = ROOT / 'backend' / 'charts' / 'diarizer'
PROD_VALUES = CHART_DIR / 'prod_omi_diarizer_values.yaml'
BATCH_VALUES = CHART_DIR / 'prod_omi_diarizer_batch_values.yaml'

# GMP kubernetes_io:container_cpu_core_usage_time, 5m rate, 2026-12-03..12-10,
# live prod-omi-diarizer container: p99 0.28, max 0.38 cores.
MEASURED_CPU_P99_CORES = 0.28
MEASURED_CPU_MAX_CORES = 0.38


# SCA-5987: prod holds the live T4 at zero with no HPA; these are its rollback values.
ROLLBACK = ('--set', 'autoscaling.enabled=true,replicaCount=1,liveEmbeddingL4.percent=0')


def _render(*values: Path, release: str = 'prod-omi-diarizer', extra: tuple[str, ...] = ()) -> dict[str, list[dict]]:
    helm = shutil.which('helm')
    if helm is None:
        pytest.skip('helm is not installed')
    command = [helm, 'template', release, str(CHART_DIR), '--set-string', 'image.tag=live-hpa-contract-test']
    for path in values:
        command += ['-f', str(path)]
    command += list(extra)
    output = subprocess.check_output(command, text=True, timeout=60)
    by_kind: dict[str, list[dict]] = {}
    for obj in yaml.safe_load_all(output):
        if obj:
            by_kind.setdefault(obj['kind'], []).append(obj)
    return by_kind


def _values() -> dict:
    return yaml.safe_load(PROD_VALUES.read_text(encoding='utf-8'))


def test_prod_live_t4_is_at_zero_without_an_hpa():
    rendered = _render(PROD_VALUES)
    assert 'HorizontalPodAutoscaler' not in rendered
    (deployment,) = rendered['Deployment']
    assert deployment['spec']['replicas'] == 0


def test_live_hpa_scales_on_cpu_and_carries_no_unserved_metric():
    (hpa,) = _render(PROD_VALUES, extra=ROLLBACK)['HorizontalPodAutoscaler']
    metrics = hpa['spec']['metrics']
    resources = [m['resource'] for m in metrics if m['type'] == 'Resource']
    assert resources == [{'name': 'cpu', 'target': {'type': 'Utilization', 'averageUtilization': 40}}]
    # An unavailable metric makes the HPA skip every scale-down. The latency
    # metric returns only with a verified adapter rule (see the values comment).
    assert [m['type'] for m in metrics] == ['Resource']
    assert hpa['spec']['minReplicas'] == 1, 'the floor is unchanged; this fix adds no standing T4 cost'


def test_cpu_target_keeps_one_replica_at_measured_steady_state():
    autoscaling = _values()['autoscaling']
    request_cores = float(_values()['resources']['requests']['cpu'])
    target = autoscaling['targetCPUUtilizationPercentage']
    for cores in (MEASURED_CPU_P99_CORES, MEASURED_CPU_MAX_CORES):
        utilization = 100 * cores / request_cores
        assert math.ceil(utilization / target) == 1, f'{cores} cores would scale out at target {target}%'
    # Scale-out must still arrive well below the 3-core limit.
    assert request_cores * target / 100 < float(_values()['resources']['limits']['cpu']) / 2


def test_live_release_is_scraped_by_gmp_on_its_own_pods():
    rendered = _render(PROD_VALUES)
    (monitor,) = rendered['PodMonitoring']
    (deployment,) = rendered['Deployment']
    selector = monitor['spec']['selector']['matchLabels']
    assert selector.items() <= deployment['spec']['template']['metadata']['labels'].items()
    assert selector['app.kubernetes.io/instance'] == 'prod-omi-diarizer'
    (endpoint,) = monitor['spec']['endpoints']
    assert endpoint['path'] == '/metrics'
    ports = {p['name'] for p in deployment['spec']['template']['spec']['containers'][0]['ports']}
    assert endpoint['port'] in ports


def test_batch_release_keeps_queue_depth_only_and_no_gmp_monitor():
    rendered = _render(PROD_VALUES, BATCH_VALUES, release='prod-omi-diarizer-batch')
    (hpa,) = rendered['HorizontalPodAutoscaler']
    assert [m['type'] for m in hpa['spec']['metrics']] == ['External']
    assert hpa['spec']['metrics'][0]['external']['metric']['name'] == 'omi_diarization_v2_queue_depth_max'
    assert 'PodMonitoring' not in rendered, 'batch pods are scraped by the in-cluster diarizer-batch-metrics job'
