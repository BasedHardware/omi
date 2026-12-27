"""Opt-in Linux CPU accounting. Stack attribution is a snapshot, never a trace."""

import gc
import os
import random
import sys
import threading
import time
from contextlib import suppress
from functools import wraps

from fastapi.routing import APIRoute
from prometheus_client import Counter

_started = False
_LIMIT = 3600
_GROUP = Counter('omi_cpu_group_seconds', 'Task CPU by estimated activity', ['group'])
_POOL = Counter('omi_cpu_pool_seconds', 'Linux task user and system CPU', ['pool'])
_FUNCTION = Counter('omi_cpu_frame_seconds', 'Task CPU weighted by end-of-interval stack', ['function'])
_ROUTE = Counter('omi_cpu_handler_seconds', 'Synchronous endpoint body thread CPU', ['route'])
_PROCESS = Counter('omi_cpu_process_seconds', 'Independent process CPU during sampling', ['source'])

_POOLS = frozenset("""critical db mcp_auth conversation-list mcp-memory-search free-allowance read-cache-shadow
    record-barrier gateway-idempotency gateway-settlement llm admission batch-vocabulary stripe
    sync auth-deadline from-segments record-language intake-vad postproc cleanup erasure account-purge
    storage batch-identity-revalidation batch-identity-lookup playback-metadata playback-debt tagverify
    cimd page-dns quiet-replay openloops slr-offer postprocess_v2 pinecone-shutdown context ff-chunk
    ff-io rollout asyncio""".split())
_FUNCTIONS = {
    'database.conversations': {
        '_checked_list_rows',
        '_run',
        '_run_lean',
        '_hydrate',
        'prepare_listed_conversation',
        'get_conversations',
        'get_conversation',
        '_collect_visible_conversation_page',
    },
    'routers.conversations': {'read_page', 'finish_page', 'get_conversations', 'get_conversation_by_id'},
    'routers.sync': {'get_sync_job_status'},
    'routers.developer': {'get_conversations'},
    'routers.client_telemetry': {'post_home_rows'},
    'utils.other.endpoints': {'get_current_user_uid'},
}
_ROUTES = {
    '/v1/conversations',
    '/v1/conversations/{conversation_id}',
    '/v2/sync-local-files/{job_id}',
    '/v1/dev/user/conversations',
}


def _activity(module, name):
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
    group = function = None
    while frame and not (group and function):
        module = frame.f_globals.get('__name__') or ''
        name = frame.f_code.co_name
        group = group or _activity(module, name)
        if not function and name in _FUNCTIONS.get(module, ()):
            function = f'{module}.{name}'
        frame = frame.f_back
    return group or 'other', function or 'other'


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


def _sample(previous, loop, collections):
    threads = {t.native_id: t for t in threading.enumerate()}
    frames = sys._current_frames()  # type: ignore[reportPrivateUsage]
    current = {}
    for entry in os.listdir('/proc/self/task'):
        tid = int(entry)
        try:
            # Linux MAKE_THREAD_CPUCLOCK(tid, CPUCLOCK_SCHED). One syscall per task,
            # nanosecond resolution, and a vanished TID returns EINVAL safely.
            ns = time.clock_gettime_ns((~tid << 3) | 6)
        except OSError:
            continue
        current[tid] = ns
        if previous is None:
            continue
        delta = ns - previous.get(tid, 0)
        if delta > 0:
            thread = threads.get(tid)
            pool = _pool(tid, loop, thread)
            _POOL.labels(pool).inc(delta / 1e9)
            frame = frames.get(thread.ident) if thread and thread.ident is not None else None
            group, function = _stack(frame)
            if pool in ('grpc', 'native'):
                group = pool
            collected = min(delta, collections.pop(tid, 0))
            if collected:
                _GROUP.labels('gc').inc(collected / 1e9)
            _GROUP.labels(group).inc((delta - collected) / 1e9)
            _FUNCTION.labels(function).inc((delta - collected) / 1e9)
    return current


class _Run:
    def __init__(self):
        self.stop = threading.Event()
        self.loop = threading.get_native_id()
        self.collections = {}
        self.extra_ns = 0

    def on_gc(self, phase, info):
        start = time.thread_time_ns()
        if phase == 'start':
            self.gc_start = start
        elif hasattr(self, 'gc_start'):
            tid = threading.get_native_id()
            self.collections[tid] = self.collections.get(tid, 0) + start - self.gc_start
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
        deadline = time.monotonic() + _LIMIT
        process = time.process_time_ns()
        worker = time.thread_time_ns()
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
            previous = _sample(None, self.loop, self.collections)
            self.collections.clear()
            last = time.process_time_ns()
            while not self.stop.wait(min(1, deadline - time.monotonic())):
                previous = _sample(previous, self.loop, self.collections)
                now = time.process_time_ns()
                _PROCESS.labels('clock').inc((now - last) / 1e9)
                current = time.thread_time_ns() + self.extra_ns
                cost = current - worker
                if cost * 100 > now - process or time.monotonic() >= deadline:
                    break
                last = process = now
                worker = current
        except Exception:
            pass
        finally:
            self.stop.set()
            with suppress(ValueError):
                gc.callbacks.remove(self.on_gc)
            for dep, original, wrapped in handlers:
                if dep.call is wrapped:
                    dep.call = original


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
