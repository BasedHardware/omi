"""Static ownership contract for the Cloud Run metrics Helm releases.

The egress values are inert until a credentialed workflow installs both the
Cloud Monitoring exporter and the Prometheus scrape configuration.
"""

from pathlib import Path
import copy
import json
import os
import subprocess
import sys

import pytest

import yaml

from scripts import sync_exporter_census as census

ROOT = Path(__file__).resolve().parents[3]
WORKFLOW = ROOT / '.github/workflows/gcp_cloud_run_metrics_egress.yml'
EXPORTER_VALUES = ROOT / 'backend/charts/monitoring/prometheus-stackdriver-exporter'
STACK_VALUES = ROOT / 'backend/charts/monitoring/kube-prometheus-stack'


def _workflow() -> dict:
    loaded = yaml.load(WORKFLOW.read_text(encoding='utf-8'), Loader=yaml.BaseLoader)
    assert isinstance(loaded, dict)
    return loaded


def _run_scripts(workflow: dict) -> str:
    steps = workflow['jobs']['deploy']['steps']
    return '\n'.join(str(step.get('run', '')) for step in steps)


NO_SYNC = " && inputs.scope == 'all' && inputs.sync_mode == 'preflight' && inputs.sync_sha == '' && inputs.sync_revision == ''"
MAIN_DEPLOY_CONDITION = (
    "github.event_name == 'workflow_dispatch' && github.ref == 'refs/heads/main'"
    " && inputs.environment == 'prod' && (inputs.scope == 'sync-exporter' || (inputs.scope == 'all'"
    " && inputs.pager_only != true"
    " && inputs.adapter_only != true && inputs.adapter_rollback_revision == ''))"
)
ALERT_CONDITION = (
    "github.event_name == 'workflow_dispatch' && github.ref == 'refs/heads/main'"
    " && inputs.pager_only != true && inputs.environment == 'prod'"
    " && inputs.adapter_only != true && inputs.adapter_rollback_revision == ''"
    " && github.event.inputs.import_grafana != 'false'" + NO_SYNC
)


def test_workflow_owns_manual_production_monitoring_only() -> None:
    workflow = _workflow()
    triggers = workflow['on']

    assert 'push' not in triggers
    environment = triggers['workflow_dispatch']['inputs']['environment']
    assert environment['options'] == ['prod']
    assert environment['default'] == 'prod'
    assert workflow['concurrency'] == {
        'group': "deploy-cloud-run-metrics-egress-${{ github.event.inputs.environment || 'prod' }}",
        'cancel-in-progress': 'false',
    }
    assert workflow['jobs']['deploy']['steps'][0]['with']['ref'] == '${{ github.sha }}'
    assert workflow['jobs']['deploy']['if'] == MAIN_DEPLOY_CONDITION
    assert workflow['jobs']['deploy']['environment'] == 'prod'
    assert 'monitor.omiapi.com' not in WORKFLOW.read_text(encoding='utf-8')


def test_workflow_installs_both_pinned_releases_with_retention_safe_prod_rollback() -> None:
    scripts = _run_scripts(_workflow())

    assert 'stack_release=dev-kube-prometheus-stack' in scripts
    assert 'stack_release=prod-omi-kube-prometheus-stack' in scripts
    assert 'EXPORTER_RELEASE=${ENV_SLUG}-omi-cloud-run-metrics-exporter' in scripts
    assert 'SYNC_EXPORTER_RELEASE=${ENV_SLUG}-omi-cloud-run-sync-metrics-exporter' in scripts
    assert scripts.count('helm upgrade --install') == 3
    assert scripts.count('--atomic') == 3
    assert scripts.count('prometheus-stackdriver-exporter \\\n  --version 4.8.3') == 4
    assert 'kube-prometheus-stack \\\n  --version 75.15.1' in scripts
    assert 'for release in "$EXPORTER_RELEASE" "$SYNC_EXPORTER_RELEASE"; do' in scripts
    assert 'kubectl rollout status "deployment/$release"' in scripts


def test_sync_exporter_installs_before_the_main_exporter_drops_sync_namespaces() -> None:
    steps = _workflow()['jobs']['deploy']['steps']
    names = [step.get('name') for step in steps]
    assert (
        names.index('Deploy isolated Cloud Run sync metrics exporter')
        < names.index('Deploy isolated Cloud Run metrics exporter')
        < names.index('Deploy Prometheus scrape configuration')
    )


STATS_PROXY_FLAG = '--set-string "grafana.podAnnotations.omi-stats-proxy-sha256=$STATS_PROXY_SHA256"'


def test_stack_upgrade_keeps_the_parent_applied_stats_proxy_annotation() -> None:
    """The values file does not carry Grafana's omi-stats-proxy-sha256 annotation.

    The parent applies the grafana-stats-proxy ConfigMap and sets the annotation by
    hand. A stack upgrade without it drops the annotation, which changes the pod
    template and restarts Grafana on every run of this workflow.
    """
    steps = _workflow()['jobs']['deploy']['steps']
    by_name = {step.get('name'): step for step in steps}
    resolve = by_name['Resolve environment-specific release contract']['run']
    assert (
        'stats_proxy_sha256="$(sha256sum backend/charts/monitoring/grafana/stats_proxy.py | cut -d\' \' -f1)"'
        in resolve
    )
    assert 'echo "STATS_PROXY_SHA256=$stats_proxy_sha256"' in resolve
    # Hashed only for prod: dev Grafana has no stats proxy to roll.
    prod_branch = resolve[resolve.index('prod)') : resolve.index(';;', resolve.index('prod)'))]
    assert 'sha256sum' in prod_branch
    dev_branch = resolve[resolve.index('dev)') : resolve.index(';;', resolve.index('dev)'))]
    assert 'sha256sum' not in dev_branch

    for name in ('Render Cloud Run metrics egress releases', 'Deploy Prometheus scrape configuration'):
        run = by_name[name]['run']
        stack_command = run[run.index('"$STACK_RELEASE" prometheus-community/kube-prometheus-stack') :]
        assert STATS_PROXY_FLAG in run, name
        assert '"${stack_flags[@]}"' in stack_command, name
    # The ConfigMap stays parent-applied; this workflow never writes it.
    workflow_text = WORKFLOW.read_text(encoding='utf-8').lower()
    assert 'kubectl apply' not in workflow_text
    assert 'create configmap' not in workflow_text


@pytest.mark.parametrize('environment', ['dev', 'prod'])
def test_production_overlay_and_rollback_flags_reach_helm_only_in_prod(tmp_path, environment):
    steps = _workflow()['jobs']['deploy']['steps']
    script = next(step['run'] for step in steps if step['name'] == 'Deploy Prometheus scrape configuration')
    helm = tmp_path / 'helm'
    helm.write_text(
        '#!/usr/bin/env python3\nimport json,os,sys\nopen(os.environ["RECORDED_ARGS"],"w").write(json.dumps(sys.argv[1:]))\n'
    )
    helm.chmod(0o755)
    recorded = tmp_path / 'args.json'
    env = {
        **os.environ,
        'PATH': str(tmp_path) + os.pathsep + os.environ['PATH'],
        'MONITORING_NAMESPACE': f'{environment}-omi-monitoring',
        'STACK_RELEASE': f'{environment}-stack',
        'STACK_VALUES': 'base-values.yaml',
        # Defined for both environments like the resolve step, and non-empty so
        # local bash 3.2 does not treat the empty stack_flags array as unbound.
        'STATS_PROXY_SHA256': '0' * 64,
        'RECORDED_ARGS': str(recorded),
    }
    subprocess.run(['bash', '-c', script], env=env, check=True, capture_output=True, text=True)
    arguments = json.loads(recorded.read_text())
    assert ('--atomic' in arguments) is (environment == 'dev')
    assert '--skip-crds' in arguments
    assert ('backend/charts/monitoring/gmp/frontend-values.prod.yaml' in arguments) is (environment == 'prod')


