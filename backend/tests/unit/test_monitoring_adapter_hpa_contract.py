"""Prevent the prod values/live drift that would remove Parakeet HPA metrics."""

import copy
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.diff_prod_adapter import (
    ADMISSIBLE_QUERY,
    ADMISSIBLE_QUERY_60,
    API_SERVICES,
    CLAIMABLE_RULE,
    CLAIMABLE_RULE_60,
    CLAIMABLE_RULE_LIVE,
    FOREGROUND_CLAIMABLE_RULE,
    FOREGROUND_CLAIMABLE_RULE_PYTHON,
    BATCH_PIPELINE_CHAIN_RULE,
    BATCH_PIPELINE_CHAIN_RULE_LIVE,
    BATCH_PIPELINE_GPU_STAGE_RULE,
    GPU_STAGE_FAIL_TO_MAX_SHARE,
    GPU_STAGE_LOCK_BACKSTOP,
    ENGINE_AVG_GPU_UTILIZATION_RULE,
    ENGINE_TO_API_POD_RATIO_RULE,
    HELD_BACK_RULE_NAMES,
    LISTEN_REQUESTS_ALL_CODES,
    LISTEN_REQUESTS_BOTH_BACKENDS,
    LISTEN_REQUESTS_SERIES,
    LISTEN_REQUESTS_UPGRADES_ONLY,
    LISTEN_WS_QUERIES,
    PARAKEET_QUEUE_RULES,
    RECORD_SEAL_RULE,
    SCHEDULED_FLOOR_OFF_PEAK,
    SCHEDULED_FLOOR_PEAK,
    SCHEDULED_FLOOR_RULE,
    SCHEDULED_FLOOR_RULE_CENSUS,
    SCHEDULED_FLOOR_RULE_STATIC,
    compare,
    expected_config,
    hpa_adapter_metric_names,
    hpa_metric_read_paths,
    normalized_config,
    rollback_errors,
)
from scripts.diff_prod_adapter import ROLLBACK_REMOVABLE_RULES
from scripts import select_backend_unit_tests as selector

CHARTS = Path(__file__).resolve().parents[2] / 'charts'
ADAPTER = CHARTS / 'monitoring/prometheus-adapter/prod_omi_prometheus_adapter.yaml'
LIVE_CONFIGMAP = Path(__file__).resolve().parent / 'fixtures/prod_adapter_live_configmap_2026-12-10.yaml'


def _values_config(environment='prod'):
    values = yaml.safe_load(
        (CHARTS / f'monitoring/prometheus-adapter/{environment}_omi_prometheus_adapter.yaml').read_text()
    )
    rules = values['rules']
    return {'rules': rules['custom'], 'externalRules': rules['external']}


def _live_config():
    # The captured pre-upgrade live rules are the diff input; the constants in
    # diff_prod_adapter describe the rendered/expected side only.
    configmap = yaml.safe_load(LIVE_CONFIGMAP.read_text())
    return yaml.safe_load(configmap['data']['config.yaml'])


def test_prod_render_matches_reviewed_adapter_config():
    # The reconciliation contract in one assertion: every rule the values file
    # renders must equal the captured live rule verbatim, except approved
    # transitions and pinned additions.
    assert normalized_config(_values_config()) == expected_config(_live_config())


def test_live_capture_carries_the_pre_filter_listen_query_form():
    # Guards the fixture itself: the 2026-12-10 capture predates #27963.
    live = _live_config()
    requests = next(rule for rule in live['externalRules'] if rule['name']['as'] == 'backend_listen_requests_per_pod')
    assert requests['metricsQuery'] == LISTEN_REQUESTS_ALL_CODES


def test_prod_render_reverts_the_serving_upgrades_only_listen_query():
    # Since 2026-12-13T18:06Z prod serves the 101-only form; the SCA-8045 revert
    # render must pass the gate against that live state.
    live = _live_config()
    requests = next(rule for rule in live['externalRules'] if rule['name']['as'] == 'backend_listen_requests_per_pod')
    requests['metricsQuery'] = LISTEN_REQUESTS_UPGRADES_ONLY
    assert normalized_config(_values_config()) == expected_config(live)


def test_prod_adapter_preserves_live_engine_rules_verbatim():
    # Retired-Deepgram engine rules still live in the deployed adapter; the
    # checked-in values must keep them verbatim until a reviewed cleanup.
    rules = yaml.safe_load(ADAPTER.read_text())['rules']['external']
    live = _live_config()['externalRules']
    for constant in (ENGINE_AVG_GPU_UTILIZATION_RULE, ENGINE_TO_API_POD_RATIO_RULE):
        name = constant['name']['as']
        assert [rule for rule in rules if rule['name']['as'] == name] == [constant]
        assert [rule for rule in live if rule['name']['as'] == name] == [constant]


def test_held_back_rules_stay_out_of_both_live_and_prod_render():
    for config in (_values_config(), _live_config()):
        names = {rule['name']['as'] for section in config.values() for rule in section}
        assert names.isdisjoint(HELD_BACK_RULE_NAMES)


@pytest.mark.parametrize('environment', ['dev', 'prod'])
def test_queue_rules_live_under_adapter_rules_and_keep_both_lanes(environment):
    values = yaml.safe_load(
        (CHARTS / f'monitoring/prometheus-adapter/{environment}_omi_prometheus_adapter.yaml').read_text()
    )
    rules = {rule['name']['as']: rule for rule in values['rules']['custom']}
    if environment == 'dev':
        for rule in PARAKEET_QUEUE_RULES:
            assert rules[rule['name']['as']] == rule
    else:
        # Held back for the Listen-only render; re-land with the combined rollout.
        assert all(rule['name']['as'] not in rules for rule in PARAKEET_QUEUE_RULES)
    assert 'parakeet_active_requests_total' in rules
    assert isinstance(values['extraArguments'], list)


