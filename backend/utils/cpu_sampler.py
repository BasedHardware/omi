"""Opt-in Linux CPU accounting. Stack attribution is a snapshot, never a trace."""

import os
import sys
import threading
import time
from contextlib import suppress
from functools import wraps

from fastapi.routing import APIRoute
from prometheus_client import Counter

_GROUP = Counter('omi_cpu_group_seconds', 'Linux task user and system CPU', ['pool'])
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
    '/v1/conversations': 'home',
    '/v1/conversations/{conversation_id}': 'detail',
    '/v2/sync-local-files/{job_id}': 'sync_status',
    '/v1/dev/user/conversations': 'developer_list',
}


def _function(frame):
    while frame:
        module = frame.f_globals.get('__name__')
        name = frame.f_code.co_name
        if name in _FUNCTIONS.get(module, ()):
            return f'{module}.{name}'
        frame = frame.f_back
    return 'other'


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


def _sample(previous, loop):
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
            _GROUP.labels(_pool(tid, loop, thread)).inc(delta / 1e9)
            frame = frames.get(thread.ident) if thread and thread.ident is not None else None
            _FUNCTION.labels(_function(frame)).inc(delta / 1e9)
    return current


def _run(stop, loop):
    previous = None
    last = time.process_time()
    while not stop.is_set():
        try:
            current = _sample(previous, loop)
            now = time.process_time()
            if previous is not None:
                _PROCESS.labels('clock').inc(now - last)
            previous, last = current, now
        except Exception:
            return
        stop.wait(1)


def _timed(handler, counter):
    @wraps(handler)
    def measure(*args, **kwargs):
        try:
            start = time.thread_time()
        except Exception:
            return handler(*args, **kwargs)
        try:
            return handler(*args, **kwargs)
        finally:
            with suppress(Exception):
                counter.inc(time.thread_time() - start)

    measure._cpu_timed = True  # type: ignore[attr-defined]
    return measure


def start_cpu_sampler(app):
    if sys.platform != 'linux' or os.getenv('OMI_CPU_SAMPLER') != '1':
        return
    with suppress(Exception):
        stop = threading.Event()
        # Like the loop watchdog, this must run independently of saturated pools.
        worker = threading.Thread(target=_run, args=(stop, threading.get_native_id()), daemon=True)
        app.router.add_event_handler('shutdown', stop.set)
        worker.start()
        for route in app.routes:
            if not isinstance(route, APIRoute):
                continue
            dep = route.dependant
            if dep.is_coroutine_callable or dep.is_gen_callable or dep.is_async_gen_callable:
                continue
            label = _ROUTES.get(route.path, 'other') if route.methods == {'GET'} else 'other'
            if not getattr(dep.call, "_cpu_timed", False):
                dep.call = _timed(dep.call, _ROUTE.labels(label))
