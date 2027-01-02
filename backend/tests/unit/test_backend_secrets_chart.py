"""GMP's app-namespace token must follow the application's Secret Manager source."""

import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]


def _listen_private(doc):
    return doc['metadata']['name'].endswith('-omi-backend-listen-private-env')


def _render_backend_secrets(stage, tmp_path, remote_key=None, include_metrics=True):
    helm = shutil.which('helm')
    if helm is None:
        pytest.skip('helm is not installed')
    chart = ROOT / 'backend/charts/backend-secrets'
    values = yaml.safe_load((chart / f'{stage}_omi_backend_secrets_values.yaml').read_text())
    metrics_source = next(
        item for item in values['externalSecret']['secretKeys'] if item['secretKey'] == 'METRICS_SECRET'
    )
    assert metrics_source['remoteKey'] == 'METRICS_SECRET'
    if remote_key is not None:
        metrics_source['remoteKey'] = remote_key
    if not include_metrics:
        values['externalSecret']['secretKeys'].remove(metrics_source)
    values_file = tmp_path / 'values.yaml'
    values_file.write_text(yaml.safe_dump(values))
    result = subprocess.run(
        [
            helm,
            'template',
            f'{stage}-omi-backend-secrets',
            str(chart),
            '--namespace',
            f'{stage}-omi-backend',
            '-f',
            str(values_file),
            '--set',
            'gke.projectID=synthetic-project,gke.clusterLocation=synthetic-region,gke.clusterName=synthetic-cluster',
            '--set-string',
            'gsa.name=synthetic-eso@synthetic-project.iam.gserviceaccount.com',
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    resources = [doc for doc in yaml.safe_load_all(result.stdout) if doc]
    return resources, values


@pytest.mark.parametrize('stage', ['dev', 'prod'])
def test_trigger_stream_key_is_pinned_only_in_prod(stage, tmp_path):
    resources, values = _render_backend_secrets(stage, tmp_path)
    app = next(
        doc
        for doc in resources
        if doc['kind'] == 'ExternalSecret' and doc['metadata']['name'] == values['externalSecret']['name']
    )
    refs = [item['remoteRef'] for item in app['spec']['data'] if item['secretKey'] == 'PUSHER_SHARED_SECRET']
    assert refs == ([{'key': 'PUSHER_SHARED_SECRET', 'version': '1'}] if stage == 'prod' else [])


def test_prod_app_excludes_service_account_keys(tmp_path):
    resources, values = _render_backend_secrets('prod', tmp_path)
    app = next(
        doc
        for doc in resources
        if doc['kind'] == 'ExternalSecret' and doc['metadata']['name'] == values['externalSecret']['name']
    )
    keys = {item['secretKey'] for item in app['spec']['data']}
    assert keys.isdisjoint({'SERVICE_ACCOUNT_JSON', 'GOOGLE_APPLICATION_CREDENTIALS'})


def test_prod_go_batch_allowlist_matches_cloud_run_version(tmp_path):
    resources, values = _render_backend_secrets('prod', tmp_path)
    app = next(
        doc
        for doc in resources
        if doc['kind'] == 'ExternalSecret' and doc['metadata']['name'] == values['externalSecret']['name']
    )
    refs = [item['remoteRef'] for item in app['spec']['data'] if item['secretKey'] == 'GO_BATCH_SESSION_UID_ALLOWLIST']
    assert refs == [{'key': 'go-batch-session-uid-allowlist', 'version': '1'}]


@pytest.mark.parametrize('stage', ['dev', 'prod'])
@pytest.mark.parametrize('remote_key', [None, 'synthetic-rotated-metrics-source'])
def test_metrics_scrape_token_render(stage, remote_key, tmp_path):
    resources, values = _render_backend_secrets(stage, tmp_path, remote_key)
    externals = [doc for doc in resources if doc['kind'] == 'ExternalSecret' and not _listen_private(doc)]
    assert len(externals) == 2
    app = next(doc for doc in externals if doc['metadata']['name'] == values['externalSecret']['name'])
    scrape = next(doc for doc in externals if doc['metadata']['name'] == 'metrics-scrape-token-store')
    store = next(doc for doc in resources if doc['kind'] == 'SecretStore')
    assert scrape['apiVersion'] == app['apiVersion'] == 'external-secrets.io/v1beta1'
    assert scrape['metadata']['namespace'] == f'{stage}-omi-backend'
    assert scrape['spec']['refreshInterval'] == app['spec']['refreshInterval'] == '1h'
    assert (
        scrape['spec']['secretStoreRef']
        == app['spec']['secretStoreRef']
        == {
            'kind': 'SecretStore',
            'name': store['metadata']['name'],
        }
    )
    assert scrape['spec']['target'] == {'name': 'metrics-scrape-token', 'creationPolicy': 'Owner'}
    app_token = next(item for item in app['spec']['data'] if item['secretKey'] == 'METRICS_SECRET')
    assert scrape['spec']['data'] == [{'secretKey': 'token', 'remoteRef': app_token['remoteRef']}]
    assert app_token['remoteRef']['key'] == (remote_key or 'METRICS_SECRET')
    assert not any(doc['kind'] == 'Secret' for doc in resources)


@pytest.mark.parametrize('stage', ['dev', 'prod'])
def test_metrics_scrape_token_absent_without_metrics_secret(stage, tmp_path):
    resources, values = _render_backend_secrets(stage, tmp_path, include_metrics=False)
    externals = [doc for doc in resources if doc['kind'] == 'ExternalSecret' and not _listen_private(doc)]
    assert len(externals) == 1
    assert externals[0]['metadata']['name'] == values['externalSecret']['name']
    assert not any(doc['metadata']['name'] == 'metrics-scrape-token-store' for doc in externals)


@pytest.mark.parametrize('stage', ['dev', 'prod'])
def test_metrics_scrape_secret_cross_chart_contract(stage, tmp_path):
    resources, _ = _render_backend_secrets(stage, tmp_path)
    scrape = next(
        doc
        for doc in resources
        if doc['kind'] == 'ExternalSecret' and doc['metadata']['name'] == 'metrics-scrape-token-store'
    )
    target_name = scrape['spec']['target']['name']
    for chart, suffix in [('pusher', 'pusher'), ('backend-listen', 'backend_listen')]:
        chart_dir = ROOT / 'backend/charts' / chart
        result = subprocess.run(
            [
                shutil.which('helm'),
                'template',
                f'{stage}-omi-{chart}',
                str(chart_dir),
                '--namespace',
                f'{stage}-omi-backend',
                '-f',
                str(chart_dir / f'{stage}_omi_{suffix}_values.yaml'),
                '--set-string',
                'image.tag=synthetic',
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
        serving = [doc for doc in yaml.safe_load_all(result.stdout) if doc]
        monitors = [doc for doc in serving if doc['kind'] == 'PodMonitoring']
        roles = [doc for doc in serving if doc['kind'] == 'Role']
        expected_names = {f'{stage}-omi-{chart}'}
        if stage == 'prod':
            expected_names.add(f'{stage}-omi-{chart}-bulk')
        assert {m['metadata']['name'] for m in monitors} == expected_names
        assert len(roles) == 1
        for monitor in monitors:
            for endpoint in monitor['spec']['endpoints']:
                assert endpoint['authorization']['credentials']['secret']['name'] == target_name
        for role in roles:
            for rule in role['rules']:
                assert rule['resourceNames'] == [target_name]


@pytest.mark.parametrize('stage', ['dev', 'prod'])
def test_listen_private_env_is_a_dedicated_prod_only_secret(stage, tmp_path):
    resources, _ = _render_backend_secrets(stage, tmp_path)
    private = [doc for doc in resources if doc['kind'] == 'ExternalSecret' and _listen_private(doc)]
    if stage == 'dev':
        assert private == []
        return
    (doc,) = private
    # The targeted migration apply must leave the resource adoptable by Helm.
    assert doc['metadata']['labels']['app.kubernetes.io/managed-by'] == 'Helm'
    assert doc['metadata']['annotations'] == {
        'meta.helm.sh/release-name': 'prod-omi-backend-secrets',
        'meta.helm.sh/release-namespace': 'prod-omi-backend',
    }
    spec = doc['spec']
    # One Secret Manager JSON document -> its own Kubernetes Secret, never the
    # shared backend secret that other workloads load whole through envFrom.
    assert spec['dataFrom'] == [{'extract': {'key': 'LISTEN_PRIVATE_ENV'}}]
    assert 'data' not in spec
    assert spec['target']['name'] == 'prod-omi-backend-listen-private-env'
    assert spec['target']['name'] != 'prod-omi-backend-secrets'
    assert spec['target']['deletionPolicy'] == 'Retain'
    # Synced only on spec change or force-sync: a new version waits for the audited restart.
    assert spec['refreshInterval'] == '0s'
    assert spec['secretStoreRef'] == {'name': 'backend-secrets-store', 'kind': 'SecretStore'}
    listen = yaml.safe_load((ROOT / 'backend/charts/backend-listen/prod_omi_backend_listen_values.yaml').read_text())
    assert listen['privateSecretEnv']['secretName'] == spec['target']['name']