@pytest.mark.parametrize(
    'service', ['parakeet', 'backend-listen', 'pusher', 'vad', 'diarizer', 'nllb-translation', 'batch-pipeline-worker']
)
def test_prod_hpa_consumed_metrics_have_adapter_rules(service):
    helm = shutil.which('helm')
    if helm is None:
        pytest.skip('helm is not installed')
    chart = CHARTS / service
    values = chart / f'prod_omi_{service.replace("-", "_")}_values.yaml'
    if service == 'batch-pipeline-worker':
        values = chart / 'prod_omi_batch-pipeline-worker_values.yaml'
    # Retired charts intentionally render no HPA; --show-only errors on empty templates.
    templates = [] if service in {'parakeet', 'vad'} else ['templates/hpa.yaml']
    command = [
        helm,
        'template',
        f'prod-omi-{service}',
        str(chart),
        '--namespace',
        'prod-omi-backend',
        '--values',
        str(values),
        '--set-string',
        'image.tag=contract-test',
    ]
    for template in templates:
        command.extend(['--show-only', template])
    if service == 'batch-pipeline-worker':
        command.extend(['--set-string', 'image.digest=sha256:' + 'b' * 64])
    if service == 'diarizer':
        # SCA-5987 step 2 stops the live T4 with no HPA; its rollback re-renders this HPA, so check that.
        prod = yaml.safe_load(values.read_text())
        assert prod['replicaCount'] == 0 and prod['autoscaling']['enabled'] is False
        command.extend(['--set', 'replicaCount=1,autoscaling.enabled=true'])
    rendered = subprocess.run(command, check=True, capture_output=True, text=True).stdout
    hpas = [obj for obj in yaml.safe_load_all(rendered) if obj and obj['kind'] == 'HorizontalPodAutoscaler']
    if service == 'parakeet':
        assert yaml.safe_load(values.read_text())['fleetRetired'] is True
        assert hpas == []
        return
    if service == 'vad':
        # Retired 2026-11-28 (SCA-5530): maintenance renders no HPA. Rollback re-renders it.
        assert yaml.safe_load(values.read_text())['maintenanceMode'] is True
        assert hpas == []
        return
    assert hpas, f'{service}: no prod HPA rendered'
    rules = yaml.safe_load(ADAPTER.read_text())['rules']
    available = {
        'External': {rule['name']['as'] for rule in rules.get('external', [])},
        'Pods': {rule['name']['as'] for rule in rules.get('custom', [])},
    }
    for hpa in hpas:
        if service == 'batch-pipeline-worker':
            assert hpa['spec']['metrics'][0]['external']['metric']['name'] == FOREGROUND_CLAIMABLE_RULE['name']['as']
        for metric in hpa['spec']['metrics']:
            kind = metric['type']
            if kind in available:
                name = metric[kind.lower()]['metric']['name']
                # Held-back metrics are deployed-HPA references awaiting the
                # combined adapter rollout; anything else must have a rule.
                assert (
                    name in available[kind] or name in HELD_BACK_RULE_NAMES
                ), f'{service}: {kind} metric {name} missing from prod adapter'


def test_cluster_adapter_mirrors_only_the_deployed_parakeet_rules():
    cluster = yaml.safe_load(ADAPTER.read_text())['rules']
    parakeet = yaml.safe_load((CHARTS / 'parakeet/values.yaml').read_text())['prometheus-adapter']['rules']
    live = _live_config()
    for key in ('custom', 'external'):
        live_rules = {rule['name']['as']: rule for rule in live['rules' if key == 'custom' else 'externalRules']}
        indexed = {rule['name']['as']: rule for rule in cluster[key]}
        for rule in parakeet[key]:
            name = rule['name']['as']
            if name in live_rules:
                # The deployed live form wins over the chart's pending revision.
                assert indexed[name] == live_rules[name]
            else:
                assert name not in indexed


def test_batch_pipeline_adapter_adopts_sampler_heartbeat_and_holds_back_seal():
    rules = yaml.safe_load(ADAPTER.read_text())['rules']['external']
    supplied = yaml.safe_load((CHARTS / 'batch-pipeline-worker/prometheus-adapter-rules.yaml').read_text())
    values_index = {rule['name']['as']: rule for rule in rules}
    supplied_index = {rule['name']['as']: rule for rule in supplied['external']}
    live_index = {rule['name']['as']: rule for rule in _live_config()['externalRules']}
    # Preserve age and capacity rules and align the GPU busy rule with the worker chart.
    age = 'omi_batch_pipeline_ready_age_seconds'
    assert values_index[age] == live_index[age] == supplied_index[age]
    admissible = 'omi_batch_pipeline_admissible_ready_units'
    assert values_index[admissible] == supplied_index[admissible]
    assert values_index[admissible]['metricsQuery'] == ADMISSIBLE_QUERY
    assert live_index[admissible]['metricsQuery'] == ADMISSIBLE_QUERY_60
    assert values_index['omi_batch_pipeline_gpu_chain_busy_seconds'] == BATCH_PIPELINE_CHAIN_RULE
    assert live_index['omi_batch_pipeline_gpu_chain_busy_seconds'] == BATCH_PIPELINE_CHAIN_RULE_LIVE
    assert supplied_index['omi_batch_pipeline_gpu_chain_busy_seconds'] == BATCH_PIPELINE_CHAIN_RULE
    assert supplied_index['omi_record_seal_backlog'] == RECORD_SEAL_RULE
    assert 'omi_record_seal_backlog' not in values_index
    chain_query = values_index['omi_batch_pipeline_gpu_chain_busy_seconds']['metricsQuery']
    assert 'stage="worker_flight"' in chain_query and 'rate(' in chain_query and '[10m])' in chain_query
    # Two scrape jobs read every worker pod: one series per pod, or demand doubles.
    assert 'max by (namespace, pod) (' in chain_query
    assert 'sampler_observed_at_seconds{<<.LabelMatchers>>} < 60' in chain_query
    assert 'metrics_refreshed_at_seconds{<<.LabelMatchers>>} < 60' in chain_query
    assert 'or' in chain_query  # old-worker clock remains valid during rollback/mixed fleets
    assert 'or vector(0)' not in chain_query
    # Stage timers export only the stage label; requiring worker_release here
    # (or in the HPA selector) would match zero series and pin the floor.
    assert 'worker_release' not in chain_query
    assert 'worker_release' not in BATCH_PIPELINE_CHAIN_RULE['seriesQuery']
    assert 'and on (namespace, pod)' in chain_query
    capacity_query = supplied_index['omi_batch_pipeline_admissible_ready_units']['metricsQuery']
    assert 'max by (namespace, worker_release, priority)' in capacity_query
    assert 'count by (namespace, worker_release)' in capacity_query and '== 3' in capacity_query
    assert 'capacity_refreshed_at_seconds < 120' in capacity_query
    assert 'or vector(0)' not in capacity_query


def test_diff_targets_the_both_backends_listen_query():
    expected = expected_config(_live_config())
    requests = next(
        rule for rule in expected['externalRules'] if rule['name']['as'] == 'backend_listen_requests_per_pod'
    )
    assert requests['metricsQuery'] == LISTEN_REQUESTS_BOTH_BACKENDS
    assert requests['seriesQuery'] == LISTEN_REQUESTS_SERIES


def test_prod_render_moves_the_serving_all_codes_listen_query_to_both_backends():
    # The SCA-8045 all-codes form serves since 2026-12-15T15:53Z; the SCA-8856 render
    # must pass the gate against that live state.
    live = _live_config()
    requests = next(rule for rule in live['externalRules'] if rule['name']['as'] == 'backend_listen_requests_per_pod')
    requests['metricsQuery'] = LISTEN_REQUESTS_ALL_CODES
    assert normalized_config(_values_config()) == expected_config(live)


def test_listen_requests_rule_never_drops_out_of_discovery():
    # The adapter lists a rule only while its series query matches a series, so a sparse
    # LB series made the HPA metric NotFound; the replica count is always present.
    rule = next(
        rule
        for rule in yaml.safe_load(ADAPTER.read_text())['rules']['external']
        if rule['name']['as'] == 'backend_listen_requests_per_pod'
    )
    assert rule['seriesQuery'] == LISTEN_REQUESTS_SERIES
    assert rule['metricsQuery'] == LISTEN_REQUESTS_BOTH_BACKENDS
    assert rule['metricsQuery'].endswith(' or vector(0)')


def test_diff_rejects_unexpected_live_transition_query():
    live = _live_config()
    rule = next(rule for rule in live['externalRules'] if rule['name']['as'] == 'backend_listen_requests_per_pod')
    rule['metricsQuery'] = 'vector(0)'
    with pytest.raises(ValueError, match='Unexpected live listen requests'):
        expected_config(live)


