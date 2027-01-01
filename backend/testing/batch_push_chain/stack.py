"""Driver side of the push-wakes whole-chain harness: starts and stops the processes of each world.

A ``Stack`` owns what every world shares: a private ``redis-server`` (real Lua, so the owner claim's
release script and the usage counters run as in production) and the zygote that forks writing instances.
A ``World`` is one isolated run: its own emulator project, its own Redis database, its own rule set and
settings, two or more writing instances and a worker. Worlds do not see each other's rows, so arms and
fault scenarios run side by side and are compared on fresh data.
"""

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from uuid import uuid4

from testing.batch_push_chain.common import BACKEND, base_environment

INSTANCE_SERVICE = 'backend-integration'  # the Cloud Run service whose serving loops write batch results
WORKER_SERVICE = 'backend-sync'  # the worker shares the batch settings of the admission service


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def listening(port: int) -> bool:
    with socket.socket() as sock:
        sock.settimeout(0.2)
        return sock.connect_ex(('127.0.0.1', port)) == 0


def wait_for(condition, seconds: float, what: str, *, every: float = 0.1):
    deadline = time.monotonic() + seconds
    while True:
        value = condition()
        if value:
            return value
        if time.monotonic() >= deadline:
            raise TimeoutError(f'timed out after {seconds:.0f} s waiting for {what}')
        time.sleep(every)


def read_json(path) -> dict | None:
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None


def get_json(port: int, path: str, *, timeout: float = 5.0) -> dict:
    with urllib.request.urlopen(f'http://127.0.0.1:{port}{path}', timeout=timeout) as response:
        return json.loads(response.read())


def post_wake(port: int, owner_ids: list[str], *, timeout: float = 5.0) -> int:
    body = json.dumps({'stage': 'dev', 'owner_ids': owner_ids}).encode()
    request = urllib.request.Request(
        f'http://127.0.0.1:{port}/v2/batch-pipeline/commit-wake',
        data=body,
        headers={'Content-Type': 'application/json'},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read())['accepted']


@dataclass
class Instance:
    name: str
    port: int
    pid: int
    out: Path
    log: Path
    faults: dict
    config: dict
    stopped: bool = False

    def state(self) -> dict:
        return get_json(self.port, '/harness/state')

    def metrics(self) -> dict:
        return get_json(self.port, '/harness/metrics')

    def fault(self, name: str, on: bool, content: str = 'on') -> None:
        path = Path(self.faults[name])
        if on:
            path.write_text(content)
        else:
            path.unlink(missing_ok=True)

    def attempts(self) -> dict:
        return get_json(self.port, '/harness/attempts')

    def signal(self, number: int) -> None:
        os.kill(self.pid, number)


@dataclass
class Worker:
    name: str
    process: subprocess.Popen
    config: dict
    out: Path
    log: Path

    def state(self) -> dict:
        return read_json(self.config['state']) or {}


