"""Unit tests for backend-sync and backend-integration event-loop lag probe and stall-frame watchdog."""

from __future__ import annotations

import asyncio
import contextvars
import io
import json
import logging
import re
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from utils.observability import sync_loop

_REPO_ROOT = Path(__file__).resolve().parents[3]


def _make_frame(filename: str, func: str, lineno: int, *, module: str = 'pkg.mod', back=None):
    return SimpleNamespace(
        f_code=SimpleNamespace(co_filename=filename, co_name=func),
        f_lineno=lineno,
        f_globals={'__name__': module, 'secret_uid': 'uid-should-never-appear'},
        f_locals={'user_text': 'private-should-never-appear'},
        f_back=back,
    )


def test_format_stack_frames_strips_root_and_omits_locals():
    root = '/app/backend'
    outer = _make_frame('/usr/lib/python3.11/json/decoder.py', 'decode', 337, module='json.decoder')
    inner = _make_frame('/app/backend/routers/sync.py', 'sync_local_files_v2', 948, module='routers.sync', back=outer)
    formatted = sync_loop.format_stack_frames(inner, root=root, max_frames=8)
    assert formatted == 'routers/sync.py:sync_local_files_v2:948 <- json.decoder:decode:337'
    assert 'secret_uid' not in formatted
    assert 'private-should-never-appear' not in formatted
    assert '/app/backend' not in formatted
    assert '/usr/lib' not in formatted


def test_format_stack_frames_respects_max_frames_and_none():
    assert sync_loop.format_stack_frames(None) == 'none'
    f3 = _make_frame('/app/backend/c.py', 'c', 3)
    f2 = _make_frame('/app/backend/b.py', 'b', 2, back=f3)
    f1 = _make_frame('/app/backend/a.py', 'a', 1, back=f2)
    assert sync_loop.format_stack_frames(f1, root='/app/backend', max_frames=2) == 'a.py:a:1 <- b.py:b:2'


def test_watchdog_step_logs_once_per_cooldown_and_counts_stalls(caplog):
    now = [100.0]
    wd = sync_loop._LoopWatchdog(main_tid=42, now=now[0])
    frame = _make_frame('/app/backend/routers/sync.py', 'slow_op', 123)
    before = sync_loop.SYNC_EVENT_LOOP_STALLS_TOTAL._value.get()

    with caplog.at_level(logging.WARNING, logger=sync_loop.__name__):
        # Below threshold: no log or increment.
        now[0] = 100.5
        assert not sync_loop._watchdog_step(
            wd, threshold=1.0, cooldown=10.0, clock=lambda: now[0], frames_fn=lambda: {42: frame}
        )
        assert sync_loop.SYNC_EVENT_LOOP_STALLS_TOTAL._value.get() == before

        # Crosses threshold: increments and logs sanitized frame.
        now[0] = 101.5
        assert sync_loop._watchdog_step(
            wd, threshold=1.0, cooldown=10.0, clock=lambda: now[0], frames_fn=lambda: {42: frame}
        )
        assert sync_loop.SYNC_EVENT_LOOP_STALLS_TOTAL._value.get() == before + 1

        # Inside cooldown: suppressed.
        now[0] = 105.0
        assert not sync_loop._watchdog_step(
            wd, threshold=1.0, cooldown=10.0, clock=lambda: now[0], frames_fn=lambda: {42: frame}
        )
        assert sync_loop.SYNC_EVENT_LOOP_STALLS_TOTAL._value.get() == before + 1

        # After cooldown: logs again.
        now[0] = 112.0
        assert sync_loop._watchdog_step(
            wd, threshold=1.0, cooldown=10.0, clock=lambda: now[0], frames_fn=lambda: {42: frame}
        )
        assert sync_loop.SYNC_EVENT_LOOP_STALLS_TOTAL._value.get() == before + 2

    stall_logs = [r.getMessage() for r in caplog.records if 'event=sync_event_loop_stall' in r.getMessage()]
    assert len(stall_logs) == 2
    assert 'lag_s=1.50' in stall_logs[0]
    assert 'slow_op:123' in stall_logs[0]
    assert 'private-should-never-appear' not in stall_logs[0]


@pytest.mark.asyncio
async def test_worker_loop_lag_probe_skips_other_services_and_is_idempotent_on_sync(monkeypatch):
    monkeypatch.setattr(sync_loop, '_active', None)
    monkeypatch.delenv('K_SERVICE', raising=False)
    assert sync_loop.start_worker_loop_lag_probe() is None

    monkeypatch.setenv('K_SERVICE', 'backend')
    assert sync_loop.start_worker_loop_lag_probe() is None

    monkeypatch.setenv('K_SERVICE', 'backend-sync')
    shutdown_handlers = []
    app = SimpleNamespace(router=SimpleNamespace(add_event_handler=lambda ev, fn: shutdown_handlers.append((ev, fn))))
    req_var: contextvars.ContextVar[str] = contextvars.ContextVar('req_var', default='empty')
    token = req_var.set('leaked-request-state')
    before_count = sync_loop.SYNC_EVENT_LOOP_LAG_SECONDS._sum.get()
    try:
        task = sync_loop.start_worker_loop_lag_probe(app, interval=0.01, poll_interval=0.02, threshold=10.0)
        assert task is not None
        assert sync_loop.start_worker_loop_lag_probe(app) is task
        assert len(shutdown_handlers) == 1 and shutdown_handlers[0][0] == 'shutdown'
        await asyncio.sleep(0.04)
        # Trigger shutdown cleanly.
        shutdown_handlers[0][1]()
        await asyncio.wait_for(task, timeout=1.0)
        assert sync_loop.SYNC_EVENT_LOOP_LAG_SECONDS._sum.get() >= before_count
    finally:
        req_var.reset(token)
        monkeypatch.setattr(sync_loop, '_active', None)