def test_grafana_writers_share_environment_lock_and_prod_checks_query_path():
    workflow = _workflow()
    provision = workflow['jobs']['provision-live-alerts']
    assert provision['concurrency'] == {
        'group': 'grafana-alert-provisioning-prod',
        'cancel-in-progress': 'false',
    }
    step = next(
        step for step in workflow['jobs']['deploy']['steps'] if step['name'] == 'Verify production GMP query path'
    )
    assert step['if'] == "github.event.inputs.environment == 'prod' && inputs.scope == 'all'"
    assert 'provision_monitoring_alerts.py --probe-datasources' in step['run']
    assert '--context gke_based-hardware_us-central1_prod-omi-gke' in step['run']
    assert step['env']['MONITOR_GRAFANA_TOKEN'] == '${{ secrets.MONITOR_GRAFANA_TOKEN }}'
    dashboard = yaml.load(
        (ROOT / '.github/workflows/grafana_dashboard_provisioning.yml').read_text(), Loader=yaml.BaseLoader
    )
    writer = dashboard['jobs']['provision']
    assert writer['concurrency'] == {
        'group': 'grafana-alert-provisioning-${{ matrix.environment }}',
        'cancel-in-progress': 'false',
    }
    assert writer['environment'] == 'prod'
    assert writer['if'] == "github.event_name == 'workflow_dispatch' && github.ref == 'refs/heads/main'"
    assert writer['strategy']['matrix']['environment'] == ["${{ github.event.inputs.environment || 'prod' }}"]
    alert_step = next(
        s for s in writer['steps'] if s.get('name') == 'Apply production alert definitions and check drift'
    )
    assert alert_step['if'] == (
        "github.event_name == 'workflow_dispatch' && matrix.environment == 'prod' "
        "&& inputs.alert_scope == 'all' && inputs.scope != 'cleanup'"
    )
    assert '--backup-file' in alert_step['run']


def test_workflow_provisions_live_stt_alerts_independently_of_helm() -> None:
    workflow = _workflow()
    jobs = workflow['jobs']
    deploy = jobs['deploy']
    provision = jobs['provision-live-alerts']
    provision_steps = provision['steps']
    deploy_names = {step['name'] for step in deploy['steps']}
    assert 'Import allowlisted live-STT Grafana alerts' not in deploy_names
    assert 'Verify imported live-STT Grafana alert coverage' not in deploy_names

    assert provision['if'] == ALERT_CONDITION
    assert provision['environment'] == deploy['environment']
    assert provision['permissions'] == {'contents': 'read'}
    assert 'needs' not in provision
    assert provision_steps[0]['uses'] == 'actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1'
    assert provision_steps[0]['with']['ref'] == '${{ github.sha }}'
    assert not any(
        'google-github-actions/auth@' in step.get('uses', '')
        or 'google-github-actions/get-gke-credentials@' in step.get('uses', '')
        for step in provision_steps
    )

    steps = provision_steps
    names = [step['name'] for step in steps]
    imported = names.index('Import allowlisted live-STT Grafana alerts')
    verified = names.index('Verify imported live-STT Grafana alert coverage')
    assert imported < verified
    import_run = steps[imported]['run']
    verify_run = steps[verified]['run']
    assert '--mode import' in import_run
    assert '--mode fleet' in verify_run
    assert '--alert-set live-stt' in verify_run
    assert '--fail-on gated' in verify_run
    for run in (import_run, verify_run):
        assert 'MONITOR_GRAFANA_TOKEN' in run
        assert 'token_file' in run
        assert '--token-file "$token_file"' in run
        assert 'umask 077' in run
        assert 'trap cleanup EXIT' in run
        assert (
            steps[imported if run == import_run else verified]['env']['MONITOR_GRAFANA_TOKEN']
            == '${{ secrets.MONITOR_GRAFANA_TOKEN }}'
        )
        assert 'python3 backend/scripts/verify_pusher_live_alert_route.py' in run
    assert 'push' not in workflow['on']


def test_pager_dispatch_can_only_run_the_protected_read_job() -> None:
    workflow = _workflow()
    pager_input = workflow['on']['workflow_dispatch']['inputs']['pager_only']
    assert pager_input['type'] == 'boolean'
    assert pager_input['default'] == 'false'

    jobs = workflow['jobs']
    assert set(jobs) == {
        'deploy',
        'provision-live-alerts',
        'batch-pager-receipt',
        'prometheus-adapter',
        'recording-rules',
    }
    assert jobs['deploy']['if'] == MAIN_DEPLOY_CONDITION
    assert jobs['provision-live-alerts']['if'] == ALERT_CONDITION
    pager = jobs['batch-pager-receipt']
    assert pager['if'] == (
        "github.event_name == 'workflow_dispatch' && github.ref == 'refs/heads/main'"
        " && inputs.pager_only && inputs.environment == 'prod'"
        " && inputs.adapter_only != true && inputs.adapter_rollback_revision == ''" + NO_SYNC
    )
    assert pager['environment'] == 'prod'
    assert pager['permissions'] == {'contents': 'read'}
    assert 'needs' not in pager
    assert 'env' not in pager
    assert 'secrets' not in str(workflow.get('env', {}))
    checkout, receipt = pager['steps']
    assert set(checkout) == {'name', 'uses', 'with'}
    assert checkout['uses'] == 'actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1'
    assert checkout['with'] == {'ref': '${{ github.sha }}', 'persist-credentials': 'false'}
    assert set(receipt) == {'name', 'env', 'run'}
    assert receipt['env'] == {'MONITOR_GRAFANA_VIEWER_TOKEN': '${{ secrets.MONITOR_GRAFANA_VIEWER_TOKEN }}'}
    assert WORKFLOW.read_text(encoding='utf-8').count('secrets.MONITOR_GRAFANA_VIEWER_TOKEN') == 1
    script = receipt['run']
    for command in ('helm ', 'kubectl ', 'gcloud ', '--mode import', 'toJSON(secrets)'):
        assert command not in script
    assert 'python3 backend/scripts/verify_pusher_live_alert_route.py' in script
    assert '--grafana-url https://monitor.omi.me' in script
    assert '--mode fleet' in script
    assert '--fail-on gated' in script
    assert '--batch-pager-receipt' in script


def test_workflow_values_exist_for_every_environment() -> None:
    for environment in ('dev', 'prod'):
        assert (EXPORTER_VALUES / f'{environment}_omi_cloud_run_metrics_exporter.yaml').is_file()
        assert (EXPORTER_VALUES / f'{environment}_sync_omi_cloud_run_metrics_exporter.yaml').is_file()
        assert (STACK_VALUES / f'{environment}_omi_monitoring_values.yaml').is_file()


def test_deadman_is_prod_only_and_cannot_block_the_helm_rollout() -> None:
    steps = _workflow()['jobs']['deploy']['steps']
    names = [step['name'] for step in steps]
    validate = steps[names.index('Validate prod dead-man notification channels')]
    ensure = steps[names.index('Ensure external prod Grafana dead-man')]
    for step in (validate, ensure):
        assert step['if'] == "github.event.inputs.environment == 'prod' && inputs.scope == 'all'"
        assert step['env']['ALERT_CHANNELS'] == '${{ vars.MONITORING_DEADMAN_NOTIFICATION_CHANNELS }}'
    assert 'exit 1' in validate['run']
    assert 'must be created' in validate['run']
    assert names.index(validate['name']) < names.index('Google Auth (prod WIF)')
    assert names.index('Google Auth (prod WIF)') < names.index(ensure['name'])
    # A Monitoring IAM gap must not block the Grafana/Prometheus rollout (2026-10-13 prod run 38344425582).
    assert names.index('Deploy Prometheus scrape configuration') < names.index(ensure['name'])
    assert names.index('Verify deployed egress resources') < names.index(ensure['name'])
    assert '--notification-channels="$ALERT_CHANNELS"' in ensure['run']
    assert 'SYNC_BACKFILL_ALERT_NOTIFICATION_CHANNELS' not in WORKFLOW.read_text()


