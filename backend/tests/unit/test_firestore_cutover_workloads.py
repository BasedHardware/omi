"""SCA-6184: every workload that reads or writes prod Firestore moves to the listed database by config alone.

Each workload's env is read from the config that deploys it (runtime_env.yaml for Cloud Run, the GKE chart
values, the batch-pipeline-worker chart render, the messaging job spec), the cutover setting from the PR's
table is applied, and every client seam is built. A client on the production project must land on the listed
database; any other client is a dev-local client and must stay on its own default database.
Without the cutover setting, clients targeting the production project must refuse to start.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import google.auth
import pytest
import yaml

from database import _client
from database import google_credentials
from utils import staging_fence

BACKEND = Path(__file__).resolve().parents[2]
SAFE_LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)
PROD = 'based-hardware'
TARGET = 'omi-uc1'
PROD_SWITCH = 'FIRESTORE_DATABASE_ID'
DEV_SWITCH = _client.DATA_PLANE_DATABASE_ENV

# Every input the client seams read. Anything else in a workload's env does not affect which client is built.
_SEAM_ENV = (
    'FIRESTORE_DATABASE_ID',
    DEV_SWITCH,
    'OMI_CUSTOMER_DATA_PROJECT',
    'OMI_FIRESTORE_DATA_PLANE_PROJECT',
    'LLM_GATEWAY_IDEMPOTENCY_CUSTOMER_PROJECT',
    'GOOGLE_CLOUD_PROJECT',
    'GCLOUD_PROJECT',
    'SERVICE_ACCOUNT_JSON',
    'GOOGLE_APPLICATION_CREDENTIALS',
    'FIREBASE_AUTH_CREDENTIALS_PATH',
    'FIRESTORE_EMULATOR_HOST',
    'OMI_DEPLOYMENT',
    'K_SERVICE',
    'APP_NAME',
)


def _values(env) -> dict[str, str]:
    """Literal env values; secret references are recorded by name with a placeholder."""
    out: dict[str, str] = {}
    if isinstance(env, dict):
        for name, entry in env.items():
            out[name] = str(entry.get('value', '') if isinstance(entry, dict) else entry)
    else:
        for entry in env or []:
            out[entry['name']] = str(entry['value']) if 'value' in entry else '<secret>'
    return out


def _runtime_env_workloads(environment: str) -> dict[str, dict[str, str]]:
    spec = yaml.load((BACKEND / 'deploy' / 'runtime_env.yaml').read_text(), Loader=SAFE_LOADER)['environments'][
        environment
    ]
    found: dict[str, dict[str, str]] = {}
    cloud_run = spec['cloud_run']
    for kind in ('services', 'jobs'):
        for name, workload in cloud_run[kind].items():
            env = _values(workload.get('env'))
            env.update({secret: '<secret>' for secret in workload.get('secrets') or {}})
            env.setdefault('K_SERVICE', name)
            found[f'cloud_run/{name}'] = env
    desktop = _values(spec['desktop_backend'].get('env'))
    desktop.update({secret: '<secret>' for secret in spec['desktop_backend'].get('secrets') or {}})
    desktop['K_SERVICE'] = 'desktop-backend'
    found['cloud_run/desktop-backend'] = desktop
    return found


def _gke_chart_workloads(environment: str) -> dict[str, dict[str, str]]:
    found = {}
    for chart, values in (
        ('backend-listen', 'omi_backend_listen'),
        ('pusher', 'omi_pusher'),
        ('llm-gateway', 'omi_llm_gateway'),
    ):
        path = BACKEND / 'charts' / chart / f'{environment}_{values}_values.yaml'
        found[f'gke/{chart}'] = _values(yaml.load(path.read_text(), Loader=SAFE_LOADER)['env'])
    return found


def _batch_worker_workloads(environment: str, setting: str | None, value: str = TARGET) -> dict[str, dict[str, str]]:
    helm = shutil.which('helm')
    if helm is None:
        pytest.skip('Helm unavailable; render check runs on the packaging host')
    chart = BACKEND / 'charts' / 'batch-pipeline-worker'
    arguments = [
        helm,
        'template',
        f'{environment}-omi-batch-pipeline-worker',
        str(chart),
        '--namespace',
        f'{environment}-omi-backend',
        '-f',
        str(chart / f'{environment}_omi_batch-pipeline-worker_values.yaml'),
        '--set-string',
        'image.digest=sha256:' + 'a' * 64,
    ]
    if setting:
        arguments += ['--set-string', f'{setting}={value}']
    result = subprocess.run(arguments, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    found = {}
    for doc in yaml.load_all(result.stdout, Loader=SAFE_LOADER):
        if not doc or doc.get('kind') not in ('Deployment', 'CronJob'):
            continue
        spec = doc['spec']
        pod = (spec.get('jobTemplate') or {}).get('spec', spec)['template']['spec']
        for container in pod['containers']:
            env = _values(container.get('env'))
            if 'OMI_FIRESTORE_DATA_PLANE_PROJECT' in env:
                found[f'gke/{doc["metadata"]["name"]}/{container["name"]}'] = env
    assert found
    return found


def _messaging_job() -> dict[str, dict[str, str]]:
    job = json.loads((BACKEND / 'deploy' / 'messaging' / 'maintenance-job.json').read_text())
    container = job['template']['template']['containers'][0]
    env = {entry['name']: entry.get('value', '<secret>') for entry in container['env']}
    return {'cloud_run/messaging-maintenance-job': env}


def _configured_workloads(environment: str) -> dict[str, dict[str, str]]:
    """Each workload's env exactly as the repository configures it."""
    found = {**_runtime_env_workloads(environment), **_gke_chart_workloads(environment)}
    if environment == 'prod':
        found.update(_messaging_job())
    found.update(_batch_worker_workloads(environment, None))
    return found