def test_diff_rejects_an_unreviewed_live_sampler_chain_query():
    live = _live_config()
    chain = next(
        rule for rule in live['externalRules'] if rule['name']['as'] == 'omi_batch_pipeline_gpu_chain_busy_seconds'
    )
    chain['metricsQuery'] = 'vector(0)'
    with pytest.raises(ValueError, match='Unexpected live batch worker GPU busy'):
        expected_config(live)


def test_diff_flags_the_scoped_parakeet_gpu_form_as_an_unapproved_render_change():
    live = _live_config()
    gpu = next(rule for rule in live['externalRules'] if rule['name']['as'] == 'parakeet_gpu_utilization')
    assert gpu['seriesQuery'] == 'DCGM_FI_DEV_GPU_UTIL{namespace!=""}'
    rendered = copy.deepcopy(live)
    rendered_gpu = next(rule for rule in rendered['externalRules'] if rule['name']['as'] == 'parakeet_gpu_utilization')
    rendered_gpu['seriesQuery'] = 'DCGM_FI_DEV_GPU_UTIL{container="parakeet",namespace!=""}'
    rendered_gpu['metricsQuery'] = (
        'avg(avg_over_time(DCGM_FI_DEV_GPU_UTIL{container="parakeet",<<.LabelMatchers>>}[1m]))'
    )
    assert normalized_config(rendered) != expected_config(live)


def _hpa_contract_sources():
    sources = [ADAPTER, *CHARTS.glob('*/prod*values.yaml'), *CHARTS.glob('*/templates/hpa.yaml')]
    owned = {
        'parakeet',
        'backend-listen',
        'pusher',
        'vad',
        'diarizer',
        'nllb-translation',
        'monitoring',
        'batch-pipeline-worker',
    }
    return sorted(
        source.relative_to(CHARTS.parents[1]).as_posix()
        for source in sources
        if source.relative_to(CHARTS).parts[0] in owned
    )


@pytest.fixture(scope='module')
def discoverable_backend_tests():
    return selector.discover_all_tests()


@pytest.mark.parametrize('path', _hpa_contract_sources())
def test_hpa_and_adapter_changes_select_this_contract(path, discoverable_backend_tests):
    selected, _ = selector.tests_for_changed_paths([path], discoverable_backend_tests)
    assert 'tests/unit/test_monitoring_adapter_hpa_contract.py' in selected


def _comparison_inputs():
    live = _live_config()
    config = expected_config(live)
    deployment = {'kind': 'Deployment', 'spec': {'template': {'spec': {'containers': [{'args': ['--config=x']}]}}}}
    api: dict[str, Any] = {
        'kind': 'APIService',
        'metadata': {
            'name': 'v1beta1.external.metrics.k8s.io',
            'labels': {'app.kubernetes.io/managed-by': 'Helm'},
            'annotations': {
                'meta.helm.sh/release-name': 'prod-omi-prometheus-adapter',
                'meta.helm.sh/release-namespace': 'prod-omi-monitoring',
            },
        },
        'spec': {'service': {'name': 'adapter'}},
    }
    custom_api = copy.deepcopy(api)
    custom_api['metadata']['name'] = 'v1beta1.custom.metrics.k8s.io'
    rendered: list[dict[str, Any]] = [
        {'kind': 'ConfigMap', 'data': {'config.yaml': yaml.safe_dump(config)}},
        deployment,
        api,
        custom_api,
    ]
    live_apis = copy.deepcopy([api, custom_api])
    for live_api in live_apis:
        live_api['spec']['service']['port'] = 443
    return rendered, {'data': {'config.yaml': yaml.safe_dump(live)}}, deployment, {'items': live_apis}


def test_diff_allows_only_listen_shadow_and_api_port_default():
    assert compare(*_comparison_inputs())[1] == []


def test_diff_tolerates_the_landed_canary_transition():
    rendered, cm, deployment, apis = _comparison_inputs()
    live = yaml.safe_load(cm['data']['config.yaml'])
    ws = next(
        rule for rule in live['externalRules'] if rule['name']['as'] == 'backend_listen_active_ws_connections_per_pod'
    )
    ws['seriesQuery'] = LISTEN_WS_QUERIES['seriesQuery'][0]
    ws['metricsQuery'] = LISTEN_WS_QUERIES['metricsQuery'][0]
    cm['data']['config.yaml'] = yaml.safe_dump(live)
    assert compare(rendered, cm, deployment, apis)[1] == []


def test_diff_accepts_reconciled_live_and_rule_reordering():
    rendered, live, deployment, apiservices = _comparison_inputs()
    live['data']['config.yaml'] = rendered[0]['data']['config.yaml']
    config = yaml.safe_load(rendered[0]['data']['config.yaml'])
    config['rules'].reverse()
    config['externalRules'].reverse()
    rendered[0]['data']['config.yaml'] = yaml.safe_dump(config)
    assert compare(rendered, live, deployment, apiservices)[1] == []


def test_rollback_manifest_must_preserve_exact_live_rules():
    rendered, live, deployment, apiservices = _comparison_inputs()
    assert compare(rendered, live, deployment, apiservices, allow_reviewed_changes=False)[1]
    rendered[0]['data']['config.yaml'] = live['data']['config.yaml']
    assert compare(rendered, live, deployment, apiservices, allow_reviewed_changes=False)[1] == []


def test_diff_rejects_api_service_without_release_ownership():
    rendered, live, deployment, apiservices = _comparison_inputs()
    apiservices['items'][0]['metadata'] = {'name': 'external'}
    assert any('Helm ownership' in error for error in compare(rendered, live, deployment, apiservices)[1])


@pytest.mark.parametrize('drift', ['missing-rule', 'extra-rule', 'query', 'args', 'apiservice'])
def test_diff_rejects_unreviewed_changes(drift):
    rendered, live, deployment, apiservices = _comparison_inputs()
    rendered = copy.deepcopy(rendered)
    config = yaml.safe_load(rendered[0]['data']['config.yaml'])
    if drift == 'missing-rule':
        config['rules'].pop()
    elif drift == 'extra-rule':
        config['rules'].append({'name': {'as': 'unreviewed'}})
    elif drift == 'query':
        config['externalRules'][1]['metricsQuery'] = 'vector(0)'
    elif drift == 'args':
        rendered[1]['spec']['template']['spec']['containers'][0]['args'].append('--unreviewed')
    else:
        rendered[2]['spec']['service']['name'] = 'different-adapter'
    rendered[0]['data']['config.yaml'] = yaml.safe_dump(config)
    assert compare(rendered, live, deployment, apiservices)[1]


def test_diff_rejects_unexpected_live_listen_query():
    with pytest.raises(ValueError, match='Unexpected live listen'):
        expected_config(
            {
                'externalRules': [
                    {'name': {'as': 'backend_listen_active_ws_connections_per_pod'}, 'seriesQuery': 'unreviewed'}
                ]
            }
        )


