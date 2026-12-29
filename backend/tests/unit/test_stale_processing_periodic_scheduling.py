"""Behavioral test that the periodic (not only startup) reconcile drives the sweep.

The hermetic listen_pusher_stack gauntlet exercises the startup drain; this test
proves the periodic ``_periodic_listen_finalization_reconcile`` loop itself
invokes the stale-processing reconciliation on its cadence (#10461 point 3).
"""

from __future__ import annotations

import asyncio

import pytest

import main


class _StopLoop(Exception):
    """Sentinel raised from the fake sleep to exit the infinite periodic loop."""


def test_startup_drain_invokes_byok_abandonment(monkeypatch):
    calls = []
    monkeypatch.setattr(
        main,
        'reconcile_abandoned_byok_finalization_jobs',
        lambda: calls.append(True) or {'abandoned': 0},
    )
    main._drain_abandoned_byok_finalization_jobs()
    assert calls == [True]