def test_production_verifies_operator_created_replicas_before_egress_success() -> None:
    steps = _workflow()['jobs']['deploy']['steps']
    names = [step.get('name') for step in steps]
    name = 'Verify operator-created production Prometheus replicas'
    assert (
        names.index('Deploy Prometheus scrape configuration')
        < names.index(name)
        < names.index('Verify deployed egress resources')
    )
    step = steps[names.index(name)]
    assert step['if'] == "github.event.inputs.environment == 'prod' && inputs.scope == 'all'"
    script = step['run']
    assert script.index("wait --for=jsonpath='{.spec.replicas}'=2") < script.index('rollout status')
    assert 'gke_based-hardware_us-central1_prod-omi-gke' in script
    assert 'verify_prometheus_replica_readiness.py' in script
    assert all(flag in script for flag in ['--statefulset-json', '--pods-json', '--pvcs-json'])


# --- prod-omi-prometheus-adapter upgrade/rollback (SCA-8856, SCA-8045) ---

ADAPTER_CONDITION = (
    "github.event_name == 'workflow_dispatch' && github.ref == 'refs/heads/main'"
    " && inputs.environment == 'prod' && (inputs.adapter_only || inputs.adapter_rollback_revision != '')"
)


def _adapter_steps() -> dict:
    return {step['name']: step for step in _workflow()['jobs']['prometheus-adapter']['steps']}


def test_adapter_inputs_default_to_the_existing_behavior() -> None:
    inputs = _workflow()['on']['workflow_dispatch']['inputs']
    assert inputs['adapter_only']['type'] == 'boolean'
    assert inputs['adapter_only']['default'] == 'false'
    assert inputs['adapter_rollback_revision']['type'] == 'string'
    assert inputs['adapter_rollback_revision']['default'] == ''
    assert inputs['adapter_only']['required'] == inputs['adapter_rollback_revision']['required'] == 'false'


def test_adapter_job_is_main_prod_only_and_isolated_from_other_jobs() -> None:
    jobs = _workflow()['jobs']
    adapter = jobs['prometheus-adapter']
    assert adapter['if'] == ADAPTER_CONDITION + NO_SYNC
    assert adapter['environment'] == 'prod'
    assert adapter['permissions'] == {'contents': 'read', 'id-token': 'write'}
    assert 'needs' not in adapter
    assert adapter['env'] == {
        'ADAPTER_RELEASE': 'prod-omi-prometheus-adapter',
        'ADAPTER_CHART_VERSION': '4.14.2',
        'ADAPTER_VALUES': 'backend/charts/monitoring/prometheus-adapter/prod_omi_prometheus_adapter.yaml',
        'MONITORING_NAMESPACE': 'prod-omi-monitoring',
        'PROD_CONTEXT': 'gke_based-hardware_us-central1_prod-omi-gke',
        'LB_EXPORTER_RELEASE': 'prod-omi-prometheus-stackdriver-exporter',
        'LB_EXPORTER_CHART_VERSION': '4.13.0',
        'LB_EXPORTER_VALUES': (
            'backend/charts/monitoring/prometheus-stackdriver-exporter/prod_omi_stackdriver_exporter.yaml'
        ),
    }
    assert (ROOT / adapter['env']['ADAPTER_VALUES']).is_file()
    assert (ROOT / adapter['env']['LB_EXPORTER_VALUES']).is_file()
    # Every other job skips whenever an adapter input is set.
    for name in ('deploy', 'provision-live-alerts', 'batch-pager-receipt'):
        assert "inputs.adapter_only != true && inputs.adapter_rollback_revision == ''" in jobs[name]['if'], name
    steps = _adapter_steps()
    auth = steps['Google Auth (prod WIF)']['with']
    assert auth['service_account'] == 'omi-ci-monitoring-prod@based-hardware.iam.gserviceaccount.com'
    assert auth['workload_identity_provider'].endswith('/workloadIdentityPools/omi-gha-deploy-prod/providers/github')
    checkout = steps['Checkout reviewed adapter configuration']
    assert checkout['with'] == {'ref': '${{ github.sha }}', 'persist-credentials': 'false'}
    # The adapter job touches only the adapter and, for an upgrade, the LB request
    # exporter that feeds its Listen rule (SCA-8856); never the other releases or Grafana.
    scripts = '\n'.join(step.get('run', '') for step in steps.values())
    for other in ('kube-prometheus-stack', 'cloud-run', 'MONITOR_GRAFANA', 'helm upgrade --install'):
        assert other not in scripts
    exporter_steps = [name for name, step in steps.items() if 'stackdriver-exporter' in step.get('run', '')]
    assert exporter_steps == ['Gate the LB exporter upgrade on its live render', 'Upgrade the LB request exporter']


def _run_validate(tmp_path, pager='false', adapter='false', revision=''):
    script = _adapter_steps()['Validate adapter dispatch inputs']['run']
    github_env = tmp_path / 'github_env'
    github_env.write_text('')
    env = {
        **os.environ,
        'PAGER_ONLY': pager,
        'ADAPTER_ONLY': adapter,
        'ROLLBACK_REVISION': revision,
        'GITHUB_ENV': str(github_env),
    }
    result = subprocess.run(['bash', '-c', script], env=env, capture_output=True, text=True)
    return result, github_env.read_text()


@pytest.mark.parametrize(
    'pager, adapter, revision, mode',
    [
        ('false', 'true', '', 'upgrade'),
        ('false', 'false', '7', 'rollback'),
        ('false', 'false', '12', 'rollback'),
    ],
)
def test_adapter_validation_selects_one_mode(tmp_path, pager, adapter, revision, mode) -> None:
    result, github_env = _run_validate(tmp_path, pager, adapter, revision)
    assert result.returncode == 0, result.stderr
    assert f'ADAPTER_MODE={mode}\n' in github_env
    assert f'ADAPTER_ROLLBACK_REVISION={revision}\n' in github_env


@pytest.mark.parametrize(
    'pager, adapter, revision',
    [
        ('true', 'true', ''),
        ('true', 'false', '3'),
        ('false', 'true', '3'),
        ('false', 'false', '0'),
        ('false', 'false', '03'),
        ('false', 'false', '-1'),
        ('false', 'false', '3 --dry-run'),
        ('false', 'false', '3;id'),
        ('false', 'false', 'latest'),
        ('false', 'false', ''),
    ],
)
def test_adapter_validation_fails_closed(tmp_path, pager, adapter, revision) -> None:
    result, github_env = _run_validate(tmp_path, pager, adapter, revision)
    assert result.returncode != 0
    assert 'ADAPTER_MODE' not in github_env


def test_adapter_gates_run_before_any_cluster_write() -> None:
    steps = _workflow()['jobs']['prometheus-adapter']['steps']
    by_name = {step['name']: step for step in steps}
    names = [step['name'] for step in steps]
    order = [
        'Validate adapter dispatch inputs',
        'Checkout reviewed adapter configuration',
        'Google Auth (prod WIF)',
        'Capture live adapter state and the deployed revision',
        'Gate the upgrade on the rollback manifest and the candidate render',
        'Gate the LB exporter upgrade on its live render',
        'Gate the rollback on the requested revision',
        'Record the prior revision and rollback command',
        'Upgrade the LB request exporter',
        'Upgrade the production adapter',
        'Roll back the production adapter',
        'Verify adapter readiness and live HPA metrics',
    ]
    assert [name for name in names if name in order] == order

    def executed(name):
        # The summary only echoes the rollback command for the operator.
        lines = by_name[name].get('run', '').splitlines()
        return '\n'.join(line for line in lines if not line.strip().startswith('echo '))

    writes = [name for name in names if any(w in executed(name) for w in WRITE_VERBS)]
    assert writes == [
        'Upgrade the LB request exporter',
        'Upgrade the production adapter',
        'Roll back the production adapter',
    ]
    for name in ('Gate the LB exporter upgrade on its live render', 'Upgrade the LB request exporter'):
        assert by_name[name]['if'] == "env.ADAPTER_MODE == 'upgrade'"
    assert by_name['Gate the upgrade on the rollback manifest and the candidate render']['if'] == (
        "env.ADAPTER_MODE == 'upgrade'"
    )
    assert by_name['Upgrade the production adapter']['if'] == "env.ADAPTER_MODE == 'upgrade'"
    assert by_name['Gate the rollback on the requested revision']['if'] == "env.ADAPTER_MODE == 'rollback'"
    assert by_name['Roll back the production adapter']['if'] == "env.ADAPTER_MODE == 'rollback'"
    for name in (
        'Capture live adapter state and the deployed revision',
        'Record the prior revision and rollback command',
    ):
        assert 'if' not in by_name[name]