@pytest.mark.parametrize('missing', sorted(API_SERVICES))
def test_rollback_requires_both_api_service_specs(missing):
    rendered, live, deployment, apiservices = _comparison_inputs()
    rendered[0]['data']['config.yaml'] = live['data']['config.yaml']
    rendered = [obj for obj in rendered if obj.get('metadata', {}).get('name') != missing]
    assert any(
        'APIService specs' in error
        for error in compare(rendered, live, deployment, apiservices, allow_reviewed_changes=False)[1]
    )


def test_rollback_review_before_live_ownership_adoption():
    rendered, live, deployment, apiservices = _comparison_inputs()
    rendered[0]['data']['config.yaml'] = live['data']['config.yaml']
    apiservices['items'][1]['metadata'].pop('annotations')
    assert compare(rendered, live, deployment, apiservices, allow_reviewed_changes=False)[1] == []


def _live_hpa(namespace, name, *metrics):
    return {
        'metadata': {'namespace': namespace, 'name': name},
        'spec': {'metrics': list(metrics)},
    }


def _external_hpa_metric(name):
    return {'type': 'External', 'external': {'metric': {'name': name}}}


def _pods_hpa_metric(name):
    return {'type': 'Pods', 'pods': {'metric': {'name': name}}}


def _rollback_target_without(*dropped):
    rendered, live, deployment, apiservices = _comparison_inputs()
    target = copy.deepcopy(rendered)
    config = yaml.safe_load(target[0]['data']['config.yaml'])
    config['externalRules'] = [rule for rule in config['externalRules'] if rule['name']['as'] not in dropped]
    config['rules'] = [rule for rule in config['rules'] if rule['name']['as'] not in dropped]
    target[0]['data']['config.yaml'] = yaml.safe_dump(config)
    return target, live, deployment, apiservices


def test_rollback_may_drop_a_reviewed_addition_no_live_hpa_consumes():
    # The claimable shadow rule is a reviewed removable addition: dropping it is
    # fine while no live HPA reads it.
    target, live, deployment, apiservices = _rollback_target_without(CLAIMABLE_RULE['name']['as'])
    hpas = {
        'items': [
            _live_hpa(
                'prod-omi-backend',
                'prod-omi-backend-listen',
                _external_hpa_metric('backend_listen_requests_per_pod'),
            )
        ]
    }
    assert rollback_errors(target, live, deployment, apiservices, hpas) == []


def test_rollback_refuses_a_target_dropping_a_consumed_removable_rule():
    # F1 trigger: a rollback target whose manifest lacks a rule a live HPA reads
    # must not pass the gate, removable or not.
    target, live, deployment, apiservices = _rollback_target_without(CLAIMABLE_RULE['name']['as'])
    # The post-upgrade live ConfigMap serves the shadow claimable rule.
    config = yaml.safe_load(live['data']['config.yaml'])
    config['externalRules'].append(copy.deepcopy(CLAIMABLE_RULE))
    live['data']['config.yaml'] = yaml.safe_dump(config)
    hpas = {
        'items': [
            _live_hpa(
                'prod-omi-backend',
                'prod-omi-batch-pipeline',
                _external_hpa_metric(CLAIMABLE_RULE['name']['as']),
            )
        ]
    }
    errors = rollback_errors(target, live, deployment, apiservices, hpas)
    assert any('live HPAs consume' in error and CLAIMABLE_RULE['name']['as'] in error for error in errors)


def test_rollback_ignores_a_consumed_rule_the_live_adapter_never_served():
    # Live HPAs may reference a reviewed held-back rule before the combined
    # rollout serves it; it cannot gate a rollback on either side.
    rendered, live, deployment, apiservices = _comparison_inputs()
    target = copy.deepcopy(rendered)
    target[0]['data']['config.yaml'] = live['data']['config.yaml']
    hpas = {
        'items': [
            _live_hpa(
                'prod-omi-backend',
                'record-seal-worker',
                _external_hpa_metric('omi_record_seal_backlog'),
            )
        ]
    }
    assert 'omi_record_seal_backlog' in HELD_BACK_RULE_NAMES
    assert rollback_errors(target, live, deployment, apiservices, hpas) == []


def test_rollback_refuses_a_target_dropping_a_consumed_pods_metric():
    _, live, _, _ = _comparison_inputs()
    consumed = next(rule['name']['as'] for rule in yaml.safe_load(live['data']['config.yaml'])['rules'])
    target, live, deployment, apiservices = _rollback_target_without(consumed)
    hpas = {'items': [_live_hpa('prod-omi-backend', 'hpa', _pods_hpa_metric(consumed))]}
    assert any(consumed in error for error in rollback_errors(target, live, deployment, apiservices, hpas))


def test_hpa_consumed_names_and_read_paths_cover_external_and_pods_metrics():
    hpas = {
        'items': [
            _live_hpa(
                'prod-omi-backend',
                'prod-omi-diarizer',
                _external_hpa_metric('diarizer_request_latency_p99'),
                _pods_hpa_metric('omi_diarization_v2_queue_depth'),
                _external_hpa_metric('omi_record_seal_backlog'),
                {'type': 'Resource', 'resource': {'name': 'cpu'}},
            ),
            _live_hpa(
                'prod-omi-backend',
                'prod-omi-backend-listen',
                _external_hpa_metric('backend_listen_requests_per_pod'),
            ),
        ]
    }
    assert hpa_adapter_metric_names(hpas) == {
        'diarizer_request_latency_p99',
        'omi_diarization_v2_queue_depth',
        'omi_record_seal_backlog',
        'backend_listen_requests_per_pod',
    }
    served = {
        'diarizer_request_latency_p99',
        'omi_diarization_v2_queue_depth',
        'backend_listen_requests_per_pod',
    }
    # The held-back reference produces no read path; only served names poll.
    assert hpa_metric_read_paths(hpas, served) == [
        '/apis/custom.metrics.k8s.io/v1beta1/namespaces/prod-omi-backend/pods/*/omi_diarization_v2_queue_depth',
        '/apis/external.metrics.k8s.io/v1beta1/namespaces/prod-omi-backend/backend_listen_requests_per_pod',
        '/apis/external.metrics.k8s.io/v1beta1/namespaces/prod-omi-backend/diarizer_request_latency_p99',
    ]


def test_claimable_adapter_requires_complete_same_scrape_before_deduplication():
    supplied = yaml.safe_load((CHARTS / 'batch-pipeline-worker/prometheus-adapter-rules.yaml').read_text())
    for rules in (supplied['external'], _values_config()['externalRules']):
        assert [rule for rule in rules if rule['name']['as'] == CLAIMABLE_RULE['name']['as']] == [CLAIMABLE_RULE]
        admissible = next(r for r in rules if r['name']['as'] == 'omi_batch_pipeline_admissible_ready_units')
        assert CLAIMABLE_RULE['seriesQuery'] == admissible['seriesQuery']
        assert CLAIMABLE_RULE['name']['matches'] == admissible['name']['matches']
    query = CLAIMABLE_RULE['metricsQuery']
    branches = query.split('\nor\n')
    assert len(branches) == 2
    primary, fallback = branches
    assert 'max by (namespace, worker_release)' in primary
    assert 'omi_batch_pipeline_claimable_ready_units' in primary
    assert 'omi_batch_pipeline_admissible_ready_units' not in primary
    assert 'sum without (priority)' in primary and 'count without (priority)' in primary and '== 3' in primary
    assert primary.count('priority=~"fresh|recent|deep"') == 2
    from utils.batch_pipeline import claimable_ready

    assert f'claimable_refreshed_at_seconds{{<<.LabelMatchers>>}} < {claimable_ready.CAPACITY_TTL}' in primary
    assert f'claimable_census_at_seconds{{<<.LabelMatchers>>}} < {claimable_ready.CENSUS_TTL}' in primary
    assert 'omi_batch_pipeline_admissible_ready_units' in fallback
    assert 'omi_batch_pipeline_claimable_ready_units' not in fallback
    assert 'capacity_refreshed_at_seconds{<<.LabelMatchers>>} < 120' in fallback
    assert 'and on (namespace, worker_release)' in fallback and '== 3' in fallback
    assert fallback.count('priority=~"fresh|recent|deep"') == 2
    assert 'vector(0)' not in query


