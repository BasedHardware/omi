import subprocess
import sys

import pytest

from check_prod_activation_pin import deletions, errors, readers_at, retired_keys


@pytest.mark.parametrize('key', ['SYNC_ENABLED', 'SYNC_KILL_SWITCH', 'SAMPLE_RATE'])
def test_service_specific_deletion(key):
    before = f"""overlay:
  cloud_run:
    services:
      sync:
        env:
          {key}: {{value: 'true', category: {'ops_kill' if key == 'SAMPLE_RATE' else 'rollout'}}}
      listen:
        env:
          {key}: {{value: 'true'}}
"""
    assert not list(deletions(before, before.replace("'true'", "'false'")))
    after = before.replace('sync:', 'new:')
    assert f'{key} removed from sync.' in next(deletions(before, after))


@pytest.mark.parametrize(
    'group,field', [('autoscaling', 'minReplicas'), ('autoscaling', 'maxReplicas'), ('recordSealRepair', 'workers')]
)
def test_witness(group, field):
    chart = f'{group}:\n  {field}: 6'
    configs = [('values', chart, chart.replace('6', '4'))]
    pin = f"assert cfg['{field}'] == 6"
    updated = pin.replace('6', '4')
    assert list(errors(configs, [('test_chart.py', pin, updated)]))
    assert not list(errors(configs, [('test_chart.py', pin, updated + '\nassert replay(load).backlog == 0')]))
    assert not list(errors(configs, [('test_chart.py', 'assert unrelated == 6', 'assert unrelated == 4')]))