def test_integration_stall_is_a_single_structured_warning_on_stdout(capsys, caplog):
    wd = sync_loop._LoopWatchdog(main_tid=42, now=100, role='integration')
    frame = _make_frame('/usr/lib/python3.11/threading.py', 'wait', 330, module='threading')
    assert sync_loop._watchdog_step(wd, clock=lambda: 101.5, frames_fn=lambda: {42: frame})
    assert not sync_loop._watchdog_step(wd, clock=lambda: 102, frames_fn=lambda: {42: frame})
    captured = capsys.readouterr()
    assert captured.err == ''
    assert captured.out.count('\n') == 1
    assert json.loads(captured.out) == {
        'severity': 'WARNING',
        'event': 'integration_event_loop_stall',
        'lag_s': 1.5,
        'frames': 'threading:wait:330',
    }
    assert 'integration_event_loop_stall' not in caplog.text


def test_integration_stall_retains_backend_caller_below_deep_library_frames(capsys):
    wd = sync_loop._LoopWatchdog(main_tid=42, now=0, role='integration')
    frame = _make_frame(f'{sync_loop._BACKEND_ROOT}/routers/example.py', 'load', 45)
    for i in range(12):
        frame = _make_frame('/usr/lib/client.py', 'read', i, module='client', back=frame)
    assert sync_loop._watchdog_step(wd, clock=lambda: 2, frames_fn=lambda: {42: frame})
    frames = json.loads(capsys.readouterr().out)['frames'].split(' <- ')
    assert len(frames) == sync_loop.MAX_LOGGED_FRAMES
    assert frames[0] == 'client:read:11'
    assert frames[-1] == '... routers/example.py:load:45'


def test_integration_stall_counter_survives_closed_stream(monkeypatch):
    wd = sync_loop._LoopWatchdog(main_tid=42, now=0, role='integration')
    stream = io.StringIO()
    stream.close()
    monkeypatch.setattr(sync_loop, 'sys', SimpleNamespace(stdout=stream))
    before = wd.stalls_total._value.get()
    assert sync_loop._watchdog_step(wd, clock=lambda: 2)
    assert wd.stalls_total._value.get() == before + 1


@pytest.mark.asyncio
async def test_integration_stall_samples_blocked_loop_and_observes_lag(monkeypatch):
    monkeypatch.setattr(sync_loop, '_active', None)
    monkeypatch.setenv('K_SERVICE', 'backend-integration')
    before = sync_loop.INTEGRATION_EVENT_LOOP_LAG_SECONDS._sum.get()
    stalls = sync_loop.INTEGRATION_EVENT_LOOP_STALLS_TOTAL._value.get()
    sync_stalls = sync_loop.SYNC_EVENT_LOOP_STALLS_TOTAL._value.get()
    sampled = threading.Event()

    class StallStream(io.StringIO):
        def flush(self):
            super().flush()
            sampled.set()

    def block_loop(private_payload):
        # Only the watchdog thread can wake the blocked event loop.
        assert sampled.wait(2)

    stream = StallStream()
    monkeypatch.setattr(sync_loop, 'sys', SimpleNamespace(stdout=stream, _current_frames=sys._current_frames))
    handlers = []
    app = SimpleNamespace(router=SimpleNamespace(add_event_handler=lambda ev, fn: handlers.append(fn)))
    task = sync_loop.start_worker_loop_lag_probe(app, interval=0.005, threshold=0.05, poll_interval=0.01)
    assert task is not None
    try:
        assert sync_loop.start_worker_loop_lag_probe(app) is task
        await asyncio.sleep(0)
        block_loop('private-should-never-appear')
    finally:
        handlers[0]()
        await asyncio.wait_for(task, timeout=1)
    assert sync_loop.INTEGRATION_EVENT_LOOP_LAG_SECONDS._sum.get() - before >= 0.04
    assert sync_loop.INTEGRATION_EVENT_LOOP_STALLS_TOTAL._value.get() == stalls + 1
    assert sync_loop.SYNC_EVENT_LOOP_STALLS_TOTAL._value.get() == sync_stalls
    sample = json.loads(stream.getvalue())
    assert sample['event'] == 'integration_event_loop_stall'
    assert ':block_loop:' in sample['frames']
    assert 'private-should-never-appear' not in stream.getvalue()
    assert len(sample['frames'].split(' <- ')) <= sync_loop.MAX_LOGGED_FRAMES


@pytest.mark.parametrize(
    'role,profile_name',
    [('sync', 'cloud_run_gmp_sync.yaml'), ('integration', 'cloud_run_gmp_backend_integration.yaml')],
)
def test_loop_metrics_admitted_by_cloud_run_gmp_profile(role, profile_name):
    profile = yaml.safe_load((_REPO_ROOT / 'backend/deploy' / profile_name).read_text())
    relabel = profile['spec']['endpoints'][0]['metricRelabeling']
    keep_regex = next(rule['regex'] for rule in relabel if rule.get('action') == 'keep')
    drop_regexes = [
        rule['regex'] for rule in relabel if rule.get('action') == 'drop' and rule.get('sourceLabels') == ['__name__']
    ]
    for metric_name in (
        f'omi_{role}_event_loop_lag_seconds_bucket',
        f'omi_{role}_event_loop_lag_seconds_count',
        f'omi_{role}_event_loop_lag_seconds_sum',
        f'omi_{role}_event_loop_stalls_total',
    ):
        assert re.fullmatch(keep_regex, metric_name), f'{metric_name} not kept by {profile_name}'
        assert not any(re.fullmatch(rx, metric_name) for rx in drop_regexes), f'{metric_name} dropped'