def test_foreground_claimable_rule_is_the_claimable_rule_without_deep():
    """SCA-5987: one pinned rule in both sources. Its Python part is the claimable rule except
    that FRESH and RECENT are summed and required; DEEP is never read."""
    supplied = yaml.safe_load((CHARTS / 'batch-pipeline-worker/prometheus-adapter-rules.yaml').read_text())
    name = FOREGROUND_CLAIMABLE_RULE['name']['as']
    for rules in (supplied['external'], _values_config()['externalRules']):
        assert [rule for rule in rules if rule['name']['as'] == name] == [FOREGROUND_CLAIMABLE_RULE]
    assert FOREGROUND_CLAIMABLE_RULE_PYTHON['seriesQuery'] == CLAIMABLE_RULE['seriesQuery']
    query = FOREGROUND_CLAIMABLE_RULE_PYTHON['metricsQuery']
    assert ''.join(query.split()) in ''.join(FOREGROUND_CLAIMABLE_RULE['metricsQuery'].split())
    assert 'vector(' not in FOREGROUND_CLAIMABLE_RULE['metricsQuery']
    assert 'deep' not in query and '== 3' not in query
    assert query.count('priority=~"fresh|recent",') == 4 and query.count('== 2') == 2
    reverted = query.replace('priority=~"fresh|recent",', 'priority=~"fresh|recent|deep",').replace('== 2', '== 3')
    assert reverted == CLAIMABLE_RULE['metricsQuery']


def test_foreground_claimable_promql_ignores_deep(tmp_path):
    promtool = os.environ.get('PROMTOOL_BIN') or shutil.which('promtool')
    if not promtool:
        pytest.skip('local PromQL execution requires promtool')
    scope = 'namespace="prod",worker_release="batch"'
    expr = FOREGROUND_CLAIMABLE_RULE['metricsQuery'].replace('<<.LabelMatchers>>', scope)
    labels = f'{scope},pod="one",job="a",worker_process="0"'

    def series(name, value, extra=''):
        return {'series': f'omi_batch_pipeline_{name}{{{labels}{extra}}}', 'values': f'_ _ _ _ _ _ _ _ _ _ {value}'}

    def rows(claimable=(3, 193, 1_020), admissible=(3, 19_937, 15_184), census=300):
        out = [series('capacity_refreshed_at_seconds', 550), series('claimable_refreshed_at_seconds', 540)]
        if census is not None:
            out.append(series('claimable_census_at_seconds', census))
        for prefix, values in (('claimable_ready_units', claimable), ('admissible_ready_units', admissible)):
            out += [
                series(prefix, value, f',priority="{priority}"')
                for priority, value in zip(('fresh', 'recent', 'deep'), values)
                if value is not None
            ]
        return out

    def case(input_series, expected=None):
        samples = [] if expected is None else [{'labels': '{namespace="prod"}', 'value': expected}]
        return {
            'interval': '1m',
            'input_series': input_series,
            'promql_expr_test': [{'expr': expr, 'eval_time': '10m', 'exp_samples': samples}],
        }

    cases = [
        case(rows(), 196),  # a capped DEEP census adds nothing
        case(rows(claimable=(0, 0, 1_024)), 0),  # a fresh foreground zero wins over admissible
        case(rows(claimable=(3, 193, None)), 196),  # DEEP is not required either
        case(rows(census=120), 19_940),  # stale census: foreground admissible fallback only
        case(rows(claimable=(3, None, 4), admissible=(3, None, 4))),  # RECENT missing: unavailable
    ]
    fixture = tmp_path / 'foreground.yaml'
    fixture.write_text(yaml.safe_dump({'tests': cases}))
    subprocess.run([promtool, 'test', 'rules', str(fixture)], check=True)


def _promtool_cases(tmp_path, cases):
    promtool = os.environ.get('PROMTOOL_BIN') or shutil.which('promtool')
    if not promtool:
        pytest.skip('local PromQL execution requires promtool')
    tests = [
        {
            'interval': '1m',
            'name': name,
            'input_series': [{'series': key, 'values': values} for key, values in series.items()],
            'promql_expr_test': [
                {
                    'expr': expr,
                    'eval_time': '10m',
                    'exp_samples': [] if value is None else [{'labels': '{namespace="prod"}', 'value': value}],
                }
            ],
        }
        for name, expr, series, value in cases
    ]
    fixture = tmp_path / 'cases.yaml'
    fixture.write_text(yaml.safe_dump({'tests': tests}))
    subprocess.run([promtool, 'test', 'rules', str(fixture)], check=True)


WORKER_POD = {'up{namespace="prod",pod="one",job="batch-pipeline-worker-metrics"}': '1x10'}


def _python_scheduler(fresh=3, recent=193, refreshed='0+60x10'):
    labels = 'namespace="prod",worker_release="batch",pod="one",job="batch-pipeline-worker-metrics"'
    series = {'sampler_observed_at_seconds': '0+60x10'}
    for clock in ('capacity_refreshed_at', 'claimable_refreshed_at', 'claimable_census_at'):
        series[f'{clock}_seconds'] = refreshed
    rows = {f'omi_batch_pipeline_{name}{{{labels}}}': values for name, values in series.items()}
    for prefix in ('claimable', 'admissible'):
        for priority, value in (('fresh', fresh), ('recent', recent), ('deep', 5_000)):
            rows[f'omi_batch_pipeline_{prefix}_ready_units{{{labels},priority="{priority}"}}'] = f'{value}x10'
    return rows


def _go_backlog(value=400, values=None):
    # Every workerd pod reports the same fleet-wide count.
    return {
        f'omi_go_batch_route_foreground_runnable{{namespace="prod",pod="{pod}",job="workerd-metrics",route="{route}"}}': (
            values or f'{value if route == "gpu" else 9_000}x10'
        )
        for pod in ('go-a', 'go-b')
        for route in ('gpu', 'modulate')
    }


def _query(rule, scope='namespace="prod"'):
    return rule['metricsQuery'].replace('<<.LabelMatchers>>', scope)


