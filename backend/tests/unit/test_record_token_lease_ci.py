"""The strongest local lease proofs must have an automatic CI caller."""

from collections import Counter
from functools import lru_cache
from hashlib import sha256
from zipfile import ZipFile
from unittest.mock import Mock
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
    assert 'paths' not in events['pull_request']  # the scope job decides; a filter would drop the required check
    for path in files:
        assert path.removeprefix('backend/') in runner
    assert 'push' not in events
    assert '"$PYTHON" -m testing.lifecycle_sim.run' in runner
    assert '--extra-test-module testing/lifecycle_properties/test_properties.py' in runner
    # These proofs must execute before the long legacy corpus consumes the
    # existing advisory job's deadline; keep its runner and timeout unchanged.
    assert runner.index('"$PYTHON" -m testing.lifecycle_sim.run') < runner.index('run_proof "sync/live overlap')
    steps = workflow['jobs']['emulator-proofs']['steps']
    assert any('redis-server' in step.get('run', '') and 'ffmpeg' in step.get('run', '') for step in steps)
    assert any('run-emulator-proofs.sh' in step.get('run', '') for step in steps)


def test_lifecycle_cache_skips_both_snapshot_steps_but_always_verifies():
    # Run 52401376840 timed out fetching the same pinned closure on a fresh queue ref.
    steps = _workflow('backend-emulator-proofs.yml')['jobs']['emulator-proofs']['steps']
    restore = next(step for step in steps if step.get('id') == 'lifecycle-cache')
    save = next(step for step in steps if step.get('uses', '').startswith('actions/cache/save@'))
    assert 'if' not in restore
    assert save['with'] == restore['with']
    assert "github.ref == 'refs/heads/main'" in save['if']
    by_name = {step.get('name'): step for step in steps}
    release = next(step for step in steps if step.get('id') == 'lifecycle-release')
    refresh = by_name['Refresh lifecycle package indexes']
    download = by_name['Download lifecycle packages']
    install = by_name['Install lifecycle local services']
    verify = by_name['Verify lifecycle dependencies']
    hashes = by_name['Verify lifecycle archives against the signed APT plan']
    assert release['if'] == "steps.lifecycle-cache.outputs.cache-hit != 'true'"
    assert refresh['if'] == download['if'] == release['if'] + " && steps.lifecycle-release.outputs.hit != 'true'"
    assert download['timeout-minutes'] == release['timeout-minutes'] == 6
    assert all('if' not in step for step in (hashes, install, verify))
    assert steps.index(restore) < steps.index(release) < steps.index(refresh) < steps.index(download)
    assert steps.index(download) < steps.index(hashes) < steps.index(install) < steps.index(verify) < steps.index(save)
    stage = next(step for step in steps if step.get('id') == 'stage-lifecycle')
    assert steps.index(verify) < steps.index(stage)
    assert "matrix.slice == 'timing'" in stage['if'] and "github.ref == 'refs/heads/main'" in stage['if']


def test_only_main_nightly_can_publish_lifecycle_packages():
    workflow = _workflow('backend-emulator-proofs.yml')
    assert workflow['permissions'] == {'contents': 'read'}
    jobs = workflow['jobs']
    assert [key for key, job in jobs.items() if job.get('permissions', {}).get('contents') == 'write'] == [
        'publish-lifecycle'
    ]
    publish = jobs['publish-lifecycle']
    assert "github.ref == 'refs/heads/main'" in publish['if'] and "inputs.nightly_main_sha != ''" in publish['if']
    assert publish['needs'] == 'emulator-proofs'
    assert not any('checkout' in step.get('uses', '') for step in publish['steps'])
    assert '--prerelease --latest=false' in publish['steps'][-1]['run']


