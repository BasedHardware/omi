"""Read-only comparison of a local adapter render with captured production YAML."""

import argparse
import copy
import difflib
import json
from pathlib import Path
from typing import Any

import yaml

NLLB_RULE: dict[str, Any] = {
    'name': {'as': 'nllb_active_requests_total'},
    'seriesQuery': 'nllb_active_requests{namespace!=""}',
    'metricsQuery': 'sum(nllb_active_requests{<<.LabelMatchers>>})',
    'resources': {'overrides': {'namespace': {'resource': 'namespace'}}},
}
DIARIZER_BATCH_RULE: dict[str, Any] = {
    'seriesQuery': 'omi_diarization_v2_queue_depth{namespace="prod-omi-backend",pod!="",job="diarizer-batch-metrics"}',
    'resources': {'overrides': {'namespace': {'resource': 'namespace'}, 'pod': {'resource': 'pod'}}},
    'name': {'as': 'omi_diarization_v2_queue_depth'},
    'metricsQuery': 'max(omi_diarization_v2_queue_depth{<<.LabelMatchers>>,job="diarizer-batch-metrics"}) by (<<.GroupBy>>)',
}
DIARIZER_BATCH_MAX_RULE: dict[str, Any] = {
    'seriesQuery': 'omi_diarization_v2_queue_depth{namespace="prod-omi-backend",pod!="",job="diarizer-batch-metrics"}',
    'resources': {'overrides': {'namespace': {'resource': 'namespace'}}},
    'name': {'as': 'omi_diarization_v2_queue_depth_max'},
    'metricsQuery': (
        'max by (namespace) (omi_diarization_v2_queue_depth{<<.LabelMatchers>>,job="diarizer-batch-metrics"} '
        'and on (namespace, pod) (kube_pod_status_ready{namespace="prod-omi-backend",condition="true"} == 1))'
    ),
}
BATCH_PIPELINE_RULE: dict[str, Any] = {
    'seriesQuery': 'omi_batch_pipeline_ready_age_seconds{namespace!="",worker_release!="",priority!=""}',
    'resources': {'overrides': {'namespace': {'resource': 'namespace'}}},
    'name': {'matches': '^omi_batch_pipeline_ready_age_seconds$', 'as': 'omi_batch_pipeline_ready_age_seconds'},
    'metricsQuery': 'max by (namespace, worker_release, priority) (\n'
    '  omi_batch_pipeline_ready_age_seconds{<<.LabelMatchers>>}\n'
    '  and on (namespace, worker_release, pod)\n'
    '  (time() - omi_batch_pipeline_metrics_refreshed_at_seconds < 60)\n)',
}
BATCH_PIPELINE_CAPACITY_RULE: dict[str, Any] = {
    'seriesQuery': 'omi_batch_pipeline_admissible_ready_units{namespace!="",worker_release!="",priority=~"fresh|recent|deep"}',
    'resources': {'overrides': {'namespace': {'resource': 'namespace'}}},
    'name': {
        'matches': '^omi_batch_pipeline_admissible_ready_units$',
        'as': 'omi_batch_pipeline_admissible_ready_units',
    },
    'metricsQuery': 'sum by (namespace, worker_release) (\n  max by (namespace, worker_release, priority) (\n    omi_batch_pipeline_admissible_ready_units{<<.LabelMatchers>>}\n    and on (namespace, worker_release, pod)\n    (time() - omi_batch_pipeline_capacity_refreshed_at_seconds < 60)\n  )\n)\nand on (namespace, worker_release) (\n  count by (namespace, worker_release) (\n    max by (namespace, worker_release, priority) (\n      omi_batch_pipeline_admissible_ready_units{<<.LabelMatchers>>}\n      and on (namespace, worker_release, pod)\n      (time() - omi_batch_pipeline_capacity_refreshed_at_seconds < 60)\n    )\n  ) == 3\n)',
}
BATCH_PIPELINE_CHAIN_RULE: dict[str, Any] = {
    'seriesQuery': 'omi_batch_pipeline_stage_seconds_sum{namespace!="",stage="worker_flight"}',
    'resources': {'overrides': {'namespace': {'resource': 'namespace'}}},
    'name': {
        'matches': '^omi_batch_pipeline_stage_seconds_sum$',
        'as': 'omi_batch_pipeline_gpu_chain_busy_seconds',
    },
    'metricsQuery': (
        'sum by (namespace) (\n'
        '  max by (namespace, pod) (\n'
        '    rate(omi_batch_pipeline_stage_seconds_sum{<<.LabelMatchers>>,stage="worker_flight"}[10m])\n'
        '  )\n'
        '  and on (namespace, pod)\n'
        '  (\n'
        '    (time() - omi_batch_pipeline_sampler_observed_at_seconds{<<.LabelMatchers>>} < 60)\n'
        '    or\n'
        '    (time() - omi_batch_pipeline_metrics_refreshed_at_seconds{<<.LabelMatchers>>} < 60)\n'
        '  )\n'
        ')'
    ),
}
# The chain rule currently deployed live predates the per-instance sampler clock
# (2452706c3f). A live copy in this form upgrades to BATCH_PIPELINE_CHAIN_RULE.
BATCH_PIPELINE_CHAIN_RULE_LIVE: dict[str, Any] = {
    'seriesQuery': 'omi_batch_pipeline_stage_seconds_sum{namespace!="",stage="worker_flight"}',
    'resources': {'overrides': {'namespace': {'resource': 'namespace'}}},
    'name': {
        'matches': '^omi_batch_pipeline_stage_seconds_sum$',
        'as': 'omi_batch_pipeline_gpu_chain_busy_seconds',
    },
    'metricsQuery': (
        'sum by (namespace) (\n'
        '  max by (namespace, pod) (\n'
        '    rate(omi_batch_pipeline_stage_seconds_sum{<<.LabelMatchers>>,stage="worker_flight"}[10m])\n'
        '  )\n'
        '  and on (namespace, pod)\n'
        '  (time() - omi_batch_pipeline_metrics_refreshed_at_seconds{<<.LabelMatchers>>} < 60)\n'
        ')'
    ),
}
# Reviewed listen HPA change (BasedHardware/omi#27963): count only 101 upgrades
# and keep the metric present at zero so the HPA can still scale down.
LISTEN_REQUESTS_QUERIES = {
    'metricsQuery': (
        'avg_over_time((sum(stackdriver_https_lb_rule_loadbalancing_googleapis_com_https_backend_request_count{backend_target_name="custom-domains-api-omi-me-backend-listen-49a4-be"})/sum(kube_deployment_status_replicas{deployment="prod-omi-backend-listen"}))[5m:])',
        'avg_over_time((sum(stackdriver_https_lb_rule_loadbalancing_googleapis_com_https_backend_request_count{backend_target_name="custom-domains-api-omi-me-backend-listen-49a4-be",response_code="101"})/sum(kube_deployment_status_replicas{deployment="prod-omi-backend-listen"}))[5m:]) or vector(0)',
    ),
}
# Reviewed diarizer latency widening (3fabe5e63a): match the Gateway backend
# target alongside the legacy k8s service target.
DIARIZER_LATENCY_QUERIES = {
    'seriesQuery': (
        'stackdriver_internal_http_lb_rule_loadbalancing_googleapis_com_https_internal_backend_latencies_bucket{backend_target_name="k8s1-5245918b-prod-omi-backend-prod-omi-diarizer-8080-cb654677"}',
        'stackdriver_internal_http_lb_rule_loadbalancing_googleapis_com_https_internal_backend_latencies_bucket{backend_target_name=~"k8s1-5245918b-prod-omi-backend-prod-omi-diarizer-8080-cb654677|gkegw1-heio-prod-omi-backen-prod-omi-diarizer-8080-ieaacasqsxni"}',
    ),
    'metricsQuery': (
        'histogram_quantile(0.99, sum by (le) (rate(stackdriver_internal_http_lb_rule_loadbalancing_googleapis_com_https_internal_backend_latencies_bucket{backend_target_name="k8s1-5245918b-prod-omi-backend-prod-omi-diarizer-8080-cb654677"}[5m])))',
        'histogram_quantile(0.99, sum by (le) (rate(stackdriver_internal_http_lb_rule_loadbalancing_googleapis_com_https_internal_backend_latencies_bucket{backend_target_name=~"k8s1-5245918b-prod-omi-backend-prod-omi-diarizer-8080-cb654677|gkegw1-heio-prod-omi-backen-prod-omi-diarizer-8080-ieaacasqsxni"}[5m])))',
    ),
}
API_SERVICES = {'v1beta1.custom.metrics.k8s.io', 'v1beta1.external.metrics.k8s.io'}
RECORD_SEAL_RULE: dict[str, Any] = {
    'seriesQuery': 'omi_record_seal_backlog{namespace!="",worker_release!=""}',
    'resources': {'overrides': {'namespace': {'resource': 'namespace'}}},
    'name': {'matches': '^omi_record_seal_backlog$', 'as': 'omi_record_seal_backlog'},
    'metricsQuery': 'max by (namespace, worker_release) (\n'
    '  omi_record_seal_backlog{<<.LabelMatchers>>}\n'
    '  and on (namespace, worker_release, pod)\n'
    '  (time() - omi_record_seal_refreshed_at_seconds < 60)\n)',
}
PARAKEET_QUEUE_RULES = [
    {
        'seriesQuery': f'parakeet_batch_lane_oldest_pending_seconds{{namespace!="",pod!="",lane="{lane}"}}',
        'resources': {'overrides': {'namespace': {'resource': 'namespace'}, 'pod': {'resource': 'pod'}}},
        'name': {'as': f'parakeet_{lane}_queue_age_seconds'},
        'metricsQuery': 'max(parakeet_batch_lane_oldest_pending_seconds{<<.LabelMatchers>>,lane="'
        + lane
        + '"}) by (<<.GroupBy>>)',
    }
    for lane in ('live', 'backfill')
]