def _workloads(environment: str, switched: bool) -> dict[str, dict[str, str]]:
    """Each workload's env with the cutover setting forced on (``switched``) or stripped back to (default)."""
    switch = PROD_SWITCH if environment == 'prod' else DEV_SWITCH
    found = {**_runtime_env_workloads(environment), **_gke_chart_workloads(environment)}
    if environment == 'prod':
        found.update(_messaging_job())
    for env in found.values():
        if switched:
            env[switch] = TARGET
        else:
            env.pop(switch, None)
    chart_setting = 'firestoreDatabaseId' if environment == 'prod' else 'firestoreDataPlaneDatabaseId'
    found.update(_batch_worker_workloads(environment, chart_setting, TARGET if switched else ''))
    return found


@pytest.mark.parametrize('environment', ['prod', 'dev'])
def test_every_workload_is_configured_on_the_listed_db(environment):
    """SCA-6184 cutover: the repository config itself selects the listed database for every workload."""
    switch = PROD_SWITCH if environment == 'prod' else DEV_SWITCH
    other = DEV_SWITCH if environment == 'prod' else PROD_SWITCH
    for name, env in _configured_workloads(environment).items():
        assert env.get(switch) == TARGET, (environment, name)
        assert other not in env, (environment, name)


class _FakeClient:
    def __init__(self, **kwargs):
        self.kwargs = kwargs


def _build_every_seam(monkeypatch, env: dict[str, str]) -> list[dict]:
    """Build the default, customer, data-plane and pinned clients the way the workload's process would."""
    for name in _SEAM_ENV:
        monkeypatch.delenv(name, raising=False)
    for name in _SEAM_ENV:
        if name not in env:
            continue
        value = env[name]
        if name == 'SERVICE_ACCOUNT_JSON':
            # A mounted key names its own project; the production key names the production project.
            value = json.dumps({'project_id': PROD})
        monkeypatch.setenv(name, value)
    staging_fence.reset_for_tests()
    monkeypatch.setattr(_client.firestore, 'Client', _FakeClient)
    monkeypatch.setattr(_client, '_firestore_client', None)
    monkeypatch.setattr(google_credentials, '_write_credentials_file', lambda raw: None)
    # Dev compute can derive its project from the attached identity rather than an env var.
    monkeypatch.setattr(google.auth, 'default', lambda: (None, 'based-hardware-dev'))
    from google.oauth2 import service_account

    monkeypatch.setattr(service_account.Credentials, 'from_service_account_info', lambda info: object())

    clients = [_client._build_firestore_client(), _client._build_customer_firestore_client()]
    clients.append(_client._build_data_plane_firestore_client())
    for name in ('OMI_FIRESTORE_DATA_PLANE_PROJECT', 'LLM_GATEWAY_IDEMPOTENCY_CUSTOMER_PROJECT'):
        if env.get(name):
            clients.append(_client._build_pinned_data_plane_firestore_client(env[name]))
    staging_fence.reset_for_tests()
    return [client.kwargs for client in clients]


