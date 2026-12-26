"""The strongest local lease proofs must have an automatic CI caller."""

from functools import lru_cache
import os
from pathlib import Path
import subprocess
import yaml
import pytest

ROOT = Path(__file__).resolve().parents[3]


def test_transaction_and_lifecycle_proofs_are_in_the_emulator_ci_lane():
    runner = (ROOT / 'backend/scripts/run-emulator-proofs.sh').read_text()
    workflow = yaml.safe_load((ROOT / '.github/workflows/backend-emulator-proofs.yml').read_text())
    # YAML 1.1 parses Actions' unquoted `on` as True.
    events = workflow.get('on', workflow.get(True))
    files = [
        'backend/tests/integration/test_record_custody_append_emulator.py',
        'backend/tests/unit/test_record_seal_nojob_emulator.py',
    ]
    # The proof scope list lives with the scope resolver, not in the trigger.
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        'backend_unit_scope', ROOT / '.github/actions/ci-tier/backend_unit_scope.py'
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    paths = list(module.PATH_PRESETS['emulator-proofs'])
    assert 'paths' not in events['pull_request']  # the scope job decides; a filter would drop the required check
    for path in files:
        assert path.removeprefix('backend/') in runner
        assert path in paths
    assert 'push' not in events
    assert '"$PYTHON" -m testing.lifecycle_sim.run' in runner
    assert '--extra-test-module testing/lifecycle_properties/test_properties.py' in runner
    # These proofs must execute before the long legacy corpus consumes the
    # existing advisory job's deadline; keep its runner and timeout unchanged.
    assert runner.index('"$PYTHON" -m testing.lifecycle_sim.run') < runner.index('run_proof "sync/live overlap')
    assert 'backend/testing/lifecycle_properties/**' in paths
    steps = workflow['jobs']['emulator-proofs']['steps']
    assert any('redis-server' in step.get('run', '') and 'ffmpeg' in step.get('run', '') for step in steps)
    assert any('run-emulator-proofs.sh' in step.get('run', '') for step in steps)


def test_emulator_deals_run_every_proof_exactly_once():
    def labels(shard):
        # `true` stands in for Python, so every dealt proof reports PASS at once.
        env = {**os.environ, 'PYTHON': 'true', 'FIRESTORE_EMULATOR_HOST': '127.0.0.1:1', 'EMULATOR_PROOF_SHARD': shard}
        result = subprocess.run(
            ['bash', str(ROOT / 'backend/scripts/run-emulator-proofs.sh')], env=env, capture_output=True, text=True
        )
        assert result.returncode == 0, result.stderr
        return [line.removeprefix('PASS ') for line in result.stdout.splitlines() if line.startswith('PASS ')]

    workflow = yaml.safe_load((ROOT / '.github/workflows/backend-emulator-proofs.yml').read_text())
    step = next(s for s in workflow['jobs']['emulator-proofs']['steps'] if s.get('name') == 'Run emulator proofs')
    assert 'for deal in 1 2 3; do\n  run_deal "$deal/3"' in step['run']
    assert 'if ! run_deal timing' in step['run']
    # Deals start together, and firebase-tools shares one hub file per project in the temp directory.
    assert 'TMPDIR="$RUNNER_TEMP/deal-$name" EMULATOR_PROOF_SHARD=' in step['run']
    dealt = [labels(shard) for shard in ('1/3', '2/3', '3/3', 'timing')]
    assert all(dealt)
    assert sorted(label for deal in dealt for label in deal) == sorted(labels(''))


def test_real_promql_proof_is_required_in_local_and_ci_manifests():
    checks = yaml.safe_load((ROOT / '.github/checks-manifest.yaml').read_text())['checks']
    check = next(item for item in checks if item['id'] == 'record-token-lease-promql')
    assert set(check['lanes']) == {'local', 'ci'}
    assert 'backend/charts/monitoring/**' in check['triggers']
    assert check['command'] == [
        'bash',
        'scripts/dev-harness/run-python.sh',
        'backend/scripts/check_record_token_lease_promql.py',
    ]
    script = (ROOT / 'backend/scripts/check_record_token_lease_promql.py').read_text()
    assert 'hashlib.sha256' in script and 'checksum mismatch' in script
    assert 'runpy.run_path' in script and 'tests/promql/record_token_lease.py' in script