def test_lifecycle_release_round_trip_checks_the_exact_apt_plan(tmp_path):
    steps = _workflow('backend-emulator-proofs.yml')['jobs']['emulator-proofs']['steps']
    scripts = {step['name']: step['run'] for step in steps if 'run' in step}
    verify = scripts['Verify lifecycle archives against the signed APT plan']
    archives = tmp_path / 'lifecycle-archives'
    archives.mkdir()
    bundle = tmp_path / 'lifecycle-bundle'
    env = dict(os.environ, RUNNER_TEMP=str(tmp_path), GITHUB_OUTPUT=str(tmp_path / 'outputs'), TAG='test')
    packages = {'redis_5%3a8.deb': b'redis', 'ffmpeg_7%3a8.deb': b'ffmpeg'}

    def run(script, **extra):
        return subprocess.run(
            ['bash', '-eo', 'pipefail', '-c', script], env={**env, **extra}, capture_output=True, text=True
        )

    # Model a cold start. The real downloader takes the filename and expected hash from apt-get.
    plan = ''.join(
        f"'{name}' {name} {len(data)} SHA256:{sha256(data).hexdigest()}\n" for name, data in packages.items()
    )
    for name, data in packages.items():
        (tmp_path / name).write_bytes(data)
    download = scripts['Download lifecycle packages'].replace('/usr/lib/apt/apt-helper', 'copy_fixture')
    stubs = """apt-get() { printf '%s' "$PLAN"; }
    copy_fixture() { cp "$RUNNER_TEMP/${@: -3:1}" "${@: -2:1}"; }
    export -f copy_fixture
    """
    result = run(stubs + download, PLAN=plan, LIFECYCLE_PACKAGES='redis ffmpeg')
    assert result.returncode == 0, result.stderr
    assert run(verify, RESTORED='false').returncode == 0
    assert (bundle / 'SHA256SUMS').read_text().splitlines() == [
        f'{sha256(packages[name]).hexdigest()}  {name}' for name in sorted(packages)
    ]
    assert run(scripts['Stage verified lifecycle release on main']).returncode == 0

    # A release hit after cache eviction must work without apt-get or a mirror.
    for archive in archives.iterdir():
        archive.unlink()
    bundle.rename(tmp_path / 'lifecycle-release')
    release = scripts['Restore lifecycle packages from GitHub Releases']
    assert run('gh() { return 1; }\n' + release).returncode == 0
    assert 'hit=true' not in (tmp_path / 'outputs').read_text()
    result = run('gh() { return 0; }\n' + release)
    assert result.returncode == 0 and 'hit=true' in (tmp_path / 'outputs').read_text()
    assert run(verify, RESTORED='true').returncode == 0

    for bad in (
        {**packages, 'redis_5%3a8.deb': b'replaced'},
        {'redis_5%3a8.deb': b'redis'},
        {**packages, 'extra.deb': b'extra'},
    ):
        for archive in archives.iterdir():
            archive.unlink()
        with ZipFile(bundle / 'lifecycle.zip', 'w') as replacement:
            for name, data in bad.items():
                replacement.writestr(name, data)
        assert run(verify, RESTORED='true').returncode != 0