def test_backlog_promql_counts_both_engines_and_never_turns_missing_data_into_zero(tmp_path):
    expr = _query(FOREGROUND_CLAIMABLE_RULE)
    live_selector = _query(FOREGROUND_CLAIMABLE_RULE, 'worker_release="batch",namespace="prod"')
    python, go = {**WORKER_POD, **_python_scheduler()}, _go_backlog()
    stale = {**WORKER_POD, **_python_scheduler(refreshed='0x10')}
    down = {key: '0x10' for key in WORKER_POD}
    _promtool_cases(
        tmp_path,
        [
            ('both engines', expr, {**python, **go}, 596),
            ('Go absent: the Python backlog, as before', expr, python, 196),
            ('scheduler off: Go alone', expr, {**WORKER_POD, **go}, 400),
            ('scheduler off, Go idle: a measured zero', expr, {**WORKER_POD, **_go_backlog(0)}, 0),
            ('scheduler on but its sample is stale: hold', expr, {**stale, **go}, None),
            ('scheduler off, Go lost: hold', expr, WORKER_POD, None),
            (
                'scheduler off, Go scrape stopped 3 m ago: hold',
                expr,
                {**WORKER_POD, **_go_backlog(values='400x7')},
                None,
            ),
            ('no worker scrape proves the mode: hold', expr, {**down, **go}, None),
            ('the HPA selector before this change: Python alone', live_selector, {**python, **go}, 196),
        ],
    )


def test_floor_promql_survives_the_python_scheduler(tmp_path):
    expr = _query(SCHEDULED_FLOOR_RULE)
    live_selector = _query(SCHEDULED_FLOOR_RULE, 'worker_release="batch",namespace="prod"')
    python = {**WORKER_POD, **_python_scheduler()}
    # promtool time 0 is Thursday 00:00Z, inside the weekday window.
    _promtool_cases(
        tmp_path,
        [
            ('both', expr, {**python, **_go_backlog()}, SCHEDULED_FLOOR_PEAK),
            ('Go absent', expr, python, SCHEDULED_FLOOR_PEAK),
            ('scheduler off', expr, {**WORKER_POD, **_go_backlog()}, SCHEDULED_FLOOR_PEAK),
            ('no worker scraped: hold', expr, _go_backlog(), None),
            ('the HPA selector before this change', live_selector, python, SCHEDULED_FLOOR_PEAK),
        ],
    )


def test_go_backlog_reaches_the_adapter_prometheus():
    """The adapter reads in-cluster Prometheus, which scrapes workerd for this gauge only."""
    values = yaml.safe_load((CHARTS / 'monitoring/kube-prometheus-stack/prod_omi_monitoring_values.yaml').read_text())
    jobs = {job['job_name']: job for job in values['prometheus']['prometheusSpec']['additionalScrapeConfigs']}
    job = jobs['workerd-metrics']
    keeps = {rule['source_labels'][0]: rule['regex'] for rule in job['relabel_configs'] if rule.get('action') == 'keep'}
    assert keeps == {
        '__meta_kubernetes_pod_label_app_kubernetes_io_name': 'workerd',
        '__meta_kubernetes_pod_container_port_name': 'metrics',
        '__meta_kubernetes_pod_phase': 'Running',
    }
    assert {'namespace', 'pod'} <= {rule.get('target_label') for rule in job['relabel_configs']}
    (kept,) = job['metric_relabel_configs']
    assert kept == {
        'source_labels': ['__name__'],
        'regex': 'omi_go_batch_route_foreground_runnable',
        'action': 'keep',
    }
    assert kept['regex'] in FOREGROUND_CLAIMABLE_RULE['metricsQuery']
    collector = (CHARTS.parents[1] / 'backend-go/cmd/workerd/session_routes.go').read_text()
    assert '"omi_go_batch_route_"+name' in collector and 'desc("foreground_runnable"' in collector
    workerd = yaml.safe_load((CHARTS.parents[1] / 'backend-go/deploy/workerd/values-prod.yaml').read_text())
    assert workerd['intake']['routeMetrics'] == 'true'


def test_upgrade_accepts_the_python_only_backlog_and_census_floor_as_live():
    live = _live_config()
    live['externalRules'] += [
        copy.deepcopy(FOREGROUND_CLAIMABLE_RULE_PYTHON),
        copy.deepcopy(SCHEDULED_FLOOR_RULE_CENSUS),
    ]
    assert normalized_config(_values_config()) == expected_config(live)


def test_foreground_claimable_upgrade_rejects_drift_and_rollback_keeps_consumed_rule():
    live = _live_config()
    live['externalRules'].append({**copy.deepcopy(FOREGROUND_CLAIMABLE_RULE), 'metricsQuery': 'vector(0)'})
    with pytest.raises(ValueError, match='foreground claimable'):
        expected_config(live)
    target, live, deployment, apiservices = _rollback_target_without(FOREGROUND_CLAIMABLE_RULE['name']['as'])
    assert rollback_errors(target, live, deployment, apiservices, {'items': []}) == []
    config = yaml.safe_load(live['data']['config.yaml'])
    config['externalRules'].append(copy.deepcopy(FOREGROUND_CLAIMABLE_RULE))
    live['data']['config.yaml'] = yaml.safe_dump(config)
    hpas = {'items': [_live_hpa('prod', 'batch', _external_hpa_metric(FOREGROUND_CLAIMABLE_RULE['name']['as']))]}
    errors = rollback_errors(target, live, deployment, apiservices, hpas)
    assert any('live HPAs consume' in error for error in errors)


@pytest.mark.parametrize('existing', [None, CLAIMABLE_RULE_LIVE, CLAIMABLE_RULE_60, CLAIMABLE_RULE])
def test_claimable_upgrade_accepts_only_reviewed_rules(existing):
    live = _live_config()
    if existing is not None:
        live['externalRules'].append(copy.deepcopy(existing))
    assert expected_config(live) == normalized_config(_values_config())


def test_claimable_rollback_requires_hpa_switch_before_downgrade():
    target, live, deployment, apiservices = _comparison_inputs()
    live['data']['config.yaml'] = target[0]['data']['config.yaml']
    config = yaml.safe_load(live['data']['config.yaml'])
    config['externalRules'][config['externalRules'].index(CLAIMABLE_RULE)] = CLAIMABLE_RULE_LIVE
    target[0]['data']['config.yaml'] = yaml.safe_dump(config)
    hpas_claimable = {'items': [_live_hpa('prod', 'batch', _external_hpa_metric(CLAIMABLE_RULE['name']['as']))]}
    errors = rollback_errors(target, live, deployment, apiservices, hpas_claimable)
    assert len(errors) == 1 and 'downgrades' in errors[0] and 'HOLD' in errors[0]
    hpas_admissible = {
        'items': [_live_hpa('prod', 'batch', _external_hpa_metric('omi_batch_pipeline_admissible_ready_units'))]
    }
    assert rollback_errors(target, live, deployment, apiservices, hpas_admissible) == []


def test_claimable_upgrade_rejects_drift():
    live = _live_config()
    live['externalRules'].append(copy.deepcopy(CLAIMABLE_RULE_LIVE))
    live['externalRules'][-1]['metricsQuery'] = 'vector(0)'
    with pytest.raises(ValueError, match='claimable'):
        expected_config(live)


