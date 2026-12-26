"""Behavior tests for the backend unit-test runner's failure guidance."""

import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from testing.shell import bash_command, bash_path

BACKEND_DIR = Path(__file__).resolve().parents[2]
TEST_RUNNER = BACKEND_DIR / "test.sh"


def _write_executable(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8", newline="\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


@pytest.mark.parametrize("file_isolation", ["0", "1"])
def test_runner_blocks_unused_langsmith_plugin_but_keeps_asyncio(tmp_path, file_isolation):
    probe = tmp_path / "test_plugin_probe.py"
    probe.write_text(
        "import sys\n"
        "import pytest\n"
        "@pytest.mark.asyncio\n"
        "async def test_plugins(pytestconfig):\n"
        "    assert pytestconfig.pluginmanager.is_blocked('langsmith_plugin')\n"
        "    assert 'langsmith.pytest_plugin' not in sys.modules\n"
        "    assert pytestconfig.pluginmanager.hasplugin('asyncio')\n"
        f"    assert pytestconfig.pluginmanager.is_blocked('xdist.looponfail') == {file_isolation == '1'}\n"
        f"    assert pytestconfig.pluginmanager.is_blocked('pytest_httpserver') == {file_isolation == '1'}\n",
        encoding="utf-8",
    )
    selected_tests = tmp_path / "selected-tests.txt"
    selected_tests.write_text(bash_path(probe, cwd=BACKEND_DIR) + "\n", encoding="utf-8", newline="\n")
    result = subprocess.run(
        bash_command(TEST_RUNNER, cwd=BACKEND_DIR),
        cwd=BACKEND_DIR,
        env=os.environ
        | {
            "PYTHON": bash_path(Path(sys.executable), cwd=BACKEND_DIR),
            "BACKEND_UNIT_TEST_FILE_LIST": bash_path(selected_tests, cwd=BACKEND_DIR),
            "BACKEND_PYTEST_FILE_ISOLATION": file_isolation,
            "BACKEND_PYTEST_PARALLEL_SESSION": "0",
            "BACKEND_PYTEST_XDIST": "0",
            "BACKEND_PYTEST_WORKERS": "1",
        },
        text=True,
        capture_output=True,
        check=False,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "1 passed" in result.stdout


def test_shard_summary_names_failing_tests(tmp_path):
    probe = tmp_path / "test_shard_summary_probe.py"
    probe.write_text(
        "import pytest\n"
        "def test_passes():\n"
        "    pass\n"
        "@pytest.mark.parametrize('value', ['<bad value>'])\n"
        "def test_fails(value):\n"
        "    assert not value\n",
        encoding="utf-8",
    )
    selected_tests = tmp_path / "selected-tests.txt"
    selected_tests.write_text(bash_path(probe, cwd=BACKEND_DIR) + "\n", encoding="utf-8")
    summary = tmp_path / "summary.md"

    result = subprocess.run(
        bash_command(TEST_RUNNER, cwd=BACKEND_DIR),
        cwd=BACKEND_DIR,
        env=os.environ
        | {
            "PYTHON": bash_path(Path(sys.executable), cwd=BACKEND_DIR),
            "BACKEND_UNIT_TEST_FILE_LIST": bash_path(selected_tests, cwd=BACKEND_DIR),
            "BACKEND_PYTEST_FILE_ISOLATION": "1",
            "BACKEND_PYTEST_PARALLEL_SESSION": "0",
            "BACKEND_PYTEST_WORKERS": "1",
            "BACKEND_UNIT_SHARD_SUMMARY": "1",
            "GITHUB_STEP_SUMMARY": str(summary),
        },
        text=True,
        capture_output=True,
        check=False,
        timeout=30,
    )

    assert result.returncode == 1, result.stdout + result.stderr
    lines = summary.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert lines[0].endswith("test_shard_summary_probe.py::test_fails[&lt;bad value&gt;]</code> (call)")


@pytest.mark.parametrize("file_isolation", ["0", "1"])
def test_explicit_file_list_honors_hermetic_e2e_paths(tmp_path, file_isolation):
    selected_tests = tmp_path / "selected-tests.txt"
    selected_tests.write_text(
        "tests/unit/test_example.py\ntesting/e2e/test_listen_pusher_wire_contract.py\n", encoding="utf-8", newline="\n"
    )
    captured_arguments = tmp_path / "pytest-arguments.txt"
    fake_python = tmp_path / "fake-python"
    _write_executable(
        fake_python,
        "#!/usr/bin/env bash\n"
        "if [[ \"$1\" == \"-m\" && \"$2\" == \"pytest\" ]]; then\n"
        "  printf '%s\\n' \"$@\" >> \"$CAPTURED_ARGUMENTS\"\n"
        "fi\n"
        "exit 0\n",
    )
    result = subprocess.run(
        bash_command(TEST_RUNNER, cwd=BACKEND_DIR),
        cwd=BACKEND_DIR,
        env=os.environ
        | {
            "PYTHON": bash_path(fake_python, cwd=BACKEND_DIR),
            "BACKEND_UNIT_TEST_FILE_LIST": bash_path(selected_tests, cwd=BACKEND_DIR),
            "BACKEND_PYTEST_FILE_ISOLATION": file_isolation,
            "BACKEND_PYTEST_PARALLEL_SESSION": "0",
            "BACKEND_PYTEST_XDIST": "0",
            "BACKEND_PYTEST_WORKERS": "1",
            "CAPTURED_ARGUMENTS": bash_path(captured_arguments, cwd=BACKEND_DIR),
        },
        text=True,
        capture_output=True,
        check=False,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    arguments = captured_arguments.read_text().splitlines()
    assert arguments.count("tests/unit/test_example.py") == 1
    assert arguments.count("testing/e2e/test_listen_pusher_wire_contract.py") == 1


def test_file_isolation_failure_prints_exact_rerun_guidance(tmp_path):
    selected_tests = tmp_path / "selected-tests.txt"
    selected_tests.write_text("tests/unit/test_example_failure.py\n", encoding="utf-8", newline="\n")

    fake_python = tmp_path / "fake-python"
    _write_executable(
        fake_python,
        "#!/usr/bin/env bash\n"
        "if [[ \"$1\" == \"-m\" && \"$2\" == \"pytest\" ]]; then\n"
        "  exit 1\n"
        "fi\n"
        "exit 0\n",
    )

    environment = os.environ | {
        "PYTHON": bash_path(fake_python, cwd=BACKEND_DIR),
        "BACKEND_UNIT_TEST_FILE_LIST": bash_path(selected_tests, cwd=BACKEND_DIR),
        "BACKEND_PYTEST_WORKERS": "1",
        "BACKEND_PYTEST_PARALLEL_SESSION": "0",
    }
    result = subprocess.run(
        bash_command(TEST_RUNNER, cwd=BACKEND_DIR),
        cwd=BACKEND_DIR,
        env=environment,
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 1
    assert "Backend unit test file failed: tests/unit/test_example_failure.py (status 1)" in result.stdout
    assert "Backend unit suite failed." in result.stdout
    assert "Reproduce only the failed file(s) with the same test.sh runner and timing guard:" in result.stdout
    assert "echo tests/unit/test_example_failure.py >> /tmp/omi-backend-unit-failures.txt" in result.stdout
    assert "BACKEND_UNIT_TEST_FILE_LIST=/tmp/omi-backend-unit-failures.txt bash test.sh" in result.stdout
    assert "Do not use bare pytest for fast-unit timing failures" in result.stdout


def test_file_isolation_caps_native_pools_and_scrubs_hook_git_and_google_environment(tmp_path):
    selected_tests = tmp_path / "selected-tests.txt"
    selected_tests.write_text("tests/unit/test_example_success.py\n", encoding="utf-8", newline="\n")
    captured_environment = tmp_path / "native-thread-environment.txt"

    fake_python = tmp_path / "fake-python"
    _write_executable(
        fake_python,
        "#!/usr/bin/env bash\n"
        "if [[ \"$1\" == \"-m\" && \"$2\" == \"pytest\" ]]; then\n"
        "  printf '%s\\n' \"$OMP_NUM_THREADS\" \"$OPENBLAS_NUM_THREADS\" \"$MKL_NUM_THREADS\" "
        "\"$VECLIB_MAXIMUM_THREADS\" \"$NUMEXPR_NUM_THREADS\" \"$BLIS_NUM_THREADS\" "
        "\"${GIT_DIR-unset}\" \"${GIT_WORK_TREE-unset}\" \"${GIT_INDEX_FILE-unset}\" "
        "\"${GOOGLE_APPLICATION_CREDENTIALS-unset}\" \"${CLOUDSDK_CONFIG-unset}\" \"${CLOUDSDK_CORE_PROJECT-unset}\" "
        "> \"$CAPTURED_ENVIRONMENT\"\n"
        "fi\n"
        "exit 0\n",
    )

    environment = os.environ | {
        "PYTHON": bash_path(fake_python, cwd=BACKEND_DIR),
        "BACKEND_UNIT_TEST_FILE_LIST": bash_path(selected_tests, cwd=BACKEND_DIR),
        "BACKEND_PYTEST_WORKERS": "1",
        "BACKEND_PYTEST_PARALLEL_SESSION": "0",
        "CAPTURED_ENVIRONMENT": bash_path(captured_environment, cwd=BACKEND_DIR),
        "GIT_DIR": subprocess.check_output(["git", "rev-parse", "--git-dir"], cwd=BACKEND_DIR, text=True).strip(),
        "GIT_WORK_TREE": str(BACKEND_DIR.parent),
        "GIT_INDEX_FILE": str(tmp_path / "outer-index"),
        # An agent shell on a GCP tier must not lend its credentials to unit tests.
        "GOOGLE_APPLICATION_CREDENTIALS": str(tmp_path / "agent-adc.json"),
        "CLOUDSDK_CONFIG": str(tmp_path / "agent-gcloud"),
        "CLOUDSDK_CORE_PROJECT": "prod-project",
    }
    for variable in (
        "OMP_NUM_THREADS",
        "OPENBLAS_NUM_THREADS",
        "MKL_NUM_THREADS",
        "VECLIB_MAXIMUM_THREADS",
        "NUMEXPR_NUM_THREADS",
        "BLIS_NUM_THREADS",
    ):
        environment.pop(variable, None)

    result = subprocess.run(
        bash_command(TEST_RUNNER, cwd=BACKEND_DIR),
        cwd=BACKEND_DIR,
        env=environment,
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0
    assert captured_environment.read_text(encoding="utf-8").splitlines() == ["1"] * 6 + ["unset"] * 6

    overrides = {
        "OMP_NUM_THREADS": "2",
        "OPENBLAS_NUM_THREADS": "3",
        "MKL_NUM_THREADS": "4",
        "VECLIB_MAXIMUM_THREADS": "5",
        "NUMEXPR_NUM_THREADS": "6",
        "BLIS_NUM_THREADS": "7",
    }
    override_result = subprocess.run(
        bash_command(TEST_RUNNER, cwd=BACKEND_DIR),
        cwd=BACKEND_DIR,
        env=environment | overrides,
        text=True,
        capture_output=True,
        check=False,
    )

    assert override_result.returncode == 0
    assert captured_environment.read_text(encoding="utf-8").splitlines() == list(overrides.values()) + ["unset"] * 6


def test_file_isolation_reuses_first_worker_that_finishes(tmp_path):
    """A short later file must not wait behind an earlier blocked file.

    The fake slow test is released only by the third file. An oldest-PID wait
    stalls until the slow-test fallback timeout; completion-driven scheduling
    starts the third file as soon as the second (fast) file finishes.
    """

    selected_tests = tmp_path / "selected-tests.txt"
    selected_tests.write_text(
        "tests/unit/test_slow.py\ntests/unit/test_fast.py\ntests/unit/test_releases_slow.py\n",
        encoding="utf-8",
        newline="\n",
    )
    control_dir = tmp_path / "control"
    control_dir.mkdir()

    fake_python = tmp_path / "fake-python"
    _write_executable(
        fake_python,
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        'control_dir="$CONTROL_DIR"\n'
        'test_path="${!#}"\n'
        'case "$test_path" in\n'
        "  tests/unit/test_slow.py)\n"
        '    touch "$control_dir/slow-started"\n'
        "    for _ in $(seq 1 100); do\n"
        '      if [[ -f "$control_dir/release-slow" ]]; then\n'
        "        exit 0\n"
        "      fi\n"
        "      sleep 0.01\n"
        "    done\n"
        '    touch "$control_dir/slow-released-by-timeout"\n'
        "    ;;\n"
        "  tests/unit/test_fast.py)\n"
        '    touch "$control_dir/fast-finished"\n'
        "    ;;\n"
        "  tests/unit/test_releases_slow.py)\n"
        '    [[ -f "$control_dir/slow-released-by-timeout" ]] || touch "$control_dir/reused-finished-worker"\n'
        '    touch "$control_dir/release-slow"\n'
        "    ;;\n"
        "esac\n",
    )

    result = subprocess.run(
        bash_command(TEST_RUNNER, cwd=BACKEND_DIR),
        cwd=BACKEND_DIR,
        env=os.environ
        | {
            "PYTHON": bash_path(fake_python, cwd=BACKEND_DIR),
            "BACKEND_UNIT_TEST_FILE_LIST": bash_path(selected_tests, cwd=BACKEND_DIR),
            "BACKEND_PYTEST_WORKERS": "2",
            "BACKEND_PYTEST_PARALLEL_SESSION": "0",
            "CONTROL_DIR": bash_path(control_dir, cwd=BACKEND_DIR),
        },
        text=True,
        capture_output=True,
        check=False,
        timeout=5,
    )

    assert result.returncode == 0, result.stderr
    assert (control_dir / "fast-finished").is_file()
    assert (control_dir / "reused-finished-worker").is_file()
    assert not (control_dir / "slow-released-by-timeout").exists()


def test_file_isolation_reaps_worker_that_dies_before_status(tmp_path):
    """A worker killed before writing its status must not hang the scheduler.

    Without a liveness check for exited-but-statusless PIDs, the final drain
    loop spins forever waiting for a file that will never arrive. The runner
    must detect the dead child, reap it, and fail the suite.
    """

    selected_tests = tmp_path / "selected-tests.txt"
    selected_tests.write_text(
        "tests/unit/test_crash.py\ntests/unit/test_ok.py\n",
        encoding="utf-8",
        newline="\n",
    )

    fake_python = tmp_path / "fake-python"
    _write_executable(
        fake_python,
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        'test_path="${!#}"\n'
        'case "$test_path" in\n'
        "  tests/unit/test_crash.py)\n"
        # Kill the parent subshell so NO status file is ever written.
        # This simulates an OOM/signal crash before status handoff.
        "    kill -9 $PPID\n"
        "    exit 137\n"
        "    ;;\n"
        "  tests/unit/test_ok.py)\n"
        "    exit 0\n"
        "    ;;\n"
        "esac\n",
    )

    # Remove the timeout intermediary only for this worker-death probe so
    # $PPID remains the scheduler's worker subshell on every host. Timeout
    # enforcement itself is exercised by the file-budget probes below.
    _write_executable(tmp_path / "timeout", '#!/usr/bin/env bash\nshift 3\nexec "$@"\n')

    result = subprocess.run(
        bash_command(TEST_RUNNER, cwd=BACKEND_DIR),
        cwd=BACKEND_DIR,
        env=os.environ
        | {
            "PATH": str(tmp_path) + os.pathsep + os.environ["PATH"],
            "PYTHON": bash_path(fake_python, cwd=BACKEND_DIR),
            "BACKEND_UNIT_TEST_FILE_LIST": bash_path(selected_tests, cwd=BACKEND_DIR),
            "BACKEND_PYTEST_WORKERS": "1",
            "BACKEND_PYTEST_PARALLEL_SESSION": "0",
        },
        text=True,
        capture_output=True,
        check=False,
        timeout=10,
    )

    # The suite must fail, not hang (timeout=10 would raise subprocess.TimeoutExpired).
    assert result.returncode == 1, result.stderr
    assert "test_crash.py" in result.stdout
    assert "worker exited before writing status" in result.stdout


def _recording_python(tmp_path: Path, *, real_checker: bool = False) -> Path:
    """Fake interpreter that records one line per ``-m pytest`` invocation."""
    fake_python = tmp_path / "recording-python"
    checker_branch = (
        f'if [[ "${{1:-}}" == *check_module_stub_pollution.py || "${{1:-}}" == "${{FAKE_CHECKER:-}}" ]]; then\n'
        f'  exec "{sys.executable}" "$@"\n'
        f"fi\n"
        if real_checker
        else 'if [[ "${1:-}" == *check_module_stub_pollution.py || "${1:-}" == "${FAKE_CHECKER:-}" ]]; then\n'
        '  if [[ -n "${FAKE_CHECKER_EXIT:-}" && "${FAKE_CHECKER_EXIT}" != "0" ]]; then\n'
        '    exit "${FAKE_CHECKER_EXIT}"\n'
        "  fi\n"
        '  if [[ -n "${FAKE_ISOLATE_SET:-}" ]]; then\n'
        '    cat "$FAKE_ISOLATE_SET"\n'
        "  fi\n"
        "  exit 0\n"
        "fi\n"
    )
    _write_executable(
        fake_python,
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n" + checker_branch + 'if [[ "${1:-}" == "-c" ]]; then exit 0; fi\n'
        'if [[ "${1:-}" == "-m" && "${2:-}" == "pytest" ]]; then\n'
        "  shift 2\n"
        '  printf \'%s\\n\' "$*" >> "$INVOCATION_LOG"\n'
        "fi\n"
        'exit "${FAKE_PYTEST_STATUS:-0}"\n',
    )
    return fake_python


def test_partition_isolates_checker_offenders_and_chunks_the_rest_by_default(tmp_path):
    """Import-time mutators get per-file isolation; clean files run in bounded chunks without xdist."""
    isolate_set = tmp_path / "isolate-set.txt"
    isolate_set.write_text(
        "tests/unit/test_legacy_stub.py\n",
        encoding="utf-8",
        newline="\n",
    )
    selected_tests = tmp_path / "selected-tests.txt"
    selected_tests.write_text(
        "tests/unit/test_clean_a.py\n"
        "tests/unit/test_legacy_stub.py\n"
        "tests/unit/test_clean_b.py\n"
        "tests/unit/test_clean_c.py\n",
        encoding="utf-8",
        newline="\n",
    )
    invocation_log = tmp_path / "invocations.txt"

    env = os.environ | {
        "PYTHON": bash_path(_recording_python(tmp_path), cwd=BACKEND_DIR),
        "BACKEND_UNIT_TEST_FILE_LIST": bash_path(selected_tests, cwd=BACKEND_DIR),
        "BACKEND_PYTEST_WORKERS": "2",
        "BACKEND_PYTEST_BATCH_CHUNK": "2",
        "FAKE_ISOLATE_SET": bash_path(isolate_set, cwd=BACKEND_DIR),
        "INVOCATION_LOG": bash_path(invocation_log, cwd=BACKEND_DIR),
    }
    env.pop("BACKEND_PYTEST_PARALLEL_SESSION", None)

    result = subprocess.run(
        bash_command(TEST_RUNNER, cwd=BACKEND_DIR),
        cwd=BACKEND_DIR,
        env=env,
        text=True,
        capture_output=True,
        check=False,
        timeout=30,
    )

    assert result.returncode == 0, result.stderr
    invocations = invocation_log.read_text(encoding="utf-8").splitlines()
    # 1 isolated process + 2 chunks (sizes 2 and 1) = 3 pytest invocations total.
    assert len(invocations) == 3, invocations

    isolated = [line for line in invocations if "tests/unit/test_legacy_stub.py" in line]
    chunk1 = [line for line in invocations if "tests/unit/test_clean_a.py" in line]
    # Stripe the descending shard order so a and b can execute concurrently.
    chunk2 = [line for line in invocations if "tests/unit/test_clean_b.py" in line]
    assert len(isolated) == 1 and len(chunk1) == 1 and len(chunk2) == 1
    assert "test_clean_a.py" not in isolated[0] and "test_clean_c.py" not in isolated[0]
    assert "tests/unit/test_clean_c.py" in chunk1[0]
    assert "test_legacy_stub.py" not in chunk1[0]
    assert "test_clean_b.py" not in chunk1[0]
    assert all("--dist=loadfile" not in line and "-n" not in line.split() for line in invocations)
    assert "Partition: 3 file(s) in 2 chunk(s) of up to 2, 1 file(s) in per-file isolation." in result.stdout


@pytest.mark.parametrize(
    ("file_count", "workers", "chunk_setting", "expected_sizes"),
    [
        (130, "1", None, [44, 43, 43]),
        # A selection too small to fill every worker with 60-file chunks is split as chunks of 20 were.
        (70, "4", None, [18, 18, 17, 17]),
        (25, "4", None, [13, 12]),
        # Rollback value, and a value past the cap falling back to the default.
        (70, "4", "20", [18, 18, 17, 17]),
        (130, "1", "20", [19, 19, 19, 19, 18, 18, 18]),
        (130, "1", "61", [44, 43, 43]),
    ],
)
def test_chunk_size_default_cap_rollback_and_worker_floor(tmp_path, file_count, workers, chunk_setting, expected_sizes):
    paths = [f"tests/unit/test_clean_{index}.py" for index in range(file_count)]
    selected_tests = tmp_path / "selected-tests.txt"
    selected_tests.write_text("\n".join(paths) + "\n", encoding="utf-8", newline="\n")
    invocation_log = tmp_path / "invocations.txt"
    env = os.environ | {
        "PYTHON": bash_path(_recording_python(tmp_path), cwd=BACKEND_DIR),
        "BACKEND_UNIT_TEST_FILE_LIST": bash_path(selected_tests, cwd=BACKEND_DIR),
        "BACKEND_PYTEST_WORKERS": workers,
        "INVOCATION_LOG": bash_path(invocation_log, cwd=BACKEND_DIR),
    }
    env.pop("BACKEND_PYTEST_PARALLEL_SESSION", None)
    env.pop("BACKEND_PYTEST_BATCH_CHUNK", None)
    if chunk_setting is not None:
        env["BACKEND_PYTEST_BATCH_CHUNK"] = chunk_setting

    result = subprocess.run(
        bash_command(TEST_RUNNER, cwd=BACKEND_DIR),
        cwd=BACKEND_DIR,
        env=env,
        text=True,
        capture_output=True,
        check=False,
        timeout=30,
    )

    assert result.returncode == 0, result.stderr
    chunks = [
        [word for word in line.split() if word.startswith("tests/unit/")]
        for line in invocation_log.read_text(encoding="utf-8").splitlines()
    ]
    assert sorted(map(len, chunks), reverse=True) == expected_sizes
    assert sorted(path for chunk in chunks for path in chunk) == sorted(paths)


def test_every_file_gets_its_own_process_when_parallel_session_is_disabled(tmp_path):
    """BACKEND_PYTEST_PARALLEL_SESSION=0 disables chunking and isolates every file."""
    selected_tests = tmp_path / "selected-tests.txt"
    selected_tests.write_text(
        "tests/unit/test_clean_a.py\ntests/unit/test_clean_b.py\n",
        encoding="utf-8",
        newline="\n",
    )
    invocation_log = tmp_path / "invocations.txt"

    result = subprocess.run(
        bash_command(TEST_RUNNER, cwd=BACKEND_DIR),
        cwd=BACKEND_DIR,
        env=os.environ
        | {
            "PYTHON": bash_path(_recording_python(tmp_path), cwd=BACKEND_DIR),
            "BACKEND_UNIT_TEST_FILE_LIST": bash_path(selected_tests, cwd=BACKEND_DIR),
            "BACKEND_PYTEST_WORKERS": "1",
            "BACKEND_PYTEST_PARALLEL_SESSION": "0",
            "INVOCATION_LOG": bash_path(invocation_log, cwd=BACKEND_DIR),
        },
        text=True,
        capture_output=True,
        check=False,
        timeout=30,
    )

    assert result.returncode == 0, result.stderr
    invocations = invocation_log.read_text(encoding="utf-8").splitlines()
    assert len(invocations) == 2, invocations
    assert all("--dist=loadfile" not in line for line in invocations)
    assert "Partition:" not in result.stdout


def test_missing_or_failing_checker_fails_closed_to_per_file_isolation(tmp_path):
    """If the module-stub checker is missing or exits non-zero, isolate every file (never fall open)."""
    selected_tests = tmp_path / "selected-tests.txt"
    selected_tests.write_text(
        "tests/unit/test_clean_a.py\ntests/unit/test_clean_b.py\n",
        encoding="utf-8",
        newline="\n",
    )
    for label, extra_env in (
        ("missing", {"BACKEND_MODULE_STUB_CHECKER": str(tmp_path / "no-such-checker.py")}),
        ("nonzero", {"FAKE_CHECKER_EXIT": "2"}),
    ):
        invocation_log = tmp_path / f"invocations-{label}.txt"
        result = subprocess.run(
            bash_command(TEST_RUNNER, cwd=BACKEND_DIR),
            cwd=BACKEND_DIR,
            env=os.environ
            | {
                "PYTHON": bash_path(_recording_python(tmp_path), cwd=BACKEND_DIR),
                "BACKEND_UNIT_TEST_FILE_LIST": bash_path(selected_tests, cwd=BACKEND_DIR),
                "BACKEND_PYTEST_WORKERS": "1",
                "BACKEND_PYTEST_PARALLEL_SESSION": "1",
                "INVOCATION_LOG": bash_path(invocation_log, cwd=BACKEND_DIR),
            }
            | extra_env,
            text=True,
            capture_output=True,
            check=False,
            timeout=30,
        )
        assert result.returncode == 0, (label, result.stderr)
        invocations = invocation_log.read_text(encoding="utf-8").splitlines()
        assert len(invocations) == 2, (label, invocations)
        assert "isolating every file" in result.stderr, (label, result.stderr)


def test_parallel_partition_failure_names_the_failing_files_and_fails_the_suite(tmp_path):
    """One chunk process for many files still has to report per file.

    The rerun guidance is only useful if it names the file that failed, so the
    chunk's failures are read back out of pytest's short summary.
    """
    selected_tests = tmp_path / "selected-tests.txt"
    selected_tests.write_text(
        "tests/unit/test_clean_a.py\ntests/unit/test_clean_b.py\n",
        encoding="utf-8",
        newline="\n",
    )

    fake_python = tmp_path / "fake-python"
    _write_executable(
        fake_python,
        "#!/usr/bin/env bash\n"
        'if [[ "${1:-}" == *check_module_stub_pollution.py ]]; then exit 0; fi\n'
        'if [[ "${1:-}" == "-c" ]]; then exit 0; fi\n'
        'if [[ "${1:-}" == "-m" && "${2:-}" == "pytest" ]]; then\n'
        "  echo 'FAILED tests/unit/test_clean_b.py::test_thing - AssertionError: boom'\n"
        "  echo 'ERROR tests/unit/test_clean_a.py - ImportError: no such module'\n"
        # Application ERROR log lines must not be misattributed as failed test files.
        "  echo 'ERROR utils.conversations.merge_conversations:merge_conversations.py:1127 boom'\n"
        # Session-level gates (the fast-unit duration guard) fail no test, so they
        # announce their files with this marker instead. See tests/conftest.py.
        "  echo 'BACKEND-UNIT-FAILED-FILE tests/unit/test_clean_c.py'\n" "  exit 1\n" "fi\n" "exit 0\n",
    )

    result = subprocess.run(
        bash_command(TEST_RUNNER, cwd=BACKEND_DIR),
        cwd=BACKEND_DIR,
        env=os.environ
        | {
            "PYTHON": bash_path(fake_python, cwd=BACKEND_DIR),
            "BACKEND_UNIT_TEST_FILE_LIST": bash_path(selected_tests, cwd=BACKEND_DIR),
            "BACKEND_PYTEST_WORKERS": "2",
            "BACKEND_PYTEST_PARALLEL_SESSION": "1",
        },
        text=True,
        capture_output=True,
        check=False,
        timeout=30,
    )

    assert result.returncode == 1, result.stdout
    assert "Backend unit test file failed: tests/unit/test_clean_a.py (status 1)" in result.stdout
    assert "Backend unit test file failed: tests/unit/test_clean_b.py (status 1)" in result.stdout
    assert "Backend unit test file failed: tests/unit/test_clean_c.py (status 1)" in result.stdout
    assert "echo tests/unit/test_clean_a.py >> /tmp/omi-backend-unit-failures.txt" in result.stdout
    assert "echo tests/unit/test_clean_b.py >> /tmp/omi-backend-unit-failures.txt" in result.stdout
    assert "echo tests/unit/test_clean_c.py >> /tmp/omi-backend-unit-failures.txt" in result.stdout
    assert "Backend unit test file failed: utils.conversations.merge_conversations" not in result.stdout


@pytest.mark.parametrize("chunk_status", [1, 2])
def test_file_that_fails_in_a_chunk_is_decided_by_its_own_process(tmp_path, chunk_status):
    """State leaked by a neighbour does not fail the suite; a real failure still does."""
    selected_tests = tmp_path / "selected-tests.txt"
    selected_tests.write_text(
        "tests/unit/test_clean_a.py\ntests/unit/test_clean_b.py\n", encoding="utf-8", newline="\n"
    )
    invocation_log = tmp_path / "invocations.log"
    fake_python = tmp_path / "fake-python"
    _write_executable(
        fake_python,
        "#!/usr/bin/env bash\n"
        'if [[ "${1:-}" != "-m" || "${2:-}" != "pytest" ]]; then exit 0; fi\n'
        'printf \'%s\\n\' "$*" >> "$INVOCATION_LOG"\n'
        'if [[ "$*" == *test_clean_a.py*test_clean_b.py* ]]; then\n'
        "  echo 'FAILED tests/unit/test_clean_a.py::test_x - AssertionError'\n"
        # The duration guard names a file without naming a test.
        "  echo 'BACKEND-UNIT-FAILED-FILE tests/unit/test_clean_c.py'\n"
        "  echo 'FAILED tests/unit/test_clean_b.py::test_y - AssertionError'\n"
        '  exit "$CHUNK_STATUS"\n'
        "fi\n"
        'if [[ "$*" == *"$BROKEN_FILE"* ]]; then exit 1; fi\n'
        "exit 0\n",
    )

    def run(broken_file):
        invocation_log.write_text("", encoding="utf-8")
        result = subprocess.run(
            bash_command(TEST_RUNNER, cwd=BACKEND_DIR),
            cwd=BACKEND_DIR,
            env=os.environ
            | {
                "PYTHON": bash_path(fake_python, cwd=BACKEND_DIR),
                "INVOCATION_LOG": bash_path(invocation_log, cwd=BACKEND_DIR),
                "BACKEND_UNIT_TEST_FILE_LIST": bash_path(selected_tests, cwd=BACKEND_DIR),
                "BACKEND_PYTEST_PARALLEL_SESSION": "1",
                "CHUNK_STATUS": str(chunk_status),
                "BROKEN_FILE": broken_file,
            },
            text=True,
            capture_output=True,
            check=False,
            timeout=30,
        )
        return result, len(invocation_log.read_text(encoding="utf-8").splitlines())

    leaked, leaked_runs = run("no-such-file")
    broken, broken_runs = run("test_clean_b.py")

    if chunk_status == 2:
        # Pytest stopped early, so files that never ran cannot be cleared.
        assert (leaked.returncode, leaked_runs, broken.returncode, broken_runs) == (1, 1, 1, 1)
        return
    assert leaked.returncode == 0, leaked.stdout
    assert leaked_runs == 4
    assert "tests/unit/test_clean_a.py failed in chunk 1 and passed alone: test_x" in leaked.stdout
    assert "tests/unit/test_clean_c.py failed in chunk 1 and passed alone: no test named" in leaked.stdout
    assert "Backend unit suite failed." not in leaked.stdout
    assert broken.returncode == 1, broken.stdout
    assert broken_runs == 4
    assert "Backend unit test file failed: tests/unit/test_clean_b.py (status 1)" in broken.stdout
    assert "Backend unit test file failed: tests/unit/test_clean_a.py" not in broken.stdout


def test_parallel_partition_failure_without_a_named_file_points_back_at_per_file_isolation(tmp_path):
    """A crash with no short summary must still fail loudly and stay actionable."""
    selected_tests = tmp_path / "selected-tests.txt"
    selected_tests.write_text("tests/unit/test_clean_a.py\n", encoding="utf-8", newline="\n")

    fake_python = tmp_path / "fake-python"
    _write_executable(
        fake_python,
        "#!/usr/bin/env bash\n"
        'if [[ "${1:-}" == *check_module_stub_pollution.py ]]; then exit 0; fi\n'
        'if [[ "${1:-}" == "-c" ]]; then exit 0; fi\n'
        'if [[ "${1:-}" == "-m" && "${2:-}" == "pytest" ]]; then exit 134; fi\n'
        "exit 0\n",
    )

    result = subprocess.run(
        bash_command(TEST_RUNNER, cwd=BACKEND_DIR),
        cwd=BACKEND_DIR,
        env=os.environ
        | {
            "PYTHON": bash_path(fake_python, cwd=BACKEND_DIR),
            "BACKEND_UNIT_TEST_FILE_LIST": bash_path(selected_tests, cwd=BACKEND_DIR),
            "BACKEND_PYTEST_WORKERS": "1",
            "BACKEND_PYTEST_PARALLEL_SESSION": "1",
        },
        text=True,
        capture_output=True,
        check=False,
        timeout=30,
    )

    assert result.returncode == 1, result.stdout
    assert "Backend unit chunk 1 failed (status 134) without naming a file." in result.stdout
    assert "BACKEND_PYTEST_PARALLEL_SESSION=0" in result.stdout
    assert "echo tests/unit/test_clean_a.py >> /tmp/omi-backend-unit-failures.txt" in result.stdout


def test_shipped_checker_isolates_direct_and_helper_offenders(tmp_path):
    """Binds the runner's partition to the live static checker (direct + helper offenders)."""
    selected_tests = tmp_path / "selected-tests.txt"
    selected_tests.write_text(
        "tests/unit/test_goals_sort_missing_created_at.py\n"
        "tests/unit/test_tools_router.py\n"
        "tests/unit/test_wrapped_timestamp_and_status.py\n"
        "tests/unit/test_goals_id_fallback.py\n",
        encoding="utf-8",
        newline="\n",
    )
    invocation_log = tmp_path / "invocations.txt"

    result = subprocess.run(
        bash_command(TEST_RUNNER, cwd=BACKEND_DIR),
        cwd=BACKEND_DIR,
        env=os.environ
        | {
            "PYTHON": bash_path(_recording_python(tmp_path, real_checker=True), cwd=BACKEND_DIR),
            "BACKEND_UNIT_TEST_FILE_LIST": bash_path(selected_tests, cwd=BACKEND_DIR),
            "BACKEND_PYTEST_WORKERS": "2",
            "BACKEND_PYTEST_PARALLEL_SESSION": "1",
            "INVOCATION_LOG": bash_path(invocation_log, cwd=BACKEND_DIR),
        },
        text=True,
        capture_output=True,
        check=False,
        timeout=30,
    )

    assert result.returncode == 0, result.stderr
    invocations = invocation_log.read_text(encoding="utf-8").splitlines()
    # 2 isolated offenders + 1 chunk of 2 clean files = 3 invocations.
    assert len(invocations) == 3, invocations
    for offender in ("tests/unit/test_tools_router.py", "tests/unit/test_wrapped_timestamp_and_status.py"):
        matches = [line for line in invocations if offender in line]
        assert len(matches) == 1, (offender, invocations)
        assert "test_goals_sort_missing_created_at.py" not in matches[0]
        assert "test_goals_id_fallback.py" not in matches[0]
    batched = [line for line in invocations if "test_goals_sort_missing_created_at.py" in line]
    assert len(batched) == 1
    assert "tests/unit/test_goals_id_fallback.py" in batched[0]
    assert "Partition: 2 file(s) in 1 chunk(s) of up to 60, 2 file(s) in per-file isolation." in result.stdout


def test_absolute_offender_and_non_unit_paths_are_isolated(tmp_path):
    """Absolute paths in BACKEND_UNIT_TEST_FILE_LIST and non-tests/ paths must not fail open into chunks."""
    abs_offender = (BACKEND_DIR / "tests/unit/test_tools_router.py").resolve()
    abs_clean = (BACKEND_DIR / "tests/unit/test_goals_sort_missing_created_at.py").resolve()
    selected_tests = tmp_path / "selected-tests.txt"
    selected_tests.write_text(
        f"{abs_offender}\n"
        f"{abs_clean}\n"
        "testing/e2e/test_canonical_memory_pipeline.py\n"
        "tests/unit/test_goals_id_fallback.py\n",
        encoding="utf-8",
        newline="\n",
    )
    invocation_log = tmp_path / "invocations.txt"

    result = subprocess.run(
        bash_command(TEST_RUNNER, cwd=BACKEND_DIR),
        cwd=BACKEND_DIR,
        env=os.environ
        | {
            "PYTHON": bash_path(_recording_python(tmp_path, real_checker=True), cwd=BACKEND_DIR),
            "BACKEND_UNIT_TEST_FILE_LIST": bash_path(selected_tests, cwd=BACKEND_DIR),
            "BACKEND_PYTEST_WORKERS": "2",
            "BACKEND_PYTEST_PARALLEL_SESSION": "1",
            "INVOCATION_LOG": bash_path(invocation_log, cwd=BACKEND_DIR),
        },
        text=True,
        capture_output=True,
        check=False,
        timeout=30,
    )

    assert result.returncode == 0, result.stderr
    invocations = invocation_log.read_text(encoding="utf-8").splitlines()
    # 1 isolated absolute offender + 1 isolated testing/e2e file + 1 chunk of 2 clean files = 3 invocations.
    assert len(invocations) == 3, invocations
    for isolated in (str(abs_offender), "testing/e2e/test_canonical_memory_pipeline.py"):
        matches = [line for line in invocations if isolated in line]
        assert len(matches) == 1, (isolated, invocations)
        assert "test_goals_id_fallback.py" not in matches[0]
    batched = [line for line in invocations if "test_goals_id_fallback.py" in line]
    assert len(batched) == 1
    assert str(abs_clean) in batched[0]


@pytest.mark.skipif(os.name == "nt", reason="Unix timeout chunk budget probe")
@pytest.mark.parametrize("enforce,failed_first", [("1", 0), ("0", 0), ("0", 1)])
def test_chunk_budget_is_independent_of_file_budget_and_reports_timeout_cleanly(tmp_path, enforce, failed_first):
    import shutil

    if shutil.which("timeout") is None:
        pytest.skip("GNU timeout is unavailable")
    selected = tmp_path / "selected.txt"
    selected.write_text("tests/unit/test_clean_a.py\ntests/unit/test_clean_b.py\n", encoding="utf-8", newline="\n")
    fake_python = tmp_path / "fake-python"
    _write_executable(
        fake_python,
        "#!/bin/bash\n"
        'if [[ "${1:-}" == *check_module_stub_pollution.py ]]; then exit 0; fi\n'
        'if [[ "${1:-}" == "-c" ]]; then exit 0; fi\n'
        'if [[ "${1:-}" == "-m" && "${2:-}" == "pytest" ]]; then [[ "$FAILED_FIRST" == 1 ]] && touch "$BACKEND_UNIT_FILE_FAILED_MARKER"; exec sleep 2; fi\n'
        "exit 0\n",
    )
    subprocess.run([str(fake_python), "-c", "probe"], check=True, capture_output=True, timeout=5)
    result = subprocess.run(
        ["/bin/bash", str(TEST_RUNNER)],
        cwd=BACKEND_DIR,
        env=os.environ
        | {
            "BACKEND_UNIT_TIMING_ENFORCE": enforce,
            "FAILED_FIRST": str(failed_first),
            "PYTHON": str(fake_python),
            "BACKEND_UNIT_TEST_FILE_LIST": str(selected),
            "BACKEND_PYTEST_WORKERS": "1",
            "BACKEND_PYTEST_PARALLEL_SESSION": "1",
            "BACKEND_UNIT_FILE_BUDGET_SECONDS": "10",
            "BACKEND_UNIT_CHUNK_BUDGET_SECONDS": "0.1",
        },
        text=True,
        capture_output=True,
        timeout=10,
    )
    if enforce == "0" and not failed_first:
        assert result.returncode == 0, result.stdout + result.stderr
        assert "::warning title=Backend unit chunk timed out" in result.stdout
        return
    assert result.returncode == 1, result.stdout + result.stderr
    assert "Backend unit chunk timed out::chunk 1 (2 file(s)) exceeded 0.1s" in result.stdout
    assert "Backend unit chunk 1 timed out after 0.1s (status 124)." in result.stdout
    assert "BACKEND_PYTEST_PARALLEL_SESSION=0" in result.stdout
    assert "echo tests/unit/test_clean_a.py >> /tmp/omi-backend-unit-failures.txt" in result.stdout
    assert "echo tests/unit/test_clean_b.py >> /tmp/omi-backend-unit-failures.txt" in result.stdout


@pytest.mark.skipif(os.name == 'nt', reason='Unix timeout and Bash 3 fallback probes')
@pytest.mark.parametrize(
    'with_timeout,enforce,failed_first',
    [(True, None, False), (True, '0', False), (True, '0', True), (False, None, False)],
)
def test_file_budget_bounds_hang_and_preserves_no_timeout_fallback(tmp_path, with_timeout, enforce, failed_first):
    import shutil

    if with_timeout and shutil.which('timeout') is None:
        pytest.skip('GNU timeout is unavailable')
    selected = tmp_path / 'selected.txt'
    selected.write_text('tests/unit/test_hanging_probe.py\ntests/unit/test_after_probe.py\n')
    fake_python = tmp_path / 'fake-python'
    # Avoid an extra env/PATH interpreter launch inside the unchanged 100ms probe.
    _write_executable(
        fake_python,
        '#!/bin/bash\n' 'if [[ "${!#}" == tests/unit/test_hanging_probe.py ]]; then\n'
        # A test that failed before the hang leaves conftest's failure marker.
        + (': > "$BACKEND_UNIT_FILE_FAILED_MARKER"\n' if failed_first else '') + '  exec sleep 2\n'
        'fi\n'
        'echo after-probe-ran\n',
    )
    # Complete first-exec verification of the generated script outside the timed
    # probe. The measured runner must still kill the hang and run the next file.
    subprocess.run([str(fake_python), '-c', 'probe'], check=True, capture_output=True, timeout=5)
    environment = os.environ | {
        'PYTHON': str(fake_python),
        'BACKEND_UNIT_TEST_FILE_LIST': str(selected),
        'BACKEND_PYTEST_WORKERS': '1',
        'BACKEND_PYTEST_FILE_ISOLATION': '1',
        'BACKEND_PYTEST_PARALLEL_SESSION': '0',
        'BACKEND_UNIT_FILE_BUDGET_SECONDS': '0.1',
    }
    environment.pop('BACKEND_UNIT_TIMING_ENFORCE', None)
    if enforce is not None:
        environment['BACKEND_UNIT_TIMING_ENFORCE'] = enforce
    if not with_timeout:
        # Hide only the optional timeout lookup; preserve the caller's PATH.
        startup = tmp_path / 'no-timeout.sh'
        startup.write_text(
            'command() {\n'
            '  if [[ "$1" == -v && "$2" == timeout ]]; then return 1; fi\n'
            '  builtin command "$@"\n'
            '}\n'
        )
        environment['BASH_ENV'] = str(startup)
    result = subprocess.run(
        ['/bin/bash', str(TEST_RUNNER)],
        cwd=BACKEND_DIR,
        env=environment,
        text=True,
        capture_output=True,
        timeout=10,
    )
    enforced = with_timeout and (enforce is None or failed_first)
    assert result.returncode == (1 if enforced else 0), result.stdout + result.stderr
    assert 'after-probe-ran' in result.stdout
    if enforce == '0' and not failed_first:
        # merge_group/main push: the hang is still killed and reported, but does not fail the run.
        assert (
            'Backend unit file timed out (not enforced on this run)::tests/unit/test_hanging_probe.py exceeded 0.1s'
            in result.stdout
        )
        assert '::error' not in result.stdout
    elif with_timeout:
        assert 'Backend unit file timed out::tests/unit/test_hanging_probe.py exceeded 0.1s' in result.stdout
        assert 'tests/unit/test_hanging_probe.py (status 124)' in result.stdout
    else:
        assert 'timed out' not in result.stdout


@pytest.mark.skipif(os.name == 'nt', reason='Unix TERM cancellation probe')
def test_term_trap_names_files_in_flight(tmp_path):
    import signal
    import time

    selected = tmp_path / 'selected.txt'
    selected.write_text('tests/unit/test_inflight_probe.py\n')
    started = tmp_path / 'started'
    release = tmp_path / 'release'
    fake_python = tmp_path / 'fake-python'
    _write_executable(
        fake_python,
        '#!/usr/bin/env bash\n'
        'touch "$PROBE_STARTED"\n'
        'for ((i=0; i<100; i++)); do\n'
        '  [[ -f "$PROBE_RELEASE" ]] && exit 0\n'
        '  sleep 0.02\n'
        'done\n'
        'exit 1\n',
    )
    with subprocess.Popen(
        bash_command(TEST_RUNNER, cwd=BACKEND_DIR),
        cwd=BACKEND_DIR,
        env=os.environ
        | {
            'PYTHON': str(fake_python),
            'BACKEND_UNIT_TEST_FILE_LIST': str(selected),
            'BACKEND_PYTEST_WORKERS': '1',
            'BACKEND_PYTEST_FILE_ISOLATION': '1',
            'BACKEND_PYTEST_PARALLEL_SESSION': '0',
            'PROBE_STARTED': str(started),
            'PROBE_RELEASE': str(release),
        },
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as process:
        try:
            deadline = time.monotonic() + 5
            while not started.exists():
                assert process.poll() is None
                assert time.monotonic() < deadline, 'worker never started'
                time.sleep(0.01)
            process.send_signal(signal.SIGTERM)
        finally:
            release.touch()
        stdout, stderr = process.communicate(timeout=10)
    assert process.returncode == 0, stdout + stderr
    assert 'backend unit: cancelled with files in flight: tests/unit/test_inflight_probe.py' in stderr
