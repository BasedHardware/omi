from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from testing.shell import bash_command, bash_path

REPO_ROOT = Path(__file__).resolve().parents[3]
RUNNER_SOURCE = REPO_ROOT / 'backend' / 'scripts' / 'run-unit-ci.sh'
TYPECHECK_PREDICATE_SOURCE = REPO_ROOT / 'backend' / 'scripts' / 'needs-typecheck.sh'
SHARDING_SOURCE = REPO_ROOT / 'backend' / 'scripts' / 'backend_unit_sharding.py'

SORTED_PATHS = [f'tests/unit/test_{index:02d}.py' for index in range(13)]
GUARD_ENV_LINE = 'test:0.1:1.0:1:not integration and not slow:auto:auto'


def test_real_file_runner_propagates_selected_portable_test_failure(tmp_path):
    failing = tmp_path / 'test_jobstore_operator_failure.py'
    failing.write_text('def test_portable_failure():\n    assert False, "portable-negative-discriminator"\n')
    selected = tmp_path / 'selected.txt'
    selected.write_text(bash_path(failing, cwd=REPO_ROOT) + '\n')
    environment = os.environ | {
        'PYTHON': bash_path(Path(sys.executable), cwd=REPO_ROOT),
        'BACKEND_UNIT_TEST_FILE_LIST': bash_path(selected, cwd=REPO_ROOT),
        'BACKEND_PYTEST_FILE_ISOLATION': '1',
        'BACKEND_PYTEST_WORKERS': '1',
    }
    result = subprocess.run(
        bash_command(REPO_ROOT / 'backend/test.sh', cwd=REPO_ROOT),
        cwd=REPO_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert 'portable-negative-discriminator' in result.stdout
    assert 'Backend unit test file failed:' in result.stdout


@pytest.fixture(autouse=True)
def isolated_worker_setting(monkeypatch):
    monkeypatch.delenv('BACKEND_PYTEST_WORKERS', raising=False)


def _write_executable(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding='utf-8')
    path.chmod(0o755)


@pytest.mark.parametrize('workers,enforce', [(None, None), ('2', None), (None, '0')])
def test_runner_executes_the_same_selected_contract_as_ci(tmp_path, monkeypatch, workers, enforce):
    if workers is not None:
        monkeypatch.setenv('BACKEND_PYTEST_WORKERS', workers)
    # merge_group/main push (BACKEND_UNIT_TIMING_ENFORCE=0) report CPU overruns without failing.
    monkeypatch.delenv('BACKEND_UNIT_TIMING_ENFORCE', raising=False)
    if enforce is not None:
        monkeypatch.setenv('BACKEND_UNIT_TIMING_ENFORCE', enforce)
    fail_limit = 'inf' if enforce == '0' else '1.0'
    guard_env_line = f'test:0.1:{fail_limit}:1:not integration and not slow:auto:{workers or "auto"}'
    backend = tmp_path / 'backend'
    scripts = backend / 'scripts'
    scripts.mkdir(parents=True)
    runner = scripts / 'run-unit-ci.sh'
    shutil.copy2(RUNNER_SOURCE, runner)
    runner.chmod(0o755)
    predicate = scripts / 'needs-typecheck.sh'
    shutil.copy2(TYPECHECK_PREDICATE_SOURCE, predicate)
    predicate.chmod(0o755)

    log_path = tmp_path / 'runner.log'
    changed_files = tmp_path / 'changed-files.txt'
    changed_files.write_text('backend/routers/example.py\n', encoding='utf-8', newline='\n')

    _write_executable(
        scripts / 'select_backend_unit_tests.py',
        '''
from pathlib import Path
import os
import sys

args = sys.argv[1:]
out = Path(args[args.index('--output') + 1])
reason = Path(args[args.index('--reason-output') + 1])
if '--changed-files' in args:
    assert Path(args[args.index('--changed-files') + 1]).read_text(encoding='utf-8') == 'backend/routers/example.py\\n'
else:
    assert '--all' in args
out.write_text('tests/unit/test_example.py\\n', encoding='utf-8')
reason.write_text('fixture selection\\n', encoding='utf-8')
with open(os.environ['RUNNER_LOG'], 'a', encoding='utf-8') as log:
    log.write('select\\n')
'''.lstrip(),
    )
    _write_executable(
        backend / 'test-preflight.sh',
        '''
#!/usr/bin/env bash
set -euo pipefail
echo "preflight:$PYTHON" >> "$RUNNER_SHELL_LOG"
'''.lstrip(),
    )
    _write_executable(
        scripts / 'typecheck.sh',
        '''
#!/usr/bin/env bash
set -euo pipefail
echo "typecheck:$PYTHON" >> "$RUNNER_SHELL_LOG"
'''.lstrip(),
    )
    _write_executable(
        backend / 'test.sh',
        '''
#!/usr/bin/env bash
set -euo pipefail
test "$(cat "$BACKEND_UNIT_TEST_FILE_LIST")" = 'tests/unit/test_example.py'
printf 'test:%s:%s:%s:%s:%s:%s\\n' \\
  "$BACKEND_FAST_UNIT_WARN_SECONDS" \\
  "$BACKEND_FAST_UNIT_FAIL_SECONDS" \\
  "$BACKEND_PYTEST_FILE_ISOLATION" \\
  "$BACKEND_PYTEST_MARK_EXPR" \\
  "$BACKEND_PYTEST_XDIST" \\
  "$BACKEND_PYTEST_WORKERS" >> "$RUNNER_SHELL_LOG"
'''.lstrip(),
    )

    shell_python = bash_path(Path(sys.executable), cwd=REPO_ROOT)
    environment = os.environ | {
        'PYTHON': shell_python,
        'RUNNER_LOG': str(log_path),
        'RUNNER_SHELL_LOG': bash_path(log_path, cwd=REPO_ROOT),
    }
    result = subprocess.run(
        bash_command(runner, '--changed-files', changed_files, cwd=REPO_ROOT),
        cwd=backend,
        env=environment,
        check=False,
        text=True,
        capture_output=True,
    )

    assert result.returncode == 0, result.stderr
    assert 'Selected 1 backend unit test file(s): fixture selection' in result.stdout

    all_result = subprocess.run(
        bash_command(runner, '--all', cwd=REPO_ROOT),
        cwd=backend,
        env=environment,
        check=False,
        text=True,
        capture_output=True,
    )

    assert all_result.returncode == 0, all_result.stderr
    assert log_path.read_text(encoding='utf-8').splitlines() == [
        'select',
        f'preflight:{shell_python}',
        f'typecheck:{shell_python}',
        guard_env_line,
        'select',
        f'preflight:{shell_python}',
        f'typecheck:{shell_python}',
        guard_env_line,
    ]


def _sharded_fixture(tmp_path: Path):
    backend = tmp_path / 'backend'
    scripts = backend / 'scripts'
    scripts.mkdir(parents=True)
    runner = scripts / 'run-unit-ci.sh'
    shutil.copy2(RUNNER_SOURCE, runner)
    runner.chmod(0o755)
    shutil.copy2(SHARDING_SOURCE, scripts / 'backend_unit_sharding.py')
    predicate = scripts / 'needs-typecheck.sh'
    shutil.copy2(TYPECHECK_PREDICATE_SOURCE, predicate)
    predicate.chmod(0o755)

    _write_executable(
        scripts / 'select_backend_unit_tests.py',
        '''
from pathlib import Path
import os
import sys

args = sys.argv[1:]
out = Path(args[args.index('--output') + 1])
reason = Path(args[args.index('--reason-output') + 1])
if '--changed-files' in args:
    assert Path(args[args.index('--changed-files') + 1]).is_file()
else:
    assert '--all' in args
out.write_text(os.environ['FIXTURE_SELECTION'], encoding='utf-8')
reason.write_text('fixture selection\\n', encoding='utf-8')
with open(os.environ['RUNNER_LOG'], 'a', encoding='utf-8') as log:
    log.write('select\\n')
'''.lstrip(),
    )
    _write_executable(
        backend / 'test-preflight.sh',
        '''
#!/usr/bin/env bash
set -euo pipefail
echo "preflight:$PYTHON" >> "$RUNNER_SHELL_LOG"
'''.lstrip(),
    )
    _write_executable(
        scripts / 'typecheck.sh',
        '''
#!/usr/bin/env bash
set -euo pipefail
echo "typecheck:$PYTHON" >> "$RUNNER_SHELL_LOG"
'''.lstrip(),
    )
    _write_executable(
        backend / 'test.sh',
        '''
#!/usr/bin/env bash
set -euo pipefail
cat "$BACKEND_UNIT_TEST_FILE_LIST" > "$TESTS_OUT"
printf 'test:%s:%s:%s:%s:%s:%s\\n' \\
  "$BACKEND_FAST_UNIT_WARN_SECONDS" \\
  "$BACKEND_FAST_UNIT_FAIL_SECONDS" \\
  "$BACKEND_PYTEST_FILE_ISOLATION" \\
  "$BACKEND_PYTEST_MARK_EXPR" \\
  "$BACKEND_PYTEST_XDIST" \\
  "$BACKEND_PYTEST_WORKERS" >> "$RUNNER_SHELL_LOG"
'''.lstrip(),
    )
    return backend, runner


def _run_shard(tmp_path: Path, backend: Path, runner: Path, arguments: list[str], index: str):
    log_path = tmp_path / f'runner-{index}.log'
    tests_out = tmp_path / f'tests-{index}.txt'
    environment = os.environ | {
        'PYTHON': bash_path(Path(sys.executable), cwd=REPO_ROOT),
        'RUNNER_LOG': str(log_path),
        'RUNNER_SHELL_LOG': bash_path(log_path, cwd=REPO_ROOT),
        'TESTS_OUT': bash_path(tests_out, cwd=REPO_ROOT),
        'FIXTURE_SELECTION': ''.join(f'{path}\n' for path in SORTED_PATHS),
    }
    result = subprocess.run(
        bash_command(runner, *arguments, cwd=REPO_ROOT),
        cwd=backend,
        env=environment,
        check=False,
        text=True,
        capture_output=True,
    )
    return result, log_path, tests_out


@pytest.mark.parametrize('mode', ['--all', '--changed-files'])
@pytest.mark.parametrize('total', [2, 4, 6, 8])
def test_shards_partition_the_sorted_selection_exactly(tmp_path, mode, total):
    backend, runner = _sharded_fixture(tmp_path)
    changed_files = tmp_path / 'changed-files.txt'
    changed_files.write_text('backend/routers/example.py\n', encoding='utf-8', newline='\n')

    shard_selections = []
    for index in range(1, total + 1):
        arguments = [mode, '--shard', f'{total}/{index}']
        if mode == '--changed-files':
            arguments.insert(1, str(changed_files))
        result, log_path, tests_out = _run_shard(tmp_path, backend, runner, arguments, f'{mode[2:]}-{total}-{index}')

        assert result.returncode == 0, result.stderr
        assert f'(shard {index}/{total}:' in result.stdout
        expected_log = [
            'select',
            f'preflight:{bash_path(Path(sys.executable), cwd=REPO_ROOT)}',
        ]
        if index == 1:
            # only shard 1 pays the full-tree type check for the commit; its
            # reserved capacity also leaves it empty for this tiny uniform
            # selection, so it stops after "No backend unit tests selected"
            # without ever launching test.sh
            expected_log.append(f'typecheck:{bash_path(Path(sys.executable), cwd=REPO_ROOT)}')
            assert f'No backend unit tests selected (shard 1/{total}: 0 of 13 files)' in result.stdout
        else:
            assert (
                'Skipping backend type check on shard {}/{}: shard 1 runs it for this commit.'.format(index, total)
                in result.stdout
            )
            expected_log.append(GUARD_ENV_LINE)
        assert log_path.read_text(encoding='utf-8').splitlines() == expected_log
        shard_selections.append(tests_out.read_text(encoding='utf-8').splitlines() if tests_out.exists() else [])

    for paths in shard_selections:
        assert paths == sorted(paths)  # uniform fixture weights: deal order is alphabetical
    # the deal reserves shard 1's capacity for the type check it alone runs
    # (4 lanes x the ~90s check), so with a tiny uniform selection shard 1
    # is dealt nothing and the other shards share the files.
    assert shard_selections[0] == []
    assert all(shard_selections[index] for index in range(1, total))
    flattened = [path for paths in shard_selections for path in paths]
    assert sorted(flattened) == SORTED_PATHS
    assert len(flattened) == len(set(flattened)) == len(SORTED_PATHS)


def test_shards_deal_measured_heavy_files_first_to_the_least_loaded_shard(tmp_path):
    # PR #23767: round-robin slices left shard walls 433-754s; dealing by
    # measured weight keeps heavy files from stacking on one shard. The slice
    # keeps deal order (heaviest first) so test.sh's worker slots run a
    # longest-processing-time schedule; shard 1's reserved type-check capacity
    # (see the partition test) keeps it out of this tiny fixture's deal.
    backend, runner = _sharded_fixture(tmp_path)
    heavy = {SORTED_PATHS[0]: 30.0, SORTED_PATHS[3]: 30.0, SORTED_PATHS[6]: 12.5}  # round-robin: all in shard 1 of 3
    (backend / 'scripts/backend_unit_shard_weights.tsv').write_text(
        '# comment\n' + ''.join(f'{path}\t{seconds}\n' for path, seconds in heavy.items()), encoding='utf-8'
    )

    shard_selections = []
    for index in range(1, 4):
        result, _, tests_out = _run_shard(tmp_path, backend, runner, ['--all', '--shard', f'3/{index}'], f'w-{index}')
        assert result.returncode == 0, result.stderr
        shard_selections.append(tests_out.read_text(encoding='utf-8').splitlines() if tests_out.exists() else [])

    flattened = [path for paths in shard_selections for path in paths]
    assert sorted(flattened) == SORTED_PATHS and len(flattened) == len(set(flattened))
    # the two 30s files are dealt to different shards, and each shard's slice
    # is its files in deal order: heaviest first, so the scheduler lanes fill
    # longest-processing-time
    thirty_second_files = {SORTED_PATHS[0], SORTED_PATHS[3]}
    carriers = [index for index, paths in enumerate(shard_selections) if set(paths) & thirty_second_files]
    assert len(carriers) == 2
    for paths in shard_selections:
        weights = [heavy.get(path, 0.0) for path in paths]
        assert weights == sorted(weights, reverse=True)


@pytest.mark.parametrize('spec', ['0/1', '6/0', '6/7', 'six/1', '6'])
def test_malformed_shard_specs_fail_usage_before_any_work(tmp_path, spec):
    backend, runner = _sharded_fixture(tmp_path)
    result, log_path, tests_out = _run_shard(tmp_path, backend, runner, ['--all', '--shard', spec], 'bad')

    assert result.returncode == 2
    assert 'usage:' in result.stderr
    assert not log_path.exists()
    assert not tests_out.exists()


def test_empty_shard_selection_runs_preflight_but_only_shard_one_typechecks(tmp_path):
    backend, runner = _sharded_fixture(tmp_path)
    changed_files = tmp_path / 'changed-files.txt'
    changed_files.write_text('backend/routers/example.py\n', encoding='utf-8', newline='\n')

    for tag, arguments, typecheck_runs in (
        ('all-shard1', ['--all', '--shard', '6/1'], True),
        ('all-shard2', ['--all', '--shard', '6/2'], False),
        ('changed-shard1', ['--changed-files', str(changed_files), '--shard', '6/1'], True),
        ('changed-shard2', ['--changed-files', str(changed_files), '--shard', '6/2'], False),
    ):
        log_path = tmp_path / f'runner-empty-{tag}.log'
        environment = os.environ | {
            'PYTHON': bash_path(Path(sys.executable), cwd=REPO_ROOT),
            'RUNNER_LOG': str(log_path),
            'RUNNER_SHELL_LOG': bash_path(log_path, cwd=REPO_ROOT),
            'FIXTURE_SELECTION': '',
        }
        result = subprocess.run(
            bash_command(runner, *arguments, cwd=REPO_ROOT),
            cwd=backend,
            env=environment,
            check=False,
            text=True,
            capture_output=True,
        )

        assert result.returncode == 0, result.stderr
        assert 'No backend unit tests selected' in result.stdout
        expected_log = [
            'select',
            f'preflight:{bash_path(Path(sys.executable), cwd=REPO_ROOT)}',
        ]
        if typecheck_runs:
            expected_log.append(f'typecheck:{bash_path(Path(sys.executable), cwd=REPO_ROOT)}')
        else:
            assert 'Skipping backend type check on shard' in result.stdout
        assert log_path.read_text(encoding='utf-8').splitlines() == expected_log


def test_rotation_reaches_the_selector_and_forced_typecheck_bypasses_the_predicate(tmp_path):
    backend, runner = _sharded_fixture(tmp_path)
    args_log = tmp_path / 'selector-args.txt'
    _write_executable(
        backend / 'scripts' / 'select_backend_unit_tests.py',
        f'''
from pathlib import Path
import os
import sys

args = sys.argv[1:]
Path({str(args_log)!r}).write_text(' '.join(args), encoding='utf-8')
Path(args[args.index('--output') + 1]).write_text(os.environ['FIXTURE_SELECTION'], encoding='utf-8')
Path(args[args.index('--reason-output') + 1]).write_text('fixture selection\\n', encoding='utf-8')
with open(os.environ['RUNNER_LOG'], 'a', encoding='utf-8') as log:
    log.write('select\\n')
'''.lstrip(),
    )
    # A chart-only diff does not need Pyright on its own.
    changed_files = tmp_path / 'changed-files.txt'
    changed_files.write_text('backend/charts/pusher/values.yaml\n', encoding='utf-8', newline='\n')
    shell_python = bash_path(Path(sys.executable), cwd=REPO_ROOT)

    for force, typecheck_expected in (('0', False), ('1', True)):
        log_path = tmp_path / f'runner-rotation-{force}.log'
        environment = os.environ | {
            'PYTHON': shell_python,
            'RUNNER_LOG': str(log_path),
            'RUNNER_SHELL_LOG': bash_path(log_path, cwd=REPO_ROOT),
            'TESTS_OUT': bash_path(tmp_path / f'tests-rotation-{force}.txt', cwd=REPO_ROOT),
            'FIXTURE_SELECTION': ''.join(f'{path}\n' for path in SORTED_PATHS),
            'BACKEND_UNIT_FORCE_TYPECHECK': force,
        }
        result = subprocess.run(
            bash_command(
                runner, '--changed-files', changed_files, '--rotation', '3/8', '--shard', '2/1', cwd=REPO_ROOT
            ),
            cwd=backend,
            env=environment,
            check=False,
            text=True,
            capture_output=True,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert '--rotation 3/8' in args_log.read_text(encoding='utf-8')
        assert (f'typecheck:{shell_python}' in log_path.read_text(encoding='utf-8').splitlines()) is typecheck_expected


@pytest.mark.parametrize('arguments', [['--all', '--rotation', '1/8'], ['--rotation', 'x/8', '--all']])
def test_rotation_requires_a_changed_files_selection(tmp_path, arguments):
    backend, runner = _sharded_fixture(tmp_path)
    result = subprocess.run(
        bash_command(runner, *arguments, cwd=REPO_ROOT), cwd=backend, check=False, text=True, capture_output=True
    )
    assert result.returncode == 2
    assert 'usage' in result.stderr


def _copy_timing_fixture(backend):
    source = REPO_ROOT / 'backend'
    (backend / 'tests/unit').mkdir(parents=True)
    (backend / 'testing').mkdir()
    shutil.copy2(source / 'tests/conftest.py', backend / 'tests/conftest.py')
    shutil.copy2(source / 'testing/fast_collect.py', backend / 'testing/fast_collect.py')
    shutil.copy2(source / 'testing/hermetic_network.py', backend / 'testing/hermetic_network.py')
    shutil.copy2(source / 'testing/import_isolation.py', backend / 'testing/import_isolation.py')


def test_call_cpu_subtracts_the_outermost_cold_import(tmp_path):
    backend = tmp_path / 'backend'
    _copy_timing_fixture(backend)
    (backend / 'timing_outer.py').write_text(
        "import timing_inner\nfrom conftest import cpu_clock\ncpu_clock[0] += 0.31\n", encoding='utf-8'
    )
    (backend / 'timing_inner.py').write_text("from conftest import cpu_clock\ncpu_clock[0] += 0.40\n", encoding='utf-8')
    (backend / 'tests/unit/test_import_cpu.py').write_text(
        """
from importlib.metadata import version

import conftest


def test_cold_first_party_import():
    import timing_outer

    assert version("pytest")

    conftest.cpu_clock[0] += 0.37


def test_warm_import_stays_under_budget():
    import timing_outer
""".lstrip(),
        encoding='utf-8',
    )
    with (backend / 'tests/conftest.py').open('a', encoding='utf-8') as conftest:
        conftest.write('\ncpu_clock = [0.0]\n_cpu_time = lambda: cpu_clock[0]\n')

    result = subprocess.run(
        [sys.executable, '-m', 'pytest', '-q', 'tests/unit/test_import_cpu.py'],
        cwd=backend,
        env=os.environ | {'BACKEND_FAST_UNIT_WARN_SECONDS': '0.1', 'BACKEND_FAST_UNIT_FAIL_SECONDS': '1.0'},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert '0.37s > 0.10s' in result.stdout
    assert '1.08 s call, 0.71 s of it first-time imports of timing_outer' in result.stdout


@pytest.mark.parametrize(
    ('outcome', 'expected_status', 'expected_attempts', 'cleared'),
    [
        ('clears', 0, ['target', 'sibling', 'target'], True),
        ('clears-on-last-check', 0, ['target', 'sibling', 'target', 'target'], True),
        ('still-slow', 1, ['target', 'sibling', 'target', 'target'], False),
        ('assertion', 1, ['target', 'sibling'], False),
        ('recheck-assertion', 1, ['target', 'sibling', 'target'], False),
        ('mixed', 1, ['target', 'sibling', 'target'], True),
    ],
)
def test_ci_confirms_only_timing_overruns(tmp_path, outcome, expected_status, expected_attempts, cleared):
    backend, runner = _sharded_fixture(tmp_path)
    _copy_timing_fixture(backend)
    shutil.copy2(REPO_ROOT / 'backend/test.sh', backend / 'test.sh')
    with (backend / 'tests/conftest.py').open('a', encoding='utf-8') as conftest:
        conftest.write('\ncpu_clock = [0.0]\n_cpu_time = lambda: cpu_clock[0]\n')
    test_file = 'tests/unit/test_recheck.py'
    (backend / test_file).write_text(
        """
import os
from pathlib import Path

import pytest
from conftest import cpu_clock


@pytest.mark.parametrize('case', ['target', 'sibling'], ids=['target with space', 'sibling'])
def test_cpu(case):
    attempts = Path(os.environ['ATTEMPTS'])
    previous = attempts.read_text() if attempts.exists() else ''
    attempts.write_text(previous + case + '\\n')
    outcome = os.environ['OUTCOME']
    if case == 'target':
        prior_attempts = previous.splitlines().count('target')
        clears = (outcome in ('clears', 'mixed') and prior_attempts) or (
            outcome == 'clears-on-last-check' and prior_attempts == 2
        )
        cpu_clock[0] += 0.08 if clears else 1.08
        assert outcome != 'assertion' and not (outcome == 'recheck-assertion' and prior_attempts), 'fixture assertion'
    elif outcome == 'mixed':
        cpu_clock[0] += 1.08
        assert False, 'fixture sibling assertion'
""".lstrip(),
        encoding='utf-8',
    )
    attempts = tmp_path / 'attempts.txt'
    log_path = tmp_path / 'runner.log'
    result = subprocess.run(
        bash_command(runner, '--all', cwd=REPO_ROOT),
        cwd=backend,
        env=os.environ
        | {
            'PYTHON': bash_path(Path(sys.executable), cwd=REPO_ROOT),
            'RUNNER_LOG': str(log_path),
            'RUNNER_SHELL_LOG': bash_path(log_path, cwd=REPO_ROOT),
            'FIXTURE_SELECTION': f'{test_file}\n',
            'BACKEND_PYTEST_WORKERS': '1',
            'ATTEMPTS': str(attempts),
            'OUTCOME': outcome,
        },
        capture_output=True,
        text=True,
        timeout=45,
    )
    output = result.stdout + result.stderr
    assert result.returncode == expected_status, output
    assert attempts.read_text().splitlines() == expected_attempts
    ledger = f'FLAKE-LEDGER timing-guard {test_file}::test_cpu[target with space] 1.080000 0.080000'
    assert (ledger in output) is cleared
    assert ('::warning title=Backend unit timing overrun cleared::' in output) is cleared
    assert ('Backend fast unit duration guard failures' in output) is (outcome == 'still-slow')