def _on_prod_project(kwargs: dict, env: dict[str, str]) -> bool:
    """Whether the client talks to the production project; a bare client resolves GOOGLE_CLOUD_PROJECT."""
    project = kwargs.get('project') or env.get('GOOGLE_CLOUD_PROJECT') or env.get('GCLOUD_PROJECT')
    return project == PROD


@pytest.mark.parametrize('environment', ['prod', 'dev'])
def test_every_workload_builds_its_prod_clients_on_the_listed_db_when_switched(monkeypatch, environment):
    workloads = _workloads(environment, switched=True)
    for name, env in workloads.items():
        built = _build_every_seam(monkeypatch, env)
        prod_clients = [kwargs for kwargs in built if _on_prod_project(kwargs, env)]
        assert prod_clients, f'{name} builds no client on the production project'
        for kwargs in built:
            if _on_prod_project(kwargs, env):
                assert kwargs.get('project') == PROD, f'{name}: a bare client on prod cannot select a database'
                assert kwargs.get('database') == TARGET, (name, kwargs)
            else:
                # Dev-local state (compute project) keeps its own default database.
                assert environment == 'dev', (name, kwargs)
                assert 'database' not in kwargs, (name, kwargs)


@pytest.mark.parametrize('environment', ['prod', 'dev'])
def test_every_workload_refuses_production_firestore_without_a_named_database(monkeypatch, environment):
    for env in _workloads(environment, switched=False).values():
        with pytest.raises(RuntimeError, match='requires FIRESTORE_DATABASE_ID'):
            _build_every_seam(monkeypatch, env)


def test_data_plane_switch_retargets_only_prod_project_clients(monkeypatch):
    monkeypatch.delenv('OMI_DEPLOYMENT', raising=False)
    monkeypatch.delenv('FIRESTORE_DATABASE_ID', raising=False)
    monkeypatch.setenv(DEV_SWITCH, TARGET)
    staging_fence.reset_for_tests()
    assert _client._firestore_database_id(PROD) == TARGET
    assert _client._firestore_database_id('based-hardware-dev') is None
    assert _client._firestore_database_id(None) is None
    staging_fence.reset_for_tests()


@pytest.mark.parametrize(
    'data_plane,database,message',
    [
        ('omi-uc2', None, 'restricted'),
        ('staging', None, 'restricted'),
        (TARGET, 'staging', 'different databases'),
    ],
)
def test_data_plane_switch_refuses_unlisted_or_conflicting_databases(monkeypatch, data_plane, database, message):
    monkeypatch.delenv('OMI_DEPLOYMENT', raising=False)
    monkeypatch.setenv(DEV_SWITCH, data_plane)
    if database:
        monkeypatch.setenv('FIRESTORE_DATABASE_ID', database)
    else:
        monkeypatch.delenv('FIRESTORE_DATABASE_ID', raising=False)
    staging_fence.reset_for_tests()
    for project in (PROD, 'based-hardware-dev'):
        with pytest.raises(RuntimeError, match=message):
            _client._firestore_database_id(project)
    staging_fence.reset_for_tests()


def test_data_plane_switch_agrees_with_the_prod_switch(monkeypatch):
    monkeypatch.delenv('OMI_DEPLOYMENT', raising=False)
    monkeypatch.setenv(DEV_SWITCH, TARGET)
    monkeypatch.setenv('FIRESTORE_DATABASE_ID', TARGET)
    staging_fence.reset_for_tests()
    assert _client._firestore_database_id(PROD) == TARGET
    # Dev must not set FIRESTORE_DATABASE_ID: even an agreeing value still retargets dev-local clients, which refuse it.
    with pytest.raises(RuntimeError, match='restricted'):
        _client._firestore_database_id('based-hardware-dev')
    staging_fence.reset_for_tests()


