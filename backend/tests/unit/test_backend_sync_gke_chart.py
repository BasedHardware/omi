"""backend-sync GKE chart: env comes from the Cloud Run sources, and installing it serves nothing."""

from pathlib import Path
import shutil
import subprocess

import pytest
import yaml

from scripts import render_backend_sync_gke as renderer

CHART = Path(__file__).resolve().parents[2] / 'charts' / 'backend-sync'
SHA = 'a' * 40


def _supplied() -> dict[str, str]:
    """Stand-ins for exactly the settings no checked-in source holds."""
    with pytest.raises(ValueError, match='no source for: ') as refused:
        renderer.render(SHA, {'tag': 'abc'}, {})
    return {name: 'synthetic' for name in str(refused.value).removeprefix('no source for: ').split(', ')}


def _values(environ=None):
    return renderer.render(SHA, {'tag': 'abc'}, _supplied() if environ is None else environ)


def test_render_refuses_while_any_setting_has_no_source():
    supplied = _supplied()
    assert 'SYNC_DISPATCH_MODE' in supplied
    supplied.pop('SYNC_DISPATCH_MODE')
    with pytest.raises(ValueError, match='SYNC_DISPATCH_MODE'):
        _values(supplied)


def test_every_cloud_run_binding_lands_once_and_ops_values_win():
    values = _values()
    env = {entry['name']: entry for entry in values['env']}
    assert len(env) == len(values['env'])
    prod = renderer.normalize_runtime_manifest(renderer._load(renderer.DEFAULT_MANIFEST))['environments']['prod']
    service = prod['cloud_run']['services']['backend-sync']
    ops = renderer._load(renderer.OPS)['cloud_run']['backend-sync']
    live_only = {
        name
        for name, services in renderer._load(renderer.LIVE_ONLY)['prod']['manifest'].items()
        if 'backend-sync' in services
    }
    expected = set(service['env']) | set(service['secrets']) | set(ops['env']) | live_only
    assert set(env) == expected - renderer.NOT_ON_GKE - set(renderer.KEY_CREDENTIAL_ENV_NAMES)
    for name, value in ops['env'].items():
        assert env[name] == {'name': name, 'value': value}
    assert values['memory'] == ops['memory']
    assert env['OMI_LLM_GATEWAY_URL']['value'].endswith('.svc.cluster.local:8080')


def test_secret_values_are_references_only():
    env = {entry['name']: entry for entry in _values()['env']}
    for name in ('ENCRYPTION_SECRET', 'OPENAI_API_KEY', 'REDIS_DB_PASSWORD', 'ADMIN_KEY'):
        assert 'secretKeyRef' in env[name]['valueFrom'], name


def test_cohort_lists_are_not_borrowed_from_listen():
    assert 'DREAM_AGENT_UID_ALLOWLIST' in _supplied()


def _template(tmp_path, *arguments):
    helm = shutil.which('helm')
    if helm is None:
        pytest.skip('Helm unavailable; render check runs on the packaging host')
    return subprocess.run(
        [helm, 'template', 'prod-omi-backend-sync', str(CHART), '-f', str(CHART / 'prod_omi_backend_sync_values.yaml')]
        + list(arguments),
        capture_output=True,
        text=True,
    )


def test_chart_refuses_to_render_without_generated_env(tmp_path):
    assert _template(tmp_path).returncode != 0


def test_chart_installs_idle_with_no_route_and_a_safe_drain(tmp_path):
    rendered = tmp_path / 'rendered.yaml'
    rendered.write_text(yaml.safe_dump(_values()), encoding='utf-8')
    result = _template(tmp_path, '-f', str(rendered))
    assert result.returncode == 0, result.stderr
    documents = {doc['kind']: doc for doc in yaml.safe_load_all(result.stdout) if doc}
    assert {'Ingress', 'HorizontalPodAutoscaler', 'Gateway', 'HTTPRoute'}.isdisjoint(documents)
    deployment = documents['Deployment']['spec']
    assert deployment['replicas'] == 0
    pod = deployment['template']['spec']
    container = pod['containers'][0]
    assert container['resources']['requests']['memory'] == container['resources']['limits']['memory'] == '6Gi'
    names = [entry['name'] for entry in container['env']]
    assert len(names) == len(set(names))
    env = {entry['name']: entry.get('value') for entry in container['env']}
    assert env['K_SERVICE'] == 'backend-sync'
    assert env['HTTP_MAX_IN_FLIGHT'] == '20'
    assert env['K_REVISION'] == documents['Deployment']['spec']['template']['metadata']['labels']['revision_name']
    chart = yaml.safe_load((CHART / 'values.yaml').read_text(encoding='utf-8'))
    drain = chart['preStopSleepSeconds'] + 60
    assert pod['terminationGracePeriodSeconds'] > drain
    assert chart['backendService']['drainingTimeoutSec'] >= drain
    assert chart['backendService']['timeoutSec'] > 1710