def test_claimable_promql_deduplicates_and_rejects_incomplete_or_stale_sources(tmp_path):
    promtool = os.environ.get('PROMTOOL_BIN') or shutil.which('promtool')
    if not promtool:
        pytest.skip('local PromQL execution requires promtool')
    scope = 'namespace="prod",worker_release="batch"'
    expr = CLAIMABLE_RULE['metricsQuery'].replace('<<.LabelMatchers>>', scope)

    def source(job, priorities=(3, 193, 4), refreshed: int | None = 540, census: int | None = 300):
        labels = f'{scope},pod="one",job="{job}",worker_process="0"'
        rows = [
            (f'ready_units{{{labels},priority="{priority}"}}', value)
            for priority, value in zip(('fresh', 'recent', 'deep'), priorities)
        ]
        rows.extend([(f'refreshed_at_seconds{{{labels}}}', refreshed), (f'census_at_seconds{{{labels}}}', census)])
        return [
            {'series': 'omi_batch_pipeline_claimable_' + metric, 'values': f'_ _ _ _ _ _ _ _ _ _ {value}'}
            for metric, value in rows
            if value is not None
        ]

    def capacity(job, priorities=(), refreshed=550):
        labels = f'{scope},pod="one",job="{job}",worker_process="0"'
        rows = [(f'capacity_refreshed_at_seconds{{{labels}}}', refreshed)]
        rows.extend(
            (f'admissible_ready_units{{{labels},priority="{priority}"}}', value)
            for priority, value in zip(('fresh', 'recent', 'deep'), priorities)
        )
        return [
            {'series': 'omi_batch_pipeline_' + metric, 'values': f'_ _ _ _ _ _ _ _ _ _ {value}'}
            for metric, value in rows
        ]

    def case(rows, expected=None):
        samples = [] if expected is None else [{'labels': '{' + scope + '}', 'value': expected}]
        return {
            'interval': '1m',
            'input_series': rows,
            'promql_expr_test': [{'expr': expr, 'eval_time': '10m', 'exp_samples': samples}],
        }

    surge = capacity('a', (3, 53370, 4))
    cases = [
        case(
            source('a')
            + source('b')
            + source('old', (500, 500, 500), census=120)
            + surge
            + capacity('b')
            + capacity('old'),
            200,
        ),
        case(source('a', (0, 0, 0)) + surge, 0),
        case(surge + capacity('b', (3, 53370, 4)), 53377),
        case(source('a', (3, 193)) + source('b', (None, None, 4)) + surge + capacity('b'), 53377),
        case(source('a', refreshed=420) + surge, 53377),
        case(source('a', refreshed=601) + surge, 53377),
        case(source('a', census=601) + surge, 53377),
        case(source('a', census=120) + surge, 53377),
        case(source('a', census=None) + source('b', refreshed=None) + surge + capacity('b'), 53377),
        case(source('a') + capacity('a', (3, 193, 4), refreshed=480)),
        case(source('a') + capacity('b', (3, 193))),
        case([]),
    ]
    fixture = tmp_path / 'claimable.yaml'
    fixture.write_text(yaml.safe_dump({'tests': cases}))
    subprocess.run([promtool, 'test', 'rules', str(fixture)], check=True)


GPU_STAGE = BATCH_PIPELINE_GPU_STAGE_RULE['name']['as']


def test_gpu_stage_rule_is_a_pinned_addition_in_both_adapter_sources():
    supplied = yaml.safe_load((CHARTS / 'batch-pipeline-worker/prometheus-adapter-rules.yaml').read_text())
    for rules in (supplied['external'], _values_config()['externalRules']):
        assert [rule for rule in rules if rule['name']['as'] == GPU_STAGE] == [BATCH_PIPELINE_GPU_STAGE_RULE]
    live = _live_config()
    assert GPU_STAGE not in {rule['name']['as'] for rule in live['externalRules']}
    # Already served verbatim (after the adapter upgrade) is also accepted.
    live['externalRules'].append(copy.deepcopy(BATCH_PIPELINE_GPU_STAGE_RULE))
    assert expected_config(live) == normalized_config(_values_config())
    live['externalRules'][-1]['metricsQuery'] = BATCH_PIPELINE_CHAIN_RULE['metricsQuery']
    with pytest.raises(ValueError, match='GPU stage'):
        expected_config(live)


def test_gpu_stage_rule_keeps_deep_exclusion_lock_backstop_and_fails_to_max():
    rule = BATCH_PIPELINE_GPU_STAGE_RULE
    query = rule['metricsQuery']
    # Discovered on the same always-present series as the worker_flight rule.
    assert rule['seriesQuery'] == BATCH_PIPELINE_CHAIN_RULE['seriesQuery']
    sized, fallback = query.split('\nor\ncount by (namespace) (')
    leaf = 'stage=~"vad|asr|diarize"'
    # Leaf time is split per process by the non-deep share of flight time.
    leaf_series = f'omi_batch_pipeline_stage_seconds_sum{{<<.LabelMatchers>>,{leaf}}}'
    assert f'sum without (stage) ((rate({leaf_series}[10m]) and (time() - timestamp({leaf_series}) < 60)))' in sized
    assert 'stage=~"worker_flight|worker_flight_deep"}) < 60))), 1e-9)' in sized
    # A reachable scrape without the counters keeps up == 1 while the 10m window
    # still holds old samples: every rate needs a current sample of its own series.
    rates = re.findall(r'rate\((omi_batch_pipeline_stage_seconds_sum\{[^}]*\})\[10m\]\)', query)
    assert len(rates) == 8
    for series in rates:
        assert f'(rate({series}[10m]) and (time() - timestamp({series}) < 60))' in query
    # The lock backstop: a pod whose lock is held at the measured queueing
    # occupancy (HOT_CHAIN_PER_WORKER 0.85, retune replay) reads the HPA target.
    target = float(
        yaml.safe_load((CHARTS / 'batch-pipeline-worker/values.yaml').read_text())['autoscaling'][
            'targetChainBusyPerWorker'
        ]
    )
    assert GPU_STAGE_LOCK_BACKSTOP == round(target / 0.85, 2)
    assert sized.count(f'{GPU_STAGE_LOCK_BACKSTOP} * sum without (stage)') == 2
    # QueueMetrics disappears on Go-only workers. Use the pod scrape on both paths.
    assert 'sampler_observed_at_seconds' not in query and 'metrics_refreshed_at_seconds' not in query
    up = 'up{<<.LabelMatchers>>,job="batch-pipeline-worker-metrics"}'
    for clause in ('max by (namespace, pod) (', f'{up} == 1', f'time() - timestamp({up}) < 60'):
        assert clause in sized and clause in fallback
    assert f'>= {GPU_STAGE_FAIL_TO_MAX_SHARE} * sum by (namespace)' in sized
    # Fail to max: one saturated chain (1.0 s/s) per fresh pod, never zero.
    assert 'rate(' in fallback and 'stage="worker_flight"' in fallback
    for text in (sized, fallback):
        assert 'worker_release' not in text and 'vector(' not in text


