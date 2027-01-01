"""Unit tests for backend-sync event-loop lag probe and stall-frame watchdog."""

from __future__ import annotations

import asyncio
import contextvars
import logging
import re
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
async def test_start_sync_loop_lag_probe_scoped_to_backend_sync_and_idempotent(monkeypatch):
    monkeypatch.setattr(sync_loop, '_active', None)
    monkeypatch.delenv('K_SERVICE', raising=False)
    assert sync_loop.start_sync_loop_lag_probe() is None

    monkeypatch.setenv('K_SERVICE', 'backend')
    assert sync_loop.start_sync_loop_lag_probe() is None

    monkeypatch.setenv('K_SERVICE', 'backend-sync')
    shutdown_handlers = []
    app = SimpleNamespace(router=SimpleNamespace(add_event_handler=lambda ev, fn: shutdown_handlers.append((ev, fn))))
    req_var: contextvars.ContextVar[str] = contextvars.ContextVar('req_var', default='empty')
    token = req_var.set('leaked-request-state')
    before_count = sync_loop.SYNC_EVENT_LOOP_LAG_SECONDS._sum.get()
    try:
        task = sync_loop.start_sync_loop_lag_probe(app, interval=0.01, poll_interval=0.02, threshold=10.0)
        assert task is not None
        assert sync_loop.start_sync_loop_lag_probe(app) is task
        assert len(shutdown_handlers) == 1 and shutdown_handlers[0][0] == 'shutdown'
        await asyncio.sleep(0.04)
        # Trigger shutdown cleanly.
        shutdown_handlers[0][1]()
        await asyncio.wait_for(task, timeout=1.0)
        assert sync_loop.SYNC_EVENT_LOOP_LAG_SECONDS._sum.get() >= before_count
    finally:
        req_var.reset(token)
        monkeypatch.setattr(sync_loop, '_active', None)


def test_sync_loop_metrics_admitted_by_cloud_run_sync_gmp_profile():
    profile = yaml.safe_load((_REPO_ROOT / 'backend/deploy/cloud_run_gmp_sync.yaml').read_text())
    relabel = profile['spec']['endpoints'][0]['metricRelabeling']
    keep_regex = next(rule['regex'] for rule in relabel if rule.get('action') == 'keep')
    drop_regexes = [
        rule['regex'] for rule in relabel if rule.get('action') == 'drop' and rule.get('sourceLabels') == ['__name__']
    ]
    for metric_name in (
        'omi_sync_event_loop_lag_seconds_bucket',
        'omi_sync_event_loop_lag_seconds_count',
        'omi_sync_event_loop_lag_seconds_sum',
        'omi_sync_event_loop_stalls_total',
    ):
        assert re.fullmatch(keep_regex, metric_name), f'{metric_name} not kept by cloud_run_gmp_sync.yaml'
        assert not any(re.fullmatch(rx, metric_name) for rx in drop_regexes), f'{metric_name} dropped'