WRITE_VERBS = ('helm upgrade', 'helm rollback', 'helm install', 'kubectl apply', 'kubectl label', 'kubectl annotate')


def test_upgrade_gate_checks_the_rollback_manifest_then_the_candidate_render() -> None:
    script = _adapter_steps()['Gate the upgrade on the rollback manifest and the candidate render']['run']
    assert '"prometheus-adapter-$ADAPTER_CHART_VERSION"' in script
    rollback_check = script.index('diff_prod_adapter.py --require-live-config')
    assert '--rendered "$ADAPTER_REVIEW_DIR/rollback.yaml"' in script[rollback_check : rollback_check + 200]
    render = script.index('helm template "$ADAPTER_RELEASE" prometheus-community/prometheus-adapter')
    candidate = script.index('--rendered "$ADAPTER_REVIEW_DIR/rendered.yaml"')
    assert rollback_check < render < candidate
    assert '--version "$ADAPTER_CHART_VERSION"' in script
    assert '--values "$ADAPTER_VALUES"' in script
    assert '--api-versions apiregistration.k8s.io/v1' in script
    assert script.count('backend/scripts/diff_prod_adapter.py') == 2


def test_upgrade_and_rollback_commands_are_pinned() -> None:
    steps = _adapter_steps()
    upgrade = ' '.join(steps['Upgrade the production adapter']['run'].replace('\\\n', ' ').split())
    assert (
        'helm upgrade "$ADAPTER_RELEASE" prometheus-community/prometheus-adapter --kube-context "$PROD_CONTEXT"'
        ' --version "$ADAPTER_CHART_VERSION" --namespace "$MONITORING_NAMESPACE" --values "$ADAPTER_VALUES"'
        ' --atomic --wait --timeout 10m'
    ) in upgrade
    exporter = ' '.join(steps['Upgrade the LB request exporter']['run'].replace('\\\n', ' ').split())
    assert (
        'helm upgrade "$LB_EXPORTER_RELEASE" prometheus-community/prometheus-stackdriver-exporter'
        ' --kube-context "$PROD_CONTEXT" --version "$LB_EXPORTER_CHART_VERSION"'
        ' --namespace "$MONITORING_NAMESPACE" --values "$LB_EXPORTER_VALUES" --atomic --wait --timeout 10m'
    ) in exporter
    rollback = ' '.join(steps['Roll back the production adapter']['run'].replace('\\\n', ' ').split())
    assert (
        'helm rollback "$ADAPTER_RELEASE" "$ADAPTER_ROLLBACK_REVISION" --kube-context "$PROD_CONTEXT"'
        ' --namespace "$MONITORING_NAMESPACE" --wait --timeout 10m'
    ) in rollback
    summary = steps['Record the prior revision and rollback command']['run']
    assert '$GITHUB_STEP_SUMMARY' in summary
    assert '$ADAPTER_PRIOR_REVISION' in summary
    assert '$ADAPTER_CHART_VERSION' in summary
    assert 'helm rollback $ADAPTER_RELEASE $ADAPTER_PRIOR_REVISION' in summary
    verify = steps['Verify adapter readiness and live HPA metrics']['run']
    assert 'rollout status "deployment/$ADAPTER_RELEASE"' in verify
    assert 'backend_listen_requests_per_pod' in verify
    assert 'hpa prod-omi-backend-listen' in verify
    assert '--for=condition=Available' in verify
    # The readback covers every adapter-served metric a live HPA consumes.
    assert '--hpa-reads --hpas "$ADAPTER_REVIEW_DIR/hpas.json"' in verify
    assert '--configmap "$ADAPTER_REVIEW_DIR/configmap.yaml"' in verify
    assert 'get --raw "$metric_path"' in verify
    assert 'test -s "$RUNNER_TEMP/hpa-metric-paths.txt"' in verify


def _rules_config(*names):
    rules = [{'name': {'as': name}, 'seriesQuery': name, 'metricsQuery': name} for name in names]
    return yaml.safe_dump({'externalRules': rules})


API_SPEC = {
    'service': {'name': 'prod-omi-prometheus-adapter', 'namespace': 'prod-omi-monitoring'},
    'version': 'v1beta1',
}
LIVE_RULES = ('backend_listen_requests_per_pod', 'pusher_active_ws_connections_per_pod')


def _adapter_manifest(rules=LIVE_RULES, args=('--a',), apis=('custom', 'external')):
    objects = [
        {
            'kind': 'ConfigMap',
            'metadata': {'name': 'prod-omi-prometheus-adapter'},
            'data': {'config.yaml': _rules_config(*rules)},
        },
        {
            'kind': 'Deployment',
            'metadata': {'name': 'prod-omi-prometheus-adapter'},
            'spec': {'template': {'spec': {'containers': [{'args': list(args)}]}}},
        },
    ]
    for api in apis:
        objects.append({'kind': 'APIService', 'metadata': {'name': f'v1beta1.{api}.metrics.k8s.io'}, 'spec': API_SPEC})
    return yaml.safe_dump_all(objects)


ADAPTER_MANIFEST = _adapter_manifest()


def _fake_tools(tmp_path, history, manifest=ADAPTER_MANIFEST):
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    (tmp_path / 'history.json').write_text(json.dumps(history))
    (tmp_path / 'manifest.yaml').write_text(manifest)
    (bin_dir / 'helm').write_text(
        '#!/usr/bin/env bash\n'
        f'echo "$*" >> {tmp_path}/helm.log\n'
        f'case "$*" in *" history "*) cat {tmp_path}/history.json ;; *"get manifest"*) cat {tmp_path}/manifest.yaml ;; esac\n'
    )
    (bin_dir / 'kubectl').write_text(f'#!/usr/bin/env bash\necho "$*" >> {tmp_path}/kubectl.log\necho "kind: List"\n')
    for tool in ('helm', 'kubectl'):
        (bin_dir / tool).chmod(0o755)
    tools = tmp_path / 'runner' / 'adapter-tools' / 'bin'
    tools.mkdir(parents=True)
    (tools / 'python').write_text(f'#!/usr/bin/env bash\nexec {sys.executable} "$@"\n')
    (tools / 'python').chmod(0o755)
    github_env = tmp_path / 'github_env'
    github_env.write_text('')
    return {
        **os.environ,
        'PATH': str(bin_dir) + os.pathsep + os.environ['PATH'],
        'RUNNER_TEMP': str(tmp_path / 'runner'),
        'GITHUB_ENV': str(github_env),
        **_workflow()['jobs']['prometheus-adapter']['env'],
    }


def _env_file(env) -> dict:
    lines = Path(env['GITHUB_ENV']).read_text().splitlines()
    return dict(line.split('=', 1) for line in lines if line)