def test_standalone_and_stack_deploys_bind_the_same_rollout_inputs():
    keys = (
        'RECORD_TOKEN_LEASE_MODE',
        'RECORD_TOKEN_LEASE_MODE_SERVE_PERCENT',
        'RECORD_TOKEN_LEASE_SECONDS',
        'RECORD_TOKEN_LEASE_DEPLOYED_AT',
    )
    action = yaml.safe_load((ROOT / '.github/actions/deploy-backend-stack/action.yml').read_text())
    binding = next(
        step for step in action['runs']['steps'] if step.get('name') == 'Bind shared record token lease rollout inputs'
    )
    assert 'GITHUB_ENV' in binding['run']
    for workflow in ('gcp_backend_pusher.yml', 'gcp_backend_listen_helm.yml'):
        config = yaml.safe_load((ROOT / '.github/workflows' / workflow).read_text())
        # Protected environment variables become available after the runner
        # declares the environment. Workflow-scope defaults can mask the ramp.
        assert not set(keys).intersection(config['env'])
        writers = 0
        for job in config['jobs'].values():
            steps = job.get('steps', [])
            writes = [
                i for i, step in enumerate(steps) if 'backend/scripts/deploy-backend-config.sh' in step.get('run', '')
            ]
            if not writes:
                continue
            writers += 1
            assert job['environment']
            index, actual = next((i, step) for i, step in enumerate(steps) if step.get('name') == binding['name'])
            assert index < min(writes)
            assert actual['run'] == binding['run']
            for key in keys:
                assert 'vars.' + key in actual['env'][key]
                name = key.lower()
                assert binding['env'][key] == '${{ inputs.' + name + ' }}'
                assert (
                    action['inputs'][name]['default']
                    == {
                        'RECORD_TOKEN_LEASE_MODE': 'off',
                        'RECORD_TOKEN_LEASE_MODE_SERVE_PERCENT': '0',
                        'RECORD_TOKEN_LEASE_SECONDS': '3600',
                        'RECORD_TOKEN_LEASE_DEPLOYED_AT': '0',
                    }[key]
                )
        assert writers, 'standalone workflow no longer exercises the runtime ConfigMap writer'


@pytest.mark.parametrize('mode,epoch', [(None, None), ('off', '0'), ('shadow', '2000000000'), ('serve', '2000000000')])
def test_shared_binding_materializes_the_validated_vector(monkeypatch, tmp_path, mode, epoch):
    action = yaml.safe_load((ROOT / '.github/actions/deploy-backend-stack/action.yml').read_text())
    step = next(
        step for step in action['runs']['steps'] if step.get('name') == 'Bind shared record token lease rollout inputs'
    )
    values = {
        'RECORD_TOKEN_LEASE_MODE': mode,
        'RECORD_TOKEN_LEASE_MODE_SERVE_PERCENT': '10',
        'RECORD_TOKEN_LEASE_SECONDS': '3600',
        'RECORD_TOKEN_LEASE_DEPLOYED_AT': epoch,
    }
    if mode is None:
        values = {key: action['inputs'][key.lower()]['default'] for key in values}
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    target = tmp_path / 'github-env'
    monkeypatch.setenv('GITHUB_ENV', str(target))
    code = step['run'].split("python3 - <<'PYTHON'\n", 1)[1].rsplit('PYTHON', 1)[0]
    exec(compile(code, '<actual composite binding step>', 'exec'), {})
    assert dict(line.split('=', 1) for line in target.read_text().splitlines()) == values


