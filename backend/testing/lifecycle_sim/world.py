"""One lane of the bench: its own Go worker, database, Firestore project and files, and a way to break any step."""

from __future__ import annotations

from base64 import b64encode
from contextlib import suppress
import json
import os
from pathlib import Path
import random
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import time
import traceback
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import google.cloud.storage

from testing.lifecycle_sim import production
from testing.lifecycle_sim.google_stub import FaultPlan, TaskQueue
from testing.lifecycle_sim.storage import create_local_storage

KILLED = 137
STEP_SECONDS = 180


class StepFailed(RuntimeError):
    """A step raised. The bench decides whether a fault it injected explains that."""


def free_port() -> int:
    """Below the range the kernel hands to clients, which could take the port while its server is restarting."""
    while True:
        port = random.SystemRandom().randrange(12000, 32000)
        with socket.socket() as sock, suppress(OSError):
            sock.bind(('127.0.0.1', port))
            return port


class World:
    def __init__(self, root: Path, go_binary: Path, database_url: str):
        self.root, self.go_binary, self.database_url = root, go_binary, database_url
        self.state = root / 'state'
        self.state.mkdir(parents=True, exist_ok=True)
        self.tasks = TaskQueue(self.state / 'tasks')
        self.go_faults = FaultPlan(self.state / 'go-fault.json')
        self.ports = {name: free_port() for name in ('stub', 'go', 'health', 'metrics', 'admission', 'redis')}
        os.environ.update(REDIS_DB_HOST='127.0.0.1', REDIS_DB_PORT=str(self.ports['redis']), REDIS_DB_PASSWORD='')
        self.go_url = f"https://127.0.0.1:{self.ports['go']}"
        self.settings = {role: production.role_settings(role) for role in production.ROLES}
        self.stub = self.go = self.redis = None
        self.admission = 0
        self.log: list[dict] = []

        self.base = dict(os.environ)  # the places the runner chose, and nothing from production
        os.environ.update(self.settings['serving'])  # what a module reads once, at import
        google.cloud.storage.Client = lambda *_args, **_kwargs: create_local_storage()
        from testing.lifecycle_sim import steps

        steps.install_models()
        self.steps = steps

    # --- processes

    def start(self) -> None:
        self.forget_documents()
        self.redis = subprocess.Popen(
            [
                'redis-server',
                '--port',
                str(self.ports['redis']),
                '--bind',
                '127.0.0.1',
                '--save',
                '',
                '--dir',
                self.root,
            ],
            stdout=subprocess.DEVNULL,
        )
        self.stub = subprocess.Popen(
            [
                sys.executable,
                '-m',
                'testing.lifecycle_sim.google_stub',
                str(self.ports['stub']),
                os.environ['OMI_LOCAL_STORAGE_ROOT'],
                str(self.state),
            ]
        )
        self._until(lambda: socket.create_connection(('127.0.0.1', self.ports['stub']), 1).close(), 'storage')
        self.start_go(fresh=True)
        self.admission = self._fork('intake', 'serve_admission', (self.ports['admission'],), None)[0]
        self._until(lambda: socket.create_connection(('127.0.0.1', self.ports['admission']), 1).close(), 'admission')

    @staticmethod
    def forget_documents() -> None:
        """Empty this lane's own Firestore project."""
        project = os.environ['GOOGLE_CLOUD_PROJECT']
        path = f'/emulator/v1/projects/{project}/databases/(default)/documents'
        urlopen(Request(f"http://{os.environ['FIRESTORE_EMULATOR_HOST']}{path}", method='DELETE'), timeout=60).close()

    def start_go(self, fresh: bool = False) -> None:
        certificate = self.state / 'cert.pem'
        certificate.unlink(missing_ok=True)
        env = {
            **{key: os.environ[key] for key in ('PATH', 'HOME', 'FIRESTORE_EMULATOR_HOST')},
            **production.go_settings(),
            'FIRESTORE_PROJECT': os.environ['GOOGLE_CLOUD_PROJECT'],
            'DATABASE_URL': self.database_url,
            'HEALTH_PORT': str(self.ports['health']),
            'METRICS_PORT': str(self.ports['metrics']),
            'OMI_RECORDING_BENCH_DIR': str(self.state),
            'OMI_RECORDING_BENCH_GOOGLE_URL': f"http://127.0.0.1:{self.ports['stub']}",
            'OMI_RECORDING_BENCH_FRESH': '1' if fresh else '',
            'OMI_RECORDING_BENCH_ADDRESS': f"127.0.0.1:{self.ports['go']}",
        }
        with (self.root / 'go.log').open('ab') as log:
            self.go = subprocess.Popen(
                [str(self.go_binary), '-test.run=^TestServeRecordingBench$', '-test.timeout=0'],
                env=env,
                stdout=log,
                stderr=log,
            )
        self._until(certificate.stat, 'workerd')

    def kill_go(self) -> None:
        self.go.kill()
        self.go.wait()
        self.go_faults.disarm()
        self._release_locks(self.state / 'go-transactions')

    def _until(self, ready, label: str) -> None:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            with suppress(OSError):
                ready()
                return
            if self.go is not None and self.go.poll() is not None:
                break
            time.sleep(0.05)
        raise RuntimeError(f'{label} did not start; see {self.root}')

    def close(self) -> None:
        for process in (self.go, self.stub, self.redis):
            if process is not None:
                process.kill()
                process.wait()
        if self.admission:
            os.kill(self.admission, signal.SIGKILL)
            os.waitpid(self.admission, 0)

    def reset(self) -> None:
        """An empty world for the next person: documents, database, cache, tasks, faults and files."""
        self.kill_go()
        self.forget_documents()
        self.tasks.clear()
        for bucket in Path(os.environ['OMI_LOCAL_STORAGE_ROOT']).iterdir():
            shutil.rmtree(bucket)
        self.log.clear()
        for name in ('steps.log', 'go.log'):
            (self.root / name).write_bytes(b'')
        self.step('home', 'forget_cache')
        self.start_go(fresh=True)

    # --- time and expiry

    def wait(self, seconds: int) -> None:
        # The worker keeps its own pauses in memory and on the real clock; a new one has none left.
        if seconds >= 300 or self.go.poll() is not None:
            self.kill_go()
            self.start_go()
        try:
            self.go_call('POST', f'age/{seconds}')
        except OSError:  # it was dying of the last fault and had not gone yet
            self.kill_go()
            self.start_go()
            self.go_call('POST', f'age/{seconds}')
        self.tasks.wait(seconds)
        self.step('home', 'wait', seconds)

    def expire_temporary_audio(self) -> None:
        for bucket in ('staging', 'temporal'):
            for root in (Path(os.environ['OMI_LOCAL_STORAGE_ROOT']) / bucket,):
                shutil.rmtree(root, ignore_errors=True)

    # --- one step

    def _fork(self, role: str, name: str, args: tuple, fault: dict | None) -> tuple[int, int]:
        sys.stdout.flush()
        read, write = os.pipe()
        pid = os.fork()
        if pid:
            os.close(write)
            return pid, read
        code = 1
        try:
            os.close(read)
            log = os.open(self.root / 'steps.log', os.O_WRONLY | os.O_CREAT | os.O_APPEND)
            os.dup2(log, 1)
            os.dup2(log, 2)
            env = self.settings[role] | self.base | self._places()
            os.environ.clear()
            os.environ.update(env)
            effects = self.steps.install_process(self.state, fault)
            try:
                answer = {'value': getattr(self.steps, name)(*args)}
            except Exception as error:
                traceback.print_exc()
                answer = {'error': f'{type(error).__name__}: {str(error)[:300]}'}
            answer['effects'] = effects.seen
            with os.fdopen(write, 'w') as out:
                json.dump(answer, out, default=str)
            code = 0
        except BaseException:
            traceback.print_exc()
        finally:
            sys.stdout.flush()
            sys.stderr.flush()
            os._exit(code)

    def _places(self) -> dict[str, str]:
        return {
            'GO_BATCH_WORKERD_URL': self.go_url,
            'GO_BATCH_WORKERD_AUDIENCE': production.ORIGIN,
            'OMI_BENCH_GO_URL': self.go_url,
            'OMI_BENCH_ADMISSION_URL': f"http://127.0.0.1:{self.ports['admission']}",
            'SSL_CERT_FILE': str(self.state / 'cert.pem'),
            'REQUESTS_CA_BUNDLE': str(self.state / 'cert.pem'),
        }

    def step(self, role: str, name: str, *args, fault: dict | None = None):
        """Run one step to its end and return its answer, or None when its process was killed."""
        started = time.monotonic()
        pid, read = self._fork(role, name, args, fault)
        with os.fdopen(read) as answers:
            raw = answers.read()
        _, status = os.waitpid(pid, 0)
        code = os.waitstatus_to_exitcode(status)
        self._release_locks(self.state / self.steps.OPEN_TRANSACTIONS)
        entry = {'step': name, 'role': role, 'fault': fault, 'seconds': round(time.monotonic() - started, 2)}
        self.log.append(entry)
        if code == KILLED:
            entry['killed'] = True
            return None
        if not raw:
            raise RuntimeError(f'{name} died with {code}; see {self.root}/steps.log')
        answer = json.loads(raw)
        entry['effects'] = answer['effects']
        if 'error' in answer:
            entry['error'] = answer['error']
            raise StepFailed(f"{name}: {answer['error']}")
        return answer['value']

    def _release_locks(self, log: Path) -> None:
        """Firestore drops a gone client's locks after a minute; the emulator would hold up every later step."""
        if not log.exists():
            return
        begun = log.read_text().split()
        log.unlink()
        host = os.environ['FIRESTORE_EMULATOR_HOST']
        path = f"/v1/projects/{os.environ['GOOGLE_CLOUD_PROJECT']}/databases/(default)/documents:rollback"
        for transaction in begun:
            body = json.dumps({'transaction': b64encode(bytes.fromhex(transaction)).decode()}).encode()
            with suppress(HTTPError):  # it was committed or rolled back already
                urlopen(
                    Request(f'http://{host}{path}', data=body, headers={'Content-Type': 'application/json'})
                ).close()

    # --- the Go worker

    def go_call(self, method: str, path: str) -> str:
        context = ssl.create_default_context(cafile=str(self.state / 'cert.pem'))
        request = Request(self.go_url + '/__bench/' + path, method=method, data=b'' if method == 'POST' else None)
        try:
            return urlopen(request, timeout=60, context=context).read().decode()
        except HTTPError as error:
            raise StepFailed(f'workerd {path}: {error.read().decode()[:300]}') from None

    def go_pass(self, name: str) -> None:
        self.go_call('POST', f'pass/{name}')

    def go_rows(self, uid: str) -> list[dict]:
        return json.loads(self.go_call('GET', f'rows/{uid}'))
