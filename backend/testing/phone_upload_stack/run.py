"""Run the app's upload code against the real API. See README.md."""

from __future__ import annotations

import argparse
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from contextlib import suppress
from pathlib import Path

from testing.sync_cloud_tasks_stack.batch import BatchStack
from testing.sync_cloud_tasks_stack.run import PROJECT, PYTHON, ROOT, _wait_for_port

HERE = Path(__file__).resolve().parent
TEST = 'test/harness/phone_sync/real_server_test.dart'


def build_clock(state_dir: Path) -> dict[str, str]:
    """Compile the clock shim. The offset file moves time for every process that maps it."""
    offset = state_dir / 'clock-offset'
    offset.write_bytes(bytes(8))
    if sys.platform == 'darwin':
        library, flags, variable = state_dir / 'clock.dylib', ['-dynamiclib'], 'DYLD_INSERT_LIBRARIES'
    else:
        library, flags, variable = state_dir / 'clock.so', ['-shared', '-fPIC', '-ldl'], 'LD_PRELOAD'
    subprocess.run(['cc', '-O2', '-o', str(library), str(HERE / 'clock_shim.c'), *flags], check=True)
    return {'OMI_CLOCK_OFFSET_FILE': str(offset), variable: str(library)}


class PhoneStack(BatchStack):
    """Redis and the API on the shared clock. ``pipeline`` adds the serving and batch worker processes."""

    def __init__(self, state_dir: Path, *, pipeline: bool):
        self.clock = build_clock(state_dir)
        self.pipeline = pipeline
        super().__init__(state_dir)

    def _environment(self) -> dict[str, str]:
        return {**super()._environment(), **self.clock}

    def start(self) -> None:
        if self.pipeline:
            return super().start()
        redis = shutil.which('redis-server')
        if not redis:
            raise SystemExit('redis-server is required')
        port = str(self.redis_port)
        self._start('redis', [redis, '--bind', '127.0.0.1', '--port', port, '--save', '', '--appendonly', 'no'])
        _wait_for_port(self.redis_port, label='Redis')
        self._start_api()
        self._assert_health(self.admission_url, role='admission')

    def _start_api(self) -> None:
        command = [str(PYTHON), '-m', 'uvicorn', 'testing.phone_upload_stack.app:app']
        command += ['--host', '127.0.0.1', '--port', str(self.admission_port)]
        self._start_with('admission', command, 'admission', {})
        _wait_for_port(self.admission_port, label='API', timeout=180.0)

    def _start_with(self, name, command, role, extra) -> None:
        if name == 'admission':
            command = [arg.replace('sync_cloud_tasks_stack.admission_app', 'phone_upload_stack.app') for arg in command]
        super()._start_with(name, command, role, extra)


def flutter_command() -> tuple[list[str], dict[str, str]]:
    """The tool through its own dart binary: macOS strips DYLD variables from the ``flutter`` shell script."""
    found = shutil.which('flutter')
    if not found:
        raise SystemExit('flutter is required')
    root = Path(
        subprocess.run([found, '--version', '--machine'], check=True, capture_output=True, text=True)
        .stdout.split('"flutterRoot": "')[1]
        .split('"')[0]
    )
    tools = root / 'packages/flutter_tools'
    command = [
        str(root / 'bin/cache/dart-sdk/bin/dart'),
        f'--packages={tools / ".dart_tool/package_config.json"}',
        str(root / 'bin/cache/flutter_tools.snapshot'),
    ]
    return command, {'FLUTTER_ROOT': str(root)}


def run_phone(stack: PhoneStack, args: argparse.Namespace) -> int:
    flutter, extra = flutter_command()
    command = [*flutter, 'test', '--no-pub', '--concurrency=1', '--timeout=10m', *args.flutter_args, args.test]
    env = {
        **os.environ,
        **extra,
        **stack.clock,
        'OMI_PHONE_STACK_URL': stack.admission_url,
        'OMI_PHONE_STACK_TOKEN': stack.control_token,
    }
    process = subprocess.Popen(command, cwd=ROOT / 'app', env=env, start_new_session=True)
    try:
        return process.wait(timeout=args.timeout)
    finally:
        if process.poll() is None:
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=30)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state-dir', type=Path)
    parser.add_argument('--pipeline', action='store_true', help='also run projection and a batch worker')
    parser.add_argument('--test', default=TEST, help='test file, relative to app/')
    parser.add_argument('--timeout', type=int, default=1800)
    parser.add_argument('flutter_args', nargs='*', help='passed to flutter test, for example --plain-name x')
    args = parser.parse_args()
    if not os.getenv('FIRESTORE_EMULATOR_HOST'):
        raise SystemExit('start through run.sh, which owns the Firestore emulator')
    os.environ.setdefault('GOOGLE_CLOUD_PROJECT', PROJECT)
    state_dir = (args.state_dir or Path(tempfile.mkdtemp(prefix='omi-phone-stack-'))).resolve()
    state_dir.mkdir(parents=True, exist_ok=True)
    stack = PhoneStack(state_dir, pipeline=args.pipeline)
    code = 1
    try:
        stack.start()
        code = run_phone(stack, args)
        return code
    finally:
        stack.close()
        if code and not args.state_dir:
            log = state_dir / 'logs/admission.log'
            print(f'--- API log tail ({state_dir})', *log.read_text(errors='replace').splitlines()[-60:], sep='\n')
        elif not args.state_dir:
            shutil.rmtree(state_dir)


if __name__ == '__main__':
    raise SystemExit(main())