@pytest.mark.parametrize(
    'key,value',
    [
        ('RECORD_TOKEN_LEASE_MODE', 'typo'),
        ('RECORD_TOKEN_LEASE_MODE_SERVE_PERCENT', '101'),
        ('RECORD_TOKEN_LEASE_SECONDS', '1'),
        ('RECORD_TOKEN_LEASE_DEPLOYED_AT', '0'),
        ('RECORD_TOKEN_LEASE_DEPLOYED_AT', 'nan'),
    ],
)
def test_invalid_rollout_vector_cannot_partially_write_job_env(monkeypatch, tmp_path, key, value):
    action = yaml.safe_load((ROOT / '.github/actions/deploy-backend-stack/action.yml').read_text())
    step = next(
        step for step in action['runs']['steps'] if step.get('name') == 'Bind shared record token lease rollout inputs'
    )
    values = {
        'RECORD_TOKEN_LEASE_MODE': 'serve',
        'RECORD_TOKEN_LEASE_MODE_SERVE_PERCENT': '10',
        'RECORD_TOKEN_LEASE_SECONDS': '3600',
        'RECORD_TOKEN_LEASE_DEPLOYED_AT': '2000000000',
        key: value,
    }
    for name, raw in values.items():
        monkeypatch.setenv(name, raw)
    target = tmp_path / 'github-env'
    target.write_text('PREVIOUS=kept\n')
    monkeypatch.setenv('GITHUB_ENV', str(target))
    code = step['run'].split("python3 - <<'PYTHON'\n", 1)[1].rsplit('PYTHON', 1)[0]
    with pytest.raises(ValueError):
        exec(compile(code, '<actual composite binding step>', 'exec'), {})
    assert target.read_text() == 'PREVIOUS=kept\n'


LEASE_FALLBACKS = {
    'RECORD_TOKEN_LEASE_MODE': 'off',
    'RECORD_TOKEN_LEASE_MODE_SERVE_PERCENT': '0',
    'RECORD_TOKEN_LEASE_SECONDS': '3600',
    'RECORD_TOKEN_LEASE_DEPLOYED_AT': '0',
}


@lru_cache(maxsize=None)
def _workflow(name):
    return yaml.safe_load((ROOT / '.github/workflows' / name).read_text())


@lru_cache(maxsize=1)
def _deploy_backend_stack_callers():
    # Text prefilter keeps this inside the per-test CPU budget: only workflows
    # that mention the composite are parsed; the parsed step is authoritative.
    callers = []
    for path in sorted((ROOT / '.github/workflows').glob('*.y*ml')):
        if 'actions/deploy-backend-stack' not in path.read_text():
            continue
        config = _workflow(path.name)
        for job_name, job in (config.get('jobs') or {}).items():
            for step in job.get('steps', []):
                if step.get('uses') == './.github/actions/deploy-backend-stack':
                    callers.append((path.name, job_name, job, step))
    return callers


def test_every_deploy_backend_stack_caller_passes_the_shared_lease_vector():
    # SCA-3748: a caller that omits these inputs gets the composite defaults,
    # so an ordinary backend deploy silently resets the production lease ramp.
    callers = _deploy_backend_stack_callers()
    assert {name for name, *_ in callers} >= {'gcp_backend.yml', 'gcp_backend_auto_dev.yml'}
    for name, job_name, job, step in callers:
        where = f'{name}:{job_name}'
        # Protected environment variables only resolve once the job declares its environment.
        assert job.get('environment'), where
        inputs = step.get('with') or {}
        for key, fallback in LEASE_FALLBACKS.items():
            assert inputs.get(key.lower()) == f"${{{{ vars.{key} || '{fallback}' }}}}", where


def test_stack_callers_use_the_same_lease_expressions_as_listen_and_pusher():
    callers = _deploy_backend_stack_callers()
    for workflow in ('gcp_backend_pusher.yml', 'gcp_backend_listen_helm.yml'):
        config = _workflow(workflow)
        bindings = [
            step['env']
            for job in config['jobs'].values()
            for step in job.get('steps', [])
            if step.get('name') == 'Bind shared record token lease rollout inputs'
        ]
        assert bindings, workflow
        for env in bindings:
            for name, job_name, _, step in callers:
                for key in LEASE_FALLBACKS:
                    assert step['with'][key.lower()] == env[key], f'{name}:{job_name} vs {workflow} {key}'