@dataclass
class World:
    stack: 'Stack'
    name: str
    rules: tuple[str, ...]
    settings: dict
    tick: float | None
    project: str = ''
    redis_db: int = 0
    dir: Path = field(default_factory=Path)
    instances: list[Instance] = field(default_factory=list)
    workers: list[Worker] = field(default_factory=list)
    # Rule batch_scan_pace: on for every account or off, and the pace an instance of this world uses.
    pace: bool = False
    pace_seconds: float | None = None
    # Rule batch_followup_recent_read: on for every account or off.
    recent: bool = False
    transaction_lock: str | None = None

    @property
    def spec(self) -> dict:
        return {
            'project': self.project,
            'redis_port': self.stack.redis_port,
            'redis_db': self.redis_db,
            'rules': list(self.rules),
            'pace': self.pace,
            'pace_seconds': self.pace_seconds,
            'recent': self.recent,
            'settings': self.settings,
            'transaction_lock': self.transaction_lock,
        }

    def start_instance(self, *, faults: dict | None = None, port: int | None = None) -> Instance:
        index = len(self.instances)
        name = f'instance-{index}'
        files = {
            key: str(self.dir / f'{name}.fault-{key}')
            for key in ('newest_fail', 'stall_followups', 'pause_passes', 'fail_first_close', 'stall_in_claim')
        }
        config = {
            'world': self.spec,
            'name': name,
            'port': port or 0,
            'tick': self.tick,
            'pass_clock': str(self.dir / 'pass-clock.json') if (faults or {}).get('pass_clock') else None,
            'out': str(self.dir / f'{name}.json'),
            'faults': {
                **files,
                **{
                    key: value
                    for key, value in (faults or {}).items()
                    if key
                    in ('wake_settle', 'backoff_base', 'discover_first_close', 'lease_ttl', 'time_scale', 'claim_lease')
                },
            },
        }
        if config['pass_clock'] and not Path(config['pass_clock']).exists():
            Path(config['pass_clock']).write_text('{"seconds": 0}')
        for key in files:
            if (faults or {}).get(key):
                Path(files[key]).write_text('on')
        log = self.dir / f'{name}.log'
        pid, bound_port = self.stack.fork_instance(config, log)
        made = Instance(name, bound_port, pid, Path(config['out']), log, files, config)
        self.instances.append(made)
        return made

    def wait_instances(self, seconds: float = 60.0) -> None:
        def up():
            for item in self.instances:
                if not item.stopped and not self.stack.alive(item.pid):
                    raise RuntimeError(f'{self.name}/{item.name} exited at start; log: {item.log}')
            return all(item.stopped or listening(item.port) for item in self.instances)

        wait_for(up, seconds, f'instances of {self.name} to listen')

    def stop_instance(self, item: Instance, *, grace: float = 20.0) -> dict | None:
        """Graceful stop (SIGTERM); returns what the process wrote on its way out."""
        if item.stopped:
            return read_json(item.out)
        item.stopped = True
        if self.stack.alive(item.pid):
            os.kill(item.pid, signal.SIGTERM)
            try:
                wait_for(lambda: not self.stack.alive(item.pid), grace, f'{item.name} to stop')
            except TimeoutError:
                os.kill(item.pid, signal.SIGKILL)
        return read_json(item.out)

    def kill_instance(self, item: Instance) -> None:
        """SIGKILL: nothing in the process's memory is flushed or handed over."""
        item.stopped = True
        if self.stack.alive(item.pid):
            os.kill(item.pid, signal.SIGKILL)
            wait_for(lambda: not self.stack.alive(item.pid), 10, f'{item.name} to die')

    def start_worker(
        self, plan: dict, *, admit: bool = True, seed: bool = True, wake: str = 'random', ports: list[int] | None = None
    ) -> Worker:
        index = len(self.workers)
        name = f'worker-{index}'
        plan_path = self.dir / 'plan.json'
        plan_path.write_text(json.dumps(plan))
        config = {
            'world': self.spec,
            'name': name,
            'plan': str(plan_path),
            'admit': admit,
            'seed': seed,
            'wake': wake,
            'ports': ports if ports is not None else [item.port for item in self.instances],
            'dead_port': self.stack.dead_port,
            'go': str(self.dir / 'go'),
            'ready': str(self.dir / f'{name}.ready'),
            'state': str(self.dir / f'{name}.state'),
            'out': str(self.dir / f'{name}.json'),
        }
        path = self.dir / f'{name}.config.json'
        path.write_text(json.dumps(config))
        log = self.dir / f'{name}.log'
        process = subprocess.Popen(
            [sys.executable, '-m', 'testing.batch_push_chain.worker', str(path)],
            cwd=BACKEND,
            env=self.stack.environment(WORKER_SERVICE),
            stdout=open(log, 'ab'),
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        made = Worker(name, process, config, Path(config['out']), log)
        self.workers.append(made)
        return made

    def wait_worker(self, worker: Worker, seconds: float = 120.0) -> None:
        def ready():
            if worker.process.poll() is not None:
                raise RuntimeError(f'{self.name}/{worker.name} exited at start; log: {worker.log}')
            return os.path.exists(worker.config['ready'])

        wait_for(ready, seconds, f'{self.name}/{worker.name} to seed and start its pump')

    def route_wakes(self, mode: str = 'random', ports: list[int] | None = None) -> None:
        """From now on the worker sends its commit wakes this way (``worker.wake_sender``), until told otherwise."""
        target = self.dir / 'go.wake'
        scratch = self.dir / 'go.wake.tmp'
        scratch.write_text(json.dumps({'mode': mode, 'ports': ports}))
        scratch.replace(target)

    def go(self, gate: str = '') -> float:
        """Start the worker's admission plan (or its ``gate`` part). Returns the wall time it counts from, about."""
        (self.dir / ('go' + (f'.{gate}' if gate else ''))).write_text(str(time.time()))
        return time.time()

    def stop_worker(self, worker: Worker, *, grace: float = 30.0) -> dict | None:
        if worker.process.poll() is None:
            os.killpg(worker.process.pid, signal.SIGTERM)
            try:
                worker.process.wait(grace)
            except subprocess.TimeoutExpired:
                os.killpg(worker.process.pid, signal.SIGKILL)
                worker.process.wait(5)
        return read_json(worker.out)

    def kill_worker(self, worker: Worker) -> None:
        if worker.process.poll() is None:
            os.killpg(worker.process.pid, signal.SIGKILL)
            worker.process.wait(5)

    def close(self) -> None:
        for worker in self.workers:
            self.kill_worker(worker)
        for item in self.instances:
            if self.stack.alive(item.pid):
                try:
                    os.kill(item.pid, signal.SIGCONT)
                    os.kill(item.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass


class Stack:
    def __init__(self, root: Path, *, fork: bool = True):
        self.root = Path(root)
        self.fork = fork
        self.redis_port = 0
        self.dead_port = 0
        self.run = uuid4().hex[:8]
        self.worlds: list[World] = []
        self._dead: socket.socket | None = None
        self._redis: subprocess.Popen | None = None
        self._zygote: subprocess.Popen | None = None
        self._plain: dict[int, subprocess.Popen] = {}
        self._lock = threading.Lock()

    def environment(self, service: str) -> dict[str, str]:
        env = dict(os.environ)
        env.pop('REDIS_DB_PASSWORD', None)
        env.update(base_environment(service))
        env.update(
            REDIS_DB_HOST='127.0.0.1',
            REDIS_DB_PORT=str(self.redis_port),
            PYTHONPATH=str(BACKEND),
            PYTHONUNBUFFERED='1',
            PYTHONWARNINGS='ignore::UserWarning,ignore::RuntimeWarning',
            # macOS only, and harmless elsewhere: the forked children never touch Objective-C state.
            OBJC_DISABLE_INITIALIZE_FORK_SAFETY='YES',
        )
        env.setdefault('ENCRYPTION_SECRET', 'omi_emulator_proof_key_32_bytes_ok')  # pragma: allowlist secret
        return env

    def alive(self, pid: int) -> bool:
        process = self._plain.get(pid)
        if process is not None:
            return process.poll() is None
        try:
            os.kill(pid, 0)  # a forked instance is reaped by the zygote, so a dead one has no pid
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True

    def start(self) -> 'Stack':
        binary = shutil.which('redis-server')
        if binary is None:
            raise RuntimeError('redis-server is required (the owner claim and usage counters run Lua)')
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            self.redis_port = free_port()
            # Bound for the whole run and never listening: connections are refused, and no instance that
            # binds port 0 can be given this port and receive the wakes meant to fail.
            self._dead = socket.socket()
            self._dead.bind(('127.0.0.1', 0))
            self.dead_port = self._dead.getsockname()[1]
            self._redis = subprocess.Popen(
                [
                    binary,
                    '--port',
                    str(self.redis_port),
                    '--bind',
                    '127.0.0.1',
                    '--save',
                    '',
                    '--appendonly',
                    'no',
                    '--databases',
                    '64',
                ],
                cwd=self.root,
                stdout=open(self.root / 'redis.log', 'ab'),
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            if self.fork:
                self._zygote = subprocess.Popen(
                    [sys.executable, '-m', 'testing.batch_push_chain.zygote'],
                    cwd=BACKEND,
                    env=self.environment(INSTANCE_SERVICE),
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=open(self.root / 'zygote.log', 'ab'),
                    text=True,
                )
                hello = self._zygote.stdout.readline()
                if not hello:
                    raise RuntimeError(f'zygote did not start; log: {self.root / "zygote.log"}')
                self.zygote_hello = json.loads(hello)
            wait_for(lambda: listening(self.redis_port), 30, 'redis-server')
        except BaseException:
            # A failed start leaves no redis-server or zygote behind.
            self.stop()
            raise
        return self

    def fork_instance(self, config: dict, log: Path) -> tuple[int, int]:
        if self._zygote is None:
            path = Path(str(log) + '.config.json')
            path.write_text(json.dumps(config))
            with socket.socket() as listener, log.open('ab') as output:
                listener.bind(('127.0.0.1', config['port']))
                port = listener.getsockname()[1]
                process = subprocess.Popen(
                    [sys.executable, '-m', 'testing.batch_push_chain.instance', str(path), str(listener.fileno())],
                    cwd=BACKEND,
                    env=self.environment(INSTANCE_SERVICE),
                    stdout=output,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                    pass_fds=(listener.fileno(),),
                )
            self._plain[process.pid] = process
            return process.pid, port
        with self._lock:
            self._zygote.stdin.write(json.dumps({'config': config, 'log': str(log)}) + '\n')
            self._zygote.stdin.flush()
            answer = self._zygote.stdout.readline()
        if not answer:
            raise RuntimeError(f'zygote stopped; log: {self.root / "zygote.log"}')
        child = json.loads(answer)
        return child['pid'], child['port']

    def world(
        self,
        name: str,
        *,
        rules=(),
        pace: bool = False,
        pace_seconds: float | None = None,
        recent: bool = False,
        settings: dict | None = None,
        tick: float | None = None,
    ) -> World:
        made = World(
            self, name, tuple(rules), dict(settings or {}), tick, pace=pace, pace_seconds=pace_seconds, recent=recent
        )
        made.project = f'demo-push-{name}-{self.run}'
        made.dir = self.root / name
        made.dir.mkdir(parents=True, exist_ok=True)
        for left in made.dir.iterdir():
            # A reused ``PUSH_CHAIN_DIR``: no readiness, state, gate or fault file of an earlier run,
            # and no once-per-upload fault markers.
            if left.is_file():
                left.unlink()
            elif left.is_dir() and left.name.endswith('.d'):
                shutil.rmtree(left, ignore_errors=True)
        with self._lock:
            made.redis_db = len(self.worlds) + 1
            self.worlds.append(made)
        return made

    def stop(self) -> None:
        for world in self.worlds:
            world.close()
        for process in self._plain.values():
            process.poll()  # reap what was killed above
        if self._zygote is not None:
            try:
                self._zygote.stdin.close()
                self._zygote.wait(10)
            except Exception:
                self._zygote.kill()
        if self._redis is not None and self._redis.poll() is None:
            self._redis.terminate()
            try:
                self._redis.wait(10)
            except subprocess.TimeoutExpired:
                self._redis.kill()
        if self._dead is not None:
            self._dead.close()
