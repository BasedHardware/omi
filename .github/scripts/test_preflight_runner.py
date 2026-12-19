#!/usr/bin/env python3
"""Portability contract tests for the pre-push single-flight runner."""

from __future__ import annotations

import collections
import ctypes
import importlib.util
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import types
import unittest
from unittest import mock

SCRIPT_DIR = Path(__file__).resolve().parent
MODULE_PATH = SCRIPT_DIR / "preflight_runner.py"
PR_PREFLIGHT_MODULE_PATH = SCRIPT_DIR / "pr_preflight.py"
REPO_ROOT = SCRIPT_DIR.parents[1]
WRAPPER_PATH = REPO_ROOT / "scripts" / "pre-push-singleflight"
PRE_PUSH_PATH = REPO_ROOT / "scripts" / "pre-push"
PR_PREFLIGHT_PATH = REPO_ROOT / "scripts" / "pr-preflight"
SPEC = importlib.util.spec_from_file_location("preflight_runner", MODULE_PATH)
assert SPEC and SPEC.loader
runner = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = runner
SPEC.loader.exec_module(runner)


def find_hook_bash() -> str | None:
    if os.name == "nt":
        git = shutil.which("git")
        if git:
            git_root = Path(git).resolve().parent.parent
            for relative_path in (Path("bin/bash.exe"), Path("usr/bin/bash.exe")):
                candidate = git_root / relative_path
                if candidate.is_file():
                    return str(candidate)
    return shutil.which("bash")


def windows_path_without_python(bash: str, git: str) -> str:
    return os.pathsep.join(
        [
            str(Path(git).parent),
            str(Path(bash).parent),
            str(Path(os.environ["SystemRoot"]) / "System32"),
        ]
    )


def wait_for_windows_process_exit(pid: int, timeout_ms: int = 10_000) -> bool:
    """Wait on a process handle instead of polling wall-clock time."""
    if os.name != "nt":
        raise RuntimeError("Windows process waits are only available on Windows")

    from ctypes import wintypes

    synchronize = 0x00100000
    wait_object_0 = 0
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    open_process = kernel32.OpenProcess
    open_process.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    open_process.restype = wintypes.HANDLE
    wait_for_single_object = kernel32.WaitForSingleObject
    wait_for_single_object.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    wait_for_single_object.restype = wintypes.DWORD
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = [wintypes.HANDLE]
    close_handle.restype = wintypes.BOOL

    handle = open_process(synchronize, False, pid)
    if not handle:
        return not runner.process_exists(pid)
    try:
        return wait_for_single_object(handle, timeout_ms) == wait_object_0
    finally:
        close_handle(handle)


class FakeChild:
    def __init__(self, returncode: int | None = None) -> None:
        self.pid = 4321
        self.returncode = returncode
        self.signals: list[int] = []
        self.terminated = False

    def poll(self) -> int | None:
        return self.returncode

    def send_signal(self, signum: int) -> None:
        self.signals.append(signum)

    def terminate(self) -> None:
        self.terminated = True


class FakeWindowsJob:
    def __init__(self, terminated: bool = True) -> None:
        self.terminated = terminated
        self.calls = 0

    def terminate(self, exit_code: int = 1) -> bool:
        self.calls += 1
        return self.terminated


class ForwardableSignalTests(unittest.TestCase):
    def test_skips_signals_the_host_does_not_define(self) -> None:
        windows_signal = types.SimpleNamespace(SIGINT=2, SIGTERM=15, SIGBREAK=21)

        self.assertEqual(runner.forwardable_signals(windows_signal), (2, 15, 21))

    def test_registers_sighup_when_the_host_defines_it(self) -> None:
        posix_signal = types.SimpleNamespace(SIGINT=2, SIGTERM=15, SIGHUP=1)

        self.assertEqual(runner.forwardable_signals(posix_signal), (2, 15, 1))

    def test_every_selected_signal_is_registrable_on_this_host(self) -> None:
        for signum in runner.forwardable_signals():
            previous = signal.getsignal(signum)
            signal.signal(signum, previous)