def test_capture_pins_the_single_deployed_revision(tmp_path) -> None:
    history = [
        {'revision': 6, 'status': 'superseded', 'chart': 'prometheus-adapter-4.14.2'},
        {'revision': 7, 'status': 'deployed', 'chart': 'prometheus-adapter-4.14.2'},
    ]
    env = _fake_tools(tmp_path, history)
    script = _adapter_steps()['Capture live adapter state and the deployed revision']['run']
    result = subprocess.run(['bash', '-c', script], env=env, capture_output=True, text=True, cwd=ROOT)
    assert result.returncode == 0, result.stderr
    captured = _env_file(env)
    assert captured['ADAPTER_PRIOR_REVISION'] == '7'
    assert captured['ADAPTER_PRIOR_CHART'] == 'prometheus-adapter-4.14.2'
    helm_log = (tmp_path / 'helm.log').read_text()
    assert 'get manifest prod-omi-prometheus-adapter --revision 7' in helm_log
    assert 'upgrade' not in helm_log and 'rollback' not in helm_log
    kubectl_log = (tmp_path / 'kubectl.log').read_text()
    assert kubectl_log and all(' get ' in line for line in kubectl_log.splitlines())


@pytest.mark.parametrize('deployed', [0, 2])
def test_capture_holds_without_exactly_one_deployed_revision(tmp_path, deployed) -> None:
    history = [
        {'revision': n, 'status': 'deployed' if n <= deployed else 'superseded', 'chart': 'prometheus-adapter-4.14.2'}
        for n in (1, 2, 3)
    ]
    env = _fake_tools(tmp_path, history)
    script = _adapter_steps()['Capture live adapter state and the deployed revision']['run']
    result = subprocess.run(['bash', '-c', script], env=env, capture_output=True, text=True, cwd=ROOT)
    assert result.returncode != 0
    assert 'ADAPTER_PRIOR_REVISION' not in _env_file(env)


def _hpa(name, *metrics):
    return {'metadata': {'namespace': 'prod-omi-backend', 'name': name}, 'spec': {'metrics': list(metrics)}}


def _external(name):
    return {'type': 'External', 'external': {'metric': {'name': name}}}


def _pods(name):
    return {'type': 'Pods', 'pods': {'metric': {'name': name}}}


DEFAULT_HPAS = {'items': [_hpa('prod-omi-backend-listen', _external('backend_listen_requests_per_pod'))]}


def _run_rollback_gate(tmp_path, target, manifest=ADAPTER_MANIFEST, hpas=DEFAULT_HPAS):
    history = [
        {'revision': 6, 'status': 'superseded', 'chart': 'prometheus-adapter-4.14.2'},
        {'revision': 7, 'status': 'deployed', 'chart': 'prometheus-adapter-4.14.2'},
    ]
    env = _fake_tools(tmp_path, history, manifest)
    review = tmp_path / 'review'
    review.mkdir()
    (review / 'history.json').write_text(json.dumps(history))
    # Live captures after the reviewed upgrade: the shadow claimable rule was added.
    live = list(yaml.safe_load_all(_adapter_manifest(LIVE_RULES + ('omi_batch_pipeline_claimable_ready_units',))))
    (review / 'configmap.yaml').write_text(yaml.safe_dump(live[0]))
    (review / 'deployment.yaml').write_text(yaml.safe_dump(live[1]))
    (review / 'apiservices.yaml').write_text(yaml.safe_dump({'items': live[2:]}))
    (review / 'hpas.json').write_text(json.dumps(hpas))
    env.update(ADAPTER_REVIEW_DIR=str(review), ADAPTER_PRIOR_REVISION='7', ADAPTER_ROLLBACK_REVISION=target)
    script = _adapter_steps()['Gate the rollback on the requested revision']['run']
    return subprocess.run(['bash', '-c', script], env=env, capture_output=True, text=True, cwd=ROOT)


def test_rollback_gate_accepts_a_complete_earlier_revision(tmp_path) -> None:
    result = _run_rollback_gate(tmp_path, '6')
    assert result.returncode == 0, result.stderr
    assert 'get manifest prod-omi-prometheus-adapter --revision 6' in (tmp_path / 'helm.log').read_text()


@pytest.mark.parametrize(
    'target, manifest, hpas',
    [
        ('7', ADAPTER_MANIFEST, DEFAULT_HPAS),  # already deployed
        ('5', ADAPTER_MANIFEST, DEFAULT_HPAS),  # not in history
        ('6', _adapter_manifest(apis=('custom',)), DEFAULT_HPAS),  # external APIService missing
        ('6', _adapter_manifest().split('---', 1)[1], DEFAULT_HPAS),  # rules ConfigMap missing
        ('6', _adapter_manifest(rules=LIVE_RULES[:1]), DEFAULT_HPAS),  # drops a live rule an HPA reads
        ('6', _adapter_manifest(args=('--b',)), DEFAULT_HPAS),  # Deployment arguments differ
        # The claimable rule is a removable reviewed addition, but a live HPA
        # consumes it: dropping it must HOLD anyway.
        (
            '6',
            _adapter_manifest(),
            {'items': [_hpa('prod-omi-batch-pipeline', _external('omi_batch_pipeline_claimable_ready_units'))]},
        ),
        # A Pods-typed HPA metric is also a consumed adapter rule.
        (
            '6',
            _adapter_manifest(),
            {'items': [_hpa('prod-omi-batch-pipeline', _pods('omi_batch_pipeline_claimable_ready_units'))]},
        ),
    ],
)
def test_rollback_gate_holds_on_unsafe_targets(tmp_path, target, manifest, hpas) -> None:
    result = _run_rollback_gate(tmp_path, target, manifest, hpas)
    assert result.returncode != 0
    assert 'HOLD' in result.stderr + result.stdout


def test_rollback_gate_ignores_a_consumed_rule_the_adapter_never_served(tmp_path) -> None:
    # HPAs may reference a reviewed held-back rule before its rollout lands it;
    # a metric the live adapter does not serve cannot gate the rollback.
    hpas = {'items': [_hpa('record-seal-worker', _external('omi_record_seal_backlog'))]}
    result = _run_rollback_gate(tmp_path, '6', hpas=hpas)
    assert result.returncode == 0, result.stderr + result.stdout


def _adapter_verify_env(tmp_path, hpas, unserved=()):
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    # The verify step reads the live rules ConfigMap for the Listen rule check.
    (tmp_path / 'live-config.yaml').write_text(
        yaml.safe_dump({'externalRules': [{'name': {'as': 'backend_listen_requests_per_pod'}}]})
    )
    names = ' '.join(f'"{name}"' for name in unserved) or '"__none__"'
    (bin_dir / 'kubectl').write_text(
        '#!/usr/bin/env bash\n'
        f'echo "$*" >> {tmp_path}/kubectl.log\n'
        'case "$*" in\n'
        '  *"get --raw"*)\n'
        f'    for name in {names}; do\n'
        '      case "$*" in *"$name"*) echo \'{"items": []}\'; exit 0;; esac\n'
        '    done\n'
        '    echo \'{"items": [{"metricName": "x", "value": "1"}]}\'\n'
        '    ;;\n'
        f'  *"get configmap"*) cat {tmp_path}/live-config.yaml;;\n'
        '  *"get hpa"*) echo "prod-omi-backend-listen Deployment/prod-omi-backend-listen 1/10";;\n'
        '  *describe*) printf "Metrics:\\nEvents:\\n";;\n'
        '  *) echo ok;;\n'
        'esac\n'
    )
    (bin_dir / 'helm').write_text('#!/usr/bin/env bash\nexit 0\n')
    (bin_dir / 'sleep').write_text('#!/usr/bin/env bash\nexit 0\n')
    for tool in ('kubectl', 'helm', 'sleep'):
        (bin_dir / tool).chmod(0o755)
    tools = tmp_path / 'runner' / 'adapter-tools' / 'bin'
    tools.mkdir(parents=True)
    (tools / 'python').write_text(f'#!/usr/bin/env bash\nexec {sys.executable} "$@"\n')
    (tools / 'python').chmod(0o755)
    review = tmp_path / 'review'
    review.mkdir()
    (review / 'hpas.json').write_text(json.dumps(hpas))
    # The pre-change adapter rules capture: what the live adapter serves.
    served = yaml.safe_dump(
        {
            'externalRules': [
                {'name': {'as': 'backend_listen_requests_per_pod'}},
                {'name': {'as': 'diarizer_request_latency_p99'}},
            ],
            'rules': [{'name': {'as': 'omi_diarization_v2_queue_depth'}}],
        }
    )
    (review / 'configmap.yaml').write_text(yaml.safe_dump({'data': {'config.yaml': served}}))
    return {
        **os.environ,
        'PATH': str(bin_dir) + os.pathsep + os.environ['PATH'],
        'RUNNER_TEMP': str(tmp_path / 'runner'),
        'ADAPTER_REVIEW_DIR': str(review),
        **_workflow()['jobs']['prometheus-adapter']['env'],
    }


