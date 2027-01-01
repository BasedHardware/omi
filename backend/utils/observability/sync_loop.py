"""Event-loop lag and stall diagnostics for backend-sync and backend-integration.

A rate-limited watchdog thread logs only sanitized file:func:line frames while
the loop is blocked. Never read frame locals, request payloads or user identifiers.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
import logging
import math
import os
import sys
import threading
import time
from typing import Any, Callable, Optional

from prometheus_client import Counter, Histogram

from utils.executors import start_background_task
from utils.metric_collectors import reuse_or_create

logger = logging.getLogger(__name__)

LOOP_LAG_PROBE_INTERVAL_SECONDS = 0.25
STALL_POLL_INTERVAL_SECONDS = 0.5
STALL_LOG_THRESHOLD_SECONDS = 1.0
STALL_LOG_COOLDOWN_SECONDS = 10.0
MAX_LOGGED_FRAMES = 8
MAX_CALLER_DEPTH = 64

_BACKEND_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_LAG_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 20.0, 40.0)

SYNC_EVENT_LOOP_LAG_SECONDS = reuse_or_create(
    Histogram,
    'omi_sync_event_loop_lag_seconds',
    'Event-loop scheduling lag on backend-sync measured as asyncio.sleep drift beyond the probe interval.',
    [],
    buckets=_LAG_BUCKETS,
)
SYNC_EVENT_LOOP_STALLS_TOTAL = reuse_or_create(
    Counter,
    'omi_sync_event_loop_stalls_total',
    'Observed backend-sync event-loop stalls exceeding the watchdog threshold.',
    [],
)

INTEGRATION_EVENT_LOOP_LAG_SECONDS = reuse_or_create(
    Histogram,
    'omi_integration_event_loop_lag_seconds',
    'Event-loop scheduling lag on backend-integration measured as asyncio.sleep drift beyond the probe interval.',
    [],
    buckets=_LAG_BUCKETS,
)
INTEGRATION_EVENT_LOOP_STALLS_TOTAL = reuse_or_create(
    Counter,
    'omi_integration_event_loop_stalls_total',
    'Observed backend-integration event-loop stalls exceeding the watchdog threshold.',
    [],
)


def _current_frames() -> dict[int, Any]:
    fn = getattr(sys, '_current_frames', None)
    if not callable(fn):
        return {}
    frames = fn()
    return frames if isinstance(frames, dict) else {}


def format_stack_frames(
    frame: Any, *, root: str = _BACKEND_ROOT, max_frames: int = MAX_LOGGED_FRAMES, include_caller: bool = False
) -> str:
    """Format innermost frame locations as ``path:func:line`` without reading locals or arguments."""
    if frame is None or max_frames <= 0:
        return 'none'
    root_prefix = root.rstrip(os.sep) + os.sep
    parts: list[str] = []
    current = frame
    while current is not None and len(parts) < max_frames:
        code = current.f_code
        filename = code.co_filename or ''
        if filename.startswith(root_prefix):
            location = filename[len(root_prefix) :]
            include_caller = False
        else:
            raw_globals: Any = getattr(current, 'f_globals', None)
            module: Any = raw_globals.get('__name__') if isinstance(raw_globals, dict) else None
            location = module if isinstance(module, str) and module else os.path.basename(filename) or '<unknown>'
        parts.append(f'{location}:{code.co_name}:{current.f_lineno}')
        current = current.f_back
    # A client library can fill the sample before we reach the application.
    # Keep the blocking leaf and use the last slot for the nearest backend caller.
    if include_caller and len(parts) > 1:
        for _ in range(MAX_CALLER_DEPTH - len(parts)):
            if current is None:
                break
            code = current.f_code
            if code.co_filename.startswith(root_prefix):
                parts[-1] = f'... {code.co_filename[len(root_prefix):]}:{code.co_name}:{current.f_lineno}'
                break
            current = current.f_back
    return ' <- '.join(parts) if parts else 'none'


class _LoopWatchdog:
    """Shared heartbeat state between the asyncio probe task and its daemon watchdog thread."""

    __slots__ = ('main_tid', 'last_tick', 'last_log', 'stop', 'role', 'lag_seconds', 'stalls_total')

    def __init__(self, main_tid: int, now: float, role: str = 'sync'):
        self.role = role
        if role == 'integration':
            self.lag_seconds = INTEGRATION_EVENT_LOOP_LAG_SECONDS
            self.stalls_total = INTEGRATION_EVENT_LOOP_STALLS_TOTAL
        else:
            self.lag_seconds = SYNC_EVENT_LOOP_LAG_SECONDS
            self.stalls_total = SYNC_EVENT_LOOP_STALLS_TOTAL
        self.main_tid = main_tid
        self.last_tick = now
        self.last_log = -math.inf
        self.stop = threading.Event()


async def _probe_loop_lag(
    watchdog: _LoopWatchdog,
    interval: float = LOOP_LAG_PROBE_INTERVAL_SECONDS,
    clock: Callable[[], float] = time.monotonic,
) -> None:
    try:
        while not watchdog.stop.is_set():
            started = clock()
            watchdog.last_tick = started
            await asyncio.sleep(interval)
            now = clock()
            watchdog.last_tick = now
            try:
                watchdog.lag_seconds.observe(max(0.0, now - started - interval))
            except Exception:
                pass
    finally:
        watchdog.stop.set()


def _watchdog_step(
    watchdog: _LoopWatchdog,
    *,
    threshold: float = STALL_LOG_THRESHOLD_SECONDS,
    cooldown: float = STALL_LOG_COOLDOWN_SECONDS,
    clock: Callable[[], float] = time.monotonic,
    frames_fn: Callable[[], dict[int, Any]] = _current_frames,
) -> bool:
    now = clock()
    lag = now - watchdog.last_tick
    if lag < threshold or now - watchdog.last_log < cooldown:
        return False
    watchdog.last_log = now
    try:
        watchdog.stalls_total.inc()
    except Exception:
        pass
    try:
        frame = frames_fn().get(watchdog.main_tid)
        frames = format_stack_frames(frame, include_caller=watchdog.role == 'integration')
    except Exception:
        frames = 'unavailable'
    if watchdog.role == 'integration':
        # Cloud Run text mode sends warnings to filtered stderr. Emit a single
        # structured WARNING like conversation_list_failures, off the loop.
        event = {
            'severity': 'WARNING',
            'event': 'integration_event_loop_stall',
            'lag_s': round(lag, 2),
            'frames': frames,
        }
        try:
            sys.stdout.write(json.dumps(event, separators=(',', ':')) + '\n')
            sys.stdout.flush()
        except (OSError, ValueError):
            pass  # A closed stream must not stop the watchdog or counter.
    else:
        logger.warning('event=sync_event_loop_stall lag_s=%.2f frames=%s', lag, frames)
    return True


def _watchdog_loop(
    watchdog: _LoopWatchdog,
    *,
    threshold: float = STALL_LOG_THRESHOLD_SECONDS,
    cooldown: float = STALL_LOG_COOLDOWN_SECONDS,
    poll_interval: float = STALL_POLL_INTERVAL_SECONDS,
    clock: Callable[[], float] = time.monotonic,
    frames_fn: Callable[[], dict[int, Any]] = _current_frames,
) -> None:
    while not watchdog.stop.wait(poll_interval):
        try:
            _watchdog_step(
                watchdog,
                threshold=threshold,
                cooldown=cooldown,
                clock=clock,
                frames_fn=frames_fn,
            )
        except Exception:
            pass


_active: Optional[tuple[asyncio.AbstractEventLoop, asyncio.Task[Any], _LoopWatchdog]] = None


def start_worker_loop_lag_probe(
    app: Any = None,
    *,
    interval: float = LOOP_LAG_PROBE_INTERVAL_SECONDS,
    threshold: float = STALL_LOG_THRESHOLD_SECONDS,
    cooldown: float = STALL_LOG_COOLDOWN_SECONDS,
    poll_interval: float = STALL_POLL_INTERVAL_SECONDS,
) -> Optional[asyncio.Task[Any]]:
    """Start one lag probe and stall watchdog per running sync or integration loop."""
    global _active
    service = os.getenv('K_SERVICE')
    if service not in ('backend-sync', 'backend-integration'):
        return None
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return None
    current = _active
    if current is not None and current[0] is loop and not current[1].done():
        return current[1]
    role = 'integration' if service == 'backend-integration' else 'sync'
    watchdog = _LoopWatchdog(threading.get_ident(), time.monotonic(), role)
    # Start from an empty context so the lifetime task never retains request-scoped state.
    task = contextvars.Context().run(
        start_background_task,
        _probe_loop_lag(watchdog, interval=interval),
        name=f'{role}_loop_lag_probe',
    )
    thread = threading.Thread(
        target=_watchdog_loop,
        args=(watchdog,),
        kwargs={'threshold': threshold, 'cooldown': cooldown, 'poll_interval': poll_interval},
        name=f'{role}_loop_watchdog',
        daemon=True,
    )
    thread.start()
    if app is not None and hasattr(app, 'router') and hasattr(app.router, 'add_event_handler'):
        app.router.add_event_handler('shutdown', watchdog.stop.set)
    _active = (loop, task, watchdog)
    return task
