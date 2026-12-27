"""Opt-in Linux CPU accounting. Stack attribution is a snapshot, never a trace."""

import gc
import logging
import os
import random
import sys
import threading
import time
from collections import deque
from contextlib import suppress
from functools import wraps

from fastapi.routing import APIRoute
from prometheus_client import Counter

logger = logging.getLogger(__name__)

_started = False
_LIMIT = 3600
_GROUP = Counter('omi_cpu_group_samples', 'Active thread snapshots by activity', ['group'])
_GC = Counter('omi_cpu_gc_seconds', 'CPU spent collecting garbage', ['source'])
_POOL = Counter('omi_cpu_pool_seconds', 'Linux task user and system CPU', ['pool'])
_MODULE = Counter('omi_cpu_module_samples', 'Active snapshots by innermost backend module', ['module'])
_ROUTE = Counter('omi_cpu_handler_seconds', 'Synchronous endpoint body thread CPU', ['route'])
_PROCESS = Counter('omi_cpu_process_seconds', 'Independent process CPU during sampling', ['source'])
_COST = Counter('omi_cpu_sampler_seconds', 'CPU spent by the sampler and its hooks', ['source'])

_POOLS = frozenset("""critical db mcp_auth conversation-list mcp-memory-search free-allowance read-cache-shadow
    record-barrier gateway-idempotency gateway-settlement llm admission batch-vocabulary stripe
    sync auth-deadline from-segments record-language intake-vad postproc cleanup erasure account-purge
    storage batch-identity-revalidation batch-identity-lookup playback-metadata playback-debt tagverify
    cimd page-dns quiet-replay openloops slr-offer postprocess_v2 pinecone-shutdown context ff-chunk
    ff-io rollout asyncio""".split())
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_FIRST_PARTY = {'routers', 'utils', 'database', 'models', 'services', 'config', 'main'}
_modules = {'none', 'other'}  # Reserve both fallback series within the 150-label ceiling.
_ROUTES = {
    '/v1/conversations',
    '/v1/conversations/{conversation_id}',
    '/v2/sync-local-files/{job_id}',
    '/v1/dev/user/conversations',
}


def _activity(module, name):
    if module in ('jwt', 'google.auth') or module.startswith(('jwt.', 'google.auth.')):
        return 'auth'
    if (
        module == 'fastapi.encoders'
        or (module.startswith('fastapi.') and name in ('serialize_response', 'serialize', 'serialize_json'))
        or (
            module.startswith(('pydantic.', 'pydantic_core'))
            and name in ('model_dump', 'model_dump_json', 'dump_python', 'dump_json', 'to_jsonable_python')
        )
    ):
        return 'serialization'
    if module == 'utils.encryption' or module.startswith('cryptography.'):
        return 'encryption'
    if module in ('gzip', 'bz2', 'lzma', 'starlette.middleware.gzip'):
        return 'compression'
    if module == 'json' or module.startswith('json.'):
        return 'json'
    if module in ('pydantic.main', 'pydantic.type_adapter') and (
        name.startswith(('model_validate', 'validate')) or (module == 'pydantic.main' and name == '__init__')
    ):
        return 'model_validation'
    if module.startswith('google.cloud.firestore_v1.') and name in ('decode_dict', 'decode_value', 'to_dict'):
        return 'database_decode'
    return None


def _stack(frame):
    group = first = None
    while frame and not (group and first):
        module = frame.f_globals.get('__name__') or ''
        group = group or _activity(module, frame.f_code.co_name)
        if not first and module.partition('.')[0] in _FIRST_PARTY:
            # Require a matching source file under backend, excluding installed packages and dynamic code.
            path = os.path.join(_ROOT, module.replace('.', '/'))
            if frame.f_code.co_filename in (path + '.py', path + '/__init__.py') and all(
                part.isidentifier() for part in module.split('.')
            ):
                if len(_modules) < 150:
                    _modules.add(module)
                first = module if module in _modules else 'other'
        frame = frame.f_back
    return group or ('first_party' if first else 'other'), first or 'none'


def _budget_stop(history, now, process, cost):
    if cost - history[-1][2] > 50_000_000:
        return 'slow_tick'
    history.append((now, process, cost))
    cutoff = now - 60
    if history[0][0] > cutoff:
        return None
    while history[1][0] <= cutoff:
        history.popleft()
    # Interpolate the oldest partial tick when scheduling drifts.
    t0, p0, c0 = history[0]
    t1, p1, c1 = history[1]
    fraction = (cutoff - t0) / (t1 - t0)
    over = (cost - c0 - fraction * (c1 - c0)) * 100 > process - p0 - fraction * (p1 - p0)
    return 'budget' if over else None


def _pool(tid, loop, thread):
    if tid == loop:
        return 'event_loop'
    if not thread:
        with suppress(OSError):
            with open(f'/proc/self/task/{tid}/comm', 'rb') as stream:
                if stream.read().startswith((b'grpc', b'event_engine', b'timer_manager')):
                    return 'grpc'
        return 'native'
    if thread.name == 'AnyIO worker thread':
        return 'anyio'
    prefix = thread.name.rpartition('_')[0]
    return prefix if prefix in _POOLS else 'other'


def _clocks(tids):
    current = {}
    for tid in tids:
        try:
            # Linux MAKE_THREAD_CPUCLOCK(tid, CPUCLOCK_SCHED). A vanished TID returns EINVAL.
            current[tid] = time.clock_gettime_ns((~tid << 3) | 6)
        except OSError:
            continue
    return current