def normalized_config(config):
    """Rule order and YAML mapping order do not affect adapter behavior."""
    config = copy.deepcopy(config)
    for key in ('rules', 'externalRules'):
        if key in config:
            config[key] = sorted(config[key], key=lambda rule: rule['name']['as'])
    return config


def _apply_reviewed_transition(expected, metric, label, changes):
    rule = next((rule for rule in expected['externalRules'] if rule['name']['as'] == metric), None)
    if rule is None:
        raise ValueError(f'Unexpected live {label} rule: reconcile and review first')
    for field, (before, after) in changes.items():
        if rule.get(field) not in (before, after):
            raise ValueError(f'Unexpected live {label} {field}: reconcile and review first')
        rule[field] = after


def expected_config(live):
    expected = copy.deepcopy(live)
    seals = [rule for rule in expected['externalRules'] if rule['name']['as'] == RECORD_SEAL_RULE['name']['as']]
    if seals and seals != [RECORD_SEAL_RULE]:
        raise ValueError('Unexpected live record seal rule: reconcile and review first')
    if not seals:
        expected['externalRules'].append(copy.deepcopy(RECORD_SEAL_RULE))
    _apply_reviewed_transition(
        expected,
        'backend_listen_active_ws_connections_per_pod',
        'listen',
        {
            'seriesQuery': (
                'backend_listen_active_ws_connections',
                'backend_listen_active_ws_connections{listen_track!="canary"}',
            ),
            'metricsQuery': (
                'avg(backend_listen_active_ws_connections{job="backend-listen-metrics"})',
                'avg(backend_listen_active_ws_connections{job="backend-listen-metrics",listen_track!="canary"})',
            ),
        },
    )
    _apply_reviewed_transition(expected, 'backend_listen_requests_per_pod', 'listen requests', LISTEN_REQUESTS_QUERIES)
    _apply_reviewed_transition(expected, 'diarizer_request_latency_p99', 'diarizer latency', DIARIZER_LATENCY_QUERIES)
    gpu_rules = [rule for rule in expected['externalRules'] if rule['name']['as'] == 'parakeet_gpu_utilization']
    if len(gpu_rules) != 1:
        raise ValueError('Unexpected live Parakeet GPU rule count: reconcile and review first')
    gpu = gpu_rules[0]
    gpu_changes = {
        'seriesQuery': (
            'DCGM_FI_DEV_GPU_UTIL{namespace!=""}',
            'DCGM_FI_DEV_GPU_UTIL{container="parakeet",namespace!=""}',
        ),
        'metricsQuery': (
            'avg(avg_over_time(DCGM_FI_DEV_GPU_UTIL{<<.LabelMatchers>>}[1m]))',
            'avg(avg_over_time(DCGM_FI_DEV_GPU_UTIL{container="parakeet",<<.LabelMatchers>>}[1m]))',
        ),
    }
    for field, (before, after) in gpu_changes.items():
        if gpu.get(field) not in (before, after):
            raise ValueError(f'Unexpected live Parakeet GPU {field}: reconcile and review first')
        gpu[field] = after
    nllb = [rule for rule in expected['externalRules'] if rule['name']['as'] == NLLB_RULE['name']['as']]
    if nllb and nllb != [NLLB_RULE]:
        raise ValueError('Unexpected live NLLB rule: reconcile and review first')
    if not nllb:
        expected['externalRules'].append(copy.deepcopy(NLLB_RULE))
    pipeline = [rule for rule in expected['externalRules'] if rule['name']['as'] == BATCH_PIPELINE_RULE['name']['as']]
    if pipeline and pipeline != [BATCH_PIPELINE_RULE]:
        raise ValueError('Unexpected live batch pipeline queue rule: reconcile and review first')
    if not pipeline:
        expected['externalRules'].append(copy.deepcopy(BATCH_PIPELINE_RULE))
    capacity = [
        rule for rule in expected['externalRules'] if rule['name']['as'] == BATCH_PIPELINE_CAPACITY_RULE['name']['as']
    ]
    if capacity and capacity != [BATCH_PIPELINE_CAPACITY_RULE]:
        raise ValueError('Unexpected live batch pipeline capacity rule: reconcile and review first')
    if not capacity:
        expected['externalRules'].append(copy.deepcopy(BATCH_PIPELINE_CAPACITY_RULE))
    chain = [
        rule for rule in expected['externalRules'] if rule['name']['as'] == BATCH_PIPELINE_CHAIN_RULE['name']['as']
    ]
    if len(chain) > 1:
        raise ValueError('Unexpected live batch pipeline chain rule: reconcile and review first')
    if chain:
        if chain[0] == BATCH_PIPELINE_CHAIN_RULE_LIVE:
            expected['externalRules'][expected['externalRules'].index(chain[0])] = copy.deepcopy(
                BATCH_PIPELINE_CHAIN_RULE
            )
        elif chain[0] != BATCH_PIPELINE_CHAIN_RULE:
            raise ValueError('Unexpected live batch pipeline chain rule: reconcile and review first')
    else:
        expected['externalRules'].append(copy.deepcopy(BATCH_PIPELINE_CHAIN_RULE))
    diarizer_max = [
        rule for rule in expected['externalRules'] if rule['name']['as'] == DIARIZER_BATCH_MAX_RULE['name']['as']
    ]
    if diarizer_max and diarizer_max != [DIARIZER_BATCH_MAX_RULE]:
        raise ValueError('Unexpected live diarizer batch max-queue rule: reconcile and review first')
    if not diarizer_max:
        expected['externalRules'].append(copy.deepcopy(DIARIZER_BATCH_MAX_RULE))
    batch = [rule for rule in expected['rules'] if rule['name']['as'] == DIARIZER_BATCH_RULE['name']['as']]
    if batch and batch != [DIARIZER_BATCH_RULE]:
        raise ValueError('Unexpected live batch queue rule: reconcile and review first')
    if not batch:
        expected['rules'].append(copy.deepcopy(DIARIZER_BATCH_RULE))
    for queue_rule in PARAKEET_QUEUE_RULES:
        existing = [r for r in expected['rules'] if r['name']['as'] == queue_rule['name']['as']]
        if existing and existing != [queue_rule]:
            raise ValueError('Unexpected live Parakeet queue rule: reconcile and review first')
        if not existing:
            expected['rules'].append(copy.deepcopy(queue_rule))
    return normalized_config(expected)


