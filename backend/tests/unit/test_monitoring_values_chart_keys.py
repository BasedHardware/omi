"""kube-prometheus-stack ignores unknown top-level keys silently.

#21455 put the operator's resource requests under a top-level ``operator:`` key;
the chart reads ``prometheusOperator``, so prod kept running the operator
BestEffort and its liveness-probe restarts continued.
"""

import hashlib
import re
from pathlib import Path

import yaml

VALUES = Path(__file__).resolve().parents[2] / 'charts/monitoring/kube-prometheus-stack/prod_omi_monitoring_values.yaml'

# Top-level keys kube-prometheus-stack 75.x actually reads that this file uses.
KNOWN_TOP_LEVEL = {
    'alertmanager',
    'crds',
    'defaultRules',
    'extraManifests',
    'fullnameOverride',
    'global',
    'grafana',
    'kube-state-metrics',
    'kubeApiServer',
    'kubeControllerManager',
    'kubeDns',
    'kubeEtcd',
    'kubeProxy',
    'kubeScheduler',
    'kubeStateMetrics',
    'kubelet',
    'nameOverride',
    'nodeExporter',
    'prometheus',
    'prometheus-node-exporter',
    'prometheusOperator',
    'coreDns',
    'cleanPrometheusOperatorObjectNames',
    'commonLabels',
    'additionalPrometheusRulesMap',
    'windowsMonitoring',
    'thanosRuler',
}


def _values():
    return yaml.safe_load(VALUES.read_text())


def test_top_level_keys_are_chart_keys():
    unknown = set(_values()) - KNOWN_TOP_LEVEL
    assert not unknown, f'kube-prometheus-stack silently ignores {sorted(unknown)}'


def test_operator_has_cpu_and_memory_requests():
    requests = _values()['prometheusOperator']['resources']['requests']
    assert requests.get('cpu') and requests.get('memory')


def test_default_dashboards_disabled_while_recording_rules_stay_enabled():
    values = _values()
    assert values['grafana'].get('defaultDashboardsEnabled') is False
    # Chart defaults defaultRules.create to true; ensure we never accidentally turn off recording rules.
    assert values.get('defaultRules', {}).get('create', True) is True


def _view_tracking_files():
    return _values()['extraManifests']['grafanaViewTrackingConfig']['data']


def _sidecars():
    return {container['name']: container for container in yaml.safe_load(_values()['grafana']['extraContainers'])}


def test_grafana_service_targets_grafana_or_the_view_proxy():
    # 3000 is the dark soak and the rollback; 3001 is the cutover. Nothing else listens.
    assert _values()['grafana']['service']['targetPort'] in (3000, 3001)


def test_view_tracking_config_matches_the_tested_script_and_rolls_the_pod():
    files = _view_tracking_files()
    assert files['view_counter.py'] == (VALUES.parents[1] / 'grafana/view_counter.py').read_text()
    # extraManifests go through Helm tpl, which would evaluate a double brace.
    assert not any('{{' in text for text in files.values())
    digest = hashlib.sha256((files['nginx.conf'] + files['view_counter.py']).encode()).hexdigest()
    assert _values()['grafana']['podAnnotations']['omi-view-tracking-sha256'] == digest


def test_view_tracking_sidecars_are_pinned_hardened_and_bounded():
    sidecars = _sidecars()
    volumes = {volume['name']: volume for volume in _values()['grafana']['extraContainerVolumes']}
    assert volumes['view-tracking']['configMap']['name'] == (
        _values()['extraManifests']['grafanaViewTrackingConfig']['metadata']['name']
    )
    for name in ('view-proxy', 'view-counter'):
        container = sidecars[name]
        assert re.search(r'@sha256:[0-9a-f]{64}$', container['image'])
        security = container['securityContext']
        assert security.pop('runAsUser') > 0
        assert security == {
            'runAsNonRoot': True,
            'allowPrivilegeEscalation': False,
            'readOnlyRootFilesystem': True,
            'capabilities': {'drop': ['ALL']},
        }
        for bound in ('requests', 'limits'):
            assert set(container['resources'][bound]) == {'cpu', 'memory'}
        assert {mount['name'] for mount in container['volumeMounts']} <= set(volumes)
    assert sidecars['view-proxy']['readinessProbe']['httpGet'] == {'path': '/api/health', 'port': 3001}
    # Losing the counter must not take Grafana out of service.
    assert 'readinessProbe' not in sidecars['view-counter']


def test_view_tracking_pod_monitor_is_selected_and_finds_the_counter_port():
    monitor = _values()['extraManifests']['grafanaViewsPodMonitor']
    assert monitor['kind'] == 'PodMonitor'
    assert monitor['metadata']['labels']['release'] == 'prod-omi-kube-prometheus-stack'
    assert monitor['spec']['selector']['matchLabels']['app.kubernetes.io/name'] == 'grafana'
    (endpoint,) = monitor['spec']['podMetricsEndpoints']
    assert (endpoint['path'], endpoint['interval']) == ('/metrics', '60s')
    assert {'name': endpoint['port'], 'containerPort': 9464} in _sidecars()['view-counter']['ports']


def test_view_proxy_never_emits_a_url_query_or_credential():
    config = '\n'.join(
        line for line in _view_tracking_files()['nginx.conf'].splitlines() if not line.lstrip().startswith('#')
    )
    assert re.findall(r'error_log [^;]*;', config) == ['error_log /dev/null emerg;']
    assert re.findall(r'access_log [^;]*;', config) == [
        'access_log off;',
        'access_log syslog:server=127.0.0.1:5514,nohostname,tag=v view if=$counted;',
    ]
    assert re.findall(r'log_format [^;]*;', config) == ['log_format view "$view $caller";']
    assert not re.search(r'\$(request_uri|args|arg_\w+|query_string|is_args|request)\b', config)
    # Each credential or header only picks a branch: no map output reads one back.
    outputs = re.findall(r'map \S+ \$caller\w* \{([^}]*)\}', config)
    assert len(outputs) == 6
    assert not any(re.search(r'\$(http|cookie)_', body) for body in outputs)


def test_view_proxy_counts_the_dashboard_fetch_and_not_the_page_or_api_route():
    (pattern,) = re.findall(r'"(~\^/apis/[^"]+)"', _view_tracking_files()['nginx.conf'])
    view = re.compile(pattern[1:].replace('(?<', '(?P<'))
    base = '/apis/dashboard.grafana.app'
    match = view.search(f'{base}/v2beta1/namespaces/org-4/dashboards/omi_core-1/dto')
    assert match and match.group('view_ns', 'view_uid') == ('org-4', 'omi_core-1')
    assert view.search(f'{base}/v1/namespaces/default/dashboards/abc/dto')
    for path in (
        '/d/abc/omi-core',
        '/api/dashboards/uid/abc',
        f'{base}/v1/namespaces/default/dashboards/abc',
        f'{base}/v1/namespaces/default/dashboards/a b/dto',
        f'{base}/v1/namespaces/default/dashboards/{"a" * 65}/dto',
        f'{base}/v1/namespaces/stacks-4/dashboards/abc/dto',
    ):
        assert not view.search(path), path
