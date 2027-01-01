"""Run the app's upload code against the real API. See README.md."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from contextlib import suppress
from pathlib import Path

import yaml

from testing.sync_cloud_tasks_stack.batch import BatchStack
from testing.sync_cloud_tasks_stack.run import PROJECT, PYTHON, ROOT, _wait_for_port, _wait_until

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


def production_settings() -> dict[str, str]:
    """The upload switches production's sync service runs with. No secret or service address is read."""
    config = yaml.safe_load((ROOT / 'backend/deploy/runtime_env.yaml').read_text())
    entries = config['environments']['prod']['cloud_run']['services']['backend-sync']['env']
    prefixes = ('GO_BATCH_', 'SYNC_', 'BATCH_PIPELINE_', 'RECORD_')
    return {
        name: str(entry['value'])
        for name, entry in entries.items()
        if name.startswith(prefixes) and entry.get('category') == 'rollout' and entry.get('value') is not None
    }


class PhoneStack(BatchStack):
    """Redis and the API on the shared clock.

    ``pipeline`` adds the serving and batch worker processes. ``go`` adds the real Go session
    service, gives the API production's upload switches and puts it in the production stage, the only
    one that routes owners to Go.
    """

    def __init__(self, state_dir: Path, *, pipeline: bool, go: bool):
        self.clock = build_clock(state_dir)
        self.pipeline = pipeline
        self.go = go
        self.go_dir = state_dir / 'go'
        self.go_dir.mkdir(exist_ok=True)
        super().__init__(state_dir)

    def _environment(self) -> dict[str, str]:
        settings = {**super()._environment(), **self.clock}
        if self.go:
            settings.update(
                {
                    # The loopback admission API switches to prod stage after startup.
                    'ADMIN_KEY_AUTH_ENABLED': 'true',
                    'BATCH_ACCOUNT_PRIVACY_WRITER_ENABLED': 'true',
                    'GO_BATCH_SESSION_EDGE_KEY': 'phone-stack-synthetic-edge-key-0123456789',  # pragma: allowlist secret
                    'GO_BATCH_WORKERD_AUDIENCE': 'https://workerd.local',
                    'SSL_CERT_FILE': str(self.go_dir / 'cert.pem'),
                    'OMI_PHONE_STACK_GO_DIR': str(self.go_dir),
                }
            )
        return settings

    def _role_env(self, role: str) -> dict[str, str]:
        settings = super()._role_env(role)
        return {**settings, **production_settings()} if self.go and role == 'admission' else settings

    def _start_go(self) -> None:
        """Serve the session routes from the Go test binary: real handler, real Postgres, no object store."""
        binary = self.go_dir / 'workerd.test'
        subprocess.run(['go', 'test', '-c', '-o', str(binary), './cmd/workerd'], cwd=ROOT / 'backend-go', check=True)
        os.environ.setdefault('TEST_DATABASE_REQUIRED', '1')
        self.env['TEST_DATABASE_URL'] = os.environ['TEST_DATABASE_URL']
        self._start('go-session', [str(binary), '-test.run=^TestServePhoneStack$', '-test.timeout=0', '-test.v'])
        url = self.go_dir / 'url'
        _wait_until(url.exists, label='Go session service', timeout=120.0)
        self.env['GO_BATCH_WORKERD_URL'] = url.read_text()

    def start(self) -> None:
        if self.go:
            self._start_go()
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
        if self.go:
            # Startup in the production stage demands every production dispatcher, so switch after it.
            stage = {'OMI_ENV_STAGE': 'prod', 'BATCH_PIPELINE_NAMESPACE': 'batch_pipeline_prod'}
            url = self.admission_url + '/__phone/settings'
            self.http.post(url, json=stage, headers=self.control_headers).raise_for_status()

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
        'OMI_PHONE_STACK_GO': '1' if stack.go else '',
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
    parser.add_argument('--go', action='store_true', help='also run the Go session service (needs go and Postgres 16)')
    parser.add_argument('--test', default=TEST, help='test file, relative to app/')
    parser.add_argument('--show-log', help='print the last 60 lines of every process log that match this pattern')
    parser.add_argument('--timeout', type=int, default=1800)
    parser.add_argument('flutter_args', nargs='*', help='passed to flutter test, for example --plain-name x')
    args = parser.parse_args()
    if not os.getenv('FIRESTORE_EMULATOR_HOST'):
        raise SystemExit('start through run.sh, which owns the Firestore emulator')
    os.environ.setdefault('GOOGLE_CLOUD_PROJECT', PROJECT)
    state_dir = (args.state_dir or Path(tempfile.mkdtemp(prefix='omi-phone-stack-'))).resolve()
    state_dir.mkdir(parents=True, exist_ok=True)
    stack = PhoneStack(state_dir, pipeline=args.pipeline, go=args.go)
    code = 1
    try:
        stack.start()
        code = run_phone(stack, args)
        return code
    finally:
        stack.close()
        if args.show_log:
            for path in sorted((state_dir / 'logs').glob('*.log')):
                lines = [
                    line for line in path.read_text(errors='replace').splitlines() if re.search(args.show_log, line)
                ]
                print(f'--- {path.name}', *lines[-60:], sep='\n')
        if code and not args.state_dir:
            log = state_dir / 'logs/admission.log'
            print(f'--- API log tail ({state_dir})', *log.read_text(errors='replace').splitlines()[-60:], sep='\n')
        elif not args.state_dir:
            shutil.rmtree(state_dir)


if __name__ == '__main__':
    raise SystemExit(main())