def api_spec(api):
    spec = copy.deepcopy(api['spec'])
    # The API server defaults an omitted service port to 443.
    spec['service'].setdefault('port', 443)
    return spec


def diff(label, before, after):
    return ''.join(
        difflib.unified_diff(
            (json.dumps(before, sort_keys=True, indent=2) + '\n').splitlines(keepends=True),
            (json.dumps(after, sort_keys=True, indent=2) + '\n').splitlines(keepends=True),
            fromfile=f'live/{label}',
            tofile=f'rendered/{label}',
        )
    )


def compare(rendered, configmap, deployment, apiservices, allow_reviewed_changes=True):
    config = yaml.safe_load(next(obj for obj in rendered if obj['kind'] == 'ConfigMap')['data']['config.yaml'])
    live = yaml.safe_load(configmap['data']['config.yaml'])
    actual = normalized_config(config)
    reports = [diff('config.yaml', normalized_config(live), actual)]
    errors = []
    expected = expected_config(live) if allow_reviewed_changes else normalized_config(live)
    if expected != actual:
        errors.append('Rules differ from the reviewed expectation')

    rendered_deployment = next(obj for obj in rendered if obj['kind'] == 'Deployment')
    live_args = deployment['spec']['template']['spec']['containers'][0]['args']
    rendered_args = rendered_deployment['spec']['template']['spec']['containers'][0]['args']
    if live_args != rendered_args:
        reports.append(diff('Deployment.args', live_args, rendered_args))
        errors.append('Deployment arguments differ')

    actual_apis = {obj['metadata']['name']: api_spec(obj) for obj in rendered if obj['kind'] == 'APIService'}
    live_apis = {obj['metadata']['name']: api_spec(obj) for obj in apiservices['items']}
    if set(actual_apis) != API_SERVICES or set(live_apis) != API_SERVICES:
        errors.append('Both custom and external APIService specs are required; HOLD the upgrade')
    if actual_apis != live_apis:
        reports.append(diff('APIService.spec', live_apis, actual_apis))
        errors.append('APIService specs differ')
    # Rollback review checks stored specs/rules before adopting live ownership.
    for api in apiservices['items'] if allow_reviewed_changes else []:
        metadata = api['metadata']
        annotations = metadata.get('annotations', {})
        if (
            metadata.get('labels', {}).get('app.kubernetes.io/managed-by') != 'Helm'
            or annotations.get('meta.helm.sh/release-name') != 'prod-omi-prometheus-adapter'
            or annotations.get('meta.helm.sh/release-namespace') != 'prod-omi-monitoring'
        ):
            errors.append(f'APIService {metadata["name"]} lacks this release\'s Helm ownership; HOLD the upgrade')
    return reports, errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('rendered', 'configmap', 'deployment', 'apiservices'):
        parser.add_argument(f'--{name}', required=True, type=Path)
    parser.add_argument(
        '--require-live-config', action='store_true', help='require exact live rules for rollback review'
    )
    args = parser.parse_args()
    rendered = [obj for obj in yaml.safe_load_all(args.rendered.read_text()) if obj]
    reports, errors = compare(
        rendered,
        yaml.safe_load(args.configmap.read_text()),
        yaml.safe_load(args.deployment.read_text()),
        yaml.safe_load(args.apiservices.read_text()),
        allow_reviewed_changes=not args.require_live_config,
    )
    for report in reports:
        print(report, end='')
    for error in errors:
        print(f'DRIFT: {error}')
    if not errors:
        print('PASS: rules match the reviewed expectation; Deployment args and APIService specs match.')
    return bool(errors)


if __name__ == '__main__':
    raise SystemExit(main())