@pytest.mark.parametrize(
    'case, restored',
    [
        ('new image', 'lifecycle-v2-ubuntu26-20261220.41.1-X64-SNAP-pins'),
        ('exact', 'lifecycle-v2-ubuntu26-20270105.1.1-X64-SNAP-pins'),
        ('closure does not install', None),
        ('nightly', None),
        ('no sibling', None),
    ],
)
def test_a_new_runner_image_restores_the_same_pins_from_an_older_image(tmp_path, case, restored):
    # Run 53090901095: image 20261220.41.1 had no release yet, the identical closure of
    # 20261214.36.1 did, and the merge group was ejected by snapshot.ubuntu.com 503s.
    steps = _workflow('backend-emulator-proofs.yml')['jobs']['emulator-proofs']['steps']
    step = next(step for step in steps if step.get('id') == 'lifecycle-release')
    assert step['env']['NIGHTLY_MAIN_SHA'] == '${{ inputs.nightly_main_sha }}'  # the nightly publishes the exact tag
    tag = 'lifecycle-v2-ubuntu26-20270105.1.1-X64-SNAP-pins'
    refs = [
        'lifecycle-v2-ubuntu26-20261214.36.1-X64-SNAP-pins',
        'lifecycle-v2-ubuntu26-20261220.41.1-X64-SNAP-pins',
        'lifecycle-v2-ubuntu26-20261220.9.1-X64-SNAP-pins',
        'lifecycle-v2-ubuntu26-20261231.1.1-X64-SNAP-otherpins',
        'lifecycle-v2-ubuntu26-20261231.1.1-ARM64-SNAP-pins',
    ]
    published = {'no sibling': refs[-2:], 'exact': [*refs, tag]}.get(case, refs)
    with ZipFile(tmp_path / 'fixture.zip', 'w') as archive:
        archive.writestr('redis.deb', b'redis')
    stubs = """gh() {
      if [[ "$1" == api ]]; then printf 'refs/tags/%s\\n' $PUBLISHED; return; fi
      [[ " $PUBLISHED " == *" $3 "* ]] || { echo 'release not found' >&2; return 1; }
      mkdir -p "$RUNNER_TEMP/lifecycle-release"
      cp "$RUNNER_TEMP/fixture.zip" "$RUNNER_TEMP/lifecycle-release/lifecycle.zip"
    }
    apt-get() { [[ " $* " == *' --simulate '* && "${@: -1}" == */redis.deb && "$INSTALLS" == yes ]]; }
    """
    output = tmp_path / 'outputs'
    output.touch()
    env = dict(
        os.environ,
        RUNNER_TEMP=str(tmp_path),
        GITHUB_OUTPUT=str(output),
        GITHUB_REPOSITORY='o/r',
        ImageOS='ubuntu26',
        RUNNER_ARCH='X64',
        TAG=tag,
        PUBLISHED=' '.join(published),
        INSTALLS='no' if case == 'closure does not install' else 'yes',
        NIGHTLY_MAIN_SHA='a' * 40 if case == 'nightly' else '',
    )
    result = subprocess.run(['bash', '-ec', stubs + step['run']], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert ('hit=true' in output.read_text()) == (restored is not None)
    assert (tmp_path / 'lifecycle-bundle').exists() == (restored is not None)
    assert (f'Restored lifecycle release {restored}\n' in result.stdout) == (restored is not None)


@pytest.mark.parametrize('case', ['full', 'protected', 'affected', 'empty-deals'])
def test_emulator_deals_run_every_proof_exactly_once(monkeypatch, case):
    monkeypatch.syspath_prepend(str(ROOT / 'backend/scripts'))
    from scripts import select_emulator_proofs as selector

    proofs = list(selector.inventory())
    floor = selector.select(['README.md'], proofs)
    assert floor
    selection = ''
    if case == 'protected':
        selection = floor
    elif case == 'affected':
        # One real non-floor proof file, without parsing the entire backend in a unit test.
        changed = 'tests/integration/test_conversations_v3_finish_emulator.py'
        graph = Mock(path_modules={changed}, unparseable=set())
        graph.dependent_tests.return_value = {changed}
        monkeypatch.setattr(selector, 'cached_import_graph', lambda _: graph)
        selection = selector.select(['backend/' + changed], proofs)
        assert set(floor.split(',')) < set(selection.split(','))
    elif case == 'empty-deals':
        selection = '0'

    def labels(shard):
        env = dict(
            os.environ,
            PYTHON='true',
            FIRESTORE_EMULATOR_HOST='127.0.0.1:1',
            EMULATOR_PROOF_SHARD=shard,
            EMULATOR_PROOF_SELECTION=selection,
        )
        result = subprocess.run(
            ['bash', str(ROOT / 'backend/scripts/run-emulator-proofs.sh')], env=env, capture_output=True, text=True
        )
        assert result.returncode == 0, result.stderr
        return [line.removeprefix('PASS ') for line in result.stdout.splitlines() if line.startswith('PASS ')]

    expected = labels('')
    assert len(expected) == (len(selection.split(',')) if selection else len(proofs))
    timing = labels('timing')
    assert timing == [
        label for label in expected if label.startswith(('conversation purge', 'batch push wakes', 'v3 user End'))
    ]
    ordinary = [labels(f'{deal}/6') for deal in range(1, 7)]
    assert sum(not group for group in ordinary) == (5 if case == 'empty-deals' else 0)
    assert Counter(timing + [label for group in ordinary for label in group]) == Counter(expected)


@pytest.mark.parametrize(
    'leg,deals', [('timing', ['timing']), ('odd', ['1/6', '3/6', '5/6']), ('even', ['2/6', '4/6', '6/6'])]
)
@pytest.mark.parametrize('status', [0, 17, 143])
def test_emulator_worker_joins_every_deal_and_reports_only_success(tmp_path, leg, deals, status):
    job = _workflow('backend-emulator-proofs.yml')['jobs']['emulator-proofs']
    assert job['strategy'] == {'fail-fast': False, 'matrix': {'slice': ['timing', 'odd', 'even']}}
    step = next(s for s in job['steps'] if s.get('id') == 'run')
    assert step['env'] == {
        'SLICE': '${{ matrix.slice }}',
        'EMULATOR_PROOF_SELECTION': '${{ steps.proofs.outputs.selection }}',
    }
    # Exercise the workflow shell. Block each fake emulator until all siblings have started.
    stubs = r"""
    jq() { echo "$3"; }
    redis-server() { echo "$4" > "$RUNNER_TEMP/redis-$4"; }
    firebase() {
      if [[ "$1" == setup:emulators:firestore ]]; then echo setup; return; fi
      [[ "$1" == emulators:exec && "$2" == --config ]] || exit 2
      echo "$TMPDIR $3 $(cat "$3") $REDIS_DB_PORT" > "$TMPDIR/started"
      for ((n=0; n<100; n++)); do
        files=("$RUNNER_TEMP"/deal-*/started)
        if (( ${#files[@]} == COUNT )); then break; fi
        sleep 0.02
      done
      (( n < 100 )) || exit 3
      bash -c "${!#}"
    }
    """
    script = tmp_path / 'backend/scripts/run-emulator-proofs.sh'
    script.parent.mkdir(parents=True)
    script.write_text('if [[ "$EMULATOR_PROOF_SHARD" == "$FAIL_DEAL" ]]; then exit "$STATUS"; fi\n')
    output = tmp_path / 'output'
    env = dict(
        os.environ,
        RUNNER_TEMP=str(tmp_path),
        SLICE=leg,
        GITHUB_OUTPUT=str(output),
        FAIL_DEAL=deals[len(deals) // 2],
        STATUS=str(status),
        COUNT=str(len(deals)),
        EMULATOR_PROOF_SELECTION='0,3',
    )
    result = subprocess.run(
        ['bash', '-ec', stubs + step['run']], cwd=tmp_path, env=env, text=True, capture_output=True, timeout=15
    )
    assert result.returncode == status, result.stdout + result.stderr
    assert result.stdout.splitlines().count('setup') == 1
    for deal in deals:
        name = deal.split('/')[0]
        port = 8088 if leg == 'timing' else 8084 + int(name)
        directory = tmp_path / f'deal-{name}'
        assert (
            directory / 'started'
        ).read_text().strip() == f'{directory} firebase.proof-deal-{name}.json {port} {port + 400}'
        assert (tmp_path / f'redis-{port + 400}').exists()
        log = result.stdout if leg == 'timing' else (tmp_path / f'proof-deal-{name}.log').read_text()
        assert log in result.stdout
        for event in ('start', 'ready', f'exit={status if deal == env["FAIL_DEAL"] else 0}'):
            assert log.count(f'Z deal={deal} {event}\n') == 1
    if status:
        assert not output.exists()
    else:
        assert output.read_text() == f'{leg}=passed:0,3\n'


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


def test_account_wipe_replay_gets_the_regular_shards_postgres(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / 'backend/scripts'))
    from scripts import select_emulator_proofs as selector

    job = _workflow('backend-emulator-proofs.yml')['jobs']['emulator-proofs']
    checkout = next(step for step in job['steps'] if step.get('id') == 'checkout')
    recovery = next(step for step in job['steps'] if 'SPARSE_PATTERNS' in step.get('env', {}))
    for paths in (checkout['with']['sparse-checkout'], recovery['env']['SPARSE_PATTERNS']):
        assert 'backend-go/internal/queue/migrations' in paths.split()

    node = 'tests/integration/test_conversation_batch_purge_emulator.py::test_account_wipe_fences_late_intake_mark_and_redefer'
    proofs = list(selector.inventory())
    [index] = [i for i, (_, _, command) in enumerate(proofs) if command.endswith(node)]
    assert str(index) in selector.select(['README.md'], proofs).split(',')
    [purge] = [cmd for label, _, cmd in proofs if label.startswith('conversation purge')]
    assert f'--deselect {node}' in purge
    probe = tmp_path / 'python'
    probe.write_text('#!/bin/sh\nprintf "%s|%s\\n" "$TEST_DATABASE_URL" "$*" > "$RESULT"\n')
    probe.chmod(0o700)
    # A single selected command is dealt to the first regular shard.
    for shard in ('timing', '1/6'):
        result = tmp_path / 'invocation'
        env = dict(
            os.environ,
            PYTHON=str(probe),
            RESULT=str(result),
            GITHUB_ACTIONS='true',
            TEST_DATABASE_URL='must-not-inherit',
            FIRESTORE_EMULATOR_HOST='127.0.0.1:1',
            EMULATOR_PROOF_SELECTION=str(index),
            EMULATOR_PROOF_SHARD=shard,
            OMI_PROOF_POSTGRES_16='1',
        )
        subprocess.run(['bash', str(ROOT / 'backend/scripts/run-emulator-proofs.sh')], env=env, check=True)
        if shard == 'timing':
            assert not result.exists()
        else:
            assert result.read_text().strip() == (
                'host=127.0.0.1 port=15432 user=postgres password=test dbname=proof_1|'
                f'-m testing.required_proof --expected-count 4 {node}'
            )