def test_staging_fence_refuses_the_data_plane_switch():
    env = {'OMI_DEPLOYMENT': 'staging', DEV_SWITCH: TARGET}
    assert ('database', DEV_SWITCH) in staging_fence.staging_violations(env)
    for unset in ({'OMI_DEPLOYMENT': 'staging'}, {'OMI_DEPLOYMENT': 'staging', DEV_SWITCH: '(default)'}):
        assert ('database', DEV_SWITCH) not in staging_fence.staging_violations(unset)


def test_workerd_admits_the_same_named_databases_as_the_python_clients():
    """workerd keeps its own copy of the allowlist; a database added to one runtime must reach the other."""
    source = (BACKEND.parent / 'backend-go' / 'cmd' / 'workerd' / 'config.go').read_text()
    project = re.search(r'const prodFirestoreProject = "([^"]+)"', source)
    names = re.search(r'var prodNamedDatabases = map\[string\]bool\{([^}]*)\}', source)
    assert project and names, 'workerd allowlist moved; update this check'
    assert project.group(1) == staging_fence.PROD_FIRESTORE_PROJECT
    assert set(re.findall(r'"([^"]+)":\s*true', names.group(1))) == set(staging_fence.PROD_NAMED_DATABASES)


def test_batch_worker_chart_refuses_the_prod_switch_in_dev():
    helm = shutil.which('helm')
    if helm is None:
        pytest.skip('Helm unavailable; render check runs on the packaging host')
    chart = BACKEND / 'charts' / 'batch-pipeline-worker'
    result = subprocess.run(
        [
            helm,
            'template',
            'dev-omi-batch-pipeline-worker',
            str(chart),
            '--namespace',
            'dev-omi-backend',
            '-f',
            str(chart / 'dev_omi_batch-pipeline-worker_values.yaml'),
            '--set-string',
            'image.digest=sha256:' + 'a' * 64,
            '--set-string',
            f'firestoreDatabaseId={TARGET}',
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0 and 'firestoreDataPlaneDatabaseId' in result.stderr


_DEV_DATABASE = "${{ vars.FIRESTORE_DATABASE_ID || '(default)' }}"
_MIXED_DATABASE = (
    "${{ github.event.inputs.environment == 'prod' && 'omi-uc1' || vars.FIRESTORE_DATABASE_ID || '(default)' }}"
)


def test_index_gates_and_reconcilers_follow_the_database_variable():
    """Production checks omi-uc1 and development retains its existing database selection."""
    workflows = BACKEND.parent / '.github' / 'workflows'
    gates = 0
    loader = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)
    for path in sorted(workflows.glob('*.yml')):
        text = path.read_text()
        if '/actions/firestore-readiness' not in text:  # parse only the gate workflows (CPU-time guard)
            continue
        for job in (yaml.load(text, Loader=loader).get('jobs') or {}).values():
            steps = job.get('steps') or []
            for idx, step in enumerate(steps):
                if str(step.get('uses', '')).endswith('/actions/firestore-readiness'):
                    gates += 1
                    expected = {
                        'prod': 'omi-uc1',
                        "${{ github.event_name == 'workflow_run' && 'pusher-prod-auto' || 'prod' }}": 'omi-uc1',
                        'development': _DEV_DATABASE,
                    }.get(job['environment'], _MIXED_DATABASE)
                    assert step['with'].get('database') == expected, (path.name, step.get('name'))
                    # Ensure the workflow sparse-checkout staging .github/firestore-workflow includes runtime_env.yaml
                    # so expected_prod_manifest_database() reads the real prod manifest instead of failing closed.
                    checkout_steps = [
                        s
                        for s in steps[:idx]
                        if str(s.get('uses', '')).startswith('actions/checkout@')
                        and (s.get('with') or {}).get('path') == '.github/firestore-workflow'
                    ]
                    assert checkout_steps, (path.name, step.get('name'), 'missing .github/firestore-workflow checkout')
                    sparse = str((checkout_steps[-1].get('with') or {}).get('sparse-checkout', ''))
                    cone_mode = (checkout_steps[-1].get('with') or {}).get('sparse-checkout-cone-mode', True)
                    entries = [line.strip() for line in sparse.splitlines() if line.strip()]
                    assert 'backend/deploy' in entries, (
                        path.name,
                        step.get('name'),
                        'sparse-checkout missing cone-compatible backend/deploy directory',
                    )
                    if cone_mode is not False:
                        assert all(not entry.endswith(('.yaml', '.yml', '.py', '.json')) for entry in entries), (
                            path.name,
                            step.get('name'),
                            'cone-mode sparse-checkout entries must be directories, not file paths',
                        )
    assert gates >= 16
    indexes = yaml.load((workflows / 'gcp_firestore_indexes.yml').read_text(), Loader=loader)
    for job_name, database in {
        'reconcile_composite_indexes': _MIXED_DATABASE,
        'reconcile_development_composite_indexes': _DEV_DATABASE,
        'apply_field_exemptions': TARGET,
    }.items():
        commands = [step.get('run', '') for step in indexes['jobs'][job_name]['steps']]
        commands = [command for command in commands if '--project "${{ vars.RUNTIME_GCP_PROJECT_ID }}"' in command]
        assert commands
        for command in commands:
            assert command.count(f'--database "{database}"') == command.count(
                '--project "${{ vars.RUNTIME_GCP_PROJECT_ID }}"'
            )


def test_reconcilers_fail_closed_when_prod_database_disagrees_with_manifest(monkeypatch, tmp_path):
    """SCA-6184 (panel F2): prod index gates and reconcilers refuse '(default)' when manifest targets omi-uc1."""
    from scripts import reconcile_firestore_field_exemptions as field_reconciler
    from scripts import reconcile_firestore_indexes as index_reconciler

    assert index_reconciler.expected_prod_manifest_database() == TARGET
    with pytest.raises(FileNotFoundError, match='backend/deploy'):
        index_reconciler.expected_prod_manifest_database(tmp_path / 'missing-runtime-env.yaml')
    index_reconciler.validate_database_against_prod_manifest('based-hardware', TARGET)
    with pytest.raises(ValueError, match='does not match prod manifest'):
        index_reconciler.validate_database_against_prod_manifest('based-hardware', '(default)')

    # CLI entrypoints reject a mismatched --database before touching gcloud.
    monkeypatch.setattr(
        'sys.argv',
        ['reconcile_firestore_indexes.py', '--project', 'based-hardware', '--database', '(default)', '--check-only'],
    )
    assert index_reconciler.main() == 1

    monkeypatch.setattr(
        'sys.argv',
        [
            'reconcile_firestore_field_exemptions.py',
            '--project',
            'based-hardware',
            '--database',
            '(default)',
            '--check-only',
        ],
    )
    assert field_reconciler.main() == 1


@pytest.mark.parametrize('invalid_database', [None, '(default)', _DEV_DATABASE])
def test_workflow_validators_reject_legacy_prod_readiness_database(invalid_database):
    """SCA-6184 (panel F2): workflow validation rejects omitted or hardcoded '(default)' readiness gate database."""
    from scripts import firestore_workflow_policy as policy
    from scripts.runtime_env_validation import workflows as workflow_validator

    loader = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)
    workflow_path = BACKEND.parent / '.github' / 'workflows' / 'gcp_backend.yml'
    parsed = yaml.load(workflow_path.read_text(), Loader=loader)
    steps = parsed['jobs']['firestore_readiness']['steps']
    gate = next(s for s in steps if str(s.get('uses', '')).endswith('/actions/firestore-readiness'))
    if invalid_database is None:
        del gate['with']['database']
    else:
        gate['with']['database'] = invalid_database
    violations = policy.workflow_gate_violations(
        yaml.dump(parsed), name=workflow_path.name, dockerfiles=policy._runtime_images(BACKEND.parent)
    )
    assert any('must use the runtime database' in violation for violation in violations)
    errors = workflow_validator._validate_firestore_readiness_workflow_contract(
        str(workflow_path), parsed, workflow_root=BACKEND.parent
    )
    assert errors, 'expected validator to reject hardcoded (default) database on firestore-readiness'