def test_historical_rewrite():
    rev = 'e621cea2a65655250d4833e86171ae611d4a4594'
    result = subprocess.run(
        [sys.executable, 'scripts/check_prod_activation_pin.py', '--base', rev + '^', '--head', rev],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1 and 'changes minReplicas from 6 to 4' in result.stdout, result.stdout + result.stderr


def test_both_limits_rewritten():
    chart = 'minReplicas: 6\nmaxReplicas: 12'
    configs = [('values', chart, chart.replace('6', '4').replace('12', '8'))]
    pin = "assert cfg['minReplicas'] == 6 and cfg['maxReplicas'] == 12"
    updated = pin.replace('6', '4').replace('12', '8')
    assert len(list(errors(configs, [('test_chart.py', pin, updated)]))) == 2


@pytest.mark.parametrize('root', ['overlay', 'environment_shared'])
def test_job_deletion(root):
    before = f"""{root}:
  cloud_run:
    jobs:
      email:
        env:
          MAIL_KILL_SWITCH: {{value: 'true'}}
"""
    assert 'MAIL_KILL_SWITCH removed from email' in next(deletions(before, before.replace('jobs:', 'services:')))


def test_retired_job_deleted_from_base_is_exempt():
    base_before = """environment_shared:
  cloud_run:
    jobs:
      retired-job:
        env:
          JOB_KILL_SWITCH: {value: 'true'}
      live-job:
        env:
          LIVE_KILL_SWITCH: {value: 'true'}
"""
    base_after = """environment_shared:
  cloud_run:
    jobs:
      live-job:
        env:
          LIVE_KILL_SWITCH: {value: 'true'}
"""
    overlay_before = """overlay:
  cloud_run:
    jobs:
      retired-job:
        env:
          JOB_ENABLED: {value: 'true'}
"""
    overlay_after = """overlay:
  cloud_run:
    jobs: {}
"""
    configs = [
        ('backend/deploy/runtime_env/_base.yaml', base_before, base_after),
        ('backend/deploy/runtime_env/prod.overlay.yaml', overlay_before, overlay_after),
    ]
    assert list(errors(configs, [])) == []


@pytest.mark.parametrize('replacement', ['', "assert cfg['maxReplicas'] == default", "assert cfg['maxReplicas'] == 6"])
def test_removed_limit_and_pin(replacement):
    configs = [('values', 'autoscaling: {maxReplicas: 12}', 'autoscaling: {}')]
    witnesses = [('test_chart.py', "assert cfg['maxReplicas'] == 12", replacement)]
    assert 'from 12 to inherited default' in next(errors(configs, witnesses))


def test_historical_cloud_run_deletion():
    rev = '64a64ed95522a47d21dfb941711df874c0a70d9c'
    result = subprocess.run(
        [sys.executable, 'scripts/check_prod_activation_pin.py', '--base', rev + '^', '--head', rev],
        capture_output=True,
        text=True,
    )
    assert (
        result.returncode == 1
        and 'BATCH_PIPELINE_PARKED_EMPTY_ASR_RECOVERY_ENABLED removed from backend-integration.' in result.stdout
    ), (result.stdout + result.stderr)


def runtime(env_by_service):
    services = ''.join(
        f'      {name}:\n        env:\n' + ''.join(f"          {key}: {{value: 'false'}}\n" for key in keys)
        for name, keys in env_by_service.items()
    )
    return f'overlay:\n  cloud_run:\n    services:\n{services}'


RETIRED_REMOVAL = (runtime({'sync': ['OLD_ENABLED', 'KEEP_ENABLED']}), runtime({'sync': ['KEEP_ENABLED']}))


def test_retired_key_without_reader_passes():
    assert not list(deletions(*RETIRED_REMOVAL, retired={'OLD_ENABLED'}))
    kill = (runtime({'sync': ['OLD_KILL_SWITCH']}), runtime({'sync': []}))
    assert not list(deletions(*kill, retired={'OLD_KILL_SWITCH'}))
    ops_kill = ("overlay:\n  cloud_run:\n    services:\n      sync:\n        env:\n          OLD_RATE: {value: '1', category: ops_kill}\n", runtime({'sync': []}))
    assert not list(deletions(*ops_kill, retired={'OLD_RATE'}))


def test_retired_key_still_read_fails():
    failure = next(deletions(*RETIRED_REMOVAL, retired={'OLD_ENABLED'}, readers=lambda key: ['HEAD:backend/x.py']))
    assert 'OLD_ENABLED removed from sync.' in failure and 'backend/x.py' in failure


@pytest.mark.parametrize('key,extra', [('OLD_ENABLED', ''), ('OLD_KILL_SWITCH', ''), ('OLD_RATE', ", category: ops_kill")])
def test_key_not_retired_fails(key, extra):
    before = f"overlay:\n  cloud_run:\n    services:\n      sync:\n        env:\n          {key}: {{value: 'false'{extra}}}\n"
    failure = next(deletions(before, runtime({'sync': []}), retired={'OTHER_ENABLED'}))
    assert f'{key} removed from sync.' in failure and 'list it under retired:' in failure


def test_retired_key_still_declared_elsewhere_fails():
    before = runtime({'sync': ['OLD_ENABLED'], 'listen': ['OLD_ENABLED']})
    after = runtime({'sync': [], 'listen': ['OLD_ENABLED']})
    assert 'still declares it' in next(deletions(before, after, retired={'OLD_ENABLED'}))
    # Another runtime manifest outside this diff declares it too.
    assert next(deletions(*RETIRED_REMOVAL, retired={'OLD_ENABLED'}, declared={'OLD_ENABLED'}))


def test_retired_keys_reads_registry():
    assert retired_keys('flags: []\nretired:\n  - {key: A_ENABLED}\n  - {key: B}\n') == {'A_ENABLED', 'B'}
    assert retired_keys('') == set()


def test_readers_search_whole_repo_but_not_docs_or_tests(tmp_path, monkeypatch):
    def run(*args):
        subprocess.run(['git', *args], cwd=tmp_path, check=True, capture_output=True)

    files = {
        'svc/main.go': 'os.Getenv("OLD_ENABLED")',
        'desktop/App.swift': 'let k = "OLD_ENABLED"',
        'app/lib/a.dart': "const k = 'OLD_ENABLED';",
        'backend/x.py': 'NAME = "OLD_ENABLED"',
        'config/feature-flags.yaml': 'OLD_ENABLED',
        'docs/a.txt': 'OLD_ENABLED',
        'backend/docs/n.md': 'OLD_ENABLED',
        'CHANGELOG.txt': 'OLD_ENABLED',
        'backend/tests/unit/test_x.py': 'OLD_ENABLED',
        'svc/main_test.go': 'OLD_ENABLED',
        'backend/y.py': 'OLD_ENABLED_V2 = 1',
    }
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    run('init', '-q')
    run('add', '-A')
    run('-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'x')
    monkeypatch.chdir(tmp_path)
    found = sorted(path.split(':', 1)[1] for path in readers_at('HEAD')('OLD_ENABLED'))
    assert found == ['app/lib/a.dart', 'backend/x.py', 'desktop/App.swift', 'svc/main.go']
    assert readers_at('HEAD')('NEVER_USED_ENABLED') == []


def test_reader_search_error_fails_the_check(tmp_path, monkeypatch):
    subprocess.run(['git', 'init', '-q'], cwd=tmp_path, check=True, capture_output=True)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(RuntimeError, match='git grep for readers of OLD_ENABLED failed'):
        list(deletions(*RETIRED_REMOVAL, retired={'OLD_ENABLED'}, readers=readers_at('no-such-revision')))