LIVE_HPAS = {
    'items': [
        _hpa('prod-omi-backend-listen', _external('backend_listen_requests_per_pod')),
        _hpa(
            'prod-omi-diarizer',
            _external('diarizer_request_latency_p99'),
            _pods('omi_diarization_v2_queue_depth'),
            # Referenced but never served by the adapter: no read path.
            _external('omi_record_seal_backlog'),
            {
                'type': 'Resource',
                'resource': {'name': 'cpu', 'target': {'type': 'Utilization', 'averageUtilization': 80}},
            },
        ),
    ]
}


def _run_adapter_verify(tmp_path, hpas=LIVE_HPAS, unserved=()):
    env = _adapter_verify_env(tmp_path, hpas, unserved)
    script = _adapter_steps()['Verify adapter readiness and live HPA metrics']['run']
    return subprocess.run(['bash', '-c', script], env=env, capture_output=True, text=True, cwd=ROOT)


def test_adapter_verify_requires_every_consumed_metric_served(tmp_path) -> None:
    result = _run_adapter_verify(tmp_path)
    assert result.returncode == 0, result.stderr
    log = (tmp_path / 'kubectl.log').read_text()
    assert '/apis/external.metrics.k8s.io/v1beta1/namespaces/prod-omi-backend/diarizer_request_latency_p99' in log
    assert (
        '/apis/custom.metrics.k8s.io/v1beta1/namespaces/prod-omi-backend/pods/*/omi_diarization_v2_queue_depth' in log
    )
    assert 'omi_record_seal_backlog' not in log
    assert 'metrics.k8s.io' not in '\n'.join(line for line in log.splitlines() if 'cpu' in line)


def test_adapter_verify_fails_when_a_consumed_metric_is_dropped(tmp_path) -> None:
    # F2 trigger: a rollback to a revision older than a live HPA rule leaves the
    # metric unserved; the job must not go green on the Listen metric alone.
    result = _run_adapter_verify(tmp_path, unserved=('diarizer_request_latency_p99',))
    assert result.returncode != 0
    assert 'HOLD' in result.stderr + result.stdout
    assert 'diarizer_request_latency_p99' in (tmp_path / 'kubectl.log').read_text()


def test_sync_scope_excludes_every_other_reconciliation():
    workflow = _workflow()
    inputs = workflow['on']['workflow_dispatch']['inputs']
    assert inputs['scope']['default'] == 'all'
    assert inputs['scope']['options'] == ['all', 'sync-exporter', 'recording-rules']
    assert inputs['sync_mode']['default'] == 'preflight'
    jobs = workflow['jobs']
    assert all(job['if'].endswith(NO_SYNC) for name, job in jobs.items() if name not in ('deploy', 'recording-rules'))
    steps = jobs['deploy']['steps']
    assert [s['name'] for s in steps if "inputs.scope == 'all'" not in s.get('if', '')] == [
        'Checkout reviewed monitoring configuration',
        'Validate sync exporter dispatch',
        'Install Helm',
        'Google Auth (prod WIF)',
        'Google Auth',
        'Get GKE credentials',
        'Compare and reconcile only the sync exporter census prefix',
    ]
    scoped = next(s for s in steps if 'sync_exporter_census.py' in s.get('run', ''))
    assert scoped['if'] == "inputs.scope == 'sync-exporter'"
    assert 'sha256sum --check' in scoped['run']


@pytest.mark.parametrize(
    'changes,ok',
    [
        ({'SCOPE': 'all', 'REVIEWED_SHA': ''}, True),
        ({}, True),
        ({'MODE': 'apply', 'BASELINE': '11'}, True),
        ({'MODE': 'rollback', 'BASELINE': '11'}, True),
        ({'MODE': 'apply'}, False),
        ({'MODE': 'rollback', 'BASELINE': '0'}, False),
        ({'ADAPTER_ONLY': 'true'}, False),
        ({'ADAPTER_REVISION': '2'}, False),
        ({'PAGER_ONLY': 'true'}, False),
        ({'ENV_SLUG': 'dev'}, False),
        ({'REVIEWED_SHA': ''}, False),
        ({'GITHUB_WORKFLOW_SHA': 'b' * 40}, False),
        ({'GITHUB_SHA': 'b' * 40}, False),
        ({'SCOPE': 'all'}, False),
    ],
)
def test_sync_dispatch_inputs(changes, ok):
    env = dict(
        SCOPE='sync-exporter',
        ENV_SLUG='prod',
        MODE='preflight',
        BASELINE='',
        REVIEWED_SHA='a' * 40,
        GITHUB_SHA='a' * 40,
        GITHUB_WORKFLOW_SHA='a' * 40,
        PAGER_ONLY='false',
        ADAPTER_ONLY='false',
        ADAPTER_REVISION='',
    )
    script = _workflow()['jobs']['deploy']['steps'][1]['run']
    assert (subprocess.run(['bash', '-c', script], env=env | changes).returncode == 0) is ok


@pytest.fixture
def live_service_annotations():
    return {}


@pytest.fixture
def sync_release(monkeypatch, tmp_path, live_service_annotations):
    # The live release has neither the census nor the allowance-held family declared in git.
    name = census.RELEASE
    prefix = 'prometheus.googleapis.com/omi_batch_timeliness_'
    values = {'stackdriver': {'metrics': {'prefixes': [prefix], 'interval': '10m'}}, 'replicaCount': 1}
    container = {
        'name': 'prometheus-stackdriver-exporter',
        'image': 'pinned',
        'command': ['stackdriver_exporter'],
        'args': [census.PREFIX + prefix, '--other'],
    }
    docs = [
        {'kind': 'Deployment', 'metadata': {'name': name}, 'spec': {'template': {'spec': {'containers': [container]}}}},
        {'kind': 'Service', 'metadata': {'name': name}, 'spec': {'ports': [{'port': 9255}]}},
    ]
    snapshots = {11: (values, docs)}
    rows = [dict(revision=11, status='deployed', chart=census.CHART)]
    writes = []

    def render(config):
        result = copy.deepcopy(docs)
        census.exporter(result)['args'] = [census.PREFIX + x for x in census.prefixes(config)] + ['--other']
        return result

    def fake_helm(cmd, *args, stdin=None):
        if cmd == 'history':
            return json.dumps(rows[-2:])
        if cmd == 'get':
            v, m = snapshots[int(args[args.index('--revision') + 1])]
            return json.dumps(v) if args[0] == 'values' else yaml.safe_dump_all(m)
        if cmd == 'template':
            return yaml.safe_dump_all(render(json.loads(stdin)))
        assert args[0] == name and '--no-hooks' in args
        writes.append(cmd)
        if cmd == 'upgrade':
            assert '--reuse-values' in args and '--install' not in args
            key, data = args[args.index('--set-json') + 1].split('=', 1)
            assert key == 'stackdriver.metrics.prefixes'
            new = copy.deepcopy(values)
            census.prefixes(new)[:] = json.loads(data)
            snapshots[12] = (new, render(new))
            description = args[args.index('--description') + 1]
        else:
            assert cmd == 'rollback' and args[1] == '11'
            snapshots[13] = snapshots[11]
            description = 'rollback'
        rows[-1]['status'] = 'superseded'
        rows.append(dict(revision=max(snapshots), status='deployed', chart=census.CHART, description=description))

    monkeypatch.setenv('RUNNER_TEMP', str(tmp_path))
    monkeypatch.setattr(census, 'helm', fake_helm)

    def fake_kubectl(cmd, *args, stdin=None):
        if cmd == 'rollout':
            return ''
        if cmd == 'get':
            obj = copy.deepcopy(next(d for d in snapshots[max(snapshots)][1] if d['kind'] == args[0]))
            meta = obj['metadata']
            meta['resourceVersion'] = '123'
            meta['annotations'] = {
                'meta.helm.sh/release-name': name,
                'meta.helm.sh/release-namespace': census.NAMESPACE,
            }
            if obj['kind'] == 'Service':
                obj['spec'].update(clusterIP='10.0.0.1', clusterIPs=['10.0.0.1'])
                meta['annotations'].update(live_service_annotations)
            else:
                meta['annotations']['deployment.kubernetes.io/revision'] = '7'
        else:
            assert cmd == 'replace' and args == ('--dry-run=server', '-f', '-', '-o', 'json')
            obj = json.loads(stdin)
            assert obj['metadata']['resourceVersion'] == '123'
        if obj['kind'] == 'Deployment':
            obj['spec'].setdefault('replicas', 1)
        return json.dumps(obj)

    monkeypatch.setattr(census, 'kubectl', fake_kubectl)
    return snapshots, rows, writes


