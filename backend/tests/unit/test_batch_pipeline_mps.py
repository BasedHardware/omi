import os
import subprocess

import pytest

from diarizer import batch_pipeline_mps as mps


class Runner:
    def __init__(self, start_code=0, start_raises=None):
        self.calls = []
        self.start_code = start_code
        self.start_raises = start_raises

    def __call__(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        if argv[-1] == '-d':
            if self.start_raises:
                raise self.start_raises
            return subprocess.CompletedProcess(argv, self.start_code)
        return subprocess.CompletedProcess(argv, 0)


def which(name, path=None):
    # The control binary is not on the container PATH; GKE mounts it under DRIVER_BIN.
    assert name == mps.CONTROL
    return '/usr/local/nvidia/bin/nvidia-cuda-mps-control' if path == mps.DRIVER_BIN else None


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv(mps.MPS_ENABLED_ENV, raising=False)
    monkeypatch.delenv(mps.MPS_CLIENT_MEMORY_ENV, raising=False)


def test_starts_daemon_yields_client_env_and_quits_after_the_children():
    run = Runner()
    with mps.mps_daemon(2, run=run, which=which) as env:
        assert set(env) == {'CUDA_MPS_PIPE_DIRECTORY', 'CUDA_MPS_LOG_DIRECTORY'}
        assert all(os.path.isdir(path) for path in env.values())
        ((start, kwargs),) = run.calls
        assert start == ['/usr/local/nvidia/bin/nvidia-cuda-mps-control', '-d']
        assert kwargs['env']['CUDA_MPS_PIPE_DIRECTORY'] == env['CUDA_MPS_PIPE_DIRECTORY']
    stop, kwargs = run.calls[-1]
    assert stop == ['/usr/local/nvidia/bin/nvidia-cuda-mps-control'] and kwargs['input'] == b'quit\n'
    assert kwargs['env']['CUDA_MPS_PIPE_DIRECTORY'] == env['CUDA_MPS_PIPE_DIRECTORY']
    assert not os.path.exists(os.path.dirname(env['CUDA_MPS_PIPE_DIRECTORY']))


@pytest.mark.parametrize('value', ['false', 'False', '0', 'off', 'no'])
def test_kill_switch_leaves_time_slicing(monkeypatch, value):
    monkeypatch.setenv(mps.MPS_ENABLED_ENV, value)
    run = Runner()
    with mps.mps_daemon(3, run=run, which=which) as env:
        assert env == {}
    assert run.calls == []


def test_single_process_pod_never_starts_a_daemon():
    run = Runner()
    with mps.mps_daemon(1, run=run, which=which) as env:
        assert env == {}
    assert run.calls == []


def test_missing_binary_falls_back_without_mps():
    run = Runner()
    with mps.mps_daemon(2, run=run, which=lambda *_args, **_kwargs: None) as env:
        assert env == {}
    assert run.calls == []


@pytest.mark.parametrize(
    'runner',
    [Runner(start_code=1), Runner(start_raises=subprocess.TimeoutExpired('x', 30)), Runner(start_raises=OSError())],
)
def test_failed_start_sends_quit_before_falling_back(runner):
    with mps.mps_daemon(2, run=runner, which=which) as env:
        assert env == {}
    assert [call[1].get('input') for call in runner.calls] == [None, b'quit\n']
    assert not os.path.exists(os.path.dirname(runner.calls[0][1]['env'][mps.MPS_DIRECTORY_ENV[0]]))


def test_quit_failure_is_logged_not_raised(caplog):
    class QuitFails(Runner):
        def __call__(self, argv, **kwargs):
            if argv[-1] != '-d':
                raise subprocess.TimeoutExpired(argv, 30)
            return super().__call__(argv, **kwargs)

    with mps.mps_daemon(2, run=QuitFails(), which=which) as env:
        assert env
    assert 'outcome=stop_failed' in caplog.text


@pytest.mark.parametrize('client_env', [{}, {'CUDA_MPS_PIPE_DIRECTORY': '/tmp/p', 'CUDA_MPS_LOG_DIRECTORY': '/tmp/l'}])
def test_supervisor_sets_the_child_environment_and_restores_its_own(monkeypatch, client_env):
    from contextlib import nullcontext
    from diarizer import batch_pipeline_runtime as runtime

    seen = {}

    def popen(argv, *, env):
        seen.update({key: env[key] for key in mps.MPS_DIRECTORY_ENV if key in env})

    def supervise(count, port):
        runtime.WorkerProcess.spawn(0)
        return 0

    monkeypatch.setenv('BATCH_PIPELINE_WORKER_ENABLED', 'true')
    monkeypatch.delenv(runtime.PROCESS_INDEX_ENV, raising=False)
    for key in mps.MPS_DIRECTORY_ENV:
        monkeypatch.setenv(key, '/ambient')
    monkeypatch.setattr(runtime, 'worker_processes', lambda: 2)
    monkeypatch.setattr(runtime, 'mps_daemon', lambda _: nullcontext(client_env))
    monkeypatch.setattr(runtime.subprocess, 'Popen', popen)
    monkeypatch.setattr(runtime, 'supervise_processes', supervise)
    with pytest.raises(SystemExit) as exit_info:
        runtime.main()
    assert exit_info.value.code == 0
    assert seen == client_env
    assert all(os.environ[key] == '/ambient' for key in mps.MPS_DIRECTORY_ENV)


def test_memory_limit_is_set_before_clients_start(monkeypatch):
    monkeypatch.setenv(mps.MPS_CLIENT_MEMORY_ENV, '7g')
    run = Runner()
    with mps.mps_daemon(3, run=run, which=which) as env:
        assert env
        assert [call[1].get('input') for call in run.calls] == [None, b'set_default_device_pinned_mem_limit 0 7G\n']


@pytest.mark.parametrize('value', ['7', '7T', '0G', 'lots', '1 G'])
def test_invalid_memory_limit_is_ignored(monkeypatch, value):
    monkeypatch.setenv(mps.MPS_CLIENT_MEMORY_ENV, value)
    run = Runner()
    with mps.mps_daemon(2, run=run, which=which) as env:
        assert env
        assert len(run.calls) == 1


def test_unset_memory_limit_sends_no_cap():
    run = Runner()
    with mps.mps_daemon(2, run=run, which=which):
        assert len(run.calls) == 1


@pytest.mark.parametrize('value', ['', '7', '0G', '1 G'])
def test_three_clients_require_a_valid_cap_before_start(monkeypatch, value):
    monkeypatch.setenv(mps.MPS_CLIENT_MEMORY_ENV, value)
    run = Runner()
    with pytest.raises(RuntimeError, match='valid cap'), mps.mps_daemon(3, run=run, which=which):
        pytest.fail('started without a cap')
    assert run.calls == []


@pytest.mark.parametrize('failure', ['exit', 'timeout', 'stdout', 'stderr'])
def test_unconfirmed_cap_cleans_up_without_starting_clients(monkeypatch, failure):
    monkeypatch.setenv(mps.MPS_CLIENT_MEMORY_ENV, '7G')
    calls = []

    def run(argv, *, input, **kwargs):
        calls.append(input)
        if input == b'set_default_device_pinned_mem_limit 0 7G\n':
            if failure == 'timeout':
                raise subprocess.TimeoutExpired(argv, 30)
            return subprocess.CompletedProcess(
                argv,
                int(failure == 'exit'),
                stdout=b'Error' if failure == 'stdout' else b'',
                stderr=b'Error' if failure == 'stderr' else b'',
            )
        return subprocess.CompletedProcess(argv, 0)

    with pytest.raises(RuntimeError, match='memory_limit_failed'), mps.mps_daemon(3, run=run, which=which):
        pytest.fail('started with an unconfirmed cap')
    assert calls == [None, b'set_default_device_pinned_mem_limit 0 7G\n', b'quit\n']


def test_three_clients_fail_when_the_daemon_cannot_start(monkeypatch):
    monkeypatch.setenv(mps.MPS_CLIENT_MEMORY_ENV, '7G')
    with pytest.raises(RuntimeError, match='daemon_start_failed'), mps.mps_daemon(
        3, run=Runner(start_code=1), which=which
    ):
        pytest.fail('started without a daemon')


def test_pipe_directory_failure_falls_back_without_mps(monkeypatch, caplog):
    def broken(*_args, **_kwargs):
        raise OSError('no space left on device')

    monkeypatch.setattr(mps.tempfile, 'mkdtemp', broken)
    run = Runner()
    with mps.mps_daemon(2, run=run, which=which) as env:
        assert env == {}
    assert run.calls == []
    assert 'outcome=unavailable reason=pipe_directory_failed' in caplog.text


def test_kill_switch_records_no_fallback(monkeypatch, caplog):
    monkeypatch.setenv(mps.MPS_ENABLED_ENV, 'false')
    with mps.mps_daemon(2, run=Runner(), which=which):
        pass
    assert 'outcome=unavailable' not in caplog.text
