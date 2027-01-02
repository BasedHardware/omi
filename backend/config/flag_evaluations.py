"""Counts each flag evaluation as ``omi_flag_evaluations_total{flag, outcome="on|off"}``.

A flag that only ever answers ``off`` is dark code; this counter makes that visible per flag
(dark-code ruling, David 2026-12-18). ``flag`` is always a registry key, so the label set stays
bounded. Without prometheus_client, or if the counter cannot register, recording is a no-op and
never raises into the caller's flag read.
"""

from __future__ import annotations

try:
    from prometheus_client import REGISTRY, Counter
except ImportError:  # pragma: no cover - the backend image ships prometheus_client
    _counter = None
else:
    try:
        _counter = Counter(
            'omi_flag_evaluations_total',
            'Flag evaluations by registry key and answer; a flag never answering on is dark code',
            ['flag', 'outcome'],
        )
    except ValueError:  # already registered by an earlier import of this module (reload in tests)
        _counter = getattr(REGISTRY, '_names_to_collectors', {}).get('omi_flag_evaluations')


def record(flag: str, on: bool) -> None:
    if _counter is None:
        return
    try:
        _counter.labels(flag=flag, outcome='on' if on else 'off').inc()
    except Exception:  # noqa: BLE001 - telemetry must never change a flag answer
        return