@pytest.mark.parametrize('neg', [None, '{"ingress":true}'])
def test_sync_round_trip_uses_only_stored_helm_revision(sync_release, monkeypatch, live_service_annotations, neg):
    snapshots, _, writes = sync_release
    if neg is not None:
        live_service_annotations['cloud.google.com/neg'] = neg
    census.reconcile('preflight', '')
    assert writes == []
    census.reconcile('apply', '11')
    assert snapshots[12] == census.candidate(snapshots[11])
    assert census.prefixes(snapshots[12][0]) == census.prefixes(snapshots[11][0]) + [census.CENSUS]
    assert snapshots[12][1][1] == snapshots[11][1][1]
    monkeypatch.delenv('RUNNER_TEMP')
    census.reconcile('rollback', '11')
    assert writes == ['upgrade', 'rollback'] and snapshots[13] == snapshots[11]


def test_sync_explicit_neg_requires_exact_match(sync_release, live_service_annotations):
    snapshots, _, writes = sync_release
    configured = {'cloud.google.com/neg': '{"ingress":false}'}
    snapshots[11][1][1]['metadata']['annotations'] = configured
    live_service_annotations.update(configured)
    census.reconcile('preflight', '')
    live_service_annotations['cloud.google.com/neg'] = '{"ingress":true}'
    with pytest.raises(SystemExit, match='Service annotations drift'):
        census.reconcile('apply', '11')
    assert writes == []


@pytest.mark.parametrize('mode', ['apply', 'rollback'])
@pytest.mark.parametrize(
    'annotations',
    [
        {'cloud.google.com/neg': '{"ingress":false}'},
        {'cloud.google.com/neg': '{"ingress":true,"exposed_ports":{}}'},
        {'cloud.google.com/neg': 'invalid'},
        {'cloud.google.com/neg': '{"ingress":true}', 'extra': 'changed'},
    ],
)
def test_sync_service_annotation_drift_holds_before_write(sync_release, live_service_annotations, mode, annotations):
    _, _, writes = sync_release
    if mode == 'rollback':
        census.reconcile('apply', '11')
        writes.clear()
    live_service_annotations.update(annotations)
    with pytest.raises(SystemExit, match='Service annotations drift'):
        census.reconcile(mode, '11')
    assert writes == []


@pytest.mark.parametrize('drift', ['stale', 'values', 'service', 'history', 'args'])
def test_sync_rollback_refuses_unrelated_changes(sync_release, drift):
    snapshots, rows, writes = sync_release
    census.reconcile('apply', '11')
    if drift == 'values':
        snapshots[12][0]['replicaCount'] = 2
    if drift == 'service':
        snapshots[12][1][1]['metadata']['name'] = 'other'
    if drift == 'history':
        rows.pop(0)
    if drift == 'args':
        census.exporter(snapshots[12][1])['args'].append('--unexpected')
    with pytest.raises(SystemExit):
        census.reconcile('rollback', '10' if drift == 'stale' else '11')
    assert writes == ['upgrade']


@pytest.mark.parametrize('drift', ['chart', 'stale', 'prefix', 'args', 'duplicate', 'render'])
def test_sync_forward_fails_before_writes(sync_release, drift):
    snapshots, rows, writes = sync_release
    values, docs = snapshots[11]
    if drift == 'chart':
        rows[0]['chart'] = 'other'
    if drift == 'prefix':
        census.prefixes(values).append(census.CENSUS)
    if drift == 'args':
        census.exporter(docs)['args'].append(census.PREFIX + 'other')
    if drift == 'duplicate':
        census.prefixes(values).append(census.prefixes(values)[0])
    if drift == 'render':
        census.exporter(docs)['args'][-1] = '--different'
    with pytest.raises(SystemExit):
        census.reconcile('apply', '10' if drift == 'stale' else '11')
    assert writes == []


@pytest.mark.parametrize('mode', ['preflight', 'apply', 'rollback'])
@pytest.mark.parametrize('drift', ['replicas', 'env', 'annotation', 'service'])
def test_sync_live_drift_holds_before_write(sync_release, monkeypatch, mode, drift):
    _, _, writes = sync_release
    if mode == 'rollback':
        census.reconcile('apply', '11')
        writes.clear()
    clean = census.kubectl

    def drifted(cmd, *args, stdin=None):
        result = clean(cmd, *args, stdin=stdin)
        if cmd != 'get':
            return result
        obj = json.loads(result)
        if obj['kind'] == 'Deployment':
            if drift == 'replicas':
                obj['spec']['replicas'] = 2
            if drift == 'env':
                census.exporter([obj])['env'] = [{'name': 'OTHER', 'value': '1'}]
            if drift == 'annotation':
                obj['metadata']['annotations']['extra'] = 'changed'
        elif drift == 'service':
            obj['spec']['ports'][0]['port'] = 1234
        return json.dumps(obj)

    monkeypatch.setattr(census, 'kubectl', drifted)
    with pytest.raises(SystemExit, match='drift'):
        census.reconcile(mode, '' if mode == 'preflight' else '11')
    assert writes == []


LIVE_EXPORTER_ARGS = [
    '--monitoring.metrics-prefixes=loadbalancing.googleapis.com/https/backend_request_count',
    '--monitoring.filters=loadbalancing.googleapis.com/https/backend_request_count:resource.labels.x='
    '"custom-domains-api-omi-me-listend-49a4-be"',
    '--web.listen-address=:9255',
]


def _exporter_deployment(args, image='stackdriver-exporter:v0.19.0', chart='prometheus-stackdriver-exporter-4.13.0'):
    return {
        'kind': 'Deployment',
        'metadata': {'labels': {'helm.sh/chart': chart}},
        'spec': {'template': {'spec': {'containers': [{'image': image, 'args': list(args)}]}}},
    }