def test_rollback_may_drop_the_gpu_stage_rule_only_while_no_live_hpa_reads_it():
    assert GPU_STAGE in ROLLBACK_REMOVABLE_RULES
    target, live, deployment, apiservices = _rollback_target_without(GPU_STAGE)
    config = yaml.safe_load(live['data']['config.yaml'])
    config['externalRules'].append(copy.deepcopy(BATCH_PIPELINE_GPU_STAGE_RULE))
    live['data']['config.yaml'] = yaml.safe_dump(config)
    chain = {
        'items': [
            _live_hpa('prod-omi-backend', 'batch', _external_hpa_metric('omi_batch_pipeline_gpu_chain_busy_seconds'))
        ]
    }
    assert rollback_errors(target, live, deployment, apiservices, chain) == []
    # Flip the HPA (useGpuStageBusy=false) before dropping the rule it reads.
    stage = {'items': [_live_hpa('prod-omi-backend', 'batch', _external_hpa_metric(GPU_STAGE))]}
    errors = rollback_errors(target, live, deployment, apiservices, stage)
    assert any('live HPAs consume' in error and GPU_STAGE in error for error in errors)


def test_scheduled_floor_rule_is_pinned_in_both_sources():
    """SCA-5987: one pinned rule in both sources, anchored on scraped workers so an
    unobserved fleet reads unavailable (the HPA then holds), never zero."""
    supplied = yaml.safe_load((CHARTS / 'batch-pipeline-worker/prometheus-adapter-rules.yaml').read_text())
    name = SCHEDULED_FLOOR_RULE['name']['as']
    for rules in (supplied['external'], _values_config()['externalRules']):
        assert [rule for rule in rules if rule['name']['as'] == name] == [SCHEDULED_FLOOR_RULE]
    query = SCHEDULED_FLOOR_RULE['metricsQuery']
    assert query.startswith('(\n  max by (namespace) (0 * up{') and 'vector(' not in query
    assert (SCHEDULED_FLOOR_OFF_PEAK, SCHEDULED_FLOOR_PEAK) == (6, 10)


def test_scheduled_floor_promql_follows_the_weekday_window(tmp_path):
    promtool = os.environ.get('PROMTOOL_BIN') or shutil.which('promtool')
    if not promtool:
        pytest.skip('local PromQL execution requires promtool')
    scope = 'namespace="prod",worker_release="batch"'
    expr = SCHEDULED_FLOOR_RULE['metricsQuery'].replace('<<.LabelMatchers>>', scope)
    anchor = f'omi_batch_pipeline_claimable_refreshed_at_seconds{{{scope},pod="one"}}'
    # promtool time 0 is Thursday 1970-01-01 00:00Z; the anchor is sampled every 5 m for 8 days.
    expected = {
        '0h': SCHEDULED_FLOOR_PEAK,  # Thu 00:00Z = Wed 19:00 EST
        '3h59m': SCHEDULED_FLOOR_PEAK,
        '4h': SCHEDULED_FLOOR_OFF_PEAK,  # Wed 23:00 EST
        '7h59m': SCHEDULED_FLOOR_OFF_PEAK,
        '8h': SCHEDULED_FLOOR_PEAK,  # Thu 03:00 EST
        '51h': SCHEDULED_FLOOR_PEAK,  # Sat 03:00Z = Fri 22:00 EST
        '52h': SCHEDULED_FLOOR_OFF_PEAK,  # Sat 04:00Z
        '60h': SCHEDULED_FLOOR_OFF_PEAK,  # Sat 12:00Z
        '84h': SCHEDULED_FLOOR_OFF_PEAK,  # Sun 12:00Z
        '99h': SCHEDULED_FLOOR_OFF_PEAK,  # Mon 03:00Z = Sun 22:00 EST
        '104h': SCHEDULED_FLOOR_PEAK,  # Mon 08:00Z = Mon 03:00 EST
    }
    tests = [
        {
            'interval': '5m',
            'input_series': [{'series': anchor, 'values': '1+0x2400'}],
            'promql_expr_test': [
                {'expr': expr, 'eval_time': at, 'exp_samples': [{'labels': '{namespace="prod"}', 'value': floor}]}
                for at, floor in expected.items()
            ],
        },
        {
            'interval': '5m',
            'input_series': [{'series': anchor, 'values': '1 1 1'}],
            'promql_expr_test': [{'expr': expr, 'eval_time': '8h', 'exp_samples': []}],  # stale: unavailable
        },
        {
            # The recorded floor wins over the static 10 between its 5 m evaluations; once its
            # last sample (Thu 10:00Z) is 15 m old, the static floor answers again.
            'interval': '1m',
            'input_series': [
                {'series': anchor, 'values': '1x720'},
                {'series': 'omi:batch_gpu_auto_floor_replicas', 'values': '_x480 ' + '13 _ _ _ _ ' * 24 + '13'},
            ],
            'promql_expr_test': [
                {'expr': expr, 'eval_time': at, 'exp_samples': [{'labels': '{namespace="prod"}', 'value': floor}]}
                for at, floor in {'9h4m59s': 13, '10h14m': 13, '10h16m': SCHEDULED_FLOOR_PEAK}.items()
            ],
        },
    ]
    fixture = tmp_path / 'scheduled_floor.yaml'
    fixture.write_text(yaml.safe_dump({'tests': tests}))
    subprocess.run([promtool, 'test', 'rules', str(fixture)], check=True)


def test_scheduled_floor_upgrade_rejects_drift_and_rollback_keeps_consumed_rule():
    live = _live_config()
    live['externalRules'].append({**copy.deepcopy(SCHEDULED_FLOOR_RULE), 'metricsQuery': 'vector(12)'})
    with pytest.raises(ValueError, match='scheduled floor'):
        expected_config(live)
    name = SCHEDULED_FLOOR_RULE['name']['as']
    assert name in ROLLBACK_REMOVABLE_RULES
    target, live, deployment, apiservices = _rollback_target_without(name)
    assert rollback_errors(target, live, deployment, apiservices, {'items': []}) == []
    config = yaml.safe_load(live['data']['config.yaml'])
    config['externalRules'].append(copy.deepcopy(SCHEDULED_FLOOR_RULE))
    live['data']['config.yaml'] = yaml.safe_dump(config)
    hpas = {'items': [_live_hpa('prod', 'batch', _external_hpa_metric(name))]}
    assert any('live HPAs consume' in error for error in rollback_errors(target, live, deployment, apiservices, hpas))


def test_auto_floor_upgrade_accepts_every_live_form_and_rolls_back_to_the_static_rule():
    """Every form that has been live passes the gate, and the
    prior revision stays a valid rollback while the HPA reads the metric."""
    name = SCHEDULED_FLOOR_RULE['name']['as']
    assert SCHEDULED_FLOOR_RULE != SCHEDULED_FLOOR_RULE_STATIC
    for live_rule in (SCHEDULED_FLOOR_RULE_STATIC, SCHEDULED_FLOOR_RULE_CENSUS, SCHEDULED_FLOOR_RULE):
        live = _live_config()
        live['externalRules'].append(copy.deepcopy(live_rule))
        assert normalized_config(_values_config()) == expected_config(live)
    target, live, deployment, apiservices = _rollback_target_without(name)
    for config_map, rule in (
        (target[0], SCHEDULED_FLOOR_RULE_STATIC),
        (live, SCHEDULED_FLOOR_RULE),
    ):
        config = yaml.safe_load(config_map['data']['config.yaml'])
        config['externalRules'].append(copy.deepcopy(rule))
        config_map['data']['config.yaml'] = yaml.safe_dump(config)
    hpas = {'items': [_live_hpa('prod-omi-backend', 'batch', _external_hpa_metric(name))]}
    assert rollback_errors(target, live, deployment, apiservices, hpas) == []