def _sample(previous, loop):
    threads = {t.native_id: t for t in threading.enumerate()}
    current = _clocks(map(int, os.listdir('/proc/self/task')))
    if previous is not None:
        for tid, ns in current.items():
            delta = ns - previous.get(tid, 0)
            if delta > 0:
                _POOL.labels(_pool(tid, loop, threads.get(tid))).inc(delta / 1e9)
    threads.pop(threading.get_native_id(), None)
    return current, {tid: t.ident for tid, t in threads.items() if tid in current and t.ident is not None}


def _probe(threads):
    before = _clocks(threads)
    frames = sys._current_frames()  # type: ignore[reportPrivateUsage]
    time.sleep(0.001)
    for tid, ns in _clocks(before).items():
        if ns - before[tid] < 300_000:
            continue
        ident = threads[tid]
        group, module = _stack(frames.get(ident))
        if group == 'other':
            # Work may have started during the probe.
            group, module = _stack(sys._current_frames().get(ident))  # type: ignore[reportPrivateUsage]
        _GROUP.labels(group).inc()
        _MODULE.labels(module).inc()


class _Run:
    def __init__(self):
        self.stop = threading.Event()
        self.loop = threading.get_native_id()
        self.gc_ns = 0
        self.extra_ns = 0

    def on_gc(self, phase, info):
        start = time.thread_time_ns()
        if phase == 'start':
            self.gc_start = start
        elif hasattr(self, 'gc_start'):
            self.gc_ns += start - self.gc_start
            del self.gc_start
        self.extra_ns += time.thread_time_ns() - start

    def timed(self, handler, counter):
        @wraps(handler)
        def measure(*args, **kwargs):
            try:
                start = time.thread_time_ns()
                body = time.thread_time_ns()
            except Exception:
                return handler(*args, **kwargs)
            try:
                return handler(*args, **kwargs)
            finally:
                with suppress(Exception):
                    end = time.thread_time_ns()
                    if not self.stop.is_set():
                        counter.inc((end - body) / 1e9)
                    self.extra_ns += body - start + time.thread_time_ns() - end

        return measure

    def run(self, app):
        handlers = []
        start = time.monotonic()
        deadline = start + _LIMIT
        history = deque([(start, time.process_time_ns(), time.thread_time_ns())])
        _, first_process, first_cost = history[0]
        last_cost = first_cost
        reason = 'shutdown'
        logger.info('cpu_sampler started limit_s=%d', _LIMIT)
        try:
            for route in app.routes:
                if not isinstance(route, APIRoute):
                    continue
                dep = route.dependant
                if dep.is_coroutine_callable or dep.is_gen_callable or dep.is_async_gen_callable:
                    continue
                label = route.path if route.methods == {'GET'} and route.path in _ROUTES else 'other'
                wrapped = self.timed(dep.call, _ROUTE.labels(label))
                handlers.append((dep, dep.call, wrapped))
                dep.call = wrapped
            gc.callbacks.append(self.on_gc)
            previous, threads = _sample(None, self.loop)
            last_gc = self.gc_ns
            last = time.process_time_ns()
            next_tick = min(deadline, time.monotonic() + 2)
            while not self.stop.wait(min(random.uniform(0.125, 0.375), next_tick - time.monotonic())):
                if time.monotonic() < next_tick:
                    _probe(threads)
                    continue
                previous, threads = _sample(previous, self.loop)
                now = time.process_time_ns()
                collected = self.gc_ns
                _GC.labels('clock').inc((collected - last_gc) / 1e9)
                last_gc = collected
                _PROCESS.labels('clock').inc((now - last) / 1e9)
                current = time.thread_time_ns() + self.extra_ns
                tick = time.monotonic()
                _COST.labels('clock').inc((current - last_cost) / 1e9)
                last_cost = current
                stop = 'time_limit' if tick >= deadline else _budget_stop(history, tick, now, current)
                if stop:
                    reason = stop
                    break
                last = now
                next_tick = min(deadline, tick + 2)
        except Exception as error:
            # The class name only: a message could carry request data.
            reason = f'error:{type(error).__name__}'
        finally:
            self.stop.set()
            with suppress(ValueError):
                gc.callbacks.remove(self.on_gc)
            for dep, original, wrapped in handlers:
                if dep.call is wrapped:
                    dep.call = original
            with suppress(Exception):
                cost = time.thread_time_ns() + self.extra_ns
                _COST.labels('clock').inc((cost - last_cost) / 1e9)
                logger.info(
                    'cpu_sampler ended reason=%s cost_s=%.3f process_s=%.3f',
                    reason,
                    (cost - first_cost) / 1e9,
                    (time.process_time_ns() - first_process) / 1e9,
                )


def start_cpu_sampler(app):
    global _started
    if _started or sys.platform != 'linux' or os.getenv('OMI_CPU_SAMPLER') != '1':
        return
    _started = True
    with suppress(Exception):
        fraction = float(os.getenv('OMI_CPU_SAMPLER_FRACTION', '0.1'))
        if not random.random() < fraction <= 1:
            return
        run = _Run()
        app.router.add_event_handler('shutdown', run.stop.set)
        # Independent of saturated pools, with no join on shutdown.
        threading.Thread(target=run.run, args=(app,), daemon=True).start()