def _run_exporter_gate(tmp_path, rendered, live):
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    (tmp_path / 'rendered.yaml').write_text(yaml.safe_dump_all([{'kind': 'Service'}, rendered]))
    (tmp_path / 'live.yaml').write_text(yaml.safe_dump(live))
    (bin_dir / 'helm').write_text(
        f'#!/usr/bin/env bash\necho "$*" >> {tmp_path}/helm.log\ncat {tmp_path}/rendered.yaml\n'
    )
    (bin_dir / 'kubectl').write_text(
        f'#!/usr/bin/env bash\necho "$*" >> {tmp_path}/kubectl.log\ncat {tmp_path}/live.yaml\n'
    )
    for tool in ('helm', 'kubectl'):
        (bin_dir / tool).chmod(0o755)
    tools = tmp_path / 'runner' / 'adapter-tools' / 'bin'
    tools.mkdir(parents=True)
    (tools / 'python').write_text(f'#!/usr/bin/env bash\nexec {sys.executable} "$@"\n')
    (tools / 'python').chmod(0o755)
    review = tmp_path / 'review'
    review.mkdir()
    env = {
        **os.environ,
        'PATH': str(bin_dir) + os.pathsep + os.environ['PATH'],
        'RUNNER_TEMP': str(tmp_path / 'runner'),
        'ADAPTER_REVIEW_DIR': str(review),
        **_workflow()['jobs']['prometheus-adapter']['env'],
    }
    script = _adapter_steps()['Gate the LB exporter upgrade on its live render']['run']
    return subprocess.run(['bash', '-c', script], env=env, capture_output=True, text=True, cwd=ROOT)


def test_exporter_gate_accepts_a_filter_only_change(tmp_path) -> None:
    new_filter = (
        '--monitoring.filters=loadbalancing.googleapis.com/https/backend_request_count:resource.labels.x='
        'one_of("a","custom-domains-api-omi-me-listend-49a4-be")'
    )
    rendered = _exporter_deployment([*LIVE_EXPORTER_ARGS[:1], new_filter, *LIVE_EXPORTER_ARGS[2:]])
    result = _run_exporter_gate(tmp_path, rendered, _exporter_deployment(LIVE_EXPORTER_ARGS))
    assert result.returncode == 0, result.stderr
    assert 'one_of' in result.stdout
    helm_log = (tmp_path / 'helm.log').read_text()
    assert 'template prod-omi-prometheus-stackdriver-exporter' in helm_log
    assert '--version 4.13.0' in helm_log


@pytest.mark.parametrize(
    'rendered, live',
    [
        (_exporter_deployment([*LIVE_EXPORTER_ARGS, '--extra']), _exporter_deployment(LIVE_EXPORTER_ARGS)),
        (_exporter_deployment(LIVE_EXPORTER_ARGS, image='other'), _exporter_deployment(LIVE_EXPORTER_ARGS)),
        (
            _exporter_deployment(LIVE_EXPORTER_ARGS),
            _exporter_deployment(LIVE_EXPORTER_ARGS, chart='prometheus-stackdriver-exporter-4.8.3'),
        ),
        (
            _exporter_deployment([a for a in LIVE_EXPORTER_ARGS if not a.startswith('--monitoring.filters=')]),
            _exporter_deployment(LIVE_EXPORTER_ARGS),
        ),
    ],
    ids=('extra-arg', 'image', 'chart', 'no-listend-filter'),
)
def test_exporter_gate_holds_on_unreviewed_drift(tmp_path, rendered, live) -> None:
    result = _run_exporter_gate(tmp_path, rendered, live)
    assert result.returncode != 0
    assert 'HOLD' in result.stderr + result.stdout


@pytest.mark.parametrize('value, ok', [('14500m', True), ('1', True), ('132m', False), ('0', False)])
def test_adapter_upgrade_verify_requires_listend_samples(tmp_path, value, ok) -> None:
    env = _adapter_verify_env(tmp_path, LIVE_HPAS, ())
    env['ADAPTER_MODE'] = 'upgrade'
    kubectl = Path(env['PATH'].split(os.pathsep)[0]) / 'kubectl'
    kubectl.write_text(kubectl.read_text().replace('"value": "1"', f'"value": "{value}"'))
    script = _adapter_steps()['Verify adapter readiness and live HPA metrics']['run']
    result = subprocess.run(['bash', '-c', script], env=env, capture_output=True, text=True, cwd=ROOT)
    assert (result.returncode == 0) is ok, result.stderr
    if not ok:
        assert 'listend samples are missing' in result.stderr


def test_adapter_rollback_verify_skips_the_listend_value_check(tmp_path) -> None:
    env = _adapter_verify_env(tmp_path, LIVE_HPAS, ())
    env['ADAPTER_MODE'] = 'rollback'
    kubectl = Path(env['PATH'].split(os.pathsep)[0]) / 'kubectl'
    kubectl.write_text(kubectl.read_text().replace('"value": "1"', '"value": "0"'))
    script = _adapter_steps()['Verify adapter readiness and live HPA metrics']['run']
    result = subprocess.run(['bash', '-c', script], env=env, capture_output=True, text=True, cwd=ROOT)
    assert result.returncode == 0, result.stderr


RULE_NAMES = [
    'globalrules.monitoring.googleapis.com/omi-queue-flow',
    'globalrules.monitoring.googleapis.com/omi-batch-firestore-cost',
]


def test_recording_rules_job_runs_alone_on_the_reviewed_main_sha() -> None:
    job = _workflow()['jobs']['recording-rules']
    assert job['if'] == (
        "github.event_name == 'workflow_dispatch' && github.ref == 'refs/heads/main'"
        " && inputs.environment == 'prod' && inputs.scope == 'recording-rules'"
        " && inputs.pager_only != true && inputs.adapter_only != true && inputs.adapter_rollback_revision == ''"
        " && inputs.sync_sha == github.sha && inputs.sync_revision == ''"
    )
    assert job['environment'] == 'prod'
    for path, name in zip(('queue-flow/recording-rules.json', 'batch-cost/recording-rules.yaml'), RULE_NAMES):
        manifest = yaml.safe_load((ROOT / 'backend/charts/monitoring' / path).read_text())
        assert (manifest['kind'], manifest['metadata']['name']) == ('GlobalRules', name.split('/')[1])


@pytest.mark.parametrize(
    'mode,found,diff_exit,ok,write',
    [
        ('preflight', RULE_NAMES, 0, True, None),
        ('preflight', RULE_NAMES, 1, True, None),
        ('preflight', RULE_NAMES, 2, False, None),
        ('apply', RULE_NAMES, 0, True, 'apply'),
        ('rollback', RULE_NAMES, 0, True, 'delete'),
        ('apply', RULE_NAMES + ['clusterrole.rbac.authorization.k8s.io/extra'], 0, False, None),
        ('apply', RULE_NAMES[:1], 0, False, None),
        ('apply', [RULE_NAMES[0], 'globalrules.monitoring.googleapis.com/other'], 0, False, None),
        ('other', RULE_NAMES, 0, False, None),
    ],
)
def test_recording_rules_writes_only_the_two_named_objects(tmp_path, mode, found, diff_exit, ok, write) -> None:
    (tmp_path / 'found').write_text('\n'.join(found) + '\n')
    kubectl = tmp_path / 'kubectl'
    kubectl.write_text(
        '#!/usr/bin/env bash\n'
        'echo "$*" >> "$TMP/log"\n'
        'case "$3" in create) cat "$TMP/found" ;; diff) exit "$DIFF_EXIT" ;; esac\n'
    )
    kubectl.chmod(0o755)
    job = _workflow()['jobs']['recording-rules']
    env = {
        'PATH': f"{tmp_path}:{os.environ['PATH']}",
        'TMP': str(tmp_path),
        'DIFF_EXIT': str(diff_exit),
        'MODE': mode,
        'PROD_CONTEXT': job['env']['PROD_CONTEXT'],
    }
    result = subprocess.run(['bash', '-c', job['steps'][-1]['run']], env=env, cwd=ROOT, capture_output=True, text=True)
    assert (result.returncode == 0) is ok, result.stderr
    writes = [line for line in (tmp_path / 'log').read_text().splitlines() if line.split()[2] in ('apply', 'delete')]
    assert [line.split()[2] for line in writes] == ([write] if write else [])
    if write == 'delete':
        assert writes[0].split()[3:] == ['--ignore-not-found', *RULE_NAMES]