class OutputFlushTests(unittest.TestCase):
    def test_retries_a_temporarily_full_nonblocking_pipe(self) -> None:
        stream = mock.Mock()
        stream.flush.side_effect = [
            BlockingIOError(35, "write could not complete without blocking"),
            BlockingIOError(35, "write could not complete without blocking"),
            None,
        ]

        with mock.patch.object(runner, "wait_for_stream_writable") as wait:
            runner.flush_output(stream)

        self.assertEqual(stream.flush.call_count, 3)
        self.assertEqual(wait.call_count, 2)
        wait.assert_called_with(stream)

    def test_retries_an_interrupted_flush_without_waiting_for_capacity(self) -> None:
        stream = mock.Mock()
        stream.flush.side_effect = [InterruptedError(), None]

        with mock.patch.object(runner, "wait_for_stream_writable") as wait:
            runner.flush_output(stream)

        self.assertEqual(stream.flush.call_count, 2)
        wait.assert_not_called()


class AtomicJsonTests(unittest.TestCase):
    def test_windows_retries_a_transient_replace_sharing_violation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "status.json"
            original_replace = runner.os.replace
            calls = 0

            def replace_after_transient_failure(source: Path, destination: Path) -> None:
                nonlocal calls
                calls += 1
                if calls == 1:
                    raise PermissionError("destination is open")
                original_replace(source, destination)

            with (
                mock.patch.object(runner, "IS_WINDOWS", True),
                mock.patch.object(
                    runner.os,
                    "replace",
                    side_effect=replace_after_transient_failure,
                ),
                mock.patch.object(runner.time, "sleep") as sleep,
            ):
                runner.atomic_json(path, {"phase": "passed"})

        self.assertEqual(calls, 2)
        sleep.assert_called_once_with(runner.WINDOWS_ATOMIC_REPLACE_RETRY_SECONDS)

    def test_non_windows_permission_error_is_not_retried(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "status.json"
            with (
                mock.patch.object(runner, "IS_WINDOWS", False),
                mock.patch.object(
                    runner.os,
                    "replace",
                    side_effect=PermissionError("denied"),
                ) as replace,
                mock.patch.object(runner.time, "sleep") as sleep,
            ):
                with self.assertRaises(PermissionError):
                    runner.atomic_json(path, {"phase": "failed"})

        replace.assert_called_once()
        sleep.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "native Windows file-sharing contract")
    def test_windows_waits_for_a_reader_to_release_the_destination(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "status.json"
            path.write_text('{"phase": "running"}\n', encoding="utf-8")
            reader_ready = threading.Event()
            release_reader = threading.Event()

            def hold_reader() -> None:
                with path.open(encoding="utf-8"):
                    reader_ready.set()
                    release_reader.wait(timeout=0.2)

            reader = threading.Thread(target=hold_reader)
            reader.start()
            self.assertTrue(
                reader_ready.wait(timeout=5),
                "reader did not open the status file",
            )
            original_sleep = runner.time.sleep
            try:
                with mock.patch.object(
                    runner.time,
                    "sleep",
                    wraps=original_sleep,
                ) as sleep:
                    runner.atomic_json(path, {"phase": "passed"})
            finally:
                release_reader.set()
                reader.join(timeout=5)

            self.assertFalse(reader.is_alive(), "reader did not release the status file")
            self.assertGreaterEqual(sleep.call_count, 1)
            self.assertEqual(
                json.loads(path.read_text(encoding="utf-8")),
                {"phase": "passed"},
            )


class SignalChildTests(unittest.TestCase):
    def test_posix_signals_the_whole_child_process_group(self) -> None:
        child = FakeChild()

        with mock.patch.object(runner.os, "killpg", create=True) as killpg:
            runner.signal_child(child, signal.SIGINT)

        killpg.assert_called_once_with(child.pid, signal.SIGINT)
        self.assertEqual(child.signals, [])

    def test_hosts_without_process_groups_forward_to_the_child(self) -> None:
        child = FakeChild()

        with mock.patch.object(runner.os, "killpg", None, create=True):
            runner.signal_child(child, signal.SIGINT)

        self.assertEqual(child.signals, [signal.SIGINT])

    def test_windows_job_terminates_the_process_tree(self) -> None:
        child = FakeChild()
        job = FakeWindowsJob()

        runner.signal_child(child, signal.SIGINT, windows_job=job)

        self.assertEqual(job.calls, 1)
        self.assertEqual(child.signals, [])

    def test_windows_job_still_terminates_descendants_after_root_exit(self) -> None:
        child = FakeChild(returncode=0)
        job = FakeWindowsJob()

        runner.signal_child(child, signal.SIGINT, windows_job=job)

        self.assertEqual(job.calls, 1)

    def test_dead_child_does_not_raise(self) -> None:
        child = FakeChild()

        with mock.patch.object(runner.os, "killpg", side_effect=ProcessLookupError, create=True):
            runner.signal_child(child, signal.SIGTERM)

    def test_dead_child_without_process_groups_does_not_raise(self) -> None:
        child = mock.Mock(pid=4321)
        child.send_signal.side_effect = ProcessLookupError

        with mock.patch.object(runner.os, "killpg", None, create=True):
            runner.signal_child(child, signal.SIGTERM)


class ProcessExistsTests(unittest.TestCase):
    def test_windows_never_calls_os_kill(self) -> None:
        with (
            mock.patch.object(runner, "IS_WINDOWS", True),
            mock.patch.object(runner, "windows_process_status", return_value=(True, 123)) as probe,
            mock.patch.object(
                runner.os,
                "kill",
                side_effect=AssertionError("os.kill is destructive on Windows"),
            ),
        ):
            self.assertTrue(runner.process_exists(99))

        probe.assert_called_once_with(99)

    def test_windows_pid_reuse_does_not_match_the_lock_owner(self) -> None:
        with (
            mock.patch.object(runner, "IS_WINDOWS", True),
            mock.patch.object(runner, "windows_process_status", return_value=(True, 456)),
        ):
            self.assertFalse(runner.process_exists(99, expected_creation_ticks=123))
            self.assertTrue(runner.process_exists(99, expected_creation_ticks=456))

    def test_windows_unknown_creation_time_does_not_match_the_lock_owner(self) -> None:
        with (
            mock.patch.object(runner, "IS_WINDOWS", True),
            mock.patch.object(runner, "windows_process_status", return_value=(True, None)),
        ):
            self.assertFalse(runner.process_exists(99, expected_creation_ticks=123))

    def test_live_and_dead_pids(self) -> None:
        self.assertTrue(runner.process_exists(os.getpid()))
        self.assertFalse(runner.process_exists(0))

    @unittest.skipUnless(os.name == "nt", "native Windows liveness contract")
    def test_process_that_exits_with_still_active_status_is_not_alive(self) -> None:
        child = subprocess.Popen([sys.executable, "-c", "raise SystemExit(259)"])
        self.assertEqual(child.wait(), 259)
        self.assertFalse(runner.process_exists(child.pid))

    @unittest.skipUnless(os.name == "nt", "native Windows liveness contract")
    def test_windows_liveness_probe_does_not_terminate_the_target(self) -> None:
        child = subprocess.Popen(
            [sys.executable, "-c", "import sys; sys.stdin.buffer.read()"],
            stdin=subprocess.PIPE,
        )
        try:
            self.assertTrue(runner.process_exists(child.pid))
            self.assertIsNone(child.poll())
        finally:
            child.terminate()
            child.wait(timeout=10)
            if child.stdin is not None:
                child.stdin.close()

    @unittest.skipUnless(os.name == "nt", "native Windows process-tree contract")
    def test_windows_job_terminates_descendants(self) -> None:
        parent_code = (
            "import subprocess, sys;"
            "sys.stdin.buffer.read(1);"
            "child=subprocess.Popen("
            "[sys.executable, '-c', 'import sys; sys.stdin.buffer.read()'],"
            "stdin=subprocess.PIPE"
            ");"
            "print(child.pid, flush=True);"
            "sys.stdin.buffer.read()"
        )
        parent = subprocess.Popen(
            [sys.executable, "-c", parent_code],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        job = runner.WindowsJob()
        descendant_pid = 0
        try:
            job.assign(parent.pid)
            assert parent.stdin is not None
            assert parent.stdout is not None
            parent.stdin.write("g")
            parent.stdin.flush()
            descendant_pid = int(parent.stdout.readline())
            self.assertTrue(runner.process_exists(descendant_pid))

            self.assertTrue(job.terminate())
            parent.wait(timeout=10)
            self.assertTrue(wait_for_windows_process_exit(descendant_pid))
            self.assertFalse(runner.process_exists(descendant_pid))
        finally:
            job.terminate()
            job.close()
            if parent.poll() is None:
                parent.terminate()
                parent.wait(timeout=10)
            if parent.stdin is not None:
                parent.stdin.close()
            if parent.stdout is not None:
                parent.stdout.close()


class LaunchContractTests(unittest.TestCase):
    def run_budgeted_hook(self, seconds: int, command: str) -> subprocess.CompletedProcess[str]:
        # Run just the real hook's budget wrapper, from the same cwd as test.sh.
        hook = PRE_PUSH_PATH.read_text(encoding="utf-8")
        start = hook.index("run_with_time_budget() {")
        wrapper = hook[start : hook.index("\n}", start) + 2]
        bash = find_hook_bash()
        self.assertIsNotNone(bash)
        return subprocess.run(
            [bash, "-c", f'{wrapper}\nrun_with_time_budget {seconds} "$BASH" -c "$1"', "hook", command],
            cwd=REPO_ROOT / "backend",
            env={**os.environ, "PYTHON_BIN": Path(sys.executable).as_posix()},
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15,
        )

    def test_budget_preserves_test_failure(self) -> None:
        result = self.run_budgeted_hook(10, "exit 17")
        self.assertEqual(result.returncode, 17, result.stderr)

    def test_child_exit_124_is_a_failure_not_a_budget_timeout(self) -> None:
        result = self.run_budgeted_hook(10, "exit 124")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("exited with status 124", result.stderr)

    def test_invalid_budget_does_not_launch_tests(self) -> None:
        for value in ("nan", "inf", "-1"):
            argv = ["preflight_runner.py", "--time-budget", value, "bash", "test.sh"]
            with (
                self.subTest(value=value),
                mock.patch.object(sys, "argv", argv),
                mock.patch.object(sys, "stderr"),
                mock.patch.object(runner.subprocess, "Popen") as spawn,
                self.assertRaises(SystemExit) as error,
            ):
                runner.main()
            self.assertEqual(error.exception.code, 2)
            spawn.assert_not_called()

    def test_budget_assignment_failure_does_not_release_bootstrap(self) -> None:
        with (
            mock.patch.object(runner, "IS_WINDOWS", True),
            mock.patch.object(runner, "WindowsJob") as job,
            mock.patch.object(runner.subprocess, "Popen") as spawn,
        ):
            child = spawn.return_value.__enter__.return_value
            job.return_value.assign.side_effect = OSError("cannot assign job")
            with self.assertRaisesRegex(OSError, "cannot assign job"):
                runner.run_with_time_budget(["bash", "test.sh"], 30)
            child.kill.assert_called_once_with()
            child.stdin.close.assert_not_called()
            job.return_value.close.assert_called_once_with()

    def test_unreleased_windows_bootstrap_never_launches_the_command(self) -> None:
        # An interrupt or a dead parent can close stdin before job assignment.
        for payload in (b"", b"?"):
            with self.subTest(payload=payload):
                result = subprocess.run(
                    [
                        sys.executable,
                        str(MODULE_PATH),
                        runner.WINDOWS_CHILD_BOOTSTRAP_FLAG,
                        sys.executable,
                        "-c",
                        "print('unexpected worker')",
                    ],
                    input=payload,
                    capture_output=True,
                    timeout=10,
                )
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertEqual(result.stdout, b"")

    def test_runner_passes_only_ref_input_to_the_command(self) -> None:
        refs = f"refs/heads/main {'a' * 40} refs/heads/main {'0' * 40}\n"
        with tempfile.TemporaryDirectory() as state_dir:
            result = subprocess.run(
                [
                    sys.executable,
                    str(MODULE_PATH),
                    "--",
                    sys.executable,
                    "-c",
                    "import sys; print('refs:', sys.stdin.read(), end='')",
                ],
                cwd=REPO_ROOT,
                env={**os.environ, "OMI_PREFLIGHT_STATE_DIR": state_dir},
                input=refs,
                capture_output=True,
                encoding="utf-8",
                timeout=15,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("refs: " + refs, result.stdout)

    @unittest.skipUnless(os.name == "nt", "native Windows process-tree contract")
    def test_budget_stops_test_process_holding_the_output_pipe(self) -> None:
        # Keep Bash alive while the worker inherits the hook's stdout. Killing
        # only Bash lets the worker keep the single-flight log reader blocked.
        result = self.run_budgeted_hook(
            2,
            '''"$PYTHON_BIN" -c "import time; print('started', flush=True); time.sleep(4); print('late')"
            echo finished''',
        )
        self.assertEqual(result.returncode, 124, result.stderr)
        self.assertEqual(result.stdout.splitlines(), ["started"])

    def test_windows_launch_uses_a_job_assignment_barrier(self) -> None:
        command = ["bash", "scripts/pre-push"]

        with mock.patch.object(runner, "IS_WINDOWS", True):
            launch_command = runner.child_launch_command(command)

        self.assertEqual(launch_command[0], sys.executable)
        self.assertEqual(launch_command[2], runner.WINDOWS_CHILD_BOOTSTRAP_FLAG)
        self.assertEqual(launch_command[3:], command)

    def test_wrapper_and_backend_python_paths_are_explicit(self) -> None:
        """Static tripwire for the interpreter boundaries exercised below."""
        wrapper = WRAPPER_PATH.read_text(encoding="utf-8")
        pre_push = PRE_PUSH_PATH.read_text(encoding="utf-8")
        pr_preflight = PR_PREFLIGHT_PATH.read_text(encoding="utf-8")

        self.assertIn("source scripts/dev-harness/_resolve_python.sh", wrapper)
        self.assertIn('PYTHON_BIN="$(dev_harness_python)"', wrapper)
        self.assertIn('PREFLIGHT_COMMAND=(scripts/pre-push "$@")', wrapper)
        self.assertIn(
            'exec "$PYTHON_BIN" .github/scripts/preflight_runner.py --name pre-push -- "${PREFLIGHT_COMMAND[@]}"',
            wrapper,
        )
        self.assertIn("source scripts/dev-harness/_resolve_python.sh", pre_push)
        self.assertIn('PYTHON_BIN="$(dev_harness_python)"', pre_push)
        self.assertIn(
            'CI_PREDICTION_SELECTION=$("$PYTHON_BIN" scripts/pre_push_ci_prediction.py',
            pre_push,
        )
        self.assertIn(
            '"$PYTHON_BIN" .github/scripts/check_failure_class_guard_ratchet.py',
            pre_push,
        )
        self.assertIn('PYRIGHT_PYTHON="$BACKEND_PYTHON" bash scripts/typecheck.sh', pre_push)
        self.assertIn("source scripts/dev-harness/_resolve_python.sh", pr_preflight)
        self.assertIn('exec "$PYTHON_BIN" .github/scripts/pr_preflight.py "$@"', pr_preflight)

    @unittest.skipUnless(os.name == "nt", "native Windows interpreter contract")
    def test_pr_preflight_uses_explicit_python_without_python3_on_path(self) -> None:
        bash = find_hook_bash()
        git = shutil.which("git")
        self.assertIsNotNone(bash)
        self.assertIsNotNone(git)

        env = os.environ.copy()
        env["PYTHON"] = Path(sys.executable).as_posix()
        env["PATH"] = windows_path_without_python(bash, git)
        python3_probe = subprocess.run(
            [bash, "-c", "command -v python3"],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertNotEqual(python3_probe.returncode, 0, python3_probe.stdout)

        completed = subprocess.run(
            [bash, str(PR_PREFLIGHT_PATH), "--help"],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("usage:", completed.stdout)

    @unittest.skipUnless(os.name == "nt", "native Windows wrapper contract")
    def test_wrapper_launches_pre_push_without_python3_on_path(self) -> None:
        bash = find_hook_bash()
        git = shutil.which("git")
        self.assertIsNotNone(bash)
        self.assertIsNotNone(git)
        env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            scripts = root / "scripts"
            github_scripts = root / ".github" / "scripts"
            scripts.mkdir(parents=True)
            github_scripts.mkdir(parents=True)
            (scripts / "dev-harness").mkdir()
            subprocess.run(
                [git, "init", "--quiet", str(root)],
                env=env,
                check=True,
                capture_output=True,
            )
            shutil.copy2(WRAPPER_PATH, scripts / "pre-push-singleflight")
            shutil.copy2(
                REPO_ROOT / "scripts" / "dev-harness" / "_resolve_python.sh",
                scripts / "dev-harness" / "_resolve_python.sh",
            )
            shutil.copy2(MODULE_PATH, github_scripts / "preflight_runner.py")
            proof_path = root / "wrapper-proof.txt"
            (scripts / "pre-push").write_text(
                "#!/usr/bin/env bash\n"
                "set -euo pipefail\n"
                'printf "%s\\n" "$PYTHON" > "$PROOF_PATH"\n'
                'printf "wrapper-ok\\n"\n',
                encoding="utf-8",
            )

            env["PYTHON"] = Path(sys.executable).as_posix()
            env["OMI_PREFLIGHT_STATE_DIR"] = (root / "state").as_posix()
            env["PATH"] = windows_path_without_python(bash, git)
            env["PROOF_PATH"] = proof_path.as_posix()
            python3_probe = subprocess.run(
                [bash, "-c", "command -v python3"],
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertNotEqual(python3_probe.returncode, 0, python3_probe.stdout)
            completed = subprocess.run(
                [bash, str(scripts / "pre-push-singleflight"), "fork"],
                cwd=root,
                env=env,
                input="",
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )

            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertIn("wrapper-ok", completed.stdout)
            self.assertEqual(
                proof_path.read_text(encoding="utf-8").strip(),
                Path(sys.executable).as_posix(),
            )

    def test_runner_launches_bash_on_this_host(self) -> None:
        bash = find_hook_bash()
        self.assertIsNotNone(bash)

        with tempfile.TemporaryDirectory() as state_dir:
            env = {**os.environ, "OMI_PREFLIGHT_STATE_DIR": state_dir}
            completed = subprocess.run(
                [
                    sys.executable,
                    str(MODULE_PATH),
                    "--name",
                    "bash-launch",
                    "--",
                    bash,
                    "-c",
                    "printf bash-ok",
                ],
                cwd=REPO_ROOT,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )

        self.assertEqual(completed.returncode, 0, completed.stdout)
        self.assertIn("bash-ok", completed.stdout)

    def test_invalid_utf8_child_output_is_escaped_without_aborting(self) -> None:
        with tempfile.TemporaryDirectory() as state_dir:
            env = {**os.environ, "OMI_PREFLIGHT_STATE_DIR": state_dir}
            completed = subprocess.run(
                [
                    sys.executable,
                    str(MODULE_PATH),
                    "--name",
                    "invalid-utf8",
                    "--",
                    sys.executable,
                    "-c",
                    "import sys; sys.stdout.buffer.write(b'bad:\\xa1\\n'); sys.stdout.buffer.flush()",
                ],
                cwd=REPO_ROOT,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )

        self.assertEqual(completed.returncode, 0, completed.stdout)
        self.assertIn(r"bad:\xa1", completed.stdout)

    @unittest.skipUnless(os.name == "nt", "native Windows Git encoding contract")
    def test_runner_emits_utf8_from_unicode_checkout_without_utf8_mode(self) -> None:
        git = shutil.which("git")
        self.assertIsNotNone(git)
        # These are foreign repositories: a hook's Git context must not select
        # the real checkout instead of the disposable fixture (githooks docs).
        env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        env.pop("OMI_PREFLIGHT_STATE_DIR", None)
        env["PYTHONUTF8"] = "0"
        env.pop("PYTHONIOENCODING", None)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo-\u96ea"
            root.mkdir()
            subprocess.run(
                [git, "init", "--quiet"],
                cwd=root,
                env=env,
                check=True,
                capture_output=True,
            )
            completed = subprocess.run(
                [
                    sys.executable,
                    str(MODULE_PATH),
                    "--name",
                    "unicode-path",
                    "--",
                    sys.executable,
                    "-c",
                    "print('\\u8def\\u5f84\\U0001f680')",
                ],
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            log = (root / ".git/omi-preflight/unicode-path/preflight.log").read_text(encoding="utf-8")

        self.assertEqual(completed.returncode, 0, completed.stdout)
        self.assertIn("路径🚀", completed.stdout)
        self.assertEqual(log, "路径🚀\n")

    def test_pr_preflight_emits_utf8_from_unicode_branch_without_utf8_mode(self) -> None:
        git = shutil.which("git")
        self.assertIsNotNone(git)
        # These are foreign repositories: a hook's Git context must not select
        # the real checkout instead of the disposable fixture (githooks docs).
        env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        env.pop("OMI_PREFLIGHT_STATE_DIR", None)
        env["PYTHONUTF8"] = "0"
        env.pop("PYTHONIOENCODING", None)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo-\u96ea"
            unicode_branch = "分支-🚀"
            root.mkdir()
            # Preflight selects from the invoking repository. Keep this fixture
            # self-contained instead of depending on the source checkout's manifest.
            manifest = root / ".github/checks-manifest.yaml"
            manifest.parent.mkdir()
            manifest.write_text(
                'checks:\n  - id: unicode-fixture\n'
                '    command: ["python3", "-c", "pass"]\n'
                '    triggers: ["all"]\n    lanes: ["local", "ci"]\n'
                '    reason: portable fixture selection\n',
                encoding="utf-8",
            )
            subprocess.run(
                [git, "init", "--quiet"],
                cwd=root,
                env=env,
                check=True,
                capture_output=True,
            )
            subprocess.run(
                [
                    git,
                    "-c",
                    "core.hooksPath=/dev/null",
                    "-c",
                    "commit.gpgsign=false",
                    "-c",
                    "user.name=Omi portability test",
                    "-c",
                    "user.email=portability@example.invalid",
                    "commit",
                    "--allow-empty",
                    "--quiet",
                    "-m",
                    "initial",
                ],
                cwd=root,
                env=env,
                check=True,
                capture_output=True,
            )
            subprocess.run([git, "branch", unicode_branch], cwd=root, env=env, check=True, capture_output=True)
            completed = subprocess.run(
                [
                    sys.executable,
                    str(PR_PREFLIGHT_MODULE_PATH),
                    "--base",
                    "HEAD",
                    "--head",
                    unicode_branch,
                    "--list",
                ],
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )

        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertIn("SELECTED unicode-fixture", completed.stdout)
        self.assertIn("PR preflight:", completed.stdout)
        self.assertIn(f"head={unicode_branch}", completed.stdout)


class PythonFloorTests(unittest.TestCase):
    """The runner must explain a below-floor interpreter instead of crashing later.

    The check scripts import `git_bash`, whose module-scope PEP 604 unions need
    Python >= 3.10; on hosts where PATH resolves `python3` to Xcode CLT 3.9 the
    child would otherwise die with a bare TypeError.
    """

    def test_floor_ok_tracks_the_running_interpreter(self) -> None:
        self.assertEqual(runner.python_floor_ok(), sys.version_info >= (3, 10))

    def test_main_rejects_a_below_floor_runner_without_spawning_children(self) -> None:
        env = os.environ.copy()
        env["OMI_PREFLIGHT_STATE_DIR"] = tempfile.mkdtemp(prefix="omi-floor-test-")
        self.addCleanup(shutil.rmtree, env["OMI_PREFLIGHT_STATE_DIR"], ignore_errors=True)
        fake_version = collections.namedtuple("version_info", "major minor micro releaselevel serial")(3, 9, 6, "final", 0)
        with (
            mock.patch.object(runner.sys, "version_info", fake_version),
            mock.patch.object(
                runner.subprocess, "Popen", side_effect=AssertionError("children must not spawn below the floor")
            ),
        ):
            with mock.patch.object(runner.sys, "argv", ["preflight_runner.py", "--", "scripts/pre-push"]):
                exit_code = runner.main()
        self.assertEqual(exit_code, 2)

    def test_main_floor_gate_accepts_a_modern_interpreter(self) -> None:
        if sys.version_info < (3, 10):
            self.skipTest("the running interpreter itself is below the floor")
        env = os.environ.copy()
        env["OMI_PREFLIGHT_STATE_DIR"] = tempfile.mkdtemp(prefix="omi-floor-test-")
        self.addCleanup(shutil.rmtree, env["OMI_PREFLIGHT_STATE_DIR"], ignore_errors=True)
        with mock.patch.object(runner.sys, "argv", ["preflight_runner.py"]):
            exit_code = runner.main()
        # No command after `--` is its own guard, reached only past the floor gate.
        self.assertEqual(exit_code, 2)

    def test_module_imports_on_python_3_9_so_the_floor_gate_is_reachable(self) -> None:
        """The runner must load on bare 3.9 or the resolver's diagnostic is dead.

        When only Python 3.9 exists the resolver deliberately returns bare
        `python3` so pre-push-singleflight can start the runner, which then
        prints the actionable floor diagnostic. That path exists only if the
        module itself imports on 3.9 — e.g. `WindowsJob | None` annotations
        must stay covered by postponed annotations.
        """
        source = Path(str(runner.__file__)).resolve().read_text(encoding="utf-8")
        self.assertIn("from __future__ import annotations", source)
        # PEP 563 is load-bearing at import time; re-executing the module on
        # this host's interpreter (3.9 wherever the floor gate matters) proves
        # no annotation or default evaluates a `X | Y` union eagerly.
        import importlib.util

        runner_path = Path(str(runner.__file__)).resolve()
        spec = importlib.util.spec_from_file_location("preflight_runner_39_probe", runner_path)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(module)
        except TypeError as exc:  # pragma: no cover - the regression this pins
            self.fail(f"preflight_runner must import on {sys.version.split()[0]}: {exc}")
        finally:
            sys.modules.pop("preflight_runner_39_probe", None)


if __name__ == "__main__":
    unittest.main()
